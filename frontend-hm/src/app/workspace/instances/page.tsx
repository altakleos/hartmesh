"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { BrowserLocations } from "@/components/workspace/file-browser/locations";
import {
  AgentHeader,
  AgentAvailabilityNotice,
} from "@/components/workspace/instances/agent-header";
import { useDefinition } from "@/components/workspace/instances/brief-settings";
import { ConversationsTab } from "@/components/workspace/instances/conversations-tab";
import { DeletedAgentNavigation } from "@/components/workspace/instances/delete-agent-dialog";
import { FilesTab } from "@/components/workspace/instances/files-tab";
import {
  LifecycleActionsProvider,
  LifecycleState,
  useLifecycleActions,
} from "@/components/workspace/instances/lifecycle-actions";
import { SettingsTab } from "@/components/workspace/instances/settings-tab";
import { UnfinishedCard } from "@/components/workspace/instances/unfinished-card";
import { WorkPanel } from "@/components/workspace/instances/work-panel";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import {
  readSynthAddress,
  SYNTH_TABS,
  synthURL,
  type SynthTab,
} from "@/core/agent-instances/addresses";
import * as api from "@/core/agent-instances/api";
import { agentBlock, hasCeiling } from "@/core/agent-instances/presentation";
import {
  getSynth,
  isOwner,
  type SynthDetail,
} from "@/core/agent-instances/synths";
import type { WorkPolicy } from "@/core/agents/types";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances, useDocumentTitle } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

export default function InstancesPage() {
  const { user } = useAuth();
  const { t } = useI18n();
  const feature = useAgentInstances();
  const search = useSearchParams();
  const router = useRouter();
  const requested = search.get("instance");
  const selected =
    requested && /^[0-9a-f]{32}$/.test(requested) ? requested : null;
  const canRead = !!user && hasCeiling(user.permissions, "agents:read");
  const showLocations =
    canRead &&
    selected &&
    search.get("tab") === "files" &&
    (feature.isLoading || !feature.known);
  useEffect(() => {
    if (!requested) router.replace("/workspace/synths");
  }, [requested, router]);
  return (
    <WorkspaceContainer>
      <WorkspaceHeader
        backLink={
          <Button asChild variant="ghost">
            <Link href="/workspace/synths">
              <ChevronLeft aria-hidden />
              {t.synths.list.title}
            </Link>
          </Button>
        }
      />
      <WorkspaceBody>
        <div
          data-synth-detail-scroll
          className="h-full w-full overflow-y-auto px-4 pt-4 pb-[calc(2rem+var(--synth-refusal-room,0px))] sm:px-6 sm:pt-6"
        >
          {feature.isLoading || !requested ? (
            <p role="status">{t.agentInstances.loading}</p>
          ) : !feature.known || !feature.enabled || !canRead ? (
            <p>{t.sidebar.synthsUnavailable}</p>
          ) : selected ? (
            <InstanceDetail
              key={`${user?.id}:${user?.system_role}:${user?.permissions?.join(",")}:${selected}`}
              id={selected}
            />
          ) : (
            <NotFound />
          )}
          {showLocations && (
            <BrowserLocations area="agent" instance={selected} />
          )}
        </div>
      </WorkspaceBody>
    </WorkspaceContainer>
  );
}
/** The same for an unknown address, a deleted synth and one without access. */
function NotFound() {
  const { t } = useI18n();
  return (
    <div className="mx-auto w-full max-w-[672px] space-y-4">
      <h1 className="text-xl font-semibold">{t.agentInstances.notFound}</h1>
      <Button asChild>
        <Link href="/workspace/synths">{t.agentInstances.backToList}</Link>
      </Button>
    </div>
  );
}
function InstanceDetail({ id }: { id: string }) {
  const { user } = useAuth();
  const { t } = useI18n();
  const client = useQueryClient();
  const key = [
    "agent-instances",
    user?.id,
    user?.system_role,
    user?.permissions,
    id,
  ];
  const detail = useQuery({
    queryKey: [...key, "detail"],
    queryFn: ({ signal }) => getSynth(id, signal),
    refetchInterval: 10_000,
    refetchIntervalInBackground: false,
    retry: false,
    staleTime: 0,
  });
  const current =
    !detail.isError && detail.data?.status !== "deleted"
      ? detail.data
      : undefined;
  const name = current?.name;
  useDocumentTitle(name ?? t.synths.list.title, t.pages.appName);
  const readable = !!current && current.status !== "provisioning";
  const [observeDeletion, setObserveDeletion] = useState(false);
  useEffect(() => {
    if (!observeDeletion) return;
    const timer = setTimeout(() => setObserveDeletion(false), 180_000);
    return () => clearTimeout(timer);
  }, [observeDeletion]);
  const lifecycle = useQuery({
    queryKey: [...key, "lifecycle", current?.access],
    queryFn: ({ signal }) => api.getInstanceLifecycle(id, signal),
    enabled:
      (readable || observeDeletion) &&
      current !== undefined &&
      isOwner(current),
    refetchInterval: 10_000,
    refetchIntervalInBackground: false,
    retry: false,
  });
  function refresh() {
    void client.invalidateQueries({ queryKey: ["agent-instances"] });
    void client.invalidateQueries({ queryKey: ["features"] });
  }
  if (detail.isPending) return <p role="status">{t.agentInstances.loading}</p>;
  if (!current) return <NotFound />;
  return (
    <LifecycleActionsProvider
      instance={current}
      observationEpoch={detail.dataUpdatedAt}
      onDeletePendingChange={setObserveDeletion}
      operations={lifecycle.data?.operations ?? []}
      refresh={refresh}
    >
      <InstanceContent
        current={current}
        operations={lifecycle.data?.operations}
        refresh={refresh}
      />
    </LifecycleActionsProvider>
  );
}
function InstanceContent({
  current,
  operations,
  refresh,
}: {
  current: SynthDetail;
  operations?: api.LifecycleOperation[];
  refresh: () => void;
}) {
  const { user } = useAuth();
  const search = useSearchParams();
  const feature = useAgentInstances();
  const actions = useLifecycleActions();
  const changing = actions.pending;
  const address = readSynthAddress(search);
  const { tab } = address;
  const [selectedTab, setSelectedTab] = useState(tab);
  const [resumeFrom, setResumeFrom] = useState<{
    previous?: string;
  } | null>(null);
  if (selectedTab !== tab) {
    setSelectedTab(tab);
    setResumeFrom(null);
  }
  const lastApplied = actions.lastApplied;
  const resumed =
    selectedTab === tab &&
    resumeFrom !== null &&
    lastApplied?.body.action === "restore" &&
    lastApplied.body.operation_id !== resumeFrom.previous &&
    current.status === "active";
  const resumeUnavailable =
    !actions.canManage ||
    changing ||
    actions.busy ||
    !actions.canApply("restore");
  function resume() {
    if (resumeUnavailable) return;
    setResumeFrom({ previous: lastApplied?.body.operation_id });
    void actions.change({ action: "restore" });
  }
  const tabId = useId();
  const readable = current.status !== "provisioning";
  const definition = useDefinition(readable);
  const brief = definition.isError ? undefined : definition.data?.brief;
  const policy = definition.isError
    ? undefined
    : (definition.data?.settings.work_policy as WorkPolicy | undefined);
  const block = agentBlock(current, feature);
  return (
    <>
      <DeletedAgentNavigation />
      <div className="mx-auto w-full max-w-[672px]">
        <AgentHeader
          changed={refresh}
          instance={current}
          lifecyclePending={changing}
          createdWithoutConversation={address.added}
          resumed={resumed}
          resume={resume}
          resumeUnavailable={resumeUnavailable}
          lifecycleState={<LifecycleState />}
        />
        {!readable && (
          <UnfinishedCard
            entry={current}
            executable={feature.execution === "ready"}
            notice={
              block ? (
                <AgentAvailabilityNotice instance={current} block={block} />
              ) : undefined
            }
            refresh={refresh}
          />
        )}
        {readable && (
          <InstanceTabs id={tabId} instance={current} selected={tab} />
        )}
      </div>
      {readable && (
        <div
          id={`${tabId}-panel`}
          role="tabpanel"
          aria-labelledby={`${tabId}-${tab}`}
          className={cn(
            "mx-auto w-full pt-4",
            tab === "conversations" ? "max-w-[672px]" : "max-w-5xl",
          )}
        >
          {tab === "conversations" && <ConversationsTab instance={current} />}
          {tab === "files" && (
            <FilesTab
              instance={current}
              place={address.place}
              folder={address.folder}
              changed={refresh}
            />
          )}
          {tab === "work" && (
            <WorkPanel
              instance={current}
              unavailable={block}
              policy={policy}
              canRead={hasCeiling(user?.permissions, "agents:read")}
              canWrite={hasCeiling(user?.permissions, "agents:write")}
              canActivate={hasCeiling(user?.permissions, "runs:create")}
              canStop={hasCeiling(user?.permissions, "runs:cancel")}
              initialWork={search.get("work")}
              lifecyclePending={changing}
              lifecycleOperations={operations}
            />
          )}
          {tab === "settings" && <SettingsTab brief={brief} />}
        </div>
      )}
    </>
  );
}

function InstanceTabs({
  id,
  instance,
  selected,
}: {
  id: string;
  instance: SynthDetail;
  selected: SynthTab;
}) {
  const { t } = useI18n();
  const router = useRouter();
  const links = useRef<Partial<Record<SynthTab, HTMLAnchorElement | null>>>({});
  return (
    <nav
      role="tablist"
      aria-label={instance.name}
      className="-mx-4 mt-4 grid grid-cols-2 border-b px-2 min-[360px]:flex min-[360px]:justify-between sm:mx-0 sm:px-0 md:justify-start md:gap-2"
    >
      {SYNTH_TABS.map((tab, index) => {
        const active = tab === selected;
        return (
          <Link
            key={tab}
            id={`${id}-${tab}`}
            ref={(node) => {
              links.current[tab] = node;
            }}
            role="tab"
            aria-selected={active}
            aria-controls={`${id}-panel`}
            tabIndex={active ? 0 : -1}
            className="text-muted-foreground focus-visible:outline-ring aria-selected:border-primary aria-selected:text-foreground flex min-h-(--control-target-size) min-w-(--control-target-size) items-center justify-center border-b-[3px] border-transparent px-1.5 pt-[3px] text-sm focus-visible:outline-2 focus-visible:-outline-offset-2 aria-selected:font-semibold md:px-3"
            href={synthURL(instance.id, { tab })}
            scroll={false}
            onKeyDown={(event) => {
              if (event.key !== "ArrowRight" && event.key !== "ArrowLeft")
                return;
              event.preventDefault();
              const offset = event.key === "ArrowRight" ? 1 : -1;
              const next =
                SYNTH_TABS[
                  (index + offset + SYNTH_TABS.length) % SYNTH_TABS.length
                ]!;
              links.current[next]?.focus({ preventScroll: true });
              router.push(synthURL(instance.id, { tab: next }), {
                scroll: false,
              });
            }}
          >
            {t.agentInstances.tabs[tab]}
          </Link>
        );
      })}
    </nav>
  );
}

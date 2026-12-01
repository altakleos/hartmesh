"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { BreadcrumbItem, BreadcrumbPage } from "@/components/ui/breadcrumb";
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
} from "@/core/agent-instances/addresses";
import * as api from "@/core/agent-instances/api";
import { legacyDetail } from "@/core/agent-instances/legacy";
import { agentBlock, hasCeiling } from "@/core/agent-instances/presentation";
import {
  getSynth,
  isOwner,
  type SynthDetail,
} from "@/core/agent-instances/synths";
import type { WorkPolicy } from "@/core/agents/types";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances, useDocumentTitle } from "@/core/features";
import { useBrowserProtocol } from "@/core/file-areas/browser-protocol";
import { useI18n } from "@/core/i18n/hooks";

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
  const scope = JSON.stringify([
    user?.id,
    user?.system_role,
    user?.permissions,
    selected,
  ]);
  const [known, setKnown] = useState<{ scope: string; name: string }>();
  const name = known?.scope === scope ? known.name : null;
  useEffect(() => {
    if (!requested) router.replace("/workspace/synths");
  }, [requested, router]);
  return (
    <WorkspaceContainer>
      <WorkspaceHeader
        breadcrumbSection={{
          label: t.synths.list.title,
          href: "/workspace/synths",
        }}
      >
        {name && (
          <BreadcrumbItem>
            <BreadcrumbPage>{name}</BreadcrumbPage>
          </BreadcrumbItem>
        )}
      </WorkspaceHeader>
      <WorkspaceBody>
        <div className="mx-auto h-full w-full max-w-5xl space-y-5 overflow-y-auto p-6">
          {feature.isLoading || !requested ? (
            <p role="status">{t.agentInstances.loading}</p>
          ) : !feature.known || !feature.enabled || !canRead ? (
            <p>{t.sidebar.synthsUnavailable}</p>
          ) : selected ? (
            <InstanceDetail
              key={`${user?.id}:${user?.system_role}:${user?.permissions?.join(",")}:${selected}`}
              id={selected}
              onName={(value) => setKnown({ scope, name: value })}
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
    <>
      <p role="alert">{t.agentInstances.notFound}</p>
      <Link className="underline" href="/workspace/synths">
        {t.agentInstances.backToList}
      </Link>
    </>
  );
}
function InstanceDetail({
  id,
  onName,
}: {
  id: string;
  onName: (name: string) => void;
}) {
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
  useEffect(() => {
    if (name) onName(name);
    // The name is reported when it changes, not on every render of the page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [name]);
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
  const { t } = useI18n();
  const copy = t.agentInstances;
  const search = useSearchParams();
  const feature = useAgentInstances();
  const protocol = useBrowserProtocol();
  const { pending: changing } = useLifecycleActions();
  const address = readSynthAddress(search);
  const { tab } = address;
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
      {tab === "files" && protocol.supports("agent", "folder") ? (
        <div className="flex min-w-0 flex-wrap items-center gap-3">
          <h2 className="text-lg font-semibold">{current.name}</h2>
          <Link
            className="text-sm underline"
            href={synthURL(current.id, { tab: "conversations" })}
          >
            {copy.tabs.conversations}
          </Link>
        </div>
      ) : (
        <AgentHeader
          changed={refresh}
          instance={current}
          lifecyclePending={changing}
          brief={brief}
        />
      )}
      <LifecycleState />
      {!readable ? (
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
      ) : (
        <>
          {address.added && (
            <p role="status">{t.synths.create.noConversation(current.name)}</p>
          )}
          <nav
            role="tablist"
            aria-label={current.name}
            className="flex flex-wrap gap-2 border-b pb-2"
          >
            {SYNTH_TABS.map((item) => (
              <Link
                role="tab"
                aria-selected={tab === item}
                key={item}
                className="aria-selected:bg-muted rounded px-3 py-2 text-sm"
                href={synthURL(current.id, { tab: item })}
              >
                {copy.tabs[item]}
              </Link>
            ))}
          </nav>
          <div role="tabpanel" aria-label={copy.tabs[tab]}>
            {tab === "conversations" && (
              <ConversationsTab instance={legacyDetail(current)} />
            )}
            {tab === "files" && (
              <FilesTab
                instance={legacyDetail(current)}
                changed={refresh}
                initialFolder={address.folder}
              />
            )}
            {tab === "work" && (
              <WorkPanel
                instance={legacyDetail(current)}
                unavailable={block}
                policy={policy}
                canRead={hasCeiling(user?.permissions, "agents:read")}
                canWrite={hasCeiling(user?.permissions, "agents:write")}
                canActivate={hasCeiling(user?.permissions, "runs:create")}
                canCreateConversation={hasCeiling(
                  user?.permissions,
                  "threads:write",
                )}
                canStop={hasCeiling(user?.permissions, "runs:cancel")}
                initialWork={search.get("work")}
                lifecyclePending={changing}
                lifecycleOperations={operations}
              />
            )}
            {tab === "settings" && <SettingsTab />}
          </div>
        </>
      )}
    </>
  );
}

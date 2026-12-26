"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { BrowserLocations } from "@/components/workspace/file-browser/locations";
import {
  AgentHeader,
  AgentAvailabilityNotice,
} from "@/components/workspace/instances/agent-header";
import { AssignmentRefresh } from "@/components/workspace/instances/assignment-refresh";
import { useDefinition } from "@/components/workspace/instances/brief-settings";
import { ConversationsTab } from "@/components/workspace/instances/conversations-tab";
import { DeletedAgentNavigation } from "@/components/workspace/instances/delete-agent-dialog";
import { FilesTab } from "@/components/workspace/instances/files-tab";
import { useCardUploads } from "@/components/workspace/instances/job-files";
import {
  LifecycleActionsProvider,
  LifecycleState,
  useLifecycleActions,
} from "@/components/workspace/instances/lifecycle-actions";
import {
  isSettingsNavigationClick,
  SettingsTab,
} from "@/components/workspace/instances/settings-tab";
import { UnfinishedCard } from "@/components/workspace/instances/unfinished-card";
import { WorkPanel } from "@/components/workspace/instances/work-panel";
import { useKept } from "@/components/workspace/tasks/use-kept";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import { useWorkspaceNavigationGuard } from "@/components/workspace/workspace-navigation";
import {
  readAssignmentView,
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
import { readAccessible } from "@/core/attention/read";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  useAgentInstances,
  useDocumentTitle,
  useFeatures,
} from "@/core/features";
import { selectSynthTasks } from "@/core/features/api";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { useIsMobile, useOneColumn } from "@/hooks/use-mobile";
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
  if (
    !feature.isLoading &&
    feature.known &&
    feature.enabled &&
    canRead &&
    selected
  ) {
    return (
      <InstanceDetail
        key={`${user?.id}:${user?.system_role}:${user?.permissions?.join(",")}:${selected}`}
        id={selected}
      />
    );
  }
  return (
    <SynthPageFrame>
      {feature.isLoading || !requested ? (
        <p role="status">{t.agentInstances.loading}</p>
      ) : !feature.known || !feature.enabled || !canRead ? (
        <p>{t.sidebar.synthsUnavailable}</p>
      ) : (
        <NotFound />
      )}
      {showLocations && <BrowserLocations area="agent" instance={selected} />}
    </SynthPageFrame>
  );
}

/** A way back in the bar: cut when it does not fit, so the page never moves sideways. */
const BACK = "min-w-0 shrink";

function SynthPageFrame({
  children,
  settingsHref,
  assignmentBack,
  fills,
}: {
  children: React.ReactNode;
  settingsHref?: string;
  assignmentBack?: { href: string; label: string; mobileOnly: boolean };
  /** What is in it reaches to the foot of the page. */
  fills?: boolean;
}) {
  const { t } = useI18n();
  const oneColumn = useOneColumn();
  const navigationGuard = useWorkspaceNavigationGuard();
  return (
    <WorkspaceContainer className="h-auto min-h-0 flex-1">
      <WorkspaceHeader
        backLink={
          <>
            <Button
              asChild
              variant="ghost"
              className={cn(
                BACK,
                (!!settingsHref || assignmentBack?.mobileOnly) &&
                  "max-lg:hidden",
                assignmentBack &&
                  (!assignmentBack.mobileOnly || oneColumn) &&
                  "hidden",
              )}
            >
              <Link href="/workspace/synths">
                <ChevronLeft aria-hidden />
                <span className="truncate">{t.synths.list.title}</span>
              </Link>
            </Button>
            {settingsHref && (
              <Button asChild variant="ghost" className={cn(BACK, "lg:hidden")}>
                <Link
                  href={settingsHref}
                  replace
                  scroll={false}
                  onClick={(event) => {
                    if (
                      isSettingsNavigationClick(event) &&
                      window.history.state?.synthSettingsList === settingsHref
                    ) {
                      event.preventDefault();
                      window.history.back();
                    }
                  }}
                >
                  <ChevronLeft aria-hidden />
                  <span className="truncate">
                    {t.agentInstances.tabs.settings}
                  </span>
                </Link>
              </Button>
            )}
            {assignmentBack && (
              <Button
                asChild
                variant="ghost"
                className={cn(
                  BACK,
                  assignmentBack.mobileOnly && !oneColumn && "lg:hidden",
                )}
              >
                <Link
                  href={assignmentBack.href}
                  replace
                  scroll={false}
                  onClick={(event) => {
                    if (
                      isSettingsNavigationClick(event) &&
                      navigationGuard?.current?.(
                        assignmentBack.href,
                        event.currentTarget,
                      )
                    ) {
                      event.preventDefault();
                      return;
                    }
                    if (
                      isSettingsNavigationClick(event) &&
                      window.history.state?.assignmentParent ===
                        assignmentBack.href
                    ) {
                      event.preventDefault();
                      window.history.back();
                    }
                  }}
                >
                  <ChevronLeft aria-hidden />
                  <span className="truncate">{assignmentBack.label}</span>
                </Link>
              </Button>
            )}
          </>
        }
      />
      <WorkspaceBody>
        <div
          data-synth-detail-scroll
          className={cn(
            "h-full w-full overflow-y-auto px-4 sm:px-6",
            fills
              ? "flex flex-col pb-[var(--synth-refusal-room,0px)]"
              : "pt-4 pb-[calc(2rem+var(--synth-refusal-room,0px))] sm:pt-6",
          )}
        >
          {children}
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
  const focusAfterHandOver = useRef(false);
  const search = useSearchParams();
  const { tab } = readSynthAddress(search);
  const view = tab === "work" ? readAssignmentView(search) : null;
  const synthTasks = useFeatures(selectSynthTasks).data === true;
  const form = synthTasks && (view === "new" || view === "edit");
  const key = [
    "agent-instances",
    user?.id,
    user?.system_role,
    user?.permissions,
    id,
  ];
  const detail = useQuery({
    queryKey: [...key, "detail"],
    queryFn: ({ signal }) => readAccessible(getSynth(id, signal)),
    refetchInterval: 10_000,
    refetchIntervalInBackground: false,
    retry: false,
    staleTime: 0,
  });
  const found =
    (!detail.isError || tab === "work") && detail.data?.status !== "deleted"
      ? (detail.data ?? undefined)
      : undefined;
  // Another access, or none, would close the form with what was typed.
  const current = useKept(form ? id : null, found) ?? found;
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
  if (detail.isPending) {
    return (
      <SynthPageFrame>
        <p role="status">{t.agentInstances.loading}</p>
      </SynthPageFrame>
    );
  }
  if (!current)
    return (
      <SynthPageFrame>
        <NotFound />
      </SynthPageFrame>
    );
  return (
    <LifecycleActionsProvider
      instance={current}
      observationEpoch={detail.dataUpdatedAt}
      onDeletePendingChange={setObserveDeletion}
      operations={lifecycle.data?.operations ?? []}
      refresh={refresh}
    >
      {detail.isRefetchError && (
        <AssignmentRefresh retry={() => void detail.refetch()} />
      )}
      <InstanceContent
        current={current}
        operations={lifecycle.data?.operations}
        refresh={refresh}
        focusAfterHandOver={focusAfterHandOver}
      />
    </LifecycleActionsProvider>
  );
}
function InstanceContent({
  current,
  operations,
  refresh,
  focusAfterHandOver,
}: {
  current: SynthDetail;
  operations?: api.LifecycleOperation[];
  refresh: () => void;
  focusAfterHandOver: React.RefObject<boolean>;
}) {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const search = useSearchParams();
  const feature = useAgentInstances();
  const narrow = useIsMobile(1024);
  const oneColumn = useOneColumn();
  const actions = useLifecycleActions();
  const changing = actions.pending;
  const address = readSynthAddress(search);
  const { tab } = address;
  const work = tab === "work" ? search.get("work") : null;
  const assignmentView = tab === "work" ? readAssignmentView(search) : null;
  const assignmentForm = assignmentView === "new" || assignmentView === "edit";
  const taskForm =
    useFeatures(selectSynthTasks).data === true && assignmentForm;
  const assignmentPages = assignmentPagesTranslations(locale);
  const assignmentBack =
    work || assignmentView
      ? {
          href: synthURL(current.id, {
            tab: "work",
            work:
              assignmentView && assignmentView !== "new"
                ? (work ?? undefined)
                : undefined,
          }),
          label:
            assignmentView && assignmentView !== "new"
              ? assignmentPages.assignment
              : t.agentInstances.tabs.work,
          mobileOnly: !assignmentView,
        }
      : undefined;
  const assignmentScreen = assignmentForm || (!!assignmentBack && oneColumn);
  useLayoutEffect(() => {
    if (
      !focusAfterHandOver.current ||
      tab !== "conversations" ||
      isOwner(current)
    )
      return;
    focusAfterHandOver.current = false;
    document.getElementById("synth-page-name")?.focus({ preventScroll: true });
  }, [current, focusAfterHandOver, tab]);
  const unavailableSection =
    (address.section === "people" && current.sharing === "private") ||
    (address.section === "memory" && !isOwner(current)) ||
    (address.section === "connections" &&
      isOwner(current) &&
      !feature.connections);
  const settingsSection = unavailableSection ? null : address.section;
  const settingsScreen = !!settingsSection && narrow;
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
  const cardUploads = useCardUploads(current, refresh);
  return (
    <SynthPageFrame
      assignmentBack={assignmentBack}
      fills={taskForm}
      settingsHref={
        settingsSection ? synthURL(current.id, { tab: "settings" }) : undefined
      }
    >
      <DeletedAgentNavigation />
      <div
        className={cn(
          "mx-auto w-full",
          tab === "work" ? "max-w-5xl" : "max-w-[672px]",
          settingsSection && "max-lg:hidden",
          assignmentForm && "hidden",
          assignmentBack && "max-lg:hidden",
          assignmentBack && oneColumn && "hidden",
        )}
      >
        <AgentHeader
          changed={refresh}
          instance={current}
          lifecyclePending={changing}
          createdWithoutConversation={address.added}
          resumed={resumed}
          resume={resume}
          resumeUnavailable={resumeUnavailable}
          lifecycleState={
            <div id="synth-lifecycle-state">
              <LifecycleState />
            </div>
          }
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
          role={settingsScreen || assignmentScreen ? undefined : "tabpanel"}
          aria-labelledby={
            settingsScreen || assignmentScreen ? undefined : `${tabId}-${tab}`
          }
          className={cn(
            "mx-auto w-full",
            taskForm
              ? "flex grow flex-col"
              : settingsSection || assignmentScreen
                ? "lg:pt-4"
                : "pt-4",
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
              initialWork={work}
              view={assignmentView}
              newRepeats={search.get("when") === "repeats"}
              lifecyclePending={changing}
              lifecycleOperations={operations}
            />
          )}
          {tab === "settings" && (
            <SettingsTab
              cardUploads={cardUploads}
              brief={brief}
              briefFailed={definition.isError}
              refreshBrief={() => void definition.refetch()}
              section={settingsSection}
              onUnavailableSection={() => {
                window.history.replaceState(
                  null,
                  "",
                  synthURL(current.id, { tab: "settings" }),
                );
              }}
              onHandedOver={() => {
                focusAfterHandOver.current = true;
                window.history.replaceState(
                  null,
                  "",
                  synthURL(current.id, { tab: "conversations" }),
                );
              }}
            />
          )}
        </div>
      )}
    </SynthPageFrame>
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
    <div className="@container -mx-4 mt-4 sm:mx-0">
      {/* Under 13rem, a phone with large text, the tabs take a second line. */}
      <nav
        role="tablist"
        aria-label={instance.name}
        className="grid grid-cols-2 border-b px-2 min-[360px]:flex min-[360px]:justify-between sm:px-0 md:justify-start md:gap-2 @max-[13rem]:flex @max-[13rem]:flex-wrap"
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
    </div>
  );
}

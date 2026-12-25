"use client";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeft } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { AttentionExecutionBanner } from "@/components/workspace/attention/execution-banner";
import {
  AttentionFailure,
  AttentionList,
  LoadingAttention,
  closedLabel,
  type Selected,
} from "@/components/workspace/attention/inbox";
import { TaskTimeNotice } from "@/components/workspace/attention/task-time";
import { AssignmentRefresh } from "@/components/workspace/instances/assignment-refresh";
import { WorkPanel } from "@/components/workspace/instances/work-panel";
import { useKept } from "@/components/workspace/tasks/use-kept";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import { getInstanceLifecycle, getWork } from "@/core/agent-instances/api";
import { agentBlock, hasCeiling } from "@/core/agent-instances/presentation";
import { getSynth, getSynthDefinition } from "@/core/agent-instances/synths";
import type { WorkPolicy } from "@/core/agents/types";
import { getInput, listInput } from "@/core/attention/api";
import { readAccessible } from "@/core/attention/read";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances, useDocumentTitle } from "@/core/features";
import { useSynthTasks } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { getTime } from "@/core/synth-tasks/api";
import { useOneColumn } from "@/hooks/use-mobile";
import { cn } from "@/lib/utils";

const home = "/workspace/attention";

function readSelected(
  search: { get(name: string): string | null },
  tasks: boolean,
): Selected {
  const read = (name: string) => search.get(name) ?? undefined;
  const request = read("request");
  if (request) return { request };
  const work = read("work");
  if (work) return { synth: tasks ? read("synth") : undefined, work };
  const task = tasks ? read("task") : undefined;
  const time = read("time");
  return task && time ? { task, time } : {};
}
function addressOf(selected: Selected) {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(selected))
    if (value) query.set(name, value);
  return query.size ? `${home}?${query}` : null;
}

function useDestination(
  { request, work, synth: owner, task, time }: Selected,
  enabled: boolean,
) {
  const { user } = useAuth();
  const person = [user?.id, user?.system_role, user?.permissions];
  const read = { retry: false, gcTime: 0 } as const;
  // Keep the state on entry separate from the list and assignment polls.
  const entry = useQuery({
    ...read,
    queryKey: ["attention-entry", ...person, request, work],
    enabled: enabled && !owner && !!(request ?? work),
    staleTime: Infinity,
    queryFn: ({ signal }) =>
      readAccessible(
        request
          ? getInput(request, signal)
          : listInput("all", 0, work, signal).then(
              (result) => result.requests[0] ?? null,
            ),
      ),
  });
  const moment = useQuery({
    ...read,
    queryKey: ["attention-time", ...person, task, time],
    enabled: enabled && !!task && !!time,
    staleTime: Infinity,
    queryFn: ({ signal }) => readAccessible(getTime(task!, time!, signal)),
  });
  // A piece of a task asks nobody, so its address names it itself.
  const row = entry.data;
  const place =
    row ??
    (enabled && owner && work
      ? { instance_id: owner, work_id: work }
      : undefined);
  const id = place?.instance_id;
  const key = ["attention-synth", ...person, id];
  const synth = useQuery({
    ...read,
    queryKey: key,
    enabled: !!id,
    queryFn: ({ signal }) => readAccessible(getSynth(id!, signal)),
    refetchInterval: 30000,
  });
  const detail = useQuery({
    ...read,
    queryKey: [
      "agent-work",
      ...person,
      id,
      synth.data?.access,
      "record",
      place?.work_id,
    ],
    enabled: !!synth.data,
    queryFn: ({ signal }) =>
      readAccessible(getWork(id!, place!.work_id, signal)),
  });
  const definition = useQuery({
    ...read,
    queryKey: [...key, "definition"],
    enabled: synth.data?.access === "owner",
    queryFn: ({ signal }) => getSynthDefinition(id!, signal),
  });
  const lifecycle = useQuery({
    ...read,
    queryKey: [...key, "operations"],
    enabled: synth.data?.access === "owner",
    queryFn: ({ signal }) => getInstanceLifecycle(id!, signal),
    refetchInterval: 5000,
  });
  const reads = [entry, moment, synth, detail];
  const failure = reads.find((q) => q.isLoadingError);
  const missing = reads.some((q) => q.data === null);
  return {
    row,
    place,
    moment: moment.data,
    missing,
    failure,
    refresh: [entry, synth].find((q) => q.isRefetchError),
    instance: synth.data,
    ready: !!detail.data,
    operations: lifecycle.data?.operations ?? [],
    policy: definition.data?.settings.work_policy as WorkPolicy | undefined,
  };
}

export default function AttentionPage() {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const c = t.attention;
  const pages = assignmentPagesTranslations(locale);
  useDocumentTitle(c.title, t.pages.appName);
  const agents = useAgentInstances();
  const canRead = !!user && hasCeiling(user.permissions, "agents:read");
  const enabled = canRead && agents.known && agents.enabled;
  const narrow = useOneColumn();
  const search = useSearchParams();
  const tasks = useSynthTasks();
  const selected = readSelected(search, tasks);
  const { request } = selected;
  const action = search.get("assignment");
  const view =
    action === "history" || action === "edit" || action === "close"
      ? action
      : null;
  const href = addressOf(selected);
  const found = useDestination(selected, enabled);
  // An open form stays as it was opened, also when its synth or task cannot be read any more.
  const opened = useKept(
    tasks && view === "edit" ? href : null,
    found.ready && found.instance && !found.missing
      ? {
          row: found.row,
          place: found.place,
          instance: found.instance,
          ready: true,
          missing: false,
          failure: undefined,
        }
      : null,
  );
  const {
    missing,
    row,
    place,
    moment,
    instance,
    ready,
    operations,
    policy,
    failure,
    refresh,
  } = { ...found, ...opened };
  const list = useRef<HTMLDivElement>(null);
  const bar = useRef<HTMLElement>(null);
  const unavailable = useRef<HTMLHeadingElement>(null);
  const origin = useRef<{ top: number; id: string } | null>(null);
  const reset = useRef(false);
  const [version, setVersion] = useState(0);
  useLayoutEffect(() => {
    if (missing) {
      unavailable.current?.focus();
      return;
    }
    if (href) return;
    if (reset.current) {
      reset.current = false;
      const heading = bar.current?.querySelector("h1");
      if (heading) {
        heading.tabIndex = -1;
        heading.focus();
      }
    } else if (origin.current && list.current) {
      const { top, id } = origin.current;
      list.current.scrollTop = top;
      (
        list.current.querySelector<HTMLElement>(
          '[data-input-row="' + CSS.escape(id) + '"]',
        ) ?? list.current.querySelector<HTMLElement>('[aria-selected="true"]')
      )?.focus({ preventScroll: true });
    }
    origin.current = null;
  }, [href, missing]);
  function back() {
    if (view && href && !missing) {
      if (window.history.state?.assignmentParent === href)
        window.history.back();
      else window.history.replaceState(null, "", href);
    } else if (window.history.state?.attentionParent) window.history.back();
    else window.history.replaceState(null, "", home);
  }
  const reason =
    row?.state === "closed" && row.purpose !== "review" && request
      ? closedLabel(row)
      : null;
  const notice =
    reason === "checked"
      ? c.closedChecked
      : reason === "decided"
        ? c.closedDecided
        : reason === "replaced"
          ? c.closedReplaced
          : reason === "withdrawn"
            ? c.closedWithdrawn
            : undefined;
  const up = enabled && href && (missing || narrow || view === "edit");
  return (
    <WorkspaceContainer className="h-full min-h-0">
      <WorkspaceHeader
        ref={bar}
        titleAsHeading
        backLink={
          up ? (
            <Button variant="ghost" onClick={back}>
              <ChevronLeft aria-hidden />
              {view && !missing ? pages.assignment : c.title}
            </Button>
          ) : undefined
        }
      />
      <WorkspaceBody>
        {!agents.isLoading && !enabled ? (
          <div className="w-full space-y-3 p-4">
            {!canRead ? (
              <p>{c.noPermission}</p>
            ) : (
              <>
                <p>{t.sidebar.synthsUnavailable}</p>
                <Button onClick={() => void agents.refetch()}>
                  {c.tryAgain}
                </Button>
              </>
            )}
          </div>
        ) : (
          <div
            className={cn(
              "grid h-full min-h-0 w-full grid-cols-1",
              !missing && !narrow && "lg:grid-cols-[380px_minmax(0,1fr)]",
            )}
          >
            <div
              ref={list}
              className={cn(
                "min-h-0 overflow-y-auto lg:pl-2",
                href && "max-lg:hidden",
                (missing || (href && narrow)) && "hidden",
              )}
            >
              {agents.isLoading ? (
                <LoadingAttention />
              ) : (
                <>
                  {agents.execution === "unavailable" && (
                    <AttentionExecutionBanner feature={agents} />
                  )}
                  <AttentionList
                    key={JSON.stringify([
                      user?.id,
                      user?.permissions,
                      user?.system_role,
                      version,
                    ])}
                    selected={href ? selected : null}
                    open={(id, address) => {
                      origin.current = {
                        top: list.current?.scrollTop ?? 0,
                        id,
                      };
                      window.history.pushState(
                        { attentionParent: true },
                        "",
                        addressOf(address),
                      );
                    }}
                  />
                </>
              )}
            </div>
            <div
              data-synth-detail-scroll
              className={cn(
                "min-h-0 min-w-0 overflow-y-auto px-4 py-5 lg:py-7 lg:pr-6 lg:pl-2",
                !href && "max-lg:hidden",
                !href && narrow && "hidden",
                !missing && "lg:bg-background",
              )}
            >
              {!href ? (
                <p className="text-muted-foreground pt-5 text-sm">{c.choose}</p>
              ) : missing ? (
                <div className="mx-auto max-w-2xl space-y-3 text-sm">
                  <h1
                    tabIndex={-1}
                    ref={unavailable}
                    className="text-xl font-semibold outline-none"
                  >
                    {pages.missing}
                  </h1>
                  <p>{pages.missingHelp}</p>
                  <Button
                    onClick={() => {
                      reset.current = true;
                      setVersion((v) => v + 1);
                      window.history.replaceState(null, "", home);
                    }}
                  >
                    {c.go}
                  </Button>
                </div>
              ) : failure ? (
                <AttentionFailure retry={() => void failure.refetch()} />
              ) : moment ? (
                <TaskTimeNotice {...moment} narrow={narrow} />
              ) : !ready || !instance || !place ? (
                <LoadingAttention />
              ) : (
                <>
                  {view && view !== "edit" && !narrow && (
                    <Button variant="ghost" onClick={back}>
                      <ChevronLeft aria-hidden />
                      {pages.assignment}
                    </Button>
                  )}
                  {refresh && (
                    <AssignmentRefresh retry={() => void refresh.refetch()} />
                  )}
                  <WorkPanel
                    key={href}
                    attention={{
                      href,
                      request: request ? (row ?? undefined) : undefined,
                      notice,
                    }}
                    instance={instance}
                    unavailable={agentBlock(instance, agents)}
                    policy={policy}
                    canRead={canRead}
                    canWrite={hasCeiling(user?.permissions, "agents:write")}
                    canActivate={hasCeiling(user?.permissions, "runs:create")}
                    canStop={hasCeiling(user?.permissions, "runs:cancel")}
                    initialWork={place.work_id}
                    view={view}
                    lifecycleOperations={operations}
                    lifecyclePending={operations.some((op) => !op.complete)}
                  />
                </>
              )}
            </div>
          </div>
        )}
      </WorkspaceBody>
    </WorkspaceContainer>
  );
}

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
} from "@/components/workspace/attention/inbox";
import { AssignmentRefresh } from "@/components/workspace/instances/assignment-refresh";
import { WorkPanel } from "@/components/workspace/instances/work-panel";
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
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { useIsMobile } from "@/hooks/use-mobile";
import { cn } from "@/lib/utils";

const home = "/workspace/attention";

function useDestination(
  request: string | undefined,
  work: string | undefined,
  enabled: boolean,
) {
  const { user } = useAuth();
  const person = [user?.id, user?.system_role, user?.permissions];
  const read = { retry: false, gcTime: 0 } as const;
  // Keep the state on entry separate from the list and assignment polls.
  const entry = useQuery({
    ...read,
    queryKey: ["attention-entry", ...person, request, work],
    enabled: enabled && !!(request ?? work),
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
  const row = entry.data;
  const id = row?.instance_id;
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
      row?.work_id,
    ],
    enabled: !!synth.data,
    queryFn: ({ signal }) => readAccessible(getWork(id!, row!.work_id, signal)),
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
  const reads = [entry, synth, detail];
  const failure = reads.find((q) => q.isLoadingError);
  const missing = reads.some((q) => q.data === null);
  return {
    row,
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
  const narrow = useIsMobile(1024);
  const search = useSearchParams();
  const request = search.get("request") ?? undefined;
  const work = request ? undefined : (search.get("work") ?? undefined);
  const action = search.get("assignment");
  const view =
    action === "history" || action === "edit" || action === "close"
      ? action
      : null;
  const href = request
    ? home + "?request=" + encodeURIComponent(request)
    : work
      ? home + "?work=" + encodeURIComponent(work)
      : null;
  const {
    missing,
    row,
    instance,
    ready,
    operations,
    policy,
    failure,
    refresh,
  } = useDestination(request, work, enabled);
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
              !missing && "lg:grid-cols-[380px_minmax(0,1fr)]",
            )}
          >
            <div
              ref={list}
              className={cn(
                "min-h-0 overflow-y-auto lg:pl-2",
                href && "max-lg:hidden",
                missing && "hidden",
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
                    selected={href ? { request, work } : null}
                    open={(input) => {
                      origin.current = {
                        top: list.current?.scrollTop ?? 0,
                        id: input.id,
                      };
                      window.history.pushState(
                        { attentionParent: true },
                        "",
                        home + "?request=" + encodeURIComponent(input.id),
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
              ) : !ready || !instance || !row ? (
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
                      request: request ? row : undefined,
                      notice,
                    }}
                    instance={instance}
                    unavailable={agentBlock(instance, agents)}
                    policy={policy}
                    canRead={canRead}
                    canWrite={hasCeiling(user?.permissions, "agents:write")}
                    canActivate={hasCeiling(user?.permissions, "runs:create")}
                    canStop={hasCeiling(user?.permissions, "runs:cancel")}
                    initialWork={row.work_id}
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

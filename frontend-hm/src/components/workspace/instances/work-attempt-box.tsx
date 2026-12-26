"use client";

import { useQuery } from "@tanstack/react-query";
import { Info, TriangleAlert, Square } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { usePersonName } from "@/components/workspace/person-name";
import { synthURL } from "@/core/agent-instances/addresses";
import {
  workHistory,
  type WorkRecord,
  type WorkStopCommand,
} from "@/core/agent-instances/api";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { filesFull, type RefusalReader } from "@/core/agent-instances/refusals";
import { stopWorkAttempt } from "@/core/agent-instances/stop-work";
import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import {
  workAttemptLabel,
  workStopCause,
} from "@/core/agent-instances/work-presentation";
import { readWorkRun } from "@/core/agent-instances/work-run";
import { useAuth } from "@/core/auth/AuthProvider";
import { useBranding } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { taskPageTranslations } from "@/core/i18n/locales/task-page";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import { pathOfThread } from "@/core/threads/utils";

import { ProviderSupportLink } from "./execution-notice";
import { StopDialog } from "./stop-dialog";
import { useStopTold } from "./stop-told";
import { WorkSources } from "./work-sources";

/** The time of a task that ended without a result, as its page tells it. */
export interface TimeOfTask {
  state: "error" | "time_limit" | "no_report" | "paused";
  /** When it did not finish. */
  lead: string;
  /** How long it was allowed to take. */
  limit?: string;
  again?: string;
}

export interface WorkAttemptBoxProps {
  ofTask?: TimeOfTask | null;
  instance: SynthDetail;
  reader: RefusalReader;
  /** Whoever has the task in hand, where that need not be the synth's owner. */
  holder?: RefusalReader;
  record: WorkRecord;
  manager: boolean;
  collaborate: boolean;
  canStop: boolean;
  canResume: boolean;
  disabled: boolean;
  queryKey: unknown[];
  changed: () => void;
  activation?: React.ReactNode;
  recovery?: React.ReactNode;
  readAnswer?: boolean;
  uncertainEnding?: boolean;
}
export function WorkAttemptBox(props: WorkAttemptBoxProps) {
  const { user } = useAuth();
  return (
    <AttemptBox
      key={JSON.stringify([
        user?.id,
        user?.system_role,
        user?.permissions,
        props.instance.id,
        props.instance.access,
        props.record.id,
        props.canStop,
        props.manager,
        props.collaborate,
      ])}
      {...props}
    />
  );
}

export function WorkContainedNotice({
  reason,
  instance,
}: {
  reason: string;
  instance: Pick<SynthDetail, "name">;
}) {
  const { t } = useI18n();
  const { user } = useAuth();
  const branding = useBranding();
  const copy = t.agentWork.contained;
  const name = instance.name;
  const provider = branding.providerLabel;
  const support = provider ?? t.agentInstances.administratorSupport;
  let sentence: string;
  switch (reason) {
    case "container-absent":
      sentence = copy.containerAbsent(name);
      break;
    case "run-orphaned":
      sentence = copy.runOrphaned(name);
      break;
    case "run-never-started":
      sentence = copy.runNeverStarted(name);
      break;
    case "start-failed":
      sentence = copy.startFailed(name, support);
      break;
    case "outcome-uncertain":
      sentence = copy.outcomeUncertain(name);
      break;
    case "idle":
      sentence = copy.idle(name);
      break;
    case "lifecycle":
      sentence = copy.lifecycle(name);
      break;
    case "storage-recovery":
      sentence = copy.storageRecovery(name);
      break;
    case "operator":
      sentence = copy.operator(name, provider);
      break;
    case "host-replaced":
      sentence = copy.hostReplaced(name);
      break;
    default:
      sentence = copy.unknown(name);
  }
  return (
    <div>
      <p>{sentence}</p>
      {[
        "container-absent",
        "run-orphaned",
        "outcome-uncertain",
        "idle",
        "lifecycle",
        "operator",
      ].includes(reason) && <p>{copy.kept}</p>}
      {reason === "start-failed" && user?.system_role === "admin" && (
        <ProviderSupportLink
          provider={branding.providerName}
          supportURL={branding.supportURL}
        />
      )}
    </div>
  );
}

function AttemptBox({
  ofTask,
  instance,
  reader,
  holder = reader,
  record,
  manager,
  collaborate,
  canStop,
  canResume,
  disabled,
  queryKey,
  changed,
  activation,
  recovery,
  readAnswer,
  uncertainEnding,
}: WorkAttemptBoxProps) {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const copy = t.agentWork;
  const pages = assignmentPagesTranslations(locale);
  const branding = useBranding();
  const support =
    branding.providerLabel ?? t.agentInstances.administratorSupport;
  const capture = useSpaceActionSignal();
  const busyRef = useRef(false);
  const [busy, setBusy] = useState(false);
  const [confirmation, setConfirmation] = useState<WorkRecord | null>(null);
  const [stopped, setStopped] = useState<string>();
  const stopButton = useRef<HTMLButtonElement>(null);
  const status = useRef<HTMLElement>(null);
  const attempt = record.attempt;
  /** The server took the stop of this work. */
  const accepted = !!attempt && stopped === attempt.id;
  const startingOrRunning =
    attempt?.status === "starting" || attempt?.status === "running";
  const told = useStopTold<{ record: WorkRecord; command: WorkStopCommand }>(
    instance.name,
    {
      of: record.id,
      attempt: attempt?.id,
      over: !startingOrRunning && attempt?.status !== "stopping",
    },
    { busy },
  );
  const retry = told.said?.again;
  const starter = usePersonName(attempt?.requester_id ?? "", true);
  const ended = useQuery({
    queryKey: [
      ...queryKey,
      "attempt-ending",
      record.id,
      attempt?.id,
      attempt?.thread_id,
      attempt?.run_id,
    ],
    queryFn: ({ signal }) =>
      readWorkRun(attempt!.thread_id!, attempt!.run_id!, signal),
    enabled:
      attempt?.status === "failed" &&
      !attempt.contained &&
      !!attempt.thread_id &&
      !!attempt.run_id &&
      hasCeiling(user?.permissions, "runs:read"),
    retry: false,
    refetchInterval: (query) => (query.state.status === "error" ? 3000 : false),
    gcTime: 0,
    staleTime: 0,
    refetchOnWindowFocus: false,
  });
  const history = useQuery({
    queryKey: [...queryKey, "stop-cause", record.id, attempt?.id],
    queryFn: ({ signal }) => workHistory(instance.id, record.id, 0, signal),
    enabled: attempt?.status === "cancelled",
    retry: false,
    refetchInterval: (query) => (query.state.status === "error" ? 3000 : false),
    gcTime: 0,
    staleTime: 0,
    refetchOnWindowFocus: false,
  });
  const cause = workStopCause(attempt?.id ?? "", history.data?.events ?? []);
  const actor = usePersonName("actor" in cause ? cause.actor : "", true);
  const reason =
    attempt?.stop_reason ??
    ended.data?.stop_reason ??
    (attempt?.did_not_start ? "busy" : null);
  const label = uncertainEnding
    ? "succeeded"
    : workAttemptLabel(record, reason);
  async function stop(value: WorkRecord, command?: WorkStopCommand) {
    if (busyRef.current || disabled || accepted) return;
    busyRef.current = true;
    setBusy(true);
    told.clear();
    const signal = capture();
    const target = value.attempt?.id;
    try {
      const result = await stopWorkAttempt(instance.id, value, {
        signal,
        retry: command,
      });
      if (signal.aborted) return;
      if (result.kind === "stopping") setStopped(target);
      else if (result.kind === "nothing") told.nothing(target);
      else
        told.failed(target, {
          again: result.retry && {
            record: result.record,
            command: result.retry,
          },
        });
      setConfirmation(null);
      changed();
    } catch {
      if (!signal.aborted)
        told.failed(target, { again: command && { record: value, command } });
    } finally {
      busyRef.current = false;
      if (!signal.aborted) setBusy(false);
    }
  }
  if (!attempt || !label) return activation ?? null;
  const name = instance.name;
  const gap = locale === "zh-CN" ? "" : " ";
  const stopping = label === "stopping" || (accepted && startingOrRunning);
  const started = attempt.started_at ? new Date(attempt.started_at) : null;
  const startedTime =
    started && Number.isFinite(started.getTime())
      ? new Intl.DateTimeFormat(locale, { timeStyle: "short" }).format(started)
      : null;
  const stopAllowed =
    canStop &&
    hasCeiling(user?.permissions, "runs:cancel") &&
    (record.mine !== undefined
      ? manager || (collaborate && isOwner(instance))
      : (manager && isOwner(instance)) ||
        (collaborate && attempt.requester_id === user?.id));
  const filesFirst =
    attempt.contained &&
    ["outcome-uncertain", "storage-recovery", "host-replaced"].includes(
      attempt.contained.reason,
    );
  const files =
    label === "contained" && !attempt.candidate ? (
      <Link
        data-theme-part="plain"
        className="control-target bg-card flex w-full items-center justify-center rounded-lg border px-3"
        href={synthURL(instance.id, { tab: "files" })}
      >
        {pages.openFiles}
      </Link>
    ) : null;
  let ending: React.ReactNode = null;
  // Nothing more exact is known than that something went wrong.
  let unexplained = !canResume;
  if (!attempt.contained && label === "cancelled") {
    if (cause.kind === "cancel") ending = copy.stoppedByWithdraw(actor ?? "…");
    else if (canResume && cause.kind === "stop") {
      const at = new Date(cause.at);
      const time = at.toLocaleTimeString(locale, { timeStyle: "short" });
      ending =
        at.toDateString() === new Date().toDateString()
          ? copy.stopped(actor ?? "…", time)
          : pages.stoppedOn(
              actor ?? "…",
              time,
              at.toLocaleDateString(locale, { month: "short", day: "numeric" }),
            );
    } else if (canResume) {
      ending =
        cause.kind === "edit"
          ? copy.stoppedByEdit(actor ?? "…")
          : cause.kind === "service"
            ? copy.stoppedByService(name)
            : copy.stoppedPlain;
    }
  } else if (!attempt.contained && attempt.status === "failed" && canResume) {
    const action = copy.resume;
    switch (reason) {
      case "busy":
        ending = copy.attempt.busy(name, action);
        break;
      case "run-limit":
        ending = copy.attempt.runLimit(name, action);
        break;
      case "restarting":
        ending = copy.attempt.restarting(name, action);
        break;
      case "starting-elsewhere":
        ending = copy.attempt.startingElsewhere(name, action);
        break;
      case "start-failed":
        ending = (
          <>
            <p>{copy.attempt.startFailed(name, action, support)}</p>
            {user?.system_role === "admin" && (
              <ProviderSupportLink
                provider={branding.providerName}
                supportURL={branding.supportURL}
              />
            )}
          </>
        );
        break;
      case "files-full":
        ending = filesFull(t, reader);
        break;
      case "storage-busy":
        ending = t.agentInstances.filesBusy(name);
        break;
      case "recursion_capped":
        // `manager` is who may edit the assignment.
        ending = copy.attempt.stepLimit(name, action, manager);
        break;
      default:
        unexplained = true;
        ending = (
          <>
            <p>{copy.attemptFailed(name, support)}</p>
            {user?.system_role === "admin" && (
              <ProviderSupportLink
                provider={branding.providerName}
                supportURL={branding.supportURL}
              />
            )}
          </>
        );
    }
  }
  const time =
    ["failed", "notStarted", "noResult", "contained"].includes(label) && ofTask
      ? ofTask
      : null;
  const page = taskPageTranslations(locale);
  const lines =
    time?.state === "time_limit"
      ? [
          page.tooLong,
          [
            time.limit && page.limit(name, time.limit),
            holder.isOwner && page.less,
          ]
            .filter(Boolean)
            .join(gap),
        ]
      : time?.state === "paused"
        ? page.interrupted(name)
        : time?.state === "error" && !attempt.contained && unexplained
          ? page.error(name)
          : null;
  return (
    <section
      aria-label={copy.execution(name)}
      className={`relative space-y-3 rounded-xl p-4 pl-11 wrap-anywhere ${label === "failed" || time?.state === "error" || time?.state === "time_limit" ? "bg-destructive/10" : attempt.contained || label === "notStarted" || label === "noResult" || label === "uncertain" ? "bg-amber-500/10" : "bg-accent"}`}
      ref={status}
      tabIndex={-1}
    >
      {attempt.contained ||
      label === "failed" ||
      label === "notStarted" ||
      label === "noResult" ||
      label === "uncertain" ? (
        <TriangleAlert aria-hidden className="absolute top-4 left-4 size-5" />
      ) : (
        <Info
          aria-hidden
          className="text-primary absolute top-4 left-4 size-5"
        />
      )}
      {time && <p>{[time.lead, lines?.[0]].filter(Boolean).join(gap)}</p>}
      {lines ? null : attempt.contained &&
        attempt.candidate &&
        !record.outcome ? (
        <p>
          {copy.contained.containerAbsent(name)} {copy.contained.candidate}
        </p>
      ) : (
        attempt.contained && (
          <WorkContainedNotice
            reason={attempt.contained.reason}
            instance={instance}
          />
        )
      )}
      {startingOrRunning && !stopping && (
        <p>
          {pages.working(name)}
          {startedTime &&
            ` ${attempt.by_schedule ? pages.startedBySchedule(startedTime) : pages.startedAt(startedTime, starter ?? "…")}`}
          {readAnswer && " " + pages.readAnswer}
        </p>
      )}
      {stopping && <p role="status">{copy.stopPending(name)}</p>}
      {label === "uncertain" && <p>{pages.uncertain(name)}</p>}
      {recovery}
      {ending && !lines && <div>{ending}</div>}
      {uncertainEnding && <p>{pages.notRunning(name)}</p>}
      {label === "noResult" &&
        record.status === "open" &&
        !record.human_input_request_id &&
        !lines && (
          <p>
            {holder.isOwner || canResume
              ? copy.endedWithoutReport(name, manager || holder.isOwner)
              : copy.endedWithoutReportReader(name, holder.owner)}
          </p>
        )}
      {time && (lines?.[1] ?? time.again) && (
        <p>{[lines?.[1], time.again].filter(Boolean).join(gap)}</p>
      )}
      {filesFirst && files}
      {activation}
      {!filesFirst && files}
      {(label === "noResult" || uncertainEnding) &&
      !record.human_input_request_id &&
      attempt.conversation_readable &&
      attempt.thread_id ? (
        <Link
          data-theme-part="plain"
          className="control-target bg-card flex w-full items-center justify-center rounded-lg border px-3"
          href={pathOfThread({ thread_id: attempt.thread_id })}
        >
          {pages.openConversation}
        </Link>
      ) : attempt.conversation_readable === false ? (
        <p>{t.synths.work.privateAttempt}</p>
      ) : null}
      {attempt.candidate &&
        !uncertainEnding &&
        !attempt.contained &&
        !record.outcome && (
          <div>
            <p>{copy.candidate}</p>
            <p>{attempt.candidate.statement}</p>
            <WorkSources
              standalone
              sources={attempt.candidate.sources}
              instance={instance}
              reader={reader}
            />
          </div>
        )}
      {stopAllowed && startingOrRunning && !stopping && (
        <Button
          className="w-full"
          variant="outline"
          disabled={disabled || busy || !!retry || accepted}
          ref={stopButton}
          onClick={() => setConfirmation(record)}
        >
          <Square aria-hidden />
          {copy.stop}
        </Button>
      )}
      {told.said && !busy && <p role="status">{told.said.text}</p>}
      {retry && (
        <Button
          disabled={disabled || busy}
          onClick={() => void stop(retry.record, retry.command)}
        >
          {copy.retry}
        </Button>
      )}
      <StopDialog
        open={confirmation !== null}
        text={pages.stopDescription(name)}
        busy={busy}
        disabled={disabled}
        close={() => setConfirmation(null)}
        stop={() => {
          if (confirmation) void stop(confirmation);
        }}
        focusAfter={() =>
          accepted || stopButton.current?.disabled
            ? status.current
            : stopButton.current
        }
      />
    </section>
  );
}

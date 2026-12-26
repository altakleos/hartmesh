import { Info } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { usePersonName } from "@/components/workspace/person-name";
import { synthURL } from "@/core/agent-instances/addresses";
import type { VisibleWorkSource } from "@/core/agent-instances/api";
import type { WorkCapacity, WorkRecord } from "@/core/agent-instances/api";
import type { Refusal } from "@/core/agent-instances/errors";
import {
  filesBlocked,
  type AgentBlock,
} from "@/core/agent-instances/presentation";
import {
  refusedFile,
  filesFull,
  synthRefusal,
  type RefusalReader,
} from "@/core/agent-instances/refusals";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { workActivationBlock } from "@/core/agent-instances/work-presentation";
import { useBranding, useStorage } from "@/core/features";
import { EXECUTION_REASONS } from "@/core/features/api";
import { useSynthTasks } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { taskListsTranslations } from "@/core/i18n/locales/task-lists";

import { ExecutionNotice } from "./execution-notice";

export interface WorkActivationProps {
  instance: SynthDetail;
  reader: RefusalReader;
  record: WorkRecord;
  allowed: boolean;
  statusAction?: "resume" | "activate";
  /** What Resume is called where something else can be resumed beside it. */
  resumeName?: string;
  reasonOnly?: boolean;
  reasonFirst?: boolean;
  pending: boolean;
  unavailable?: AgentBlock | null;
  capacity?: WorkCapacity;
  disabled: boolean;
  activate: () => void;
}
function CapacityLine({ entry }: { entry: WorkCapacity["running"][number] }) {
  const { t, locale } = useI18n();
  const tasks = useSynthTasks();
  const person = usePersonName(entry.requester_id ?? "", true);
  const at = entry.started_at ? new Date(entry.started_at) : null;
  return (
    <li>
      {entry.work_id && entry.objective !== null
        ? t.agentWork.workLimit.which(
            entry.instance_name,
            entry.objective,
            at && Number.isFinite(at.getTime())
              ? new Intl.DateTimeFormat(locale, { timeStyle: "short" }).format(
                  at,
                )
              : "…",
            person ?? "…",
          )
        : tasks
          ? taskListsTranslations(locale).somethingElse(entry.instance_name)
          : t.agentWork.workLimit.starting(entry.instance_name)}
    </li>
  );
}
export function WorkActivationRefusal({
  instance,
  reader,
  refusal,
  onlyKnown,
  action,
  capacity,
  sources,
}: {
  instance: SynthDetail;
  reader: RefusalReader;
  refusal: Refusal;
  onlyKnown?: boolean;
  action: string;
  capacity?: WorkCapacity;
  /** The task's files, as this reader is shown them. */
  sources?: VisibleWorkSource[];
}) {
  const { t } = useI18n();
  const branding = useBranding();
  const storage = useStorage();
  const copy = t.agentWork;
  const name = instance.name;
  let sentence: React.ReactNode =
    synthRefusal(t, refusal.reason, reader, {
      file: refusedFile(sources, instance.home_id),
      extra: refusal.extra,
    }) ?? (onlyKnown ? null : t.agentInstances.operationError);
  switch (refusal.reason) {
    case "busy":
      sentence = copy.attempt.busy(name, action);
      break;
    case "run-limit":
      sentence = copy.attempt.runLimit(name, action);
      break;
    case "restarting":
      sentence = copy.attempt.restarting(name, action);
      break;
    case "files-full":
      sentence = filesFull(t, reader);
      break;
    case "storage-busy":
      sentence = t.agentInstances.filesBusy(name);
      break;
    case "execution-unavailable":
      sentence = (
        <ExecutionNotice
          area="agent"
          name={name}
          reason={
            EXECUTION_REASONS.find(
              (value) => value === refusal.executionReason,
            ) ?? null
          }
          administrator={branding.administrator}
          provider={branding.providerName}
          supportURL={branding.supportURL}
          storageReason={storage?.reason}
        />
      );
      break;
    case "work-limit": {
      const max =
        capacity?.max ??
        (typeof refusal.extra.max === "number" ? refusal.extra.max : 1);
      sentence = (
        <>
          <p>{max === 1 ? copy.workLimit.one : copy.workLimit.many(max)}</p>
          {capacity && (
            <ul>
              {capacity.running.map((entry, index) => (
                <CapacityLine
                  key={`${entry.instance_id}:${index}`}
                  entry={entry}
                />
              ))}
            </ul>
          )}
        </>
      );
    }
  }
  return sentence ? <div role="alert">{sentence}</div> : null;
}
export function activationBlock({
  pending,
  instance,
  record,
  capacity,
  unavailable,
}: Pick<
  WorkActivationProps,
  "pending" | "instance" | "record" | "capacity" | "unavailable"
>) {
  return workActivationBlock({
    pending,
    status: instance.status,
    execution: record.execution_available && !unavailable,
    busy: filesBlocked(instance) || !!instance.home?.files_full,
    reconcile: record.needs_mandate_reconciliation,
    capacity: capacity ?? null,
  });
}
export function WorkActivation({
  instance,
  reader,
  record,
  allowed,
  statusAction,
  resumeName,
  reasonOnly,
  reasonFirst,
  pending,
  unavailable,
  capacity,
  disabled,
  activate,
}: WorkActivationProps) {
  const { t, locale } = useI18n();
  const pages = assignmentPagesTranslations(locale);
  const branding = useBranding();
  const storage = useStorage();
  const copy = t.agentWork;
  const [free, setFree] = useState(false);
  const full = !!capacity && capacity.in_use >= capacity.max;
  const previousFull = useRef(full);
  useEffect(() => {
    if (previousFull.current && !full) setFree(true);
    if (full) setFree(false);
    previousFull.current = full;
  }, [full]);
  const description = useId();
  const blocked = activationBlock({
    pending,
    instance,
    record,
    capacity,
    unavailable,
  });
  const active =
    !!record.attempt &&
    ["starting", "running", "stopping", "uncertain"].includes(
      record.attempt.status,
    );
  if (
    !allowed ||
    active ||
    (!reasonOnly && !["open", "blocked"].includes(record.status))
  )
    return null;
  const name = instance.name;
  if (instance.status !== "active") {
    return (
      <div className={reasonOnly ? "" : "bg-accent space-y-2 rounded-xl p-4"}>
        <p>
          {reader.isOwner
            ? pages.pausedOwner(name)
            : reader.owner === null
              ? pages.ownerless(name)
              : pages.pausedReader(name, reader.owner)}
        </p>
        {reader.isOwner && (
          <Link
            className="control-target text-primary inline-flex items-center underline lg:hidden"
            href={synthURL(instance.id, { tab: "settings" })}
          >
            {pages.openSynth}
          </Link>
        )}
      </div>
    );
  }
  let sentence: React.ReactNode = null;
  switch (blocked) {
    case "pending":
      sentence = t.agentInstances.pending(name);
      break;
    case "execution":
      sentence =
        unavailable?.reason === "operator-hold" ||
        record.execution_reason === "operator-hold" ||
        instance.execution?.reason === "operator-hold" ? (
          `${branding.providerLabel ? pages.heldBy(branding.providerLabel) : pages.held} ${pages.heldAnswers(name)}`
        ) : instance.home?.files_full ? (
          filesFull(t, reader)
        ) : unavailable?.busy || filesBlocked(instance) ? (
          t.agentInstances.filesBusy(name)
        ) : (
          <ExecutionNotice
            area="agent"
            name={name}
            reason={
              unavailable?.reason ??
              record.execution_reason ??
              instance.execution?.reason ??
              null
            }
            administrator={branding.administrator}
            provider={branding.providerName}
            supportURL={branding.supportURL}
            storageReason={storage?.reason}
          />
        );
      break;
    case "reconcile":
      sentence =
        reader.owner === null
          ? copy.reconcileNeededOwnerless(name)
          : copy.reconcileNeeded(name, reader.ownerSubject ?? reader.owner);
      break;
    case "capacity":
      sentence =
        capacity!.max === 1
          ? copy.workLimit.one
          : copy.workLimit.many(capacity!.max);
      break;
  }
  const explanation = (
    <>
      {sentence && <div id={description}>{sentence}</div>}
      {blocked === "capacity" && capacity && (
        <ul>
          {capacity.running.map((entry, index) => (
            <CapacityLine
              key={`${entry.instance_id}:${entry.work_id ?? index}`}
              entry={entry}
            />
          ))}
        </ul>
      )}
    </>
  );
  if (reasonOnly) return explanation;
  const resumes = !!record.attempt || statusAction === "resume";
  return (
    <div
      className={
        record.attempt || statusAction
          ? "space-y-2"
          : "bg-accent relative space-y-3 rounded-xl p-4 pl-11"
      }
    >
      {!statusAction && !record.attempt && (
        <Info
          aria-hidden
          className="text-primary absolute top-4 left-4 size-5"
        />
      )}
      {!statusAction && !record.attempt && <p>{pages.notStarted(name)}</p>}
      {reasonFirst && explanation}
      <Button
        className="w-full aria-disabled:opacity-50"
        disabled={disabled}
        aria-busy={disabled}
        aria-disabled={blocked ? true : undefined}
        aria-describedby={sentence ? description : undefined}
        aria-label={resumes ? resumeName : undefined}
        onClick={() => {
          if (disabled || blocked) return;
          setFree(false);
          activate();
        }}
      >
        {resumes ? copy.resume : copy.activate}
      </Button>
      {!reasonFirst && explanation}
      {!blocked && free && <p role="status">{copy.workLimit.free(name)}</p>}
    </div>
  );
}

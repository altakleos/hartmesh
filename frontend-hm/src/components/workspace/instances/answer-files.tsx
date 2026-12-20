"use client";

import { useQueryClient } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import type { WorkSource } from "@/core/agent-instances/api";
import { readRefusal } from "@/core/agent-instances/errors";
import {
  useAgentFileTransfers,
  type AgentTransfer,
} from "@/core/agent-instances/file-transfers";
import { useBranding } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { assignmentResponses } from "@/core/i18n/locales/assignment-responses";

import { AgentAvailabilityNotice } from "./agent-header";
import { AssignmentFilePicker } from "./assignment-file-picker";
import { FileOperationNotice } from "./file-operation-notice";
import { AgentFileRefusal } from "./file-refusal";
import type { WorkActivationProps } from "./work-activation";

type Attachment = { id: string; source?: WorkSource; transfer?: AgentTransfer };

export function useAnswerFiles({
  instance,
  reader,
  unavailable,
  record,
}: WorkActivationProps) {
  const client = useQueryClient();
  const writable =
    reader.isOwner && instance.status === "active" && !unavailable;
  const queue = useAgentFileTransfers({
    instanceId: instance.id,
    folder: "",
    scope: JSON.stringify([
      instance.id,
      instance.home_id,
      instance.generation,
      record.id,
    ]),
    enabled: writable,
    changed: () =>
      void client.invalidateQueries({ queryKey: ["assignment-file-picker"] }),
  });
  // Keep the original selection order even when uploads finish out of order.
  const [items, setItems] = useState<Array<WorkSource | string>>([]);
  const trigger = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const removed = useRef(false);
  useLayoutEffect(() => {
    if (removed.current) {
      removed.current = false;
      trigger.current?.focus();
    }
  }, [items]);
  const attachments: Attachment[] = [];
  const sources: WorkSource[] = [];
  for (const item of items) {
    const transfer =
      typeof item === "string"
        ? queue.rows.find((row) => row.id === item)
        : undefined;
    const source: WorkSource | undefined =
      typeof item !== "string"
        ? item
        : transfer?.result && instance.home_id
          ? {
              kind: "space_file",
              space_id: instance.home_id,
              path: "library/" + transfer.result.path,
            }
          : undefined;
    if (source) {
      if (sources.some((file) => file.path === source.path)) continue;
      sources.push(source);
    }
    if (source || transfer)
      attachments.push({
        id: typeof item === "string" ? item : item.path,
        source,
        transfer,
      });
  }
  const failed = attachments.find(
    ({ transfer: r }) => r?.status === "failed" && r.check !== "checking",
  );
  function remove(item: Attachment) {
    const keep = attachments.filter((value) => value !== item);
    // Retire duplicate receipts too, so removing a chip cannot reveal a second copy.
    const ids = keep.map((value) => value.id);
    for (const row of queue.rows)
      if (!ids.includes(row.id)) queue.remove(row.id);
    removed.current = true;
    setItems((values) =>
      values.filter((v) => ids.includes(typeof v === "string" ? v : v.path)),
    );
  }
  return {
    attachments,
    sources,
    trigger,
    list,
    remove,
    failed,
    pending: attachments.some((a) => !a.source),
    focusFailure: () =>
      list.current?.querySelector<HTMLElement>("[data-upload-error]")?.focus(),
    clear: () => {
      queue.rows.forEach((row) => queue.remove(row.id));
      setItems([]);
    },
    add: (source: WorkSource) => setItems((values) => [...values, source]),
    choose: (file: File) => {
      if (!writable) return;
      const ids = queue.add([file]);
      setItems((values) => [...values, ...ids]);
    },
    retry: queue.retry,
  };
}

export function AnswerFiles({
  activation,
  files,
  locked,
  waitingForFiles,
  added,
}: {
  activation: WorkActivationProps;
  files: ReturnType<typeof useAnswerFiles>;
  locked: boolean;
  waitingForFiles: boolean;
  added: () => void;
}) {
  const { locale, t } = useI18n();
  const { instance, reader, unavailable } = activation;
  const copy = assignmentResponses(locale);
  const pages = assignmentPagesTranslations(locale);
  const labels = t.agentInstances.files;
  const branding = useBranding();
  const atLimit = files.attachments.length >= 16;
  const limit = useRef<HTMLParagraphElement>(null);
  useLayoutEffect(() => {
    if (!atLimit) return;
    const frame = requestAnimationFrame(() => limit.current?.focus());
    return () => cancelAnimationFrame(frame);
  }, [atLimit]);
  const paused = copy.pausedFiles(instance.name, reader.isOwner);
  const reason =
    instance.status !== "active" ? (
      paused
    ) : unavailable?.reason === "operator-hold" ? (
      t.agentInstances.unavailable.agentsPaused(branding.providerLabel)
    ) : unavailable ? (
      <AgentAvailabilityNotice
        sentenceOnly
        instance={instance}
        block={unavailable}
      />
    ) : null;
  return (
    <>
      {!!files.attachments.length && (
        <ul
          ref={files.list}
          aria-label={copy.files}
          className="min-w-0 space-y-2"
        >
          {files.attachments.map((item) => {
            const { source, transfer: row } = item;
            const name = source?.path.split("/").at(-1) ?? row!.file.name;
            const remove = (
              <Button
                type="button"
                disabled={
                  locked && !(waitingForFiles && row?.status === "uploading")
                }
                variant="ghost"
                className="shrink-0"
                aria-label={pages.removeFile(name)}
                onClick={() => files.remove(item)}
              >
                <X aria-hidden />
              </Button>
            );
            if (source)
              return (
                <li
                  data-theme-part="chip"
                  key={item.id}
                  className="bg-muted flex w-fit max-w-full items-center gap-1 rounded-lg border pr-1 pl-2 text-sm"
                >
                  <span className="min-w-0 wrap-anywhere">{name}</span>
                  {remove}
                  {row && (
                    <span className="sr-only" role="status">
                      {name !== row.file.name
                        ? labels.savedAs(name)
                        : labels.saved(instance.name)}
                    </span>
                  )}
                </li>
              );
            if (!row) return null;
            const failed = row.status === "failed" && row.check !== "checking";
            const retry = () => files.retry(row.id);
            return (
              <li
                key={item.id}
                tabIndex={-1}
                data-theme-part={failed ? undefined : "chip"}
                data-upload-error={failed || undefined}
                className="data-[upload-error]:bg-destructive/10 flex w-full min-w-0 items-start gap-2 rounded-xl border p-2 text-sm wrap-anywhere"
              >
                <div className="min-w-0 flex-1 space-y-2">
                  <p className="font-medium">{name}</p>
                  {row.status === "uploading" ? (
                    <p>{labels.uploading(Math.round(row.percentage))}</p>
                  ) : row.check ? (
                    <FileOperationNotice
                      state={row.check}
                      file={name}
                      check={retry}
                    />
                  ) : readRefusal(row.error)?.reason === "synth-paused" ? (
                    <p role="alert">{paused}</p>
                  ) : (
                    <AgentFileRefusal
                      reader={reader}
                      file={name}
                      error={row.error}
                    />
                  )}
                  {failed && row.retryable && (
                    <Button
                      type="button"
                      variant="outline"
                      disabled={!!reason || locked}
                      onClick={retry}
                    >
                      {t.agentInstances.retry}
                    </Button>
                  )}
                </div>
                {remove}
              </li>
            );
          })}
        </ul>
      )}
      {atLimit && (
        <p ref={limit} tabIndex={-1} role="status">
          {copy.fileLimit}
        </p>
      )}
      {!locked && !atLimit && (
        <AssignmentFilePicker
          instance={instance}
          selected={files.sources}
          add={(source) => {
            files.add(source);
            added();
          }}
          device={{
            reason,
            trigger: files.trigger,
            choose: (file) => {
              files.choose(file);
              added();
            },
          }}
        />
      )}
    </>
  );
}

import { useQueryClient } from "@tanstack/react-query";
import { useLayoutEffect, useRef, useState } from "react";

import * as api from "@/core/agent-instances/api";
import {
  synthRefusal,
  type RefusalReader,
} from "@/core/agent-instances/refusals";
import { respond, type InputRequest, type Reply } from "@/core/attention/api";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

export type Act = "answer" | "cannot" | "decide" | "accept" | "changes";
export type Submission = { act: Act; resume: boolean } & (
  | { id: string; reply: Reply }
  | { command: api.WorkCommand }
);
export function useSubmission(
  record: api.WorkRecord,
  request: InputRequest | undefined,
  queryKey: unknown[],
  reader: RefusalReader,
  activate: (record: api.WorkRecord) => Promise<void>,
  hold: (locked: boolean) => void,
) {
  const { t, locale } = useI18n();
  const pages = assignmentPagesTranslations(locale);
  const capture = useSpaceActionSignal();
  const client = useQueryClient();
  const lock = useRef(false);
  const [sending, setSending] = useState<Submission>();
  const [retry, setRetry] = useState<Submission>();
  const [failure, setFailure] = useState("");
  const [stale, setStale] = useState(false);
  const [legacyAnswered, setLegacyAnswered] = useState<string>();
  const [changeRequest, setChangeRequest] = useState<{
    work: string;
    revision: number;
    note: string;
  }>();
  const [missedStart, setMissedStart] = useState<{
    question: string;
    attempt?: string;
  }>();
  const [combined, setCombined] = useState<Act>();
  const [target, focus] = useState("");
  const previous = useRef(request);
  const savedHere = useRef<string | undefined>(undefined);
  useLayoutEffect(() => {
    const last = previous.current;
    previous.current = request;
    if (
      last?.state === "pending" &&
      last.id === request?.id &&
      request.state === "answered" &&
      reader.isOwner &&
      savedHere.current !== request.id
    ) {
      setStale(true);
      // Move focus only when removing the form left it stranded.
      if (document.activeElement === document.body)
        focus("[data-stale-assignment]");
    }
  }, [request, reader.isOwner]);
  useLayoutEffect(() => {
    if (!target || sending) return;
    const node = document.querySelector<HTMLElement>(target);
    if (node) {
      node.focus();
      focus("");
    }
  }, [target, sending, request]);
  async function submit(action: Submission, clear: () => void) {
    if (lock.current) return;
    lock.current = true;
    hold(true);
    const signal = capture();
    setSending(action);
    setMissedStart(undefined);
    setFailure("");
    setStale(false);
    const key = [...queryKey, "record", record.id];
    let saved = false;
    try {
      let current: api.WorkRecord;
      if ("reply" in action) {
        const updated = await respond(action.id, action.reply, signal);
        if (signal.aborted) return;
        saved = true;
        if (action.act === "answer") savedHere.current = action.id;
        clear();
        client.setQueryData(
          [...queryKey, "assignment-question", action.id],
          updated,
        );
        try {
          current = await api.getWork(record.instance_id, record.id, signal);
        } catch (error) {
          if (!signal.aborted && action.resume && action.act === "answer")
            setMissedStart({
              question: action.id,
              attempt: record.attempt?.id,
            });
          throw error;
        }
      } else {
        current = await api.commandWork(
          record.instance_id,
          record.id,
          action.command,
          signal,
        );
        if (signal.aborted) return;
        saved = true;
        clear();
        if (action.act === "changes" && action.command.note)
          setChangeRequest({
            work: current.id,
            revision: current.revision,
            note: action.command.note,
          });
        if (action.act === "answer") setLegacyAnswered(record.blocker?.id);
      }
      if (signal.aborted) return;
      client.setQueryData(key, current);
      if (action.resume) {
        setCombined(action.act);
        await activate(current);
      }
      if (signal.aborted) return;
      void client.invalidateQueries({ queryKey: ["attention"] });
      void client.invalidateQueries({ queryKey });
      focus("[data-assignment-status]");
    } catch (error) {
      if (signal.aborted) return;
      if (saved) {
        void client.invalidateQueries({ queryKey: ["attention"] });
        await client.invalidateQueries({ queryKey });
        focus("[data-assignment-status]");
      } else if (
        error instanceof api.InstanceApiError &&
        error.status >= 400 &&
        error.status < 500
      ) {
        setRetry(undefined);
        hold(false);
        if (
          error.status === 409 &&
          (!error.reason ||
            error.reason === "work-changed" ||
            error.reason === "conflict")
        ) {
          void client.invalidateQueries({ queryKey: ["attention"] });
          await client.invalidateQueries({ queryKey });
          const latest = client.getQueryData<api.WorkRecord>(key);
          if (
            request &&
            action.act === "answer" &&
            latest?.human_input_request_id &&
            latest.human_input_request_id !== request.id
          ) {
            focus("[data-question-changed]");
          } else {
            if (
              action.act === "decide" &&
              latest?.attempt &&
              ["starting", "running", "uncertain", "stopping"].includes(
                latest.attempt.status,
              )
            ) {
              focus("[data-assignment-status]");
              return;
            }
            setStale(true);
            focus("[data-stale-assignment]");
          }
        } else {
          const file =
            typeof error.extra.path === "string"
              ? (error.extra.path.split("/").at(-1) ?? "")
              : "";
          setFailure(
            synthRefusal(t, error.reason, reader, {
              file,
              extra: error.extra,
            }) ?? t.agentInstances.operationError,
          );
          focus("[data-save-notice]");
        }
      } else {
        setRetry(action);
        focus("[data-save-notice]");
      }
    } finally {
      if (saved) {
        setRetry(undefined);
        hold(false);
      }
      setSending(undefined);
      lock.current = false;
    }
  }
  return {
    sending,
    retry,
    submit,
    combined,
    missedStart:
      !!missedStart &&
      request?.id === missedStart.question &&
      record.attempt?.id === missedStart.attempt,
    changeNote:
      changeRequest?.work === record.id &&
      changeRequest.revision === record.revision
        ? changeRequest.note
        : undefined,
    answeredHere: !!request && savedHere.current === request.id,
    legacyAnswered,
    failure,
    stale: stale ? pages.stale : null,
  };
}

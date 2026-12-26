import { useQueryClient } from "@tanstack/react-query";
import { useLayoutEffect, useRef, useState } from "react";

import { useTold, type Page } from "@/core/acts/told";
import * as api from "@/core/agent-instances/api";
import {
  synthRefusal,
  type RefusalReader,
} from "@/core/agent-instances/refusals";
import {
  respond,
  type Handed,
  type InputRequest,
  type Reply,
} from "@/core/attention/api";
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
  /** Whether the reader can answer, and so is told of an answer from elsewhere. */
  answers: boolean,
) {
  const { t, locale } = useI18n();
  const pages = assignmentPagesTranslations(locale);
  const capture = useSpaceActionSignal();
  const client = useQueryClient();
  const lock = useRef(false);
  const [sending, setSending] = useState<Submission>();
  const [retry, setRetry] = useState<Submission>();
  const about = request?.id ?? record.id;
  const refusal = useTold<string, Page>(
    {
      of: about,
      stands: JSON.stringify([
        record.status,
        record.attempt?.id,
        record.attempt?.status,
        request?.state,
      ]),
    },
    { busy: !!sending },
  );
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
  // Somebody it is not in the hands of: the server resumes it, not the page.
  const handsOver = record.mine === null;
  const [kept, setKept] = useState<{
    work: string;
    revision: number;
    waitsFor: string | null;
  }>();
  const [faster, setFaster] = useState<{ by: string | null }>();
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
      answers &&
      savedHere.current !== request.id
    ) {
      setStale(true);
      // Move focus only when removing the form left it stranded.
      if (document.activeElement === document.body)
        focus("[data-stale-assignment]");
    }
  }, [request, answers]);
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
    refusal.tell(null);
    setStale(false);
    setKept(undefined);
    setFaster(undefined);
    const key = [...queryKey, "record", record.id];
    let saved = false;
    try {
      let current: api.WorkRecord;
      let handed: Handed;
      if ("reply" in action) {
        const updated = await respond(action.id, action.reply, signal);
        if (signal.aborted) return;
        saved = true;
        handed = updated;
        if (action.act === "answer") savedHere.current = action.id;
        clear();
        client.setQueryData(
          [...queryKey, "assignment-question", action.id],
          updated,
        );
        try {
          current = await api.getWork(record.instance_id, record.id, signal);
        } catch (error) {
          if (
            !signal.aborted &&
            !handsOver &&
            action.resume &&
            action.act === "answer"
          )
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
        handed = current;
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
      if (handsOver) {
        if (handed.started === false)
          setKept({
            work: current.id,
            revision: current.revision,
            waitsFor: handed.waits_for ?? null,
          });
      } else if (action.resume) {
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
        if (error.status === 409 && error.reason === "already-answered") {
          const { answered_by: by } = error.extra;
          void client.invalidateQueries({ queryKey: ["attention"] });
          await client.invalidateQueries({ queryKey });
          setFaster({ by: typeof by === "string" ? by : null });
          setStale(true);
          focus("[data-stale-assignment]");
        } else if (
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
          // It is closed by now, or no longer in the reader's hands.
          if (
            record.mine !== undefined &&
            (error.status === 404 || error.reason === "not-giver")
          )
            void client.invalidateQueries({ queryKey });
          if (error.reason === "task-withdrawn")
            void client.invalidateQueries({ queryKey: ["synth-tasks"] });
          const file =
            typeof error.extra.path === "string"
              ? (error.extra.path.split("/").at(-1) ?? "")
              : "";
          refusal.tell({
            of: about,
            lost: false,
            // The form goes with the question once it is answered.
            wished: () => false,
            said:
              synthRefusal(t, error.reason, reader, {
                file,
                extra: error.extra,
              }) ?? t.agentInstances.operationError,
          });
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
    failure: refusal.said,
    stale: stale ? pages.stale : null,
    /** Who answered before this answer came; null where that is not known. */
    faster,
    /** Who can resume it after this answer; null where nobody can. */
    waitsFor:
      kept?.work === record.id && kept.revision === record.revision
        ? kept.waitsFor
        : undefined,
  };
}

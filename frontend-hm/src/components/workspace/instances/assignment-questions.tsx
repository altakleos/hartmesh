"use client";

import { useQuery } from "@tanstack/react-query";
import { useId } from "react";

import { Button } from "@/components/ui/button";
import { ActorName } from "@/components/workspace/actor-name";
import {
  workHistory,
  type WorkEvent,
  type WorkRecord,
} from "@/core/agent-instances/api";
import { assignmentTime } from "@/core/agent-instances/dates";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import type { SynthDetail } from "@/core/agent-instances/synths";
import {
  getInput,
  getResponses,
  listInput,
  type InputRequest,
  type InputResponse,
} from "@/core/attention/api";
import { readAccessible } from "@/core/attention/read";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { assignmentResponses } from "@/core/i18n/locales/assignment-responses";

import { WorkSources } from "./work-sources";

export function useAssignmentQuestion(
  queryKey: unknown[],
  requestId?: string | null,
) {
  return useQuery({
    queryKey: [...queryKey, "assignment-question", requestId],
    queryFn: ({ signal }) => readAccessible(getInput(requestId!, signal)),
    enabled: !!requestId,
    placeholderData: (previous) => (requestId ? previous : undefined),
    retry: false,
    gcTime: 0,
    refetchInterval: 3000,
  });
}

export function AssignmentQuestion({
  instance,
  reader,
  query,
  request,
  children,
  legacy,
  answers,
  only,
}: {
  /** The reader can answer it, and a decision's choices stand in the form. */
  answers: boolean;
  /** Who alone can answer it, where that is somebody else. */
  only: string | null;
  request?: InputRequest;
  children: React.ReactNode;
  legacy?: WorkRecord["blocker"];
  instance: SynthDetail;
  reader: RefusalReader;
  query: ReturnType<typeof useAssignmentQuestion>;
}) {
  const { t, locale } = useI18n();
  const copy = assignmentPagesTranslations(locale);
  const heading = useId();

  if (request?.purpose === "review") return null;
  const decision = (request?.purpose ?? legacy?.kind) === "decision";
  return (
    <section
      data-theme-part="card"
      aria-labelledby={heading}
      className="border-input bg-card space-y-3 rounded-xl border p-3 wrap-anywhere"
    >
      <h2 id={heading} className="text-muted-foreground text-sm font-semibold">
        {decision
          ? copy.decisionBy(instance.name)
          : copy.askedBy(instance.name)}
      </h2>
      {legacy ? (
        <h3 className="text-lg leading-snug font-semibold">
          {legacy.question}
        </h3>
      ) : query.isPending ? (
        <p role="status">{t.common.loading}</p>
      ) : (query.isError || query.data === null) && !request ? (
        <div className="space-y-2">
          <p role="alert">{copy.questionLoadFailed}</p>
          <Button variant="outline" onClick={() => void query.refetch()}>
            {copy.retry}
          </Button>
        </div>
      ) : request ? (
        <>
          <h3 className="-mt-2 text-lg leading-snug font-semibold whitespace-pre-wrap">
            {request.question}
          </h3>
          {request.reason && (
            <div>
              <h4 className="text-muted-foreground text-sm font-semibold">
                {copy.reason}
              </h4>
              <p className="whitespace-pre-wrap">{request.reason}</p>
            </div>
          )}
          {request.expected_response && (
            <div>
              <h4 className="text-muted-foreground text-sm font-semibold">
                {copy.expected}
              </h4>
              <p className="whitespace-pre-wrap">{request.expected_response}</p>
            </div>
          )}
          {decision && !answers && request.choices.length > 0 && (
            <ul className="list-disc space-y-1 ps-5">
              {request.choices.map((choice, index) => (
                <li key={index}>{choice}</li>
              ))}
            </ul>
          )}
          <WorkSources
            sources={request.sources}
            instance={instance}
            reader={reader}
          />
        </>
      ) : null}
      {children}
      {only !== null && (
        <p className="text-muted-foreground">
          {decision ? copy.onlyDecide(only) : copy.onlyAnswer(only)}
        </p>
      )}
    </section>
  );
}

async function closedQuestions(work: string, signal: AbortSignal) {
  const closed: InputRequest[] = [];
  for (let offset = 0; ; offset += 50) {
    const page = await listInput("all", offset, work, signal);
    closed.push(
      ...page.requests.filter(
        (request) => request.state === "closed" && request.purpose !== "review",
      ),
    );
    if (!page.has_more) return closed;
  }
}

export async function questionResponses(request: string, signal: AbortSignal) {
  const responses: InputResponse[] = [];
  for (let offset = 0; ; offset += 100) {
    const page = await getResponses(request, offset, signal);
    responses.push(...page.responses);
    if (!page.has_more) return responses;
  }
}

export function AssignmentQuestionsHistory({
  instance,
  reader,
  work,
  revision,
  decisions,
  queryKey,
}: {
  instance: SynthDetail;
  reader: RefusalReader;
  work: string;
  revision: number;
  decisions: WorkEvent[];
  queryKey: unknown[];
}) {
  const { t, locale } = useI18n();
  const copy = assignmentPagesTranslations(locale);
  const heading = useId();
  const history = useQuery({
    queryKey: [...queryKey, "assignment-questions", work, revision],
    queryFn: ({ signal }) => closedQuestions(work, signal),
    retry: false,
    gcTime: 0,
  });
  const byQuestion = new Map<string, WorkEvent>();
  for (const event of decisions) {
    if (event.action === "decide" && event.record.blocker)
      byQuestion.set(event.record.blocker.id, event);
  }
  const missing =
    history.data
      ?.filter(
        (request) =>
          request.purpose === "decision" &&
          !byQuestion.has(request.basis_id) &&
          (!request.closed_reason || request.closed_reason === "resolved"),
      )
      .map((request) => request.basis_id) ?? [];
  const older = useQuery({
    queryKey: [...queryKey, "earlier-decisions", work, revision, missing],
    enabled: missing.length > 0 && decisions.length === 50,
    gcTime: 0,
    queryFn: async ({ signal }) => {
      const needed = new Set(missing);
      const found: WorkEvent[] = [];
      for (let offset = 50; needed.size; offset += 50) {
        const { events } = await workHistory(instance.id, work, offset, signal);
        for (const event of events)
          if (
            event.action === "decide" &&
            event.record.blocker &&
            needed.delete(event.record.blocker.id)
          )
            found.push(event);
        if (events.length < 50) break;
      }
      return found;
    },
    retry: false,
  });
  for (const event of older.data ?? [])
    if (event.record.blocker) byQuestion.set(event.record.blocker.id, event);
  if (history.data?.length === 0) return null;
  return (
    <section aria-labelledby={heading} className="space-y-3 wrap-anywhere">
      <h2 id={heading} className="font-semibold">
        {copy.questionHistory}
      </h2>
      {history.isPending && <p role="status">{t.common.loading}</p>}
      {(history.isError || older.isError) && (
        <div className="space-y-2">
          <p role="alert">{copy.questionsLoadFailed}</p>
          <Button
            variant="outline"
            onClick={() => void (history.isError ? history : older).refetch()}
          >
            {copy.retry}
          </Button>
        </div>
      )}
      {history.data?.map((request) => (
        <ClosedQuestion
          decision={
            request.purpose === "decision"
              ? byQuestion.get(request.basis_id)
              : undefined
          }
          key={request.id}
          request={request}
          queryKey={queryKey}
          instance={instance}
          reader={reader}
        />
      ))}
    </section>
  );
}

function ClosedQuestion({
  decision,
  request,
  queryKey,
  instance,
  reader,
}: {
  request: InputRequest;
  decision?: WorkEvent;
  queryKey: unknown[];
  instance: SynthDetail;
  reader: RefusalReader;
}) {
  const { t, locale } = useI18n();
  const copy = assignmentPagesTranslations(locale);
  const responses = useQuery({
    queryKey: [
      ...queryKey,
      "assignment-responses",
      request.id,
      request.revision,
    ],
    queryFn: ({ signal }) => questionResponses(request.id, signal),
    retry: false,
    gcTime: 0,
  });
  return (
    <article
      data-theme-part="card"
      className="border-border bg-card space-y-2 rounded-lg border p-4 wrap-anywhere"
    >
      <p className="text-muted-foreground">
        {request.purpose === "decision" ? copy.decision : copy.question} ·{" "}
        <time dateTime={request.updated_at}>
          {assignmentTime(request.updated_at, locale)}
        </time>
      </p>
      <h3 className="-mt-2 text-lg leading-snug font-semibold whitespace-pre-wrap">
        {request.question}
      </h3>
      {responses.isPending && <p role="status">{t.common.loading}</p>}
      {responses.isError && (
        <div className="space-y-2">
          <p role="alert">{copy.questionsLoadFailed}</p>
          <Button variant="outline" onClick={() => void responses.refetch()}>
            {copy.retry}
          </Button>
        </div>
      )}
      {responses.data?.map((reply) => (
        <div key={reply.id} className="space-y-1">
          {reply.disposition === "cannot_provide" && (
            <p className="font-semibold">{assignmentResponses(locale).cant}</p>
          )}
          {reply.choice && (
            <p className="whitespace-pre-wrap">{reply.choice}</p>
          )}
          {reply.text && <p className="whitespace-pre-wrap">{reply.text}</p>}
          <p className="text-muted-foreground">
            <ActorName id={reply.actor_id} instance={instance} />
          </p>
          <WorkSources
            sources={reply.sources}
            instance={instance}
            reader={reader}
          />
        </div>
      ))}
      {decision?.note && (
        <div className="space-y-1">
          <p className="whitespace-pre-wrap">{decision.note}</p>
          <p className="text-muted-foreground">
            <ActorName id={decision.actor_id} instance={instance} />
          </p>
        </div>
      )}
    </article>
  );
}

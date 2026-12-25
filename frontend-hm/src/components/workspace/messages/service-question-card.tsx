"use client";

import { focusManager, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2Icon } from "lucide-react";
import {
  useCallback,
  useEffect,
  useEffectEvent,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { Button } from "@/components/ui/button";
import { ServiceTile } from "@/components/workspace/connections/parts";
import { InstanceApiError } from "@/core/agent-instances/api";
import { useAuth } from "@/core/auth/AuthProvider";
import { loadServiceQuestion } from "@/core/connections/api";
import { useConnectionCopy, useConnections } from "@/core/connections/hooks";
import { useSynthStart } from "@/core/features/synth-start";
import type {
  HumanInputRequest,
  HumanInputResponse,
} from "@/core/messages/human-input";
import {
  arrangeChoices,
  serviceQuestionAnswer,
  type ServiceChoice,
  type ServiceQuestionCard as Card,
  type ServiceQuestionView,
} from "@/core/messages/service-question";

import type { HumanInputSubmitResult } from "./human-input-card";
import { ServiceMarkdown } from "./service-markdown";

const CLOSED = new Set<ServiceQuestionView["state"]>([
  "answered",
  "expired",
  "not_done",
  "not_answered",
  "held_back",
  "unknown",
]);

function unavailable(error: unknown) {
  return error instanceof InstanceApiError && error.status < 500;
}

// A read or poll can replace the focused control, or remove the last line.
// Check focus at removal so a reader who moved on keeps their place.
function useServiceFocusTarget() {
  const target = useRef<HTMLElement | null>(null);
  const fallback = useRef<HTMLElement | null>(null);
  const attach = useCallback((node: HTMLElement | null) => {
    const previous = target.current;
    if (previous?.contains(document.activeElement)) {
      fallback.current =
        previous.parentElement?.closest<HTMLElement>(
          '[role="region"][tabindex="0"]',
        ) ?? document.body;
    }
    target.current = node;
  }, []);

  useLayoutEffect(() => {
    const conversation = fallback.current;
    fallback.current = null;
    if (conversation && document.activeElement === document.body) {
      (target.current ?? conversation).focus({ preventScroll: true });
    }
  });
  return attach;
}

/**
 * A tool message identifies the question. The Gateway decides who can
 * read it and whether an answer is still needed.
 */
export function ServiceQuestionCard({
  threadId,
  card,
  busy,
  onAnswer,
}: {
  threadId: string;
  card: Card;
  /** A run is going in the conversation; the route is read again after it. */
  busy: boolean;
  onAnswer?: (
    request: HumanInputRequest,
    response: HumanInputResponse,
  ) => HumanInputSubmitResult | Promise<HumanInputSubmitResult>;
}) {
  const { user } = useAuth();
  const { t, copy, fmt, language } = useConnectionCopy();
  const start = useSynthStart();
  const titleId = useId();
  const moreId = useId();
  const services = useConnections().data?.services;
  const row = services?.find(
    (service) => service.service_id === card.service_id,
  );
  // A choice saved elsewhere ends an open question, where this installation
  // asks for choices.
  const peopleChoose = !!services?.some(
    (service) => service.choices !== undefined,
  );
  const canEnd = (view?: ServiceQuestionView) =>
    peopleChoose &&
    view?.state === "open" &&
    (view.scope === "personal" || view.scope === "company");
  const client = useQueryClient();
  const openCards = () =>
    client.getQueryCache().findAll({
      queryKey: ["service-question"],
      type: "active",
      predicate: (query) =>
        !unavailable(query.state.error) &&
        canEnd(query.state.data as ServiceQuestionView | undefined),
    });
  // The page's open cards share one question every ten seconds, but no card
  // waits longer than a minute.
  const pause = (cards = openCards()) =>
    Math.min(10_000 * cards.length, 60_000);
  const isThis = (query: { queryKey: readonly unknown[] }) =>
    query.queryKey.at(-1) === card.request_id;
  // Each card has its own moment in that time, so that cards which arrived
  // together don't ask together. The page's clock differs from other people's.
  const untilItsTurn = () => {
    const cards = openCards();
    const round = pause(cards);
    const place = (cards.findIndex(isThis) * round) / cards.length;
    const wait = round - ((performance.now() + round - place) % round);
    return wait < 1000 ? wait + round : wait;
  };
  const turn = useRef<{ answer: string; wait: number }>(null);
  const question = useQuery({
    queryKey: [
      "service-question",
      user?.id,
      user?.system_role,
      threadId,
      card.request_id,
    ],
    enabled: !!user,
    queryFn: ({ signal }) =>
      loadServiceQuestion(threadId, card.request_id, signal),
    retry: false,
    refetchOnWindowFocus: false,
    // Another participant's answer may arrive without a run on this page.
    refetchInterval: (query) => {
      if (unavailable(query.state.error)) return false;
      const state = query.state.data?.state;
      if (state === "sending" || state === "waiting") return 2000;
      if (!canEnd(query.state.data)) return false;
      // Worked out once for each answer: a new number starts the time again,
      // and a page that renders often would then never ask.
      const { dataUpdatedAt, errorUpdatedAt } = query.state;
      const answer = `${dataUpdatedAt} ${errorUpdatedAt}`;
      if (turn.current?.answer !== answer)
        turn.current = { answer, wait: untilItsTurn() };
      return turn.current.wait;
    },
  });
  const [pressed, setPressed] = useState<string | null>(null);
  const [awaiting, setAwaiting] = useState(false);
  const [failed, setFailed] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const lastChoice = useRef<HTMLButtonElement | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const focusTarget = useServiceFocusTarget();
  const focusRemoved = useRef(false);
  const noteRemovedFocus = useCallback((part: HTMLElement | null) => {
    if (!part) return;
    return () => {
      focusRemoved.current ||= part.contains(document.activeElement);
    };
  }, []);

  const { refetch } = question;
  const wasBusy = useRef(busy);
  useEffect(() => {
    if (wasBusy.current && !busy) void refetch();
    wasBusy.current = busy;
  }, [busy, refetch]);

  // A hidden tab doesn't ask. When it comes back, the overdue cards do, one
  // after the other within two seconds.
  const comeBack = useEffectEvent((later: (wait: number) => void) => {
    const cards = openCards();
    const place = cards.findIndex(
      (query) =>
        isThis(query) && Date.now() - query.state.dataUpdatedAt >= pause(cards),
    );
    if (place >= 0) later((place * 2000) / cards.length);
  });
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const stop = focusManager.subscribe((focused) => {
      clearTimeout(timer);
      if (focused)
        comeBack((wait) => {
          timer = setTimeout(() => void refetch(), wait);
        });
    });
    return () => {
      clearTimeout(timer);
      stop();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- an effect event is no dependency
  }, [refetch]);

  const view = question.data;

  // The answering run ended without a result, and the question is open again.
  useEffect(() => {
    if (view?.state === "sending") {
      // A reload can land here without a local button press.
      setAwaiting(true);
    } else if (
      awaiting &&
      !busy &&
      !question.isFetching &&
      view?.state === "open"
    ) {
      setAwaiting(false);
      setPressed(null);
      setFailed(true);
    }
  }, [awaiting, busy, question.isFetching, view?.state]);

  // A read can also end the question, or show that another device answers it,
  // while a control here has the focus. It then goes to the card's title.
  useLayoutEffect(() => {
    const title = heading.current;
    const active = document.activeElement;
    const removed = focusRemoved.current && active === document.body;
    const switchedOff =
      view?.state === "sending" &&
      pressed === null &&
      active instanceof HTMLButtonElement &&
      active.disabled &&
      title?.closest("section")?.contains(active);
    focusRemoved.current = false;
    if (removed || switchedOff) title?.focus({ preventScroll: true });
  });

  // Disabling a focused button can drop keyboard focus. Do not take it
  // back if the reader has already moved elsewhere while waiting.
  useEffect(() => {
    const button = lastChoice.current;
    if (!button || busy) return;
    const ended = view && CLOSED.has(view.state);
    if (!ended && (!failed || button.disabled)) return;
    lastChoice.current = null;
    if (document.activeElement === document.body) {
      (ended ? heading.current : button)?.focus({ preventScroll: true });
    }
  }, [failed, busy, view]);

  // If refreshing fails offline, keep the question in place. A refusal
  // from the Gateway to show it always takes precedence over cached data.
  if (unavailable(question.error)) return null;
  if (!view) {
    if (!question.isFetched) return null;
    return (
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span role="status">{copy.question.loadFailed}</span>
        <Button
          ref={focusTarget}
          type="button"
          variant="outline"
          aria-disabled={question.isFetching}
          className="aria-disabled:cursor-wait"
          onClick={() => {
            if (question.isFetching) return;
            void refetch();
          }}
        >
          {copy.retry}
        </Button>
      </div>
    );
  }
  const vendor = view.vendor;
  if (view.state === "waiting" && view.waiting_for) {
    return (
      <p
        ref={focusTarget}
        tabIndex={-1}
        className="text-muted-foreground text-sm wrap-anywhere"
      >
        {fmt(copy.question.waiting, { name: view.waiting_for, vendor })}
      </p>
    );
  }
  if (!view.request_id) return null;
  const service = row?.name ?? vendor;
  const closed = CLOSED.has(view.state);
  const choices = view.choices ?? [];
  if (!closed && view.state !== "open" && view.state !== "sending") {
    return null;
  }

  async function answer(choice: ServiceChoice, button: HTMLButtonElement) {
    if (!onAnswer) return;
    lastChoice.current = document.activeElement === button ? button : null;
    setPressed(choice.value);
    setFailed(false);
    const { request, response } = serviceQuestionAnswer(card, choice);
    let sent: HumanInputSubmitResult = false;
    try {
      sent = await onAnswer(request, response);
    } catch {
      sent = false;
    }
    if (sent === false) {
      // A refused answer leaves nothing behind: say so, and read the question
      // again, which may have closed meanwhile.
      setPressed(null);
      setFailed(true);
      void refetch();
      return;
    }
    await refetch();
    setAwaiting(true);
  }

  const sending = view.state === "sending" || pressed !== null;
  const disabled = busy || !onAnswer || sending;
  const choiceButton = (choice: ServiceChoice) => (
    <Button
      key={choice.value}
      type="button"
      variant={choice.kind === "once" ? "default" : "outline"}
      disabled={disabled}
      className="h-auto max-w-full justify-start px-3 py-2 text-left whitespace-normal"
      onClick={(event) => void answer(choice, event.currentTarget)}
    >
      {pressed === choice.value ? (
        <>
          <Loader2Icon aria-hidden="true" className="size-4 animate-spin" />
          <span className="min-w-0">{copy.question.sending}</span>
        </>
      ) : (
        <span className="min-w-0 wrap-break-word">{choice.label}</span>
      )}
    </Button>
  );

  const unsure = start
    ? fmt(copy.question.unsure, { service })
    : t.synths.connections.callRefused.other(service, t.pages.appName);
  let body;
  if (closed) {
    body = (
      <p className="text-sm" aria-live="polite">
        {view.state === "unknown"
          ? unsure
          : outcomeLine(view, copy, fmt, service, language)}
      </p>
    );
  } else {
    const { front, more } = arrangeChoices(choices);
    const company =
      view.scope !== "company"
        ? null
        : view.administrator
          ? choices.some((choice) => choice.kind === "always")
            ? copy.question.companyAdmin
            : null
          : (view.withheld ?? 0) > 0
            ? copy.question.companyMember
            : null;
    body = (
      <>
        <p className="text-muted-foreground text-sm">
          {fmt(copy.question.attribution, { vendor })}
        </p>
        {view.title ? (
          <p className="text-sm font-semibold">{view.title}</p>
        ) : null}
        {view.message ? (
          <div
            ref={noteRemovedFocus}
            className="bg-muted rounded-md p-3 text-sm"
          >
            <ServiceMarkdown text={view.message} />
          </div>
        ) : null}
        {company ? (
          <p className="text-muted-foreground text-sm">
            {fmt(company, { vendor, service })}
          </p>
        ) : null}
        {failed || view.answer_lost ? (
          <p className="text-destructive text-sm" role="alert">
            {view.answer_lost ? unsure : copy.actionFailed}
          </p>
        ) : null}
        <div ref={noteRemovedFocus} className="flex flex-wrap gap-2">
          {front.map(choiceButton)}
        </div>
        {more.length > 0 ? (
          <>
            <Button
              ref={noteRemovedFocus}
              type="button"
              variant="link"
              className="h-auto max-w-full px-0 whitespace-normal underline"
              aria-expanded={moreOpen}
              aria-controls={moreId}
              disabled={sending}
              onClick={() => setMoreOpen((open) => !open)}
            >
              {copy.question.more}
            </Button>
            <div
              ref={noteRemovedFocus}
              id={moreId}
              hidden={!moreOpen}
              className="flex flex-wrap gap-2"
            >
              {more.map(choiceButton)}
            </div>
          </>
        ) : null}
      </>
    );
  }

  return (
    <section
      ref={focusTarget}
      tabIndex={-1}
      data-theme-part="card"
      data-service-question={view.state}
      aria-labelledby={titleId}
      className="border-border bg-card text-card-foreground space-y-2 rounded-lg border p-3 [overflow-wrap:anywhere] shadow-xs"
    >
      <h2
        ref={heading}
        tabIndex={-1}
        id={titleId}
        className="flex items-center gap-2 text-sm leading-5 font-semibold"
      >
        <ServiceTile name={service} picture={row?.picture} glyph={row?.glyph} />
        <span className="min-w-0">{fmt(copy.question.title, { vendor })}</span>
      </h2>
      {body}
    </section>
  );
}

function outcomeLine(
  view: ServiceQuestionView,
  copy: ReturnType<typeof useConnectionCopy>["copy"],
  fmt: ReturnType<typeof useConnectionCopy>["fmt"],
  service: string,
  language: "en" | "zh",
) {
  const words = copy.question;
  const vendor = view.vendor;
  if (view.state === "expired") return fmt(words.expired, { vendor });
  if (view.state === "not_answered") return words.declined;
  if (view.held_back) {
    const { synth, choice } = view.held_back;
    const company = view.scope === "company";
    if (company || synth)
      return fmt(
        !company
          ? words.heldBack
          : synth
            ? copy.company.choice.callHeldBackBySynth
            : copy.company.choice.callHeldBack,
        { service, choice: choice[language], name: synth ?? "" },
      );
  }
  if (view.state !== "answered" || !view.outcome) return copy.actionFailed;
  const choice = view.outcome.label;
  switch (view.outcome.kind) {
    case "once":
      return words.allowedOnce;
    case "always":
      return fmt(words.allowedAlways, { vendor, choice });
    case "decline":
      return words.declined;
    default:
      return fmt(words.chose, { choice });
  }
}

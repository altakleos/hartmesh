"use client";

import { CircleHelp, LoaderCircle, TriangleAlert } from "lucide-react";
import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { InstanceApiError } from "@/core/agent-instances/api";
import type { OwnWords } from "@/core/agent-instances/new-synth";
import {
  writeInstructions,
  type OwnWordsAnswer,
  type OwnWordsState,
  type WrittenInstructions,
} from "@/core/agent-instances/synths";
import { useI18n } from "@/core/i18n/hooks";

import { useSynthStartCopy } from "./use-synth-start-copy";

/** What the page remembers for the box as long as it is open. */
export interface OwnWordsMemory {
  /** The last answer was a question. */
  asked: boolean;
  /** By the words it was written from. */
  written: Map<string, WrittenInstructions>;
}
export const newOwnWordsMemory = (): OwnWordsMemory => ({
  asked: false,
  written: new Map(),
});

/** Below the box: what is wrong with the words, what came back, or why nothing did. */
interface Said {
  kind: "wrong" | "failed" | Exclude<OwnWordsAnswer["kind"], "written">;
  text: string;
}

/** Takes a description of a new synth, and has its instructions written. */
export function OwnWordsBox({
  longest,
  jobs,
  words,
  onWords,
  memory,
  onBusy,
  mayBegin,
  onBegin,
}: {
  longest: number;
  /** Whether jobs to choose from stand below. */
  jobs: boolean;
  words: string;
  onWords: (words: string) => void;
  memory: OwnWordsMemory;
  /** Must stay the same function: a new one ends what is being written. */
  onBusy: (busy: boolean) => void;
  /**
   * Asks the person first where changed instructions would be replaced, and then goes on itself.
   * Null: nothing is written from these words yet.
   */
  mayBegin: (
    own: OwnWords | null,
    opener: HTMLElement,
    write: () => void,
  ) => boolean;
  onBegin: (own: OwnWords) => void;
}) {
  const { t } = useI18n();
  const copy = useSynthStartCopy().own;
  const id = useId();
  const [said, setSaid] = useState<Said | null>(null);
  const [writing, setWriting] = useState(false);
  const request = useRef<AbortController>(null);
  const goesTo = useRef<"box" | "stop" | "again" | null>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const stopButton = useRef<HTMLButtonElement>(null);
  const goOn = useRef<HTMLButtonElement>(null);

  // What is said is tied to the part that takes the focus, so that a screen reader says it once.
  useLayoutEffect(() => {
    const next = goesTo.current;
    if (!next) return;
    goesTo.current = null;
    ({ box, stop: stopButton, again: goOn })[next].current?.focus();
  });
  useEffect(
    () => () => {
      if (!request.current) return;
      request.current.abort();
      request.current = null;
      onBusy(false);
    },
    [onBusy],
  );

  function say(next: Said) {
    goesTo.current = next.kind === "failed" ? "again" : "box";
    setSaid(next);
  }
  function rest() {
    request.current = null;
    setWriting(false);
    onBusy(false);
  }
  function stop() {
    request.current?.abort();
    goesTo.current = "box";
    rest();
  }
  function why(error: unknown) {
    if (!(error instanceof InstanceApiError)) return copy.failed;
    if (error.reason === "not-allowed") return copy.notAllowed(jobs);
    if (error.reason === "no-model") return t.chatModels.noModel;
    if (error.reason === "no-answer") return t.chatModels.unanswered;
    return copy.failed;
  }
  async function write(text: string) {
    if (request.current) return;
    const mine = new AbortController();
    request.current = mine;
    goesTo.current = "stop";
    setSaid(null);
    setWriting(true);
    onBusy(true);
    try {
      const answer = await writeInstructions(
        { text, asked: memory.asked },
        mine.signal,
      );
      if (mine.signal.aborted) return;
      memory.asked = answer.kind === "question";
      rest();
      if (answer.kind === "written") {
        memory.written.set(text, answer);
        onBegin({ words: text, written: answer });
      } else say(answer);
    } catch (error) {
      if (mine.signal.aborted) return;
      rest();
      say({ kind: "failed", text: why(error) });
    }
  }
  function press(opener: HTMLElement, asTheyAre: boolean) {
    const text = words.trim();
    if (!text) return say({ kind: "wrong", text: copy.empty });
    // The words themselves may be as long as any instructions; the next page says where they end.
    if (!asTheyAre && Array.from(text).length > longest)
      return say({ kind: "wrong", text: copy.tooLong(longest) });
    const written = memory.written.get(text);
    const own = asTheyAre
      ? { words: text, written: null }
      : written
        ? { words: text, written }
        : null;
    if (!mayBegin(own, opener, () => void write(text))) return;
    if (own) onBegin(own);
    else void write(text);
  }

  const wrong = said?.kind === "wrong";
  const besideBox = said !== null && said.kind !== "failed";
  const ownWords = said?.kind === "question" || said?.kind === "failed";
  return (
    <section className="space-y-2">
      <label className="block font-semibold" htmlFor={id}>
        {copy.question}
      </label>
      <Textarea
        ref={box}
        id={id}
        rows={3}
        className="max-h-[40dvh] min-h-20 resize-y disabled:opacity-100"
        value={words}
        placeholder={copy.placeholder}
        disabled={writing}
        aria-invalid={wrong}
        aria-describedby={`${id}-${besideBox ? "said" : "help"}`}
        onChange={(event) => {
          onWords(event.target.value);
          if (wrong) setSaid(null);
        }}
      />
      {writing ? (
        <div className="bg-accent flex items-start gap-3 rounded-xl p-3">
          <LoaderCircle
            className="text-primary mt-0.5 size-5 shrink-0 animate-spin"
            aria-hidden
          />
          <div className="min-w-0 flex-1 space-y-2">
            <p id={`${id}-writing`} className="wrap-anywhere">
              {copy.writing}
            </p>
            <Button
              ref={stopButton}
              type="button"
              variant="outline"
              className="max-md:w-full"
              aria-describedby={`${id}-writing`}
              onClick={stop}
            >
              {copy.stop}
            </Button>
          </div>
        </div>
      ) : (
        <>
          {said?.kind === "question" ? (
            <div className="bg-accent flex items-start gap-3 rounded-xl p-3">
              <CircleHelp
                className="text-primary mt-0.5 size-5 shrink-0"
                aria-hidden
              />
              <p id={`${id}-said`} className="min-w-0 wrap-anywhere">
                {said.text}
              </p>
            </div>
          ) : (
            <p
              id={`${id}-help`}
              className="text-muted-foreground text-[13px] leading-5"
            >
              {copy.help}
            </p>
          )}
          {said && said.kind !== "question" && (
            <p
              id={`${id}-said`}
              className="text-bad flex items-start gap-2 text-sm"
            >
              <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
              <span className="min-w-0 wrap-anywhere">{said.text}</span>
            </p>
          )}
          <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,7rem),1fr))] gap-2 md:flex md:flex-wrap [&>button]:h-auto [&>button]:min-h-(--control-target-size) [&>button]:whitespace-normal">
            <Button
              ref={goOn}
              type="button"
              aria-describedby={
                said?.kind === "failed" ? `${id}-said` : undefined
              }
              onClick={(event) => press(event.currentTarget, false)}
            >
              {said?.kind === "failed" ? copy.again : copy.goOn}
            </Button>
            {ownWords && (
              <Button
                type="button"
                variant="outline"
                onClick={(event) => press(event.currentTarget, true)}
              >
                {copy.asTheyAre}
              </Button>
            )}
          </div>
        </>
      )}
    </section>
  );
}

/** Says why no box is there. Where the operator switched it off, nothing is said. */
export function NoOwnWords({
  state,
  jobs,
}: {
  state: OwnWordsState["state"];
  jobs: boolean;
}) {
  const copy = useSynthStartCopy().own;
  const reason =
    state === "no-model"
      ? copy.noModel
      : state === "not-allowed"
        ? copy.notAllowed
        : null;
  return reason && <Notice>{reason(jobs)}</Notice>;
}

function Notice({ children }: { children: ReactNode }) {
  return (
    <div className="bg-warn-bg flex items-start gap-3 rounded-xl p-3">
      <TriangleAlert className="text-warn mt-0.5 size-5 shrink-0" aria-hidden />
      <p className="min-w-0 wrap-anywhere">{children}</p>
    </div>
  );
}

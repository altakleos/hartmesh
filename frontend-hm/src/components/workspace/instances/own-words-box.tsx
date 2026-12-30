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

/** Below the box: what is wrong with the words, what came back, or why nothing did. `over`: and no other try can help. */
interface Said {
  kind:
    | "wrong"
    | "failed"
    | "over"
    | Exclude<OwnWordsAnswer["kind"], "written">;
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
  const [leaving, setLeaving] = useState<string | null>(null);
  const request = useRef<AbortController>(null);
  const goesTo = useRef<"box" | "progress" | "button" | null>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const progress = useRef<HTMLDivElement>(null);
  const focusWhileWriting = useRef<Element | null>(null);
  const stopButton = useRef<HTMLButtonElement>(null);
  const firstButton = useRef<HTMLButtonElement>(null);
  /** Where the button that was pressed last ended, in the window. */
  const pressedTo = useRef(0);

  // What is said is tied to the part that takes the focus, so that a screen reader says it once.
  useLayoutEffect(() => {
    const previous = document.activeElement;
    const waitedOn = focusWhileWriting.current;
    focusWhileWriting.current = writing ? previous : null;
    const next = goesTo.current;
    if (!next) return;
    goesTo.current = null;
    const target = { box, progress, button: firstButton }[next].current;
    if (!target) return;
    if (!writing && (!waitedOn || !said)) {
      target.focus();
      return;
    }
    // Removing the wait or Stop puts focus on the body. Keep a move to
    // another control even if it happened before the reply arrived.
    if (!writing && previous !== document.body && previous !== waitedOn) return;
    // Give the browser a paint to retire the old control and publish the
    // new description before focus announces it. Respect a move elsewhere.
    let frame: number;
    function afterPaint(run: () => void) {
      frame = requestAnimationFrame(() => {
        frame = requestAnimationFrame(run);
      });
    }
    afterPaint(() => {
      // A screen reader can silently lose its place if the focused button
      // disappears before it receives the new focus event.
      if (writing && firstButton.current) afterPaint(() => setLeaving(null));
      // Disabling the opener can move focus to the body on a later frame.
      const current = document.activeElement;
      if (current !== previous && !(writing && current === document.body))
        return;
      if (writing) focusWhileWriting.current = target;
      target.focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [said, writing]);
  // Who presses twice must not end what the first press began. The focus goes to the line above Stop,
  // and Stop begins below the place of the button that was pressed.
  useLayoutEffect(() => {
    const line = progress.current;
    if (!writing || !line || !stopButton.current) return;
    const under =
      pressedTo.current - stopButton.current.getBoundingClientRect().top;
    if (under > 0) line.style.minHeight = `${line.offsetHeight + under + 1}px`;
  }, [writing]);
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
    goesTo.current =
      next.kind === "failed" || next.kind === "over" ? "button" : "box";
    setSaid(next);
  }
  function rest() {
    request.current = null;
    setLeaving(null);
    setWriting(false);
    onBusy(false);
  }
  function stop() {
    request.current?.abort();
    goesTo.current = "box";
    rest();
  }
  function why(error: unknown): Said {
    const { reason, extra } =
      error instanceof InstanceApiError ? error : new InstanceApiError(0, "");
    // The operator may have changed any of it since the page was opened.
    if (reason === "off") return { kind: "over", text: copy.off(jobs) };
    if (reason === "not-allowed")
      return { kind: "over", text: copy.notAllowed(jobs) };
    if (reason === "too-long" && typeof extra.longest === "number")
      return { kind: "wrong", text: copy.tooLong(extra.longest) };
    const known = {
      "no-model": t.chatModels.noModel,
      "no-answer": copy.unanswered,
    };
    return {
      kind: "failed",
      text: known[reason as keyof typeof known] ?? copy.failed,
    };
  }
  async function write(text: string) {
    if (request.current) return;
    const mine = new AbortController();
    request.current = mine;
    goesTo.current = "progress";
    setSaid(null);
    const opener = firstButton.current;
    if (opener && document.activeElement === opener)
      setLeaving(opener.textContent);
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
      say(why(error));
    }
  }
  function press(opener: HTMLElement, asTheyAre: boolean) {
    pressedTo.current = opener.getBoundingClientRect().bottom;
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
  const over = said?.kind === "over";
  const failed = over || said?.kind === "failed";
  const besideBox = said !== null && !failed;
  const help = (
    <p
      id={`${id}-help`}
      className="text-muted-foreground text-[13px] leading-5"
    >
      {copy.help}
    </p>
  );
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
        <>
          {help}
          <div className="bg-accent flex items-start gap-3 rounded-xl p-3">
            <LoaderCircle
              className="text-primary mt-0.5 size-5 shrink-0 animate-spin"
              aria-hidden
            />
            <div className="min-w-0 flex-1 space-y-2">
              {/* Marked at its words: a frame around the stretched line would look like an empty field. */}
              <div
                ref={progress}
                role="group"
                aria-label={copy.writing}
                tabIndex={-1}
                className="decoration-primary wrap-anywhere underline-offset-4 focus-visible:underline focus-visible:outline-none!"
              >
                {copy.writing}
              </div>
              <Button
                ref={stopButton}
                type="button"
                variant="outline"
                className="max-md:w-full"
                // The second click of a double click, for example on the answer to a question before this.
                onClick={(event) => event.detail < 2 && stop()}
              >
                {copy.stop}
              </Button>
            </div>
          </div>
        </>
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
            help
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
        </>
      )}
      {(!writing || leaving) && (
        <div
          className={
            writing
              ? "sr-only"
              : "grid grid-cols-[repeat(auto-fit,minmax(min(100%,7rem),1fr))] gap-2 md:flex md:flex-wrap [&>button]:h-auto [&>button]:min-h-(--control-target-size) [&>button]:whitespace-normal"
          }
        >
          {!over && (
            <Button
              ref={firstButton}
              disabled={writing}
              type="button"
              aria-describedby={failed ? `${id}-said` : undefined}
              onClick={(event) => press(event.currentTarget, false)}
            >
              {leaving ?? (failed ? copy.again : copy.goOn)}
            </Button>
          )}
          {(failed || said?.kind === "question") && (
            <Button
              ref={over ? firstButton : undefined}
              type="button"
              variant="outline"
              aria-describedby={over ? `${id}-said` : undefined}
              onClick={(event) => press(event.currentTarget, true)}
            >
              {copy.asTheyAre}
            </Button>
          )}
        </div>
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

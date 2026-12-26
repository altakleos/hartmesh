import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

/** What a page shows of one work or task, as it was last read. */
export interface Page {
  of: string;
  /** Not the page of a single one, such as a list. What is not confirmed is told here too. */
  general?: boolean;
  /** The work under way or the last one, where there is one. */
  attempt?: string | null;
  over?: boolean;
  /** Whatever else a refusal can depend on. */
  stands?: string;
}

/** What is said of an act that did not go through, or of which that is not known. */
export interface Told<T, P extends Page> {
  /** The work or task it was asked for. */
  of: string;
  /** The work it was meant for. Newer work is not what it was about. */
  attempt?: string | null;
  /** Whether the page shows what the act was for. */
  wished: (page: P) => boolean;
  /** No answer came, so it may have been done. */
  lost: boolean;
  /** It is an act on what is over, such as taking it up again. */
  onOver?: boolean;
  said: T;
}

function fate<T, P extends Page>(told: Told<T, P>, page: P | undefined) {
  if (!page) return "shown";
  if (page.of !== told.of)
    return page.general && told.lost ? "shown" : "elsewhere";
  if (told.wished(page)) return "wished";
  if (page.over && !told.onOver) return "over";
  return told.attempt !== undefined &&
    page.attempt &&
    page.attempt !== told.attempt
    ? "replaced"
    : "shown";
}

/** Where a screen says how things are now, with what can be done about it. */
const NEXT = "[data-told-next]";

/** Keeps the focus near when it was in what was said, and goes with it. */
function useFocusAfter(said: unknown, elsewhere: boolean) {
  const last = useRef<EventTarget | null>(null);
  const before = useRef(said);
  useEffect(() => {
    const note = ({ target }: FocusEvent) => (last.current = target);
    document.addEventListener("focusin", note);
    return () => document.removeEventListener("focusin", note);
  }, []);
  useLayoutEffect(() => {
    const went = before.current !== null && before.current !== said;
    before.current = said;
    if (
      !went ||
      elsewhere ||
      document.activeElement !== document.body ||
      !(last.current instanceof HTMLElement) ||
      last.current.isConnected
    )
      return;
    const box = document.querySelector<HTMLElement>(NEXT);
    (
      box?.querySelector<HTMLElement>("button:not(:disabled)") ??
      (box?.matches("[tabindex]")
        ? box
        : box?.querySelector<HTMLElement>("[tabindex]"))
    )?.focus();
  }, [said, elsewhere]);
}

/**
 * Keeps what is said of the newest act with what it was about. It is told only
 * there, or on a general page while it is not confirmed. It goes for good once
 * the page shows that it was done, or that it can no longer be. A page that
 * cannot be read says neither, and is undefined.
 * Nobody who pressed something is left without an answer: where the page does
 * not say by itself how things are now, `instead` does.
 */
export function useTold<T, P extends Page>(
  page: P | undefined,
  {
    busy = false,
    instead,
  }: {
    /** While an act is under way nothing is judged. */
    busy?: boolean;
    /** What is said once it went without being done. */
    instead?: (
      told: Told<T, P>,
      why: "over" | "replaced",
    ) => Told<T, P> | undefined;
  } = {},
) {
  const [kept, setKept] = useState<{ told: Told<T, P>; stood?: string }>();
  const is = kept && fate(kept.told, page);
  if (kept && page && !busy && is !== "elsewhere") {
    const stood = kept.stood ?? (kept.told.lost ? undefined : page.stands);
    const next =
      is === "over" || is === "replaced" ? instead?.(kept.told, is) : undefined;
    if (next) setKept({ told: next });
    else if (is !== "shown" || (stood !== undefined && stood !== page.stands))
      setKept(undefined);
    else if (stood !== kept.stood) setKept({ ...kept, stood });
  }
  const tell = useCallback(
    (told: Told<T, P> | null) => setKept(told ? { told } : undefined),
    [],
  );
  const said = kept && is !== "elsewhere" ? kept.told.said : null;
  useFocusAfter(said, is === "elsewhere");
  return { said, tell };
}

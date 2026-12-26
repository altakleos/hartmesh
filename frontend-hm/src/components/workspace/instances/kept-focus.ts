import {
  useLayoutEffect,
  useRef,
  type FocusEvent,
  type RefObject,
} from "react";

/** Long enough for a page that is laid out anew, too short for a way back to it. */
const KEPT_FOR = 1500;

let left: { place: string; label: string; at: number } | null = null;

const nameOf = (control: Element) =>
  control.getAttribute("aria-label") ?? control.textContent ?? "";

/**
 * A page that is laid out anew, as between a phone and a wider screen, builds its
 * parts again. The control that had the focus here, or that had opened the window
 * with the focus, gets it back.
 */
export function useKeptFocus(
  place: string,
  part: RefObject<HTMLElement | null>,
) {
  /** The last control of the part itself, and what had the focus after it. */
  const control = useRef<Element | null>(null);
  const focused = useRef<Element | null>(null);
  useLayoutEffect(() => {
    const element = part.current;
    const before = left;
    left = null;
    if (before?.place === place && Date.now() - before.at < KEPT_FOR)
      Array.from(element?.querySelectorAll<HTMLElement>("button") ?? [])
        .find((button) => nameOf(button) === before.label)
        ?.focus();
    return () => {
      if (control.current && focused.current === document.activeElement)
        left = { place, label: nameOf(control.current), at: Date.now() };
    };
  }, [place, part]);
  // Windows of the part are elsewhere in the document, and still pass this on.
  return ({ target }: FocusEvent<HTMLElement>) => {
    focused.current = target;
    if (part.current?.contains(target)) control.current = target;
  };
}

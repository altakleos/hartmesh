import {
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";

import { Button } from "@/components/ui/button";
import type { ChannelText } from "@/core/channels/types";
import { cn } from "@/lib/utils";

import { EntryStep } from "../connections/entry-step";

import { useAppText } from "./copy";

/** A text of the pack in the reader's language, its bold marks drawn. */
export function PackText({ text }: { text: ChannelText }) {
  const { zh } = useAppText();
  return <EntryStep text={zh ? text.zh : text.en} values={{}} />;
}

/**
 * Something to copy, and the button that copies it. Where the browser refuses,
 * the text is selected and `refusal` says what is left to do.
 */
export function Copyable({
  text,
  label,
  refusal,
  box,
}: {
  text: string;
  label: string;
  refusal: string;
  box: (ref: RefObject<HTMLElement | null>) => ReactNode;
}) {
  const { say } = useAppText();
  const ref = useRef<HTMLElement>(null);
  const [copied, setCopied] = useState(false);
  const [refused, setRefused] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setRefused(false);
    } catch {
      setCopied(false);
      setRefused(true);
      ref.current?.focus();
      window.getSelection()?.selectAllChildren(ref.current!);
    }
  }
  return (
    <>
      {box(ref)}
      <Button
        type="button"
        variant="outline"
        className="h-auto max-w-full whitespace-normal"
        onClick={() => void copy()}
      >
        {copied ? say("Copied", "已复制") : label}
      </Button>
      <span role="status" className="sr-only">
        {copied ? say("Copied", "已复制") : ""}
      </span>
      {refused && <p role="alert">{refusal}</p>}
    </>
  );
}

export const BOX = "bg-muted rounded-xl p-3";

export function scrollerOf(element: HTMLElement) {
  for (let at = element.parentElement; at; at = at.parentElement)
    if (/auto|scroll/.test(getComputedStyle(at).overflowY)) return at;
  return null;
}

/**
 * The bar stays in sight while it takes no more than a third of the height, and
 * the page then keeps that room free at its foot, so that what is scrolled into
 * view ends up above the bar. A higher bar stands in the page like the rest.
 */
function fit(bar: HTMLElement) {
  const page = scrollerOf(bar);
  if (!page) return;
  const stays = bar.offsetHeight <= page.clientHeight / 3;
  bar.style.position = stays ? "" : "static";
  page.style.scrollPaddingBottom = stays ? `${bar.offsetHeight + 8}px` : "";
}

/** Stays at the foot of the settings while the page scrolls behind it. */
export function FootBar({
  children,
  className,
  ref,
}: {
  children: ReactNode;
  className?: string;
  ref?: RefObject<HTMLDivElement | null>;
}) {
  const own = useRef<HTMLDivElement>(null);
  useImperativeHandle(ref, () => own.current!, []);
  // Before the page's own effects move the focus.
  useLayoutEffect(() => fit(own.current!));
  useEffect(() => {
    const bar = own.current!;
    const page = scrollerOf(bar);
    if (!page) return;
    // Only the keyboard: a page that moves under a press loses the press.
    let keyboard = false;
    const key = () => (keyboard = true);
    const press = () => (keyboard = false);
    const reveal = ({ target }: FocusEvent) => {
      if (keyboard && !bar.contains(target as Node))
        (target as Element).scrollIntoView?.({ block: "nearest" });
    };
    document.addEventListener("keydown", key, true);
    document.addEventListener("pointerdown", press, true);
    page.addEventListener("focusin", reveal);
    const sizes =
      typeof ResizeObserver === "undefined"
        ? undefined
        : new ResizeObserver(() => fit(bar));
    sizes?.observe(bar);
    sizes?.observe(page);
    return () => {
      sizes?.disconnect();
      page.removeEventListener("focusin", reveal);
      document.removeEventListener("pointerdown", press, true);
      document.removeEventListener("keydown", key, true);
      page.style.scrollPaddingBottom = "";
    };
  }, []);
  return (
    <div
      ref={own}
      className={cn(
        "bg-surface sticky -bottom-4 -mx-4 mt-auto -mb-4 flex flex-col gap-2 border-t p-4 md:-mx-6 md:items-start md:px-6 md:[&>button]:min-w-48",
        className,
      )}
    >
      {children}
    </div>
  );
}

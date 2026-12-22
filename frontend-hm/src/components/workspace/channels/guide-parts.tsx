import { useRef, useState, type ReactNode, type RefObject } from "react";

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
      {refused && <p role="alert">{refusal}</p>}
    </>
  );
}

export const BOX = "bg-muted rounded-xl p-3";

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
  return (
    <div
      ref={ref}
      className={cn(
        "bg-surface sticky -bottom-4 -mx-4 mt-auto -mb-4 flex flex-col gap-2 border-t p-4 md:-mx-6 md:items-start md:px-6 md:[&>button]:min-w-48",
        className,
      )}
    >
      {children}
    </div>
  );
}

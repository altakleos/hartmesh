import { type ReactNode, useEffect, useRef } from "react";

import { cn } from "@/lib/utils";

/**
 * Brings what it holds into view as it comes, and again with each other
 * `when`; not at all without one. The focus stays where it is.
 */
export function ComesIntoView({
  when,
  children,
}: {
  when: unknown;
  children: ReactNode;
}) {
  const block = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!when) return;
    // A window brings the focused field into view a frame after the focus.
    let frame = requestAnimationFrame(() => {
      frame = requestAnimationFrame(() =>
        block.current?.scrollIntoView?.({ block: "nearest" }),
      );
    });
    return () => cancelAnimationFrame(frame);
  }, [when]);
  return <div ref={block}>{children}</div>;
}

/**
 * Why something was not done, in every form of this page. In a low window the
 * place under the fields is out of sight.
 */
export function Refusal({
  id,
  className,
  children,
}: {
  id?: string;
  className?: string;
  children: string;
}) {
  return (
    <ComesIntoView when={children}>
      <p id={id} role="alert" className={cn("text-bad", className)}>
        {children}
      </p>
    </ComesIntoView>
  );
}

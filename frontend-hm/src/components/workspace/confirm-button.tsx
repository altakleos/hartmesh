import { useEffect, useRef, type ComponentProps } from "react";

import { Button } from "@/components/ui/button";

/** Longer than a double press takes. */
const FIRST_MS = 500;

/**
 * The button that confirms a question. It can come to stand where the button
 * that opened the question was, under the second half of a double press. So a
 * pointer counts only if it goes down here once the question has been on screen
 * for a moment. The keyboard always counts: the focus starts on "Cancel".
 */
export function ConfirmButton({
  onClick,
  onMouseDown,
  onPointerDown,
  ...props
}: ComponentProps<typeof Button>) {
  const shownAt = useRef(Infinity);
  const meant = useRef(false);
  useEffect(() => {
    // By the second frame the first has been on screen.
    let frame = requestAnimationFrame(() => {
      frame = requestAnimationFrame(() => {
        shownAt.current = performance.now();
      });
    });
    return () => cancelAnimationFrame(frame);
  }, []);
  return (
    <Button
      {...props}
      onPointerDown={(event) => {
        meant.current = event.timeStamp - shownAt.current >= FIRST_MS;
        onPointerDown?.(event);
      }}
      onMouseDown={(event) => {
        // Or the focus would go to what a next Enter confirms.
        if (!meant.current) event.preventDefault();
        onMouseDown?.(event);
      }}
      onClick={(event) => {
        // Zero: the keyboard, or what reads the screen to somebody.
        const counts = event.detail === 0 || meant.current;
        meant.current = false;
        if (counts) onClick?.(event);
        else event.preventDefault();
      }}
    />
  );
}

import type { StickToBottomContext } from "use-stick-to-bottom";

export type FileCardPosition = {
  card: HTMLElement;
  viewport: HTMLElement;
  top: number;
  setScrollTop: (top: number) => void;
};

export function captureFileCardPosition(
  card: HTMLElement,
  { scrollRef, state, stopScroll }: StickToBottomContext,
): FileCardPosition | null {
  const viewport = scrollRef.current;
  if (
    !viewport?.contains(card) ||
    viewport.scrollHeight - viewport.clientHeight - viewport.scrollTop <= 2
  ) {
    return null;
  }

  stopScroll();
  return {
    card,
    viewport,
    top:
      card.getBoundingClientRect().top - viewport.getBoundingClientRect().top,
    setScrollTop: (top) => {
      state.scrollTop = top;
    },
  };
}

export function keepFileCardPosition({
  card,
  viewport,
  top,
  setScrollTop,
}: FileCardPosition) {
  const startWidth = viewport.clientWidth;
  let finished = false;
  let cleanupTimer: number | undefined;
  let active = true;

  const align = () => {
    if (!viewport.contains(card)) {
      cancel();
      return;
    }

    const adjustment =
      card.getBoundingClientRect().top -
      viewport.getBoundingClientRect().top -
      top;
    if (Math.abs(adjustment) >= 1) {
      setScrollTop(viewport.scrollTop + adjustment);
    }
    if (finished && viewport.clientWidth !== startWidth) cancel();
  };

  const observer = new ResizeObserver(align);
  observer.observe(viewport);
  const cancel = () => {
    active = false;
    observer.disconnect();
    window.clearTimeout(cleanupTimer);
    viewport.removeEventListener("wheel", cancel);
    viewport.removeEventListener("pointerdown", cancel);
  };
  viewport.addEventListener("wheel", cancel, { passive: true });
  viewport.addEventListener("pointerdown", cancel);

  return {
    cancel,
    finish() {
      if (!active) return;
      finished = true;
      align();
      // WebKit can apply the panel resize after the animation class is gone.
      // Keep the observer through that resize if the viewport is still wide.
      if (active) cleanupTimer = window.setTimeout(cancel, 1000);
    },
  };
}

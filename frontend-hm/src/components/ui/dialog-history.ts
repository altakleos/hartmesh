"use client";

import {
  createContext,
  useContext,
  useId,
  useLayoutEffect,
  useRef,
} from "react";

export const DialogHistory = createContext<{
  open: (layer: string) => void;
  top: () => string | undefined;
  contains: (layer: string) => boolean;
} | null>(null);

const STANDALONE_LAYER = "workspaceDialogLayer";
const standaloneHistory = {
  open(layer: string) {
    window.history.pushState(
      { ...window.history.state, [STANDALONE_LAYER]: layer },
      "",
    );
  },
  top(): string | undefined {
    return window.history.state?.[STANDALONE_LAYER] as string | undefined;
  },
  contains(layer: string) {
    return standaloneHistory.top() === layer;
  },
};

export function useDialogHistory(
  open: boolean | undefined,
  onClose: ((open: boolean) => void) | undefined,
  standalone = false,
) {
  const provided = useContext(DialogHistory);
  const context = provided ?? (standalone ? standaloneHistory : null);
  const layer = useId();
  const activation = useRef(0);
  const close = useRef(onClose);
  useLayoutEffect(() => {
    close.current = onClose;
  }, [onClose]);
  useLayoutEffect(() => {
    if (!context || !open) return;
    const sequence = ++activation.current;
    if (!context.contains(layer)) context.open(layer);
    let popped = false;
    const onPop = () => {
      if (context.contains(layer)) return;
      // A child layer can sit above this one. Its own listener should close
      // only that child when the address returns here.
      popped = true;
      close.current?.(false);
    };
    window.addEventListener("popstate", onPop);
    return () => {
      window.removeEventListener("popstate", onPop);
      queueMicrotask(() => {
        if (
          activation.current === sequence &&
          !popped &&
          context.top() === layer
        ) {
          window.history.back();
        }
      });
    };
  }, [context, layer, open]);
}

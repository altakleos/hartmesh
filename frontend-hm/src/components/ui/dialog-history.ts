"use client";

import {
  createContext,
  createElement,
  useContext,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";

export const DialogHistory = createContext<{
  open: (layer: string) => void;
  top: () => string | undefined;
  contains: (layer: string) => boolean;
} | null>(null);

const WORKSPACE_LAYERS = "workspaceDialogLayers";

function workspaceLayers(): string[] {
  const stored: unknown = window.history.state?.[WORKSPACE_LAYERS];
  return Array.isArray(stored)
    ? stored.filter((id): id is string => typeof id === "string")
    : [];
}

const workspaceHistory = {
  open(layer: string) {
    window.history.pushState(
      {
        ...window.history.state,
        [WORKSPACE_LAYERS]: [...workspaceLayers(), layer],
      },
      "",
    );
  },
  top: () => workspaceLayers().at(-1),
  contains: (layer: string) => workspaceLayers().includes(layer),
};

export function WorkspaceDialogHistory({ children }: { children: ReactNode }) {
  return createElement(
    DialogHistory.Provider,
    { value: workspaceHistory },
    children,
  );
}

/** Let a route action consume the active dialog entries without a second Back. */
export function takeWorkspaceDialogDepth() {
  const depth = workspaceLayers().length;
  if (depth) {
    const state = { ...window.history.state };
    delete state[WORKSPACE_LAYERS];
    window.history.replaceState(state, "");
  }
  return depth;
}

/** Finish returning to the underlying history entry before continuing. */
export function closeWorkspaceDialogThen(
  close: () => void,
  action: () => void,
) {
  const hasEntry = takeWorkspaceDialogDepth() > 0;
  close();
  if (!hasEntry) {
    action();
    return;
  }
  window.addEventListener("popstate", action, { once: true });
  window.history.back();
}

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

function useDialogHistory(
  open: boolean | undefined,
  onClose: ((open: boolean) => void) | undefined,
  standalone = false,
  enabled = true,
  lockBack = false,
) {
  const provided = useContext(DialogHistory);
  const context = enabled
    ? (provided ?? (standalone ? standaloneHistory : null))
    : null;
  const layer = useId();
  const activation = useRef(0);
  const close = useRef(onClose);
  const locked = useRef(lockBack);
  useLayoutEffect(() => {
    close.current = onClose;
    locked.current = lockBack;
  }, [onClose, lockBack]);
  useLayoutEffect(() => {
    if (!context || !open) return;
    const sequence = ++activation.current;
    const address = window.location.href;
    if (!context.contains(layer)) context.open(layer);
    let popped = false;
    const onPop = () => {
      if (context.contains(layer)) return;
      // A child layer can sit above this one. Its own listener should close
      // only that child when the address returns here.
      // A pending write keeps its question open. Replace the consumed
      // history step so a second Back cannot leave the page either.
      if (locked.current && window.location.href === address) {
        context.open(layer);
        return;
      }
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
          window.location.href === address &&
          context.top() === layer
        ) {
          window.history.back();
        }
      });
    };
  }, [context, layer, open]);
}

/** Keep the Radix open state and its history entry in agreement. */
export function useDialogOpen({
  open,
  defaultOpen,
  onOpenChange,
  standaloneHistory,
  historyEntry,
  lockBack,
}: {
  open?: boolean;
  defaultOpen?: boolean;
  onOpenChange?: (open: boolean) => void;
  standaloneHistory?: boolean;
  historyEntry?: boolean;
  lockBack?: boolean;
}) {
  const [localOpen, setLocalOpen] = useState(defaultOpen ?? false);
  const visible = open ?? localOpen;
  const change = (next: boolean) => {
    if (open === undefined) setLocalOpen(next);
    onOpenChange?.(next);
  };
  useDialogHistory(visible, change, standaloneHistory, historyEntry, lockBack);
  return { open: visible, onOpenChange: change };
}

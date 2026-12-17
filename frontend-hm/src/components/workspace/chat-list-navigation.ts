import {
  useContext,
  useEffect,
  type RefObject,
  createContext,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { useAuth } from "@/core/auth/AuthProvider";

type Depth = { titles: number; messages: number };
type Measurements = {
  initialOffset?: number;
  readSizes: RefObject<(() => number[]) | null>;
  initialSizes?: number[];
};
type Progress = { loaded: Depth; goal?: Depth };
export const ChatListNavigation = createContext<{
  remember: (target: string) => void;
  progress?: RefObject<Progress>;
  replay?: Depth;
  titles?: Measurements;
  messages?: Measurements;
}>({ remember: () => undefined });

// Search data is deliberately discarded on leaving the page. Replay only
// the number of pages the person opened, with newly authorized cursors.
export function useSearchDepth(
  section: keyof Depth,
  search: {
    data?: { pages: unknown[] };
    hasNextPage: boolean;
    isError: boolean;
    isFetching: boolean;
    fetchNextPage: () => Promise<unknown>;
  },
) {
  const navigation = useContext(ChatListNavigation);
  const { progress } = navigation;
  const count = search.data?.pages.length ?? 0;
  const { hasNextPage, isError, isFetching, fetchNextPage } = search;
  useLayoutEffect(() => {
    if (!progress) return;
    const state = progress.current;
    state.loaded[section] = count;
    if (isError || (!hasNextPage && count)) {
      if (state.goal) state.goal[section] = count;
    }
    return () => {
      state.loaded[section] = 0;
    };
  }, [count, progress, section, hasNextPage, isError]);
  useEffect(() => {
    if (
      !isError &&
      !isFetching &&
      hasNextPage &&
      count < (progress?.current.goal?.[section] ?? 0)
    )
      void fetchNextPage();
  }, [
    isError,
    isFetching,
    hasNextPage,
    count,
    progress,
    section,
    fetchNextPage,
  ]);
  // Mount the virtualizer at its saved position only when the original
  // pages are back. Measuring the first rows while replaying a later page
  // changes the height estimates above the position we want to restore.
  return {
    measurements: navigation[section],
    replaying:
      !isError && hasNextPage && count < (navigation.replay?.[section] ?? 0),
  };
}

type Place = {
  scope: string;
  search: string;
  top: number;
  target: string;
  sizes?: number[];
  depth: Depth;
  titles?: number[];
  messages?: number[];
};

export function useChatListNavigation() {
  const { user } = useAuth();
  const scope = JSON.stringify([user?.id, user?.system_role]);
  const [search, setSearch] = useState("");
  const readSizes = useRef<(() => number[]) | null>(null);
  const titles = useRef<(() => number[]) | null>(null);
  const messages = useRef<(() => number[]) | null>(null);
  const [replay, setReplay] = useState<Depth>();
  const [initial, setInitial] = useState<Place>();
  const sameQuery = initial?.search.trim() === search.trim();
  const progress = useRef<Progress>({ loaded: { titles: 0, messages: 0 } });
  const scrollArea = useRef<HTMLDivElement>(null);
  const viewport = () =>
    scrollArea.current?.querySelector<HTMLElement>(
      '[data-slot="scroll-area-viewport"]',
    );
  function remember(target: string) {
    const top = viewport()?.scrollTop ?? 0;
    const place: Place = {
      scope,
      search,
      top,
      target,
      depth: { ...progress.current.loaded },
      sizes: readSizes.current?.(),
      titles: titles.current?.(),
      messages: messages.current?.(),
    };
    window.history.replaceState(
      { ...window.history.state, chatListPlace: place },
      "",
    );
  }
  useLayoutEffect(() => {
    const saved = window.history.state?.chatListPlace as Place | undefined;
    const area = viewport();
    if (
      saved?.scope !== scope ||
      !area ||
      typeof saved.search !== "string" ||
      !Number.isFinite(saved.top)
    )
      return;
    const state = progress.current;
    state.goal = { ...saved.depth };
    setReplay(saved.depth);
    setSearch(saved.search);
    setInitial(saved);
    // Results arrive asynchronously and the virtual list mounts just the rows
    // around the viewport. Move the viewport before looking for the opener.
    const observer = new MutationObserver(restore);
    let frame: number;
    function stop() {
      state.goal = undefined;
      setReplay(undefined);
      cancelAnimationFrame(frame);
      observer.disconnect();
      window.removeEventListener("pointerdown", stop, true);
      window.removeEventListener("keydown", stop, true);
      window.removeEventListener("wheel", stop, true);
    }
    function restore() {
      if (
        !area ||
        !saved ||
        !state.goal ||
        state.loaded.titles < state.goal.titles ||
        state.loaded.messages < state.goal.messages ||
        area.querySelector<HTMLInputElement>('input[type="search"]')?.value !==
          saved.search
      )
        return;
      area.scrollTop = saved.top;
      const row = Array.from(
        area.querySelectorAll<HTMLElement>("[data-list-target]"),
      ).find((node) => node.dataset.listTarget === saved.target);
      if (!row) return;
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (!row.isConnected) return;
        area.scrollTop = saved.top;
        row.focus({ preventScroll: true });
        const rect = row.getBoundingClientRect(),
          bounds = area.getBoundingClientRect();
        if (rect.bottom <= bounds.top || rect.top >= bounds.bottom)
          row.scrollIntoView({ block: "nearest" });
        stop();
      });
    }
    observer.observe(area, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["style"],
    });
    window.addEventListener("pointerdown", stop, true);
    window.addEventListener("keydown", stop, true);
    window.addEventListener("wheel", stop, true);
    frame = requestAnimationFrame(restore);
    return stop;
  }, [scope]);
  return {
    search,
    setSearch,
    navigation: {
      remember,
      progress,
      replay,
      titles: {
        readSizes: titles,
        initialOffset: sameQuery && initial?.titles?.length ? initial.top : 0,
        initialSizes: sameQuery ? initial?.titles : undefined,
      },
      messages: {
        readSizes: messages,
        initialOffset: sameQuery && initial?.messages?.length ? initial.top : 0,
        initialSizes: sameQuery ? initial?.messages : undefined,
      },
    },
    scrollArea,
    readSizes,
    initialSizes: sameQuery ? initial?.sizes : undefined,
  };
}

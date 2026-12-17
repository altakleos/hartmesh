import { createContext, useLayoutEffect, useRef, useState } from "react";

import { useAuth } from "@/core/auth/AuthProvider";

export const ChatListNavigation = createContext<(id: string) => void>(
  () => undefined,
);

type Place = {
  scope: string;
  search: string;
  top: number;
  target: string;
  sizes?: number[];
};

export function useChatListNavigation() {
  const { user } = useAuth();
  const scope = JSON.stringify([user?.id, user?.system_role]);
  const [search, setSearch] = useState("");
  const readSizes = useRef<(() => number[]) | null>(null);
  const [initialSizes, setInitialSizes] = useState<number[]>();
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
      sizes: readSizes.current?.(),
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
    setSearch(saved.search);
    setInitialSizes(saved.sizes);
    // Results arrive asynchronously and the virtual list mounts just the rows
    // around the viewport. Move the viewport before looking for the opener.
    const observer = new MutationObserver(restore);
    let frame: number;
    function stop() {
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
  return { search, setSearch, remember, scrollArea, readSizes, initialSizes };
}

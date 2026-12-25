import { useCallback, useSyncExternalStore } from "react";

const MOBILE_BREAKPOINT = 768;

function useMediaQuery(query: string) {
  const subscribe = useCallback(
    (callback: () => void) => {
      const mql = window.matchMedia?.(query);
      if (!mql) return () => undefined;
      mql.addEventListener("change", callback);
      return () => mql.removeEventListener("change", callback);
    },
    [query],
  );
  const getSnapshot = useCallback(
    () => window.matchMedia?.(query).matches ?? false,
    [query],
  );
  return useSyncExternalStore(subscribe, getSnapshot, () => false);
}

export function useIsMobile(breakpoint = MOBILE_BREAKPOINT) {
  return useMediaQuery(`(width < ${breakpoint}px)`);
}

/** Two columns beside the menu need this much, in sizes of the text. */
const TWO_COLUMNS = 48;
const crowded = () =>
  window.innerWidth <
  TWO_COLUMNS * parseFloat(getComputedStyle(document.documentElement).fontSize);
function onTextOrWindow(callback: () => void) {
  // It is as wide as the text is large, so it tells when that changes.
  const probe = document.createElement("div");
  probe.style.cssText = "position:absolute;visibility:hidden;width:1rem";
  document.body.append(probe);
  const observer = new ResizeObserver(callback);
  observer.observe(probe);
  window.addEventListener("resize", callback);
  return () => {
    observer.disconnect();
    probe.remove();
    window.removeEventListener("resize", callback);
  };
}

/**
 * Whether a list and what was chosen from it take turns: on a narrow screen,
 * and on a wider one whose large text leaves no room for both.
 */
export function useOneColumn() {
  const narrow = useIsMobile(1024);
  const large = useSyncExternalStore(onTextOrWindow, crowded, () => false);
  return narrow || large;
}

export function useCanHover() {
  return useMediaQuery("(hover: hover)");
}

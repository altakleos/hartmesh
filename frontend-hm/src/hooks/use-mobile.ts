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

export function useCanHover() {
  return useMediaQuery("(hover: hover)");
}

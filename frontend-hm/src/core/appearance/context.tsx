"use client";

import { useTheme } from "next-themes";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useState,
  type ReactNode,
} from "react";

import type { Catalogue } from "./installed";
import type { AppearanceRecord } from "./paint";
import {
  THEME_STORAGE_KEY,
  type AppearanceChoice,
  type ThemeGround,
} from "./themes";

export function readThemePreference(key: string) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function rememberThemePreference(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    // The selection still works in memory without browser storage.
  }
}

type NamedThemeState = {
  record: AppearanceRecord | null;
  catalogue: Catalogue | null;
  missing: boolean;
  choose: (record: AppearanceRecord | null, owner?: string) => void;
  restore: (
    record: AppearanceRecord | null,
    id: string | null,
    missing: boolean,
  ) => void;
  list: (catalogue: Catalogue | null) => void;
  session: (signedIn: boolean) => void;
};
const NamedThemeContext = createContext<NamedThemeState | null>(null);
export function NamedThemeProvider({ children }: { children: ReactNode }) {
  const { resolvedTheme, forcedTheme } = useTheme();
  const [record, setRecord] = useState<AppearanceRecord | null>(null);
  const [catalogue, setCatalogue] = useState<Catalogue | null>(null);
  const list = useCallback((data: Catalogue | null) => {
    setCatalogue((previous) =>
      JSON.stringify(previous) === JSON.stringify(data) ? previous : data,
    );
  }, []);
  const [missing, setMissing] = useState(false);
  const restore = useCallback(
    (value: AppearanceRecord | null, id: string | null, missing: boolean) => {
      const app = window.appearance;
      setRecord(app.show(value));
      setMissing(missing);
      rememberThemePreference(THEME_STORAGE_KEY, id);
      app.save(value);
    },
    [],
  );
  const session = useCallback((signedIn: boolean) => {
    const app = window.appearance;
    if (!app) return;
    app.show(app.current, undefined, signedIn);
    setCatalogue(null);
    setMissing(false);
  }, []);
  const choose = useCallback(
    (value: AppearanceRecord | null, owner?: string) => {
      restore(value, value?.id ?? null, false);
      if (owner) {
        rememberPendingTheme(owner, value?.id ?? "");
        window.dispatchEvent(new Event(THEME_SELECTED));
      }
    },
    [restore],
  );
  useLayoutEffect(() => {
    const app = window.appearance;
    if (!app) return;
    const mode = forcedTheme ?? resolvedTheme;
    setRecord(
      app.show(
        app.current,
        mode ? (mode === "dark" ? "dark" : "light") : undefined,
      ),
    );
  }, [forcedTheme, resolvedTheme]);
  useEffect(() => {
    function load(event: StorageEvent) {
      if (event.key !== null && event.key !== "appearance-record") return;
      const app = window.appearance;
      setRecord(app.show(app.read()));
      setMissing(false);
    }
    window.addEventListener("storage", load);
    return () => window.removeEventListener("storage", load);
  }, []);
  return (
    <NamedThemeContext.Provider
      value={{ record, catalogue, missing, restore, session, list, choose }}
    >
      {children}
    </NamedThemeContext.Provider>
  );
}

export const THEME_SELECTED = "appearance-theme-selected";
const pendingByOwner = new Map<string, string>();

function pendingKey(owner: string) {
  return "appearance-theme-pending:" + owner;
}

export function pendingTheme(owner: string) {
  return pendingByOwner.get(owner) ?? readThemePreference(pendingKey(owner));
}

export function rememberPendingTheme(owner: string, id: string | null) {
  if (id === null) pendingByOwner.delete(owner);
  else pendingByOwner.set(owner, id);
  rememberThemePreference(pendingKey(owner), id);
}

export function useNamedThemeState() {
  return useContext(NamedThemeContext);
}

export function useAppearance() {
  const named = useNamedThemeState();
  const { theme, setTheme, resolvedTheme, forcedTheme } = useTheme();
  const choice: AppearanceChoice =
    theme === "dark" || theme === "system" ? theme : "light";
  const version: ThemeGround =
    (forcedTheme ?? resolvedTheme ?? choice) === "dark" ? "dark" : "light";
  const current = named?.record;
  const catalogue = named?.catalogue;
  const darkOnly = !!current && !current.versions.light;
  return {
    enabled:
      !!catalogue && catalogue.categories.flatMap((c) => c.themes).length > 1,
    current,
    catalogue,
    missing: named?.missing,
    darkOnly,
    choice,
    setChoice: setTheme,
    version,
    ground: darkOnly ? ("dark" as const) : version,
    choose: named?.choose,
  };
}

export function useAppearanceGround() {
  return useAppearance().ground;
}

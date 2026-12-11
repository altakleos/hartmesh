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

import { applyAppearance } from "./document";
import {
  COLOURS,
  findTheme,
  THEME_STORAGE_KEY,
  themeCatalogue,
  type AppearanceChoice,
  type ThemeGround,
} from "./themes";

const enabled = themeCatalogue.themes.length > 1;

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
  id: string | null;
  choose: (id: string, owner?: string) => void;
  restore: (id: string | null) => void;
};

const NamedThemeContext = createContext<NamedThemeState | null>(null);

export function NamedThemeProvider({ children }: { children: ReactNode }) {
  const { resolvedTheme, forcedTheme } = useTheme();
  const [id, setId] = useState<string | null>(null);
  const restore = useCallback((id: string | null) => {
    rememberThemePreference(THEME_STORAGE_KEY, id);
    setId(id);
  }, []);
  const choose = useCallback(
    (id: string, owner?: string) => {
      restore(id);
      if (owner) {
        rememberPendingTheme(owner, id);
        window.dispatchEvent(new Event(THEME_SELECTED));
      }
    },
    [restore],
  );

  useEffect(() => {
    function load() {
      setId(readThemePreference(THEME_STORAGE_KEY));
    }
    load();
    window.addEventListener("storage", load);
    return () => window.removeEventListener("storage", load);
  }, []);

  useLayoutEffect(() => {
    if (!resolvedTheme) return;
    const dark = (forcedTheme ?? resolvedTheme) === "dark";
    applyAppearance(
      document.documentElement,
      COLOURS,
      themeCatalogue,
      id ?? readThemePreference(THEME_STORAGE_KEY),
      dark ? "dark" : "light",
    );
  }, [id, resolvedTheme, forcedTheme]);

  return (
    <NamedThemeContext.Provider value={{ id, restore, choose }}>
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
  const current = findTheme(themeCatalogue, named?.id);
  return {
    enabled,
    current,
    catalogue: themeCatalogue,
    choice,
    setChoice: setTheme,
    version,
    ground: enabled ? current.versions[version].ground : version,
    choose: named?.choose,
  };
}

export function useAppearanceGround() {
  return useAppearance().ground;
}

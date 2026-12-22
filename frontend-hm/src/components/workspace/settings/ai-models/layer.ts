"use client";

import { useEffect, useSyncExternalStore } from "react";

import {
  activeSettingsLayer,
  HISTORY_PAGE,
  isSettingsLayerActive,
  pushSettingsLayer,
  returnToSettingsLayer,
} from "../settings-dialog-store";

import type { SearchPage } from "./web-search";

/** Drive the Settings title and content from the same history entry. */
const LAYERS = [
  "default",
  "keys",
  "search",
  "searchOffers",
  "searchAdd",
  "searchKey",
  "searchReplace",
  "add",
  "check",
  "choose",
  "detail",
  "models",
  "replace",
] as const;
export type AIModelsLayer = (typeof LAYERS)[number];
const PREFIX = HISTORY_PAGE;

export function isSearchLayer(
  layer: AIModelsLayer | null,
): layer is SearchPage {
  return !!layer?.startsWith("search");
}

let current: AIModelsLayer | null = null;
const listeners = new Set<() => void>();

function set(next: AIModelsLayer | null) {
  if (current === next) return;
  current = next;
  for (const listener of listeners) listener();
}

/** The layer history says is open, so a reload keeps it. */
function fromHistory(): AIModelsLayer | null {
  const top = activeSettingsLayer();
  return LAYERS.find((layer) => top === PREFIX + layer) ?? null;
}

export function openAIModelsLayer(layer: AIModelsLayer) {
  if (current === layer) return;
  pushSettingsLayer(PREFIX + layer);
  set(layer);
}

/** Web search is returned to, never opened above its own pages. */
export function openSearchLayer(layer: SearchPage) {
  // History moves later. The page a save has outdated must not be drawn again.
  if (layer === "search" && returnToSettingsLayer(PREFIX + layer)) set(layer);
  else openAIModelsLayer(layer);
}

export function closeAIModelsLayer() {
  if (current && isSettingsLayerActive(PREFIX + current)) window.history.back();
  else set(null);
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The open layer, kept in step with history while mounted. */
export function useAIModelsLayer(active: boolean): AIModelsLayer | null {
  const layer = useSyncExternalStore(
    subscribe,
    () => current,
    () => null,
  );
  useEffect(() => {
    if (!active) {
      set(null);
      return;
    }
    set(fromHistory());
    const follow = () => set(fromHistory());
    window.addEventListener("popstate", follow);
    return () => window.removeEventListener("popstate", follow);
  }, [active]);
  return active ? layer : null;
}

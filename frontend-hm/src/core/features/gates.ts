import { useSyncExternalStore } from "react";

import type { FeaturesResponse } from "./api";

/**
 * Switches of the server that released screens depend on. They are off until an
 * answer says otherwise, so a missing or failed answer leaves the released
 * screens alone. `fetchFeatures` notes each answer; reading asks for nothing.
 *
 * Components that exist only behind such a switch use `useFeatures`, which can
 * also tell a pending answer from a negative one.
 */
export type Gate = "first_page" | "where_text_goes";

let on: Partial<Record<Gate, boolean>> = {};
const listeners = new Set<() => void>();

export function noteGates(features: Pick<FeaturesResponse, Gate>) {
  on = {
    first_page: features?.first_page === true,
    where_text_goes: features?.where_text_goes === true,
  };
  for (const tell of listeners) tell();
}

function subscribe(tell: () => void) {
  listeners.add(tell);
  return () => void listeners.delete(tell);
}

export function useGate(gate: Gate): boolean {
  return useSyncExternalStore(
    subscribe,
    () => on[gate] === true,
    () => false,
  );
}

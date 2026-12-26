import { useEffect, useState } from "react";

import type * as bundle from "./synth-parts-bundle";

type Parts = typeof bundle;

let loaded: Parts | null = null;
let loading: Promise<Parts> | null = null;

function load() {
  loading ??= import("./synth-parts-bundle").then(
    (parts) => (loaded = parts),
    (error: unknown) => {
      loading = null;
      throw error;
    },
  );
  return loading;
}

/**
 * The parts of a synth's conversation; null in any other chat, and until they
 * are there. The page takes the synth as not read until then, so nothing of it
 * is shown in two steps.
 */
export function useSynthParts(wanted: boolean) {
  const [, setArrived] = useState(false);
  const [failure, setFailure] = useState<{ error: unknown } | null>(null);
  useEffect(() => {
    if (!wanted) return;
    // They may have arrived for another page between this render and its effect.
    if (loaded) {
      setArrived(true);
      return;
    }
    let current = true;
    load().then(
      () => current && setArrived(true),
      (error: unknown) => current && setFailure({ error }),
    );
    return () => {
      current = false;
    };
  }, [wanted]);
  if (failure) throw failure.error;
  return wanted ? loaded : null;
}

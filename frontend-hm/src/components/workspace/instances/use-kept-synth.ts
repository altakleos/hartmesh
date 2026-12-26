import { useCallback, useRef, useState } from "react";

import { keepSynth, readKeptSynth } from "@/core/agent-instances/kept-synth";

/** What an earlier visit of this tab left of a synth being made, and keeping it up to date. */
export function useKeptSynth<T extends object>(key: string) {
  const [kept] = useState(() => readKeptSynth<T>(key));
  const done = useRef(false);
  /** Without a value nothing is kept, until there is one again. */
  const keep = useCallback(
    (value?: T) => {
      if (!done.current) keepSynth(key, value);
    },
    [key],
  );
  /** For good: the synth exists, or the person left it. */
  const drop = useCallback(() => {
    done.current = true;
    keepSynth(key);
  }, [key]);
  return { kept, keep, drop };
}

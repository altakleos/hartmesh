/**
 * What was typed for a synth that does not exist yet, kept in this tab. The
 * browser's Back and Forward and a reload leave the page without asking, so the
 * text stays until the synth is created or the person says to leave it.
 */
const PREFIX = "synth-typed:";

export function keptSynthKey(userID: string, form: string) {
  return `${PREFIX}${userID}:${form}`;
}

export function readKeptSynth<T>(key: string): Partial<T> | undefined {
  try {
    const kept: unknown = JSON.parse(sessionStorage.getItem(key) ?? "null");
    if (kept && typeof kept === "object") return kept as Partial<T>;
  } catch {
    // Browser storage can be unavailable.
  }
}

/** Without a value, what was kept is dropped, as it is where the new one does not fit. */
export function keepSynth(key: string, value?: object) {
  try {
    if (value) sessionStorage.setItem(key, JSON.stringify(value));
    else sessionStorage.removeItem(key);
  } catch {
    try {
      sessionStorage.removeItem(key);
    } catch {
      /* Private storage may be unavailable. */
    }
  }
}

/** Signing out leaves nobody's words in the tab. */
export function forgetKeptSynths() {
  try {
    for (const key of Object.keys(sessionStorage))
      if (key.startsWith(PREFIX)) sessionStorage.removeItem(key);
  } catch {
    /* Private storage may be unavailable. */
  }
}

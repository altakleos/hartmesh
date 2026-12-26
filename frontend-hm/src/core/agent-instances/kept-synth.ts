/**
 * What was typed for a synth that does not exist yet, kept in this tab. The
 * browser's Back and Forward and a reload leave the page without asking, so the
 * text stays until the synth is created or the person says to leave it.
 */
export function keptSynthKey(userID: string, form: string) {
  return `synth-typed:${userID}:${form}`;
}

export function readKeptSynth<T>(key: string): Partial<T> | undefined {
  try {
    const kept: unknown = JSON.parse(sessionStorage.getItem(key) ?? "null");
    if (kept && typeof kept === "object") return kept as Partial<T>;
  } catch {
    // Browser storage can be unavailable.
  }
}

/** Without a value, what was kept is dropped. */
export function keepSynth(key: string, value?: object) {
  try {
    if (value) sessionStorage.setItem(key, JSON.stringify(value));
    else sessionStorage.removeItem(key);
  } catch {
    // Browser storage can be unavailable.
  }
}

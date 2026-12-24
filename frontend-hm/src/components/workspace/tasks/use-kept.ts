import { useState } from "react";

/**
 * What was read first under this name, whatever a later reading finds, so that
 * an open form does not go away with its words. Without a name nothing is kept.
 */
export function useKept<T>(name: string | null, read: T | null | undefined) {
  const [kept, setKept] = useState<{ name: string; read: T }>();
  if (name === null) {
    if (kept) setKept(undefined);
    return undefined;
  }
  if (kept?.name === name) return kept.read;
  if (read) setKept({ name, read });
  return read ?? undefined;
}

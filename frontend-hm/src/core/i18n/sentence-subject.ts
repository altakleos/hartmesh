/** Only the translated stand-in may change case. A real name may even equal it. */
export function sentenceSubject(name: string | null, fallback: string) {
  return name ?? fallback.charAt(0).toUpperCase() + fallback.slice(1);
}

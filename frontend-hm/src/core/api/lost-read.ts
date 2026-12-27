/**
 * A read got no answer, or only a gateway's word that the server gave none. A
 * read that ran out of its own time, or was given up, is not one.
 */
export function isLostRead(error: unknown): boolean {
  if (error instanceof TypeError) return true;
  const status = (error as { status?: unknown } | null)?.status;
  return status === 502 || status === 503 || status === 504;
}

/** Such a read is tried again by itself after 0.5, 1 and 2 s; no other is. */
export const lostReadRetry = {
  retry: (failures: number, error: unknown) =>
    failures < 3 && isLostRead(error),
  retryDelay: (failures: number) => 500 * 2 ** failures,
};

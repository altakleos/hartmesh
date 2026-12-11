const failureListeners = new WeakMap<AbortSignal, () => void>();

export function observeThreadSearchFailure(
  signal: AbortSignal,
  onFailure: () => void,
) {
  failureListeners.set(signal, onFailure);
  return () => failureListeners.delete(signal);
}

export function reportThreadSearchFailure(
  signal: AbortSignal | null | undefined,
) {
  if (signal && !signal.aborted) failureListeners.get(signal)?.();
}

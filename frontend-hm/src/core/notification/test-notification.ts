import { useSyncExternalStore } from "react";

let failed = false;
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function markUnavailable(onFailure: () => void) {
  onFailure();
  if (failed) return;
  failed = true;
  for (const listener of listeners) listener();
}

/** A permissions grant can still leave the constructor unusable on this page. */
export function useTestNotificationFailure() {
  return useSyncExternalStore(
    subscribe,
    () => failed,
    () => false,
  );
}

export function sendTestNotification(
  title: string,
  body: string,
  onFailure: () => void,
): boolean {
  try {
    const notification = new Notification(title, { body });
    notification.onclick = () => {
      window.focus();
      notification.close();
    };
    notification.onerror = () => markUnavailable(onFailure);
    return true;
  } catch {
    markUnavailable(onFailure);
    return false;
  }
}

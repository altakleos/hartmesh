export function isNoticeButton(target: EventTarget | null): boolean {
  return (
    target instanceof Element &&
    target.closest("[data-sonner-toast] button:enabled") !== null
  );
}

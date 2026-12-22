import { expect, type Locator } from "@playwright/test";

/**
 * Gives every control of a window the focus, down and up again. The title and
 * the last buttons stay in view while the rest scrolls, and must cover none.
 */
export async function expectUncoveredFocus(window: Locator) {
  const covered = await window.evaluate(async (dialog) => {
    const controls = [
      ...dialog.querySelectorAll<HTMLElement>(
        "button, input, select, textarea, summary, a[href]",
      ),
    ].filter(
      (control) =>
        !control.matches(":disabled") && control.getClientRects().length > 0,
    );
    if (!controls.length) return ["no control"];
    const found: string[] = [];
    for (const control of [...controls, ...[...controls].reverse()]) {
      control.focus();
      await new Promise(requestAnimationFrame);
      const { left, right, top, bottom } = control.getBoundingClientRect();
      for (const y of [top + 3, (top + bottom) / 2, bottom - 3])
        if (
          !control.contains(document.elementFromPoint((left + right) / 2, y))
        ) {
          found.push(control.textContent?.trim() ?? control.id);
          break;
        }
    }
    return found;
  });
  expect(covered).toEqual([]);
}

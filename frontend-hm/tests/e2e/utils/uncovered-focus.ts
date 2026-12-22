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
        // What a closed `details` holds has a box too.
        !control.matches(":disabled") && control.checkVisibility(),
    );
    if (!controls.length) return ["no control"];
    const found: string[] = [];
    for (const control of [...controls, ...[...controls].reverse()]) {
      // A window opens with the focus on its first control, without scrolling
      // to it. Only a focus that arrives anew does.
      (document.activeElement as HTMLElement | null)?.blur();
      control.focus();
      await new Promise(requestAnimationFrame);
      const { left, right, top, bottom } = control.getBoundingClientRect();
      for (const y of [top + 3, (top + bottom) / 2, bottom - 3])
        if (
          !control.contains(document.elementFromPoint((left + right) / 2, y))
        ) {
          found.push(control.outerHTML.slice(0, 200));
          break;
        }
    }
    return found;
  });
  expect(covered).toEqual([]);
}

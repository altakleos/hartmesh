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
        // What a closed `details` holds has a box too. A switch in a form has a
        // hidden field beside it that nobody reaches.
        !control.matches(":disabled, [aria-hidden='true']") &&
        control.checkVisibility(),
    );
    if (!controls.length) return ["no control"];
    const found: string[] = [];
    for (const control of [...controls, ...[...controls].reverse()]) {
      // A window opens with the focus on its first control, without scrolling
      // to it. Only a focus that arrives anew does.
      (document.activeElement as HTMLElement | null)?.blur();
      control.focus();
      // WebKit can still be scrolling to the focus a frame later, so wait for
      // the control to come into the clear. One that stays covered fails.
      const limit = performance.now() + 1000;
      let clear = false;
      do {
        await new Promise(requestAnimationFrame);
        // A link in a text can take two lines, with nothing of it between them.
        const boxes = [...control.getClientRects()];
        clear =
          boxes.length > 0 &&
          boxes.every(({ left, right, top, bottom }) =>
            [top + 3, (top + bottom) / 2, bottom - 3].every((y) =>
              control.contains(
                document.elementFromPoint((left + right) / 2, y),
              ),
            ),
          );
      } while (!clear && performance.now() < limit);
      if (!clear) found.push(control.outerHTML.slice(0, 200));
    }
    return found;
  });
  expect(covered).toEqual([]);
}

import { expect, type Locator } from "@playwright/test";

/** Test the center and four corner pixels of a square in the browser's hit map. */
export async function expectPressableTarget(control: Locator, size: number) {
  await expect(control).toBeVisible();
  await expect(control).toBeEnabled();
  await control.scrollIntoViewIfNeeded();
  await expect
    .poll(() =>
      control.evaluate((element, minimum) => {
        const box = element.getBoundingClientRect();
        const x = (box.left + box.right) / 2;
        const y = (box.top + box.bottom) / 2;
        const start = (center: number) => center - minimum / 2 + 1;
        const end = (center: number) => center + minimum / 2 - 1;
        const samples = [
          [x, y],
          [start(x), start(y)],
          [end(x), start(y)],
          [start(x), end(y)],
          [end(x), end(y)],
        ];
        const misses = samples.flatMap(([px, py]) => {
          const hit = document.elementFromPoint(px!, py!);
          return element.contains(hit)
            ? []
            : [
                hit?.getAttribute("aria-label") ??
                  hit?.getAttribute("data-slot") ??
                  hit?.tagName ??
                  "outside the viewport",
              ];
        });
        const name =
          element.getAttribute("aria-label") ?? element.textContent?.trim();
        return misses.length
          ? { name, size: [box.width, box.height], misses }
          : null;
      }, size),
    )
    .toBeNull();
}

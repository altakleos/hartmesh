import { expect, type Locator, type Page } from "@playwright/test";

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

export async function pressControl(page: Page, control: Locator) {
  await expect(control).toBeVisible();
  const point = await control.evaluate(async (element) => {
    let previous = "";
    let unchanged = 0;
    let x = 0;
    let y = 0;
    const deadline = performance.now() + 3000;
    while (unchanged < 15 && performance.now() < deadline) {
      await new Promise(requestAnimationFrame);
      const { left, top, width, height } = element.getBoundingClientRect();
      x = left + width / 2;
      y = top + height / 2;
      const current = `${x}:${y}:${width}:${height}`;
      unchanged = current === previous ? unchanged + 1 : 0;
      previous = current;
    }
    return {
      x,
      y,
      hit: unchanged >= 15 && element.contains(document.elementFromPoint(x, y)),
      touch: matchMedia("(pointer: coarse)").matches,
    };
  });
  expect(point.hit).toBe(true);
  const pressedAt = performance.now();
  if (point.touch) await page.touchscreen.tap(point.x, point.y);
  else await page.mouse.click(point.x, point.y);
  return pressedAt;
}

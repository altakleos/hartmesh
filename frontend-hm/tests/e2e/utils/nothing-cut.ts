import { expect, type Page } from "@playwright/test";

/** Everything in the window on top can be read: nothing past its edge, nothing cut. */
export async function expectNothingCut(page: Page) {
  const problems = await page.evaluate(() => {
    const top = [...document.querySelectorAll("[role='dialog']")].at(-1)!;
    const edge = top.getBoundingClientRect().right + 0.5;
    return [...top.querySelectorAll<HTMLElement>("li, p, button, h2, dt, dd")]
      .filter((element) => {
        const { width, right } = element.getBoundingClientRect();
        return (
          width > 0 &&
          (right > edge ||
            (element.scrollWidth > element.clientWidth + 1 &&
              getComputedStyle(element).overflow !== "visible"))
        );
      })
      .map((element) => element.textContent);
  });
  expect(problems).toEqual([]);
}

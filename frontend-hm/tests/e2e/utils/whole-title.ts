import { expect, type Locator } from "@playwright/test";

/**
 * A window's title is what it asks, so no line of it is cut off, and what
 * stands under it can still be brought into view.
 */
export async function expectWholeTitle(window: Locator) {
  const cut = await window
    .getByRole("heading")
    .first()
    .evaluate((title) =>
      [title, ...title.querySelectorAll("*")].some(
        (part) =>
          part.scrollHeight - part.clientHeight > 1 &&
          getComputedStyle(part).overflowY !== "visible",
      ),
    );
  expect(cut).toBe(false);
  const first = window.locator("p").first();
  await first.scrollIntoViewIfNeeded();
  await expect(first).toBeInViewport();
}

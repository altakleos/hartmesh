import { expect, test } from "@playwright/test";

import { prepareTaskAttention } from "./utils/attention-tasks";

test("an opened result stays at its place and leaves the number @phone", async ({
  page,
}) => {
  const state = await prepareTaskAttention(page);
  await page.goto("/workspace/attention");
  const rows = page.locator("[data-input-row]");
  await expect(rows).toHaveCount(3);
  if (page.viewportSize()!.width < 1024)
    await expect(
      page.getByRole("button", { name: "Open the menu, 3 waiting for you" }),
    ).toBeVisible();
  const before = await rows.evaluateAll((all) =>
    all.map((row) => row.getAttribute("data-input-row")),
  );
  const result = rows.filter({ hasText: "New result" });
  await result.focus();
  await page.keyboard.press("Enter");

  await expect(page.getByText("All 40 shelves are counted.")).toBeVisible();
  await expect.poll(() => state.opened).toEqual(["e".repeat(32)]);
  await page.goBack();
  await expect(
    page.getByRole("tab", { name: "Waiting for you 2" }),
  ).toBeVisible();
  await expect(rows).toHaveCount(3);
  await expect(result).toContainText("New result · opened");
  expect(
    await rows.evaluateAll((all) =>
      all.map((row) => row.getAttribute("data-input-row")),
    ),
  ).toEqual(before);
  expect(
    await page.evaluate(
      () =>
        document.documentElement.scrollWidth -
        document.documentElement.clientWidth,
    ),
  ).toBe(0);

  await page.reload();
  await expect(rows).toHaveCount(2);
});

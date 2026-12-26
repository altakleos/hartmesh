import { expect, type Page } from "@playwright/test";

import { expectPressableTarget } from "./pressable-target";

/** In a low window, with a file in the box: the header hides nothing of the list. */
export async function expectSkillListBelowHeader(page: Page) {
  const box = page.getByRole("textbox", { name: "Message", exact: true });
  const list = page.getByRole("listbox", { name: "Skill suggestions" });
  const header = page.getByTestId("conversation-header");
  await page.setViewportSize({ width: 640, height: 360 });
  await expect(
    page.getByRole("button", { name: "Attach", exact: true }),
  ).toBeEnabled();
  await page
    .locator("input[type=file]")
    .first()
    .setInputFiles({
      name: "shelves.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("Shelf two."),
    });
  await expect(page.getByText("shelves.txt").first()).toBeAttached();
  for (const text of ["100%", "200%"]) {
    await page.evaluate(
      (size) =>
        document.documentElement.style.setProperty(
          "font-size",
          size,
          "important",
        ),
      text,
    );
    await box.fill("");
    await box.fill("/");
    // Once the skills are there, another entry is the first.
    await expect(list, text).toContainText("/data-analysis");
    await expect(async () => {
      const [top, edge] = await Promise.all([
        list.evaluate((part) => part.getBoundingClientRect().top),
        header.evaluate((part) => part.getBoundingClientRect().bottom),
      ]);
      expect(top, text).toBeGreaterThanOrEqual(edge);
    }).toPass({ timeout: 5000 });
    const entries = list.getByRole("option");
    for (const entry of [entries.first(), entries.last()]) {
      await entry.scrollIntoViewIfNeeded();
      await expectPressableTarget(entry, 44);
    }
  }
}

import { expect, type Page } from "@playwright/test";

/** Open Settings from the menu at the person's name. */
export async function openSettingsFromMenu(page: Page) {
  if (page.viewportSize()!.width < 1024)
    await page.locator("[data-sidebar='trigger']:visible").first().click();
  await page.getByRole("button", { name: "Settings and more" }).click();
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await expect(
    page.getByRole("dialog", { name: "Settings", exact: true }),
  ).toBeVisible();
}

/** A phone titles an open section with its own name. */
export async function openSettingsSection(page: Page, name: string) {
  await page
    .getByRole("navigation", { name: "Sections of Settings" })
    .getByRole("button", { name, exact: true })
    .click();
}

export const threeSizes = [
  [390, 844],
  [768, 1024],
  [1280, 800],
] as const;

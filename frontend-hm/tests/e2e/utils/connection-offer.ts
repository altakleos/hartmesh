import { expect, type Page } from "@playwright/test";

export function gmailOffer(page: Page) {
  return page.getByRole("complementary").filter({
    has: page.getByRole("heading", { name: "Connect Gmail?" }),
  });
}

export async function dismissSavedOffer(page: Page) {
  const offer = gmailOffer(page);
  await offer.getByRole("button", { name: "Not now" }).click();
  await expect(offer).toHaveCount(0);
  await page.reload();
  await expect(
    page.getByText("Connect Gmail and ask me again.", { exact: true }),
  ).toBeVisible();
  await expect(offer).toHaveCount(0);
}

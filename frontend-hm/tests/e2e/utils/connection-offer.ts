import { expect, type Page } from "@playwright/test";

export function savedOffer(page: Page, service: string) {
  return page.getByRole("complementary").filter({
    has: page.getByRole("heading", { name: `Connect ${service}?` }),
  });
}

export async function dismissSavedOffer(page: Page, service: string) {
  const offer = savedOffer(page, service);
  await offer.getByRole("button", { name: "Not now" }).click();
  await expect(offer).toHaveCount(0);
  await page.reload();
  await expect(
    page.getByText(`Connect ${service} and ask me again.`, { exact: true }),
  ).toBeVisible();
  await expect(offer).toHaveCount(0);
}

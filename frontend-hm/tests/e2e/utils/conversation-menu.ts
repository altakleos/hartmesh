import { expect, type Page } from "@playwright/test";

export async function openConversationMenu(page: Page) {
  const trigger = page.getByTestId("conversation-more");
  await expect(async () => {
    if ((await trigger.getAttribute("aria-expanded")) !== "true")
      await trigger.click();
    await expect(trigger).toHaveAttribute("aria-expanded", "true", {
      timeout: 1200,
    });
  }).toPass({ timeout: 8000 });
}

export async function chooseConversationAction(page: Page, testId: string) {
  await openConversationMenu(page);
  await page.getByTestId(testId).click();
}

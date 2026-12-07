import { readFile } from "node:fs/promises";

import { expect, test, type Locator, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

const threadId = "00000000-0000-0000-0000-000000004270";
const filenames = ["summary.md", "notes.md"];

async function openConversation(page: Page) {
  const files = filenames.map((name) => `/mnt/user-data/outputs/${name}`);
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: threadId,
        title: "Returned files",
        artifacts: files,
        messages: [
          {
            type: "human",
            id: "request",
            content: "Return the summary and notes.",
          },
          {
            type: "ai",
            id: "reply",
            content: "Here are the files.",
            additional_kwargs: { presented_files: files },
          },
        ],
      },
    ],
  });
  for (const name of filenames) {
    const url = `**/api/threads/${threadId}/artifacts/mnt/user-data/outputs/${name}`;
    await page.route(url, (route) =>
      route.fulfill({
        contentType: "text/markdown",
        body: `Preview of ${name}.`,
      }),
    );
    await page.context().route(`${url}?download=true`, (route) =>
      route.fulfill({
        contentType: "text/markdown",
        headers: { "Content-Disposition": `attachment; filename="${name}"` },
        body: `Preview of ${name}.`,
      }),
    );
  }
  await page.goto(`/workspace/chats/${threadId}`);
  await expect(
    page.getByRole("log").getByText(filenames[1]!, { exact: true }),
  ).toBeVisible();
}

async function tabTo(page: Page, target: Locator) {
  const stops: string[] = [];
  for (let index = 0; index < 65; index++) {
    if (await target.and(page.locator(":focus")).count()) return;
    await page.keyboard.press("Tab");
    stops.push(
      await page.evaluate(() => {
        const node = document.activeElement;
        if (!node || node === document.body) return "(document)";
        return (
          node.getAttribute("aria-label") ??
          node.textContent?.trim().slice(0, 50) ??
          node.tagName
        );
      }),
    );
  }
  expect(
    await target.and(page.locator(":focus")).count(),
    `Tab stops: ${stops.join(" → ")}`,
  ).toBe(1);
}

test("Tab opens returned files, Download stays separate, and closing restores focus", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await openConversation(page);
  const reply = page.getByRole("log");
  for (const [index, name] of filenames.entries()) {
    const opener = reply.getByRole("button", { name, exact: true });
    await tabTo(page, opener);
    await expect(opener).toBeFocused();
    await expect(opener).toHaveCSS("box-shadow", /.+rgb/);
    await page.keyboard.press(index === 0 ? "Enter" : "Space");
    const preview = page.locator("#artifacts");
    await expect(
      preview.getByText(`Preview of ${name}.`, { exact: true }),
    ).toBeVisible();
    await tabTo(
      page,
      preview.getByRole("button", { name: "Close", exact: true }),
    );
    await page.keyboard.press("Enter");
    await expect(opener).toBeFocused();
    await expect(
      preview.getByText(`Preview of ${name}.`, { exact: true }),
    ).toBeHidden();
    await page.keyboard.press("Tab");
    const download = reply
      .locator('[data-slot="card"]')
      .filter({ has: page.getByRole("button", { name, exact: true }) })
      .getByRole("link", { name: "Download" });
    await expect(download).toBeFocused();
    const downloaded = page.waitForEvent("download");
    await page.keyboard.press("Enter");
    const file = await downloaded;
    expect(file.suggestedFilename()).toBe(name);
    expect(await readFile(await file.path(), "utf8")).toBe(
      `Preview of ${name}.`,
    );
    await expect(
      preview.getByText(`Preview of ${name}.`, { exact: true }),
    ).toBeHidden();
  }
});

for (const width of [360, 1280]) {
  test.describe(`returned files at ${width}px`, () => {
    test.use({
      viewport: { width, height: width === 360 ? 640 : 800 },
      hasTouch: width === 360,
    });

    test(
      "pressing the card still opens the file",
      { tag: width === 360 ? "@phone" : [] },
      async ({ page }) => {
        await openConversation(page);
        const card = page
          .getByRole("log")
          .locator('[data-slot="card"]')
          .filter({ hasText: filenames[0]! });
        const description = card.locator('[data-slot="card-description"]');
        if (width === 360) await description.tap();
        else await description.click();
        await expect(
          page.getByText(`Preview of ${filenames[0]}.`, { exact: true }),
        ).toBeVisible();
      },
    );
  });
}

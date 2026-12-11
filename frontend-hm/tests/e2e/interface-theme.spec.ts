import { expect, test, type Page } from "@playwright/test";
import axe from "axe-core";

import {
  AGENT_ID,
  MOCK_THREAD_ID,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

async function expectReadable(page: Page) {
  await page.addScriptTag({ content: axe.source });
  const violations = await page.evaluate(async () => {
    const scanner = (window as unknown as { axe: typeof axe }).axe;
    const result = await scanner.run({ runOnly: ["color-contrast"] });
    return result.violations.flatMap((violation) =>
      violation.nodes.map((node) => ({
        target: node.target,
        detail: node.failureSummary,
      })),
    );
  });
  expect(violations).toEqual([]);
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(await page.evaluate(() => innerWidth));
  const sizes = await page
    .locator(
      'input:not([type="hidden"], [type="checkbox"], [type="radio"]), textarea, select',
    )
    .evaluateAll((fields) =>
      fields
        .filter((field) => field.getBoundingClientRect().width)
        .map((field) => parseFloat(getComputedStyle(field).fontSize)),
    );
  expect(
    sizes.every((size) => size >= 16),
    JSON.stringify(sizes),
  ).toBe(true);
}

test(
  "light is the default and a chosen dark theme persists",
  { tag: "@phone" },
  async ({ page }) => {
    await page.emulateMedia({ colorScheme: "dark" });
    await setupAgents(page);
    await page.goto("/workspace/chats/new?settings=appearance");
    await expect(page.locator("html")).toHaveClass(/\blight\b/);
    await page.getByRole("radio", { name: "Dark", exact: true }).check();
    await expect(page.locator("html")).toHaveClass(/\bdark\b/);
    await page.reload();
    await expect(page.locator("html")).toHaveClass(/\bdark\b/);
  },
);

for (const width of [360, 1280]) {
  for (const theme of ["light", "dark"]) {
    test(
      `workspace text and fields at ${width}px in ${theme}`,
      { tag: width === 360 ? "@phone" : [] },
      async ({ page }) => {
        test.setTimeout(90_000);
        await page.setViewportSize({
          width,
          height: width === 360 ? 640 : 800,
        });
        await page.addInitScript(
          (name) => localStorage.setItem("theme", name),
          theme,
        );
        await setupAgents(page, {
          messages: [
            {
              id: "question",
              type: "human",
              content: "How is the reading list?",
            },
            {
              id: "answer",
              type: "ai",
              content: "The reading list is ready to review.",
            },
          ],
        });
        for (const [path, title] of [
          ["/workspace/chats/new", null],
          [
            `/workspace/chats/${MOCK_THREAD_ID}`,
            "The reading list is ready to review.",
          ],
          ["/workspace/chats", "Chats"],
          ["/workspace/attention", "Attention"],
          ["/workspace/synths", "Synths"],
          [`/workspace/instances?instance=${AGENT_ID}`, "Researcher"],
          ["/workspace/files", "My files"],
          ["/workspace/scheduled-tasks", "Scheduled tasks"],
          ["/missing-address-for-test", "This address does not open a page."],
        ] as const) {
          await test.step(path, async () => {
            await page.goto(path);
            await expect(page.locator("html")).toHaveClass(
              new RegExp(`\\b${theme}\\b`),
            );
            if (title)
              await expect(
                page
                  .getByText(title, { exact: true })
                  .filter({ visible: true })
                  .first(),
              ).toBeVisible();
            else await expect(page.getByRole("textbox").first()).toBeVisible();
            await expectReadable(page);
          });
        }
        await page.goto("/workspace/chats/new?settings=list");
        const settings = page.getByRole("dialog", { name: "Settings" });
        await expect(settings).toBeVisible();
        const buttons = await settings
          .getByRole("navigation")
          .getByRole("button")
          .all();
        expect(buttons.length).toBeGreaterThan(0);
        for (const button of buttons) {
          await button.click();
          await expectReadable(page);
          if (width < 768)
            await page
              .getByRole("button", { name: "Back to Settings" })
              .click();
        }
      },
    );
  }
}

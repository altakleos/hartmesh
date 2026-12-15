import { expect, test, type Page } from "@playwright/test";

import { setupAgents } from "../e2e-real-backend/utils/compose-agents";

import { MOCK_THREAD_ID } from "./utils/mock-api";
import { pressControl } from "./utils/pressable-target";

const serverZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
const browserZone =
  serverZone === "America/Chicago" ? "UTC" : "America/Chicago";
const scheduledTasks = "/workspace/scheduled-tasks";
const newSchedule = `${scheduledTasks}?new=1`;
const destinations = [
  { name: "New chat", path: "/workspace/chats/new" },
  { name: "Chats", path: "/workspace/chats" },
  { name: "Files", path: "/workspace/files" },
  { name: "Synths", path: "/workspace/synths" },
  { name: "Attention", path: "/workspace/attention" },
];

function pageErrors(page: Page) {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  return errors;
}

async function checkBrowserZone(page: Page) {
  const actual = await page.evaluate(
    () => Intl.DateTimeFormat().resolvedOptions().timeZone,
  );
  expect(actual).toBe(browserZone);
  expect(actual).not.toBe(serverZone);
}

test.use({ timezoneId: browserZone });

test(
  "direct workspace visits hydrate with a different browser time zone",
  { tag: "@workspace-smoke" },
  async ({ context }) => {
    test.setTimeout(60_000);
    const pages = [
      ...destinations,
      { name: "Guide discussion", path: `/workspace/chats/${MOCK_THREAD_ID}` },
      { name: "Spaces", path: "/workspace/spaces" },
      { name: "New synth", path: "/workspace/synths/new" },
      { name: "Scheduled tasks", path: scheduledTasks },
      { name: "Scheduled tasks", path: newSchedule },
    ];
    for (const { name, path } of pages) {
      await test.step(path, async () => {
        const page = await context.newPage();
        const errors = pageErrors(page);
        try {
          await setupAgents(page);
          const response = await page.goto(path);
          expect(response?.ok()).toBe(true);
          await checkBrowserZone(page);
          // The server sends the product title. The page names itself after mounting.
          await expect(page).toHaveTitle(new RegExp(`^${name}(?: - |$)`));
          expect(errors).toEqual([]);
        } finally {
          await page.close();
        }
      });
    }
  },
);

test.describe("before browser scripts run", () => {
  test.use({ javaScriptEnabled: false });

  test(
    "the new schedule leaves its device zone blank",
    { tag: "@workspace-smoke" },
    async ({ page }) => {
      const response = await page.goto(newSchedule);
      expect(response?.ok()).toBe(true);
      await expect(page.getByTestId("schedule-timezone")).toBeVisible();
      await expect(page.getByTestId("schedule-timezone")).toHaveText("");
      await expect(page.getByTestId("schedule-preview")).toHaveText("");
    },
  );
});

for (const { name, path } of destinations) {
  test(
    `Scheduled tasks opens ${name} when browser and server time zones differ`,
    { tag: "@workspace-smoke" },
    async ({ page, isMobile, browserName }) => {
      await page.setViewportSize(
        isMobile
          ? browserName === "webkit"
            ? { width: 375, height: 667 }
            : { width: 360, height: 640 }
          : { width: 1280, height: 800 },
      );
      const errors = pageErrors(page);
      await setupAgents(page);
      await page.goto(newSchedule);
      await checkBrowserZone(page);
      await expect(page.getByTestId("schedule-preview")).toHaveText(
        new RegExp(
          "^Runs every day at 8:00 AM, " +
            (browserZone === "UTC" ? "UTC" : "Chicago time") +
            "\\. First: .+ at 8:00 AM\\.$",
        ),
      );
      await expect
        .soft(page.getByTestId("schedule-timezone"))
        .toHaveText(
          browserZone === "UTC"
            ? "Times are in UTC."
            : "Times are in Chicago time.",
          { timeout: 1000 },
        );
      expect.soft(errors).toEqual([]);
      if (isMobile) {
        await pressControl(
          page,
          page.getByRole("button", { name: "Open the menu" }),
        );
      }
      await pressControl(
        page,
        page
          .locator("#workspace-menu")
          .getByRole("link", { name, exact: true }),
      );
      await expect(page).toHaveURL(path);
      await expect(page.getByTestId("schedule-input")).toHaveCount(0);
      if (name === "New chat") {
        await expect(
          page.getByRole("textbox", { name: "Message" }),
        ).toBeVisible();
      } else {
        await expect(page).toHaveTitle(new RegExp(`^${name}\\b`));
      }
      if (isMobile) await expect(page.locator("#workspace-menu")).toBeHidden();
      expect(errors).toEqual([]);
    },
  );
}

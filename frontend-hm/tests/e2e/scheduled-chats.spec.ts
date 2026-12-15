import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

const scheduled = { deerflow_origin: { kind: "schedule" } };
const row = (i: number) => ({
  thread_id: "chat-" + i,
  title: "Dispatch " + i,
  updated_at: new Date(Date.UTC(2026, 0, 1, 0, 0, 150 - i)).toISOString(),
});
async function openMenu(page: Page) {
  const menu = page.locator("#workspace-menu");
  if (!(await menu.isVisible())) {
    const control = page.getByRole("button", {
      name: "Open the menu",
      exact: true,
    });
    await control.evaluate(async (el) => {
      // Wait for the new route to finish placing focus before using its menu.
      const start = performance.now();
      let frames = 0;
      let active = document.activeElement;
      while (frames < 15 || performance.now() - start < 250) {
        await new Promise(requestAnimationFrame);
        if (active !== document.activeElement) {
          frames = 0;
          active = document.activeElement;
        } else frames++;
      }
      if (el instanceof HTMLElement) el.focus({ preventScroll: true });
    });
    await expect(control).toBeFocused();
    await page.keyboard.press("Enter");
  }
  await expect(menu).toBeVisible();
  return menu;
}
test("Chats labels launch and destination rows without changing their targets @phone", async ({
  page,
}) => {
  const calls: string[] = [];
  page.on("request", (r) => {
    if (new URL(r.url()).pathname === "/api/scheduled-tasks")
      calls.push(r.url());
  });
  mockLangGraphAPI(page, {
    threads: [{ ...row(1), metadata: scheduled }, row(2), row(3)],
    scheduledTasks: [
      {
        id: "task",
        title: "Orders",
        thread_id: "chat-2",
        context_mode: "reuse_thread",
        prompt: "List orders",
        schedule_type: "cron",
        schedule_spec: { cron: "0 7 * * *" },
        timezone: "UTC",
        status: "paused",
        run_count: 0,
        next_run_at: null,
        last_run_at: null,
        last_run_id: null,
        last_error: null,
        created_at: "2026-01-01",
        updated_at: "2026-01-01",
      },
    ],
  });
  await page.goto("/workspace/chats");
  const links = page.locator("[data-chat-row-link]");
  await expect(links).toHaveCount(3);
  await expect(links.nth(0)).toHaveAccessibleName(
    /Dispatch 1.*Started by a scheduled task/,
  );
  await expect(links.nth(1)).toHaveAccessibleName(
    /Dispatch 2.*A scheduled task answers here/,
  );
  await expect(links.nth(2)).not.toContainText("scheduled task");
  await expect(links.nth(0).locator("svg")).toBeVisible();
  expect(calls).toHaveLength(1);
  await links.first().evaluate((el) => {
    if (el instanceof HTMLElement) el.focus({ preventScroll: true });
  });
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/chats\/chat-1$/);
  await expect(page.getByTestId("conversation-more")).toBeVisible();
  const menu = await openMenu(page);
  await expect(menu.getByText("Dispatch 2", { exact: true })).toBeVisible();
  await expect(menu.getByText("Dispatch 1", { exact: true })).toHaveCount(0);
});
test("recent chats load older conversations through pages of task launches @phone", async ({
  page,
}) => {
  const threads = Array.from({ length: 123 }, (_, i) => ({
    ...row(i),
    metadata: i < 120 ? scheduled : {},
  }));
  mockLangGraphAPI(page, { threads });
  await page.goto("/workspace/chats");
  const menu = await openMenu(page);
  for (const id of [120, 121, 122])
    await expect(
      menu.getByText("Dispatch " + id, { exact: true }),
    ).toBeVisible();
  await expect(menu.getByRole("link", { name: /Dispatch / })).toHaveCount(3);
});

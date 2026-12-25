import { expect, test, type Page } from "@playwright/test";

import type { AccountExportStatus } from "../../src/core/account-export/api";

import { mockLangGraphAPI } from "./utils/mock-api";
import { pressControl } from "./utils/pressable-target";

const title = "Download all my data";
const now = new Date();
const expires = new Date(now.valueOf() + 3_600_000);
const baseStatus: AccountExportStatus = {
  state: "ready",
  started_at: now.toISOString(),
  expires_at: expires.toISOString(),
  skipped: 0,
  progress: {
    conversations_total: 61,
    conversations_done: 23,
    files_total: 148,
    files_done: 0,
    bytes_total: 1_000_000,
    bytes_done: 0,
  },
  parts: [{ number: 1, size: 304_000_000, downloaded: false }],
};

async function mockExport(page: Page, status: AccountExportStatus | null) {
  mockLangGraphAPI(page);
  const state = {
    current: status ? structuredClone(status) : null,
    writes: [] as string[],
  };
  await page.route("**/api/account/export", async (route) => {
    const method = route.request().method();
    if (method !== "GET") state.writes.push(method);
    if (method === "DELETE") {
      state.current = null;
      return route.fulfill({ status: 204 });
    }
    if (method === "POST") {
      state.current = { ...baseStatus, state: "building", parts: [] };
      return route.fulfill({ status: 202, json: state.current });
    }
    return state.current
      ? route.fulfill({ json: state.current })
      : route.fulfill({ status: 404, json: { detail: "synthetic response" } });
  });
  await page.route("**/api/account/export/parts/*", async (route) => {
    const part = Number(
      new URL(route.request().url()).pathname.split("/").at(-1),
    );
    const file = state.current?.parts.find(({ number }) => number === part);
    if (file) file.downloaded = true;
    return route.fulfill({
      body: "Synthetic data",
      contentType: "application/octet-stream",
      headers: {
        "Content-Disposition": `attachment; filename="part-${part}.zip"`,
      },
    });
  });
  return state;
}

async function openAccountMenu(page: Page) {
  await page.goto("/workspace/chats/new");
  if ((page.viewportSize()?.width ?? 1280) < 1024) {
    await pressControl(
      page,
      page.locator("[data-sidebar='trigger']:visible").first(),
    );
  }
  await pressControl(
    page,
    page.getByRole("button", { name: /Settings and more/ }),
  );
}

async function openFromMenu(page: Page) {
  await openAccountMenu(page);
  const entry = page.getByRole("button", { name: title, exact: true });
  await pressControl(page, entry);
  await expect(
    page.getByRole("dialog", { name: title, exact: true }),
  ).toBeVisible();
  return entry;
}

test(
  "lists decimal sizes and reoffers files after downloading",
  { tag: "@phone" },
  async ({ page }) => {
    await page.clock.install();
    const exportJob = await mockExport(page, baseStatus);
    await openFromMenu(page);
    const sheet = page.getByRole("dialog", { name: title, exact: true });
    await expect(
      sheet.getByText(/Your download is ready. It has everything up to/),
    ).toBeVisible();
    await expect(
      sheet.getByText("Your download", { exact: true }),
    ).toBeVisible();
    await expect(sheet.getByText("304 MB", { exact: true })).toBeVisible();
    const what = sheet.locator("details summary");
    await expect(what).toHaveText("What is in it");
    await expect(sheet.locator("details")).not.toHaveAttribute("open");
    await what.focus();
    await page.keyboard.press("Enter");
    await expect(sheet.locator("details")).toHaveAttribute("open", "");
    await page.keyboard.press("Space");
    await expect(sheet.locator("details")).not.toHaveAttribute("open");
    await what.click();
    await expect(sheet.getByText(/A copy of what you have in/)).toBeVisible();

    const extra = { number: 2, size: 2_000_000_000, downloaded: false };
    exportJob.current!.parts.push(extra);
    await page.clock.fastForward(5_001);
    await expect(sheet.getByText("2 GB", { exact: true })).toBeVisible({
      timeout: 7000,
    });
    await expect(sheet.getByText(/Download both, then open/)).toBeVisible();
    for (const index of [1, 2]) {
      const part = sheet.getByRole("link", {
        name: `Download part ${index} of 2`,
      });
      const started = page.waitForEvent("download");
      await part.click();
      const saved = await started;
      expect(new URL(saved.url()).pathname).toBe(
        `/api/account/export/parts/${index}`,
      );
      // The browser owns attachment transfers. Model the server's acknowledgement
      // in the next status poll after the expected download has started.
      exportJob.current!.parts[index - 1]!.downloaded = true;
      await page.clock.fastForward(5_001);
      await expect(part).toHaveText("Downloaded", { timeout: 7000 });
    }
    exportJob.current!.parts.push({
      number: 3,
      size: 400_000,
      downloaded: false,
    });
    await page.clock.fastForward(5_001);
    await expect(sheet.getByText("less than 1 MB")).toBeVisible({
      timeout: 7000,
    });
    await expect(sheet.getByText(/Download each one, then open/)).toBeVisible();
    await expect(sheet.getByText(/MiB|GiB/)).toHaveCount(0);
  },
);

test(
  "stops and deletes without a confirmation and puts focus on Prepare",
  { tag: "@phone" },
  async ({ page }) => {
    const state = await mockExport(page, null);
    await openFromMenu(page);
    const sheet = page.getByRole("dialog", { name: title, exact: true });
    const prepare = sheet.getByRole("button", { name: "Prepare my download" });
    await prepare.click();
    const stop = sheet.getByRole("button", { name: "Stop preparing" });
    await expect(sheet.getByRole("progressbar")).toHaveAttribute(
      "aria-valuenow",
      "19",
    );
    await stop.click();
    await expect(
      sheet
        .getByRole("status")
        .filter({ hasText: "Stopped. Nothing was prepared." }),
    ).toBeVisible();
    await expect(prepare).toBeFocused();
    await expect(page.getByRole("alertdialog")).toHaveCount(0);
    state.current = structuredClone(baseStatus);
    await sheet.getByRole("button", { name: "Close" }).click();
    await page.getByRole("button", { name: title, exact: true }).click();
    await sheet.getByRole("button", { name: "Delete this download" }).click();
    await expect(
      sheet.getByText(
        "The download was deleted. Nothing in your account was deleted.",
      ),
    ).toBeVisible();
    await expect(prepare).toBeFocused();
    expect(state.writes).toEqual(["POST", "DELETE", "DELETE"]);
  },
);

test(
  "Back closes the download above the account menu and restores its opener",
  { tag: "@phone" },
  async ({ page }) => {
    await mockExport(page, { ...baseStatus, state: "building", parts: [] });
    const entry = await openFromMenu(page);
    const sheet = page.getByRole("dialog", { name: title, exact: true });
    await expect(
      sheet.getByText("You can close this and come back. It keeps going."),
    ).toBeVisible();
    const address = page.url();
    await page.goBack();
    await expect(sheet).toHaveCount(0);
    await expect(entry).toBeFocused();
    await expect(page).toHaveURL(address);
    await entry.click();
    await expect(sheet.getByRole("progressbar")).toBeVisible();
  },
);

test(
  "Back closes the download above Account and restores its opener",
  { tag: "@phone" },
  async ({ page }) => {
    await mockExport(page, baseStatus);
    await page.goto("/workspace/chats/new?settings=account");
    const settings = page.getByRole("dialog", { name: /^(Account|Settings)$/ });
    const entry = settings.getByRole("button", {
      name: /^Download all my data\b/,
    });
    await entry.click();
    const download = page.getByRole("dialog", { name: title, exact: true });
    await expect(
      download.getByRole("link", { name: "Download" }),
    ).toBeVisible();
    await page.goBack();
    await expect(download).toHaveCount(0);
    await expect(settings).toBeVisible();
    await expect(entry).toBeFocused();
    await expect(page).toHaveURL(/settings=account/);
  },
);

test(
  "keeps the administrator support link pressable without another feature request",
  { tag: "@phone" },
  async ({ page }) => {
    await mockExport(page, {
      ...baseStatus,
      state: "failed",
      error: { code: "no_space", detail: "synthetic server detail" },
      parts: [],
    });
    let featureReads = 0;
    await page.route("**/api/features", (route) => {
      featureReads += 1;
      return route.fulfill({
        json: {
          agents_api: { enabled: false },
          branding: {
            provider: {
              display_name: "Example Provider",
              support_url: "https://support.example.test/",
            },
          },
        },
      });
    });
    // The page's line about the models loads late and reads the features, then this.
    const lastPart = page.waitForResponse("**/api/ai-models/summary");
    await openAccountMenu(page);
    const entry = page.getByRole("button", { name: title, exact: true });
    await lastPart;
    expect(featureReads).toBeGreaterThan(0);
    await expect(entry).toBeVisible();
    const before = featureReads;
    await entry.click();
    const sheet = page.getByRole("dialog", { name: title, exact: true });
    const link = sheet.getByRole("link", { name: /Example Provider/ });
    await expect(link).toHaveAttribute("href", "https://support.example.test/");
    await expect(link).toBeVisible();
    expect(
      await link.evaluate((node) => {
        const minimum = matchMedia("(width < 768px), (pointer: coarse)").matches
          ? 44
          : 36;
        return node.getBoundingClientRect().height >= minimum;
      }),
    ).toBe(true);
    expect(featureReads).toBe(before);
  },
);

for (const [width, height] of [
  [320, 640],
  [360, 480],
  [360, 640],
  [375, 640],
  [768, 800],
  [1280, 800],
] as const) {
  test(
    `keeps each download foot control in view at ${width} by ${height}`,
    { tag: "@phone" },
    async ({ page }) => {
      test.setTimeout(90_000);
      const state = await mockExport(page, baseStatus);
      await page.addInitScript(() => localStorage.setItem("theme", "system"));
      const cases: [AccountExportStatus | null, string][] = [
        [null, "Prepare my download"],
        [{ ...baseStatus, state: "building", parts: [] }, "Stop preparing"],
        [
          {
            ...baseStatus,
            parts: Array.from({ length: 10 }, (_, n) => ({
              number: n + 1,
              size: 304_000_000,
              downloaded: false,
            })),
          },
          "Delete this download",
        ],
        [{ ...baseStatus, state: "failed", parts: [] }, "Try again"],
      ];
      await page.setViewportSize({ width, height });
      for (const theme of ["light", "dark"] as const) {
        await page.emulateMedia({ colorScheme: theme });
        for (const [job, action] of cases) {
          state.current = structuredClone(job);
          await openFromMenu(page);
          const sheet = page.getByRole("dialog", { name: title, exact: true });
          await expect(page.locator("html")).toHaveClass(
            new RegExp(`(?:^|\\s)${theme}(?:\\s|$)`),
          );
          const button = sheet
            .locator('[data-slot="dialog-footer"]')
            .getByRole("button", { name: action, exact: true });
          await expect(button).toBeInViewport({ ratio: 1 });
          const size = await sheet.evaluate((node) => ({
            height: node.getBoundingClientRect().height,
            width: node.clientWidth,
            scroll: node.scrollWidth,
            controls: Array.from(
              node.querySelectorAll("button,a,summary"),
              (control) => control.getBoundingClientRect().height,
            ).filter(Boolean),
            minimum: matchMedia("(width < 768px), (pointer: coarse)").matches
              ? 44
              : 36,
          }));
          expect(size.height).toBeLessThanOrEqual(height - 23.9);
          expect(size.scroll).toBeLessThanOrEqual(size.width + 1);
          expect(
            size.controls.every((value) => value >= size.minimum - 0.01),
            JSON.stringify(size),
          ).toBe(true);
        }
      }
    },
  );
}

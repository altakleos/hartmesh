import { test, expect, type Locator, type Page } from "@playwright/test";

import { account, companyApps } from "./utils/company-apps";

const CHANNELS = "/workspace/chats/new?settings=channels";
const OPEN = "https://chat.example.test/to";
const CODE = "Ab_-0123456789abcdefghijklmnopqrstuvwxyzABCDEFGH";

/** Tab until the control has the focus, as somebody without a mouse does. */
async function tabTo(page: Page, control: Locator, webkit: boolean) {
  for (let press = 0; press < 40; press++) {
    if (await control.evaluate((element) => element === document.activeElement))
      return;
    await page.keyboard.press(webkit ? "Alt+Tab" : "Tab");
  }
  await expect(control).toBeFocused();
}

const sideways = (page: Page) =>
  page
    .getByRole("dialog")
    .evaluate((dialog) =>
      Math.max(
        document.documentElement.scrollWidth - innerWidth,
        ...[dialog, ...dialog.querySelectorAll("section, p, code, button")].map(
          (element) =>
            element.clientWidth > 1
              ? element.scrollWidth - element.clientWidth
              : 0,
        ),
      ),
    );

for (const [width, height, zh] of [
  [360, 720, false],
  [768, 1024, true],
  [1280, 800, false],
] as const)
  test(`@workspace-smoke a person connects by keyboard at ${width} px, Chinese ${zh}`, async ({
    page,
    context,
    browserName,
  }) => {
    const webkit = browserName === "webkit";
    const say = (en: string, cn: string) => (zh ? cn : en);
    await page.setViewportSize({ width, height });
    // Only what is copied within a press counts: nothing may be awaited.
    await page.addInitScript(() => {
      const native = document.execCommand.bind(document);
      const copies: boolean[] = [];
      Object.assign(window, { copies });
      document.execCommand = (command: string) => {
        const copied = native(command);
        copies.push(copied);
        return copied;
      };
      Object.defineProperty(navigator, "clipboard", {
        value: { writeText: () => Promise.reject(new Error("refused")) },
      });
    });
    const copies = () =>
      page.evaluate(() => (window as unknown as { copies: boolean[] }).copies);
    await context.route(`${OPEN}**`, (route) =>
      route.fulfill({ contentType: "text/html", body: "<title>app</title>" }),
    );
    const state = await companyApps(page, {
      zh,
      admin: false,
      apps: [
        {
          provider: "slack",
          display_name: "Slack",
          bot_name: "Skipper",
          open: OPEN,
          find: { en: "search for Skipper there", zh: "在那里搜索 Skipper" },
        },
      ],
    });
    let confirmed = false;
    await page.route("**/api/channels/slack/connect", (route) =>
      route.fulfill({
        json: {
          provider: "slack",
          code: CODE,
          attempt_id: "receipt",
          expires_in: 600,
        },
      }),
    );
    await page.route("**/api/channels/slack/connect/receipt", (route) =>
      route.fulfill({ json: { connection_id: confirmed ? "first" : null } }),
    );
    await page.goto(CHANNELS);
    const panel = page.getByRole("dialog");
    const button = (name: string) =>
      panel.getByRole("button", { name, exact: true });
    async function press(control: Locator) {
      await tabTo(page, control, webkit);
      await page.keyboard.press("Enter");
    }
    async function pressToOpen(control: Locator) {
      const popup = page.waitForEvent("popup");
      await press(control);
      const opened = await popup;
      expect(opened.url()).toBe(OPEN);
      expect(await opened.evaluate(() => window.opener)).toBeNull();
      await opened.close();
    }
    const row = panel.getByRole("button", { name: /^Slack/ });
    await row.focus();
    await page.keyboard.press("Enter");
    await press(button(say("Connect Slack", "连接 Slack")));
    await expect(panel.getByText(`connect ${CODE}`)).toBeVisible();
    const copyAndOpen = button(say("Copy and open Slack", "复制并打开 Slack"));
    await expect(copyAndOpen).toBeInViewport({ ratio: 1 });
    // A finger has 44 px for the small link, above and below its line.
    const small = button(say("Copy the message", "复制消息"));
    expect(
      await small.evaluate((link) => {
        const box = link.getBoundingClientRect();
        const middle = box.top + box.height / 2;
        return [-21, 21].every(
          (away) =>
            document.elementFromPoint(box.left + 4, middle + away) === link,
        );
      }),
    ).toBe(true);
    await pressToOpen(copyAndOpen);
    await expect(
      button(say("Copied. Open Slack again", "已复制。再次打开 Slack")),
    ).toBeVisible();
    await press(button(say("Copy the message", "复制消息")));
    expect(await copies()).toEqual([true, true]);
    expect(await sideways(page)).toBeLessThanOrEqual(1);

    state.accounts = [account()];
    confirmed = true;
    await expect(panel.getByText(say("Try it now", "现在试一试"))).toBeVisible({
      timeout: 10_000,
    });
    await pressToOpen(copyAndOpen);
    expect(await copies()).toEqual([true, true, true]);
    expect(await sideways(page)).toBeLessThanOrEqual(1);
    await press(button(say("Done", "完成")));
    await expect(
      panel.getByText(
        say("Write to Skipper in Slack.", "在 Slack 中向 Skipper 发送消息。"),
      ),
    ).toBeVisible();
    await pressToOpen(button(say("Open Slack", "打开 Slack")));
    expect(await sideways(page)).toBeLessThanOrEqual(1);
  });

test("@workspace-smoke nothing is opened where copying is refused", async ({
  page,
}) => {
  await page.addInitScript(() => {
    document.execCommand = () => false;
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: () => Promise.reject(new Error("refused")) },
    });
  });
  await companyApps(page, {
    admin: false,
    apps: [{ provider: "slack", display_name: "Slack", open: OPEN }],
  });
  await page.route("**/api/channels/slack/connect", (route) =>
    route.fulfill({
      json: {
        provider: "slack",
        code: CODE,
        attempt_id: "receipt",
        expires_in: 600,
      },
    }),
  );
  await page.route("**/api/channels/slack/connect/receipt", (route) =>
    route.fulfill({ json: { connection_id: null } }),
  );
  await page.goto(`${CHANNELS}&chat_app=slack`);
  const panel = page.getByRole("dialog");
  await panel.getByRole("button", { name: "Connect Slack" }).click();
  await panel.getByRole("button", { name: "Copy and open Slack" }).click();
  await expect(panel.getByRole("alert")).toHaveText(
    "Select the message and copy it.",
  );
  await expect(panel.locator("code")).toBeFocused();
  expect(
    await page.evaluate(() => window.getSelection()!.toString()),
  ).toContain(CODE);
  expect(page.context().pages()).toHaveLength(1);
});

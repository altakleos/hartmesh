import { expect, test, type Locator, type Page } from "@playwright/test";

import { refreshAccount } from "../e2e-real-backend/utils/compose-agents";

import { companyApps } from "./utils/company-apps";
import { expectPressableTarget, pressControl } from "./utils/pressable-target";

const LONG_NAME = "Alexandrina Featherstonehaugh-Montgomery of the workshop";

/** A bot that Telegram no longer lets in: the person has to paste a new token. */
const bot = (overrides: Record<string, unknown> = {}) => ({
  id: "link-a",
  bot_id: 1,
  agent_kind: "lead_agent",
  agent_ref: "lead_agent",
  agent_name: "HartMesh",
  bot_username: "fixture_bot",
  bot_name: "HartMesh",
  url: "https://t.me/fixture_bot",
  origin: "pasted",
  managed_by: null,
  can_manage_bots: false,
  bind_mode: "code",
  state: "connected",
  health: "token_rejected",
  connected_as: "Robin",
  connect_expires_at: null,
  profile_synced: true,
  acts_paused_since: null,
  probing_ended: false,
  limited_since: null,
  delivery_pending: 0,
  delivery_degraded: false,
  delivery_failed: 0,
  webhook_host: null,
  topics_enabled: false,
  policy: null,
  last_update_at: null,
  created_at: "2026-01-01T00:00:00Z",
  ...overrides,
});

const signIn = (...names: string[]) => ({
  enabled: true,
  reason: null,
  attention: names.length,
  attention_services: names,
});

/**
 * A page starts with the server's own administrator and draws everything anew
 * for the account it reads. A menu opened before that would close again.
 */
async function asReader(page: Page, load: () => Promise<unknown>) {
  const hydrated = page.waitForResponse(
    (response) => new URL(response.url()).pathname === "/api/features",
  );
  await load();
  await hydrated;
  await refreshAccount(page);
}

type Options = NonNullable<Parameters<typeof companyApps>[1]>;
async function open(page: Page, options: Options, name = "Robin Vale") {
  const state = await companyApps(page, options);
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      json: {
        id: state.admin ? "default" : "member",
        name,
        email: "robin@example.test",
        system_role: state.admin ? "admin" : "user",
        needs_setup: false,
      },
    }),
  );
  await asReader(page, () => page.goto("/workspace/chats/new"));
  return state;
}

/** The person comes back to this page after a repair somewhere else. */
const comeBack = (page: Page) =>
  page.evaluate(() =>
    document.dispatchEvent(new Event("visibilitychange", { bubbles: true })),
  );

/** Nothing is measured while a sheet or a dialog still moves. */
const still = (scope: Locator) =>
  scope.evaluate(async (element) => {
    await Promise.allSettled(
      element.getAnimations({ subtree: true }).map((a) => a.finished),
    );
  });

const trigger = (page: Page) =>
  page.locator("[data-sidebar='trigger']:visible").first();
const nameButton = (page: Page) =>
  page.getByRole("button", { name: /Settings and more|设置及更多/ });
const mark = (control: Locator) => control.locator("[data-mark='attention']");

/** On a phone and a tablet the menu is a sheet that has to be opened first. */
async function openMenu(page: Page, name = "Robin Vale") {
  if (page.viewportSize()!.width < 1024)
    await pressControl(page, trigger(page));
  await expect(nameButton(page)).toHaveAccessibleName(new RegExp(name));
  await still(page.locator("#workspace-menu"));
}

const box = async (control: Locator) => (await control.boundingBox())!;

/** At the right: after the words, before the arrow, beside neither. */
async function expectPlaceOfMark(control: Locator, words: Locator) {
  await expect(mark(control)).toBeVisible();
  const [button, dot, text, arrow] = await Promise.all([
    box(control),
    box(mark(control)),
    box(words),
    box(control.locator("svg").last()),
  ]);
  expect(dot.x).toBeGreaterThanOrEqual(text.x + text.width - 1);
  expect(dot.x + dot.width).toBeLessThanOrEqual(arrow.x);
  expect(arrow.x + arrow.width).toBeLessThanOrEqual(button.x + button.width);
  expect(dot.width).toBeGreaterThan(0);
  expect(dot.width).toBeCloseTo(dot.height, 0);
}
const sideways = (scope: Locator) =>
  scope.evaluate((root) =>
    Math.max(
      document.documentElement.scrollWidth - innerWidth,
      ...[root, ...root.querySelectorAll("button, nav, ul, li")].map(
        (element) => element.scrollWidth - element.clientWidth,
      ),
    ),
  );

const EVERYTHING: Options = {
  apps: [
    { provider: "slack", display_name: "Slack", connected_count: 2 },
    { provider: "discord", display_name: "Discord", running: false },
  ],
  bots: [bot()],
  features: {
    connection_sign_in: signIn("Sample Mail"),
    ai_models_attention: true,
  },
};

for (const [width, height] of [
  [320, 568],
  [360, 640],
  [768, 1024],
  [1280, 800],
] as const)
  for (const zh of [false, true])
    test(`@workspace-smoke the mark and its names hold at ${width}x${height}, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      test.skip(isMobile !== width < 768, "The other projects show this size");
      test.setTimeout(60_000);
      await page.setViewportSize({ width, height });
      await open(page, { ...EVERYTHING, zh }, LONG_NAME);
      const say = (en: string, cn: string) => (zh ? cn : en);
      const names = say(
        "To check: Telegram, Discord, Sample Mail, and AI models",
        "需要处理：Telegram、Discord、Sample Mail和AI 模型",
      );
      for (const large of [false, true]) {
        if (large) {
          await asReader(page, () => page.goto("/workspace/chats/new"));
          await page.addStyleTag({
            content: "html{font-size:200%!important}",
          });
        }
        const touch = await page.evaluate(
          () => innerWidth < 768 || matchMedia("(pointer: coarse)").matches,
        );
        await openMenu(page, LONG_NAME);
        const control = nameButton(page);
        await expect(control).toHaveAccessibleName(
          zh ? /。4 项需要处理$/ : /\. 4 to check$/,
        );
        await expectPlaceOfMark(control, control.getByText(LONG_NAME));
        await expectPressableTarget(control, 44);
        await expect(
          page.getByText(say("Channels", "渠道"), { exact: true }),
        ).toHaveCount(0);

        await pressControl(page, control);
        const dialog = page.getByRole("dialog", { name: LONG_NAME });
        const settings = dialog.getByRole("button", {
          // The names are read after a pause, not run into the word before.
          name: new RegExp(`^${say("Settings", "设置")}\\s+${names}$`),
        });
        await expect(settings).toBeVisible();
        await still(dialog);
        const line = settings.getByText(names, { exact: true });
        await line.scrollIntoViewIfNeeded();
        await expect(line).toBeInViewport({ ratio: 1 });
        await expect(line).toHaveClass(/(?:^| )text-warn(?: |$)/);
        const word = await box(
          settings.getByText(say("Settings", "设置"), { exact: true }),
        );
        expect((await box(line)).y).toBeGreaterThanOrEqual(
          word.y + word.height - 1,
        );
        await expectPlaceOfMark(settings, line);
        await expectPressableTarget(settings, touch ? 44 : 36);
        expect(await sideways(dialog)).toBeLessThanOrEqual(1);

        await pressControl(page, settings);
        const list = page.getByRole("navigation", {
          name: say("Sections of Settings", "设置分类"),
        });
        const value = list.getByText(
          say("To check: Telegram and Discord", "需要处理：Telegram和Discord"),
        );
        await value.scrollIntoViewIfNeeded();
        await expect(value).toBeVisible();
        // The names are read whole, not cut off at the end of a line.
        expect(
          await value.evaluate((node) => node.scrollWidth - node.clientWidth),
        ).toBeLessThanOrEqual(1);
        const models = list.getByRole("button", {
          name: say("AI models", "AI 模型"),
        });
        await models.scrollIntoViewIfNeeded();
        await expect(models).toContainText(say("Needs attention", "需要处理"));
        await expect(mark(models)).toBeVisible();
        expect(await sideways(list)).toBeLessThanOrEqual(1);
      }
    });

for (const several of [false, true])
  test(`@workspace-smoke following the marks opens the token window of the broken bot, several apps ${several}`, async ({
    page,
  }) => {
    await open(page, {
      admin: false,
      bots: [bot()],
      apps: several ? [{ provider: "slack", display_name: "Slack" }] : [],
    });
    await openMenu(page);
    await pressControl(page, nameButton(page));
    await expect(page.getByText("To check: Telegram")).toBeVisible();
    await pressControl(
      page,
      page
        .getByRole("dialog", { name: "Robin Vale" })
        .getByRole("button", { name: /^Settings/ }),
    );
    const row = page
      .getByRole("navigation", { name: "Sections of Settings" })
      .getByRole("button", { name: several ? "Channels" : "Telegram" });
    await expect(row).toContainText(
      several ? "To check: Telegram" : "1 to check",
    );
    await pressControl(page, row);
    if (several)
      await pressControl(
        page,
        page.getByRole("button", { name: /^Telegram\s*1 to check$/ }),
      );
    await expect(
      page.getByRole("button", { name: /Paste a new token/ }),
    ).toBeVisible();
  });

test("@workspace-smoke the keyboard goes from the name to Settings and back", async ({
  page,
}) => {
  await open(page, EVERYTHING);
  await openMenu(page);
  const control = nameButton(page);
  await control.evaluate((node: HTMLElement) =>
    node.focus({ preventScroll: true }),
  );
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", { name: "Robin Vale" });
  const settings = dialog.getByRole("button", { name: /^Settings\s+To check/ });
  await expect(settings).toBeVisible();
  await still(dialog);
  const there = () =>
    settings.evaluate((node) => node === document.activeElement);
  const all = await dialog.getByRole("button").count();
  for (let step = 0; step < all && !(await there()); step++)
    await page.keyboard.press("Tab");
  await expect(settings).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(
    page.viewportSize()!.width < 1024 ? trigger(page) : control,
  ).toBeFocused();
});

for (const [width, height, zh] of [
  [320, 568, false],
  [360, 640, false],
  [320, 568, true],
] as const)
  test(`@workspace-smoke large text at ${width} px leaves what has the focus below the title, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    test.skip(!isMobile, "The other projects show a wide screen");
    await page.setViewportSize({ width, height });
    await open(page, { ...EVERYTHING, zh }, LONG_NAME);
    await page.addStyleTag({ content: "html{font-size:200%!important}" });
    await openMenu(page, LONG_NAME);
    await nameButton(page).scrollIntoViewIfNeeded();
    await pressControl(page, nameButton(page));
    const dialog = page.getByRole("dialog", { name: LONG_NAME });
    await expect(
      dialog.getByText(zh ? /^需要处理/ : /^To check/),
    ).toBeVisible();
    await still(dialog);

    // Close stands beside the title and stays there; the rest scrolls under it.
    const all = await dialog.getByRole("button").count();
    const rows = await dialog
      .locator("button:not([data-slot='dialog-close'])")
      .allTextContents();
    expect(rows).toHaveLength(4);
    for (const key of ["Tab", "Shift+Tab"]) {
      const reached = new Set<string>();
      for (let step = 0; step <= all; step++) {
        await page.keyboard.press(key);
        const focused = dialog.locator("button:focus");
        await expect(focused).toHaveCount(1);
        if (
          await focused.evaluate((node) => node.dataset.slot === "dialog-close")
        )
          continue;
        const words = (await focused.textContent())!;
        reached.add(words);
        await expect
          .poll(
            async () => {
              const [row, title, view] = await Promise.all([
                box(focused),
                box(dialog.locator("[data-slot='dialog-header']")),
                box(dialog),
              ]);
              const past = (pixels: number) => Math.max(0, Math.round(pixels));
              return {
                behindTitle: past(title.y + title.height - row.y),
                belowWindow: past(row.y + row.height - view.y - view.height),
              };
            },
            { message: `${key} to "${words}"`, timeout: 3000 },
          )
          .toEqual({ behindTitle: 0, belowWindow: 0 });
      }
      expect([...reached].sort()).toEqual([...rows].sort());
    }
  });

test("@workspace-smoke coming back to the browser leaves the account window where it was read", async ({
  page,
  isMobile,
}) => {
  test.skip(!isMobile, "The other projects show a wide screen");
  await page.setViewportSize({ width: 320, height: 568 });
  await open(page, EVERYTHING, LONG_NAME);
  await page.addStyleTag({ content: "html{font-size:200%!important}" });
  await openMenu(page, LONG_NAME);
  await nameButton(page).scrollIntoViewIfNeeded();
  await pressControl(page, nameButton(page));
  const dialog = page.getByRole("dialog", { name: LONG_NAME });
  const settings = dialog.getByRole("button", { name: /^Settings/ });
  await still(dialog);
  // Away and back with the keys, so that the focus is one that is shown.
  await settings.focus();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Shift+Tab");
  await expect(settings).toBeFocused();
  expect(
    await settings.evaluate((node) => node.matches(":focus-visible")),
  ).toBe(true);
  // The person reads on to the end, and the focus stays behind.
  const [before, after] = await settings.evaluate((node) => {
    const window_ = node.closest('[role="dialog"]')!;
    window_.scrollTop = window_.scrollHeight;
    const read = window_.scrollTop;
    // What a browser sends to what has the focus when its window returns.
    node.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
    return [read, window_.scrollTop];
  });
  expect(after).toBe(before);
});

test("@workspace-smoke nothing moves when the mark comes or goes", async ({
  page,
}) => {
  const state = await open(page, { bots: [bot()] }, LONG_NAME);
  await openMenu(page, LONG_NAME);
  const control = nameButton(page);
  await expect(mark(control)).toBeVisible();
  const marked = {
    button: await box(control),
    text: await box(control.getByText(LONG_NAME)),
  };
  // Repaired in another window: the mark goes without a press or a reload.
  state.bots = [bot({ health: "ok" })];
  await comeBack(page);
  await expect(mark(control)).toHaveCount(0);
  await expect(control).toHaveAccessibleName(/Settings and more$/);
  expect({
    button: await box(control),
    text: await box(control.getByText(LONG_NAME)),
  }).toEqual(marked);

  // The same in the window: what stands under "Settings" keeps its place.
  state.bots = [bot()];
  await asReader(page, () => page.reload());
  await openMenu(page, LONG_NAME);
  await expect(mark(nameButton(page))).toBeVisible();
  await pressControl(page, nameButton(page));
  const dialog = page.getByRole("dialog", { name: LONG_NAME });
  const next = dialog.getByRole("button", { name: "Download all my data" });
  await expect(dialog.getByText("To check: Telegram")).toBeVisible();
  await still(dialog);
  const before = await box(next);
  state.bots = [bot({ health: "ok" })];
  await comeBack(page);
  await expect(dialog.getByText(/To check/)).toHaveCount(0);
  expect(await box(next)).toEqual(before);
  // Without a fault the word stands in the middle, over no blank line.
  const row = dialog.getByRole("button", { name: "Settings", exact: true });
  const [whole, word] = await Promise.all([
    box(row),
    box(row.getByText("Settings", { exact: true })),
  ]);
  expect(
    Math.abs(whole.y + whole.height / 2 - word.y - word.height / 2),
  ).toBeLessThan(2);
});

test("@workspace-smoke the phone menu button stays unmarked", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 640 });
  await open(page, EVERYTHING);
  await openMenu(page);
  await expect(mark(nameButton(page))).toBeVisible();
  await page.keyboard.press("Escape");
  const button = page.getByRole("button", {
    name: "Open the menu",
    exact: true,
  });
  await expect(button).toBeFocused();
  await expect(page.locator("[data-mark='attention']")).toHaveCount(0);
});

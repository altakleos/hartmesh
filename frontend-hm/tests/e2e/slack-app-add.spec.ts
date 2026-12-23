import {
  expect as shared,
  test,
  type Locator,
  type Page,
} from "@playwright/test";

import { account, companyApps, type CompanyApp } from "./utils/company-apps";
import { settled, sideways, SIZES } from "./utils/low-rows";
import {
  expectPressableTarget,
  pressConfirm,
  pressControl,
} from "./utils/pressable-target";
import { expectUncoveredFocus } from "./utils/uncovered-focus";
import { expectWholeTitle } from "./utils/whole-title";

// The longest walks take over 20 seconds in WebKit on two processors.
test.describe.configure({ timeout: 60_000 });
// A page loaded from its address takes up to 5 seconds there.
const expect = shared.configure({ timeout: 15_000 });

const LIST = "/workspace/chats/new?settings=channels&chat_app=company";
const SETUP = `${LIST}/slack/setup`;
const SLACK = "https://sign-in.example.com/slack/authorize";
const OFFER = {
  in_use: null as "own" | "provider" | null,
  workspace: null as { id: string; name: string } | null,
  state: "open",
  tested: true,
  own_offered: true,
};
type Slack = CompanyApp & { shared_app?: Partial<typeof OFFER> };

const fresh = (offer: Partial<typeof OFFER> = {}): Slack => ({
  provider: "slack",
  display_name: "Slack",
  configured: false,
  shared_app: { ...OFFER, ...offer },
});
const inUse = (whose: "own" | "provider"): Slack => ({
  provider: "slack",
  display_name: "Slack",
  configured: true,
  connected_count: whose === "own" ? 1 : 0,
  bot_name: "Skipper",
  shared_app: { ...OFFER, in_use: whose },
});

/** An installation whose way to Slack leads to a page that stands for Slack. */
async function start(page: Page, slack: Slack, zh = false) {
  const state = await companyApps(page, {
    zh,
    apps: [slack],
    accounts: slack.configured ? [account()] : [],
  });
  const server = {
    state,
    returned: null as string | null,
    question: null as {
      id: string;
      workspace: { id: string; name: string };
    } | null,
    /** Refuses the way to Slack, and "Use", with this. */
    refusal: null as { status: number; reason: string } | null,
    /** Holds the answer of the way to Slack. */
    hold: null as Promise<void> | null,
    acts: [] as string[],
  };
  await page.route("**/api/channels/slack/app/return", (route) => {
    const { returned, question } = server;
    server.returned = null;
    return route.fulfill({
      json: {
        returned: returned && { outcome: returned },
        question: question && {
          ...question,
          expires_at: "2030-01-01T00:00:00Z",
        },
      },
    });
  });
  await page.route("**/api/channels/slack/app/sign-in", async (route) => {
    server.acts.push("sign-in");
    await server.hold;
    const { refusal } = server;
    if (refusal)
      return route.fulfill({
        status: refusal.status,
        json: { reason: refusal.reason },
      });
    return route.fulfill({ json: { authorize_url: SLACK } });
  });
  await page.route("**/api/channels/slack/app", (route) => {
    server.acts.push("use");
    if (server.refusal)
      return route.fulfill({
        status: server.refusal.status,
        json: { reason: server.refusal.reason },
      });
    server.question = null;
    state.apps = [inUse("provider")];
    return route.fulfill({ json: { outcome: "added" } });
  });
  await page.route("**/api/channels/slack/app/held/*", (route) => {
    server.acts.push("cancel");
    server.question = null;
    return route.fulfill({ status: 204 });
  });
  await page.route(SLACK, (route) => {
    const back = (at: string) =>
      new URL(`${LIST}/slack/${at}&channel_return=1`, base(page)).href;
    return route.fulfill({
      contentType: "text/html",
      body: `<a href="${back("setup")}">Come back</a> <a href="${back("ready")}">Allow</a>`,
    });
  });
  return server;
}
let home = "";
const base = (page: Page) => home || page.url();

const button = (inside: Locator | Page, name: string) =>
  inside.getByRole("button", { name, exact: true });
const heading = (page: Page, name: string) =>
  page.getByRole("dialog").getByRole("heading", { name, exact: true });
const go = async (page: Page, address: string) => {
  await page.goto(address);
  home = new URL(page.url()).origin;
};
const largeText = (page: Page) =>
  page.addStyleTag({ content: "html{font-size:200%!important}" });

async function tabTo(page: Page, control: Locator, webkit: boolean) {
  for (let press = 0; press < 40; press++) {
    if (await control.evaluate((element) => element === document.activeElement))
      return;
    await page.keyboard.press(webkit ? "Alt+Tab" : "Tab");
  }
  await expect(control).toBeFocused();
}

for (const [width, height, zh] of [
  [360, 640, false],
  [768, 1024, true],
  [1280, 800, false],
] as const)
  test(`@workspace-smoke Slack is added by keyboard at ${width} px, Chinese ${zh}`, async ({
    page,
    browserName,
  }) => {
    const webkit = browserName === "webkit";
    const say = (en: string, cn: string) => (zh ? cn : en);
    await page.setViewportSize({ width, height });
    const server = await start(page, fresh(), zh);
    const title = heading(
      page,
      say("Add HartMesh to Slack", "将 HartMesh 添加到 Slack"),
    );
    const add = button(page, say("Add to Slack", "添加到 Slack"));
    const flip = page.getByRole("switch", {
      name: say("Switch Slack on for the company", "为公司开启 Slack"),
    });
    const refused = page.getByText(
      say(
        "Slack was not added. You pressed Cancel there.",
        "未添加 Slack。你在 Slack 中点击了取消。",
      ),
    );

    // Switching on an app that is not set up leads to its page.
    await go(page, LIST);
    await flip.focus();
    await page.keyboard.press("Space");
    await expect(title).toBeFocused();
    await expect(page).toHaveURL(/slack(\/|%2F)setup$/);
    let release!: () => void;
    server.hold = new Promise((resolve) => (release = resolve));
    await tabTo(page, add, webkit);
    await expect(add).toBeInViewport({ ratio: 1 });
    await page.keyboard.press("Enter");
    const opening = button(page, say("Opening Slack…", "正在打开 Slack…"));
    await expect(opening).toBeFocused();
    await page.keyboard.press("Enter");
    release();
    await expect(page).toHaveURL(SLACK);
    expect(server.acts).toEqual(["sign-in"]);

    // Back from Slack without an answer: the page as it was left.
    await page.goBack();
    await expect(add).toBeEnabled();
    await expect(refused).toHaveCount(0);
    await tabTo(page, add, webkit);
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(SLACK);

    // Cancel at Slack.
    server.returned = "declined";
    await page.getByRole("link", { name: "Come back" }).press("Enter");
    await expect(refused).toBeVisible();
    await expect(title).toBeFocused();
    await expect(page).toHaveURL(/slack(\/|%2F)setup$/);
    // One step back is the list, as before the way to Slack.
    await page.goBack();
    await expect(flip).toBeVisible();
    await page.goForward();
    await expect(title).toBeFocused();
    await expect(refused).toHaveCount(0);
    await page.reload();
    await expect(add).toBeVisible();
    await expect(refused).toHaveCount(0);

    // Allow.
    await tabTo(page, add, webkit);
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(SLACK);
    server.returned = "added";
    server.state.apps = [inUse("provider")];
    await page.getByRole("link", { name: "Allow" }).press("Enter");
    await expect(
      page.getByText(say("Slack is on.", "Slack 已开启。")),
    ).toBeVisible();
    await expect(heading(page, "Slack")).toBeFocused();
    await expect(page).toHaveURL(/slack(\/|%2F)ready$/);
    const done = button(page, say("Done", "完成"));
    await tabTo(page, done, webkit);
    await page.keyboard.press("Enter");
    await expect(flip).toBeChecked();
  });

test("@workspace-smoke Settings close onto the product after the way back", async ({
  page,
  isMobile,
}) => {
  const server = await start(page, fresh());
  server.returned = "declined";
  await go(page, SETUP + "&channel_return=1");
  await expect(page.getByRole("dialog").getByRole("alert")).toBeVisible();
  // No step loads the product anew.
  await page.evaluate(() => (document.documentElement.id = "same-document"));
  // The page, the list of apps, Channels; a phone has the sections before it.
  for (let step = 0; step < (isMobile ? 4 : 3); step++) {
    await expect(page.getByRole("dialog")).toBeVisible();
    await page.goBack();
  }
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page).toHaveURL(/\/workspace\/chats\/new$/);
  await expect(page.locator("#same-document")).toHaveCount(1);
});

for (const [width, height] of SIZES)
  for (const large of [false, true])
    test(`@workspace-smoke a refusal does not move the button at ${width} px, large text ${large}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      const server = await start(page, fresh({ tested: false }));
      server.refusal = { status: 502, reason: "sign-in-unreachable" };
      await go(page, SETUP);
      const add = button(page, "Add to Slack");
      await expect(add).toBeVisible();
      if (large) await largeText(page);
      await settled(page.getByRole("dialog"));
      // The larger text moves the page some frames later.
      await add.evaluate(async (element) => {
        for (let frame = 0; frame < 15; frame++)
          await new Promise(requestAnimationFrame);
        element.scrollIntoView({ block: "nearest" });
      });
      await pressControl(page, add);
      const before = (await add.boundingBox())!;
      const alert = page.getByRole("dialog").getByRole("alert");
      await expect(alert).toContainText("If it goes on, tell Harbor Support.");
      await expect(add).toBeFocused();
      const after = (await add.boundingBox())!;
      expect(Math.abs(after.y - before.y)).toBeLessThanOrEqual(1);
      expect(await sideways(page.getByRole("dialog"))).toBeLessThanOrEqual(1);
      // The same point reaches the button again.
      await pressControl(page, add);
      await expect.poll(() => server.acts.length).toBe(2);
    });

for (const [width, height] of SIZES)
  for (const large of [false, true])
    test(`@workspace-smoke a refusal does not move the question's button at ${width} px, large text ${large}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      const server = await start(page, inUse("own"));
      server.question = {
        id: "held-1",
        workspace: { id: "T2", name: "Maple Works" },
      };
      server.refusal = { status: 502, reason: "sign-in-unreachable" };
      await go(page, SETUP);
      const question = page.getByRole("dialog", { name: "Use another Slack?" });
      const use = button(question, "Use Maple Works");
      await expect(use).toBeVisible();
      if (large) await largeText(page);
      await settled(question);
      await use.evaluate(async (element) => {
        for (let frame = 0; frame < 15; frame++)
          await new Promise(requestAnimationFrame);
        element.scrollIntoView({ block: "nearest" });
      });
      const before = (await use.boundingBox())!;
      for (const acts of [1, 2]) {
        await pressConfirm(page, use);
        const alert = question.getByRole("alert");
        await expect(alert).toContainText(
          "If it goes on, tell Harbor Support.",
        );
        await expect(use).toBeFocused();
        expect(server.acts).toHaveLength(acts);
        const after = (await use.boundingBox())!;
        expect(Math.abs(after.y - before.y)).toBeLessThanOrEqual(1);
        await expect(alert).toBeInViewport();
        const top = (await question.boundingBox())!.y;
        expect(top).toBeGreaterThanOrEqual(0);
      }
    });

const STATES = {
  offered: fresh({ tested: false }),
  approval: fresh(),
  "workspace-taken": fresh(),
  organisation: fresh(),
  "state-expired": fresh(),
  stopped: fresh({ state: "stopped" }),
} satisfies Record<string, Slack>;
for (const [width, height] of SIZES)
  for (const zh of [false, true])
    test(`@workspace-smoke each page fits at ${width} px${width === 320 ? ", large text" : ""}, Chinese ${zh}`, async ({
      page,
      hasTouch,
    }) => {
      await page.setViewportSize({ width, height });
      const server = await start(page, fresh(), zh);
      for (const [name, slack] of Object.entries(STATES)) {
        server.state.apps = [slack];
        server.returned =
          name === "offered" || name === "stopped" ? null : name;
        await go(page, SETUP + "&channel_return=1");
        const panel = page.getByRole("dialog");
        const instead = button(
          panel,
          zh ? "改用自己的 Slack 应用" : "Use your own Slack app instead",
        );
        await expect(instead).toBeVisible();
        if (name !== "offered")
          await expect(panel.getByRole("alert")).toBeVisible();
        if (width === 320) await largeText(page);
        await settled(panel);
        expect(await sideways(panel)).toBeLessThanOrEqual(1);
        const act =
          name === "stopped"
            ? button(panel, zh ? "完成" : "Done")
            : button(panel, zh ? "添加到 Slack" : "Add to Slack");
        for (const control of [instead, act]) {
          await control.evaluate((part) =>
            part.scrollIntoView({ block: "center" }),
          );
          await expectPressableTarget(control, hasTouch ? 44 : 32);
          expect(await sideways(control)).toBeLessThanOrEqual(0);
        }
      }
    });

for (const [width, height] of SIZES)
  for (const zh of [false, true])
    test(`@workspace-smoke the question about another workspace at ${width} px, Chinese ${zh}`, async ({
      page,
      browserName,
      hasTouch,
    }) => {
      const say = (en: string, cn: string) => (zh ? cn : en);
      await page.setViewportSize({ width, height });
      const server = await start(page, inUse("own"), zh);
      const name = "Maple Works and Warehouse";
      const asked = { id: "held-1", workspace: { id: "T2", name } };
      server.question = asked;
      server.returned = "other-workspace";
      await go(page, SETUP + "&channel_return=1");
      const question = page.getByRole("dialog", {
        name: say("Use another Slack?", "使用另一个 Slack？"),
      });
      const cancel = button(question, say("Cancel", "取消"));
      const use = button(question, say(`Use ${name}`, `使用 ${name}`));
      const title = heading(
        page,
        say("Change the Slack keys", "更改 Slack 的密钥"),
      );
      await expect(question).toBeVisible();
      await expect(cancel).toBeFocused();
      if (width === 320) await largeText(page);
      await settled(question);
      await expectWholeTitle(question);
      await expectUncoveredFocus(question);
      expect(await sideways(question)).toBeLessThanOrEqual(1);
      for (const act of [cancel, use])
        await expectPressableTarget(act, hasTouch ? 44 : 32);
      expect(server.acts).toEqual([]);

      await tabTo(page, use, browserName === "webkit");
      await page.keyboard.press("Enter");
      await expect(
        page.getByText(say("Slack is on.", "Slack 已开启。")),
      ).toBeVisible();
      await expect(heading(page, "Slack")).toBeFocused();
      expect(server.acts).toEqual(["use"]);
      await page.goBack();
      await expect(
        page.getByRole("switch", {
          name: say("Switch Slack on for the company", "为公司开启 Slack"),
        }),
      ).toBeVisible();

      // It is asked until it is answered.
      server.acts = [];
      server.state.apps = [inUse("own")];
      server.question = asked;
      await go(page, SETUP);
      await expect(question).toBeVisible();
      await page.reload();
      await expect(question).toBeVisible();
      await expect(cancel).toBeFocused();
      await page.keyboard.press("Enter");
      await expect(question).toHaveCount(0);
      await expect(title).toBeFocused();
      await expect.poll(() => server.acts).toEqual(["cancel"]);

      // Escape and Back are a Cancel too.
      for (const leave of [
        () => page.keyboard.press("Escape"),
        () => page.goBack(),
      ]) {
        server.acts = [];
        server.question = asked;
        await page.reload();
        await expect(question).toBeVisible();
        await settled(question);
        await leave();
        await expect(question).toHaveCount(0);
        await expect(title).toBeFocused();
        await expect.poll(() => server.acts).toEqual(["cancel"]);
      }
    });

test("@workspace-smoke the company's own app is one link away and back", async ({
  page,
}) => {
  await start(page, fresh());
  await go(page, LIST);
  await pressControl(page, button(page, "Set up: Slack"));
  await pressControl(page, button(page, "Use your own Slack app instead"));
  await expect(heading(page, "Set up Slack")).toBeFocused();
  await page.reload();
  await expect(button(page, "Save and start")).toBeVisible();
  await pressControl(page, button(page, "Back to the simple way"));
  await expect(heading(page, "Add HartMesh to Slack")).toBeFocused();
  await pressControl(page, button(page, "Use your own Slack app instead"));
  await expect(heading(page, "Set up Slack")).toBeFocused();
  await page.goBack();
  await expect(button(page, "Set up: Slack")).toBeVisible();
});

test("@workspace-smoke the button gives way once the provider has stopped its app", async ({
  page,
}) => {
  const server = await start(page, fresh({ own_offered: false }));
  await go(page, SETUP);
  const add = button(page, "Add to Slack");
  await expect(add).toBeVisible();
  await expect(button(page, "Use your own Slack app instead")).toHaveCount(0);
  server.refusal = { status: 409, reason: "sign-in-stopped" };
  server.state.apps = [fresh({ own_offered: false, state: "stopped" })];
  await pressControl(page, add);
  await expect(page.getByRole("dialog").getByRole("alert")).toContainText(
    "HartMesh can't be added to Slack right now.",
  );
  await expect(add).toHaveCount(0);
  await expect(heading(page, "Add HartMesh to Slack")).toBeFocused();
});

import {
  expect as shared,
  test,
  type Locator,
  type Page,
} from "@playwright/test";

import { account, companyApps, type CompanyApp } from "./utils/company-apps";
import {
  expectLowRow,
  lowRow,
  settled,
  sideways,
  SIZES,
} from "./utils/low-rows";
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
  in_use: "provider" as "own" | "provider" | null,
  workspace: { id: "T1", name: "Maple Works" } as {
    id: string;
    name: string;
  } | null,
  state: "open",
  tested: true,
  own_offered: true,
  removed: false,
  kept: false,
};
type Slack = CompanyApp & {
  shared_app?: Partial<typeof OFFER>;
  reason?: string;
};
const theirs = (
  offer: Partial<typeof OFFER> = {},
  changes: Partial<Slack> = {},
): Slack => ({
  provider: "slack",
  display_name: "Slack",
  configured: true,
  connected_count: 4,
  bot_name: "Skipper",
  shared_app: { ...OFFER, ...offer },
  ...changes,
});
const down = (offer: Partial<typeof OFFER>, reason: string) =>
  theirs(offer, { running: false, reason });
const own = () => theirs({ in_use: "own", workspace: null });

/** An installation whose way to Slack leads to a page that stands for Slack. */
async function start(page: Page, slack: Slack, zh = false, admin = true) {
  const state = await companyApps(page, {
    zh,
    admin,
    apps: [slack],
    accounts: [account()],
  });
  const server = {
    state,
    returned: null as string | null,
    question: null as object | null,
    /** Refuses every change with this. */
    refusal: null as { status: number; reason: string } | null,
    acts: [] as string[],
  };
  const act = async (
    path: string,
    name: string,
    change: () => Record<string, unknown> | null,
  ) =>
    page.route(`**/api/channels/slack/app${path}`, (route) => {
      server.acts.push(
        name || (route.request().method() === "PUT" ? "back" : "disconnect"),
      );
      if (server.refusal)
        return route.fulfill({
          status: server.refusal.status,
          json: { reason: server.refusal.reason },
        });
      const answer = change();
      return route.fulfill(answer ? { json: answer } : { status: 204 });
    });
  await act("", "", () => {
    if (server.acts.at(-1) === "back") {
      state.apps = [own()];
      return { outcome: "own" };
    }
    state.apps = [
      theirs(
        { in_use: null, workspace: null },
        { configured: false, connected_count: 0 },
      ),
    ];
    state.accounts = [];
    return null;
  });
  await act("/kept", "keys", () => {
    state.apps = [theirs()];
    return null;
  });
  await act("/sign-in", "sign-in", () => ({ authorize_url: SLACK }));
  await page.route("**/api/channels/slack/app/return", (route) => {
    const { returned } = server;
    server.returned = null;
    return route.fulfill({
      json: {
        returned: returned && { outcome: returned },
        question: server.question,
      },
    });
  });
  await page.route(SLACK, (route) => {
    const back = (at: string) => `${home}${LIST}/slack/${at}&channel_return=1`;
    return route.fulfill({
      contentType: "text/html",
      body: `<a href="${back("setup")}">Come back</a> <a href="${back("ready")}">Allow</a>`,
    });
  });
  return server;
}
let home = "";
const go = async (page: Page, address: string) => {
  await page.goto(address);
  home = new URL(page.url()).origin;
};
const button = (inside: Locator | Page, name: string) =>
  inside.getByRole("button", { name, exact: true });
const heading = (page: Page, name: string) =>
  page.getByRole("dialog").getByRole("heading", { name, exact: true });
const largeText = async (page: Page, control: Locator) => {
  await page.addStyleTag({ content: "html{font-size:200%!important}" });
  // The larger text moves the page some frames later.
  await control.evaluate(async () => {
    for (let frame = 0; frame < 15; frame++)
      await new Promise(requestAnimationFrame);
  });
};
async function tabTo(page: Page, control: Locator, webkit: boolean) {
  for (let press = 0; press < 40; press++) {
    if (await control.evaluate((element) => element === document.activeElement))
      return;
    await page.keyboard.press(webkit ? "Alt+Tab" : "Tab");
  }
  await expect(control).toBeFocused();
}

for (const [width, height, zh, large] of [
  [360, 640, false],
  [768, 1024, true],
  [1280, 800, false],
  [320, 650, true, true],
  [360, 640, false, true],
  [768, 1024, false, true],
] as const)
  test(`@workspace-smoke Slack changes its app and back by keyboard at ${width} px, Chinese ${zh}${large ? " at 200%" : ""}`, async ({
    page,
    browserName,
  }) => {
    const webkit = browserName === "webkit";
    const say = (en: string, cn: string) => (zh ? cn : en);
    await page.setViewportSize({ width, height });
    if (large)
      await page.addInitScript(() =>
        document.addEventListener("DOMContentLoaded", () =>
          document.documentElement.style.setProperty(
            "font-size",
            "200%",
            "important",
          ),
        ),
      );
    const server = await start(page, theirs({ kept: true }), zh);
    const list = heading(page, say("Apps for the company", "公司的应用"));
    const here = page.getByText(
      say(
        "HartMesh is in your company's Slack.",
        "HartMesh 已在贵公司的 Slack 中。",
      ),
    );
    const press = async (control: Locator) => {
      await tabTo(page, control, webkit);
      await expect(control).toBeInViewport({ ratio: 1 });
      await page.keyboard.press("Enter");
    };
    const cancel = say("Cancel", "取消");
    // The focus starts on "Cancel", and what it confirms stands above that.
    const confirm = async (control: Locator) => {
      await expect(button(page, cancel)).toBeFocused();
      await page.keyboard.press("Shift+Tab");
      await expect(control).toBeFocused();
      await page.keyboard.press("Enter");
    };

    await go(page, LIST);
    await press(button(page, say("Details: Slack", "详情：Slack")));
    await expect(heading(page, "Slack")).toBeFocused();
    await expect(here).toBeVisible();
    await page.reload();
    await expect(here).toBeVisible();

    // Asked, left, asked again and done.
    const back = button(page, say("Switch back", "切换回去"));
    const question = page.getByRole("dialog", {
      name: say(
        "Switch back to your old Slack app?",
        "切换回旧的 Slack 应用？",
      ),
    });
    await press(back);
    await expect(button(question, cancel)).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(question).toHaveCount(0);
    await expect(back).toBeFocused();
    await press(back);
    await expect(question).toBeVisible();
    await page.goBack();
    await expect(question).toHaveCount(0);
    await expect(here).toBeVisible();
    expect(server.acts).toEqual([]);
    await press(back);
    await confirm(button(question, say("Switch back", "切换回去")));
    await expect(
      page.getByText(
        say("Slack uses your own app again.", "Slack 已重新使用自己的应用。"),
      ),
    ).toBeVisible();
    await expect(list).toBeFocused();
    expect(server.acts).toEqual(["back"]);

    // The simpler way: cancelled at Slack, then allowed.
    server.acts = [];
    await press(button(page, say("Change setup: Slack", "更改设置：Slack")));
    const change = button(page, say("Switch", "切换"));
    const go_on = button(page, say("Go on to Slack", "前往 Slack"));
    await press(change);
    await confirm(go_on);
    await expect(page).toHaveURL(SLACK);
    server.returned = "declined";
    await page.getByRole("link", { name: "Come back" }).press("Enter");
    await expect(
      page.getByText(
        say(
          "Slack was not added. You pressed Cancel there.",
          "未添加 Slack。你在 Slack 中点击了取消。",
        ),
      ),
    ).toBeVisible();
    await expect(
      heading(page, say("Change the Slack keys", "更改 Slack 的密钥")),
    ).toBeFocused();
    await press(change);
    await confirm(go_on);
    await expect(page).toHaveURL(SLACK);
    server.returned = "added";
    server.state.apps = [theirs({ kept: true })];
    await page.getByRole("link", { name: "Allow" }).press("Enter");
    await expect(
      page.getByText(say("Slack is on.", "Slack 已开启。")),
    ).toBeVisible();
    expect(server.acts).toEqual(["sign-in", "sign-in"]);
    await page.goBack();

    // Disconnected.
    server.acts = [];
    await press(button(page, say("Details: Slack", "详情：Slack")));
    const leave = say("Disconnect Slack", "断开 Slack");
    await press(button(page, leave));
    await confirm(
      button(
        page.getByRole("dialog", {
          name: say("Disconnect Slack?", "断开 Slack？"),
        }),
        leave,
      ),
    );
    await expect(
      page.getByText(
        say(
          "Slack is disconnected, and so is every account.",
          "Slack 已断开，所有账号也已断开连接。",
        ),
      ),
    ).toBeVisible();
    await expect(list).toBeFocused();
    expect(server.acts).toEqual(["disconnect"]);
  });

for (const [width, height] of SIZES)
  for (const large of [false, true])
    test(`@workspace-smoke removed keys leave nothing to press under the pointer at ${width} px, large text ${large}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      const server = await start(page, theirs({ kept: true }));
      await go(page, SETUP);
      const remove = button(page, "Remove its keys");
      await expect(remove).toBeVisible();
      if (large) await largeText(page, remove);
      await settled(page.getByRole("dialog"));
      await remove.evaluate((element) =>
        element.scrollIntoView({ block: "center" }),
      );
      const at = await remove.evaluate((element) => {
        const { left, top, width, height } = element.getBoundingClientRect();
        return { x: left + width / 2, y: top + height / 2 };
      });
      await pressControl(page, remove);
      await expect(
        page.getByText("The keys of the old app are removed."),
      ).toBeVisible();
      await expect(heading(page, "Slack")).toBeFocused();
      const under = await page.evaluate(
        ({ x, y }) =>
          document.elementFromPoint(x, y)?.closest("button, a")?.textContent ??
          "",
        at,
      );
      expect(under).toBe("");
      await page.mouse.click(at.x, at.y);
      await expect(page.getByRole("dialog")).toHaveCount(1);
      expect(server.acts).toEqual(["keys"]);
    });

type Asked = {
  entry: Slack;
  /** What opens it, and where. Without: it is there by itself. */
  opener?: ["button" | "switch", string];
  at?: string;
  title: string;
  confirm: string;
};
// Every question of the chat apps.
const ASKED: Record<string, Asked> = {
  "the simpler way": {
    entry: own(),
    opener: ["button", "Switch"],
    title: "Switch to the simpler way?",
    confirm: "Go on to Slack",
  },
  "the way back": {
    entry: theirs({ kept: true }),
    opener: ["button", "Switch back"],
    title: "Switch back to your old Slack app?",
    confirm: "Switch back",
  },
  "Disconnect Slack": {
    entry: theirs({ kept: true }),
    opener: ["button", "Disconnect Slack"],
    title: "Disconnect Slack?",
    confirm: "Disconnect Slack",
  },
  "another Slack": {
    entry: own(),
    title: "Use another Slack?",
    confirm: "Use Birch Studio",
  },
  "Remove the keys": {
    entry: own(),
    opener: ["button", "Remove the keys"],
    title: "Remove the Slack keys?",
    confirm: "Remove the keys",
  },
  "Switch off": {
    entry: theirs(),
    at: LIST,
    opener: ["switch", "Switch Slack on for the company"],
    title: "Switch Slack off?",
    confirm: "Switch off",
  },
  "Disconnect an account": {
    entry: theirs(),
    at: LIST.replace("company", "slack"),
    opener: ["button", "Disconnect"],
    title: "Disconnect this Slack account?",
    confirm: "Disconnect",
  },
};
/** Notes in the page when a question came, and when it was pressed after that. */
const watchQuestion = (page: Page, large: boolean) =>
  page.addInitScript((big) => {
    const seen = window as unknown as { came?: number; pressed?: number };
    const look = () => {
      if (big) document.documentElement.style.fontSize = "200%";
      const asks = [...document.querySelectorAll("[role=dialog]")].some(
        (window) =>
          (window.querySelector("h2")?.textContent ?? "").endsWith("?"),
      );
      if (!asks) seen.came = undefined;
      else seen.came ??= performance.now();
      requestAnimationFrame(look);
    };
    requestAnimationFrame(look);
    addEventListener(
      "pointerdown",
      (event) => {
        if (seen.came !== undefined) seen.pressed ??= event.timeStamp;
      },
      true,
    );
  }, large);
/** How long the question had been there when it was first pressed. */
const pressedAfter = (page: Page) =>
  page.evaluate(() => {
    const { came, pressed } = window as unknown as {
      came?: number;
      pressed?: number;
    };
    return pressed === undefined ? 0 : pressed - (came ?? pressed);
  });
const middle = async (control: Locator) =>
  control.evaluate((element) => {
    const { left, top, width, height } = element.getBoundingClientRect();
    return [left + width / 2, top + height / 2] as const;
  });

for (const [name, asked] of Object.entries(ASKED))
  for (const [width, height] of [
    [320, 568],
    [360, 640],
    [768, 1024],
    [820, 1180],
    [1280, 800],
  ] as const)
    for (const large of [false, true])
      test(`@workspace-smoke a double press confirms nothing: ${name}, at ${width} px, large text ${large}`, async ({
        page,
        hasTouch,
      }) => {
        await page.setViewportSize({ width, height });
        await watchQuestion(page, large);
        // Its own copy: an act changes it.
        const server = await start(page, structuredClone(asked.entry));
        if (!asked.opener)
          server.question = {
            id: "held-1",
            workspace: { id: "T2", name: "Birch Studio" },
          };
        const changes: string[] = [];
        page.on("request", (request) => {
          if (
            request.method() !== "GET" &&
            request.url().includes("/channels/")
          )
            changes.push(request.method());
        });
        const tap = ([x, y]: readonly [number, number]) =>
          hasTouch ? page.touchscreen.tap(x, y) : page.mouse.click(x, y);
        const question = page.getByRole("dialog", { name: asked.title });
        const confirm = button(question, asked.confirm);
        /** Opens the question; answers with where it was pressed for that. */
        const ask = async () => {
          await go(page, asked.at ?? SETUP);
          if (!asked.opener) return undefined;
          const [role, label] = asked.opener;
          const opener = page.getByRole(role, { name: label, exact: true });
          await expect(opener).toBeVisible();
          await settled(page.getByRole("dialog"));
          await opener.evaluate(async (element) => {
            for (let frame = 0; frame < 5; frame++)
              await new Promise(requestAnimationFrame);
            element.scrollIntoView({ block: "center" });
          });
          const at = await middle(opener);
          await tap(at);
          return at;
        };
        // On a busy machine the second press can come too late to be one.
        const early = async (second: () => Promise<void>) => {
          await expect(async () => {
            changes.length = 0;
            await second();
            expect(await pressedAfter(page)).toBeLessThan(420);
          }).toPass({ timeout: 40_000 });
          await page.evaluate(async () => {
            for (let frame = 0; frame < 5; frame++)
              await new Promise(requestAnimationFrame);
          });
          expect(changes).toEqual([]);
        };

        if (asked.opener)
          await early(async () => {
            const at = await ask();
            await question.waitFor();
            await tap(at!);
          });
        await early(async () => {
          await ask();
          await confirm.waitFor();
          await confirm.evaluate((element) =>
            element.scrollIntoView({ block: "nearest" }),
          );
          await tap(await middle(confirm));
        });
        await expect(button(question, "Cancel")).toBeFocused();
        await pressConfirm(page, confirm);
        await expect.poll(() => changes.length).toBe(1);
      });

test("@workspace-smoke a press that began before the question does not count", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 640 });
  const server = await start(page, theirs({ kept: true }));
  await go(page, SETUP);
  const opener = button(page, "Disconnect Slack");
  const question = page.getByRole("dialog", { name: "Disconnect Slack?" });
  const confirm = button(question, "Disconnect Slack");
  await pressControl(page, opener);
  await expect(confirm).toBeVisible();
  await settled(question);
  const at = await middle(confirm);
  await page.keyboard.press("Escape");
  await expect(question).toHaveCount(0);
  await expect(opener).toBeFocused();
  await page.mouse.move(...at);
  await page.mouse.down();
  await opener.focus();
  await page.keyboard.press("Enter");
  await expect(confirm).toBeVisible();
  await confirm.evaluate(async () => {
    const from = performance.now();
    while (performance.now() - from < 700)
      await new Promise(requestAnimationFrame);
  });
  await page.mouse.up();
  await expect(button(question, "Cancel")).toBeFocused();
  expect(server.acts).toEqual([]);
  await pressControl(page, confirm);
  await expect.poll(() => server.acts).toEqual(["disconnect"]);
});

const QUESTIONS = {
  switch: {
    entry: own,
    link: "Switch",
    title: "Switch to the simpler way?",
    confirm: "Go on to Slack",
  },
  disconnect: {
    entry: () => theirs({ kept: true }),
    link: "Disconnect Slack",
    title: "Disconnect Slack?",
    confirm: "Disconnect Slack",
  },
};
for (const [name, asked] of Object.entries(QUESTIONS))
  for (const [width, height] of SIZES)
    for (const large of [false, true])
      test(`@workspace-smoke a refusal does not move the button of the question, ${name}, at ${width} px, large text ${large}`, async ({
        page,
      }) => {
        await page.setViewportSize({ width, height });
        const server = await start(page, asked.entry());
        server.refusal = { status: 502, reason: "sign-in-unreachable" };
        await go(page, SETUP);
        await pressControl(page, button(page, asked.link));
        const question = page.getByRole("dialog", { name: asked.title });
        const confirm = button(question, asked.confirm);
        await expect(confirm).toBeVisible();
        if (large) await largeText(page, confirm);
        await settled(question);
        await confirm.evaluate((element) =>
          element.scrollIntoView({ block: "nearest" }),
        );
        const before = (await confirm.boundingBox())!;
        for (const acts of [1, 2]) {
          await pressConfirm(page, confirm);
          const alert = question.getByRole("alert");
          await expect(alert).toContainText(
            "If it goes on, tell Harbor Support.",
          );
          await expect(confirm).toBeFocused();
          expect(server.acts).toHaveLength(acts);
          const after = (await confirm.boundingBox())!;
          expect(Math.abs(after.y - before.y)).toBeLessThanOrEqual(1);
          await expect(alert).toBeInViewport();
          expect((await question.boundingBox())!.y).toBeGreaterThanOrEqual(0);
        }
        await pressControl(page, button(question, "Cancel"));
        await expect(question).toHaveCount(0);
        await expect(button(page, asked.link)).toBeFocused();
      });

const STATES: Record<string, Slack> = {
  working: theirs(),
  kept: theirs({ kept: true }),
  "line down": down({ kept: true }, "line-down"),
  removed: down({ removed: true }, "app-removed"),
  "removed and stopped": down(
    { removed: true, state: "stopped" },
    "app-removed",
  ),
  ended: down({ state: "ended", kept: true }, "app-ended"),
  own: own(),
};
for (const [width, height] of SIZES)
  for (const zh of [false, true])
    test(`@workspace-smoke each state fits its page and its row at ${width} px${width === 320 ? ", large text" : ""}, Chinese ${zh}`, async ({
      page,
      hasTouch,
    }) => {
      test.slow();
      await page.setViewportSize({ width, height });
      const server = await start(page, theirs(), zh);
      const panel = page.getByRole("dialog");
      for (const slack of Object.values(STATES)) {
        server.state.apps = [slack];
        await go(page, LIST);
        const row = lowRow(panel.getByRole("list"), page, "Slack");
        await expect(row).toBeVisible();
        if (width === 320) await largeText(page, row);
        await settled(panel);
        expect(await sideways(panel)).toBeLessThanOrEqual(1);
        await expectLowRow(row, !!hasTouch);

        await go(page, SETUP);
        const acts = panel.locator(
          "button:not([aria-label], [data-slot=dialog-close])",
        );
        await expect(
          panel.getByRole("button", {
            name: zh
              ? /^(断开 Slack|移除密钥)$/
              : /^(Disconnect Slack|Remove the keys)$/,
          }),
        ).toBeVisible();
        if (width === 320) await largeText(page, acts.last());
        await settled(panel);
        expect(await sideways(panel)).toBeLessThanOrEqual(1);
        for (const name of zh
          ? [
              "切换回去",
              "移除其密钥",
              "切换回旧应用",
              "改用自己的 Slack 应用",
              "切换",
              "完成",
              "添加到 Slack",
              "断开 Slack",
            ]
          : [
              "Switch back",
              "Remove its keys",
              "Switch back to your old app",
              "Use your own Slack app instead",
              "Switch",
              "Done",
              "Add to Slack",
              "Disconnect Slack",
            ]) {
          const control = button(panel, name);
          if (!(await control.count())) continue;
          await control.evaluate((part) =>
            part.scrollIntoView({ block: "center" }),
          );
          await expectPressableTarget(control, hasTouch ? 44 : 24);
          expect(await sideways(control)).toBeLessThanOrEqual(0);
        }
      }
    });

for (const [width, height] of SIZES)
  for (const zh of [false, true])
    test(`@workspace-smoke each question fits at ${width} px${width === 320 ? ", large text" : ""}, Chinese ${zh}`, async ({
      page,
      hasTouch,
    }) => {
      await page.setViewportSize({ width, height });
      const server = await start(page, theirs({ kept: true }), zh);
      const say = (en: string, cn: string) => (zh ? cn : en);
      for (const [entry, link] of [
        [own(), say("Switch", "切换")],
        [theirs({ kept: true }), say("Switch back", "切换回去")],
        [theirs({ kept: true }), say("Disconnect Slack", "断开 Slack")],
      ] as const) {
        server.state.apps = [entry];
        await go(page, SETUP);
        await pressControl(page, button(page, link));
        const question = page.getByRole("dialog", { name: /[?？]$/ });
        const cancel = button(question, say("Cancel", "取消"));
        await expect(cancel).toBeFocused();
        if (width === 320) await largeText(page, cancel);
        await settled(question);
        await expectWholeTitle(question);
        await expectUncoveredFocus(question);
        expect(await sideways(question)).toBeLessThanOrEqual(1);
        for (const act of await question.getByRole("button").all())
          await expectPressableTarget(act, hasTouch ? 44 : 32);
        await page.keyboard.press("Escape");
        await expect(question).toHaveCount(0);
        await expect(button(page, link)).toBeFocused();
      }
      expect(server.acts).toEqual([]);
    });

test("@workspace-smoke the own app takes over from its page, one link away", async ({
  page,
}) => {
  await start(page, theirs());
  await go(page, LIST);
  await pressControl(page, button(page, "Details: Slack"));
  await pressControl(page, button(page, "Use your own Slack app instead"));
  await expect(heading(page, "Set up Slack")).toBeFocused();
  await expect(
    page.getByText(
      "When you save, your own app takes over. Everyone stays connected if your app is in the same workspace.",
    ),
  ).toBeVisible();
  await page.reload();
  await expect(button(page, "Save and start")).toBeVisible();
  await pressControl(page, button(page, "Back to the simple way"));
  await expect(heading(page, "Slack")).toBeFocused();
  await page.goBack();
  await expect(button(page, "Details: Slack")).toBeVisible();
});

test("@workspace-smoke only an administrator reads of the provider and is marked", async ({
  page,
}) => {
  const ended = down({ state: "ended" }, "app-ended");
  const server = await start(page, ended);
  await go(page, LIST);
  await expect(
    page.getByText("HartMesh can't be used in Slack right now."),
  ).toBeVisible();
  server.state.admin = false;
  // The server keeps both from everybody else.
  server.state.apps = [
    { ...ended, shared_app: undefined, reason: undefined } as Slack,
  ];
  for (const address of [LIST, SETUP, LIST.replace("company", "slack")]) {
    await go(page, address);
    const panel = page.getByRole("dialog");
    await expect(panel).toBeVisible();
    await expect(
      panel.getByText(/not working at the moment/i).first(),
    ).toBeVisible();
    await expect(panel).not.toContainText("Harbor");
    await expect(button(panel, "Disconnect Slack")).toHaveCount(0);
  }
});

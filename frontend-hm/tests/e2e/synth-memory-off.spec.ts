import {
  expect,
  test,
  type Page,
  type PlaywrightTestArgs,
  type PlaywrightTestOptions,
} from "@playwright/test";

import { enUS } from "../../src/core/i18n/locales/en-US";
import {
  AGENT_ID,
  agent,
  MOCK_THREAD_ID,
  NOW,
  setupAgents,
  SHARED,
} from "../e2e-real-backend/utils/compose-agents";

import { openConversationMenu } from "./utils/conversation-menu";
import { expectSeenWhole } from "./utils/seen-whole";

// As long as a name may be.
const name = "Quarterly stock and supply requests for the southern depots.";
const locales = {
  "en-US": {
    under: `${name}'s memory is switched off: it neither learns nor uses what it remembered. You can switch it on in its settings.`,
    line: `Only the people in this conversation can read it. ${name}'s memory is switched off: while it is, ${name} learns nothing here.`,
    shared: `${name}'s memory is switched off: it neither learns nor uses what it remembered. Its owner can switch it on.`,
    ownerless: `${name}'s memory is switched off: it neither learns nor uses what it remembered. Its next owner can switch it on.`,
    gives:
      "The people you add can use it, open its library, see its assignments and read its instructions. They can't open your conversations.",
    row: /^Memory Off$/,
    share: "Share",
  },
  "zh-CN": {
    under: `${name} 的记忆已关闭：它既不会学习新内容，也不会使用已记住的内容。你可以在它的设置中开启。`,
    line: `只有本对话中的人可以阅读此对话。${name} 的记忆已关闭，关闭期间 ${name} 不会记住这里的内容。`,
    shared: `${name} 的记忆已关闭：它既不会学习新内容，也不会使用已记住的内容。它的所有者可以开启。`,
    ownerless: `${name} 的记忆已关闭：它既不会学习新内容，也不会使用已记住的内容。它的下一位所有者可以开启。`,
    gives:
      "你添加的人可以使用它、打开它的资料库、查看它的任务并阅读它的职责说明。他们无法打开你的对话。",
    row: /^记忆 ?关闭$/,
    share: "共享",
  },
};

type Fixtures = Pick<
  PlaywrightTestArgs & PlaywrightTestOptions,
  "page" | "context" | "baseURL"
>;

// A phone with text twice as large, a phone and a desktop window.
for (const [width, height, text] of [
  [320, 568, 200],
  [360, 720, 100],
  [1280, 800, 100],
] as const) {
  // Desktop WebKit selects the smoke tag.
  const tag = width === 1280 ? "@workspace-smoke" : "@phone";
  for (const [locale, words] of Object.entries(locales)) {
    const at = `${locale} at ${width}px, text at ${text}%`;
    const open = async (
      { page, context, baseURL }: Fixtures,
      overrides: Parameters<typeof agent>[0],
    ) => {
      // The phone projects select the smoke tag too.
      test.skip(width === 1280 && !!test.info().project.use.isMobile);
      await page.setViewportSize({ width, height });
      await context.addCookies([
        { name: "locale", value: locale, url: baseURL! },
      ]);
      await setupAgents(page, {
        instance: agent({
          name,
          sharing: "shared",
          memory_enabled: false,
          ...overrides,
        }),
      });
      // A reader who is not the owner sees the connections on the settings page.
      await page.route(
        new RegExp(`/api/agent-instances/${AGENT_ID}/(my-)?connections$`),
        (route) => route.fulfill({ json: { connections: [] } }),
      );
    };
    const visit = async (page: Page, path: string) => {
      await page.goto(path);
      if (text !== 100)
        await page.addStyleTag({
          content: `html{font-size:${text}%!important}`,
        });
    };
    const settings = `/workspace/instances?instance=${AGENT_ID}&tab=settings`;
    const chat = `/workspace/chats/${MOCK_THREAD_ID}`;

    test(
      `${at}: the sentences of a switched-off memory are whole`,
      { tag },
      async ({ page, context, baseURL }, testInfo) => {
        expect(name).toHaveLength(60);
        await open({ page, context, baseURL }, {});
        const shot = (part: string) =>
          page.screenshot({ path: testInfo.outputPath(`${part}.png`) });

        await visit(page, settings);
        await expectSeenWhole(page.getByText(words.under, { exact: true }));
        await shot("name");
        await expectSeenWhole(page.getByRole("link", { name: words.row }));
        await shot("row");

        await page
          .locator("header")
          .getByRole("button", { name: words.share, exact: true })
          .click();
        await expectSeenWhole(
          page.getByRole("dialog").getByText(words.gives, { exact: true }),
        );
        await shot("share");

        await visit(page, chat);
        await expectSeenWhole(page.getByText(words.line, { exact: true }));
        await shot("message-box");
      },
    );

    for (const [reader, overrides, under] of [
      ["somebody it is shared with", SHARED, words.shared],
      [
        "a synth without an owner",
        { ...SHARED, owner_id: null, ownerless_since: NOW },
        words.ownerless,
      ],
    ] as const) {
      test(
        `${at}: the sentences are whole for ${reader}`,
        { tag },
        async ({ page, context, baseURL }) => {
          await open({ page, context, baseURL }, overrides);
          await visit(page, settings);
          await expectSeenWhole(page.getByText(under, { exact: true }));
          await visit(page, chat);
          await expectSeenWhole(page.getByText(words.line, { exact: true }));
        },
      );
    }
  }
}

test(
  "the switch is told in the share window and the chat without loading again",
  { tag: "@workspace-smoke" },
  async ({ page }) => {
    // Two rounds through three screens: WebKit needs over half of the usual limit.
    test.setTimeout(60_000);
    const state = await setupAgents(page, {
      instance: agent({ name, sharing: "shared", memory_enabled: true }),
    });
    await page.route(
      new RegExp(`/api/agent-instances/${AGENT_ID}/(my-)?connections$`),
      (route) => route.fulfill({ json: { connections: [] } }),
    );
    // The shared stub takes the change; this keeps what was chosen.
    await page.route(
      `**/api/agent-instances/${AGENT_ID}/lifecycle`,
      (route) => {
        const body = route.request().postDataJSON() as {
          settings?: { memory_enabled?: boolean };
        } | null;
        const chosen = body?.settings?.memory_enabled;
        if (chosen !== undefined)
          state.instance = { ...state.instance, memory_enabled: chosen };
        return route.fallback();
      },
    );
    const synths = enUS.synths;
    const told = {
      on: {
        share: synths.share.givesOne(true),
        chat: synths.conversation.hearLater(name),
      },
      off: {
        share: locales["en-US"].gives,
        chat: locales["en-US"].line,
      },
    };

    // The only page load: everything after it goes through the app.
    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    await page.evaluate(() => Object.assign(window, { loadedOnce: true }));
    await expect(page.getByText(told.on.chat, { exact: true })).toBeVisible({
      timeout: 15_000,
    });

    for (const memory of ["off", "on"] as const) {
      await openConversationMenu(page);
      await page.getByRole("button", { name: `Open ${name}'s page` }).click();
      await page.getByRole("tab", { name: "Settings", exact: true }).click();
      await page.getByRole("link", { name: /^Memory / }).click();
      const control = page.getByRole("switch", {
        name: synths.settings.memorySwitch(name),
      });
      await control.click();
      await expect(control).toBeChecked({ checked: memory === "on" });
      await expect(control).toBeEnabled();

      // A phone shows one section at a time, without the synth's header.
      const back = page
        .locator("header")
        .getByRole("link", { name: "Settings", exact: true });
      if (await back.isVisible()) await back.click();
      await page
        .locator("header")
        .getByRole("button", { name: locales["en-US"].share, exact: true })
        .click();
      const dialog = page.getByRole("dialog");
      await expect(
        dialog.getByText(told[memory].share, { exact: true }),
      ).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(dialog).toHaveCount(0);

      await page
        .getByRole("tab", { name: "Conversations", exact: true })
        .click();
      await page
        .getByRole("main")
        .getByRole("link", { name: /Guide discussion/ })
        .click();
      await expect(
        page.getByText(told[memory].chat, { exact: true }),
      ).toBeVisible();
    }

    expect(await page.evaluate(() => "loadedOnce" in window)).toBe(true);
    expect(state.lifecycle).toHaveLength(2);
  },
);

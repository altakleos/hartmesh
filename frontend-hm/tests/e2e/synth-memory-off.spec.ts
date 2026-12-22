import {
  expect,
  test,
  type Locator,
  type Page,
  type PlaywrightTestArgs,
  type PlaywrightTestOptions,
} from "@playwright/test";

import {
  AGENT_ID,
  agent,
  MOCK_THREAD_ID,
  setupAgents,
  SHARED,
} from "../e2e-real-backend/utils/compose-agents";

// As long as a name may be.
const name = "Quarterly stock and supply requests for the southern depots.";
const locales = {
  "en-US": {
    under: `${name}'s memory is switched off: it neither learns nor uses what it remembered. You can switch it on in its settings.`,
    line: `Only the people in this conversation can read it. ${name}'s memory is switched off: while it is, ${name} learns nothing here.`,
    shared: `${name}'s memory is switched off: it neither learns nor uses what it remembered. Its owner can switch it on.`,
    ownerless: `${name}'s memory is switched off: it neither learns nor uses what it remembered. Its next owner can switch it on.`,
    row: /^Memory Off$/,
    share: "Share",
  },
  "zh-CN": {
    under: `${name} 的记忆已关闭：它既不会学习新内容，也不会使用已记住的内容。你可以在它的设置中开启。`,
    line: `只有本对话中的人可以阅读此对话。${name} 的记忆已关闭，关闭期间 ${name} 不会记住这里的内容。`,
    shared: `${name} 的记忆已关闭：它既不会学习新内容，也不会使用已记住的内容。它的所有者可以开启。`,
    ownerless: `${name} 的记忆已关闭：它既不会学习新内容，也不会使用已记住的内容。它的下一位所有者可以开启。`,
    row: /^记忆 ?关闭$/,
    share: "共享",
  },
};

type Fixtures = Pick<
  PlaywrightTestArgs & PlaywrightTestOptions,
  "page" | "context" | "baseURL"
>;

/** Every line of the text is inside the window and nothing lies over it. */
async function whole(text: Locator) {
  await expect(text).toBeVisible();
  await text.scrollIntoViewIfNeeded();
  await expect
    .poll(() =>
      text.evaluate((node) => {
        const range = document.createRange();
        range.selectNodeContents(node);
        return (
          node.scrollWidth - node.clientWidth <= 1 &&
          [...range.getClientRects()].every(({ x, y, width, height }) =>
            [0.1, 0.5, 0.9].every((dx) =>
              node.contains(
                document.elementFromPoint(x + dx * width, y + height / 2),
              ),
            ),
          )
        );
      }),
    )
    .toBe(true);
}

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
        await whole(page.getByText(words.under, { exact: true }));
        await shot("name");
        await whole(page.getByRole("link", { name: words.row }));
        await shot("row");

        await page
          .locator("header")
          .getByRole("button", { name: words.share, exact: true })
          .click();
        await whole(
          page.getByRole("dialog").getByText(words.under, { exact: true }),
        );
        await shot("share");

        await visit(page, chat);
        await whole(page.getByText(words.line, { exact: true }));
        await shot("message-box");
      },
    );

    for (const [reader, overrides, under] of [
      ["somebody it is shared with", SHARED, words.shared],
      [
        "a synth without an owner",
        { ...SHARED, owner_id: null },
        words.ownerless,
      ],
    ] as const) {
      test(
        `${at}: the sentences are whole for ${reader}`,
        { tag },
        async ({ page, context, baseURL }) => {
          await open({ page, context, baseURL }, overrides);
          await visit(page, settings);
          await whole(page.getByText(under, { exact: true }));
          await visit(page, chat);
          await whole(page.getByText(words.line, { exact: true }));
        },
      );
    }
  }
}

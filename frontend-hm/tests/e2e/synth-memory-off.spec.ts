import { expect, test, type Locator } from "@playwright/test";

import {
  AGENT_ID,
  agent,
  MOCK_THREAD_ID,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

// As long as a name may be.
const name = "Quarterly stock and supply requests for the southern depots.";
const locales = {
  "en-US": {
    under: `${name}'s memory is switched off: it neither learns nor uses what it remembered. You can switch it on in its settings.`,
    line: `Only the people in this conversation can read it. ${name}'s memory is switched off: while it is, ${name} learns nothing here.`,
    row: /^Memory Off$/,
    share: "Share",
  },
  "zh-CN": {
    under: `${name} 的记忆已关闭：它既不会学习新内容，也不会使用已记住的内容。你可以在它的设置中开启。`,
    line: `只有本对话中的人可以阅读此对话。${name} 的记忆已关闭，关闭期间 ${name} 不会记住这里的内容。`,
    row: /^记忆 ?关闭$/,
    share: "共享",
  },
};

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

for (const [width, height] of [
  [360, 720],
  [1280, 800],
] as const) {
  for (const [locale, words] of Object.entries(locales)) {
    test(
      `${locale} at ${width}px: the sentences of a switched-off memory are whole`,
      { tag: width === 360 ? "@phone" : [] },
      async ({ page, context, baseURL }, testInfo) => {
        expect(name).toHaveLength(60);
        await page.setViewportSize({ width, height });
        await context.addCookies([
          { name: "locale", value: locale, url: baseURL! },
        ]);
        await setupAgents(page, {
          instance: agent({ name, sharing: "shared", memory_enabled: false }),
        });
        const shot = (part: string) =>
          page.screenshot({ path: testInfo.outputPath(`${part}.png`) });

        await page.goto(
          `/workspace/instances?instance=${AGENT_ID}&tab=settings`,
        );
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

        await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
        await whole(page.getByText(words.line, { exact: true }));
        await shot("message-box");
      },
    );
  }
}

import { expect, test } from "@playwright/test";

import { MOCK_THREAD_ID, mockLangGraphAPI } from "./utils/mock-api";

const artifacts = [
  "/mnt/user-data/outputs/dispatch.md",
  "/mnt/user-data/outputs/routes.xlsx",
];
const earlier = [
  { type: "human", id: "old-question", content: "Which routes are available?" },
  { type: "ai", id: "old-answer", content: "Routes open on Tuesday." },
];
const question = {
  type: "human",
  id: "new-question",
  content: "Prepare the dispatch notes and routes.",
};
const presenting = {
  type: "ai",
  id: "file-answer",
  content: "",
  tool_calls: [
    { name: "present_files", id: "files", args: { filepaths: artifacts } },
  ],
};

const fileReplies = [
  {
    name: "text with files",
    answer: [{ ...presenting, content: "Here are the dispatch documents." }],
    copy: true,
  },
  {
    name: "files and an empty closing message",
    answer: [
      { ...presenting, content: "Here are the dispatch documents." },
      { type: "ai", id: "closing", content: "" },
    ],
    copy: true,
  },
  { name: "files without text", answer: [presenting], copy: false },
];

for (const previousReply of [false, true]) {
  for (const { name, answer, copy } of fileReplies) {
    test(
      `places the newest reply actions below ${name}${previousReply ? " after a previous reply" : ""}`,
      { tag: "@phone" },
      async ({ page }) => {
        mockLangGraphAPI(page, {
          threads: [
            {
              thread_id: MOCK_THREAD_ID,
              title: "Dispatch planning",
              messages: [
                ...(previousReply ? earlier : []),
                question,
                ...answer,
              ],
              artifacts,
            },
          ],
        });
        await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
        const transcript = page.getByTestId("main-message-list");
        const download = transcript.getByRole("button", {
          name: "Download both files",
        });
        const row = transcript.getByTestId("latest-reply-actions");
        await expect(download).toBeVisible();
        await expect(row).toHaveCount(1);
        await expect(
          row.getByRole("button", { name: "Copy", exact: true }),
        ).toHaveCount(copy ? 1 : 0);
        await expect(
          row.getByRole("button", { name: "More", exact: true }),
        ).toBeVisible();
        expect(
          await download.evaluate((button) => {
            const row = document.querySelector(
              '[data-testid="latest-reply-actions"]',
            );
            return Boolean(
              row &&
              button.compareDocumentPosition(row) &
                Node.DOCUMENT_POSITION_FOLLOWING,
            );
          }),
        ).toBe(true);
      },
    );
  }
}

for (const { name, answer } of fileReplies) {
  for (const locale of ["en-US", "zh-CN"]) {
    test(
      `earlier replies keep their own actions before ${name} in ${locale}`,
      { tag: "@workspace-smoke" },
      async ({ page, baseURL, hasTouch }) => {
        test.skip(hasTouch, "This scenario uses a hovering pointer.");
        await page.setViewportSize({ width: 1280, height: 800 });
        await page
          .context()
          .addCookies([{ name: "locale", value: locale, url: baseURL! }]);
        mockLangGraphAPI(page, {
          threads: [
            {
              thread_id: MOCK_THREAD_ID,
              title: "Dispatch planning",
              messages: [...earlier, question, ...answer],
              artifacts,
            },
          ],
        });
        await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);

        const english = locale === "en-US";
        const earlierReply = page
          .locator("[data-assistant-turn]")
          .filter({ hasText: earlier[1]!.content });
        const copy = earlierReply.getByRole("button", {
          name: english ? "Copy" : "复制",
          exact: true,
        });
        const branch = earlierReply.getByRole("button", {
          name: english ? "Branch conversation" : "分叉",
          exact: true,
        });
        await earlierReply.hover();
        await expect(copy).toBeEnabled();
        await expect(branch).toBeEnabled();
        await expect(branch.locator("..")).toHaveCSS("opacity", "1");
        await expect(earlierReply.getByRole("button")).toHaveCount(2);
        await expect(
          page.getByRole("button", { name: /^(Regenerate|重新生成)$/ }),
        ).toHaveCount(0);

        await page.mouse.move(0, 0);
        await expect(branch.locator("..")).toHaveCSS("opacity", "0");
        await copy.focus();
        await page.keyboard.press("Tab");
        await expect(branch).toBeFocused();
        await expect(branch.locator("..")).toHaveCSS("opacity", "1");
        await expect(branch).not.toHaveCSS("box-shadow", "none");
        await page.keyboard.press("Shift+Tab");
        await expect(copy).toBeFocused();
        await expect(copy).not.toHaveCSS("box-shadow", "none");

        await page
          .getByTestId("latest-reply-actions")
          .getByRole("button", { name: english ? "More" : "更多", exact: true })
          .click();
        await expect(
          page
            .getByRole("dialog", { name: english ? "This reply" : "此回复" })
            .getByRole("button", {
              name: english ? /^Ask again/ : /^再问一次/,
            }),
        ).toBeEnabled();
      },
    );
  }
}

const plainHistory = [
  ...earlier,
  question,
  {
    type: "ai",
    id: "plain-answer",
    content: "The notes include the Tuesday routes.",
  },
];

test(
  "asks again from the same question after a file reply",
  { tag: "@phone" },
  async ({ page }) => {
    const closing = { type: "ai", id: "closing", content: "" };
    mockLangGraphAPI(page, {
      threads: [
        {
          thread_id: MOCK_THREAD_ID,
          title: "Dispatch planning",
          messages: [question, presenting, closing],
          artifacts,
        },
      ],
    });
    await page.route(
      `**/api/threads/${MOCK_THREAD_ID}/runs/regenerate/prepare`,
      (route) => {
        expect(route.request().postDataJSON()).toEqual({
          message_id: closing.id,
        });
        return route.fulfill({
          json: {
            input: { messages: [question] },
            checkpoint: { checkpoint_id: "before-question", checkpoint_ns: "" },
            metadata: { regenerate_from_message_id: closing.id },
            target_run_id: `run-${MOCK_THREAD_ID}`,
          },
        });
      },
    );
    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    const actions = page.getByTestId("latest-reply-actions");
    await actions.getByRole("button", { name: "More", exact: true }).click();
    const reply = page.getByRole("dialog", { name: "This reply" });
    await expect(
      reply.getByRole("button", { name: /^Edit my message/ }),
    ).toHaveCount(0);
    const submitted = page.waitForRequest(
      (request) =>
        request.method() === "POST" &&
        new URL(request.url()).pathname.endsWith("/runs/stream"),
    );
    await reply.getByRole("button", { name: /^Ask again/ }).click();
    expect((await submitted).postDataJSON()).toMatchObject({
      input: { messages: [question] },
    });
  },
);

for (const { stage, status } of [
  { stage: "prepare", status: 409 },
  { stage: "prepare", status: 500 },
  { stage: "admission", status: 409 },
]) {
  for (const activation of ["keyboard", "pointer"] as const) {
    test(
      `returns focus to the reply after a ${status} ${stage} refusal by ${activation}`,
      { tag: ["@phone", "@workspace-smoke"] },
      async ({ page, browserName, hasTouch }) => {
        await page.setViewportSize(
          hasTouch
            ? browserName === "webkit"
              ? { width: 375, height: 667 }
              : { width: 360, height: 640 }
            : { width: 1280, height: 800 },
        );
        mockLangGraphAPI(page, {
          threads: [
            {
              thread_id: MOCK_THREAD_ID,
              title: "Dispatch planning",
              messages: [question, presenting],
              artifacts,
            },
          ],
        });
        let sendRefusal: () => void = () => undefined;
        const waitForRefusal = new Promise<void>((resolve) => {
          sendRefusal = resolve;
        });
        const prepare = `**/api/threads/${MOCK_THREAD_ID}/runs/regenerate/prepare`;
        const stream = `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/stream`;
        if (stage === "admission") {
          await page.route(prepare, (route) =>
            route.fulfill({
              json: {
                input: { messages: [question] },
                checkpoint: { checkpoint_id: "before-question" },
                metadata: { regenerate_from_message_id: presenting.id },
                target_run_id: `run-${MOCK_THREAD_ID}`,
              },
            }),
          );
        }
        const refusalRoute = stage === "prepare" ? prepare : stream;
        await page.route(refusalRoute, async (route) => {
          await waitForRefusal;
          await route.fulfill({
            status,
            json: { detail: "Refused by gateway" },
          });
        });
        await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
        const more = page
          .getByTestId("latest-reply-actions")
          .getByRole("button", {
            name: "More",
            exact: true,
          });
        const dialog = page.getByRole("dialog", { name: "This reply" });
        const again = dialog.getByRole("button", { name: /^Ask again/ });
        const press = async (button: typeof more) => {
          if (activation === "keyboard") {
            await button.evaluate((element: HTMLElement) => {
              element.focus({ preventScroll: true });
            });
            await page.keyboard.press("Enter");
            return;
          }
          const point = await button.evaluate(async (element) => {
            const dialog = element.closest('[role="dialog"]');
            await Promise.all(
              dialog?.getAnimations().map((animation) => animation.finished) ??
                [],
            );
            const { x, y, width, height } = element.getBoundingClientRect();
            const center = { x: x + width / 2, y: y + height / 2 };
            return element.contains(
              document.elementFromPoint(center.x, center.y),
            )
              ? center
              : null;
          });
          if (!point)
            throw new Error("Reply action is outside the visible area");
          if (hasTouch) await page.touchscreen.tap(point.x, point.y);
          else await page.mouse.click(point.x, point.y);
        };
        const requested = page.waitForRequest(refusalRoute);
        try {
          await press(more);
          await press(again);
          const payload: unknown = (await requested).postDataJSON();
          if (stage === "prepare") {
            expect(payload).toEqual({ message_id: presenting.id });
          } else {
            expect(payload).toMatchObject({ input: { messages: [question] } });
          }
          await expect(dialog).toHaveCount(0);
          await expect(more).toHaveCount(0);
          if (
            browserName === "webkit" &&
            status === 500 &&
            activation === "pointer"
          ) {
            // WebKit on macOS can leave focus on the conversation itself.
            const region = page.getByRole("region", {
              name: "Conversation",
              exact: true,
            });
            await region.evaluate((region: HTMLElement) => {
              region.focus({ preventScroll: true });
            });
            await expect(region).toBeFocused();
          }
        } finally {
          sendRefusal();
        }
        await expect(
          page.getByText("A new reply could not be started. Try again."),
        ).toBeVisible();
        await expect(more).toBeFocused();
        if (activation === "keyboard") {
          await expect(more).toHaveCSS("outline-style", "solid");
        } else {
          await expect(more).toHaveCSS("outline-style", "none");
          await expect(more).toHaveCSS("box-shadow", "none");
        }
      },
    );
  }
}

for (const locale of ["en-US", "zh-CN"]) {
  test(
    `omits hover actions from the touch transcript in ${locale}`,
    { tag: "@phone" },
    async ({ page, baseURL, hasTouch }) => {
      test.skip(!hasTouch, "This scenario uses a non-hover browser.");
      await page
        .context()
        .addCookies([{ name: "locale", value: locale, url: baseURL! }]);
      mockLangGraphAPI(page, {
        threads: [
          {
            thread_id: MOCK_THREAD_ID,
            title: "Dispatch planning",
            messages: plainHistory,
          },
        ],
      });
      await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
      const transcript = page.getByTestId("main-message-list");
      expect(
        await page.evaluate(() => matchMedia("(hover: none)").matches),
      ).toBe(true);
      const row = transcript.getByTestId("latest-reply-actions");
      await expect(row).toBeVisible();
      const copy = locale === "en-US" ? "Copy" : "复制";
      await expect(
        transcript.getByRole("button", { name: copy, exact: true }),
      ).toHaveCount(1);
      const ownMessages = transcript
        .locator('[class~="group/conversation-message"]')
        .filter({
          hasText: /Which routes are available|Prepare the dispatch notes/,
        });
      await expect(ownMessages).toHaveCount(2);
      await expect(ownMessages.locator("button")).toHaveCount(0);
      expect(
        await transcript.getByRole("button").evaluateAll((buttons) =>
          buttons.every((button) => {
            for (
              let node: Element | null = button;
              node;
              node = node.parentElement
            ) {
              if (getComputedStyle(node).opacity === "0") return false;
            }
            return true;
          }),
        ),
      ).toBe(true);
      const legacyNames =
        locale === "en-US"
          ? ["Copy to clipboard", "Edit and rerun"]
          : ["复制到剪贴板", "编辑并重新运行"];
      for (const name of legacyNames) {
        await expect(
          page.getByRole("button", { name, exact: true }),
        ).toHaveCount(0);
      }
    },
  );
}

test("shows a person's actions on desktop hover and keyboard focus", async ({
  page,
  hasTouch,
}) => {
  test.skip(hasTouch, "This scenario uses a hovering pointer.");
  await page.setViewportSize({ width: 1280, height: 800 });
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Dispatch planning",
        messages: plainHistory,
      },
    ],
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  const ownMessage = page
    .getByTestId("main-message-list")
    .locator('[class~="group/conversation-message"]')
    .filter({
      hasText: "Prepare the dispatch notes and routes.",
    });
  const actions = ownMessage.locator(".opacity-0");
  const copy = actions.getByRole("button", { name: "Copy", exact: true });
  const edit = actions.getByRole("button", {
    name: "Edit my message and ask again",
    exact: true,
  });
  await expect(actions).toHaveCSS("opacity", "0");
  await ownMessage.hover();
  await expect(actions).toHaveCSS("opacity", "1");
  await expect(copy).toBeVisible();
  await expect(edit).toBeVisible();
  await page.mouse.move(0, 0);
  await expect(actions).toHaveCSS("opacity", "0");
  await copy.focus();
  await page.keyboard.press("Tab");
  await expect(edit).toBeFocused();
  await expect(actions).toHaveCSS("opacity", "1");
  await expect(edit).not.toHaveCSS("box-shadow", "none");
  await page.keyboard.press("Shift+Tab");
  await expect(copy).toBeFocused();
  await expect(copy).not.toHaveCSS("box-shadow", "none");
});

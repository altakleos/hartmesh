import { expect, test, type Locator, type Page } from "@playwright/test";
import axe from "axe-core";

import { agent, setupAgents } from "../e2e-real-backend/utils/compose-agents";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";
import { expectPressableTarget } from "./utils/pressable-target";

async function expectMark(control: Locator, size: number) {
  await expect(control).toBeVisible();
  const dimensions = () =>
    control.evaluate((element) => {
      const mark = getComputedStyle(element, "::before");
      return [mark.width, mark.height, mark.borderTopWidth];
    });
  await expect.poll(dimensions).toEqual([`${size}px`, `${size}px`, "2px"]);
  await expect(control).toBeChecked();
  expect(
    await control.evaluate((element) => {
      const mark = getComputedStyle(element, "::before");
      const glyph = getComputedStyle(element, "::after");
      return element.matches('[type="radio"]')
        ? glyph.width === "10px" &&
            glyph.height === "10px" &&
            glyph.backgroundColor === mark.borderTopColor
        : mark.backgroundColor === mark.borderTopColor &&
            glyph.borderBottomWidth === "2px" &&
            glyph.transform !== "none";
    }),
  ).toBe(true);
}

async function pressChoiceAtCorners(
  page: Page,
  input: Locator,
  target: Locator,
  previous?: Locator,
) {
  for (const leading of [true, false]) {
    for (const top of [true, false]) {
      if (previous) await previous.check();
      await target.scrollIntoViewIfNeeded();
      const box = (await target.boundingBox())!;
      const wasChecked = await input.isChecked();
      await page.mouse.click(
        box.x + (leading ? 2 : box.width - 2),
        box.y + (top ? 2 : box.height - 2),
      );
      await expect(input).toBeChecked({ checked: !wasChecked });
    }
  }
}

async function expectKeyboardFocus(input: Locator) {
  await expect(input).toBeFocused();
  await expect(input).toHaveCSS("outline-width", "2px");
  await expect(input).toHaveCSS("outline-offset", "2px");
  await expect(input).toHaveCSS("outline-style", "solid");
}

async function openSidebar(page: Page, width: number) {
  if (width === 360) {
    await page.getByRole("button", { name: "Open the menu" }).click();
    await expect(
      page.getByRole("link", { name: "Chats", exact: true }),
    ).toBeVisible();
  }
}

async function mockWritingChat(page: Page) {
  mockLangGraphAPI(page, {
    features: { runInputs: true },
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Friday inventory review",
        messages: [
          {
            type: "human",
            id: "request",
            content: "Which items need a recount?",
          },
          {
            type: "ai",
            id: "reply",
            content: "I found three items to review.",
          },
        ],
      },
    ],
  });
  const runId = "00000000-0000-0000-0000-000000000091";
  await page.route(`**/api/threads/${MOCK_THREAD_ID}/inputs`, (route) =>
    route.fulfill({ json: { items: [], active_run_id: runId } }),
  );
  await page.route(
    `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/${runId}`,
    (route) =>
      route.fulfill({
        json: { run_id: runId, thread_id: MOCK_THREAD_ID, status: "running" },
      }),
  );
  await page.route(
    `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/${runId}/stream*`,
    () => {
      // The active reply stays open while the reader chooses when to send.
    },
  );
}

for (const width of [360, 1280]) {
  const touch = width === 360;
  const targetSize = touch ? 44 : 36;
  test.describe(`native selection and sidebar at ${width}px`, () => {
    test.use({
      viewport: { width, height: touch ? 640 : 800 },
      hasTouch: touch,
      isMobile: touch,
      reducedMotion: "reduce",
    });
    const tag = touch ? "@phone" : "@workspace-smoke";

    test("answer and active-reply radio rows", { tag }, async ({ page }) => {
      mockLangGraphAPI(page);
      await page.route("**/api/models", (route) =>
        route.fulfill({
          json: {
            models: [
              {
                id: "sample",
                name: "sample",
                model: "sample",
                display_name: "Sample model",
                supports_thinking: true,
              },
            ],
          },
        }),
      );
      await page.goto("/workspace/chats/new");
      await page.getByTestId("composer-options").click();
      const dialog = page.getByRole("dialog", {
        name: "Options for this message",
      });
      const quick = dialog.getByRole("radio", { name: /^Quick/ });
      const careful = dialog.getByRole("radio", { name: /^Careful/ });
      const thorough = dialog.getByRole("radio", { name: /^Thorough/ });
      await expect(careful).toBeChecked();
      await quick.check();
      await quick.press("Tab");
      await page.keyboard.press("Shift+Tab");
      await expectKeyboardFocus(quick);
      await quick.press("ArrowRight");
      await expect(careful).toBeChecked();
      await expectKeyboardFocus(careful);
      await careful.press("ArrowRight");
      await expect(thorough).toBeChecked();
      await expectKeyboardFocus(thorough);
      await thorough.press("Space");
      for (const choice of [quick, careful, thorough]) {
        const row = choice.locator("..");
        await pressChoiceAtCorners(
          page,
          choice,
          row,
          choice === quick ? careful : quick,
        );
        await expectMark(choice, 20);
      }
      await page.keyboard.press("Escape");

      await mockWritingChat(page);
      await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
      await page
        .getByPlaceholder("Type your message")
        .fill("Include this morning's counts.");
      const queue = page.getByRole("radio", { name: /^Send after this reply/ });
      const steer = page.getByRole("radio", { name: /^Use it in this reply/ });
      await expect(queue).toBeChecked();
      await expectMark(queue, 20);
      await queue.press("Tab");
      await page.keyboard.press("Shift+Tab");
      await expectKeyboardFocus(queue);
      await queue.press("ArrowDown");
      await expect(steer).toBeChecked();
      await expectKeyboardFocus(steer);
      for (const choice of [queue, steer]) {
        const row = choice.locator("..");
        await pressChoiceAtCorners(
          page,
          choice,
          row,
          choice === queue ? steer : queue,
        );
        await expectMark(choice, 20);
      }
    });

    test(
      "a synth selection card supplies its checkbox target",
      { tag },
      async ({ page }) => {
        await setupAgents(page, {
          instance: agent({ sharing: "shared" }),
          extraSynths: [
            agent({
              id: "a".repeat(32),
              name: "Checklist reviewer",
              sharing: "shared",
            }),
          ],
        });
        await page.goto("/workspace/synths");
        await page
          .getByRole("button", { name: "Share several" })
          .evaluate((element) => element.focus({ preventScroll: true }));
        await page.keyboard.press("Enter");
        const synth = page.getByRole("checkbox", {
          name: "Researcher",
          exact: true,
        });
        const card = synth.locator("..");
        await expectPressableTarget(card, targetSize);
        await pressChoiceAtCorners(page, synth, card);
        await synth.evaluate((input: HTMLElement) =>
          input.focus({ preventScroll: true }),
        );
        await page.keyboard.press("Space");
        await expectMark(synth, 24);
      },
    );

    test(
      "a conversation form keeps checkbox labels and native selection",
      { tag },
      async ({ page }) => {
        mockLangGraphAPI(page, {
          threads: [
            {
              thread_id: MOCK_THREAD_ID,
              title: "Delivery checklist",
              messages: [
                {
                  type: "human",
                  id: "initial",
                  content: "Help with the delivery.",
                },
                {
                  type: "ai",
                  id: "ask",
                  content: "",
                  tool_calls: [
                    { name: "ask_clarification", id: "ask-fields", args: {} },
                  ],
                },
                {
                  type: "tool",
                  id: "options",
                  name: "ask_clarification",
                  tool_call_id: "ask-fields",
                  content: "Select the items to include.",
                  artifact: {
                    human_input: {
                      version: 2,
                      kind: "human_input_request",
                      source: "ask_clarification",
                      request_id: "clarification:ask-fields",
                      input_mode: "form",
                      question: "Which documents should I include?",
                      fields: [
                        {
                          name: "receipt",
                          label: "Include receipt",
                          type: "checkbox",
                        },
                        {
                          name: "summary",
                          label: "Include summary",
                          type: "checkbox",
                        },
                      ],
                    },
                  },
                },
              ],
            },
          ],
        });
        await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
        const receipt = page.getByRole("checkbox", { name: "Include receipt" });
        const summary = page.getByRole("checkbox", { name: "Include summary" });
        for (const choice of [receipt, summary]) {
          await pressChoiceAtCorners(page, choice, choice.locator(".."));
        }
        await receipt.focus();
        await receipt.press("Space");
        await expectMark(receipt, 24);
        await page.keyboard.press("Tab");
        await expectKeyboardFocus(summary);
        await summary.press("Space");
        await expectMark(summary, 24);
        await expect(receipt).toBeChecked();
      },
    );

    test(
      "Settings section buttons retain a full-height target and one line",
      { tag },
      async ({ page }) => {
        mockLangGraphAPI(page);
        await page.goto("/workspace/chats/new");
        await openSidebar(page, width);
        await page.getByRole("button", { name: "Settings and more" }).click();
        await page
          .getByRole("button", { name: "Settings", exact: true })
          .click();
        const settings = page.getByRole("dialog", { name: "Settings" });
        const tabs = settings.getByRole("navigation").getByRole("button");
        await expect.poll(() => tabs.count()).toBeGreaterThan(3);
        for (const tab of await tabs.all()) {
          await expectPressableTarget(tab, targetSize);
          expect(
            await tab.evaluate((element, minimum) => {
              const label = element.querySelector("span > span")!;
              const text = document.createRange();
              text.selectNodeContents(label);
              return (
                element.getBoundingClientRect().height >= minimum &&
                label.scrollWidth <= label.clientWidth &&
                text.getClientRects().length === 1 &&
                text.getBoundingClientRect().right <=
                  element.getBoundingClientRect().right
              );
            }, targetSize),
          ).toBe(true);
        }
      },
    );

    for (const count of [0, 8, 120]) {
      test(
        `recent chats announces its ${count ? "visible items" : "empty list"} (${count} chats)`,
        { tag },
        async ({ page }) => {
          const threads = Array.from({ length: count }, (_, index) => ({
            thread_id:
              index === 0
                ? MOCK_THREAD_ID
                : `00000000-0000-0000-0000-${(index + 1).toString().padStart(12, "0")}`,
            title: `Example chat ${index + 1}`,
            updated_at: new Date(
              Date.UTC(2026, 0, 1, 0, 0, count - index),
            ).toISOString(),
          }));
          mockLangGraphAPI(page, { threads });
          let releaseOlderPage: (() => void) | undefined;
          if (count === 120) {
            const allowOlderPage = new Promise<void>((resolve) => {
              releaseOlderPage = resolve;
            });
            await page.route(
              "**/api/langgraph/threads/search",
              async (route) => {
                const { offset } = route.request().postDataJSON() as {
                  offset?: number;
                };
                if (offset) await allowOlderPage;
                await route.fallback();
              },
            );
          }
          await page.goto(
            count
              ? `/workspace/chats/${MOCK_THREAD_ID}`
              : "/workspace/chats/new",
          );
          await openSidebar(page, width);
          const list = page.getByRole("list", { name: "Recent chats" });
          await expect(list).toBeAttached();
          expect(await list.ariaSnapshot()).toContain('list "Recent chats"');
          if (count) {
            await expect(
              list.getByRole("link", { name: "Example chat 1", exact: true }),
            ).toHaveAttribute("aria-current", "page");
          }
          const items = list.getByRole("listitem");
          if (count < 120) await expect(items).toHaveCount(count);
          else await expect.poll(() => items.count()).toBeGreaterThan(0);
          expect(await items.count()).toBe(
            await list.getByRole("link").count(),
          );
          expect(
            await list.evaluate((element) =>
              Array.from(element.children).every((child) =>
                child.matches("li"),
              ),
            ),
          ).toBe(true);
          await page.addScriptTag({ content: axe.source });
          const violations = await list
            .locator("..")
            .evaluate(async (element) => {
              const scanner = (window as unknown as { axe: typeof axe }).axe;
              const result = await scanner.run(element, {
                runOnly: ["list", "listitem"],
              });
              return result.violations.map(({ id }) => id);
            });
          expect(violations).toEqual([]);

          if (count === 120) {
            const older = page.getByTestId("recent-chat-list-load-more");
            await expect(older).toBeAttached();
            await expect(
              list.getByRole("button", { name: "Load older chats" }),
            ).toHaveCount(0);
            const lastInitial = list.getByRole("link", {
              name: "Example chat 50",
              exact: true,
            });
            await lastInitial.focus();
            await page.keyboard.press("Tab");
            if (!touch) await page.keyboard.press("Tab");
            await expect(older).toBeFocused();
            await older.press("Enter");
            releaseOlderPage?.();
            await expect(list.locator("li[data-index]").first()).toBeAttached();
            const scrollArea = page.locator('[data-sidebar="content"]:visible');
            await scrollArea.evaluate((element) => {
              element.scrollTop = element.scrollHeight;
            });
            await expect(
              list.getByRole("link", { name: "Example chat 100", exact: true }),
            ).toBeAttached();
          }
        },
      );
    }
  });
}

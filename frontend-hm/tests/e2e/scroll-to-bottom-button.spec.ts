import { expect, test, type Locator } from "@playwright/test";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

const FIRST_TASK_PROMPT =
  "Summarize the repository layout and report the result back to the parent agent.";
const LAST_TASK_PROMPT =
  "Verify the subtask card markup and report accessibility gaps to the parent agent.";
const TASK_PROMPTS = [
  FIRST_TASK_PROMPT,
  "Audit the thread sync hooks and report streaming regressions to the parent agent.",
  LAST_TASK_PROMPT,
];
// Scroll past the near-bottom band so the jump control appears.
const SCROLL_UP_PX = 160;
const FILLER_MESSAGES = Array.from({ length: 12 }, (_, index) => [
  {
    type: "human",
    id: `msg-human-filler-${index}`,
    content: [
      {
        type: "text",
        text: `Filler question ${index}: describe the message list scroll behavior in detail.`,
      },
    ],
  },
  {
    type: "ai",
    id: `msg-ai-filler-${index}`,
    content: `Filler answer ${index}: the message list keeps the latest turn in view, escapes the stick lock when the user scrolls up, and exposes a jump control to return.`,
    additional_kwargs: {},
    response_metadata: {},
    invalid_tool_calls: [],
  },
]).flat();

const subtaskThread = {
  thread_id: MOCK_THREAD_ID,
  title: "Scroll to bottom with a subtask card",
  updated_at: "2026-11-13T12:00:00Z",
  messages: [
    ...FILLER_MESSAGES,
    {
      type: "human",
      id: "msg-human-subtask",
      content: [
        { type: "text", text: "Kick off a subtask for the scroll test." },
      ],
    },
    {
      type: "ai",
      id: "msg-ai-subtask",
      content: "",
      additional_kwargs: {},
      response_metadata: {},
      tool_calls: TASK_PROMPTS.map((prompt, index) => ({
        id: `call-scroll-subtask-${index}`,
        name: "task",
        args: {
          subagent_type: "general-purpose",
          prompt,
        },
        type: "tool_call",
      })),
      invalid_tool_calls: [],
    },
  ],
};

/** The subtask card container (matches the idiom in subtask-card.spec.ts). */
function subtaskCard(title: Locator): Locator {
  return title.locator("xpath=ancestor::div[contains(@class,'rounded-lg')][1]");
}

test.describe("Scroll-to-bottom button", () => {
  test("stays clickable below the transcript while subtask cards scroll", async ({
    page,
  }) => {
    test.setTimeout(60_000);
    mockLangGraphAPI(page, { threads: [subtaskThread] });

    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    await page.reload();

    const lastCard = subtaskCard(page.getByTitle(LAST_TASK_PROMPT));
    await expect(lastCard).toBeVisible({ timeout: 15_000 });

    // Scroll up with a wheel event to release the bottom-follow lock.
    const scroller = page.getByRole("log").locator("> div");
    const button = page.getByRole("button", {
      name: "Scroll to bottom",
      exact: true,
    });
    await expect(async () => {
      await scroller.evaluate((el) => {
        el.scrollTop = el.scrollHeight;
      });
      await expect
        .poll(() =>
          scroller.evaluate(
            (el) => el.scrollHeight - el.clientHeight - el.scrollTop,
          ),
        )
        .toBeLessThanOrEqual(1);
      const box = await scroller.boundingBox();
      if (!box) {
        throw new Error("scroll container is not visible");
      }
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
      await page.mouse.wheel(0, -SCROLL_UP_PX);
      await expect(button).toBeVisible({ timeout: 2_000 });

      await expect(button).toBeInViewport();
      const transcriptBottom = await scroller.evaluate(
        (el) => el.getBoundingClientRect().bottom,
      );
      const jump = await button.boundingBox();
      expect(jump?.y).toBeGreaterThanOrEqual(transcriptBottom - 1);

      await button.click({ timeout: 2_000 });
    }).toPass({ timeout: 45_000 });

    await expect
      .poll(() =>
        scroller.evaluate(
          (el) => el.scrollTop + el.clientHeight >= el.scrollHeight - 4,
        ),
      )
      .toBe(true);
    await expect(button).toHaveCount(0);
  });
});

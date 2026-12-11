import { expect, test, type Page } from "@playwright/test";

import { textOfMessage } from "@/core/threads/utils";

import { SYNTH_ID, synthDetail } from "../fixtures/synth";

import { MOCK_THREAD_ID, mockLangGraphAPI } from "./utils/mock-api";

const route = `/workspace/chats/${MOCK_THREAD_ID}`;
const composer = (page: Page) =>
  page.getByRole("textbox", { name: "Message", exact: true });
const pressSend = (page: Page) =>
  page.getByRole("button", { name: "Send", exact: true });
const status = (page: Page) => page.getByTestId("composer-status");

function seed(
  page: Page,
  uploadLimits?: {
    max_files: number;
    max_file_size: number;
    max_total_size: number;
  },
) {
  mockLangGraphAPI(page, {
    uploadLimits,
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Inventory",
        messages: [
          { id: "start", type: "human", content: "Check the shelves." },
          { id: "answer", type: "ai", content: "The first shelf is empty." },
        ],
      },
    ],
  });
}

test("@phone the message box has one row of usable controls", async ({
  page,
}) => {
  seed(page);
  await page.addInitScript(() => {
    Object.defineProperty(window, "SpeechRecognition", {
      configurable: true,
      value: class SpeechRecognition {},
    });
  });
  await page.goto(route);
  await expect(composer(page)).toHaveAttribute(
    "placeholder",
    "Type your message",
  );
  for (const width of [320, 360]) {
    await page.setViewportSize({ width, height: 640 });
    await expect(pressSend(page)).toBeDisabled();
    await expect
      .poll(async () => {
        const controls = await page.evaluate(() => {
          const send = document.querySelector('[aria-label="Send"]');
          const options = document.querySelector(
            '[data-testid="composer-options"]',
          );
          const mic = document.querySelector(
            '[data-testid="voice-input-button"]',
          );
          const attach = document.querySelector(
            '[data-testid="add-attachments-button"]',
          );
          return {
            spill: document.documentElement.scrollWidth > window.innerWidth,
            boxes: [attach, mic, options, send].map((control) =>
              control?.getBoundingClientRect().toJSON(),
            ),
          };
        });
        const [attach, mic, options, send] = controls.boxes;
        if (!attach || !mic || !options || !send || controls.spill)
          return false;
        return (
          controls.boxes.every((box) => box.width >= 44 && box.height >= 44) &&
          Math.abs(attach.y - send.y) <= 1 &&
          attach.right <= mic.left &&
          mic.right <= options.left &&
          options.right <= send.left &&
          send.right <= width
        );
      })
      .toBe(true);
  }
  await page.getByRole("button", { name: "Attach", exact: true }).click();
  await expect(
    page
      .getByRole("dialog", { name: "Attach a file" })
      .getByRole("button", { name: /Choose a file or take a photo/ }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(
    page.getByRole("button", { name: "Attach", exact: true }),
  ).toBeFocused();
});

for (const [code, text, action] of [
  [409, /still writing a reply/, null],
  [401, /You have been signed out/, "Sign in"],
  [null, /cannot reach its server/, "Send again"],
] as const) {
  test(`@phone an unavailable send preserves the draft and explains ${code ?? "the connection"}`, async ({
    page,
  }) => {
    seed(page);
    let rejected = false;
    const pattern = `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/stream`;
    await page.route(pattern, async (mock) => {
      rejected = true;
      if (code === null) await mock.abort("connectionreset");
      else
        await mock.fulfill({
          status: code,
          json: {
            detail:
              code === 409
                ? "Another run is active"
                : "Synthetic technical failure",
          },
        });
    });
    await page.goto(route);
    await composer(page).fill("How many parts are on the second shelf?");
    await pressSend(page).click();
    await expect.poll(() => rejected).toBe(true);
    await expect(status(page)).toContainText("Not sent.");
    await expect(status(page)).toContainText(text);
    await expect(
      page.getByText(/Synthetic technical failure|Another run is active/),
    ).toHaveCount(0);
    await expect(composer(page)).toHaveValue(
      "How many parts are on the second shelf?",
    );
    await expect(pressSend(page).locator("svg")).toHaveClass(/arrow-up/);
    if (action === "Sign in") {
      await expect(
        status(page).getByRole("link", { name: action }),
      ).toHaveAttribute("href", `/login?next=${encodeURIComponent(route)}`);
    }
    if (action === "Send again") {
      await page.unroute(pattern);
      await status(page).getByRole("button", { name: action }).click();
      await expect(composer(page)).toHaveValue("");
    } else {
      await page.reload();
      await expect(composer(page)).toHaveValue(
        "How many parts are on the second shelf?",
      );
    }
  });
  test(`@phone a failed send keeps the message and later draft for ${code ?? "a lost connection"}`, async ({
    page,
  }) => {
    seed(page);
    const sent = "How many parts are on the second shelf?";
    const newer = "Please also check the warehouse.";
    const combined = `${sent}\n\n${newer}`;
    const retries: string[] = [];
    let allowRetry = false;
    let release!: () => void;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    const pattern = `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/stream`;
    await page.route(pattern, async (mock) => {
      if (allowRetry) {
        const payload = mock.request().postDataJSON() as {
          input: { messages: Parameters<typeof textOfMessage>[0][] };
        };
        const human = payload.input.messages.find(
          (message) => message.type === "human",
        );
        retries.push(human ? (textOfMessage(human) ?? "") : "");
        return mock.fallback();
      }
      await held;
      if (code === null) return mock.abort("connectionreset");
      await mock.fulfill({
        status: code,
        json: {
          detail: code === 409 ? "Another run is active" : "Synthetic refusal",
        },
      });
    });
    try {
      await page.goto(route);
      await composer(page).fill(sent);
      await pressSend(page).click();
      await expect(page.getByText(sent, { exact: true })).toBeVisible();
      await expect(composer(page)).toHaveValue("");
      await composer(page).fill(newer);
      release();

      await expect(status(page)).toContainText("Not sent.");
      await expect(status(page)).toContainText(text);
      await expect(composer(page)).toHaveValue(combined);
      expect(retries).toEqual([]);

      allowRetry = true;
      if (action === "Send again") {
        await status(page).getByRole("button", { name: action }).click();
      } else {
        await pressSend(page).click();
      }
      await expect.poll(() => retries).toEqual([combined]);
      await expect(composer(page)).toHaveValue("");
      await expect(
        status(page).getByText("Not sent.", { exact: true }),
      ).toHaveCount(0);
      expect(retries).toEqual([combined]);
    } finally {
      release();
    }
  });
}

test("@phone file limits explain each rejected batch and keep attachments that fit", async ({
  page,
}) => {
  seed(page, { max_files: 2, max_file_size: 1024, max_total_size: 1536 });
  await page.goto(route);
  const picker = page.locator("input[type=file]").first();
  const file = (name: string, length: number) => ({
    name,
    mimeType: "text/plain",
    buffer: Buffer.alloc(length),
  });
  await picker.setInputFiles([
    file("notes.txt", 800),
    file("oversize.txt", 1025),
    file("totals.txt", 800),
  ]);
  await expect(status(page)).toContainText("oversize.txt was not added.");
  await expect(status(page)).toContainText("It is larger than 1 kB");
  await expect(status(page)).toContainText("totals.txt was not added.");
  await expect(status(page)).toContainText("1.5 kB together.");
  await expect(
    page.getByRole("button", { name: "Remove notes.txt" }),
  ).toBeVisible();
  await picker.setInputFiles([file("next.txt", 400), file("extra.txt", 100)]);
  await expect(status(page)).toContainText("1 file was not added.");
  await expect(status(page)).toContainText("up to 2 files");
  const remove = page.getByRole("button", { name: "Remove notes.txt" });
  await remove.focus();
  await page.keyboard.press("Enter");
  await expect(remove).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Remove next.txt" }),
  ).toBeVisible();
});

test("@phone the shared synth privacy line remains clear of the composer", async ({
  page,
}) => {
  const synth = synthDetail({ name: "Dispatch desk", owner_id: "default" });
  mockLangGraphAPI(page, {
    features: { agentInstancesEnabled: true },
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Delivery routes",
        agent_instance: {
          id: SYNTH_ID,
          name: synth.name,
          requester_id: "default",
          status: "active",
        },
        messages: [{ type: "human", id: "q", content: "Check the route." }],
      },
    ],
  });
  await page.route(`**/api/agent-instances/${SYNTH_ID}`, (mock) =>
    mock.fulfill({ json: synth }),
  );
  await page.route(
    `**/api/agent-instances/${SYNTH_ID}/conversations/${MOCK_THREAD_ID}/participants`,
    (mock) =>
      mock.fulfill({
        json: {
          kind: "conversation",
          requester_id: "default",
          participants: [
            {
              user_id: "default",
              added_by: null,
              added_at: "2026-01-15T00:00:00Z",
            },
          ],
        },
      }),
  );
  await page.goto(route);
  const privacy = page.getByText(
    /Only the people in this conversation can read it/,
  );
  for (const width of [360, 375, 1280]) {
    await page.setViewportSize({ width, height: 640 });
    await expect(privacy).toBeVisible();
    await expect
      .poll(() =>
        privacy.evaluate((element) => {
          const box = element.getBoundingClientRect();
          return [0.1, 0.3, 0.5, 0.7, 0.9]
            .flatMap((x) =>
              [0.15, 0.5, 0.85].map((y) =>
                element.contains(
                  document.elementFromPoint(
                    box.left + x * box.width,
                    box.top + y * box.height,
                  ),
                ),
              ),
            )
            .filter(Boolean).length;
        }),
      )
      .toBe(15);
  }
});

test("@phone reaching 80 percent of context offers a new chat", async ({
  page,
}) => {
  seed(page);
  await page.route(`**/api/threads/${MOCK_THREAD_ID}/token-usage`, (route) =>
    route.fulfill({
      json: {
        thread_id: MOCK_THREAD_ID,
        context_usage: {
          token_count: 800,
          max_context_tokens: 1000,
          percentage: 80,
        },
      },
    }),
  );
  await page.goto(route);
  const slot = status(page);
  await expect(slot).toContainText("This conversation is getting long.");
  await slot.getByRole("link", { name: "New chat" }).click();
  await expect(page).toHaveURL("/workspace/chats/new");
});

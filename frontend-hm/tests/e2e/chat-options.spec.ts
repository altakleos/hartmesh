import { expect, test, type Page } from "@playwright/test";

import { model, serve, usual } from "./utils/chat-options";
import { handleRunStream, MOCK_THREAD_ID } from "./utils/mock-api";

const NAMES = {
  6: "Modell",
  19: "Example Model Large",
  40: "Example Reasoning Model With A Long Name",
} as const;
const button = (page: Page) => page.getByTestId("composer-options");
const window = (page: Page) =>
  page.getByRole("dialog", { name: "Options for this chat" });

/** What is wrong with the row, as a person would find it. */
const faults = (page: Page) =>
  page.evaluate(() => {
    const found: string[] = [];
    const form = document.querySelector("textarea")!.closest("form")!;
    const own = form.querySelector<HTMLElement>(
      '[data-testid="composer-options"]',
    )!;
    const row = [
      ...form.querySelectorAll<HTMLElement>(
        '[data-testid="add-attachments-button"],[data-testid="voice-input-button"],[data-testid="voice-transcription-button"],[data-testid="composer-options"],[type="submit"]',
      ),
    ];
    const boxes = row.map((control) => control.getBoundingClientRect());
    if (row.length !== 4) found.push(`${row.length} controls`);
    if (document.documentElement.scrollWidth > innerWidth)
      found.push("sideways scroll");
    const middle = (box: DOMRect) => box.top + box.height / 2;
    boxes.forEach((box, place) => {
      const name = row[place]!.dataset.testid ?? "send";
      // The button that records for the server is smaller beside a mouse.
      const least =
        name === "voice-transcription-button" && innerWidth >= 640
          ? 35.9
          : 43.9;
      if (box.width < least || box.height < least) found.push(`small: ${name}`);
      if (box.left < 0 || box.right > innerWidth) found.push(`out: ${name}`);
      if (Math.abs(middle(box) - middle(boxes[0]!)) > 2)
        found.push(`another row: ${name}`);
      const next = boxes[place + 1];
      if (next && next.left < box.right - 0.5) found.push(`over: ${name}`);
    });
    // As high as a button with its sign alone.
    if (own.getBoundingClientRect().height > boxes[0]!.height + 0.5)
      found.push("high");
    if (own.scrollHeight > own.clientHeight + 1) found.push("cut below");
    // Letters that are seen before the "…".
    const name = own.querySelector<HTMLElement>(".truncate")!;
    const text = name.textContent ?? "";
    const canvas = document.createElement("canvas").getContext("2d")!;
    const style = getComputedStyle(name);
    canvas.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
    const cut = name.scrollWidth > name.clientWidth;
    const least = text.slice(0, 8) + (cut ? "…" : "");
    if (canvas.measureText(least).width > name.clientWidth + 0.5)
      found.push(`fewer than eight letters in ${name.clientWidth}px`);
    return found;
  });

/** A browser that listens, and a microphone that records, until told to stop. */
function microphone() {
  class SpeechRecognition {
    onstart?: () => void;
    onend?: () => void;
    start() {
      this.onstart?.();
    }
    stop() {
      this.onend?.();
    }
    abort() {
      this.onend?.();
    }
  }
  class MediaRecorder {
    static isTypeSupported = () => true;
    state = "inactive";
    mimeType = "audio/webm";
    start() {
      this.state = "recording";
    }
    stop() {
      this.state = "inactive";
    }
  }
  const values = { SpeechRecognition, MediaRecorder };
  for (const [name, value] of Object.entries(values))
    Object.defineProperty(globalThis, name, { configurable: true, value });
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia: () => Promise.resolve({ getTracks: () => [] }) },
  });
}

const SIZES = [
  [320, 100],
  [320, 200],
  [360, 100],
  [360, 200],
  [768, 100],
  [1280, 100],
] as const;

for (const [width, scale] of SIZES)
  for (const locale of ["en-US", "zh-CN"])
    for (const state of ["dictating", "recording", "answering"] as const)
      test(`${width}px at ${scale}% in ${locale}: the row stays one while ${state} @phone`, async ({
        page,
        context,
        baseURL,
      }) => {
        await context.addCookies([
          { name: "locale", value: locale, url: baseURL! },
        ]);
        await page.setViewportSize({ width, height: 800 });
        await page.addInitScript(microphone);
        const long = model("long", NAMES[40]);
        const server = await serve(page, {
          models: [usual, long],
          chat: { model_name: "long", mode: "ultra" },
          voiceInput:
            state === "recording"
              ? {
                  enabled: true,
                  max_audio_bytes: 1_000_000,
                  max_duration_seconds: 120,
                }
              : undefined,
          run: () => new Promise<void>(() => undefined),
        });
        await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
        if (scale !== 100)
          await page.addStyleTag({
            content: `html{font-size:${scale}%!important}`,
          });
        await expect(button(page)).toContainText(NAMES[40]);
        const box = page.locator("textarea").first();
        const words = "Count the shelves, and then count them again. ".repeat(
          9,
        );
        await box.fill(words);
        const speak = page.getByTestId(
          state === "recording"
            ? "voice-transcription-button"
            : "voice-input-button",
        );
        if (state !== "answering") {
          await speak.click();
          await expect(speak).toHaveAttribute("aria-pressed", "true");
          await expect.poll(() => faults(page)).toEqual([]);
          return;
        }
        const send = page.locator('form [type="submit"]').first();
        await send.click();
        await expect.poll(() => server.sent.length).toBe(1);
        await box.fill(words);
        // Stop stands in the place of the options meanwhile.
        const stop = page.getByRole("button", {
          name: locale === "en-US" ? "Stop current work" : "停止当前工作",
          exact: true,
        });
        await expect(stop).toBeVisible();
        await expect(button(page)).toHaveCount(0);
        const row = [page.getByTestId("add-attachments-button"), speak];
        await expect(async () => {
          let right = 0;
          const middles: number[] = [];
          for (const control of [...row, stop, send]) {
            const place = (await control.boundingBox())!;
            expect(place.x).toBeGreaterThanOrEqual(right - 0.5);
            right = place.x + place.width;
            middles.push(place.y + place.height / 2);
          }
          expect(right).toBeLessThanOrEqual(width);
          expect(
            Math.max(...middles) - Math.min(...middles),
          ).toBeLessThanOrEqual(2);
        }).toPass({ timeout: 5_000 });
      });

for (const [width, scale] of SIZES)
  for (const locale of ["en-US", "zh-CN"])
    test(`${width}px at ${scale}% in ${locale}: the button names the model in one row @phone`, async ({
      page,
      context,
      baseURL,
    }) => {
      await context.addCookies([
        { name: "locale", value: locale, url: baseURL! },
      ]);
      await page.setViewportSize({ width, height: 800 });
      await page.addInitScript(() => {
        Object.defineProperty(globalThis, "SpeechRecognition", {
          configurable: true,
          value: class SpeechRecognition {},
        });
      });
      const rows = Object.values(NAMES).map((name) => model(name, name));
      const server = await serve(page, { models: [usual, ...rows] });
      for (const { name } of rows)
        for (const mode of [null, "ultra"]) {
          server.chats[MOCK_THREAD_ID] = { model_name: name, mode };
          await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
          if (scale !== 100)
            await page.addStyleTag({
              content: `html{font-size:${scale}%!important}`,
            });
          await expect(button(page)).toContainText(name);
          await expect(button(page)).toHaveAccessibleName(
            new RegExp(`${name}$`),
          );
          await page
            .locator("textarea")
            .first()
            .fill("Count the shelves, and then count them again. ".repeat(9));
          await expect.poll(() => faults(page), { message: name }).toEqual([]);
        }
    });

test("a choice holds for its chat, and with the tick for new ones @phone", async ({
  page,
}) => {
  const server = await serve(page, {
    models: [usual, model("large", "Large model", { good_for: "harder_work" })],
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(button(page)).toHaveText("Usual model");
  await button(page).click();
  const list = window(page).getByRole("combobox", { name: "Model" });
  await expect(list.locator("optgroup")).toHaveCount(2);
  await expect(window(page).getByRole("checkbox")).toHaveCount(0);
  await list.selectOption("large");
  await expect(
    window(page).getByText(
      'This holds for this chat. A new chat starts with Usual model and "Normal".',
    ),
  ).toBeVisible();
  await expect(
    window(page).getByText(
      "Whichever model you choose, what you write can go to Birch Example and Cedar Example.",
    ),
  ).toBeVisible();
  await expect
    .poll(() => server.chats[MOCK_THREAD_ID]?.model_name)
    .toBe("large");
  expect(server.newChats.model_name).toBeNull();
  await window(page)
    .getByRole("checkbox", { name: "Use for new chats, too" })
    .check();
  await expect.poll(() => server.newChats.model_name).toBe("large");
  await expect(
    window(page).getByText("New chats start like this, too."),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(button(page)).toBeFocused();
  await expect(button(page)).toHaveText("Large model");
  await page.goto("/workspace/chats/new");
  await expect(button(page)).toHaveText("Large model");
  await page.reload();
  await expect(button(page)).toHaveText("Large model");
});

test("a choice that can't be loaded is said, and the next message names no model @phone", async ({
  page,
}) => {
  let reads = false;
  const large = { model_name: "large", mode: "ultra" };
  const server = await serve(page, {
    models: [usual, model("large", "Large model")],
    chat: large,
    reads: () => reads,
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await button(page).click();
  await expect(
    window(page).getByText("The options could not be loaded."),
  ).toBeVisible({ timeout: 15_000 });
  await expect(
    window(page).getByRole("combobox", { name: "Model" }),
  ).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(button(page)).toHaveText("");
  await page.locator("textarea").first().fill("Go on");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect.poll(() => server.sent.length).toBe(1);
  expect(server.sent[0]).not.toHaveProperty("model_name");
  expect(server.sent[0]).not.toHaveProperty("mode");
  reads = true;
  await button(page).click();
  const again = window(page).getByRole("button", { name: "Try again" });
  // It may have been read again by itself meanwhile.
  if (await again.isVisible()) await again.click();
  await page.keyboard.press("Escape");
  await expect(button(page)).toContainText("Large model");
  expect(server.chats[MOCK_THREAD_ID]).toEqual(large);
});

test("a server that doesn't answer about the choice holds no message back for long @phone", async ({
  page,
}) => {
  const server = await serve(page, { reads: () => "silent" });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await page.locator("textarea").first().fill("Go on");
  const send = page.getByRole("button", { name: "Send", exact: true });
  await expect(send).toBeEnabled({ timeout: 15_000 });
  await button(page).click();
  await expect(
    window(page).getByText("The options could not be loaded."),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await send.click();
  await expect.poll(() => server.sent.length).toBe(1);
  expect(server.sent[0]).not.toHaveProperty("model_name");
});

test("an unsaved choice shows a warning and is still used @phone", async ({
  page,
}) => {
  let saves = false;
  const server = await serve(page, {
    models: [usual, model("large", "Large model")],
    saves: () => saves,
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await button(page).click();
  await window(page)
    .getByRole("combobox", { name: "Model" })
    .selectOption("large");
  await expect(
    window(page).getByText("Not saved. Your next message still goes with"),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(button(page)).toHaveText("Large model");
  saves = true;
  await page.locator("textarea").first().fill("Go on");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect.poll(() => server.sent.at(-1)?.model_name).toBe("large");
  await expect
    .poll(() => server.chats[MOCK_THREAD_ID]?.model_name)
    .toBe("large");
});

const largeOnce = {
  model_name: "large",
  model_choice: { model_name: "large", chosen: true },
};

test("leaving an unsent new chat drops what was picked for it", async ({
  page,
}) => {
  const server = await serve(page, {
    models: [usual, model("large", "Large model")],
  });
  await page.goto("/workspace/chats/new");
  const fresh = page.getByRole("link", { name: "New chat" }).first();
  for (const round of [1, 2]) {
    await expect(button(page)).toHaveText("Usual model");
    await button(page).click();
    await window(page)
      .getByRole("combobox", { name: "Model" })
      .selectOption("large");
    await page.keyboard.press("Escape");
    await expect(button(page)).toHaveText("Large model");
    await page.getByRole("link", { name: "Shelves" }).first().click();
    await expect(page).toHaveURL(new RegExp(MOCK_THREAD_ID));
    await fresh.click();
    // In round two the link is used again while already on an empty chat.
    if (round === 2) await fresh.click();
    await expect(page).toHaveURL(/chats\/new$/);
    await expect(button(page)).toHaveText("Usual model");
  }
  expect(server.sent).toEqual([]);
  expect(server.newChats.model_name).toBeNull();
});

for (const begun of ["a starter", "a file"])
  test(`a model picked up front is still used by a chat opened through ${begun}`, async ({
    page,
  }) => {
    const inputs: unknown[] = [];
    const server = await serve(page, {
      models: [usual, model("large", "Large model")],
      run: (route) => {
        const { input } = route.request().postDataJSON() as { input: unknown };
        inputs.push(input);
        return handleRunStream(route);
      },
    });
    // A starter of the test's own, which writes words into the box.
    const words = "Count the shelves, please.";
    await page.route("**/api/first-page?**", (route) =>
      route.fulfill({
        json: {
          rows: [
            {
              key: "test:count",
              id: "count",
              does: "write",
              title: { en: "Count something", zh: "" },
              message: { en: words, zh: "" },
            },
          ],
        },
      }),
    );
    await page.route("**/api/threads/*/uploads", (route) =>
      route.fulfill({
        json: {
          success: true,
          message: "Uploaded",
          files: [
            {
              filename: "shelves.csv",
              size: 4,
              path: "shelves.csv",
              virtual_path: "/mnt/user-data/uploads/shelves.csv",
              artifact_url: "/api/threads/new/uploads/shelves.csv",
              extension: ".csv",
            },
          ],
        },
      }),
    );
    await page.goto("/workspace/chats/new");
    await button(page).click();
    await window(page)
      .getByRole("combobox", { name: "Model" })
      .selectOption("large");
    await page.keyboard.press("Escape");
    const box = page.locator("textarea").first();
    if (begun === "a starter") {
      await page
        .getByTestId("new-chat-starters")
        .getByRole("button", { name: /Count something/ })
        .click();
      await expect(box).toHaveValue(words);
    } else {
      await page.getByLabel("Upload files").setInputFiles({
        name: "shelves.csv",
        mimeType: "text/csv",
        buffer: Buffer.from("a,b\n"),
      });
      await expect(page.getByTitle("shelves.csv")).toBeVisible();
      await box.fill(words);
    }
    await expect(button(page)).toHaveText("Large model");
    await page.getByRole("button", { name: "Send", exact: true }).click();
    await expect.poll(() => server.sent.length).toBe(1);
    expect(server.sent[0]).toMatchObject(largeOnce);
    const message = JSON.stringify(inputs[0]);
    expect(message).toContain(words);
    expect(message.includes("shelves.csv")).toBe(begun === "a file");
    // What new chats start with is left as it was.
    expect(server.newChats.model_name).toBeNull();
  });

test("regenerating asks the model picked since the first reply", async ({
  page,
}) => {
  const answer = { type: "ai", id: "first-answer", content: "Twelve." };
  const server = await serve(page, {
    models: [usual, model("large", "Large model")],
    answered: [answer],
  });
  await page.route(
    `**/api/threads/${MOCK_THREAD_ID}/runs/regenerate/prepare`,
    (route) =>
      route.fulfill({
        json: {
          input: {
            messages: [{ type: "human", id: "start", content: "Count them." }],
          },
          checkpoint: { checkpoint_id: "before", checkpoint_ns: "" },
          metadata: { regenerate_from_message_id: answer.id },
          target_run_id: `run-${MOCK_THREAD_ID}`,
        },
      }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(button(page)).toHaveText("Usual model");
  await button(page).click();
  await window(page)
    .getByRole("combobox", { name: "Model" })
    .selectOption("large");
  await page.keyboard.press("Escape");
  await expect
    .poll(() => server.chats[MOCK_THREAD_ID]?.model_name)
    .toBe("large");
  await page
    .getByTestId("latest-reply-actions")
    .getByRole("button", { name: "More", exact: true })
    .click();
  await page
    .getByRole("dialog", { name: "This reply" })
    .getByRole("button", { name: /^Ask again/ })
    .click();
  await expect.poll(() => server.sent.length).toBe(1);
  expect(server.sent[0]).toMatchObject({
    model_name: "large",
    model_choice: { model_name: "large" },
  });
});

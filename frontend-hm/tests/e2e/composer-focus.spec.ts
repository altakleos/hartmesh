import {
  devices,
  expect,
  test,
  type Locator,
  type Page,
} from "@playwright/test";

import { agent, setupAgents } from "../e2e-real-backend/utils/compose-agents";

import {
  mockLangGraphAPI,
  type MockAPIOptions,
  MOCK_RUN_ID,
  MOCK_THREAD_ID,
} from "./utils/mock-api";
import { expectPressableTarget } from "./utils/pressable-target";

const chatPath = `/workspace/chats/${MOCK_THREAD_ID}`;
const newChatPath = "/workspace/chats/new";
const draft = [
  "Check the schedule for Monday.",
  "Call the supplier on Tuesday.",
  "Count the stock on Wednesday.",
  "Review the routing on Thursday.",
  "Tell the team about any delays.",
  "Send me the list on Friday.",
].join("\n");
const controlSelector =
  'button, a[href], input, select, [role="button"], [data-composer-chip]';

type Point = { x: number; y: number };

async function press(page: Page, touch: boolean, { x, y }: Point) {
  if (touch) await page.touchscreen.tap(x, y);
  else await page.mouse.click(x, y);
}

async function expectOwnHitArea(control: Locator) {
  await expect(control).toBeVisible();
  await expect
    .poll(() =>
      control.evaluate((element) => {
        const { x, y, width, height } = element.getBoundingClientRect();
        return [0.2, 0.5, 0.8].every((column) =>
          [0.2, 0.5, 0.8].every((row) =>
            element.contains(
              document.elementFromPoint(x + width * column, y + height * row),
            ),
          ),
        );
      }),
    )
    .toBe(true);
}

async function fieldOn(
  page: Page,
  route: string,
  writing = false,
  models?: MockAPIOptions["models"],
) {
  mockLangGraphAPI(page, {
    features: { runInputs: writing },
    models,
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Delivery schedule",
        messages: [
          {
            type: "human",
            id: "question",
            content: "Check the delivery times.",
          },
          ...(!writing
            ? [
                {
                  type: "ai",
                  id: "answer",
                  content: "The delivery is due on Tuesday morning.",
                },
              ]
            : []),
        ],
      },
    ],
  });
  if (writing) {
    const active = {
      run_id: MOCK_RUN_ID,
      thread_id: MOCK_THREAD_ID,
      status: "running",
      assistant_id: "lead_agent",
      metadata: {},
      kwargs: {},
      created_at: new Date().toISOString(),
    };
    await page.route(`**/api/threads/${MOCK_THREAD_ID}/inputs`, (route) =>
      route.fulfill({ json: { items: [], active_run_id: MOCK_RUN_ID } }),
    );
    await page.route(
      `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs`,
      (route) => route.fulfill({ json: [active] }),
    );
    await page.route(
      `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/${MOCK_RUN_ID}`,
      (route) => route.fulfill({ json: active }),
    );
    await page.route(
      `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/${MOCK_RUN_ID}/stream*`,
      () => undefined,
    );
  }
  await page.goto(route);
  await expect(page.getByTestId("add-attachments-button")).toBeVisible();
  const field = page.getByRole("textbox", { name: "Message", exact: true });
  await expect(field).toBeEditable();
  return field;
}

async function blankPoints(field: Locator, footerGap = false) {
  return field.evaluate(
    (element, { controls, footerGap }) => {
      const box = element
        .closest("form")!
        .querySelector<HTMLElement>('[data-slot="input-group"]')!;
      const region = footerGap
        ? box.querySelector<HTMLElement>(
            ':scope > [data-slot="input-group-addon"][data-align="block-end"]:last-child',
          )!
        : box;
      const bounds = region.getBoundingClientRect();
      const excluded = [element, ...box.querySelectorAll(controls)].map(
        (control) => control.getBoundingClientRect(),
      );
      const points: Point[] = [];
      const startY = footerGap
        ? (bounds.top + bounds.bottom) / 2
        : bounds.top + 4;
      const endY = footerGap ? startY + 1 : bounds.bottom;
      for (let y = startY; y < endY; y += 8) {
        for (
          let x = bounds.left + 4;
          x < bounds.right;
          x += footerGap ? 1 : 8
        ) {
          const hit = document.elementFromPoint(x, y);
          if (
            region.contains(hit) &&
            !excluded.some(
              (rect) =>
                x >= rect.left &&
                x < rect.right &&
                y >= rect.top &&
                y < rect.bottom,
            )
          ) {
            points.push({ x, y });
          }
        }
      }
      return points;
    },
    { controls: controlSelector, footerGap },
  );
}

async function pointBelow(field: Locator) {
  const { x, y, width, height } = (await field.boundingBox())!;
  return { x: x + width / 2, y: y + height + 8 };
}

async function footerGap(field: Locator) {
  const points = await blankPoints(field, true);
  expect(points.length).toBeGreaterThan(0);
  return points[Math.floor(points.length / 2)]!;
}

async function checkBlankGrid(page: Page, field: Locator, touch: boolean) {
  const points = await blankPoints(field);
  expect(points.length).toBeGreaterThan(40);
  const result = await field.evaluateHandle((element, controls) => {
    const entries: {
      focused: boolean;
      control: boolean;
      target: string | null;
    }[] = [];
    const monitor = new AbortController();
    let control = false;
    const options = { capture: true, signal: monitor.signal };
    element.blur();
    document.addEventListener(
      "pointerdown",
      (event) => {
        const target = event.target;
        // Touch adjustment can deliver a press to a nearby control even when
        // the exact pixel misses its rectangle. Leave that control to its own
        // action tests and keep this grid on the blank surface.
        control =
          event.pointerType === "touch" &&
          target instanceof Element &&
          (element.contains(target) || !!target.closest(controls));
        if (control) event.preventDefault();
      },
      options,
    );
    document.addEventListener(
      "click",
      (event) => {
        if (control) {
          event.preventDefault();
          event.stopImmediatePropagation();
        }
      },
      options,
    );
    document.addEventListener(
      "pointerup",
      (event) => {
        const focused = element === document.activeElement;
        entries.push({
          focused,
          control,
          target:
            event.target instanceof Element
              ? event.target.outerHTML.slice(0, 120)
              : null,
        });
        if (focused) element.blur();
      },
      options,
    );
    return { entries, monitor };
  }, controlSelector);
  for (const point of points) await press(page, touch, point);
  const observations = await result.evaluate(({ entries, monitor }) => {
    monitor.abort();
    return entries;
  });
  await result.dispose();
  expect(observations).toHaveLength(points.length);
  expect(observations.filter((event) => !event.control).length).toBeGreaterThan(
    40,
  );
  expect(
    observations.flatMap((event, index) =>
      event.control || event.focused
        ? []
        : [{ ...points[index], target: event.target }],
    ),
  ).toEqual([]);
}

async function selection(field: Locator) {
  return field.evaluate((element) => {
    if (element instanceof HTMLTextAreaElement) {
      return {
        start: element.selectionStart,
        end: element.selectionEnd,
        text: element.value.slice(element.selectionStart, element.selectionEnd),
        length: element.value.length,
      };
    }
    const selected = window.getSelection()!;
    const edges = selected.getRangeAt(0);
    const prefix = document.createRange();
    prefix.selectNodeContents(element);
    prefix.setEnd(edges.startContainer, edges.startOffset);
    const start = prefix.toString().length;
    const text = selected.toString();
    return {
      start,
      end: start + text.length,
      text,
      length: element.textContent.length,
    };
  });
}

async function positionInThirdLine(field: Locator) {
  return field.evaluate((element) => {
    if (!(element instanceof HTMLTextAreaElement)) {
      const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const stock = node.textContent?.indexOf("stock") ?? -1;
        if (stock < 0) continue;
        const range = document.createRange();
        range.setStart(node, stock);
        range.setEnd(node, stock + 5);
        const rect = range.getBoundingClientRect();
        return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 };
      }
      throw new Error("The draft must contain the selected word");
    }
    const rect = element.getBoundingClientRect();
    const style = getComputedStyle(element);
    const context = document.createElement("canvas").getContext("2d")!;
    context.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
    const line = Number.parseFloat(style.lineHeight);
    return {
      x: rect.left + context.measureText("Count the sto").width,
      y: rect.top + 2.5 * line - element.scrollTop,
    };
  });
}

async function checkCaret(page: Page, field: Locator, touch: boolean) {
  await field.fill(draft);
  for (const point of [await pointBelow(field), await footerGap(field)]) {
    await press(page, touch, point);
    const current = await selection(field);
    expect(current.start).toBe(current.length);
    expect(current.end).toBe(current.length);
  }
  await field.evaluate((element) => {
    element.scrollTop = 0;
  });
  const position = await positionInThirdLine(field);
  await press(page, touch, position);
  const current = await selection(field);
  expect(current.start).toBeGreaterThanOrEqual(draft.indexOf("stock"));
  expect(current.start).toBeLessThanOrEqual(draft.indexOf("stock") + 5);
}

const tags = ["@workspace-smoke", "@phone"];
test.beforeEach(async ({ page, hasTouch }) => {
  await page.setViewportSize(
    hasTouch ? { width: 360, height: 640 } : { width: 1280, height: 800 },
  );
});

for (const path of [chatPath, newChatPath]) {
  const title = path === newChatPath ? "New chat" : "a conversation";
  test(
    `every unobstructed point focuses the message field in ${title}`,
    { tag: tags },
    async ({ page, browserName, hasTouch }) => {
      test.setTimeout(240_000);
      if (hasTouch && browserName === "webkit") {
        await page.setViewportSize(devices["iPhone SE"].viewport);
      }
      await checkBlankGrid(page, await fieldOn(page, path), hasTouch);
    },
  );

  test(
    `presses around the editor and presses on text place the caret in ${title}`,
    { tag: tags },
    async ({ page, hasTouch }) => {
      const field = await fieldOn(page, path);
      await checkCaret(page, field, hasTouch);
      const word = await positionInThirdLine(field);
      await page.mouse.dblclick(word.x, word.y);
      expect((await selection(field)).text).toBe("stock");

      await page.mouse.move(word.x - 12, word.y);
      await page.mouse.down();
      try {
        await page.mouse.move(word.x + 36, word.y, { steps: 6 });
        const blank = await pointBelow(field);
        await page.mouse.move(word.x + 36, blank.y, { steps: 6 });
      } finally {
        await page.mouse.up();
      }
      expect((await selection(field)).text).toContain("stock");
    },
  );

  test(
    `a chosen skill has the same focus surface in ${title}`,
    { tag: tags },
    async ({ page, hasTouch }) => {
      test.setTimeout(240_000);
      const field = await fieldOn(page, path);
      await field.fill("/dat");
      await field.press("Enter");
      const remove = page.getByRole("button", {
        name: "Remove /data-analysis",
      });
      await expect(remove).toBeVisible();
      if (hasTouch) await checkBlankGrid(page, field, true);
      await checkCaret(page, field, hasTouch);
      await expectOwnHitArea(remove);
      await remove.click();
      await expect(remove).toHaveCount(0);
      await expect(field).toBeFocused();
    },
  );

  test(
    `the wording request keeps focus outside the locked editor in ${title}`,
    { tag: tags },
    async ({ page, hasTouch }) => {
      const errors: string[] = [];
      page.on("pageerror", (error) => errors.push(error.message));
      const field = await fieldOn(page, path);
      await page.route("**/api/input-polish", () => undefined);
      await field.fill("Review the delivery schedule.");
      await page.getByTestId("composer-options").click();
      await page.getByTestId("polish-input-button").click();
      const cancel = page.getByTestId("cancel-polish-input-button");
      await expect(cancel).toBeVisible();
      await expect(field).toBeDisabled();
      const point = await pointBelow(field);
      await page.waitForFunction(
        ({ x, y }) =>
          document
            .elementFromPoint(x, y)
            ?.closest("form")
            ?.querySelector("[data-message-box]"),
        point,
      );
      await cancel.focus();
      await expect(cancel).toBeFocused();
      await press(page, hasTouch, point);
      expect(
        await cancel.evaluate((button) => button === document.activeElement),
      ).toBe(true);
      await cancel.click();
      await expect(field).toBeEnabled();
      expect(errors).toEqual([]);
    },
  );
}

test(
  "empty areas focus an editable composer while a reply is written",
  { tag: tags },
  async ({ page, hasTouch }) => {
    test.setTimeout(240_000);
    const field = await fieldOn(page, chatPath, true);
    const stop = page.getByRole("button", {
      name: "Stop current work",
      exact: true,
    });
    await expect(stop).toBeVisible();
    await checkBlankGrid(page, field, hasTouch);
    await expectPressableTarget(stop, hasTouch ? 44 : 36);
    await page.route(
      `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/*/cancel*`,
      (route) => route.fulfill({ json: {} }),
    );
    const stopping = page.waitForRequest(
      (request) =>
        request.method() === "POST" &&
        request.url().includes(`/runs/${MOCK_RUN_ID}/cancel`),
    );
    await stop.click();
    await stopping;
  },
);

test(
  "a queued send leaves focus alone while the editor is locked",
  { tag: tags },
  async ({ page, hasTouch }) => {
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const field = await fieldOn(page, chatPath, true);
    await page.route(
      `**/api/threads/${MOCK_THREAD_ID}/runs/*/inputs`,
      () => undefined,
    );
    await field.fill("Also check Thursday's delivery.");
    await page.getByRole("button", { name: "Send", exact: true }).click();
    await expect(field).toBeDisabled();
    const stop = page.getByRole("button", {
      name: "Stop current work",
      exact: true,
    });
    await stop.focus();
    await expect(stop).toBeFocused();
    await press(page, hasTouch, await pointBelow(field));
    expect(
      await stop.evaluate((button) => button === document.activeElement),
    ).toBe(true);
    expect(errors).toEqual([]);
  },
);

test(
  "composer controls keep their targets and actions",
  { tag: tags },
  async ({ page, hasTouch }) => {
    await page.addInitScript(() => {
      localStorage.setItem(
        "deerflow.local-settings",
        JSON.stringify({ context: { mode: "flash" } }),
      );
      class RecognitionStub {
        onend?: () => void;
        start() {
          document.body.dataset.dictation = "started";
        }
        stop() {
          this.onend?.();
        }
        abort() {
          this.onend?.();
        }
      }
      Object.defineProperty(window, "SpeechRecognition", {
        configurable: true,
        value: RecognitionStub,
      });
    });
    const field = await fieldOn(page, newChatPath, false, [
      {
        id: "synthetic-model",
        name: "synthetic-model",
        model: "synthetic-model",
        display_name: "Synthetic model",
        supports_thinking: true,
      },
    ]);
    const minimum = hasTouch ? 44 : 36;
    const minimumTargets = [
      page.getByRole("button", { name: "Attach", exact: true }),
      page.getByRole("button", { name: "Speak your message", exact: true }),
      page.getByTestId("composer-options"),
    ] as const;
    for (const control of minimumTargets) {
      await expectPressableTarget(control, minimum);
      if (!hasTouch) await expect(control).toHaveCSS("cursor", "pointer");
    }
    const [attach, microphone, options] = minimumTargets;
    await attach.click();
    await expect(
      page.getByRole("dialog", { name: "Attach a file" }),
    ).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(attach).toBeFocused();

    await page
      .getByLabel("Upload files", { exact: true })
      .first()
      .setInputFiles({
        name: "delivery-note.txt",
        mimeType: "text/plain",
        buffer: Buffer.from("Check the delivery window"),
      });
    // The visual filename is a pointer-transparent overlay over the original chip.
    const file = page
      .locator("[data-device-attachment]")
      .getByText("delivery-note.txt", { exact: true });
    await expect(
      page.getByTitle("delivery-note.txt", { exact: true }),
    ).toBeVisible();
    if (!hasTouch) await expect(file).toHaveCSS("cursor", "text");
    await expectOwnHitArea(file);
    await file.click();
    await expect(field).not.toBeFocused();
    const remove = page.getByRole("button", {
      name: "Remove delivery-note.txt",
    });
    await expectPressableTarget(remove, minimum);
    await remove.click();
    await expect(remove).toHaveCount(0);

    await options.click();
    await expect(page.getByRole("radio", { name: /^Quick/ })).toBeChecked();
    await page.keyboard.press("Escape");
    await expect(options).toBeFocused();
    await microphone.click();
    await expect(page.locator("body")).toHaveAttribute(
      "data-dictation",
      "started",
    );
    await page
      .getByRole("button", { name: "Stop voice input", exact: true })
      .click();
    await field.fill("Check the delivery window.");
    const send = page.getByRole("button", { name: "Send", exact: true });
    await expectPressableTarget(send, minimum);
    if (!hasTouch) {
      const point = await footerGap(field);
      expect(
        await page.evaluate(
          ({ x, y }) =>
            getComputedStyle(document.elementFromPoint(x, y)!).cursor,
          point,
        ),
      ).toBe("text");
    }
    await send.click();
    await expect(
      page
        .getByTestId("main-message-list")
        .getByText("Check the delivery window.", { exact: true })
        .first(),
    ).toBeVisible();
  },
);

test(
  "a quote and its clear button keep their own behavior",
  { tag: tags },
  async ({ page }) => {
    const field = await fieldOn(page, chatPath);
    await expect(
      page
        .getByTestId("latest-reply-actions")
        .getByRole("button", { name: "Copy", exact: true }),
    ).toBeVisible();
    const selectedText = "The delivery is due on Tuesday morning.";
    await page.getByText(selectedText, { exact: true }).evaluate((element) => {
      const selected = window.getSelection()!;
      const range = document.createRange();
      range.selectNodeContents(element);
      selected.removeAllRanges();
      selected.addRange(range);
      const { x, y, width, height } = range.getBoundingClientRect();
      element.dispatchEvent(
        new MouseEvent("mouseup", {
          bubbles: true,
          clientX: x + width / 2,
          clientY: y + height / 2,
        }),
      );
    });
    await page.getByRole("button", { name: "Add to conversation" }).click();
    const quote = page.getByTestId("conversation-quote-attachment");
    await quote.getByText("1 selected text fragment").click();
    await expect(field).not.toBeFocused();
    await quote
      .getByRole("button", { name: /clear selected references/i })
      .click();
    await expect(quote).toHaveCount(0);
  },
);

test(
  "a synth conversation shares the field focus behavior",
  { tag: tags },
  async ({ page, hasTouch }) => {
    const synth = agent();
    await setupAgents(page, {
      instance: synth,
      messages: [
        { type: "human", id: "question", content: "Check the delivery." },
      ],
    });
    await page.goto(chatPath);
    await expect(
      page
        .getByTestId("conversation-header")
        .getByText(synth.name, { exact: true }),
    ).toBeVisible();
    const field = page.getByRole("textbox", { name: "Message", exact: true });
    await expect(field).toBeEditable();
    const rect = (await field.boundingBox())!;
    await press(page, hasTouch, {
      x: rect.x + rect.width / 2,
      y: rect.y + rect.height + 14,
    });
    expect(
      await field.evaluate((element) => element === document.activeElement),
    ).toBe(true);
  },
);

test(
  "skip to the message box still focuses the editor",
  { tag: tags },
  async ({ page }) => {
    const field = await fieldOn(page, chatPath);
    const skip = page.getByRole("link", {
      name: "Skip to the message box",
      exact: true,
    });
    await skip.press("Enter");
    await expect(field).toBeFocused();
  },
);

test.describe("before the composer scripts load", () => {
  test.use({ javaScriptEnabled: false });
  test(
    "the area below the first row focuses the native textarea",
    { tag: tags },
    async ({ page, hasTouch }) => {
      await page.goto(newChatPath);
      const field = page.getByRole("textbox", { name: "Message", exact: true });
      const box = (await field.boundingBox())!;
      await expect(
        page.getByRole("button", { name: "Send", exact: true }),
      ).toBeDisabled();
      await press(page, hasTouch, {
        x: box.x + box.width / 2,
        y: box.y + box.height + 14,
      });
      expect(
        await field.evaluate((element) => element === document.activeElement),
      ).toBe(true);
      await page.keyboard.type("Draft during startup");
      await expect(field).toHaveValue("Draft during startup");
    },
  );
});

import { expect, test, type Page } from "@playwright/test";

import { setupAgents } from "../e2e-real-backend/utils/compose-agents";

import {
  handleRunStream,
  mockLangGraphAPI,
  MOCK_THREAD_ID,
} from "./utils/mock-api";

const thinking = {
  id: "planning-model",
  name: "planning-model",
  model: "planning-model",
  display_name: "Planning model",
  supports_thinking: true,
  supports_reasoning_effort: true,
};
const oneWay = {
  id: "example-model",
  name: "example-model",
  model: "example-model",
  display_name: "Example model",
  supports_thinking: false,
};
type Mode = "flash" | "pro" | "ultra" | "thinking";

/** Settings as a browser that chose before holds them. */
async function seed(page: Page, mode: Mode, effort?: string) {
  await page.addInitScript(
    (context) => {
      if (!localStorage.getItem("deerflow.local-settings"))
        localStorage.setItem(
          "deerflow.local-settings",
          JSON.stringify({ context }),
        );
    },
    { mode, reasoning_effort: effort },
  );
}

const button = (page: Page) => page.getByTestId("composer-options");
const field = (page: Page) => page.getByRole("textbox").first();

const WORDS = {
  "en-US": { ultra: "Thorough", thinking: "Reasoning", attach: "Attach" },
  "zh-CN": { ultra: "深入", thinking: "思考", attach: "附件" },
};

async function wordIsSeen(page: Page, word: string) {
  const seen = button(page).getByText(word, { exact: true });
  await expect(seen).toBeVisible();
  // Text set to no size counts as visible: ask for its room too.
  const size = await seen.boundingBox();
  expect(size!.width).toBeGreaterThan(10);
  expect(size!.height).toBeGreaterThan(10);
}

async function stored(page: Page) {
  return page.evaluate(() => {
    const { context } = JSON.parse(
      localStorage.getItem("deerflow.local-settings") ?? "{}",
    ) as { context?: Record<string, unknown> };
    return [context?.mode, context?.reasoning_effort];
  });
}

async function sent(page: Page) {
  let context: Record<string, unknown> | undefined;
  await page.route("**/runs/stream", (route) => {
    context = (
      route.request().postDataJSON() as { context: Record<string, unknown> }
    ).context;
    return handleRunStream(route);
  });
  await field(page).fill("Count the shelves.");
  await field(page).press("Enter");
  await expect.poll(() => context).toBeDefined();
  return [
    context!.mode,
    context!.thinking_enabled,
    context!.is_plan_mode,
    context!.subagent_enabled,
    context!.reasoning_effort,
  ];
}

const FLAGS = {
  flash: ["flash", false, false, false, "minimal"],
  pro: ["pro", true, false, false, "medium"],
  ultra: ["ultra", true, true, true, "high"],
} as const;

// The three answers are addressed by their place, which no wording changes.
for (const [place, mode] of (["flash", "pro", "ultra"] as const).entries()) {
  test(`choosing answer ${place + 1} stores and sends ${mode}`, async ({
    page,
  }) => {
    mockLangGraphAPI(page, { models: [thinking] });
    await page.goto("/workspace/chats/new");
    await button(page).click();
    const answer = page.getByRole("dialog").getByRole("radio").nth(place);
    // Choose another one first, so choosing the usual one changes something.
    await page
      .getByRole("dialog")
      .getByRole("radio")
      .nth((place + 1) % 3)
      .check();
    await answer.check();
    await page.keyboard.press("Escape");
    expect(await stored(page)).toEqual([mode, FLAGS[mode][4]]);
    expect(await sent(page)).toEqual(FLAGS[mode]);
  });

  test(`${mode} chosen earlier is still chosen`, async ({ page }) => {
    await seed(page, mode, FLAGS[mode][4]);
    mockLangGraphAPI(page, { models: [thinking] });
    await page.goto("/workspace/chats/new");
    await button(page).click();
    await expect(
      page.getByRole("dialog").getByRole("radio").nth(place),
    ).toBeChecked();
    await page.keyboard.press("Escape");
    expect(await stored(page)).toEqual([mode, FLAGS[mode][4]]);
    expect(await sent(page)).toEqual(FLAGS[mode]);
  });
}

const boxes = {
  "a new chat": async (page: Page, model: typeof oneWay) => {
    mockLangGraphAPI(page, { models: [model] });
    await page.goto("/workspace/chats/new");
  },
  "a conversation": async (page: Page, model: typeof oneWay) => {
    mockLangGraphAPI(page, {
      models: [model],
      threads: [
        {
          thread_id: MOCK_THREAD_ID,
          title: "Shelves",
          messages: [{ type: "human", id: "start", content: "Count them." }],
        },
      ],
    });
    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  },
  "a conversation with a synth": async (page: Page, model: typeof oneWay) => {
    await setupAgents(page);
    await page.route("**/api/models", (route) =>
      route.fulfill({
        json: { models: [model], token_usage: { enabled: false } },
      }),
    );
    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  },
  "a custom agent": async (page: Page, model: typeof oneWay) => {
    mockLangGraphAPI(page, {
      models: [model],
      agents: [{ name: "stock-clerk" }],
    });
    await page.goto("/workspace/agents/stock-clerk/chats/new");
  },
};

for (const [box, open] of Object.entries(boxes)) {
  for (const [model, mode, word] of [
    [thinking, "pro", ""],
    [thinking, "flash", "Quick"],
    [thinking, "ultra", "Thorough"],
    [oneWay, "pro", ""],
  ] as const) {
    test(`${box}: ${model.name} with ${mode} shows ${word || "the icon alone"}`, async ({
      page,
    }) => {
      await seed(page, mode);
      await open(page, model);
      await expect(button(page)).toHaveAccessibleName(
        model === oneWay
          ? "Options for this message"
          : `Options for this message. Thinking: ${word || "Normal"}`,
      );
      await expect(button(page)).toHaveText(word);
      await expect(button(page).locator("svg")).toHaveCount(word ? 2 : 1);
      const size = await button(page).boundingBox();
      expect(size!.width).toBeGreaterThanOrEqual(44);
      expect(size!.height).toBeGreaterThanOrEqual(44);
    });
  }
}

const words = {
  "en-US": {
    name: "Options for this message. Thinking: Normal",
    chosen: "Options for this message. Thinking: Thorough",
    hint: "Options for this message",
    group: "How long it thinks",
    normal: "Normal",
    help: "Thinks the task through before it answers.",
    close: "Close",
    old: /\bCareful\b/i,
  },
  "zh-CN": {
    name: "此消息的选项。思考时间：标准",
    chosen: "此消息的选项。思考时间：深入",
    hint: "此消息的选项",
    group: "思考多久",
    normal: "标准",
    help: "想清楚再回答。",
    close: "关闭",
    old: /仔细/,
  },
};

for (const [locale, text] of Object.entries(words)) {
  test(
    `${locale}: the button is named, hinted and focused again after choosing`,
    { tag: "@workspace-smoke" },
    async ({ page, context, baseURL }) => {
      await context.addCookies([
        { name: "locale", value: locale, url: baseURL! },
      ]);
      mockLangGraphAPI(page, { models: [thinking] });
      await page.goto("/workspace/chats/new");
      await expect(button(page)).toHaveAccessibleName(text.name);
      await expect(page.locator("body")).not.toContainText(text.old);
      const hint = page.getByRole("tooltip", { name: text.hint, exact: true });

      await button(page).hover();
      await expect(hint).toHaveText(text.hint);
      await page.mouse.move(0, 0);
      await page.keyboard.press("Escape");
      await expect(hint).toHaveCount(0);

      // By keyboard: come to it, open, choose, leave.
      await field(page).focus();
      for (let presses = 0; presses < 8; presses++) {
        await page.keyboard.press("Tab");
        if (
          await button(page).evaluate((own) => own === document.activeElement)
        )
          break;
      }
      await expect(button(page)).toBeFocused();
      await expect(hint).toHaveText(text.hint);
      await page.keyboard.press("Enter");
      const dialog = page.getByRole("dialog", { name: text.hint });
      await expect(
        dialog.getByRole("group", { name: text.group }),
      ).toBeVisible();
      await expect(
        dialog.getByRole("radio", { name: `${text.normal} ${text.help}` }),
      ).toBeChecked();
      await expect(dialog).not.toContainText(text.old);
      // The window hides the rest from readers, so ask the page: the hint has
      // finished leaving before the window closes.
      await expect(page.locator('[role="tooltip"]')).toHaveCount(0);
      // The first answer has the focus: two steps down is the third.
      await page.keyboard.press("ArrowDown");
      await page.keyboard.press("ArrowDown");
      await page.keyboard.press("Escape");
      await expect(dialog).toBeHidden();
      await expect(button(page)).toBeFocused();
      await expect(button(page)).toHaveAccessibleName(text.chosen);
      await expect(hint).toHaveText(text.hint);

      // By pointer: the focus comes back, and no hint is left standing.
      await page.keyboard.press("Escape");
      await button(page).click();
      await dialog.getByRole("radio").nth(0).click();
      await dialog.getByRole("button", { name: text.close }).click();
      await expect(dialog).toBeHidden();
      await expect(button(page)).toBeFocused();
      await page.mouse.move(0, 0);
      await expect(hint).toHaveCount(0);
    },
  );
}

for (const [width, scale] of [
  [320, 200],
  [360, 100],
  [768, 100],
  [1280, 100],
] as const) {
  for (const locale of ["en-US", "zh-CN"]) {
    for (const mode of ["ultra", "thinking"] as const) {
      test(
        `${width}px at ${scale}% in ${locale} with ${mode}: the bar covers nothing`,
        { tag: "@workspace-smoke" },
        async ({ page, context, baseURL }) => {
          await context.addCookies([
            { name: "locale", value: locale, url: baseURL! },
          ]);
          await page.setViewportSize({ width, height: 800 });
          await page.addInitScript(() => {
            Object.defineProperty(window, "SpeechRecognition", {
              configurable: true,
              value: class SpeechRecognition {},
            });
          });
          await seed(page, mode);
          mockLangGraphAPI(page, { models: [thinking] });
          await page.goto("/workspace/chats/new");
          if (scale !== 100)
            await page.addStyleTag({
              content: `html{font-size:${scale}%!important}`,
            });
          await expect(button(page)).toHaveText(
            mode === "ultra"
              ? locale === "en-US"
                ? "Thorough"
                : "深入"
              : locale === "en-US"
                ? "Reasoning"
                : "思考",
          );
          await field(page).fill("Count the shelves.");
          const faults = () =>
            page.evaluate(() => {
              const found: string[] = [];
              const text = document.querySelector("textarea")!;
              const textBox = text.getBoundingClientRect();
              const controls = [
                "add-attachments-button",
                "voice-input-button",
                "composer-options",
              ]
                .map(
                  (id) =>
                    document.querySelector<HTMLElement>(
                      `[data-testid="${id}"]`,
                    )!,
                )
                .concat(
                  text
                    .closest("form")!
                    .querySelector<HTMLElement>('[type="submit"]')!,
                );
              if (document.documentElement.scrollWidth > innerWidth)
                found.push("sideways scroll");
              for (const [i, control] of controls.entries()) {
                const box = control.getBoundingClientRect();
                if (box.width < 44 || box.height < 44) found.push(`small ${i}`);
                if (box.left < 0 || box.right > innerWidth)
                  found.push(`outside ${i}`);
                if (box.top < textBox.bottom - 1) found.push(`over text ${i}`);
                if (control.scrollWidth > control.clientWidth + 1)
                  found.push(`clipped ${i}`);
                const hit = document.elementFromPoint(
                  box.x + box.width / 2,
                  box.y + box.height / 2,
                );
                if (!control.contains(hit)) found.push(`covered ${i}`);
                for (const other of controls.slice(i + 1)) {
                  const b = other.getBoundingClientRect();
                  if (
                    box.left < b.right - 0.5 &&
                    b.left < box.right - 0.5 &&
                    box.top < b.bottom - 0.5 &&
                    b.top < box.bottom - 0.5
                  )
                    found.push(`overlap ${i}`);
                }
              }
              return found;
            });
          await expect.poll(faults).toEqual([]);
          await wordIsSeen(page, WORDS[locale as "en-US"][mode]);
        },
      );
    }
  }
}

const RUN = "00000000-0000-0000-0000-000000000091";

/** A conversation, with an answer running when `running` is set. */
async function conversation(page: Page, running: boolean) {
  mockLangGraphAPI(page, {
    models: [thinking],
    features: { runInputs: running },
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Shelves",
        messages: [{ type: "human", id: "start", content: "Count them." }],
      },
    ],
  });
  if (running) {
    await page.route(`**/api/threads/${MOCK_THREAD_ID}/inputs`, (route) =>
      route.fulfill({ json: { items: [], active_run_id: RUN } }),
    );
    await page.route(new RegExp(`/runs/${RUN}(?:\\?|$)`), (route) =>
      route.fulfill({
        json: {
          run_id: RUN,
          thread_id: MOCK_THREAD_ID,
          assistant_id: "lead_agent",
          status: "running",
          metadata: {},
          kwargs: {},
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        },
      }),
    );
    // The answer stays open for as long as the test looks.
    await page.route("**/runs/*/stream*", () => undefined);
  }
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
}

/** What is wrong with the bar, as a person would find it. */
async function barFaults(page: Page) {
  return page.evaluate(() => {
    const found: string[] = [];
    const send = [
      ...document.querySelectorAll<HTMLElement>('form [type="submit"]'),
    ].at(-1)!;
    const form = send.closest("form")!.getBoundingClientRect();
    const bar = send.closest('[data-align="block-end"]')!;
    const controls = [
      ...bar.querySelectorAll<HTMLElement>(
        'button, [data-testid="goal-length-counter"]',
      ),
    ].filter((control) => control.offsetWidth);
    const name = (control: HTMLElement) =>
      control.dataset.testid ??
      control.getAttribute("aria-label") ??
      control.innerText.trim();
    for (const [i, control] of controls.entries()) {
      const box = control.getBoundingClientRect();
      if (
        box.left < form.left - 0.5 ||
        box.right > form.right + 0.5 ||
        box.top < form.top - 0.5 ||
        box.bottom > form.bottom + 0.5
      )
        found.push(`outside the box: ${name(control)}`);
      if (box.width < 43.5 || box.height < 43.5)
        found.push(`small: ${name(control)}`);
      for (const other of controls.slice(i + 1)) {
        const b = other.getBoundingClientRect();
        if (
          box.left < b.right - 0.5 &&
          b.left < box.right - 0.5 &&
          box.top < b.bottom - 0.5 &&
          b.top < box.bottom - 0.5
        )
          found.push(`overlap: ${name(control)} and ${name(other)}`);
      }
    }
    // Send, point by point: whole, on the screen and under nothing.
    const box = send.getBoundingClientRect();
    let hidden = 0;
    for (let y = box.top + box.height / 6; y < box.bottom; y += box.height / 3)
      for (let x = box.left + box.width / 6; x < box.right; x += box.width / 3)
        if (!send.contains(document.elementFromPoint(x, y))) hidden++;
    // The corners of a round button are not the button.
    if (
      hidden > 4 ||
      !send.contains(
        document.elementFromPoint(box.left + box.width / 2, box.bottom - 2),
      )
    )
      found.push(`Send hidden at ${hidden} of 9 points`);
    return found;
  });
}

for (const [width, height] of [
  [320, 400],
  [320, 480],
  [320, 640],
  [390, 450],
] as const) {
  for (const locale of ["en-US", "zh-CN"]) {
    for (const [box, mode] of [
      ["new chat", "pro"],
      ["new chat", "ultra"],
      ["new chat with a file", "thinking"],
      ["conversation", "ultra"],
      ["running answer", "ultra"],
    ] as const) {
      test(`${width}x${height} at 200% in ${locale}, ${box}, ${mode}: Send stays in the box and in reach`, async ({
        page,
        context,
        baseURL,
      }) => {
        await context.addCookies([
          { name: "locale", value: locale, url: baseURL! },
        ]);
        await page.setViewportSize({ width, height });
        await page.addInitScript(() => {
          Object.defineProperty(window, "SpeechRecognition", {
            configurable: true,
            value: class SpeechRecognition {},
          });
        });
        await seed(page, mode);
        if (box === "conversation" || box === "running answer")
          await conversation(page, box === "running answer");
        else {
          mockLangGraphAPI(page, { models: [thinking] });
          await page.goto("/workspace/chats/new");
        }
        await page.addStyleTag({ content: "html{font-size:200%!important}" });
        await expect(page.getByTestId("add-attachments-button")).toBeVisible();
        if (box === "new chat with a file")
          await page
            .locator('input[type="file"]')
            .first()
            .setInputFiles({
              name: "notes.txt",
              mimeType: "text/plain",
              buffer: Buffer.from("Example notes"),
            });
        await field(page).fill("Count the shelves.");
        if (box === "running answer")
          await expect(
            page.locator("form").getByRole("button", {
              name: locale === "en-US" ? "Stop current work" : "停止当前工作",
              exact: true,
            }),
          ).toBeVisible();
        if (box === "running answer") {
          // The choices above the box push it below a short screen: scroll, as
          // a person would.
          // Scroll what a finger can: the page, and no box that only clips.
          await page.evaluate(() => {
            const whole = document.scrollingElement!;
            if (getComputedStyle(document.body).overflowY !== "hidden")
              whole.scrollTop = whole.scrollHeight;
            for (
              let at = document.querySelector("form")?.parentElement;
              at;
              at = at.parentElement
            )
              if (/auto|scroll/.test(getComputedStyle(at).overflowY))
                at.scrollTop = at.scrollHeight;
          });
        }
        await expect.poll(() => barFaults(page)).toEqual([]);
        if (mode !== "pro" && box !== "running answer")
          await wordIsSeen(page, WORDS[locale as "en-US"][mode]);
      });
    }
  }
}

test("the hint is for the eye, and wraps on a narrow screen", async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 640 });
  mockLangGraphAPI(page, { models: [thinking] });
  await page.goto("/workspace/chats/new");
  await page.addStyleTag({ content: "html{font-size:200%!important}" });
  await field(page).focus();
  for (let presses = 0; presses < 8; presses++) {
    await page.keyboard.press("Tab");
    if (await button(page).evaluate((own) => own === document.activeElement))
      break;
  }
  const hint = page.locator('[data-slot="tooltip-content"]', {
    hasText: "Options for this message",
  });
  await expect(hint).toBeVisible();
  // The name already says it: heard once.
  await expect(button(page)).not.toHaveAttribute("aria-describedby");
  await expect
    .poll(async () => {
      const box = (await hint.boundingBox())!;
      return box.x >= 0 && box.x + box.width <= 320;
    })
    .toBe(true);
});

for (const [width, scale] of [
  [320, 100],
  [340, 100],
  [360, 100],
  [390, 200],
] as const) {
  for (const locale of ["en-US", "zh-CN"] as const) {
    for (const mode of ["ultra", "thinking"] as const) {
      test(`${width}px at ${scale}% in ${locale} with ${mode}: the word stays, and Attach keeps its name`, async ({
        page,
        context,
        baseURL,
      }) => {
        await context.addCookies([
          { name: "locale", value: locale, url: baseURL! },
        ]);
        await page.setViewportSize({ width, height: 700 });
        await page.addInitScript(() => {
          Object.defineProperty(window, "SpeechRecognition", {
            configurable: true,
            value: class SpeechRecognition {},
          });
        });
        await seed(page, mode);
        mockLangGraphAPI(page, { models: [thinking] });
        await page.goto("/workspace/chats/new");
        if (scale !== 100)
          await page.addStyleTag({
            content: `html{font-size:${scale}%!important}`,
          });
        // With words to send, so Send is a button a pointer can hit.
        await field(page).fill("Count the shelves.");
        await wordIsSeen(page, WORDS[locale][mode]);
        await expect(
          page.locator("form").getByRole("button", {
            name: WORDS[locale].attach,
            exact: true,
          }),
        ).toBeVisible();
        await expect.poll(() => barFaults(page)).toEqual([]);
        // "Attach" gives up its word before the bar takes a second line.
        if (width === 360) {
          const tops = await page
            .locator('form [data-align="block-end"] button')
            .evaluateAll((all) =>
              all.map((one) => Math.round(one.getBoundingClientRect().top)),
            );
          expect(new Set(tops).size).toBe(1);
        }
        // Where the line holds both words, "Attach" keeps its own.
        if (width === 360 && mode === "ultra")
          await expect.poll(() => attachWidth(page)).toBeGreaterThan(60);
      });
    }
  }
}

function attachWidth(page: Page) {
  return page
    .getByTestId("add-attachments-button")
    .evaluate((button) => button.getBoundingClientRect().width);
}

for (const width of [320, 360] as const)
  test(`${width}px with the usual setting: "Attach" keeps its word`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 700 });
    await seed(page, "pro");
    mockLangGraphAPI(page, { models: [thinking] });
    await page.goto("/workspace/chats/new");
    await expect(button(page)).toBeVisible();
    await expect.poll(() => attachWidth(page)).toBeGreaterThan(60);
  });

import { expect, test, type Page } from "@playwright/test";

import { textOfMessage } from "@/core/threads/utils";

import { SYNTH_ID, synthDetail } from "../fixtures/synth";

import { MOCK_THREAD_ID, mockLangGraphAPI } from "./utils/mock-api";
import { expectPressableTarget } from "./utils/pressable-target";
import { expectSkillListBelowHeader } from "./utils/skill-list";

const route = `/workspace/chats/${MOCK_THREAD_ID}`;
const composer = (page: Page) =>
  page.getByRole("textbox", { name: "Message", exact: true });
const pressSend = (page: Page) =>
  page.getByRole("button", { name: "Send", exact: true });
const status = (page: Page) => page.getByTestId("composer-status");
/** Until then a chat takes no text, or a new one only keeps it for later. */
const ready = (page: Page) =>
  expect(
    page.getByRole("button", { name: "Attach", exact: true }),
  ).toBeEnabled();

function gate() {
  let open!: () => void;
  const passed = new Promise<void>((done) => {
    open = done;
  });
  return { open, passed };
}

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

/** A reply is being written, and stays unfinished. */
async function keepReplying(page: Page) {
  const run = "00000000-0000-0000-0000-000000000091";
  const thread = `/api/langgraph/threads/${MOCK_THREAD_ID}`;
  await page.route(`**/api/threads/${MOCK_THREAD_ID}/inputs`, (call) =>
    call.fulfill({ json: { items: [], active_run_id: run } }),
  );
  await page.route(new RegExp(`${thread}/runs/${run}(?:\\?|$)`), (call) =>
    call.fulfill({
      json: {
        run_id: run,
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
  await page.route(`**${thread}/runs/*/stream*`, () => undefined);
}

/** What holds the message box and has to be scrolled, or shows a bar for it. */
const scrolledAround = (page: Page) =>
  composer(page).evaluate((box) => {
    const found: string[] = [];
    let part = box.closest("form")!.parentElement;
    for (; part; part = part.parentElement)
      if (
        /auto|scroll/.test(getComputedStyle(part).overflowY) &&
        (part.scrollHeight > part.clientHeight ||
          part.offsetWidth - part.clientWidth > 2)
      )
        found.push(`${part.className} ${part.scrollHeight}`);
    return found;
  });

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
    await ready(page);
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
      await ready(page);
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

test("@phone a long draft leaves the conversation in view and Send within reach", async ({
  page,
}) => {
  test.setTimeout(60_000);
  seed(page);
  await page.goto(route);
  await ready(page);
  await composer(page).fill("Look at the shelves once more. ".repeat(20));
  const messages = page.getByRole("log");
  for (const [width, height] of [
    [320, 568],
    [360, 640],
    // The keyboard of a phone can take this much of its window.
    [390, 400],
    [640, 360],
  ] as const) {
    await page.setViewportSize({ width, height });
    for (const text of ["", "200%"]) {
      const at = `${width} by ${height}, ${text || "100%"}`;
      await page.evaluate(
        (size) =>
          document.documentElement.style.setProperty(
            "font-size",
            size,
            "important",
          ),
        text,
      );
      // What has the focus is in view, in the conversation as well.
      // The page may still be going into its new layout, so each is focused anew.
      const copy = messages.getByRole("button", { name: /^Copy/ }).last();
      // With large text in a low window the way to the newest message takes the
      // room of the list once somebody scrolls up in it.
      const roomy = !text || height > 500;
      // A line of an answer and a control below it have room in it.
      if (roomy)
        await expect
          .poll(async () => (await messages.boundingBox())!.height, at)
          .toBeGreaterThan(70);
      for (const [control, size] of [
        ...(roomy ? ([[copy, 24]] as const) : []),
        [pressSend(page), 44],
      ] as const) {
        await expect(async () => {
          await composer(page).focus();
          await control.focus();
          await expect(control, at).toBeInViewport({ timeout: 500 });
          // WebKit goes no further for what is in view in part.
          await control.evaluate((element) =>
            element.scrollIntoView({ block: "nearest" }),
          );
          await expect(control, at).toBeInViewport({ ratio: 1, timeout: 500 });
        }).toPass({ timeout: 10_000 });
        await expectPressableTarget(control, size);
      }
      expect(
        await page.evaluate(() => document.scrollingElement!.scrollTop),
        at,
      ).toBe(0);
    }
  }
});

test("@phone where there is room, the message box grows as far as it did", async ({
  page,
}) => {
  seed(page);
  await page.goto(route);
  await ready(page);
  const height = () =>
    composer(page).evaluate((box) => box.getBoundingClientRect().height);
  for (const [width, screen] of [
    [390, 844],
    [1280, 720],
    [1280, 800],
  ] as const) {
    await page.setViewportSize({ width, height: screen });
    await composer(page).fill("One line.");
    await expect.poll(height).toBe(24);
    await composer(page).fill("Look at the shelves once more. ".repeat(40));
    await expect.poll(height).toBe(192);
  }
});

test("@phone in a low window the line being typed stays in view, also with files above it", async ({
  page,
}) => {
  seed(page);
  for (const path of [route, "/workspace/chats/new"]) {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(path);
    await ready(page);
    await page
      .locator("input[type=file]")
      .first()
      .setInputFiles(
        ["shelf-one.txt", "shelf-two.txt", "shelf-three.txt"].map((name) => ({
          name,
          mimeType: "text/plain",
          buffer: Buffer.from("1"),
        })),
      );
    await expect(page.getByText("shelf-three.txt").first()).toBeVisible();
    await page.setViewportSize({ width: 390, height: 400 });
    await composer(page).fill("Look at the shelves once more. ".repeat(20));
    await composer(page).press("End");
    await composer(page).pressSequentially(" And the last one");
    const line = await composer(page).evaluate((box: HTMLTextAreaElement) => ({
      end: box.scrollTop + box.clientHeight >= box.scrollHeight - 4,
      bottom: box.getBoundingClientRect().bottom,
      covered: !box.contains(
        document.elementFromPoint(
          box.getBoundingClientRect().left + 5,
          box.getBoundingClientRect().bottom - 5,
        ),
      ),
    }));
    expect(line).toMatchObject({ end: true, covered: false });
    expect(line.bottom).toBeLessThanOrEqual(400);
    await expect(pressSend(page)).toBeInViewport({ ratio: 1 });
    await expectPressableTarget(pressSend(page), 44);
  }
});

for (const [chat, path] of [
  ["an open chat", route],
  ["a new chat", "/workspace/chats/new"],
] as const)
  test(`@phone the skills to choose from stand above the message box in ${chat}`, async ({
    page,
  }) => {
    seed(page);
    // The "/" of the size before would come back as a draft beside the new one.
    await page.addInitScript(() => sessionStorage.clear());
    const skills = page.getByRole("listbox", { name: "Skill suggestions" });
    const form = page.locator("form").filter({ has: composer(page) });
    for (const [width, height] of [
      [1280, 800],
      [768, 1024],
      [390, 844],
      [390, 400],
      [640, 360],
    ] as const) {
      await page.setViewportSize({ width, height });
      await page.goto(path);
      await ready(page);
      await composer(page).fill("/");
      // Once the skills are there, another entry is the first.
      await expect(skills).toContainText("/data-analysis");
      await expectPressableTarget(skills.getByRole("option").first(), 44);
      const [list, box] = await Promise.all([
        skills.boundingBox(),
        form.boundingBox(),
      ]);
      const gap = box!.y - list!.y - list!.height;
      expect(gap, `${width} by ${height}`).toBeGreaterThanOrEqual(0);
      expect(gap, `${width} by ${height}`).toBeLessThan(16);
    }
    await skills.getByRole("option", { name: /compact/ }).click();
    await expect(composer(page)).toHaveValue(/^\/compact/);
    await expect(composer(page)).toBeFocused();
  });

for (const [chat, path] of [
  ["an open chat", route],
  ["a new chat", "/workspace/chats/new"],
] as const)
  test(`@phone in a low window the header hides nothing of the skills in ${chat}`, async ({
    page,
  }) => {
    seed(page);
    await page.goto(path);
    await expectSkillListBelowHeader(page);
  });

/** Opens a new chat whose scripts and answers wait until they are let go. */
async function openHeld(page: Page) {
  const scripts = gate();
  const answers = gate();
  const running = gate();
  await page.route(/\/_next\/static\/.*\.js/, async (call) => {
    await scripts.passed;
    await call.continue();
  });
  await page.route("**/api/**", async (call) => {
    // The message box itself asks for the skills, so its scripts run by then.
    if (new URL(call.request().url()).pathname === "/api/skills")
      running.open();
    await answers.passed;
    await call.fallback();
  });
  await page.goto("/workspace/chats/new", { waitUntil: "commit" });
  await expect(page.getByText(/^Getting .+ ready/)).toBeVisible();
  return {
    type: async () => {
      await composer(page).focus();
      await page.keyboard.type("/");
    },
    startScripts: async () => {
      scripts.open();
      await running.passed;
    },
    answer: () => answers.open(),
  };
}

/** The drafts the page has saved. */
const saved = (page: Page) =>
  page.evaluate(() => Object.values(sessionStorage).join("\n"));

for (const typed of ["before", "after"] as const)
  test(`@phone a command chosen while a new chat gets ready stays, "/" typed ${typed} the page's scripts ran`, async ({
    page,
  }) => {
    seed(page);
    const chat = await openHeld(page);
    if (typed === "before") await chat.type();
    await chat.startScripts();
    if (typed === "after") await chat.type();
    await expect(
      page
        .getByRole("listbox", { name: "Skill suggestions" })
        .getByRole("option", { name: /compact/ }),
    ).toBeVisible();
    await expect(composer(page)).toHaveValue("/");
    // Enter takes the first command of the list, and sends nothing.
    await page.keyboard.press("Enter");
    await expect(composer(page)).toHaveValue(/^\/[a-z]+ $/);
    const chosen = await composer(page).inputValue();
    chat.answer();
    await ready(page);
    await expect.poll(() => saved(page)).toContain(`"text":"${chosen}"`);
    await expect(composer(page)).toHaveValue(chosen);
    await expect(composer(page)).toBeFocused();
  });

for (const [chat, path] of [
  ["an open chat", route],
  ["a new chat", "/workspace/chats/new"],
] as const)
  for (const [many, count] of [
    ["two skills", 2],
    ["more skills than the list can show", 9],
  ] as const)
    test(`@phone ${many} that arrive late in ${chat} leave the highlighted command in its place`, async ({
      page,
    }) => {
      seed(page);
      const arrival = gate();
      await page.route("**/api/skills", async (call) => {
        await arrival.passed;
        await call.fulfill({
          json: {
            skills: Array.from({ length: count }, (_, i) => ({
              name: `counting-${i + 1}`,
              description: "Counts what is on a shelf.",
              category: "public",
              enabled: true,
            })),
          },
        });
      });
      await page.goto(path);
      await ready(page);
      await composer(page).focus();
      await page.keyboard.type("/");
      const options = page
        .getByRole("listbox", { name: "Skill suggestions" })
        .getByRole("option");
      const compact = options.filter({ hasText: "/compact" });
      await expect(options).toHaveCount(2);
      await page.keyboard.press("ArrowDown");
      await expect(compact).toHaveAttribute("aria-selected", "true");
      const before = (await compact.boundingBox())!.y;
      arrival.open();
      const first = options.first();
      await expect(first).toContainText("/counting-1");
      await expect(compact).toHaveAttribute("aria-selected", "true");
      const after = (await compact.boundingBox())!.y;
      expect(Math.abs(after - before)).toBeLessThan(1);
      await expect(compact).toBeInViewport({ ratio: 1 });
      if (count > 2) await first.scrollIntoViewIfNeeded();
      await expect(first).toBeInViewport({ ratio: 0.99 });
      await page.keyboard.press("Enter");
      await expect(composer(page)).toHaveValue("/compact ");
      // Opened anew, it begins at the top.
      await composer(page).fill("/");
      await expect(first).toHaveAttribute("aria-selected", "true");
      await expect(first).toBeInViewport({ ratio: 0.99 });
    });

for (const [chat, path] of [
  ["an open chat", route],
  ["a new chat", "/workspace/chats/new"],
] as const)
  for (const [what, keys, text] of [
    ["words", "Look again.", "Look again."],
    ["a chosen command", "/", "/goal "],
  ] as const)
    test(`@phone ${what} from before the skills arrive in ${chat} win over an older draft`, async ({
      page,
    }) => {
      seed(page);
      await page.goto(path);
      await ready(page);
      await composer(page).fill("Count the lower shelf.");
      await expect.poll(() => saved(page)).toContain("Count the lower shelf.");
      const skills = gate();
      await page.route("**/api/skills", async (call) => {
        await skills.passed;
        await call.fallback();
      });
      await page.reload();
      await ready(page);
      await composer(page).focus();
      await page.keyboard.type(keys);
      if (keys === "/") await page.keyboard.press("Enter");
      await expect(composer(page)).toHaveValue(text);
      skills.open();
      await expect.poll(() => saved(page)).toContain(`"text":"${text}"`);
      await expect(composer(page)).toHaveValue(text);
      await expect(composer(page)).toBeFocused();
    });

test("@phone while a reply is written, Stop and Send are in view in a low window", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    features: { runInputs: true },
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Inventory",
        messages: [{ id: "q", type: "human", content: "Check the shelves." }],
      },
    ],
  });
  await keepReplying(page);
  await page.goto(route);
  await ready(page);
  const stop = page.getByRole("button", {
    name: "Stop current work",
    exact: true,
  });
  await expect(stop).toBeVisible();
  for (const [width, height] of [
    [640, 360],
    [844, 390],
  ] as const) {
    await page.setViewportSize({ width, height });
    for (const lines of [1, 40]) {
      await composer(page).fill("Look at the next one. ".repeat(lines));
      await expect(
        page.getByRole("radio", { name: /^Send after this reply/ }),
      ).toBeVisible();
      // Typing would scroll them into view, and the choice out of it.
      await expect.poll(() => scrolledAround(page)).toEqual([]);
      for (const control of [stop, pressSend(page)])
        await expect
          .poll(async () => {
            const box = (await control.boundingBox())!;
            return box.y + box.height;
          }, `${width} by ${height}, ${lines}`)
          .toBeLessThanOrEqual(height);
    }
  }
});

test("a chat has no second scrollbar where scrollbars take room", async ({
  playwright,
  browserName,
  baseURL,
}) => {
  test.skip(browserName !== "chromium", "Only Chromium can show them here.");
  test.setTimeout(90_000);
  const browser = await playwright.chromium.launch({
    ignoreDefaultArgs: ["--hide-scrollbars"],
  });
  const turns = (count: number) =>
    Array.from({ length: count }, (_, turn) => [
      { id: `q${turn}`, type: "human", content: `Check shelf ${turn}.` },
      { id: `a${turn}`, type: "ai", content: "That shelf is empty." },
    ]).flat();
  try {
    for (const [chat, messages, running] of [
      ["empty", [], false],
      ["short", turns(1), false],
      ["long", turns(30), false],
      ["with a reply being written", turns(1), true],
    ] as const) {
      const page = await browser.newPage({ baseURL, locale: "en-US" });
      mockLangGraphAPI(page, {
        features: { runInputs: true },
        threads: [
          {
            thread_id: MOCK_THREAD_ID,
            title: "Inventory",
            messages: [...messages],
          },
        ],
      });
      if (running) await keepReplying(page);
      await page.goto(route);
      await ready(page);
      if (messages.length)
        await expect(
          page.getByRole("log").getByText("That shelf is empty.").last(),
        ).toBeVisible();
      if (running) {
        await composer(page).fill("Look at the next one as well");
        await expect(
          page.getByRole("radio", { name: /^Send after this reply/ }),
        ).toBeVisible();
      }
      for (const files of [false, true]) {
        if (files && running) break;
        if (files) {
          await page
            .locator("input[type=file]")
            .first()
            .setInputFiles({
              name: "shelf-one.txt",
              mimeType: "text/plain",
              buffer: Buffer.from("1"),
            });
          await expect(page.getByText("shelf-one.txt").first()).toBeVisible();
        }
        for (const [width, height] of [
          [1280, 800],
          [768, 1024],
        ] as const) {
          await page.setViewportSize({ width, height });
          for (const forcedColors of ["none", "active"] as const) {
            await page.emulateMedia({ forcedColors });
            await page.evaluate(
              () => new Promise((done) => requestAnimationFrame(done)),
            );
            expect(
              await scrolledAround(page),
              `${chat}, files: ${files}, ${width} by ${height}, ${forcedColors}`,
            ).toEqual([]);
          }
        }
      }
      await page.close();
    }
  } finally {
    await browser.close();
  }
});

test("@phone file limits explain each rejected batch and keep attachments that fit", async ({
  page,
}) => {
  seed(page, { max_files: 2, max_file_size: 1024, max_total_size: 1536 });
  await page.goto(route);
  await ready(page);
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

import { expect, test, type Locator, type Page } from "@playwright/test";

import { features } from "../e2e-real-backend/utils/compose-agents";

import {
  handleRunStream,
  MOCK_RUN_ID,
  MOCK_THREAD_ID,
  mockLangGraphAPI,
  visibleRunInputMessages,
} from "./utils/mock-api";

const chat = `/workspace/chats/${MOCK_THREAD_ID}`;
const question = "Do you ask for this kind of thing often?";
const reply = "Stock available for the next delivery is listed here.";

type Outcome = "finished" | "stopped" | "interrupted" | "running";
type PreferenceWrite = {
  first_reply_completed?: boolean;
  first_synth_offer_answered?: boolean;
};

function answer(index: number, outcome?: Outcome, text = `Answer ${index}`) {
  const run = `00000000-0000-0000-0000-00000000010${index}`;
  return [
    {
      type: "human",
      id: `question-${index}`,
      run_id: run,
      content: `Question ${index}`,
    },
    {
      type: "ai",
      id: `answer-${index}`,
      run_id: run,
      content: text,
      additional_kwargs: outcome
        ? { turn_outcome: outcome, turn_duration: 3 }
        : {},
    },
  ];
}

function storedPreferences() {
  return {
    choice: null as boolean | null,
    writes: [] as PreferenceWrite[],
    reads: 0,
  };
}

async function setupOffer(
  page: Page,
  {
    messages = answer(1, "finished", reply),
    preferences = storedPreferences(),
    ownsSynth = false,
    owner = "default",
    agentInstance = null,
    agentName,
    readError,
    writeError = false,
  }: {
    messages?: object[];
    preferences?: ReturnType<typeof storedPreferences>;
    ownsSynth?: boolean;
    owner?: string | null;
    agentInstance?: { id: string; kind: "synth"; status: "active" } | null;
    agentName?: string;
    readError?: number;
    writeError?: boolean;
  } = {},
) {
  const available = features();
  available.agent_instances!.synths!.mine = ownsSynth ? 1 : 0;
  mockLangGraphAPI(page, {
    threads: [{ thread_id: MOCK_THREAD_ID, title: "Stock updates", messages }],
  });
  await page.addInitScript(() => {
    document.cookie = "csrf_token=test-csrf; path=/";
  });
  await page.route("**/api/features", (route) =>
    route.fulfill({ json: available }),
  );
  await page.route(/\/api\/langgraph\/threads\/[^/]+$/, (route) =>
    route.request().method() === "GET"
      ? route.fulfill({
          json: {
            thread_id: new URL(route.request().url()).pathname
              .split("/")
              .at(-1),
            title: "Stock updates",
            metadata: agentName ? { agent_name: agentName } : {},
            values: { title: "Stock updates" },
            status: "idle",
            owner_user_id: owner,
            agent_instance: agentInstance,
          },
        })
      : route.fallback(),
  );
  await page.route(/\/api\/threads\/[^/]+\/messages\/page/, (route) =>
    route.fulfill({
      json: {
        data: messages.map((content, index) => ({
          content,
          seq: index + 1,
          run_id: "run_id" in content ? content.run_id : MOCK_RUN_ID,
          metadata: { caller: "lead_agent" },
          created_at: "2026-11-01T00:00:00Z",
        })),
        has_more: false,
        next_before_seq: null,
      },
    }),
  );
  await page.route("**/api/v1/auth/preferences", async (route) => {
    expect(route.request().headers()["x-expected-user-id"]).toBe("default");
    if (route.request().method() === "GET") {
      preferences.reads += 1;
      return route.fulfill({
        status: readError ?? 200,
        json: { first_synth_offer_answered: preferences.choice },
      });
    }
    expect(route.request().headers()["x-csrf-token"]).toBe("test-csrf");
    const write = route.request().postDataJSON() as PreferenceWrite;
    preferences.writes.push(write);
    if (write.first_synth_offer_answered) {
      if (writeError) return route.fulfill({ status: 503, json: {} });
      preferences.choice = true;
    }
    return route.fulfill({ status: 204 });
  });
  return preferences;
}

const offer = (page: Page) => page.getByTestId("first-synth-offer");

async function press(page: Page, control: Locator, touch: boolean) {
  await expect(control).toBeInViewport();
  const at = await control.evaluate(async (element) => {
    let previous = "";
    let stable = 0;
    let x = 0;
    let y = 0;
    for (let frame = 0; frame < 90 && stable < 15; frame += 1) {
      await new Promise(requestAnimationFrame);
      const { left, top, width, height } = element.getBoundingClientRect();
      const next = [left, top, width, height].join(",");
      stable = next === previous ? stable + 1 : 0;
      previous = next;
      x = left + width / 2;
      y = top + height / 2;
    }
    return {
      x,
      y,
      hit: stable >= 15 && element.contains(document.elementFromPoint(x, y)),
    };
  });
  expect(at.hit).toBe(true);
  if (touch) await page.touchscreen.tap(at.x, at.y);
  else await page.mouse.click(at.x, at.y);
}

test("the offer appears only after the first reply finishes and returns on reopen @phone", async ({
  page,
  browser,
}) => {
  const messages: object[] = [];
  const preferences = await setupOffer(page, { messages });
  let finish!: () => void;
  const waiting = new Promise<void>((resolve) => {
    finish = resolve;
  });
  const final = {
    type: "ai",
    id: "finished-child",
    run_id: MOCK_RUN_ID,
    content: reply,
    additional_kwargs: { turn_outcome: "finished", turn_duration: 2 },
  };
  let stream: Promise<void> | undefined;
  await page.route(
    /\/api\/langgraph\/(?:threads\/[^/]+\/)?runs\/stream$/,
    (route) => {
      stream = (async () => {
        await waiting;
        const input = visibleRunInputMessages(route);
        const inputMessages = input.filter(
          (message): message is object =>
            message !== null && typeof message === "object",
        );
        messages.push(...inputMessages, final);
        await handleRunStream(route, {}, input, { responseMessage: final });
      })();
      return stream;
    },
  );
  try {
    await page.goto("/workspace/chats/new");
    const composer = page.getByRole("textbox", { name: "Message" });
    await composer.fill("Count the items for the next delivery.");
    await page.getByRole("button", { name: "Send", exact: true }).click();
    await expect(
      page.getByRole("button", { name: "Stop current work", exact: true }),
    ).toBeVisible();
    await expect(offer(page)).toHaveCount(0);
    finish();
    await expect(page.getByText(reply)).toBeVisible();
    await expect(offer(page)).toContainText(question);
    await expect(offer(page)).toContainText(
      "It remembers from one conversation to the next.",
    );
    await expect(
      offer(page).getByRole("button").allTextContents(),
    ).resolves.toEqual(["Create a synth", "Not now"]);
    await expect(page).toHaveURL(/\/workspace\/chats\/[^/]+$/);
    const conversationPath = new URL(page.url()).pathname;
    expect(conversationPath).not.toBe("/workspace/chats/new");
    await page.reload();
    await expect(offer(page)).toBeVisible();

    const other = await browser.newPage();
    try {
      await setupOffer(other, { messages, preferences });
      await other.goto(conversationPath);
      await expect(offer(other)).toBeVisible();
    } finally {
      await other.close();
    }
  } finally {
    finish();
    await stream;
  }
});

test("only the earliest finished answer carries an offer @phone", async ({
  page,
}) => {
  const earlier = [
    ...answer(1, "stopped"),
    ...answer(2, "interrupted"),
    ...answer(3),
  ];
  await setupOffer(page, { messages: earlier });
  await page.goto(chat);
  await expect(page.getByText("Answer 1", { exact: true })).toBeVisible();
  await expect(offer(page)).toHaveCount(0);
  await page.reload();
  await expect(page.getByText("Answer 3", { exact: true })).toBeVisible();
  await expect(offer(page)).toHaveCount(0);

  earlier.push(
    ...answer(4, "finished"),
    ...answer(5, "finished"),
    ...answer(6, "finished"),
  );
  await page.reload();
  await expect(offer(page)).toHaveCount(1);
  const first = page.getByText("Answer 4", { exact: true });
  const next = page.getByText("Question 5", { exact: true });
  await expect(first).toBeVisible();
  await expect(next).toBeVisible();
  expect(
    await offer(page).evaluate((element) => {
      const group = element.parentElement!;
      return (
        group.textContent?.includes("Answer 4") &&
        !group.textContent?.includes("Answer 3") &&
        !group.textContent?.includes("Answer 5")
      );
    }),
  ).toBe(true);
});

test("Not now keeps the answer for the person and focuses the message box @phone", async ({
  page,
  browser,
  hasTouch,
}) => {
  const preferences = await setupOffer(page);
  await page.goto(chat);
  await press(
    page,
    offer(page).getByRole("button", { name: "Not now" }),
    hasTouch,
  );
  await expect(offer(page)).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: "Message" })).toBeFocused();
  await expect.poll(() => preferences.choice).toBe(true);
  expect(
    preferences.writes.filter((write) => write.first_synth_offer_answered),
  ).toEqual([{ first_synth_offer_answered: true }]);
  await page.reload();
  await expect(page.getByText(reply)).toBeVisible();
  await expect(offer(page)).toHaveCount(0);
  const other = await browser.newPage();
  try {
    await setupOffer(other, { preferences });
    await other.goto(chat);
    await expect(other.getByText(reply)).toBeVisible();
    await expect(offer(other)).toHaveCount(0);
  } finally {
    await other.close();
  }
});

for (const create of [false, true]) {
  test(`a ${create ? "creation" : "dismissal"} works even if saving the answer fails @phone`, async ({
    page,
    hasTouch,
  }) => {
    const preferences = await setupOffer(page, { writeError: true });
    await page.goto(chat);
    await press(
      page,
      offer(page).getByRole("button", {
        name: create ? "Create a synth" : "Not now",
      }),
      hasTouch,
    );
    await expect(offer(page)).toHaveCount(0);
    await expect
      .poll(() =>
        preferences.writes.some((write) => write.first_synth_offer_answered),
      )
      .toBe(true);
    expect(preferences.choice).toBeNull();
    if (create) {
      await expect(page).toHaveURL(/\/workspace\/synths\/new$/);
      await expect(
        page.getByRole("heading", { name: "New synth" }),
      ).toBeVisible();
    } else {
      await expect(
        page.getByRole("textbox", { name: "Message" }),
      ).toBeFocused();
    }
  });
}

test("Create a synth saves the answer before any synth exists @phone", async ({
  page,
}) => {
  const preferences = await setupOffer(page);
  await page.goto(chat);
  const create = offer(page).getByRole("button", { name: "Create a synth" });
  const dismiss = offer(page).getByRole("button", { name: "Not now" });
  await expect(create).toBeVisible();
  await create.evaluate((element) => element.focus({ preventScroll: true }));
  await page.keyboard.press("Tab");
  await expect(dismiss).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(create).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/workspace\/synths\/new$/);
  await expect.poll(() => preferences.choice).toBe(true);
  await page.goBack();
  await expect(page).toHaveURL(chat);
  await expect(page.getByText(reply)).toBeVisible();
  await expect(offer(page)).toHaveCount(0);
});

for (const status of [403, 409, 503]) {
  test(`a ${status} preference read never displays the offer @phone`, async ({
    page,
  }) => {
    const preferences = await setupOffer(page, { readError: status });
    await page.goto(chat);
    await expect.poll(() => preferences.reads).toBe(1);
    await expect(page.getByText(reply)).toBeVisible();
    await expect(offer(page)).toHaveCount(0);
  });
}

test("a person who owns a synth keeps the ordinary preference traffic @phone", async ({
  page,
}) => {
  const preferences = await setupOffer(page, { ownsSynth: true });
  await page.goto(chat);
  await expect(page.getByText(reply)).toBeVisible();
  await expect
    .poll(() => preferences.writes)
    .toEqual([{ first_reply_completed: true }]);
  expect(preferences.reads).toBe(0);
  await expect(offer(page)).toHaveCount(0);
});

test("a long reply leaves both offer buttons reachable in both languages and themes @phone", async ({
  page,
}) => {
  await setupOffer(page, {
    messages: answer(
      1,
      "finished",
      "Please check this line. ".repeat(180).slice(0, 4000),
    ),
  });
  await page.goto(chat);
  for (const locale of ["en-US", "zh-CN"]) {
    await page
      .context()
      .addCookies([{ name: "locale", value: locale, url: page.url() }]);
    for (const theme of ["light", "dark"]) {
      await page.evaluate(
        (value) => localStorage.setItem("theme", value),
        theme,
      );
      await page.reload();
      await expect(offer(page)).toBeVisible();
      for (const [width, height] of [
        [320, 568],
        [360, 640],
        [375, 667],
        [640, 400],
        [768, 800],
        [1280, 800],
      ] as const) {
        await page.setViewportSize({ width, height });
        await expect
          .poll(async () =>
            offer(page).evaluate((element) => {
              const controls = [...element.querySelectorAll("button")];
              return {
                fits: element.scrollWidth <= element.clientWidth,
                sizes: controls.map((control) => {
                  const box = control.getBoundingClientRect();
                  return (
                    box.height >=
                      (matchMedia("(pointer: coarse)").matches ||
                      innerWidth < 768
                        ? 44
                        : 36) &&
                    box.left >= 0 &&
                    box.right <= innerWidth
                  );
                }),
              };
            }),
          )
          .toEqual({ fits: true, sizes: [true, true] });
        for (const button of await offer(page).getByRole("button").all()) {
          await button.evaluate((control) => {
            control.scrollIntoView({ block: "center" });
          });
          await expect
            .poll(() =>
              button.evaluate((control) => {
                const { left, top, width, height } =
                  control.getBoundingClientRect();
                return control.contains(
                  document.elementFromPoint(left + width / 2, top + height / 2),
                );
              }),
            )
            .toBe(true);
        }
      }
    }
  }
});

for (const action of ["Create a synth", "Not now"] as const) {
  for (const key of ["Enter", "Space"] as const) {
    test(`Tab reaches ${action} after the reply and ${key} activates it @phone`, async ({
      page,
    }) => {
      await setupOffer(page);
      await page.goto(chat);
      const conversation = page.getByRole("region", { name: "Conversation" });
      const more = conversation.getByRole("button", {
        name: "More",
        exact: true,
      });
      await expect(more).toBeVisible();
      await more.evaluate((element) => element.focus({ preventScroll: true }));
      await page.keyboard.press("Tab");
      const create = offer(page).getByRole("button", {
        name: "Create a synth",
      });
      const dismiss = offer(page).getByRole("button", { name: "Not now" });
      await expect(create).toBeFocused();
      await expect(create).toHaveCSS("outline-style", "solid");
      await page.keyboard.press("Tab");
      await expect(dismiss).toBeFocused();
      await expect(dismiss).toHaveCSS("outline-style", "solid");
      await page.keyboard.press("Tab");
      await expect(
        offer(page).getByRole("button", { name: action }),
      ).not.toBeFocused();
      await page.keyboard.press("Shift+Tab");
      if (action === "Create a synth") await page.keyboard.press("Shift+Tab");
      await expect(
        offer(page).getByRole("button", { name: action }),
      ).toBeFocused();
      await page.keyboard.press(key);
      await expect(offer(page)).toHaveCount(0);
      if (action === "Create a synth") {
        await expect(page).toHaveURL(/\/workspace\/synths\/new$/);
        const cancel = page.getByRole("button", { name: "Cancel" });
        await cancel.evaluate((element) =>
          element.focus({ preventScroll: true }),
        );
        await page.keyboard.press("Enter");
        await expect(page).toHaveURL("/workspace/synths");
      } else {
        await expect(
          page.getByRole("textbox", { name: "Message" }),
        ).toBeFocused();
      }
    });
  }
}

test("a slow preference read keeps the offer hidden when the person already answered @phone", async ({
  page,
}) => {
  await setupOffer(page);
  let release!: () => void;
  const wait = new Promise<void>((resolve) => {
    release = resolve;
  });
  let request: Promise<void> | undefined;
  await page.route("**/api/v1/auth/preferences", (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    request = (async () => {
      await wait;
      await route.fulfill({ json: { first_synth_offer_answered: true } });
    })();
    return request;
  });
  await page.addInitScript(() => {
    new MutationObserver(() => {
      if (document.querySelector('[data-testid="first-synth-offer"]'))
        document.documentElement.setAttribute("data-saw-offer", "true");
    }).observe(document, { childList: true, subtree: true });
  });
  try {
    await page.goto(chat);
    await expect(page.getByText(reply)).toBeVisible();
    await expect(offer(page)).toHaveCount(0);
    await expect.poll(() => !!request).toBe(true);
    release();
    await request;
    await expect(offer(page)).toHaveCount(0);
    await expect(page.locator("html")).not.toHaveAttribute(
      "data-saw-offer",
      "true",
    );
  } finally {
    release();
    await request;
  }
});

test("earlier history can supply the reply that owns the offer @phone", async ({
  page,
}) => {
  const latest = answer(
    2,
    "finished",
    "The warehouse count is complete. ".repeat(80),
  );
  const earlier = answer(1, "finished");
  await setupOffer(page, { messages: latest });
  let release!: () => void;
  const wait = new Promise<void>((resolve) => {
    release = resolve;
  });
  let request: Promise<void> | undefined;
  await page.route(/\/api\/threads\/[^/]+\/messages\/page/, (route) => {
    const before = new URL(route.request().url()).searchParams.has(
      "before_seq",
    );
    const rows = (before ? earlier : latest).map((content, index) => ({
      content,
      seq: (before ? 1 : 10) + index,
      run_id: content.run_id,
      metadata: { caller: "lead_agent" },
      created_at: "2026-11-01T00:00:00Z",
    }));
    if (before) {
      request = (async () => {
        await wait;
        await route.fulfill({
          json: { data: rows, has_more: false, next_before_seq: null },
        });
      })();
      return request;
    }
    return route.fulfill({
      json: { data: rows, has_more: true, next_before_seq: 10 },
    });
  });
  try {
    await page.goto(chat);
    await expect(page.getByText("Question 2", { exact: true })).toBeVisible();
    await expect(offer(page)).toHaveCount(0);
    const loadMore = page.getByRole("button", {
      name: "Load more",
      exact: true,
    });
    await expect
      .poll(async () => {
        if (request) return true;
        // Near the beginning the existing scroll loader can start first.
        const [button] = await loadMore.elementHandles();
        if (!button) return false;
        const focused = await button.evaluate((element) => {
          if (!(element instanceof HTMLElement)) return false;
          element.focus({ preventScroll: true });
          return document.activeElement === element;
        });
        if (focused && !request) await page.keyboard.press("Enter");
        return !!request;
      })
      .toBe(true);
    await expect(offer(page)).toHaveCount(0);
    release();
    await expect(offer(page)).toContainText(question);
    expect(
      await offer(page).evaluate((element) =>
        element.parentElement?.textContent?.includes("Answer 1"),
      ),
    ).toBe(true);
  } finally {
    release();
    await request;
  }
});

test("an ordinary thread without a known owner does not request the offer preference @phone", async ({
  page,
}) => {
  const preferences = await setupOffer(page, { owner: null });
  await page.goto(chat);
  await expect(page.getByText(reply)).toBeVisible();
  await expect
    .poll(() => preferences.writes)
    .toEqual([{ first_reply_completed: true }]);
  expect(preferences.reads).toBe(0);
  await expect(offer(page)).toHaveCount(0);
});

test("a fresh capacity read removes the offer and restores it after the last synth is gone @phone", async ({
  page,
}) => {
  await setupOffer(page);
  const available = features();
  available.agent_instances!.synths!.mine = 0;
  let reads = 0;
  await page.route("**/api/features", (route) => {
    reads += 1;
    return route.fulfill({ json: available });
  });
  await page.goto(chat);
  await expect(offer(page)).toBeVisible();
  const prompt = page.getByRole("textbox", { name: "Message" });
  await prompt.evaluate((element) => element.focus({ preventScroll: true }));
  const returnToWindow = () =>
    page.evaluate(() => {
      Object.defineProperty(document, "visibilityState", {
        configurable: true,
        value: "hidden",
      });
      window.dispatchEvent(new Event("visibilitychange"));
      Reflect.deleteProperty(document, "visibilityState");
      window.dispatchEvent(new Event("visibilitychange"));
    });
  let previousReads = reads;
  available.agent_instances!.synths!.mine = 1;
  await returnToWindow();
  await expect.poll(() => reads).toBeGreaterThan(previousReads);
  await expect(offer(page)).toHaveCount(0);

  previousReads = reads;
  available.agent_instances!.synths!.mine = 0;
  await returnToWindow();
  await expect.poll(() => reads).toBeGreaterThan(previousReads);
  await expect(offer(page)).toBeVisible();
  await expect(prompt).toBeFocused();
});

for (const scope of ["synth", "shared synth", "custom agent"] as const) {
  test(`an ordinary preference request is not started inside a ${scope} conversation @phone`, async ({
    page,
  }) => {
    const preferences = await setupOffer(page, {
      owner: scope === "shared synth" ? "colleague" : "default",
      agentInstance:
        scope === "custom agent"
          ? null
          : {
              id: "00000000-0000-0000-0000-000000000200",
              kind: "synth",
              status: "active",
            },
      agentName: scope === "custom agent" ? "delivery-helper" : undefined,
    });
    await page.goto(chat);
    await expect(page.getByText(reply)).toBeVisible();
    expect(preferences.reads).toBe(0);
    await expect(offer(page)).toHaveCount(0);
  });
}

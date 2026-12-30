import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

const words = (en: string) => ({ en, zh: `${en}中` });
const ROWS = [
  {
    key: "pack:work",
    id: "work",
    does: "ask",
    title: words("Describe your week"),
    text: words("A few sentences are enough"),
    question: words("What fills your week?"),
    help: words("Name a task or two."),
  },
  { key: "pack:voice", id: "voice", does: "speak", title: words("Talk") },
  { key: "pack:apps", id: "apps", does: "chat_app" },
  {
    key: "pack:letter",
    id: "letter",
    does: "write",
    title: words("Draft a letter"),
    message: words("Draft a letter to "),
  },
  { key: "pack:photo", id: "photo", does: "attach", title: words("A photo") },
];

const app = (provider: string, display_name: string) => ({
  provider,
  display_name,
  enabled: true,
  configured: true,
  running: true,
  auth_mode: "",
  connection_status: "not_connected",
  credential_fields: [],
});

type Seen = { day: string; keys: string[] };

/** A browser that hears one sentence. */
function dictation() {
  class Recognition {
    onstart?: () => void;
    onend?: () => void;
    onresult?: (event: unknown) => void;
    start() {
      this.onstart?.();
      this.onresult?.({
        resultIndex: 0,
        results: [
          Object.assign([{ transcript: "Water the beds" }], {
            isFinal: true,
          }),
        ],
      });
    }
    abort() {
      this.onend?.();
    }
    stop() {
      this.onend?.();
    }
  }
  Object.defineProperty(window, "SpeechRecognition", { value: Recognition });
}

async function open(
  page: Page,
  {
    apps = [] as ReturnType<typeof app>[],
    answer = () => Promise.resolve(),
    status = 200,
    telegram = false,
    list = ROWS,
  } = {},
) {
  mockLangGraphAPI(page, {
    features: {
      firstPage: true,
      ...(telegram
        ? { telegram: { enabled: true, bots: "ready", reason: null } }
        : {}),
    },
  });
  await page.addInitScript(() => {
    Object.defineProperty(window, "SpeechRecognition", { value: undefined });
    Object.defineProperty(window, "webkitSpeechRecognition", {
      value: undefined,
    });
  });
  const seen: Seen[] = [];
  await page.route("**/api/channels/providers", (route) =>
    route.fulfill({ json: { enabled: true, providers: apps } }),
  );
  await page.route("**/api/first-page?**", async (route) => {
    expect(route.request().headers()["x-expected-user-id"]).toBeTruthy();
    await answer();
    await route.fulfill({ status, json: { rows: list } });
  });
  await page.route("**/api/first-page/seen", (route) => {
    seen.push(route.request().postDataJSON() as Seen);
    return route.fulfill({ status: 204 });
  });
  await page.goto("/workspace/chats/new");
  return seen;
}

const rows = (page: Page) => page.getByTestId("new-chat-starters");
const box = (page: Page) => page.getByRole("textbox", { name: "Message" });

test(
  "shows the first three usable rows and reports just those",
  { tag: "@phone" },
  async ({ page }) => {
    const seen = await open(page);
    await expect(rows(page).getByRole("button")).toHaveText([
      /Describe your week/,
      /Draft a letter/,
      /A photo/,
    ]);
    await expect
      .poll(() => seen.map((report) => report.keys))
      .toEqual([["pack:work", "pack:letter", "pack:photo"]]);
    await expect(rows(page).locator("svg.lucide-chevron-right")).toHaveCount(3);
  },
);

for (const [count, title, second] of [
  [1, /in Slack/, /on your phone/],
  [3, /in a chat app/, /Slack, Discord or Buzz/],
  [5, /in a chat app/, /Slack, Discord and 3 more/],
] as const)
  test(`names ${count} chat apps`, async ({ page }) => {
    const apps = ["Slack", "Discord", "Buzz", "QQ", "Feishu"]
      .slice(0, count)
      .map((name) => app(name.toLowerCase(), name));
    await open(page, { apps });
    const row = rows(page).getByRole("button").nth(1);
    await expect(row).toContainText(title);
    await expect(row).toContainText(second);
    await expect(row.locator("svg.lucide-smartphone")).toBeVisible();
    await row.click();
    await expect(page.getByRole("dialog").first()).toBeVisible();
  });

test(
  "an answer to the row's question carries the row",
  { tag: "@phone" },
  async ({ page }) => {
    await open(page);
    const sent = page.waitForRequest("**/runs/stream");
    await rows(page)
      .getByRole("button", { name: /Describe your week/ })
      .press("Enter");
    await expect(
      page.getByRole("heading", { name: "What fills your week?" }),
    ).toBeVisible();
    await expect(page.getByText("Name a task or two.")).toBeVisible();
    await expect(box(page)).toBeFocused();
    await expect(box(page)).toHaveAccessibleDescription(
      /What fills your week\? Name a task or two\./,
    );
    const other = page.getByRole("button", { name: "Start another way" });
    await expect(other).toHaveClass(/text-primary/);
    await other.press("Enter");
    await expect(rows(page).getByRole("button").first()).toBeFocused();
    await expect(box(page)).not.toHaveAccessibleDescription(/fills your week/);
    await rows(page)
      .getByRole("button", { name: /Describe your week/ })
      .click();
    await box(page).fill("Invoices, mostly.");
    await page.getByRole("button", { name: "Send", exact: true }).click();
    expect(JSON.stringify((await sent).postDataJSON())).toContain(
      '"starter":"work"',
    );
  },
);

test(
  "a row's words come after what was typed",
  { tag: "@phone" },
  async ({ page }) => {
    await open(page);
    await expect(rows(page)).toBeVisible();
    await box(page).fill("Hello.");
    await rows(page)
      .getByRole("button", { name: /Draft a letter/ })
      .click();
    await expect(box(page)).toHaveValue("Hello.\nDraft a letter to ");
    await expect(box(page)).toBeFocused();
  },
);

/** Rows asked for and not yet answered. */
async function openHeld(page: Page) {
  let release = () => undefined as void;
  const held = new Promise<void>((resolve) => (release = resolve));
  const seen = await open(page, { answer: () => held });
  return {
    seen,
    async answer() {
      const answered = page.waitForResponse("**/api/first-page?**");
      release();
      await answered;
      // Long enough for rows to have been drawn, had they been going to.
      await page.waitForTimeout(500);
    },
  };
}

test("a slow answer adds nothing under somebody typing", async ({ page }) => {
  const late = await openHeld(page);
  await box(page).fill("Already writing");
  await late.answer();
  await expect(box(page)).toHaveValue("Already writing");
  await expect(rows(page)).toHaveCount(0);
  expect(late.seen).toEqual([]);
});

test("nor above words whose box has been left", async ({ page }) => {
  const late = await openHeld(page);
  await box(page).fill("Already writing");
  await box(page).blur();
  await late.answer();
  await expect(rows(page)).toHaveCount(0);
});

test("nor above words typed behind a chosen skill", async ({ page }) => {
  const late = await openHeld(page);
  await box(page).pressSequentially("/data");
  await expect(
    page.getByRole("listbox", { name: "Skill suggestions" }),
  ).toBeVisible();
  await box(page).press("Enter");
  await box(page).pressSequentially("Last month");
  await late.answer();
  await expect(box(page)).toHaveText("Last month");
  await expect(rows(page)).toHaveCount(0);
});

test("nor above words kept from before, however late they return", async ({
  page,
}) => {
  await open(page);
  await expect(rows(page)).toBeVisible();
  await box(page).fill("Kept words");
  let asked = () => undefined as void;
  const rowsAnswered = new Promise<void>((resolve) => (asked = resolve));
  // The words come back only once the skills are there, after the rows.
  await page.route("**/api/skills", async (route) => {
    await rowsAnswered;
    await new Promise((resolve) => setTimeout(resolve, 1000));
    await route.fallback();
  });
  const answered = page.waitForResponse("**/api/first-page?**");
  await page.reload();
  await answered;
  asked();
  await expect(box(page)).toHaveValue("Kept words");
  await page.waitForTimeout(500);
  await expect(rows(page)).toHaveCount(0);
});

test("a failed answer leaves the box", async ({ page }) => {
  await open(page, { status: 500 });
  await box(page).fill("Still works");
  await expect(rows(page)).toHaveCount(0);
});

test("a page left open over midnight reports again", async ({ page }) => {
  await page.clock.install({ time: new Date(2026, 2, 2, 23, 59, 0) });
  const seen = await open(page);
  await expect.poll(() => seen.length).toBe(1);
  await page.clock.fastForward("02:00");
  await expect
    .poll(() => seen.map((report) => report.day))
    .toEqual(["2026-03-02", "2026-03-03"]);
});

test("a dictated message says that it was", async ({ page }) => {
  await open(page);
  await page.addInitScript(dictation);
  await page.reload();
  await rows(page).getByRole("button", { name: /Talk/ }).click();
  await expect(box(page)).toHaveValue("Water the beds");
  const sent = page.waitForRequest("**/runs/stream");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  const body = JSON.stringify((await sent).postDataJSON());
  expect(body).toContain('"dictated":true');
  expect(body).not.toContain('"starter"');
});

test("words that were deleted count nothing", async ({ page }) => {
  await open(page);
  await rows(page)
    .getByRole("button", { name: /Draft a letter/ })
    .click();
  await box(page).fill("");
  await box(page).fill("Something else");
  const sent = page.waitForRequest("**/runs/stream");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  expect(JSON.stringify((await sent).postDataJSON())).not.toContain(
    '"starter"',
  );
});

for (const [width, height, locale, name] of [
  [360, 720, "en-US", "Describe your week"],
  [768, 1024, "zh-CN", "Describe your week中"],
  [1280, 800, "en-US", "Describe your week"],
] as const)
  test.describe(`at ${width} px in ${locale}`, () => {
    test.use({ viewport: { width, height }, locale, hasTouch: width < 800 });
    test("the rows fit and answer to touch or pointer", async ({
      page,
      hasTouch,
    }) => {
      await open(page);
      const row = rows(page).getByRole("button", { name });
      if (hasTouch) await row.tap();
      else await row.click();
      await expect(rows(page)).toHaveCount(0);
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth - innerWidth,
        ),
      ).toBeLessThanOrEqual(0);
    });
  });

test(
  "the file row opens the picker and is focused again after it",
  { tag: "@phone" },
  async ({ page }) => {
    await open(page);
    const row = rows(page).getByRole("button", { name: /A photo/ });
    await row.press("Enter");
    await expect(
      page.getByRole("dialog", { name: "Attach a file" }),
    ).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(row).toBeFocused();
    await expect(rows(page)).toBeVisible();
  },
);

test(
  "Telegram alone is named and opens its set-up",
  { tag: "@phone" },
  async ({ page }) => {
    const seen = await open(page, {
      telegram: true,
      list: ROWS.filter((row) => row.does === "chat_app"),
    });
    await rows(page)
      .getByRole("button", { name: /in Telegram/ })
      .click();
    await expect(page.getByRole("dialog")).toContainText("Telegram");
    await expect
      .poll(() => seen.map((report) => report.keys))
      .toEqual([["pack:apps"]]);
  },
);

test("a double click writes a row's words once", async ({ page }) => {
  await open(page);
  await rows(page)
    .getByRole("button", { name: /Draft a letter/ })
    .dblclick();
  await expect(box(page)).toHaveValue("Draft a letter to ");
});

test("somebody's own words alone do not carry the row", async ({ page }) => {
  await open(page);
  await expect(rows(page)).toBeVisible();
  await box(page).fill("My own.");
  await rows(page)
    .getByRole("button", { name: /Draft a letter/ })
    .click();
  await box(page).fill("My own.");
  const sent = page.waitForRequest("**/runs/stream");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  expect(JSON.stringify((await sent).postDataJSON())).not.toContain(
    '"starter"',
  );
});

test("a report that was not taken is made again", async ({ page }) => {
  await page.clock.install({ time: new Date(2026, 2, 2, 9, 0, 0) });
  const seen = await open(page);
  let refusals = 1;
  await page.route("**/api/first-page/seen", (route) =>
    refusals-- > 0 ? route.fulfill({ status: 503 }) : route.fallback(),
  );
  await page.reload();
  await expect.poll(() => refusals).toBe(0);
  const before = seen.length;
  await page.clock.fastForward("01:05");
  await expect.poll(() => seen.length).toBe(before + 1);
});

test(
  "while nothing says the rows are offered, none are drawn",
  { tag: "@phone" },
  async ({ page }) => {
    mockLangGraphAPI(page);
    await page.route(
      "**/api/features",
      () => new Promise<void>(() => undefined),
    );
    await page.goto("/workspace/chats/new");
    await expect(box(page)).toBeVisible();
    await expect(rows(page)).toHaveCount(0);
  },
);

test("a row survives its chat app being disabled meanwhile", async ({
  page,
}) => {
  const apps = [app("slack", "Slack"), app("discord", "Discord")];
  await open(page, { apps });
  await expect(rows(page)).toContainText("Slack or Discord");
  // Coming back to the tab reads the chat apps again. A return that lands
  // while they are being read reads nothing, so the person comes back again.
  const afterReturning = (check: () => Promise<void>) =>
    expect(async () => {
      await page.evaluate(() =>
        window.dispatchEvent(new Event("visibilitychange")),
      );
      await check();
    }).toPass();
  apps.splice(1);
  await afterReturning(async () => {
    await expect(rows(page)).toContainText("in Slack", { timeout: 1_000 });
    await expect(rows(page)).not.toContainText("Discord", { timeout: 1_000 });
  });
  apps.splice(0);
  await afterReturning(() =>
    expect(rows(page).getByRole("button", { name: /Slack/ })).toHaveCount(0, {
      timeout: 1_000,
    }),
  );
  await expect(rows(page).getByRole("button")).toHaveCount(2);
});

async function watchHeading(page: Page) {
  // In every frame: where the heading stands, or that it is not shown.
  await page.addInitScript(() => {
    const places: (number | null)[] = [];
    Object.assign(window, { headingPlaces: places });
    const look = () => {
      const heading = document.querySelector("main h1");
      const place =
        heading && getComputedStyle(heading).visibility === "visible"
          ? Math.round(heading.getBoundingClientRect().y)
          : null;
      if (places.at(-1) !== place) places.push(place);
      requestAnimationFrame(look);
    };
    requestAnimationFrame(look);
  });
}

async function expectSteadyHeading(page: Page) {
  const places = await page.evaluate(
    () =>
      (window as unknown as { headingPlaces: (number | null)[] }).headingPlaces,
  );
  // Once shown, it is never again gone or elsewhere.
  const shown = places.slice(places.findIndex((place) => place !== null));
  expect(shown).toEqual([expect.any(Number)]);
}

for (const [scripts, wait] of [
  ["at once", 0],
  ["later than the page waits", 3_500],
] as const)
  test(
    `a full load whose scripts come ${scripts} shows the heading once, where it stays`,
    { tag: "@phone" },
    async ({ page }) => {
      let release = () => undefined as void;
      const held = new Promise<void>((resolve) => (release = resolve));
      // Opened before its scripts are held back, so that the page is warm.
      await open(page, { answer: () => (wait ? Promise.resolve() : held) });
      await watchHeading(page);
      const start = Date.now();
      await page.route(/\/_next\/static\/.*\.js/, async (route) => {
        const left = start + wait - Date.now();
        if (left > 0) await new Promise((resolve) => setTimeout(resolve, left));
        await route.continue().catch(() => undefined);
      });
      // What the server offers takes a moment to read, as on a real connection.
      await page.route("**/api/features", async (route) => {
        await new Promise((resolve) => setTimeout(resolve, 400));
        await route.fallback();
      });
      const read = page.waitForResponse("**/api/features");
      await page.goto("/workspace/chats/new", { waitUntil: "commit" });
      await read;
      await expect(page.getByText("Getting HartMesh ready…")).toHaveCount(0);
      release();
      if (!wait) await expect(rows(page)).toHaveCount(1);
      await page.waitForTimeout(1_000);
      await expect(rows(page)).toHaveCount(wait ? 0 : 1);
      await expectSteadyHeading(page);
    },
  );

for (const [late, wait] of [
  ["a little later", 1_000],
  ["after the page stopped waiting", 4_000],
] as const)
  test(
    `nothing that is shown moves when the rows come ${late}`,
    { tag: "@phone" },
    async ({ page }) => {
      let release = () => undefined as void;
      const held = new Promise<void>((resolve) => (release = resolve));
      await open(page, { answer: () => held });
      const heading = page.getByRole("heading", { level: 1 });
      await expect(box(page)).toBeEditable();
      await page.waitForTimeout(wait);
      // Null while the heading is not shown.
      const head = () =>
        heading
          .isVisible()
          .then((seen) => (seen ? heading.boundingBox() : null));
      const before = { head: await head(), box: await box(page).boundingBox() };
      const answered = page.waitForResponse("**/api/first-page?**");
      release();
      await answered;
      await expect(heading).toBeVisible();
      await page.waitForTimeout(500);
      await expect(rows(page)).toHaveCount(wait > 3_000 ? 0 : 1);
      if (before.head)
        expect((await heading.boundingBox())!.y).toBeCloseTo(before.head.y, 0);
      expect((await box(page).boundingBox())!.y).toBeCloseTo(before.box!.y, 0);
    },
  );

for (const reason of ["late features", "failed features", "late preferences"])
  test(
    `New chat stays in place after the page stops waiting for ${reason}`,
    { tag: "@phone" },
    async ({ page }) => {
      let release = () => undefined as void;
      const held = new Promise<void>((resolve) => (release = resolve));
      // A new visitor would get a greeting if the answer arrived in time.
      await open(page);
      await watchHeading(page);
      const preferences = "**/api/v1/auth/preferences";
      const features = "**/api/features";
      await page.route(preferences, async (route) => {
        if (reason === "late preferences") await held;
        await route.fulfill({ json: { first_reply_completed: false } });
      });
      await page.route(features, async (route) => {
        if (reason !== "late preferences") await held;
        if (reason === "failed features")
          await route.fulfill({ status: 503, json: {} });
        else await route.fallback();
      });
      await page.reload();
      await expect(box(page)).toBeEditable();
      const heading = page.getByRole("heading", { level: 1 });
      await expect(heading).toBeVisible({ timeout: 10_000 });
      await expect(heading).toHaveText("New chat");
      const message = await box(page).boundingBox();
      const response = page.waitForResponse(
        reason === "late preferences" ? preferences : features,
      );
      release();
      await response;
      if (reason === "failed features") {
        // Discovery has finished retrying once the warning appears.
        await expect(
          page.getByText("Files are not available right now.", {
            exact: false,
          }),
        ).toBeVisible({ timeout: 10_000 });
      }
      await page.waitForTimeout(500);
      await expect(heading).toHaveText("New chat");
      await expectSteadyHeading(page);
      expect((await box(page).boundingBox())!.y).toBeCloseTo(message!.y, 0);
      await expect(rows(page)).toHaveCount(0);
      if (reason !== "failed features") {
        await page.reload();
        await expect(
          page.getByRole("heading", { name: /^Welcome/ }),
        ).toBeVisible();
        await expect(rows(page)).toBeVisible();
      }
    },
  );

test(
  "the waiting heading fits above a growing draft and on a shorter screen",
  { tag: "@phone" },
  async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 640 });
    let release = () => undefined as void;
    const held = new Promise<void>((resolve) => (release = resolve));
    const preferences = "**/api/v1/auth/preferences";
    await page.route(preferences, async (route) => {
      await held;
      await route.fulfill({ json: { first_reply_completed: false } });
    });
    await open(page);
    const heading = page.getByRole("heading", { level: 1 });
    await expect(heading).toBeVisible({ timeout: 10_000 });
    await expect(heading).toHaveText("New chat");
    const draft = Array<string>(7).fill("Notes for tomorrow").join("\n");
    const initial = (await box(page).boundingBox())!.height;
    await box(page).fill(draft);
    await expect
      .poll(async () => (await box(page).boundingBox())!.height)
      .toBeGreaterThan(initial);
    await expect.soft(heading).toBeInViewport({ ratio: 0.99, timeout: 2000 });
    await box(page).fill("");
    await page.setViewportSize({ width: 360, height: 440 });
    await expect(heading).toBeInViewport({ ratio: 0.99 });
    const answered = page.waitForResponse(preferences);
    release();
    await answered;
    await expect(heading).toHaveText("New chat");
    await expect(heading).toBeInViewport({ ratio: 0.99 });
  },
);

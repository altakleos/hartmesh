import { expect, test, type Locator, type Page } from "@playwright/test";

import { AUTH_DISABLED_USER } from "../../src/core/auth/auth-disabled-user";
import { enUS } from "../../src/core/i18n/locales/en-US";
import { refreshAccount } from "../e2e-real-backend/utils/compose-agents";

import { chooseConversationAction } from "./utils/conversation-menu";
import {
  mockLangGraphAPI,
  MOCK_SIDECAR_THREAD_ID,
  MOCK_THREAD_ID,
} from "./utils/mock-api";

const AGENT_THREAD = "00000000-0000-0000-0000-0000000000bb";
const chat = `/workspace/chats/${MOCK_THREAD_ID}`;
const agentChat = `/workspace/agents/ledger/chats/${AGENT_THREAD}`;
const usage = (total: number) => ({
  input_tokens: total - 1,
  output_tokens: 1,
  total_tokens: total,
});
/** One total for each place that shows a count. */
const MAIN = 321;
const SUBTASK = 654;
const SIDE = 432;
const AGENT = 543;

type Reader = "admin" | "user";
type Answer = { shown: boolean; how: "at once" | "held" | "failed" };
type Held = "features" | "models";

/**
 * A server with chats that carry counts, storage that has a page Spaces, and
 * custom agents. What it answers can be changed and released by the test.
 */
async function serve(
  page: Page,
  {
    shown = false,
    reader = "admin",
    provider = "Example Hosting",
  }: { shown?: boolean; reader?: Reader; provider?: string | null } = {},
) {
  const answer: Answer = { shown, how: "at once" };
  // The held requests, and the kinds of request that are held no longer.
  let waiting: [Held, () => void][] = [];
  const freed = new Set<Held>();
  const settled = async (kind: Held) => {
    if (answer.how === "held" && !freed.has(kind))
      await new Promise<void>((resolve) => waiting.push([kind, resolve]));
  };
  const release = (only?: Held) => {
    for (const [kind, resolve] of waiting)
      if (!only || kind === only) resolve();
    waiting = waiting.filter(([kind]) => only && kind !== only);
  };
  mockLangGraphAPI(page, {
    agents: [{ name: "ledger", description: "Reads the ledger" }],
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Receipts",
        messages: [
          { type: "human", id: "question", content: "Check my receipts" },
          {
            type: "ai",
            id: "dispatch",
            content: "",
            tool_calls: [
              {
                name: "task",
                id: "check",
                args: { prompt: "Check receipts" },
                type: "tool_call",
              },
            ],
          },
          {
            type: "tool",
            id: "result",
            name: "task",
            tool_call_id: "check",
            content: "One receipt matched.",
            additional_kwargs: {
              subagent_status: "completed",
              subagent_result_brief: "One receipt matched.",
              subagent_token_usage: usage(SUBTASK),
            },
          },
          {
            type: "ai",
            id: "answer",
            content: "One receipt matched the ledger.",
            usage_metadata: usage(MAIN),
          },
        ],
      },
      {
        thread_id: MOCK_SIDECAR_THREAD_ID,
        title: "Side question",
        metadata: {
          deerflow_sidecar: true,
          parent_thread_id: MOCK_THREAD_ID,
          referenced_message_id: "answer",
          referenced_message_ids: ["answer"],
        },
        messages: [
          { type: "human", id: "side-question", content: "Which one?" },
          {
            type: "ai",
            id: "side-answer",
            content: "The one from March.",
            usage_metadata: usage(SIDE),
          },
        ],
      },
      {
        thread_id: AGENT_THREAD,
        title: "Ledger",
        agent_name: "ledger",
        messages: [
          { type: "human", id: "agent-question", content: "Is it right?" },
          {
            type: "ai",
            id: "agent-answer",
            content: "The ledger is right.",
            usage_metadata: usage(AGENT),
          },
        ],
      },
    ],
  });
  await page.route("**/api/v1/auth/me", (route) =>
    // The account the page starts with: another one mounts the workspace anew.
    route.fulfill({ json: { ...AUTH_DISABLED_USER, system_role: reader } }),
  );
  await page.route("**/api/features", async (route) => {
    await settled("features");
    if (answer.how === "failed")
      return route.fulfill({ status: 503, json: { detail: "Unavailable" } });
    return route.fulfill({
      json: {
        agents_api: { enabled: true },
        agent_instances: {
          enabled: true,
          execution: "ready",
          reason: null,
          synths: { allowed: 8, in_use: 0, per_user: 3, mine: 0 },
        },
        storage_spaces: {
          enabled: true,
          state: "ready",
          reason: null,
          own: "ready",
          user_spaces: true,
        },
        branding: provider ? { provider: { display_name: provider } } : {},
        ui: { technical_screens: answer.shown },
        people: true,
      },
    });
  });
  await page.route("**/api/models", async (route) => {
    await settled("models");
    if (answer.how === "failed")
      return route.fulfill({ status: 503, json: { detail: "Unavailable" } });
    return route.fulfill({
      json: {
        models: [{ name: "example", display_name: "Example" }],
        token_usage: { enabled: answer.shown },
      },
    });
  });
  return {
    answer,
    /** Holds what is asked for from now on, until it is released. */
    hold: () => {
      answer.how = "held";
      freed.clear();
    },
    /** Answers everything from now on, or only the one kind of request. */
    release: (only?: Held) => {
      if (only) freed.add(only);
      else answer.how = "at once";
      release(only);
    },
  };
}

const narrow = (page: Page) => page.viewportSize()!.width < 768;
const settings = (page: Page) => page.getByRole("dialog");
const rows = (page: Page) =>
  page
    .getByRole("navigation", { name: "Sections of Settings" })
    .getByRole("button");
const rowNames = (page: Page) =>
  rows(page).evaluateAll((buttons) =>
    buttons.map((button) => button.getAttribute("aria-label")),
  );
const total = (page: Page, count: number) =>
  page.getByText(new RegExp(`(Total: ${count}|${count} Tokens)$`));

/** Notes every moment at which something technical is on the page. */
async function watch(page: Page) {
  await page.addInitScript(() => {
    const names = [
      "Subagents",
      "Custom agents",
      "Spaces",
      "Token counts under answers",
      "The technical screens are switched on.",
    ];
    const seen = new Set<string>();
    Object.assign(window, { seenTechnical: seen });
    new MutationObserver(() => {
      for (const element of document.querySelectorAll(
        "a, button, span, p, label",
      )) {
        const text = element.textContent.trim();
        if (names.includes(text) || /^Total: \d|\d Tokens$/.test(text))
          seen.add(text);
      }
    }).observe(document, {
      childList: true,
      subtree: true,
      characterData: true,
    });
  });
  return () =>
    page.evaluate(() => [
      ...(window as unknown as { seenTechnical: Set<string> }).seenTechnical,
    ]);
}

const pages = [
  ["subagents", "Subagents", "子智能体"],
  ["customAgents", "Custom agents", "自定义智能体"],
  ["skills", "Skills", "技能"],
  ["people", "People", "人员"],
  ["aiModels", "AI models", "AI 模型"],
] as const;

for (const locale of ["en-US", "zh-CN"] as const) {
  const zh = locale === "zh-CN";

  test(`the address of a page a colleague isn't offered says so in ${locale} @phone`, async ({
    page,
    context,
    baseURL,
  }) => {
    await context.addCookies([
      { name: "locale", value: locale, url: baseURL! },
    ]);
    // Even an answer that says otherwise offers a colleague no such page.
    await serve(page, { reader: "user", shown: true });
    for (const [id, en, cn] of pages) {
      await page.goto(`/workspace/chats/new?settings=${id}`);
      await expect(settings(page)).toBeVisible();
      await refreshAccount(page);
      await expect(settings(page).getByRole("status")).toHaveText(
        zh
          ? "你无法使用此页面。请联系管理员。"
          : "This page is not available to you. Ask an administrator.",
      );
      await expect(
        settings(page).getByRole("heading", { name: zh ? cn : en }),
      ).toBeVisible();
      await expect(settings(page).locator("[aria-current=page]")).toHaveCount(
        0,
      );
    }
  });

  test(`the address of a page that is off names the provider in ${locale} @phone`, async ({
    page,
    context,
    baseURL,
  }) => {
    await context.addCookies([
      { name: "locale", value: locale, url: baseURL! },
    ]);
    for (const provider of ["Example Hosting", null]) {
      await serve(page, { provider });
      for (const [id, en, cn] of pages.slice(0, 2)) {
        await page.goto(`/workspace/chats/new?settings=${id}`);
        await expect(settings(page).getByRole("status")).toHaveText(
          zh
            ? `此页面未对你的公司开启。请联系${provider ? ` ${provider}` : "你的服务提供方"}。`
            : `This page is not switched on for your company. Ask ${provider ?? "your provider"}.`,
        );
        await expect(
          settings(page).getByRole("heading", { name: zh ? cn : en }),
        ).toBeFocused();
      }
    }
  });
}

test("an address waits for the server and never guesses @phone", async ({
  page,
}) => {
  const server = await serve(page);
  server.answer.how = "held";
  await page.goto("/workspace/chats/new?settings=subagents");
  const status = settings(page).getByRole("status");
  await expect(status).toHaveText(enUS.common.loading);
  server.release();
  await expect(status).toHaveText(/^This page is not switched on/);
  await expect(
    settings(page).getByRole("heading", { name: "Subagents" }),
  ).toBeFocused();

  server.answer.how = "failed";
  await page.reload();
  const failure = settings(page).getByRole("alert");
  await expect(failure).toContainText(enUS.workspace.gatewayUnavailable, {
    timeout: 15_000,
  });
  // Asked again in vain, it says so again, and the title keeps the focus.
  const again = failure.getByRole("button", { name: "Try again" });
  const heading = settings(page).getByRole("heading", { name: "Subagents" });
  await again.focus();
  await page.keyboard.press("Enter");
  await expect(status).toHaveText(enUS.common.loading);
  await expect(heading).toBeFocused();
  await expect(failure).toBeVisible({ timeout: 15_000 });
  await expect(heading).toBeFocused();

  server.answer.how = "at once";
  await again.click();
  await expect(status).toHaveText(/^This page is not switched on/);
  await expect(failure).toHaveCount(0);
  await expect(heading).toBeFocused();
});

test("About can be asked for again after a failure @phone", async ({
  page,
}) => {
  const server = await serve(page);
  server.answer.how = "failed";
  await page.goto("/workspace/chats/new?settings=about");
  const again = settings(page).getByRole("button", { name: "Try again" });
  await expect(again).toBeVisible({ timeout: 15_000 });
  server.answer.how = "at once";
  await again.click();
  await expect(
    settings(page).getByRole("heading", { name: "Version" }),
  ).toBeVisible();
  await expect(
    settings(page).getByRole("heading", { name: "About", exact: true }),
  ).toBeFocused();
});

test("counts and their switch go when the server takes its yes back @phone", async ({
  page,
}) => {
  const server = await serve(page, { shown: true });
  await page.goto(`${chat}?settings=appearance`);
  const control = page.getByRole("switch", {
    name: "Token counts under answers",
  });
  await expect(control).toBeVisible();
  await expect(total(page, MAIN)).toHaveCount(1);
  // Only the window is returned to; the page isn't loaded again.
  server.answer.shown = false;
  await page.evaluate(() =>
    window.dispatchEvent(new Event("visibilitychange")),
  );
  await expect(control).toHaveCount(0);
  await expect(total(page, MAIN)).toHaveCount(0);
  await expect(total(page, SUBTASK)).toHaveCount(0);
});

test("a colleague sees no counts from a Gateway of the release before @phone", async ({
  page,
}) => {
  await serve(page, { reader: "user", shown: true });
  let upgraded = false;
  let answers = 0;
  await page.route("**/api/features", (route) => {
    if (upgraded) answers += 1;
    return route.fulfill({
      json: {
        agents_api: { enabled: true },
        ui: upgraded ? { technical_screens: false } : { profile: "business" },
      },
    });
  });
  const models = page.waitForResponse("**/api/models");
  await page.goto(chat);
  await expect(page.getByText("One receipt matched the ledger.")).toBeVisible();
  await models;
  await refreshAccount(page);
  await expect(total(page, MAIN)).toHaveCount(0);
  await expect(total(page, SUBTASK)).toHaveCount(0);
  // Its upgrade answers, while the list of models is the one from before.
  upgraded = true;
  await expect(async () => {
    await page.evaluate(() =>
      window.dispatchEvent(new Event("visibilitychange")),
    );
    expect(answers).toBeGreaterThan(0);
  }).toPass();
  await expect(total(page, MAIN)).toHaveCount(0);
  await expect(total(page, SUBTASK)).toHaveCount(0);
});

test("the old address of Integrations opens Connections @phone", async ({
  page,
}) => {
  await serve(page);
  await page.goto("/workspace/chats/new?settings=integrations");
  await expect(
    settings(page).getByRole("heading", { name: "Connections" }),
  ).toBeVisible();
  await expect(settings(page).getByText("Integrations")).toHaveCount(0);
  await expect(
    settings(page).getByText(/not (available|switched on)/),
  ).toHaveCount(0);
});

const chatAnswer = (page: Page) =>
  page.getByText("One receipt matched the ledger.");

/**
 * Waits until the loading state in Settings is the page's own. The one shown
 * while the page's code loads reads the same and stands directly in React's
 * Suspense boundary, as its fallback, where a page stands in an Offscreen.
 */
const ownLoading = (page: Page) =>
  page.waitForFunction((loading) => {
    const status = [
      ...document.querySelectorAll('[role="dialog"] [role="status"]'),
    ].find((element) => element.textContent === loading);
    if (!status) return false;
    type Fiber = { tag: number; return: Fiber | null };
    const key = Object.keys(status).find((name) =>
      name.startsWith("__reactFiber$"),
    )!;
    const [SUSPENSE, OFFSCREEN] = [13, 22];
    let fiber = (status as unknown as Record<string, Fiber>)[key]!;
    for (; fiber.return; fiber = fiber.return)
      if (fiber.return.tag === SUSPENSE) return fiber.tag === OFFSCREEN;
    return false;
  }, enUS.common.loading);

/**
 * The places that are watched. `there` is on the page with no answer at all,
 * and `own` waits for what a locator can't tell. `answered` is there once the
 * server's features are known, and `gaveUp` once the client has stopped asking.
 */
const watched: {
  name: string;
  path: string;
  there: (page: Page) => Locator;
  own?: (page: Page) => Promise<unknown>;
  answered?: (page: Page) => Locator;
  gaveUp?: (page: Page) => Locator;
}[] = [
  { name: "a chat", path: chat, there: chatAnswer },
  {
    name: "the list of Settings",
    path: `${chat}?settings=list`,
    there: (page) => rows(page).filter({ hasText: "Account" }),
  },
  {
    name: "Appearance",
    path: `${chat}?settings=appearance`,
    there: (page) => settings(page).getByRole("combobox", { name: "Language" }),
  },
  {
    name: "About",
    path: `${chat}?settings=about`,
    there: (page) =>
      settings(page).getByRole("status").getByText(enUS.common.loading),
    own: ownLoading,
    answered: (page) =>
      settings(page).getByRole("heading", { name: "Version" }),
    gaveUp: (page) => settings(page).getByRole("alert"),
  },
  {
    name: "a custom agent's chat",
    path: agentChat,
    there: (page) => page.getByText(enUS.common.loading, { exact: true }),
    answered: (page) => page.getByText("The ledger is right."),
    gaveUp: (page) => page.getByText(enUS.agents.featureDisabledTitle),
  },
];

/** Lets the page draw what it has been told. */
const drawn = (page: Page) =>
  page.evaluate(
    () =>
      new Promise<void>((done) =>
        requestAnimationFrame(() => requestAnimationFrame(() => done())),
      ),
  );

for (const reader of ["admin", "user"] as const) {
  for (const { name, path, there, own, answered, gaveUp } of watched) {
    test(`nothing technical is seen on ${name} by ${reader} while the answer is held @phone`, async ({
      page,
    }) => {
      const seen = await watch(page);
      const server = await serve(page, { reader });
      for (const again of [false, true]) {
        server.hold();
        const features = page.waitForResponse("**/api/features");
        const asked = page.waitForRequest("**/api/features");
        if (again) await page.reload();
        else await page.goto(path);
        await asked;
        await expect(there(page)).toBeAttached();
        await own?.(page);
        await drawn(page);
        expect(await seen(), "with no answer").toEqual([]);

        // The features first, so that a chat is drawn before its counts
        // are known.
        server.release("features");
        await features;
        if (answered) await expect(answered(page)).toBeAttached();
        await drawn(page);
        expect(await seen(), "with no models").toEqual([]);

        const models = page.waitForResponse("**/api/models");
        server.release("models");
        await models;
        await drawn(page);
        expect(await seen(), "once answered").toEqual([]);
      }
    });

    test(`nothing technical is seen on ${name} by ${reader} while the answer is failed @phone`, async ({
      page,
    }) => {
      // Each load waits until the client has given up asking.
      test.slow();
      const seen = await watch(page);
      const server = await serve(page, { reader });
      server.answer.how = "failed";
      const responses = new Map<string, number>();
      page.on("response", (response) => {
        const { pathname } = new URL(response.url());
        responses.set(pathname, (responses.get(pathname) ?? 0) + 1);
      });
      // A custom agent's chat isn't drawn, and never asks for the models.
      const isChat = path !== agentChat;
      for (const again of [false, true]) {
        responses.clear();
        if (again) await page.reload();
        else await page.goto(path);
        for (const [kind, times] of [
          ["/api/features", 3],
          ["/api/models", isChat ? 2 : 0],
        ] as const)
          await expect
            .poll(() => responses.get(kind) ?? 0, { timeout: 15_000 })
            .toBeGreaterThanOrEqual(times);
        if (isChat) {
          await expect(chatAnswer(page)).toBeAttached();
          await expect(
            page.getByText(enUS.inputBox.modelsLoadFailed),
          ).toBeAttached();
        }
        if (gaveUp) await expect(gaveUp(page)).toBeAttached();
        await drawn(page);
        expect(await seen()).toEqual([]);
      }
    });
  }
}

test("the watch sees the technical screens once the server says so @phone", async ({
  page,
}) => {
  const seen = await watch(page);
  await serve(page, { shown: true });
  await page.goto(`${chat}?settings=list`);
  await expect(rows(page).getByText("Subagents")).toBeVisible();
  await expect(total(page, MAIN).first()).toBeAttached();
  expect(await seen()).toEqual(
    expect.arrayContaining(["Subagents", "Custom agents"]),
  );
});

test("the rows that wait for the answer move no other row", async ({
  page,
  isMobile,
}) => {
  test.skip(isMobile, "The list stands beside the section");
  await page.setViewportSize({ width: 1280, height: 900 });
  const server = await serve(page, { shown: true });
  server.answer.how = "held";
  await page.goto("/workspace/chats/new?settings=account");
  const skills = rows(page).filter({ hasText: "Skills" });
  await expect(skills).toBeVisible();
  const before = await rowNames(page);
  expect(before.at(-1)).toBe("Skills");
  await skills.focus();
  const place = await skills.boundingBox();
  server.release();
  await expect(rows(page).filter({ hasText: "Subagents" })).toBeVisible();
  expect(await skills.boundingBox()).toEqual(place);
  expect(await rowNames(page)).toEqual([
    ...before,
    "Subagents",
    "Custom agents",
  ]);
  await expect(skills).toBeFocused();
});

for (const [shown, reader] of [
  [true, "admin"],
  [false, "admin"],
  [false, "user"],
] as const) {
  const visible = shown;
  test(`switch ${shown ? "on" : "off"}, ${reader}: every place shows ${visible ? "it" : "nothing"}`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, "The side chat and the lists stand beside the page");
    await page.setViewportSize({ width: 1440, height: 900 });
    await serve(page, { shown, reader });
    const count = visible ? 1 : 0;

    // What the page has asked for is there only once it listens.
    await page.goto(chat);
    const answer = page.getByText("One receipt matched the ledger.");
    await expect(answer).toBeVisible();
    await refreshAccount(page);
    await expect(answer).toBeVisible();
    await expect(total(page, MAIN)).toHaveCount(count);
    await expect(total(page, SUBTASK)).toHaveCount(count);
    await expect(
      page.getByRole("link", { name: "Spaces", exact: true }),
    ).toHaveCount(count);
    await chooseConversationAction(page, "sidecar-header-trigger");
    const side = page.getByTestId("sidecar-panel");
    await expect(side.getByText("The one from March.")).toBeVisible();
    await expect(total(page, SIDE)).toHaveCount(count);

    // Custom agents keep working for everybody at their addresses.
    await page.goto(agentChat);
    const agentAnswer = page.getByText("The ledger is right.");
    await expect(agentAnswer).toBeVisible();
    await refreshAccount(page);
    await expect(agentAnswer).toBeVisible();
    await expect(total(page, AGENT)).toHaveCount(count);
    await page.goto("/workspace/agents");
    await expect(
      page.getByText("ledger", { exact: true }).first(),
    ).toBeVisible();

    await page.goto("/workspace/chats/new?settings=about");
    const version = page.getByRole("heading", { name: "Version" });
    await expect(version).toBeVisible();
    await refreshAccount(page);
    await expect(version).toBeVisible();
    await expect(
      page.getByText("The technical screens are switched on."),
    ).toHaveCount(count);
    await expect(rows(page).filter({ hasText: "Skills" })).toHaveCount(
      reader === "admin" ? 1 : 0,
    );
    const names = await rowNames(page);
    for (const name of ["Subagents", "Custom agents"])
      expect(names.includes(name)).toBe(visible);
  });
}

test("an administrator turns the token counts off for themselves @phone", async ({
  page,
}) => {
  await serve(page, { shown: true });
  await page.goto(`${chat}?settings=appearance`);
  const control = page.getByRole("switch", {
    name: "Token counts under answers",
  });
  await expect(control).toBeChecked();
  await expect(total(page, MAIN)).toHaveCount(1);
  await control.focus();
  await page.keyboard.press("Space");
  await expect(control).not.toBeChecked();
  await expect(control).toBeFocused();
  await expect(total(page, MAIN)).toHaveCount(0);
  await expect(total(page, SUBTASK)).toHaveCount(0);

  await page.reload();
  await expect(control).not.toBeChecked();
  await expect(total(page, MAIN)).toHaveCount(0);
  await control.click();
  await expect(total(page, MAIN)).toHaveCount(1);

  await serve(page, { shown: false });
  await page.reload();
  await expect(page.getByRole("combobox", { name: "Language" })).toBeVisible();
  await expect(
    page.getByText("One receipt matched the ledger."),
  ).toBeAttached();
  await expect(control).toHaveCount(0);
});

for (const [width, height] of [
  [320, 360],
  [768, 400],
] as const) {
  test(`the sentence and the switch fit ${width} by ${height} with text at 200 percent @phone`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile !== width < 768, "Each width in its own kind of window");
    await page.setViewportSize({ width, height });
    await serve(page, {
      provider: "Example Hosting and Maintenance of the North Coast",
    });
    const fits = async (text: string, control?: string) => {
      const part = control
        ? page.getByRole("switch", { name: control })
        : settings(page).getByText(text);
      await part.scrollIntoViewIfNeeded();
      await expect(part).toBeInViewport();
      const label = settings(page).getByText(text);
      expect(
        await label.evaluate((element) => {
          const region = element.closest("section[aria-label]")!;
          const own = element.getBoundingClientRect();
          const around = region.getBoundingClientRect();
          return (
            region.scrollWidth <= region.clientWidth &&
            element.scrollWidth <= element.clientWidth &&
            own.left >= around.left &&
            own.right <= around.right
          );
        }),
      ).toBe(true);
    };
    const large = "html{font-size:200%!important}";
    await page.goto("/workspace/chats/new?settings=subagents");
    await page.addStyleTag({ content: large });
    await expect(settings(page).getByText(/not switched on/)).toBeVisible();
    await fits(
      "This page is not switched on for your company. Ask Example Hosting and Maintenance of the North Coast.",
    );
    if (narrow(page))
      await expect(
        page.getByRole("button", { name: "Back to Settings" }),
      ).toBeInViewport({ ratio: 1 });
    for (const [id, name] of pages) {
      await page.goto(`/workspace/chats/new?settings=${id}`);
      await page.addStyleTag({ content: large });
      const title = settings(page).getByRole("heading", { name });
      await expect(title).toBeInViewport({ ratio: 1 });
      expect(
        await title.evaluate((h) => h.scrollWidth <= h.clientWidth),
        `${name} is read whole`,
      ).toBe(true);
    }

    await serve(page, { shown: true });
    await page.goto("/workspace/chats/new?settings=appearance");
    await page.addStyleTag({ content: large });
    await expect(page.getByText("Token counts under answers")).toBeVisible();
    await fits("Token counts under answers", "Token counts under answers");
  });
}

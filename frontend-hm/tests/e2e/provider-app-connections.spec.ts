import {
  expect as shared,
  test,
  type Locator,
  type Page,
} from "@playwright/test";

import type { Connection, ServiceView } from "../../src/core/connections/types";
import {
  agent as synth,
  refreshAccount,
  setupAgents,
  SHARED,
} from "../e2e-real-backend/utils/compose-agents";
import {
  adminService,
  answer,
  connection,
  memberService,
} from "../fixtures/connection-rows";

import { connections, CONNECTIONS, listPage } from "./utils/connections";
import {
  atEverySize,
  expectClearFrame,
  expectLowRow,
  lowRow,
  settled,
  sideways,
  SIZES,
} from "./utils/low-rows";
import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";
import { expectPressableTarget, pressControl } from "./utils/pressable-target";
import { expectUncoveredFocus } from "./utils/uncovered-focus";
import { expectWholeTitle } from "./utils/whole-title";

test.use({ timezoneId: "UTC" });
// The longest walks take over 20 seconds in WebKit on two processors.
test.describe.configure({ timeout: 60_000 });
// A page loaded from its address takes up to 5 seconds there.
const expect = shared.configure({ timeout: 15_000 });

const ACCOUNT = "kim@example.test";
const SERVICE = "https://accounts.example.com/authorize";
const LATER =
  "Signing in to Sample Mail does not work right now, so nothing was changed. Try again in a few minutes.";
const LOST = "That did not work, and nothing was changed. Try again.";

const held = (changes: Partial<Connection> = {}) =>
  connection({ account_label: ACCOUNT, ...changes });
const moved = () => held({ other_app: true });
const stopping = () => held({ other_app: true, app_removed: true });
const ended = () =>
  held({ state: "app-unavailable", state_reason: "app-unavailable" });
const refused = () =>
  held({ state: "private-not-allowed", state_reason: "private-not-allowed" });

const button = (inside: Locator | Page, name: string | RegExp) =>
  inside.getByRole("button", { name, exact: true });
const window = (page: Page, name = "Sample Mail") =>
  page.getByRole("dialog", { name, exact: true });
const touches = (page: Page) =>
  page.evaluate(
    () => innerWidth < 768 || matchMedia("(pointer: coarse)").matches,
  );

async function load(page: Page) {
  await page.goto(CONNECTIONS);
  await expect(button(page, "Sample Mail")).toBeVisible();
}
/** A person's own connection, opened from the list. */
async function open(page: Page) {
  await load(page);
  await pressControl(page, button(page, "Sample Mail"));
  await expect(window(page)).toBeVisible();
  await settled(window(page));
  return window(page);
}

async function expectFits(shown: Locator, touch: boolean) {
  await settled(shown);
  await expectWholeTitle(shown);
  await expectUncoveredFocus(shown);
  for (const act of await shown.getByRole("button").all()) {
    await act.evaluate((part) => part.scrollIntoView({ block: "center" }));
    // As everywhere, the small buttons of a window are lower at a desk.
    await expectPressableTarget(act, touch ? 44 : 32);
    // Its words stay inside it.
    expect(await sideways(act)).toBeLessThanOrEqual(0);
  }
  expect(await sideways(shown)).toBeLessThanOrEqual(1);
}

for (const [width, height] of [...SIZES, [640, 400]] as const)
  for (const zh of [false, true])
    test(`@workspace-smoke the connections and their windows fit at ${width}x${height}, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      test.skip(isMobile !== width < 640, "The other kind of screen");
      test.slow();
      await page.setViewportSize({ width, height });
      const say = (en: string, cn: string) => (zh ? cn : en);
      const rows: [string, Partial<ServiceView>, string][] = [
        [
          "sample-mail",
          { personal: moved(), sign_in_state: "open" },
          say(
            "Works. Sign in again when it suits you",
            "可正常使用。方便时请重新登录",
          ),
        ],
        [
          "sample-calendar",
          { personal: ended(), sign_in_state: "ended" },
          say("Not available right now", "目前不可用"),
        ],
        [
          "sample-notes",
          { personal: refused(), sign_in_state: "open" },
          say("Private accounts are not allowed", "不允许使用私人账号"),
        ],
        [
          "sample-board",
          { personal: stopping(), sign_in_state: "open" },
          say("Stops soon. Sign in again", "即将停止。请重新登录"),
        ],
        [
          "sample-desk",
          { personal: stopping(), sign_in_state: "stopped" },
          say("Stops soon. Sign in again", "即将停止。请重新登录"),
        ],
        [
          "sample-crm",
          { sign_in_state: "stopped" },
          say("Not available right now", "目前不可用"),
        ],
      ];
      const services = rows.map(([id, changes]) =>
        adminService(id, 1, { ...changes, company: changes.personal ?? null }),
      );
      await connections(page, services, { zh });
      await page.goto(CONNECTIONS);
      await expect(button(page, "Sample Mail")).toBeVisible();
      const touch = await touches(page);
      if (width === 320)
        await page.addStyleTag({ content: "html{font-size:200%!important}" });
      for (const [place, [, , line]] of rows.entries()) {
        const { name } = services[place]!;
        const entry = button(page, name);
        await expect(entry).toContainText(line);
        await entry.press("Enter");
        await expect(window(page, name)).toBeVisible();
        await expectFits(window(page, name), touch);
        await page.keyboard.press("Escape");
        await expect(window(page, name)).toHaveCount(0);
        await expect(entry).toBeFocused();
      }
      await button(page, say("Company connections", "公司连接")).press("Enter");
      const list = listPage(page);
      await expect(list.getByRole("listitem").first()).toBeVisible();
      for (const [place, { name, company }] of services.entries()) {
        const row = lowRow(list, page, name);
        await expect(row).toContainText(rows[place]![2]);
        await expectLowRow(row, touch);
        if (!company) {
          await expect(row.getByRole("button")).toHaveCount(0);
          continue;
        }
        const details = button(row, say("Details: ", "详情：") + name);
        await details.press("Enter");
        await expectFits(window(page, name), touch);
        await page.keyboard.press("Escape");
        await expect(details).toBeFocused();
      }
      expect(await sideways(list)).toBeLessThanOrEqual(1);
    });

for (const [name, personal] of [
  ["Sign in again", moved()],
  ["Use a work account", refused()],
] as const)
  test(`@workspace-smoke ${name} says in its place that it did not work, and goes`, async ({
    page,
  }) => {
    const state = await connections(
      page,
      [memberService("sample-mail", { personal, sign_in_state: "open" })],
      { administrator: false },
    );
    const shown = await open(page);
    // Leaving the page is never what the focus is on by itself.
    await expect(button(shown, "Done")).toBeFocused();
    const act = shown
      .getByRole("button")
      .filter({ hasText: new RegExp(`^(${name}|Opening Sample Mail…)$`) });
    await act.evaluate((part) => part.scrollIntoView({ block: "center" }));
    const before = await act.boundingBox();
    let release!: () => void;
    const wait = new Promise<void>((resolve) => (release = resolve));
    state.onChange = async (route) => {
      await wait;
      await route.fulfill({
        status: 502,
        json: { reason: "sign-in-unreachable" },
      });
      return true;
    };
    await pressControl(page, act);
    await expect(act).toHaveText("Opening Sample Mail…");
    await expect(act).toBeFocused();
    await pressControl(page, act);
    release();
    await expect(shown.getByRole("alert")).toHaveText(LATER);
    await expect(act).toHaveText(name);
    await expect(act).toBeFocused();
    expect(state.calls).toHaveLength(1);
    expect(state.calls[0]).toMatchObject({
      path: "/api/connections/sample-mail/sign-in",
      body: { scope: "personal" },
    });
    // The same point presses it again.
    expect(await act.boundingBox()).toEqual(before);

    state.onChange = async (route) => {
      await route.abort();
      return true;
    };
    await pressControl(page, act);
    await expect(shown.getByRole("alert")).toHaveText(LOST);
    await expect(act).toBeFocused();
    expect(await act.boundingBox()).toEqual(before);

    // Back from the service with a private account: told, and at its row.
    await page.route(SERVICE, (route) =>
      route.fulfill({
        contentType: "text/html",
        body: `<a href="${new URL(CONNECTIONS + "&connection_return=1", page.url()).href}">Finish</a>`,
      }),
    );
    state.onChange = async (route) => {
      await route.fulfill({ json: { authorize_url: SERVICE } });
      return true;
    };
    await pressControl(page, act);
    await expect(page).toHaveURL(SERVICE);
    state.view = {
      ...state.view,
      returned: {
        service_id: "sample-mail",
        scope: "personal",
        outcome: "private-account",
        detail: null,
        account: "home@example.test",
      },
    };
    await page.getByRole("link", { name: "Finish" }).click();
    await expect(
      page.getByRole("status").filter({
        hasText: `${
          personal.state === "connected"
            ? "Nothing was changed. Sample Mail is still connected."
            : "Sample Mail was not connected."
        } home@example.test is a private Sample Suite account. Choose your work account, or ask an administrator to allow private ones.`,
      }),
    ).toBeVisible();
    await expect(button(page, "Sample Mail")).toBeFocused();
  });

for (const zh of [false, true])
  test(`whoever comes back is told, with and without Settings, at every size, Chinese ${zh}`, async ({
    page,
    baseURL,
  }) => {
    test.slow();
    const say = (en: string, cn: string) => (zh ? cn : en);
    // The first page that loads is in this language already.
    await page
      .context()
      .addCookies([
        { name: "locale", value: say("en-US", "zh-CN"), url: baseURL! },
      ]);
    await page.clock.install();
    const state = await connections(page, [], { zh });
    /** Comes back from the service, to the address that the server gives. */
    const comeBack = async (
      at: string,
      outcome?: string,
      changes: Partial<ServiceView> = { personal: moved() },
      scope: "personal" | "company" = "personal",
    ) => {
      state.view = answer(
        [adminService("sample-mail", 1, { ...changes, sign_in_state: "open" })],
        {
          returned: outcome
            ? {
                service_id: "sample-mail",
                scope,
                outcome,
                detail: null,
                account: "home@example.test",
              }
            : null,
        },
      );
      await page.goto(at + (outcome ? "1" : "invalid"));
    };
    const still = say(
      "Nothing was changed. Sample Mail is still connected.",
      "没有任何更改。Sample Mail 仍保持连接。",
    );
    const choose = say(
      "home@example.test is a private Sample Suite account. Choose a work account. Or allow private accounts: open Details at Sample Mail under Services.",
      "home@example.test 是私人 Sample Suite 账号。请选择工作账号，或允许私人账号：在“服务”中打开 Sample Mail 的“详情”。",
    );
    const toast = page.locator("[data-sonner-toast]");
    for (const [outcome, said] of [
      [
        undefined,
        say(
          "This sign-in could not be completed here, so nothing was changed. Try again.",
          "此次登录无法在此完成，未做任何更改。请重试。",
        ),
      ],
      [
        "connected",
        say(
          `Sample Mail is connected as ${ACCOUNT}.`,
          `Sample Mail 已以 ${ACCOUNT} 连接。`,
        ),
      ],
      ["declined", still],
      ["private-account", `${still} ${choose}`],
    ] as const) {
      await comeBack("/workspace?connection_return=", outcome);
      await expect(toast).toHaveText(said);
      await expect(page).toHaveURL(/\/workspace\/chats\/new$/);
      // The longest stands for the others.
      if (outcome !== "private-account") continue;
      // It would go after 6 seconds.
      await page.clock.pauseAt(
        await page.evaluate(() => new Date(Date.now() + 1000).toISOString()),
      );
      await atEverySize(page, async (touch) => {
        await settled(toast);
        await expect(toast.getByText(said, { exact: true })).toBeInViewport({
          ratio: 1,
        });
        expect(await sideways(toast)).toBeLessThanOrEqual(0);
        const close = await toast.getByRole("button").boundingBox();
        expect(
          Math.round(Math.min(close!.width, close!.height)),
        ).toBeGreaterThanOrEqual(touch ? 44 : 36);
      });
      await page.clock.resume();
    }

    await comeBack(CONNECTIONS + "&connection_return=", "private-account");
    const notice = page.getByRole("status").filter({ hasText: choose });
    await expect(notice).toHaveText(`${still} ${choose}`);
    await expect(button(page, "Sample Mail")).toBeFocused();
    const fits = async () => {
      await notice.scrollIntoViewIfNeeded();
      await expect(notice).toBeInViewport();
      expect(await sideways(notice)).toBeLessThanOrEqual(0);
    };
    await atEverySize(page, fits);

    await comeBack(
      CONNECTIONS + "&connection_return=",
      "private-account",
      { company: moved() },
      "company",
    );
    const again = button(
      listPage(page),
      say("Sign in again: Sample Mail", "重新登录：Sample Mail"),
    );
    await expect(again).toBeFocused();
    await atEverySize(page, async () => {
      await fits();
      await expectClearFrame(again);
      expect(await sideways(listPage(page))).toBeLessThanOrEqual(1);
    });
  });

test("@workspace-smoke signing in again goes from the window when it is stopped meanwhile, by keyboard", async ({
  page,
}) => {
  const state = await connections(
    page,
    [
      memberService("sample-mail", {
        personal: moved(),
        sign_in_state: "open",
      }),
    ],
    { administrator: false },
  );
  await load(page);
  await button(page, "Sample Mail").focus();
  await page.keyboard.press("Enter");
  const shown = window(page);
  await expect(button(shown, "Done")).toBeFocused();
  state.onChange = async (route) => {
    state.view = {
      ...state.view,
      services: [
        memberService("sample-mail", {
          personal: moved(),
          sign_in_state: "stopped",
        }),
      ],
    };
    await route.fulfill({ status: 409, json: { reason: "sign-in-stopped" } });
    return true;
  };
  const again = button(shown, "Sign in again");
  await again.focus();
  await page.keyboard.press("Space");
  await expect(again).toHaveCount(0);
  await expect(shown.getByRole("alert")).toHaveText(
    "Signing in to Sample Mail isn't available right now. Ask an administrator.",
  );
  await expect(button(shown, "Done")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(shown).toHaveCount(0);
  await expect(button(page, "Sample Mail")).toBeFocused();
  await expect(button(page, "Sample Mail")).toContainText(ACCOUNT);
});

test("@workspace-smoke connecting that is stopped meanwhile says so once, and the focus stays in the window", async ({
  page,
}) => {
  const state = await connections(
    page,
    [memberService("sample-mail", { sign_in_state: "open" })],
    { administrator: false },
  );
  const shown = await open(page);
  state.onChange = async (route) => {
    state.view = {
      ...state.view,
      services: [memberService("sample-mail", { sign_in_state: "stopped" })],
    };
    await route.fulfill({ status: 409, json: { reason: "sign-in-stopped" } });
    return true;
  };
  await pressControl(page, button(shown, "Connect"));
  await expect(button(shown, "Done")).toBeFocused();
  await expect(shown.getByText(STOPPED)).toHaveCount(1);
});

test("@workspace-smoke a check says what it found, and the focus stays in the window", async ({
  page,
}) => {
  const state = await connections(
    page,
    [memberService("sample-mail", { personal: held(), sign_in_state: "open" })],
    { administrator: false },
  );
  const shown = await open(page);
  state.onChange = async (route) => {
    await route.fulfill({
      json: { state: "connected", problem: "sign-in-unreachable" },
    });
    return true;
  };
  await pressControl(page, button(shown, "Check"));
  await expect(shown.getByRole("status")).toHaveText(
    "It does not work right now. Nothing needs to be done: it works again by itself.",
  );
  await expect(button(shown, "Check")).toBeEnabled();
  state.onChange = async (route) => {
    state.view = {
      ...state.view,
      services: [
        memberService("sample-mail", {
          personal: ended(),
          sign_in_state: "ended",
        }),
      ],
    };
    await route.fulfill({ json: { state: "app-unavailable", problem: null } });
    return true;
  };
  await pressControl(page, button(shown, "Check"));
  await expect(shown).toContainText(
    "Sample Mail isn't available right now, so nothing uses this connection. It is kept. Ask an administrator.",
  );
  await expect(button(shown, "Check")).toHaveCount(0);
  await expect(button(shown, "Reconnect")).toHaveCount(0);
  await expect(shown.locator(":focus")).toHaveCount(1);
});

test("@workspace-smoke the company's connection is signed in again after its question", async ({
  page,
}) => {
  const state = await connections(page, [
    adminService("sample-mail", 1, {
      company: moved(),
      sign_in_state: "open",
    }),
    adminService("sample-crm", 0, { sign_in_state: "ended" }),
  ]);
  await page.goto(CONNECTIONS);
  await expect(button(page, "Company connections")).toBeVisible();
  await pressControl(page, button(page, "Company connections"));
  const list = listPage(page);
  const again = button(list, "Sign in again: Sample Mail");
  await expect(lowRow(list, page, "Sample CRM")).toContainText(
    "Not available right now",
  );
  await expect(again).toBeVisible();
  await settled(list);
  await pressControl(page, again);
  const question = window(page, "Connect Sample Mail for the company?");
  await expect(question).toBeVisible();
  await settled(question);
  state.onChange = async (route) => {
    await route.fulfill({
      status: 502,
      json: { reason: "sign-in-unreachable" },
    });
    return true;
  };
  await pressControl(page, button(question, "Continue to Sample Mail"));
  // The old connection still works, which is no sign that this was done.
  await expect(question.getByRole("alert")).toContainText(LATER);
  await expect(button(question, "Cancel")).toBeEnabled();
  await pressControl(page, button(question, "Cancel"));
  await expect(question).toHaveCount(0);
  await expect(again).toBeFocused();

  // Its window has the same act, and the question leads back to it.
  const details = button(list, "Details: Sample Mail");
  await pressControl(page, details);
  const shown = window(page);
  await expect(shown).toBeVisible();
  await settled(shown);
  const inside = button(shown, "Sign in again");
  await pressControl(page, inside);
  await expect(question).toBeVisible();
  await settled(question);
  await pressControl(page, button(question, "Continue to Sample Mail"));
  await expect(question.getByRole("alert")).toContainText(LATER);
  await pressControl(page, button(question, "Cancel"));
  await expect(question).toHaveCount(0);
  await expect(inside).toBeFocused();
  await expect(shown.getByRole("alert")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(shown).toHaveCount(0);
  await expect(details).toBeFocused();

  await page.route(SERVICE, (route) =>
    route.fulfill({ contentType: "text/html", body: "Sign in" }),
  );
  state.onChange = async (route) => {
    await route.fulfill({ json: { authorize_url: SERVICE } });
    return true;
  };
  await again.press("Enter");
  await button(question, "Continue to Sample Mail").press("Enter");
  await expect(page).toHaveURL(SERVICE);
});

test("@workspace-smoke everybody else reads how the company's connection is", async ({
  page,
}) => {
  await connections(
    page,
    [
      memberService("sample-mail", {
        company: { state: "app-unavailable" },
        sign_in_state: "ended",
      }),
      memberService("sample-notes", {
        company: { state: "private-not-allowed" },
        sign_in_state: "open",
      }),
    ],
    { administrator: false },
  );
  await load(page);
  const section = page.getByRole("region", { name: "Company connections" });
  await expect(lowRowOf(section, "Sample Mail")).toContainText(
    "Not available right now",
  );
  await expect(lowRowOf(section, "Sample Notes")).toContainText(
    "Private accounts are not allowed",
  );
  await expect(section.getByRole("button")).toHaveCount(0);
});
const lowRowOf = (section: Locator, name: string) =>
  section.getByRole("listitem").filter({ hasText: name });

/** A conversation in which the person's connection was refused. */
async function chat(page: Page, service: ServiceView) {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Mail",
        messages: [
          { id: "ask", type: "human", content: "Any mail today?" },
          {
            id: "search",
            type: "ai",
            content: "",
            tool_calls: [{ id: "c1", name: "sample-mail_search", args: {} }],
          },
          {
            id: "refused",
            type: "tool",
            name: "sample-mail_search",
            tool_call_id: "c1",
            status: "error",
            content: "Not used.",
            artifact: {
              connection_card: {
                kind: "reconnect",
                service_id: "sample-mail",
                service_name: "Sample Mail",
                scope: "personal",
                owner_user_id: "default",
              },
            },
          },
          { id: "answer", type: "ai", content: "I could not look." },
        ],
      } as never,
    ],
  });
  const state = { service };
  await page.route(/\/api\/connections(?:\?|$)/, (route) =>
    route.fulfill({
      json: answer([state.service], { administrator: false }),
    }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(page.getByText("I could not look.")).toBeVisible();
  return state;
}
const broken = () =>
  held({ state: "needs-reconnect", state_reason: "client-replaced" });
const STOPPED =
  "Signing in to Sample Mail isn't available right now. Ask an administrator.";
const card = (page: Page) =>
  page.getByRole("heading", { name: "Sample Mail needs reconnecting" });

test("@workspace-smoke a chat has no card where reconnecting does not help", async ({
  page,
}) => {
  await chat(
    page,
    memberService("sample-mail", {
      personal: broken(),
      sign_in_state: "stopped",
    }),
  );
  const said = page.getByText(STOPPED, { exact: true });
  await expect(said).toBeVisible();
  // It is there from the start, and takes the focus from nobody.
  await expect(said).not.toBeFocused();
  await expect(card(page)).toHaveCount(0);
  await expect(button(page, "Reconnect")).toHaveCount(0);
});

test("@workspace-smoke a card whose sign-in is stopped meanwhile leaves its sentence and the focus", async ({
  page,
}) => {
  const state = await chat(
    page,
    memberService("sample-mail", { personal: broken(), sign_in_state: "open" }),
  );
  await expect(card(page)).toBeVisible();
  let stopped = false;
  await page.route("**/api/connections/sample-mail/sign-in", (route) => {
    if (stopped)
      state.service = memberService("sample-mail", {
        personal: broken(),
        sign_in_state: "stopped",
      });
    return route.fulfill({
      status: stopped ? 409 : 502,
      json: { reason: stopped ? "sign-in-stopped" : "sign-in-unreachable" },
    });
  });
  const reconnect = button(page, "Reconnect");
  await reconnect.scrollIntoViewIfNeeded();
  await pressControl(page, reconnect);
  await expect(
    page.getByRole("alert").filter({ hasText: LATER }),
  ).toBeVisible();
  await expect(reconnect).toBeFocused();
  await expect(reconnect).not.toHaveAttribute("aria-disabled");
  stopped = true;
  await reconnect.press("Enter");
  await expect(card(page)).toHaveCount(0);
  await expect(page.getByText(STOPPED, { exact: true })).toBeFocused();
});

for (const [width, height] of SIZES)
  test(`@workspace-smoke a synth's settings show a person's connections in low rows at ${width} px`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile !== width < 768, "The other kind of screen");
    await page.setViewportSize({ width, height });
    const state = await setupAgents(page, {
      instance: synth({ ...SHARED, sharing: "shared" }),
      role: "user",
    });
    state.feature.agent_instances!.connections = true;
    const base = "/api/agent-instances/" + state.instance.id;
    await page.route("**" + base + "/connections", (route) =>
      route.fulfill({ json: { connections: [] } }),
    );
    let granted = true;
    await page.route("**" + base + "/my-connections", (route) =>
      route.fulfill({
        json: {
          connections: (
            [
              ["sample-mail", "app-unavailable"],
              ["sample-notes", "private-not-allowed"],
              ["sample-crm", "connected"],
            ] as const
          ).map(([id, is]) => ({
            ...memberService(id),
            account_label: ACCOUNT,
            state: is,
            granted: id === "sample-mail" && granted,
            granted_at: null,
            limited: false,
          })),
        },
      }),
    );
    let answers = 0;
    let release!: () => void;
    const wait = new Promise<void>((resolve) => (release = resolve));
    await page.route("**" + base + "/my-connections/*", async (route) => {
      answers += 1;
      if (answers === 1) {
        await wait;
        return route.fulfill({ status: 409, json: { reason: "service-off" } });
      }
      granted = false;
      return route.abort();
    });
    await page.goto(
      `/workspace/instances?instance=${state.instance.id}&tab=settings&section=my-connections`,
    );
    const section = page.getByRole("region", { name: "Your connections" });
    await expect(section.getByRole("switch").first()).toBeVisible();
    // The page starts as an administrator's and is built again as a member's.
    await refreshAccount(page);
    await expect(
      page.getByRole("heading", { name: "Your connections" }),
    ).toBeFocused();
    await expect(section.getByRole("switch").first()).toBeVisible();
    if (width === 320)
      await page.addStyleTag({ content: "html{font-size:200%!important}" });
    const touch = await touches(page);
    for (const [name, line] of [
      ["Sample Mail", "Not available right now"],
      ["Sample Notes", "Private accounts are not allowed"],
      ["Sample CRM", "Connected"],
    ] as const) {
      const row = lowRow(section, page, name);
      await expect(row).toContainText(`${ACCOUNT} · ${line}`);
      await expectLowRow(row, touch);
    }
    expect(await sideways(section)).toBeLessThanOrEqual(1);

    const flip = section.getByRole("switch", { name: /Sample Mail$/ });
    await expect(flip).toBeChecked();
    await flip.evaluate((part) => part.scrollIntoView({ block: "center" }));
    await pressControl(page, flip);
    await expect(flip).toHaveAttribute("aria-disabled", "true");
    await expect(flip).toBeFocused();
    await pressControl(page, flip);
    release();
    await expect(section.getByRole("alert")).toContainText("switched off");
    expect(answers).toBe(1);
    await expect(flip).toBeChecked();
    await expect(flip).toBeFocused();
    // The answer is lost on its way, and the list says that it was done.
    // Chromium drops a key that follows a tap within milliseconds.
    if (isMobile) await pressControl(page, flip);
    else await flip.press("Space");
    await expect(flip).not.toBeChecked();
    await expect(section.getByRole("alert")).toHaveCount(0);
    await expect(flip).toBeFocused();
  });

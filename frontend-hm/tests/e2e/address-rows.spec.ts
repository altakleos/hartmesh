import {
  expect,
  test,
  type Locator,
  type Page,
  type Route,
} from "@playwright/test";

import { companyApps } from "./utils/company-apps";
import { listPage } from "./utils/connections";
import { expectPressableTarget, pressControl } from "./utils/pressable-target";
import { expectUncoveredFocus } from "./utils/uncovered-focus";
import { expectWholeTitle } from "./utils/whole-title";

// The longest walks take half a minute in WebKit on two processors.
test.describe.configure({ timeout: 90_000 });

/** 60 characters. */
const LONG = "conversations-of-the-workshop-warehouse-and-the-head-offices";
const HOST = "mcp.parts.example";

type Entry = Record<string, unknown>;
/** An entry as the server sends it, with every field it always has. */
const entry = (overrides: Entry = {}): Entry => ({
  enabled: true,
  type: "http",
  command: null,
  args: [],
  env: {},
  url: `https://${HOST}/mcp`,
  headers: { Authorization: "***" },
  oauth: null,
  agent_auth: false,
  user_auth: null,
  headers_from_context: null,
  description: "Orders and deliveries",
  routing: { mode: "off", priority: 0, keywords: [] },
  tools: {},
  tool_name_prefix: true,
  tool_call_timeout: null,
  session_init_timeout: 60,
  task_toolsets: [],
  ...overrides,
});

async function addressPage(
  page: Page,
  options: { zh?: boolean; servers?: Record<string, Entry> } = {},
) {
  const state = {
    servers: options.servers ?? { parts: entry() },
    writes: [] as string[],
    /** Answers the next check in place of the usual one. */
    onCheck: (route: Route): Promise<void> =>
      route.fulfill({ json: { status: "connected", tool_count: 3 } }),
  };
  await companyApps(page, {
    // The account the pages start with, so that reading it starts nothing anew.
    admin: true,
    zh: options.zh,
    features: {
      agent_instances: {
        enabled: true,
        execution: "ready",
        reason: null,
        connections: true,
      },
      customer_administration: { local_mcp_management: true },
    },
  });
  await page.route("**/api/connections", (route) =>
    route.fulfill({
      json: {
        administrator: true,
        sign_in: true,
        reason: null,
        return_address: null,
        returned: null,
        services: [],
        categories: [],
        catalogue: "ready",
      },
    }),
  );
  await page.route("**/api/mcp/config", (route) => {
    const request = route.request();
    if (request.method() === "GET")
      return route.fulfill({
        json: {
          mcp_servers: state.servers,
          given_agent_counts: Object.fromEntries(
            Object.keys(state.servers).map((name) => [name, 0]),
          ),
        },
      });
    const body = request.postDataJSON() as {
      server_name: string;
      enabled: boolean;
    };
    state.writes.push(`${request.method()} ${body.server_name}`);
    state.servers = {
      ...state.servers,
      [body.server_name]: {
        ...state.servers[body.server_name],
        enabled: body.enabled,
      },
    };
    return route.fulfill({ json: { mcp_servers: state.servers } });
  });
  await page.route("**/api/mcp/config/servers/*", (route) => {
    const name = new URL(route.request().url()).pathname.split("/").at(-1)!;
    state.writes.push(`${route.request().method()} ${name}`);
    state.servers = Object.fromEntries(
      Object.entries(state.servers).filter(([key]) => key !== name),
    );
    return route.fulfill({ json: { mcp_servers: state.servers } });
  });
  await page.route("**/api/mcp/config/servers/*/check", (route) =>
    state.onCheck(route),
  );
  await page.goto("/workspace/chats/new?settings=tools");
  const open = page.getByRole("button", {
    name: options.zh ? "按地址添加" : "Add by address",
    exact: true,
  });
  await open.scrollIntoViewIfNeeded();
  await pressControl(page, open);
  await expect(row(page, Object.keys(state.servers)[0]!)).toBeVisible();
  await settled(page);
  return state;
}

const list = listPage;
const row = (page: Page, name: string) =>
  list(page)
    .getByRole("listitem")
    .filter({
      has: page.locator("bdi", { hasText: new RegExp(`^${name}$`) }),
    });
/** Scrolls a control out from under the title that stays in view. */
const clear = (control: Locator) =>
  control.evaluate((element) => element.scrollIntoView({ block: "center" }));
/** An opening or closing window has come to rest. */
const settled = (page: Page) =>
  page.evaluate(() =>
    Promise.all(
      document
        .getAnimations()
        .filter(
          (animation) =>
            animation.effect?.getComputedTiming().endTime !== Infinity,
        )
        .map((animation) => animation.finished.catch(() => undefined)),
    ).then(() => undefined),
  );
const sideways = (page: Page) =>
  page.evaluate(() =>
    Math.max(
      document.documentElement.scrollWidth - innerWidth,
      ...[
        ...document.querySelectorAll(
          '[role="dialog"], [role="dialog"] :is(section, ul, li, form)',
        ),
      ].map((element) => element.scrollWidth - element.clientWidth),
    ),
  );

for (const [width, height] of [
  [320, 568],
  [360, 640],
  [768, 1024],
  [1280, 800],
] as const)
  for (const zh of [false, true])
    test(`@workspace-smoke entries hold their form at ${width} px, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      test.skip(isMobile !== width < 768, "The other kind of screen");
      await page.setViewportSize({ width, height });
      const state = await addressPage(page, {
        zh,
        servers: {
          [LONG]: entry({
            url: "https://connections.of-the-workshop-and-warehouse.example/mcp",
          }),
          local: entry({ type: "stdio", command: "uvx", url: null }),
          off: entry({ enabled: false }),
        },
      });
      state.onCheck = (route) =>
        route.fulfill({ json: { status: "failed", reason: "refused" } });
      const touch = await page.evaluate(
        () => innerWidth < 768 || matchMedia("(pointer: coarse)").matches,
      );
      const check = row(page, LONG).getByRole("button").first();
      await check.scrollIntoViewIfNeeded();
      await pressControl(page, check);
      await expect(row(page, LONG).getByRole("status")).toContainText(
        zh ? "连接遭到拒绝" : "The connection was refused.",
      );
      for (const large of [false, true]) {
        if (large)
          await page.addStyleTag({
            content: "html{font-size:200%!important}",
          });
        for (const name of [LONG, "local", "off"]) {
          const item = row(page, name);
          const parts = await item.evaluate((element) => {
            const at = (part: Element) => {
              const { left, right, top, bottom } = part.getBoundingClientRect();
              return { left, right, middle: (top + bottom) / 2 };
            };
            const line = element.firstElementChild!;
            const words = line.children[1]!;
            return {
              edge: at(element),
              picture: at(line.querySelector('[data-theme-part="tile"]')!),
              words: at(words),
              name: at(words.querySelector("bdi")!),
              flip: at(element.querySelector('[role="switch"]')!),
              texts: [
                ...words.querySelectorAll("bdi, div > span, span > button"),
                ...element.querySelectorAll(":scope > p"),
              ].map(at),
            };
          });
          // Where the links stand on a line of their own, it is below the host.
          const [host, ...links] = await item.evaluate((element) => {
            const words = element.firstElementChild!.children[1]!;
            return [
              ...words.querySelectorAll("div > span:first-child, button"),
            ].map((part) => {
              const range = document.createRange();
              range.selectNodeContents(part);
              const { left, right, top, bottom } =
                range.getBoundingClientRect();
              return { left, right, top, bottom };
            });
          });
          for (const link of links)
            if (link.left < host!.right)
              expect(link.top).toBeGreaterThanOrEqual(host!.bottom - 0.5);
          for (const part of [parts.picture, parts.flip])
            expect(Math.abs(part.middle - parts.words.middle)).toBeLessThan(2);
          for (const part of parts.texts) {
            // The picture column stays empty below it, and all text fits.
            expect(part.left).toBeGreaterThanOrEqual(parts.name.left - 1);
            expect(part.right).toBeLessThanOrEqual(parts.edge.right + 1);
          }
          for (const link of await item.getByRole("button").all()) {
            await clear(link);
            await expectPressableTarget(link, touch ? 44 : 24);
          }
          await clear(item.getByRole("switch"));
          await expectPressableTarget(
            item.getByRole("switch"),
            touch ? 44 : 36,
          );
        }
        await expectPressableTarget(
          list(page).getByRole("button", {
            name: zh ? "添加连接" : "Add connection",
          }),
          touch ? 44 : 24,
        );
        expect(await sideways(page)).toBeLessThanOrEqual(1);
      }
      // The windows behind the row, with the same large text.
      const setup = row(page, LONG).getByRole("button").last();
      await clear(setup);
      await settled(page);
      await pressControl(page, setup);
      const form = page.getByRole("dialog", {
        name: `${zh ? "设置" : "Set up"} ${LONG}`,
      });
      const remove = form.getByRole("button", {
        name: zh ? "移除此连接" : "Remove this connection",
      });
      await expect(remove).toBeVisible();
      await settled(page);
      await expectUncoveredFocus(form);
      await expectWholeTitle(form);
      await expectPressableTarget(remove, touch ? 44 : 24);
      expect(await sideways(page)).toBeLessThanOrEqual(1);
      const cancel = form.getByRole("button", { name: zh ? "取消" : "Cancel" });
      await cancel.scrollIntoViewIfNeeded();
      await pressControl(page, cancel);
      await expect(form).toHaveCount(0);
      await settled(page);
      const flip = row(page, LONG).getByRole("switch");
      await clear(flip);
      await pressControl(page, flip);
      const question = page.getByRole("dialog", {
        name: zh ? `关闭 ${LONG}？` : `Switch ${LONG} off?`,
      });
      await expect(question).toBeVisible();
      await settled(page);
      await expectUncoveredFocus(question);
      await expectWholeTitle(question);
      for (const act of await question.getByRole("button").all())
        await expectPressableTarget(act, touch ? 44 : 24);
      expect(await sideways(page)).toBeLessThanOrEqual(1);
    });

test("@workspace-smoke a check leaves the switch in its place and the focus on its link", async ({
  page,
}) => {
  const state = await addressPage(page, {
    servers: { parts: entry({ url: "https://p.example/mcp" }) },
  });
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  state.onCheck = async (route) => {
    await held;
    await route.fulfill({ json: { status: "connected", tool_count: 3 } });
  };
  const check = row(page, "parts").getByRole("button", {
    name: "Check: parts",
  });
  const flip = row(page, "parts").getByRole("switch");
  const before = await flip.boundingBox();
  await check.focus();
  await page.keyboard.press("Enter");
  await expect(row(page, "parts")).toContainText("Checking the connection…");
  expect(await flip.boundingBox()).toEqual(before);
  await expect(check).toBeFocused();
  release();
  await expect(row(page, "parts")).toContainText("Connected. 3 tools.");
  expect(await flip.boundingBox()).toEqual(before);
  await expect(check).toBeFocused();
});

test("@workspace-smoke the keyboard goes through a row, its question and its removal", async ({
  page,
  browserName,
}) => {
  const state = await addressPage(page);
  const check = row(page, "parts").getByRole("button", {
    name: "Check: parts",
  });
  const setup = row(page, "parts").getByRole("button", {
    name: "Change setup: parts",
  });
  const flip = row(page, "parts").getByRole("switch", {
    name: "Switch parts on for the company",
  });
  // Safari leaves buttons out of the Tab order unless its reader asks for them.
  const next = browserName === "webkit" ? "Alt+Tab" : "Tab";
  await check.focus();
  await page.keyboard.press(next);
  await expect(setup).toBeFocused();
  await page.keyboard.press(next);
  await expect(flip).toBeFocused();
  await page.keyboard.press("Space");
  const question = page.getByRole("dialog", { name: "Switch parts off?" });
  await expect(question.getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(question).toHaveCount(0);
  await expect(flip).toBeFocused();
  expect(state.writes).toEqual([]);

  // Confirmed, the page stays as the list, with the switch off and in hand.
  await page.keyboard.press("Space");
  await question.getByRole("button", { name: "Switch off" }).focus();
  await page.keyboard.press("Enter");
  await expect(question).toHaveCount(0);
  await expect(flip).not.toBeChecked();
  await expect(row(page, "parts")).toBeVisible();
  await expect(flip).toBeFocused();
  expect(state.writes).toHaveLength(1);

  await setup.focus();
  await page.keyboard.press("Enter");
  const form = page.getByRole("dialog", { name: "Set up parts" });
  const remove = form.getByRole("button", { name: "Remove this connection" });
  await expect(remove).toBeVisible();
  await remove.focus();
  await page.keyboard.press("Enter");
  const last = page.getByRole("dialog", { name: "Remove MCP server" });
  await expect(last).toBeVisible();
  // One step back leads to the form, and the next one to the row.
  await page.keyboard.press("Escape");
  await expect(last).toHaveCount(0);
  await expect(remove).toBeFocused();
  await page.keyboard.press("Enter");
  await last.getByRole("button", { name: "Delete" }).focus();
  await page.keyboard.press("Enter");
  await expect(form).toHaveCount(0);
  await expect(list(page)).toContainText("Nothing has been added by address.");
  await expect(
    list(page).getByRole("button", { name: "Add connection" }),
  ).toBeFocused();
  expect(state.writes).toEqual(["PATCH parts", "DELETE parts"]);
});

for (const [what, title] of [
  ["a question", "Switch parts off?"],
  ["a setup", "Set up parts"],
] as const)
  test(`@workspace-smoke ${what} opened again after Back and Forward closes on one Back`, async ({
    page,
  }) => {
    await addressPage(page);
    const opener =
      what === "a question"
        ? row(page, "parts").getByRole("switch", {
            name: "Switch parts on for the company",
          })
        : row(page, "parts").getByRole("button", {
            name: "Change setup: parts",
          });
    const window = page.getByRole("dialog", { name: title });
    await opener.press("Enter");
    await expect(window).toBeVisible();
    await page.goBack();
    await expect(window).toHaveCount(0);
    await page.goForward();
    await expect(window).toHaveCount(0);
    await opener.press("Enter");
    await expect(window).toBeVisible();
    await page.goBack();
    await expect(window).toHaveCount(0);
    await expect(list(page)).toBeVisible();
  });

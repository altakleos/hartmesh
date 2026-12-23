import { expect as shared, test, type Page } from "@playwright/test";

import {
  adminService,
  connection,
  memberService,
} from "../fixtures/connection-rows";

import { connections, CONNECTIONS, listPage } from "./utils/connections";
import { sideways } from "./utils/low-rows";
import { pressControl } from "./utils/pressable-target";
import {
  openSettingsFromMenu,
  openSettingsSection,
} from "./utils/settings-menu";

// The longest walks take over 20 seconds in WebKit on two processors.
test.describe.configure({ timeout: 60_000 });
// A page loaded from its address takes up to 5 seconds there.
const expect = shared.configure({ timeout: 15_000 });

const PAGES = [
  ["services", "Services", "服务"],
  ["company", "Company connections", "公司连接"],
  ["address", "Add by address", "按地址添加"],
] as const;

async function start(page: Page, zh = false) {
  return connections(
    page,
    [adminService("sample-mail", 1, { company: connection() })],
    { zh },
  );
}

const row = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });
const heading = (page: Page, name: string) =>
  page.getByRole("heading", { name, exact: true });
const back = (page: Page) =>
  page.getByRole("button", {
    name: /^(?:Back to Settings|返回设置)$/,
  });

/** Loads the page and waits for its rows, for longer than a press does. */
async function openPage(page: Page) {
  await page.goto(CONNECTIONS);
  await expect(row(page, "Services")).toBeVisible();
}

test("@workspace-smoke Back, Escape and Forward take one step each", async ({
  page,
  isMobile,
}) => {
  await start(page);
  await openPage(page);
  for (const [id, name] of PAGES) {
    for (const leave of [
      () => back(page).press("Enter"),
      () => page.keyboard.press("Escape"),
      () => page.goBack(),
    ]) {
      await pressControl(page, row(page, name));
      await expect(heading(page, name)).toBeFocused();
      await expect(page).toHaveURL(new RegExp(`connections_page=${id}$`));
      await leave();
      await expect(listPage(page)).toHaveCount(0);
      await expect(row(page, name)).toBeFocused();
      await expect(page).toHaveURL(/settings=connections$/);
    }
    await page.goForward();
    await expect(listPage(page)).toBeVisible();
    await page.goBack();
    await expect(listPage(page)).toHaveCount(0);
  }
  // From Connections as before: a phone has the sections in between.
  await page.keyboard.press("Escape");
  if (isMobile) await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

for (const [id, name, chinese] of PAGES)
  test(`@workspace-smoke ${name} is shown again from its address and after a reload`, async ({
    page,
  }) => {
    await start(page, true);
    await page.goto(`${CONNECTIONS}&connections_page=${id}`);
    await expect(listPage(page)).toBeVisible();
    await expect(heading(page, chinese)).toBeFocused();
    await page.reload();
    await expect(listPage(page)).toBeVisible();
    await expect(heading(page, chinese)).toBeFocused();
    await back(page).press("Enter");
    await expect(row(page, chinese)).toBeVisible();
    await expect(page).toHaveURL(/settings=connections$/);
  });

for (const [width, height] of [
  [320, 568],
  [360, 640],
  [768, 1024],
  [1280, 800],
] as const)
  for (const zh of [false, true])
    test(`@workspace-smoke each page holds its title and large text at ${width} px, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      test.skip(isMobile !== width < 768, "The other kind of screen");
      await page.setViewportSize({ width, height });
      await start(page, zh);
      for (const [id, english, chinese] of PAGES) {
        const name = zh ? chinese : english;
        await page.goto(`${CONNECTIONS}&connections_page=${id}`);
        await expect(listPage(page)).toBeVisible();
        // Beside the page, where there is room, its section stays marked.
        if (width >= 768)
          await expect(
            page
              .getByRole("navigation", {
                name: zh ? "设置分类" : "Sections of Settings",
              })
              .getByRole("button", {
                name: zh ? "连接" : "Connections",
                exact: true,
              }),
          ).toHaveAttribute("aria-current", "page");
        await page.addStyleTag({ content: "html{font-size:200%!important}" });
        const title = heading(page, name);
        expect(
          await title.evaluate(
            (element) => element.scrollWidth - element.clientWidth,
          ),
        ).toBeLessThanOrEqual(1);
        await expect(title).toBeInViewport({ ratio: 1 });
        await expect(
          row(page, zh ? "返回设置" : "Back to Settings"),
        ).toBeInViewport({ ratio: 1 });
        await expect(row(page, zh ? "关闭" : "Close")).toBeInViewport({
          ratio: 1,
        });
        expect(await sideways(listPage(page))).toBeLessThanOrEqual(1);
        // A word is broken only where no line of the title would hold it.
        expect(
          await title.evaluate((element) => {
            const text = element.firstChild!;
            const canvas = document.createElement("canvas").getContext("2d")!;
            canvas.font = getComputedStyle(element).font;
            return [...text.textContent!.matchAll(/\S+/g)]
              .filter((word) => {
                const range = document.createRange();
                range.setStart(text, word.index);
                range.setEnd(text, word.index + word[0].length);
                return (
                  range.getClientRects().length > 1 &&
                  canvas.measureText(word[0]).width <= element.clientWidth
                );
              })
              .map((word) => word[0]);
          }),
        ).toEqual([]);
      }
    });

test("@workspace-smoke the dot at the name leads to the company's broken connection", async ({
  page,
  isMobile,
}) => {
  await connections(page, [
    adminService("sample-mail", 1, {
      company: connection({
        state: "needs-reconnect",
        state_reason: "token-refused",
      }),
    }),
  ]);
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: false },
        connection_sign_in: {
          enabled: true,
          reason: null,
          attention: 1,
          attention_services: ["Sample Mail"],
        },
      },
    }),
  );
  await page.goto("/workspace/chats/new");
  const sidebar = page.locator("[data-sidebar='trigger']:visible").first();
  if (isMobile) await pressControl(page, sidebar);
  const name = page.getByRole("button", { name: /Settings and more/ });
  await expect(name.locator("[data-mark='attention']")).toBeVisible();
  await pressControl(page, name);
  await pressControl(
    page,
    page.getByRole("button", { name: /^Settings\s+To check: Sample Mail$/ }),
  );
  const section = page
    .getByRole("navigation", { name: "Sections of Settings" })
    .getByRole("button", { name: "Connections", exact: true });
  const warn = /(?:^| )text-warn(?: |$)/;
  await expect(
    section.getByText("To check: Sample Mail", { exact: true }),
  ).toHaveClass(warn);
  await pressControl(page, section);
  const entry = row(page, "Company connections");
  await expect(
    entry.getByText("1 needs reconnecting", { exact: true }),
  ).toHaveClass(warn);
  await pressControl(page, entry);
  await expect(listPage(page)).toContainText("Needs reconnecting");
  await expect(row(page, "Reconnect: Sample Mail")).toBeVisible();
});

test("@workspace-smoke Back while the list still loads ends on the pressed row", async ({
  page,
}) => {
  await start(page);
  let answer!: () => void;
  const held = new Promise<void>((resolve) => (answer = resolve));
  await page.route("**/api/connections", async (route) => {
    await held;
    await route.fallback();
  });
  await page.goto(`${CONNECTIONS}&connections_page=company`);
  await back(page).press("Enter");
  await expect(listPage(page)).toHaveCount(0);
  await expect(heading(page, "Connections")).toBeFocused();
  answer();
  await expect(row(page, "Company connections")).toBeFocused();
});

test("@workspace-smoke the focus stays on the section pressed to leave a page", async ({
  page,
  isMobile,
}) => {
  test.skip(isMobile, "The sections stand beside a page at a desk only");
  await start(page);
  await openPage(page);
  await pressControl(page, row(page, "Services"));
  const section = page
    .getByRole("navigation", { name: "Sections of Settings" })
    .getByRole("button", { name: "Connections" });
  await section.press("Enter");
  await expect(listPage(page)).toHaveCount(0);
  await expect(row(page, "Services")).toBeVisible();
  await expect(section).toBeFocused();
});

test("@workspace-smoke whoever loses the role on a page keeps the focus in Settings", async ({
  page,
  isMobile,
}) => {
  const state = await start(page);
  await openPage(page);
  await pressControl(page, row(page, "Company connections"));
  await expect(listPage(page).getByRole("listitem").first()).toBeVisible();
  state.view = { ...state.view, administrator: false, services: [] };
  await page.evaluate(() =>
    window.dispatchEvent(new Event("visibilitychange")),
  );
  await expect(listPage(page)).toHaveCount(0);
  await expect(
    isMobile
      ? heading(page, "Connections")
      : page
          .getByRole("navigation", { name: "Sections of Settings" })
          .getByRole("button", { name: "Connections" }),
  ).toBeFocused();
});

test("@workspace-smoke what came of an act is scrolled to above a long list", async ({
  page,
}) => {
  const services = [
    "sample-board",
    "sample-calendar",
    "sample-crm",
    "sample-desk",
    "sample-notes",
    "sample-pay",
  ].map((id) => adminService(id, 0));
  const last = adminService("sample-reach", 1, {
    name: "Sample Zone",
    company: connection({ method: "key" }),
  });
  const state = await connections(page, [...services, last]);
  state.onChange = async (route) => {
    last.company = null;
    await route.fulfill({ json: { revoked: null } });
    return true;
  };
  await page.setViewportSize({
    width: page.viewportSize()!.width,
    height: 420,
  });
  await page.goto(`${CONNECTIONS}&connections_page=company`);
  const details = row(page, "Details: Sample Zone");
  await details.scrollIntoViewIfNeeded();
  await pressControl(page, details);
  await page
    .getByRole("button", { name: "Disconnect", exact: true })
    .press("Enter");
  await page
    .getByRole("dialog", { name: "Disconnect Sample Zone?" })
    .getByRole("button", { name: "Disconnect" })
    .press("Enter");
  await expect(
    listPage(page).getByRole("status").filter({ hasText: "Sample Zone" }),
  ).toBeInViewport({ ratio: 1 });
});

for (const [name, opener, window] of [
  ["Company connections", "Details: Sample Mail", null],
  ["Company connections", "Details: Sample Mail", "Sample Mail"],
  ["Add by address", "Add connection", null],
  ["Add by address", "Add connection", "Add connection"],
  ["Services", "Change setup: Sample Mail", /^Set up/],
] as const)
  test(`@workspace-smoke the account's role is taken away on ${name}, ${window ? "a window" : "the page"} open`, async ({
    page,
    isMobile,
  }) => {
    const state = await start(page);
    // A failure here would ask who is signed in, and the event below with it.
    await page.route("**/api/memory", (route) =>
      route.fulfill({
        json: {
          version: "1",
          lastUpdated: "",
          user: {},
          history: {},
          facts: [],
        },
      }),
    );
    await page.goto("/workspace/chats/new");
    await openSettingsFromMenu(page);
    await openSettingsSection(page, "Connections");
    await pressControl(page, row(page, name));
    await expect(row(page, opener)).toBeVisible();
    if (window) {
      await pressControl(page, row(page, opener));
      await expect(
        page.getByRole("dialog", { name: window, exact: true }),
      ).toBeVisible();
    }
    const me = await page.evaluate(
      async () => (await (await fetch("/api/v1/auth/me")).json()) as object,
    );
    state.view = {
      ...state.view,
      administrator: false,
      services: [memberService("sample-mail")],
    };
    await page.route("**/api/v1/auth/me", (route) =>
      route.fulfill({ json: { ...me, system_role: "user" } }),
    );
    await page.evaluate(() =>
      document.dispatchEvent(new Event("visibilitychange")),
    );
    await expect(page).toHaveURL(/settings=connections$/);
    await expect(listPage(page)).toHaveCount(0);
    await expect(page.getByRole("dialog")).toHaveCount(1);
    // What a member has instead is there, so that nothing is still to come.
    await expect(
      page.getByRole("dialog").getByText("Sample Mail").first(),
    ).toBeVisible();
    await expect(row(page, name)).toHaveCount(0);
    // One Back is one step: no entry of the page is left behind.
    await page.goBack();
    if (isMobile) {
      await expect(
        page.getByRole("navigation", { name: "Sections of Settings" }),
      ).toBeVisible();
      await expect(page).toHaveURL(/settings=list$/);
      await page.goBack();
    }
    await expect(page.getByRole("dialog")).toHaveCount(0);
  });

test("@workspace-smoke a double press on a section leaves a page once", async ({
  page,
  isMobile,
}) => {
  test.skip(isMobile, "The sections stand beside a page at a desk only");
  await start(page);
  await page.goto("/workspace/chats/new");
  await openSettingsFromMenu(page);
  await openSettingsSection(page, "Connections");
  await pressControl(page, row(page, "Company connections"));
  await expect(listPage(page)).toBeVisible();
  const sections = page.getByRole("navigation", {
    name: "Sections of Settings",
  });
  await sections.getByRole("button", { name: "Appearance" }).dblclick();
  await expect(page).toHaveURL(/settings=appearance$/);
  // Long enough for a second step back to have closed Settings.
  await page.waitForTimeout(500);
  await expect(page.getByRole("dialog")).toHaveCount(1);
  await expect(page).toHaveURL(/settings=appearance$/);
});

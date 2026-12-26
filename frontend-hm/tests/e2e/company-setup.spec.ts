import { expect, test, type Page } from "@playwright/test";

import type { ServiceView } from "../../src/core/connections/types";
import { refreshAccount } from "../e2e-real-backend/utils/compose-agents";
import { adminService, answer, connection } from "../fixtures/connection-rows";

import { mockLangGraphAPI } from "./utils/mock-api";

const ADDRESS = "/workspace/setup";
const TITLE = "Set up HartMesh for your company";

const tool = (id: string, connected = false) =>
  adminService(
    id,
    0,
    connected ? { company: connection() } : { status: "off", company: null },
  );

async function open(
  page: Page,
  {
    services = [] as ServiceView[],
    seats = { allowed: 10, in_use: 1 } as {
      allowed: number;
      in_use: number;
    } | null,
    telegram = null as Record<string, unknown> | null,
    support = "https://support.example.test" as string | null,
    away = false,
    until = "load" as "load" | "commit",
  } = {},
) {
  const state = { away };
  mockLangGraphAPI(page, {
    threads: [],
    features: {
      firstPage: true,
      seats: seats ?? undefined,
      telegram,
      branding: {
        provider: { display_name: "Sample IT", support_url: support },
      },
    },
  });
  await page.route("**/api/connections", (route) =>
    route.fulfill({ json: answer(services) }),
  );
  await page.route("**/api/first-page/company**", async (route) => {
    const method = route.request().method();
    if (method === "PUT") state.away = true;
    else if (method === "DELETE") state.away = false;
    else {
      await route.fulfill({
        json: { away: state.away, people: seats?.in_use ?? 1 },
      });
      return;
    }
    await route.fulfill({ status: 204 });
  });
  await page.goto(ADDRESS, { waitUntil: until });
  return state;
}

const row = (page: Page, name: string) =>
  page.getByRole("main").getByRole("button", { name: new RegExp(name) });
/** Help leads away, so it is a link. */
const help = (page: Page) =>
  page.getByRole("main").getByRole("link", { name: /^Help, and what/ });

test("says what is offered while nothing is done", async ({ page }) => {
  const services = ["sample-mail", "sample-pay", "sample-notes"].map((id) =>
    tool(id),
  );
  await open(page, {
    services,
    telegram: { enabled: true, bots: "unavailable", reason: "off" },
  });
  await expect(page.getByRole("heading", { name: TITLE })).toBeVisible();
  await expect(row(page, "Connect your company's tools")).toContainText(
    `${services[0]!.name}, ${services[1]!.name} and 1 more. Nothing is connected yet.`,
  );
  await expect(row(page, "Add your people")).toContainText(
    "Only you so far. 9 more can have an account.",
  );
  await expect(row(page, "Use it in Telegram")).toContainText(
    "Nothing is switched on yet",
  );
  await expect(help(page)).toContainText(
    "Sample IT runs HartMesh for your company",
  );
  await expect(
    page.getByRole("button", { name: "Put this page away" }),
  ).toBeVisible();
  await expect(page.getByText("Everything here is in use.")).toHaveCount(0);
});

test("is complete, hidden and restored", async ({ page }) => {
  const services = [tool("sample-mail", true)];
  const state = await open(page, {
    services,
    seats: { allowed: 10, in_use: 2 },
    telegram: { enabled: true, bots: "ready" },
  });
  await expect(row(page, "Connect your company's tools")).toContainText(
    `${services[0]!.name} is connected.`,
  );
  await expect(row(page, "Add your people")).toContainText(
    "2 people · 8 seats free",
  );
  await expect(row(page, "Use it in Telegram")).toContainText("Telegram is on");
  await expect(page.getByText("Everything here is in use.")).toBeVisible();
  const entry = page.getByRole("link", { name: "Set up HartMesh" });
  await expect(entry).toBeVisible();

  await page.getByRole("button", { name: "Put this page away" }).click();
  await expect(page.getByText("The page is put away.")).toBeVisible();
  await expect(entry).toHaveCount(0);
  expect(state.away).toBe(true);

  await page.getByRole("button", { name: "Bring it back" }).click();
  await expect(entry).toBeVisible();
  expect(state.away).toBe(false);
});

test("leaves out what is not offered, and says where all seats are taken", async ({
  page,
}) => {
  await open(page, { seats: { allowed: 3, in_use: 3 }, support: null });
  await expect(row(page, "Add your people")).toContainText(
    "All 3 seats are in use",
  );
  await expect(row(page, "Connect your company's tools")).toHaveCount(0);
  await expect(row(page, "Use it in")).toHaveCount(0);
  await expect(help(page)).toHaveCount(0);
});

test("a row leads to its page, and Back leads here", async ({ page }) => {
  await open(page, { services: [tool("sample-mail")] });
  await row(page, "Connect your company's tools").click();
  await expect(page).toHaveURL(/connections_page=company/);
  await page.goBack();
  await expect(page).toHaveURL(/\/workspace\/setup$/);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: TITLE })).toBeVisible();
});

test("tells a colleague nothing of the company", async ({ page }) => {
  await open(page);
  // Shown first: by then the page listens for a changed account.
  await expect(page.getByRole("heading", { name: TITLE })).toBeVisible();
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      json: {
        id: "default",
        email: "default@test.local",
        system_role: "user",
        needs_setup: false,
      },
    }),
  );
  await refreshAccount(page);
  await expect(page).toHaveURL(/\/workspace\/chats\/new/);
  await expect(page.getByText(TITLE)).toHaveCount(0);
});

test("fits 320 pixels and works by keyboard @phone", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await open(page, { services: [tool("sample-mail")] });
  await expect(page.getByRole("heading", { name: TITLE })).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  const tools = row(page, "Connect your company's tools");
  await tools.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.getByRole("button", { name: "Back" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(tools).toBeFocused();
  const away = page.getByRole("button", { name: "Put this page away" });
  await away.scrollIntoViewIfNeeded();
  await expect(away).toBeInViewport();
});

test("claims nothing while an answer is missing", async ({ page }) => {
  let answers = false;
  await open(page, { seats: { allowed: 10, in_use: 2 } });
  await page.route("**/api/connections", (route) =>
    answers
      ? route.fulfill({ json: answer([tool("sample-mail", true)]) })
      : route.fulfill({ status: 500, json: {} }),
  );
  await page.reload();
  const tools = row(page, "Connect your company's tools");
  await expect(tools).toContainText("This couldn't be checked.");
  await expect(page.getByText("Everything here is in use.")).toHaveCount(0);
  answers = true;
  await tools.click();
  await page.goBack();
  await expect(tools).toContainText("is connected.");
  await expect(page.getByText("Everything here is in use.")).toBeVisible();
});

test("counts again after Settings, also without seats", async ({ page }) => {
  let people = 1;
  // No seats are counted where storage is off.
  await open(page, { seats: null });
  await page.route("**/api/first-page/company", (route) =>
    route.fulfill({ json: { away: false, people } }),
  );
  await page.reload();
  const adding = row(page, "Add your people");
  await expect(adding).toContainText("Only you so far.");
  await adding.click();
  await expect(page.getByRole("dialog")).toBeVisible();
  people = 2;
  await page.goBack();
  await expect(adding).toContainText("2 people");
});

test("offers to try again when its own answer fails", async ({ page }) => {
  let answers = false;
  await open(page);
  await page.route("**/api/first-page/company", (route) =>
    answers
      ? route.fulfill({ json: { away: false, people: 1 } })
      : route.fulfill({ status: 500, json: {} }),
  );
  await page.reload();
  const again = page.getByRole("button", { name: "Try again" });
  await expect(again).toBeVisible({ timeout: 20_000 });
  answers = true;
  await again.click();
  await expect(row(page, "Add your people")).toBeVisible();
});

test("says which connection needs to be connected again", async ({ page }) => {
  const stale = adminService("sample-mail", 0, {
    company: connection({ state: "needs-reconnect" }),
  });
  await open(page, { services: [stale] });
  await expect(row(page, "Connect your company's tools")).toContainText(
    `${stale.name} needs to be connected again.`,
  );
});

test("the keyboard stays with putting away and bringing back", async ({
  page,
}) => {
  await open(page, { services: [tool("sample-mail")] });
  const away = page.getByRole("button", { name: "Put this page away" });
  const back = page.getByRole("button", { name: "Bring it back" });
  await away.focus();
  await page.keyboard.press("Enter");
  await expect(back).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(away).toBeFocused();
});

test("breaks no word on a small phone with large text @phone", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await open(page, {
    services: [tool("sample-mail", true)],
    telegram: { enabled: true, bots: "ready" },
  });
  await expect(row(page, "Add your people")).toBeVisible();
  await page.addStyleTag({ content: "html { font-size: 200% }" });
  const broken = () =>
    page.getByRole("main").evaluate((main) => {
      const walk = document.createTreeWalker(main, NodeFilter.SHOW_TEXT);
      const found: string[] = [];
      for (let node = walk.nextNode(); node; node = walk.nextNode())
        for (const word of node.textContent!.matchAll(/[\p{L}']+/gu)) {
          const range = document.createRange();
          range.setStart(node, word.index);
          range.setEnd(node, word.index + word[0].length);
          const tops = [...range.getClientRects()].map((box) =>
            Math.round(box.top),
          );
          if (new Set(tops).size > 1) found.push(word[0]);
        }
      return found;
    });
  await expect.poll(broken).toEqual([]);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  // What is in use still shows its mark.
  await expect(
    row(page, "Connect your company's tools").locator("svg.lucide-check"),
  ).toBeVisible();
});

test("opens the privacy page and returns", async ({ page }) => {
  await open(page);
  const who = row(page, "Who can see what");
  await expect(who).toContainText(
    "Chats, synths, and where everything is kept",
  );
  await who.click();
  await expect(page).toHaveURL(/settings=who/);
  await page.goBack();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(who).toBeFocused();
});

// The Chinese words of this page travel with the dictionary alone.
for (const locale of ["en-US", "zh-CN"] as const)
  test(`company setup is shown once, in ${locale}, and takes its first press @phone`, async ({
    page,
    baseURL,
  }) => {
    const chinese = locale === "zh-CN";
    const title = chinese ? "为公司设置 HartMesh" : TITLE;
    let release!: () => void;
    const released = new Promise<void>((go) => (release = go));
    const dictionary: string[] = [];
    await page.route("**/_next/static/chunks/*.js", async (route) => {
      const response = await route.fetch();
      if ((await response.text()).includes("为公司设置")) {
        dictionary.push(route.request().url());
        await released;
      }
      await route.fulfill({ response });
    });
    await page
      .context()
      .addCookies([{ name: "locale", value: locale, url: baseURL! }]);
    // A held script holds the load event too.
    await open(page, { services: [tool("sample-mail")], until: "commit" });
    // English never asks for the Chinese words.
    if (chinese) await expect.poll(() => dictionary.length).toBeGreaterThan(0);
    // Every heading the page shows from here on, frame by frame.
    await page.evaluate(() => {
      const seen: string[] = [];
      Object.assign(window, { seen });
      const look = () => {
        const heading = document.querySelector("main h1");
        if (heading) {
          const at = heading.getBoundingClientRect();
          const now = `${heading.textContent} ${Math.round(at.x)} ${Math.round(at.y)}`;
          if (seen.at(-1) !== now) seen.push(now);
        }
        requestAnimationFrame(look);
      };
      look();
    });
    release();
    const tools = page.getByRole("main").getByRole("button", {
      name: chinese ? /连接公司的工具/ : /Connect your company's tools/,
    });
    await expect(tools).toBeVisible();
    const place = await tools.boundingBox();
    await page.waitForTimeout(500);
    expect(await tools.boundingBox()).toEqual(place);
    const seen = await page.evaluate(
      () => (window as unknown as { seen: string[] }).seen,
    );
    expect(seen).toHaveLength(1);
    expect(seen[0]).toContain(title);
    if (!chinese) expect(dictionary).toEqual([]);
    await tools.click();
    await expect(page).toHaveURL(/connections_page=company/);
    // A script asked for ahead of need may still be on its way.
    await page.unrouteAll({ behavior: "ignoreErrors" });
  });

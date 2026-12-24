import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

const MINE = "**/api/v1/auth/my-links";
const TOLD = "**/api/v1/auth/my-links/told";
const NOW = new Date(2026, 11, 23, 12);
const at = (day: number, hour: number, minute = 0) =>
  new Date(2026, 11, day, hour, minute).toISOString();
const ben = { kind: "person", name: "Ben Berg" };
const link = (id: string, more: Record<string, unknown> = {}) => ({
  id,
  kind: "new",
  made_by: ben,
  made_at: at(21, 9),
  state: "used",
  used_at: at(21, 16, 20),
  notice: false,
  ...more,
});
type Link = ReturnType<typeof link>;
const every = [
  link("open", { made_at: at(23, 9, 40), state: "open", used_at: null }),
  link("used"),
  link("over", {
    made_by: { kind: "gone", name: null },
    made_at: at(12, 10),
    state: "over",
    used_at: null,
  }),
  link("operator", { made_by: { kind: "provider", name: null } }),
  link("long", {
    made_by: {
      kind: "person",
      name: "maximiliane.theodora.von-hohenstein-wittgenstein@example.com",
    },
  }),
];

/** A signed-in person; ``part`` is what the server says of links to them. */
async function open(page: Page, part: unknown, address: string) {
  mockLangGraphAPI(page, { threads: [] });
  await page.clock.setFixedTime(NOW);
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: { agents_api: { enabled: false }, password_links: part },
    }),
  );
  await page.goto(address);
}
const account = "/workspace/chats/new?settings=account";
const list = (page: Page, links: Link[] | null) =>
  page.route(MINE, (route) =>
    links
      ? route.fulfill({ json: { links } })
      : route.fulfill({ status: 503, json: { detail: { code: "busy" } } }),
  );

test(
  "says once that a link was used, until the server knows it was read",
  { tag: "@phone" },
  async ({ page }) => {
    let news = [link("one", { notice: true }), link("two", { notice: true })];
    const sent: unknown[] = [];
    let answers = false;
    await page.route(MINE, (route) => route.fulfill({ json: { links: news } }));
    await page.route(TOLD, async (route) => {
      sent.push(route.request().postDataJSON());
      if (!answers) return route.abort("connectionreset");
      news = news.map((one) => ({ ...one, notice: false }));
      return route.fulfill({ json: { links: news } });
    });
    await open(page, { news: true }, "/workspace/chats/new");
    const told = page.getByText(
      "Somebody chose a new password for your account on December 21 at 4:20 PM, with a link Ben Berg made on December 21.",
    );
    await expect(told).toHaveCount(2);
    const ok = page.getByRole("button", { name: "OK", exact: true });
    await ok.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText("That did not work. Try again.")).toBeVisible();
    await expect(told).toHaveCount(2);
    await page.reload();
    await expect(told).toHaveCount(2);
    answers = true;
    await ok.focus();
    await page.keyboard.press("Enter");
    await expect(told).toHaveCount(0);
    await expect(page.locator("#workspace-content")).toBeFocused();
    expect(sent).toEqual([{ ids: ["one", "two"] }, { ids: ["one", "two"] }]);
  },
);

test(
  "asks for no links while the server does not speak of them",
  { tag: "@phone" },
  async ({ page }) => {
    const asked: string[] = [];
    page.on("request", (request) => {
      if (request.url().includes("my-links")) asked.push(request.url());
    });
    await open(page, undefined, account);
    const dialog = page.getByRole("dialog");
    await expect(
      dialog.getByRole("button", { name: "Sign out" }),
    ).toBeVisible();
    // What stays private is true for everybody, with links or without.
    await expect(
      dialog.getByRole("heading", { name: "What administrators can do" }),
    ).toBeVisible();
    await expect(dialog.getByText(/new link|Links made/)).toHaveCount(0);
    await page.waitForTimeout(500);
    expect(asked).toEqual([]);
  },
);

const screens: Record<string, { address: string; links: Link[] | null }> = {
  "45-account-links": { address: account, links: every },
  "account-no-links": { address: account, links: [] },
  "account-links-failed": { address: account, links: null },
  "44-told-of-a-used-link": {
    address: "/workspace/chats/new",
    links: [link("one", { notice: true })],
  },
  "told-of-several": {
    address: "/workspace/chats/new",
    links: every
      .filter(({ state }) => state === "used")
      .map((one) => ({ ...one, notice: true })),
  },
};
/** Where the answer to "OK" is lost. */
const lost = "told-but-ok-failed";
screens[lost] = screens["44-told-of-a-used-link"]!;
const titles = {
  "en-US": {
    part: "What administrators can do",
    none: "No link was made for you in the last 90 days.",
    ok: "OK",
  },
  "zh-CN": {
    part: "管理员可以做什么",
    none: "最近 90 天内没有为你生成过链接。",
    ok: "知道了",
  },
};

for (const [name, { address, links }] of Object.entries(screens)) {
  for (const locale of ["en-US", "zh-CN"] as const) {
    test(
      `${name} fits a narrow screen with large letters (${locale})`,
      { tag: "@phone" },
      async ({ page, context, baseURL }, testInfo) => {
        test.slow();
        await context.addCookies([
          { name: "locale", value: locale, url: baseURL! },
        ]);
        await list(page, links);
        await page.route(TOLD, (route) => route.abort("connectionreset"));
        for (const [look, width, zoom, dark] of [
          ["narrow-200", 320, 2, false],
          ["phone", 360, 1, false],
          ["phone-dark", 360, 1, true],
          ["tablet", 744, 1, false],
          ["desk", 1280, 1, false],
        ] as const) {
          await page.setViewportSize({
            width,
            height: width < 700 ? 720 : 900,
          });
          await page.addInitScript(
            (value) => localStorage.setItem("theme", value),
            dark ? "dark" : "light",
          );
          await open(page, { news: true }, address);
          await page.addStyleTag({
            content: `html { font-size: ${zoom * 100}% }`,
          });
          const inSettings = address === account;
          const part = inSettings
            ? page
                .getByRole("dialog")
                .getByRole("region", { name: titles[locale].part })
            : page
                .getByRole("status")
                .filter({ has: page.getByRole("button") });
          await expect(part).toBeVisible({ timeout: 15_000 });
          // The last line is another one until the server has answered.
          if (inSettings)
            await expect(
              links === null
                ? part.getByRole("button")
                : links.length > 0
                  ? part.getByRole("listitem").last()
                  : part.getByText(titles[locale].none),
            ).toBeVisible({ timeout: 15_000 });
          const last = inSettings
            ? part.locator("p").last()
            : part.getByRole("button", { name: titles[locale].ok });
          if (name === lost) {
            await last.click();
            await expect(part.getByRole("alert")).toBeVisible();
          }
          await last.scrollIntoViewIfNeeded();
          const inside = await part.evaluate((element) => {
            const { left, right } = element.getBoundingClientRect();
            return {
              cut: element.scrollWidth - element.clientWidth,
              left,
              over: right - innerWidth,
              page: document.documentElement.scrollWidth - innerWidth,
            };
          });
          expect(inside.cut).toBeLessThanOrEqual(0);
          expect(inside.left).toBeGreaterThanOrEqual(0);
          expect(inside.over).toBeLessThanOrEqual(0);
          expect(inside.page).toBeLessThanOrEqual(0);
          await expect(last).toBeInViewport();
          const pictures = process.env.OWN_LINKS_PICTURES;
          if (pictures) {
            if (inSettings)
              await part.evaluate((element) => element.scrollIntoView());
            await page.screenshot({
              path: `${pictures}/${name}-${look}-${locale}-${testInfo.project.name}.png`,
            });
          }
        }
      },
    );
  }
}

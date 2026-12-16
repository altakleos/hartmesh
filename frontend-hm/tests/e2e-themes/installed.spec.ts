import { readFileSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

import type { AppearanceRecord } from "../../src/core/appearance/paint";
import { mockLangGraphAPI } from "../e2e/utils/mock-api";
import { pressControl } from "../e2e/utils/pressable-target";
import { sessionCookie } from "../fixtures/theme-routes";

const path = "/workspace/chats/new?settings=appearance";
const endpoint = "/api/v1/themes";
const key = "appearance-record";
const answers = JSON.parse(
  readFileSync("../backend/tests/fixtures/theme_responses.json", "utf8"),
) as Record<string, AppearanceRecord>;
const full = answers[endpoint + "/sample-full"]!;
async function setup(page: Page, id: string | null = null) {
  await sessionCookie(page);
  mockLangGraphAPI(page);
  const calls: string[] = [];
  const writes: string[] = [];
  await page.route("**/api/v1/auth/preferences", async (r) => {
    if (r.request().method() === "PATCH") {
      const change = r.request().postDataJSON() as { theme_id?: string };
      if (change.theme_id) {
        id = change.theme_id;
        writes.push(id);
      }
      return r.fulfill({ status: 204 });
    }
    return r.fulfill({ json: { theme_id: id, first_reply_completed: true } });
  });
  await page.route("**/api/v1/themes**", async (r) => {
    const url = new URL(r.request().url()).pathname;
    calls.push(url);
    const record =
      answers[url === endpoint + "/default" ? endpoint + "/sample-plain" : url];
    if (url.includes("/fonts/"))
      return r.fulfill({
        path: "../deploy/compose/examples/product/themes/sample-full/sample-squares.woff2",
      });
    return record ? r.fulfill({ json: record }) : r.fulfill({ status: 404 });
  });
  return { calls, writes };
}
test("an empty catalogue needs no account read on a fresh device", async ({
  page,
}) => {
  const { calls } = await setup(page);
  let reads = 0;
  await page.route("**/api/v1/auth/preferences", (route) => {
    if (route.request().method() === "GET") reads++;
    return route.fallback();
  });
  await page.route("**/api/v1/themes", (route) =>
    route.fulfill({ json: { default: null, categories: [] } }),
  );
  const catalogue = page.waitForResponse((response) =>
    response.url().endsWith(endpoint),
  );
  await page.goto("/workspace/chats");
  await (await catalogue).finished();
  await expect(page.getByRole("heading", { name: "Chats" })).toBeVisible();
  expect(reads).toBe(0);
  expect(calls).toEqual([]);
});
test("uses the installed default and requests previews for the visible category only", async ({
  page,
}) => {
  const { calls, writes } = await setup(page);
  await page.goto(path);
  await expect(page.locator("html")).toHaveAttribute("data-paint-active", "");
  await expect(page.getByText("Sample Plain", { exact: true })).toBeVisible();
  await pressControl(
    page,
    page.getByRole("button", { name: "Choose a theme" }),
  );
  await expect.poll(() => calls.includes(endpoint + "/sample-full")).toBe(true);
  expect(calls).not.toContain(endpoint + "/sample-contrast");
  expect(calls.some((url) => url.includes("/fonts/"))).toBe(false);
  const dialog = page.getByRole("dialog", { name: "Choose a theme" });
  await expect(dialog.getByText("Dark only")).toBeVisible();
  await dialog.getByRole("button", { name: /Sample Full/ }).click();
  await expect.poll(() => writes).toEqual(["sample-full"]);
  await expect
    .poll(() =>
      page.evaluate(
        (key) => JSON.parse(localStorage.getItem(key) ?? "null") as unknown,
        key,
      ),
    )
    .toEqual({ v: 1, record: full });
});

for (const mode of ["light", "dark"] as const) {
  test(
    "restores " +
      mode +
      " before scripts and keeps the same drawing through revalidation",
    async ({ page }) => {
      await setup(page, "sample-full");
      await page.addInitScript(
        ({ key, full, mode }) => {
          localStorage.setItem("theme", mode);
          localStorage.setItem(key, JSON.stringify({ v: 1, record: full }));
          window.addEventListener(
            "DOMContentLoaded",
            () => {
              const root = document.documentElement;
              root.dataset.initial = JSON.stringify([
                root.classList.contains(mode),
                root.style.getPropertyValue("--action"),
              ]);
              new MutationObserver(
                () => (root.dataset.repainted = "yes"),
              ).observe(root, {
                attributes: true,
                attributeFilter: ["data-paint-active"],
              });
            },
            { once: true },
          );
        },
        { key, full, mode },
      );
      const route = "**/_next/static/**/*.js";
      let resume!: () => void;
      const gate = new Promise<void>((resolve) => {
        resume = resolve;
      });
      await page.route(route, async (r) => {
        await gate;
        await r.continue();
      });
      await page.goto(path, { waitUntil: "commit" });
      const html = page.locator("html");
      await expect(page.locator('link[href="/appearance.css"]')).toHaveCount(1);
      const expected = JSON.stringify([
        true,
        full.versions[mode]!.colours.action,
      ]);
      await expect
        .poll(() =>
          html.evaluate((el) =>
            JSON.stringify([
              el.classList.contains(localStorage.getItem("theme")!),
              (el as HTMLElement).style.getPropertyValue("--action"),
            ]),
          ),
        )
        .toBe(expected);
      resume();
      await expect(
        page.getByText("Sample Full", { exact: true }),
      ).toBeVisible();
      await page.unroute(route);
      await page.reload();
      await expect(
        page.getByText("Sample Full", { exact: true }),
      ).toBeVisible();
      await expect(html).toHaveAttribute("data-initial", expected);
      await expect(html).not.toHaveAttribute("data-repainted", "yes");
    },
  );
}
test("keeps another tab in sync without a second lookup", async ({ page }) => {
  await setup(page);
  const other = await page.context().newPage();
  const { calls } = await setup(other);
  await other.goto(path);
  await expect(other.getByText("Sample Plain", { exact: true })).toBeVisible();
  await page.goto(path);
  await pressControl(
    page,
    page.getByRole("button", { name: "Choose a theme" }),
  );
  calls.length = 0;
  await page.getByRole("button", { name: /Sample Full/ }).click();
  await expect(other.getByText("Sample Full", { exact: true })).toBeVisible();
  expect(calls.filter((c) => !c.includes("fonts"))).toEqual([]);
});
test("keeps the selected id when missing and forgets the warning on choice", async ({
  page,
}) => {
  const { calls, writes } = await setup(page, "gone");
  await page.goto(path);
  await expect(
    page.getByText("The theme you chose before is not offered any more."),
  ).toBeVisible();
  expect(calls).toContain(endpoint + "/gone");
  expect(calls).toContain(endpoint + "/default");
  expect(writes).toEqual([]);
  await pressControl(
    page,
    page.getByRole("button", { name: "Choose a theme" }),
  );
  await page.getByRole("button", { name: /Sample Night/ }).click();
  await expect.poll(() => writes).toEqual(["sample-night"]);
  await page.getByRole("button", { name: "Done" }).click();
  await expect(page.getByText(/not offered any more/)).toHaveCount(0);
  await expect(
    page.getByText(
      "Sample Night is a dark theme. It has no light version. To use Light, choose another theme.",
    ),
  ).toBeVisible();
});
test("invalid ids use the default route and an absent default clears a saved record", async ({
  page,
}) => {
  const { calls } = await setup(page, "/not-an-id");
  await page.addInitScript(
    ({ key, full }) =>
      localStorage.setItem(key, JSON.stringify({ v: 1, record: full })),
    { key, full },
  );
  await page.route("**/api/v1/themes/default", (r) =>
    r.fulfill({ status: 404 }),
  );
  await page.goto(path);
  await expect
    .poll(() => page.evaluate((key) => localStorage.getItem(key), key))
    .toBeNull();
  expect(calls.filter((c) => c !== endpoint && !c.includes("/fonts/"))).toEqual(
    [],
  );
  await expect(page.locator("html")).not.toHaveAttribute(
    "data-paint-active",
    "",
  );
});
test("an unavailable preview keeps the card in place and announces a failed choice", async ({
  page,
}) => {
  const { writes } = await setup(page);
  let available = false;
  await page.route("**/api/v1/themes/sample-full", (r) =>
    available ? r.fulfill({ json: full }) : r.fulfill({ status: 503 }),
  );
  await page.goto(path);
  await pressControl(
    page,
    page.getByRole("button", { name: "Choose a theme" }),
  );
  const dialog = page.getByRole("dialog", { name: "Choose a theme" });
  const card = dialog.getByRole("button", { name: "Sample Full" });
  await expect(card).toBeVisible();
  await page.keyboard.press(
    process.platform === "darwin" &&
      test.info().project.name.startsWith("webkit")
      ? "Alt+Tab"
      : "Tab",
  );
  await expect(card).toBeFocused();
  const box = await card.boundingBox();
  await page.keyboard.press("Enter");
  await expect(dialog.getByRole("status")).toHaveText(
    "Sample Full could not be loaded. Try again.",
  );
  await expect(card).toHaveAttribute("aria-pressed", "false");
  expect(writes).toEqual([]);
  available = true;
  await page.keyboard.press("Enter");
  await expect.poll(() => writes).toEqual(["sample-full"]);
  await expect(card).toHaveAttribute("aria-pressed", "true");
  expect((await card.boundingBox())!.width).toBe(box!.width);
});
test("login removes malformed copies and never fetches theme assets", async ({
  page,
}) => {
  const requests: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes(endpoint) || r.url().includes("example.com/a"))
      requests.push(r.url());
  });
  await page.route("**/api/v1/auth/me", (r) =>
    r.fulfill({ status: 401, json: {} }),
  );
  await page.route("**/api/v1/auth/setup-status", (r) =>
    r.fulfill({ json: { needs_setup: false, sign_on_only: false } }),
  );
  await page.goto("/login");
  const json = JSON.stringify({ v: 1, record: full });
  for (const value of [
    json.slice(0, -1),
    json.replace('"v":1', '"v":2'),
    json.replace(full.versions.dark.colours.text, "url(https://example.com/a)"),
    json.replace('"shadow"', '"other"'),
    json.replace(/"svg":"<svg/, '"svg":42,"bad":"<svg'),
    json,
  ]) {
    await page.evaluate(({ key, value }) => localStorage.setItem(key, value), {
      key,
      value,
    });
    await page.reload();
    await expect(page.locator("main")).toBeVisible();
    expect(await page.evaluate((key) => localStorage.getItem(key), key)).toBe(
      value === json ? json : null,
    );
    expect(await page.locator("html").getAttribute("data-paint-active")).toBe(
      value === json ? "" : null,
    );
  }
  expect(requests).toEqual([]);
});
test("a first visit adopts the default once, handles unavailable reads and rechecks the open page", async ({
  page,
}) => {
  await setup(page);
  let status = 200;
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  let count = 0;
  await page.route("**/api/v1/themes/default", async (r) => {
    await gate;
    count++;
    if (status === 0) return r.abort();
    return status === 200
      ? r.fulfill({ json: { ...full, id: "paper" } })
      : r.fulfill({ status });
  });
  await page.goto("/workspace/chats/new");
  const composer = page.locator('[data-theme-part="composer"]').first();
  await expect(composer).toBeVisible();
  await expect(page.locator('link[href="/appearance.css"]')).toHaveCount(0);
  const before = await composer.evaluate(async (el) => {
    await document.fonts.ready;
    const root = document.documentElement;
    root.dataset.applications = "0";
    new MutationObserver((events) => {
      root.dataset.applications = String(
        Number(root.dataset.applications) + events.length,
      );
    }).observe(root, {
      attributes: true,
      attributeFilter: ["data-paint-active"],
    });
    return el.getBoundingClientRect().toJSON() as { y: number };
  });
  release();
  const root = page.locator("html");
  await expect(root).toHaveAttribute("data-paint-active", "");
  await page.evaluate(async () => {
    await document.fonts.ready;
    for (let i = 0; i < 16; i++) await new Promise(requestAnimationFrame);
  });
  expect((await composer.boundingBox())!.y).toBeCloseTo(before.y, 0);
  await expect(root).toHaveAttribute("data-applications", "1");
  for (status of [401, 0, 500, 200, 404]) {
    const previous = count;
    await page.evaluate(() => window.dispatchEvent(new Event("online")));
    await expect.poll(() => count).toBeGreaterThan(previous);
    if (status === 404)
      await expect(root).not.toHaveAttribute("data-paint-active", "");
    else {
      await expect(root).toHaveAttribute("data-paint-active", "");
      await expect(root).toHaveAttribute("data-applications", "1");
    }
  }
});
for (const state of ["blocked", "full"]) {
  test(
    "storage " + state + " still permits an in-memory choice",
    async ({ page }) => {
      await setup(page);
      await page.addInitScript((state) => {
        const denied = () => {
          throw new DOMException(
            "Storage unavailable",
            state === "full" ? "QuotaExceededError" : "SecurityError",
          );
        };
        if (state === "blocked")
          Object.defineProperty(window, "localStorage", { get: denied });
        else Storage.prototype.setItem = denied;
      }, state);
      await page.goto(path);
      await pressControl(
        page,
        page.getByRole("button", { name: "Choose a theme" }),
      );
      await page.getByRole("button", { name: /Sample Night/ }).click();
      await expect(page.locator("html")).toHaveClass(/\bdark\b/);
    },
  );
}
test("one choice applies without a picker, a different account gets its own appearance", async ({
  page,
}) => {
  await setup(page, "sample-full");
  const catalogue = {
    default: "sample-full",
    categories: [
      {
        id: full.category,
        name: { en: "Everyday", zh: "日常" },
        themes: [{ id: full.id, name: full.name, versions: ["light", "dark"] }],
      },
    ],
  };
  await page.route("**/api/v1/themes", (r) => r.fulfill({ json: catalogue }));
  await page.goto(path);
  await expect(page.locator("html")).toHaveAttribute("data-paint-bar", "");
  await expect(
    page.getByRole("button", { name: "Choose a theme" }),
  ).toHaveCount(0);
  await page.unroute("**/api/v1/themes");
  await page.route("**/api/v1/auth/me", (r) =>
    r.fulfill({
      json: {
        id: "other",
        system_role: "user",
        needs_setup: false,
        email: "other@example.test",
      },
    }),
  );
  await page.route("**/api/v1/auth/preferences", (r) =>
    r.fulfill({
      json: {
        theme_id:
          r.request().headers()["x-expected-user-id"] === "other"
            ? "sample-night"
            : null,
        first_reply_completed: true,
      },
    }),
  );
  await page.reload();
  await expect(page.getByText("Sample Night", { exact: true })).toBeVisible();
  await expect(page.locator("html")).not.toHaveAttribute("data-paint-bar", "");
});
test("Chinese theme choices and failure announcements work with the keyboard", async ({
  page,
}) => {
  await setup(page);
  await page.route("**/api/v1/themes/sample-full", (r) =>
    r.fulfill({ status: 500 }),
  );
  await page.goto(path);
  await page.getByRole("combobox", { name: "Language" }).selectOption("zh-CN");
  const button = page.getByRole("button", { name: "选择主题" });
  await button.evaluate((el) =>
    (el as HTMLElement).focus({ preventScroll: true }),
  );
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", { name: "选择主题" });
  await expect(dialog.getByText("仅深色")).toBeVisible();
  await page.keyboard.press(
    process.platform === "darwin" &&
      test.info().project.name.startsWith("webkit")
      ? "Alt+Tab"
      : "Tab",
  );
  await page.keyboard.press("Enter");
  await expect(dialog.getByRole("status")).toHaveText(
    "无法加载“示例全套”，请重试。",
  );
  await page.keyboard.press(
    process.platform === "darwin" &&
      test.info().project.name.startsWith("webkit")
      ? "Alt+Tab"
      : "Tab",
  );
  await page.keyboard.press("Space");
  await expect(
    dialog.getByRole("button", { name: /示例夜色/ }),
  ).toHaveAttribute("aria-pressed", "true");
  await page.keyboard.press("Escape");
  await expect(
    page.getByText(
      "“示例夜色”是深色主题，没有浅色版本。要使用浅色，请选择其他主题。",
    ),
  ).toBeVisible();
});

test("Undo waits for the account choice even when the catalogue arrives first", async ({
  page,
}) => {
  const { calls } = await setup(page);
  await page.addInitScript(
    ({ key, full }) =>
      localStorage.setItem(key, JSON.stringify({ v: 1, record: full })),
    { key, full },
  );
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const updates: unknown[] = [];
  await page.route("**/api/v1/auth/preferences", async (r) => {
    if (r.request().method() === "PATCH") {
      updates.push(r.request().postDataJSON());
      return r.fulfill({ status: 204 });
    }
    await gate;
    return r.fulfill({
      json: { theme_id: "sample-night", first_reply_completed: true },
    });
  });
  await page.goto(path);
  await expect.poll(() => calls.includes(endpoint)).toBe(true);
  const opener = page.getByRole("button", { name: "Choose a theme" });
  await expect(page.getByRole("combobox", { name: "Language" })).toBeVisible();
  await expect(opener).toHaveCount(0);
  release();
  await expect(page.getByText("Sample Night", { exact: true })).toBeVisible();
  await pressControl(page, opener);
  const dialog = page.getByRole("dialog", { name: "Choose a theme" });
  await pressControl(page, dialog.getByRole("button", { name: "Sample Full" }));
  await pressControl(page, dialog.getByRole("button", { name: "Undo" }));
  await expect
    .poll(() => updates)
    .toEqual([{ theme_id: "sample-full" }, { theme_id: "sample-night" }]);
  await expect(
    dialog.getByRole("button", { name: /Sample Night/ }),
  ).toHaveAttribute("aria-pressed", "true");
});

test("a failed write does not replace a more recent save from another tab", async ({
  page,
}) => {
  await setup(page);
  const writes: unknown[] = [];
  let choice: string | null = null;
  await page.route("**/api/v1/auth/preferences", async (r) => {
    if (r.request().method() === "PATCH") {
      writes.push(r.request().postDataJSON());
      return r.fulfill({ status: 503 });
    }
    return r.fulfill({
      json: { theme_id: choice, first_reply_completed: true },
    });
  });
  const second = await page.context().newPage();
  const other = await setup(second);
  await second.goto(path);
  await expect(second.getByText("Sample Plain", { exact: true })).toBeVisible();
  await page.goto(path);
  await pressControl(
    page,
    page.getByRole("button", { name: "Choose a theme" }),
  );
  await pressControl(page, page.getByRole("button", { name: "Sample Full" }));
  await expect.poll(() => writes.length).toBe(1);
  await page.keyboard.press("Escape");
  await expect(second.getByText("Sample Full", { exact: true })).toBeVisible();
  await pressControl(
    second,
    second.getByRole("button", { name: "Choose a theme" }),
  );
  await pressControl(
    second,
    second.getByRole("button", { name: /Sample Night/ }),
  );
  await expect.poll(() => other.writes).toEqual(["sample-night"]);
  choice = "sample-night";
  await expect(page.getByText("Sample Night", { exact: true })).toBeVisible();
  await expect
    .poll(() =>
      second.evaluate(() =>
        localStorage.getItem("appearance-theme-pending:default"),
      ),
    )
    .toBeNull();
  const result = page.waitForResponse((r) =>
    r.url().includes(endpoint + "/sample-"),
  );
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  expect((await result).url()).toContain(endpoint + "/sample-night");
  expect(writes).toEqual([{ theme_id: "sample-full" }]);
});

test("preview records are refreshed when the open catalogue changes", async ({
  page,
}) => {
  const { calls, writes } = await setup(page);
  await page.goto(path);
  await pressControl(
    page,
    page.getByRole("button", { name: "Choose a theme" }),
  );
  await expect.poll(() => calls.includes(endpoint + "/sample-full")).toBe(true);
  const updated = { ...full, name: { ...full.name, en: "Sample Full 2" } };
  await page.route("**/api/v1/themes", (r) =>
    r.fulfill({
      json: JSON.parse(
        JSON.stringify(answers[endpoint]).replace(
          "Sample Full",
          "Sample Full 2",
        ),
      ) as unknown,
    }),
  );
  await page.route("**/api/v1/themes/sample-full", (r) =>
    r.fulfill({ json: updated }),
  );
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await pressControl(page, page.getByRole("button", { name: "Sample Full 2" }));
  await expect.poll(() => writes).toEqual(["sample-full"]);
  await expect(
    page.getByRole("dialog", { name: "Choose a theme" }).getByRole("status"),
  ).toContainText("Sample Full 2");
});

test("Undo preserves a known choice even when its record could not be read", async ({
  page,
}) => {
  const { writes } = await setup(page, "sample-night");
  await page.route("**/api/v1/themes/sample-night", (r) =>
    r.fulfill({ status: 500 }),
  );
  await page.goto(path);
  await pressControl(
    page,
    page.getByRole("button", { name: "Choose a theme" }),
  );
  const dialog = page.getByRole("dialog", { name: "Choose a theme" });
  await pressControl(page, dialog.getByRole("button", { name: "Sample Full" }));
  await pressControl(page, dialog.getByRole("button", { name: "Undo" }));
  await expect.poll(() => writes).toEqual(["sample-full", "sample-night"]);
  await page.keyboard.press("Escape");
  await expect(
    page.getByText("The theme you chose before is not offered any more."),
  ).toHaveCount(0);
});

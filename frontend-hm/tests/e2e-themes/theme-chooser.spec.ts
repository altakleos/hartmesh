import { expect, test, type Locator, type Page } from "@playwright/test";

import { COLOURS } from "../../src/core/appearance/themes";
import { mockLangGraphAPI, MOCK_THREAD_ID } from "../e2e/utils/mock-api";
import { pressControl } from "../e2e/utils/pressable-target";
import { records, themeRoutes } from "../fixtures/theme-routes";

const settingsPath = "/workspace/chats/new?settings=appearance";

async function mockPreferences(
  page: Page,
  server: { theme_id: string | null } = { theme_id: null },
) {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Note about a code sample",
        messages: [
          { id: "request", type: "human", content: "Show an integer." },
          {
            id: "reply",
            type: "ai",
            content: "Here it is.\n\n```ts\nconst count = 5;\n```",
          },
        ],
      },
    ],
  });
  await themeRoutes(page);
  const writes: unknown[] = [];
  await page.route("**/api/v1/auth/preferences", async (route) => {
    if (route.request().method() === "PATCH") {
      const payload = route.request().postDataJSON() as {
        theme_id?: string | null;
      };
      if (Object.hasOwn(payload, "theme_id")) {
        writes.push(payload);
        server.theme_id = payload.theme_id ?? null;
      }
      return route.fulfill({ status: 204 });
    }
    await route.fulfill({
      json: { theme_id: server.theme_id, first_reply_completed: true },
    });
  });
  return writes;
}

function card(chooser: Locator, name: string) {
  return chooser.getByRole("button", {
    name: new RegExp("^" + name + "(?: The default| Dark only)?$"),
  });
}

async function openAppearance(page: Page) {
  await page.goto(settingsPath);
  await expect(
    page.getByRole("button", { name: "Choose a theme" }),
  ).toBeVisible();
}

async function openChooser(page: Page) {
  const opener = page.getByRole("button", { name: "Choose a theme" });
  await opener.evaluate((el) => el.scrollIntoView({ block: "nearest" }));
  await pressControl(page, opener);
  const chooser = page.getByRole("dialog", { name: "Choose a theme" });
  await expect(chooser).toBeVisible();
  return {
    opener,
    chooser,
    selector: chooser.getByRole("combobox", { name: "Category" }),
  };
}

async function documentColours(page: Page) {
  return page.evaluate((keys) => {
    const style = getComputedStyle(document.documentElement);
    return Object.fromEntries(
      keys.map((key) => {
        const value = style
          .getPropertyValue("--" + key)
          .trim()
          .toLowerCase();
        return [
          key,
          /^#[0-9a-f]{3}$/.test(value)
            ? "#" +
              [...value.slice(1)]
                .map((character) => character.repeat(2))
                .join("")
            : value,
        ];
      }),
    );
  }, COLOURS);
}

test("opens on the selected card and applies another theme in place", async ({
  page,
}) => {
  const updates = await mockPreferences(page);
  await openAppearance(page);
  const { chooser, selector } = await openChooser(page);
  const paper = card(chooser, "Sample Plain");
  await expect(paper).toBeFocused();
  await expect(paper).toHaveAttribute("aria-pressed", "true");
  await expect(selector.locator("option")).toHaveText([
    "Everyday (13)",
    "High contrast (13)",
    "Night (1)",
  ]);
  await selector.evaluate((el) =>
    (el as HTMLElement).focus({ preventScroll: true }),
  );
  await selector.selectOption("contrast");
  await expect(selector).toBeFocused();
  await expect(
    chooser
      .getByRole("list", { name: "Themes in High contrast" })
      .getByRole("listitem"),
  ).toHaveCount(13);
  const glass = card(chooser, "Sample Contrast");
  await pressControl(page, glass);
  await expect(glass).toHaveAttribute("aria-pressed", "true");
  await expect(glass).toBeFocused();
  await expect(chooser.getByRole("status")).toHaveText(
    "Now using Sample Contrast. Before: Sample Plain.",
  );
  await expect
    .poll(() => documentColours(page))
    .toEqual(
      records.find(({ id }) => id === "sample-contrast")!.versions.light!
        .colours,
    );
  await expect.poll(() => updates).toEqual([{ theme_id: "sample-contrast" }]);
});

test("Undo restores the opening category and theme, and every close keeps the selected theme", async ({
  page,
}) => {
  await mockPreferences(page);
  await openAppearance(page);
  let { chooser, selector, opener } = await openChooser(page);
  await selector.selectOption("contrast");
  for (const name of [
    "Sample Contrast",
    "Sample Contrast 1",
    "Sample Contrast 2",
  ])
    await pressControl(page, card(chooser, name));
  await pressControl(page, chooser.getByRole("button", { name: "Undo" }));
  await expect(selector).toHaveValue("everyday");
  await expect(card(chooser, "Sample Plain")).toBeFocused();
  await expect(card(chooser, "Sample Plain")).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(chooser.getByRole("status")).toHaveText("Using Sample Plain.");
  for (const close of ["Done", "Close", "Escape", "Back"]) {
    await pressControl(page, card(chooser, "Sample Plain 1"));
    if (close === "Back") await page.goBack();
    else if (close === "Escape") await page.keyboard.press("Escape");
    else
      await pressControl(
        page,
        chooser.getByRole("button", { name: close, exact: true }),
      );
    await expect(chooser).toHaveCount(0);
    await expect(opener).toBeFocused();
    await expect(
      page.getByText("Sample Plain 1", { exact: true }),
    ).toBeVisible();
    if (close !== "Back")
      ({ chooser, selector, opener } = await openChooser(page));
  }
});

test("Tab moves independently of the selected theme and Enter or Space applies it", async ({
  page,
}) => {
  const writes = await mockPreferences(page);
  await openAppearance(page);
  await page
    .getByRole("button", { name: "Choose a theme" })
    .evaluate((el) => (el as HTMLElement).focus({ preventScroll: true }));
  await page.keyboard.press("Enter");
  const chooser = page.getByRole("dialog", { name: "Choose a theme" });
  const paper = card(chooser, "Sample Plain");
  await expect(paper).toHaveCSS("outline-offset", "2px");
  await expect(paper).toBeFocused();
  await page.keyboard.press(
    process.platform === "darwin" &&
      test.info().project.name.startsWith("webkit")
      ? "Alt+Tab"
      : "Tab",
  );
  await expect(card(chooser, "Sample Plain 1")).toBeFocused();
  await expect(paper).toHaveCSS("outline-offset", "0px");
  await expect(paper).toHaveCSS("outline-width", "2px");
  await expect(paper).toHaveAttribute("aria-pressed", "true");
  expect(writes).toEqual([]);
  await page.keyboard.press("Enter");
  await expect(card(chooser, "Sample Plain 1")).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await page.keyboard.press(
    process.platform === "darwin" &&
      test.info().project.name.startsWith("webkit")
      ? "Alt+Tab"
      : "Tab",
  );
  await page.keyboard.press("Space");
  await expect(card(chooser, "Sample Plain 2")).toHaveAttribute(
    "aria-pressed",
    "true",
  );
});

for (const width of [320, 360, 375, 768, 1280, 640]) {
  test(`cards, category and footer fit at ${width}px in both versions`, async ({
    page,
  }, info) => {
    const height = width === 640 ? 400 : width < 768 ? 640 : 800;
    await page.setViewportSize({ width, height });
    await mockPreferences(page);
    await openAppearance(page);
    for (const mode of ["Light", "Dark"]) {
      await page.getByRole("radio", { name: mode, exact: true }).check();
      const { chooser, selector } = await openChooser(page);
      const list = chooser.getByRole("list", { name: "Themes in Everyday" });
      const bounds = await chooser.boundingBox();
      expect(Math.round(bounds!.height)).toBeLessThanOrEqual(height - 24);
      expect(bounds!.width).toBeLessThanOrEqual(width);
      expect(
        await chooser.evaluate((node) => node.scrollWidth),
      ).toBeLessThanOrEqual(bounds!.width + 1);
      const [first, second] = await Promise.all([
        list.getByRole("listitem").nth(0).boundingBox(),
        list.getByRole("listitem").nth(1).boundingBox(),
      ]);
      expect(first!.height).toBeCloseTo(second!.height, 0);
      const listBounds = (await list.boundingBox())!;
      expect(first!.y + first!.height).toBeLessThanOrEqual(
        listBounds.y + listBounds.height,
      );
      const before = await selector.boundingBox();
      await list.evaluate((node) => {
        node.scrollTop = node.scrollHeight;
      });
      expect(await selector.boundingBox()).toEqual(before);
      expect(
        await card(
          chooser,
          "Sample Plain with a long label that wraps onto the next line",
        ).evaluate((node) => node.scrollWidth <= node.clientWidth + 1),
      ).toBe(true);
      for (const control of [
        selector,
        chooser.getByRole("button", { name: "Close", exact: true }),
        chooser.getByRole("button", { name: "Done", exact: true }),
      ]) {
        expect(
          Math.round((await control.boundingBox())!.height),
        ).toBeGreaterThanOrEqual(
          info.project.name.endsWith("phone") || width < 768 ? 44 : 36,
        );
      }
      await chooser.getByRole("button", { name: "Done", exact: true }).click();
    }
  });
}

test("a dark-only theme keeps its ground under Light", async ({ page }) => {
  const server = { theme_id: "sample-night" };
  await mockPreferences(page, server);
  await page.addInitScript(() => localStorage.setItem("theme", "light"));
  await openAppearance(page);
  await expect(
    page.getByText(
      "Sample Night is a dark theme. It has no light version. To use Light, choose another theme.",
    ),
  ).toBeVisible();
  await expect(
    page.getByRole("radio", { name: "Light", exact: true }),
  ).toHaveCount(0);
  await expect(page.locator("html")).toHaveClass(/\bdark\b/);
  await expect(page.locator("html")).toHaveCSS("color-scheme", "dark");
  const colours = await documentColours(page);
  const { chooser, selector } = await openChooser(page);
  await expect(chooser.getByText("Dark only")).toBeVisible();
  await selector.selectOption("everyday");
  await card(chooser, "Sample Plain").click();
  await expect(card(chooser, "Sample Plain")).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await chooser.getByRole("button", { name: "Done" }).click();
  await expect(
    page.getByRole("radio", { name: "Light", exact: true }),
  ).toBeChecked();
  await page.getByRole("radio", { name: "Dark", exact: true }).check();
  await expect(
    page.getByRole("radio", { name: "Dark", exact: true }),
  ).toBeChecked();
  const again = await openChooser(page);
  await again.selector.selectOption("night");
  await card(again.chooser, "Sample Night").click();
  await expect(card(again.chooser, "Sample Night")).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await again.chooser.getByRole("button", { name: "Done" }).click();
  expect(await documentColours(page)).toEqual(colours);
  await expect.poll(() => server.theme_id).toBe("sample-night");
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: true },
        shared_conversations: {
          version: 1,
          operations: ["publish", "read", "continue"],
        },
      },
    }),
  );
  await page.route(`**/api/langgraph/threads/${MOCK_THREAD_ID}`, (route) =>
    route.fulfill({
      json: {
        thread_id: MOCK_THREAD_ID,
        owner_user_id: "default",
        agent_instance: null,
        metadata: {},
        values: { title: "Note about a code sample" },
        status: "idle",
      },
    }),
  );
  await page.route("**/api/shared-conversations/draft?**", (route) =>
    route.fulfill({
      json: {
        title: "Note about a code sample",
        snapshot: "d".repeat(64),
        message_count: 2,
        files: [],
        already_shared: false,
        publication_id: null,
      },
    }),
  );
  await page.route("**/api/shared-conversations", (route) =>
    route.fulfill({
      status: 201,
      json: {
        publication_id: "c".repeat(32),
        already_shared: false,
        created_publication_ids: ["c".repeat(32)],
        undo_receipt: "e".repeat(64),
      },
    }),
  );
  await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
  const code = page.locator('[data-streamdown="code-block-body"] code');
  await expect(code).toContainText("const count = 5;");
  const highlighted = code.locator("span[style*='--shiki-dark:']").first();
  await expect(highlighted).toBeVisible();
  expect(
    await highlighted.evaluate((element) => {
      const root = document.documentElement;
      const dark = getComputedStyle(element).color;
      root.classList.remove("dark");
      const light = getComputedStyle(element).color;
      root.classList.add("dark");
      return dark !== light;
    }),
  ).toBe(true);
  await expect(page.locator("html")).toHaveClass(/\bdark\b/);
  await page
    .getByRole("button", { name: "More for this conversation" })
    .click();
  await page
    .getByRole("button", { name: /Share conversation with everyone…/ })
    .click();
  await page
    .getByRole("dialog", { name: "Share conversation with everyone" })
    .getByRole("button", { name: "Share", exact: true })
    .click();
  const toast = page.locator("[data-sonner-toast]").filter({
    hasText:
      "Shared with everyone at the company, in Company shared, under Shared conversations.",
  });
  await expect(toast).toBeVisible();
  await expect(toast).toHaveCSS("background-color", "rgb(28, 32, 38)");
  await expect(toast.getByRole("button", { name: "Dismiss" })).toHaveCSS(
    "color",
    "rgb(237, 240, 244)",
  );
  await expect(page.locator("[data-sonner-toaster]")).toHaveAttribute(
    "data-sonner-theme",
    "dark",
  );
});

test("remembers the first paint, reconciles the signed-in preference and falls back for unknown IDs", async ({
  page,
  browser,
  baseURL,
}) => {
  const server = { theme_id: "sample-contrast" };
  await mockPreferences(page, server);
  await page.addInitScript(() => {
    document.addEventListener(
      "DOMContentLoaded",
      () => {
        const value = getComputedStyle(
          document.documentElement,
        ).getPropertyValue("--action");
        document.documentElement.dataset.firstAction = value;
      },
      { once: true },
    );
  });
  await openAppearance(page);
  await expect(
    page.getByText("Sample Contrast", { exact: true }),
  ).toBeVisible();
  const chunks = "**/_next/static/**/*.js";
  await page.route(chunks, (route) => route.abort());
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute(
    "data-first-action",
    "#0b2f7a",
  );
  await page.unroute(chunks);
  const other = await browser.newPage({ baseURL });
  await mockPreferences(other, server);
  await openAppearance(other);
  await expect(
    other.getByText("Sample Contrast", { exact: true }),
  ).toBeVisible();
  server.theme_id = "missing-theme";
  await other.reload();
  await expect(other.getByText("Sample Plain", { exact: true })).toBeVisible();
  await expect
    .poll(() => other.evaluate(() => localStorage.getItem("appearance-theme")))
    .toBe("missing-theme");
  await other.reload();
  await expect
    .poll(() => documentColours(other))
    .toEqual(records[0]!.versions.light!.colours);
  await other.close();
});

test("keeps an offline selection and sends it when the preferences route returns", async ({
  page,
}) => {
  await mockPreferences(page);
  let available = false;
  const changes: unknown[] = [];
  await page.route("**/api/v1/auth/preferences", (route) => {
    if (!available) return route.fulfill({ status: 503 });
    if (route.request().method() === "PATCH") {
      changes.push(route.request().postDataJSON());
      return route.fulfill({ status: 204 });
    }
    return route.fulfill({ json: { theme_id: null } });
  });
  await openAppearance(page);
  const { chooser } = await openChooser(page);
  await pressControl(page, card(chooser, "Sample Plain 1"));
  await expect(card(chooser, "Sample Plain 1")).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  expect(changes).toEqual([]);
  await expect(chooser.getByRole("button", { name: "Undo" })).toHaveCount(0);
  await page.reload();
  await expect(page.getByText("Sample Plain 1", { exact: true })).toBeVisible();
  available = true;
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect.poll(() => changes).toEqual([{ theme_id: "sample-plain-1" }]);
});

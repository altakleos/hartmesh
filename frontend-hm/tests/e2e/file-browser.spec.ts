import { expect, test, type Page } from "@playwright/test";

import { refreshAccount } from "../e2e-real-backend/utils/compose-agents";

import { installLegacyReportPlugin } from "./utils/legacy-report-plugin";
import { mockLangGraphAPI } from "./utils/mock-api";

const long = "文".repeat(240),
  title = "Quarterly summary.pdf";
const makeFile = (path: string) => ({
  path,
  name: path.split("/").at(-1)!,
  size: 4831,
  modified: 1730000000,
  virtual_path: "/mnt/user-data/files/" + path,
  url: "/api/files/" + path,
});
async function setup(
  page: Page,
  paths: string[],
  partial = false,
  directFolders = false,
) {
  const files = paths.map(makeFile);
  const operations = directFolders ? ["select", "folder"] : ["select"];
  mockLangGraphAPI(page, { threads: [], files });
  await installLegacyReportPlugin(page);
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        file_browser: {
          versions: [1],
          storage_mode: "ordinary",
          operations: { personal: operations, shared: operations, agent: [] },
        },
        agents_api: { enabled: true },
        agent_instances: { enabled: false },
        storage_spaces: {
          enabled: false,
          state: "off",
          reason: null,
          own: "ready",
          user_spaces: false,
        },
      },
    }),
  );
  await page.route("**/api/files", (route) =>
    route.fulfill({ json: { files, count: files.length, truncated: partial } }),
  );
}
function fileRow(page: Page, name: string) {
  return page
    .getByRole("link")
    .filter({ has: page.getByText(name, { exact: true }) });
}

function filePreview(page: Page, name: string) {
  return page.getByRole("region", { name, exact: true });
}

async function openActions(page: Page, name: string) {
  await fileRow(page, name).click();
  const detail = filePreview(page, name);
  await expect(detail).toBeVisible();
  await detail.getByRole("button", { name: "More", exact: true }).click();
  return page.getByRole("dialog", { name, exact: true });
}

for (const width of [320, 360, 390, 430, 768, 1024, 1280, 1440]) {
  test(
    `visible file row, wrapping path and nested navigation at ${width}px`,
    { tag: width < 768 ? "@phone" : [] },
    async ({ page }) => {
      await page.setViewportSize({
        width,
        height: width === 320 ? 568 : width === 768 ? 1024 : 800,
      });
      const folder = long + "/" + long;
      await setup(page, [folder + "/" + title]);
      await page.goto(
        "/workspace/files?view=browser&folder=" + encodeURIComponent(folder),
      );
      if (width === 320)
        await page.addStyleTag({ content: "html{font-size:200%}" });
      const row = fileRow(page, title);
      await expect(row).toBeVisible({ timeout: 90_000 });
      const rowBox = await row.boundingBox();
      expect(rowBox!.width).toBeGreaterThanOrEqual(44);
      expect(rowBox!.height).toBeGreaterThanOrEqual(width < 768 ? 44 : 36);
      const path = page.getByRole("navigation", {
        name: "Where this folder is",
      });
      const crumbs = path.getByRole("link", { name: long, exact: true });
      await expect(crumbs).toHaveCount(2);
      for (const crumb of await crumbs.all()) {
        await expect(crumb).toHaveText(long);
        expect((await crumb.boundingBox())!.height).toBeGreaterThanOrEqual(
          width < 768 ? 44 : 36,
        );
      }
      await expect(page.getByRole("button", { name: "Full path" })).toHaveCount(
        0,
      );
      await expect(row).toHaveAttribute(
        "href",
        /\/workspace\/files\?folder=.*&file=/,
      );
      await row.evaluate((element) => element.focus({ preventScroll: true }));
      await page.keyboard.press("Enter");
      await expect(filePreview(page, title)).toBeVisible();
      await page.goBack();
      await expect(row).toBeFocused();
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= window.innerWidth + 1,
        ),
      ).toBe(true);
    },
  );
}
test("bounded search and Back preserve a later result's row control", async ({
  page,
}) => {
  const paths = Array.from(
    { length: 105 },
    (_, i) => "reports/report-" + String(i).padStart(3, "0") + ".txt",
  );
  await setup(page, paths, true);
  await page.goto("/workspace/files");
  await expect(
    page.getByRole("link", { name: "reports Folder" }),
  ).toBeVisible();
  await page
    .getByRole("searchbox", { name: "Search My files" })
    .fill("report-");
  await page
    .getByRole("button", { name: "Show 100 more", exact: true })
    .click();
  const parent = fileRow(page, "report-103.txt");
  await expect(parent).toContainText("In reports");
  await parent.click();
  await expect(page).toHaveURL(/folder=reports&file=reports%2Freport-103/);
  await page.goBack();
  await expect(page.getByRole("searchbox")).toHaveValue("report-");
  await expect(parent).toBeFocused();
});
for (const [area, directFolders] of [
  ["personal", false],
  ["personal", true],
  ["shared", false],
  ["shared", true],
] as const) {
  test(`opening the current containing folder in ${area} preserves the search on Back (${directFolders ? "folder read" : "loaded list"})`, async ({
    page,
  }) => {
    const paths = ["reports/match.txt", "reports/sibling.txt"];
    const files = paths.map((path) => ({
      ...makeFile(path),
      ...(area === "shared" && {
        published_at: null,
        published_by: null,
        from_thread_id: null,
        can_remove: false,
      }),
    }));
    await setup(page, paths, false, directFolders);
    if (area === "shared") {
      await page.route("**/api/shared", (route) =>
        route.fulfill({
          json: { files, count: files.length, truncated: false },
        }),
      );
    }
    if (directFolders) {
      await page.route(
        `**/api/file-browser/v1/${area}/folder?path=reports`,
        (route) =>
          route.fulfill({
            json: {
              files: files.map((file) => ({ ...file, kind: "file" })),
              truncated: false,
            },
          }),
      );
    }
    const params = new URLSearchParams({ folder: "reports" });
    if (area === "shared") params.set("tab", area);
    const href = "/workspace/files?" + params.toString();
    await page.goto(href);
    const query = page.getByRole("searchbox");
    const sibling = fileRow(page, "sibling.txt");
    const match = fileRow(page, "match.txt");
    await expect(sibling).toBeVisible();
    await query.fill("match");
    await expect(sibling).toHaveCount(0);
    await expect(match).toContainText("In reports");
    await match.click();
    await expect(filePreview(page, "match.txt")).toBeVisible();
    await expect(page).toHaveURL(new RegExp("[?&]file=reports%2Fmatch\\.txt$"));
    await page.goBack();
    await expect(query).toHaveValue("match");
    await expect(match).toBeFocused();
    await expect(sibling).toHaveCount(0);
    await page.goForward();
    await expect(filePreview(page, "match.txt")).toBeVisible();
    await page.goBack();
    await expect(query).toHaveValue("match");
    await query.fill("");
    await expect(sibling).toBeVisible();
  });
}
test("saved classic URLs use the browser and unavailable destructive actions send no request", async ({
  page,
}) => {
  await setup(page, ["report.pdf"]);
  await page.route("**/api/file-browser/v1/personal/selection?**", (route) =>
    route.fulfill({
      json: {
        ...makeFile("report.pdf"),
        kind: "file",
        revision: "e".repeat(64),
      },
    }),
  );
  const writes: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "DELETE") writes.push(r.url());
  });
  await page.goto("/workspace/files?view=classic");
  const actions = await openActions(page, "report.pdf");
  await expect(
    actions.getByRole("button", { name: /Delete|Remove/ }),
  ).toHaveCount(0);
  await expect(actions).toContainText("Everyone at the company");
  await page.keyboard.press("Escape");
  await expect(
    page.getByRole("link", { name: "Use classic file view" }),
  ).toHaveCount(0);
  expect(writes).toEqual([]);
});

test.describe("touch file browser", () => {
  test.use({
    hasTouch: true,
    userAgent:
      "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile Safari",
    viewport: { width: 390, height: 844 },
  });
  test(
    "opens the browser by default and preserves a saved folder URL",
    { tag: "@phone" },
    async ({ page }) => {
      await setup(page, ["papers/note.txt"]);
      await page.goto("/workspace/files");
      await expect(
        page.getByRole("link", { name: "Use file browser" }),
      ).toHaveCount(0);
      await page
        .getByRole("link", { name: "papers Folder", exact: true })
        .click();
      await expect(page).toHaveURL(/folder=papers/);
      await page.goto("/workspace/files?view=classic&folder=papers");
      await expect(fileRow(page, "note.txt")).toBeVisible();
    },
  );
});

async function managedShared(page: Page) {
  await setup(page, ["report.txt"]);
  const entry = {
    ...makeFile("report.txt"),
    published_by: "default",
    published_at: "2026-10-01T00:00:00Z",
    from_thread_id: null,
    can_remove: true,
    publication_id: "b".repeat(32),
  };
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        file_browser: {
          versions: [1],
          storage_mode: "spaces",
          operations: {
            personal: ["select"],
            shared: ["select", "remove"],
            agent: [],
          },
        },
        storage_spaces: {
          enabled: true,
          state: "ready",
          reason: null,
          own: "ready",
          user_spaces: true,
        },
      },
    }),
  );
  await page.route("**/api/shared", (route) =>
    route.fulfill({ json: { files: [entry], count: 1, truncated: false } }),
  );
  return entry;
}

test("Shared confirmation sends the observed revision and disables removal after a worker refuses the guarded route", async ({
  page,
}) => {
  const entry = await managedShared(page);
  const posts: unknown[] = [],
    deletes: string[] = [];
  const revision = "1".repeat(64);
  await page.route("**/api/file-browser/v1/shared/selection?**", (route) =>
    route.fulfill({ json: { ...entry, revision } }),
  );
  await page.route("**/api/file-browser/v1/shared/remove", (route) => {
    posts.push(route.request().postDataJSON());
    return route.fulfill({ status: 404, json: { detail: "Not Found" } });
  });
  page.on("request", (r) => {
    if (r.method() === "DELETE") deletes.push(r.url());
  });
  await page.goto("/workspace/files?tab=shared&view=browser");
  await openActions(page, "report.txt");
  await page
    .getByRole("button", { name: /^Remove from Company shared/ })
    .click();
  const confirmation = page.getByRole("dialog", {
    name: "Remove this file from Company shared?",
  });
  await expect(confirmation).toContainText("report.txt");
  await confirmation
    .getByRole("button", { name: "Remove", exact: true })
    .click();
  await expect(confirmation).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Remove", exact: true }),
  ).toHaveCount(0);
  expect(posts).toEqual([
    {
      path: "report.txt",
      expected_revision: revision,
      expected_publication_id: entry.publication_id,
      operation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
    },
  ]);
  expect(deletes).toEqual([]);
});

async function mockPublication(
  page: Page,
  entry: Awaited<ReturnType<typeof managedShared>> & { revision: string },
  removals: unknown[],
) {
  let published = false;
  await page.route("**/api/file-browser/v1/personal/selection?**", (r) =>
    r.fulfill({
      json: {
        ...makeFile("report.txt"),
        kind: "file",
        revision: "a".repeat(64),
        shared:
          published && !removals.length
            ? { ...entry, current: true }
            : undefined,
      },
    }),
  );
  await page.route("**/api/shared/publish", (route) => {
    published = true;
    return route.fulfill({ status: 201, json: entry });
  });
}

test("Undo uses the original confirmed created copy and its actual destination", async ({
  page,
}) => {
  const entry = await managedShared(page);
  const revision = "2".repeat(64),
    posts: unknown[] = [];
  await mockPublication(
    page,
    { ...entry, path: "Filed/report.txt", revision },
    posts,
  );
  await page.route("**/api/file-browser/v1/shared/remove", (route) => {
    posts.push(route.request().postDataJSON());
    return route.fulfill({ status: 204 });
  });
  await page.goto("/workspace/files?view=browser");
  await openActions(page, "report.txt");
  await page.getByRole("button", { name: "Share with everyone" }).click();
  await expect(
    page.getByText("Shared with everyone at the company."),
  ).toBeVisible();
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect.poll(() => posts.length).toBe(1);
  expect(posts[0]).toEqual({
    path: "Filed/report.txt",
    expected_revision: revision,
    expected_publication_id: entry.publication_id,
    operation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
  });
});

for (const width of [360, 1280]) {
  test.describe(`notice above file details at ${width}px`, () => {
    test.use({
      viewport: { width, height: width === 360 ? 640 : 800 },
      hasTouch: width === 360,
    });

    test(
      "Undo leaves the details open",
      { tag: width === 360 ? "@phone" : [] },
      async ({ page }) => {
        await page.clock.install();
        const entry = await managedShared(page);
        const revision = "3".repeat(64),
          removals: unknown[] = [];
        await mockPublication(page, { ...entry, revision }, removals);
        await page.route("**/api/file-browser/v1/shared/remove", (route) => {
          removals.push(route.request().postDataJSON());
          return route.fulfill({ status: 204 });
        });
        await page.goto("/workspace/files?view=browser");
        const actions = await openActions(page, "report.txt");
        const details = filePreview(page, "report.txt");
        const share = actions.getByRole("button", {
          name: "Share with everyone",
        });
        await share.click();
        const undo = details.getByRole("button", { name: "Undo", exact: true });
        await expect(undo).toBeVisible();
        await expect(undo).toHaveCSS("pointer-events", "auto", {
          timeout: 1200,
        });
        await page.clock.fastForward(10_000);
        await expect(undo).toBeVisible();
        await expect
          .poll(() =>
            undo.evaluate((button) => {
              const rect = button.getBoundingClientRect();
              const misses: Array<{ x: number; y: number; target?: string }> =
                [];
              const xMid = (rect.left + rect.right) / 2;
              const yMid = (rect.top + rect.bottom) / 2;
              for (const x of [rect.left + 1, xMid, rect.right - 1]) {
                for (const y of [rect.top + 1, yMid, rect.bottom - 1]) {
                  // The button is rounded. Probe its edges and center inside the shape.
                  if (x !== xMid && y !== yMid) continue;
                  const target = document.elementFromPoint(x, y);
                  if (!button.contains(target))
                    misses.push({
                      x,
                      y,
                      target: target?.outerHTML.slice(0, 120),
                    });
                }
              }
              return misses;
            }),
          )
          .toEqual([]);
        const center = await undo.boundingBox();
        expect(center).not.toBeNull();
        const { x, y, width: w, height: h } = center!;
        if (width === 360) await page.touchscreen.tap(x + w / 2, y + h / 2);
        else await page.mouse.click(x + w / 2, y + h / 2);
        const confirmation = page.getByText("No longer shared with everyone.");
        await expect(confirmation).toBeVisible();
        await page.clock.fastForward(6500);
        await expect(confirmation).toBeVisible();
        await expect(details).toBeVisible();
        expect(removals).toEqual([
          {
            path: entry.path,
            expected_revision: revision,
            expected_publication_id: entry.publication_id,
            operation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
          },
        ]);
        await page.goBack();
        await expect(details).toBeHidden();
      },
    );
  });
}

test("Chinese details preserve keyboard focus and full names in forced colors", async ({
  page,
  context,
  baseURL,
}) => {
  await context.addCookies([{ name: "locale", value: "zh-CN", url: baseURL! }]);
  await page.emulateMedia({
    colorScheme: "dark",
    forcedColors: "active",
    reducedMotion: "reduce",
  });
  await setup(page, ["报告.txt"]);
  await page.route("**/api/file-browser/v1/personal/selection?**", (route) => {
    const path = new URL(route.request().url()).searchParams.get("path");
    expect(path).toBe("报告.txt");
    return route.fulfill({
      json: {
        ...makeFile("报告.txt"),
        kind: "file",
        revision: "a".repeat(64),
        shared: null,
      },
    });
  });
  await page.goto("/workspace/files?view=browser");
  await expect(page).toHaveTitle("文件 - HartMesh");
  const bar = page.locator("header").filter({
    has: page.locator("[data-sidebar=trigger]"),
  });
  await expect(bar.getByText("文件", { exact: true })).toBeVisible();
  await expect(bar.getByRole("link")).toHaveCount(0);
  const more = fileRow(page, "报告.txt");
  await expect(more).toBeVisible();
  await more.evaluate((element) => element.focus({ preventScroll: true }));
  await page.keyboard.press("Enter");
  await expect(filePreview(page, "报告.txt")).toContainText(
    "只有你可以打开此文件。",
  );
  await page.goBack();
  await expect(more).toBeFocused();
});

for (const access of [
  "reader",
  "different publisher",
  "operator file",
  "omitted identity",
] as const) {
  test(`Shared removal respects ${access}`, async ({ page }) => {
    const entry = await managedShared(page);
    const operator = access === "operator file";
    await page.route("**/api/v1/auth/me", (route) =>
      route.fulfill({
        json: {
          id: "default",
          email: "default@test.local",
          system_role: operator ? "admin" : "user",
          needs_setup: false,
          permissions:
            access === "reader"
              ? ["threads:read"]
              : ["threads:read", "threads:delete", "threads:write"],
        },
      }),
    );
    const selected = {
      ...entry,
      publication_id: operator
        ? null
        : access === "omitted identity"
          ? undefined
          : entry.publication_id,
      can_remove: access !== "different publisher",
    };
    await page.route("**/api/shared", (route) =>
      route.fulfill({
        json: { files: [selected], count: 1, truncated: false },
      }),
    );
    await page.route("**/api/file-browser/v1/shared/selection?**", (route) =>
      route.fulfill({ json: { ...selected, revision: "3".repeat(64) } }),
    );
    const posts: unknown[] = [];
    await page.route("**/api/file-browser/v1/shared/remove", (route) => {
      posts.push(route.request().postDataJSON());
      return route.fulfill({ status: 204 });
    });
    await page.goto("/workspace/files?tab=shared&view=browser");
    await expect(fileRow(page, "report.txt")).toBeVisible();
    await refreshAccount(page);
    await fileRow(page, "report.txt").click();
    const more = filePreview(page, "report.txt").getByRole("button", {
      name: "More",
      exact: true,
    });
    const remove = page.getByRole("button", {
      name: /^Remove from Company shared/,
    });
    if (operator) {
      await more.click();
      await remove.click();
      await page
        .getByRole("dialog", { name: "Remove this file from Company shared?" })
        .getByRole("button", { name: "Remove", exact: true })
        .click();
      await expect.poll(() => posts.length).toBe(1);
      await expect(
        page.getByText("Removed report.txt from Company shared", {
          exact: true,
        }),
      ).toBeVisible();
      expect(posts[0]).toMatchObject({
        expected_publication_id: null,
        expected_revision: "3".repeat(64),
        path: "report.txt",
      });
    } else {
      await expect(more).toHaveCount(0);
      await expect(remove).toHaveCount(0);
      expect(posts).toEqual([]);
    }
  });
}

test("missing a Shared row keeps other eligible publications removable", async ({
  page,
}) => {
  const entry = await managedShared(page),
    other = {
      ...entry,
      path: "other.txt",
      name: "other.txt",
      publication_id: "f".repeat(32),
    };
  await page.route("**/api/shared", (route) =>
    route.fulfill({
      json: { files: [entry, other], count: 2, truncated: false },
    }),
  );
  await page.route("**/api/file-browser/v1/shared/selection?**", (route) =>
    new URL(route.request().url()).searchParams.get("path") === "report.txt"
      ? route.fulfill({
          status: 404,
          json: { detail: "Resource or file is unavailable" },
        })
      : route.fulfill({ json: { ...other, revision: "a".repeat(64) } }),
  );
  await page.goto("/workspace/files?tab=shared&view=browser");
  await openActions(page, "report.txt");
  const refused = page.waitForResponse(
    (r) => r.status() === 404 && r.url().includes("/shared/selection"),
  );
  await page
    .getByRole("dialog")
    .getByRole("button", { name: /^Remove from Company shared/ })
    .click();
  await refused;
  await page.keyboard.press("Escape");
  await page.goBack();
  await openActions(page, "other.txt");
  await page
    .getByRole("button", { name: /^Remove from Company shared/ })
    .click();
  await expect(
    page.getByRole("dialog", { name: "Remove this file from Company shared?" }),
  ).toContainText("other.txt");
});

test("keyboard navigation works without a pointer or a versioned Gateway", async ({
  page,
}) => {
  await setup(page, ["folder/note.txt"]);
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        storage_spaces: {
          enabled: false,
          state: "off",
          reason: null,
          own: "ready",
          user_spaces: false,
        },
      },
    }),
  );
  await page.goto("/workspace/files?view=classic&folder=folder");
  const menu = fileRow(page, "note.txt");
  await expect(menu).toBeVisible();
  await menu.evaluate((element) => element.focus({ preventScroll: true }));
  await page.keyboard.press("Enter");
  await expect(filePreview(page, "note.txt")).toBeVisible();
  await expect(page).toHaveURL(/folder=folder&file=folder%2Fnote/);
  await page.goBack();
  await expect(menu).toBeFocused();
});

for (const area of ["personal", "shared"] as const) {
  test(`loads only the current ${area} folder until a bounded search starts`, async ({
    page,
  }) => {
    await setup(page, [], false, true);
    const flat: string[] = [],
      folders: string[] = [];
    const filesURL = area === "personal" ? "files" : "shared";
    await page.route("**/api/" + filesURL, (route) => {
      flat.push(route.request().url());
      return route.fulfill({
        json: {
          files: [makeFile("docs/another/search-result.txt")],
          count: 1,
          truncated: true,
        },
      });
    });
    let deny = false;
    await page.route(
      "**/api/file-browser/v1/" + area + "/folder?*",
      (route) => {
        const folder = new URL(route.request().url()).searchParams.get("path")!;
        folders.push(folder);
        if (deny)
          return route.fulfill({
            status: 403,
            json: { detail: "Access refused" },
          });
        return route.fulfill({
          json: {
            files: folder
              ? [{ ...makeFile("docs/inside.txt"), kind: "file" }]
              : [
                  {
                    name: "docs",
                    path: "docs",
                    kind: "directory",
                    modified: 0,
                    size: 0,
                  },
                ],
            truncated: false,
          },
        });
      },
    );
    await page.goto(
      "/workspace/files" + (area === "shared" ? "?tab=shared" : ""),
    );
    await page.getByRole("link", { name: "docs Folder", exact: true }).click();
    await expect(fileRow(page, "inside.txt")).toBeVisible();
    expect(flat).toHaveLength(0);
    expect(folders).toContain("");
    expect(folders).toContain("docs");
    const search = page.getByRole("searchbox");
    await search.fill("search-result");
    await expect(fileRow(page, "search-result.txt")).toBeVisible();
    await expect(
      page.getByText("Only the first 1 files are listed here."),
    ).toBeVisible();
    expect(flat).toHaveLength(1);
    await search.fill("");
    await expect(fileRow(page, "inside.txt")).toBeVisible();
    deny = true;
    await page.reload();
    await expect(
      page.getByText("You no longer have access to this location."),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Try again", exact: true }),
    ).toBeVisible();
    await expect(fileRow(page, "inside.txt")).toHaveCount(0);
    expect(flat).toHaveLength(1);
  });
}

test("distinguishes unverified, missing and unsupported folders without a flat path retry", async ({
  page,
}) => {
  await setup(page, [], false, true);
  let flat = 0;
  await page.route("**/api/files", (route) => {
    flat++;
    return route.fulfill({ json: { files: [], count: 0, truncated: false } });
  });
  await page.route("**/api/file-browser/v1/personal/folder?*", (route) => {
    const path = new URL(route.request().url()).searchParams.get("path");
    if (path === "uncertain")
      return route.fulfill({ json: { files: [], truncated: true } });
    return route.fulfill({
      status: 404,
      json: {
        detail: path === "gone" ? { code: "folder-unavailable" } : "Not Found",
      },
    });
  });
  await page.goto("/workspace/files?folder=uncertain");
  await expect(
    page.getByText(
      "The scan reached its limit before finding a visible entry.",
    ),
  ).toBeVisible();
  await expect(page.getByText("This folder is empty.")).toHaveCount(0);
  await page.goto("/workspace/files?folder=gone");
  await expect(
    page.getByText("This folder is no longer here.", { exact: false }),
  ).toBeVisible();
  await page.goto("/workspace/files?folder=absent");
  await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
  await expect(
    page.getByText("This folder is no longer here.", { exact: false }),
  ).toHaveCount(0);
  expect(flat).toBe(0);
});

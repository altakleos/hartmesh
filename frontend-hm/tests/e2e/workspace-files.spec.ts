import { expect, test, type Page } from "@playwright/test";

import { installLegacyReportPlugin } from "./utils/legacy-report-plugin";
import { mockLangGraphAPI } from "./utils/mock-api";
import { pressControl } from "./utils/pressable-target";

const testFile = "Budget notes.txt";

function file(path: string, fileNumber = 0) {
  return {
    path,
    name: path.split("/").at(-1)!,
    size: 4000 + fileNumber,
    modified: 1730000000 + fileNumber,
    virtual_path: "/mnt/user-data/files/" + path,
    url: "/api/files/" + path,
  };
}

async function listFiles(page: Page, paths: string[]) {
  const files = paths.map(file);
  mockLangGraphAPI(page, { threads: [], files });
  await installLegacyReportPlugin(page);
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: false },
        storage_spaces: { enabled: false, state: "off", own: "ready" },
        file_browser: {
          versions: [1],
          storage_mode: "ordinary",
          operations: { personal: ["select"], shared: ["select"], agent: [] },
        },
      },
    }),
  );
  await page.route("**/api/files", (route) =>
    route.fulfill({ json: { files, count: files.length, truncated: false } }),
  );
  await page.route("**/api/files/**", (route) =>
    route.fulfill({
      contentType: "text/plain",
      body: "The example budget is ready.",
    }),
  );
}

test(
  "moves between places with arrows and browser Back",
  { tag: ["@phone", "@workspace-smoke"] },
  async ({ page }) => {
    await listFiles(page, [testFile]);
    await page.route("**/api/shared", (route) =>
      route.fulfill({ json: { files: [], count: 0, truncated: false } }),
    );
    await page.goto("/workspace/files?tab=unknown");
    const pageHeading = page.getByRole("heading", { level: 1 });
    await expect(pageHeading).toHaveText(["Files"]);
    const personal = page.getByRole("tab", { name: "My files" });
    const shared = page.getByRole("tab", { name: "Company shared" });
    const synths = page.getByRole("tab", { name: "Synths" });
    await expect(personal).toHaveAttribute("aria-selected", "true");
    await expect(synths).toBeVisible();
    await expect(page.getByText("Locations", { exact: true })).toHaveCount(0);
    const personalFile = page.getByRole("link", { name: new RegExp(testFile) });
    await expect(personalFile).toBeVisible();
    await personal.evaluate((element) =>
      element.focus({ preventScroll: true }),
    );
    await page.keyboard.press("ArrowRight");
    await expect(shared).toBeFocused();
    await expect(shared).toHaveAttribute("aria-selected", "true");
    await expect(pageHeading).toHaveText(["Files"]);
    await expect(page.getByText("Nothing is shared yet.")).toBeVisible();
    await page.goBack();
    await expect(personal).toHaveAttribute("aria-selected", "true");
    await expect(personalFile).toBeVisible();
    await pressControl(page, synths);
    await expect(synths).toHaveAttribute("aria-selected", "true");
    await expect(pageHeading).toHaveText(["Files"]);
    await expect(
      page.getByText("Each synth keeps its own files.", { exact: false }),
    ).toBeVisible();
  },
);

test(
  "restores each folder row when navigating back and lists the location of a search result",
  { tag: ["@phone", "@workspace-smoke"] },
  async ({ page }) => {
    await listFiles(page, [`Projects/North/${testFile}`, "Projects/Other.txt"]);
    await page.goto("/workspace/files");
    const first = page.getByRole("link", { name: "Projects Folder" });
    const second = page.getByRole("link", { name: "North Folder" });
    await pressControl(page, first);
    await pressControl(page, second);
    await expect(
      page.getByRole("heading", { name: "North", exact: true }),
    ).toBeVisible();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(["North"]);
    await expect(
      page.getByRole("navigation", { name: "Where this folder is" }),
    ).toBeVisible();
    await page.goBack();
    await expect(second).toBeFocused();
    await page.goBack();
    await expect(first).toBeFocused();
    const search = page.getByRole("searchbox", { name: "Search My files" });
    await search.fill("Budget");
    const match = page.getByRole("link", { name: /Budget notes/ });
    await expect(match).toContainText("In Projects › North");
    await pressControl(page, match);
    await expect(
      page.getByRole("region", { name: "Contents of the file" }),
    ).toContainText("The example budget is ready.");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText([
      testFile,
    ]);
    if (page.viewportSize()!.width < 1024) {
      await expect(
        page.getByRole("link", { name: "Back to North" }),
      ).toBeVisible();
    } else {
      await expect(
        page.getByRole("link", { name: "Back to Projects" }),
      ).toBeVisible();
      await expect(
        page
          .getByRole("navigation", { name: "Where this folder is" })
          .getByRole("link", { name: "North" }),
      ).toBeVisible();
    }
    await page.goBack();
    await expect(search).toHaveValue("Budget");
    await expect(match).toBeFocused();
    await search.fill("does not exist");
    await expect(page.getByText(/No file here matches/)).toBeVisible();
    await page.getByRole("button", { name: "Clear the search" }).click();
    await expect(search).toHaveValue("");
    if (page.viewportSize()!.width < 1024) {
      await search.fill("Budget");
      await pressControl(page, match);
      await pressControl(
        page,
        page.getByRole("link", { name: "Back to North" }),
      );
      await expect(page).toHaveURL(/folder=Projects%2FNorth$/);
      await expect(
        page.getByRole("heading", { name: "North", exact: true }),
      ).toBeVisible();
    }
  },
);

test(
  "shows the next hundred files and focuses the first newly shown row",
  { tag: ["@phone", "@workspace-smoke"] },
  async ({ page }) => {
    await listFiles(
      page,
      Array.from(
        { length: 250 },
        (_, index) => `Record ${index.toString().padStart(3, "0")}.txt`,
      ),
    );
    await page.goto("/workspace/files");
    const rows = page.getByRole("tabpanel").locator("[data-file-control]");
    await expect(rows).toHaveCount(100);
    await page.getByRole("button", { name: "Show 100 more" }).click();
    await expect(rows).toHaveCount(200);
    await expect(rows.nth(100)).toBeFocused();
  },
);

for (const width of [360, 1024, 1280]) {
  test(
    `keeps the file inside the product and restores its row at ${width}px`,
    { tag: "@workspace-smoke" },
    async ({ page }) => {
      await page.setViewportSize({ width, height: width === 360 ? 640 : 800 });
      await listFiles(page, [
        testFile,
        ...Array.from({ length: 30 }, (_, i) => `Example ${i}.txt`),
      ]);
      await page.goto("/workspace/files");
      const row = page.getByRole("link", { name: new RegExp(testFile) });
      await row.evaluate((element) =>
        element.scrollIntoView({ block: "center" }),
      );
      const before = await row.evaluate(
        (element) => element.closest("[data-file-list-scroll]")?.scrollTop,
      );
      await expect(row).toHaveAttribute("href", /\/workspace\/files\?file=/);
      await pressControl(page, row);
      const heading = page.getByRole("heading", {
        name: testFile,
        exact: true,
      });
      await expect(heading).toBeFocused();
      await expect(page.getByRole("heading", { level: 1 })).toHaveText([
        testFile,
      ]);
      if (width === 360) {
        await expect(row).toBeHidden();
      } else {
        await expect(row).toHaveAttribute("aria-current", "true");
        expect(
          (await page.getByRole("tablist").locator("..").boundingBox())?.width,
        ).toBe(400);
      }
      await page.reload();
      await expect(heading).toBeVisible();
      await expect(page.getByRole("heading", { level: 1 })).toHaveText([
        testFile,
      ]);
      await page.goBack();
      await expect(row).toBeFocused();
      await expect
        .poll(() =>
          row.evaluate(
            (element) => element.closest("[data-file-list-scroll]")?.scrollTop,
          ),
        )
        .toBe(before);
    },
  );
}

async function managedWorkspace(page: Page) {
  await listFiles(page, [testFile]);
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: false },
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
          own: "ready",
          user_spaces: true,
        },
      },
    }),
  );
  return {
    ...file(testFile),
    path: `Filed/${testFile}`,
    published_by: "Synthetic member",
    published_by_id: "default",
    published_at: "2026-10-02T12:00:00Z",
    from_thread_id: null,
    can_remove: true,
    publication_id: "c".repeat(32),
    revision: "d".repeat(64),
  };
}

async function sharedPersonalFile(
  page: Page,
  current: boolean,
  managed = false,
) {
  if (managed) await managedWorkspace(page);
  else {
    await listFiles(page, [testFile]);
    await page.route("**/api/features", (route) =>
      route.fulfill({
        json: {
          agents_api: { enabled: false },
          storage_spaces: { enabled: false, state: "off", own: "ready" },
          file_browser: {
            versions: [1],
            storage_mode: "ordinary",
            operations: {
              personal: ["select"],
              shared: ["select", "remove"],
              agent: [],
            },
          },
        },
      }),
    );
  }
  const item = file(testFile);
  const shared = {
    path: `Filed/${testFile}`,
    publication_id: "b".repeat(32),
    published_at: "2026-10-02T12:00:00Z",
    current,
    can_remove: true,
    ...(managed && { revision: "d".repeat(64) }),
  };
  const state = { publication: shared as typeof shared | undefined };
  await page.route("**/api/files", (route) =>
    route.fulfill({
      json: {
        files: [{ ...item, shared: state.publication }],
        count: 1,
        truncated: false,
      },
    }),
  );
  await page.route("**/api/file-browser/v1/personal/selection?**", (route) =>
    route.fulfill({
      json: {
        ...item,
        kind: "file",
        revision: "c".repeat(64),
        shared: state.publication,
      },
    }),
  );
  return { state, shared };
}

for (const current of [true, false]) {
  test(
    `reads ${current ? "the current shared copy after reload and in a second session" : "the earlier shared copy from the server"}`,
    { tag: ["@phone", "@workspace-smoke"] },
    async ({ page, browser }) => {
      const read = async (view: Page) => {
        await view.goto("/workspace/files");
        const row = view.getByRole("link", { name: new RegExp(testFile) });
        await expect(row).toContainText(
          current
            ? "Shared with everyone"
            : "An earlier version is shared with everyone",
        );
        await pressControl(view, row);
        await expect(
          view.getByRole("status").filter({
            hasText: current
              ? /Shared with everyone at the company since Oct 2/
              : /as it was on Oct 2.*This file has changed since/,
          }),
        ).toBeVisible();
      };
      await sharedPersonalFile(page, current);
      await read(page);
      if (current) {
        await page.reload();
        await expect(
          page.getByRole("status").filter({
            hasText: /Shared with everyone at the company since Oct 2/,
          }),
        ).toBeVisible();
        const another = await browser.newContext({
          viewport: page.viewportSize() ?? undefined,
        });
        try {
          const secondTab = await another.newPage();
          await sharedPersonalFile(secondTab, true);
          await read(secondTab);
        } finally {
          await another.close();
        }
      }
    },
  );
}

for (const managed of [false, true]) {
  test(
    `stops sharing with one press in ${managed ? "managed" : "ordinary"} storage`,
    { tag: ["@phone", "@workspace-smoke"] },
    async ({ page }) => {
      const { state, shared } = await sharedPersonalFile(page, true, managed);
      const removals: unknown[] = [];
      const endpoint = managed
        ? "**/api/file-browser/v1/shared/remove"
        : "**/api/shared/Filed/*?expected_publication_id=*";
      await page.route(endpoint, (route) => {
        const request = route.request();
        removals.push({
          method: request.method(),
          value: managed
            ? request.postDataJSON()
            : new URL(request.url()).searchParams.get(
                "expected_publication_id",
              ),
        });
        state.publication = undefined;
        return route.fulfill({ status: 204 });
      });
      await page.route("**/api/shared", (route) =>
        route.fulfill({
          json: {
            files: state.publication ? [shared] : [],
            count: state.publication ? 1 : 0,
            truncated: false,
          },
        }),
      );
      await page.goto("/workspace/files");
      await pressControl(
        page,
        page.getByRole("link", { name: new RegExp(testFile) }),
      );
      await expect(
        page.getByRole("link", { name: "Open it in Company shared" }),
      ).toBeVisible();
      const more = page.getByRole("button", { name: "More", exact: true });
      await pressControl(page, more);
      const menu = page.getByRole("dialog", { name: testFile, exact: true });
      await pressControl(
        page,
        menu.getByRole("button", { name: /^Stop sharing with everyone/ }),
      );
      await expect(
        page.getByText(
          "No longer shared with everyone. Your own copy is still here.",
          { exact: true },
        ),
      ).toBeVisible();
      await expect(
        page.getByText("Only you can open this file.", { exact: true }),
      ).toBeVisible();
      await expect(more).toBeFocused();
      await expect(menu).toHaveCount(0);
      expect(removals).toEqual(
        managed
          ? [
              {
                method: "POST",
                value: {
                  path: shared.path,
                  expected_publication_id: shared.publication_id,
                  expected_revision: shared.revision,
                  operation_id: expect.stringMatching(/^[a-f0-9]{32}$/),
                },
              },
            ]
          : [{ method: "DELETE", value: shared.publication_id }],
      );
      await page.goto("/workspace/files?tab=shared");
      await expect(page.getByText("Nothing is shared yet.")).toBeVisible();
    },
  );
}

test(
  "replacing an earlier copy opens the single new publication without Undo",
  { tag: ["@phone", "@workspace-smoke"] },
  async ({ page }) => {
    const { state, shared } = await sharedPersonalFile(page, false, true);
    const requests: unknown[] = [];
    await page.route("**/api/shared/publish", (route) => {
      requests.push(route.request().postDataJSON());
      state.publication = {
        ...shared,
        current: true,
        publication_id: "e".repeat(32),
        published_at: new Date().toISOString(),
      };
      return route.fulfill({
        status: 201,
        json: {
          ...state.publication,
          name: testFile,
          replaced_publication_id: shared.publication_id,
        },
      });
    });
    await page.route("**/api/shared", (route) =>
      route.fulfill({
        json: {
          files: [
            {
              ...file(shared.path),
              ...state.publication,
              published_by_id: "default",
            },
          ],
          count: 1,
          truncated: false,
        },
      }),
    );
    await page.route("**/api/shared/Filed/**", (route) =>
      route.fulfill({
        contentType: "text/plain",
        body: "The totals were checked again.",
      }),
    );
    await page.goto("/workspace/files");
    await pressControl(
      page,
      page.getByRole("link", { name: new RegExp(testFile) }),
    );
    await pressControl(
      page,
      page.getByRole("button", {
        name: "Share this version instead",
        exact: true,
      }),
    );
    await expect(
      page.getByText("Shared with everyone at the company since today.", {
        exact: true,
      }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Undo", exact: true }),
    ).toHaveCount(0);
    const companyCopy = page.getByRole("link", {
      name: "Open it in Company shared",
    });
    await expect(companyCopy).toBeFocused();
    expect(requests).toEqual([{ path: `/mnt/user-data/files/${testFile}` }]);
    await pressControl(page, companyCopy);
    await expect(
      page.getByRole("region", { name: "Contents of the file" }),
    ).toContainText("The totals were checked again.");
    await page.goBack();
    await expect(
      page.getByRole("link", { name: "Open it in Company shared" }),
    ).toBeVisible();
  },
);

test(
  "shares with one press and takes back the exact published copy",
  { tag: ["@phone", "@workspace-smoke"] },
  async ({ page }) => {
    const entry = await managedWorkspace(page);
    const publications: unknown[] = [],
      removals: unknown[] = [];
    await page.route("**/api/file-browser/v1/personal/selection?**", (r) =>
      r.fulfill({
        json: {
          ...file(testFile),
          kind: "file",
          revision: "a".repeat(64),
          shared:
            publications.length > removals.length
              ? { ...entry, current: true }
              : undefined,
        },
      }),
    );
    await page.route("**/api/shared/publish", (route) => {
      publications.push(route.request().postDataJSON());
      return route.fulfill({ status: 201, json: entry });
    });
    await page.route("**/api/file-browser/v1/shared/remove", (route) => {
      removals.push(route.request().postDataJSON());
      return route.fulfill({ status: 204 });
    });
    await page.goto("/workspace/files");
    await pressControl(
      page,
      page.getByRole("link", { name: new RegExp(testFile) }),
    );
    const more = page.getByRole("button", { name: "More", exact: true });
    await pressControl(page, more);
    const share = page
      .getByRole("dialog", { name: testFile, exact: true })
      .getByRole("button", { name: /^Share with everyone/ });
    await expect(share).toBeVisible();
    await page.goBack();
    await expect(share).toHaveCount(0);
    await expect(more).toBeFocused();
    await expect(page).toHaveURL(/file=/);
    await pressControl(page, more);
    await pressControl(page, share);
    await expect(
      page.getByText("Shared with everyone at the company.", { exact: true }),
    ).toBeVisible();
    const undo = page.getByRole("button", { name: "Undo", exact: true });
    await expect(undo).toBeFocused();
    expect(publications).toHaveLength(1);
    await pressControl(page, undo);
    await expect(
      page.getByText("No longer shared with everyone.", { exact: true }),
    ).toBeVisible();
    expect(removals).toEqual([
      {
        path: entry.path,
        expected_revision: entry.revision,
        expected_publication_id: entry.publication_id,
        operation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
      },
    ]);
  },
);

test(
  "keeps the sharing receipt without Undo when it lacks a revision",
  { tag: ["@phone", "@workspace-smoke"] },
  async ({ page }) => {
    const entry = await managedWorkspace(page);
    let attempts = 0;
    await page.route("**/api/file-browser/v1/personal/selection?**", (r) =>
      r.fulfill({
        json: {
          ...file(testFile),
          kind: "file",
          revision: "a".repeat(64),
          shared: attempts > 0 ? { ...entry, current: true } : undefined,
        },
      }),
    );
    await page.route("**/api/shared/publish", (route) => {
      attempts += 1;
      return route.fulfill({ status: 201, json: { ...entry, revision: null } });
    });
    await page.goto("/workspace/files");
    await pressControl(
      page,
      page.getByRole("link", { name: new RegExp(testFile) }),
    );
    const more = page.getByRole("button", { name: "More", exact: true });
    await pressControl(page, more);
    const dialog = page.getByRole("dialog", { name: testFile, exact: true });
    await pressControl(
      page,
      dialog.getByRole("button", { name: /^Share with everyone/ }),
    );
    await expect(dialog).toBeHidden();
    const receipt = page
      .getByRole("status")
      .filter({ hasText: "Shared with everyone at the company." });
    await expect(receipt).toBeVisible();
    await expect(
      receipt.getByRole("button", { name: "Undo", exact: true }),
    ).toHaveCount(0);
    await expect(more).toBeFocused();
    expect(attempts).toBe(1);
  },
);

test(
  "shows a refused share inside the open sheet",
  { tag: ["@phone", "@workspace-smoke"] },
  async ({ page }) => {
    await managedWorkspace(page);
    let attempts = 0;
    await page.route("**/api/file-browser/v1/personal/selection?**", (r) =>
      r.fulfill({
        json: { ...file(testFile), kind: "file", revision: "a".repeat(64) },
      }),
    );
    await page.route("**/api/shared/publish", (route) => {
      attempts += 1;
      return route.fulfill({
        status: attempts === 1 ? 503 : 507,
        json: {
          detail: {
            code: attempts === 1 ? "unavailable" : "files-full",
            message: "Private server diagnostic",
          },
        },
      });
    });
    await page.goto("/workspace/files");
    await pressControl(
      page,
      page.getByRole("link", { name: new RegExp(testFile) }),
    );
    await pressControl(
      page,
      page.getByRole("button", { name: "More", exact: true }),
    );
    const menu = page.getByRole("dialog", { name: testFile, exact: true });
    await pressControl(
      page,
      menu.getByRole("button", { name: /^Share with everyone/ }),
    );
    const retry = menu.getByRole("button", { name: "Try again" });
    await expect(
      menu
        .getByRole("alert")
        .getByText("The file could not be shared, and nothing was changed.", {
          exact: true,
        }),
    ).toBeVisible();
    await expect(menu.getByRole("alert")).toBeFocused();
    await pressControl(page, retry);
    await expect(menu.getByRole("alert")).toContainText(/full/i);
    await expect(menu.getByRole("alert")).toBeFocused();
    await expect(retry).toHaveCount(0);
    await expect(menu).not.toContainText("Private server diagnostic");
    await page.keyboard.press("Escape");
    await expect(menu).toBeHidden();
    await pressControl(
      page,
      page.getByRole("button", { name: "More", exact: true }),
    );
    await expect(
      menu.getByRole("button", { name: /^Share with everyone/ }),
    ).toBeEnabled();
    await expect(menu.getByRole("alert")).toHaveCount(0);
    expect(attempts).toBe(2);
  },
);

test(
  "Back closes a removal question and confirming returns to the next row",
  { tag: ["@phone", "@workspace-smoke"] },
  async ({ page }) => {
    const published = await managedWorkspace(page);
    const first = { ...published, path: testFile };
    const second = {
      ...first,
      ...file("Next file.txt"),
      modified: first.modified - 1,
      can_remove: false,
      publication_id: "a".repeat(32),
    };
    let files = [first, second];
    let removals = 0;
    await page.route("**/api/shared", (route) =>
      route.fulfill({ json: { files, count: files.length, truncated: false } }),
    );
    await page.route("**/api/shared/**", (route) =>
      route.fulfill({ contentType: "text/plain", body: "Shared budget." }),
    );
    await page.route("**/api/file-browser/v1/shared/selection?**", (route) =>
      route.fulfill({ json: first }),
    );
    await page.route("**/api/file-browser/v1/shared/remove", (route) => {
      removals += 1;
      files = [second];
      return route.fulfill({ status: 204 });
    });
    await page.goto("/workspace/files?tab=shared");
    const firstRow = page.getByRole("link", { name: new RegExp(testFile) });
    await pressControl(page, firstRow);
    const more = page.getByRole("button", { name: "More", exact: true });
    const confirmation = page.getByRole("dialog", {
      name: "Remove this file from Company shared?",
    });
    async function ask() {
      await pressControl(page, more);
      await pressControl(
        page,
        page.getByRole("button", { name: /^Remove from Company shared/ }),
      );
      await expect(
        confirmation.getByRole("button", { name: "Cancel", exact: true }),
      ).toBeFocused();
    }
    await ask();
    await expect(confirmation).toContainText("Your own files do not change.");
    await page.keyboard.press("Escape");
    await expect(confirmation).toHaveCount(0);
    await expect(more).toBeFocused();
    await ask();
    await page.goBack();
    await expect(confirmation).toHaveCount(0);
    await expect(more).toBeFocused();
    expect(removals).toBe(0);
    await ask();
    await pressControl(
      page,
      confirmation.getByRole("button", { name: "Remove", exact: true }),
    );
    await expect(firstRow).toHaveCount(0);
    await expect(
      page.getByRole("link", { name: /Next file.txt/ }),
    ).toBeFocused();
    expect(removals).toBe(1);
  },
);

for (const status of [409, 503]) {
  test(
    `a refused removal closes the question and returns focus (${status})`,
    { tag: ["@phone", "@workspace-smoke"] },
    async ({ page }) => {
      const entry = { ...(await managedWorkspace(page)), path: testFile };
      let attempts = 0;
      await page.route("**/api/shared", (route) =>
        route.fulfill({ json: { files: [entry], count: 1, truncated: false } }),
      );
      await page.route("**/api/file-browser/v1/shared/selection?**", (route) =>
        route.fulfill({ json: entry }),
      );
      await page.route("**/api/file-browser/v1/shared/remove", (route) => {
        attempts += 1;
        return route.fulfill({
          status,
          json: { detail: "Private server diagnostic" },
        });
      });
      await page.goto("/workspace/files?tab=shared");
      await pressControl(
        page,
        page.getByRole("link", { name: new RegExp(testFile) }),
      );
      const more = page.getByRole("button", { name: "More", exact: true });
      await pressControl(page, more);
      await pressControl(
        page,
        page.getByRole("button", { name: /^Remove from Company shared/ }),
      );
      const dialog = page.getByRole("dialog", {
        name: "Remove this file from Company shared?",
      });
      await pressControl(
        page,
        dialog.getByRole("button", { name: "Remove", exact: true }),
      );
      await expect(dialog).toBeHidden();
      await expect(
        page.getByText(
          `“${testFile}” could not be removed from Company shared. Try again.`,
          { exact: true },
        ),
      ).toBeVisible();
      await expect(page.getByText("Private server diagnostic")).toHaveCount(0);
      await expect(more).toBeFocused();
      expect(attempts).toBe(1);
      await page.goBack();
      await expect(
        page.getByRole("link", { name: new RegExp(testFile) }),
      ).toBeVisible();
    },
  );
}

test(
  "draws a stored PDF and reads both pages inside the workspace",
  { tag: ["@phone", "@workspace-smoke"] },
  async ({ page }) => {
    const name = "January plan.pdf";
    await listFiles(page, [name]);
    await page.route("**/api/files/January%20plan.pdf", (route) =>
      route.fulfill({
        contentType: "application/pdf",
        path: "tests/fixtures/workspace-preview.pdf",
      }),
    );
    await page.goto("/workspace/files");
    await pressControl(page, page.getByRole("link", { name: /^January plan/ }));
    const preview = page.getByRole("region", { name: "Contents of the file" });
    const canvas = preview.locator("canvas");
    await expect(canvas).toBeVisible();
    await expect(
      preview.getByText("Budget overview", { exact: true }),
    ).toBeVisible();
    await expect(preview.getByText("Page 1 of 2")).toHaveCount(2);
    await expect(preview.getByText("Page 1 of 2").first()).toBeVisible();
    await expect(preview.getByText("Page 1 of 2").last()).toBeVisible();
    const next = preview
      .getByRole("button", {
        name: "Next page",
        exact: true,
      })
      .first();
    await next.evaluate((button) => button.focus({ preventScroll: true }));
    await page.keyboard.press("Enter");
    await expect(
      preview.getByText("Review schedule", { exact: true }),
    ).toBeVisible();
    await expect(preview.getByText("Page 2 of 2")).toHaveCount(2);
    await expect(preview.getByText("Page 2 of 2").first()).toBeVisible();
    await expect(preview.getByText("Page 2 of 2").last()).toBeVisible();
    expect(
      await canvas.evaluate((element: HTMLCanvasElement) => element.width),
    ).toBeGreaterThan(0);
    await expect(page.getByRole("link", { name: "Download" })).toBeVisible();
    expect(page.context().pages()).toHaveLength(1);
  },
);

async function deletablePersonalFiles(page: Page, paths: string[]) {
  await listFiles(page, paths);
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: false },
        storage_spaces: { enabled: false, state: "off", own: "ready" },
        file_browser: {
          versions: [1],
          storage_mode: "ordinary",
          operations: { personal: ["select", "remove"], shared: [], agent: [] },
        },
      },
    }),
  );
  const state = {
    files: paths.map((path, index) => file(path, paths.length - index)),
    revision: "a".repeat(64),
    content: "Original document",
    status: 200,
    deletes: [] as string[],
    selections: 0,
  };
  await page.route("**/api/files", (route) =>
    route.fulfill({
      json: { files: state.files, count: state.files.length, truncated: false },
    }),
  );
  await page.route("**/api/file-browser/v1/personal/selection?**", (route) => {
    const path = new URL(route.request().url()).searchParams.get("path");
    const row = state.files.find((file) => file.path === path);
    state.selections++;
    return row
      ? route.fulfill({
          json: { ...row, kind: "file", revision: state.revision },
        })
      : route.fulfill({ status: 404, json: { detail: "Missing" } });
  });
  await page.route("**/api/files/**", (route) => {
    if (route.request().method() === "GET")
      return route.fulfill({ contentType: "text/plain", body: state.content });
    const url = new URL(route.request().url());
    state.deletes.push(url.searchParams.get("expected_revision") ?? "");
    if (state.status === 409)
      return route.fulfill({ status: 409, json: { code: "file-changed" } });
    const removedPath = decodeURIComponent(
      url.pathname.slice("/api/files/".length),
    );
    state.files = state.files.filter((file) => file.path !== removedPath);
    return route.fulfill({ status: state.status, json: { success: true } });
  });
  return state;
}

async function askToDeletePersonalFile(page: Page) {
  await pressControl(
    page,
    page.getByRole("button", { name: "More", exact: true }),
  );
  await pressControl(page, page.getByRole("button", { name: "Delete…" }));
  return page.getByRole("dialog", { name: "Delete this file?" });
}

test(
  "replaces the file menu with a single deletion question and preserves the file on close",
  { tag: ["@phone", "@workspace-smoke"] },
  async ({ page, hasTouch }) => {
    const state = await deletablePersonalFiles(page, [testFile]);
    await page.goto("/workspace/files");
    await pressControl(
      page,
      page.getByRole("link", { name: new RegExp(testFile) }),
    );
    const more = page.getByRole("button", { name: "More", exact: true });
    for (const dismiss of ["Escape", "Back", "Cancel", "outside"]) {
      const question = await askToDeletePersonalFile(page);
      const cancel = question.getByRole("button", { name: "Cancel" });
      await expect(page.getByRole("dialog")).toHaveCount(1);
      await expect(question.getByText(testFile)).toBeVisible();
      await expect(cancel).toBeFocused();
      if (dismiss === "Escape") await page.keyboard.press("Escape");
      else if (dismiss === "Back") await page.goBack();
      else if (dismiss === "Cancel") await pressControl(page, cancel);
      else {
        const overlay = page.locator('[data-slot="dialog-overlay"]');
        const point = await overlay.evaluate((element) => {
          for (const y of [8, 24, 48]) {
            if (document.elementFromPoint(8, y) === element) return { x: 8, y };
          }
          return null;
        });
        expect(point).not.toBeNull();
        if (hasTouch) await page.touchscreen.tap(point!.x, point!.y);
        else await page.mouse.click(point!.x, point!.y);
      }
      await expect(question).toHaveCount(0);
      await expect(more).toBeFocused();
      await expect(page.getByRole("heading", { name: testFile })).toBeVisible();
    }
    expect(state.deletes).toEqual([]);
  },
);

for (const { status, another } of [
  { status: 200, another: true },
  { status: 200, another: false },
  { status: 404, another: false },
]) {
  test(
    `returns to the ${another ? "next row" : "empty list heading"} with a notice after delete returns ${status}`,
    { tag: ["@phone", "@workspace-smoke"] },
    async ({ page }) => {
      const next = "Later notes.txt";
      const state = await deletablePersonalFiles(
        page,
        another ? [testFile, next] : [testFile],
      );
      state.status = status;
      await page.goto("/workspace/files");
      await pressControl(
        page,
        page.getByRole("link", { name: new RegExp(testFile) }),
      );
      const question = await askToDeletePersonalFile(page);
      await pressControl(
        page,
        question.getByRole("button", { name: "Delete", exact: true }),
      );
      await expect(
        page.getByRole("link", { name: new RegExp(testFile) }),
      ).toHaveCount(0);
      if (another) {
        await expect(
          page.getByRole("link", { name: new RegExp(next) }),
        ).toBeFocused();
      } else {
        await expect(
          page.getByRole("heading", { name: "My files", exact: true }),
        ).toBeFocused();
        await expect(
          page.getByText("Nothing is kept here yet.", { exact: true }),
        ).toBeVisible();
      }
      await expect(
        page.getByText(`Deleted ${testFile}.`, { exact: true }),
      ).toBeVisible();
      expect(state.deletes).toEqual(["a".repeat(64)]);
    },
  );
}

test(
  "keeps the opened revision across a refreshed selection until the user reopens the file",
  { tag: ["@phone", "@workspace-smoke"] },
  async ({ page }) => {
    const state = await deletablePersonalFiles(page, [testFile]);
    await page.goto("/workspace/files");
    await pressControl(
      page,
      page.getByRole("link", { name: new RegExp(testFile) }),
    );
    const contents = page.getByRole("region", { name: "Contents of the file" });
    await expect(contents).toHaveText("Original document");
    const question = await askToDeletePersonalFile(page);
    state.status = 409;
    state.revision = "b".repeat(64);
    state.content = "Updated document";
    const priorSelections = state.selections;
    await page.evaluate(() =>
      window.dispatchEvent(new Event("visibilitychange")),
    );
    await expect.poll(() => state.selections).toBeGreaterThan(priorSelections);
    await pressControl(
      page,
      question.getByRole("button", { name: "Delete", exact: true }),
    );
    await expect(question).toHaveCount(0);
    const warning = page.getByRole("alert").filter({
      hasText: "This file changed after you opened it, so it was not deleted.",
    });
    const reopen = warning.getByRole("button", { name: "Open it again" });
    await expect(reopen).toBeFocused();
    await expect(contents).toHaveText("Original document");
    expect(state.files).toHaveLength(1);
    expect(state.deletes).toEqual(["a".repeat(64)]);
    await pressControl(page, reopen);
    await expect(warning).toHaveCount(0);
    await expect(contents).toHaveText("Updated document");
    await expect(page.getByRole("heading", { name: testFile })).toBeFocused();
    state.status = 200;
    const reopenedQuestion = await askToDeletePersonalFile(page);
    await pressControl(
      page,
      reopenedQuestion.getByRole("button", { name: "Delete", exact: true }),
    );
    await expect(
      page.getByText(`Deleted ${testFile}.`, { exact: true }),
    ).toBeVisible();
    expect(state.deletes).toEqual(["a".repeat(64), "b".repeat(64)]);
  },
);

test(
  "after reloading an open file, Back remembers order and folder focus",
  { tag: ["@phone", "@workspace-smoke"] },
  async ({ page }) => {
    await listFiles(page, ["Journal/a.txt", testFile]);
    await page.route("**/api/file-browser/v1/personal/selection?**", (r) =>
      r.fulfill({
        json: { ...file(testFile), kind: "file", revision: "a".repeat(64) },
      }),
    );
    await page.goto("/workspace/files");
    const order = page.locator('select:has(option[value="largest"])');
    await pressControl(
      page,
      page.getByRole("link", { name: new RegExp(testFile) }),
    );
    const contents = page.getByRole("region", { name: "Contents of the file" });
    await expect(contents).toContainText("The example budget is ready.");
    await page.reload();
    await expect(contents).toContainText("The example budget is ready.");
    await page.goBack();
    await order.selectOption("largest");
    await expect(order).toHaveValue("largest");
    const folder = page.getByRole("link", { name: "Journal Folder" });
    await pressControl(page, folder);
    await expect(
      page.getByRole("heading", { name: "Journal", exact: true }),
    ).toBeVisible();
    await page.goBack();
    await expect(folder).toBeFocused();
    await expect(order).toHaveValue("largest");
  },
);

test(
  "failed reopen distinguishes an unavailable route from a missing file",
  { tag: ["@phone", "@workspace-smoke"] },
  async ({ page }) => {
    const state = await deletablePersonalFiles(page, [testFile]);
    await page.goto("/workspace/files");
    await pressControl(
      page,
      page.getByRole("link", { name: new RegExp(testFile) }),
    );
    const question = await askToDeletePersonalFile(page);
    state.status = 409;
    await pressControl(
      page,
      question.getByRole("button", { name: "Delete", exact: true }),
    );
    const reopen = page.getByRole("button", { name: "Open it again" });
    await expect(reopen).toBeFocused();
    let detail = "Not Found";
    await page.route("**/api/file-browser/v1/personal/selection?**", (r) =>
      r.fulfill({ status: 404, json: { detail } }),
    );
    await pressControl(page, reopen);
    await expect(
      page.getByText("The file details could not be loaded."),
    ).toBeVisible();
    await expect(page.getByText("This file is no longer here.")).toHaveCount(0);
    detail = "File or folder is unavailable";
    await pressControl(page, page.getByRole("button", { name: "Try again" }));
    await expect(
      page.getByRole("heading", { name: "This file is no longer here." }),
    ).toBeFocused();
  },
);

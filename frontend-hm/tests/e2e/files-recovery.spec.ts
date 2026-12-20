import { readFileSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

import { installLegacyReportPlugin } from "./utils/legacy-report-plugin";
import { mockLangGraphAPI } from "./utils/mock-api";
import { pressControl } from "./utils/pressable-target";

function silence() {
  const wav = Buffer.alloc(844, 128);
  wav.write("RIFF");
  wav.writeUInt32LE(836, 4);
  wav.write("WAVEfmt ", 8);
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20);
  wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(8000, 24);
  wav.writeUInt32LE(8000, 28);
  wav.writeUInt16LE(1, 32);
  wav.writeUInt16LE(8, 34);
  wav.write("data", 36);
  wav.writeUInt32LE(800, 40);
  return wav;
}

async function serveFiles(page: Page, ext = "txt", size = 1000) {
  const name = "Survey." + ext;
  const item = {
    path: name,
    name,
    kind: "file",
    size,
    modified: 1741000000,
    virtual_path: "/mnt/user-data/files/" + name,
    url: "/api/files/" + name,
  };
  const state = {
    list: 200,
    facts: 200,
    bytes: 200,
    download: 200,
    own: "ready",
    limited: false,
    reads: 0,
  };
  mockLangGraphAPI(page, { threads: [], files: [item] });
  await installLegacyReportPlugin(page);
  await page.route("**/api/features", (r) =>
    r.fulfill({
      json: {
        storage_spaces: {
          enabled: true,
          state: "ready",
          own: state.own,
          user_spaces: true,
        },
        file_browser: {
          versions: [1],
          storage_mode: "spaces",
          operations: {
            personal: ["folder", "select", "remove"],
            agent: [],
            shared: [],
          },
        },
      },
    }),
  );
  await page.route("**/api/file-browser/v1/personal/folder?**", (r) =>
    r.fulfill({
      status: state.list,
      json: { files: state.limited ? [] : [item], truncated: state.limited },
    }),
  );
  await page.route("**/api/file-browser/v1/personal/selection?**", (r) =>
    r.fulfill({
      status: state.facts,
      json:
        state.facts === 200
          ? { ...item, revision: "a".repeat(64) }
          : { detail: "Resource or file is unavailable" },
    }),
  );
  await page.route("**/api/files/" + name + "*", (r) => {
    const download = new URL(r.request().url()).searchParams.has("download");
    const status = download ? state.download : state.bytes;
    if (!download) state.reads++;
    if (status !== 200)
      return r.fulfill({ status, json: { detail: "Unavailable" } });
    if (ext === "pdf")
      return r.fulfill({
        path: "tests/fixtures/workspace-preview.pdf",
        contentType: "application/pdf",
      });
    if (ext === "png")
      return r.fulfill({
        contentType: "image/png",
        body: Buffer.from(
          "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/aX8AAAAASUVORK5CYII=",
          "base64",
        ),
      });
    if (ext === "webm" || ext === "wav") {
      const data =
        ext === "wav"
          ? silence()
          : readFileSync("tests/fixtures/workspace-sample.webm");
      const range = r.request().headers().range;
      const start = Number(range?.match(/bytes=(\d+)/)?.[1] ?? 0);
      return r.fulfill({
        status: range ? 206 : 200,
        body: data.subarray(start),
        contentType: ext === "wav" ? "audio/wav" : "video/webm",
        headers: {
          "Accept-Ranges": "bytes",
          ...(range
            ? {
                "Content-Range": `bytes ${start}-${data.length - 1}/${data.length}`,
              }
            : {}),
        },
      });
    }
    return r.fulfill({ body: "Sample responses", contentType: "text/plain" });
  });
  const address = "/workspace/files?file=" + name;
  return {
    state,
    open: () => page.goto(address),
    preview: page.getByRole("region", { name: "Contents of the file" }),
  };
}

test.describe("Personal files", { tag: "@workspace-smoke" }, () => {
  test("search and order recover after access returns", async ({ page }) => {
    await serveFiles(page);
    let allowed = false;
    await page.route("**/api/files", (r) =>
      allowed
        ? r.fallback()
        : r.fulfill({ status: 403, json: { detail: "Forbidden" } }),
    );
    await page.goto("/workspace/files");
    const search = page.getByRole("searchbox");
    const order = page.locator('select:has(option[value="largest"])');
    await expect(page.getByText("Survey.txt", { exact: true })).toBeVisible();
    await order.selectOption("largest");
    await pressControl(page, search);
    await page.keyboard.type("s");
    const denied = page.getByText(
      "You no longer have access to this location.",
    );
    await expect(denied).toBeVisible({ timeout: 16000 });
    await expect(search).toHaveCount(0);
    await expect(order).toHaveCount(0);
    allowed = true;
    await pressControl(page, page.getByRole("button", { name: "Try again" }));
    await expect(denied).toBeHidden();
    await expect(search).toHaveValue("");
    await expect(order).toHaveValue("newest");
    await pressControl(page, search);
    await page.keyboard.type("survey");
    await expect(search).toHaveValue("survey");
    await order.selectOption("name");
    await expect(order).toHaveValue("name");
    await expect(page.getByText("Survey.txt", { exact: true })).toBeVisible();
  });
  test("a failed list update keeps the file and can be retried", async ({
    page,
  }) => {
    const { state, open } = await serveFiles(page);
    await open();
    const text = page.getByText("Sample responses");
    await expect(text).toBeVisible();
    state.list = 502;
    await page.evaluate(() =>
      window.dispatchEvent(new Event("visibilitychange")),
    );
    const failed = page
      .getByText("The list could not be updated just now.")
      .locator("visible=true");
    await expect(failed).toBeVisible({ timeout: 16000 });
    await expect(text).toBeVisible();
    state.list = 200;
    await pressControl(page, page.getByRole("button", { name: "Try again" }));
    await expect(failed).toBeHidden();
    await expect(text).toBeVisible();
  });
  test("a direct file address explains account restrictions", async ({
    page,
  }) => {
    const { state, open } = await serveFiles(page);
    state.own = "no-seat";
    await open();
    await expect(
      page
        .getByText(/Files are not available for your account/)
        .locator("visible=true"),
    ).toBeVisible();
    await expect(page.getByText("This file is no longer here.")).toHaveCount(0);
    await expect(page.getByRole("heading", { level: 1 })).toBeFocused();
    state.own = "ready";
    await pressControl(page, page.getByRole("button", { name: "Try again" }));
    await expect(page.getByText("Sample responses")).toBeVisible();
  });
  test("an unrecognized selection 404 leaves the file available to retry", async ({
    page,
  }) => {
    const { state, open } = await serveFiles(page);
    state.limited = true;
    await open();
    await page.route(
      "**/api/file-browser/v1/personal/selection?**",
      (r) =>
        r.fulfill({
          status: 404,
          contentType: "text/html",
          body: "<h1>Unknown route</h1>",
        }),
      { times: 1 },
    );
    await page.reload();
    await expect(
      page.getByText("The file details could not be loaded."),
    ).toBeVisible();
    await expect(page.getByText("This file is no longer here.")).toHaveCount(0);
    await pressControl(page, page.getByRole("button", { name: "Try again" }));
    await expect(page.getByText("Sample responses")).toBeVisible();
  });
  test("a capped folder can open a later file until its selection returns 404", async ({
    page,
  }) => {
    const { state, open } = await serveFiles(page);
    state.limited = true;
    await open();
    await page.reload();
    await expect(page.getByText("Sample responses")).toBeVisible();
    state.facts = 404;
    await page.reload();
    await expect(
      page.getByRole("heading", { name: "This file is no longer here." }),
    ).toBeVisible();
  });
  for (const ext of ["png", "wav", "webm", "pdf"]) {
    test(`a failed ${ext} preview can be read on retry`, async ({ page }) => {
      const { state, open, preview } = await serveFiles(page, ext);
      state.bytes = 500;
      await open();
      const failure = preview.getByText(
        "This file could not be previewed. You can still download it.",
      );
      await expect(failure).toBeVisible();
      const reads = state.reads;
      expect(reads).toBeGreaterThan(0);
      state.bytes = 200;
      await pressControl(
        page,
        preview.getByRole("button", { name: "Try again" }),
      );
      if (ext === "pdf") await expect(preview.locator("canvas")).toBeVisible();
      else if (ext === "png")
        await expect(preview.locator("img")).toHaveJSProperty(
          "naturalWidth",
          1,
        );
      else
        await expect
          .poll(() =>
            preview
              .locator("video,audio")
              .evaluate((e: HTMLMediaElement) => e.readyState),
          )
          .toBeGreaterThan(0);
      expect(state.reads).toBeGreaterThan(reads);
      await expect(failure).toBeHidden();
    });
  }
  test("a failed selection offers retry before actions on the file", async ({
    page,
  }) => {
    const { state, open } = await serveFiles(page, "xlsx");
    state.facts = 500;
    await open();
    await expect(
      page.getByText("The file details could not be loaded."),
    ).toBeVisible();
    const more = page.getByRole("button", { name: "More", exact: true });
    await expect(more).toHaveCount(0);
    state.facts = 200;
    await pressControl(page, page.getByRole("button", { name: "Try again" }));
    await expect(
      page.getByText("Only you can open this file.", { exact: true }),
    ).toBeVisible();
    await expect(more).toBeEnabled();
  });
  test("a colleague's publication is not described as removable on delete", async ({
    page,
  }) => {
    const { open } = await serveFiles(page);
    await page.route("**/api/shared/publish", (r) =>
      r.fulfill({
        json: {
          path: "Survey.txt",
          name: "Survey.txt",
          size: 1000,
          published_at: "2025-02-20T09:30:00Z",
          published_by_id: "another",
          can_remove: false,
          publication_id: "b".repeat(32),
        },
      }),
    );
    await open();
    await expect(
      page.getByText("Only you can open this file.", { exact: true }),
    ).toBeVisible();
    const more = page.getByRole("button", { name: "More", exact: true });
    await pressControl(page, more);
    const sheet = page.getByRole("dialog");
    await expect(sheet).toBeVisible();
    await sheet.evaluate(async (element) => {
      await Promise.allSettled(element.getAnimations().map((a) => a.finished));
    });
    await pressControl(
      page,
      sheet.getByRole("button", { name: /^Share with everyone/ }),
    );
    await expect(sheet).toBeHidden();
    await expect(page.getByText(/Nothing was added/)).toBeVisible();
    await pressControl(page, more);
    await pressControl(page, page.getByRole("button", { name: "Delete…" }));
    const dialog = page.getByRole("dialog", { name: "Delete this file?" });
    await expect(dialog).toBeVisible();
    await expect(dialog).not.toContainText("until you remove it there");
  });
  for (const code of [404, 500]) {
    test(`a download refused with ${code} names the file`, async ({ page }) => {
      const { state, open } = await serveFiles(page);
      state.download = code;
      await open();
      await pressControl(page, page.getByRole("link", { name: "Download" }));
      await expect(
        page.getByText("Survey.txt could not be downloaded. Try again."),
      ).toBeVisible();
    });
  }
});
test("typing a search keeps the open PDF page @file-dock", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  const { open, preview } = await serveFiles(page, "pdf");
  await open();
  await expect(preview.locator("canvas")).toBeVisible();
  await pressControl(
    page,
    preview.getByRole("button", { name: "Next page" }).first(),
  );
  await expect(preview.getByText("Page 2 of 2")).toHaveCount(2);
  const search = page.getByRole("searchbox");
  await pressControl(page, search);
  await page.keyboard.type("truck", { delay: 100 });
  await expect(search).toBeFocused();
  await expect(search).toHaveValue("truck");
  await expect(preview.getByText("Page 2 of 2")).toHaveCount(2);
  await expect(
    preview.getByText("Review schedule", { exact: true }),
  ).toBeVisible();
});

test("a failed search keeps the selected file's sharing status @file-dock", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  const { open } = await serveFiles(page);
  await page.route("**/api/file-browser/v1/personal/selection?**", (r) =>
    r.fulfill({
      json: {
        path: "Survey.txt",
        name: "Survey.txt",
        kind: "file",
        modified: 1741000000,
        size: 1000,
        revision: "a".repeat(64),
        shared: {
          current: true,
          path: "Survey.txt",
          publication_id: "e".repeat(32),
          published_at: "2025-02-20T09:30:00Z",
          can_remove: true,
          revision: "d".repeat(64),
        },
      },
    }),
  );
  await page.route("**/api/files", (r) =>
    r.fulfill({ status: 502, json: { detail: "offline" } }),
  );
  await open();
  const status = page.getByText(/^Shared with everyone at the company since/);
  await expect(status).toBeVisible();
  const search = page.getByRole("searchbox");
  await pressControl(page, search);
  await page.keyboard.type("truck");
  await expect(
    page
      .getByText("The list could not be updated just now.")
      .locator("visible=true"),
  ).toBeVisible({ timeout: 16000 });
  await expect(search).toHaveValue("truck");
  await expect(search).toBeFocused();
  await expect(status).toBeVisible();
  await expect(
    page.getByText(/No file here matches|0 files found/),
  ).toHaveCount(0);
  await pressControl(
    page,
    page.getByRole("button", { name: "More", exact: true }),
  );
  await expect(
    page.getByRole("button", { name: /^Stop sharing/ }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: /^Share with everyone/ }),
  ).toHaveCount(0);
});

test(
  "copy uses all rows after loading a long table",
  { tag: "@workspace-smoke" },
  async ({ page }) => {
    const data = "west,2025,80,39\n".repeat(100000) + "end,2026,2,70";
    const { open, preview } = await serveFiles(page, "csv", data.length);
    await page.addInitScript(() => {
      Object.defineProperty(navigator, "clipboard", {
        value: {
          writeText: async (value: string) => {
            (window as unknown as { clipboardText: string }).clipboardText =
              value;
          },
        },
      });
    });
    await page.route("**/api/files/Survey.csv*", (r) =>
      r.fulfill({ contentType: "text/csv", body: data }),
    );
    await open();
    await expect(page.getByText(/Showing the first/)).toBeVisible();
    await expect(preview.locator("pre")).not.toContainText("end,2026");
    await pressControl(
      page,
      page.getByRole("button", { name: "Load full file" }),
    );
    await expect(preview.locator("pre")).toContainText("end,2026");
    await pressControl(
      page,
      page.getByRole("button", { name: "More", exact: true }),
    );
    await pressControl(
      page,
      page.getByRole("button", { name: "Copy the text" }),
    );
    expect(
      await page.evaluate(
        (text) =>
          (window as unknown as { clipboardText: string }).clipboardText ===
          text,
        data,
      ),
    ).toBe(true);
  },
);

test(
  "Markdown keeps a single page heading and usable table controls",
  { tag: "@workspace-smoke" },
  async ({ page, hasTouch }) => {
    const { open, preview } = await serveFiles(page, "md");
    await page.route("**/api/files/Survey.md*", (r) =>
      r.fulfill({
        contentType: "text/markdown",
        body: "# Details\n\n|Region|Results|\n|---|---|\n|Central|38|\n",
      }),
    );
    await open();
    await expect(
      preview.getByRole("heading", { level: 2, name: "Details" }),
    ).toBeVisible();
    await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
    for (const title of ["Copy table", "Download table", "View fullscreen"]) {
      const control = preview.locator('button[title="' + title + '"]');
      await expect(control).toBeAttached();
      const size = await control.boundingBox();
      expect(Math.min(size!.width, size!.height)).toBeGreaterThanOrEqual(
        hasTouch ? 44 : 36,
      );
    }
  },
);

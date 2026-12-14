import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

const note = "/mnt/user-data/outputs/delivery-note.md";
const sheet = "/mnt/user-data/outputs/stock-count.xlsx";
const publicationId = "00000000-0000-0000-0000-0000000000bd";
const revision = "a".repeat(64);
const noteBody =
  "Hello,\n\nThe delivery is ready for Thursday. Please check the loading schedule before sending your confirmation.\n\nThanks,\n\nThe operations team";

async function setup(page: Page) {
  const writes: { operation: string; body: unknown }[] = [];
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Delivery arrangements",
        messages: [
          {
            type: "human",
            id: "request",
            content:
              "Prepare a delivery note and a worksheet of stock to reorder.",
          },
          {
            type: "ai",
            id: "reply",
            content: "The note and the worksheet are ready.",
            additional_kwargs: { presented_files: [note, sheet] },
          },
        ],
        artifacts: [note, sheet],
      },
    ],
  });
  await page.route("**/api/plugins", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        storage_spaces: {
          enabled: true,
          state: "ready",
          own: "ready",
          user_spaces: true,
          reason: null,
        },
        file_browser: {
          versions: [1],
          storage_mode: "spaces",
          operations: {
            personal: ["select", "folder"],
            shared: ["select", "folder", "remove"],
            agent: [],
          },
        },
      },
    }),
  );
  for (const path of [note, sheet]) {
    const name = path.split("/").at(-1)!;
    await page.route(
      `**/api/threads/${MOCK_THREAD_ID}/artifacts${path}*`,
      (route) => {
        const download = new URL(route.request().url()).searchParams.has(
          "download",
        );
        return route.fulfill({
          contentType: download ? "application/octet-stream" : "text/plain",
          headers: download
            ? { "Content-Disposition": `attachment; filename="${name}"` }
            : { ETag: `"${revision}"` },
          body: path === note ? noteBody : "Spreadsheet bytes",
        });
      },
    );
  }
  await page.route("**/api/shared/publish", (route) => {
    writes.push({ operation: "publish", body: route.request().postDataJSON() });
    return route.fulfill({
      status: 201,
      json: {
        path: "delivery-note.md",
        name: "delivery-note.md",
        size: noteBody.length,
        modified: 1,
        virtual_path: "/mnt/user-data/shared/delivery-note.md",
        url: "/api/shared/delivery-note.md",
        published_by: "default",
        published_at: "2026-01-01T12:00:00Z",
        from_thread_id: MOCK_THREAD_ID,
        can_remove: true,
        publication_id: publicationId,
        revision,
      },
    });
  });
  await page.route("**/api/file-browser/v1/shared/remove", (route) => {
    writes.push({ operation: "remove", body: route.request().postDataJSON() });
    return route.fulfill({ status: 204 });
  });
  await page.route(`**/api/threads/${MOCK_THREAD_ID}/files`, (route) => {
    writes.push({ operation: "save", body: route.request().postDataJSON() });
    return route.fulfill({
      json: {
        path: "delivery-note.md",
        name: "delivery-note.md",
        size: noteBody.length,
        modified: 1,
        virtual_path: "/mnt/user-data/files/delivery-note.md",
        url: "/api/files/delivery-note.md",
      },
    });
  });
  await page.route("**/api/file-browser/v1/personal/folder?*", (route) =>
    route.fulfill({ json: { files: [], count: 0, truncated: false } }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  return writes;
}

async function shareNote(page: Page) {
  await page.getByRole("button", { name: "More for this file" }).click();
  await page.getByRole("button", { name: /^Share with everyone/ }).click();
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: "Shared with everyone at the company." }),
  ).toBeVisible();
}

test.use({ reducedMotion: "reduce" });

test(
  "the labeled file actions fit in one row down to 320px",
  { tag: "@phone" },
  async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 640 });
    await setup(page);
    await page
      .getByRole("button", { name: /^Open delivery-note\.md,/ })
      .click();
    const actions = page.getByTestId("returned-file-actions");
    for (const width of [360, 320]) {
      await page.setViewportSize({ width, height: 640 });
      await expect(actions).toBeInViewport({ ratio: 1 });
      const buttons = [
        actions.getByRole("link", { name: "Download" }),
        actions.getByRole("button", { name: "Save to My files" }),
        actions.getByRole("button", { name: "More for this file" }),
      ];
      await expect(buttons[2]!).toHaveText("More");
      const boxes = await Promise.all(
        buttons.map((button) => button.boundingBox()),
      );
      expect(new Set(boxes.map((box) => box!.y)).size).toBe(1);
      for (const box of boxes) {
        expect(box!.width).toBeGreaterThanOrEqual(44);
        expect(box!.height).toBeGreaterThanOrEqual(44);
        expect(box!.x + box!.width).toBeLessThanOrEqual(width);
      }
      expect(
        await page
          .getByTestId("returned-file-view")
          .evaluate((element) => element.scrollWidth),
      ).toBeLessThanOrEqual(width);
    }
  },
);

test(
  "the publication remains in view after 30 seconds, supports Undo and survives reopening",
  { tag: "@phone" },
  async ({ page }) => {
    await page.clock.install();
    const writes = await setup(page);
    const noteCard = page.getByRole("button", {
      name: /^Open delivery-note\.md,/,
    });
    await noteCard.click();
    await shareNote(page);
    await page.clock.fastForward(31_000);
    const undo = page.getByRole("button", { name: "Undo", exact: true });
    await expect(undo).toBeVisible();
    await expect
      .poll(() =>
        undo.evaluate((element) => {
          const { left, top, width, height } = element.getBoundingClientRect();
          return [0.15, 0.32, 0.5, 0.68, 0.85].every((x) =>
            [0.15, 0.5, 0.85].every((y) =>
              element.contains(
                document.elementFromPoint(left + x * width, top + y * height),
              ),
            ),
          );
        }),
      )
      .toBe(true);
    await undo.click();
    await expect(undo).toBeHidden();
    await expect(
      page.getByText("Shared with everyone at the company.", { exact: true }),
    ).toHaveCount(0);
    expect(writes).toEqual([
      { operation: "publish", body: { path: note, thread_id: MOCK_THREAD_ID } },
      {
        operation: "remove",
        body: {
          path: "delivery-note.md",
          expected_publication_id: publicationId,
          expected_revision: revision,
          operation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
        },
      },
    ]);

    await shareNote(page);
    await page
      .getByRole("button", { name: /Back to the conversation|^Close$/ })
      .click();
    await noteCard.click();
    await expect(
      page.getByText("Shared with everyone at the company.", { exact: true }),
    ).toHaveCount(0);
    await page.getByRole("button", { name: "More for this file" }).click();
    await expect(
      page.getByRole("button", { name: "Stop sharing with everyone" }),
    ).toBeVisible();
  },
);

test(
  "saving shows a persistent result with a link to My files",
  { tag: "@phone" },
  async ({ page }) => {
    const writes = await setup(page);
    await page
      .getByRole("button", { name: /^Open delivery-note\.md,/ })
      .click();
    await page.getByRole("button", { name: "Save to My files" }).click();
    await expect(
      page.getByRole("button", { name: "Saved", exact: true }),
    ).toBeDisabled();
    await expect(
      page.getByRole("status").filter({ hasText: "Saved to My files." }),
    ).toBeVisible();
    expect(writes).toEqual([{ operation: "save", body: { path: note } }]);
    await page.getByRole("link", { name: "Open My files" }).click();
    await expect(page).toHaveURL(/\/workspace\/files$/);
  },
);

test(
  "a spreadsheet without a preview remains downloadable",
  { tag: "@phone" },
  async ({ page }) => {
    await setup(page);
    await page
      .getByRole("button", { name: /^Open stock-count\.xlsx,/ })
      .click();
    const contents = page.getByRole("region", { name: "Contents of the file" });
    await expect(
      contents.getByText("This spreadsheet cannot be shown here."),
    ).toBeVisible();
    await expect(
      contents.getByText("Download it to open it in your spreadsheet program."),
    ).toBeVisible();
    const downloading = page.waitForEvent("download");
    await contents.getByRole("link", { name: "Download" }).click();
    expect((await downloading).suggestedFilename()).toBe("stock-count.xlsx");
  },
);

test(
  "the view fills a narrow window and docks at 440px from 1280px",
  { tag: "@phone" },
  async ({ page }) => {
    await setup(page);
    for (const width of [360, 1279, 1280, 1920]) {
      await page.setViewportSize({ width, height: 800 });
      const noteCard = page.getByRole("button", {
        name: /^Open delivery-note\.md,/,
      });
      // Resizing can replace the conversation row before the layout settles.
      // Focus the live keyboard target before sending the native key.
      await expect
        .poll(() =>
          noteCard.evaluate(async (card) => {
            card.focus({ preventScroll: true });
            for (let frame = 0; frame < 15; frame++) {
              await new Promise(requestAnimationFrame);
              if (!card.isConnected || document.activeElement !== card) {
                return false;
              }
            }
            return true;
          }),
        )
        .toBe(true);
      await page.keyboard.press("Enter");
      const viewer = page.getByTestId("returned-file-view");
      await expect(viewer, `file viewer at ${width}px`).toBeVisible();
      await expect
        .poll(async () => Math.round((await viewer.boundingBox())!.width))
        .toBe(width < 1280 ? width : 440);
      if (width >= 1280) {
        expect(
          (await page.locator("#chat").boundingBox())!.width,
        ).toBeGreaterThanOrEqual(320);
      } else {
        const dialog = page.getByRole("dialog");
        await expect(dialog).toBeVisible();
        await expect
          .poll(() =>
            dialog.evaluate((element) =>
              element.contains(document.activeElement),
            ),
          )
          .toBe(true);
      }
      await page.keyboard.press("Escape");
      await expect(viewer).toBeHidden();
      // The preview disappears before the sheet releases its focus scope.
      await expect(
        page.getByRole("dialog", { name: "File preview", includeHidden: true }),
      ).toHaveCount(0);
      await expect(
        noteCard,
        `file opener after Escape at ${width}px`,
      ).toBeFocused();
    }
  },
);

test("keyboard opens a docked file at Close and reaches its other actions before its contents", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await setup(page);
  const card = page.getByRole("button", { name: /^Open delivery-note\.md,/ });
  const view = page.getByTestId("returned-file-view");
  const close = view.getByRole("button", { name: "Close", exact: true });
  for (const activation of ["Enter", "Space"]) {
    await card.press(activation);
    await expect(close).toBeFocused();
    await expect(view.getByText("Hello,", { exact: true })).toBeVisible();
    const controls = [
      view.getByRole("link", { name: "Download" }),
      view.getByRole("button", { name: "Save to My files" }),
      view.getByRole("button", { name: "More for this file" }),
    ];
    for (const control of controls) {
      await page.keyboard.press("Tab");
      await expect(control).toBeFocused();
    }
    await page.keyboard.press("Tab");
    const contents = view.getByRole("region", { name: "Contents of the file" });
    await expect(contents).toBeFocused();
    if (activation === "Enter") await page.keyboard.press("Escape");
    else await close.press("Enter");
    await expect(view).toBeHidden();
    await expect(card).toBeFocused();
  }
});

test("a mouse opens the docked file without moving focus or scrolling the page", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await setup(page);
  const card = page.getByRole("button", { name: /^Open delivery-note\.md,/ });
  await card.scrollIntoViewIfNeeded();
  await card.evaluate((button) => {
    button.addEventListener(
      "click",
      () => {
        button.toggleAttribute(
          "data-natively-focused",
          document.activeElement === button,
        );
      },
      { capture: true, once: true },
    );
  });
  const position = await page.evaluate(() => ({ x: scrollX, y: scrollY }));
  await card.click();
  await expect(page.getByTestId("returned-file-view")).toBeVisible();
  expect(
    await card.evaluate(
      (button) =>
        (document.activeElement === button) ===
        button.hasAttribute("data-natively-focused"),
    ),
  ).toBe(true);
  expect(await page.evaluate(() => ({ x: scrollX, y: scrollY }))).toEqual(
    position,
  );
});

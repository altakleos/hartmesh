import { expect, test, type Locator } from "@playwright/test";

import {
  agent,
  AGENT_ID,
  setupAgents,
  SHARED,
  storedFile,
} from "../e2e-real-backend/utils/compose-agents";

import { observeLibraryWrites, libraryBody } from "./utils/library-body";

const library =
  "/workspace/instances?instance=" + AGENT_ID + "&tab=files&place=library";
for (const reader of [false, true]) {
  test(`library rows open for ${reader ? "a reader" : "the owner"} without editing @phone`, async ({
    page,
  }) => {
    const state = await setupAgents(page, {
      instance: reader ? agent(SHARED) : agent(),
    });
    const names = ["Restocking.txt", "Wholesale.xlsx", "Orders.pdf"];
    state.files.push(
      storedFile("Guides", { kind: "directory" }),
      ...names.map((name) => storedFile(name, { saved_by: "default" })),
    );
    await page.goto(library);
    for (const name of names) {
      const row = page.getByRole("link", { name, exact: true });
      await expect(row).toBeInViewport({ ratio: 1 });
    }
    await page.getByRole("link", { name: "Restocking.txt" }).click();
    await expect(
      page.getByRole("heading", { name: "Restocking.txt" }),
    ).toBeVisible();
    await expect(page.getByText("Fixture contents")).toBeVisible();
    await expect(page.getByRole("textbox", { name: /Text of/ })).toHaveCount(0);
    await page.locator("[data-file-more]").click();
    await expect(
      page.getByRole("button", { name: "Edit", exact: true }),
    ).toHaveCount(reader ? 0 : 1);
    await expect(
      page.getByRole("button", { name: "Copy to My files" }),
    ).toBeVisible();
  });
}
test("adding a file and refusing a file over the limit @phone", async ({
  page,
}) => {
  await setupAgents(page);
  await page.goto(library);
  await page.getByRole("button", { name: "Add", exact: true }).click();
  const choosing = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: /Upload files/ }).click();
  await (
    await choosing
  ).setFiles({
    name: "Restocking.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("March"),
  });
  await expect(
    page.getByRole("link", { name: "Restocking.txt" }),
  ).toBeVisible();
  await page.locator("input[type=file][multiple]").evaluate((el) => {
    const file = new File(["x"], "Oversized.txt");
    Object.defineProperty(file, "size", { value: 64 * 1024 * 1024 + 1 });
    const data = new DataTransfer();
    data.items.add(file);
    (el as HTMLInputElement).files = data.files;
    el.dispatchEvent(new Event("change", { bubbles: true }));
  });
  await expect(
    page.getByText(/Oversized.txt is larger than .*the most one file can be/),
  ).toBeVisible();
});
for (const outcome of ["saved", "copy", "discard", "cancel", "back"]) {
  test(`editing library text: ${outcome} @phone @file-dock`, async ({
    page,
  }) => {
    const state = await setupAgents(page);
    state.files.push(storedFile("Restocking.txt"));
    let content = "Begin";
    const writes: string[] = [];
    await observeLibraryWrites(page);
    await page.route("**/api/file-browser/v1/agents/*/content?**", (route) =>
      route.fulfill({ body: content, contentType: "text/plain" }),
    );
    await page.route("**/home/operations/content?**", async (route) => {
      const q = new URL(route.request().url()).searchParams;
      const path = q.get("path")!;
      writes.push(path);
      if (writes.length === 1) {
        expect(q.get("expected_sha256")).toBe("f".repeat(64));
        if (outcome !== "saved")
          return route.fulfill({
            status: 409,
            json: { reason: "file-changed" },
          });
      } else {
        expect(q.has("expected_sha256")).toBe(false);
        state.files.push(storedFile(path));
      }
      content = (await libraryBody(page, route.request())).toString();
      expect(content).toBe("Check stock");
      state.files[0]!.modified++;
      return route.fulfill({
        json: {
          path,
          sha256: "b".repeat(64),
          size: content.length,
          deduplicated: false,
        },
      });
    });
    await page.goto("/workspace/synths");
    await page.goto(library);
    const closeAndReturn = async () => {
      await activateFileControl(
        page.getByRole("button", {
          name: page.viewportSize()!.width < 1024 ? /^‹/ : "Close this file",
        }),
      );
      await expect(page).toHaveURL(library);
      await expect(
        page.getByRole("link", { name: "Restocking.txt", exact: true }),
      ).toBeVisible();
      await page.goBack();
      await expect(page).toHaveURL(/\/workspace\/synths$/);
    };
    await activateFileControl(
      page.getByRole("link", { name: "Restocking.txt" }),
    );
    await activateFileControl(page.locator("[data-file-more]"));
    await activateFileControl(
      page.getByRole("button", { name: "Edit", exact: true }),
    );
    const field = page.getByRole("textbox", { name: "Text of Restocking.txt" });
    await expect(field).toBeFocused();
    await field.fill("Check stock");
    if (outcome === "back") {
      await page.goBack();
      await expect(
        page.getByRole("button", { name: "Keep editing" }),
      ).toBeVisible();
      await page.getByRole("button", { name: "Keep editing" }).click();
      await expect(field).toHaveValue("Check stock");
      expect(writes).toEqual([]);
      return;
    }
    if (outcome === "cancel") {
      await activateFileControl(
        page.getByRole("button", { name: "Cancel", exact: true }),
      );
      await activateFileControl(
        page.getByRole("button", { name: "Discard your text", exact: true }),
      );
      await expect(field).toHaveCount(0);
      await expect(page.locator("[data-file-more]")).toBeFocused();
      expect(writes).toEqual([]);
      await closeAndReturn();
      return;
    }
    await page.getByRole("button", { name: "Save", exact: true }).click();
    if (outcome !== "saved") {
      await expect(
        page.getByText(
          "This file changed while you were editing. Your text is still here.",
        ),
      ).toBeVisible();
      await expect(field).toHaveValue("Check stock");
      await page
        .getByRole("button", {
          name:
            outcome === "copy"
              ? "Save your text as a copy"
              : "Discard your text",
        })
        .click();
    }
    await expect(field).toHaveCount(0);
    await expect(page.locator("[data-file-more]")).toBeFocused();
    await expect(
      page.getByText(outcome === "discard" ? "Begin" : "Check stock", {
        exact: true,
      }),
    ).toBeVisible();
    expect(writes).toEqual(
      outcome === "copy"
        ? ["Restocking.txt", "Restocking (Copy).txt"]
        : ["Restocking.txt"],
    );
    await closeAndReturn();
  });
}

test("library details cover the workspace only on narrow screens @phone", async ({
  page,
}) => {
  const state = await setupAgents(page, { instance: agent(SHARED) });
  state.files.push(storedFile("Stock.txt"));
  await page.goto("/workspace/synths");
  await page.goto(library);
  const row = page.getByRole("link", { name: "Stock.txt", exact: true });
  await row.evaluate((el) => el.focus({ preventScroll: true }));
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("heading", { name: "Stock.txt", level: 1 }),
  ).toBeFocused();
  await expect(
    page.getByText(/Everyone .* is shared with can open this file\. Made by/),
  ).toBeVisible();
  const narrow = page.viewportSize()!.width < 1024;
  const back = narrow
    ? page.getByRole("button", { name: /^‹/ })
    : page.getByRole("button", { name: "Close this file" });
  if (narrow) {
    await expect(row).toHaveCount(0);
    for (let i = 0; i < 12; i++) {
      await page.keyboard.press("Tab");
      if (await back.evaluate((el) => el === document.activeElement)) break;
      expect(
        await back.evaluate(
          (el) =>
            document.activeElement === document.body ||
            el.parentElement!.contains(document.activeElement),
        ),
      ).toBe(true);
    }
    await expect(back).toBeFocused();
  } else await back.evaluate((el) => el.focus({ preventScroll: true }));
  await page.keyboard.press("Enter");
  await expect(row).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/workspace\/synths$/);
});

test("switching docked files and closing consumes just one file step @file-dock", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  const state = await setupAgents(page, { instance: agent(SHARED) });
  state.files.push(storedFile("First.txt"), storedFile("Second.txt"));
  await page.goto("/workspace/synths");
  await page.goto(library);
  for (const name of ["First.txt", "Second.txt", "Second.txt"]) {
    const link = page.getByRole("link", { name, exact: true });
    await link.evaluate((el) => el.focus({ preventScroll: true }));
    await page.keyboard.press("Enter");
    await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  }
  const close = page.getByRole("button", { name: "Close this file" });
  await close.evaluate((el) => el.focus({ preventScroll: true }));
  await page.keyboard.press("Enter");
  await expect(close).toHaveCount(0);
  await expect(page).toHaveURL(library);
  await page.goBack();
  await expect(page).toHaveURL(/\/workspace\/synths$/);
});

async function activateFileControl(target: Locator) {
  await expect(target).toBeVisible();
  await target.evaluate((el) => el.focus({ preventScroll: true }));
  await target.page().keyboard.press("Enter");
}

for (const confirm of [true, false]) {
  test(`${confirm ? "saving" : "cancelling"} Rename consumes the whole file step @phone @file-dock`, async ({
    page,
  }) => {
    const narrow = page.viewportSize()!.width < 1024;
    const state = await setupAgents(page);
    state.files.push(storedFile("Restocking.txt"));
    await page.route("**/home/operations", (r) => {
      state.files.splice(0, 1, storedFile("Restock.txt"));
      return r.fulfill({ json: { complete: true, path: "Restock.txt" } });
    });
    await page.goto("/workspace/synths");
    await page.goto(library);
    await activateFileControl(
      page.getByRole("link", { name: "Restocking.txt", exact: true }),
    );
    await activateFileControl(page.locator("[data-file-more]"));
    await activateFileControl(page.getByRole("button", { name: /^Rename/ }));
    if (confirm) {
      await page.getByRole("dialog").getByRole("textbox").fill("Restock.txt");
      await activateFileControl(
        page.getByRole("button", { name: "Save", exact: true }),
      );
      await expect(
        page.getByRole("link", { name: "Restock.txt", exact: true }),
      ).toBeVisible();
    } else {
      await activateFileControl(
        page.getByRole("button", { name: "Cancel", exact: true }),
      );
      await expect(
        page.getByRole("button", { name: "Cancel", exact: true }),
      ).toHaveCount(0);
      await activateFileControl(
        page.getByRole("button", { name: narrow ? /^‹/ : "Close this file" }),
      );
    }
    await expect(page).toHaveURL(library);
    await page.goBack();
    await expect(page).toHaveURL(/\/workspace\/synths$/);
  });

  test(`${confirm ? "confirming" : "cancelling"} Delete in conversation files consumes just the file step @phone @file-dock`, async ({
    page,
  }) => {
    const narrow = page.viewportSize()!.width < 1024;
    const state = await setupAgents(page);
    state.conversationFiles.push(storedFile("outputs/Restocking.txt"));
    await page.route("**/remove", (r) => {
      state.conversationFiles.splice(0);
      return r.fulfill({
        json: { complete: true, path: "outputs/Restocking.txt" },
      });
    });
    const conversations = library.replace(
      "place=library",
      "place=conversations",
    );
    await page.goto(conversations);
    await activateFileControl(
      page.getByRole("button", { name: /Guide discussion/ }),
    );
    const fileList = page.url();
    await activateFileControl(
      page.getByRole("button", { name: /Restocking.txt/ }),
    );
    await activateFileControl(page.locator("[data-file-more]"));
    await activateFileControl(page.getByRole("button", { name: /^Delete/ }));
    await activateFileControl(
      page.getByRole("dialog").getByRole("button", {
        name: confirm ? "Delete" : "Cancel",
        exact: true,
      }),
    );
    await expect(
      page.getByRole("button", { name: "Cancel", exact: true }),
    ).toHaveCount(0);
    if (!confirm)
      await activateFileControl(
        page.getByRole("button", { name: narrow ? /^‹/ : "Close this file" }),
      );
    await expect(page).toHaveURL(fileList);
    await page.goBack();
    await expect(page).toHaveURL(conversations);
  });
}

test("saving a conversation file to the library consumes both menu steps @phone @file-dock", async ({
  page,
}) => {
  const state = await setupAgents(page);
  state.conversationFiles.push(storedFile("outputs/Restocking.txt"));
  const conversations = library.replace("place=library", "place=conversations");
  await page.goto(conversations);
  await activateFileControl(
    page.getByRole("button", { name: /Guide discussion/ }),
  );
  const fileList = page.url();
  await activateFileControl(
    page.getByRole("button", { name: /Restocking.txt/ }),
  );
  await activateFileControl(page.locator("[data-file-more]"));
  await activateFileControl(
    page.getByRole("button", { name: /^Save to library/ }),
  );
  await activateFileControl(
    page.getByRole("button", { name: "Save to library", exact: true }),
  );
  await expect(
    page.getByRole("button", { name: /^Save to library/ }),
  ).toHaveCount(0);
  await activateFileControl(
    page.getByRole("button", {
      name: page.viewportSize()!.width < 1024 ? /^‹/ : "Close this file",
    }),
  );
  await expect(page).toHaveURL(fileList);
  await page.goBack();
  await expect(page).toHaveURL(conversations);
});

// Some browsers confine a `fixed` box to a container around it, which would
// leave the window's header over an opened file.
for (const place of ["library", "conversations"] as const) {
  test(`no container is around an opened ${place} file, which covers a phone window @phone`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const state = await setupAgents(page);
    state.files.push(storedFile("Restocking.txt"));
    state.conversationFiles.push(storedFile("outputs/Restocking.txt"));
    await page.goto(library.replace("place=library", `place=${place}`));
    if (place === "library")
      await page.getByRole("link", { name: "Restocking.txt" }).click();
    else {
      await page.getByRole("button", { name: /Guide discussion/ }).click();
      await page.getByRole("button", { name: /Restocking.txt/ }).click();
    }
    const opened = page.getByRole("heading", { name: "Restocking.txt" });
    await expect(opened).toBeVisible();
    expect(
      await opened.evaluate((title) => {
        let panel: Element | null = title;
        while (panel && getComputedStyle(panel).position !== "fixed")
          panel = panel.parentElement;
        if (!panel) return "nothing is fixed";
        const containers: string[] = [];
        for (let box = panel.parentElement; box; box = box.parentElement)
          if (getComputedStyle(box).containerType !== "normal")
            containers.push(box.outerHTML.slice(0, 100));
        const { left, top, width, height } = panel.getBoundingClientRect();
        return {
          containers,
          covers: [left, top, width, height].join(),
          window: [0, 0, window.innerWidth, window.innerHeight].join(),
        };
      }),
    ).toEqual({ containers: [], covers: "0,0,390,844", window: "0,0,390,844" });
  });
}

test("accepting a change of a long path keeps its buttons on the screen at 200% text @phone", async ({
  page,
}) => {
  const state = await setupAgents(page);
  state.recovery = [
    {
      operation_id: "unfinished-save",
      generation: 1,
      action: "write",
      path: `library/${"a1b2c3d4".repeat(4)}/report.txt`,
      place: "library",
      created_at: "2026-02-01T12:00:00Z",
    },
  ];
  await page.setViewportSize({ width: 360, height: 640 });
  await page.goto(library);
  await page.addStyleTag({ content: "html{font-size:200%!important}" });
  const accept = page.getByRole("button", {
    name: "Accept the files as they are",
  });
  await accept.click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("checkbox").check();
  for (const button of [
    dialog.getByRole("button", { name: "Accept the files as they are" }),
    dialog.getByRole("button", { name: "Cancel" }),
  ]) {
    const box = (await button.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(360);
  }
  expect(
    await dialog.evaluate((el) => el.scrollWidth - el.clientWidth),
  ).toBeLessThanOrEqual(0);
});

test("the box to tick is not covered in a low window at 200% text @phone", async ({
  page,
}) => {
  const state = await setupAgents(page);
  state.recovery = [
    {
      operation_id: "unfinished-save",
      generation: 1,
      action: "write",
      path: `library/${"a1b2c3d4".repeat(4)}/report.txt`,
      place: "library",
      created_at: "2026-02-01T12:00:00Z",
    },
  ];
  await page.setViewportSize({ width: 640, height: 360 });
  await page.goto(library);
  await page.addStyleTag({ content: "html{font-size:200%!important}" });
  await page
    .getByRole("button", { name: "Accept the files as they are" })
    .click();
  const box = page.getByRole("dialog").getByRole("checkbox");
  // Where a keyboard reader lands, and where a finger can press it.
  expect(
    await box.evaluate((input) => {
      input.scrollIntoView({ block: "nearest" });
      const rect = input.getBoundingClientRect();
      return (
        document.elementFromPoint(
          rect.x + rect.width / 2,
          rect.y + rect.height / 2,
        ) === input
      );
    }),
  ).toBe(true);
});

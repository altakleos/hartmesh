import { expect, test } from "@playwright/test";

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
for (const outcome of ["saved", "copy", "discard", "back"]) {
  test(`editing library text: ${outcome} @phone`, async ({ page }) => {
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
    await page.goto(library);
    await page.getByRole("link", { name: "Restocking.txt" }).click();
    await page.locator("[data-file-more]").click();
    await page.getByRole("button", { name: "Edit", exact: true }).click();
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
  });
}

import { expect, test, type Page, type Locator } from "@playwright/test";

import { prepareAttention } from "./utils/attention";

const warning = "This page could not be updated just now.";
const home = "/workspace/attention";
const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });
const field = (page: Page) =>
  page.getByRole("textbox", { name: "Your answer" });
async function focus(control: Locator) {
  await control.evaluate((e: HTMLElement) => e.focus({ preventScroll: true }));
  await expect(control).toBeFocused();
}
async function refresh(page: Page) {
  await page.evaluate(() =>
    window.dispatchEvent(new Event("visibilitychange")),
  );
}

async function refuse(page: Page, path: string, drop = false) {
  await page.route(path, (r) =>
    drop ? r.abort("connectionfailed") : r.fulfill({ status: 503, json: {} }),
  );
  await refresh(page);
  await expect(page.getByText(warning, { exact: true }).first()).toBeVisible();
  await expect(button(page, "Try again").first()).toBeVisible();
}
async function recover(page: Page, path: string) {
  await page.unroute(path);
  await refresh(page);
  await expect(page.getByText(warning)).toHaveCount(0);
}
for (const drop of [false, true]) {
  for (const source of ["assignment", "synth", "question", "tab"]) {
    test(`decision survives a failed ${source} read (${drop ? "disconnect" : "503"}) @phone`, async ({
      page,
    }) => {
      const state = await prepareAttention(page, 1);
      const row = state.rows[0]!;
      row.purpose = "decision";
      row.choices = ["West", "East"];
      const synth = "**/api/agent-instances/" + row.instance_id;
      const path =
        source === "synth"
          ? synth
          : source === "question"
            ? "**/api/human-input/" + row.id
            : synth + "/work/" + row.work_id;
      await page.goto(
        source === "tab"
          ? `/workspace/instances?instance=${row.instance_id}&tab=work&work=${row.work_id}`
          : home + "?request=" + row.id,
      );
      const radio = page.getByRole("radio", { name: "East" });
      await focus(radio);
      await page.keyboard.press("Space");
      const note = page.getByRole("textbox", { name: /A note with/ });
      await focus(note);
      await page.keyboard.insertText("Open after lunch");
      await refuse(page, path, drop);
      await expect(note).toBeFocused();
      await expect(note).toHaveValue("Open after lunch");
      await expect(radio).toBeChecked();
      await recover(page, path);
      await expect(note).toBeFocused();
      await expect(radio).toBeChecked();
    });
  }
}
test("the inbox keeps rows and the selected tab during a failed update @phone", async ({
  page,
}) => {
  await prepareAttention(page, 2);
  await page.goto(home);
  const rows = page.locator("[data-input-row]");
  await focus(rows.first());
  const path = "**/api/human-input?*";
  await refuse(page, path);
  await expect(rows).toHaveCount(2);
  await expect(rows.first()).toBeFocused();
  await expect(page.getByRole("tab", { selected: true })).toContainText(
    "Waiting for you",
  );
  await recover(page, path);
});
test("a failed list read leaves the editor and actions available @phone", async ({
  page,
}) => {
  const { rows } = await prepareAttention(page, 1);
  const row = rows[0]!;
  await page.goto(home + "?request=" + row.id);
  await focus(field(page));
  await page.keyboard.insertText("Bay");
  const path = "**/api/agent-instances/*/work?*";
  await refuse(page, path);
  await expect(field(page)).toBeFocused();
  await page.keyboard.insertText(" 5");
  await expect(field(page)).toHaveValue("Bay 5");
  for (const name of [
    "Save only",
    "Save and resume",
    "Add a file",
    "Edit…",
    "Withdraw…",
  ])
    await expect(button(page, name)).toBeEnabled();
  row.state = "closed";
  await page.goto(home + "?request=" + row.id);
  await expect(button(page, "Work on this")).toBeEnabled();
});
for (const first of ["assignment", "question"]) {
  test(`keep the draft when the ${first} updates first @phone`, async ({
    page,
  }) => {
    const { rows } = await prepareAttention(page, 1);
    const old = rows[0]!;
    await page.goto(home + "?request=" + old.id);
    await focus(field(page));
    await page.keyboard.insertText("Bay");
    const next = { ...old, id: "9".repeat(32), question: "Which platform?" };
    let release!: () => void;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    const path =
      first === "assignment"
        ? "**/api/human-input/" + old.id
        : "**/work/" + old.work_id;
    await page.route(path, async (r) => {
      await held;
      await r.fallback();
    });
    const arrived = page.waitForResponse(
      (r) =>
        r
          .url()
          .endsWith("/" + (first === "assignment" ? old.work_id : old.id)) &&
        r.request().method() === "GET",
    );
    old.state = "closed";
    rows.unshift(next);
    await refresh(page);
    await arrived;
    if (first === "assignment")
      await expect(
        page.getByRole("heading", { name: next.question }),
      ).toBeVisible();
    else await expect(button(page, "Save only")).toBeDisabled();
    await expect(field(page)).toBeFocused();
    release();
    await expect(page.locator("[data-question-changed]")).toBeVisible();
    await expect(field(page)).toBeFocused();
    await page.keyboard.insertText(" 8");
    await expect(field(page)).toHaveValue("Bay 8");
  });
}
test("an external answer explains the change and takes focus @phone", async ({
  page,
}) => {
  const { rows } = await prepareAttention(page, 1);
  const row = rows[0]!;
  await page.goto(home + "?request=" + row.id);
  await focus(field(page));
  await page.keyboard.insertText("Bay 1");
  row.state = "answered";
  row.revision++;
  await refresh(page);
  await expect(
    page.getByText("This assignment changed while you were reading it."),
  ).toBeFocused();
  await expect(field(page)).toHaveCount(0);
  await expect
    .poll(() => page.evaluate(() => JSON.stringify(sessionStorage)))
    .not.toContain("Bay 1");
});

test("an attached file survives service errors and disconnections @phone", async ({
  page,
}) => {
  const { rows } = await prepareAttention(page, 1);
  const row = rows[0]!;
  await page.route("**/home/operations/content?*", (r) =>
    r.fulfill({
      json: {
        path: "bay.txt",
        size: 1,
        sha256: "9".repeat(64),
        deduplicated: false,
      },
    }),
  );
  await page.goto(home + "?request=" + row.id);
  await focus(button(page, "Add a file"));
  await page.keyboard.press("Enter");
  await page
    .getByRole("dialog")
    .locator('input[type="file"]')
    .setInputFiles({
      name: "bay.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("5"),
    });
  const chip = button(page, "Remove bay.txt");
  await expect(chip).toBeVisible();
  await focus(field(page));
  await page.keyboard.insertText("Check this");
  const synth = "**/api/agent-instances/" + row.instance_id;
  for (const path of [
    synth,
    synth + "/work/" + row.work_id,
    "**/api/human-input/" + row.id,
  ]) {
    for (const drop of [true, false]) {
      await refuse(page, path, drop);
      await expect(field(page)).toBeFocused();
      await expect(field(page)).toHaveValue("Check this");
      await expect(chip).toBeVisible();
      await recover(page, path);
    }
  }
});

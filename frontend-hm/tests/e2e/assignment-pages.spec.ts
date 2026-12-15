import { expect, test, type Locator, type Page } from "@playwright/test";

import { workRecord } from "../fixtures/agent-work";
import { synthDetail } from "../fixtures/synth";

import { mockLangGraphAPI } from "./utils/mock-api";

const instanceId = "a".repeat(32);
const assignmentList = `/workspace/instances?instance=${instanceId}&tab=work`;

async function prepareAssignments(page: Page) {
  mockLangGraphAPI(page);
  const synth = synthDetail({
    id: instanceId,
    name: "Inventory clerk",
    owner_id: "default",
    creator_id: "default",
    access: "owner",
    home_id: "b".repeat(32),
  });
  const records = Array.from({ length: 8 }, (_, index) => ({
    ...workRecord(),
    id: String(index + 1).repeat(32),
    instance_id: instanceId,
    creator_id: "default",
    objective: `Review parcel ${index + 1}`,
    attempt: null,
  }));
  const opened: string[] = [];
  const saved: Record<string, unknown>[] = [];
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: true },
        agent_instances: {
          enabled: true,
          execution: "ready",
          reason: null,
          synths: { allowed: 8, in_use: 1, per_user: 3, mine: 1 },
        },
        storage_spaces: { enabled: true },
      },
    }),
  );
  await page.route("**/api/agent-instances**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/work")) {
      if (route.request().method() === "POST") {
        const draft = route.request().postDataJSON() as Record<string, unknown>;
        saved.push(draft);
        const record = {
          ...records[0]!,
          id: "c".repeat(32),
          objective: String(draft.objective),
          success_criteria: String(draft.success_criteria),
        };
        records.push(record);
        return route.fulfill({ status: 201, json: record });
      }
      return route.fulfill({ json: { work: records } });
    }
    const work = records.find((record) => path.endsWith(`/work/${record.id}`));
    if (work) {
      opened.push(work.id);
      return route.fulfill({ json: work });
    }
    if (path.includes("/work/"))
      return route.fulfill({ status: 404, json: {} });
    if (path.endsWith("/definition"))
      return route.fulfill({
        json: {
          revision: synth.definition_revision,
          brief: "Track sample parcels.",
          settings: { work_policy: { review_required: true } },
        },
      });
    if (path.endsWith("/lifecycle"))
      return route.fulfill({ json: { operations: [] } });
    if (path.endsWith("/files"))
      return route.fulfill({ json: { files: [], truncated: false } });
    if (path.endsWith("/" + instanceId)) return route.fulfill({ json: synth });
    return route.fulfill({ json: { instances: [synth] } });
  });
  return { records, opened, saved };
}

async function touch(page: Page, control: Locator) {
  const point = await control.evaluate((element) => {
    const bounds = element.getBoundingClientRect();
    const x = bounds.left + bounds.width / 2;
    const y = bounds.top + bounds.height / 2;
    if (!element.contains(document.elementFromPoint(x, y))) {
      throw new Error("The assignment control is outside its pressable area.");
    }
    return { x, y };
  });
  if (await page.evaluate(() => navigator.maxTouchPoints > 0)) {
    await page.touchscreen.tap(point.x, point.y);
  } else {
    await page.mouse.click(point.x, point.y);
  }
}

test("a narrow assignment returns to its row with either back control @phone", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 640 });
  const { records, opened } = await prepareAssignments(page);
  await page.goto(assignmentList);
  const first = page.getByRole("button", { name: /Review parcel 1/ });
  await expect(first).toBeVisible();
  expect(
    await first.evaluate((row) => row.getBoundingClientRect().top),
  ).toBeLessThan(640);
  expect(opened).toEqual([]);
  const listScroll = page.locator("[data-synth-detail-scroll]");
  await listScroll.evaluate((element) => {
    element.scrollTop = 80;
  });
  const saved = await listScroll.evaluate((element) => element.scrollTop);

  await touch(page, first);
  await expect(page).toHaveURL(`${assignmentList}&work=${records[0]!.id}`);
  await expect(
    page.getByRole("heading", {
      name: "Review parcel 1",
      exact: true,
      level: 1,
    }),
  ).toBeFocused();
  await expect(first).toBeHidden();
  await touch(
    page,
    page.getByRole("link", { name: "Assignments", exact: true }),
  );
  await expect(page).toHaveURL(assignmentList);
  await expect(first).toBeFocused();
  await expect
    .poll(() => listScroll.evaluate((element) => element.scrollTop))
    .toBe(saved);

  await first.evaluate((row) => row.focus({ preventScroll: true }));
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(`${assignmentList}&work=${records[0]!.id}`);
  await page.goBack();
  await expect(first).toBeFocused();
  await expect
    .poll(() => listScroll.evaluate((element) => element.scrollTop))
    .toBe(saved);
});

test("the desktop assignment list stays visible and marks the selected row", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1024, height: 800 });
  const { records, opened } = await prepareAssignments(page);
  await page.goto(assignmentList);
  await expect(
    page.getByText("Choose an assignment to read it."),
  ).toBeVisible();
  expect(opened).toEqual([]);

  const first = page.getByRole("button", { name: /Review parcel 1/ });
  await touch(page, first);
  await expect(
    page.getByRole("heading", { name: "Review parcel 1", exact: true }),
  ).toBeFocused();
  await expect(first).toBeVisible();
  await expect(first).toHaveAttribute("aria-current", "true");

  await page.goto(
    `/workspace/instances?instance=${instanceId}&work=${records[1]!.id}`,
  );
  await expect(
    page.getByRole("heading", { name: "Review parcel 2", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: /Review parcel 2/ }),
  ).toHaveAttribute("aria-current", "true");
  await page.goto(`${assignmentList}&work=${"e".repeat(32)}`);
  await expect(
    page.getByRole("heading", {
      name: "This assignment is not available to you.",
    }),
  ).toBeVisible();
  await expect(
    page.getByText(
      "It may belong to a synth that is no longer shared with you, or the address may be wrong.",
    ),
  ).toBeVisible();
});

test("saving validates both required fields and opens the saved assignment @phone", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 640 });
  const { saved } = await prepareAssignments(page);
  await page.goto(assignmentList);
  await page
    .getByRole("button", { name: "New assignment", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "New assignment", exact: true }),
  ).toBeFocused();
  const objective = page.getByRole("textbox", {
    name: "What should be done?",
    exact: true,
  });
  const criteria = page.getByRole("textbox", {
    name: "How will you know it is done?",
    exact: true,
  });
  const submit = page.getByRole("button", {
    name: "Save assignment",
    exact: true,
  });
  await submit.click();
  await expect(page.getByText("Say what should be done.")).toBeVisible();
  await expect(
    page.getByText("Say how you will know it is done."),
  ).toBeVisible();
  await expect(objective).toBeFocused();
  await objective.fill("Compare the parcel totals");
  await submit.click();
  await expect(page.getByText("Say what should be done.")).toBeHidden();
  await expect(criteria).toBeFocused();
  await criteria.fill("List all rows with different totals");
  await submit.click();
  await expect(
    page.getByRole("heading", {
      name: "Compare the parcel totals",
      exact: true,
    }),
  ).toBeFocused();
  await expect(
    page.getByText("Assignment saved.", { exact: true }),
  ).toBeVisible();
  await expect(page).toHaveURL(`${assignmentList}&work=${"c".repeat(32)}`);
  expect(saved).toHaveLength(1);
  expect(saved[0]).toMatchObject({
    objective: "Compare the parcel totals",
    success_criteria: "List all rows with different totals",
  });
});

test("cancel asks before leaving a draft and keeps it on request @phone", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 640 });
  const { saved } = await prepareAssignments(page);
  await page.goto(assignmentList);
  const create = page.getByRole("button", {
    name: "New assignment",
    exact: true,
  });
  await create.click();
  const cancel = page.getByRole("button", { name: "Cancel", exact: true });
  await cancel.click();
  await expect(page).toHaveURL(assignmentList);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await create.click();
  const objective = page.getByRole("textbox", {
    name: "What should be done?",
    exact: true,
  });
  await objective.fill("Check the damaged parcels");
  await cancel.click();
  const dialog = page.getByRole("dialog", {
    name: "Leave without saving the assignment?",
  });
  await expect(
    dialog.getByRole("button", { name: "Keep editing" }),
  ).toBeFocused();
  await dialog.getByRole("button", { name: "Keep editing" }).click();
  await expect(objective).toHaveValue("Check the damaged parcels");
  await expect(cancel).toBeFocused();
  await cancel.click();
  await dialog.getByRole("button", { name: "Leave", exact: true }).click();
  await expect(page).toHaveURL(assignmentList);
  await expect(create).toBeVisible();
  expect(saved).toHaveLength(0);
});

test("an owner confirms the actual local day of the brief change, once @phone", async ({
  page,
}) => {
  const { records } = await prepareAssignments(page);
  const item = records[0]!;
  const changed = "2026-03-03T00:15:00Z";
  const date = await page.evaluate(
    (value) =>
      new Intl.DateTimeFormat("en-US", {
        month: "short",
        day: "numeric",
      }).format(new Date(value)),
    changed,
  );
  Object.assign(item, {
    needs_mandate_reconciliation: true,
    brief_changed_at: changed,
  });
  const commands: unknown[] = [];
  await page.route("**/work/*/commands", async (route) => {
    commands.push(route.request().postDataJSON());
    item.needs_mandate_reconciliation = false;
    await route.fulfill({ json: item });
  });
  await page.goto(assignmentList + "&work=" + item.id);
  const open = page.getByRole("button", { name: "Confirm it still fits" });
  await open.click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText(
    `Inventory clerk's brief changed on ${date}.`,
  );
  const confirm = dialog.getByRole("button", { name: "Confirm it still fits" });
  await confirm.click();
  await expect(dialog.getByRole("alert")).toHaveText("Write a few words.");
  await dialog.getByRole("textbox").fill("The destination is the same");
  await confirm.click();
  await expect(
    page.getByText("Confirmed. The assignment can be worked on again."),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Work on this" }),
  ).toBeVisible();
  expect(commands).toEqual([
    expect.objectContaining({
      action: "reconcile_mandate",
      note: "The destination is the same",
    }),
  ]);
});

test("an unknown brief change day never uses the assignment date @phone", async ({
  page,
}) => {
  const { records } = await prepareAssignments(page);
  const item = records[0]!;
  Object.assign(item, {
    needs_mandate_reconciliation: true,
    brief_changed_at: null,
  });
  await page.goto(assignmentList + "&work=" + item.id);
  const open = page.getByRole("button", { name: "Confirm it still fits" });
  await open.click();
  await expect(page.getByRole("dialog")).toContainText(
    "Inventory clerk's brief changed after this assignment was saved. Read the assignment again.",
  );
  await page.keyboard.press("Escape");
  await expect(open).toBeFocused();
});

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
    if (path.endsWith("/files"))
      return route.fulfill({ json: { files: [], truncated: false } });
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
    if (path.endsWith("/" + instanceId)) return route.fulfill({ json: synth });
    return route.fulfill({ json: { instances: [synth] } });
  });
  return { records, opened, saved, synth };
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

test("withdrawal asks first and reopening needs a reason @phone", async ({
  page,
}) => {
  const { records } = await prepareAssignments(page);
  const item = records[0]!;
  const commands: string[] = [];
  const events: unknown[] = [];
  await page.route("**/work/*/history?**", (route) =>
    route.fulfill({ json: { events } }),
  );
  await page.route("**/work/*/commands", (route) => {
    const { action, note } = route.request().postDataJSON() as {
      action: string;
      note: string;
    };
    commands.push(action);
    Object.assign(item, {
      status: action === "cancel" ? "cancelled" : "open",
      revision: item.revision + 1,
    });
    events.unshift({
      id: action,
      action,
      actor_id: "default",
      created_at: new Date().toISOString(),
      note,
      record: item,
    });
    return route.fulfill({ json: item });
  });
  await page.goto(assignmentList + "&work=" + item.id);
  const dialog = page.getByRole("dialog");
  await page.getByRole("button", { name: "Withdraw…" }).click();
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  expect(commands).toEqual([]);
  await dialog.getByRole("button", { name: "Withdraw", exact: true }).click();
  await expect(page.getByText(/^Withdrawn by you,/)).toBeVisible();
  await page.getByRole("button", { name: "Reopen…" }).click();
  const reopen = dialog.getByRole("button", { name: "Reopen", exact: true });
  await reopen.click();
  await expect(dialog.getByRole("alert")).toHaveText("Say why in a few words.");
  await dialog.getByRole("textbox").fill("More parcels arrived");
  await reopen.click();
  await expect(
    page.getByText(
      "Reopened by you, today. Inventory clerk starts when someone presses Work on this.",
    ),
  ).toBeVisible();
  expect(commands).toEqual(["cancel", "reopen"]);
});

test("a lost acknowledgement retries one creation with its original operation @phone", async ({
  page,
}) => {
  const { records } = await prepareAssignments(page);
  const requests: unknown[] = [];
  await page.route("**/work", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    requests.push(route.request().postDataJSON());
    return requests.length === 1
      ? route.abort("failed")
      : route.fulfill({ json: records[0] });
  });
  await page.goto(assignmentList + "&assignment=new");
  const objective = page.getByLabel("What should be done?");
  await objective.fill("Check the delivery slips");
  await page
    .getByLabel("How will you know it is done?")
    .fill("All vendors are listed");
  await page.getByRole("button", { name: "Save assignment" }).click();
  await expect(
    page.getByText(/It is not confirmed that the assignment was saved/),
  ).toBeVisible();
  await expect(objective).toHaveValue("Check the delivery slips");
  await page.getByRole("button", { name: "Try again", exact: true }).click();
  await expect(page.getByText("Assignment saved.")).toBeVisible();
  expect(requests).toHaveLength(2);
  expect(requests[0]).toEqual(requests[1]);
});

test("paused work explains why and the file picker uses names @phone", async ({
  page,
}) => {
  const { synth, records } = await prepareAssignments(page);
  synth.status = "suspended";
  await page.goto(assignmentList);
  const create = page.getByRole("button", {
    name: "New assignment",
    exact: true,
  });
  await expect(create).toBeDisabled();
  await expect(create).toHaveAccessibleDescription(/Inventory clerk is paused/);
  await page.goto(assignmentList + "&work=" + records[0]!.id);
  await expect(
    page.getByText(/Inventory clerk is paused/).last(),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Work on this" })).toHaveCount(
    0,
  );
  if (page.viewportSize()!.width < 1024)
    await expect(
      page.getByRole("link", { name: "Open its page" }),
    ).toBeVisible();
  synth.status = "active";
  await page.route("**/api/file-browser/v1/agents/*/folder?**", (route) =>
    route.fulfill({
      json: {
        files: [
          {
            kind: "file",
            path: "incoming/manifest.csv",
            name: "manifest.csv",
            size: 12,
          },
        ],
        truncated: false,
      },
    }),
  );
  await page.goto(assignmentList + "&assignment=new");
  await page.getByRole("button", { name: "Add a file" }).click();
  await page.getByRole("button", { name: "manifest.csv" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByText("manifest.csv", { exact: true })).toBeVisible();
  await expect(page.getByText(/incoming\//)).toHaveCount(0);
});

test("editing during work explains the stop and keeps a draft across updates @phone", async ({
  page,
}) => {
  const { records } = await prepareAssignments(page);
  const item = records[0]!;
  const attempt = {
    ...workRecord().attempt!,
    requester_id: "default",
    started_at: "2026-11-04T15:13:00Z",
  };
  Object.assign(item, { attempt });
  const events: unknown[] = [];
  await page.route("**/work/*/history?**", (r) =>
    r.fulfill({ json: { events } }),
  );
  await page.route("**/work/*/commands", (r) => {
    const body = r.request().postDataJSON() as {
      action: string;
      objective: string;
    };
    expect(body.action).toBe("edit");
    Object.assign(item, {
      objective: body.objective,
      attempt: { ...attempt, status: "cancelled" },
      revision: item.revision + 1,
    });
    for (const action of ["activate", "edit", "attempt_settled"])
      events.unshift({
        id: action,
        action,
        actor_id: "default",
        created_at: item.created_at,
        report: { attempt_id: attempt.id },
        record: item,
      });
    return r.fulfill({ json: item });
  });
  await page.goto(assignmentList + "&work=" + item.id);
  await page.getByRole("button", { name: "Edit…", exact: true }).click();
  await expect(page.getByText(/Saving stops that work/)).toBeVisible();
  const field = page.getByLabel("What should be done?");
  await field.fill("Inspect the late delivery");
  const updated = page.waitForResponse((response) =>
    response.url().endsWith("/work/" + item.id),
  );
  item.progress = "One parcel checked";
  await updated;
  await expect(field).toBeFocused();
  await expect(field).toHaveValue("Inspect the late delivery");
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByText("Changes saved.")).toBeVisible();
  await expect(
    page.getByText(
      "Stopped because you edited the assignment. Press Resume to continue with the new version.",
    ),
  ).toBeVisible();
});

test("a refused save keeps both fields and focuses the explanation @phone", async ({
  page,
}) => {
  await prepareAssignments(page);
  await page.route("**/work", (route) =>
    route.fulfill({
      status: 409,
      json: { reason: "storage-busy", detail: "PRIVATE DIAGNOSTIC" },
    }),
  );
  await page.goto(assignmentList + "&assignment=new");
  const objective = page.getByLabel("What should be done?");
  const criteria = page.getByLabel("How will you know it is done?");
  await objective.fill("Check the parts");
  await criteria.fill("Every part has a number");
  await page.getByRole("button", { name: "Save assignment" }).click();
  const alert = page.locator("form [role=alert]");
  await expect(alert).toBeFocused();
  await expect(alert).toBeInViewport({ ratio: 1 });
  await expect(alert).not.toContainText("PRIVATE");
  await expect(objective).toHaveValue("Check the parts");
  await expect(criteria).toHaveValue("Every part has a number");
});

test("a long assignment and its report fit both themes @phone", async ({
  page,
}) => {
  const { records, synth } = await prepareAssignments(page);
  synth.name = "Q".repeat(79);
  const address = "a".repeat(59) + "@example.test";
  records[0]!.creator_id = "person";
  await page.route("**/api/v1/auth/users?**", (r) =>
    r.fulfill({
      json: {
        users: [{ id: "person", name: null, email: address, active: true }],
      },
    }),
  );

  const source = {
    kind: "space_file",
    space_id: synth.home_id,
    path: "library/" + "z".repeat(106) + ".csv",
  };
  const statement = "word ".repeat(384) + "w".repeat(80);
  Object.assign(records[0]!, {
    objective: "Q".repeat(420),
    success_criteria: "V".repeat(420),
    status: "completed",
    review_state: "accepted",
    review: { actor_id: "default", accepted_at: "2026-02-15T21:05:00Z" },
    outcome: {
      id: "answer",
      statement,
      sources: [source],
      evidence_revision: 1,
    },
  });
  await page.goto(assignmentList + "&work=" + records[0]!.id);
  await expect(page.getByText(statement, { exact: true })).toBeVisible();
  await expect(
    page.getByText(source.path.split("/")[1]!, { exact: true }),
  ).toBeVisible();
  await expect(page.getByText(/library\//)).toHaveCount(0);
  await expect(page.getByText(new RegExp(address)).first()).toBeVisible();
  for (const theme of ["light", "dark"]) {
    await page.evaluate((value) => {
      document.documentElement.classList.toggle("dark", value === "dark");
      document.documentElement.dataset.theme = value;
    }, theme);
    for (const [width, height] of [
      [320, 568],
      [360, 640],
      [375, 667],
      [640, 400],
      [768, 1024],
      [1280, 800],
    ] as const) {
      await page.setViewportSize({ width, height });
      await expect
        .poll(() =>
          page.evaluate(() => {
            const scope = document
              .querySelector("[data-assignment-list]")!
              .closest("section[aria-label]")!.parentElement!.parentElement!;
            const tooSmall = matchMedia("(pointer: coarse)").matches ? 44 : 36;
            const failures: string[] = [];
            for (const control of scope.querySelectorAll(
              "button,a,input,textarea,select",
            )) {
              const box = control.getBoundingClientRect();
              if (!box.width || !box.height) continue;
              if (
                box.width < tooSmall - 0.5 ||
                box.height < tooSmall - 0.5 ||
                box.right > innerWidth + 1
              )
                failures.push(
                  control.textContent?.slice(0, 25) ?? control.tagName,
                );
            }
            if (
              document.documentElement.scrollWidth > innerWidth ||
              scope.scrollWidth > scope.clientWidth + 1
            )
              failures.push("overflow");
            return failures;
          }),
        )
        .toEqual([]);
    }
  }
});

for (const [reason, description] of [
  ["capacity", /Another assignment is running/],
  [
    "operator-hold",
    /Synths are paused.*Answers are kept until Inventory clerk can work again/,
  ],
  ["files-full", /files are full/],
  ["busy", /files are being changed/],
  ["pending", /This change is not finished/],
] as const) {
  test(`a start blocked by ${reason} stays keyboard reachable and explains why @phone`, async ({
    page,
  }) => {
    const { records, synth } = await prepareAssignments(page);
    if (reason === "capacity")
      await page.route(/\/work(?:\?.*)?$/, (route) =>
        route.fulfill({
          json: {
            work: records,
            work_capacity: { max: 1, in_use: 1, running: [] },
          },
        }),
      );
    else if (reason === "pending")
      await page.route("**/lifecycle", (route) =>
        route.fulfill({
          json: {
            operations: [
              {
                operation_id: "a".repeat(32),
                action: "pause",
                complete: false,
              },
            ],
          },
        }),
      );
    else if (reason === "busy") Object.assign(synth.home!, { state: "busy" });
    else if (reason === "files-full")
      Object.assign(synth.home!, { files_full: true });
    else
      Object.assign(records[0]!, {
        execution_available: false,
        execution_reason: reason,
      });
    const posts: string[] = [];
    page.on("request", (r) => {
      if (r.method() === "POST" && r.url().includes("/work/"))
        posts.push(r.url());
    });
    await page.goto(assignmentList + "&work=" + records[0]!.id);
    const start = page.getByRole("button", {
      name: "Work on this",
      exact: true,
    });
    await expect(start).toHaveAccessibleDescription(description);
    await expect(start).toHaveAttribute("aria-disabled", "true");
    await start.evaluate((button) =>
      (button as HTMLElement).focus({ preventScroll: true }),
    );
    await expect(start).toBeFocused();
    await page.keyboard.press("Enter");
    await page.keyboard.press("Space");
    await expect(start).toBeFocused();
    expect(posts).toEqual([]);
  });
}
test("the keyboard starts work once and Escape returns to Stop @phone", async ({
  page,
}) => {
  const { records } = await prepareAssignments(page);
  let started = 0;
  await page.route("**/work/*/activate", (route) => {
    started++;
    Object.assign(records[0]!, {
      attempt: {
        ...workRecord().attempt,
        requester_id: "default",
        started_at: "2026-10-02T00:15:00Z",
      },
    });
    return route.fulfill({ json: records[0] });
  });
  await page.goto(assignmentList);
  const control = (name: RegExp) => page.getByRole("button", { name }).first();
  async function enterByTab(el: Locator) {
    await el.waitFor({ state: "visible" });
    for (let i = 0; i < 55; i++) {
      if (await el.evaluate((e) => document.activeElement === e)) break;
      await page.keyboard.press(
        process.platform === "darwin" &&
          page.context().browser()?.browserType().name() === "webkit"
          ? "Alt+Tab"
          : "Tab",
      );
    }
    await expect(el).toBeFocused({ timeout: 1000 });
    await page.keyboard.press("Enter");
  }
  await enterByTab(control(/Review parcel 1/));
  await enterByTab(control(/^Work on this$/));
  await expect(page.locator("[data-assignment-status]")).toBeFocused();
  await enterByTab(control(/^Stop$/));
  await page.getByRole("dialog").waitFor();
  await page.keyboard.press("Escape");
  await expect(control(/^Stop$/)).toBeFocused();
  expect(started).toBe(1);
  if (page.viewportSize()!.width < 1024) {
    await enterByTab(
      page.getByRole("link", { name: "Assignments", exact: true }),
    );
    await expect(control(/Review parcel 1/)).toBeFocused();
  } else await enterByTab(control(/Review parcel 2/));
});

test("saving from the bottom of the desktop form reveals confirmation and start", async ({
  page,
}) => {
  await prepareAssignments(page);
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(assignmentList + "&assignment=new");
  await page.getByLabel("What should be done?").fill("Count parcels");
  await page
    .getByLabel("How will you know it is done?")
    .fill("One total per day");
  await page.locator("[data-synth-detail-scroll]").evaluate((e) => {
    e.scrollTop = e.scrollHeight;
  });
  await touch(
    page,
    page.getByRole("button", { name: "Save assignment", exact: true }),
  );
  await expect(
    page.getByText("Assignment saved.", { exact: true }),
  ).toBeInViewport({ ratio: 1 });
  await expect(
    page.getByRole("button", { name: "Work on this" }),
  ).toBeInViewport({ ratio: 1 });
});

async function waitingAssignment(
  page: Page,
  purpose: "information" | "decision" | "review",
  long = false,
) {
  const { records, synth } = await prepareAssignments(page);
  const item = records[0]!;
  const id = "d".repeat(32);
  const now = "2026-02-15T21:05:00Z";
  const question = {
    id,
    work_id: item.id,
    instance_id: synth.id,
    purpose,
    question: long ? "Q".repeat(4000) : "Which district?",
    reason: "Two districts have stores.",
    expected_response: "A district name.",
    state: "pending",
    choices: long ? ["V".repeat(200)] : ["North", "South"],
    sources: [],
    revision: 2,
    request_revision: 1,
    assignment_revision: item.assignment_revision,
    basis_id: "basis",
    basis_revision: 1,
    updated_at: now,
  };
  if (long) synth.name = "N".repeat(79);
  const report = long
    ? "word ".repeat(384) + "x".repeat(80)
    : "Stock was checked. ".repeat(12).slice(0, 220);
  const file = {
    kind: "space_file",
    space_id: synth.home_id,
    path: "library/" + (long ? "x".repeat(106) : "stock") + ".csv",
  };
  Object.assign(item, {
    human_input_request_id: id,
    ...(purpose === "review"
      ? {
          status: "submitted",
          review_state: "pending",
          outcome: {
            id: "report",
            statement: report,
            sources: [file],
            evidence_revision: 1,
          },
        }
      : {
          status: "blocked",
          blocker: {
            id: "basis",
            kind: purpose,
            revision: 1,
            question: question.question,
          },
        }),
  });
  const responses: Record<string, unknown>[] = [];
  const events: Record<string, unknown>[] = [];
  const calls: string[] = [];
  await page.route("**/api/human-input**", (r) => {
    if (r.request().url().includes("/responses")) {
      if (r.request().method() === "POST") {
        const body = r.request().postDataJSON() as Record<string, unknown>;
        calls.push("answer");
        responses.push({
          sources: [],
          ...body,
          id: "answer",
          actor_id: "default",
          created_at: now,
        });
        if (body.disposition !== "cannot_provide") question.state = "answered";
        item.revision++;
        question.revision++;
        return r.fulfill({ json: question });
      }
      return r.fulfill({ json: { responses, has_more: false } });
    }
    return r.fulfill({
      json: r.request().url().includes(id)
        ? question
        : {
            requests: question.state === "closed" ? [question] : [],
            has_more: false,
          },
    });
  });
  await page.route("**/work/*/history?**", (r) =>
    r.fulfill({ json: { events } }),
  );
  await page.route("**/work/*/commands", (r) => {
    const body = r.request().postDataJSON() as {
      action: string;
      note?: string;
      request_basis?: { response_ids: string[] };
    };
    calls.push(body.action);
    if (body.action !== "changes_requested")
      expect(body.request_basis?.response_ids).toEqual(
        responses.map((v) => v.id),
      );
    question.state = "closed";
    Object.assign(item, {
      human_input_request_id: null,
      status: "open",
      revision: item.revision + 1,
    });
    if (body.action === "accept")
      Object.assign(item, {
        status: "completed",
        review_state: "accepted",
        review: { actor_id: "default", accepted_at: now },
      });
    if (body.action === "changes_requested")
      Object.assign(item, { review_state: "none", outcome: null });
    events.unshift({
      ...body,
      id: "event",
      actor_id: "default",
      record: { ...item },
      created_at: now,
    });
    return r.fulfill({ json: item });
  });
  await page.route("**/work/*/activate", (r) => {
    const body = r.request().postDataJSON() as { expected_revision: number };
    expect(body.expected_revision).toBe(item.revision);
    calls.push("start");
    Object.assign(item, {
      attempt: {
        ...workRecord().attempt,
        requester_id: "default",
        started_at: now,
      },
    });
    return r.fulfill({ json: item });
  });
  return {
    calls,
    responses,
    events,
    question,
    report,
    item,
    synth,
    visit: () => page.goto(assignmentList + "&work=" + item.id),
  };
}
const actButton = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });
async function enter(page: Page, target: Locator, key = "Enter") {
  await expect(target).toBeVisible();
  await target.evaluate((e) =>
    (e as HTMLElement).focus({ preventScroll: true }),
  );
  await page.keyboard.press(key);
}
for (const resume of [true, false]) {
  test(`an owner answers with a choice and ${resume ? "resumes" : "saves only"} @phone`, async ({
    page,
  }) => {
    const { calls, responses, visit } = await waitingAssignment(
      page,
      "information",
    );
    await visit();
    const box = page.getByRole("textbox", {
      name: "Add something (you can leave it empty)",
    });
    await expect(box).toBeVisible();
    for (const label of [
      "Which district?",
      "Why it is needed",
      "What is wanted",
      "Choose one",
      "Everyone Inventory clerk is shared with can read questions and answers.",
    ])
      await expect(page.getByText(label, { exact: true })).toBeVisible();
    for (const name of [
      "Add a file",
      "Save and resume",
      "Save only",
      "I can’t answer",
    ])
      await expect(actButton(page, name)).toBeVisible();
    await expect(page.locator('article a[href*="attention"]')).toHaveCount(0);
    const save = actButton(page, resume ? "Save and resume" : "Save only");
    await enter(page, save);
    await expect(box).toBeFocused();
    await expect(box).toHaveAttribute("aria-invalid", "true");
    await expect(
      page.getByText("Type an answer, choose one or add a file."),
    ).toBeVisible();
    await enter(page, page.getByRole("radio", { name: "North" }), "Space");
    await enter(page, save);
    const status = page.locator("[data-assignment-status]");
    await expect(status).toContainText(
      resume
        ? "It will read your answer."
        : "Your answer is saved. Inventory clerk has not picked this up yet.",
    );
    await expect(status).toBeFocused();
    await expect(actButton(page, resume ? "Stop" : "Resume")).toBeVisible();
    await expect(box).toHaveCount(0);
    await expect(page.getByText(/^You answered,/)).toBeVisible();
    expect(calls).toEqual(resume ? ["answer", "start"] : ["answer"]);
    expect(responses[0]?.choice).toBe("North");
  });
  test(`a decision includes a note and ${resume ? "resumes" : "waits"} @phone`, async ({
    page,
  }) => {
    const { calls, events, visit } = await waitingAssignment(page, "decision");
    await visit();
    const decide = actButton(
      page,
      resume ? "Decide and resume" : "Decide only",
    );
    await enter(page, decide);
    await expect(page.getByRole("radio", { name: "North" })).toBeFocused();
    await expect(
      page.getByText(
        "Choose one, or choose Something else and write your decision.",
      ),
    ).toBeVisible();
    await page.keyboard.press("ArrowDown");
    await page.keyboard.press("ArrowDown");
    const field = page.getByRole("textbox", {
      name: "Your decision, in your words",
    });
    await enter(page, decide);
    await expect(field).toBeFocused();
    await page.keyboard.type("Both");
    await page.keyboard.press("Tab");
    await expect(
      page.getByRole("textbox", { name: /A note with/ }),
    ).toBeFocused();
    await page.keyboard.type("In order");
    await enter(page, decide);
    await expect(
      page.getByText("Both In order", { exact: true }),
    ).toBeVisible();
    if (!resume)
      await expect(page.locator("[data-assignment-status]")).toHaveText(
        /You decided: “Both”. Inventory clerk has not continued yet./,
      );
    expect(events[0]?.note).toBe("Both\n\nIn order");
    expect(calls).toEqual(resume ? ["decide", "start"] : ["decide"]);
  });
  test(`asking for changes and ${resume ? "resuming" : "waiting"} @phone`, async ({
    page,
  }) => {
    const { calls, visit } = await waitingAssignment(page, "review");
    await visit();
    const trigger = actButton(page, "Request changes");
    await enter(page, trigger);
    const field = page.getByRole("textbox", { name: "What should change?" });
    await expect(field).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(trigger).toBeFocused();
    await enter(page, trigger);
    const send = actButton(page, resume ? "Send and resume" : "Send only");
    await enter(page, send);
    await expect(page.getByText("Say what should change.")).toBeVisible();
    await expect(field).toBeFocused();
    await page.keyboard.type("Add totals");
    await enter(page, send);
    await expect(page.getByText("Inventory clerk reports")).toHaveCount(0);
    if (!resume)
      await expect(page.locator("[data-assignment-status]")).toContainText(
        "Changes requested: “Add totals”. Inventory clerk has not started on them.",
      );
    expect(calls).toEqual(
      resume ? ["changes_requested", "start"] : ["changes_requested"],
    );
  });
}
test("a reason leaves the question open @phone", async ({ page }) => {
  const { calls, question, visit } = await waitingAssignment(
    page,
    "information",
  );
  question.choices = [];
  await visit();
  const field = page.getByRole("textbox", { name: "Your answer" });
  await enter(page, actButton(page, "Save only"));
  await expect(field).toBeFocused();
  await expect(page.getByText("Type an answer or add a file.")).toBeVisible();
  const trigger = actButton(page, "I can’t answer");
  for (const close of ["Escape", "Cancel", "Save"]) {
    await enter(page, trigger);
    const why = page.getByRole("textbox", { name: "In a few words, why?" });
    await expect(why).toBeFocused();
    if (close === "Escape") await page.keyboard.press("Escape");
    else await enter(page, actButton(page, close));
    if (close !== "Save") await expect(trigger).toBeFocused();
  }
  await expect(page.getByText("Write a few words.")).toBeVisible();
  await page.keyboard.type("Need the map");
  await enter(page, actButton(page, "Save"));
  await expect(page.locator("[data-assignment-status]")).toContainText(
    "Noted. The question stays open.",
  );
  await expect(page.getByText("Need the map")).toBeVisible();
  await expect(field).toBeVisible();
  await expect(trigger).toHaveCount(0);
  expect(calls).toEqual(["answer"]);
});
test("accepting a report requires reading acknowledgement on the first screen @phone", async ({
  page,
}) => {
  const { visit, calls } = await waitingAssignment(page, "review");
  await visit();
  const accept = actButton(page, "Accept");
  await expect(accept).toBeEnabled();
  await page.evaluate(() => document.fonts.ready);
  await expect(accept).toBeInViewport({ ratio: 1 });
  await touch(page, accept);
  const tick = page.getByRole("checkbox", { name: /I have read this report/ });
  await expect(tick).toBeFocused();
  await expect(page.getByText("Tick the box to accept.")).toBeVisible();
  await page.keyboard.press("Space");
  await enter(page, accept);
  const status = page.locator("[data-assignment-status]");
  await expect(status).toContainText(/Done. Accepted by you,/i);
  await expect(status).toBeFocused();
  expect(calls).toEqual(["accept"]);
});

for (const kind of ["information", "decision", "review"] as const) {
  test(`long ${kind} text wraps and sheet targets fit @phone`, async ({
    page,
  }) => {
    const data = await waitingAssignment(page, kind, true);
    data.item.creator_id = "staff";
    await page.route("**/api/v1/auth/users?**", (r) =>
      r.fulfill({
        json: {
          users: [
            {
              id: "staff",
              name: null,
              email: "a".repeat(59) + "@example.test",
              active: true,
            },
          ],
        },
      }),
    );
    await data.visit();
    const trigger = actButton(
      page,
      kind === "review"
        ? "Request changes"
        : kind === "decision"
          ? "Decide only"
          : "I can’t answer",
    );
    await expect(trigger).toBeEnabled();
    const check = async (selector: string) => {
      const defects = await page
        .locator(selector)
        .first()
        .evaluate((root) => {
          const results: string[] = [];
          if (
            root.scrollWidth > root.clientWidth + 1 ||
            document.documentElement.scrollWidth > innerWidth
          )
            results.push("width");
          const size = matchMedia("(pointer: coarse)").matches ? 44 : 36;
          for (const control of root.querySelectorAll(
            "textarea, input,button",
          )) {
            const target = control.matches(
              "input[type=checkbox],input[type=radio]",
            )
              ? (control.closest("label") ?? control)
              : control;
            const rect = target.getBoundingClientRect();
            if (!rect.width) continue;
            if (
              rect.width < size - 0.5 ||
              rect.height < size - 0.5 ||
              rect.left < 0 ||
              rect.right > innerWidth
            )
              results.push(control.outerHTML.slice(0, 120));
          }
          return results;
        });
      expect(defects).toEqual([]);
    };
    await check("article");
    if (kind !== "decision") {
      await enter(page, trigger);
      await expect(page.getByRole("dialog")).toBeVisible();
      await check('[role="dialog"]');
      await page.keyboard.press("Escape");
      await expect(trigger).toBeFocused();
    }
  });
}

for (const kind of ["decision", "review"] as const) {
  test(`an earlier reply is visible and part of the ${kind} command @phone`, async ({
    page,
  }) => {
    const { responses, calls, visit } = await waitingAssignment(page, kind);
    responses.push({
      id: "one",
      actor_id: "default",
      created_at: "2026-01-02T00:00:00Z",
      text: "Checked both districts",
      sources: [],
    });
    await visit();
    await expect(page.getByText("Checked both districts")).toBeVisible();
    if (kind === "decision") {
      await enter(page, page.getByRole("radio", { name: "North" }), "Space");
      await enter(page, actButton(page, "Decide only"));
    } else {
      await enter(
        page,
        page.getByRole("checkbox", { name: /I have read/ }),
        "Space",
      );
      await enter(page, actButton(page, "Accept"));
    }
    await expect
      .poll(() => calls)
      .toEqual([kind === "decision" ? "decide" : "accept"]);
  });
}

async function prepareLongList(page: Page, long = false) {
  const { records, synth } = await prepareAssignments(page);
  if (long)
    Object.assign(synth, {
      name: "A".repeat(79),
      owner_id: "c".repeat(59) + "@example.test",
      access: "shared",
    });
  const template = records[0]!;
  records.splice(
    0,
    records.length,
    ...Array.from({ length: 75 }, (_, index) => ({
      ...template,
      id: index.toString(16).padStart(32, "0"),
      objective: long ? "F".repeat(420) : "Parcel " + index,
      status:
        index < 2
          ? ("blocked" as const)
          : index < 15
            ? ("open" as const)
            : ("completed" as const),
    })),
  );
  const requests: string[] = [];
  let release!: () => void;
  const wait = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/agent-instances/*/work?*", async (route) => {
    const params = new URL(route.request().url()).searchParams;
    const done = params.get("state") === "finished";
    const rows = records.filter((row) => (row.status === "completed") === done);
    const start = Number(params.get("cursor"));
    const size = Number(params.get("limit"));
    if (start) {
      requests.push(start + ":" + size);
      if (start === 5) await wait;
    }
    await route.fulfill({
      json: {
        work: rows.slice(start, start + size),
        total: done && long ? 10004 : rows.length,
        next_cursor: start + size < rows.length ? String(start + size) : null,
      },
    });
  });
  await page.goto(assignmentList);
  return { requests, release };
}
test("older assignments load once per press and keep the reader's place @phone", async ({
  page,
}) => {
  const { requests, release } = await prepareLongList(page);
  const list = page.locator("[data-assignment-list]");
  const more = list.getByRole("button", { name: /Show older/ });
  await expect(more).toHaveAccessibleName("Show older (55 more)");
  for (const name of ["Waiting for you 2", "Open 13", "Done 60"])
    await expect(list.getByRole("list", { name })).toBeVisible();
  const rows = list.locator("[data-assignment-row]");
  const tab =
    process.platform === "darwin" &&
    page.context().browser()?.browserType().name() === "webkit"
      ? "Alt+Tab"
      : "Tab";
  await rows.first().evaluate((el) => el.focus({ preventScroll: true }));
  for (let i = 0; i < 20; i++) {
    await expect(rows.nth(i)).toBeFocused();
    await page.keyboard.press(tab);
  }
  await expect(more).toBeFocused();
  await page.keyboard.press("Space");
  await expect(list.locator('button[aria-busy="true"]')).toBeDisabled();
  await page.keyboard.press("Enter");
  release();
  for (const count of [50, 45, 40, 35, 15]) {
    await expect(more).toHaveAccessibleName("Show older (" + count + " more)");
    await expect(more).toBeFocused();
    if (count === 45) {
      const last = rows.last();
      await last.evaluate((el) => el.focus({ preventScroll: true }));
      const scroll = page.locator("[data-synth-detail-scroll]");
      const top = await scroll.evaluate(async (el) => {
        let position = el.scrollTop;
        for (let frames = 0; frames < 15; ) {
          await new Promise(requestAnimationFrame);
          frames = el.scrollTop === position ? frames + 1 : 0;
          position = el.scrollTop;
        }
        return position;
      });
      expect(top).toBeGreaterThan(0);
      await page.keyboard.press("Enter");
      await expect(
        page.getByRole("heading", { name: "Parcel 29", exact: true }),
      ).toBeFocused();
      await page.goBack();
      await expect(rows).toHaveCount(30);
      await expect(last).toBeFocused();
      await expect.poll(() => scroll.evaluate((el) => el.scrollTop)).toBe(top);
      await page.keyboard.press(tab);
    }
    await page.keyboard.press("Enter");
  }
  await expect(more).toHaveCount(0);
  await expect(rows).toHaveCount(75);
  await expect(rows.nth(60)).toBeFocused();
  expect(requests).toEqual(["5:5", "10:5", "15:5", "20:5", "25:20", "45:20"]);
});

test("long assignment groups fit narrow and wide screens in both themes @phone", async ({
  page,
}) => {
  await prepareLongList(page, true);
  const list = page.locator("[data-assignment-list]");
  await expect(
    list.getByRole("button", { name: "Show older (9,999 more)" }),
  ).toBeVisible();
  const touchScreen = await page.evaluate(() => navigator.maxTouchPoints > 0);
  for (const width of touchScreen ? [320, 360, 375, 768] : [640, 1280]) {
    await page.setViewportSize({
      width,
      height:
        width === 640
          ? 400
          : width === 320
            ? 568
            : width === 360
              ? 640
              : width === 375
                ? 667
                : 800,
    });
    for (const theme of ["light", "dark"]) {
      await page.evaluate((value) => {
        document.documentElement.classList.toggle("dark", value === "dark");
        document.documentElement.dataset.theme = value;
      }, theme);
      await expect
        .poll(() =>
          list.evaluate(
            (element, min) => {
              const errors: string[] = [];
              if (
                document.documentElement.scrollWidth > innerWidth ||
                element.scrollWidth > element.clientWidth + 1
              )
                errors.push("list overflow");
              for (const control of element.querySelectorAll("button,h2")) {
                const rect = control.getBoundingClientRect();
                if (
                  rect.left < 0 ||
                  rect.right > innerWidth + 1 ||
                  control.scrollWidth > control.clientWidth + 1 ||
                  control.scrollHeight > control.clientHeight + 1 ||
                  (control.matches("button") &&
                    Math.min(rect.width, rect.height) < min)
                )
                  errors.push(control.textContent ?? "");
              }
              return errors;
            },
            touchScreen ? 44 : 36,
          ),
        )
        .toEqual([]);
    }
  }
});

const settledAttempt = {
  ...workRecord().attempt!,
  status: "succeeded",
  settled_at: "2026-02-15T21:05:00Z",
} as const;
const statusBlock = (page: Page) => page.locator("[data-assignment-status]");

for (const purpose of ["decision", "information"] as const) {
  test(`assignment state for a colleague after a saved ${purpose} @phone`, async ({
    page,
  }) => {
    const { item, synth, question, responses, visit } = await waitingAssignment(
      page,
      purpose,
    );
    Object.assign(synth, { access: "shared", owner_id: "other" });
    Object.assign(item, { attempt: settledAttempt });
    if (purpose === "decision") {
      question.state = "closed";
      Object.assign(item, {
        status: "open",
        human_input_request_id: null,
        blocker: {
          ...item.blocker,
          resolution: { actor_id: "other", statement: "South" },
        },
      });
    } else {
      question.state = "answered";
      responses.push({
        id: "answer",
        actor_id: "other",
        text: "South",
        sources: [],
        created_at: question.updated_at,
      });
    }
    await visit();
    await expect(statusBlock(page)).toContainText(
      /Not running\.|answered\. Inventory clerk|decided: /,
    );
    await expect(statusBlock(page)).not.toContainText(
      "stopped without reporting",
    );
  });
  for (const fail of [false, true])
    test(`assignment state for a saved ${purpose} with history ${fail ? "unavailable" : "delayed"} @phone`, async ({
      page,
    }) => {
      const { item, visit } = await waitingAssignment(page, purpose);
      Object.assign(item, { attempt: settledAttempt });
      let release!: () => void;
      const hold = new Promise<void>((resolve) => {
        release = resolve;
      });
      let reads = 0;
      let submit = false;
      await page.route("**/work/*/history?**", async (r) => {
        if (!submit) return r.fallback();
        reads++;
        if (fail) return r.fulfill({ status: 503, json: {} });
        await hold;
        await r.fallback();
      });
      if (purpose === "decision")
        await page.route("**/work/*/commands", async (r) => {
          const body = r.request().postDataJSON() as { note: string };
          Object.assign(item, {
            blocker: {
              ...item.blocker,
              resolution: { actor_id: "default", statement: body.note },
            },
          });
          await r.fallback();
        });
      try {
        await visit();
        await enter(page, page.getByRole("radio", { name: "South" }), "Space");
        submit = true;
        const before = reads;
        await page.evaluate(() => {
          const record = () => {
            const text =
              document.querySelector("[data-assignment-status]")?.textContent ??
              "";
            if (text.includes("stopped without reporting"))
              document.body.dataset.wrongEnding = "true";
          };
          new MutationObserver(record).observe(document.body, {
            subtree: true,
            childList: true,
            characterData: true,
          });
          record();
        });
        await enter(
          page,
          actButton(page, purpose === "decision" ? "Decide only" : "Save only"),
        );
        await expect.poll(() => reads).toBeGreaterThan(before);
        await expect(statusBlock(page)).toContainText(
          purpose === "decision"
            ? "You decided: “South”. Inventory clerk has not continued yet."
            : "Your answer is saved. Inventory clerk has not picked this up yet.",
        );
        if (!fail)
          await page.evaluate(
            () =>
              new Promise<void>((resolve) => {
                const start = performance.now();
                const observe = () => {
                  if (performance.now() - start >= 3000) resolve();
                  else requestAnimationFrame(observe);
                };
                observe();
              }),
          );
        await expect(page.locator("body")).not.toHaveAttribute(
          "data-wrong-ending",
          "true",
        );
      } finally {
        release();
      }
    });
}
for (const action of ["changes_requested", "reopen"] as const)
  for (const fail of [false, true]) {
    test(`assignment state after ${action} with ${fail ? "unavailable history" : "a later edit"} @phone`, async ({
      page,
    }) => {
      const { item, events, visit, question } = await waitingAssignment(
        page,
        "review",
      );
      const result = item.outcome;
      question.state = "closed";
      Object.assign(item, {
        status: "open",
        attempt: { ...settledAttempt, candidate: result },
        human_input_request_id: null,
        review_state: "none",
        outcome: null,
      });
      if (fail)
        await page.route("**/work/*/history?**", (r) =>
          r.fulfill({ status: 503, json: {} }),
        );
      else
        events.push({ action: "edit", record: item }, { action, record: item });
      await visit();
      await expect(statusBlock(page)).toContainText(
        "Not running. Inventory clerk continues when someone presses Resume.",
      );
      await expect(statusBlock(page)).not.toContainText(
        "not submitted for review",
      );
    });
  }
test("assignment state after resuming an answered question leads the open list @phone", async ({
  page,
}) => {
  const { records } = await prepareAssignments(page);
  Object.assign(records[1]!, {
    attempt: { ...workRecord().attempt, started_at: "2026-02-15T20:35:00Z" },
  });
  Object.assign(records[3]!, {
    status: "blocked",
    question: {
      purpose: "information",
      asked_at: "2026-02-15T20:30:00Z",
      answered_at: "2026-02-15T21:00:00Z",
    },
    attempt: { ...workRecord().attempt, started_at: "2026-02-15T21:05:00Z" },
  });
  await page.goto(assignmentList);
  await expect(page.locator("[data-assignment-row]").first()).toContainText(
    /Review parcel 4.*Working since/,
  );
});
for (const fail of [false, true])
  test(`assignment state immediately after sending changes with ${fail ? "failed" : "held"} history @phone`, async ({
    page,
  }) => {
    const { item, visit } = await waitingAssignment(page, "review");
    Object.assign(item, {
      attempt: { ...settledAttempt, candidate: item.outcome },
    });
    await visit();
    await enter(page, actButton(page, "Request changes"));
    await page.keyboard.type("Add sample sizes");
    let release!: () => void;
    const hold = new Promise<void>((resolve) => {
      release = resolve;
    });
    let reads = 0;
    await page.route("**/work/*/history?**", async (r) => {
      reads++;
      if (fail) return r.fulfill({ status: 503, json: {} });
      await hold;
      await r.fallback();
    });
    try {
      await enter(page, actButton(page, "Send only"));
      await expect.poll(() => reads).toBeGreaterThan(0);
      await expect(statusBlock(page)).toContainText(
        "Changes requested: “Add sample sizes”. Inventory clerk has not started on them.",
      );
      await expect(statusBlock(page)).not.toContainText(
        "not submitted for review",
      );
    } finally {
      release();
    }
  });

const changedAssignment = "This assignment changed while you were reading it.";
for (const update of ["progress", "question", "assignment"] as const)
  test(`assignment recovery after a concurrent ${update} update @phone`, async ({
    page,
  }) => {
    const { records } = await prepareAssignments(page);
    const item = records[0]!;
    Object.assign(item, { attempt: workRecord().attempt });
    const original = { ...item };
    const requests: {
      expected_revision: number;
      expected_assignment_revision: number;
      success_criteria: string;
    }[] = [];
    await page.route("**/work/*/commands", (route) => {
      const body = route.request().postDataJSON() as (typeof requests)[number];
      requests.push(body);
      if (requests.length === 1) {
        item.revision++;
        if (update === "assignment") {
          item.objective = "Replacement";
          item.assignment_revision++;
        } else if (update === "question")
          Object.assign(item, {
            status: "blocked",
            human_input_request_id: "d".repeat(32),
          });
        else item.progress = "First shelf checked";
      }
      if (
        body.expected_revision !== item.revision ||
        body.expected_assignment_revision !== item.assignment_revision
      )
        return route.fulfill({
          status: 409,
          json: { reason: "work-changed", detail: "Changed" },
        });
      Object.assign(item, {
        attempt: null,
        success_criteria: body.success_criteria,
        human_input_request_id: null,
        status: "open",
        revision: item.revision + 1,
      });
      return route.fulfill({ json: item });
    });
    await page.goto(assignmentList + "&work=" + item.id);
    await enter(page, actButton(page, "Edit…"));
    const field = page.getByLabel("How will you know it is done?");
    await field.fill("Every parcel checked");
    const save = actButton(page, "Save changes");
    await save.evaluate((el) =>
      el.scrollIntoView({ block: "center", behavior: "instant" }),
    );
    await touch(page, save);
    const refused = page
      .getByRole("alert")
      .filter({ hasText: changedAssignment });
    await expect(refused).toBeVisible();
    if (update === "question") {
      const warning = page.getByText(
        "Saving closes the open question. If the answer still matters, give it first.",
      );
      await expect(warning).toBeVisible();
      await expect(warning).toBeInViewport({ ratio: 1 });
      await expect(refused).toBeFocused();
    }
    await expect(field).toHaveValue("Every parcel checked");
    await expect(save).toBeEnabled();
    expect(requests).toHaveLength(1);
    await enter(page, save);
    await expect.poll(() => requests.length).toBe(2);
    expect(requests[1]).toMatchObject({
      expected_revision: original.revision + 1,
      expected_assignment_revision: original.assignment_revision,
      success_criteria: "Every parcel checked",
    });
    if (update === "assignment") {
      await expect(refused).toBeVisible();
      await expect(field).toHaveValue("Every parcel checked");
      expect(item.objective).toBe("Replacement");
    } else await expect(page.getByText("Changes saved.")).toBeVisible();
  });
test("assignment recovery after browser Back ends on explicit discard or save @phone", async ({
  page,
}) => {
  await prepareAssignments(page);
  await page.goto(assignmentList);
  const create = actButton(page, "New assignment");
  const what = page.getByLabel("What should be done?");
  const done = page.getByLabel("How will you know it is done?");
  await enter(page, create);
  await what.fill("Read the stock list");
  await done.fill("Sign the last page");
  await page.goBack();
  await enter(page, create);
  await expect(what).toHaveValue("Read the stock list");
  await expect(done).toHaveValue("Sign the last page");
  await expect(page.getByText("Your text from before is back.")).toBeVisible();
  await enter(page, actButton(page, "Cancel"));
  await enter(page, actButton(page, "Leave"));
  await enter(page, create);
  await expect(what).toHaveValue("");
  await expect(done).toHaveValue("");
  await what.fill("Compare the labels");
  await done.fill("No repeated labels");
  await enter(page, actButton(page, "Save assignment"));
  await expect(
    page.getByRole("heading", { name: "Compare the labels" }),
  ).toBeVisible();
  await page.goto(assignmentList + "&assignment=new");
  await expect(what).toHaveValue("");
  await expect(done).toHaveValue("");
});
test("assignment recovery retries only the draft shown after Back @phone", async ({
  page,
}) => {
  const { records, saved } = await prepareAssignments(page);
  const item = records[0]!;
  Object.assign(item, { suggestion: { statement: "Check deliveries" } });
  const what = page.getByLabel("What should be done?");
  const done = page.getByLabel("How will you know it is done?");
  await page.goto(assignmentList);
  await enter(page, actButton(page, "New assignment"));
  await what.fill("Read the stock list");
  await page.goBack();
  await enter(page, page.locator("[data-assignment-row]").first());
  await enter(page, actButton(page, "New assignment from this"));
  await what.fill("Read the delivery log");
  await done.fill("All deliveries checked");
  await page.route(
    "**/work",
    (route) =>
      route.request().method() === "POST" ? route.abort() : route.fallback(),
    { times: 1 },
  );
  await enter(page, actButton(page, "Save assignment"));
  await expect(actButton(page, "Try again")).toBeEnabled();
  await page.goBack();
  await page.goBack();
  await enter(page, actButton(page, "New assignment"));
  await expect(what).toHaveValue("Read the delivery log");
  await expect(done).toHaveValue("All deliveries checked");
  await enter(page, actButton(page, "Try again"));
  await expect(
    page.getByRole("heading", { name: "Read the delivery log" }),
  ).toBeVisible();
  expect(saved).toMatchObject([
    {
      objective: "Read the delivery log",
      success_criteria: "All deliveries checked",
    },
  ]);
  await page.goto(assignmentList + "&assignment=new");
  await expect(what).toHaveValue("Read the stock list");
  await page.goto(assignmentList + "&work=" + item.id);
  await enter(page, actButton(page, "New assignment from this"));
  await expect(what).toHaveValue("Check deliveries");
  await expect(done).toHaveValue("");
});
test("assignment recovery keeps the typing focus if a question arrives later @phone", async ({
  page,
}) => {
  const { records } = await prepareAssignments(page);
  const item = records[0]!;
  await page.route("**/work/*/commands", (r) =>
    r.fulfill({ status: 409, json: { reason: "work-changed" } }),
  );
  await page.goto(assignmentList + "&work=" + item.id);
  await enter(page, actButton(page, "Edit…"));
  const field = page.getByLabel("How will you know it is done?");
  await field.fill("Count deliveries");
  await enter(page, actButton(page, "Save changes"));
  await expect(
    page.getByRole("alert").filter({ hasText: changedAssignment }),
  ).toBeFocused();
  await expect(field).toBeEnabled();
  await field.fill("Count deliveries twice");
  Object.assign(item, {
    revision: item.revision + 1,
    status: "blocked",
    human_input_request_id: "d".repeat(32),
  });
  await expect(
    page.getByText("Saving closes the open question.", { exact: false }),
  ).toBeVisible({ timeout: 10000 });
  await expect(field).toBeFocused();
});
for (const lost of [false, true])
  test(`assignment recovery focuses the ${lost ? "unconfirmed" : "refused"} withdrawal @phone`, async ({
    page,
  }) => {
    const { records } = await prepareAssignments(page);
    const item = records[0]!;
    item.success_criteria = "Match each delivery to its order. ".repeat(65);
    await page.route("**/work/*/commands", (route) =>
      lost
        ? route.abort()
        : route.fulfill({ status: 409, json: { reason: "work-changed" } }),
    );
    await page.goto(assignmentList + "&work=" + item.id);
    const button = actButton(page, "Withdraw…");
    await button.evaluate((el) =>
      el.scrollIntoView({ block: "center", behavior: "instant" }),
    );
    await enter(page, button);
    await enter(page, actButton(page, "Withdraw"));
    await expect(page.getByRole("dialog")).toHaveCount(0);
    const message = page.getByText(
      lost
        ? "It is not confirmed that this was saved. Try again; it will not be saved twice."
        : changedAssignment,
      { exact: true },
    );
    await expect(message).toBeFocused();
    await expect(message).toBeInViewport({ ratio: 1 });
    await message.evaluate(async (el) => {
      let prev = el.getBoundingClientRect().top,
        frames = 0;
      while (frames < 15) {
        await new Promise(requestAnimationFrame);
        const y = el.getBoundingClientRect().top;
        frames = y === prev ? frames + 1 : 0;
        prev = y;
      }
    });
    await expect(message).toBeFocused();
    await expect(message).toBeInViewport({ ratio: 1 });
    if (!lost) {
      await button.evaluate((el) =>
        el.scrollIntoView({ block: "center", behavior: "instant" }),
      );
      await enter(page, button);
      await expect(page.getByRole("dialog")).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(button).toBeFocused();
    }
  });
test("assignment recovery keeps a suggestion separate from a general draft @phone", async ({
  page,
}) => {
  const { records } = await prepareAssignments(page);
  const item = records[0]!;
  Object.assign(item, { suggestion: { statement: "Review delivery times" } });
  const what = page.getByLabel("What should be done?");
  await page.goto(assignmentList + "&assignment=new");
  await what.fill("Read the stock list");
  await page.goto(assignmentList + "&work=" + item.id);
  await enter(page, actButton(page, "New assignment from this"));
  await expect(what).toHaveValue("Review delivery times");
  await what.fill("Read the delivery log");
  await page.goBack();
  await page.goto(assignmentList);
  await enter(page, actButton(page, "New assignment"));
  await expect(what).toHaveValue("Read the stock list");
  await page.goto(assignmentList + "&work=" + item.id);
  await enter(page, actButton(page, "New assignment from this"));
  await expect(what).toHaveValue("Read the delivery log");
});
for (const outage of [true, false])
  test(`assignment recovery from an expired page position ${outage ? "and outage" : "after restart"} @phone`, async ({
    page,
  }) => {
    const { release } = await prepareLongList(page);
    release();
    const more = page.getByRole("button", { name: /Show older/ });
    await enter(page, more);
    await expect(more).toHaveAccessibleName("Show older (50 more)");
    let expired = 0,
      renewed = false,
      failed = false;
    await page.route("**/api/agent-instances/*/work?*", async (route) => {
      const params = new URL(route.request().url()).searchParams;
      if (params.get("state") !== "finished") return route.fallback();
      if (params.get("cursor") === "10" && !renewed) {
        expired++;
        return route.fulfill({
          status: 422,
          json: { detail: "Invalid position" },
        });
      }
      if (expired && !params.get("cursor") && outage && !failed) {
        failed = true;
        return route.fulfill({ status: 503, json: {} });
      }
      if (expired && params.get("cursor") !== "10") renewed = true;
      return route.fallback();
    });
    await enter(page, more);
    if (outage) {
      await expect(page.getByText("Parcel 24", { exact: true })).toBeVisible();
      await enter(page, actButton(page, "Try again"));
    }
    await expect(more).toHaveAccessibleName("Show older (45 more)");
    await expect(page.getByText("Parcel 29", { exact: true })).toBeVisible();
    expect(expired).toBe(1);
    expect(renewed).toBe(true);
  });
for (const act of ["start", "edit"] as const)
  test(`an assignment that changes after a lost ${act} says how it is, and keeps the focus @phone`, async ({
    page,
  }) => {
    const { records } = await prepareAssignments(page);
    const first = records[0]!;
    await page.route(
      act === "start" ? "**/work/*/activate" : "**/work/*/commands",
      (r) => r.abort(),
    );
    await page.goto(assignmentList + "&work=" + first.id);
    const field = page.getByLabel("What should be done?");
    if (act === "start") await enter(page, actButton(page, "Work on this"));
    else {
      await enter(page, actButton(page, "Edit…"));
      await field.fill("Compare it with the lease");
      await enter(page, actButton(page, "Save changes"));
    }
    const retry = actButton(
      page,
      act === "start" ? "Retry same request" : "Try again",
    );
    await expect(retry).toBeEnabled();
    await retry.focus();
    Object.assign(
      first,
      act === "start"
        ? { attempt: { ...workRecord().attempt!, status: "running" } }
        : { status: "cancelled" },
    );
    await expect(retry).toHaveCount(0);
    if (act === "start") {
      await expect(actButton(page, "Stop")).toBeFocused();
      return;
    }
    await expect(
      page.getByText(/^This assignment was withdrawn, so changes can/),
    ).toBeFocused();
    await expect(actButton(page, "Save changes")).toHaveCount(0);
    await expect(field).toHaveValue("Compare it with the lease");
    // It can still be marked and copied.
    await field.focus();
    await page.keyboard.press("ControlOrMeta+a");
    expect(
      await field.evaluate((node: HTMLTextAreaElement) =>
        node.value.slice(node.selectionStart, node.selectionEnd),
      ),
    ).toBe("Compare it with the lease");
  });
for (const [width, height] of [
  [390, 844],
  [1280, 720],
] as const)
  for (const label of ["What should be done?", "How will you know it is done?"])
    test(`whoever types in "${label}" sees there that the assignment was withdrawn, at ${width} px @phone`, async ({
      page,
    }) => {
      const { records } = await prepareAssignments(page);
      const first = records[0]!;
      await page.setViewportSize({ width, height });
      await page.goto(assignmentList + "&work=" + first.id);
      await enter(page, actButton(page, "Edit…"));
      const field = page.getByLabel(label);
      await field.fill("Compare it with the lease");
      await field.pressSequentially(" and");
      Object.assign(first, { status: "cancelled" });
      const said = page.getByText(
        /^This assignment was withdrawn, so changes can/,
      );
      await expect(said).toBeInViewport({ ratio: 1 });
      await expect(field).toBeFocused();
      await expect(field).toBeInViewport({ ratio: 1 });
      await expect(field).toHaveValue("Compare it with the lease and");
      const [at, box] = [await field.boundingBox(), await said.boundingBox()];
      const above = at!.y - (box!.y + box!.height);
      const below = box!.y - (at!.y + at!.height);
      const gap = Math.max(above, below);
      expect(gap).toBeGreaterThanOrEqual(0);
      // No more than the name of the field stands between.
      expect(gap).toBeLessThan(64);
    });
test("assignment recovery never offers a withdrawal retry on a new draft @phone", async ({
  page,
}) => {
  const { records } = await prepareAssignments(page);
  const commands: unknown[] = [];
  await page.route("**/work/*/commands", async (r) => {
    commands.push(r.request().postDataJSON());
    if (commands.length === 1) return r.abort();
    await r.fulfill({ json: { ...records[0], status: "cancelled" } });
  });
  await page.goto(assignmentList);
  const create = actButton(page, "New assignment");
  await enter(page, create);
  const field = page.getByLabel("What should be done?");
  await field.fill("Check the new inventory");
  await page.goBack();
  await enter(page, page.locator("[data-assignment-row]").first());
  await enter(page, actButton(page, "Withdraw…"));
  await enter(page, actButton(page, "Withdraw"));
  const retry = actButton(page, "Retry same request");
  await expect(retry).toBeEnabled();
  await page.goBack();
  await expect(page.locator("[data-assignment-row]").first()).toBeVisible();
  await expect(create).toHaveCount(0);
  await expect(field).toHaveCount(0);
  expect(commands).toHaveLength(1);
  await enter(page, retry);
  await expect.poll(() => commands.length).toBe(2);
  expect(commands[1]).toEqual(commands[0]);
  await page.goto(assignmentList);
  await enter(page, create);
  await expect(field).toHaveValue("Check the new inventory");
});

for (const typed of [true, false])
  test(`assignment controls remove an upload while saving ${typed ? "with text" : "without text"} @phone`, async ({
    page,
  }) => {
    const { visit, responses, calls } = await waitingAssignment(
      page,
      "information",
    );
    let release!: () => void;
    const held = new Promise<void>((r) => {
      release = r;
    });
    await page.route("**/home/operations/content**", async (r) => {
      await held;
      await r.abort();
    });
    try {
      await visit();
      const field = page.getByRole("textbox", { name: /Add something/ });
      if (typed) await field.fill("Send the stock list");
      await enter(page, actButton(page, "Add a file"));
      const chooser = page.waitForEvent("filechooser");
      await enter(
        page,
        page.getByRole("button", { name: /From this (phone|computer)/ }),
      );
      await (
        await chooser
      ).setFiles({
        name: "obsolete.txt",
        mimeType: "text/plain",
        buffer: Buffer.from("test"),
      });
      const remove = actButton(page, "Remove obsolete.txt");
      await expect(remove).toBeVisible();
      await enter(page, actButton(page, "Save and resume"));
      await expect(page.getByText(/Uploading… \d+%/)).toBeVisible();
      await expect(actButton(page, "Saving…")).toBeDisabled();
      await expect(actButton(page, "Try again")).toHaveCount(0);
      await expect(remove).toBeEnabled();
      await enter(page, remove);
      if (!typed) {
        await expect(field).toBeFocused();
        await expect(
          page.getByText("Type an answer, choose one or add a file."),
        ).toBeVisible();
        expect(calls).toEqual([]);
        return;
      }
      await expect.poll(() => calls).toEqual(["answer", "start"]);
      expect(responses[0]?.sources).toEqual([]);
    } finally {
      release();
    }
  });

test("assignment controls line up with the tabs and keep recovery in the status block @phone", async ({
  page,
}) => {
  const { records } = await prepareAssignments(page);
  const first = records[0]!;
  Object.assign(first, { attempt: workRecord().attempt });
  const url = assignmentList + "&work=" + first.id;
  for (const width of [360, 1280]) {
    await page.setViewportSize({ width, height: width === 360 ? 640 : 800 });
    await page.goto(url);
    const actions = [
      "The assignment’s conversation",
      "History",
      "Edit…",
      "Withdraw…",
    ];
    await expect(actButton(page, "Withdraw…")).toBeVisible();
    const measures = await page.evaluate(async (actions) => {
      function read() {
        const elements = Array.from(document.querySelectorAll("a,button"));
        return actions.map((label) => {
          const element = elements.find((el) =>
            el.textContent?.trim().startsWith(label),
          )!;
          const walker = document.createTreeWalker(
            element,
            NodeFilter.SHOW_TEXT,
          );
          const range = document.createRange();
          range.selectNodeContents(walker.nextNode()!);
          const rect = element.getBoundingClientRect();
          return [range.getBoundingClientRect().x, rect.x, rect.width];
        });
      }
      let value = read(),
        frames = 0;
      while (frames < 15) {
        await new Promise(requestAnimationFrame);
        const next = read();
        frames =
          JSON.stringify(next) === JSON.stringify(value) ? frames + 1 : 0;
        value = next;
      }
      return value;
    }, actions);
    for (const m of measures) expect(m).toEqual(measures[0]);
    if (width === 1280) {
      const tabs = page
        .getByRole("link", { name: "Conversations" })
        .or(page.getByRole("tab", { name: "Conversations" }))
        .first();
      const left = (await tabs.boundingBox())!.x;
      expect((await actButton(page, "New assignment").boundingBox())!.x).toBe(
        left,
      );
      expect(
        (await page.locator("[data-assignment-row]").first().boundingBox())!.x,
      ).toBe(left);
    }
    Object.assign(first, {
      attempt: { ...workRecord().attempt, status: "uncertain" },
      updated_at: "2025-01-01T00:00:00Z",
    });
    await page.reload();
    await expect(
      page
        .locator("[data-assignment-status] > :first-child")
        .getByRole("button", { name: "Close this by hand" }),
    ).toBeVisible();
    Object.assign(first, { attempt: workRecord().attempt });
  }
});

test("assignment controls reveal the focused choice after retrying a failed read @phone", async ({
  page,
}) => {
  const { visit, question } = await waitingAssignment(page, "decision");
  question.choices = Array.from({ length: 14 }, (_, i) => "Store " + (i + 1));
  let refused = true;
  await page.route("**/api/human-input/*/responses**", (r) =>
    refused ? r.fulfill({ status: 503, json: {} }) : r.fallback(),
  );
  await visit();
  const retry = actButton(page, "Try again");
  await expect(retry).toBeVisible();
  await retry.evaluate((el) =>
    el.scrollIntoView({ block: "center", behavior: "instant" }),
  );
  refused = false;
  await enter(page, retry);
  await expect(retry).toHaveCount(0);
  const radio = page.getByRole("radio", { name: "Store 1", exact: true });
  await expect(radio).toBeFocused();
  await expect(radio).toBeInViewport({ ratio: 1 });
});

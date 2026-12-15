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

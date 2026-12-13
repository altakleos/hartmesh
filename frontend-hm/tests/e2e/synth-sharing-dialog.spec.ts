import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  AGENT_ID,
  agent,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

const secondId = "f".repeat(32);
const synthPage = `/workspace/instances?instance=${AGENT_ID}&tab=settings`;
const longName =
  "Quarterly stock inventory and supply requests in the southern service districts";
const contacts = [
  {
    id: "draft-reader",
    name: "Quinn Hall",
    email: "quinn@example.test",
    active: true,
  },
  {
    id: "inventory-clerk",
    name: null,
    email: "inventory@example.test",
    active: true,
  },
  {
    id: "existing",
    name: "Rory Lane",
    email: "rory@example.test",
    active: true,
  },
];
const action = (scope: Page | Locator, name: string) =>
  scope.getByRole("button", { name, exact: true });
const fieldOf = (dialog: Locator) =>
  dialog.getByRole("combobox", { name: "Add people" });
const dialogOf = (page: Page) => page.getByRole("dialog");
const profile = (mode: string) =>
  mode === "name_or_address" ? "text" : "email";

async function press(page: Page, target: Locator, touch: boolean) {
  await expect(target).toBeVisible();
  const point = await target.evaluate(async (element) => {
    let unchanged = 0;
    let previous = "";
    let x = 0;
    let y = 0;
    for (let frame = 0; frame < 90 && unchanged < 15; frame += 1) {
      await new Promise(requestAnimationFrame);
      const box = element.getBoundingClientRect();
      const current = [box.x, box.y, box.width, box.height].join(",");
      unchanged = current === previous ? unchanged + 1 : 0;
      previous = current;
      x = box.x + box.width / 2;
      y = box.y + box.height / 2;
    }
    return {
      x,
      y,
      hit: unchanged >= 15 && element.contains(document.elementFromPoint(x, y)),
    };
  });
  expect(point.hit).toBe(true);
  if (touch) await page.touchscreen.tap(point.x, point.y);
  else await page.mouse.click(point.x, point.y);
}

type ShareWrite = { instance_ids: string[]; add: string[]; remove: string[] };

async function setupSharing(
  page: Page,
  {
    mode = "name_or_address",
    long = false,
    many = false,
  }: {
    mode?: "name_or_address" | "prefix" | "exact";
    long?: boolean;
    many?: boolean;
  } = {},
) {
  const name = long ? longName : "Inventory checker";
  const state = await setupAgents(page, {
    instance: agent({ name, sharing: "shared" }),
  });
  state.feature.people_search = mode;
  const people = contacts.map((person, index) =>
    long
      ? {
          ...person,
          name: null,
          email: `${"letter".repeat(10)}${index}@local.test`,
        }
      : person,
  );
  const shared = new Map([
    [AGENT_ID, [people[2]!.id]],
    [secondId, [people[2]!.id, people[1]!.id]],
  ]);
  if (many) {
    await page.route(
      (url) =>
        url.pathname === "/api/agent-instances" &&
        url.searchParams.get("filter") === "mine",
      (route) =>
        route.fulfill({
          json: {
            instances: [
              state.instance,
              agent({ id: secondId, name: "Desk helper", sharing: "shared" }),
            ],
            synths: state.feature.agent_instances!.synths,
            unfinished: [],
            loaded_at: "2026-10-16T08:00:00Z",
          },
        }),
    );
  }

  const searchCalls: string[] = [];
  let searchFailure = false;
  await page.route("**/api/v1/auth/users**", (route) => {
    const url = new URL(route.request().url());
    const text = url.searchParams.get("query")?.toLowerCase();
    const ids = url.searchParams.getAll("ids");
    if (text === undefined) {
      return route.fulfill({
        json: { users: people.filter((person) => ids.includes(person.id)) },
      });
    }
    searchCalls.push(text);
    if (searchFailure)
      return route.fulfill({ status: 503, json: { detail: "diagnostic" } });
    const matches = people.filter((person) =>
      mode === "exact"
        ? person.email === text
        : person.email.startsWith(text) ||
          (mode === "name_or_address" &&
            person.name?.toLowerCase().startsWith(text)),
    );
    return route.fulfill({ json: { users: matches } });
  });
  for (const id of shared.keys())
    await page.route(`**/api/agent-instances/${id}/sharing`, (route) =>
      route.fulfill({
        json: {
          owner_id: "default",
          people: shared.get(id)!.map((user_id) => ({ user_id })),
        },
      }),
    );
  const calls: ShareWrite[] = [];
  let outcome: "done" | "lost" | "error" = "done";
  let hold: Promise<void> | undefined;
  await page.route("**/api/agent-instances/sharing", async (route) => {
    const write = route.request().postDataJSON() as ShareWrite;
    calls.push(write);
    await hold;
    if (outcome === "lost") return route.abort("failed");
    if (outcome === "error")
      return route.fulfill({
        status: 503,
        json: { detail: "transport detail" },
      });
    return route.fulfill({
      json: {
        results: write.instance_ids.map((instance_id) => ({
          instance_id,
          outcome: "done",
          people: [
            ...write.add.map((user_id) => ({ user_id, change: "add" })),
            ...write.remove.map((user_id) => ({ user_id, change: "remove" })),
          ].map((person) => ({ ...person, outcome: "done" })),
        })),
      },
    });
  });

  return {
    calls,
    searchCalls,
    people,
    name,
    failSearch() {
      searchFailure = true;
    },
    answer(value: typeof outcome) {
      outcome = value;
    },
    delay() {
      let release!: () => void;
      hold = new Promise<void>((resolve) => {
        release = resolve;
      });
      return release;
    },
  };
}

async function openSingle(
  page: Page,
  touch: boolean,
  theme?: "light" | "dark",
) {
  await page.goto(theme ? `${synthPage}&fixtureTheme=${theme}` : synthPage);
  const opener = action(page, "Share").first();
  if (theme) {
    await expect(opener).toBeVisible();
    await opener.evaluate((element) => element.focus({ preventScroll: true }));
    await page.keyboard.press("Enter");
  } else {
    await press(page, opener, touch);
  }
  const dialog = dialogOf(page);
  await expect(fieldOf(dialog)).toBeFocused();
  return dialog;
}

async function choose(
  page: Page,
  dialog: Locator,
  text: string,
  label: string | RegExp,
  touch: boolean,
) {
  await fieldOf(dialog).fill(text);
  const result = dialog.getByRole("option", { name: label });
  await press(page, result, touch);
  await expect(fieldOf(dialog)).toBeFocused();
  await expect(fieldOf(dialog)).toHaveValue("");
  await expect(dialog.getByRole("option")).toHaveCount(0);
}

for (const mode of ["name_or_address", "prefix", "exact"] as const) {
  test(`the sharing field keeps ${mode} lookup and input settings @phone`, async ({
    page,
    hasTouch,
  }) => {
    const context = await setupSharing(page, { mode });
    const dialog = await openSingle(page, hasTouch);
    const field = fieldOf(dialog);
    await expect(dialog).toHaveAccessibleName(`Share ${context.name}`);
    await expect(field).toHaveAttribute("inputmode", profile(mode));
    await expect(field).toHaveAttribute("autocapitalize", "none");
    await expect(field).toHaveAttribute("autocorrect", "off");
    await expect(field).toHaveCSS("font-size", "16px");
    await expect(field).toHaveAccessibleDescription(
      mode === "name_or_address"
        ? "Type the beginning of your colleague's name or email address."
        : mode === "prefix"
          ? "Type the beginning of your colleague's email address."
          : "Type your colleague's full email address, then press Find.",
    );
    const find = action(dialog, "Find");
    if (mode === "exact") {
      await field.fill("quinn@example.test");
      expect(context.searchCalls).toHaveLength(0);
      await press(page, find, hasTouch);
    } else {
      await expect(find).toHaveCount(0);
      await field.fill("q");
      await expect(dialog.getByRole("option")).toHaveCount(0);
      expect(context.searchCalls).toHaveLength(0);
      await field.fill("qu");
    }
    await expect(
      dialog.getByRole("option", { name: /Quinn Hall.*quinn@example.test/ }),
    ).toBeVisible();
    await field.fill(mode === "exact" ? "nobody@example.test" : "nobody");
    if (mode === "exact") await press(page, find, hasTouch);
    await expect(dialog.getByRole("status")).toContainText(
      mode === "name_or_address"
        ? "No colleague matches. Try the beginning of their email address."
        : mode === "prefix"
          ? "No colleague matches."
          : "No one at your company has an account with that email address.",
    );
    context.failSearch();
    await field.fill(mode === "exact" ? "another@example.test" : "another");
    if (mode === "exact") await press(page, find, hasTouch);
    await expect(dialog.getByRole("alert")).toHaveText(
      "The search did not work. Try again.",
    );
  });
}

test("results mark already shared and chosen colleagues, and removal returns to the field @phone", async ({
  page,
  hasTouch,
}) => {
  const context = await setupSharing(page);
  const dialog = await openSingle(page, hasTouch);
  const field = fieldOf(dialog);
  await press(page, action(dialog, "Share"), hasTouch);
  await expect(field).toBeFocused();
  await expect(field).toHaveAttribute("aria-invalid", "true");
  await expect(field).toHaveAccessibleDescription(
    /Choose at least one colleague first/,
  );
  expect(context.calls).toHaveLength(0);

  await field.fill("ro");
  const alreadyShared = dialog.getByRole("option", {
    name: /Rory Lane.*Already shared with/,
  });
  await expect(alreadyShared).toBeDisabled();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(action(dialog, "Share")).toBeVisible();
  await choose(page, dialog, "qu", /Quinn Hall/, hasTouch);
  await expect(field).not.toHaveAttribute("aria-invalid", "true");
  await field.fill("qu");
  await expect(
    dialog.getByRole("option", { name: /Quinn Hall.*Chosen/ }),
  ).toBeDisabled();
  await choose(page, dialog, "in", /inventory@example.test/, hasTouch);
  await expect(action(dialog, "Share with 2 people")).toBeVisible();
  await press(page, action(dialog, "Take Quinn Hall off the list"), hasTouch);
  await expect(field).toBeFocused();
  await expect(action(dialog, "Share with 1 person")).toBeVisible();
});

test("a held share accepts one press, then reports the two people and restores the opener @phone", async ({
  page,
  hasTouch,
}) => {
  const context = await setupSharing(page);
  const release = context.delay();
  const dialog = await openSingle(page, hasTouch);
  await choose(page, dialog, "qu", /Quinn Hall/, hasTouch);
  await choose(page, dialog, "in", /inventory@example.test/, hasTouch);
  const share = action(dialog, "Share with 2 people");
  try {
    await press(page, share, hasTouch);
    await expect.poll(() => context.calls.length).toBe(1);
    await expect(share).toHaveAttribute("aria-disabled", "true");
    const box = (await share.boundingBox())!;
    if (hasTouch)
      await page.touchscreen.tap(box.x + box.width / 2, box.y + box.height / 2);
    else await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    await expect(action(dialog, "Close")).toHaveCount(0);
    await expect(action(dialog, "Cancel")).toBeDisabled();
    await page.keyboard.press("Escape");
    await expect(dialog).toBeVisible();
    expect(context.calls).toEqual([
      {
        instance_ids: [AGENT_ID],
        add: [context.people[0]!.id, context.people[1]!.id],
        remove: [],
      },
    ]);
  } finally {
    release();
  }
  await expect(dialog).toHaveAccessibleName("Shared");
  await expect(dialog.getByRole("status")).toHaveText(
    "Inventory checker is now shared with 2 more people.",
  );
  await expect(dialog.getByRole("listitem")).toHaveCount(2);
  for (const row of await dialog.getByRole("listitem").all()) {
    await expect(row.getByText("Shared", { exact: true })).toBeVisible();
  }
  await expect(action(dialog, "Done")).toBeFocused();
  await press(page, action(dialog, "Done"), hasTouch);
  await expect(dialog).toHaveCount(0);
  await expect(action(page, "Share").first()).toBeFocused();
});

for (const outcome of ["lost", "error"] as const) {
  test(`a ${outcome} share keeps the people, shows its alert and can be retried @phone`, async ({
    page,
    hasTouch,
  }) => {
    const context = await setupSharing(page);
    context.answer(outcome);
    const dialog = await openSingle(page, hasTouch);
    await choose(page, dialog, "qu", /Quinn Hall/, hasTouch);
    await choose(page, dialog, "in", /inventory@example.test/, hasTouch);
    await press(page, action(dialog, "Share with 2 people"), hasTouch);
    const alert = dialog
      .getByRole("alert")
      .filter({ hasText: "Inventory checker could not be shared. Try again." });
    await expect(alert).toBeInViewport();
    const bounds = (await alert.boundingBox())!;
    const footer = (await action(dialog, "Cancel").boundingBox())!;
    expect(bounds.y + bounds.height).toBeLessThanOrEqual(footer.y);
    await expect(action(dialog, "Take Quinn Hall off the list")).toHaveCount(1);
    await expect(
      action(dialog, "Take inventory@example.test off the list"),
    ).toHaveCount(1);
    await expect(action(dialog, "Try again")).toBeFocused();
    context.answer("done");
    await press(page, action(dialog, "Try again"), hasTouch);
    await expect(dialog).toHaveAccessibleName("Shared");
    expect(context.calls[1]).toEqual(context.calls[0]);
  });
}

test("all keyboard stops stay inside sharing and each dismissal restores the launcher @phone", async ({
  page,
  hasTouch,
}) => {
  await setupSharing(page, { mode: "prefix" });
  const dialog = await openSingle(page, hasTouch);
  const field = fieldOf(dialog);
  await field.fill("qu");
  await expect(
    dialog.getByRole("option", { name: /Quinn Hall/ }),
  ).toBeVisible();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(field).toHaveValue("");
  await expect(field).toBeFocused();
  for (const target of [
    "Take Quinn Hall off the list",
    "Cancel",
    "Share with 1 person",
    "Close",
  ]) {
    await page.keyboard.press("Tab");
    await expect(action(dialog, target)).toBeFocused();
  }
  await page.keyboard.press("Tab");
  await expect(field).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  const opener = action(page, "Share").first();
  await expect(opener).toBeFocused();
  for (const target of ["Cancel", "Close"]) {
    await page.keyboard.press("Enter");
    await expect(field).toBeFocused();
    await press(page, action(dialog, target), hasTouch);
    await expect(opener).toBeFocused();
  }
});

test("several synths can add a colleague and remove another in one change @phone", async ({
  page,
  hasTouch,
}) => {
  const context = await setupSharing(page, { many: true });
  await page.goto("/workspace/synths");
  await press(page, action(page, "Share several"), hasTouch);
  await page.getByRole("checkbox", { name: /Inventory checker/ }).check();
  await page.getByRole("checkbox", { name: /Desk helper/ }).check();
  await press(page, action(page, "Share"), hasTouch);
  const dialog = dialogOf(page);
  await expect(dialog).toHaveAccessibleName("Share 2 synths");
  await expect(
    dialog.getByText("Inventory checker · Desk helper"),
  ).toBeVisible();
  await expect(dialog.getByText("on 2 of the 2 selected synths")).toHaveCount(
    1,
  );
  await expect(dialog.getByText("on 1 of the 2 selected synths")).toHaveCount(
    1,
  );
  await press(page, action(dialog, "Apply"), hasTouch);
  await expect(fieldOf(dialog)).toHaveAccessibleDescription(
    /Choose a colleague to add, or tick a person to remove/,
  );
  await choose(page, dialog, "qu", /Quinn Hall/, hasTouch);
  const row = dialog.getByRole("checkbox", { name: "Rory Lane" });
  await row.evaluate((element) => element.focus({ preventScroll: true }));
  await page.keyboard.press("Space");
  await expect(row).toBeChecked();
  await expect(
    dialog.getByText(/People you remove can no longer open/),
  ).toBeVisible();
  await press(page, action(dialog, "Apply"), hasTouch);
  await expect(dialog).toHaveAccessibleName("Sharing changed");
  expect(context.calls).toEqual([
    {
      instance_ids: [AGENT_ID, secondId],
      add: [context.people[0]!.id],
      remove: [context.people[2]!.id],
    },
  ]);
  await press(page, action(dialog, "Done"), hasTouch);
  await expect(
    page.getByRole("heading", { name: "Mine", exact: true }),
  ).toBeFocused();
});

test("the sharing dialog fits long names and addresses at touch, desktop and zoom sizes @phone", async ({
  page,
  hasTouch,
}) => {
  test.setTimeout(120_000);
  const context = await setupSharing(page, { long: true });
  await page.addInitScript(() => {
    const theme = new URL(window.location.href).searchParams.get(
      "fixtureTheme",
    );
    if (theme) localStorage.setItem("theme", theme);
  });
  for (const [width, height] of [
    [320, 568],
    [360, 640],
    [375, 667],
    [640, 400],
    [768, 800],
    [1280, 800],
  ] as const) {
    await page.setViewportSize({ width, height });
    for (const theme of ["light", "dark"] as const) {
      const dialog = await openSingle(page, hasTouch, theme);
      await expect(dialog).toHaveAccessibleName(`Share ${context.name}`);
      await expect
        .poll(() =>
          dialog.evaluate(async (element) => {
            const start = element.getBoundingClientRect().bottom;
            for (let index = 0; index < 15; index += 1) {
              await new Promise(requestAnimationFrame);
              if (element.getBoundingClientRect().bottom !== start)
                return false;
            }
            return true;
          }),
        )
        .toBe(true);
      const rectangle = (await dialog.boundingBox())!;
      expect(rectangle.height).toBeLessThanOrEqual(height - 24);
      expect(
        await dialog.evaluate(
          (element) => element.scrollWidth <= element.clientWidth,
        ),
      ).toBe(true);
      if (width < 768)
        expect(rectangle.y + rectangle.height).toBeCloseTo(height, 0);
      await choose(
        page,
        dialog,
        context.people[0]!.email,
        new RegExp(context.people[0]!.email),
        hasTouch,
      );
      await choose(
        page,
        dialog,
        context.people[1]!.email,
        new RegExp(context.people[1]!.email),
        hasTouch,
      );
      for (const control of [
        action(dialog, "Close"),
        action(dialog, "Cancel"),
        action(dialog, "Share with 2 people"),
      ]) {
        const box = (await control.boundingBox())!;
        expect(box.height).toBeGreaterThanOrEqual(
          hasTouch || width < 768 ? 44 : 36,
        );
        expect(box.x).toBeGreaterThanOrEqual(0);
        expect(box.x + box.width).toBeLessThanOrEqual(width);
        expect(box.y + box.height).toBeLessThanOrEqual(height);
      }
      await press(page, action(dialog, "Share with 2 people"), hasTouch);
      await expect(dialog).toHaveAccessibleName("Shared");
      expect(
        await dialog.evaluate(
          (element) => element.scrollWidth <= element.clientWidth,
        ),
      ).toBe(true);
      for (const person of context.people.slice(0, 2)) {
        await expect(
          dialog.getByText(person.email, { exact: true }),
        ).toBeVisible();
      }
    }
  }
});

import { expect, test, type Locator, type Page } from "@playwright/test";

import type { BotList } from "../../src/core/telegram-bots/api";
import {
  AGENT_ID,
  COLLEAGUE,
  NOW,
  agent,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

import { pressControl } from "./utils/pressable-target";

const base = `/api/agent-instances/${AGENT_ID}`;
const detail = `/workspace/instances?instance=${AGENT_ID}`;
const settings = `${detail}&tab=settings`;
const name = "Depot monitor";
const reader = {
  id: "second-colleague",
  name: "Tara Jensen",
  email: "tara@example.test",
  active: true,
};
const tags = ["@phone", "@workspace-smoke"];
const unconfirmed =
  "It is not confirmed that the change was saved. Press Try again; nothing is done twice.";

async function setup(
  page: Page,
  instance = agent({ name, shared_count: 2 }),
  people = [COLLEAGUE, reader] as {
    id: string;
    name: string | null;
    email: string;
    active: boolean;
  }[],
) {
  const state = await setupAgents(page, { instance });
  state.people = people.map(({ id }) => id);
  state.feature.agent_instances!.connections = true;
  state.feature.telegram = { enabled: true, bots: "ready", reason: null };
  await page.route("**/api/v1/auth/users**", (route) =>
    route.fulfill({ json: { users: people } }),
  );
  await page.route(`**${base}/connections`, (route) =>
    route.fulfill({
      json: {
        connections: [
          {
            id: "fixture",
            name: "Sample Calendar",
            host: "calendar.example.test",
            description: "",
            given: true,
            given_at: NOW,
            given_by: null,
            can_give: true,
            reason: null,
          },
        ],
      },
    }),
  );
  await page.route(`**${base}/my-connections`, (route) =>
    route.fulfill({ json: { connections: [] } }),
  );
  await page.route("**/api/telegram-bots", (route) =>
    route.fulfill({
      json: {
        bots: [],
        limits: { used: 0, per_person: 3 },
        settings: null,
        quick_setup: {
          available: false,
          manager_link_id: null,
          manager_username: null,
        },
        pending_creation: null,
        removed_bots: [],
        policies: [],
        read_by_others: [],
      } satisfies BotList,
    }),
  );
  return state;
}

async function press(page: Page, target: Locator) {
  await target.evaluate((element) => {
    element.scrollIntoView({ block: "nearest" });
  });
  await pressControl(page, target);
}

function sectionRow(page: Page, section: string) {
  return page.locator(`[data-synth-settings-row="${section}"]`);
}

function actionRow(page: Page, action: string) {
  return page.getByRole("button", {
    name: new RegExp(`^${action} `),
  });
}

const longName =
  "Depot handover for westbound deliveries and the weekly order packing checklists";
const longAddress = `${"a".repeat(59)}@example.test`;

async function checkSizedControls(root: Locator) {
  const sizes = await root.evaluate((region) => {
    const minimum = matchMedia("(width < 768px), (pointer: coarse)").matches
      ? 44
      : 36;
    return Array.from(
      region.querySelectorAll<HTMLElement>(
        "button, a[href], input, textarea, select, summary",
      ),
      (control) => ({
        label:
          control.getAttribute("aria-label") ?? control.textContent?.trim(),
        height: control.getBoundingClientRect().height,
      }),
    ).filter(({ height }) => height > 0 && height + 0.1 < minimum);
  });
  expect(sizes).toEqual([]);
}

async function checkNoHorizontalScroll(root: Locator) {
  expect(
    await root.evaluate((region) => region.scrollWidth - region.clientWidth),
  ).toBeLessThanOrEqual(1);
}

for (const [width, height] of [
  [320, 640],
  [360, 640],
  [375, 667],
  [640, 400],
  [768, 800],
  [1280, 800],
] as const) {
  for (const theme of ["light", "dark"] as const) {
    test(
      `long Settings titles and controls fit at ${width} in ${theme}`,
      { tag: tags },
      async ({ page }) => {
        await page.setViewportSize({ width, height });
        await page.addInitScript(
          (name) => localStorage.setItem("theme", name),
          theme,
        );
        await setup(page, agent({ name: longName, shared_count: 1 }), [
          {
            id: reader.id,
            name: null,
            email: longAddress,
            active: true,
          },
        ]);
        await page.goto(settings);
        const region = page.locator("[data-synth-detail-scroll]");
        const address = page.getByText(longAddress, { exact: true });
        await expect(page.locator("html")).toHaveClass(
          new RegExp(`\\b${theme}\\b`),
        );
        await expect(region).toContainText(longName);
        await checkNoHorizontalScroll(region);

        const sectionAddresses = [
          "brief",
          "people",
          "connections",
          "my-connections",
          "memory",
          "telegram",
        ];
        for (const key of sectionAddresses) {
          await press(page, sectionRow(page, key));
          const section = page.locator(
            `section[aria-labelledby="synth-settings-heading-${key}"]`,
          );
          await expect(section).toBeVisible();
          await checkNoHorizontalScroll(section);
          await checkSizedControls(section);
          if (key === "people") await expect(address).toBeVisible();
          if (width < 1024) await page.goBack();
        }

        async function question(open: Locator, title: string, action: string) {
          await press(page, open);
          const dialog = page.getByRole("dialog", { name: title, exact: true });
          const cancel = dialog.getByRole("button", {
            name: "Cancel",
            exact: true,
          });
          const submit = dialog.getByRole("button", {
            name: action,
            exact: true,
          });
          await expect(cancel).toBeInViewport({ ratio: 1 });
          await expect(submit).toBeInViewport({ ratio: 1 });
          expect((await dialog.boundingBox())!.height).toBeLessThanOrEqual(
            height - 24 + 0.01,
          );
          await checkNoHorizontalScroll(dialog);
          await checkSizedControls(dialog);
          return { dialog, cancel };
        }
        for (const [row, title, action] of [
          ["Name", "Rename this synth", "Save"],
          ["Pause…", `Pause ${longName}?`, "Pause"],
          ["Hand over…", `Hand over ${longName}`, "Hand over"],
          ["Delete…", `Delete ${longName}?`, "Delete"],
        ] as const) {
          const { cancel } = await question(
            actionRow(page, row),
            title,
            action,
          );
          await pressControl(page, cancel);
        }
        await press(page, sectionRow(page, "people"));
        const { dialog } = await question(
          page.getByRole("button", { name: `Remove ${longAddress}` }),
          `Remove this person from ${longName}?`,
          "Remove",
        );
        await expect(
          dialog.getByText(longAddress, { exact: true }),
        ).toBeVisible();
      },
    );
  }
}

test(
  "a phone opens a section, then restores the settings row and its scroll",
  { tag: tags },
  async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 640 });
    await setup(page);
    await page.goto(settings);

    const list = page.getByRole("tablist", { name });
    const region = page.locator("[data-synth-detail-scroll]");
    const people = sectionRow(page, "people");
    await expect(people).toContainText("2 people");
    await people.evaluate((link) => link.scrollIntoView({ block: "center" }));
    const scroll = await region.evaluate((element) => element.scrollTop);
    await pressControl(page, people);

    await expect(page).toHaveURL(`${settings}&section=people`);
    await expect(list).toBeHidden();
    await expect(page.getByRole("heading", { name, exact: true })).toBeHidden();
    const heading = page.getByRole("heading", {
      name: "Shared with",
      exact: true,
    });
    await expect(heading).toBeFocused();
    const back = page
      .locator("header")
      .getByRole("link", { name: "Settings", exact: true });
    await expect(back).toBeVisible();
    await expect(
      page.locator("header").getByRole("link", { name: "Synths", exact: true }),
    ).toBeHidden();
    await expect(
      region.getByRole("link", { name: "Settings", exact: true }),
    ).toHaveCount(0);
    await pressControl(page, back);
    await expect(page).toHaveURL(settings);
    await expect(list.getByRole("tab", { name: "Settings" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    await expect(people).toBeFocused();
    await expect
      .poll(() => region.evaluate((element) => element.scrollTop))
      .toBe(scroll);

    const brief = sectionRow(page, "brief");
    await brief.evaluate((link) => link.focus({ preventScroll: true }));
    await page.keyboard.press("Space");
    await expect(
      page.getByRole("heading", { name: "Its instructions", exact: true }),
    ).toBeFocused();
    await page.goBack();
    await expect(brief).toBeFocused();
  },
);

test(
  "a wide settings page opens the instructions beside the rows and marks the current section",
  { tag: tags },
  async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await setup(page);
    await page.goto(settings);
    const brief = sectionRow(page, "brief");
    await expect(brief).toHaveAttribute("aria-current", "page");
    expect((await brief.boundingBox())?.width).toBe(260);
    await expect(
      page.getByRole("heading", { name: "Its instructions", exact: true }),
    ).toBeVisible();
    const people = sectionRow(page, "people");
    await press(page, people);
    await expect(
      page.getByRole("heading", { name: "Shared with", exact: true }),
    ).toBeFocused();
    await expect(people).toHaveAttribute("aria-current", "page");
    await expect(
      page.locator("header").getByRole("link", { name: "Synths", exact: true }),
    ).toBeVisible();
    await expect(
      page
        .locator("header")
        .getByRole("link", { name: "Settings", exact: true }),
    ).toBeHidden();
    const address = page.url();
    await page.goto(address);
    await expect(people).toHaveAttribute("aria-current", "page");
  },
);

for (const [query, title] of [
  ["tab=settings&section=people", "Shared with"],
  ["tab=settings&section=connections", "Company connections"],
  ["tab=settings&section=my-connections", "Your connections"],
  ["tab=settings&section=memory", `What ${name} remembers`],
  ["tab=settings&section=telegram", "Telegram"],
  ["tab=access", "Shared with"],
  ["tab=memory", `What ${name} remembers`],
] as const) {
  test(
    `the address for ${query} opens its original section`,
    { tag: tags },
    async ({ page, hasTouch }) => {
      await page.setViewportSize({
        width: hasTouch ? 360 : 1280,
        height: hasTouch ? 640 : 800,
      });
      await setup(page);
      await page.goto(`${detail}&${query}`);
      await expect(
        page
          .locator('[id^="synth-settings-heading-"]')
          .and(page.getByRole("heading", { name: title, exact: true })),
      ).toBeVisible();
    },
  );
}

test(
  "an old address for an unavailable section keeps the Settings rows accessible",
  { tag: tags },
  async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 640 });
    const state = await setup(page, agent({ name, sharing: "private" }));
    const tab = page.getByRole("tab", { name: "Settings", exact: true });
    await page.goto(`${settings}&section=people`);
    await expect(tab).toHaveAttribute("aria-selected", "true");
    await expect(sectionRow(page, "people")).toHaveCount(0);
    await expect(
      page.getByText("This is a private synth.", { exact: false }).last(),
    ).toBeVisible();
    state.instance = agent({
      name,
      access: "shared",
      owner_id: COLLEAGUE.id,
      shared_count: 2,
    });
    await page.goto(`${settings}&section=memory`);
    await expect(tab).toHaveAttribute("aria-selected", "true");
    await expect(sectionRow(page, "memory")).toHaveCount(0);
    await expect(sectionRow(page, "people")).toBeVisible();
    state.feature.telegram = {
      enabled: false,
      bots: "unavailable",
      reason: "disabled",
    };
    await page.goto(`${settings}&section=telegram`);
    await expect(tab).toHaveAttribute("aria-selected", "true");
    await expect(sectionRow(page, "people")).toBeVisible();
    await expect(sectionRow(page, "telegram")).toHaveCount(0);
  },
);

test(
  "Rename validates the field and restores focus after saving",
  { tag: tags },
  async ({ page }) => {
    const state = await setup(page);
    const renamed = "Depot reviewer";
    const changes: unknown[] = [];
    await page.route(`**${base}`, (route) => {
      if (route.request().method() !== "PATCH") return route.fallback();
      changes.push(route.request().postDataJSON());
      state.instance = { ...state.instance, name: renamed };
      return route.fulfill({ json: state.instance });
    });
    await page.goto(settings);
    const row = actionRow(page, "Name");
    await press(page, row);
    const dialog = page.getByRole("dialog", { name: "Rename this synth" });
    const field = dialog.getByRole("textbox", { name: "Name" });
    const save = dialog.getByRole("button", { name: "Save", exact: true });
    await expect(field).toBeFocused();
    await field.fill("");
    await pressControl(page, save);
    await expect(dialog.getByRole("alert")).toHaveText(
      "Type a name for this synth.",
    );
    await expect(field).toBeFocused();
    await field.fill("x".repeat(129));
    await pressControl(page, save);
    await expect(dialog.getByRole("alert")).toHaveText(
      "Use a name of 1 to 128 characters.",
    );
    expect(changes).toHaveLength(0);
    await field.fill(renamed);
    await pressControl(page, save);
    await expect(dialog).toBeHidden();
    await expect(
      page.getByRole("heading", { name: renamed, exact: true }),
    ).toBeVisible();
    await expect(row).toContainText(renamed);
    await expect(row).toBeFocused();
    await expect(
      page.getByRole("status").filter({ hasText: "Renamed." }),
    ).toBeVisible();
    expect(changes).toEqual([{ generation: 1, name: renamed }]);
  },
);

test(
  "Pause asks first and Resume acts in place",
  { tag: tags },
  async ({ page }) => {
    const state = await setup(page);
    await page.goto(settings);
    const pause = actionRow(page, "Pause…");
    await press(page, pause);
    const dialog = page.getByRole("dialog", { name: `Pause ${name}?` });
    await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
    await pressControl(
      page,
      dialog.getByRole("button", { name: "Pause", exact: true }),
    );
    await expect(dialog).toBeHidden();
    const resume = actionRow(page, "Resume");
    await expect(resume).toContainText("Paused now. Nobody can talk to it.");
    await expect(resume).toBeFocused();
    await expect(
      page
        .getByRole("tabpanel")
        .getByRole("status")
        .filter({ hasText: `${name} is paused.` }),
    ).toBeVisible();
    await press(page, resume);
    await expect(pause).toBeFocused();
    await expect(
      page.getByText(`${name} is paused.`, { exact: true }),
    ).toHaveCount(0);
    await expect(page.getByRole("dialog")).toHaveCount(0);
    expect(state.lifecycle.map((change) => change.action)).toEqual([
      "suspend",
      "restore",
    ]);
  },
);

test(
  "Advanced settings keeps its native open state for pointer and keyboard input",
  { tag: tags },
  async ({ page }) => {
    await setup(page);
    await page.goto(`${settings}&section=brief`);
    const summary = page.getByText("Advanced settings", { exact: true });
    const disclosure = page.locator("details").filter({ has: summary });
    const model = disclosure.getByLabel("AI model");
    await expect(model).toBeHidden();
    await press(page, summary);
    await expect(model).toBeVisible();
    await expect(disclosure).toHaveAttribute("open", "");
    await summary.evaluate((element) => element.focus({ preventScroll: true }));
    await page.keyboard.press("Enter");
    await expect(model).toBeHidden();
    await page.keyboard.press("Space");
    await expect(disclosure).toHaveAttribute("open", "");
    await expect(model).toBeVisible();
  },
);

test(
  "removing a person keeps Cancel safe, then returns focus to Shared with",
  { tag: tags },
  async ({ page }) => {
    const state = await setup(page);
    let admitted = 0;
    await page.route(`**${base}/sharing/${COLLEAGUE.id}`, (route) => {
      admitted += 1;
      state.people = state.people.filter((person) => person !== COLLEAGUE.id);
      state.instance = { ...state.instance, shared_count: state.people.length };
      return route.fulfill({ json: { outcome: "done" } });
    });
    await page.goto(`${settings}&section=people`);
    const remove = page.getByRole("button", {
      name: `Remove ${COLLEAGUE.name}`,
    });
    await press(page, remove);
    const dialog = page.getByRole("dialog", {
      name: `Remove ${COLLEAGUE.name} from ${name}?`,
    });
    await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
    await expect(dialog.getByText(COLLEAGUE.email)).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(remove).toBeFocused();
    expect(admitted).toBe(0);
    await pressControl(page, remove);
    await pressControl(
      page,
      dialog.getByRole("button", { name: "Remove", exact: true }),
    );
    await expect(dialog).toBeHidden();
    await expect(remove).toHaveCount(0);
    await expect(
      page.getByRole("heading", { name: "Shared with", exact: true }),
    ).toBeFocused();
    await expect(
      page
        .getByRole("status")
        .filter({ hasText: `${COLLEAGUE.name} was removed from ${name}.` }),
    ).toBeVisible();
    await expect(sectionRow(page, "people")).toContainText("1 person");
    expect(admitted).toBe(1);
  },
);

test(
  "Hand over starts on Cancel and requires a colleague before sending",
  { tag: tags },
  async ({ page }) => {
    const state = await setup(page);
    const attempts: unknown[] = [];
    await page.route(`**${base}/owner`, (route) => {
      attempts.push(route.request().postDataJSON());
      state.instance = {
        ...state.instance,
        access: "shared",
        owner_id: COLLEAGUE.id,
      };
      return route.fulfill({ json: state.instance });
    });
    await page.goto(settings);
    await press(page, actionRow(page, "Hand over…"));
    const dialog = page.getByRole("dialog", { name: `Hand over ${name}` });
    const cancel = dialog.getByRole("button", { name: "Cancel", exact: true });
    const submit = dialog.getByRole("button", {
      name: "Hand over",
      exact: true,
    });
    const colleague = dialog.getByRole("button", {
      name: new RegExp(COLLEAGUE.name),
    });
    await expect(cancel).toBeFocused();
    await expect(
      dialog.getByRole("combobox", { name: "Someone else" }),
    ).toBeVisible();
    await pressControl(page, submit);
    await expect(dialog.getByRole("alert")).toHaveText(
      "Choose who will own it first.",
    );
    await expect(colleague).toBeFocused();
    expect(attempts).toHaveLength(0);
    await pressControl(page, colleague);
    await expect(cancel).toBeFocused();
    await expect(
      dialog.getByText("Only they can hand it back.", { exact: false }),
    ).toBeVisible();
    await pressControl(
      page,
      dialog.getByRole("button", { name: "Choose someone else" }),
    );
    await expect(colleague).toBeFocused();
    await pressControl(page, colleague);
    await pressControl(page, submit);
    await expect(dialog).toBeHidden();
    await expect(page).toHaveURL(`${detail}&tab=conversations`);
    await expect(
      page.getByRole("heading", { name, exact: true }),
    ).toBeFocused();
    await expect(
      page.getByText(`${name} now belongs to ${COLLEAGUE.name}.`),
    ).toBeVisible();
    expect(attempts).toEqual([
      {
        operation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
        owner_id: COLLEAGUE.id,
      },
    ]);
  },
);

test(
  "Delete checks the name on press and sends no mismatched request",
  { tag: tags },
  async ({ page }) => {
    const state = await setup(page);
    await page.goto(settings);
    await press(page, actionRow(page, "Delete…"));
    const dialog = page.getByRole("dialog", { name: `Delete ${name}?` });
    const field = dialog.getByRole("textbox", {
      name: "Type the synth's name to confirm",
    });
    const submit = dialog.getByRole("button", { name: "Delete", exact: true });
    await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
    await expect(submit).toBeEnabled();
    await pressControl(page, submit);
    await expect(dialog.getByRole("alert")).toHaveText(
      `That is not its name. Type: ${name}`,
    );
    await expect(field).toBeFocused();
    await field.fill(name.toLowerCase());
    await pressControl(page, submit);
    expect(state.lifecycle).toHaveLength(0);
    await field.fill(name);
    await pressControl(page, submit);
    await expect(page).toHaveURL(/\/workspace\/synths\?deleted=/);
    expect(state.lifecycle.map((call) => call.action)).toEqual(["delete"]);
  },
);

for (const intent of [
  "brief",
  "rename",
  "remove",
  "pause",
  "handover",
  "delete",
] as const) {
  test(
    `a lost ${intent} response retains the input and resends the same change once`,
    { tag: tags },
    async ({ page }) => {
      const state = await setup(page);
      const lifecycle =
        intent === "brief" || intent === "pause" || intent === "delete";
      const endpoint = lifecycle
        ? `${base}/lifecycle`
        : intent === "remove"
          ? `${base}/sharing/${COLLEAGUE.id}`
          : intent === "handover"
            ? `${base}/owner`
            : base;
      const method =
        lifecycle || intent === "handover"
          ? "POST"
          : intent === "remove"
            ? "DELETE"
            : "PATCH";
      const attempts: unknown[] = [];
      await page.route(`**${endpoint}`, async (route) => {
        if (route.request().method() !== method) return route.fallback();
        attempts.push(route.request().postDataJSON());
        if (attempts.length === 1) return route.abort("failed");
        if (intent === "rename") {
          state.instance = { ...state.instance, name: "Depot reviewer" };
          return route.fulfill({ json: state.instance });
        }
        if (intent === "remove") {
          state.people = state.people.filter(
            (person) => person !== COLLEAGUE.id,
          );
          return route.fulfill({ json: { outcome: "done" } });
        }
        if (intent === "handover") {
          state.instance = {
            ...state.instance,
            owner_id: COLLEAGUE.id,
            access: "shared",
          };
          return route.fulfill({ json: state.instance });
        }
        return route.fallback();
      });

      let scope = page.getByRole("dialog");
      let field: Locator | undefined;
      let value: string | undefined;
      let button: string;
      if (intent === "brief") {
        await page.goto(`${settings}&section=brief`);
        scope = page.getByRole("region", {
          name: "Its instructions",
          exact: true,
        });
        field = scope.getByRole("textbox", { name: "Instructions" });
        value = "Watch for delayed orders.";
        button = "Save instructions";
      } else if (intent === "remove") {
        await page.goto(`${settings}&section=people`);
        await press(
          page,
          page.getByRole("button", { name: `Remove ${COLLEAGUE.name}` }),
        );
        button = "Remove";
      } else {
        await page.goto(settings);
        const choices = {
          rename: ["Name", "Save"],
          pause: ["Pause…", "Pause"],
          handover: ["Hand over…", "Hand over"],
          delete: ["Delete…", "Delete"],
        } as const;
        const [row, label] = choices[intent];
        await press(page, actionRow(page, row));
        button = label;
        if (intent === "rename" || intent === "delete") {
          field = scope.getByRole("textbox");
          value = intent === "rename" ? "Depot reviewer" : name;
        } else if (intent === "handover") {
          await press(
            page,
            scope.getByRole("button", { name: new RegExp(COLLEAGUE.name) }),
          );
        }
      }
      if (field && value) await field.fill(value);
      await press(
        page,
        scope.getByRole("button", { name: button, exact: true }),
      );
      const alert = scope.getByRole("alert");
      await expect(alert).toHaveText(unconfirmed);
      if (field && value) await expect(field).toHaveValue(value);
      if (intent === "remove" || intent === "handover")
        await expect(
          scope.getByText(COLLEAGUE.email, { exact: true }),
        ).toBeVisible();
      await press(
        page,
        scope.getByRole("button", { name: "Try again", exact: true }),
      );
      if (intent === "brief")
        await expect(scope.getByRole("status")).toHaveText(
          "The instructions were saved.",
        );
      else await expect(scope).toBeHidden();
      expect(attempts).toHaveLength(2);
      expect(attempts[1]).toStrictEqual(attempts[0]);
      if (lifecycle) expect(state.lifecycle).toHaveLength(1);
    },
  );
}

test(
  "an ownership limit explains a refused handover without offering Try again",
  { tag: tags },
  async ({ page }) => {
    await setup(page);
    await page.route(`**${base}/owner`, (route) =>
      route.fulfill({
        status: 409,
        json: { reason: "synth-owner-limit", per_user: 3 },
      }),
    );
    await page.goto(settings);
    await press(page, actionRow(page, "Hand over…"));
    const dialog = page.getByRole("dialog");
    await press(
      page,
      dialog.getByRole("button", { name: new RegExp(COLLEAGUE.name) }),
    );
    await press(
      page,
      dialog.getByRole("button", { name: "Hand over", exact: true }),
    );
    await expect(dialog.getByRole("alert")).toContainText(
      /already owns as many synths/,
    );
    await expect(dialog.getByRole("button", { name: "Try again" })).toHaveCount(
      0,
    );
  },
);

test(
  "unavailable actions stay keyboard stops and point to the pending change",
  { tag: tags },
  async ({ page }) => {
    const state = await setup(page);
    state.pending = true;
    await page.goto(settings);
    await press(page, actionRow(page, "Pause…"));
    const dialog = page.getByRole("dialog");
    await pressControl(
      page,
      dialog.getByRole("button", { name: "Pause", exact: true }),
    );
    await expect(dialog).toBeHidden();
    const rows = ["Name", "Resume", "Hand over…", "Delete…"].map((label) =>
      actionRow(page, label),
    );
    for (const row of rows) {
      await expect(row).toHaveAttribute("aria-disabled", "true");
      await expect(row).toHaveAttribute("aria-describedby", /.+/);
      const description = await row.getAttribute("aria-describedby");
      await expect(page.locator(`[id="${description}"]`)).toBeVisible();
      await row.evaluate((element) => element.focus({ preventScroll: true }));
      await page.keyboard.press("Enter");
      await expect(dialog).toHaveCount(0);
    }
    await rows[1]!.evaluate((element) =>
      element.focus({ preventScroll: true }),
    );
    await page.keyboard.press("Tab");
    await expect(rows[2]!).toBeFocused();
    expect(state.lifecycle).toHaveLength(1);
  },
);

test(
  "Settings rows follow reading order and a question keeps keyboard focus inside",
  { tag: tags },
  async ({ page }) => {
    await setup(page);
    await page.goto(settings);
    const nameRow = actionRow(page, "Name");
    await nameRow.evaluate((element) => element.focus({ preventScroll: true }));
    for (const section of [
      "brief",
      "people",
      "connections",
      "my-connections",
      "memory",
      "telegram",
    ]) {
      await page.keyboard.press("Tab");
      await expect(sectionRow(page, section)).toBeFocused();
    }
    for (const action of ["Pause…", "Hand over…", "Delete…"]) {
      await page.keyboard.press("Tab");
      await expect(actionRow(page, action)).toBeFocused();
    }
    await page.keyboard.press("Space");
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
    for (let index = 0; index < 8; index++) {
      await page.keyboard.press("Tab");
      expect(
        await dialog.evaluate((element) =>
          element.contains(document.activeElement),
        ),
      ).toBe(true);
    }
    await page.keyboard.press("Escape");
    await expect(actionRow(page, "Delete…")).toBeFocused();
  },
);

for (const zh of [false, true])
  test(
    `the question before Telegram is turned off fits large text, Chinese ${zh}`,
    { tag: tags },
    async ({ page, isMobile }) => {
      await page.setViewportSize({ width: 320, height: 640 });
      await setup(page, agent({ name: longName }));
      if (zh)
        await page.addInitScript(() => {
          document.cookie = "locale=zh-CN; path=/";
        });
      await page.route("**/api/telegram-bots/instances/*/policy", (route) =>
        route.fulfill({
          json: { policy: "allowed", people: 1, connected: 1 },
        }),
      );
      await page.goto(`${settings}&section=telegram`);
      await press(page, page.getByRole("radio", { name: zh ? "否" : "No" }));
      await press(
        page,
        page.getByRole("button", { name: zh ? "保存" : "Save", exact: true }),
      );
      const dialog = page.getByRole("dialog", {
        name: zh ? /^关闭 Telegram/ : /^Turn Telegram off/,
      });
      await expect(dialog).toBeVisible();
      await page.addStyleTag({ content: "html{font-size:200%!important}" });
      // Two lines at most, and the act in them.
      const lines = await dialog
        .locator('[data-slot="dialog-title"]')
        .evaluate(
          (title) =>
            title.getBoundingClientRect().height /
            parseFloat(getComputedStyle(title).lineHeight),
        );
      expect(lines).toBeLessThanOrEqual(2.1);
      // In Chinese the whole act stands before the name, where no cut reaches.
      // Beside a desktop's scrollbar the word "Telegram" alone needs two lines.
      if (zh && isMobile)
        expect(
          await dialog
            .locator('[data-slot="dialog-title"]')
            .evaluate((title) => {
              const range = document.createRange();
              range.setStart(title.firstChild!, 0);
              range.setEnd(title.firstChild!, "关闭 Telegram".length);
              const { bottom } = title.getBoundingClientRect();
              return [...range.getClientRects()].every(
                (line) => line.bottom <= bottom + 1,
              );
            }),
        ).toBe(true);
      await checkNoHorizontalScroll(dialog);
      for (const button of await dialog.getByRole("button").all()) {
        await button.evaluate((element) =>
          element.scrollIntoView({ block: "nearest" }),
        );
        await expect(button).toBeInViewport({ ratio: 1 });
      }
    },
  );

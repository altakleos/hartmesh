import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  refreshAccount,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

import { atEverySize } from "./utils/low-rows";

const list = "/workspace/synths";
const form = `${list}/new`;
const rolesPath = "**/api/agent-instances/roles";
const example = {
  id: "review",
  name: "Document reviewer".padEnd(60, "r"),
  description: "Checks records and summarizes open questions",
  soul: "Review the notes and list any questions.",
  skills: [],
  work_policy: null,
};
const heading = (page: Page) =>
  page.getByRole("heading", { name: "New synth", level: 1 });
const name = (page: Page) =>
  page.getByRole("textbox", { name: "Name", exact: true });
const brief = (page: Page) =>
  page.getByRole("textbox", { name: "Instructions", exact: true });
const submit = (page: Page) =>
  page.getByRole("button", { name: "Create synth", exact: true });
const who = (page: Page, shared = false) =>
  page.getByRole("radio", {
    name: shared ? "Me and colleagues" : "Only me",
    exact: true,
  });
const examples = (page: Page) =>
  page.getByRole("button", { name: /^(Start from an example|Example:)/ });
const examplesDialog = (page: Page) =>
  page.getByRole("dialog", { name: "Start from an example" });

async function open(page: Page) {
  await page.goto(form);
  await expect(heading(page)).toBeFocused();
}

async function prepare(page: Page, word = "Archive reader") {
  await name(page).fill(word);
  await who(page).check();
  await brief(page).fill("Sort documents and flag missing dates.");
}

async function centrePress(page: Page, control: Locator, touch: boolean) {
  await expect(control).toBeVisible();
  await control.evaluate((element) =>
    element.scrollIntoView({ block: "nearest" }),
  );
  await expect
    .poll(() =>
      control.evaluate(async (element) => {
        const rect = () => {
          const { x, y, width, height } = element.getBoundingClientRect();
          return [x, y, width, height].join(",");
        };
        const before = rect();
        for (let frame = 0; frame < 15; frame += 1) {
          await new Promise(requestAnimationFrame);
          if (before !== rect()) return false;
        }
        const { x, y, width, height } = element.getBoundingClientRect();
        return element.contains(
          document.elementFromPoint(x + width / 2, y + height / 2),
        );
      }),
    )
    .toBe(true);
  const rect = (await control.boundingBox())!;
  const x = rect.x + rect.width / 2;
  const y = rect.y + rect.height / 2;
  expect(
    await control.evaluate(
      (element, position) =>
        element.contains(document.elementFromPoint(position.x, position.y)),
      { x, y },
    ),
  ).toBe(true);
  if (touch) await page.touchscreen.tap(x, y);
  else await page.mouse.click(x, y);
}

async function refuseCreation(page: Page, payload: Record<string, unknown>) {
  await page.route(
    (url) =>
      url.pathname === "/api/agent-instances" &&
      !url.searchParams.has("filter"),
    (route) =>
      route.request().method() === "POST"
        ? route.fulfill({
            status: 409,
            json: { detail: "private diagnostic", ...payload },
          })
        : route.fallback(),
  );
}

test("New synth opens a page and Back returns to the list @phone @workspace-smoke", async ({
  page,
  hasTouch,
}) => {
  await setupAgents(page);
  await page.goto(list);
  await centrePress(
    page,
    page.getByRole("button", { name: "New synth", exact: true }),
    hasTouch,
  );
  await expect(page).toHaveURL(new RegExp(`${form}$`));
  await expect(heading(page)).toBeFocused();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  const bar = page
    .locator("header")
    .filter({ has: page.locator("[data-sidebar=trigger]") });
  await expect(
    bar.getByRole("link", { name: "Synths", exact: true }),
  ).toHaveAttribute("href", list);
  await expect(bar.getByRole("heading")).toHaveCount(0);
  await page.goBack();
  await expect(page).toHaveURL(new RegExp(`${list}$`));
});

test("a missing name and choice are both explained and focus follows their order @phone @workspace-smoke", async ({
  page,
  hasTouch,
}) => {
  const state = await setupAgents(page);
  await open(page);
  await centrePress(page, submit(page), hasTouch);
  await expect(name(page)).toBeFocused();
  await expect(name(page)).toHaveAttribute("aria-invalid", "true");
  await expect(name(page)).toHaveAccessibleDescription(
    /Type a name for this synth/,
  );
  const group = page.getByRole("group", { name: "Who will use it?" });
  await expect(group).toHaveAccessibleDescription(
    /You cannot change this later.*Choose who will use it/,
  );
  await expect(group).toHaveAttribute("aria-invalid", "true");
  await name(page).fill("Archive reader");
  await expect(page.getByText("Type a name for this synth.")).toHaveCount(0);
  await centrePress(page, submit(page), hasTouch);
  await expect(who(page)).toBeFocused();
  await expect(page.getByText("Choose who will use it.")).toBeVisible();
  await who(page, true).check();
  await expect(page.getByText("Choose who will use it.")).toHaveCount(0);
  expect(state.creations).toHaveLength(0);
});

test("the form, long example label and long refusal fit at every width @phone @workspace-smoke", async ({
  page,
  hasTouch,
}) => {
  await setupAgents(page);
  await page.route(rolesPath, (route) =>
    route.fulfill({ json: { roles: [example] } }),
  );
  await refuseCreation(page, {
    reason: "synth-owner-limit",
    mine: 3,
    per_user: 3,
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
    for (const longName of ["N".repeat(79), "W".repeat(128)]) {
      await open(page);
      await name(page).fill(longName);
      await who(page, true).check();
      await centrePress(page, examples(page), hasTouch);
      const dialog = examplesDialog(page);
      const row = dialog.getByRole("button", {
        name: new RegExp(example.name),
      });
      await expect(row).toBeVisible();
      expect(
        await dialog.evaluate(
          (element) => element.scrollWidth <= element.clientWidth,
        ),
      ).toBe(true);
      await centrePress(page, row, hasTouch);
      await expect(examples(page)).toHaveText(`Example: ${example.name}`);
      await expect(examples(page)).toBeFocused();
      for (const control of [
        name(page),
        examples(page),
        brief(page),
        submit(page),
      ]) {
        const rect = (await control.boundingBox())!;
        expect(rect.height).toBeGreaterThanOrEqual(
          hasTouch || width < 768 ? 44 : 36,
        );
        expect(rect.x + rect.width).toBeLessThanOrEqual(width);
      }
      await centrePress(page, submit(page), hasTouch);
      const notice = page
        .getByRole("alert")
        .filter({ hasText: `${longName} was not created.` });
      await expect(notice).toBeFocused();
      expect(
        await notice.evaluate(
          (element) => element.scrollWidth <= element.clientWidth,
        ),
      ).toBe(true);
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth),
      ).toBe(width);
      await expect(
        page
          .getByText("owner@example.test", { exact: true })
          .locator("xpath=ancestor::main"),
      ).toHaveCount(0);
    }
  }
});

test("examples take their place in the brief and replacements ask first @phone", async ({
  page,
  hasTouch,
}) => {
  await setupAgents(page);
  await page.route(rolesPath, (route) =>
    route.fulfill({ json: { roles: [example] } }),
  );
  await open(page);
  await who(page, true).check();
  const suggested = await brief(page).inputValue();
  await centrePress(page, examples(page), hasTouch);
  const dialog = examplesDialog(page);
  const rows = dialog
    .getByRole("button")
    .filter({ hasText: /Document reviewer|Blank instructions/ });
  await expect(rows).toHaveCount(2);
  await expect(rows.last()).toContainText("Blank instructions");
  await expect(rows.last()).toHaveAttribute("aria-current", "true");
  await centrePress(page, rows.first(), hasTouch);
  await expect(brief(page)).toHaveValue(`${suggested}\n\n${example.soul}`);
  await expect(name(page)).toHaveValue(example.name);
  await expect(examples(page)).toBeFocused();
  for (const choice of [
    "Keep your instructions",
    "Use the example's instructions",
  ]) {
    await brief(page).fill("Keep a separate note.");
    await centrePress(page, examples(page), hasTouch);
    await expect(
      choice === "Keep your instructions" ? rows.first() : rows.last(),
    ).toHaveAttribute("aria-current", "true");
    await centrePress(page, rows.last(), hasTouch);
    const replace = page.getByRole("dialog", {
      name: "Replace the instructions you edited?",
    });
    await expect(
      replace.getByRole("button", { name: "Keep your instructions" }),
    ).toBeFocused();
    await centrePress(
      page,
      replace.getByRole("button", { name: choice, exact: true }),
      hasTouch,
    );
    await expect(examples(page)).toBeFocused();
    await expect(brief(page)).toHaveValue(
      choice === "Keep your instructions" ? "Keep a separate note." : suggested,
    );
  }
});

test("the question about replacing instructions fits at twice the text size @phone", async ({
  page,
}) => {
  await setupAgents(page);
  await page.route(rolesPath, (route) =>
    route.fulfill({ json: { roles: [example] } }),
  );
  await open(page);
  await brief(page).fill("Keep a separate note.");
  await examples(page).click();
  await examplesDialog(page)
    .getByRole("button", { name: /Document reviewer/ })
    .click();
  const question = page.getByRole("dialog", {
    name: "Replace the instructions you edited?",
  });
  await expect(question).toBeVisible();
  await atEverySize(page, async () => {
    const clipped = await question.evaluate((dialog) =>
      [dialog, ...dialog.querySelectorAll("h2,button")]
        .filter(
          (part) =>
            part.scrollWidth > part.clientWidth + 1 ||
            (part !== dialog && part.scrollHeight > part.clientHeight + 1),
        )
        .map((part) => part.textContent),
    );
    expect(clipped).toEqual([]);
  });
});

test("examples can be retried and the empty list leaves no trigger @phone", async ({
  page,
  hasTouch,
}) => {
  await setupAgents(page);
  let attempt = 0;
  await page.route(rolesPath, (route) =>
    ++attempt === 1
      ? route.fulfill({ status: 503, json: {} })
      : route.fulfill({ json: { roles: [] } }),
  );
  await open(page);
  await centrePress(page, examples(page), hasTouch);
  const dialog = examplesDialog(page);
  await expect(dialog.getByRole("alert")).toContainText(
    "The ready-made roles could not be loaded.",
  );
  await expect(
    dialog.getByRole("button", { name: /Blank instructions/ }),
  ).toBeVisible();
  await centrePress(
    page,
    dialog.getByRole("button", { name: "Try again" }),
    hasTouch,
  );
  await expect(dialog.getByRole("alert")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(examples(page)).toHaveCount(0);
  expect(attempt).toBeGreaterThanOrEqual(2);
});

for (const target of ["Cancel", "Synths", "Chats"] as const) {
  test(`leaving through ${target} asks only about a changed form @phone @workspace-smoke`, async ({
    page,
    hasTouch,
  }) => {
    await setupAgents(page);
    await open(page);
    async function opener() {
      if (target === "Chats" && (page.viewportSize()?.width ?? 0) < 1024) {
        const menu = page.getByRole("dialog", { name: "Menu" });
        if (!(await menu.isVisible())) {
          await centrePress(
            page,
            page.getByRole("button", { name: "Open the menu", exact: true }),
            hasTouch,
          );
          await expect(menu).toBeVisible();
        }
        return menu.getByRole("link", { name: "Chats", exact: true });
      }
      return target === "Cancel"
        ? page.getByRole("button", { name: target, exact: true })
        : target === "Synths"
          ? page
              .locator("#workspace-content")
              .getByRole("link", { name: target, exact: true })
          : page.getByRole("link", { name: target, exact: true });
    }
    const confirm = page.getByRole("dialog", {
      name: "Leave without creating the synth?",
    });
    const keep = confirm.getByRole("button", { name: "Keep editing" });
    const destination = target === "Chats" ? "/workspace/chats" : list;
    await name(page).fill("Document reader");
    const control = await opener();
    await centrePress(page, control, hasTouch);
    await expect(keep).toBeFocused();
    await centrePress(page, keep, hasTouch);
    await expect(control).toBeFocused();
    await expect(name(page)).toHaveValue("Document reader");
    if (target === "Chats" && (page.viewportSize()?.width ?? 0) < 1024)
      await page.keyboard.press("Escape");
    await name(page).fill("");
    await who(page).check();
    await centrePress(page, await opener(), hasTouch);
    await expect(keep).toBeFocused();
    await centrePress(
      page,
      confirm.getByRole("button", { name: "Leave", exact: true }),
      hasTouch,
    );
    await expect(page).toHaveURL(new RegExp(`${destination}$`));
    await open(page);
    await centrePress(page, await opener(), hasTouch);
    await expect(page).toHaveURL(new RegExp(`${destination}$`));
    await expect(confirm).toHaveCount(0);
  });
}

test("creating stays in place and retry after no answer keeps the operation @phone", async ({
  page,
  hasTouch,
}) => {
  await setupAgents(page);
  const requests: object[] = [];
  let release!: () => void;
  const firstAnswer = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(
    (url) => url.pathname === "/api/agent-instances",
    async (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      requests.push(route.request().postDataJSON());
      if (requests.length === 1) await firstAnswer;
      await route.abort("failed");
    },
  );
  await open(page);
  await prepare(page);
  await page.clock.install();
  await centrePress(page, submit(page), hasTouch);
  const progress = page
    .getByRole("status")
    .filter({ hasText: "Creating Archive reader…" });
  await expect(progress).toBeVisible();
  await expect(submit(page)).toBeFocused();
  await expect(submit(page)).toHaveAccessibleDescription(
    /Creating Archive reader/,
  );
  await expect(
    page.getByRole("button", { name: "Cancel", exact: true }),
  ).toHaveAccessibleDescription(/Creating Archive reader/);
  await expect(name(page)).toBeDisabled();
  await expect(brief(page)).toBeDisabled();
  await page.keyboard.press("Enter");
  await page.clock.fastForward(10_100);
  await expect(progress).toContainText(
    "This is taking longer than usual. Keep this page open.",
  );
  expect(requests).toHaveLength(1);
  release();
  await expect(
    page.locator("#workspace-content").getByRole("alert"),
  ).toContainText("It is not confirmed that Archive reader was created.");
  const retry = page.getByRole("button", { name: "Try again", exact: true });
  await expect(retry).toBeFocused();
  await expect(name(page)).toBeDisabled();
  await expect(
    page.getByRole("button", { name: "Cancel", exact: true }),
  ).toBeEnabled();
  await centrePress(page, retry, hasTouch);
  await expect.poll(() => requests.length).toBe(2);
  expect(requests[1]).toEqual(requests[0]);
});

for (const [payload, reason] of [
  [
    { reason: "synth-owner-limit", mine: 3, per_user: 3 },
    "each person can own at most 3",
  ],
  [
    { reason: "synth-limit", allowed: 8, in_use: 8 },
    "The company has as many synths as are allowed (8).",
  ],
  [{ reason: "synth-none-free" }, "the storage for a new synth is not ready"],
  [{ reason: "agents-none" }, "Synths are not offered here."],
  [
    { reason: "execution-unavailable", execution_reason: "operator-hold" },
    "Synths are paused",
  ],
] as const) {
  test(`the ${payload.reason} refusal keeps the form and focuses its words @phone`, async ({
    page,
    hasTouch,
  }) => {
    await setupAgents(page);
    await refuseCreation(page, payload);
    await open(page);
    await prepare(page);
    await centrePress(page, submit(page), hasTouch);
    const alert = page
      .getByRole("alert")
      .filter({ hasText: "Archive reader was not created." });
    await expect(alert).toBeFocused();
    await expect(alert).toContainText(reason);
    await expect(alert).toContainText("What you typed is kept here.");
    await expect(alert).not.toContainText("private diagnostic");
    await expect(name(page)).toHaveValue("Archive reader");
    await expect(who(page)).toBeChecked();
    await expect(brief(page)).toHaveValue(
      "Sort documents and flag missing dates.",
    );
    await expect(submit(page)).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: "Try again", exact: true }),
    ).toHaveCount(0);
  });
}

test("unavailable creation routes to the list without offering a form @phone", async ({
  page,
}) => {
  const state = await setupAgents(page);
  const feature = state.feature.agent_instances!;
  const counts = feature.synths!;
  for (const choice of ["off", "unoffered", "held", "limit"] as const) {
    feature.enabled = choice !== "off";
    feature.execution =
      choice === "held" || choice === "unoffered" ? "unavailable" : "ready";
    feature.reason =
      choice === "held"
        ? "operator-hold"
        : choice === "unoffered"
          ? "agents-none"
          : null;
    counts.mine = choice === "limit" ? counts.per_user : 0;
    await page.goto(form);
    await expect(page).toHaveURL(new RegExp(`${list}$`));
    await expect(heading(page)).toHaveCount(0);
  }
  counts.mine = 0;
  await open(page);
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({ json: { ...state.user, permissions: ["agents:read"] } }),
  );
  await refreshAccount(page);
  await expect(page).toHaveURL(new RegExp(`${list}$`));
  await expect(heading(page)).toHaveCount(0);
});

test("Tab moves by field and Escape restores the example trigger @phone", async ({
  page,
}) => {
  await setupAgents(page);
  await open(page);
  const back = page
    .locator("#workspace-content")
    .getByRole("link", { name: "Synths", exact: true });
  await back.evaluate((element) => element.focus({ preventScroll: true }));
  await page.keyboard.press("Tab");
  await expect(name(page)).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(who(page)).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(who(page, true)).toBeFocused();
  await expect(who(page, true)).toBeChecked();
  await page.keyboard.press("Tab");
  await expect(examples(page)).toBeFocused();
  await page.keyboard.press("Enter");
  const dialog = examplesDialog(page);
  await expect(dialog).toBeVisible();
  for (let index = 0; index < 4; index += 1) {
    await page.keyboard.press("Tab");
    expect(
      await dialog.evaluate((element) =>
        element.contains(document.activeElement),
      ),
    ).toBe(true);
  }
  await page.keyboard.press("Escape");
  await expect(examples(page)).toBeFocused();
  for (const control of [
    brief(page),
    page.getByRole("button", { name: "Cancel", exact: true }),
    submit(page),
  ]) {
    await page.keyboard.press("Tab");
    await expect(control).toBeFocused();
  }
});

test("a created synth with no first conversation opens its page and keeps Back useful @phone @workspace-smoke", async ({
  page,
  hasTouch,
}) => {
  const state = await setupAgents(page, { empty: true });
  await page.route("**/api/agent-instances/*/conversations", (route) =>
    route.request().method() === "POST"
      ? route.fulfill({ status: 503, json: { detail: "private diagnostic" } })
      : route.fallback(),
  );
  await page.goto(list);
  await centrePress(
    page,
    page.getByRole("button", { name: "New synth", exact: true }),
    hasTouch,
  );
  await expect(heading(page)).toBeFocused();
  await prepare(page);
  await centrePress(page, submit(page), hasTouch);
  await expect(page).toHaveURL(
    /\/workspace\/instances\?instance=[0-9a-f]{32}&added=1/,
  );
  await expect(
    page.getByText(
      "Archive reader was created. A first conversation could not be opened; press New conversation to try again.",
    ),
  ).toBeVisible();
  expect(state.creations).toHaveLength(1);
  expect(state.runs).toBe(0);
  await page.goBack();
  await expect(page).toHaveURL(new RegExp(`${list}$`));
});

test("a member reads creation refusals without a provider name or support link @phone", async ({
  page,
  hasTouch,
}) => {
  await setupAgents(page, { role: "user" });
  for (const [payload, words] of [
    [{ reason: "synth-none-free" }, "Otherwise ask an administrator."],
    [
      { reason: "execution-unavailable", execution_reason: "operator-hold" },
      "Synths are paused.",
    ],
    [
      { reason: "execution-unavailable", execution_reason: "space-unverified" },
      "Ask an administrator.",
    ],
  ] as const) {
    await refuseCreation(page, payload);
    await open(page);
    await refreshAccount(page);
    await expect(heading(page)).toBeFocused();
    await prepare(page);
    await centrePress(page, submit(page), hasTouch);
    const alert = page
      .getByRole("alert")
      .filter({ hasText: "Archive reader was not created." });
    await expect(alert).toBeFocused();
    await expect(alert).toContainText(words);
    await expect(alert).not.toContainText(/your provider|Example Provider/i);
    await expect(alert.getByRole("link")).toHaveCount(0);
  }
});

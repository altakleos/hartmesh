import { expect, test, type Locator, type Page } from "@playwright/test";

import { key, PROVIDER, providerOnly, read, row } from "../fixtures/ai-models";

import { mockAIModels } from "./utils/ai-models";
import { mockLangGraphAPI } from "./utils/mock-api";
import { expectPressableTarget, pressControl } from "./utils/pressable-target";

const LONG_PROVIDER = "Northwind Regional Hosting Partners Group";
const LONG_MODEL = "Lumen Extended Reasoning Preview 4 Flash";

async function open(
  page: Page,
  gateway: Parameters<typeof mockAIModels>[1],
  locale?: string,
  setup?: () => Promise<void>,
) {
  mockLangGraphAPI(page, {
    threads: [],
    features: {
      branding: { provider: { display_name: LONG_PROVIDER } },
    },
  });
  const state = await mockAIModels(page, gateway);
  if (locale) {
    await page.addInitScript((value) => {
      document.cookie = `locale=${value}; path=/; SameSite=Lax`;
    }, locale);
  }
  await setup?.();
  await page.goto("/workspace/chats/new?settings=providerKeys");
  const dialog = page.locator("[role=dialog].settings-navigation");
  return { dialog, state };
}

async function keyboardFocus(control: Locator) {
  await control.evaluate((node: HTMLElement) =>
    node.focus({ preventScroll: true }),
  );
  await expect(control).toBeFocused();
}

async function press(page: Page, control: Locator) {
  await control.scrollIntoViewIfNeeded();
  await pressControl(page, control);
}

function longNames() {
  const data = providerOnly();
  data.rows[0]!.display_name = LONG_MODEL;
  data.rows.push(
    row("own", {
      display_name: "Quill Studio Long Context Assistant 2.0",
      asked: [key("k1", "quillworks"), PROVIDER],
    }),
  );
  return data;
}

/** Nothing inside the dialog runs past its right edge or under another control. */
async function expectNothingCut(page: Page) {
  const problems = await page.evaluate(() => {
    const dialog = document.querySelector("[role='dialog']")!;
    const edge = dialog.getBoundingClientRect().right + 0.5;
    const found: string[] = [];
    for (const element of dialog.querySelectorAll<HTMLElement>(
      "li, p, button, h1, h2",
    )) {
      const box = element.getBoundingClientRect();
      if (box.width && box.right > edge)
        found.push(`past edge: ${element.textContent}`);
      if (
        element.scrollWidth > element.clientWidth + 1 &&
        getComputedStyle(element).overflow !== "visible"
      )
        found.push(`clipped: ${element.textContent}`);
    }
    for (const item of dialog.querySelectorAll("li")) {
      const control = item.querySelector("[role='switch']");
      const name = item.querySelector("bdi");
      if (!control || !name) continue;
      const a = control.getBoundingClientRect();
      const b = name.getBoundingClientRect();
      if (
        a.left < b.right &&
        b.left < a.right &&
        a.top < b.bottom &&
        b.top < a.bottom
      )
        found.push(`overlap: ${name.textContent}`);
    }
    return found;
  });
  expect(problems).toEqual([]);
}

test("long model names leave the switch unobstructed @phone", async ({
  page,
}) => {
  const { dialog } = await open(page, {
    read: read(longNames().rows, { keys: [{ id: "k1", state: "working" }] }),
    keys: [
      { id: "k1", provider: "quillworks", address: null, last_four: "AB12" },
    ],
  });
  await expect(dialog.getByRole("switch", { name: LONG_MODEL })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText([
    "AI models",
  ]);
  await expectNothingCut(page);
});

test("Chinese model rows fit beside their switches @phone", async ({
  page,
}) => {
  const { dialog } = await open(page, { read: longNames() }, "zh-CN");
  await expect(dialog.getByText("可选择的模型")).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  await expectNothingCut(page);
});

test("confirms usage counts before disabling a model @phone", async ({
  page,
}) => {
  const { dialog, state } = await open(page, { read: providerOnly() });
  const target = dialog.getByRole("switch", { name: "Quarry Max" });
  await press(page, target);
  const question = page.getByRole("dialog", { name: "Switch Quarry Max off?" });
  await expect(question).toContainText("4 people used it in the last 30 days");
  await press(page, question.getByRole("button", { name: "Switch off" }));
  await expect(target).toBeFocused();
  await expect(target).toHaveAttribute("aria-checked", "false");
  await press(page, dialog.getByRole("button", { name: "About Quarry Max" }));
  await expect(page.getByRole("dialog", { name: "Quarry Max" })).toContainText(
    "Switched off by Robin Vale",
  );
  expect(state.sent).toEqual([
    {
      route: "switch",
      body: { name: "quarry-max", on: false, companies: [] },
    },
  ]);
});

test("offers to replace the default and respects browser Back @phone", async ({
  page,
}) => {
  const { dialog, state } = await open(page, { read: providerOnly() });
  await press(page, dialog.getByRole("switch", { name: "Lumen 4 Flash" }));
  const question = page.getByRole("dialog", {
    name: "Lumen 4 Flash is the default model",
  });
  await press(page, question.getByRole("button", { name: "Default model" }));
  await expect(page.getByRole("heading", { level: 1 })).toHaveText([
    "Default model",
  ]);
  await page.goBack();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText([
    "AI models",
  ]);
  expect(state.sent).toEqual([]);
});

test("cancelling a billing prompt preserves the selected radio @phone", async ({
  page,
}) => {
  const data = providerOnly();
  data.rows[1]!.asked = [key("k1", "quillworks"), PROVIDER];
  const { dialog, state } = await open(page, {
    read: read(data.rows, { keys: [{ id: "k1", state: "working" }] }),
    keys: [
      { id: "k1", provider: "quillworks", address: null, last_four: "AB12" },
    ],
  });
  await press(page, dialog.getByRole("button", { name: /Default model/ }));
  const orbit = dialog.getByRole("radio", { name: /Orbit 5/ });
  await press(page, orbit);
  const question = page.getByRole("dialog", {
    name: "Make Orbit 5 the default model?",
  });
  await expect(question).toContainText("Those conversations go to Quillworks");
  await press(page, question.getByRole("button", { name: "Cancel" }));
  await expect(question).toBeHidden();
  await expect(orbit).toBeFocused();
  await expect(
    dialog.getByRole("radio", { name: /Lumen 4 Flash/ }),
  ).toBeChecked();
  expect(state.sent).toEqual([]);
});

test("a billing prompt cannot approve a different selection @phone", async ({
  page,
}) => {
  const data = providerOnly();
  data.rows[1]!.asked = [key("k1", "quillworks")];
  const { dialog, state } = await open(page, { read: data });
  await press(page, dialog.locator('[data-lead="default"]'));
  await press(page, dialog.getByRole("radio", { name: /Orbit 5/ }));
  const question = page.getByRole("dialog", { name: /Make Orbit 5/ });
  await expect(question).toContainText("Quillworks");
  data.rows[0]!.default = false;
  data.rows[2]!.default = true;
  data.rows[1]!.asked = [key("k2", "tallmast")];
  state.read = read(data.rows);
  await page.evaluate(() =>
    window.dispatchEvent(new Event("visibilitychange")),
  );
  await expect(dialog.locator('input[type="radio"]').nth(2)).toBeChecked();
  await press(
    page,
    question.getByRole("button", { name: "Make it the default" }),
  );
  await expect(dialog.getByText(/changed a moment ago/)).toBeFocused();
  await expect(dialog.getByRole("radio", { name: /Quarry Max/ })).toBeChecked();
  expect(state.sent).toEqual([]);
});

test("Escape refocuses the original control after a billing refusal @phone", async ({
  page,
}) => {
  const data = providerOnly();
  const { dialog, state } = await open(page, {
    read: data,
    refuse: { code: "company_pays", status: 409 },
  });
  await press(page, dialog.locator('[data-lead="default"]'));
  const orbit = dialog.getByRole("radio", { name: /Orbit 5/ });
  await expect(orbit).toBeVisible();
  data.rows[1]!.asked = [key("k1", "quillworks")];
  await press(page, orbit);
  const question = page.getByRole("dialog", { name: /Make Orbit 5/ });
  await expect(question).toContainText("Quillworks");
  await page.keyboard.press("Escape");
  await expect(question).toBeHidden();
  await expect(orbit).toBeFocused();
  await expect(
    dialog.getByRole("radio", { name: /Lumen 4 Flash/ }),
  ).toBeChecked();
  expect(state.sent).toHaveLength(1);
  expect(state.sent[0]!.body.company_pays).not.toBe(true);
});

test("a vanished billing choice reports the change @phone", async ({
  page,
}) => {
  const data = providerOnly();
  const { dialog, state } = await open(page, {
    read: data,
    refuse: { code: "company_pays", status: 409 },
  });
  await press(page, dialog.locator('[data-lead="default"]'));
  data.rows.splice(1, 1);
  await press(page, dialog.getByRole("radio", { name: /Orbit 5/ }));
  await expect(dialog.getByText(/changed a moment ago/)).toBeFocused();
  expect(state.sent).toHaveLength(1);
});

test("the default picker names every source even without company keys @phone", async ({
  page,
}) => {
  const data = providerOnly();
  data.rows[1]!.answering = false;
  const { dialog } = await open(page, { read: data });
  await press(page, dialog.locator('[data-lead="default"]'));
  await expect(dialog.getByText("From " + LONG_PROVIDER)).toHaveCount(
    data.rows.length,
  );
  await expect(
    dialog.getByRole("radio", { name: /Orbit 5/ }),
  ).toHaveAccessibleName(/Can't answer now/);
});

test("the first model refreshes the composer and attention mark @phone", async ({
  page,
}) => {
  const data = providerOnly();
  for (const item of data.rows) item.on = false;
  const { dialog } = await open(page, { read: read(data.rows) });
  const target = dialog.getByRole("switch", { name: "Orbit 5" });
  await expect(target).toBeVisible();
  const seen = new Set<string>();
  page.on("request", (request) => seen.add(new URL(request.url()).pathname));
  await press(page, target);
  await expect(target).toBeChecked();
  await expect
    .poll(() => [...seen])
    .toEqual(
      expect.arrayContaining([
        "/api/models",
        "/api/features",
        "/api/ai-models/summary",
      ]),
    );
});

test("an unnamed billing destination requires a fresh key read @phone", async ({
  page,
}) => {
  const data = providerOnly();
  data.rows[1]!.asked = [key("k1", null)];
  const { dialog, state } = await open(page, { read: data });
  await expect(dialog.getByRole("button", { name: "Try again" })).toBeVisible();
  await expect(dialog.getByRole("switch")).toHaveCount(0);
  state.keys.push({
    id: "k1",
    address: "https://models.example.test/v1",
    provider: null,
    last_four: null,
  });
  await press(page, dialog.getByRole("button", { name: "Try again" }));
  await press(page, dialog.locator('[data-lead="default"]'));
  await press(page, dialog.getByRole("radio", { name: /Orbit 5/ }));
  await expect(
    page.getByRole("dialog", { name: /Make Orbit 5/ }),
  ).toContainText("models.example.test");
  expect(state.sent).toHaveLength(0);
});

test("a refused default change keeps focus on the model @phone", async ({
  page,
}) => {
  const { dialog } = await open(page, {
    read: providerOnly(),
    refuse: { code: "unavailable", status: 503 },
  });
  await press(page, dialog.getByRole("button", { name: /Default model/ }));
  const target = dialog.getByRole("radio", { name: /Orbit 5/ });
  await press(page, target);
  await expect(dialog.getByRole("alert")).toContainText(
    "Try again in a minute.",
  );
  await expect(target).toBeFocused();
});

test("Space and Enter operate model switches and subpages @phone", async ({
  page,
}) => {
  const { dialog } = await open(page, { read: providerOnly() });
  const orbit = dialog.getByRole("switch", { name: "Orbit 5" });
  await keyboardFocus(orbit);
  await page.keyboard.press("Space");
  await expect(orbit).toHaveAttribute("aria-checked", "false");
  await expect(orbit).toBeFocused();
  const outline = await orbit.evaluate((element) => {
    const style = getComputedStyle(element);
    return style.outlineStyle !== "none" || style.boxShadow !== "none";
  });
  expect(outline).toBe(true);
  for (const name of [
    "Default model",
    "Your company's own keys",
    "Web search",
  ]) {
    const lead = dialog.getByRole("button", { name: new RegExp(name) });
    await keyboardFocus(lead);
    await page.keyboard.press("Enter");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText([name]);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText([
      "AI models",
    ]);
    await expect(lead).toBeFocused();
    await expect(lead).toBeInViewport();
  }
});

test("retries the model list after a service outage @phone", async ({
  page,
}) => {
  const { dialog, state } = await open(page, {
    read: providerOnly(),
    failRead: 503,
  });
  await expect(
    dialog.getByText("The AI models could not be loaded. Try again."),
  ).toBeVisible();
  state.failRead = null;
  await press(page, dialog.getByRole("button", { name: "Try again" }));
  await expect(dialog.getByText("Models people can choose")).toBeVisible();
});

function hold() {
  let release!: () => void;
  const pending = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { pending, release };
}

for (const fails of [false, true]) {
  test(`last switch conflict, reload fails=${fails} @phone`, async ({
    page,
  }) => {
    const data = providerOnly();
    data.rows.push(...Array.from({ length: 18 }, (_, i) => row("Option " + i)));
    const { dialog, state } = await open(page, {
      read: data,
      refuse: { code: "changed", status: 409 },
    });
    const control = dialog.getByRole("switch", { name: "Option 17" });
    await control.scrollIntoViewIfNeeded();
    await keyboardFocus(control);
    const next = hold();
    await page.route(
      "**/api/ai-models",
      async (route) => {
        await next.pending;
        await route.fallback();
      },
      { times: 1 },
    );
    if (fails) state.failRead = 503;
    data.rows.at(-1)!.on = false;
    const refresh = page.waitForRequest("**/api/ai-models");
    await page.keyboard.press("Space");
    await refresh;
    const result = dialog.getByText(/changed a moment ago/);
    await expect(result).toBeHidden();
    next.release();
    if (fails) {
      const retry = dialog.getByRole("button", { name: "Try again" });
      await expect(retry).toBeVisible();
      await expect(result).toBeHidden();
      await expect(retry).toBeFocused();
      await expect(retry).toBeInViewport();
      state.failRead = null;
      await page.keyboard.press("Enter");
    }
    await expect(result).toBeFocused();
    await expect(result).toBeInViewport();
    await expect(control).not.toBeChecked();
    expect(state.sent).toHaveLength(1);
  });
}

test("search retries separately from a model edit @phone", async ({ page }) => {
  const stalled = hold();
  let calls = 0;
  const { dialog } = await open(
    page,
    { read: providerOnly() },
    undefined,
    async () => {
      await page.route(
        "**/api/ai-models/web-search",
        async (route) => {
          if (++calls === 1) await stalled.pending;
          await route.fulfill({ status: 503 });
        },
        { times: 2 },
      );
    },
  );
  const lead = dialog.locator('[data-lead="search"]');
  await expect(lead).toContainText("Checking web search");
  const target = dialog.getByRole("switch", { name: "Orbit 5" });
  await press(page, target);
  await expect(target).toBeEnabled();
  await expect(target).not.toBeChecked();
  await expect(lead).toContainText("longer than usual", { timeout: 15000 });
  const retry = dialog.getByRole("button", { name: "Try again", exact: true });
  await press(page, retry);
  await expect.poll(() => calls).toBe(2);
  stalled.release();
  await expect(lead).toContainText("Web search could not be checked");
  await press(page, retry);
  await expect(lead).toContainText("Built-in search");
  await expect(lead).toBeFocused();
});

for (const action of ["default", "switch"]) {
  test(`lost response after a saved ${action} @phone`, async ({ page }) => {
    const data = providerOnly();
    const paid = action === "default";
    if (paid) data.rows[1]!.asked = [key("k1", "quillworks")];
    const { dialog } = await open(page, { read: data });
    if (paid)
      await press(page, dialog.getByRole("button", { name: /Default model/ }));
    let attempts = 0;
    await page.route(`**/api/ai-models/${action}*`, async (route) => {
      attempts++;
      if (paid) {
        expect(route.request().postDataJSON().company_pays).toBe(true);
        data.rows[0]!.default = false;
        data.rows[1]!.default = true;
        data.default!.name = data.rows[1]!.name;
      } else data.rows[1]!.on = false;
      await route.abort();
    });
    const control = dialog.getByRole(paid ? "radio" : "switch", {
      name: /Orbit 5/,
    });
    await press(page, control);
    if (paid)
      await press(
        page,
        page.getByRole("button", { name: "Make it the default" }),
      );
    await expect(dialog.getByRole("alert")).toContainText("Check the setting");
    await expect(control).toBeChecked({ checked: paid });
    await expect(control).toBeFocused();
    expect(attempts).toBe(1);
  });
}

for (const locale of ["en-US", "zh-CN"]) {
  test(`unbroken names in model confirmations ${locale} @phone`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 360, height: 640 });
    const name = "W".repeat(40);
    const supplier = "Q".repeat(40);
    const data = structuredClone(providerOnly());
    data.rows[2]!.display_name = name;
    data.rows[2]!.asked = [key("k1", "quillworks")];
    data.model_providers.quillworks.name = supplier;
    const { dialog } = await open(page, { read: data }, locale);
    for (const billing of [false, true]) {
      if (billing) await press(page, dialog.locator('[data-lead="default"]'));
      const target = dialog.getByRole(billing ? "radio" : "switch", {
        name: new RegExp(name),
      });
      await press(page, target);
      const question = page.getByRole("dialog", { name: new RegExp(name) });
      await expect(question).toBeVisible();
      if (billing) await expect(question).toContainText(supplier);
      expect(
        await question.evaluate((el) => el.scrollWidth - el.clientWidth),
      ).toBeLessThanOrEqual(1);
      const close = question.locator('[data-slot="dialog-close"]');
      await expectPressableTarget(close, 44);
      await expectPressableTarget(
        question.locator('[data-slot="dialog-footer"] button').last(),
        44,
      );
      await press(page, close);
      await expect(target).toBeFocused();
    }
  });
}

// The page is built anew for the colleague the reader has become, after the
// answer to who they are. What they were told must still be there.
for (const [locale, sentence, unavailable] of [
  [
    "en-US",
    "Only an administrator can do this.",
    "This page is not available to you.",
  ],
  ["zh-CN", "只有管理员可以执行此操作。", "你无法使用此页面。请联系管理员。"],
] as const)
  for (const [from, code] of [
    ["in the act", "not_administrator"],
    // The role is read at the request too, and that refusal has no code.
    ["at the request", ""],
  ] as const)
    test(`@phone a role lost ${from} is told in ${locale}, and stays told`, async ({
      page,
    }) => {
      const { dialog, state } = await open(
        page,
        { read: providerOnly() },
        locale,
      );
      const model = dialog.getByRole("switch", { name: "Orbit 5" });
      await expect(model).toBeVisible();
      let answered = false;
      await page.route("**/api/v1/auth/me", async (route) => {
        await new Promise((done) => setTimeout(done, 350));
        await route.fulfill({
          json: {
            id: "default",
            email: "test@example.com",
            system_role: "user",
          },
        });
        answered = true;
      });
      state.refuse = { status: 403, code };
      await press(page, model);
      await expect.poll(() => answered).toBe(true);
      await expect(model).toHaveCount(0);
      const told = dialog.getByRole("status").filter({ hasText: sentence });
      await expect(told).toContainText(unavailable);
      await expect(told).toBeFocused();
    });

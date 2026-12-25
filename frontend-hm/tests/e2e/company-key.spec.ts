import { expect, test, type Page } from "@playwright/test";

import { key, PROVIDER, providerOnly, read, row } from "../fixtures/ai-models";

import { mockAIModels } from "./utils/ai-models";
import { mockLangGraphAPI } from "./utils/mock-api";

const company = "RelaycoWorkshop".padEnd(40, "x");
const alpha = {
  id: "relayco",
  name: company,
  picture: null,
  letter: "R",
  verified: null,
  untested: false,
  passes_on: true,
  key: {
    starts_with: ["prefix-"],
    found: { en: "Create one in your account.", zh: "在账户中创建。" },
    page: "https://relayco.example/",
  },
};
const beta = {
  ...alpha,
  id: "quillworks",
  name: "Quillworks",
  letter: "Q",
  untested: true,
  passes_on: false,
  key: { ...alpha.key, starts_with: ["prefix-q"] },
};
const one = {
  id: "a",
  name: "Blue",
  offered: true,
  off: false,
  logo: { picture: null, letter: "B" },
};
const two = {
  id: "b",
  name: "Amber",
  offered: false,
  off: false,
  logo: { picture: null, letter: "A" },
};
const token = "prefix-quartz-00000000-XY23";

async function start(page: Page, chinese = false) {
  const logs: string[] = [];
  page.on("console", (message) => logs.push(message.text()));
  const data = providerOnly();
  mockLangGraphAPI(page, {
    threads: [],
    features: { branding: { provider: { display_name: "Northwind" } } },
  });
  const state = await mockAIModels(page, { read: data });
  const calls: unknown[] = [];
  const answer = {
    models: [
      one,
      two,
      { ...one, id: "c", name: "Green", off: true },
      ...Array.from({ length: 57 }, (_, i) => ({
        ...two,
        id: "extra-" + i,
        name: null,
      })),
    ],
    reason: "",
    partial: false,
    failure: "limit",
  };
  await page.route("**/api/provider-keys/catalog", (route) =>
    route.fulfill({ json: { providers: [beta, alpha] } }),
  );
  await page.route("**/api/company-model-keys/check*", (route) => {
    calls.push(route.request().postDataJSON());
    return answer.reason
      ? route.fulfill({
          status: 422,
          json: { detail: { code: answer.reason, message: token } },
        })
      : route.fulfill({ json: { models: answer.models, first: false } });
  });
  await page.route("**/api/company-model-keys*", (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    calls.push(route.request().postDataJSON());
    const results = [
      { id: "b", ok: true },
      answer.partial
        ? { id: "a", ok: false, code: answer.failure }
        : { id: "a", ok: true },
    ];
    const saved = {
      id: "k2",
      provider: "relayco",
      address: null,
      last_four: "XY23",
      version: 1,
      models: answer.partial ? ["b"] : ["a", "b"],
      added_at: "2026-12-06T10:00:00Z",
      first: false,
      readable: true,
      address_changed: false,
    };
    state.keys = [saved];
    state.read = read(
      [
        row("Blue", {
          asked: answer.partial ? [PROVIDER] : [PROVIDER, key("k2", "relayco")],
        }),
        row("Amber", { asked: [key("k2", "relayco")] }),
      ],
      { keys: [{ id: "k2", state: "working" }] },
    );
    state.read.model_providers.relayco = alpha;
    return route.fulfill({
      contentType: "application/x-ndjson",
      body:
        [...results, { id: "k2", results: results.slice().reverse() }]
          .map((v) => JSON.stringify(v))
          .join("\n") + "\n",
    });
  });
  if (chinese)
    await page.addInitScript(() => {
      document.cookie = "locale=zh-CN; path=/; SameSite=Lax";
    });
  await page.goto("/workspace/chats/new?settings=aiModels");
  const dialog = page.locator("[role=dialog].settings-navigation");
  const button = (name: string | RegExp) =>
    dialog.getByRole("button", { name, exact: true });
  const press = async (name: string | RegExp) => {
    const item = button(name);
    await expect(item).toBeEnabled();
    await item.evaluate((node: HTMLElement) =>
      node.focus({ preventScroll: true }),
    );
    await expect(item).toBeFocused();
    await page.keyboard.press("Enter");
  };
  const clean = async () => {
    expect(logs.join("")).not.toContain(token);
    expect(page.url()).not.toContain(token);
    expect(
      await page.evaluate(() =>
        JSON.stringify([history.state, localStorage, sessionStorage]),
      ),
    ).not.toContain(token);
  };
  const fits = async () => {
    const over = await dialog.evaluate((root) =>
      Array.from(root.querySelectorAll("button, p, label, h2, input"))
        .filter(
          (el) =>
            el.getBoundingClientRect().right >
            root.getBoundingClientRect().right + 1,
        )
        .map((el) => el.tagName),
    );
    expect(over).toEqual([]);
  };
  await press(chinese ? /你公司自己的密钥/ : /Your company's own keys/);
  const heading = dialog.getByRole("heading", { level: 1 });
  await expect(heading).toContainText(
    chinese ? "你公司自己的密钥" : "Your company's own keys",
  );
  expect(
    await heading.evaluate((h) => h.scrollWidth <= h.clientWidth + 1),
  ).toBe(true);
  await press(chinese ? "添加密钥" : "Add a key");
  return { calls, answer, dialog, button, press, clean, fits };
}

test("the provider tile opens its row and enlarged text keeps room for model selection @phone", async ({
  page,
}) => {
  const { dialog, button, press, fits } = await start(page);
  const tile = button(company)
    .locator("xpath=ancestor::li")
    .locator("[data-theme-part=tile]");
  await tile.scrollIntoViewIfNeeded();
  const point = await tile.evaluate(async (node) => {
    let bounds = node.getBoundingClientRect(),
      stable = 0;
    while (stable < 15) {
      await new Promise(requestAnimationFrame);
      const next = node.getBoundingClientRect();
      stable = next.x === bounds.x && next.y === bounds.y ? stable + 1 : 0;
      bounds = next;
    }
    const x = bounds.left + bounds.width / 2,
      y = bounds.top + bounds.height / 2;
    const isButton =
      document.elementFromPoint(x, y)?.closest("button") ===
      node.closest("li")?.querySelector("button");
    return { x, y, isButton, touch: matchMedia("(pointer: coarse)").matches };
  });
  expect(point.isButton).toBe(true);
  if (point.touch) await page.touchscreen.tap(point.x, point.y);
  else await page.mouse.click(point.x, point.y);
  await dialog.locator('input[type="password"]').fill(token);
  await page.addStyleTag({ content: "html{font-size:200%!important}" });
  await press("Check the key");
  const search = dialog.getByRole("searchbox");
  await expect(search).toBeVisible();
  expect(
    await search.evaluate((node) => node.parentElement!.clientHeight),
  ).toBeGreaterThan(140);
  await fits();
});

test("a slow check cannot reopen the model picker after Back @phone", async ({
  page,
}) => {
  const { press, dialog } = await start(page);
  await press(company);
  await dialog.locator('input[type="password"]').fill(token);
  let release!: () => void;
  const hold = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/company-model-keys/check*", async (route) => {
    await hold;
    await route.fallback();
  });
  const answered = page.waitForResponse("**/api/company-model-keys/check*");
  await press("Check the key");
  await expect(
    dialog.getByRole("status").filter({ hasText: /longer/ }),
  ).toBeVisible({ timeout: 14000 });
  await page.goBack();
  await expect(dialog.getByText("Where is the key from?")).toBeVisible();
  release();
  await answered;
  await expect(dialog.getByText("Which models from this key?")).toBeVisible({
    visible: false,
  });
  await press("Quillworks");
  await expect(dialog.locator('input[type="password"]')).toHaveValue("");
});

test("Forward restores an editable key while a previous check is pending @phone", async ({
  page,
}) => {
  const { press, dialog, answer } = await start(page);
  await press(company);
  const field = dialog.locator('input[type="password"]');
  await field.fill(token);
  let release!: () => void;
  const hold = new Promise<void>((resolve) => {
    release = resolve;
  });
  const path = "**/api/company-model-keys/check*";
  await page.route(
    path,
    async (route) => {
      await hold;
      await route.fulfill({ json: { models: [one], first: false } });
    },
    { times: 1 },
  );
  const started = page.waitForRequest(path);
  await press("Check the key");
  await started;
  await page.goBack();
  await expect(dialog.getByText("Where is the key from?")).toBeVisible();
  await page.goForward();
  await expect(field).toHaveValue(token);
  await expect(field).toBeEditable();
  answer.reason = "refused";
  await press("Check the key");
  await expect(dialog.getByRole("alert")).toContainText("did not accept");
  const answered = page.waitForResponse(path);
  release();
  await (await answered).finished();
  await expect(field).toBeEditable();
  await expect(dialog.getByRole("alert")).toContainText("did not accept");
  answer.reason = "";
  await press("Check the key");
  await expect(dialog.getByRole("searchbox")).toBeVisible();
});

test("an address refusal can affect a whole check or one model @phone", async ({
  page,
}) => {
  const { press, dialog, answer, clean } = await start(page);
  await press(company);
  const field = dialog.locator('input[type="password"]');
  await field.fill(token);
  answer.reason = "address";
  await press("Check the key");
  const message = "This address is not allowed.";
  await expect(dialog.getByRole("alert")).toContainText(message);
  await expect(field).toHaveValue(token);
  answer.reason = "";
  await press("Check the key");
  await dialog.getByRole("checkbox", { name: /Amber/ }).check();
  await page.route(
    "**/api/company-model-keys*",
    (route) =>
      route.fulfill({
        status: 422,
        json: { detail: { code: "address", message: token } },
      }),
    { times: 1 },
  );
  await press("Add 2 models");
  await expect(dialog.getByRole("alert")).toContainText(message);
  await expect(dialog).not.toContainText(token);
  answer.partial = true;
  answer.failure = "address";
  await press("Add 2 models");
  await expect(dialog.getByText(/1 of 2 could not be added/)).toBeVisible();
  await expect(dialog.getByText(message)).toBeVisible();
  await expect(dialog.getByText("Works", { exact: true })).toBeVisible();
  await press("Done");
  await expect(dialog.getByText(/XY23/)).toBeVisible();
  await clean();
});

test("retains each model failure until the reader goes back @phone", async ({
  page,
}) => {
  const { press, dialog, answer } = await start(page);
  await press(company);
  const field = dialog.locator('input[type="password"]');
  await field.fill(token);
  const failures = [
    ["refused", "The model provider did not accept this key."],
    ["model", "This model can't be used with this key."],
    ["limit", "This key is at its limit."],
    [
      "not_now",
      "The model provider isn't taking requests with this key now. The key may be out of credit, or too many were sent.",
    ],
    ["timeout", "The model provider took too long to answer."],
    ["no_answer", "The model provider did not answer."],
  ];
  answer.models = failures.map((_, i) => ({
    ...one,
    id: "case" + i,
    name: "Sample " + i,
  }));
  await press("Check the key");
  const results = failures.map(([code], i) => ({
    id: "case" + i,
    ok: false,
    code,
  }));
  await page.route("**/api/company-model-keys*", (route) =>
    route.request().method() === "POST"
      ? route.fulfill({
          contentType: "application/x-ndjson",
          body: [...results, { id: null, results }]
            .map((v) => JSON.stringify(v))
            .join("\n"),
        })
      : route.fallback(),
  );
  await press("Add 6 models");
  await expect(
    dialog.getByText("No model could be added, so the key was not saved."),
  ).toBeVisible();
  for (const [, label] of failures)
    await expect(dialog.getByText(label!, { exact: true })).toBeVisible();
  await press("Back to the key");
  await expect(field).toHaveValue(token);
});

test("leaving while the save runs does not reopen the details @phone", async ({
  page,
}) => {
  const { press, dialog } = await start(page);
  await press(company);
  await dialog.locator('input[type="password"]').fill(token);
  await press("Check the key");
  await dialog.getByRole("checkbox", { name: /Amber/ }).check();
  let release!: () => void;
  const hold = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/company-model-keys*", async (route) => {
    if (route.request().method() === "POST") await hold;
    await route.fallback();
  });
  await press("Add 2 models");
  await expect(dialog.getByText("Testing the models…")).toBeVisible();
  await page.goBack();
  await expect(dialog.getByText("Still adding the key.")).toBeVisible();
  release();
  await expect(dialog.getByRole("button", { name: /XY23/ })).toBeVisible();
  await expect(dialog.getByText("Added.")).toHaveCount(0);
});

for (const chinese of [false, true]) {
  test(
    "adding from a large list with a keyboard " +
      (chinese ? "in Chinese" : "in English") +
      " @phone",
    async ({ page }) => {
      const { press, button, clean, dialog, calls, fits } = await start(
        page,
        chinese,
      );
      await expect(
        dialog.getByRole("heading", {
          name: chinese ? "尚未测试" : "Not tested yet",
        }),
      ).toBeVisible();
      await expect(dialog.locator("li button").last()).toContainText(
        chinese ? "其他地址" : "Another address",
      );
      await fits();
      await press(company);
      await expect(
        dialog.getByText(
          chinese ? "在账户中创建。" : "Create one in your account.",
        ),
      ).toBeVisible();
      await dialog.locator('input[type="password"]').fill("  " + token + "  ");
      await expect(dialog.getByText(/Quillworks/)).toHaveCount(0);
      await fits();
      await press(chinese ? "检查密钥" : "Check the key");
      const search = dialog.getByRole("searchbox");
      await expect(search).toBeVisible();
      await fits();
      await expect(dialog.getByRole("checkbox").first()).toBeChecked();
      await expect(
        dialog.getByRole("checkbox", { name: /Green/ }),
      ).not.toBeChecked();
      await expect(
        dialog.getByText(chinese ? /图片/ : /pictures/).first(),
      ).toBeVisible();
      await search.fill("AmB");
      await dialog.getByRole("checkbox", { name: /Amber/ }).press("Space");
      await search.fill("extra-4");
      await expect(
        button(chinese ? "添加 2 个模型" : "Add 2 models"),
      ).toBeEnabled();
      await press(chinese ? "添加 2 个模型" : "Add 2 models");
      await expect(dialog.getByText(/XY23/)).toBeVisible();
      expect(calls).toEqual([
        { provider: "relayco", key: token },
        { provider: "relayco", key: token, models: ["a", "b"] },
      ]);
      await expect(dialog.locator('input[type="password"]')).toHaveCount(0);
      await expect(dialog).not.toContainText(token);
      await fits();
      await clean();
      await press(chinese ? "返回 AI 模型" : "Back to AI models");
      await expect(dialog.getByRole("switch", { name: "Amber" })).toBeVisible();
      if (!chinese)
        await expect(
          dialog.getByText("From Northwind, then your " + company + " key"),
        ).toBeVisible();
    },
  );
}

test("a mistaken provider, failed checks and a partial save @phone", async ({
  page,
}) => {
  const { dialog, press, answer, clean } = await start(page);
  await press("Quillworks");
  const field = dialog.locator('input[type="password"]');
  await field.fill("prefix-secret");
  await press("Change to " + company);
  await expect(dialog.getByText(/passes them on/)).toBeVisible();
  await expect(field).toHaveValue("prefix-secret");
  for (const [code, notice] of [
    ["refused", /did not accept/],
    ["busy", /minute/],
    ["no_answer", /did not answer/],
    ["timeout", /too long/],
  ] as const) {
    answer.reason = code;
    await press("Check the key");
    await expect(dialog.getByRole("alert")).toContainText(notice);
    await expect(field).toHaveValue("prefix-secret");
    await expect(dialog).not.toContainText(token);
  }
  answer.reason = "";
  answer.partial = true;
  await field.fill(token);
  await press("Check the key");
  await expect(dialog.getByRole("searchbox")).toBeVisible();
  await page.goBack();
  await expect(field).toHaveValue(token);
  await press("Check the key");
  await dialog.getByRole("checkbox", { name: /Amber/ }).press("Space");
  await press("Add 2 models");
  await expect(dialog.getByText(/1 of 2 could not be added/)).toBeVisible();
  await expect(dialog.getByText("This key is at its limit.")).toBeVisible();
  await press("Done");
  await expect(dialog.getByText(/XY23/)).toBeVisible();
  await clean();
});

test("a custom destination is checked without a provider id @phone", async ({
  page,
}) => {
  const { dialog, press, calls } = await start(page);
  await press(/Another address/);
  await dialog.locator('input[type="password"]').fill(token);
  await expect(dialog.getByText(/Quillworks/)).toHaveCount(0);
  const address = dialog.getByLabel("Address", { exact: true });
  await address.fill("http://models.example");
  await press("Check the key");
  await expect(dialog.getByRole("alert")).toContainText("https://");
  expect(calls).toHaveLength(0);
  await address.fill("https://models.example/v1");
  await press("Check the key");
  await expect(dialog.getByRole("searchbox")).toBeVisible();
  expect(calls).toEqual([{ address: "https://models.example/v1", key: token }]);
});

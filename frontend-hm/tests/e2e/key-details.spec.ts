import { expect, test, type Locator } from "@playwright/test";

import { key, PROVIDER, read, row } from "../fixtures/ai-models";

import { mockAIModels } from "./utils/ai-models";
import { mockLangGraphAPI } from "./utils/mock-api";

for (const chinese of [false, true])
  test(`key actions by keyboard (${chinese ? "zh" : "en"}) @phone`, async ({
    page,
  }) => {
    const provider = "Relay".padEnd(40, "x");
    const label = "Model".padEnd(40, "a");
    const source = key("k1", "relayco");
    const data = read(
      [
        row("blue", {
          display_name: "Blue",
          asked: [source, PROVIDER],
          default: true,
        }),
        row("amber", {
          display_name: label,
          asked: [source],
          people_last_30_days: 6,
        }),
      ],
      { keys: [{ id: "k1", state: "working" }] },
    );
    data.model_providers = {
      ...data.model_providers,
      relayco: { name: provider, picture: null, letter: "R" },
    };
    const item = {
      id: "k1",
      provider: "relayco",
      address: null,
      last_four: "AB12",
      models: ["blue", "amber"],
      added_at: "2026-01-11T11:00:00Z",
      first: false,
      version: 8,
    };
    mockLangGraphAPI(page, {
      threads: [],
      features: { branding: { provider: { display_name: provider } } },
    });
    const gateway = await mockAIModels(page, { keys: [item], read: data });
    const models = ["blue", "amber", "green"].map((id, i) => ({
      id,
      name: ["Blue", label, "Green"][i],
      logo: { letter: "X", picture: null },
      off: false,
      offered: i === 0,
    }));
    await page.route("**/api/provider-keys/catalog", (route) =>
      route.fulfill({ json: { providers: [] } }),
    );
    await page.route("**/api/company-model-keys/k1/choices*", (route) =>
      route.fulfill({ json: { models } }),
    );
    await page.route("**/api/company-model-keys/k1/discover*", (route) =>
      route.fulfill({
        json: { models, new: ["green"], since: item.added_at, reached: 3 },
      }),
    );
    await page.route("**/api/company-model-keys/k1/first", (route) => {
      item.first = true;
      item.version++;
      return route.fulfill({ json: { id: "k1", first: true } });
    });
    await page.route("**/api/company-model-keys/k1*", (route) => {
      const results = [
        { id: "blue", ok: true },
        { id: "amber", ok: false, code: "model" },
      ];
      return route.fulfill({
        contentType: "application/x-ndjson",
        body: [
          ...results,
          { id: "k1", results, replaced: false, lost: ["amber"] },
        ]
          .map((r) => JSON.stringify(r))
          .join("\n"),
      });
    });
    if (chinese)
      await page.addInitScript(() => {
        document.cookie = "locale=zh-CN; path=/; SameSite=Lax";
      });
    await page.goto("/workspace/chats/new?settings=aiModels");
    const dialog = page.locator("[role=dialog].settings-navigation");
    const heading = dialog.getByRole("heading", { level: 1 });
    const focus = async (item: Locator) => {
      await expect(item).toBeEnabled();
      await item.evaluate((node: HTMLElement) =>
        node.focus({ preventScroll: true }),
      );
      await expect(item).toBeFocused();
    };
    const press = async (name: string | RegExp) => {
      await focus(dialog.getByRole("button", { name, exact: true }));
      await page.keyboard.press("Enter");
    };
    const fits = async () => {
      // Background content is inert while the confirmation is open.
      await expect(dialog.locator("h1")).toHaveCount(1);
      const outside = await page.evaluate(async () => {
        function measure() {
          return Array.from(document.querySelectorAll("[role=dialog]")).flatMap(
            (d) => {
              const parent = d.getBoundingClientRect();
              return Array.from(
                d.querySelectorAll("button, p, label, h1, h2, input"),
              ).map((el) => ({
                tag: el.tagName,
                rect: el.getBoundingClientRect(),
                parent,
              }));
            },
          );
        }
        let sample = measure(),
          stable = 0;
        while (stable < 15) {
          await new Promise(requestAnimationFrame);
          const next = measure();
          stable =
            JSON.stringify(sample) === JSON.stringify(next) ? stable + 1 : 0;
          sample = next;
        }
        return sample
          .filter(
            ({ rect, parent }) =>
              rect.width > 0 &&
              (rect.left < parent.left - 1 || rect.right > parent.right + 1),
          )
          .map((entry) => entry.tag);
      });
      expect(outside).toEqual([]);
    };
    await press(chinese ? /你公司自己的密钥/ : /Your company's own keys/);
    await press(/AB12/);
    await expect(heading).toContainText(provider);
    const priority = dialog.getByRole("switch");
    await focus(priority);
    await fits();
    const before = await priority.boundingBox();
    await page.keyboard.press("Space");
    await expect(priority).toBeChecked();
    await fits();
    expect(await priority.boundingBox()).toEqual(before);
    await press(chinese ? "查找新模型" : "Look for new models");
    await expect(dialog.getByText(/Green/)).toBeVisible();
    await expect(
      dialog.getByRole("button", {
        name: chinese ? "查找新模型" : "Look for new models",
      }),
    ).toBeFocused();
    await press(chinese ? "此密钥的模型" : "Models from this key");
    const checked = dialog.getByRole("checkbox", { name: label });
    await expect(checked).toBeChecked();
    await fits();
    await focus(checked);
    await page.keyboard.press("Space");
    const question = page
      .locator("[role=dialog]:not(.settings-navigation)")
      .last();
    await expect(question).toContainText("6");
    await fits();
    await page.keyboard.press("Escape");
    await expect(checked).toBeFocused();
    await page.goBack();
    await press(chinese ? "更换密钥" : "Replace key");
    await focus(dialog.locator("input[type=password]"));
    await page.keyboard.type("sample-replacement");
    await fits();
    await press(chinese ? "更换" : "Replace");
    await expect(dialog.getByRole("alert")).toContainText(label);
    await fits();
    await press(chinese ? "保留旧密钥" : "Keep the old one");
    const remove = dialog.getByRole("button", {
      name: chinese ? "移除此密钥…" : "Remove this key…",
    });
    await focus(remove);
    await page.keyboard.press("Enter");
    await expect(question).toContainText(provider);
    await fits();
    await page.keyboard.press("Escape");
    await expect(remove).toBeFocused();
    gateway.keys = [];
    gateway.read = read([row("blue", { default: true })]);
    await page.route(
      chinese
        ? "**/api/company-model-keys/k1/models*"
        : "**/api/company-model-keys/k1*",
      (route) =>
        route.fulfill({ status: 404, json: { detail: { code: "missing" } } }),
    );
    if (chinese) {
      await press("此密钥的模型");
      await focus(dialog.getByRole("checkbox", { name: "Green" }));
      await page.keyboard.press("Space");
      await press("完成");
    } else {
      await press("Replace key");
      await focus(dialog.locator("input[type=password]"));
      await page.keyboard.type("sample-replacement");
      await press("Replace");
    }
    const keys = chinese ? "你公司自己的密钥" : "Your company's own keys";
    await expect(heading).toHaveText(keys);
    await page.goBack();
    await expect(
      dialog.getByRole("button", { name: new RegExp(keys) }),
    ).toBeVisible();
  });

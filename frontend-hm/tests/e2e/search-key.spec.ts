import { expect, test, type Locator, type Page } from "@playwright/test";

import { providerOnly } from "../fixtures/ai-models";
import { builtIn, chosenOwn, offer, own } from "../fixtures/web-search";

import { mockAIModels } from "./utils/ai-models";
import { mockLangGraphAPI } from "./utils/mock-api";
import { pressControl } from "./utils/pressable-target";

const LONG = "A".repeat(40);

async function press(page: Page, control: Locator) {
  await control.scrollIntoViewIfNeeded();
  await pressControl(page, control);
}

async function open(page: Page, zh = false) {
  mockLangGraphAPI(page, { threads: [] });
  await mockAIModels(page, { read: providerOnly() });
  // Every alert the page draws, however briefly, and the locale of the visit.
  await page.addInitScript((chinese) => {
    if (chinese) document.cookie = "locale=zh-CN; path=/; SameSite=Lax";
    const told: string[] = [];
    Object.assign(window, { told });
    new MutationObserver(() => {
      for (const node of document.querySelectorAll(
        ".settings-navigation [role=alert]",
      ))
        told.push(node.textContent ?? "");
    }).observe(document, { childList: true, subtree: true });
  }, zh);
  const name = zh ? LONG : offer.name;
  const start = { ...builtIn(), offers: [{ ...offer, name }] };
  let data = start;
  const writes: string[] = [];
  await page.route("**/api/ai-models/web-search", async (route) => {
    if (route.request().method() === "POST") {
      const { action, key, id, version } = route.request().postDataJSON() as {
        action: string;
        key?: string;
        id: string;
        version: number;
      };
      expect(version).toBe(data.version);
      expect(id).toBe(action === "add" ? offer.id : own.id);
      writes.push(`${action} ${key ?? ""}`.trim());
      data =
        action === "remove"
          ? { ...start, version: version + 1 }
          : chosenOwn(version + 1);
    }
    await route.fulfill({ json: data });
  });
  await page.goto("/workspace/chats/new?settings=aiModels");
  const dialog = page.locator("[role=dialog].settings-navigation");
  const button = (label: string | RegExp) =>
    dialog.getByRole("button", {
      name: label,
      exact: typeof label === "string",
    });
  await press(page, dialog.locator('[data-lead="search"]'));
  return { dialog, writes, button };
}

const focusedText = (page: Page) =>
  page.evaluate(() =>
    document.activeElement === document.body
      ? null
      : document.activeElement?.textContent,
  );

const alerts = (page: Page) =>
  page.evaluate(() => (window as unknown as { told: string[] }).told);

test("adding, replacing and removing a web search credential @phone", async ({
  page,
}) => {
  const { dialog, writes, button } = await open(page);
  const chosen = dialog.getByRole("radio", { name: /Brook Index.*Your key/ });
  await press(page, button("Add a key"));
  await expect(dialog.getByText("1 of 2", { exact: true })).toBeVisible();
  await press(page, button(offer.name));
  await expect(dialog.getByText("2 of 2", { exact: true })).toBeVisible();
  for (const [action, value, said] of [
    ["Check and use this key", "sample-one", "Brook Index key added."],
    ["Save the new key", "sample-two", "The new key works."],
  ] as const) {
    await dialog.getByLabel("Brook Index key").fill(value);
    await expect(dialog.getByText(/addresses of the pages/)).toBeVisible();
    await press(page, button(action));
    await expect(chosen).toBeChecked();
    await expect.poll(() => focusedText(page)).toContain(said);
    await press(page, button(/^Brook Index key/));
    if (value === "sample-one") await press(page, button("Replace key"));
  }
  await press(page, button("Remove this key…"));
  await press(page, page.getByRole("button", { name: "Remove", exact: true }));
  await expect(button("Add a key")).toBeEnabled();
  await expect(
    dialog.getByRole("radio", { name: /No key needed/ }),
  ).toBeChecked();
  await expect.poll(() => focusedText(page)).toBe("Key removed.");
  expect(writes).toEqual([
    "add sample-one",
    "replace sample-two",
    "remove",
  ]);
  expect(await alerts(page)).toEqual([]);
  // One step back is the page before Web search, whatever was opened above it.
  await page.goBack();
  await expect(dialog.locator('[data-lead="search"]')).toBeFocused();
});

test("a reload in the key form returns to Web search @phone", async ({
  page,
}) => {
  const { dialog, button } = await open(page);
  await press(page, button("Add a key"));
  await press(page, button(offer.name));
  await expect(dialog.getByLabel("Brook Index key")).toBeVisible();
  await page.reload();
  await expect(dialog.getByRole("radio", { name: /Built-in/ })).toBeChecked();
  expect(await alerts(page)).toEqual([]);
  await page.goBack();
  await expect(dialog.locator('[data-lead="search"]')).toBeVisible();
});

test("long search names wrap in the Chinese key form @phone", async ({
  page,
}) => {
  const { dialog, button } = await open(page, true);
  await press(page, button("添加密钥"));
  await press(page, button(LONG));
  await expect(button("检查并使用此密钥")).toBeInViewport({ ratio: 1 });
  await expect(dialog.getByText(/以及打开的网页地址/)).toBeVisible();
  expect(
    await dialog
      .locator("section")
      .first()
      .evaluate((node) => node.scrollWidth - node.clientWidth),
  ).toBeLessThanOrEqual(1);
  // With text twice as large, the title keeps room beside the step it is at.
  await page.addStyleTag({ content: "html{font-size:200%!important}" });
  const title = dialog.getByRole("heading", { name: "添加搜索密钥" });
  await expect(title).toBeVisible();
  expect(
    await title.evaluate((node) => {
      const step = [...node.ownerDocument.querySelectorAll("span")].find(
        (item) => item.textContent === "第 2 步，共 2 步",
      )!;
      const words = node.ownerDocument.createRange();
      words.selectNodeContents(node);
      const a = words.getBoundingClientRect();
      const b = step.getBoundingClientRect();
      return a.right <= b.left || a.bottom <= b.top;
    }),
  ).toBe(true);
});

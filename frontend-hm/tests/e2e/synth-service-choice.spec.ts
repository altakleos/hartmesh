import { expect, test, type Page } from "@playwright/test";

import {
  agent as synth,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

import { atEverySize } from "./utils/low-rows";
import { expectPressableTarget } from "./utils/pressable-target";

const choices = {
  without: {
    name: { en: "Look only", zh: "仅查看" },
    text: {
      en: "Reads {service} and prepares orders. A person places them.",
      zh: "读取 {service} 并准备订单，由人来下单。",
    },
  },
  with: {
    name: { en: "May also order", zh: "也可以下单" },
    text: {
      en: "Places orders for you, too.",
      zh: "也会替你下单。",
    },
  },
};
const words = {
  en: {
    locale: "en-US",
    section: "Your connections",
    change: "Change what it may do: Sample Shop",
    title: "Sample Shop for Researcher",
    cancel: "Cancel",
    save: "Save",
    refused: "There is nothing to choose for Sample Shop right now.",
  },
  zh: {
    locale: "zh-CN",
    section: "你的连接",
    change: "更改它可以做什么：Sample Shop",
    title: "Researcher 使用的 Sample Shop",
    cancel: "取消",
    save: "保存",
    refused: "Sample Shop 目前没有可选择的设置。",
  },
};

async function arrange(page: Page, granted: boolean) {
  const state = await setupAgents(page, { instance: synth() });
  state.feature.agent_instances!.connections = true;
  const base = `/api/agent-instances/${state.instance.id}/my-connections`;
  const now = { granted, choice: granted ? "without" : null };
  const writes: string[] = [];
  await page.route(
    `**/api/agent-instances/${state.instance.id}/connections`,
    (route) => route.fulfill({ json: { connections: [] } }),
  );
  await page.route(`**${base}**`, async (route) => {
    const request = route.request();
    if (request.method() === "GET")
      return route.fulfill({
        json: {
          connections: [
            {
              service_id: "sample-shop",
              name: "Sample Shop",
              account_label: "toni@example.com",
              state: "connected",
              granted_at: null,
              limited: false,
              choices,
              ...now,
            },
          ],
        },
      });
    const path = new URL(request.url()).pathname.slice(base.length);
    writes.push(`${request.method()} ${path} ${request.postData() ?? ""}`);
    if (path.endsWith("/choice"))
      now.choice = (request.postDataJSON() as { choice: string }).choice;
    else {
      now.granted = request.method() === "PUT";
      now.choice = now.granted ? "without" : null;
    }
    return route.fulfill({ status: 204 });
  });
  await page.goto(
    `/workspace/instances?instance=${state.instance.id}&tab=settings&section=my-connections`,
  );
  return writes;
}

test("a person switches a service on, and lets the synth do more with it @phone @workspace-smoke", async ({
  page,
}) => {
  const copy = words.en;
  const writes = await arrange(page, false);
  const section = page.getByRole("region", { name: copy.section });
  const link = section.getByRole("button", { name: copy.change });
  const control = section.getByRole("switch");
  await expect(control).not.toBeChecked();
  await expect(link).toHaveCount(0);
  await control.press("Space");
  await expect(section.getByRole("listitem")).toContainText(
    "Look only · toni@example.com · Connected",
  );
  await expect(control).toBeFocused();

  await link.press("Enter");
  const window = page.getByRole("dialog", { name: copy.title });
  await expect(window.getByRole("radio", { name: "Look only" })).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(
    window.getByRole("radio", { name: "May also order" }),
  ).toBeChecked();
  await page.keyboard.press("Escape");
  await expect(window).toHaveCount(0);
  await expect(link).toBeFocused();
  await link.press("Enter");
  await expect(window.getByRole("radio", { name: "Look only" })).toBeChecked();
  await window.getByText("May also order", { exact: true }).click();
  await window.getByRole("button", { name: copy.save }).press("Enter");
  await expect(window).toHaveCount(0);
  await expect(link).toBeFocused();
  await expect(section.getByRole("listitem")).toContainText(
    "May also order · toni@example.com · Connected",
  );
  expect(writes).toEqual([
    "PUT /sample-shop ",
    'PUT /sample-shop/choice {"choice":"with"}',
  ]);
});

for (const [language, copy] of Object.entries(words))
  test(`the row and the window hold at every size, ${language} @phone @workspace-smoke`, async ({
    page,
    isMobile,
    baseURL,
  }) => {
    test.setTimeout(120_000);
    await page
      .context()
      .addCookies([{ name: "locale", value: copy.locale, url: baseURL! }]);
    await arrange(page, true);
    const link = page.getByRole("button", { name: copy.change });
    const wide = () =>
      page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    const target = (small: boolean) => (small && isMobile ? 44 : 24);
    await atEverySize(page, async () => {
      expect(await wide()).toBeLessThanOrEqual(0);
      await expectPressableTarget(link, 24);
      // The link stands below what is said of the account, at any width.
      const [above, below] = await link.evaluate((button) => [
        button.parentElement!.previousElementSibling!.getBoundingClientRect()
          .bottom,
        button.getBoundingClientRect().bottom,
      ]);
      expect(below).toBeGreaterThan(above);
    });
    await link.click();
    const window = page.getByRole("dialog", { name: copy.title });
    await expect(window).toBeVisible();
    await atEverySize(page, async (small) => {
      expect(await wide()).toBeLessThanOrEqual(0);
      const past = await window.evaluate((dialog) =>
        [dialog, ...dialog.querySelectorAll("form, fieldset, label, p, h2")]
          .filter((part) => part.scrollWidth > part.clientWidth + 1)
          .map((part) => part.textContent),
      );
      expect(past).toEqual([]);
      for (const name of [copy.cancel, copy.save]) {
        const button = window.getByRole("button", { name });
        await expect(button).toBeInViewport({ ratio: 0.99 });
        await expectPressableTarget(button, target(small));
      }
      for (const radio of await window.getByRole("radio").all()) {
        await radio.scrollIntoViewIfNeeded();
        await expect(radio).toBeInViewport();
      }
    });

    // A refusal is seen when it comes, above the buttons, also with large text.
    await page.route("**/my-connections/sample-shop/choice", (route) =>
      route.fulfill({
        status: 409,
        json: { detail: "private diagnostic", reason: "no-choice" },
      }),
    );
    const save = window.getByRole("button", { name: copy.save });
    const refused = window.getByRole("alert");
    await atEverySize(page, async () => {
      await window.getByRole("radio").nth(1).check();
      await expect(refused).toHaveCount(0);
      await window.getByRole("radio").first().scrollIntoViewIfNeeded();
      await save.click();
      await expect(refused).toHaveText(copy.refused);
      // WebKit scrolls by whole pixels: up to one of the line's spacing is left.
      await expect(refused).toBeInViewport({ ratio: 0.95 });
      const [below, above] = await Promise.all([
        refused.evaluate((part) => part.getBoundingClientRect().bottom),
        save.evaluate(
          (part) => part.parentElement!.getBoundingClientRect().top,
        ),
      ]);
      expect(below).toBeLessThanOrEqual(above + 1);
      await window.getByRole("radio").first().check();
    });
  });

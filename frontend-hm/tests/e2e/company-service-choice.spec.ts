import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  agent as synth,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";
import { adminService, connection } from "../fixtures/connection-rows";
import { choiceWords } from "../fixtures/service-choice";

import { connections, CONNECTIONS, listPage } from "./utils/connections";
import { atEverySize, lowRow, settled, sideways } from "./utils/low-rows";
import { expectPressableTarget } from "./utils/pressable-target";

const words = {
  en: {
    locale: "en-US",
    company: "Company connections",
    details: "Details: Sample Mail",
    connect: "Connect for the company: Sample CRM",
    change: "Change what it may do",
    reconnect: /^Reconnect/,
    stays: "It stays set to “May also order”.",
    next: "Continue to Sample Docs",
    title: "Sample Mail for the company",
    synthTitle: "Sample Mail for Researcher",
    limited: "Look only",
    save: "Save",
    cancel: "Cancel",
    done: "Done",
    refused: "There is nothing to choose for Sample Mail right now.",
    limit:
      "Not with the company's account. You can change that under Company connections.",
  },
  zh: {
    locale: "zh-CN",
    company: "公司连接",
    details: "详情：Sample Mail",
    connect: "为公司连接：Sample CRM",
    change: "更改它可以做什么",
    reconnect: /^重新连接/,
    stays: "它仍然设置为“也可以下单”。",
    next: "前往 Sample Docs",
    title: "公司的 Sample Mail",
    synthTitle: "Researcher 使用的 Sample Mail",
    limited: "只看",
    save: "保存",
    cancel: "取消",
    done: "完成",
    refused: "Sample Mail 目前没有可选择的设置。",
    limit: "公司的账号不允许此操作。你可以在“公司连接”中更改。",
  },
};

/** An open window: nothing goes past its edge, its buttons are in sight, each choice can be reached. */
async function holds(
  page: Page,
  window: Locator,
  buttons: string[],
  touch: boolean,
) {
  await settled(window);
  expect(await sideways(window)).toBeLessThanOrEqual(1);
  const past = await window.evaluate((dialog) =>
    [...dialog.querySelectorAll("form, fieldset, label, p, h2")]
      .filter((part) => part.scrollWidth > part.clientWidth + 1)
      .map((part) => part.textContent),
  );
  expect(past).toEqual([]);
  for (const name of buttons)
    await expectPressableTarget(
      window.getByRole("button", { name, exact: true }),
      touch ? 44 : 24,
    );
  for (const radio of await window.getByRole("radio").all()) {
    await radio.scrollIntoViewIfNeeded();
    await expect(radio).toBeInViewport();
  }
}

/** After "Save", the reason for a refusal is in sight, above the buttons. */
async function tells(window: Locator, copy: (typeof words)["en"], at: number) {
  const refused = window.getByRole("alert");
  const save = window.getByRole("button", { name: copy.save, exact: true });
  await window.getByRole("radio").nth(at).check();
  await save.click();
  await expect(refused).toHaveText(copy.refused);
  await expect(refused).toBeInViewport({ ratio: 0.95 });
  const below = await refused.evaluate(
    (part) => part.getBoundingClientRect().bottom,
  );
  const above = await save.evaluate(
    (part) => part.parentElement!.getBoundingClientRect().top,
  );
  expect(below).toBeLessThanOrEqual(above + 1);
}

for (const [language, copy] of Object.entries(words)) {
  test(`the company's list, Details and the window hold at every size, ${language} @phone @workspace-smoke`, async ({
    page,
    isMobile,
  }) => {
    test.setTimeout(120_000);
    const state = await connections(
      page,
      [
        adminService("sample-calendar", 1, { company: connection() }),
        adminService("sample-mail", 1, {
          company: connection({ choice: "without" }),
          choices: choiceWords,
        }),
        adminService("sample-crm", 0, { choices: choiceWords }),
        adminService("sample-docs", 1, {
          company: connection({
            state: "needs-reconnect",
            state_reason: "token-refused",
            choice: "with",
          }),
          choices: choiceWords,
        }),
      ],
      { zh: language === "zh" },
    );
    state.onChange = async (route) => {
      await route.fulfill({
        status: 409,
        json: { detail: "private diagnostic", reason: "no-choice" },
      });
      return true;
    };
    await page.goto(CONNECTIONS);
    await page
      .getByRole("button", { name: copy.company, exact: true })
      .press("Enter");
    const list = listPage(page);
    const chosen = lowRow(list, page, "Sample Mail");
    await expect(chosen).toContainText(copy.limited);
    await atEverySize(page, async () => {
      expect(await sideways(list)).toBeLessThanOrEqual(1);
      const large = await page.evaluate(
        () => document.documentElement.style.fontSize !== "",
      );
      // The mark stands on the name's line and makes the row no higher.
      if (!large) {
        const [mail, calendar] = await Promise.all([
          chosen.boundingBox(),
          lowRow(list, page, "Sample Calendar").boundingBox(),
        ]);
        expect(Math.abs(mail!.height - calendar!.height)).toBeLessThanOrEqual(
          1,
        );
      }
    });

    const button = (name: string) =>
      page.getByRole("button", { name, exact: true });
    await button(copy.connect).press("Enter");
    const question = page.getByRole("dialog").last();
    await expect(question.getByRole("radio")).toHaveCount(2);
    await atEverySize(page, (small) =>
      holds(page, question, [copy.cancel], small && isMobile),
    );
    await page.keyboard.press("Escape");
    await expect(page.getByRole("radio")).toHaveCount(0);

    // A new sign-in keeps the choice, and says so in place of asking again.
    await list.getByRole("button", { name: copy.reconnect }).press("Enter");
    const again = page.getByRole("dialog").last();
    await expect(again).toContainText(copy.stays);
    await expect(again.getByRole("radio")).toHaveCount(0);
    await atEverySize(page, (small) =>
      holds(page, again, [copy.cancel, copy.next], small && isMobile),
    );
    await page.keyboard.press("Escape");
    await expect(page.getByText(copy.stays)).toHaveCount(0);

    await button(copy.details).press("Enter");
    const change = button(copy.change);
    const details = page.getByRole("dialog", {
      name: "Sample Mail",
      exact: true,
    });
    await atEverySize(page, async () => {
      expect(await sideways(details)).toBeLessThanOrEqual(1);
      await expectPressableTarget(change, 24);
    });
    await change.press("Enter");
    const window = page.getByRole("dialog", { name: copy.title });
    await expect(window).toBeVisible();
    await atEverySize(page, async (small) => {
      await holds(page, window, [copy.cancel, copy.save], small && isMobile);
      await tells(window, copy, 1);
      await window.getByRole("radio").first().check();
    });
    await page.keyboard.press("Escape");
    await expect(window).toHaveCount(0);
    await expect(change).toBeFocused();
  });

  test(`a synth's row and its windows for the company's account hold at every size, ${language} @phone @workspace-smoke`, async ({
    page,
    isMobile,
    baseURL,
  }) => {
    test.setTimeout(120_000);
    await page
      .context()
      .addCookies([{ name: "locale", value: copy.locale, url: baseURL! }]);
    const state = await setupAgents(page, { instance: synth(), role: "admin" });
    state.feature.agent_instances!.connections = true;
    const base = `**/api/agent-instances/${state.instance.id}`;
    const row = {
      id: "row",
      name: "sample-mail",
      host: "service.example",
      service_name: "Sample Mail",
      service_id: "sample-mail",
      picture: null,
      glyph: "mail",
      limited: false,
      limit_note: null,
      account_label: "office@example.com",
      description: "",
      given: true,
      given_at: "2026-12-03T10:00:00Z",
      given_by: "default",
      can_give: true,
      reason: null,
      choice: "with",
      company_choice: "without",
      choices: choiceWords,
    };
    await page.route(`${base}/connections`, (route) =>
      route.fulfill({
        json: {
          connections: [
            row,
            {
              ...row,
              id: "off",
              name: "sample-crm",
              service_id: "sample-crm",
              service_name: "Sample CRM",
              given: false,
              given_at: null,
              given_by: null,
              choice: null,
            },
          ],
        },
      }),
    );
    await page.route(`${base}/my-connections`, (route) =>
      route.fulfill({ json: { connections: [] } }),
    );
    await page.goto(
      `/workspace/instances?instance=${state.instance.id}&tab=settings&section=connections`,
    );
    const section = page.getByRole("region", {
      name: copy.company,
      exact: true,
    });
    const chosen = lowRow(section, page, "Sample Mail");
    // The company's choice is the stricter one here.
    await expect(chosen).toContainText(copy.limited);
    const link = chosen.getByRole("button", { name: copy.change });
    await atEverySize(page, async () => {
      expect(await sideways(section)).toBeLessThanOrEqual(1);
      await expectPressableTarget(link, 24);
    });

    await lowRow(section, page, "Sample CRM")
      .getByRole("switch")
      .press("Space");
    const question = page.getByRole("dialog");
    await expect(question).toContainText(copy.limit);
    await expect(question.getByRole("radio").nth(1)).toBeDisabled();
    await atEverySize(page, (small) =>
      holds(page, question, [copy.cancel], small && isMobile),
    );
    await page.keyboard.press("Escape");
    await expect(question).toHaveCount(0);

    await link.press("Enter");
    const window = page.getByRole("dialog", { name: copy.synthTitle });
    await expect(window).toContainText(copy.limit);
    // There is nothing to save as long as the company's choice is the stricter one.
    await atEverySize(page, (small) =>
      holds(page, window, [copy.done], small && isMobile),
    );
    await page.keyboard.press("Escape");
    await expect(window).toHaveCount(0);
    await expect(link).toBeFocused();

    // The company allows it again, and no longer while it is being saved.
    row.company_choice = "with";
    row.choice = "without";
    await page.route(`${base}/connections/row/choice`, (route) => {
      row.company_choice = "without";
      return route.fulfill({
        status: 409,
        json: { detail: "private diagnostic", reason: "company-choice" },
      });
    });
    await page.setViewportSize({ width: 360, height: 640 });
    await page.reload();
    await link.press("Enter");
    await window.getByRole("radio").nth(1).check();
    await window.getByRole("button", { name: copy.save, exact: true }).click();
    const refused = window.getByRole("alert");
    await expect(refused).toHaveText(copy.limit);
    await expect(refused).toBeInViewport({ ratio: 0.95 });
    await expect(window.getByText(copy.limit)).toHaveCount(1);
    await expect(
      window.getByRole("button", { name: copy.done, exact: true }),
    ).toBeFocused();
  });
}

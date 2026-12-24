import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  agent,
  assignment,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

import { atEverySize, settled } from "./utils/low-rows";
import { expectPressableTarget } from "./utils/pressable-target";

const words = {
  en: {
    locale: "en-US",
    heading: "Its instructions",
    fits: "Confirm it still fits",
    changed: "Researcher's instructions changed after",
    withdraw: "Withdraw",
    withdrawing: "Withdraw this assignment?",
    reopen: "Reopen",
    reopening: "Reopen this assignment?",
    save: "Save instructions",
    remember: "If it should not remember something, say so here.",
    keep: "Researcher follows what its instructions say about what to keep to itself, but it can still slip.",
  },
  zh: {
    locale: "zh-CN",
    heading: "职责说明",
    fits: "确认仍然适用",
    changed: "Researcher 的职责说明发生了变化",
    withdraw: "撤回",
    withdrawing: "撤回此任务？",
    reopen: "重新打开",
    reopening: "重新打开此任务？",
    save: "保存职责说明",
    remember: "如果不想让它记住某些内容，请在这里写明。",
    keep: "Researcher 会遵循职责说明中关于哪些内容不外传的要求，但仍有可能说漏。",
  },
};

/** How far the page, or a part of it, goes past its own width. */
const past = (page: Page, part: Locator) =>
  part.evaluate((element) =>
    Math.max(
      document.documentElement.scrollWidth - innerWidth,
      ...[element, ...element.querySelectorAll("h2, p, button, div")].map(
        (one) => one.scrollWidth - one.clientWidth,
      ),
    ),
  );

for (const [language, copy] of Object.entries(words))
  test(`the instructions in a synth's settings hold at every size, ${language} @phone @workspace-smoke`, async ({
    page,
    baseURL,
  }) => {
    test.setTimeout(90_000);
    await page
      .context()
      .addCookies([{ name: "locale", value: copy.locale, url: baseURL! }]);
    const state = await setupAgents(page, {
      instance: agent({ sharing: "shared", shared_count: 1 }),
    });
    await page.goto(
      `/workspace/instances?instance=${state.instance.id}&tab=settings&section=brief`,
    );
    const section = page.getByRole("region", {
      name: copy.heading,
      exact: true,
    });
    await expect(section).toContainText(copy.remember);
    await expect(section).toContainText(copy.keep);
    const save = section.getByRole("button", { name: copy.save });
    await section.getByRole("textbox").first().fill("Count the trees.");
    const rows = page.locator("[data-synth-settings-row]:visible");
    await atEverySize(page, async () => {
      expect(await past(page, section)).toBeLessThanOrEqual(1);
      await expectPressableTarget(save, 24);
      // On a wide page the rows stand beside it. No name runs into its arrow.
      const over = await rows.evaluateAll((all) =>
        all
          .filter((row) => {
            const name = document.createRange();
            name.selectNodeContents(row.querySelector("span > span")!);
            const arrow = row.querySelector("svg")!.getBoundingClientRect();
            return name.getBoundingClientRect().right > arrow.left;
          })
          .map((row) => row.textContent),
      );
      expect(over).toEqual([]);
    });
  });

for (const [language, copy] of Object.entries(words))
  test(`the windows that confirm, withdraw and reopen an assignment hold at every size, ${language} @phone @workspace-smoke`, async ({
    page,
    baseURL,
  }) => {
    test.setTimeout(90_000);
    await page
      .context()
      .addCookies([{ name: "locale", value: copy.locale, url: baseURL! }]);
    const state = await setupAgents(page, { instance: agent() });
    const waiting = assignment({
      needs_mandate_reconciliation: true,
      brief_changed_at: null,
    });
    const window = page.getByRole("dialog");
    for (const [status, opens, title, does] of [
      ["open", copy.fits, copy.changed, copy.fits],
      ["open", copy.withdraw + "…", copy.withdrawing, copy.withdraw],
      ["cancelled", copy.reopen + "…", copy.reopening, copy.reopen],
    ] as const) {
      state.work = [{ ...waiting, status }];
      await page.goto(
        `/workspace/instances?instance=${state.instance.id}&tab=work&work=${waiting.id}`,
      );
      await page.getByRole("button", { name: opens, exact: true }).click();
      await expect(window).toContainText(title);
      await atEverySize(page, async () => {
        await settled(window);
        expect(await past(page, window)).toBeLessThanOrEqual(1);
        const button = window.getByRole("button", { name: does, exact: true });
        await expectPressableTarget(button, 24);
        // A word that is wider than its button sticks out on both sides.
        const room = await button.evaluate((element) => {
          const letters = document.createRange();
          letters.selectNodeContents(element);
          const text = letters.getBoundingClientRect();
          const box = element.getBoundingClientRect();
          return Math.min(text.left - box.left, box.right - text.right);
        });
        expect(room).toBeGreaterThanOrEqual(4);
      });
    }
  });

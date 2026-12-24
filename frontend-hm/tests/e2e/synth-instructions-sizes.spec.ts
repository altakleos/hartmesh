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
    save: "Save instructions",
    remember: "If it should not remember something, say so here.",
    keep: "Researcher follows what its instructions say about what to keep to itself, but it can still slip.",
  },
  zh: {
    locale: "zh-CN",
    heading: "职责说明",
    fits: "确认仍然适用",
    changed: "Researcher 的职责说明发生了变化",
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
  test(`the window that asks whether an assignment still fits holds at every size, ${language} @phone @workspace-smoke`, async ({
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
    state.work = [waiting];
    await page.goto(
      `/workspace/instances?instance=${state.instance.id}&tab=work&work=${waiting.id}`,
    );
    await page.getByRole("button", { name: copy.fits }).click();
    const window = page.getByRole("dialog");
    await expect(window).toContainText(copy.changed);
    await atEverySize(page, async () => {
      await settled(window);
      expect(await past(page, window)).toBeLessThanOrEqual(1);
      await expectPressableTarget(
        window.getByRole("button", { name: copy.fits }),
        24,
      );
    });
  });

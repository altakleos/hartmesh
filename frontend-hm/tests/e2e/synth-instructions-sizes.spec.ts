import { expect, test, type Locator, type Page } from "@playwright/test";

import { agent, setupAgents } from "../e2e-real-backend/utils/compose-agents";

import { atEverySize } from "./utils/low-rows";
import { expectPressableTarget } from "./utils/pressable-target";

const words = {
  en: {
    locale: "en-US",
    heading: "Its instructions",
    save: "Save instructions",
    remember: "If it should not remember something, say so here.",
    keep: "Researcher follows what its instructions say about what to keep to itself, but it can still slip.",
  },
  zh: {
    locale: "zh-CN",
    heading: "职责说明",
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
    await atEverySize(page, async () => {
      expect(await past(page, section)).toBeLessThanOrEqual(1);
      await expectPressableTarget(save, 24);
    });
  });

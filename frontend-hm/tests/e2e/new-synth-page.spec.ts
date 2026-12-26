import { expect, test, type Locator, type Page } from "@playwright/test";

import type {
  OwnWordsAnswer,
  OwnWordsState,
} from "../../src/core/agent-instances/synths";
import { enUS } from "../../src/core/i18n/locales/en-US";
import { synthStartEn } from "../../src/core/i18n/locales/synth-start-en";
import { synthStartZh } from "../../src/core/i18n/locales/synth-start-zh";
import { zhCN } from "../../src/core/i18n/locales/zh-CN";
import {
  MOCK_THREAD_ID,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

import { atEverySize, settled } from "./utils/low-rows";
import { expectPressableTarget } from "./utils/pressable-target";

const LIST = "/workspace/synths";
const NEW = `${LIST}/new`;
const lines = (...all: string[]) => all.join("\n");
const jobs = [
  {
    id: "sort-seeds",
    digest: "a".repeat(64),
    icon: "checklist",
    title: { en: "Sort seed lists", zh: "整理种子清单" },
    text: {
      en: "Puts every list in the same order and marks what is missing",
      zh: "把每份清单按同样的顺序排好，并标出缺少的内容",
    },
    name: { en: "Seed keeper", zh: "种子管家" },
    instructions: {
      en: lines(
        "Read the seed lists.",
        "Sort them by year.",
        "Mark a missing date.",
        "Keep the old names.",
        "Never guess a year.",
        "Ask when two lists differ.",
      ),
      zh: lines(
        "阅读种子清单。",
        "按年份排序。",
        "标出缺少的日期。",
        "保留旧名称。",
        "不要猜测年份。",
        "两份清单不同时请询问。",
      ),
    },
    needs: [
      { file: { en: "A seed list", zh: "一份种子清单" }, for: "message" },
    ],
    first: null,
  },
  {
    id: "read-maps",
    digest: "b".repeat(64),
    icon: null,
    title: { en: "Read old maps", zh: "阅读旧地图" },
    text: { en: "Names what it finds", zh: "写出找到的内容" },
    name: { en: "Map reader", zh: "地图读者" },
    instructions: { en: "Name every river.", zh: "写出每条河。" },
    needs: [],
    first: null,
  },
];
const EN = enUS.synths.create;
const ZH = zhCN.synths.create;
const words = {
  en: {
    locale: "en-US",
    job: "Sort seed lists",
    byHand: "Write its instructions yourself",
    purpose: "What it should do",
    change: "Change",
    instructions: "Its instructions",
    rest: "Read the rest, or change them",
    shared: "Me and colleagues",
    takeOut: "Take it out",
    cancel: "Cancel",
    create: "Create synth",
    close: "Close",
    leaveTitle: EN.leaveTitle,
    keepEditing: EN.keepEditing,
    leave: EN.leave,
    otherJob: "Read old maps",
    replaceTitle: "Replace its instructions?",
    keepMine: "Keep mine",
    replace: "Replace it",
    changed: "This job has changed.",
  },
  zh: {
    locale: "zh-CN",
    job: "整理种子清单",
    byHand: "自己写职责说明",
    purpose: "它要做什么",
    change: "更改",
    instructions: "职责说明",
    rest: "阅读全文或修改",
    shared: "我和同事",
    takeOut: "去掉这句话",
    cancel: "取消",
    create: "创建 Synth",
    close: "关闭",
    leaveTitle: ZH.leaveTitle,
    keepEditing: ZH.keepEditing,
    leave: ZH.leave,
    otherJob: "阅读旧地图",
    replaceTitle: "替换它的职责说明？",
    keepMine: "保留我的",
    replace: "替换",
    changed: "此工作已更改。",
  },
};

async function arrange(page: Page, listed = jobs, own?: OwnWordsState) {
  const state = await setupAgents(page);
  state.feature.synth_start = true;
  await page.route("**/api/agent-instances/roles", (route) =>
    route.fulfill({
      json: { roles: [], jobs: listed, ...(own && { own_words: own }) },
    }),
  );
  return state;
}
const READY: OwnWordsState = { state: "ready", longest: 2000 };
const WRITTEN: OwnWordsAnswer = {
  kind: "written",
  name: "Seed clerk",
  instructions: "Never guess a year.\nSort the seeds by year.",
  needs: [{ file: "the seed list", for: "message" }],
};

/** Answers each request with the next of `answers`; a request beyond them stays open. */
async function answerOwnWords(page: Page, answers: (OwnWordsAnswer | null)[]) {
  const asked: unknown[] = [];
  await page.route("**/api/agent-instances/instructions", async (route) => {
    asked.push(route.request().postDataJSON());
    const answer = answers.shift();
    if (answer) await route.fulfill({ json: answer });
    else if (answer === null)
      await route.fulfill({
        status: 503,
        json: { detail: "private diagnostic", reason: "not-written" },
      });
  });
  return asked;
}

/** Neither the page nor a part of it is wider than its place. */
async function expectFits(page: Page) {
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth - innerWidth,
    ),
  ).toBeLessThanOrEqual(0);
  const past = await page.locator("#workspace-content").evaluate((page) =>
    [...page.querySelectorAll("main div, main p, main h1, main button")]
      .filter((element) => element.scrollWidth > element.clientWidth + 1)
      .filter((element) => element.clientWidth > 0 && element.textContent)
      .map((element) => element.textContent),
  );
  expect(past).toEqual([]);
}
const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });
const row = (page: Page, title: string) =>
  page.getByRole("listitem").getByRole("button", { name: title });
const field = (page: Page, name: string) =>
  page.getByRole("textbox", { name, exact: true });
const heading = (page: Page) => page.getByRole("heading", { level: 1 });
/**
 * Presses twice, the second time once what the first press began has the focus. A slow
 * machine does this to any double click, and the second press lands where the first did.
 */
async function pressTwice(
  page: Page,
  control: Locator,
  arrived: () => Promise<void>,
) {
  const at = (await control.boundingBox())!;
  await page.mouse.click(at.x + at.width / 2, at.y + at.height / 2);
  await arrived();
  await page.mouse.down({ clickCount: 2 });
  await page.mouse.up({ clickCount: 2 });
}

/** A phone shows the beginning first; the box is one press away. */
async function openInstructions(page: Page, copy = words.en) {
  const box = field(page, copy.instructions);
  await expect(box.or(button(page, copy.rest))).toBeVisible();
  if (!(await box.isVisible())) await button(page, copy.rest).click();
  await expect(box).toBeVisible();
  return box;
}

test("a job is chosen, read and created @phone @workspace-smoke", async ({
  page,
}) => {
  const state = await arrange(page);
  await page.goto(NEW);
  await expect(heading(page)).toBeFocused();
  await expect(page.getByRole("textbox")).toHaveCount(0);
  await row(page, "Sort seed lists").click();
  await expect(page).toHaveURL(/\/new\?step=instructions$/);
  await expect(heading(page)).toBeFocused();
  await expect(field(page, "Name")).toHaveValue("Seed keeper");
  await expect(page.getByRole("radio", { name: "Only me" })).toBeChecked();
  await expect(
    page.getByText("This job works best with: a seed list."),
  ).toBeVisible();
  await page.getByText("Me and colleagues", { exact: true }).click();
  const box = await openInstructions(page);
  await expect(box).toHaveValue(
    /^Keep to yourself .*\n\nRead the seed lists\./,
  );
  await button(page, "Create synth").click();
  await expect(page).toHaveURL(new RegExp(`/chats/${MOCK_THREAD_ID}`));
  expect(state.creations).toEqual([
    {
      creation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
      name: "Seed keeper",
      sharing: "shared",
      brief: expect.stringContaining("Ask when two lists differ."),
      job: { id: "sort-seeds", digest: "a".repeat(64) },
    },
  ]);
});

test("the browser's own Back keeps what was typed, and another job asks first @phone", async ({
  page,
}) => {
  await arrange(page);
  await page.goto(LIST);
  await button(page, "New synth").click();
  await row(page, "Sort seed lists").press("Enter");
  await field(page, "Name").fill("Nova");
  await (await openInstructions(page)).fill("Own words.");
  await page.goBack();
  await expect(page).toHaveURL(/\/new$/);
  await expect(heading(page)).toBeFocused();

  await row(page, "Read old maps").press("Enter");
  const question = page.getByRole("dialog", {
    name: "Replace its instructions?",
  });
  await expect(
    question.getByRole("button", { name: "Keep mine" }),
  ).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(question).toHaveCount(0);
  await expect(row(page, "Read old maps")).toBeFocused();
  await row(page, "Read old maps").press("Enter");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/step=instructions$/);
  await expect(heading(page)).toBeFocused();
  await expect(field(page, words.en.instructions)).toHaveValue("Own words.");
  await expect(page.getByText("Sort seed lists")).toBeVisible();

  await button(page, "Change").press("Enter");
  await row(page, "Read old maps").press("Enter");
  await question.getByRole("button", { name: "Replace it" }).press("Enter");
  await expect(await openInstructions(page)).toHaveValue("Name every river.");
  await expect(field(page, "Name")).toHaveValue("Nova");

  await button(page, "Change").dblclick();
  await expect(page).toHaveURL(/\/new$/);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await row(page, "Read old maps").press("Enter");
  await expect(field(page, "Name")).toHaveValue("Nova");

  // The way back to the list then stands where the way to the first step was.
  const wayBack = page.getByRole("link", { name: words.en.purpose });
  const { x, y } = (await wayBack.boundingBox())!;
  await wayBack.click({ position: { x: 20, y: 20 } });
  await expect(page).toHaveURL(/\/new$/);
  await expect(wayBack).toHaveCount(0);
  await page.mouse.click(x + 20, y + 20);
  const leaving = page.getByRole("dialog", { name: words.en.leaveTitle });
  await leaving.getByRole("button", { name: words.en.keepEditing }).click();
  await expect(leaving).toHaveCount(0);
  await expect(page).toHaveURL(/\/new$/);
  await row(page, "Read old maps").press("Enter");
  await expect(field(page, "Name")).toHaveValue("Nova");

  // One press of Back for each step, and none for the questions between them.
  await page.goBack();
  await expect(page).toHaveURL(/\/new$/);
  await page.goBack();
  await expect(page).toHaveURL(/\/workspace\/synths$/);
});

/** The ways out that ask nothing: what was typed is there when the page is opened again. */
test("the browser's Forward keeps what was typed @phone", async ({ page }) => {
  await arrange(page, jobs, READY);
  await page.goto(LIST);
  await button(page, "New synth").click();
  await page.getByRole("link", { name: "Synths", exact: true }).last().click();
  await expect(page).toHaveURL(/\/workspace\/synths$/);
  await page.goBack();
  await expect(page).toHaveURL(/\/new$/);
  const box = page.locator("#workspace-content textarea");
  await box.fill("Count the seeds.");
  await page.goForward();
  await expect(page).toHaveURL(/\/workspace\/synths$/);
  await expect(button(page, "New synth")).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/new$/);
  await expect(box).toHaveValue("Count the seeds.");
});

test("two presses of Back with no gap keep what was typed @phone", async ({
  page,
}) => {
  await arrange(page);
  await page.goto(LIST);
  await button(page, "New synth").click();
  await row(page, "Sort seed lists").press("Enter");
  await field(page, "Name").fill("Nova");
  await page.evaluate(() => {
    history.back();
    history.back();
  });
  // However many of the two the browser takes, the page and its address agree.
  await expect(async () => {
    const list = page.url().endsWith("/synths");
    await expect(button(page, "New synth")).toBeVisible({
      visible: list,
      timeout: 500,
    });
    await expect(row(page, "Sort seed lists")).toBeVisible({
      visible: !list,
      timeout: 500,
    });
  }).toPass();
  if (page.url().endsWith("/synths")) await button(page, "New synth").click();
  await row(page, "Sort seed lists").press("Enter");
  await expect(field(page, "Name")).toHaveValue("Nova");

  await page.reload();
  await expect(field(page, "Name")).toHaveValue("Nova");
});

test("what was left on purpose, or created, is not brought back @phone", async ({
  page,
}) => {
  await arrange(page);
  await page.goto(NEW);
  await row(page, "Sort seed lists").press("Enter");
  await field(page, "Name").fill("Nova");
  await button(page, "Cancel").click();
  await page.getByRole("button", { name: words.en.leave }).click();
  await expect(page).toHaveURL(/\/workspace\/synths$/);
  await button(page, "New synth").click();
  await row(page, "Sort seed lists").press("Enter");
  await expect(field(page, "Name")).toHaveValue("Seed keeper");

  await field(page, "Name").fill("Nova");
  await button(page, "Create synth").click();
  await expect(page).toHaveURL(new RegExp(`/chats/${MOCK_THREAD_ID}`));
  await page.goto(NEW);
  await row(page, "Sort seed lists").press("Enter");
  await expect(field(page, "Name")).toHaveValue("Seed keeper");
});

test("a creation whose answer was lost is not made twice after a reload @phone", async ({
  page,
}) => {
  const state = await arrange(page);
  const lost: unknown[] = [];
  await page.route("**/api/agent-instances", async (route) => {
    if (route.request().method() !== "POST" || lost.length)
      return route.fallback();
    lost.push(route.request().postDataJSON());
    await route.abort();
  });
  await page.goto(NEW);
  await row(page, "Sort seed lists").press("Enter");
  await field(page, "Name").fill("Nova");
  await button(page, "Create synth").click();
  await expect(page.getByText(EN.lost("Nova"))).toBeVisible();

  await page.reload();
  await expect(field(page, "Name")).toHaveValue("Nova");
  await button(page, "Create synth").click();
  await expect(page).toHaveURL(new RegExp(`/chats/${MOCK_THREAD_ID}`));
  expect(state.creations).toEqual(lost);
});

test("signing out leaves no typed text in the tab", async ({ page }) => {
  await arrange(page);
  await page.goto(NEW);
  await row(page, "Sort seed lists").press("Enter");
  await field(page, "Name").fill("Nova");
  const kept = () =>
    page.evaluate(() =>
      Object.keys(sessionStorage).filter((key) =>
        key.startsWith("synth-typed:"),
      ),
    );
  await expect.poll(kept).toHaveLength(1);
  await page.getByRole("button", { name: /Settings and more/ }).click();
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page).toHaveURL(/\/login/);
  expect(await kept()).toEqual([]);
});

test("one's own instructions, and what is missing @phone", async ({ page }) => {
  const state = await arrange(page);
  await page.goto(NEW);
  await button(page, words.en.byHand).click();
  await expect(field(page, words.en.instructions)).toBeVisible();
  await button(page, "Create synth").click();
  await expect(field(page, "Name")).toBeFocused();
  await expect(field(page, "Name")).toHaveAccessibleDescription(
    "Type a name for this synth.",
  );
  expect(state.creations).toEqual([]);
  await field(page, "Name").fill("Nova");
  await page.getByRole("link", { name: words.en.purpose }).click();
  await expect(page).toHaveURL(/\/new$/);
  await page.getByRole("link", { name: "Synths", exact: true }).last().click();
  await expect(button(page, "Keep editing")).toBeFocused();
  await button(page, "Leave").click();
  await expect(page).toHaveURL(/\/workspace\/synths$/);
});

test("without jobs the page begins with the instructions, and a reload keeps the chosen job", async ({
  page,
}) => {
  await arrange(page, []);
  await page.goto(NEW);
  await expect(field(page, words.en.instructions)).toBeVisible();
  await expect(page.getByText(words.en.purpose)).toHaveCount(0);

  await arrange(page);
  await page.goto(NEW);
  await row(page, "Read old maps").click();
  await expect(field(page, "Name")).toHaveValue("Map reader");
  await page.reload();
  await expect(field(page, "Name")).toHaveValue("Map reader");
  await expect(page).toHaveURL(/\/new\?step=instructions$/);
});

for (const [language, copy] of Object.entries(words))
  test(`both steps hold at every size, ${language} @phone @workspace-smoke`, async ({
    page,
    isMobile,
    baseURL,
  }) => {
    test.setTimeout(150_000);
    await page
      .context()
      .addCookies([{ name: "locale", value: copy.locale, url: baseURL! }]);
    const listed = [...jobs];
    await arrange(page, listed);
    await page.goto(NEW);
    const fits = () => expectFits(page);
    const target = (small: boolean) => (small && isMobile ? 44 : 24);
    await expect(row(page, copy.job)).toBeVisible();
    await atEverySize(page, async (small) => {
      await fits();
      await expectPressableTarget(row(page, copy.job), target(small));
      await expectPressableTarget(button(page, copy.byHand), target(small));
    });
    await row(page, copy.job).click();
    await openInstructions(page, copy);
    await page.getByText(copy.shared, { exact: true }).click();
    await atEverySize(page, async (small) => {
      await fits();
      await expectPressableTarget(button(page, copy.takeOut), target(small));
      await heading(page).scrollIntoViewIfNeeded();
      await expectPressableTarget(button(page, copy.change), target(small));
      for (const name of [copy.cancel, copy.create]) {
        await expect(button(page, name)).toBeInViewport({ ratio: 0.99 });
        await expectPressableTarget(button(page, name), target(small));
      }
    });

    const question = async (title: string, answers: string[]) => {
      const dialog = page.getByRole("dialog", { name: title });
      await expect(dialog).toBeVisible();
      await atEverySize(page, async (small) => {
        await settled(dialog);
        const { past, outside } = await dialog.evaluate((window) => ({
          past: [window, ...window.querySelectorAll("div, h2, p, button")]
            .filter((part) => part.scrollWidth > part.clientWidth + 1)
            .map((part) => part.textContent),
          outside: [...window.querySelectorAll("h2, p, button")]
            .filter((part) => {
              const { left, right } = part.getBoundingClientRect();
              return left < 0 || right > innerWidth;
            })
            .map((part) => part.textContent),
        }));
        expect({ past, outside }).toEqual({ past: [], outside: [] });
        for (const name of [...answers, copy.close])
          await expectPressableTarget(
            dialog.getByRole("button", { name, exact: true }),
            target(small),
          );
      });
      await page.evaluate(() =>
        document.documentElement.style.removeProperty("font-size"),
      );
      await page.keyboard.press("Escape");
      await expect(dialog).toHaveCount(0);
    };
    await button(page, copy.cancel).click();
    await question(copy.leaveTitle, [copy.keepEditing, copy.leave]);
    await field(page, copy.instructions).fill("Own words.");
    await button(page, copy.change).click();
    await row(page, copy.otherJob).click();
    await question(copy.replaceTitle, [copy.keepMine, copy.replace]);

    await row(page, copy.job).click();
    await expect(field(page, copy.instructions)).toHaveValue("Own words.");
    const long = `${"Sort by colour.\n".repeat(39)}Sort by colour.`;
    listed[0] = {
      ...jobs[0]!,
      digest: "c".repeat(64),
      instructions: { en: long, zh: long },
    };
    await page.route("**/api/agent-instances", (route) =>
      route.request().method() === "POST"
        ? route.fulfill({
            status: 409,
            json: { detail: "private diagnostic", reason: "job-changed" },
          })
        : route.fallback(),
    );
    const notice = page.getByRole("alert").filter({ hasText: copy.changed });
    const now = page.getByRole("region", { name: copy.job });
    await atEverySize(page, async () => {
      await heading(page).scrollIntoViewIfNeeded();
      await button(page, copy.create).click();
      await expect(now).toBeVisible();
      // Large text can make the notice higher than the room it has: then it fills that room.
      await expect
        .poll(() =>
          notice.evaluate((part) => {
            const room = part.closest("form > div")!.getBoundingClientRect();
            const { top, bottom, height } = part.getBoundingClientRect();
            const shown =
              Math.min(bottom, room.bottom) - Math.max(top, room.top);
            return top >= room.top - 1
              ? Math.min(height, room.height) - shown
              : Infinity;
          }),
        )
        .toBeLessThanOrEqual(1);
      await fits();
      const [end, begin] = await Promise.all([
        notice.evaluate((part) => part.getBoundingClientRect().bottom),
        now.evaluate((part) => part.getBoundingClientRect().top),
      ]);
      expect(begin).toBeGreaterThanOrEqual(end);
    });
  });

test("a described synth is written, read and created @phone @workspace-smoke", async ({
  page,
}) => {
  const state = await arrange(page, jobs, READY);
  const asked = await answerOwnWords(page, [
    { kind: "question", text: "Which seeds do you mean?" },
    WRITTEN,
  ]);
  const own = synthStartEn.own;
  await page.goto(NEW);
  await expect(heading(page)).toBeFocused();
  const box = field(page, own.question);
  await box.fill("Seeds");
  await button(page, own.goOn).click();
  await expect(box).toBeFocused();
  await expect(box).toHaveAccessibleDescription("Which seeds do you mean?");
  await box.fill("Put our seed list in order.");
  await button(page, own.goOn).click();
  await expect(page).toHaveURL(/\/new\?step=instructions$/);
  await expect(heading(page)).toBeFocused();
  await expect(
    page.getByText(synthStartEn.sentence.quoted("Put our seed list in order.")),
  ).toBeVisible();
  await expect(field(page, "Name")).toHaveValue("Seed clerk");
  await expect(await openInstructions(page)).toHaveValue(
    "Never guess a year.\nSort the seeds by year.",
  );
  await button(page, "Create synth").click();
  await expect(page).toHaveURL(new RegExp(`/chats/${MOCK_THREAD_ID}`));
  expect(asked).toEqual([
    { text: "Seeds", asked: false },
    { text: "Put our seed list in order.", asked: true },
  ]);
  expect(state.creations).toEqual([
    {
      creation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
      name: "Seed clerk",
      sharing: "private",
      brief: "Never guess a year.\nSort the seeds by year.",
      needs: [{ file: "the seed list", for: "message" }],
    },
  ]);
});

test("other words replace changed instructions only after a yes, and Stop ends the writing @phone", async ({
  page,
}) => {
  await arrange(page, jobs, READY);
  await answerOwnWords(page, [WRITTEN]);
  const own = synthStartEn.own;
  await page.goto(NEW);
  const box = field(page, own.question);
  await box.fill("Put our seed list in order.");
  await button(page, own.goOn).click();
  await (await openInstructions(page)).fill("Own rules.");
  await button(page, "Change").click();
  await box.fill("Read our maps.");
  await button(page, own.goOn).press("Enter");
  const question = page.getByRole("dialog", { name: words.en.replaceTitle });
  await page.keyboard.press("Escape");
  await expect(question).toHaveCount(0);
  await expect(button(page, own.goOn)).toBeFocused();
  await button(page, own.goOn).press("Enter");
  await pressTwice(
    page,
    question.getByRole("button", { name: words.en.replace }),
    () => expect(page.getByText(own.writing)).toBeFocused(),
  );

  await expect(question).toHaveCount(0);
  await expect(page.getByText(own.writing)).toBeFocused();
  await expect(row(page, "Read old maps")).toBeDisabled();
  await button(page, own.stop).press("Enter");
  await expect(box).toBeFocused();
  await expect(box).toHaveValue("Read our maps.");
  await row(page, "Sort seed lists").press("Enter");
  await question
    .getByRole("button", { name: words.en.keepMine })
    .press("Enter");
  await expect(field(page, words.en.instructions)).toHaveValue("Own rules.");
  // The yes from before does not outlive the answer to keep them.
  await button(page, "Change").click();
  await button(page, own.goOn).click();
  await pressTwice(
    page,
    question.getByRole("button", { name: words.en.keepMine }),
    () => expect(heading(page)).toBeFocused(),
  );
  await expect(heading(page)).toBeFocused();
  await expect(field(page, words.en.instructions)).toHaveValue("Own rules.");
});

test("a field pressed again after a press beside the question takes the text @phone", async ({
  page,
  hasTouch,
}) => {
  await arrange(page, jobs, READY);
  await answerOwnWords(page, [WRITTEN]);
  const own = synthStartEn.own;
  await page.goto(NEW);
  const box = field(page, own.question);
  await box.fill("Put our seed list in order.");
  await button(page, own.goOn).click();
  await (await openInstructions(page)).fill("Own rules.");
  await button(page, "Change").click();
  await box.fill("Read our maps.");
  const question = page.getByRole("dialog", { name: words.en.replaceTitle });
  for (const touch of hasTouch ? [false, true] : [false]) {
    // Found before the question opens: the page behind it has no roles to find.
    const behind = await box.elementHandle();
    await button(page, own.goOn).press("Enter");
    await expect(
      question.getByRole("button", { name: words.en.keepMine }),
    ).toBeFocused();
    // A place where the field is under the backdrop, clear of the question.
    const at = await behind.evaluate((element: Element) => {
      const { left, width, top, bottom } = element.getBoundingClientRect();
      const x = left + width / 2;
      for (let y = top + 4; y < bottom; y += 4)
        if (
          document
            .elementFromPoint(x, y)
            ?.matches('[data-slot="dialog-overlay"]')
        )
          return { x, y };
      return null;
    });
    expect(at).not.toBeNull();
    const { x, y } = at!;
    if (touch) await page.touchscreen.tap(x, y);
    else await page.mouse.click(x, y);
    await expect(question).toHaveCount(0);
    await expect(button(page, own.goOn)).toBeFocused();
    // The backdrop fades after that, and the second press is for the field.
    await expect(page.locator('[data-slot="dialog-overlay"]')).toHaveCount(0);
    if (touch) await page.touchscreen.tap(x, y);
    else {
      await page.mouse.down({ clickCount: 2 });
      await page.mouse.up({ clickCount: 2 });
    }
    await expect(box).toBeFocused();
    await box.fill("");
    await page.keyboard.type("Read our maps.");
    await expect(box).toHaveValue("Read our maps.");
  }
});

test("pressing twice doesn't stop the writing, and Stop right after does @phone @workspace-smoke", async ({
  page,
  hasTouch,
}) => {
  await arrange(page, jobs, READY);
  const own = synthStartEn.own;
  const asked = await answerOwnWords(page, []);
  const box = field(page, own.question);
  const tapAt = (x: number, y: number) =>
    hasTouch ? page.touchscreen.tap(x, y) : page.mouse.click(x, y);
  const stop = button(page, own.stop);
  let requests = 0;
  const goesOn = async () => {
    await expect(page.getByText(own.writing)).toBeVisible();
    expect(asked).toHaveLength(++requests);
    await stop.click();
    await expect(stop).toHaveCount(0);
    await expect(box).toBeEnabled();
  };
  await page.goto(NEW);
  await box.fill("Seeds");
  await atEverySize(page, async () => {
    // The whole height of the button, since only a part of it can lie under Stop.
    for (const part of [0.05, 0.5, 0.95]) {
      const goOn = button(page, own.goOn);
      await goOn.scrollIntoViewIfNeeded();
      const { x, y, width, height } = (await goOn.boundingBox())!;
      const spot = [x + width / 2, y + height * part] as const;
      await tapAt(...spot);
      await expect(stop).toBeVisible();
      await tapAt(...spot);
      await goesOn();
    }
  });
  const goOn = button(page, own.goOn);
  await goOn.focus();
  await page.keyboard.press("Enter");
  await page.keyboard.press("Enter");
  await goesOn();
  await goOn.focus();
  // Held down: the browser repeats it.
  await page.keyboard.down("Enter");
  for (let time = 0; time < 5; time++) await page.keyboard.down("Enter");
  await page.keyboard.up("Enter");
  await goesOn();
  await goOn.dblclick();
  await goesOn();
  // By the keyboard Stop is one step away.
  await goOn.press("Enter");
  const line = page.getByText(own.writing);
  await expect(line).toBeFocused();
  // Marked at its words: a frame around the stretched line would look like an empty field.
  await expect(line).toHaveCSS("text-decoration-line", "underline");
  await expect(line).toHaveCSS("outline-style", "none");
  await stop.press("Enter");
  await expect(box).toBeFocused();
});

for (const [language, copy, own] of [
  ["en", words.en, synthStartEn.own],
  ["zh", words.zh, synthStartZh.own],
] as const)
  test(`the description's box holds in each of its states at every size, ${language} @phone @workspace-smoke`, async ({
    page,
    isMobile,
    baseURL,
  }) => {
    test.setTimeout(150_000);
    await page
      .context()
      .addCookies([{ name: "locale", value: copy.locale, url: baseURL! }]);
    await arrange(page, jobs, READY);
    // As long as an answer may be, and with a word that doesn't break by itself.
    const long = `${"Seeds ".repeat(33)}${"x".repeat(42)}`;
    await answerOwnWords(page, [
      { kind: "question", text: long },
      { kind: "cannot", text: long },
      null,
      { ...WRITTEN, name: "x".repeat(60) },
    ]);
    await page.goto(NEW);
    const box = field(page, own.question);
    const holds = (names: string[]) =>
      atEverySize(page, async (small) => {
        await expectFits(page);
        for (const name of names)
          await expectPressableTarget(
            button(page, name),
            small && isMobile ? 44 : 24,
          );
      });
    await expect(box).toBeVisible();
    await holds([own.goOn, copy.byHand]);
    await button(page, own.goOn).click();
    await expect(page.getByText(own.empty)).toBeVisible();
    await holds([own.goOn]);
    await box.fill("种子 ".repeat(200));
    await button(page, own.goOn).click();
    await expect(button(page, own.asTheyAre)).toBeVisible();
    await holds([own.goOn, own.asTheyAre]);
    await button(page, own.goOn).click();
    await expect(button(page, own.asTheyAre)).toHaveCount(0);
    await holds([own.goOn]);
    await button(page, own.goOn).click();
    await expect(page.getByText(own.failed)).toBeVisible();
    await holds([own.again, own.asTheyAre]);
    await button(page, own.again).click();
    await expect(page).toHaveURL(/step=instructions$/);
    await holds([]);
    await heading(page).scrollIntoViewIfNeeded();
    await button(page, copy.change).click();
    await box.fill("Another");
    await button(page, own.goOn).click();
    await expect(page.getByText(own.writing)).toBeVisible();
    await holds([own.stop]);
  });

for (const [name, own, sentence] of [
  ["no model", { state: "no-model" }, synthStartEn.own.noModel],
  ["no right", { state: "not-allowed" }, synthStartEn.own.notAllowed],
] as const)
  test(`with ${name} the page says so, with and without jobs @phone`, async ({
    page,
  }) => {
    await arrange(page, jobs, own);
    await page.goto(NEW);
    await expect(page.getByText(sentence(true))).toBeVisible();
    await expect(page.getByRole("textbox")).toHaveCount(0);
    await atEverySize(page, () => expectFits(page));
    await arrange(page, [], own);
    await page.goto(NEW);
    await expect(page.getByText(sentence(false))).toBeVisible();
    await expect(field(page, words.en.instructions)).toBeVisible();
    await atEverySize(page, () => expectFits(page));
  });

test("the box for the instructions grows with them, up to a part of the window", async ({
  page,
}) => {
  await arrange(page);
  await page.goto(NEW);
  await row(page, "Sort seed lists").click();
  await page.getByText(words.en.shared, { exact: true }).click();
  const box = field(page, words.en.instructions);
  const hidden = () =>
    box.evaluate((area) => area.scrollHeight - area.clientHeight);
  expect(await hidden()).toBeLessThanOrEqual(1);
  await box.fill("One more line.\n".repeat(80));
  expect(await hidden()).toBeGreaterThan(1);
  const { height } = (await box.boundingBox())!;
  expect(height).toBeLessThanOrEqual(page.viewportSize()!.height * 0.6 + 1);
});

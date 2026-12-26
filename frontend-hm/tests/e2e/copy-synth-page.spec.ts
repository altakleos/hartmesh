import { expect, test, type Page } from "@playwright/test";

import {
  agent,
  AGENT_ID,
  MOCK_THREAD_ID,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

import { openConversationMenu } from "./utils/conversation-menu";
import { atEverySize } from "./utils/low-rows";
import { expectPressableTarget } from "./utils/pressable-target";

const SYNTH = `/workspace/instances?instance=${AGENT_ID}`;
const COPY = `/workspace/synths/copy?instance=${AGENT_ID}`;
const BRIEF = [
  "Read the seed lists.",
  "Sort them by year.",
  "Mark a missing date.",
  "Keep the old names.",
  "Never guess a year.",
  "Ask when two lists differ.",
].join("\n");
const words = {
  en: {
    locale: "en-US",
    title: (name: string) => `A shared copy of ${name}`,
    instructions: "Its instructions",
    rest: "Read the rest, or change them",
    takeOut: "Take it out",
    add: "Add a sentence about that",
    name: "Name",
    cancel: "Cancel",
    create: "Create synth",
    needs: "This job works best with: a seed list and a map.",
  },
  zh: {
    locale: "zh-CN",
    title: (name: string) => `${name} 的共享副本`,
    instructions: "职责说明",
    rest: "阅读全文或修改",
    takeOut: "去掉这句话",
    add: "添加一句说明",
    name: "名称",
    cancel: "取消",
    create: "创建 Synth",
    needs: "这项工作最好配合：一份种子清单和一张地图。",
  },
};

async function arrange(page: Page, { start = true, name = "Researcher" } = {}) {
  const state = await setupAgents(page, {
    instance: {
      ...agent({ name, sharing: "private" }),
      job: {
        needs: [
          { file: { en: "a seed list", zh: "一份种子清单" }, for: "library" },
          { time: "every Monday" },
          { file: { en: "A map", zh: "一张地图" }, for: "message" },
        ],
        first: null,
        conversation: null,
        given: {},
        hidden: false,
      },
    },
  });
  state.brief = BRIEF;
  if (start) state.feature.synth_start = true;
  return state;
}
const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });
const field = (page: Page, name: string) =>
  page.getByRole("textbox", { name, exact: true });

/** A phone shows the beginning first; the box is one press away. */
async function openInstructions(page: Page, copy = words.en) {
  const box = field(page, copy.instructions);
  await expect(box.or(button(page, copy.rest))).toBeVisible();
  if (!(await box.isVisible())) await button(page, copy.rest).click();
  await expect(box).toBeVisible();
  return box;
}

test("a private synth's page leads to its shared copy @phone @workspace-smoke", async ({
  page,
}) => {
  const state = await arrange(page);
  await page.goto(SYNTH);
  await button(page, "Make a shared copy").click();
  await expect(page).toHaveURL(new RegExp(`${COPY.replace("?", "\\?")}$`));
  await expect(
    page.getByRole("heading", { name: words.en.title("Researcher") }),
  ).toBeFocused();
  await expect(field(page, "Name")).toHaveValue("Researcher (shared)");
  await expect(page.getByText(words.en.needs)).toBeVisible();
  const box = await openInstructions(page);
  await expect(box).toHaveValue(
    new RegExp(`^Keep to yourself .*${"\n\n"}Read`),
  );
  await button(page, words.en.takeOut).click();
  await expect(box).toHaveValue(BRIEF);
  await box.fill("Read the seed lists.");
  await button(page, "Create synth").click();
  await expect(page).toHaveURL(new RegExp(`/chats/${MOCK_THREAD_ID}`));
  expect(state.creations).toEqual([
    {
      creation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
      name: "Researcher (shared)",
      sharing: "shared",
      brief: "Read the seed lists.",
      copy_of: AGENT_ID,
    },
  ]);
});

test("a changed copy survives Back and Forward, and Leave drops it @phone", async ({
  page,
}) => {
  await arrange(page);
  await page.goto(SYNTH);
  await button(page, "Make a shared copy").click();
  await field(page, "Name").fill("Seed keeper");
  await page.goBack();
  await expect(page).toHaveURL(new RegExp(`${SYNTH.replace("?", "\\?")}$`));
  await page.goForward();
  await expect(field(page, "Name")).toHaveValue("Seed keeper");
  await button(page, words.en.cancel).click();
  await button(page, "Leave").click();
  await button(page, "Make a shared copy").click();
  await expect(field(page, "Name")).toHaveValue("Researcher (shared)");
});

test("the menu of a conversation leads there too, by the keyboard alone @phone", async ({
  page,
}) => {
  await arrange(page);
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await openConversationMenu(page);
  await page.keyboard.press("Escape");
  await page.getByTestId("conversation-more").press("Enter");
  await button(page, "Make a shared copy").press("Enter");
  await expect(
    page.getByRole("heading", { name: words.en.title("Researcher") }),
  ).toBeFocused();
  const box = field(page, words.en.instructions);
  if ((page.viewportSize()?.width ?? 0) < 768) {
    await button(page, words.en.rest).press("Enter");
    await expect(box).toBeFocused();
  }
  await button(page, words.en.takeOut).press("Enter");
  await expect(button(page, words.en.add)).toBeFocused();
  await field(page, "Name").fill("");
  await field(page, "Name").press("Enter");
  await expect(field(page, "Name")).toBeFocused();
  await expect(field(page, "Name")).toHaveAccessibleDescription(
    "Type a name for this synth.",
  );
  await page.getByRole("link", { name: "Synth", exact: true }).press("Enter");
  await expect(button(page, "Keep editing")).toBeFocused();
  await button(page, "Leave").press("Enter");
  await expect(page).toHaveURL(new RegExp(`${SYNTH.replace("?", "\\?")}$`));
});

test("a shared synth's owner shares it from the menu of a conversation @phone", async ({
  page,
}) => {
  const state = await arrange(page);
  state.instance = { ...state.instance, sharing: "shared" };
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await openConversationMenu(page);
  await expect(button(page, "Make a shared copy")).toHaveCount(0);
  await button(page, "Share Researcher").click();
  await expect(
    page.getByRole("dialog", { name: "Share Researcher" }),
  ).toBeVisible();
});

test("without a free place the button, the row and the page say so @phone", async ({
  page,
}) => {
  const sentence = /^You own 3 synths, and each person can own at most 3\./;
  const state = await arrange(page);
  const counts = state.feature.agent_instances!.synths!;
  await page.goto(COPY);
  await openInstructions(page);
  await field(page, "Name").fill("Seeds");
  await page.route(
    (url) => url.pathname === "/api/agent-instances" && !url.search,
    (route) =>
      route.request().method() === "POST"
        ? route.fulfill({
            status: 409,
            json: { reason: "synth-owner-limit", mine: 3, per_user: 3 },
          })
        : route.fallback(),
  );
  await button(page, "Create synth").click();
  const notice = page.getByRole("alert").filter({ hasText: "was not created" });
  await expect(notice).toBeFocused();
  await expect(notice).toBeInViewport({ ratio: 0.99 });
  await expect(notice).toContainText(
    "What you typed is kept here as long as this page is open.",
  );
  await expect(field(page, "Name")).toHaveValue("Seeds");
  await expect(button(page, "Create synth")).toBeEnabled();

  counts.mine = 3;
  await page.goto(SYNTH);
  await button(page, "Make a shared copy").click();
  await expect(
    page.getByRole("alert").filter({ hasText: sentence }),
  ).toHaveCount(1);
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await openConversationMenu(page);
  await button(page, "Make a shared copy").click();
  await expect(
    page.getByRole("dialog").getByRole("alert").filter({ hasText: sentence }),
  ).toBeInViewport({ ratio: 0.99 });
  await expect(page).toHaveURL(new RegExp(`/chats/${MOCK_THREAD_ID}$`));
});

test("a release without copies offers none, and the address leads to the list @phone", async ({
  page,
}) => {
  await arrange(page, { start: false });
  await page.goto(SYNTH);
  await expect(button(page, "New conversation")).toBeVisible();
  await expect(button(page, "Make a shared copy")).toHaveCount(0);
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await openConversationMenu(page);
  await expect(button(page, "Open Researcher's page")).toBeVisible();
  await expect(button(page, "Make a shared copy")).toHaveCount(0);
  await page.goto(COPY);
  await expect(page).toHaveURL(/\/workspace\/synths$/);
});

for (const [language, copy] of Object.entries(words))
  test(`the page holds at every size, ${language} @phone @workspace-smoke`, async ({
    page,
    isMobile,
    baseURL,
  }) => {
    test.setTimeout(120_000);
    await page
      .context()
      .addCookies([{ name: "locale", value: copy.locale, url: baseURL! }]);
    const long = "Seedlist".repeat(16);
    await arrange(page, { name: long });
    await page.goto(COPY);
    await expect(
      page.getByRole("heading", { name: copy.title(long) }),
    ).toBeVisible();
    await openInstructions(page, copy);
    await atEverySize(page, async (small) => {
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth - innerWidth,
        ),
      ).toBeLessThanOrEqual(0);
      const past = await page.locator("form").evaluate((form) =>
        [form, ...form.querySelectorAll("div, p, h1, button")]
          .filter((element) => element.scrollWidth > element.clientWidth + 1)
          .filter((element) => element.clientWidth > 0)
          .map((element) => element.textContent),
      );
      expect(past).toEqual([]);
      const size = small && isMobile ? 44 : 24;
      await expectPressableTarget(button(page, copy.takeOut), size);
      // The two stay in reach wherever the page is scrolled to.
      await page.getByRole("heading", { level: 1 }).scrollIntoViewIfNeeded();
      for (const name of [copy.cancel, copy.create]) {
        await expect(button(page, name)).toBeInViewport({ ratio: 1 });
        await expectPressableTarget(button(page, name), size);
      }
    });
    await expect(page.getByText(copy.needs)).toBeVisible();
  });

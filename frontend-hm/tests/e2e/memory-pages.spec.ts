import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  AGENT_ID,
  agent,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";
import { inventedItems, memoryStandIn } from "../fixtures/memory-stand-in";

import { mockLangGraphAPI } from "./utils/mock-api";

const LONG = `${"Delivery-window-".repeat(12)} and ${"the quarterly stock request ".repeat(30)}`;
const texts = (index: number) =>
  index === 0 ? LONG : `Invented note ${index}: order supplies on Mondays.`;

async function serve(
  page: Page,
  pattern: RegExp,
  server: ReturnType<typeof memoryStandIn>,
  person: boolean,
) {
  const requests: string[] = [];
  await page.route(pattern, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace(/^.*\/memory\//, "");
    requests.push(`${request.method()} ${path}${url.search}`);
    const answer = server.handle(
      request.method(),
      path,
      url.searchParams,
      request.postDataJSON() as Record<string, unknown> | null,
      person,
    );
    await route.fulfill({ status: answer.status, json: answer.json });
  });
  return requests;
}

const nothingSideways = (page: Page) =>
  expect
    .poll(() =>
      page.evaluate(
        () =>
          document.documentElement.scrollWidth <=
          document.documentElement.clientWidth,
      ),
    )
    .toBe(true);

test(
  "a person's 300 facts are read 100 at a time, searched and shown further",
  { tag: "@phone" },
  async ({ page }) => {
    mockLangGraphAPI(page, { threads: [] });
    const requests = await serve(
      page,
      /\/api\/memory\/(items|facts)/,
      memoryStandIn(inventedItems(300, texts)),
      true,
    );
    await page.goto("/workspace/chats/new?settings=memory");
    const rows = page
      .getByRole("region", { name: "Memory" })
      .getByRole("list")
      .getByRole("listitem");
    await expect(rows).toHaveCount(100);
    await nothingSideways(page);
    const more = page.getByRole("button", { name: "Show more" });
    await more.press("Enter");
    await expect(rows).toHaveCount(200);
    await expect(more).toBeFocused();
    await more.press("Enter");
    await expect(rows).toHaveCount(300);
    await expect(more).toHaveCount(0);
    await expect(rows.nth(200).getByRole("button")).toBeFocused();
    requests.length = 0;
    await page
      .getByRole("searchbox", { name: "Search what is remembered" })
      .pressSequentially("note 29", { delay: 20 });
    await expect(rows).toHaveCount(11);
    await expect(
      page.getByRole("status").filter({ hasText: "11 matches" }),
    ).toHaveCount(1);
    expect(requests.filter((request) => request.includes("search="))).toEqual([
      "GET items?limit=100&search=note+29",
    ]);
  },
);

test(
  "a synth's 300 facts have the same pages and search, and removal keeps focus",
  { tag: "@phone" },
  async ({ page }) => {
    await setupAgents(page, { instance: agent() });
    const requests = await serve(
      page,
      /\/api\/agent-instances\/[0-9a-f]+\/memory\/(items|facts)/,
      memoryStandIn(inventedItems(300, texts), { limit: 300 }),
      false,
    );
    await page.goto(
      `/workspace/instances?instance=${AGENT_ID}&tab=settings&section=memory`,
    );
    const removes = page.getByRole("button", { name: "Remove fact" });
    await expect(removes).toHaveCount(100);
    await expect(removes.nth(1)).toHaveAccessibleDescription(
      "Invented note 1: order supplies on Mondays.",
    );
    await expect(page.getByText(/^This memory is full\./)).toBeVisible();
    await nothingSideways(page);
    await removes.nth(1).press("Enter");
    const question = page.getByRole("alertdialog");
    await expect(
      question.getByRole("button", { name: "Cancel" }),
    ).toBeFocused();
    await page.keyboard.press("Tab");
    await page.keyboard.press("Enter");
    await expect(removes).toHaveCount(99);
    await expect(removes.nth(1)).toBeFocused();
    await expect(removes.nth(1)).toHaveAccessibleDescription(
      "Invented note 2: order supplies on Mondays.",
    );
    await page.getByRole("button", { name: "Show more" }).press("Enter");
    await expect(removes).toHaveCount(199);
    await page
      .getByRole("searchbox", { name: "Search what is remembered" })
      .fill("note 29");
    await expect(removes).toHaveCount(11);
    expect(requests.filter((request) => request === "GET items")).toEqual([]);
  },
);

const longName = "Quarterly-stock-requests ".repeat(6).slice(0, 128).trim();
const longFact = `${LONG}\n`.repeat(3).trim();

for (const [locale, words] of [
  [
    "en-US",
    {
      cancel: "Cancel",
      remove: "Remove fact",
      removeTitle: "Remove this fact?",
      removeText:
        "It is removed at once and cannot be brought back. Conversations keep what was said in them.",
      clear: "Clear memory",
      clearTitle: `Clear ${longName}'s memory?`,
      clearText: `This removes 1 fact. It cannot be undone. ${longName}'s conversations, library and tasks are not touched.`,
    },
  ],
  [
    "zh-CN",
    {
      cancel: "取消",
      remove: "移除事实",
      removeTitle: "移除这条事实？",
      removeText: "它会立即移除，无法恢复。对话中说过的内容会保留。",
      clear: "清空记忆",
      clearTitle: `清空 ${longName} 的记忆？`,
      clearText: `这将移除 1 条事实，无法撤销。${longName} 的对话、资料库和任务都不会受到影响。`,
    },
  ],
] as const)
  test(
    `a long name and a long fact leave the two dialogs usable at 360px in ${locale}`,
    { tag: "@phone" },
    async ({ page, baseURL }) => {
      await page.setViewportSize({ width: 360, height: 640 });
      await page
        .context()
        .addCookies([{ name: "locale", value: locale, url: baseURL! }]);
      await setupAgents(page, { instance: agent({ name: longName }) });
      const requests = await serve(
        page,
        /\/api\/agent-instances\/[0-9a-f]+\/memory\/(items|facts)/,
        memoryStandIn(inventedItems(3, () => longFact).slice(0, 1)),
        false,
      );
      await page.goto(
        `/workspace/instances?instance=${AGENT_ID}&tab=settings&section=memory`,
      );
      const remove = page.getByRole("button", { name: words.remove });
      await remove.click();
      const usable = async (dialog: Locator, confirm: string) => {
        for (const name of [words.cancel, confirm]) {
          const button = dialog.getByRole("button", { name });
          await expect(button).toBeInViewport({ ratio: 1 });
          await button.click({ trial: true });
        }
        expect(
          await dialog.evaluate((box) => box.scrollWidth <= box.clientWidth),
        ).toBe(true);
        await nothingSideways(page);
      };
      const question = page.getByRole("alertdialog");
      for (const text of [words.removeTitle, words.removeText])
        await expect(question.getByText(text)).toBeInViewport({ ratio: 1 });
      await usable(question, words.remove);
      await question.getByRole("button", { name: words.cancel }).click();
      await expect(remove).toBeFocused();
      await page.getByRole("button", { name: words.clear }).click();
      const dialog = page.getByRole("dialog");
      await expect(
        dialog.getByRole("heading", { name: words.clearTitle }),
      ).toBeInViewport({ ratio: 1 });
      await expect(dialog.getByText(words.clearText)).toBeInViewport({
        ratio: 1,
      });
      await usable(dialog, words.clear);
      await dialog.getByRole("button", { name: words.cancel }).click();
      await expect(dialog).toHaveCount(0);
      expect(requests.filter((request) => !request.startsWith("GET"))).toEqual(
        [],
      );
    },
  );

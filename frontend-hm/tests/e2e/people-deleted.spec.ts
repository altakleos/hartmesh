import {
  expect as shared,
  test,
  type Locator,
  type Page,
} from "@playwright/test";

import { plain } from "../../src/core/i18n/unbroken";
import {
  account,
  accounts,
  deleted,
  reader,
  turnedOff,
} from "../fixtures/accounts";

import {
  atEverySize,
  expectLowRow,
  lowRow,
  settled,
  sideways,
} from "./utils/low-rows";
import { mockLangGraphAPI } from "./utils/mock-api";
import {
  drawn,
  LONG_NAME,
  names,
  openPeople,
  PEOPLE,
  people,
} from "./utils/people";
import {
  expectPressableTarget,
  pressConfirm,
  pressControl,
} from "./utils/pressable-target";

test.describe.configure({ timeout: 60_000 });
const expect = shared.configure({ timeout: 15_000 });

const COMPANY = { password: false, company: { name: "Example ID" } };
const button = (scope: Page | Locator, name: string) =>
  scope.getByRole("button", { name, exact: true });
/** By way of Details, whose window moves into its place first. */
async function askToDelete(page: Page, details: string, act: string) {
  await pressControl(page, button(page, details));
  await expect(button(page, act)).toBeVisible();
  await settled(page.getByRole("dialog"));
  await drawn(page);
  await pressControl(page, button(page, act));
}
const DELETED =
  "The account and files of Blake Rivers are deleted. The seat is free.";

test("@workspace-smoke deletes an account and lets the person in again", async ({
  page,
}) => {
  const state = await people(
    page,
    accounts([reader(), turnedOff({ sign_in: "company" })], { begin: COMPANY }),
  );
  await openPeople(page);
  await askToDelete(page, "Details: Blake Rivers", "Delete account");
  const question = page.getByRole("dialog", {
    name: "Delete the account of Blake Rivers?",
  });
  await expect(button(question, "Cancel")).toBeFocused();
  await expect(question).toContainText("It can't be undone.");
  for (const leave of [
    () => page.keyboard.press("Escape"),
    () => page.goBack(),
    () => page.keyboard.press("Enter"),
  ]) {
    await expect(button(question, "Cancel")).toBeFocused();
    await leave();
    await expect(question).toHaveCount(0);
    await expect(button(page, "Delete account")).toBeFocused();
    await page.keyboard.press("Enter");
  }
  expect(state.acts).toEqual([]);
  await pressConfirm(page, button(page, "Delete account and files"));
  await expect(page.getByText(DELETED)).toBeFocused();
  await expect(page.getByText(DELETED)).toBeInViewport();
  await expect(page.getByRole("dialog")).toHaveCount(1);
  await expect(button(page, "Deleted (1)")).toHaveAttribute(
    "aria-expanded",
    "true",
  );

  const back = button(page, "Let Blake Rivers in again");
  await back.scrollIntoViewIfNeeded();
  await pressControl(page, back);
  await expect(button(page, "Cancel")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(back).toBeFocused();
  await page.keyboard.press("Enter");
  await pressConfirm(page, button(page, "Let in again"));
  const said = page.getByText("Blake Rivers can sign in again.");
  await expect(said).toBeFocused();
  await expect(button(page, "Deleted (1)")).toHaveCount(0);
  await expect(
    lowRow(page.getByRole("dialog"), page, "Blake Rivers"),
  ).toContainText("Not signed in yet");
  expect(state.acts.map(({ act }) => act)).toEqual(["delete", "let-in"]);
  await expect(page).toHaveURL(/settings=people$/);
});

test("@workspace-smoke deletes once, though the answer is lost", async ({
  page,
}) => {
  const state = await people(page, accounts([reader(), turnedOff()]));
  await openPeople(page);
  await askToDelete(page, "Details: Blake Rivers", "Delete account");
  const before = state.view;
  state.onAct = async (route) => {
    state.view = before;
    await route.fulfill({ status: 503, json: { detail: { code: "busy" } } });
    return true;
  };
  await pressConfirm(page, button(page, "Delete account and files"));
  await expect(page.getByRole("alert").filter({ hasText: /./ })).toHaveText(
    "The account could not be deleted. Nothing was lost. Try again.",
  );
  await expect(button(page, "Delete account and files")).toBeFocused();
  state.onAct = async (route) => {
    await route.abort();
    return true;
  };
  await pressConfirm(page, button(page, "Delete account and files"));
  await expect(page.getByText(DELETED)).toBeFocused();
  await expect(page.getByText("It was not saved")).toHaveCount(0);
  // With passwords there is nobody to keep out.
  await expect(page.getByText("Deleted (")).toHaveCount(0);
  expect(state.acts).toHaveLength(2);
});

test("@workspace-smoke hands out the message for a new person", async ({
  page,
}) => {
  await page.addInitScript(() => {
    const sent: string[] = [];
    Object.assign(window, { sent });
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: async (text: string) => void sent.push(text) },
    });
    Object.defineProperty(navigator, "share", {
      value: async ({ text }: { text: string }) => {
        sent.push(text);
        throw new DOMException("closed", "AbortError");
      },
    });
  });
  await people(page, accounts([reader(), account()], { begin: COMPANY }));
  await openPeople(page);
  await pressControl(page, button(page, "Message for a new person"));
  const heading = page.getByRole("heading", {
    name: "Message for a new person",
  });
  await expect(heading).toBeFocused();
  await expect(page).toHaveURL(/people_page=message$/);
  const { origin } = new URL(page.url());
  const text = `HartMesh is our AI assistant for work. Open\n\n${origin}\n\nand press “Continue with Example ID”. Use your work account, not your private one.`;
  const block = page.getByText("is our AI assistant for work");
  expect(plain((await block.textContent())!)).toBe(text);
  const touched = await page.evaluate(
    () => matchMedia("(pointer: coarse)").matches,
  );
  await expect(button(page, "Send…")).toHaveCount(touched ? 1 : 0);
  if (touched) await pressControl(page, button(page, "Send…"));
  await pressControl(page, button(page, "Copy message"));
  await expect(button(page, "Copied")).toBeVisible();
  expect(await page.evaluate(() => Reflect.get(window, "sent"))).toEqual(
    touched ? [text, text] : [text],
  );
  await expect(page.getByRole("alert").filter({ hasText: /./ })).toHaveCount(0);
  await pressControl(page, button(page, "Done"));
  await expect(button(page, "Message for a new person")).toBeFocused();
  await page.goto(`${PEOPLE}&people_page=message`);
  await expect(block).toBeVisible();
});

test("@workspace-smoke leaves the address of the message where all seats are taken", async ({
  page,
}) => {
  const seats = { in_use: 1, allowed: 1, state: "full" as const };
  await people(page, accounts([reader()], { begin: COMPANY, seats }));
  await page.goto(`${PEOPLE}&people_page=message`);
  await expect(names(page)).toHaveCount(1);
  await expect(page).toHaveURL(/settings=people$/);
  await expect(button(page, "Message for a new person")).toHaveCount(0);
});

const RETURNED = {
  id: "back-1",
  schedules: 2,
  apps: ["telegram"],
  connections: 3,
};
/** The account of the reader was turned on again. */
async function returned(page: Page, zh = false, used = false) {
  const state = { read: [] as unknown[], waiting: true };
  mockLangGraphAPI(page, { threads: [] });
  await page.addInitScript(
    (value) => void (document.cookie = `locale=${value}; path=/`),
    zh ? "zh-CN" : "en-US",
  );
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: true },
        ...(state.waiting && { returned_work: true }),
        ...(used && { password_links: { news: true } }),
      },
    }),
  );
  await page.route("**/api/v1/auth/returned-work", async (route) => {
    if (route.request().method() === "POST") {
      state.read.push(route.request().postDataJSON());
      state.waiting = false;
    }
    await route.fulfill({
      json: { returned: state.waiting ? RETURNED : null },
    });
  });
  return state;
}

test("@workspace-smoke says once what works again", async ({ page }) => {
  const state = await returned(page);
  await page.goto("/workspace/chats/new");
  const notice = page
    .getByRole("status")
    .filter({ hasText: "Your account is on again." });
  await expect(notice).toContainText(
    "These work again: 2 schedules, Telegram, 3 connections.",
  );
  await pressControl(page, button(notice, "OK"));
  await expect(notice).toHaveCount(0);
  await expect(page.locator("#workspace-content")).toBeFocused();
  await expect.poll(() => state.read).toEqual([{ id: "back-1" }]);
  await page.reload();
  await expect(page.getByRole("textbox").first()).toBeVisible();
  await expect(notice).toHaveCount(0);
});

/** Two chosen passwords to be told of, each with who made the link. */
const USED = [1, 2].map((n) => ({
  id: `link-${n}`,
  kind: "new",
  made_by: { kind: "person", name: "Ana Prado" },
  made_at: `2026-12-1${n}T09:00:00Z`,
  state: "used",
  used_at: `2026-12-1${n}T16:20:00Z`,
  notice: true,
}));
for (const [width, height] of [
  [320, 568],
  [360, 640],
] as const)
  test(`@workspace-smoke shows one notice at a time above the message box at ${width}x${height}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height });
    await returned(page, false, true);
    let told = false;
    await page.route("**/api/v1/auth/my-links**", (route) => {
      told ||= route.request().method() === "POST";
      return route.fulfill({
        json: { links: USED.map((link) => ({ ...link, notice: !told })) },
      });
    });
    await page.goto("/workspace/chats/new");
    const work = page
      .getByRole("status")
      .filter({ hasText: "Your account is on again." });
    const link = page.getByRole("status").filter({ hasText: "Ana Prado" });
    const content = page.locator("#workspace-content");
    /** Down to its last row, where "Send" is. */
    const boxIsWhole = async () => {
      await expect(content.getByRole("textbox").first()).toBeInViewport({
        ratio: 1,
      });
      await expect(content.locator("form button[type=submit]")).toBeInViewport({
        ratio: 1,
      });
    };

    await expect(work).toBeVisible();
    await expect(link).toHaveCount(0);
    await boxIsWhole();
    await pressControl(page, button(work, "OK"));
    await expect(link).toBeVisible();
    await expect(work).toHaveCount(0);
    await expect(content).toBeFocused();
    await boxIsWhole();
    // Two of them scroll within the notice.
    await button(link, "OK").scrollIntoViewIfNeeded();
    await pressControl(page, button(link, "OK"));
    await expect(link).toHaveCount(0);
    await expect(content).toBeFocused();
  });

for (const zh of [false, true]) {
  const say = (english: string, chinese: string) => (zh ? chinese : english);
  /** The list with one long name in it and one after it. */
  async function openLong(page: Page) {
    const email = `${"m".repeat(48)}@example.com`;
    await people(
      page,
      accounts(
        [
          reader(),
          turnedOff({ name: LONG_NAME, id: "long", sign_in: "company" }),
        ],
        { begin: COMPANY, deleted: [deleted({ name: LONG_NAME, email })] },
      ),
      { zh },
    );
    await openPeople(page);
  }
  const unfold = (page: Page) =>
    pressControl(page, button(page, say("Deleted (1)", "已删除（1）")));

  test(`@workspace-smoke holds who was deleted at every size, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    await openLong(page);
    await unfold(page);
    const dialog = page.getByRole("dialog");
    await atEverySize(page, async (small) => {
      await drawn(page);
      const touch = small && !!isMobile;
      expect(await sideways(dialog)).toBeLessThanOrEqual(1);
      await expectLowRow(lowRow(dialog, page, LONG_NAME).last(), touch);
      for (const label of [
        say("Deleted (1)", "已删除（1）"),
        say("Message for a new person", "发给新同事的消息"),
      ])
        await expectPressableTarget(button(page, label), touch ? 44 : 24);
    });
  });

  for (const act of ["delete", "let in"])
    test(`@workspace-smoke holds the question to ${act} at every size, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      await openLong(page);
      if (act === "delete")
        await askToDelete(
          page,
          say(`Details: ${LONG_NAME}`, `详情：${LONG_NAME}`),
          say("Delete account", "删除账号"),
        );
      else {
        await unfold(page);
        const back = button(
          page,
          say(`Let ${LONG_NAME} in again`, `重新允许 ${LONG_NAME} 登录`),
        );
        await back.scrollIntoViewIfNeeded();
        await pressControl(page, back);
      }
      const window = page.getByRole("dialog", {
        name:
          act === "delete"
            ? say(
                `Delete the account of ${LONG_NAME}?`,
                `删除 ${LONG_NAME} 的账号？`,
              )
            : say(`Let ${LONG_NAME} in again?`, `重新允许 ${LONG_NAME} 登录？`),
      });
      const confirm =
        act === "delete"
          ? say("Delete account and files", "删除账号和文件")
          : say("Let in again", "重新允许登录");
      await settled(window);
      await atEverySize(page, async (small) => {
        await drawn(page);
        expect(await sideways(window)).toBeLessThanOrEqual(1);
        for (const label of [confirm, say("Cancel", "取消")])
          await expectPressableTarget(
            button(window, label),
            small && isMobile ? 44 : 24,
          );
        const last = window.locator("form p").last();
        await last.evaluate((element) =>
          element.scrollIntoView({ block: "nearest" }),
        );
        await expect(last).toBeInViewport();
      });
    });

  test(`@workspace-smoke holds the message and the notice at every size, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    await people(page, accounts([reader()], { begin: COMPANY }), { zh });
    await page.goto(`${PEOPLE}&people_page=message`);
    const dialog = page.getByRole("dialog");
    const done = button(page, say("Done", "完成"));
    await expect(done).toBeVisible();
    await atEverySize(page, async (small) => {
      await drawn(page);
      expect(await sideways(dialog)).toBeLessThanOrEqual(1);
      for (const control of [
        button(page, say("Copy message", "复制消息")),
        done,
      ])
        await expectPressableTarget(control, small && isMobile ? 44 : 24);
    });

    await returned(page, zh);
    await page.goto("/workspace/chats/new");
    const ok = button(page, say("OK", "知道了"));
    await expect(ok).toBeVisible();
    await atEverySize(page, async (small) => {
      await drawn(page);
      expect(
        await ok.evaluate((element) => {
          const block = element.closest("[role=status]")!;
          return Math.max(
            block.scrollWidth - block.clientWidth,
            document.documentElement.scrollWidth - innerWidth,
          );
        }),
      ).toBeLessThanOrEqual(1);
      await expectPressableTarget(ok, small && isMobile ? 44 : 24);
    });
  });
}

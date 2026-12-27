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
  linked,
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
import {
  drawn,
  KEY,
  LONG_NAME,
  names,
  openPeople,
  people,
} from "./utils/people";
import {
  expectPressableTarget,
  pressConfirm,
  pressControl,
} from "./utils/pressable-target";

test.describe.configure({ timeout: 60_000 });
const expect = shared.configure({ timeout: 15_000 });

const button = (scope: Page | Locator, name: string) =>
  scope.getByRole("button", { name, exact: true });
const title = (page: Page, name: string) =>
  page.getByRole("heading", { name, exact: true });
const alert = (page: Page) => page.getByRole("alert").filter({ hasText: /./ });
const on = () =>
  account({ may: ["turn_off", "new_link", "change_name"], id: "blake" });
const waiting = () =>
  linked(
    { kind: "first", state: "over", last_day: "2026-12-19" },
    { id: "blake", not_signed_in_yet: true },
  );
/** Where a browser would keep something for later. */
const kept = (page: Page) =>
  page.evaluate(() =>
    [
      location.href,
      JSON.stringify(history.state),
      JSON.stringify({ ...localStorage }),
      JSON.stringify({ ...sessionStorage }),
      document.cookie,
    ].join("\n"),
  );

test("@workspace-smoke adds a person and hands out the link once", async ({
  page,
}) => {
  // Two weeks before the new link ends: its day is told with the year only when
  // it is far.
  await page.clock.setFixedTime(new Date("2026-12-22T12:00:00Z"));
  const said: string[] = [];
  page.on("console", (line) => said.push(line.text()));
  const asked: string[] = [];
  page.on("request", (request) => asked.push(request.url()));
  await page.addInitScript(() => {
    const sent: string[] = [];
    Object.assign(window, { sent });
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: async (text: string) => void sent.push(text) },
    });
  });
  const state = await people(page, accounts([reader()]));
  await openPeople(page);
  await pressControl(page, button(page, "Add a person"));
  await expect(title(page, "Add a person")).toBeFocused();
  await page.keyboard.press("Tab");
  while (
    !(await page
      .getByLabel("Their email address")
      .evaluate((field) => field === document.activeElement))
  )
    await page.keyboard.press("Tab");
  await page.keyboard.type("casey@example.com");
  await page.keyboard.press("Tab");
  await page.keyboard.type("Casey Holm");
  await page.keyboard.press("Enter");
  await expect(title(page, "Message for Casey")).toBeFocused();
  const text = page.getByText("Hi Casey, HartMesh is our AI assistant");
  await expect(text).toContainText(`/start#${KEY}`);
  await expect(text).toContainText("It works until January 5.");
  await expect(page).toHaveURL(/settings=people$/);
  expect(await kept(page)).not.toContain(KEY);
  await settled(page.getByRole("dialog"));
  await drawn(page);
  await pressControl(page, button(page, "Copy message"));
  await expect(button(page, "Copied")).toBeVisible();
  expect(
    await page.evaluate(() => (window as unknown as { sent: string[] }).sent),
  ).toEqual([plain((await text.textContent())!)]);

  await pressControl(page, button(page, "Done"));
  await expect(names(page)).toHaveCount(2);
  await expect(button(page, "New link for Casey Holm")).toBeFocused();
  await expect(page.locator("body")).not.toContainText(KEY);
  // Forward finds the entry, and nothing that belongs to it.
  await page.goForward();
  await expect(names(page)).toHaveCount(2);
  await expect(page.locator("body")).not.toContainText(KEY);
  await expect(page).toHaveURL(/settings=people$/);
  expect(state.acts.map(({ act }) => act)).toEqual(["add"]);
  expect([...said, ...asked].join("\n")).not.toContain(KEY);
});

test("@workspace-smoke shows People when the page of a link is loaded again", async ({
  page,
}) => {
  await people(page, accounts([reader(), waiting()]));
  await openPeople(page);
  await pressControl(page, button(page, "New link for Blake Rivers"));
  await expect(title(page, "Message for Blake")).toBeFocused();
  await expect(page.getByText("The link you sent before")).toHaveCount(0);
  await page.reload();
  await expect(names(page)).toHaveCount(2);
  await expect(title(page, "People")).toBeVisible();
  await expect(page.locator("body")).not.toContainText(KEY);
  await expect(page.getByText("New link not used yet")).toBeVisible();
});

test("@workspace-smoke asks before a password is taken, and for one's own", async ({
  page,
}) => {
  const state = await people(
    page,
    accounts([
      reader(),
      { ...on(), administrator: { set_by: null }, own_password: true },
    ]),
  );
  await openPeople(page);
  await pressControl(page, button(page, "Details: Blake Rivers"));
  await settled(page.getByRole("dialog"));
  await drawn(page);
  await pressControl(page, button(page, "New link"));
  const question = page.getByRole("dialog", {
    name: "Make a new link for Blake Rivers?",
  });
  const own = question.getByLabel("Your own password");
  await expect(own).toBeFocused();
  await page.goBack();
  await expect(question).toHaveCount(0);
  await expect(button(page, "New link")).toBeFocused();
  await page.keyboard.press("Enter");
  await own.fill("not mine");
  const before = state.view;
  state.onAct = async (route) => {
    state.view = before;
    await route.fulfill({
      status: 403,
      json: { detail: { code: "own_password_wrong" } },
    });
    return true;
  };
  await pressConfirm(page, button(question, "Make new link"));
  await expect(alert(page)).toHaveText("That is not your password.");
  await expect(own).toBeFocused();
  state.onAct = async () => false;
  await own.fill("mine");
  await page.keyboard.press("Enter");
  await expect(title(page, "Message for Blake")).toBeFocused();
  await expect(page.getByRole("dialog")).toHaveCount(1);
  await page.goBack();
  await expect(names(page)).toHaveCount(2);
  await expect(page.getByRole("dialog")).toHaveCount(1);
  // On "New link", or on "Details" while the list is older than the link.
  await expect(
    page
      .getByRole("listitem")
      .getByRole("button", { name: /Blake Rivers$/ })
      .and(page.locator(":focus")),
  ).toHaveCount(1);
  expect(await kept(page)).not.toContain("mine");
});

test("@workspace-smoke leads from an address that is here to its Details", async ({
  page,
}) => {
  const state = await people(page, accounts([reader(), turnedOff()]));
  state.onAct = async (route) => {
    await route.fulfill({
      status: 400,
      json: { detail: { code: "email_already_exists" } },
    });
    return true;
  };
  await openPeople(page);
  await pressControl(page, button(page, "Add a person"));
  await page.getByLabel("Their email address").fill("blake.rivers@example.com");
  await pressControl(page, button(page, "Add person"));
  await expect(alert(page)).toContainText(
    "blake.rivers@example.com is here already.",
  );
  await pressControl(page, button(page, "Details: Blake Rivers"));
  const details = page.getByRole("dialog", { name: "Blake Rivers" });
  await expect(details).toContainText("Turned off by you");
  await settled(details);
  await page.goBack();
  await expect(details).toHaveCount(0);
  await expect(names(page)).toHaveCount(2);
  await expect(page).toHaveURL(/settings=people$/);
});

test("@workspace-smoke corrects a name", async ({ page }) => {
  await people(page, accounts([reader(), on()]));
  await openPeople(page);
  await pressControl(page, button(page, "Details: Blake Rivers"));
  await settled(page.getByRole("dialog"));
  await drawn(page);
  await pressControl(page, button(page, "Change name"));
  const field = page.getByLabel("Name", { exact: true });
  await expect(field).toBeFocused();
  await field.fill("Blake Moor");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog", { name: "Blake Moor" })).toBeVisible();
  await expect(button(page, "Change name")).toBeFocused();
  await pressControl(page, button(page, "Done"));
  await expect(names(page).filter({ hasText: "Blake Moor" })).toBeVisible();
});

for (const { size, scale, name, code, words } of [
  {
    size: [320, 720],
    scale: "200%",
    name: true,
    code: "not_understood",
    words: "A name can't be an email address.",
  },
  {
    size: [360, 380],
    scale: "100%",
    name: false,
    code: "own_password_wrong",
    words: "That is not your password.",
  },
  {
    size: [360, 380],
    scale: "100%",
    name: false,
    code: "too_many_tries",
    words: "Too many tries. Wait a few minutes, then try again.",
  },
] as const)
  test(`@workspace-smoke brings a refusal into view: ${code}`, async ({
    page,
  }) => {
    const person = { ...on(), own_password: true };
    const state = await people(page, accounts([reader(), person]));
    const before = state.view;
    state.onAct = async (route) => {
      state.view = before;
      await route.fulfill({
        status: name ? 422 : code === "too_many_tries" ? 429 : 403,
        json: { detail: { code } },
      });
      return true;
    };
    await page.setViewportSize({ width: size[0], height: size[1] });
    await openPeople(page);
    await page.evaluate((value) => {
      document.documentElement.style.setProperty(
        "font-size",
        value,
        "important",
      );
    }, scale);
    await button(page, "Details: Blake Rivers").click();
    await settled(page.getByRole("dialog"));
    await drawn(page);
    await button(page, name ? "Change name" : "New link").click();
    const field = page.getByLabel(name ? "Name" : "Your own password", {
      exact: true,
    });
    await expect(field).toBeFocused();
    await settled(page.getByRole("dialog").last());
    // The second time it is the same one again.
    for (const typed of ["one@example.com", "two@example.com"]) {
      await field.fill(typed);
      await field.press("Enter");
      await expect(alert(page)).toHaveText(words);
      await drawn(page);
      await expect(alert(page)).toBeInViewport({ ratio: 1 });
      // Nothing of the window lies over it.
      expect(
        await alert(page).evaluate((element) => {
          const { left, top, bottom } = element.getBoundingClientRect();
          return [top + 3, bottom - 3].every((y) =>
            element.contains(document.elementFromPoint(left + 3, y)),
          );
        }),
      ).toBe(true);
      await expect(field).toBeFocused();
    }
  });

const EMAIL = `${"m".repeat(48)}@example.com`;
for (const zh of [false, true]) {
  const say = (english: string, chinese: string) => (zh ? chinese : english);
  /** Two people with one long name: a link that is over, and a password. */
  async function openLong(page: Page) {
    const state = await people(
      page,
      accounts([
        reader(),
        linked(
          { state: "over", last_day: "2026-12-19" },
          { id: "over", name: LONG_NAME, email: EMAIL },
        ),
        {
          ...on(),
          name: "Blake Rivers",
          email: EMAIL.replace("m", "b"),
          administrator: { set_by: null },
          own_password: true,
        },
      ]),
      { zh },
    );
    await openPeople(page);
    return state;
  }
  /** A window decides as it opens how it holds large text, so it opens each time. */
  const opened = async (
    page: Page,
    isMobile: boolean,
    act: string,
    field: string,
    labels: string[],
  ) => {
    await pressControl(
      page,
      button(page, say("Details: Blake Rivers", "详情：Blake Rivers")),
    );
    await settled(page.getByRole("dialog"));
    await atEverySize(page, async (small) => {
      await drawn(page);
      await button(page, act).press("Enter");
      const window = page.getByRole("dialog").last();
      const input = window.getByLabel(field, { exact: true });
      await expect(input).toBeFocused();
      await input.fill("synthetic");
      await settled(window);
      expect(await sideways(window)).toBeLessThanOrEqual(1);
      for (const label of labels)
        await expectPressableTarget(
          button(window, label),
          small && isMobile ? 44 : 24,
        );
      await page.keyboard.press("Escape");
      await expect(input).toHaveCount(0);
      await expect(button(page, act)).toBeFocused();
    });
  };
  /** Nothing goes sideways, and every button named can be pressed. */
  const look = (
    page: Page,
    isMobile: boolean,
    window: Locator,
    labels: string[],
  ) =>
    atEverySize(page, async (small) => {
      await drawn(page);
      expect(await sideways(window)).toBeLessThanOrEqual(1);
      for (const label of labels)
        await expectPressableTarget(
          button(window, label),
          small && isMobile ? 44 : 24,
        );
    });

  test(`@workspace-smoke holds the rows with a link at every size, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    await openLong(page);
    const dialog = page.getByRole("dialog");
    await atEverySize(page, async (small) => {
      await drawn(page);
      expect(await sideways(dialog)).toBeLessThanOrEqual(1);
      await expectLowRow(lowRow(dialog, page, LONG_NAME), small && !!isMobile);
    });
  });

  test(`@workspace-smoke holds the page to add somebody at every size, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    const state = await openLong(page);
    state.onAct = async (route) => {
      await route.fulfill({
        status: 400,
        json: { detail: { code: "email_already_exists" } },
      });
      return true;
    };
    await pressControl(page, button(page, say("Add a person", "添加人员")));
    await page
      .getByLabel(say("Their email address", "对方的邮箱地址"))
      .fill(EMAIL);
    await pressControl(page, button(page, say("Add person", "添加")));
    await expect(alert(page)).toBeVisible();
    await look(page, isMobile, page.getByRole("dialog"), [
      say(`Details: ${LONG_NAME}`, `详情：${LONG_NAME}`),
      say("Add person", "添加"),
    ]);
  });

  test(`@workspace-smoke holds the message with a link at every size, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    await openLong(page);
    await pressControl(
      page,
      button(
        page,
        say(`New link for ${LONG_NAME}`, `为 ${LONG_NAME} 生成新链接`),
      ),
    );
    await expect(page.getByText(KEY)).toBeVisible();
    await look(page, isMobile, page.getByRole("dialog"), [
      say("Copy message", "复制消息"),
      say("Done", "完成"),
    ]);
  });

  test(`@workspace-smoke holds the question for a link at every size, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    await openLong(page);
    await opened(
      page,
      isMobile,
      say("New link", "生成新链接"),
      say("Your own password", "你自己的密码"),
      [
        say("Show", "显示"),
        say("Make new link", "生成新链接"),
        say("Cancel", "取消"),
      ],
    );
  });

  test(`@workspace-smoke holds the window for a name at every size, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    await openLong(page);
    await opened(
      page,
      isMobile,
      say("Change name", "更改姓名"),
      say("Name", "姓名"),
      [say("Save", "保存"), say("Cancel", "取消")],
    );
  });
}

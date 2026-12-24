import {
  expect as shared,
  test,
  type Locator,
  type Page,
} from "@playwright/test";

import { account, accounts, deleted, reader } from "../fixtures/accounts";

import { settled } from "./utils/low-rows";
import { drawn, openPeople, people } from "./utils/people";
import { pressConfirm, pressControl } from "./utils/pressable-target";

test.describe.configure({ timeout: 60_000 });
const expect = shared.configure({ timeout: 15_000 });

const COMPANY = { password: false, company: { name: "Example ID" } };
const button = (scope: Page | Locator, name: string) =>
  scope.getByRole("button", { name, exact: true });
const alert = (page: Page) => page.getByRole("alert").filter({ hasText: /./ });
const box = async (part: Locator) => (await part.boundingBox())!;
/** The room between two parts, the one above the other. */
const between = async (above: Locator, below: Locator) => {
  const upper = await box(above);
  return (await box(below)).y - upper.y - upper.height;
};
const blake = () =>
  account({
    id: "blake",
    administrator: { set_by: null },
    own_password: true,
    own_password_for_role: true,
    may: ["turn_off", "new_link", "change_name", "no_longer_administrator"],
  });

test("@workspace-smoke keeps the width and the gaps from Details to its questions", async ({
  page,
}) => {
  await people(page, accounts([reader(), blake()]));
  await openPeople(page);
  await pressControl(page, button(page, "Details: Blake Rivers"));
  const details = page.getByRole("dialog", { name: "Blake Rivers" }).first();
  await settled(details);
  await drawn(page);
  const { width } = await box(details);
  const gap = await between(
    button(details, "Done"),
    button(details, "Turn off account"),
  );
  expect(gap).toBe(12);
  for (const [opens, confirm, label] of [
    ["Turn off account", "Turn off", null],
    ["New link", "Make new link", "Your own password"],
    ["Change name", "Save", "Name"],
    [
      "No longer an administrator",
      "No longer an administrator",
      "Your own password",
    ],
  ] as const) {
    await button(details, opens).press("Enter");
    const question = page.getByRole("dialog").last();
    await expect(button(question, confirm)).toBeVisible();
    await settled(question);
    await drawn(page);
    expect((await box(question)).width).toBe(width);
    expect(
      await between(button(question, confirm), button(question, "Cancel")),
    ).toBeCloseTo(gap, 0);
    if (label)
      // One line of small letters is lower than its line box.
      expect(
        await between(
          question.locator("label"),
          question.getByLabel(label, { exact: true }),
        ),
      ).toBeCloseTo(6, 0);
    await page.keyboard.press("Escape");
    // Details, below it, can have a button of the same name.
    await expect(button(details, "Done")).toBeVisible();
  }
  await page.keyboard.press("Escape");
  await pressControl(page, button(page, "Add a person"));
  for (const label of ["Their email address", "Name"])
    expect(
      await between(
        page.locator("label", { hasText: label }),
        page.getByLabel(label, { exact: true }),
      ),
    ).toBeCloseTo(6, 0);
});

test("@workspace-smoke says at the field that a name is an address", async ({
  page,
}) => {
  const state = await people(page, accounts([reader(), blake()]));
  const before = state.view;
  state.onAct = async (route) => {
    state.view = before;
    await route.fulfill({
      status: 422,
      json: { detail: { code: "not_understood" } },
    });
    return true;
  };
  await openPeople(page);
  await pressControl(page, button(page, "Details: Blake Rivers"));
  await settled(page.getByRole("dialog").first());
  await drawn(page);
  await pressControl(page, button(page, "Change name"));
  const field = page.getByLabel("Name", { exact: true });
  await field.fill("blake@example.com");
  await pressConfirm(page, button(page, "Save"));
  await expect(alert(page)).toHaveText("A name can't be an email address.");
  await expect(field).toBeFocused();
  await expect(field).toHaveAttribute("aria-invalid", "true");
  expect(await between(field, alert(page))).toBeCloseTo(6, 0);
});

test("@workspace-smoke closes with one wide button where nobody can be let in", async ({
  page,
}) => {
  const seats = { in_use: 2, allowed: 2, state: "full" as const };
  await people(
    page,
    accounts([reader(), account()], {
      begin: COMPANY,
      seats,
      deleted: [
        deleted({
          name: "Omar Finch",
          may: [],
          why_not: { let_in: "no_seat" },
        }),
      ],
    }),
  );
  await openPeople(page);
  await pressControl(page, button(page, "Deleted (1)"));
  const back = button(page, "Let Omar Finch in again");
  await back.scrollIntoViewIfNeeded();
  await pressControl(page, back);
  const window = page.getByRole("dialog", { name: "Let Omar Finch in again?" });
  await settled(window);
  const close = button(window, "Close").first();
  await expect(close).toHaveAttribute("data-variant", "outline");
  expect((await box(close)).width).toBeCloseTo(
    await window.evaluate((element) => {
      const { paddingLeft, paddingRight } = getComputedStyle(element);
      return (
        element.clientWidth - parseFloat(paddingLeft) - parseFloat(paddingRight)
      );
    }),
    0,
  );
});

test("@workspace-smoke stands at its top after somebody was let in", async ({
  page,
}) => {
  const others = Array.from({ length: 12 }, (_, n) =>
    account({ id: `p${n}`, name: `Person ${n}` }),
  );
  await people(
    page,
    accounts([reader(), ...others], {
      begin: COMPANY,
      deleted: [deleted({ name: "Omar Finch", may: ["let_in"], why_not: {} })],
    }),
  );
  await openPeople(page);
  await button(page, "Deleted (1)").scrollIntoViewIfNeeded();
  await pressControl(page, button(page, "Deleted (1)"));
  const back = button(page, "Let Omar Finch in again");
  await back.scrollIntoViewIfNeeded();
  await pressControl(page, back);
  await pressConfirm(page, button(page, "Let in again"));
  const said = page.getByText("Omar Finch can sign in again.");
  await expect(said).toBeFocused();
  await expect(
    page.getByRole("heading", { name: "People", exact: true }),
  ).toBeInViewport({ ratio: 1 });
  await expect
    .poll(() =>
      said.evaluate((element) => element.closest("section")!.scrollTop),
    )
    .toBe(0);
});

/** Whether every part of it that reads so stands on one line. */
const onOneLine = (text: Locator, words: RegExp) =>
  text.evaluate((element, pattern) => {
    const texts = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    let node = texts.nextNode() as Text;
    while (!new RegExp(pattern).test(node.data))
      node = texts.nextNode() as Text;
    const found = new RegExp(pattern).exec(node.data)!;
    const range = document.createRange();
    range.setStart(node, found.index);
    range.setEnd(node, found.index + found[0].length);
    return new Set([...range.getClientRects()].map(({ top }) => top)).size;
  }, words.source);

for (const { zh, off, date, name } of [
  {
    zh: false,
    off: "Turned off by",
    date: /December\s15/,
    name: /Example\sID/,
  },
  { zh: true, off: "停用。", date: /12\W?月\W?15\W?日/u, name: /Example\sID/ },
])
  test(`@workspace-smoke breaks no date and no name of the sign-in, Chinese ${zh}`, async ({
    page,
  }) => {
    await people(
      page,
      accounts(
        [
          reader(),
          account({
            id: "off",
            name: "Omar Finch",
            state: "off",
            may: ["turn_on"],
            last_change: {
              act: "turned_off",
              by: { kind: "you", name: null },
              at: "2026-12-15T10:00:00Z",
            },
          }),
          account({ sign_in: "company" }),
        ],
        { begin: COMPANY },
      ),
      { zh },
    );
    await openPeople(page);
    const details = (person: string) =>
      button(page, (zh ? "详情：" : "Details: ") + person);
    /** Wherever the line ends: the text gets narrower by less than a letter. */
    async function everywhere(text: Locator, words: RegExp, least = 120) {
      await expect(text).toBeVisible();
      let breaks = 0;
      const lines = new Set<number>();
      for (let width = 330; width >= least; width -= 5) {
        await text.evaluate((element, now) => {
          (element as HTMLElement).style.width = `${now}px`;
        }, width);
        lines.add((await box(text)).height);
        if ((await onOneLine(text, words)) !== 1) breaks += 1;
      }
      expect(lines.size).toBeGreaterThan(1);
      expect(breaks).toBe(0);
    }
    await pressControl(page, details("Omar Finch"));
    await everywhere(
      page.getByRole("dialog").last().getByText(off),
      date,
      // A day in Chinese is short.
      zh ? 80 : 120,
    );
    await page.keyboard.press("Escape");
    await pressControl(page, details("Blake Rivers"));
    await pressControl(
      page,
      button(page, zh ? "停用账号" : "Turn off account"),
    );
    await everywhere(page.locator("form p").last(), name);
  });

/** How far the letters reach beyond the room of their paragraph. */
const beyond = (text: Locator) =>
  text.evaluate((element) => {
    const { paddingRight } = getComputedStyle(element);
    const end =
      element.getBoundingClientRect().right - parseFloat(paddingRight);
    const texts = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    let most = -Infinity;
    while (texts.nextNode()) {
      const node = texts.currentNode as Text;
      // A space at the end of a line may hang over it.
      for (const { index, 0: word } of node.data.matchAll(/\S+/g)) {
        const range = document.createRange();
        range.setStart(node, index);
        range.setEnd(node, index + word.length);
        for (const { right } of range.getClientRects())
          most = Math.max(most, right - end);
      }
    }
    return most;
  });

for (const name of [
  "Example Workspace Online",
  "Example Workspace",
  "Exampleworkspaceandcompanysignin",
])
  for (const zh of [false, true])
    test(`@workspace-smoke holds the name of the sign-in in large text: ${name}, Chinese ${zh}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width: 360, height: 640 });
      await people(
        page,
        accounts([reader(), account({ sign_in: "company" })], {
          begin: { password: false, company: { name } },
        }),
        { zh },
      );
      await openPeople(page);
      await page.evaluate(() =>
        document.documentElement.style.setProperty(
          "font-size",
          "200%",
          "important",
        ),
      );
      await button(
        page,
        zh ? "详情：Blake Rivers" : "Details: Blake Rivers",
      ).click();
      await settled(page.getByRole("dialog").first());
      await button(page, zh ? "停用账号" : "Turn off account").click();
      const question = page.getByRole("dialog").last();
      const close = question.locator("p").filter({ hasText: name });
      await expect(close).toBeVisible();
      await settled(question);
      await drawn(page);
      expect(await beyond(close)).toBeLessThanOrEqual(1);
      await page.keyboard.press("Escape");
      await expect(close).toHaveCount(0);
      await page.keyboard.press("Escape");
      await button(
        page,
        zh ? "发给新同事的消息" : "Message for a new person",
      ).click();
      const message = page.locator("p").filter({ hasText: name });
      await expect(message).toBeVisible();
      await drawn(page);
      expect(await beyond(message)).toBeLessThanOrEqual(1);
    });

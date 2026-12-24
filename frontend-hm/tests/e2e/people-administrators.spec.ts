import {
  expect as shared,
  test,
  type Locator,
  type Page,
} from "@playwright/test";

import type { Account } from "../../src/core/people/accounts";
import {
  account,
  accounts,
  administrator,
  reader,
  withRoles,
} from "../fixtures/accounts";

import { atEverySize, settled, sideways } from "./utils/low-rows";
import { drawn, LONG_NAME, openPeople, people } from "./utils/people";
import {
  expectPressableTarget,
  pressConfirm,
  pressControl,
} from "./utils/pressable-target";

test.describe.configure({ timeout: 60_000 });
const expect = shared.configure({ timeout: 15_000 });

const button = (scope: Page | Locator, name: string) =>
  scope.getByRole("button", { name, exact: true });
const alert = (page: Page) => page.getByRole("alert").filter({ hasText: /./ });
const me = () =>
  withRoles(
    reader({
      administrator: administrator("start"),
      why_not: { turn_off: "self" },
    }),
  );
const blake = (changes: Partial<Account> = {}) =>
  withRoles(
    account({
      id: "blake",
      may: ["turn_off", "new_link", "change_name", "make_administrator"],
      own_password_for_role: true,
      ...changes,
    }),
  );
const made = (changes: Partial<Account> = {}) =>
  blake({
    administrator: administrator("here"),
    may: ["turn_off", "new_link", "change_name", "no_longer_administrator"],
    ...changes,
  });

test("@workspace-smoke gives the role and ends it, each after its question", async ({
  page,
}) => {
  const state = await people(page, accounts([me(), blake()]));
  await openPeople(page);
  await pressControl(page, button(page, "Details: Blake Rivers"));
  const details = page.getByRole("dialog", {
    name: "Blake Rivers",
    exact: true,
  });
  await settled(details);
  await drawn(page);
  await pressControl(page, button(details, "Make administrator"));
  const question = page.getByRole("dialog", {
    name: "Make Blake Rivers an administrator?",
  });
  const own = question.getByLabel("Your own password");
  await expect(own).toBeFocused();
  // One step back closes the question alone.
  await page.goBack();
  await expect(question).toHaveCount(0);
  await expect(button(details, "Make administrator")).toBeFocused();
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
  await pressConfirm(page, button(question, "Make administrator"));
  await expect(alert(page)).toHaveText("That is not your password.");
  await expect(own).toBeFocused();
  state.onAct = async () => false;
  await own.fill("mine");
  await page.keyboard.press("Enter");
  await expect(question).toHaveCount(0);
  await expect(
    details.getByText(/^Administrator, made by you, .+\.$/),
  ).toBeVisible();
  await expect(
    details.getByRole("heading", { name: "Blake Rivers" }),
  ).toBeFocused();

  await pressControl(page, button(details, "No longer an administrator"));
  const back = page.getByRole("dialog", {
    name: "Blake Rivers: no longer an administrator?",
  });
  await back.getByLabel("Your own password").fill("mine");
  await pressConfirm(page, button(back, "No longer an administrator"));
  await expect(back).toHaveCount(0);
  await expect(button(details, "Make administrator")).toBeVisible();
  await expect(details).not.toContainText("made by");
  expect(state.acts.map(({ act }) => act)).toEqual([
    "make-administrator",
    "make-administrator",
    "no-longer-administrator",
  ]);
  await page.goBack();
  await expect(button(page, "Details: Blake Rivers")).toBeFocused();
  await expect(page.getByText("Administrator", { exact: true })).toHaveCount(1);
});

test("@workspace-smoke closes the page after an act that a demoted reader sends", async ({
  page,
}) => {
  const state = await people(
    page,
    accounts([me(), made({ own_password_for_role: false })]),
  );
  await openPeople(page);
  await pressControl(page, button(page, "Details: Blake Rivers"));
  await pressControl(page, button(page, "No longer an administrator"));
  let lost = false;
  await page.route("**/api/v1/auth/me", async (route) => {
    lost = true;
    await route.fulfill({
      json: { id: "iris", email: "iris@example.com", system_role: "user" },
    });
  });
  const refuse = (json: object) => ({ status: 403, json });
  state.onRead = async (route) => {
    await route.fulfill(refuse({ detail: { code: "not_allowed" } }));
    return true;
  };
  state.onAct = state.onRead;
  await pressConfirm(
    page,
    button(page.getByRole("dialog").last(), "No longer an administrator"),
  );
  await expect.poll(() => lost).toBe(true);
  await expect(page.getByText("Blake Rivers")).toHaveCount(0);
  await expect(page.getByText("For administrators")).toHaveCount(0);
  await expect(alert(page)).toHaveCount(0);
});

test("@workspace-smoke draws the act on its own as high as any other", async ({
  page,
}) => {
  await people(
    page,
    accounts([me(), blake({ may: ["turn_off", "make_administrator"] })]),
  );
  await openPeople(page);
  await pressControl(page, button(page, "Details: Blake Rivers"));
  const details = page.getByRole("dialog", { name: "Blake Rivers" });
  await settled(details);
  const height = async (name: string) =>
    (await button(details, name).boundingBox())!.height;
  expect(await height("Make administrator")).toBe(await height("Done"));
});

for (const zh of [false, true]) {
  const say = (english: string, chinese: string) => (zh ? chinese : english);
  const email = `${"m".repeat(48)}@example.com`;

  for (const make of [true, false])
    test(`@workspace-smoke holds the question at every size, make ${make}, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      const long = { name: LONG_NAME, email };
      const state = await people(
        page,
        accounts([
          me(),
          make
            ? blake(long)
            : made({
                ...long,
                administrator: administrator("here", {
                  by: { kind: "person", name: LONG_NAME },
                }),
              }),
        ]),
        { zh },
      );
      const before = state.view;
      state.onAct = async (route) => {
        state.view = before;
        await route.fulfill({
          status: 429,
          json: { detail: { code: "too_many_tries" } },
        });
        return true;
      };
      await openPeople(page);
      await pressControl(
        page,
        button(page, say(`Details: ${LONG_NAME}`, `详情：${LONG_NAME}`)),
      );
      const details = page.getByRole("dialog");
      await settled(details);
      const act = make
        ? say("Make administrator", "设为管理员")
        : say("No longer an administrator", "取消管理员身份");
      await atEverySize(page, async (small) => {
        const least = small && isMobile ? 44 : 24;
        await drawn(page);
        expect(await sideways(details)).toBeLessThanOrEqual(1);
        for (const label of [say("New link", "生成新链接"), act])
          await expectPressableTarget(button(details, label), least);
        await button(details, act).press("Enter");
        const question = page.getByRole("dialog").last();
        const own = question.getByLabel(
          say("Your own password", "你自己的密码"),
        );
        await expect(own).toBeFocused();
        await own.fill("synthetic");
        await settled(question);
        await own.press("Enter");
        await expect(alert(page)).toBeInViewport({ ratio: 1 });
        await drawn(page);
        expect(await sideways(question)).toBeLessThanOrEqual(1);
        for (const label of [say("Show", "显示"), act, say("Cancel", "取消")])
          await expectPressableTarget(button(question, label), least);
        await page.keyboard.press("Escape");
        await expect(own).toHaveCount(0);
        await expect(button(details, act)).toBeFocused();
      });
    });
}

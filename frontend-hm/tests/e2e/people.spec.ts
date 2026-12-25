import {
  expect as shared,
  test,
  type Locator,
  type Page,
} from "@playwright/test";

import { account, accounts, reader, turnedOff } from "../fixtures/accounts";

import {
  atEverySize,
  expectLowRow,
  lowRow,
  settled,
  sideways,
} from "./utils/low-rows";
import {
  drawn,
  LONG_NAME,
  LONG_SURNAME,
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

// The longest walks take over 20 seconds in WebKit on two processors.
test.describe.configure({ timeout: 60_000 });
// A page loaded from its address takes up to 5 seconds there.
const expect = shared.configure({ timeout: 15_000 });

const BLAKE = account({
  synths: { shared: 2, private: 1, need_owner: 0 },
  last_sign_in_at: "2026-11-12T12:00:00Z",
});
const three = () => accounts([reader(), account({ name: "Zoe Hart" }), BLAKE]);

const button = (scope: Page | Locator, name: string) =>
  scope.getByRole("button", { name, exact: true });
const details = (page: Page, name = "Blake Rivers") =>
  page.getByRole("dialog", { name, exact: true });
const question = (page: Page) =>
  page.getByRole("dialog", { name: "Turn off the account of Blake Rivers?" });

async function openDetails(page: Page) {
  await openPeople(page);
  await pressControl(page, button(page, "Details: Blake Rivers"));
  await expect(details(page)).toBeVisible();
}

test("@workspace-smoke turns an account off and on again", async ({ page }) => {
  const state = await people(page, three());
  await openDetails(page);
  await expect(
    details(page).getByRole("heading", { name: "Blake Rivers" }),
  ).toBeFocused();
  await pressControl(page, button(page, "Turn off account"));
  await expect(question(page)).toBeVisible();
  expect(state.acts).toEqual([]);
  await pressConfirm(page, button(page, "Turn off"));
  await expect(question(page)).toHaveCount(0);
  await expect(details(page)).toContainText("Turned off by you");
  await expect(
    details(page).getByRole("heading", { name: "Blake Rivers" }),
  ).toBeFocused();
  await pressControl(page, button(page, "Done"));
  await expect(button(page, "Details: Blake Rivers")).toBeFocused();
  await expect(names(page)).toHaveText([
    "Iris Vale",
    "Zoe Hart",
    "Blake Rivers",
  ]);
  await expect(page.getByRole("listitem").last()).toContainText("Turned off");

  await pressControl(page, button(page, "Details: Blake Rivers"));
  await pressControl(page, button(page, "Turn on again"));
  await expect(button(page, "Turn off account")).toBeVisible();
  await expect(
    details(page).getByRole("heading", { name: "Blake Rivers" }),
  ).toBeFocused();
  await pressControl(page, button(page, "Done"));
  await expect(names(page).first()).toHaveText("Blake Rivers");
  expect(state.acts.map(({ act }) => act)).toEqual(["turn-off", "turn-on"]);
});

test("@workspace-smoke the whole task by the keyboard, one step back at a time", async ({
  page,
  isMobile,
}) => {
  const state = await people(page, three());
  await openPeople(page);
  const opener = button(page, "Details: Blake Rivers");
  await expect(opener).toBeVisible();
  const tabTo = async (target: Locator) => {
    for (let presses = 0; presses < 40; presses++) {
      if (
        await target.evaluate((element) => element === document.activeElement)
      )
        return;
      await page.keyboard.press("Tab");
    }
    await expect(target).toBeFocused();
  };
  await tabTo(opener);
  await page.keyboard.press("Enter");
  await expect(details(page)).toBeVisible();
  await tabTo(button(page, "Turn off account"));
  for (const leave of [
    () => page.keyboard.press("Escape"),
    () => page.goBack(),
    () => page.keyboard.press("Enter"),
  ]) {
    await page.keyboard.press("Enter");
    await expect(button(question(page), "Cancel")).toBeFocused();
    await leave();
    await expect(question(page)).toHaveCount(0);
    await expect(button(page, "Turn off account")).toBeFocused();
  }
  await page.keyboard.press("Enter");
  await expect(question(page)).toBeVisible();
  await page.keyboard.press("Shift+Tab");
  await expect(button(question(page), "Turn off")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(details(page)).toContainText("Turned off by you");
  await page.keyboard.press("Escape");
  await expect(details(page)).toHaveCount(0);
  await expect(opener).toBeFocused();
  expect(state.acts).toHaveLength(1);
  await page.keyboard.press("Escape");
  if (isMobile) await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("@workspace-smoke says what is true when an answer is lost, slow or refused", async ({
  page,
}) => {
  const state = await people(page, three());
  await openDetails(page);
  await pressControl(page, button(page, "Turn off account"));
  const before = state.view;
  state.onAct = async (route) => {
    state.view = before;
    await route.fulfill({
      status: 503,
      json: { detail: { code: "busy", message: "for the log" } },
    });
    return true;
  };
  await pressConfirm(page, button(page, "Turn off"));
  await expect(question(page).getByRole("alert")).toHaveText(
    "The account could not be turned off. Try again.",
  );
  await expect(button(page, "Turn off")).toBeFocused();

  // Slow: the question waits, and cannot be left. Then the answer is lost,
  // though the act was carried out.
  let loseIt = () => undefined as void;
  state.onAct = async (route) => {
    await new Promise<void>((resolve) => (loseIt = resolve));
    await route.abort();
    return true;
  };
  state.onRead = async (route) => {
    if (route.request().url().includes("act_id")) return false;
    await route.abort();
    return true;
  };
  await pressConfirm(page, button(page, "Turn off"));
  await expect(button(question(page), "Cancel")).toBeDisabled();
  await page.keyboard.press("Escape");
  await expect(question(page)).toBeVisible();
  state.onRead = async () => false;
  loseIt();
  await expect(details(page)).toContainText("Turned off by you");
  await expect(question(page)).toHaveCount(0);
  await expect(page.getByText("It was not saved")).toHaveCount(0);
});

test("@workspace-smoke adds a person on a page of its own", async ({
  page,
}) => {
  await people(page, three());
  await page.route("**/api/v1/auth/setup-status", (route) =>
    route.fulfill({ json: { needs_setup: false, sign_on_only: false } }),
  );
  await openPeople(page);
  await pressControl(page, button(page, "Add a person"));
  const heading = page.getByRole("heading", { name: "Add a person" });
  await expect(heading).toBeFocused();
  await expect(heading).toHaveCount(1);
  await expect(page).toHaveURL(/settings=people&people_page=add$/);
  await expect(page.getByLabel("Their email address")).toBeVisible();
  await page.goBack();
  await expect(button(page, "Add a person")).toBeFocused();
  await expect(page).toHaveURL(/settings=people$/);
  await page.goForward();
  await expect(page.getByLabel("Their email address")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Their email address")).toBeVisible();
  await button(page, "Back to Settings").press("Enter");
  await expect(names(page)).toHaveCount(3);
});

test("@workspace-smoke leads to one's own account, and to the synths without an owner", async ({
  page,
  isMobile,
}) => {
  await people(
    page,
    accounts([
      reader(),
      turnedOff({ synths: { shared: 0, private: 1, need_owner: 2 } }),
    ]),
  );
  await openPeople(page);
  await pressControl(page, button(page, "Details: Iris Vale"));
  await pressControl(page, button(page, "Your account"));
  await expect(page).toHaveURL(/settings=account$/);
  await expect(page.getByRole("dialog")).toHaveCount(1);
  await expect(
    isMobile
      ? page.getByRole("heading", { name: "Account", exact: true })
      : button(page, "Account"),
  ).toBeFocused();

  await openPeople(page);
  await pressControl(page, button(page, "Details: Blake Rivers"));
  await pressControl(page, button(page, "Choose"));
  await expect(page).toHaveURL(/\/workspace\/synths\/company$/);
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

for (const zh of [false, true])
  test(`@workspace-smoke holds long names and large text at every size, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    const long = LONG_NAME;
    expect(long).toHaveLength(60);
    const email = `${"m".repeat(48)}@example.com`;
    const person = turnedOff({
      name: long,
      email,
      id: "long",
      synths: { shared: 0, private: 3, need_owner: 2 },
      work: { state: "unconfirmed", can_retry: true, repeated: true },
    });
    await people(
      page,
      accounts([
        reader(),
        person,
        account({ name: null, email, id: "address" }),
        ...Array.from({ length: 18 }, (_, i) =>
          account({ name: `Person ${i}`, id: `p${i}` }),
        ),
      ]),
      { zh },
    );
    await openPeople(page);
    const field = page.getByRole("searchbox");
    await field.fill("mmmm");
    await expect(names(page)).toHaveCount(2);
    const dialog = page.getByRole("dialog");
    await atEverySize(page, async (small) => {
      await drawn(page);
      const touch = small && !!isMobile;
      expect(await sideways(dialog)).toBeLessThanOrEqual(1);
      for (const name of [long, email])
        await expectLowRow(lowRow(dialog, page, name), touch);
      await expectPressableTarget(field, touch ? 44 : 24);
    });
    await page.evaluate(() =>
      document.documentElement.style.removeProperty("font-size"),
    );
    await pressControl(page, page.getByRole("button", { name: long }));
    const window = page.getByRole("dialog", { name: long, exact: true });
    await settled(window);
    await atEverySize(page, async (small) => {
      await drawn(page);
      expect(await sideways(window)).toBeLessThanOrEqual(1);
      for (const control of await window.getByRole("button").all())
        await expectPressableTarget(control, small && isMobile ? 44 : 24);
    });
  });

for (const zh of [false, true])
  test(`@workspace-smoke holds the question at every size, Chinese ${zh}`, async ({
    page,
  }) => {
    const name = `Maximiliane ${LONG_SURNAME}`;
    await people(
      page,
      accounts([
        reader(),
        account({
          name,
          sign_in: "company",
          synths: { shared: 2, private: 0, need_owner: 0 },
        }),
      ]),
      { zh },
    );
    await openPeople(page);
    await pressControl(page, page.getByRole("button", { name }));
    await pressControl(
      page,
      button(page, zh ? "停用账号" : "Turn off account"),
    );
    const window = page.getByRole("dialog", {
      name: zh ? `停用 ${name} 的账号？` : `Turn off the account of ${name}?`,
    });
    await settled(window);
    await atEverySize(page, async () => {
      await drawn(page);
      expect(await sideways(window)).toBeLessThanOrEqual(1);
      for (const label of zh ? ["停用", "取消"] : ["Turn off", "Cancel"])
        await expectPressableTarget(button(window, label), 24);
      const last = window.locator("form p").last();
      await last.evaluate((element) =>
        element.scrollIntoView({ block: "nearest" }),
      );
      await expect(last).toBeInViewport();
    });
  });

test("Settings stays as it was while the server offers no list", async ({
  page,
}) => {
  await people(page, three(), { listed: false });
  let read = false;
  page.on("request", (request) => {
    read ||= request.url().includes("/api/v1/people");
  });
  await page.route("**/api/v1/auth/setup-status", (route) =>
    route.fulfill({ json: { needs_setup: false, sign_on_only: false } }),
  );
  await page.goto(PEOPLE);
  await expect(
    page.getByRole("heading", { name: "People and seats" }),
  ).toBeVisible();
  await expect(page.getByLabel("Their email address")).toBeVisible();
  await expect(names(page)).toHaveCount(0);
  expect(read).toBe(false);
});

test("says the page is not available once the server stops listing", async ({
  page,
}) => {
  const state = await people(page, three());
  await openPeople(page);
  // The role ended, and this browser does not know it yet.
  state.listed = false;
  await pressControl(page, button(page, "Details: Blake Rivers"));
  const settings = page.getByRole("dialog", { name: "Settings", exact: true });
  await expect(settings.getByRole("status")).toHaveText(
    "This page is not available to you. Ask an administrator.",
  );
  await expect(page.getByRole("dialog")).toHaveCount(1);
  await expect(page.getByLabel("Their email address")).toHaveCount(0);
  await expect(names(page)).toHaveCount(0);
  await expect(button(settings, "People")).toHaveCount(0);
  await expect(button(settings, "People and seats")).toHaveCount(0);
  await expect(settings.locator("[aria-current=page]")).toHaveCount(0);
  await expect(
    settings.getByRole("heading", { name: "People", exact: true }),
  ).toBeFocused();
});

import { expect, test, type Page } from "@playwright/test";

import {
  adminService,
  connection,
  withdrawn,
} from "../fixtures/connection-rows";

import { connections, CONNECTIONS } from "./utils/connections";
import {
  expectLowRow,
  lowRow,
  pictureLetters,
  settled,
  sideways,
  SIZES,
} from "./utils/low-rows";
import { expectPressableTarget, pressControl } from "./utils/pressable-target";
import { expectUncoveredFocus } from "./utils/uncovered-focus";
import { expectWholeTitle } from "./utils/whole-title";

test.use({ timezoneId: "UTC" });

const LONG = "Invoices of the workshop, the warehouse and the office together";
const LONGER =
  "Meetings of the workshop, the warehouse and the office together";
const WITHDRAWN = "sample-board";
const pay = () =>
  adminService("sample-pay", 1, { company: connection({ method: "key" }) });

function services() {
  const mail = adminService("sample-mail", 5, {
    name: LONG,
    unverified: true,
    status: "being-set-up",
  });
  mail.setup!.state = "refused";
  const crm = adminService("sample-crm", 0, { status: "being-set-up" });
  crm.setup!.state = "needed";
  return [
    mail,
    crm,
    adminService("sample-calendar", 3),
    adminService("sample-notes", 2, { status: "off" }),
    pay(),
    withdrawn(WITHDRAWN, 2),
  ];
}

async function open(page: Page, zh = false) {
  await page.goto(CONNECTIONS);
  const name = zh ? "服务" : "Services";
  const entry = page.getByRole("button", { name, exact: true });
  await entry.scrollIntoViewIfNeeded();
  await pressControl(page, entry);
  const list = page.getByRole("dialog", { name, exact: true });
  await expect(list.getByRole("switch").first()).toBeVisible();
  await settled(list);
  return list;
}

for (const [width, height] of SIZES)
  for (const zh of [false, true])
    test(`@workspace-smoke services stand in low rows at ${width} px, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      test.skip(isMobile !== width < 768, "The other kind of screen");
      await page.setViewportSize({ width, height });
      await connections(page, services(), { zh });
      const list = await open(page, zh);
      const names = [
        LONG,
        "Sample CRM",
        "Sample Calendar",
        "Sample Notes",
        "Sample Pay",
        WITHDRAWN,
      ];
      await expect(lowRow(list, page, "Sample Pay")).toContainText(
        zh ? "仅适用于公司 · 已连接" : "For the company only · connected",
      );
      const touch = await page.evaluate(
        () => innerWidth < 768 || matchMedia("(pointer: coarse)").matches,
      );
      for (const large of [false, true]) {
        if (large)
          await page.addStyleTag({
            content: "html{font-size:200%!important}",
          });
        for (const name of names)
          await expectLowRow(lowRow(list, page, name), touch);
        expect(await sideways(list)).toBeLessThanOrEqual(1);
      }
    });

test("@workspace-smoke large text leaves a low row its picture and gaps", async ({
  page,
  isMobile,
}) => {
  test.skip(!isMobile, "A phone's screen");
  await page.setViewportSize({ width: 320, height: 568 });
  // Without a picture or a sign of its own the tile holds a letter.
  await connections(page, [
    adminService("sample-mail", 5, { picture: null, glyph: null }),
  ]);
  const list = await open(page);
  const row = lowRow(list, page, "Sample Mail");
  const usual = await pictureLetters(row);
  await page.addStyleTag({ content: "html{font-size:200%!important}" });
  expect(await pictureLetters(row)).toEqual({
    ...usual,
    lines: 1,
    inside: true,
  });
  const sizes = await row.evaluate((row) => {
    const [picture, words, control] = [...row.firstElementChild!.children].map(
      (part) => part.getBoundingClientRect(),
    );
    const tile = row
      .querySelector("[data-theme-part='tile']")!
      .getBoundingClientRect();
    return [
      tile.width,
      tile.height,
      words!.left - picture!.right,
      control!.left - words!.right,
    ].map(Math.round);
  });
  expect(sizes).toEqual([36, 36, 12, 12]);
});

test("@workspace-smoke all services are seen at once on a phone", async ({
  page,
  isMobile,
}) => {
  test.skip(!isMobile, "A phone's screen");
  const seven = [
    "sample-mail",
    "sample-calendar",
    "sample-crm",
    "sample-notes",
    "sample-board",
    "sample-desk",
    "sample-pay",
  ];
  await page.setViewportSize({ width: 360, height: 720 });
  await connections(
    page,
    seven.map((id, index) => adminService(id, index)),
  );
  const list = await open(page);
  await expect(list.getByRole("switch")).toHaveCount(seven.length);
  for (const control of await list.getByRole("switch").all())
    await expect(control).toBeInViewport({ ratio: 1 });
});

test("@workspace-smoke the keyboard reaches each link and switch, and the question and back", async ({
  page,
}) => {
  const state = await connections(page, [
    adminService("sample-calendar", 3),
    adminService("sample-mail", 5),
  ]);
  const list = await open(page);
  const change = list.getByRole("button", {
    name: "Change setup: Sample Calendar",
    exact: true,
  });
  const flip = list.getByRole("switch", {
    name: "Switch Sample Calendar on for the company",
  });
  const next = list.getByRole("button", {
    name: "Change setup: Sample Mail",
    exact: true,
  });
  await change.focus();
  await page.keyboard.press("Tab");
  await expect(flip).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(next).toBeFocused();
  await flip.focus();
  await page.keyboard.press("Space");
  const question = page.getByRole("dialog", {
    name: "Switch Sample Calendar off?",
  });
  await expect(question.getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(question).toHaveCount(0);
  await expect(flip).toBeFocused();
  await expect(flip).toHaveAttribute("aria-checked", "true");
  expect(state.calls).toEqual([]);

  state.onChange = async (route) => {
    await route.fulfill({ status: 500, json: {} });
    return true;
  };
  await page.keyboard.press("Space");
  await expect(question.getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(
    lowRow(list, page, "Sample Calendar").getByRole("alert"),
  ).toHaveText("That did not work, and nothing was changed. Try again.");
  await expect(question).toHaveCount(0);
  await expect(flip).toBeFocused();
  await expect(flip).toHaveAttribute("aria-checked", "true");
});

test("@workspace-smoke nothing moves under the pressed switch of a service", async ({
  page,
}) => {
  await connections(page, [adminService("sample-notes", 2), pay()]);
  const list = await open(page);
  const flip = list.getByRole("switch", {
    name: "Switch Sample Notes on for the company",
  });
  const before = await flip.boundingBox();
  await pressControl(page, flip);
  const question = page.getByRole("dialog", {
    name: "Switch Sample Notes off?",
  });
  await pressControl(
    page,
    question.getByRole("button", { name: "Switch off" }),
  );
  await expect(question).toHaveCount(0);
  await expect(lowRow(list, page, "Sample Notes")).toContainText(
    "Switched off · 2 kept",
  );
  await expect(flip).toBeFocused();
  expect(await flip.boundingBox()).toEqual(before);
  await pressControl(page, flip);
  await expect(flip).toHaveAttribute("aria-checked", "true");
  await expect(question).toHaveCount(0);
  await expect(flip).toBeFocused();
  expect(await flip.boundingBox()).toEqual(before);
});

test("@workspace-smoke a refusal to switch on leaves the focus on the switch", async ({
  page,
}) => {
  const state = await connections(page, [
    adminService("sample-notes", 2, { status: "off" }),
  ]);
  let refuse!: () => void;
  const held = new Promise<void>((resolve) => (refuse = resolve));
  state.onChange = async (route) => {
    await held;
    await route.fulfill({ status: 500, json: {} });
    return true;
  };
  const list = await open(page);
  const flip = list.getByRole("switch");
  await pressControl(page, flip);
  // A second press while the first is under way does nothing.
  await expect(flip).toHaveAttribute("aria-disabled", "true");
  await expect(flip).toBeFocused();
  await pressControl(page, flip);
  refuse();
  await expect(
    lowRow(list, page, "Sample Notes").getByRole("alert"),
  ).toHaveText("That did not work, and nothing was changed. Try again.");
  await expect(flip).toBeFocused();
  await expect(flip).toHaveAttribute("aria-checked", "false");
  expect(state.calls).toHaveLength(1);
});

test("@workspace-smoke a role lost at the switch closes the list and stays in Settings", async ({
  page,
}) => {
  const state = await connections(page, [adminService("sample-notes", 2)]);
  const list = await open(page);
  state.onChange = async (route) => {
    state.view = { ...state.view, administrator: false };
    await route.fulfill({
      status: 403,
      json: { detail: { reason: "not-administrator" } },
    });
    return true;
  };
  await pressControl(page, list.getByRole("switch"));
  await pressControl(
    page,
    page
      .getByRole("dialog", { name: "Switch Sample Notes off?" })
      .getByRole("button", { name: "Switch off" }),
  );
  await expect(page.getByRole("switch")).toHaveCount(0);
  await expect(list).toHaveCount(0);
  await expect(
    // On a phone the window has the name of the page it shows.
    page.getByRole("dialog", { name: /^(Settings|Connections)$/ }),
  ).toBeVisible();
  await expect(page).toHaveURL(/settings=connections/);
});

for (const [width, height] of [
  [320, 568],
  [1280, 800],
] as const)
  test(`@workspace-smoke the question and the set-up fit large text at ${width} px`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile !== width < 768, "The other kind of screen");
    await page.setViewportSize({ width, height });
    const both = `${LONG} and ${LONGER}`;
    await connections(page, [
      adminService("sample-mail", 5, { name: LONG, shared: undefined }),
      adminService("sample-calendar", 3, { name: LONGER, shared: undefined }),
    ]);
    const list = await open(page);
    await page.addStyleTag({ content: "html{font-size:200%!important}" });
    const size = width < 768 ? 44 : 36;
    const row = lowRow(list, page, LONG);
    const flip = row.getByRole("switch");
    await flip.scrollIntoViewIfNeeded();
    await pressControl(page, flip);
    const question = page.getByRole("dialog", { name: `Switch ${LONG} off?` });
    await expect(question).toContainText("all 5 connections to it");
    await settled(question);
    await expectUncoveredFocus(question);
    await expectWholeTitle(question);
    for (const act of ["Cancel", "Switch off"])
      await expectPressableTarget(
        question.getByRole("button", { name: act }),
        size,
      );
    expect(await sideways(question)).toBeLessThanOrEqual(1);
    await question.getByRole("button", { name: "Cancel" }).press("Enter");
    await expect(question).toHaveCount(0);
    const change = row.getByRole("button", { name: /^Change setup/ });
    await change.scrollIntoViewIfNeeded();
    await pressControl(page, change);
    const setup = page.getByRole("dialog", { name: `Set up ${both}` });
    await expect(setup).toContainText("Switched on by you on Dec 3, 2026.");
    await settled(setup);
    await expectWholeTitle(setup);
    // The text names the other service too.
    const shares = setup.getByText(`Shares its setup with ${LONGER}.`);
    await shares.scrollIntoViewIfNeeded();
    await expect(shares).toBeInViewport();
    expect(
      await shares.evaluate((text) => text.scrollHeight - text.clientHeight),
    ).toBeLessThanOrEqual(1);
    await expectUncoveredFocus(setup);
    await expectPressableTarget(
      setup.getByRole("button", { name: "Save" }),
      size,
    );
    expect(await sideways(setup)).toBeLessThanOrEqual(1);
    await setup.getByRole("button", { name: "Remove setup" }).press("Enter");
    const removal = page.getByRole("dialog", {
      name: `Remove the setup of ${both}?`,
    });
    await expect(removal).toBeVisible();
    await settled(removal);
    await expectUncoveredFocus(removal);
    await expectWholeTitle(removal);
    expect(await sideways(removal)).toBeLessThanOrEqual(1);
  });

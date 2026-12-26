import { expect, test, type Page } from "@playwright/test";

import { enUS } from "../../src/core/i18n/locales/en-US";

import { mockLangGraphAPI } from "./utils/mock-api";
import {
  openSettingsFromMenu,
  openSettingsSection,
  threeSizes,
} from "./utils/settings-menu";

const files = /\/workspace\/files$/;
const buttons = [
  {
    section: enUS.settings.sections.customAgents,
    id: "customAgents",
    role: "link",
    name: enUS.settings.customAgents.open,
    address: /\/workspace\/agents$/,
  },
  {
    section: enUS.settings.sections.skills,
    id: "skills",
    role: "button",
    name: enUS.settings.skills.createSkill,
    address: /\/workspace\/chats\/new\?mode=skill$/,
  },
] as const;
type Destination = (typeof buttons)[number];
const newChat = { address: /\/workspace\/chats\/new$/ };
const planning = {
  thread_id: "planning",
  title: "Planning notes",
  messages: [],
};

const settings = (page: Page) =>
  page.getByRole("dialog", { name: "Settings", exact: true });
const steps = (page: Page) => page.evaluate(() => history.length);

async function openFiles(page: Page, query = "") {
  const hydrated = page.waitForResponse(
    (response) => new URL(response.url()).pathname === "/api/features",
  );
  await page.goto("/workspace/files" + query);
  await hydrated;
}

async function fromPalette(page: Page) {
  await page.keyboard.press("ControlOrMeta+k");
  await page.getByRole("option", { name: /^Settings/ }).click();
  // It opens at Appearance, which a phone reaches one step below the list.
  if (page.viewportSize()!.width < 768)
    await page.getByRole("button", { name: "Back to Settings" }).click();
  await expect(settings(page)).toBeVisible();
}

const control = (page: Page, to: Destination) =>
  page.getByRole("dialog").getByRole(to.role, { name: to.name, exact: true });

async function expectArrived(page: Page, to: { address: RegExp }) {
  await expect(page).toHaveURL(to.address);
  await expect(page.getByRole("dialog")).toHaveCount(0);
}

/** Back is one step to Files without Settings, Forward returns to it. */
async function expectOneStepFromFiles(
  page: Page,
  to: { address: RegExp },
  before: number,
) {
  await expectArrived(page, to);
  expect(await steps(page)).toBe(before + 1);
  await page.goBack();
  await expect(page).toHaveURL(files);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.goForward();
  await expectArrived(page, to);
  await page.goBack();
  await expect(page).toHaveURL(files);
}

for (const [width, height] of threeSizes) {
  const phone = width < 768;
  const tag = phone ? " @phone" : "";

  test.describe(`leaving Settings at ${width}px`, () => {
    test.beforeEach(async ({ page, isMobile }) => {
      test.skip(phone !== !!isMobile, "A phone size runs on the phones");
      mockLangGraphAPI(page, {
        threads: [],
        features: { technicalScreens: true },
      });
      await page.setViewportSize({ width, height });
    });

    test(`Ctrl+, over a rename keeps the typed name`, async ({ page }) => {
      // A phone's Settings has a step of its own, which holds no dialog open.
      test.skip(phone, "The keys of a wide window");
      mockLangGraphAPI(page, { threads: [planning] });
      await page.goto("/workspace/chats");
      await page
        .getByRole("button", { name: `More for ${planning.title}` })
        .click();
      await page
        .getByRole("dialog", { name: planning.title })
        .getByRole("button", { name: "Rename", exact: true })
        .click();
      const rename = page.getByRole("dialog", { name: "Rename this chat" });
      const name = rename.getByRole("textbox", { name: "Name" });
      await name.fill("Half a new name");
      await rename.getByRole("button", { name: "Cancel" }).focus();
      await page.keyboard.press("ControlOrMeta+,");
      const appearance = page.getByRole("radio", { name: "Dark" });
      await expect(appearance).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(appearance).toHaveCount(0);
      await expect(settings(page)).toHaveCount(0);
      await expect(name).toHaveValue("Half a new name");
    });

    test(`Settings from the palette returns the focus${tag}`, async ({
      page,
    }) => {
      mockLangGraphAPI(page, { threads: [planning] });
      await page.goto("/workspace/chats");
      const more = page.getByRole("button", {
        name: `More for ${planning.title}`,
      });
      await more.focus();
      await fromPalette(page);
      await page.keyboard.press("Escape");
      await expect(page.getByRole("dialog")).toHaveCount(0);
      await expect(more).toBeFocused();
    });

    test(`New chat from the palette and its shortcut arrive${tag}`, async ({
      page,
    }) => {
      await openFiles(page);
      const before = await steps(page);
      await page.keyboard.press("ControlOrMeta+k");
      await page.getByRole("option", { name: /^New chat/ }).click();
      await expectOneStepFromFiles(page, newChat, before);

      await page.keyboard.press("ControlOrMeta+Shift+n");
      await expectOneStepFromFiles(page, newChat, before);
    });

    test(`New chat from the palette leaves Settings${tag}`, async ({
      page,
    }) => {
      await openFiles(page);
      const before = await steps(page);
      await openSettingsFromMenu(page);
      await page.keyboard.press("ControlOrMeta+k");
      await page.getByRole("option", { name: /^New chat/ }).click();
      await expectOneStepFromFiles(page, newChat, before);
    });

    test(`the New chat shortcut keeps a dialog's draft`, async ({ page }) => {
      test.skip(
        width < 1024,
        "Only a wide window keeps the list beside the page",
      );
      mockLangGraphAPI(page, { threads: [planning] });
      await openFiles(page);
      await page
        .locator("[data-sidebar='menu-action']")
        .filter({ hasText: "More" })
        .click({ force: true });
      await page.getByRole("menuitem", { name: "Rename" }).click();
      const rename = page.getByRole("dialog").filter({
        has: page.getByRole("button", { name: "Save" }),
      });
      await rename.getByRole("textbox").fill("Half a new name");
      await rename.getByRole("button", { name: "Cancel" }).focus();
      await page.keyboard.press("ControlOrMeta+Shift+n");
      await expect(page).toHaveURL(newChat.address);
      await expect(rename.getByRole("textbox")).toHaveValue("Half a new name");
    });

    for (const to of buttons) {
      test(`${to.name}: from the menu and the command palette${tag}`, async ({
        page,
      }) => {
        await openFiles(page);
        const before = await steps(page);
        await openSettingsFromMenu(page);
        await openSettingsSection(page, to.section);
        await control(page, to).click();
        await expectOneStepFromFiles(page, to, before);

        await fromPalette(page);
        await openSettingsSection(page, to.section);
        // Two presses before the window has gone.
        await control(page, to).evaluate((element: HTMLElement) => {
          element.click();
          element.click();
        });
        await expectOneStepFromFiles(page, to, before);
      });

      test(`${to.name}: from an address${tag}`, async ({ page }) => {
        await openFiles(page, `?settings=${to.id}`);
        const before = await steps(page);
        await control(page, to).click();
        await expectOneStepFromFiles(page, to, before);
        if (!phone) return;
        // A section opened inside a window that an address opened.
        await openFiles(page, "?settings=list");
        const listed = await steps(page);
        await openSettingsSection(page, to.section);
        await control(page, to).click();
        await expectOneStepFromFiles(page, to, listed);
      });
    }

    test(`the cross, Escape and Back stay on the page${tag}`, async ({
      page,
    }) => {
      await openFiles(page);
      for (const close of [
        () => page.getByRole("button", { name: "Close", exact: true }).click(),
        async () => {
          await page.keyboard.press("Escape");
          // On a phone the first one leaves the section.
          if (phone) await page.keyboard.press("Escape");
        },
        async () => {
          await page.goBack();
          if (phone) await page.goBack();
        },
      ]) {
        await openSettingsFromMenu(page);
        await openSettingsSection(page, buttons[0].section);
        await expect(control(page, buttons[0])).toBeVisible();
        await close();
        await expect(page.getByRole("dialog")).toHaveCount(0);
        await expect(page).toHaveURL(files);
      }
    });
  });
}

test("Open custom agents opens in a new tab and leaves Settings open", async ({
  page,
  context,
  isMobile,
}) => {
  test.skip(isMobile, "A pointer with a middle button and modifier keys");
  mockLangGraphAPI(page, {
    threads: [],
    features: { technicalScreens: true },
  });
  await openFiles(page);
  await openSettingsFromMenu(page);
  await openSettingsSection(page, buttons[0].section);
  const link = control(page, buttons[0]);
  for (const press of [
    { modifiers: ["ControlOrMeta" as const] },
    { button: "middle" as const },
  ]) {
    const opened = context.waitForEvent("page");
    await link.click(press);
    const tab = await opened;
    await tab.waitForURL(buttons[0].address);
    await tab.close();
    await expect(settings(page)).toBeVisible();
    await expect(page).toHaveURL(/files\?settings=customAgents$/);
  }
});

test("a dialog opened from the palette keeps the focus through a second press @phone", async ({
  page,
  hasTouch,
}) => {
  mockLangGraphAPI(page, { threads: [] });
  await openFiles(page);
  const name = enUS.shortcuts.keyboardShortcuts;
  const shortcuts = page.getByRole("dialog", { name, exact: true });
  for (const touch of hasTouch ? [false, true] : [false]) {
    await page.keyboard.press("ControlOrMeta+k");
    const item = page.getByRole("option", { name: new RegExp(`^${name}`) });
    const at = (await item.boundingBox())!;
    const x = at.x + at.width / 2;
    const y = at.y + at.height / 2;
    if (touch) await page.touchscreen.tap(x, y);
    else await page.mouse.click(x, y);
    await expect(page.getByRole("dialog")).toHaveCount(1);
    const holdsFocus = () =>
      shortcuts.evaluate((dialog) => dialog.contains(document.activeElement));
    await expect.poll(holdsFocus).toBe(true);
    if (touch) await page.touchscreen.tap(x, y);
    else {
      await page.mouse.down({ clickCount: 2 });
      await page.mouse.up({ clickCount: 2 });
    }
    await expect.poll(holdsFocus).toBe(true);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
  }
});

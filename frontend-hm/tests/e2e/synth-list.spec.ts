import { expect, test, type Locator, type Page } from "@playwright/test";

import { expectPressableTarget } from "./utils/pressable-target";
import {
  firstSynth,
  lastSynth,
  longPersonAddress,
  longSynthName,
  privateSynth,
  settleSynthListAccount,
  setupSynthList,
  unfinishedName,
} from "./utils/synth-list";

const synths = "/workspace/synths";
const bar = (page: Page) =>
  page.locator("header").filter({
    has: page.locator("[data-sidebar=trigger]"),
  });

async function focus(control: Locator) {
  await control.evaluate((element: HTMLElement) =>
    element.focus({ preventScroll: true }),
  );
  await expect(control).toBeFocused();
}

async function press(page: Page, control: Locator, touch: boolean) {
  await expect(control).toBeVisible();
  await expect
    .poll(() =>
      control.evaluate(async (element) => {
        const rect = () => {
          const { x, y, width, height } = element.getBoundingClientRect();
          return [x, y, width, height].join(",");
        };
        const initial = rect();
        for (let frame = 0; frame < 15; frame += 1) {
          await new Promise(requestAnimationFrame);
          if (rect() !== initial) return false;
        }
        const { x, y, width, height } = element.getBoundingClientRect();
        return element.contains(
          document.elementFromPoint(x + width / 2, y + height / 2),
        );
      }),
    )
    .toBe(true);
  const position = await control.evaluate((element) => {
    const rect = element.getBoundingClientRect();
    const x = rect.x + rect.width / 2;
    const y = rect.y + rect.height / 2;
    return { x, y, hit: element.contains(document.elementFromPoint(x, y)) };
  });
  expect(position.hit).toBe(true);
  if (touch) await page.touchscreen.tap(position.x, position.y);
  else await page.mouse.click(position.x, position.y);
}

test("workspace titles and long synth cards fit the frame @phone @workspace-smoke", async ({
  page,
  hasTouch,
}) => {
  await setupSynthList(page, "large");
  for (const width of [320, 360, 375, 768, 1280]) {
    await page.setViewportSize({ width, height: width < 768 ? 640 : 800 });
    await page.goto(synths);
    const card = page.getByRole("link", { name: longSynthName, exact: true });
    const contact = page.getByText(`Owner: ${longPersonAddress}`, {
      exact: true,
    });
    await expect(card).toBeVisible();
    await expect(contact).toBeVisible();
    await expect(
      bar(page).getByRole("heading", { name: "Synths", exact: true }),
    ).toBeVisible();
    await expect(bar(page).getByRole("link")).toHaveCount(0);
    await expect(
      page.getByRole("heading", { name: "Synths", exact: true }),
    ).toHaveCount(1);
    await expect
      .poll(async () => (await bar(page).boundingBox())?.height)
      .toBe(56);
    for (const item of [card, contact]) {
      expect(
        await item.evaluate((element) => {
          const range = document.createRange();
          range.selectNodeContents(element);
          const rect = range.getBoundingClientRect();
          return rect.width > 0 && rect.left >= 0 && rect.right <= innerWidth;
        }),
      ).toBe(true);
    }
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBe(width);
    const cardHeight = (await card.boundingBox())!.height;
    expect(cardHeight).toBeGreaterThanOrEqual(64);
    await expect(card.locator("a, button, input")).toHaveCount(0);
    if (hasTouch) {
      await expectPressableTarget(card, 44);
      await expectPressableTarget(
        page.getByRole("button", { name: "New synth" }),
        44,
      );
      await expectPressableTarget(
        page.getByRole("button", { name: "Share several" }),
        44,
      );
    }
  }
  for (const [path, title] of [
    ["/workspace/attention", "Attention"],
    ["/workspace/chats", "Chats"],
    ["/workspace/files", "Files"],
    ["/workspace/scheduled-tasks", "Scheduled tasks"],
    ["/workspace/spaces", "Spaces"],
    ["/workspace/agents", "Custom agents"],
  ]) {
    await page.goto(path!);
    const header = bar(page);
    await expect(header.getByText(title!, { exact: true })).toBeVisible();
    if (path === "/workspace/chats") {
      await expect(header.getByRole("link")).toHaveCount(1);
      await expect(
        header.getByRole("link", { name: "New chat", exact: true }),
      ).toHaveAttribute("href", "/workspace/chats/new");
    } else {
      await expect(header.getByRole("link")).toHaveCount(0);
    }
    await expect
      .poll(async () => (await header.boundingBox())?.height)
      .toBe(56);
  }
});

test("the whole synth card is one link and its mark is a rounded square @phone", async ({
  page,
  hasTouch,
}) => {
  const { id } = await setupSynthList(page);
  await page.goto(synths);
  const card = page.getByRole("link", { name: firstSynth, exact: true });
  await expect(card).toBeVisible();
  await expect(card.locator("a, button, input")).toHaveCount(0);
  const avatar = card.locator('[role="img"]');
  await expect(avatar).toHaveClass(/rounded-xl/);
  await expect(avatar).toHaveClass(/bg-accent/);
  await expect(avatar).not.toHaveText("AI");
  await press(page, card, hasTouch);
  await expect(page).toHaveURL(new RegExp(`instance=${id}`));
});

test("the list's cards share one accent mark across both themes @phone", async ({
  page,
}) => {
  await setupSynthList(page);
  await page.addInitScript(() => {
    if (!localStorage.getItem("theme")) localStorage.setItem("theme", "light");
  });
  await page.goto(synths);
  for (const theme of ["light", "dark"]) {
    if (theme === "dark") {
      await page.evaluate(() => localStorage.setItem("theme", "dark"));
      await page.reload();
    }
    await expect(page.locator("html")).toContainClass(theme);
    const marks = page.locator('main a[href*="instance="] [role="img"]');
    await expect(marks).toHaveCount(6);
    const appearance = await marks.evaluateAll((elements) =>
      elements.map((element) => {
        const { backgroundColor, borderRadius, color } =
          getComputedStyle(element);
        return {
          backgroundColor,
          borderRadius,
          color,
          badge: element.textContent?.trim() === "AI",
        };
      }),
    );
    expect(
      appearance.every(
        (mark) =>
          mark.backgroundColor === appearance[0]?.backgroundColor &&
          mark.color === appearance[0]?.color &&
          mark.borderRadius === appearance[0]?.borderRadius &&
          !mark.badge,
      ),
    ).toBe(true);
  }
});

test("the ordinary list can be read and opened with the keyboard @phone", async ({
  page,
}) => {
  await setupSynthList(page);
  await page.goto(synths);
  await focus(page.getByRole("button", { name: "New synth" }));
  await page.keyboard.press("Tab");
  await expect(
    page.getByRole("button", { name: "Share several" }),
  ).toBeFocused();
  for (const name of [
    firstSynth,
    privateSynth,
    lastSynth,
    "Archive reader",
    "Delivery summary",
    "Returns desk",
  ]) {
    await page.keyboard.press("Tab");
    await expect(page.getByRole("link", { name, exact: true })).toBeFocused();
  }
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/instance=22222222222222222222222222222222/);
});

test("sharing mode uses entire cards and returns focus after cancelling @phone @workspace-smoke", async ({
  page,
  hasTouch,
}) => {
  await setupSynthList(page);
  await page.goto(synths);
  const start = page.getByRole("button", { name: "Share several" });
  await expect(page.getByRole("checkbox")).toHaveCount(0);
  await focus(start);
  await page.keyboard.press("Enter");
  const title = page.getByRole("heading", {
    name: "Choose the synths to share",
  });
  const share = page.getByRole("button", { name: "Share", exact: true });
  const cancel = page.getByRole("button", { name: "Cancel", exact: true });
  const first = page.getByRole("checkbox", { name: firstSynth, exact: true });
  const last = page.getByRole("checkbox", { name: lastSynth, exact: true });
  await expect(title).toBeFocused();
  await expect(
    page.getByText(
      "You add or remove people for all the synths you tick, in one step.",
    ),
  ).toBeVisible();
  await expect(
    page.getByText("A private synth cannot be shared."),
  ).toBeVisible();
  await expect(page.getByRole("checkbox", { name: privateSynth })).toHaveCount(
    0,
  );
  await expect(page.getByRole("link", { name: privateSynth })).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Shared with me" }),
  ).toHaveCount(0);
  await expect(page.getByRole("button", { name: "New synth" })).toHaveCount(0);
  await expect(share).toBeInViewport();
  const initialButton = await share.boundingBox();
  await focus(share);
  await page.keyboard.press("Enter");
  await expect(page.locator("footer").getByRole("alert")).toHaveText(
    "Tick at least one synth first.",
  );
  expect(await share.boundingBox()).toEqual(initialButton);
  await expect(first).toBeFocused();
  await page.keyboard.press("Space");
  await expect(first).toBeChecked();
  await page.keyboard.press("Tab");
  await expect(last).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(last).toBeChecked();
  await expect(page.getByText("2 selected")).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(cancel).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(share).toBeFocused();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", { name: "Share 2 synths" });
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(page.getByText("2 selected")).toBeVisible();
  await expect(share).toBeFocused();
  await press(page, first.locator(".."), hasTouch);
  await expect(first).not.toBeChecked();
  await expect(page.getByText("1 selected")).toBeVisible();
  await focus(cancel);
  await page.keyboard.press("Enter");
  await expect(start).toBeFocused();
  await expect(page.getByRole("checkbox")).toHaveCount(0);
});

for (const width of [360, 640]) {
  test(`the selection bar stays visible while cards scroll at ${width} @phone`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 400 });
    await setupSynthList(page, "limit");
    await page.goto(synths);
    const start = page.getByRole("button", { name: "Share several" });
    await start.evaluate((element) =>
      element.scrollIntoView({ block: "center" }),
    );
    await focus(start);
    await page.keyboard.press("Enter");
    const share = page.getByRole("button", { name: "Share", exact: true });
    await expect(share).toBeInViewport();
    const before = await share.boundingBox();
    const card = page.getByRole("checkbox", { name: lastSynth, exact: true });
    await card.evaluate((element) => element.scrollIntoView({ block: "end" }));
    await expect(card).toBeInViewport();
    await expect(share).toBeInViewport();
    expect(await share.boundingBox()).toEqual(before);
  });
}

test("at the synth limit the disabled-looking action stays described and focusable @phone", async ({
  page,
}) => {
  await setupSynthList(page, "limit");
  await page.goto(synths);
  const create = page.getByRole("button", { name: "New synth" });
  await expect(create).toHaveAttribute("aria-disabled", "true");
  await expect(create).toHaveAccessibleDescription(/You own 5 synths/);
  const share = page.getByRole("button", { name: "Share several" });
  await focus(share);
  await page.keyboard.press("Shift+Tab");
  await expect(create).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.keyboard.press("Tab");
  await expect(share).toBeFocused();
});

test("loading and failed lists keep their own states and retry @phone", async ({
  page,
}) => {
  const { release } = await setupSynthList(page, "loading");
  await page.goto(synths);
  const loading = page.getByRole("region", { name: "Loading your synths" });
  await expect(
    loading.getByRole("region", { name: "Mine" }).locator(".bg-card"),
  ).toHaveCount(2);
  await expect(
    loading.getByRole("region", { name: "Shared with me" }).locator(".bg-card"),
  ).toHaveCount(1);
  release();
  await expect(
    page.getByRole("link", { name: firstSynth, exact: true }),
  ).toBeVisible();

  for (const mode of ["failure", "partial"] as const) {
    const { recover } = await setupSynthList(page, mode);
    await page.goto(synths);
    const failure = page
      .getByRole("alert")
      .filter({ hasText: "Your synths could not be loaded." });
    await expect(failure).toBeVisible();
    if (mode === "failure")
      await expect(
        page.getByRole("heading", { name: "Shared with me" }),
      ).toHaveCount(0);
    else {
      await expect(
        page.getByRole("region", { name: "Mine" }).getByRole("alert"),
      ).toBeVisible();
      await expect(
        page.getByRole("link", { name: "Archive reader" }),
      ).toBeVisible();
    }
    recover();
    await failure.getByRole("button", { name: "Try again" }).click();
    await expect(
      page.getByRole("link", { name: firstSynth, exact: true }),
    ).toBeVisible();
  }
});

test("the deleted synth notice receives focus and unfinished work keeps its actions @phone", async ({
  page,
}) => {
  await setupSynthList(page, "unfinished");
  await page.goto(`${synths}?deleted=Old%20catalogue&clearing=1`);
  const notice = page
    .getByRole("status")
    .filter({ hasText: "Old catalogue was deleted." });
  await expect(notice).toBeFocused();
  await expect(notice).toContainText("Its files are still being cleared");
  await expect(
    page.getByRole("heading", { name: "Not finished" }),
  ).toBeVisible();
  await expect(
    page.getByText(`Setting up ${unfinishedName} did not finish.`),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Finish setting up" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Remove", exact: true }),
  ).toBeVisible();
});

for (const role of ["user", "admin"] as const) {
  for (const [mode, sentence] of [
    ["unavailable", "Synths are not available right now."],
    ["unoffered", "Synths are not offered here."],
    [
      "held",
      role === "admin"
        ? "Synths are paused by Example Provider."
        : "Synths are paused.",
    ],
  ] as const) {
    test(`${mode} synths remain reachable from the menu for a ${role} @phone`, async ({
      page,
      hasTouch,
      isMobile,
    }) => {
      const { id } = await setupSynthList(page, mode, role);
      await page.goto("/workspace/chats");
      await expect(
        page
          .locator("#workspace-content")
          .getByRole("link", { name: /Guide discussion/ }),
      ).toBeVisible();
      await settleSynthListAccount(page);
      if (isMobile) {
        const toggle = page.getByRole("button", {
          name: "Open the menu",
          exact: true,
        });
        await focus(toggle);
        await page.keyboard.press("Enter");
        await expect(page.getByRole("dialog", { name: "Menu" })).toBeVisible();
      }
      const sidebar = isMobile
        ? page.getByRole("dialog", { name: "Menu" })
        : page.locator('[data-sidebar="sidebar"]');
      const menu = sidebar.getByRole("link", { name: "Synths", exact: true });
      await expect(menu).toBeVisible();
      await expect(menu).not.toHaveAttribute("aria-disabled");
      await expect(menu).not.toHaveAttribute("aria-describedby");
      await expect(menu.locator("svg")).toHaveCount(1);
      await press(page, menu, hasTouch);
      await expect(page).toHaveURL(new RegExp(`${synths}$`));
      await expect(page.getByText(sentence, { exact: true })).toBeVisible();
      if (role === "admin") {
        await expect(
          page.getByRole("link", { name: "Example Provider", exact: true }),
        ).toBeVisible();
      } else {
        await expect(page.getByRole("main").last()).not.toContainText(
          /Example Provider|your service provider/,
        );
        await expect(page.getByRole("main").last()).toContainText(
          "Ask an administrator.",
        );
      }
      if (mode === "unavailable") {
        await expect(
          page.getByRole("button", { name: "New synth" }),
        ).toHaveCount(0);
        await expect(page.getByRole("heading", { name: "Mine" })).toHaveCount(
          0,
        );
      } else if (mode === "held") {
        const create = page.getByRole("button", { name: "New synth" });
        await expect(create).toHaveAccessibleDescription(
          new RegExp(sentence.replace(/[.]/g, "\\.")),
        );
        await expect(create).toHaveAttribute("aria-disabled", "true");
        await focus(create);
        await page.keyboard.press("Enter");
        await expect(page.getByRole("dialog")).toHaveCount(0);
        const card = page.getByRole("link", { name: firstSynth, exact: true });
        await card.evaluate((element) =>
          element.scrollIntoView({ block: "center" }),
        );
        await press(page, card, hasTouch);
        await expect(page).toHaveURL(new RegExp(`instance=${id}`));
      } else {
        await expect(
          page.getByRole("link", { name: firstSynth, exact: true }),
        ).toBeVisible();
      }
    });
  }
}

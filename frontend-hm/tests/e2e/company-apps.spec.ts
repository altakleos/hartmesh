import { test, expect, type Locator, type Page } from "@playwright/test";

import { account, companyApps } from "./utils/company-apps";
import {
  expectPressableTarget,
  pressConfirm,
  pressControl,
} from "./utils/pressable-target";

const LIST = "/workspace/chats/new?settings=channels&chat_app=company";
const settings = (page: Page) => page.getByRole("dialog").first();
const flip = (page: Page, name: string) =>
  page.getByRole("switch", { name: `Switch ${name} on for the company` });
const row = (page: Page, name: string) =>
  page
    .getByRole("listitem")
    .filter({ has: page.locator("bdi", { hasText: name }) });
const box = async (control: Locator) => (await control.boundingBox())!;
/** The section that scrolls, and the window around it. */
const sideways = (page: Page) =>
  settings(page).evaluate((dialog) =>
    Math.max(
      document.documentElement.scrollWidth - innerWidth,
      ...[dialog, ...dialog.querySelectorAll("section, ul, li")].map(
        (element) => element.scrollWidth - element.clientWidth,
      ),
    ),
  );

const LONG =
  "Conversations of the workshop, the warehouse and the office together";

for (const width of [320, 360, 768, 1280])
  for (const large of [false, true])
    test(`@workspace-smoke low rows hold their form at ${width} px, large text ${large}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 800 });
      await companyApps(page, {
        apps: [
          { provider: "slack", display_name: LONG, connected_count: 14 },
          {
            provider: "discord",
            display_name: "Discord",
            unverified: true,
            running: false,
            connected_count: 1,
          },
          { provider: "wecom", display_name: "WeCom", configured: false },
          { provider: "qq", display_name: "QQ", withdrawn: true },
        ],
      });
      await page.goto(LIST);
      await expect(row(page, "Telegram")).toBeVisible();
      if (large)
        await page.addStyleTag({ content: "html{font-size:200%!important}" });
      const touch = await page.evaluate(
        () => innerWidth < 768 || matchMedia("(pointer: coarse)").matches,
      );
      // Later rows have a second link, so its place is measured here as well.
      await row(page, LONG).evaluate((item) => {
        const link = item.querySelector("bdi ~ button, span > button")!;
        const second = link.cloneNode(true) as HTMLElement;
        second.textContent = "Tell the others about it";
        second.setAttribute("aria-label", "Second link");
        link.after(second);
      });
      for (const name of ["Telegram", LONG, "Discord", "WeCom", "QQ"]) {
        const item = row(page, name);
        const parts = await item.evaluate((element) => {
          const at = (part: Element | null) => {
            if (!part) return null;
            const { left, right, top, bottom } = part.getBoundingClientRect();
            return { left, right, top, bottom, middle: (top + bottom) / 2 };
          };
          const line = element.firstElementChild!;
          const text = line.children[1]!;
          return {
            line: at(text)!,
            name: at(element.querySelector("bdi"))!,
            tile: at(line.querySelector('[data-theme-part="tile"]'))!,
            flip: at(element.querySelector('[role="switch"]')),
            texts: [
              ...text.querySelectorAll("bdi, span > button, div > span"),
              ...element.querySelectorAll(":scope > p"),
            ].map((part) => at(part)!),
            links: [...text.querySelectorAll("button")].map((x) => at(x)!),
            edge: at(element)!,
          };
        });
        expect(Math.abs(parts.tile.middle - parts.line.middle)).toBeLessThan(2);
        if (parts.flip)
          expect(Math.abs(parts.flip.middle - parts.line.middle)).toBeLessThan(
            2,
          );
        for (const part of parts.texts) {
          // Nothing stands under the picture, and nothing is cut off.
          expect(part.left).toBeGreaterThanOrEqual(parts.name.left - 1);
          expect(part.right).toBeLessThanOrEqual(parts.edge.right + 1);
        }
        // Nor inside a box of its own, by an ellipsis or a fixed height.
        const cut = await item.evaluate((element) =>
          [element, ...element.querySelectorAll("*")]
            .filter((part) => {
              const style = getComputedStyle(part);
              return (
                (style.overflowX !== "visible" &&
                  part.scrollWidth > part.clientWidth + 1) ||
                (style.overflowY !== "visible" &&
                  part.scrollHeight > part.clientHeight + 1)
              );
            })
            .map((part) => part.textContent),
        );
        expect(cut).toEqual([]);
        const [first, second] = parts.links;
        if (first && second && second.top >= first.bottom - 1)
          expect(second.left).toBeCloseTo(first.left, 0);
        for (const link of await item.getByRole("button").all())
          await expectPressableTarget(link, touch ? 44 : 24);
        if (parts.flip)
          await expectPressableTarget(
            item.getByRole("switch"),
            touch ? 44 : 36,
          );
      }
      expect(await sideways(page)).toBeLessThanOrEqual(1);
    });

for (const name of ["Telegram", "Slack"])
  test(`@workspace-smoke the keyboard switches ${name} off and on`, async ({
    page,
  }) => {
    const state = await companyApps(page, {
      apps: [{ provider: "slack", display_name: "Slack", connected_count: 4 }],
    });
    await page.goto(LIST);
    const control = flip(page, name);
    await expect(control).toHaveAttribute("aria-checked", "true");
    const link = row(page, name).getByRole("button", {
      name: /^(?:Change setup|Details)/,
    });
    await expect(link).toHaveAccessibleName(
      name === "Slack" ? "Change setup: Slack" : "Details: Telegram",
    );
    await control.focus();
    await page.keyboard.press("Space");
    const question = page.getByRole("dialog", { name: `Switch ${name} off?` });
    await expect(
      question.getByRole("button", { name: "Cancel" }),
    ).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(question).toHaveCount(0);
    await expect(control).toBeFocused();
    await page.keyboard.press("Space");
    await expect(question).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(question).toHaveCount(0);
    await expect(control).toBeFocused();
    expect(state.calls.filter((call) => call.startsWith("PUT"))).toEqual([]);

    state.onSwitch = async (route) => {
      await route.fulfill({ status: 500, json: {} });
      return true;
    };
    await page.keyboard.press("Space");
    await expect(
      question.getByRole("button", { name: "Cancel" }),
    ).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(
      question.getByRole("button", { name: "Switch off" }),
    ).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(row(page, name).getByRole("alert")).toHaveText(
      `${name} could not be switched off. Try again.`,
    );
    await expect(control).toBeFocused();
    await expect(control).toHaveAttribute("aria-checked", "true");

    state.onSwitch = async () => false;
    await page.keyboard.press("Space");
    await expect(
      question.getByRole("button", { name: "Cancel" }),
    ).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await page.keyboard.press("Enter");
    await expect(control).toHaveAttribute("aria-checked", "false");
    await expect(question).toHaveCount(0);
    await expect(control).toBeFocused();
    await page.keyboard.press("Space");
    await expect(control).toHaveAttribute("aria-checked", "true");
    await expect(question).toHaveCount(0);
    await expect(control).toBeFocused();
  });

test("@workspace-smoke nothing moves under a pressed switch", async ({
  page,
}) => {
  const state = await companyApps(page, {
    apps: [
      { provider: "slack", display_name: "Slack", connected_count: 4 },
      { provider: "qq", display_name: "QQ", connected_count: 1 },
    ],
  });
  await page.goto(LIST);
  const control = flip(page, "Slack");
  await expect(control).toBeVisible();
  const before = await box(control);
  await pressControl(page, control);
  const question = page.getByRole("dialog", { name: "Switch Slack off?" });
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  state.onSwitch = async () => {
    await held;
    return false;
  };
  await pressConfirm(
    page,
    question.getByRole("button", { name: "Switch off" }),
  );
  const busy = question.getByRole("button", { name: "Switching off…" });
  await expect(busy).toBeVisible();
  // The outcome is not known, so the question cannot be left either way.
  await page.keyboard.press("Escape");
  await page.goBack();
  await expect(busy).toBeVisible();
  release();
  await expect(question).toHaveCount(0);
  await expect(control).toHaveAttribute("aria-checked", "false");
  await expect(control).toBeFocused();
  // The state is longer now. Where it takes one more line, the switch keeps the
  // middle of its row, and the pressed point is still on it.
  const after = await box(control);
  expect({ ...after, y: 0 }).toEqual({ ...before, y: 0 });
  expect(Math.abs(after.y - before.y)).toBeLessThanOrEqual(
    page.viewportSize()!.width < 400 ? 10 : 0,
  );
  // The dimmed layer of the question fades out over the list.
  await expect
    .poll(() =>
      control.evaluate(
        (element, [x, y]) =>
          element.contains(document.elementFromPoint(x!, y!)),
        [before.x + before.width / 2, before.y + before.height / 2],
      ),
    )
    .toBe(true);
  await pressControl(page, control);
  await expect(control).toHaveAttribute("aria-checked", "true");
  expect(await box(control)).toEqual(before);
});

test("@workspace-smoke the company's pages lead back one step at a time", async ({
  page,
}) => {
  await companyApps(page, {
    apps: [{ provider: "slack", display_name: "Slack", connected_count: 4 }],
  });
  await page.goto("/workspace/chats/new?settings=channels");
  const panel = settings(page);
  await pressControl(
    page,
    panel.getByRole("button", { name: /Apps for the company/ }),
  );
  await pressControl(
    page,
    panel.getByRole("button", { name: "Details: Telegram" }),
  );
  await expect(
    panel.getByRole("heading", { name: "Telegram for the company" }),
  ).toBeFocused();
  await expect(panel.getByText("1 bot for 1 person: 1 working.")).toBeVisible();
  const back = panel.getByRole("button", { name: "Back" });
  await pressControl(page, back);
  await expect(flip(page, "Slack")).toBeVisible();
  await pressControl(page, back);
  await expect(
    panel.getByRole("button", { name: /2 of 2 switched on/ }),
  ).toBeVisible();
  // The address of the page that this list replaced.
  await page.goto(`${LIST}/slack`);
  await expect(flip(page, "Slack")).toBeVisible();
  await pressControl(page, back);
  await expect(
    panel.getByRole("button", { name: /2 of 2 switched on/ }),
  ).toBeVisible();
});

test("@workspace-smoke a person keeps the account of an app that is off", async ({
  page,
}) => {
  const state = await companyApps(page, {
    admin: false,
    apps: [
      { provider: "slack", display_name: "Slack", switched_on: false },
      { provider: "qq", display_name: "QQ", switched_on: false },
    ],
    accounts: [account()],
  });
  // The server of these tests hands every page an administrator until the
  // account is read, and the list starts again with the person's own.
  const read = page.waitForResponse("**/api/v1/auth/me");
  await page.goto("/workspace/chats/new?settings=channels");
  await (await read).finished();
  const panel = settings(page);
  await expect(
    panel.getByRole("button", { name: /Apps for the company/ }),
  ).toHaveCount(0);
  await expect(panel.getByRole("button", { name: /^QQ/ })).toHaveCount(0);
  await pressControl(
    page,
    panel.getByRole("button", { name: /Slack.*Switched off/ }),
  );
  await expect(
    panel.getByText("Slack is switched off for your company."),
  ).toBeVisible();
  await expect(panel.getByRole("button", { name: "Disconnect" })).toBeVisible();
  await expect(
    panel.getByRole("button", { name: /Connect (?:Slack|another)/ }),
  ).toHaveCount(0);
  expect(await sideways(page)).toBeLessThanOrEqual(1);
  // What was asked before the account was read says nothing about this person.
  state.calls.length = 0;
  // Switched on again elsewhere, the page follows by itself.
  state.apps[0]!.switched_on = true;
  await expect(
    panel.getByRole("button", { name: "Connect another account" }),
  ).toBeVisible({ timeout: 10_000 });
  expect(state.calls.some((call) => call.includes("admin"))).toBe(false);
});

test("@workspace-smoke an installation with Telegram alone has the list as well", async ({
  page,
}) => {
  await companyApps(page);
  await page.goto("/workspace/chats/new?settings=channels");
  const panel = settings(page);
  const link = panel.getByRole("button", {
    name: /Apps for the company.*1 of 1 switched on/,
  });
  await link.scrollIntoViewIfNeeded();
  await pressControl(page, link);
  await pressControl(page, flip(page, "Telegram"));
  await pressConfirm(
    page,
    page
      .getByRole("dialog", { name: "Switch Telegram off?" })
      .getByRole("button", { name: "Switch off" }),
  );
  await expect(flip(page, "Telegram")).toHaveAttribute("aria-checked", "false");
  await pressControl(page, panel.getByRole("button", { name: "Back" }));
  const notice = panel.getByTestId("telegram-notice");
  await expect(notice).toContainText(
    "Telegram is switched off for your company.",
  );
  await expect(notice).not.toContainText("Ask");
  await expect(
    panel.getByRole("button", { name: /^Connect(?: Telegram)?$/ }),
  ).toHaveCount(0);
  await pressControl(
    page,
    notice.getByRole("button", { name: "Apps for the company" }),
  );
  await expect(flip(page, "Telegram")).toBeVisible();
});

import { expect, test, type Page } from "@playwright/test";

import { synthDetail } from "../fixtures/synth";

import { expectPressableTarget, pressControl } from "./utils/pressable-target";
import {
  OWN,
  SHARED,
  TELEGRAM_PAGE,
  telegramBot,
  telegramPage,
  telegramRow,
} from "./utils/telegram-page";

const LONG = "Conversations of the workshop, warehouse and office together";
const synths = [
  synthDetail({ id: OWN, name: LONG, owner_id: "default" }),
  synthDetail({
    id: SHARED,
    name: "Ada",
    access: "shared",
    owner_id: "colleague",
  }),
];
const settings = (page: Page) => page.getByRole("dialog").first();
const sideways = (page: Page) =>
  settings(page).evaluate((dialog) =>
    Math.max(
      document.documentElement.scrollWidth - innerWidth,
      ...[dialog, ...dialog.querySelectorAll("section, ul, li")].map(
        (element) => element.scrollWidth - element.clientWidth,
      ),
    ),
  );

for (const [width, height] of [
  [320, 568],
  [360, 640],
  [768, 1024],
  [1280, 800],
] as const)
  for (const zh of [false, true])
    test(`@workspace-smoke bots stand in low rows at ${width} px, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      test.skip(isMobile !== width < 768, "The other kind of screen");
      await page.setViewportSize({ width, height });
      await telegramPage(page, {
        zh,
        synths,
        bots: [
          telegramBot(),
          telegramBot({
            id: "link-b",
            agent_kind: "instance",
            agent_ref: OWN,
            agent_name: LONG,
            health: "token_rejected",
          }),
        ],
      });
      await page.goto(TELEGRAM_PAGE);
      const targets = ["chat", `agent.${OWN}`, `agent.${SHARED}`];
      await expect(
        telegramRow(page, targets[2]!).getByRole("button"),
      ).toHaveText(zh ? "连接" : "Connect");
      await expect(telegramRow(page, targets[2]!)).toContainText("Alex");
      const touch = await page.evaluate(
        () => innerWidth < 768 || matchMedia("(pointer: coarse)").matches,
      );
      for (const large of [false, true]) {
        if (large)
          await page.addStyleTag({
            content: "html{font-size:200%!important}",
          });
        for (const target of targets) {
          const row = telegramRow(page, target);
          const parts = await row.evaluate((element) => {
            const at = (part: Element) => {
              const { left, right, top, bottom } = part.getBoundingClientRect();
              return { left, right, middle: (top + bottom) / 2 };
            };
            const line = element.firstElementChild!;
            const [picture, words] = line.children;
            return {
              row: at(element),
              picture: at(picture!),
              words: at(words!),
              parts: line.children.length,
              name: at(words!.querySelector("bdi")!),
              controls: [...element.querySelectorAll("a, button")].map(at),
              links: [...words!.querySelectorAll("a, button")].map(at),
              state: at(words!.lastElementChild!.firstElementChild!),
            };
          });
          expect(parts.parts).toBe(2);
          expect(
            Math.abs(parts.picture.middle - parts.words.middle),
          ).toBeLessThan(2);
          for (const control of parts.controls) {
            // Nothing stands under the picture, and nothing is cut off.
            expect(control.left).toBeGreaterThanOrEqual(parts.name.left - 1);
            expect(control.right).toBeLessThanOrEqual(parts.row.right + 1);
          }
          // Two lines where there is room: the state and its links share one.
          if (!large && width >= 768)
            for (const link of parts.links)
              expect(Math.abs(link.middle - parts.state.middle)).toBeLessThan(
                2,
              );
          for (const control of await row.locator("a, button").all())
            await expectPressableTarget(control, touch ? 44 : 24);
        }
        expect(await sideways(page)).toBeLessThanOrEqual(1);
      }
    });

test("@workspace-smoke the keyboard goes from Open to Change setup and back to it", async ({
  page,
  browserName,
}) => {
  await telegramPage(page, { bots: [telegramBot()] });
  await page.goto(TELEGRAM_PAGE);
  const row = telegramRow(page, "chat");
  const open = row.getByRole("link", {
    name: "Open in Telegram: HartMesh",
    exact: true,
  });
  const change = row.getByRole("button", {
    name: "Change setup: HartMesh's bot",
    exact: true,
  });
  const connect = telegramRow(page, `agent.${OWN}`).getByRole("button", {
    name: "Connect Telegram: Mira",
    exact: true,
  });
  await expect(connect).toBeEnabled();
  // Safari leaves links out of the Tab order unless its reader asks for them.
  if (browserName !== "webkit") {
    await open.focus();
    await page.keyboard.press("Tab");
    await expect(change).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(connect).toBeFocused();
  }
  await change.focus();
  await page.keyboard.press("Enter");
  const setup = page.getByRole("dialog", { name: "HartMesh's bot" });
  await expect(setup).toContainText("@fixture_bot");
  await expect(setup).toContainText("No message yet");
  await page.keyboard.press("Escape");
  await expect(setup).toHaveCount(0);
  await expect(change).toBeFocused();
});

for (const [width, height] of [
  [320, 568],
  [1280, 800],
] as const)
  test(`@workspace-smoke Change setup fits large text at ${width} px`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile !== width < 768, "The other kind of screen");
    await page.setViewportSize({ width, height });
    await telegramPage(page, {
      synths,
      bots: [
        telegramBot({
          agent_kind: "instance",
          agent_ref: OWN,
          agent_name: LONG,
          last_update_at: "2026-01-02T03:04:05Z",
        }),
      ],
    });
    await page.goto(TELEGRAM_PAGE);
    await page.addStyleTag({ content: "html{font-size:200%!important}" });
    const change = telegramRow(page, `agent.${OWN}`).getByRole("button", {
      name: /^Change setup/,
    });
    // Text this large moves the row below the part of the page in view.
    await change.scrollIntoViewIfNeeded();
    await pressControl(page, change);
    const setup = page.getByRole("dialog", { name: `${LONG}'s bot` });
    await expect(setup).toContainText("Last message");
    for (const act of [
      "Paste a new token",
      "Apply name and picture again",
      "Connect a different Telegram account",
      "Remove bot",
    ])
      await expectPressableTarget(
        setup.getByRole("button", { name: act }),
        width < 768 ? 44 : 36,
      );
    expect(
      await setup.evaluate((dialog) => dialog.scrollWidth - dialog.clientWidth),
    ).toBeLessThanOrEqual(1);
  });

test("@workspace-smoke nothing moves when a synth's access has been read", async ({
  page,
}) => {
  const state = await telegramPage(page);
  let release!: () => void;
  state.detail = new Promise((resolve) => {
    release = resolve;
  });
  await page.goto(TELEGRAM_PAGE);
  const connect = telegramRow(page, `agent.${OWN}`).getByRole("button", {
    name: "Connect Telegram: Mira",
  });
  const last = telegramRow(page, `agent.${SHARED}`);
  await expect(last).toContainText("Alex");
  await expect(connect).toHaveAttribute("aria-disabled", "true");
  const before = [await connect.boundingBox(), await last.boundingBox()];
  release();
  await expect(connect).toBeEnabled();
  expect([await connect.boundingBox(), await last.boundingBox()]).toEqual(
    before,
  );
});

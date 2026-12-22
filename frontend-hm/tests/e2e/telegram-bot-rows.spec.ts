import { expect, test, type Page } from "@playwright/test";

import { synthDetail } from "../fixtures/synth";

import { pictureLetters } from "./utils/low-rows";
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
/** As long as Telegram lets an address be: one word that no window can hold. */
const ADDRESS = "workshop_warehouse_office_a1_bot";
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

test("@workspace-smoke large text leaves a bot's initials whole in their circle", async ({
  page,
  isMobile,
}) => {
  test.skip(!isMobile, "A phone's screen");
  await page.setViewportSize({ width: 320, height: 568 });
  await telegramPage(page, { synths, bots: [telegramBot()] });
  await page.goto(TELEGRAM_PAGE);
  const row = telegramRow(page, `agent.${OWN}`);
  const usual = await pictureLetters(row);
  await page.addStyleTag({ content: "html{font-size:200%!important}" });
  expect(await pictureLetters(row)).toEqual({
    ...usual,
    lines: 1,
    inside: true,
  });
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
          bot_username: ADDRESS,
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

for (const [width, height] of [
  [320, 568],
  [1280, 800],
] as const)
  for (const [label, act] of [
    ["the set-up", null],
    ["the new token", "Paste a new token"],
    ["the other account", "Connect a different Telegram account"],
    ["the removal", "Remove bot"],
    ["every bot at once", "Disconnect all bots"],
    ["the other program", "That was me"],
  ] as const)
    test(`@workspace-smoke the window for ${label} fits large text at ${width} px`, async ({
      page,
      isMobile,
    }) => {
      test.skip(isMobile !== width < 768, "The other kind of screen");
      await page.setViewportSize({ width, height });
      const bot = telegramBot({
        agent_kind: "instance",
        agent_ref: OWN,
        agent_name: LONG,
        bot_username: ADDRESS,
        // Only a bot paused after another program asks whose it was.
        ...(act === "That was me"
          ? { acts_paused_since: "2026-01-02T03:04:05Z" }
          : {}),
      });
      await telegramPage(page, { synths, bots: act ? [bot] : [] });
      await page.goto(TELEGRAM_PAGE);
      // Under the row or under the list, and not behind Change setup.
      const direct = act === "Disconnect all bots" || act === "That was me";
      const own = telegramRow(page, `agent.${OWN}`).getByRole("button", {
        name: direct ? /^Change setup/ : undefined,
      });
      await expect(own).toBeEnabled();
      if (direct) await page.getByRole("button", { name: act }).click();
      else await own.click();
      if (act && !direct)
        await page
          .getByRole("dialog", { name: `${LONG}'s bot` })
          .getByRole("button", { name: act })
          .click();
      const box = page.locator('[data-slot="dialog-content"]').last();
      await expect(box).not.toHaveClass(/settings-navigation/);
      if (act)
        await expect(box.locator('[data-slot="dialog-title"]')).not.toHaveText(
          `${LONG}'s bot`,
        );
      await page.addStyleTag({ content: "html{font-size:200%!important}" });
      for (const button of await box.getByRole("button").all()) {
        // As the focus does: clear of the title and of the last buttons.
        await button.evaluate((element) =>
          element.scrollIntoView({ block: "nearest" }),
        );
        await expectPressableTarget(button, width < 768 ? 44 : 36);
      }
      // Whoever scrolls can read each sentence from its first to its last word.
      for (const text of await box.locator("p").all())
        for (const end of ["start", "end"] as const)
          await expect
            .poll(() =>
              text.evaluate((element, block) => {
                element.scrollIntoView({ block });
                const range = document.createRange();
                range.selectNodeContents(element);
                const lineNow = () => {
                  const lines = range.getClientRects();
                  return lines[block === "start" ? 0 : lines.length - 1]!;
                };
                // On to the middle between the title and the buttons, as far
                // as there is anything to scroll.
                for (let up = element.parentElement; up; up = up.parentElement)
                  if (/auto|scroll/.test(getComputedStyle(up).overflowY)) {
                    const view = up.getBoundingClientRect();
                    const edge = (slot: string) =>
                      up
                        .querySelector(`:scope > [data-slot="dialog-${slot}"]`)
                        ?.getBoundingClientRect();
                    const top = edge("header")?.bottom ?? view.top;
                    const bottom = edge("footer")?.top ?? view.bottom;
                    const { top: from, bottom: to } = lineNow();
                    up.scrollBy({
                      top: (from + to - top - bottom) / 2,
                      behavior: "instant",
                    });
                    break;
                  }
                const line = lineNow();
                const hit = document.elementFromPoint(
                  line.left + 2,
                  (line.top + line.bottom) / 2,
                );
                return element.contains(hit) ? null : element.textContent;
              }, end),
            )
            .toBeNull();
      expect(
        await box.evaluate((dialog) => dialog.scrollWidth - dialog.clientWidth),
      ).toBeLessThanOrEqual(1);
    });

// The act stands after the name in these titles unless it is written first.
for (const [label, act, words] of [
  ["the set-up", null, "连接到 Telegram"],
  ["the new token", "粘贴新令牌", "粘贴新令牌"],
] as const)
  test(`@workspace-smoke the title of the window for ${label} keeps its act in Chinese`, async ({
    page,
    isMobile,
  }) => {
    test.skip(!isMobile, "The narrowest screen cuts first");
    await page.setViewportSize({ width: 320, height: 568 });
    const bot = telegramBot({
      agent_kind: "instance",
      agent_ref: OWN,
      agent_name: LONG,
    });
    await telegramPage(page, { zh: true, synths, bots: act ? [bot] : [] });
    await page.goto(TELEGRAM_PAGE);
    const own = telegramRow(page, `agent.${OWN}`).getByRole("button");
    await expect(own).toBeEnabled();
    await own.click();
    if (act) await page.getByRole("button", { name: act }).click();
    const title = page.locator('[data-slot="dialog-title"]').last();
    await expect(title).toContainText(words);
    await page.addStyleTag({ content: "html{font-size:200%!important}" });
    const cut = () =>
      title.evaluate((element, wanted) => {
        const text = element.firstChild as Text;
        const at = text.data.indexOf(wanted);
        const range = document.createRange();
        range.setStart(text, at);
        range.setEnd(text, at + wanted.length);
        const { bottom } = element.getBoundingClientRect();
        return [...range.getClientRects()].some(
          (line) => line.bottom > bottom + 1,
        );
      }, words);
    await expect.poll(cut).toBe(false);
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

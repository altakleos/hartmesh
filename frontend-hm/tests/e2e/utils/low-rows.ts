import { expect, type Locator, type Page } from "@playwright/test";

import { expectPressableTarget } from "./pressable-target";

/** The four sizes a list is looked at, each on the kind of screen that has it. */
export const SIZES = [
  [320, 568],
  [360, 640],
  [768, 1024],
  [1280, 800],
] as const;

export const lowRow = (list: Locator, page: Page, name: string) =>
  list
    .getByRole("listitem")
    .filter({ has: page.locator("bdi").getByText(name, { exact: true }) });

/** A window moves into its place first. */
export const settled = (window: Locator) =>
  window.evaluate((element) =>
    Promise.allSettled(element.getAnimations().map((move) => move.finished)),
  );

/** How far a window, or anything it holds, goes past its own width. */
export const sideways = (list: Locator) =>
  list.evaluate((dialog) =>
    Math.max(
      document.documentElement.scrollWidth - innerWidth,
      ...[dialog, ...dialog.querySelectorAll("section, ul, li, p")].map(
        (element) => element.scrollWidth - element.clientWidth,
      ),
    ),
  );

/** Looks at what is open at each size, with ordinary and with large text, on one page. */
export async function atEverySize(
  page: Page,
  look: (touch: boolean) => Promise<void>,
) {
  for (const [width, height] of SIZES) {
    await page.setViewportSize({ width, height });
    for (const text of ["", "200%"]) {
      await page.evaluate((size) => {
        document.documentElement.style.setProperty(
          "font-size",
          size,
          "important",
        );
      }, text);
      await expect
        .poll(() => page.evaluate(() => innerWidth), `${width} px, ${text}`)
        .toBe(width);
      // Controls grow to their new size over several frames. What sticks out
      // then sticks out only at the end.
      await expect
        .poll(() =>
          page.evaluate(
            () =>
              document
                .getAnimations()
                .filter(
                  (move) =>
                    move.playState === "running" &&
                    move.effect?.getComputedTiming().endTime !== Infinity,
                ).length,
          ),
        )
        .toBe(0);
      await look(width < 768);
    }
  }
}

/** With the focus on a link, one frame lies around its words, and on none of the state before it. */
export async function expectClearFrame(link: Locator) {
  await link.focus();
  const { framed, struck } = await link.evaluate((control) => {
    const letters = (part: Element) => {
      const range = document.createRange();
      range.selectNodeContents(part);
      return range.getBoundingClientRect();
    };
    const words = letters(control);
    const state = letters(control.parentElement!.previousElementSibling!);
    const box = control.getBoundingClientRect();
    // The control draws the frame itself, or with a part that lies in it.
    const frames = ["", "::after"].flatMap((part) => {
      const style = getComputedStyle(control, part);
      if (style.outlineStyle === "none") return [];
      const out =
        parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset);
      const inside = (edge: string) => (part && parseFloat(edge)) || 0;
      return [
        {
          left: box.left + inside(style.left) - out,
          right: box.right - inside(style.right) + out,
          top: box.top + inside(style.top) - out,
          bottom: box.bottom - inside(style.bottom) + out,
        },
      ];
    });
    return {
      framed: frames.filter(
        ({ left, right, top, bottom }) =>
          left < words.left &&
          right > words.right &&
          top < words.top &&
          bottom > words.bottom,
      ).length,
      struck: frames.filter(
        ({ left, right, top, bottom }) =>
          left < state.right &&
          right > state.left &&
          top < state.bottom &&
          bottom > state.top,
      ).length,
    };
  });
  expect({ framed, struck }).toEqual({ framed: 1, struck: 0 });
}

/** One row holds its form: nothing under the picture, nothing cut off, every act in reach. */
export async function expectLowRow(row: Locator, touch: boolean) {
  await row.scrollIntoViewIfNeeded();
  const parts = await row.evaluate((element) => {
    const at = (part: Element) => {
      const { left, right, top, bottom } = part.getBoundingClientRect();
      return { left, right, middle: (top + bottom) / 2 };
    };
    const line = element.firstElementChild!;
    const words = line.children[1]!;
    const control = element.querySelector('[role="switch"]');
    /** The box of the letters, without the room around them. */
    const letters = (part: Element) => {
      const range = document.createRange();
      range.selectNodeContents(part);
      return range.getBoundingClientRect();
    };
    const link = words.querySelector("button");
    const state = link?.parentElement?.previousElementSibling;
    return {
      // Where the links stand under the state, they stand clear of it.
      overlap:
        link &&
        state &&
        letters(link).top > letters(state).top + letters(state).height / 2
          ? letters(state).bottom - letters(link).top
          : 0,
      row: at(element),
      picture: at(line.children[0]!),
      words: at(words),
      name: at(words.querySelector("bdi")!),
      control: control && at(control),
      texts: [
        ...words.querySelectorAll("bdi, span, button"),
        ...[...element.children].slice(1),
      ].map(at),
    };
  });
  expect(Math.abs(parts.picture.middle - parts.words.middle)).toBeLessThan(2);
  if (parts.control)
    expect(Math.abs(parts.control.middle - parts.words.middle)).toBeLessThan(2);
  for (const text of parts.texts) {
    expect(text.left).toBeGreaterThanOrEqual(parts.name.left - 1);
    expect(text.right).toBeLessThanOrEqual(parts.row.right + 1);
  }
  expect(parts.overlap).toBeLessThanOrEqual(0);
  const control = row.getByRole("switch");
  // To the middle first: "if needed" leaves a control under a title that stays.
  const reach = async (target: Locator, size: number) => {
    await target.evaluate((element) =>
      element.scrollIntoView({ block: "center" }),
    );
    await expectPressableTarget(target, size);
  };
  for (const link of await row.getByRole("button").all())
    await reach(link, touch ? 44 : 24);
  if (await control.count()) await reach(control, touch ? 44 : 36);
}

/** The letters of a row's picture: their size, and whether they are one line in it. */
export const pictureLetters = (row: Locator) =>
  row
    .locator(":scope > div:first-child > div:first-child > *")
    .evaluate((picture) => {
      const range = document.createRange();
      range.selectNodeContents(picture);
      const box = picture.getBoundingClientRect();
      const text = range.getBoundingClientRect();
      const { fontSize, lineHeight } = getComputedStyle(picture);
      return {
        fontSize,
        lineHeight,
        lines: range.getClientRects().length,
        inside:
          text.left >= box.left &&
          text.right <= box.right &&
          text.top >= box.top &&
          text.bottom <= box.bottom,
      };
    });

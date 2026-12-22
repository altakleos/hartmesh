import { expect, type Locator } from "@playwright/test";

/**
 * A person sees all of the text: brought into view only by what a person can
 * scroll, every line of it is inside the window and inside every box that clips
 * it, and nothing lies over its corners or middle.
 */
export async function expectSeenWhole(text: Locator) {
  await expect(text).toBeVisible();
  await expect
    .poll(() =>
      text.evaluate((node) => {
        const range = document.createRange();
        range.selectNodeContents(node);
        const ancestors: Element[] = [];
        for (
          let part: Element | null = node;
          part && part !== document.body && part !== document.documentElement;
          part = part.parentElement
        )
          ancestors.push(part);
        // What a box shows of its content: its padding box.
        const shown = (box: Element) => {
          const { left, top } = box.getBoundingClientRect();
          const x = left + box.clientLeft;
          const y = top + box.clientTop;
          return {
            left: x,
            top: y,
            right: x + box.clientWidth,
            bottom: y + box.clientHeight,
          };
        };
        const scrolls = /auto|scroll/;
        for (const box of ancestors.slice(1)) {
          const style = getComputedStyle(box);
          const at = node.getBoundingClientRect();
          const room = shown(box);
          if (scrolls.test(style.overflowY))
            box.scrollTop +=
              Math.min(0, at.top - room.top) ||
              Math.max(0, at.bottom - room.bottom);
          if (scrolls.test(style.overflowX))
            box.scrollLeft +=
              Math.min(0, at.left - room.left) ||
              Math.max(0, at.right - room.right);
        }
        const locked = [document.documentElement, document.body].some((page) =>
          /hidden|clip/.test(getComputedStyle(page).overflowY),
        );
        if (!locked) {
          const at = node.getBoundingClientRect();
          window.scrollBy(
            0,
            Math.min(0, at.top) || Math.max(0, at.bottom - window.innerHeight),
          );
        }
        const lines = [...range.getClientRects()].filter(
          ({ width, height }) => width > 1 && height > 1,
        );
        return (
          lines.length > 0 &&
          lines.every((line) => {
            const inside = (
              room: ReturnType<typeof shown>,
              x: boolean,
              y: boolean,
            ) =>
              (!x ||
                (line.left >= room.left - 1 && line.right <= room.right + 1)) &&
              (!y ||
                (line.top >= room.top - 1 && line.bottom <= room.bottom + 1));
            const view = {
              left: 0,
              top: 0,
              right: window.innerWidth,
              bottom: window.innerHeight,
            };
            return (
              inside(view, true, true) &&
              ancestors.every((box) => {
                const style = getComputedStyle(box);
                // An inline box has no size of its own and clips nothing.
                return (
                  style.display === "inline" ||
                  inside(
                    shown(box),
                    style.overflowX !== "visible",
                    style.overflowY !== "visible",
                  )
                );
              }) &&
              [
                [line.left + 1, line.top + 1],
                [line.right - 1, line.top + 1],
                [line.left + line.width / 2, line.top + line.height / 2],
                [line.left + 1, line.bottom - 1],
                [line.right - 1, line.bottom - 1],
              ].every(([x, y]) =>
                node.contains(document.elementFromPoint(x!, y!)),
              )
            );
          })
        );
      }),
    )
    .toBe(true);
}

import { readFileSync } from "node:fs";

import { type Page } from "@playwright/test";

import {
  paintTheme,
  type AppearanceRecord,
} from "../../src/core/appearance/paint";

const answers = JSON.parse(
  readFileSync("../backend/tests/fixtures/theme_responses.json", "utf8"),
) as Record<string, AppearanceRecord>;
export const examples = Object.values(answers).filter((item) => item.layers);
export const sample = answers["/api/v1/themes/sample-full"]!;
export const fontPath =
  "../deploy/compose/examples/product/themes/sample-full/sample-squares.woff2";

declare global {
  interface Window {
    paint: typeof paintTheme;
  }
}

export async function install(page: Page) {
  await page.addStyleTag({ path: "public/appearance.css" });
  await page.addScriptTag({
    content: "window.paint=(" + paintTheme.toString() + ")",
  });
}

export async function checkScreens(
  page: Page,
  mode: "dark" | "light",
  login: boolean,
) {
  await install(page);
  await page.route("**/themes/fonts/*", (route) =>
    route.fulfill({ path: fontPath }),
  );
  return page.evaluate(
    async ({ examples, mode, login }) => {
      const root = document.documentElement;
      const parts = Array.from(
        document.querySelectorAll(
          "[data-theme-part],.theme-message,.theme-answer,button,input,select,textarea,[data-slot=input-group],a",
        ),
      ).filter((p) => p.getClientRects().length);
      const measure = () =>
        parts.map((el) => {
          const { x, y, width, height } = el.getBoundingClientRect();
          return [
            x,
            y,
            width,
            height,
            parseFloat(getComputedStyle(el).fontSize),
          ];
        });
      const before = measure();
      const problems = new Set<string>();
      const identify = (el: Element) =>
        [
          el.tagName,
          el.getAttribute("data-theme-part"),
          el.className.toString().slice(0, 45),
        ].join(" ");
      const ctx = document
        .createElement("canvas")
        .getContext("2d", { willReadFrequently: true })!;
      const pixels = new Map<string, number[]>();
      function color(css: string) {
        if (!pixels.has(css)) {
          ctx.clearRect(0, 0, 1, 1);
          ctx.fillStyle = css;
          ctx.fillRect(0, 0, 1, 1);
          pixels.set(css, Array.from(ctx.getImageData(0, 0, 1, 1).data));
        }
        return pixels.get(css)!;
      }
      function blend(fg: number[], bg: number[], opacity = 1) {
        const a = (fg[3]! / 255) * opacity;
        return [0, 1, 2].map((i) => a * fg[i]! + (1 - a) * bg[i]!).concat(255);
      }
      function luminance(rgb: number[]) {
        return (
          0.05 +
          [0.2126, 0.7152, 0.0722].reduce((acc, k, i) => {
            const v = rgb[i]! / 255;
            return (
              acc +
              k * (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
            );
          }, 0)
        );
      }
      for (const example of examples) {
        // Isolate geometry from changes of font metrics and answer wrapping.
        window.paint(
          root,
          {
            ...example,
            type: {},
            layers: { ...example.layers, answer: "plain" },
          },
          mode,
        );
        measure().forEach((box, i) => {
          if (box.some((v, j) => Math.abs(v - before[i]![j]!) > 0.01))
            problems.add(
              example.id +
                " moved " +
                identify(parts[i]!) +
                " " +
                before[i]!.join() +
                " → " +
                box.join(),
            );
        });
        window.paint(root, example, mode, !login);
        document.body.getBoundingClientRect();
        await document.fonts.ready;
        const grounds = new Map<Element, number[]>();
        function ground(el: Element): number[] {
          if (!grounds.has(el)) {
            const under = el.parentElement
              ? ground(el.parentElement)
              : color(getComputedStyle(root).getPropertyValue("--page"));
            grounds.set(
              el,
              blend(color(getComputedStyle(el).backgroundColor), under),
            );
          }
          return grounds.get(el)!;
        }
        const check = (el: Element, placeholder = false) => {
          const style = getComputedStyle(el);
          if (
            !el.getClientRects().length ||
            style.visibility !== "visible" ||
            style.clipPath === "inset(50%)" ||
            el.closest(".sr-only")
          )
            return;
          let opacity = 1;
          for (let p: Element | null = el; p; p = p.parentElement)
            opacity *= Number(getComputedStyle(p).opacity);
          if (!opacity) return;
          const bg = ground(el);
          const ink = placeholder
            ? getComputedStyle(el, "::placeholder")
            : style;
          const fg = blend(
            color(ink.color),
            bg,
            opacity * (placeholder ? Number(ink.opacity) : 1),
          );
          const ratio = luminance(fg) / luminance(bg);
          if (
            Math.max(ratio, 1 / ratio) <
            (example.layers.contrast === "high" ? 7 : 4.5)
          )
            problems.add(
              example.id +
                " contrast " +
                identify(el) +
                " " +
                ink.color +
                " on " +
                bg.join() +
                " " +
                opacity +
                " " +
                Math.max(ratio, 1 / ratio).toFixed(2),
            );
        };
        const walker = document.createTreeWalker(
          document.body,
          NodeFilter.SHOW_TEXT,
        );
        while (walker.nextNode()) {
          const node = walker.currentNode;
          if (node.textContent?.trim() && node.parentElement)
            check(node.parentElement);
        }
        for (const el of document.querySelectorAll<HTMLInputElement>(
          "input,textarea",
        )) {
          if (el.value || el.placeholder) check(el, !el.value);
        }
        window.paint(root, null, mode);
      }
      return [...problems];
    },
    { examples, mode, login },
  );
}

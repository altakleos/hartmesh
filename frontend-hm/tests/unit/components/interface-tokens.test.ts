import { readFileSync } from "node:fs";

import { describe, expect, test } from "@rstest/core";

const css = readFileSync("src/styles/globals.css", "utf8");

function luminance(hex: string) {
  const channels = [0, 2, 4].map((index) => {
    const channel = parseInt(hex.slice(index, index + 2), 16) / 255;
    return channel <= 0.04045
      ? channel / 12.92
      : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * channels[0]! + 0.7152 * channels[1]! + 0.0722 * channels[2]!;
}

describe.each([":root", ".dark"])("interface token contrast in %s", (theme) => {
  const colors = new Map(
    [
      ...css
        .slice(css.indexOf(`${theme},`))
        .split("}")[0]!
        .matchAll(/--([\w-]+): #([0-9a-f]{6});/g),
    ].map(([, name, color]) => [name, luminance(color!)]),
  );
  const ordinarySurfaces = [
    "page",
    "surface",
    "sunken",
    "bubble",
    "action-soft",
  ];
  const checks = [
    ...["text", "quiet-text", "placeholder", "action"].map(
      (text) => [text, ordinarySurfaces, 4.5] as const,
    ),
    ["control", ["page", "surface", "sunken", "action-soft"], 3],
    ["on-action", ["action"], 4.5],
    ["ok", ["ok-bg"], 4.5],
    ["warn", ["warn-bg"], 4.5],
    ["bad", ["bad-bg"], 4.5],
  ] as const;

  for (const [foreground, backgrounds, minimum] of checks) {
    test(`${foreground} reaches ${minimum}:1 on its surfaces`, () => {
      for (const background of backgrounds) {
        const fg = colors.get(foreground)!;
        const bg = colors.get(background)!;
        expect(
          (Math.max(fg, bg) + 0.05) / (Math.min(fg, bg) + 0.05),
          background,
        ).toBeGreaterThanOrEqual(minimum);
      }
    });
  }
});

test("the shared native field rule preserves the 16px floor", () => {
  expect(css.replaceAll(/\s+/g, " ")).toMatch(
    /:is\(\s*input:not\(\[type="checkbox"\], \[type="radio"\]\), select, textarea, \[contenteditable="true"\]\s*\)\s*\{\s*font-size:\s*max\(1rem, 1em\)/s,
  );
});

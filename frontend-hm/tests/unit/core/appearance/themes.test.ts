import { readFileSync } from "node:fs";

import { expect, test } from "@rstest/core";

import {
  COLOURS,
  defaultTheme,
  themeCatalogue,
  type ThemeCatalogue,
} from "@/core/appearance/themes";
import { checkThemeCatalogue } from "@/core/appearance/validation";

test("the shipped palette is valid and exactly matches the stylesheet", () => {
  expect(themeCatalogue.themes).toHaveLength(1);
  expect(checkThemeCatalogue(themeCatalogue)).toEqual([]);
  const css = readFileSync("src/styles/globals.css", "utf8");
  const theme = defaultTheme(themeCatalogue);
  for (const [version, selector] of [
    ["light", ":root"],
    ["dark", ".dark"],
  ] as const) {
    const block = css.slice(css.indexOf(`${selector},`)).split("}")[0]!;
    const colours = new Map(
      [...block.matchAll(/--([\w-]+): (#[0-9a-f]{6});/gi)].map(
        ([, name, value]) => [name, value],
      ),
    );
    for (const name of COLOURS) {
      expect(theme.versions[version].colours[name], `${version} ${name}`).toBe(
        colours.get(name),
      );
    }
  }
});

test("reports the theme, version and bad contrast pair", () => {
  const catalogue = structuredClone(themeCatalogue);
  catalogue.themes[0]!.versions.dark.colours["quiet-text"] = "#858585";
  expect(checkThemeCatalogue(catalogue)).toEqual(
    expect.arrayContaining([
      expect.stringMatching(
        /Theme paper, dark: quiet-text on bubble is 3\.89:1/,
      ),
    ]),
  );
});

test("rejects missing colours, unknown categories, duplicated defaults and long ids", () => {
  const catalogue = structuredClone(themeCatalogue);
  const draft = structuredClone(defaultTheme(catalogue));
  delete (
    draft.versions.light.colours as Partial<typeof draft.versions.light.colours>
  ).line;
  draft.id = "x".repeat(65);
  draft.category = "unknown";
  const testCatalogue: ThemeCatalogue = {
    ...catalogue,
    themes: [...catalogue.themes, draft],
  };
  expect(checkThemeCatalogue(testCatalogue)).toEqual([
    `Theme ${draft.id}: invalid or duplicate id`,
    `Theme ${draft.id}: unknown category unknown`,
    `Theme ${draft.id}, light: line must be a six-digit RGB colour`,
    `Expected one default theme, found 2: paper, ${draft.id}`,
  ]);
});

import { readFileSync } from "node:fs";

import { expect, test } from "@rstest/core";

import type { AppearanceRecord } from "@/core/appearance/paint";
import { validRecord } from "@/core/appearance/record";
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

test("only well-formed example records can be restored before sign-in", () => {
  const answers = JSON.parse(
    readFileSync("../backend/tests/fixtures/theme_responses.json", "utf8"),
  ) as Record<string, AppearanceRecord>;
  const examples = Object.values(answers).filter((a) => a.layers);
  expect(examples).toHaveLength(4);
  for (const item of examples) expect(validRecord(item)).toBe(true);
  const full = answers["/api/v1/themes/sample-full"]!;
  const face = Object.values(full.faces)[0]!;
  let extra: unknown = null;
  for (let i = 0; i < 30000; i++) extra = [extra];
  for (const change of [
    { extra },
    { id: "other/page" },
    { category: "fonts" },
    { name: { en: 5, zh: "字" } },
    { type: { "title-size": 1.21 } },
    { type: { heading: "absent" } },
    { layers: { ...full.layers, icons: { weight: 0, ends: "round" } } },
    {
      faces: {
        ...full.faces,
        [Object.keys(full.faces)[0]!]: {
          ...face,
          files: [{ ...face.files[0], font: "a".repeat(31) }],
        },
      },
    },
    {
      versions: {
        dark: {
          ...full.versions.dark,
          edge: { svg: "<svg/>", width: 15, height: 25 },
        },
      },
    },
    {
      versions: {
        dark: {
          ...full.versions.dark,
          bar: { ...full.versions.dark.bar, raised: "#fff" },
        },
      },
    },
  ])
    expect(validRecord({ ...full, ...change })).toBe(false);
});

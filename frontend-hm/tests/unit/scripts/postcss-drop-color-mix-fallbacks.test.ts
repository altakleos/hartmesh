import { createRequire } from "node:module";
import { resolve } from "node:path";

import { describe, expect, it } from "@rstest/core";
import tailwindcss from "@tailwindcss/postcss";
import postcss, { type PluginCreator } from "postcss";

const dropColorMixFallbacks = createRequire(import.meta.url)(
  "../../../scripts/postcss-drop-color-mix-fallbacks.cjs",
) as PluginCreator<never>;

const MIX = "@supports (color:color-mix(in lab, red, red))";

const run = (css: string) =>
  postcss([dropColorMixFallbacks()]).process(css, { from: undefined }).css;

describe("color-mix fallbacks", () => {
  it("puts the mixed value where the solid one stood", () => {
    expect(
      run(`.a{color:red;top:0}${MIX}{.a{color:color-mix(in oklab,red 5%,x)}}`),
    ).toBe(".a{color:color-mix(in oklab,red 5%,x);top:0}");
  });

  it("moves one selector out of a shared fallback, after the others", () => {
    expect(
      run(`.a,.a5{color:red}${MIX}{.a5{color:color-mix(in oklab,red 5%,x)}}`),
    ).toBe(".a{color:red}.a5{color:color-mix(in oklab,red 5%,x)}");
  });

  it("folds the nested form a development build writes", () => {
    const folded = run(
      `.a { color: red; ${MIX} { color: color-mix(in oklab, red 5%, x) } }`,
    );

    expect(folded).not.toContain("@supports");
    expect(folded).toContain("color: color-mix(in oklab, red 5%, x)");
    expect(folded).not.toContain("color: red;");
  });

  it("leaves what it cannot fold without moving a rule", () => {
    for (const css of [
      `.a{color:red}${MIX}{.b{color:blue}}`,
      `.a{color:red}${MIX}{.a{color:blue}.b{color:blue}}`,
      `.a{color:red}@supports (display:grid){.a{color:blue}}`,
    ]) {
      expect(run(css)).toBe(css);
    }
  });

  // The plugin knows Tailwind's output by its shape. A Tailwind that writes
  // another one would leave it doing nothing, in silence.
  it.each([
    ["a build", true],
    ["development", false],
  ])("still recognises what Tailwind writes for %s", async (_, optimize) => {
    const { css } = await postcss([
      tailwindcss({ optimize }),
      dropColorMixFallbacks(),
    ]).process(
      `@theme inline { --color-action: var(--action); }
       @import "tailwindcss/utilities.css" source(none);
       @source inline("bg-action/50");`,
      { from: resolve(__dirname, `tiny-${String(optimize)}.css`) },
    );

    const values: string[] = [];
    postcss.parse(css).walkDecls((decl) => void values.push(decl.value));
    expect(values).toHaveLength(1);
    expect(values[0]).toContain("color-mix(");
  });
});

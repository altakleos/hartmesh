import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test } from "@rstest/core";
import ts from "typescript";

import { synthSettingsTranslations } from "@/core/i18n/locales/synth-settings";
// The Chinese words, as the provider loads them before anything is shown.
import "@/core/i18n/locales/zh-CN";

const SOURCE = join(import.meta.dirname, "../../../../src");
/** The word by itself. In "brief-changed" or an element's id it is a name in code. */
const WORD = /(?<![-\w])briefs?(?![-\w])/i;

function textsWithTheWord(file: string) {
  const text = readFileSync(join(SOURCE, file), "utf8");
  if (!WORD.test(text)) return [];
  const found: { file: string; key: string; said: string }[] = [];
  const visit = (node: ts.Node, key: string) => {
    const name = ts.isPropertyAssignment(node) ? node.name.getText() : key;
    const said =
      ts.isStringLiteralLike(node) ||
      ts.isTemplateHead(node) ||
      ts.isTemplateMiddleOrTemplateTail(node) ||
      ts.isJsxText(node)
        ? node.text
        : "";
    // Outside the translations, the settings code uses "brief" as a section id.
    if (
      WORD.test(said) &&
      (said !== "brief" || file.startsWith(join("core", "i18n")))
    )
      found.push({ file, key: name, said });
    ts.forEachChild(node, (child) => visit(child, name));
  };
  visit(
    ts.createSourceFile(
      file,
      text,
      ts.ScriptTarget.Latest,
      true,
      file.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
    ),
    "",
  );
  return found;
}

test("what a synth is told to do is called its instructions in every English text", () => {
  const found = readdirSync(SOURCE, { recursive: true, encoding: "utf8" })
    .filter((file) => /\.tsx?$/.test(file))
    .flatMap(textsWithTheWord);
  expect(found).toEqual([]);
});

test("the settings say in one short sentence each what the instructions do", () => {
  expect(synthSettingsTranslations("en-US").briefMemory).toBe(
    "If it should not remember something, say so here.",
  );
  expect(synthSettingsTranslations("zh-CN").briefMemory).toBe(
    "如果不想让它记住某些内容，请在这里写明。",
  );
});

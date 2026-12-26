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

/**
 * Texts of the released form for a new synth, word for word. They leave with
 * that form, and then they leave this list.
 */
const LEAVE_WITH_THE_FORM = Object.entries({
  roleBlank: "Blank brief",
  replaceBrief: "Replace the brief you edited?",
  keepBrief: "Keep your brief",
  useRoleBrief: "Use the example's brief",
  introduction:
    "A synth is an AI colleague with a name, a brief, a memory and its own files.",
  briefHelp:
    "The brief also guides what the synth remembers. A line that only says not to pass something on does not keep the synth from remembering it. If you want something not remembered, say so in the brief. You can change the brief later.",
  examplesHelp: "An example fills the brief. You can change every word.",
  replaceHelp:
    "The example's brief takes the place of what you wrote. What you wrote is not kept.",
  briefSuggestionHelp:
    "The first sentence is a suggestion: keep it, change it or delete it. The synth follows what its brief says about what to keep to itself. It is an instruction, not a lock.",
}).map(([key, said]) => ({
  file: join("core", "i18n", "locales", "en-US-base.ts"),
  key,
  said,
}));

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
    // A lone "brief" is a value the code compares, not something people read.
    if (WORD.test(said) && said !== "brief")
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
  expect(found).toEqual(LEAVE_WITH_THE_FORM);
});

test("the settings say in one short sentence each what the instructions do", () => {
  expect(synthSettingsTranslations("en-US").briefMemory).toBe(
    "If it should not remember something, say so here.",
  );
  expect(synthSettingsTranslations("zh-CN").briefMemory).toBe(
    "如果不想让它记住某些内容，请在这里写明。",
  );
});

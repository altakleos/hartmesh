import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";

import { expect, test } from "@rstest/core";
import ts from "typescript";

import { enUS, zhCN } from "@/core/i18n/locales";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";

const SOURCE = join(import.meta.dirname, "../../../../src");
const DICTIONARIES = "core/i18n/";
const OLD_WORD = /\bassignments?\b/i;

/** Where a text may keep the old word, each with its reason. */
const ALLOWED: { file: string; text: string; because: string }[] = [
  {
    file: "components/workspace/command-palette.tsx",
    text: "Assignments",
    because: "never shown: whoever types the old word finds the entry",
  },
];

function files(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const path = join(folder, entry.name);
    if (entry.isDirectory()) return files(path);
    return /\.tsx?$/.test(entry.name) ? [path] : [];
  });
}

/** An address, an import or a property's name is code, not something to read. */
function isCode(node: ts.Node): boolean {
  const { parent } = node;
  return (
    ts.isImportDeclaration(parent) ||
    ts.isExportDeclaration(parent) ||
    ts.isLiteralTypeNode(parent) ||
    (ts.isCallExpression(parent) &&
      parent.expression.kind === ts.SyntaxKind.ImportKeyword) ||
    ((ts.isPropertyAssignment(parent) || ts.isPropertySignature(parent)) &&
      parent.name === node)
  );
}

/** The texts of one file that hold the old word and can reach a reader. */
function oldTexts(file: string, source: string): string[] {
  const found: string[] = [];
  const visit = (node: ts.Node) => {
    const text =
      ts.isStringLiteralLike(node) ||
      ts.isTemplateHead(node) ||
      ts.isTemplateMiddle(node) ||
      ts.isTemplateTail(node) ||
      ts.isJsxText(node)
        ? node.text.trim()
        : "";
    if (
      OLD_WORD.test(text) &&
      !isCode(node) &&
      // Outside the dictionaries one small word is a value of the code.
      (file.startsWith(DICTIONARIES) ||
        ts.isJsxText(node) ||
        /\s|^Assignment/.test(text))
    )
      found.push(text);
    ts.forEachChild(node, visit);
  };
  visit(
    ts.createSourceFile(
      file,
      source,
      ts.ScriptTarget.Latest,
      true,
      ts.ScriptKind.TSX,
    ),
  );
  return found;
}

test("no text on the web calls a task by its old name", () => {
  const found = files(SOURCE).flatMap((path) => {
    const file = relative(SOURCE, path);
    return oldTexts(file, readFileSync(path, "utf8"))
      .filter(
        (text) =>
          !ALLOWED.some((one) => one.file === file && one.text === text),
      )
      .map((text) => `${file}: ${text}`);
  });
  expect(found).toEqual([]);
});

test("every exception is still in use", () => {
  for (const { file, text } of ALLOWED)
    expect(oldTexts(file, readFileSync(join(SOURCE, file), "utf8"))).toContain(
      text,
    );
});

test("the check sees a text in each form it can take, and leaves code alone", () => {
  const say = (source: string) => oldTexts("components/one.tsx", source);
  expect(say('const a = "Save the assignment";')).toHaveLength(1);
  expect(say("const a = `${n} assignments are running`;")).toHaveLength(1);
  expect(say("const a = <p>assignments</p>;")).toHaveLength(1);
  expect(say('const a = <a title="Assignments" />;')).toHaveLength(1);
  expect(
    oldTexts(`${DICTIONARIES}one.ts`, 'const a = { work: "assignment" };'),
  ).toHaveLength(1);
  expect(
    say(
      'import a from "./assignment-list"; const b = { "assignment": kind === "assignment" }; const c = "Assign an owner";',
    ),
  ).toEqual([]);
});

const words = (value: unknown) =>
  JSON.stringify(value, (_key, item: unknown) =>
    typeof item === "function" ? String(item) : item,
  );
/** What stands at the message box while an answer is being written. */
const whileAnswering = (texts: object) =>
  words(
    Object.fromEntries(
      Object.entries(texts).filter(([key]) =>
        /^(runInput|queueMode|steerMode|stopRun)/.test(key),
      ),
    ),
  );

test("an answer being written and work of a connection are not called tasks", () => {
  expect(whileAnswering(enUS.inputBox)).not.toMatch(/\btasks?\b/i);
  expect(whileAnswering(zhCN.inputBox)).not.toContain("任务");
  expect(words(enUS.backgroundTasks)).not.toMatch(/\btasks?\b/i);
  expect(words(zhCN.backgroundTasks)).not.toContain("任务");
});

test("Chinese has one word for an owner and one for Attention", () => {
  const texts = words([zhCN, assignmentPagesTranslations("zh-CN")]);
  expect(texts).not.toMatch(/负责人|待办|计划任务/);
});

test("the limit is true for another task of the same synth, too, and several are said to be the synths'", () => {
  const { one, many } = enUS.agentWork.workLimit;
  expect(one).toBe(
    "Another task of a synth is running, and only one can run at a time here. You can start this one when it finishes.",
  );
  expect(many(3)).toMatch(/^3 tasks of synths are running, /);
  const chinese = zhCN.agentWork.workLimit;
  expect(chinese.one).toMatch(
    /^另一项 Synth 任务正在执行，这里一次只能执行一项。/,
  );
  expect(chinese.many(3)).toMatch(/^有 3 个 Synth 任务正在执行，/);
});

import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test } from "@rstest/core";

import { enUS, zhCN } from "@/core/i18n/locales";

const SOURCE = join(import.meta.dirname, "../../../../src");
const read = (path: string) => readFileSync(join(SOURCE, path), "utf8");

function keysOf(value: unknown, path = ""): string[] {
  return value && typeof value === "object" && !Array.isArray(value)
    ? Object.entries(value).flatMap(([key, child]) =>
        keysOf(child, path ? `${path}.${key}` : key),
      )
    : [path];
}
function sources(folder: string): string[] {
  return readdirSync(join(SOURCE, folder), { withFileTypes: true }).flatMap(
    (entry) =>
      entry.isDirectory()
        ? sources(join(folder, entry.name))
        : /\.tsx?$/.test(entry.name)
          ? [join(folder, entry.name)]
          : [],
  );
}

test("both languages hold the same texts", () => {
  // The factories return Translations, so the type check also covers the
  // declared keys. Comparing the objects catches any runtime-only extra keys.
  expect(keysOf(zhCN).sort()).toEqual(keysOf(enUS).sort());
});

const REMOVED = [
  /AI assistants?\b/i,
  /AI employees?\b/i,
  /\bsupervis(or|ed|es|ing)\b/i,
  /Can chat\b/i,
  /Can see all work/i,
  /Can manage\b/i,
  /\bBring back\b/i,
  /company copy/i,
  /configuration proposal/i,
  /AI ?助理|AI ?助手|AI ?员工|监督者/i,
];
test.each(["en-US.ts", "zh-CN.ts"])("no removed word is left in %s", (file) => {
  const text = read(`core/i18n/locales/${file}`);
  for (const word of REMOVED) expect(text).not.toMatch(word);
});
test("no removed word is left in the Telegram texts", () => {
  for (const path of [
    ...sources("core/telegram-bots"),
    ...sources("components/workspace/telegram"),
  ])
    for (const word of REMOVED) expect(read(path), path).not.toMatch(word);
});
test("retiring is a word for storage only", () => {
  const storage = JSON.stringify(enUS.storageSpaces);
  for (const line of read("core/i18n/locales/en-US.ts").split("\n")) {
    if (!/\bretire/i.test(line)) continue;
    const said = /"([^"]*)"/.exec(line)?.[1];
    expect(said !== undefined && storage.includes(said), line).toBe(true);
  }
});

test("Chinese speaks to the reader with 你 and leaves Synth untranslated", () => {
  const text = JSON.stringify(zhCN.synths, (_key, value: unknown) =>
    typeof value === "function" ? String(value) : value,
  );
  expect(text).not.toContain("您");
  expect(text).not.toMatch(/合成体|合成人|合成者/);
  expect(text).toContain("Synth");
});

test("the Chinese page Account speaks to the reader with 你 throughout", () => {
  const text = JSON.stringify(zhCN.settings.account, (_key, value: unknown) =>
    typeof value === "function" ? String(value) : value,
  );
  expect(text).toContain("你使用公司账号");
  expect(text).not.toContain("您");
});

const REMOVED_CODES = [
  "ai-assistant-limit",
  "ai-assistant-none-free",
  "ai-employee-limit",
  "ai-employee-none-free",
  "owned-space",
  "managers-only",
  "manage-required",
  "grant-required",
  "agent-personal",
  "work-off",
  "different-definition-owner",
  "managers-active",
];
test("no screen knows a removed refusal", () => {
  for (const path of [
    ...sources("core"),
    ...sources("components"),
    ...sources("app"),
  ]) {
    const text = read(path);
    for (const code of REMOVED_CODES)
      expect(text.includes(`"${code}"`), `${path} ${code}`).toBe(false);
  }
});

test("removed synth labels have no remaining readers", () => {
  const removed =
    /\b(?:assistantNoMyFiles|companyCopy|companyCopyNotice|fileNeedsInspect|makeEmployee|retireConfirm|retiredNotice|supervisorHeading|supervisorHelp|supervisorHint|supervisorLine|supervisorNote)\b/;
  for (const path of [
    ...sources("app"),
    ...sources("components"),
    ...sources("core"),
  ]) {
    expect(read(path), path).not.toMatch(removed);
  }
});

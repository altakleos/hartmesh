import { expect, test } from "@rstest/core";

import { whoMayHear } from "@/core/agent-instances/who-may-hear";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import { firstName } from "@/core/people/first-name";
import type { PersonState } from "@/core/people/hooks";

const person = (
  id: string,
  { name = id, active = true }: { name?: string | null; active?: boolean } = {},
): [string, PersonState] => [
  id,
  {
    status: "ready",
    person: { id, name, email: `${id}@example.com`, active },
  },
];
const directory = new Map([
  person("toni"),
  person("casey"),
  person("ana"),
  person("bo"),
  person("mei", { name: " " }),
  person("off", { active: false }),
  ["gone", { status: "ready", person: null }],
  ["slow", { status: "loading", person: null }],
  ["lost", { status: "error", person: null }],
] as [string, PersonState][]);
const hear = (
  people: string[],
  { reader = "toni", owner = "toni" as string | null, here = [reader] } = {},
) => whoMayHear({ reader, owner, people, here, directory });

test.each([
  ["nobody has it yet", [], undefined, { kind: "nobody" }],
  ["one", ["casey"], undefined, { kind: "named", names: ["casey"] }],
  [
    "three",
    ["casey", "ana", "bo"],
    undefined,
    { kind: "named", names: ["casey", "ana", "bo"] },
  ],
  [
    "four",
    ["casey", "ana", "bo", "mei"],
    undefined,
    { kind: "many", count: 4 },
  ],
  [
    "all are here",
    ["casey", "ana"],
    { here: ["toni", "casey", "ana"] },
    { kind: "all" },
  ],
  [
    "one of two is here",
    ["casey", "ana"],
    { here: ["toni", "ana"] },
    { kind: "named", names: ["casey"] },
  ],
  [
    "the owner is told to a colleague",
    ["casey", "ana"],
    { reader: "casey" },
    { kind: "named", names: ["toni", "ana"] },
  ],
  [
    "a colleague alone, without an owner",
    ["casey"],
    { reader: "casey", owner: null },
    { kind: "all" },
  ],
  [
    "an account that is off or deleted is not told",
    ["off", "casey", "gone"],
    undefined,
    { kind: "named", names: ["casey"] },
  ],
  ["only accounts that are off", ["off"], undefined, { kind: "all" }],
  [
    "a person without a name goes by the address",
    ["mei"],
    undefined,
    { kind: "named", names: ["mei@example.com"] },
  ],
  ["a name still loads", ["casey", "slow"], undefined, null],
  ["a name could not be read", ["lost"], undefined, null],
  [
    "somebody unread who is here anyway",
    ["lost", "casey"],
    { here: ["toni", "lost"] },
    { kind: "named", names: ["casey"] },
  ],
] as const)("%s", (_case, people, where, expected) => {
  expect(hear([...people], where as never)).toEqual(expected);
});

test("a first name is the first word of a Latin name, and otherwise the whole name", () => {
  expect(firstName("Casey Moss")).toBe("Casey");
  expect(firstName("José-María de la Peña")).toBe("José-María");
  expect(firstName("Casey")).toBe("Casey");
  expect(firstName("王小明")).toBe("王小明");
  expect(firstName("王 小明")).toBe("王 小明");
  expect(firstName("casey@example.com")).toBe("casey@example.com");
});

test("names two and three people in both languages", () => {
  const en = enUS.synths.conversation;
  const zh = zhCN.synths.conversation;
  expect(en.hearOne("Casey Moss", "Nova", "Casey")).toBe(
    "Casey Moss can't open this conversation, but Nova may tell Casey things you say here.",
  );
  expect(en.hearSome(["Ana", "Bo"], "Nova")).toBe(
    "Ana and Bo can't open this conversation, but Nova may tell them things you say here.",
  );
  expect(en.hearSome(["Ana", "Bo", "Casey"], "Nova")).toBe(
    "Ana, Bo and Casey can't open this conversation, but Nova may tell them things you say here.",
  );
  expect(zh.hearSome(["Ana", "小明"], "Nova")).toBe(
    "Ana 和 小明 无法打开此对话，但 Nova 可能会把你在这里说的内容告诉他们。",
  );
  expect(zh.hearSome(["Ana", "Bo", "小明"], "Nova")).toBe(
    "Ana、Bo 和 小明 无法打开此对话，但 Nova 可能会把你在这里说的内容告诉他们。",
  );
});

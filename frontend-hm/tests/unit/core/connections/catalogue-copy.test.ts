import { readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test } from "@rstest/core";

import { SERVICE_GLYPHS } from "@/components/workspace/connections/parts";
import { enUS, zhCN, type Translations } from "@/core/i18n/locales";

import { exampleServices } from "../../../fixtures/connection-catalogue";

test("the client draws exactly the glyphs the gateway accepts", () => {
  const file = readFileSync(
    join(
      import.meta.dirname,
      "../../../../../backend/packages/harness/deerflow/mcp/service_pack.py",
    ),
    "utf8",
  );
  const server = /^SERVICE_GLYPHS = frozenset\("([^"]+)"\.split\(\)\)/m.exec(
    file,
  );
  expect(server).not.toBeNull();
  expect(Object.keys(SERVICE_GLYPHS).sort()).toEqual(
    server![1]!.split(" ").sort(),
  );
});
type Messages = string | { [key: string]: Messages };

function messageEntries(messages: Messages, path: string): [string, string][] {
  if (typeof messages === "string") return [[path, messages]];
  return Object.entries(messages).flatMap(([key, value]) =>
    messageEntries(value, `${path}.${key}`),
  );
}

function connectionMessages(t: Translations): [string, string][] {
  const company = t.agentInstances.connections;
  return [
    ...messageEntries(t.connections, "connections"),
    ["agentInstances.connections.intro", company.intro("Work")],
    ["agentInstances.connections.empty", company.empty],
    [
      "agentInstances.connections.reasons.not-remote",
      company.reasons["not-remote"],
    ],
    ["backgroundTasks.description", t.backgroundTasks.description],
    ["backgroundTasks.emptyHint", t.backgroundTasks.emptyHint],
    ["settings.tools.empty", t.settings.tools.empty],
    [
      "settings.tools.connection.removeBody",
      t.settings.tools.connection.removeBody("Work", 1),
    ],
    [
      "synths.connections.callRefused.token",
      t.synths.connections.callRefused.token("Work"),
    ],
  ];
}

// Only the administrator's address, typed-key and setup forms (including their
// provider guides) and the saved-client refusal can use implementation terms.
const adminOnlyMessages = new Set([
  "connections.byAddress.heading",
  "connections.byAddress.help",
  "connections.byAddress.helpNoList",
  "connections.key.enter",
  "connections.key.title",
  "connections.key.intro",
  "connections.key.save",
  "connections.setup.title",
  "connections.setup.intro",
  "connections.setup.introNoGuide",
  "connections.setup.returnAddress",
  "connections.setup.returnAddressHelp",
  "connections.setup.copy",
  "connections.setup.clientId",
  "connections.setup.clientSecret",
  "connections.setup.secretHelp",
  "connections.setup.secretSaved",
  "connections.setup.secretNeeded",
  "connections.setup.save",
  "connections.setup.saved",
  "connections.setup.remove",
  "connections.setup.removeTitle",
  "connections.setup.removeBody",
  "connections.setup.wait",
  "connections.setup.refused",
  "connections.services.setup.service-moved",
]);
const implementationTerms =
  /\b(?:mcp|oauth|tokens?|servers?|clients?)\b|令牌|服务器|客户端/i;

function vocabularyViolations(t: Translations): string[] {
  return connectionMessages(t)
    .filter(
      ([key, value]) =>
        !adminOnlyMessages.has(key) && implementationTerms.test(value),
    )
    .map(([key]) => key);
}

test("both languages supply the same connection texts, including the administrator's forms", () => {
  const keys = (t: Translations) =>
    connectionMessages(t)
      .map(([key]) => key)
      .sort();
  expect(keys(zhCN)).toEqual(keys(enUS));
});

test.each([enUS, zhCN])(
  "keeps implementation terms out of the reader's connection texts",
  (t) => {
    expect(vocabularyViolations(t)).toEqual([]);
  },
);

test.each([
  [enUS, "Ask the OAuth client."],
  [zhCN, "请检查服务器。"],
] as const)(
  "checks new nested and existing settings messages",
  (t, message) => {
    const changed = {
      ...t,
      settings: {
        ...t.settings,
        tools: {
          ...t.settings.tools,
          connection: {
            ...t.settings.tools.connection,
            removeBody: () => message,
          },
        },
      },
      connections: {
        ...t.connections,
        suggest: {
          ...t.connections.suggest,
          details: { explanation: message },
        },
        state: { ...t.connections.state, warningForAdmin: message },
        setup: { ...t.connections.setup, extra: { message } },
      },
    };
    expect(vocabularyViolations(changed).sort()).toEqual([
      "connections.setup.extra.message",
      "connections.state.warningForAdmin",
      "connections.suggest.details.explanation",
      "settings.tools.connection.removeBody",
    ]);
  },
);

test.each([enUS, zhCN])(
  "keeps the example pack’s service and vendor names out of connection copy",
  (dictionary) => {
    const names = new Set(
      exampleServices
        .flatMap((row) => [row.name, row.setup?.vendor, row.shared?.vendor])
        .filter((name) => name !== undefined),
    );
    for (const [key, value] of connectionMessages(dictionary)) {
      for (const name of names) {
        expect(value, key).not.toContain(name);
      }
    }
  },
);

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test } from "@rstest/core";

import type { Localized } from "@/core/connections/types";
import { enUS, zhCN, type Translations } from "@/core/i18n/locales";

const catalogue = JSON.parse(
  readFileSync(
    join(
      import.meta.dirname,
      "../../../../../backend/packages/harness/deerflow/mcp/service_catalog.json",
    ),
    "utf8",
  ),
) as {
  services: {
    id: string;
    description: Localized;
    icon: string;
    tools: Record<"company" | "personal" | "shared_synth", string[] | null>;
  }[];
};
test("every catalogue limit has a note in both languages and every image is bundled", () => {
  for (const service of catalogue.services) {
    expect(
      readFileSync(
        join(
          import.meta.dirname,
          "../../../../public/images/services",
          service.icon + ".svg",
        ),
        "utf8",
      ),
    ).toContain("<svg");
    for (const [kind, tools] of Object.entries(service.tools)) {
      if (!Array.isArray(tools)) continue;
      const key = kind === "shared_synth" ? "sharedSynth" : kind;
      for (const dictionary of [enUS, zhCN]) {
        const notes: Record<string, Record<string, string>> = dictionary
          .connections.limits;
        expect(notes[service.id]?.[key]).toBeTruthy();
      }
    }
  }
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
      "settings.tools.removeServerDescription",
      t.settings.tools.removeServerDescription,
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
  "connections.key.enter",
  "connections.key.title",
  "connections.key.intro",
  "connections.key.save",
  "connections.key.stripe.api_keyHelp",
  "connections.key.highlevel.tokenHelp",
  "connections.key.highlevel.location_idHelp",
  "connections.setup.title",
  "connections.setup.intro",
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
const setupGuide =
  /^connections\.setup\.(?:google|hubspot)\.(?:[1-9]\d*|note)$/;
const implementationTerms =
  /\b(?:mcp|oauth|tokens?|servers?|clients?)\b|令牌|服务器|客户端/i;

function vocabularyViolations(t: Translations): string[] {
  return connectionMessages(t)
    .filter(
      ([key, value]) =>
        !adminOnlyMessages.has(key) &&
        !setupGuide.test(key) &&
        implementationTerms.test(value),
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
        tools: { ...t.settings.tools, removeServerDescription: message },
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
      "settings.tools.removeServerDescription",
    ]);
  },
);

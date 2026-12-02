import { readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test } from "@rstest/core";

import type { Localized } from "@/core/connections/types";
import { enUS, zhCN } from "@/core/i18n/locales";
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
test.each([enUS, zhCN])(
  "keeps implementation terms out of the reader's connection texts",
  (t) => {
    const c = t.connections;
    const sentences = [
      ...Object.values(c.page),
      ...Object.values(c.companyView),
      ...Object.values(c.category),
      c.section,
      c.connect,
      c.connectHelp,
      c.reconnect,
      c.reconnectHelp,
      ...Object.values(c.row),
      ...Object.values(c.disconnect),
      ...Object.values(c.checkProblem),
      ...Object.values(c.card),
      ...Object.entries(c.state)
        .filter(([key]) => !key.endsWith("ForAdmin"))
        .map(([, v]) => v),
      ...Object.entries(c.refusals)
        .filter(([key]) => !key.endsWith("ForAdmin"))
        .map(([, v]) => v),
      c.unavailable.notice,
      c.unavailable.kept,
      t.backgroundTasks.description,
      t.backgroundTasks.emptyHint,
      t.agentInstances.connections.empty,
      t.synths.connections.callRefused.token("Work"),
    ];
    for (const sentence of sentences)
      expect(sentence).not.toMatch(
        /\b(?:mcp|oauth|tokens?|servers?|clients?)\b|令牌|服务器|客户端/i,
      );
  },
);

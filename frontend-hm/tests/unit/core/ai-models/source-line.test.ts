import { describe, expect, it } from "@rstest/core";

import {
  keysLine,
  saidOnce,
  searchLine,
  sourceLine,
  switchQuestion,
  topSentence,
  type SourceContext,
} from "@/core/ai-models/source-line";
import { aiModelsSchema, type AIModels } from "@/core/ai-models/types";
import { aiModelsEn as copy } from "@/core/i18n/locales/ai-models-en";

import {
  key,
  MODEL_PROVIDERS,
  PROVIDER,
  read,
  row,
  type CompanyKeyFixture,
} from "../../../fixtures/ai-models";

function context(
  keys: CompanyKeyFixture[] = [
    { id: "k1", provider: "quillworks", address: null, last_four: "AB12" },
  ],
  provider: string | null = "Northwind Hosting",
): SourceContext {
  return { copy, provider, keys, providers: MODEL_PROVIDERS };
}

const twoQuill: CompanyKeyFixture[] = [
  { id: "k1", provider: "quillworks", address: null, last_four: "AB12" },
  { id: "k2", provider: "quillworks", address: null, last_four: "CD34" },
  { id: "k3", provider: "tallmast", address: null, last_four: "EF56" },
];

function parsed(value: unknown): AIModels {
  return aiModelsSchema.parse(value);
}

describe("source line", () => {
  it("names the provider alone", () => {
    expect(sourceLine([PROVIDER], context())).toBe("From Northwind Hosting");
  });

  it("handles installations without public branding", () => {
    expect(sourceLine([PROVIDER], context(undefined, null))).toBe(
      "From your provider",
    );
  });

  it("names the provider, then the key", () => {
    expect(sourceLine([PROVIDER, key("k1", "quillworks")], context())).toBe(
      "From Northwind Hosting, then your Quillworks key",
    );
  });

  it("names the key, then the provider", () => {
    expect(sourceLine([key("k1", "quillworks"), PROVIDER], context())).toBe(
      "Your Quillworks key, then Northwind Hosting",
    );
  });

  it("names the key alone", () => {
    expect(sourceLine([key("k1", "quillworks")], context())).toBe(
      "Your Quillworks key",
    );
  });

  it("names two keys", () => {
    expect(
      sourceLine(
        [key("k1", "quillworks"), key("k3", "tallmast")],
        context(twoQuill.filter((item) => item.id !== "k2")),
      ),
    ).toBe("Your Quillworks key, then your Tallmast key");
  });

  it("distinguishes keys belonging to the same service", () => {
    expect(
      sourceLine(
        [key("k2", "quillworks"), key("k3", "tallmast")],
        context(twoQuill),
      ),
    ).toBe("Your Quillworks key ending in CD34, then your Tallmast key");
    expect(
      sourceLine(
        [key("k3", "tallmast"), key("k1", "quillworks")],
        context(twoQuill),
      ),
    ).toBe("Your Tallmast key, then your Quillworks key ending in AB12");
    expect(
      sourceLine(
        [key("k1", "quillworks"), key("k2", "quillworks")],
        context(twoQuill),
      ),
    ).toBe(
      "Your Quillworks key ending in AB12, then your Quillworks key ending in CD34",
    );
    expect(
      sourceLine([PROVIDER, key("k2", "quillworks")], context(twoQuill)),
    ).toBe("From Northwind Hosting, then your Quillworks key ending in CD34");
  });

  it("stops after two labels", () => {
    expect(
      sourceLine(
        [key("k3", "tallmast"), PROVIDER, key("k1", "quillworks")],
        context(twoQuill.filter((item) => item.id !== "k2")),
      ),
    ).toBe("Your Tallmast key, then Northwind Hosting");
  });

  it("names a key at a typed-in address by its host", () => {
    expect(
      sourceLine(
        [key("k9", null)],
        context([
          {
            id: "k9",
            provider: null,
            address: "https://models.example.test/v1",
            last_four: null,
          },
        ]),
      ),
    ).toBe("Your models.example.test key");
  });
});

describe("said once", () => {
  const paid = (name: string, extra = {}) =>
    row(name, { asked: [PROVIDER, key("k1", "quillworks")], ...extra });

  it("summarizes the majority in a seven-to-one split", () => {
    const rows = [
      ...["a", "b", "c", "d", "e", "f", "g"].map((name) => paid(name)),
      row("h", { asked: [key("k1", "quillworks")] }),
    ];
    const result = saidOnce(parsed(read(rows)).rows, context());
    expect(result.above).toBe(
      "From Northwind Hosting, then your Quillworks key, unless a model's row says something else.",
    );
    expect([...result.quiet]).toEqual(["a", "b", "c", "d", "e", "f", "g"]);
  });

  it("keeps pairs of labels inline", () => {
    const rows = [
      paid("a"),
      paid("b"),
      row("c", { asked: [key("k1", "quillworks")] }),
      row("d", { asked: [key("k1", "quillworks")] }),
    ];
    const result = saidOnce(parsed(read(rows)).rows, context());
    expect(result.above).toBeNull();
    expect(result.quiet.size).toBe(0);
  });

  it("uses insertion order to break a tie", () => {
    const own = (name: string) =>
      row(name, { asked: [key("k1", "quillworks")] });
    const rows = [
      own("a"),
      paid("b"),
      paid("c"),
      own("d"),
      own("e"),
      paid("f"),
    ];
    expect(saidOnce(parsed(read(rows)).rows, context()).above).toBe(
      "Your Quillworks key, unless a model's row says something else.",
    );
  });

  it("excludes disabled and unavailable models from grouping", () => {
    const rows = [
      paid("a"),
      paid("b"),
      paid("c", { on: false, switched_off: { by: "Robin Vale", at: null } }),
      paid("d", { answering: false }),
    ];
    const result = saidOnce(parsed(read(rows)).rows, context());
    expect(result.above).toBeNull();
    const more = [...rows, paid("e")];
    const again = saidOnce(parsed(read(more)).rows, context());
    expect(again.above).not.toBeNull();
    expect([...again.quiet]).toEqual(["a", "b", "e"]);
  });

  it("omits the shared label for a provider-only setup", () => {
    const rows = ["a", "b", "c"].map((name) => row(name));
    expect(saidOnce(parsed(read(rows)).rows, context([])).above).toBeNull();
  });
});

describe("top sentence", () => {
  const base = {
    hasKey: false,
    provider: "Northwind Hosting",
    notices: 0,
    silent: false,
    noneOn: false,
    searchSays: false,
  };

  it("introduces provider-only installations", () => {
    expect(topSentence(base, copy)).toBe(
      "Northwind Hosting set up the AI models people here can choose for a message. Nothing here needs doing.",
    );
    expect(topSentence({ ...base, provider: null }, copy)).toBe(
      "Your provider set up the AI models people here can choose for a message. Nothing here needs doing.",
    );
  });

  it("withholds reassurance for pending notices", () => {
    expect(topSentence({ ...base, notices: 1 }, copy)).toBe(
      "Northwind Hosting set up the AI models people here can choose for a message.",
    );
  });

  it("withholds reassurance for unavailable models", () => {
    expect(topSentence({ ...base, silent: true }, copy)).toBe(
      "Northwind Hosting set up the AI models people here can choose for a message.",
    );
  });

  it("accounts for disabled models and search issues", () => {
    expect(topSentence({ ...base, noneOn: true }, copy)).toMatch(/message\.$/);
    expect(topSentence({ ...base, searchSays: true }, copy)).toMatch(
      /message\.$/,
    );
  });

  it("describes automatic routing for company keys", () => {
    expect(topSentence({ ...base, hasKey: true, notices: 2 }, copy)).toBe(
      copy.top.general,
    );
  });
});

describe("switch question", () => {
  const ask = (people: number, agents: number, subagents = 0) =>
    switchQuestion(
      parsed(
        read([
          row("x", {
            people_last_30_days: people,
            custom_agents: agents,
            subagents,
          }),
        ]),
      ).rows[0]!,
      "Lumen 4 Flash",
      copy,
    );

  it("includes both counts in the prompt", () => {
    expect(ask(4, 2)).toBe(
      "4 people used it in the last 30 days, and 2 custom agents are set to it. They get Lumen 4 Flash until it is switched on again.",
    );
    expect(ask(1, 1)).toBe(
      "1 person used it in the last 30 days, and 1 custom agent is set to it. They get Lumen 4 Flash until it is switched on again.",
    );
  });

  it("asks with people only", () => {
    expect(ask(3, 0)).toBe(
      "3 people used it in the last 30 days. They get Lumen 4 Flash until it is switched on again.",
    );
  });

  it("asks with agents only", () => {
    expect(ask(0, 1)).toBe(
      "1 custom agent is set to it. It gets Lumen 4 Flash until it is switched on again.",
    );
    expect(ask(0, 5)).toBe(
      "5 custom agents are set to it. They get Lumen 4 Flash until it is switched on again.",
    );
  });

  it("skips confirmation for an idle model", () => {
    expect(ask(0, 0)).toBeNull();
  });

  it("ignores managed subagents when counting users", () => {
    expect(ask(0, 0, 3)).toBeNull();
  });
});

describe("lead rows", () => {
  it("says the keys' state", () => {
    const keys = [
      { id: "k1", provider: "quillworks", address: null, last_four: null },
    ];
    const line = (state: string, extra = {}) =>
      keysLine(
        parsed(read([row("a")], { keys: [{ id: "k1", state }], ...extra })),
        context(keys),
      );
    expect(line("working")).toBe("1 key · working");
    expect(line("at_limit")).toBe("Quillworks key is at its limit");
    expect(line("needs_replacing")).toBe("Quillworks key needs replacing");
    expect(line("working", { provider_keeps_keys: true })).toBe(
      "Kept by Northwind Hosting",
    );
    expect(keysLine(parsed(read([row("a")])), context([]))).toBe(
      "None · optional",
    );
  });

  it("respects the configured priority of search services", () => {
    const providers = [
      {
        provider: "openai",
        kind: "models" as const,
        source: "product" as const,
      },
      { provider: "serper", kind: "tools" as const, source: "none" as const },
      {
        provider: "exa",
        kind: "tools" as const,
        source: "environment" as const,
      },
      {
        provider: "tavily",
        kind: "tools" as const,
        source: "product" as const,
      },
    ];
    const names = (id: string) => ({ exa: "Exa", tavily: "Tavily" })[id] ?? id;
    expect(searchLine(providers, names, copy)).toBe("Exa");
    expect(searchLine(providers.slice(0, 2), names, copy)).toBe(
      "Built-in search",
    );
  });
});

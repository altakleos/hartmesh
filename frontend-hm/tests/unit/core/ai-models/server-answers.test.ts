import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { afterEach, describe, expect, it, rs } from "@rstest/core";

const server = rs.hoisted(() => ({ answer: () => new Response() }));
rs.mock("@/core/api/fetcher", () => ({ fetch: async () => server.answer() }));

import { AIModelsRefusal, switchModel } from "@/core/ai-models/api";
import { costText, goesSentence, rowLine } from "@/core/ai-models/companies";
import {
  editKey,
  loadChoices,
  type SavedKey,
  wayOf,
} from "@/core/ai-models/keys";
import { loadWhere } from "@/core/ai-models/where";
import { aiModelsEn } from "@/core/i18n/locales/ai-models-en";
import { chatOptionsEn } from "@/core/i18n/locales/chat-options-en";
import { loadChoice } from "@/core/models/chat-choice-api";
import { companiesSentence } from "@/core/models/where-text-goes";
import { loadWhoCanSee } from "@/core/who-can-see/api";

/** What the Gateway's own tests got from its routes: `support/page_answers.py`. */
const answers = JSON.parse(
  readFileSync(
    resolve(process.cwd(), "../contracts/where_text_goes_answers.v1.json"),
    "utf-8",
  ),
);
const en = { copy: aiModelsEn.companies, locale: "en-US" };
const signal = new AbortController().signal;
const given = (name: string, status = 200) => {
  server.answer = () => Response.json(answers[name], { status });
};
const streamed = (name: string) => {
  const { results } = answers[name];
  server.answer = () =>
    new Response(
      [...results, answers[name]].map((one) => JSON.stringify(one)).join("\n"),
    );
};
const saved = {
  id: "key",
  models: ["model-1"],
  version: 1,
} as unknown as SavedKey;

afterEach(() => {
  server.answer = () => new Response();
});

describe("the pages read what the server gives", () => {
  it("on each model, with each kind of cost", async () => {
    given("each_model");
    const where = await loadWhere("en-US", signal);
    const cost = (name: string) =>
      costText(where.models.get(name)!.cost, "Own", en, where.budget)?.text;
    expect([...where.models.keys()].map(cost)).toEqual([
      "A usual question costs about 2.5 times as much as with Own. The monthly budget runs out faster.",
      "A usual question costs about the same as with Own.",
      "A usual question costs much less than with Own.",
      "A usual question costs about 4 times as much as with Own. The monthly budget runs out faster.",
      expect.stringContaining("Direct"),
    ]);
    expect(goesSentence(where.models.get("nobody")!, en)).toBe(
      "What people write to it goes to Rillgate Works, and from there to other companies. It isn't known which ones.",
    );
    expect(where.included).toBe("Enough for all");
    expect(where.pricesOf).toBe("2026-01-02");
    expect(where.modelProviders.relay).toMatchObject({
      name: "Rillgate Works",
      passes_on: false,
    });
  });

  it("on a switch, done and refused", async () => {
    given("switched_off");
    expect((await switchModel("m", false, "en-US", [])).gone).toHaveLength(1);
    given("switched_on");
    expect((await switchModel("m", true, "en-US", [])).gone).toEqual([]);
    given("switch_refused", 409);
    const reason = await switchModel("m", true, "en-US", []).catch(
      (error: unknown) => error,
    );
    expect(reason).toBeInstanceOf(AIModelsRefusal);
    const { code, companies } = reason as AIModelsRefusal;
    expect([code, companies.length]).toEqual(["new_companies", 1]);
  });

  it("on a key's models", async () => {
    given("key_choices");
    const listing = {
      first: false,
      ...(await loadChoices(saved, "en-US", signal)),
    };
    const second = listing.models.find(({ id }) => id === "model-2")!;
    expect(rowLine(wayOf(listing, second)!, en)).toBe(
      "Chats go to Rillgate Works and Newcomer",
    );
    expect(second.adds).toEqual(["company:newcomer"]);
  });

  it.each([
    ["key_refused", { models: ["model-1", "model-2"] }],
    ["key_not_replaced", { key: "made-up-value" }],
  ])("on a key that isn't saved: %s", async (name, change) => {
    streamed(name);
    const item = { ...saved, models: ["model-1"] };
    if ("key" in change) item.models = ["model-1", "model-2"];
    const reason = await editKey(item, change, "en-US", signal, rs.fn()).catch(
      (error: unknown) => error,
    );
    expect(reason).toBeInstanceOf(AIModelsRefusal);
    expect(
      (reason as AIModelsRefusal).companies.map(({ name }) => name),
    ).toEqual(["Newcomer"]);
  });

  it("on who can see what", async () => {
    given("who_administrator");
    const parts = await loadWhoCanSee("en-US");
    expect(parts.map(({ id }) => id)).toEqual([
      "chats",
      "kept",
      "synths",
      "models",
      "others",
    ]);
    expect(
      new Set(parts.flatMap(({ blocks }) => blocks.map(({ kind }) => kind))),
    ).toEqual(
      new Set([
        "text",
        "handling",
        "companies",
        "note",
        "open_ai_models",
        "rows",
      ]),
    );
    given("who_person");
    expect(await loadWhoCanSee("en-US")).toHaveLength(5);
  });

  it("for each person, and on their choice", async () => {
    expect(companiesSentence(answers.each_person, chatOptionsEn)).toContain(
      "Rillgate Works, Fallowmere",
    );
    given("chat_kept");
    expect(await loadChoice("c")).toEqual({
      model_name: "large",
      mode: "ultra",
      kept: true,
      begins: false,
    });
    given("chat_begins");
    expect(await loadChoice("c")).toEqual({
      model_name: null,
      mode: null,
      kept: false,
      begins: true,
    });
  });
});

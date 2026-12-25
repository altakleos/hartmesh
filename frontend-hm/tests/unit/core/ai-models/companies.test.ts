import { describe, expect, it, rs } from "@rstest/core";

rs.mock("@/core/ai-models/api", () => ({}));

import {
  bringsText,
  costText,
  doneText,
  dropsText,
  factsOf,
  goesSentence,
  isCostly,
  keyAddsText,
  keyNamedText,
  known,
  readLine,
  rowLine,
  throughLine,
} from "@/core/ai-models/companies";
import { read, type ModelWhere } from "@/core/ai-models/where";
import { aiModelsEn } from "@/core/i18n/locales/ai-models-en";
import { aiModelsZh } from "@/core/i18n/locales/ai-models-zh";

import {
  BAY,
  company,
  ICE,
  type ModelCompanies,
  NEWCOMER,
  ONWARD,
  place,
  RELAY,
  STEADY,
  whereAnswer,
} from "../../../fixtures/model-companies";

const en = { copy: aiModelsEn.companies, locale: "en-US" };
const zh = { copy: aiModelsZh.companies, locale: "zh-CN" };

const whereOf = (models: Record<string, ModelCompanies>) =>
  read(whereAnswer(models) as Parameters<typeof read>[0]);
const of = (model: ModelCompanies): ModelWhere =>
  whereOf({ m: model }).models.get("m")!;

const OWNED = company("Twofold", { based_in: BAY, owner_in: ICE });
const FOREIGN = company("Halfknown", { owner_in: ICE });
const UNKNOWN = company("x", {
  id: "unknown",
  kind: "unknown",
  name: null,
});

describe("each kind of way", () => {
  it.each([
    [
      "one company alone",
      [[RELAY]],
      null,
      "What people write to it goes to Relayco.",
      null,
      "大家写给它的内容会发送给 Relayco。",
    ],
    [
      "one that passes on to a known one",
      [[RELAY, STEADY]],
      "Steady Works, based in Farshore",
      "What people write to it goes to Relayco and Steady Works.",
      "Steady Works，总部位于Farshore",
      "大家写给它的内容会发送给 Relayco 和 Steady Works。",
    ],
    [
      "with an owner elsewhere",
      [[RELAY, OWNED]],
      "Twofold, based in the Bay, but its owner is in Farshore",
      "What people write to it goes to Relayco and Twofold.",
      "Twofold，总部位于the Bay，但其母公司位于Farshore",
      "大家写给它的内容会发送给 Relayco 和 Twofold。",
    ],
    [
      "with an owner, and no head office known",
      [[RELAY, FOREIGN]],
      "Halfknown, its owner is in Farshore",
      "What people write to it goes to Relayco and Halfknown.",
      "Halfknown，其母公司位于Farshore",
      "大家写给它的内容会发送给 Relayco 和 Halfknown。",
    ],
    [
      "one of two in one country",
      [[RELAY, company("One", { based_in: BAY }), NEWCOMER]],
      "One of 2 companies, all based in the Bay",
      "What people write to it goes to Relayco, and from there to One or Newcomer.",
      "2 家公司之一，总部均位于the Bay",
      "大家写给它的内容会发送给 Relayco，再由它转给 One 或 Newcomer。",
    ],
    [
      "one of two, where one has an owner elsewhere",
      [[RELAY, OWNED, NEWCOMER]],
      "One of 2 companies",
      "What people write to it goes to Relayco, and from there to Twofold or Newcomer.",
      "2 家公司之一",
      "大家写给它的内容会发送给 Relayco，再由它转给 Twofold 或 Newcomer。",
    ],
    [
      "one that passes on to nobody known",
      [[RELAY, ONWARD]],
      "Goes on to other companies. It isn't known which ones",
      "What people write to it goes to Relayco, and from there to other companies. It isn't known which ones.",
      "会转交给其他公司，具体是哪些尚不清楚",
      "大家写给它的内容会发送给 Relayco，再由它转给其他公司，具体是哪些尚不清楚。",
    ],
    [
      "nobody known at all",
      [[UNKNOWN]],
      "It isn't known where the text goes",
      "It isn't known where the text goes that people write to it.",
      "尚不清楚内容会发送到哪里",
      "尚不清楚大家写给它的内容会发送到哪里。",
    ],
    [
      "two keys",
      [[RELAY, STEADY], [NEWCOMER]],
      "Steady Works, based in Farshore",
      "What people write to it goes to Relayco, Steady Works, and Newcomer.",
      "Steady Works，总部位于Farshore",
      "大家写给它的内容会发送给 Relayco、Steady Works 和 Newcomer。",
    ],
    [
      "two keys, one of which passes on to nobody known",
      [[NEWCOMER], [RELAY, ONWARD]],
      "Goes on to other companies. It isn't known which ones",
      "What people write to it goes to Newcomer. What people write to it goes to Relayco, and from there to other companies. It isn't known which ones.",
      "会转交给其他公司，具体是哪些尚不清楚",
      "大家写给它的内容会发送给 Newcomer。大家写给它的内容会发送给 Relayco，再由它转给其他公司，具体是哪些尚不清楚。",
    ],
  ])("%s", (_name, ways, row, sentence, rowZh, sentenceZh) => {
    const model = of({ ways });
    expect(rowLine(model, en)).toBe(row);
    expect(goesSentence(model, en)).toBe(sentence);
    expect(rowLine(model, zh)).toBe(rowZh);
    expect(goesSentence(model, zh)).toBe(sentenceZh);
  });
});

describe("the line above the list", () => {
  it("is there while all go through one, and one of them goes on", () => {
    expect(
      throughLine(
        whereOf({ a: { ways: [[RELAY]] }, b: { ways: [[RELAY, STEADY]] } }),
        en,
      ),
    ).toBe(
      "All of them go through Relayco. It is based in the Bay. Where a row names a second company, the text goes there, too.",
    );
  });
  it.each([
    ["nobody goes on", { a: { ways: [[RELAY]] } }],
    [
      "one goes elsewhere",
      { a: { ways: [[RELAY, STEADY]] }, b: { ways: [[NEWCOMER]] } },
    ],
  ])("is not there where %s", (_name, models) => {
    expect(throughLine(whereOf(models), en)).toBeNull();
  });
  it("says that a head office isn't known", () => {
    expect(
      throughLine(whereOf({ a: { ways: [[FOREIGN, STEADY]] } }), en),
    ).toContain(
      "It isn't known where it is based, but its owner is in Farshore.",
    );
  });
});

describe("the facts of a company", () => {
  const facts = (extra: Parameters<typeof company>[1], passesOn = false) =>
    Object.fromEntries(
      factsOf({ company: company("Relayco", extra), passesOn }, en),
    );

  it("say that nothing is known, of each one", () => {
    expect(facts({})).toEqual({
      "Based in": "Not known",
      "Handles it in": "Not known. It could be any country",
      "Trains AI with it": "Not known",
    });
  });
  it("leave out none that is missing beside others", () => {
    expect(
      facts({
        based_in: BAY,
        handles_in: { places: [BAY, ICE], mostly: false, note: null },
      }),
    ).toEqual({
      "Based in": "The Bay",
      "Handles it in": "The Bay and Farshore",
      "Trains AI with it": "Not known",
    });
  });
  it.each([
    [{ owner_in: ICE }, "Based in", "Not known, but its owner is in Farshore"],
    [
      { based_in: BAY, owner_in: ICE },
      "Based in",
      "The Bay, but its owner is in Farshore",
    ],
    [
      { handles_in: { places: [BAY], mostly: true, note: null } },
      "Handles it in",
      "Mostly the Bay, it says",
    ],
    [
      { handles_in: { places: [BAY], mostly: true, note: "Not support." } },
      "Handles it in",
      "Mostly the Bay, it says. Not support.",
    ],
    [
      { handles_in: { places: [BAY], mostly: false, note: "Not support." } },
      "Handles it in",
      "The Bay. Not support.",
    ],
    [
      { handles_in: { places: [], mostly: false, note: "Ask them." } },
      "Handles it in",
      "Not known. It could be any country. Ask them.",
    ],
    [{ trains: "no" }, "Trains AI with it", "Relayco says no"],
    [{ trains: "may" }, "Trains AI with it", "It may"],
    // A word this page doesn't know is no answer.
    [{ trains: "sometimes" }, "Trains AI with it", "Not known"],
    [
      { trains: null, trains_note: "Only what is rated." },
      "Trains AI with it",
      "Only what is rated.",
    ],
  ])("%j", (extra, label, text) => {
    expect(facts(extra)[label]).toBe(text);
  });
  it("say that a model provider passes on, where no company says which model it runs", () => {
    expect(facts({}, true)["Passes it on"]).toBe(
      "Yes, to other companies. Which ones can change",
    );
  });

  it("stand once for each company, with whom it gets the text from", () => {
    const { ways } = of({
      ways: [[RELAY, STEADY], [STEADY], [RELAY, ONWARD]],
    });
    expect(
      known(ways, en.copy).map(({ company: { name }, from }) => [name, from]),
    ).toEqual([
      ["Relayco", null],
      // Another key goes there first.
      ["Steady Works", null],
    ]);
  });
  it("were read on the oldest day, wherever the reader sits", () => {
    expect(readLine([RELAY, STEADY, NEWCOMER], en)).toBe(
      "From what the companies themselves publish, read on January 2, 2026.",
    );
    expect(readLine([NEWCOMER], en)).toBeNull();
  });
});

describe("the cost", () => {
  const step = (step: string, times: string | null = null, sooner = false) =>
    of({
      ways: [[RELAY]],
      cost: {
        step,
        times,
        prices_of: "2026-01-02",
        included_runs_out_sooner: sooner,
      },
    }).cost;
  it.each([
    ["much_less", "A usual question costs much less than with Slim."],
    ["quarter", "A usual question costs about a quarter as much as with Slim."],
    ["half", "A usual question costs about half as much as with Slim."],
    ["same", "A usual question costs about the same as with Slim."],
    [
      "half_more",
      "A usual question costs about half as much again as with Slim.",
    ],
  ])("%s", (name, text) => {
    expect(costText(step(name), "Slim", en)).toEqual({
      text,
      prices: "List prices of January 2, 2026.",
    });
    expect(isCostly(step(name))).toBe(false);
  });
  it("in times, and that the included use runs out sooner", () => {
    expect(costText(step("times", "2.5", true), "Slim", en)?.text).toBe(
      "A usual question costs about 2.5 times as much as with Slim. The included AI use runs out sooner.",
    );
    expect(costText(step("times", "7"), "Slim", zh)?.text).toBe(
      "一个普通问题的费用约为 Slim 的 7 倍。",
    );
    expect(isCostly(step("times", "2"))).toBe(true);
  });
  it("is who bills, or nothing", () => {
    const own = of({ ways: [[RELAY]], cost: { billed_by: "Quillworks" } }).cost;
    expect(costText(own, "Slim", en)).toEqual({
      text: "Quillworks bills your company for each answer.",
      prices: null,
    });
    expect(isCostly(own)).toBe(false);
    expect(costText(null, "Slim", en)).toBeNull();
  });
});

describe("the question at a switch", () => {
  const TWO = [[RELAY, STEADY, NEWCOMER]];
  it.each([
    [
      [[RELAY, STEADY]],
      [STEADY],
      "Everyone's chats can then go to Steady Works, based in Farshore,",
    ],
    [
      [[RELAY, OWNED]],
      [OWNED],
      "Everyone's chats can then go to Twofold, based in the Bay, but its owner is in Farshore,",
    ],
    [
      [[RELAY, company("Plain")]],
      [company("Plain")],
      "Everyone's chats can then go to Plain,",
    ],
    [
      [[NEWCOMER, STEADY]],
      [NEWCOMER, STEADY],
      "Everyone's chats can then go to Newcomer and Steady Works, too,",
    ],
    [
      TWO,
      [STEADY, NEWCOMER],
      "Everyone's chats can then go to Steady Works or Newcomer,",
    ],
    [
      [[RELAY, ONWARD]],
      [ONWARD],
      "Everyone's chats can then also go to other companies, and it isn't known which ones,",
    ],
    [
      [[RELAY, ONWARD]],
      [RELAY, ONWARD],
      "Everyone's chats can then go to Relayco and other companies that aren't known, too,",
    ],
  ])("%#", (ways, added, text) => {
    expect(bringsText(of({ ways }).ways, added, en)).toBe(text);
  });
  it("says who gets nothing more", () => {
    expect(dropsText([], en)).toBeNull();
    expect(dropsText([STEADY], en)).toBe(
      "From then on nobody's chats go to Steady Works. What it already has stays there.",
    );
    expect(dropsText([STEADY, ONWARD], en)).toBe(
      "From then on nobody's chats go to Steady Works and other companies that aren't known. What they already have stays there.",
    );
  });
  it("says afterwards what is so now", () => {
    const none = { added: [], gone: [] };
    // Nobody known has no name to be found there.
    for (const [added, names] of [
      [[STEADY, ONWARD], "Steady Works"],
      [[STEADY, NEWCOMER], "Steady Works and Newcomer"],
    ] as const) {
      expect(doneText("Bold", true, { added: [...added], gone: [] }, en)).toBe(
        `Bold is on. "Who can see what" names ${names} now.`,
      );
      expect(keyNamedText([...added], en)).toBe(
        `"Who can see what" names ${names} now.`,
      );
    }
    expect(keyNamedText([ONWARD], en)).toBeNull();
    expect(doneText("Bold", true, { added: [ONWARD], gone: [] }, en)).toBe(
      "Bold is on. People can choose it.",
    );
    expect(doneText("Bold", true, none, en)).toBe(
      "Bold is on. People can choose it.",
    );
    expect(doneText("Bold", false, none, en)).toBe(
      "Bold is off. Nobody here can use it.",
    );
    expect(doneText("Bold", false, { added: [], gone: [STEADY] }, en)).toBe(
      "Bold is off. Nobody's chats go to Steady Works now.",
    );
  });
  it("names a key's new companies above its button", () => {
    expect(keyAddsText([], en)).toBeNull();
    expect(keyAddsText([STEADY, NEWCOMER], en)).toBe(
      "Everyone's chats can then also go to Steady Works and Newcomer.",
    );
  });
});

it("keeps apart two ways of one company with other facts", () => {
  const other = {
    ...STEADY,
    trains: "may",
    based_in: place("CC", "Elsewhere"),
  };
  const { ways } = of({ ways: [[RELAY, STEADY], [other]] });
  expect(known(ways, en.copy)).toHaveLength(3);
});

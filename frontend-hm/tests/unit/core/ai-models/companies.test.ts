import { describe, expect, it, rs } from "@rstest/core";

rs.mock("@/core/ai-models/api", () => ({}));

import {
  besideHelp,
  besideText,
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
      "Chats go to Relayco",
      "What people write to it goes to Relayco.",
      "对话会发送给 Relayco",
      "大家写给它的内容会发送给 Relayco。",
    ],
    [
      "one that passes on to a known one",
      [[RELAY, STEADY]],
      "Chats go to Relayco and Steady Works",
      "What people write to it goes to Relayco and Steady Works.",
      "对话会发送给 Relayco 和 Steady Works",
      "大家写给它的内容会发送给 Relayco 和 Steady Works。",
    ],
    [
      "with an owner elsewhere",
      [[RELAY, OWNED]],
      "Chats go to Relayco and Twofold",
      "What people write to it goes to Relayco and Twofold.",
      "对话会发送给 Relayco 和 Twofold",
      "大家写给它的内容会发送给 Relayco 和 Twofold。",
    ],
    [
      "with an owner, and no head office known",
      [[RELAY, FOREIGN]],
      "Chats go to Relayco and Halfknown",
      "What people write to it goes to Relayco and Halfknown.",
      "对话会发送给 Relayco 和 Halfknown",
      "大家写给它的内容会发送给 Relayco 和 Halfknown。",
    ],
    [
      "one of two in one country",
      [[RELAY, company("One", { based_in: BAY }), NEWCOMER]],
      "Chats go to Relayco and other companies",
      "What people write to it goes to Relayco, and from there to One or Newcomer.",
      "对话会发送给 Relayco 和其他公司",
      "大家写给它的内容会发送给 Relayco，再由它转给 One 或 Newcomer。",
    ],
    [
      "one of two, where one has an owner elsewhere",
      [[RELAY, OWNED, NEWCOMER]],
      "Chats go to Relayco and other companies",
      "What people write to it goes to Relayco, and from there to Twofold or Newcomer.",
      "对话会发送给 Relayco 和其他公司",
      "大家写给它的内容会发送给 Relayco，再由它转给 Twofold 或 Newcomer。",
    ],
    [
      "one that passes on to nobody known",
      [[RELAY, ONWARD]],
      "Chats go to Relayco and other companies",
      "What people write to it goes to Relayco, and from there to other companies. It isn't known which ones.",
      "对话会发送给 Relayco 和其他公司",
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
      "Chats go to Relayco and other companies",
      "What people write to it goes to Relayco, Steady Works, and Newcomer.",
      "对话会发送给 Relayco 和其他公司",
      "大家写给它的内容会发送给 Relayco、Steady Works 和 Newcomer。",
    ],
    [
      "two keys, one of which passes on to nobody known",
      [[NEWCOMER], [RELAY, ONWARD]],
      "Chats go to Newcomer and other companies",
      "What people write to it goes to Newcomer. What people write to it goes to Relayco, and from there to other companies. It isn't known which ones.",
      "对话会发送给 Newcomer 和其他公司",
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

describe("under a model's name", () => {
  const THIRD = company("Third Yard");
  it.each([
    [
      "one of several, the one that built it among them",
      { ways: [[RELAY, STEADY, NEWCOMER]], maker: NEWCOMER },
      "Chats go to Relayco, then Newcomer or others",
      "对话会发送给 Relayco，再转给 Newcomer 或其他公司",
    ],
    [
      "one of several, with another key beside it",
      { ways: [[RELAY, STEADY, NEWCOMER], [THIRD]], maker: NEWCOMER },
      "Chats go to Relayco and other companies",
      "对话会发送给 Relayco 和其他公司",
    ],
    [
      "the one that built it is the only one that follows",
      { ways: [[RELAY, NEWCOMER]], maker: NEWCOMER },
      "Chats go to Relayco and Newcomer",
      "对话会发送给 Relayco 和 Newcomer",
    ],
    [
      "two keys, each to one company",
      { ways: [[RELAY], [STEADY]] },
      "Chats go to Relayco and Steady Works",
      "对话会发送给 Relayco 和 Steady Works",
    ],
    [
      "two keys to the same company",
      { ways: [[RELAY], [RELAY]] },
      "Chats go to Relayco",
      "对话会发送给 Relayco",
    ],
    [
      "two keys, one to nobody known",
      { ways: [[RELAY], [UNKNOWN]] },
      "Chats go to Relayco and other companies",
      "对话会发送给 Relayco 和其他公司",
    ],
  ])("%s", (_name, model, text, chinese) => {
    expect(rowLine(of(model), en)).toBe(text);
    expect(rowLine(of(model), zh)).toBe(chinese);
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
  it("tell one of several, which may not get the text, from one that does", () => {
    const maybe = (...ways: ModelCompanies["ways"]) =>
      known(of({ ways }).ways, en.copy).map((one) => !!one.maybe);
    expect(maybe([RELAY, STEADY, NEWCOMER])).toEqual([false, true, true]);
    expect(maybe([RELAY, STEADY])).toEqual([false, false]);
    // By another key it does get it.
    expect(maybe([RELAY, STEADY, NEWCOMER], [RELAY, STEADY])).toEqual([
      false,
      false,
      true,
    ]);
  });
  it("were read on the oldest day, wherever the reader sits", () => {
    expect(readLine([RELAY, STEADY], en)).toBe(
      "From what the companies themselves publish, read on January 2, 2026.",
    );
  });
  it("without a day for one of them say so, and lend it no other's", () => {
    expect(readLine([RELAY, STEADY, NEWCOMER], en)).toBe(
      "From what the companies themselves publish, read on January 2, 2026. For Newcomer, it isn't known when that was read.",
    );
    expect(readLine([RELAY, NEWCOMER], zh)).toBe(
      "依据各公司自行公布的信息，查阅日期：2026年2月3日。Newcomer 的信息何时查阅，尚不清楚。",
    );
    expect(readLine([NEWCOMER], en)).toBe(
      "From what the companies themselves publish. It isn't known when that was read.",
    );
    // Nothing was read of a company without a file.
    expect(readLine([ONWARD], en)).toBeNull();
    expect(readLine([company("bare", { kind: "provider" })], en)).toBeNull();
  });
});

describe("the cost", () => {
  const priced = (step: string, times: string, costly = false) =>
    of({
      ways: [[RELAY]],
      cost: { step, times, costly, prices_of: "2026-01-02" },
    }).cost;
  it.each([
    ["much_less", "A usual question costs much less than with Slim."],
    ["quarter", "A usual question costs about a quarter as much as with Slim."],
    ["half", "A usual question costs about half as much as with Slim."],
    ["same", "A usual question costs about the same as with Slim."],
  ])("%s", (name, text) => {
    // A budget is no matter where a model costs about as much, or less.
    expect(costText(priced(name, "0.4"), "Slim", en, true)).toEqual({
      text,
      prices: "Prices as of January 2, 2026.",
    });
  });
  it("in times, and that the budget runs out faster where there is one", () => {
    const more = priced("times", "1.3");
    expect(costText(more, "Slim", en, true)?.text).toBe(
      "A usual question costs about 1.3 times as much as with Slim. The monthly budget runs out faster.",
    );
    expect(costText(more, "Slim", en, false)?.text).toBe(
      "A usual question costs about 1.3 times as much as with Slim.",
    );
    expect(costText(more, "Slim", zh, true)).toEqual({
      text: "一个普通问题的费用约为 Slim 的 1.3 倍。每月预算会更快用完。",
      prices: "价格截至 2026年1月2日。",
    });
  });
  it("asks first where the server says so, whatever the number", () => {
    expect(isCostly(priced("times", "1.7"))).toBe(false);
    expect(isCostly(priced("times", "1.8", true))).toBe(true);
    expect(isCostly(null)).toBe(false);
  });
  it("is who bills, or nothing", () => {
    const own = of({ ways: [[RELAY]], cost: { billed_by: "Quillworks" } }).cost;
    expect(costText(own, "Slim", en, true)).toEqual({
      text: "Quillworks bills your company for each answer.",
      prices: null,
    });
    expect(isCostly(own)).toBe(false);
    expect(costText(null, "Slim", en, true)).toBeNull();
    expect(besideText(own, false, en)).toBeNull();
    expect(besideText(null, false, en)).toBeNull();
  });
  it("stands beside each switch, and is said to who hears it", () => {
    const bold = priced("times", "4.5", true);
    expect(besideText(bold, false, en)).toEqual({
      shown: "4.5×",
      spoken: "Costs about 4.5 times as much as the default model",
    });
    expect(besideText(bold, false, zh)).toEqual({
      shown: "4.5×",
      spoken: "费用约为默认模型的 4.5 倍",
    });
    expect(besideText(priced("same", "1"), true, en)).toEqual({
      shown: "1×",
      spoken: "What the others are compared with",
    });
  });
  it("is explained above the list, with the oldest day", () => {
    const priced = (...days: (string | null)[]) =>
      read(
        whereAnswer(
          Object.fromEntries(
            days.map((prices_of, n) => [
              `m${n}`,
              {
                ways: [[RELAY]],
                cost: { step: "same", times: "1", costly: false, prices_of },
              },
            ]),
          ),
        ) as Parameters<typeof read>[0],
      );
    const old = priced("2026-03-04", "2026-01-02");
    const plain =
      "Switch one off and nobody here can use it. **2×** means a question costs about twice as much as with the default model.";
    expect(besideHelp(old, en)).toBe(`${plain} Prices as of January 2, 2026.`);
    expect(besideHelp({ ...old, budget: true }, en)).toBe(
      "Switch one off and nobody here can use it. **2×** means a question costs about twice as much as with the default model, so the budget runs out faster. Prices as of January 2, 2026.",
    );
    expect(besideHelp({ ...old, budget: true }, zh)).toBe(
      "关闭某个模型后，这里的任何人都无法使用它。**2×** 表示一个问题的费用约为默认模型的两倍，因此预算会更快用完。价格截至 2026年1月2日。",
    );
    // One without a day: no day is said that isn't true of all.
    expect(besideHelp(priced("2026-01-02", null), en)).toBe(plain);
  });
});

describe("the question at a switch", () => {
  const TWO = [[RELAY, STEADY, NEWCOMER]];
  it.each([
    [
      [[RELAY, STEADY]],
      [STEADY],
      "Everyone's chats can then go to Steady Works, based in Farshore,",
      "之后，所有人的对话都可能发送给 Steady Works（总部位于Farshore），",
    ],
    [
      [[RELAY, OWNED]],
      [OWNED],
      "Everyone's chats can then go to Twofold, based in the Bay, but its owner is in Farshore,",
      "之后，所有人的对话都可能发送给 Twofold（总部位于the Bay，但其母公司位于Farshore），",
    ],
    [
      [[RELAY, company("Plain")]],
      [company("Plain")],
      "Everyone's chats can then go to Plain,",
      "之后，所有人的对话都可能发送给 Plain，",
    ],
    [
      [[NEWCOMER, STEADY]],
      [NEWCOMER, STEADY],
      "Everyone's chats can then go to Newcomer and Steady Works, too,",
      "之后，所有人的对话也都可能发送给 Newcomer 和 Steady Works，",
    ],
    [
      TWO,
      [STEADY, NEWCOMER],
      "Everyone's chats can then go to Steady Works or Newcomer,",
      "之后，所有人的对话都可能发送给 Steady Works 或 Newcomer，",
    ],
    [
      [[RELAY, ONWARD]],
      [ONWARD],
      "Everyone's chats can then also go to other companies, and it isn't known which ones,",
      "之后，所有人的对话还可能被转交给其他公司，具体是哪些尚不清楚，",
    ],
    [
      [[RELAY, ONWARD]],
      [RELAY, ONWARD],
      "Everyone's chats can then go to Relayco and other companies that aren't known, too,",
      "之后，所有人的对话也都可能发送给 Relayco 和尚不清楚的其他公司，",
    ],
    [
      [[company("Plainhost", { kind: "provider" })]],
      [company("Plainhost", { kind: "provider" })],
      "Everyone's chats can then go to Plainhost,",
      "之后，所有人的对话都可能发送给 Plainhost，",
    ],
    [
      [[company("box.test", { kind: "address" })]],
      [company("box.test", { kind: "address" })],
      "Everyone's chats can then go to box.test,",
      "之后，所有人的对话都可能发送给 box.test，",
    ],
  ])("%#", (ways, added, text, chinese) => {
    expect(bringsText(of({ ways }).ways, added, en)).toBe(text);
    expect(bringsText(of({ ways }).ways, added, zh)).toBe(chinese);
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

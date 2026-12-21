import { describe, expect, it } from "@rstest/core";

import { enUS, zhCN } from "@/core/i18n/locales";
import type { ChatModelsTranslations } from "@/core/i18n/locales/chat-models-en";

const NAME = "Orchard XL";

/** Every entry as the reader sees it, with a model's name filled in. */
function rendered(copy: ChatModelsTranslations): Record<string, string> {
  return {
    substitution: copy.substitution(NAME, "Blue"),
    noPictures: copy.noPictures(NAME, "Blue"),
    discontinued: copy.discontinued(NAME, "Blue"),
    scheduledFailure: copy.scheduledFailure,
    defaultMark: copy.defaultMark,
    notAnsweringMark: copy.notAnsweringMark,
    option: copy.option(NAME, [copy.defaultMark, copy.notAnsweringMark]),
    notAnsweringLine: copy.notAnsweringLine(NAME),
    unanswered: copy.unanswered,
    notAccepted: copy.notAccepted(NAME),
    tooLong: copy.tooLong(NAME),
    noModel: copy.noModel,
    stillWorking: copy.stillWorking,
  };
}

describe("chat model words", () => {
  it("English and Chinese share each key", () => {
    const english = rendered(enUS.chatModels);
    const chinese = rendered(zhCN.chatModels);
    expect(Object.keys(chinese)).toEqual(Object.keys(english));
    expect(Object.keys(english)).toEqual(Object.keys(enUS.chatModels));
    for (const [key, text] of Object.entries(chinese)) {
      expect(text.trim(), key).not.toBe("");
      expect(text, key).not.toBe(english[key]);
    }
  });

  it("fills the model's name into its sentence whole", () => {
    for (const copy of [enUS.chatModels, zhCN.chatModels]) {
      for (const text of [
        copy.notAnsweringLine(NAME),
        copy.notAccepted(NAME),
        copy.tooLong(NAME),
      ])
        expect(text).toContain(NAME);
    }
  });

  it("English copy avoids plumbing vocabulary", () => {
    for (const [key, text] of Object.entries(rendered(enUS.chatModels)))
      expect(text, key).not.toMatch(
        /quota|\bLLM\b|credential|provider|config|api key|fallback/i,
      );
  });

  it("Chinese copy says 你, never 您", () => {
    const all = Object.values(rendered(zhCN.chatModels)).join("\n");
    expect(all).not.toContain("您");
    expect(zhCN.chatModels.unanswered).toContain("你的");
  });
});

import { describe, expect, it } from "@rstest/core";

import { aiModelsEn } from "@/core/i18n/locales/ai-models-en";
import { aiModelsZh } from "@/core/i18n/locales/ai-models-zh";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

function leaves(value: unknown, path = ""): [string, unknown][] {
  if (value && typeof value === "object")
    return Object.entries(value).flatMap(([key, item]) =>
      leaves(item, path ? `${path}.${key}` : key),
    );
  return [[path, value]];
}

const placeholders = (text: string) =>
  [...text.matchAll(/\{(\w+)\}/g)].map((match) => match[1]).sort();

const en = new Map(leaves(aiModelsEn));
const zh = new Map(leaves(aiModelsZh));

describe("AI models locale entries", () => {
  it("are joined to both languages", () => {
    expect(aiModelsEn).toMatchObject(enUS.aiModels);
    expect(enUS.aiModels).not.toHaveProperty("source");
    expect(aiModelsZh).toMatchObject(zhCN.aiModels);
    expect(zhCN.aiModels.company).not.toHaveProperty("failure");
  });

  it("matches keys and placeholders across locales", () => {
    expect([...zh.keys()]).toEqual([...en.keys()]);
    for (const [path, text] of [...en, ...zh]) {
      const other = zh.get(path);
      expect(typeof other, path).toBe("string");
      expect((other as string).trim(), path).not.toBe("");
      expect(placeholders(other as string), path).toEqual(
        placeholders(text as string),
      );
    }
  });

  it("builds no entry from another: each is one whole string", () => {
    for (const [path, text] of [...en, ...zh])
      expect(typeof text, path).toBe("string");
  });

  it("uses plain English throughout the section", () => {
    const forbidden =
      /API key|fallback|endpoint|quota|base URL|credential|\bLLM\b|DeerFlow|config|'s \{|\}'s/i;
    for (const [path, text] of en) {
      // The account belongs to the company, never to the substituted name.
      expect(
        forbidden.test(
          (text as string)
            .replace("company's {name} account", "")
            // Whose models answer, in the two sentences above the list.
            .replace("{provider}'s models answer", ""),
        ),
        path,
      ).toBe(false);
      // "provider" stands only in "model provider", "your provider" or a name.
      const bare = (text as string)
        .replace(/\{provider\}|\{modelProvider\}/g, "")
        .replace(/model provider|your provider/gi, "");
      expect(/provider/i.test(bare), path).toBe(false);
    }
  });

  it("addresses the reader as 你 in Chinese", () => {
    for (const [path, text] of zh)
      expect(text, path).not.toMatch(
        /您|凭据|端点|配额|API\s*密钥|大语言模型|配置/,
      );
  });
});

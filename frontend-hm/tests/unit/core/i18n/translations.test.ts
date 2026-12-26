import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "@rstest/core";

import { enUS, zhCN } from "@/core/i18n/locales";
import { channelsTranslations } from "@/core/i18n/locales/channels";
import { chineseWords } from "@/core/i18n/locales/chinese-words";
import { synthSettingsTranslations } from "@/core/i18n/locales/synth-settings";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";
import { loadTranslations } from "@/core/i18n/translations";

describe("core copy loading", () => {
  it("loads only the requested overseas and domestic copy, in the deployment's name", async () => {
    const [english, chinese] = await Promise.all([
      loadTranslations("en-US", "Acme Assist"),
      loadTranslations("zh-CN", "Acme Assist"),
    ]);
    expect(channelsTranslations("en-US", "Acme Assist").descriptions.buzz).toBe(
      "Buzz channels and direct messages through your Acme Assist agent.",
    );
    expect(channelsTranslations("zh-CN", "Acme Assist").descriptions.buzz).toBe(
      "通过 Acme Assist 智能体接收 Buzz 频道消息和私聊。",
    );
    expect(english.pages.appName).toBe("Acme Assist");
    expect(english.workspace.about).toBe("About Acme Assist");
    expect(chinese.workspace.about).toBe("关于 Acme Assist");
  });

  it("keeps file names and sizes consistent across chat and the file browser", () => {
    expect(enUS.files.title).toBe(workspaceFilesTranslations("en-US").personal);
    expect(zhCN.files.title).toBe(workspaceFilesTranslations("zh-CN").personal);
    expect(enUS.files.smallSize).toBe(
      workspaceFilesTranslations("en-US").smallSize,
    );
    expect(zhCN.files.smallSize).toBe(
      workspaceFilesTranslations("zh-CN").smallSize,
    );
  });

  it("has every Chinese word outside the dictionary once that is loaded", async () => {
    await loadTranslations("zh-CN", "Acme Assist");
    expect(Object.keys(chineseWords).sort()).toEqual([
      "companySetup",
      "jobServices",
      "synthSettings",
      "synthStart",
      "workspaceFiles",
    ]);
  });

  it("fails a test that reads Chinese words before they are loaded", () => {
    const loaded = chineseWords.synthSettings;
    delete chineseWords.synthSettings;
    try {
      expect(() => synthSettingsTranslations("zh-CN")).toThrow(
        'Import "@/core/i18n/locales/zh-CN"',
      );
      expect(synthSettingsTranslations("en-US").briefMemory).toBeTruthy();
    } finally {
      chineseWords.synthSettings = loaded;
    }
  });

  it("names the product HartMesh when the deployment names nothing", () => {
    expect(enUS.pages.appName).toBe("HartMesh");
    expect(zhCN.pages.appName).toBe("HartMesh");
  });

  it("never names the framework the product is built on", () => {
    // The source, so formatters are covered too: every name in the copy is
    // the one the deployment configured.
    for (const file of ["en-US.ts", "zh-CN.ts"]) {
      const source = readFileSync(
        join(import.meta.dirname, "../../../../src/core/i18n/locales", file),
        "utf8",
      );
      expect(source).not.toMatch(/deer ?flow|🦌/i);
    }
  });
});

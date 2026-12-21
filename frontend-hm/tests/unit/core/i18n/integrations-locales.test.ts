import { expect, it } from "@rstest/core";

import { enUS } from "@/core/i18n/locales/en-US-base";
import {
  integrationsEn,
  integrationsZh,
} from "@/core/i18n/locales/integrations";
import { zhCN } from "@/core/i18n/locales/zh-CN";

it("keeps integration prompts out of the shell in both languages", () => {
  for (const t of [enUS, zhCN]) {
    expect(t.settings).not.toHaveProperty("integrations");
    expect(t.settings.sections.integrations).toBeTruthy();
  }
});

it("uses the current product for every integration page", () => {
  for (const copy of [integrationsEn, integrationsZh]) {
    const first = copy("Example One").lark;
    const second = copy("Example Two").lark;
    expect(first.authStarted).toContain("Example One");
    expect(second.authStarted).toContain("Example Two");
    expect(second.authStarted).not.toContain("Example One");
    expect(second.skillsInstalled(3, 7)).toContain("3/7");
  }
});

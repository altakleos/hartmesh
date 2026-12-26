import type { Locale } from "../locale";

import type { companySetupEn } from "./company-setup-en";
import type { synthSettingsEnUS, workspaceFilesEnUS } from "./en-US";
import type { JobServicesCopy } from "./job-services-en";
import type { SynthStartCopy } from "./synth-start-en";

/**
 * The Chinese words that are not part of `Translations`. `zh-CN.ts` puts them
 * here as it loads, and the provider waits for it before anything is shown in
 * Chinese. Read them with `localeWords`: a static import of `zh-CN` puts the
 * whole dictionary on English pages.
 */
export const chineseWords: {
  companySetup?: typeof companySetupEn;
  jobServices?: JobServicesCopy;
  synthStart?: SynthStartCopy;
  synthSettings?: typeof synthSettingsEnUS;
  workspaceFiles?: typeof workspaceFilesEnUS;
} = {};

/**
 * The words of one kind in the reader's language. On a page the Chinese words
 * are there before anything is shown; a test that asks without having loaded
 * them would pass or fail on the English ones, so it is told instead.
 */
export function localeWords<Name extends keyof typeof chineseWords>(
  locale: Locale,
  name: Name,
  english: NonNullable<(typeof chineseWords)[Name]>,
): NonNullable<(typeof chineseWords)[Name]> {
  if (locale !== "zh-CN") return english;
  const chinese = chineseWords[name];
  if (chinese) return chinese;
  if (process.env.NODE_ENV === "test")
    throw new Error(
      `The Chinese ${name} words are not loaded. Import "@/core/i18n/locales/zh-CN" in this test.`,
    );
  return english;
}

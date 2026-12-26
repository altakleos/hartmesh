import type { companySetupEn } from "./company-setup-en";
import type { synthSettingsEnUS, workspaceFilesEnUS } from "./en-US";
import type { JobServicesCopy } from "./job-services-en";
import type { SynthStartCopy } from "./synth-start-en";

/**
 * The Chinese words that are not part of `Translations`. `zh-CN.ts` puts them
 * here as it loads, and the provider waits for it before anything is shown in
 * Chinese. Read them from here: a static import of `zh-CN` puts the whole
 * dictionary on English pages.
 */
export const chineseWords: {
  companySetup?: typeof companySetupEn;
  jobServices?: JobServicesCopy;
  synthStart?: SynthStartCopy;
  synthSettings?: typeof synthSettingsEnUS;
  workspaceFiles?: typeof workspaceFilesEnUS;
} = {};

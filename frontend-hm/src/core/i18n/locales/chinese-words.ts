import type { synthSettingsEnUS, workspaceFilesEnUS } from "./en-US";

/**
 * The Chinese words that are not part of `Translations`. `zh-CN.ts` puts them
 * here as it loads, and the provider waits for it before anything is shown in
 * Chinese. Read them from here: a static import of `zh-CN` puts the whole
 * dictionary on English pages.
 */
export const chineseWords: {
  synthSettings?: typeof synthSettingsEnUS;
  workspaceFiles?: typeof workspaceFilesEnUS;
} = {};

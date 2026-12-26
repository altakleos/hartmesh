import type { Locale } from "../locale";

import { chineseWords } from "./chinese-words";
import { workspaceFilesEnUS } from "./en-US";

export { workspaceFilesEnUS } from "./en-US";

export function workspaceFilesTranslations(locale: Locale) {
  return locale === "zh-CN"
    ? (chineseWords.workspaceFiles ?? workspaceFilesEnUS)
    : workspaceFilesEnUS;
}

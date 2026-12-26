import type { Locale } from "../locale";

import { chineseWords } from "./chinese-words";
import { synthSettingsEnUS } from "./en-US";

export function synthSettingsTranslations(locale: Locale) {
  return locale === "zh-CN"
    ? (chineseWords.synthSettings ?? synthSettingsEnUS)
    : synthSettingsEnUS;
}

import type { Locale } from "../locale";

import { localeWords } from "./chinese-words";
import { synthSettingsEnUS } from "./en-US";

export function synthSettingsTranslations(locale: Locale) {
  return localeWords(locale, "synthSettings", synthSettingsEnUS);
}

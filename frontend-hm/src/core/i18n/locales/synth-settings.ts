import type { Locale } from "../locale";

import { synthSettingsEnUS } from "./en-US";
import { synthSettingsZhCN } from "./zh-CN";

export function synthSettingsTranslations(locale: Locale) {
  return locale === "zh-CN" ? synthSettingsZhCN : synthSettingsEnUS;
}

import { aiModelsEn } from "@/core/i18n/locales/ai-models-en";
import { aiModelsZh } from "@/core/i18n/locales/ai-models-zh";

// Imported only from the dynamically loaded settings section.
export function modelSettingsCopy(locale: string) {
  return locale === "zh-CN" ? aiModelsZh : aiModelsEn;
}

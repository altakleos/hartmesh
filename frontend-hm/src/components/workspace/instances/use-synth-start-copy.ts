import { useI18n } from "@/core/i18n/hooks";
import { synthStartEn } from "@/core/i18n/locales/synth-start-en";
import { synthStartZh } from "@/core/i18n/locales/synth-start-zh";

/** The words of the pages that make a synth. */
export function useSynthStartCopy() {
  const { locale } = useI18n();
  return locale === "zh-CN" ? synthStartZh : synthStartEn;
}

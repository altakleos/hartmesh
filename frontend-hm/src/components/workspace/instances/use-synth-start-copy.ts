import { useI18n } from "@/core/i18n/hooks";
import { chineseWords } from "@/core/i18n/locales/chinese-words";
import { synthStartEn } from "@/core/i18n/locales/synth-start-en";

/** The words of the pages that make a synth. */
export function useSynthStartCopy() {
  const { locale } = useI18n();
  return locale === "zh-CN"
    ? (chineseWords.synthStart ?? synthStartEn)
    : synthStartEn;
}

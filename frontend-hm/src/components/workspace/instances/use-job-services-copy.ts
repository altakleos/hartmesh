import { useI18n } from "@/core/i18n/hooks";
import { chineseWords } from "@/core/i18n/locales/chinese-words";
import { jobServicesEn } from "@/core/i18n/locales/job-services-en";

/** The words for the services a synth's job needs. */
export function useJobServicesCopy() {
  const { locale } = useI18n();
  return locale === "zh-CN"
    ? (chineseWords.jobServices ?? jobServicesEn)
    : jobServicesEn;
}

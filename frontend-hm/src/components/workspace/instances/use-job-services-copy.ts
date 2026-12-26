import { useI18n } from "@/core/i18n/hooks";
import { jobServicesEn } from "@/core/i18n/locales/job-services-en";
import { jobServicesZh } from "@/core/i18n/locales/job-services-zh";

/** The words for the services a synth's job needs. */
export function useJobServicesCopy() {
  const { locale } = useI18n();
  return locale === "zh-CN" ? jobServicesZh : jobServicesEn;
}

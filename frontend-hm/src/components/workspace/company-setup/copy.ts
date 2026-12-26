import { useI18n } from "@/core/i18n/hooks";
import { localeWords } from "@/core/i18n/locales/chinese-words";
import { companySetupEn } from "@/core/i18n/locales/company-setup-en";

export function useCompanySetupCopy() {
  const { t, locale } = useI18n();
  return {
    copy: localeWords(locale, "companySetup", companySetupEn),
    product: t.pages.appName,
    locale,
  };
}

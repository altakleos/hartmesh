import { useI18n } from "@/core/i18n/hooks";
import { companySetupEn } from "@/core/i18n/locales/company-setup-en";
import { companySetupZh } from "@/core/i18n/locales/company-setup-zh";

export function useCompanySetupCopy() {
  const { t, locale } = useI18n();
  return {
    copy: locale === "zh-CN" ? companySetupZh : companySetupEn,
    product: t.pages.appName,
    locale,
  };
}

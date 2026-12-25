import { useStorageCopy } from "@/core/file-areas/storage-copy";
import { useI18n } from "@/core/i18n/hooks";
import { peopleEn } from "@/core/i18n/locales/people-en";
import { peopleZh } from "@/core/i18n/locales/people-zh";
import type { Who } from "@/core/people/accounts";

/** Margins that do not grow with large text, or a button leaves its block. */
export const TIGHT = "[--spacing:4px]";

/**
 * The words alone, which ask the server nothing: ``usePeopleCopy`` also reads
 * who the provider is, and asks again as each user of it appears.
 */
export function usePeopleWords() {
  return useI18n().locale === "zh-CN" ? peopleZh : peopleEn;
}

/** The words of this page, which only its own part of Settings loads. */
export function usePeopleCopy() {
  const { t, locale } = useI18n();
  const { provider, providerName, supportURL } = useStorageCopy("files");
  const copy = usePeopleWords();
  // To begin a sentence with. A name stays as it is written.
  const providerFirst =
    provider === t.agentInstances.providerFallback
      ? provider.charAt(0).toUpperCase() + provider.slice(1)
      : provider;
  const who = (by: Who | null) =>
    by?.kind === "you"
      ? copy.who.you
      : by?.kind === "provider"
        ? provider
        : by?.kind === "person" && by.name
          ? by.name
          : copy.who.gone;
  return {
    t,
    locale,
    copy,
    provider,
    providerFirst,
    providerName,
    supportURL,
    who,
  };
}

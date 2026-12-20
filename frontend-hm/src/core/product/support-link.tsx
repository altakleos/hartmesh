import type { Translations } from "@/core/i18n/locales";

export function ProviderSupportLink({
  provider,
  copy,
}: {
  provider: { name: string; support_url: string | null };
  copy: Translations["blocking"];
}) {
  const text = (
    <bdi className="min-w-0 wrap-anywhere">
      {copy.supportLine(provider.name)}
    </bdi>
  );
  if (!provider.support_url)
    return <span className="text-sm wrap-anywhere">{text}</span>;
  return (
    <a
      href={provider.support_url}
      target="_blank"
      rel="noopener noreferrer"
      referrerPolicy="no-referrer"
      aria-label={copy.supportName(provider.name)}
      className="focus-visible:outline-ring inline-flex min-h-11 w-fit max-w-full items-center gap-2 rounded bg-white p-2 text-sm text-black underline focus-visible:outline-2 focus-visible:outline-offset-2"
    >
      {text}
    </a>
  );
}

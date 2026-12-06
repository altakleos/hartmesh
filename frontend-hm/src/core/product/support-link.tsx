import type { Translations } from "@/core/i18n/locales";

import type { ProductIdentity } from "./identity";

export function ProviderSupportLink({
  provider,
  copy,
}: {
  provider: NonNullable<ProductIdentity["provider"]>;
  copy: Translations["blocking"];
}) {
  return (
    <a
      href={provider.support_url}
      target="_blank"
      rel="noopener noreferrer"
      referrerPolicy="no-referrer"
      aria-label={copy.supportName(provider.name)}
      className="focus-visible:outline-ring inline-flex min-h-11 w-fit max-w-full items-center gap-2 rounded bg-white p-2 text-sm text-black underline focus-visible:outline-2 focus-visible:outline-offset-2"
    >
      <img
        src={provider.logo}
        alt=""
        width={24}
        height={24}
        className="size-6 shrink-0 object-contain"
      />
      <span className="min-w-0 wrap-anywhere">
        <bdi>{copy.supportLine(provider.name)}</bdi>
      </span>
    </a>
  );
}

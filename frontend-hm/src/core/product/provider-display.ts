interface ProviderDetails {
  providerName: string | null;
  supportURL: string | null;
}

const hiddenProvider = {
  administrator: false,
  providerName: null,
  providerLabel: null,
  supportURL: null,
  profile: null,
} as const;

/** Resolve service-provider presentation from the verified session role. */
export function providerForReader(
  role: string | undefined,
  fallback: string,
  details?: ProviderDetails,
) {
  if (role !== "admin") return hiddenProvider;

  const providerName = details?.providerName ?? null;
  const supportURL = providerName ? (details?.supportURL ?? null) : null;
  return {
    administrator: true as const,
    providerName,
    providerLabel: providerName ?? fallback,
    supportURL,
    profile: providerName
      ? { name: providerName, support_url: supportURL }
      : null,
  };
}

import type { ProductIdentity } from "./identity";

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
  identity: ProductIdentity | null,
  fallback: string,
  legacy?: ProviderDetails,
) {
  if (role !== "admin") return hiddenProvider;

  const profile = identity?.mode === "configured" ? identity.provider : null;
  const providerName = profile?.name ?? legacy?.providerName ?? null;
  return {
    administrator: true as const,
    providerName,
    providerLabel: providerName ?? fallback,
    supportURL: providerName
      ? (profile?.support_url ?? legacy?.supportURL ?? null)
      : null,
    profile,
  };
}

"use client";

import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import type { Locale } from "@/core/i18n";
import { I18nContext, I18nProvider } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";

import { IDENTITY_UNAVAILABLE, type ProductIdentity } from "./identity";
import { providerForReader } from "./provider-display";
import { ProviderSupportLink } from "./support-link";

const ProductContext = createContext<ProductIdentity | null>(null);
export const useProductIdentity = () => useContext(ProductContext);

/** One complete identity per mounted document. A failed navigation retains it. */
export function RuntimeProductProvider({
  snapshot,
  initialLocale,
  children,
  offlineFallback,
}: {
  snapshot: ProductIdentity | null;
  initialLocale: Locale;
  children: ReactNode;
  offlineFallback?: ReactNode;
}) {
  const [identity, setIdentity] = useState(snapshot);
  if (identity === null && snapshot !== null) setIdentity(snapshot);
  const showingOutage = offlineFallback !== undefined;
  useEffect(() => {
    const existing = Array.from(
      document.querySelectorAll<HTMLLinkElement>('link[rel="icon"]'),
    );
    const icon = document.createElement("link");
    icon.rel = "icon";
    icon.href =
      identity?.product.browser_icon ?? (identity ? "/favicon.ico" : "data:,");
    existing.forEach((node) => node.remove());
    document.head.append(icon);
    if (!identity) document.title = showingOutage ? "" : IDENTITY_UNAVAILABLE;
    return () => {
      icon.remove();
      existing.forEach((node) => document.head.append(node));
    };
  }, [identity, showingOutage]);
  if (!identity && !offlineFallback)
    return (
      <main className="flex min-h-screen flex-col items-center justify-center gap-4 bg-white text-black">
        <h1>{IDENTITY_UNAVAILABLE}</h1>
        <p>Reload to retry loading the service identity.</p>
        <button
          className="rounded border border-black px-4 py-2"
          onClick={() => window.location.reload()}
        >
          Reload
        </button>
      </main>
    );
  return (
    <ProductContext.Provider value={identity}>
      <I18nProvider
        initialLocale={initialLocale}
        productName={identity?.name ?? ""}
      >
        {identity && snapshot === null && (
          <p role="status" className="bg-white p-2 text-black">
            Service identity reader unavailable. Retaining the verified identity
            for this page.
          </p>
        )}
        {identity ? children : offlineFallback}
      </I18nProvider>
    </ProductContext.Provider>
  );
}

/** Read provider details from the public identity without a new request. */
export function usePublicProvider() {
  const identity = useProductIdentity();
  const role = useAuth(true)?.user?.system_role;
  const t = useContext(I18nContext)?.t ?? enUS;
  return providerForReader(role, identity, t.agentInstances.providerFallback);
}

export function ProviderIdentity() {
  const { profile } = usePublicProvider();
  const copy = (useContext(I18nContext)?.t ?? enUS).blocking;
  return profile ? (
    <ProviderSupportLink provider={profile} copy={copy} />
  ) : null;
}

export function ProductLogo() {
  const identity = useProductIdentity();
  return identity?.mode === "configured" ? (
    <img
      src={identity.product.logo}
      alt={`${identity.name} logo`}
      width={64}
      height={64}
      className="size-16 rounded bg-white object-contain p-1"
    />
  ) : null;
}

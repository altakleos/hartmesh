"use client";

import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";

import type { Locale } from "@/core/i18n";
import { I18nProvider } from "@/core/i18n/context";

import type { ProductIdentity } from "./identity";

import { IDENTITY_UNAVAILABLE } from ".";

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

export function ProductLogo({ panel = false }: { panel?: boolean }) {
  const identity = useProductIdentity();
  if (!identity?.product.logo) return null;
  const alternate = identity.mode === "pack" && identity.product.logo_on_dark;
  const alt = panel ? "" : `${identity.name} logo`;
  const size = panel
    ? "size-6 shrink-0 rounded object-contain"
    : "size-16 shrink-0 rounded object-contain p-1";
  const ground = panel ? "panel" : "page";
  return (
    <>
      <img
        data-brand={ground}
        data-variant={alternate ? "normal" : "single"}
        alt={alt}
        className={identity.mode === "configured" ? size + " bg-white" : size}
        src={identity.product.logo}
        width={panel ? 24 : 64}
        height={panel ? 24 : 64}
      />
      {alternate && (
        <img
          data-brand={ground}
          data-variant="alternate"
          alt={alt}
          className={size}
          src={alternate}
          width={panel ? 24 : 64}
          height={panel ? 24 : 64}
        />
      )}
    </>
  );
}

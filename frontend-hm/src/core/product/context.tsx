"use client";

import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import type { Locale } from "@/core/i18n";
import { I18nProvider } from "@/core/i18n/context";

import type { ProductIdentity } from "./identity";
import { ProductContext, useProductIdentity } from "./snapshot";

import { IDENTITY_UNAVAILABLE } from ".";

export { useProductIdentity };

function InstallationLinks({ icon }: { icon: string }) {
  const path = usePathname();
  if (
    path !== "/login" &&
    path !== "/workspace" &&
    !path.startsWith("/workspace/")
  ) {
    return null;
  }
  return (
    <>
      <link
        rel="manifest"
        href="/manifest.webmanifest"
        referrerPolicy="no-referrer"
      />
      <link
        rel="apple-touch-icon"
        href={icon}
        type="image/png"
        sizes="180x180"
        referrerPolicy="no-referrer"
      />
    </>
  );
}

/** One complete identity per mounted document. A failed navigation retains it. */
export function RuntimeProductProvider({
  snapshot,
  installationIcon,
  initialLocale,
  children,
  offlineFallback,
}: {
  snapshot: ProductIdentity | null;
  installationIcon?: string;
  initialLocale: Locale;
  children: ReactNode;
  offlineFallback?: ReactNode;
}) {
  const [{ identity, icon }, setIdentity] = useState({
    identity: snapshot,
    icon: installationIcon,
  });
  if (identity === null && snapshot !== null)
    setIdentity({ identity: snapshot, icon: installationIcon });
  const showingOutage = offlineFallback !== undefined;
  useEffect(() => {
    // React owns the metadata node through history navigation. Detaching it
    // here makes a later Back fail when React tries to retire that same node.
    const existing =
      document.head.querySelector<HTMLLinkElement>('link[rel="icon"]');
    const tab = existing ?? document.createElement("link");
    const href =
      identity?.product.browser_icon ?? (identity ? "/favicon.ico" : "data:,");
    if (tab.getAttribute("href") !== href) tab.href = href;
    if (!existing) {
      tab.rel = "icon";
      document.head.append(tab);
    }
    if (!identity) document.title = showingOutage ? "" : IDENTITY_UNAVAILABLE;
    return () => {
      if (!existing) tab.remove();
    };
  }, [identity, snapshot, showingOutage]);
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
      {identity && icon && <InstallationLinks icon={icon} />}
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

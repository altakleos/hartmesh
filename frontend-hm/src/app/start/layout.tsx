import { type Metadata } from "next";
import { type ReactNode } from "react";

import { GatewayOfflineFallback } from "@/components/workspace/gateway-offline-fallback";
import { detectLocaleServer } from "@/core/i18n/server";
import { RuntimeProductProvider } from "@/core/product/context";
import {
  getServerSideProductIdentity,
  productMetadata,
} from "@/core/product/server";

export const dynamic = "force-dynamic";

/** The deployment's product name and icon, as on the sign-in page. */
export async function generateMetadata(): Promise<Metadata> {
  return productMetadata();
}

/**
 * Not beside the sign-in page: that layout sends whoever is signed in away,
 * and here they learn that the link is somebody else's.
 */
export default async function StartLayout({
  children,
}: {
  children: ReactNode;
}) {
  const [locale, snapshot] = await Promise.all([
    detectLocaleServer(),
    getServerSideProductIdentity(),
  ]);
  return (
    <RuntimeProductProvider
      initialLocale={locale}
      snapshot={snapshot}
      offlineFallback={<GatewayOfflineFallback signedOut />}
    >
      {children}
    </RuntimeProductProvider>
  );
}

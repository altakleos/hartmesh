import { type Metadata } from "next";
import { redirect } from "next/navigation";
import { type ReactNode } from "react";

import { GatewayOfflineFallback } from "@/components/workspace/gateway-offline-fallback";
import { AuthProvider } from "@/core/auth/AuthProvider";
import { getServerSideUser } from "@/core/auth/server";
import { assertNever } from "@/core/auth/types";
import { detectLocaleServer } from "@/core/i18n/server";
import { RuntimeProductProvider } from "@/core/product/context";
import {
  getServerSideProductIdentity,
  productMetadata,
} from "@/core/product/server";
import { touchIcon } from "@/core/product/web-app";

export const dynamic = "force-dynamic";

/** The tab title until a page sets its own: the deployment's product name. */
export async function generateMetadata(): Promise<Metadata> {
  return productMetadata();
}

export default async function AuthLayout({
  children,
}: {
  children: ReactNode;
}) {
  const [locale, result, snapshot] = await Promise.all([
    detectLocaleServer(),
    getServerSideUser(),
    getServerSideProductIdentity(),
  ]);

  let content: ReactNode;

  switch (result.tag) {
    case "authenticated":
      redirect("/workspace");
    case "needs_setup":
      // Allow access to setup page
      content = (
        <AuthProvider initialUser={result.user}>{children}</AuthProvider>
      );
      break;
    case "system_setup_required":
    case "unauthenticated":
      content = <AuthProvider initialUser={null}>{children}</AuthProvider>;
      break;
    case "gateway_unavailable":
      content = <GatewayOfflineFallback signedOut />;
      break;
    case "config_error":
      throw new Error(result.message);
    default:
      assertNever(result);
  }

  return (
    <RuntimeProductProvider
      installationIcon={touchIcon(snapshot)}
      initialLocale={locale}
      snapshot={snapshot}
      offlineFallback={<GatewayOfflineFallback signedOut />}
    >
      {content}
    </RuntimeProductProvider>
  );
}

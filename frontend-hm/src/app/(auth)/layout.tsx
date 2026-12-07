import { type Metadata } from "next";
import { redirect } from "next/navigation";
import { type ReactNode } from "react";

import { GatewayOfflineFallback } from "@/components/workspace/gateway-offline-fallback";
import { AuthProvider } from "@/core/auth/AuthProvider";
import { getServerSideUser } from "@/core/auth/server";
import { assertNever } from "@/core/auth/types";
import { detectLocaleServer } from "@/core/i18n/server";
import { loadTranslations } from "@/core/i18n/translations";
import {
  RuntimeProductProvider,
  ProviderIdentity,
  ProductLogo,
} from "@/core/product/context";
import {
  getServerSideProductIdentity,
  productMetadata,
} from "@/core/product/server";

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

  const { workspace: copy } = await loadTranslations(
    locale,
    snapshot?.name ?? "",
  );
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
      // Auth pages have no banner of their own, so render one here. The
      // fallback's AuthProvider replaces the bare-HTML branch that
      // previously locked users out without any logout/retry capability.
      content = (
        <GatewayOfflineFallback renderBanner>
          <div className="flex flex-1 flex-col items-center justify-center gap-4 p-4">
            <p className="text-muted-foreground">
              Service temporarily unavailable.
            </p>
          </div>
        </GatewayOfflineFallback>
      );
      break;
    case "config_error":
      throw new Error(result.message);
    default:
      assertNever(result);
  }

  return (
    <RuntimeProductProvider initialLocale={locale} snapshot={snapshot}>
      <div className="flex min-h-dvh flex-col">
        <a className="workspace-skip-link" href="#auth-content">
          {copy.skipToContent}
        </a>
        <div className="px-4 pt-4 empty:hidden">
          <ProductLogo />
        </div>
        <div
          id="auth-content"
          tabIndex={-1}
          className="flex min-w-0 flex-1 flex-col"
        >
          {content}
        </div>
        <div className="flex justify-end px-4 pb-4 empty:hidden">
          <ProviderIdentity />
        </div>
      </div>
    </RuntimeProductProvider>
  );
}

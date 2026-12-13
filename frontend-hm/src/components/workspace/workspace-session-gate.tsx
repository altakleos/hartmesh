"use client";

import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { isStaticWebsiteOnly } from "@/core/static-mode";

import { GatewayOfflineBanner } from "./gateway-offline-banner";

function WorkspaceLoading() {
  const { t } = useI18n();
  return (
    <main className="bg-background text-foreground flex min-h-screen flex-col items-center justify-center gap-4 p-4">
      <h1 role="status">{t.blocking.loadingWorkspace}</h1>
    </main>
  );
}

/** Allow the index redirect and auth recovery before mounting private workspace UI. */
export function WorkspaceSessionGate({
  route,
  children,
  gatewayUnavailable,
}: {
  route: ReactNode;
  children: ReactNode;
  gatewayUnavailable: boolean;
}) {
  const { user } = useAuth();
  const pathname = usePathname();
  if (user?.id || isStaticWebsiteOnly()) return children;
  if (pathname === "/workspace") return route;
  if (gatewayUnavailable)
    return <GatewayOfflineBanner gatewayUnavailable wholePage />;
  return <WorkspaceLoading />;
}

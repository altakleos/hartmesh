"use client";

import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { ProviderIdentity, useProductIdentity } from "@/core/product/context";
import { isStaticWebsiteOnly } from "@/core/static-mode";

const SUPPORT_DELAY_MS = 5_000;

function WorkspaceLoading({
  gatewayUnavailable,
}: {
  gatewayUnavailable: boolean;
}) {
  const { t } = useI18n();
  const identity = useProductIdentity();
  const delaySupport = !gatewayUnavailable && identity?.mode === "configured";
  const [showSupport, setShowSupport] = useState(false);
  useEffect(() => {
    if (!delaySupport) return;
    const delay = window.setTimeout(
      () => setShowSupport(true),
      SUPPORT_DELAY_MS,
    );
    return () => window.clearTimeout(delay);
  }, [delaySupport]);

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-4 bg-white p-4 text-black">
      <h1 role="status">{t.blocking.loadingWorkspace}</h1>
      {delaySupport && showSupport && <ProviderIdentity />}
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
  return (
    <WorkspaceLoading
      key={gatewayUnavailable ? "unreachable" : "loading"}
      gatewayUnavailable={gatewayUnavailable}
    />
  );
}

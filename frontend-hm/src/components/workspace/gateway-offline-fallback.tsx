"use client";

import { useRouter } from "next/navigation";
import { useCallback } from "react";

import { AuthProvider } from "@/core/auth/AuthProvider";

import { GatewayOfflineBanner } from "./gateway-offline-banner";

/** Keep the original address while its server-rendered route recovers. */
export function GatewayOfflineFallback({
  signedOut = false,
}: {
  signedOut?: boolean;
}) {
  const router = useRouter();
  const refresh = useCallback(() => router.refresh(), [router]);

  return (
    <AuthProvider initialUser={null}>
      <GatewayOfflineBanner
        gatewayUnavailable
        wholePage
        onSignInAvailable={signedOut ? refresh : undefined}
        refreshOnRecovery={refresh}
      />
    </AuthProvider>
  );
}

"use client";

import { useEffect, useRef } from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import { userSchema, type User } from "@/core/auth/types";
import { useI18n } from "@/core/i18n/hooks";
import { ProviderIdentity } from "@/core/product/context";

import {
  OFFLINE_BANNER_RETRY_INTERVAL_MS,
  classifyProbe,
  decideProbeAction,
  shouldShowOfflineBanner,
} from "./gateway-offline-banner-helpers";

interface GatewayOfflineBannerProps {
  /**
   * True when the server-side auth probe at `/api/v1/auth/me` could not
   * reach the gateway. The banner stays mounted until a client-side probe
   * confirms the gateway is healthy and `user` becomes populated.
   */
  gatewayUnavailable: boolean;
  showSupport?: boolean;
}

export function GatewayOfflineBanner({
  gatewayUnavailable,
  showSupport = false,
}: GatewayOfflineBannerProps) {
  const { t } = useI18n();
  const { user, applyUser, refreshUser } = useAuth();
  // Count consecutive 401s so we can distinguish "transient warm-up 401"
  // from "session actually expired" and avoid lying with the banner.
  const authFailuresRef = useRef(0);

  useEffect(() => {
    if (!gatewayUnavailable) return;
    // Once AuthProvider has a user again the banner has served its
    // purpose; tear down the polling so we don't keep probing every 10s
    // for the entire lifetime of the page (gatewayUnavailable is a
    // server-rendered prop and stays true until a full reload).
    if (user !== null) return;
    let disposed = false;
    let inFlight = false;
    const controller = new AbortController();

    const probe = async () => {
      if (disposed || inFlight) return;
      inFlight = true;
      let res: Response | null = null;
      let errored = false;
      let parsedUser: User | null = null;
      try {
        res = await fetch("/api/v1/auth/me", {
          credentials: "include",
          cache: "no-store",
          signal: controller.signal,
        });
        // Reuse the probe's own response body instead of triggering a
        // second /auth/me request via refreshUser() — halves the recovery
        // burst against an already-struggling gateway.
        if (res.ok) {
          try {
            const data = await res.json();
            const parsed = userSchema.safeParse(data);
            if (parsed.success) parsedUser = parsed.data;
          } catch (err) {
            console.warn(
              "[gateway-offline-banner] probe body parse failed:",
              err,
            );
          }
        }
      } catch (err) {
        if (disposed) return;
        console.warn("[gateway-offline-banner] probe failed:", err);
        errored = true;
      } finally {
        inFlight = false;
      }
      // AuthProvider may have retired this subtree after another probe or
      // logout. A response already in flight must not restore its identity.
      if (disposed) return;

      const action = decideProbeAction(
        authFailuresRef.current,
        classifyProbe(res, errored, parsedUser),
      );

      if (action.type === "apply-user") {
        authFailuresRef.current = 0;
        applyUser(action.user);
        return;
      }
      if (action.type === "delegate-refresh") {
        // Hand off to AuthProvider, which on 401 will /login-redirect.
        authFailuresRef.current = 0;
        await refreshUser();
        return;
      }
      authFailuresRef.current = action.nextFailureCount;
    };

    void probe();
    const handle = window.setInterval(() => {
      void probe();
    }, OFFLINE_BANNER_RETRY_INTERVAL_MS);
    return () => {
      disposed = true;
      controller.abort();
      window.clearInterval(handle);
    };
  }, [gatewayUnavailable, user, applyUser, refreshUser]);

  if (!shouldShowOfflineBanner(user, gatewayUnavailable)) {
    return null;
  }

  return (
    <div className="bg-muted text-muted-foreground border-b px-4 py-2 text-sm">
      <div
        role="status"
        aria-live="polite"
        className="flex items-center justify-between gap-3"
      >
        <span>
          {t.workspace.gatewayUnavailable}{" "}
          {t.workspace.gatewayUnavailableRetrying}
        </span>
        <form action="/auth/logout-local" method="post">
          <button
            type="submit"
            className="hover:bg-background rounded-md border px-3 py-1 text-xs"
          >
            {t.workspace.logout}
          </button>
        </form>
      </div>
      {showSupport && (
        <div className="mt-2 empty:hidden">
          <ProviderIdentity />
        </div>
      )}
    </div>
  );
}

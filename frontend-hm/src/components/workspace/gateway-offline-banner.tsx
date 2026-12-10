"use client";

import { useEffect, useRef, useState } from "react";

import { AuthPage } from "@/components/auth/auth-page";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/core/auth/AuthProvider";
import { AUTH_REQUEST_TIMEOUT_MS } from "@/core/auth/constants";
import { fetchSetupStatus, type SetupStatusResponse } from "@/core/auth/setup";
import { userSchema, type User } from "@/core/auth/types";
import { useI18n } from "@/core/i18n/hooks";
import { ProviderIdentity, useProductIdentity } from "@/core/product/context";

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
  wholePage?: boolean;
  onSignInAvailable?: (status: SetupStatusResponse) => void;
  refreshOnRecovery?: () => void;
}

export function GatewayOfflineBanner({
  gatewayUnavailable,
  showSupport = false,
  wholePage = false,
  onSignInAvailable,
  refreshOnRecovery,
}: GatewayOfflineBannerProps) {
  const { t, locale } = useI18n();
  const identity = useProductIdentity();

  const manualProbe = useRef<(() => Promise<void>) | null>(null);
  const [clock, setClock] = useState<{ last: number; remaining: number }>();
  const [probing, setProbing] = useState(false);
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
    let next = 0;
    let last = 0;

    const probe = async () => {
      if (disposed || inFlight) return;
      inFlight = true;
      last = Date.now();
      next = last + OFFLINE_BANNER_RETRY_INTERVAL_MS;
      if (wholePage) {
        setProbing(true);
        setClock({ last, remaining: OFFLINE_BANNER_RETRY_INTERVAL_MS / 1000 });
      }
      if (onSignInAvailable) {
        try {
          const status = await fetchSetupStatus(controller.signal);
          if (!disposed) onSignInAvailable(status);
        } catch {
          // The next scheduled probe or Try now can recover this page.
        } finally {
          inFlight = false;
          if (!disposed) setProbing(false);
        }
        return;
      }

      let res: Response | null = null;
      let errored = false;
      let parsedUser: User | null = null;
      try {
        res = await fetch("/api/v1/auth/me", {
          credentials: "include",
          cache: "no-store",
          signal: AbortSignal.any([
            controller.signal,
            AbortSignal.timeout(AUTH_REQUEST_TIMEOUT_MS),
          ]),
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
        if (!disposed && wholePage) setProbing(false);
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
        if (refreshOnRecovery) refreshOnRecovery();
        else applyUser(action.user);
        return;
      }
      if (action.type === "delegate-refresh") {
        if (refreshOnRecovery) {
          refreshOnRecovery();
          return;
        }
        // Hand off to AuthProvider, which on 401 will /login-redirect.
        authFailuresRef.current = 0;
        await refreshUser();
        return;
      }
      authFailuresRef.current = action.nextFailureCount;
    };

    manualProbe.current = probe;
    if (onSignInAvailable) {
      last = Date.now();
      next = last + OFFLINE_BANNER_RETRY_INTERVAL_MS;
      const remaining = OFFLINE_BANNER_RETRY_INTERVAL_MS / 1000;
      setClock({ last, remaining });
    } else {
      void probe();
    }
    const handle = window.setInterval(() => {
      const remaining = Math.max(0, Math.ceil((next - Date.now()) / 1000));
      if (remaining === 0) void probe();
      else if (wholePage) setClock({ last, remaining });
    }, 1000);
    return () => {
      disposed = true;
      manualProbe.current = null;
      controller.abort();
      window.clearInterval(handle);
    };
  }, [
    gatewayUnavailable,
    user,
    applyUser,
    refreshUser,
    wholePage,
    onSignInAvailable,
    refreshOnRecovery,
  ]);

  if (!shouldShowOfflineBanner(user, gatewayUnavailable)) {
    return null;
  }

  if (wholePage) {
    const heading = identity
      ? t.workspace.offlineHeading
      : t.workspace.offlineUnknownHeading;
    if (onSignInAvailable) {
      return (
        <AuthPage title={heading}>
          <p className="text-[15px] leading-normal">{t.login.offlineBody}</p>
          <p className="text-muted-foreground text-[13px]">
            {probing || !clock
              ? t.login.offlineTrying
              : t.login.offlineCountdown(clock.remaining)}
          </p>
          <Button
            className="font-semibold"
            disabled={probing}
            onClick={() => void manualProbe.current?.()}
          >
            {t.workspace.offlineTryNow}
          </Button>
          <p className="text-muted-foreground mt-8 border-t pt-4 text-[13px] leading-relaxed">
            {t.login.troubleSigningIn}
          </p>
        </AuthPage>
      );
    }
    const triedAt = clock
      ? new Intl.DateTimeFormat(locale, {
          hour: "numeric",
          minute: "2-digit",
        }).format(clock.last)
      : null;
    return (
      <>
        <a className="workspace-skip-link" href="#outage-content">
          {t.workspace.skipToContent}
        </a>
        <main
          id="outage-content"
          tabIndex={-1}
          className="grid min-h-dvh place-items-center p-6"
        >
          <section className="w-full max-w-[472px] space-y-4">
            {identity && (
              <div className="font-serif text-lg font-semibold">
                {identity.name}
              </div>
            )}
            <h1 className="text-xl leading-tight font-semibold">{heading}</h1>
            <p>{t.workspace.offlineBody}</p>
            <div className="space-y-3">
              <p className="text-muted-foreground text-sm">
                {clock && triedAt
                  ? t.workspace.offlineLastTried(triedAt, clock.remaining)
                  : t.common.loading}
              </p>
              <Button
                disabled={probing}
                onClick={() => void manualProbe.current?.()}
              >
                {t.workspace.offlineTryNow}
              </Button>
            </div>
            {showSupport && (
              <div className="[&_a]:text-primary mt-8 border-t pt-3 empty:hidden [&_a]:bg-transparent [&_a]:p-0 [&_img]:hidden">
                <ProviderIdentity />
              </div>
            )}
            <form action="/auth/logout-local" method="post">
              <Button type="submit" variant="ghost">
                {t.workspace.logout}
              </Button>
            </form>
          </section>
        </main>
      </>
    );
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

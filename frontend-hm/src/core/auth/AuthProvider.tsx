"use client";

import { useRouter, usePathname } from "next/navigation";
import React, {
  createContext,
  Fragment,
  useContext,
  useState,
  useCallback,
  useEffect,
  lazy,
  Suspense,
  type ReactNode,
} from "react";

import { clearChatCodes } from "@/core/channels/code-store";
import { forgetKeptDrafts, sweepKeptDrafts } from "@/core/threads/kept-draft";

import { observeGatewayFailures } from "../api/gateway-reachability";
import { isStaticWebsiteOnly } from "../static-mode";

import { currentReturnPath } from "./next-path";
import { sessionLost } from "./session-lost";
import { type User, buildLoginUrl, userSchema } from "./types";

const ThemeAccountSync = lazy(() =>
  import("../appearance/account-sync").then((module) => ({
    default: module.ThemeAccountSync,
  })),
);

const REFRESH_RETRY_DELAYS_MS = [2_000, 5_000, 15_000] as const;
const REFRESH_TIMEOUT_MS = 10_000;
const OUTAGE_PROBE_INTERVAL_MS = 10_000;
const RECONNECTED_NOTICE_MS = 5_000;
const OUTAGE_AUTH_FAILURES = 3;

type ConnectionStatus = "online" | "unreachable" | "reconnected";
type Navigation = "push" | "replace";

// Re-export for consumers
export type { User };

/**
 * Authentication context provided to consuming components
 */
interface AuthContextType {
  user: User | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  connectionStatus: ConnectionStatus;
  logout: (navigation?: Navigation) => Promise<void>;
  refreshUser: () => Promise<void>;
  applyUser: (user: User | null) => void;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

interface AuthProviderProps {
  children: ReactNode;
  initialUser: User | null;
  monitorConnection?: boolean;
}

/**
 * AuthProvider - Unified authentication context for the application
 *
 * Per RFC-001:
 * - Only holds display information (user), never JWT or tokens
 * - initialUser comes from server-side guard, avoiding client flicker
 * - Provides logout and refresh capabilities
 */
export function AuthProvider({
  children,
  initialUser,
  monitorConnection = false,
}: AuthProviderProps) {
  const [user, setUser] = useState<User | null>(initialUser);
  const signedIn = React.useRef(initialUser !== null);
  React.useEffect(() => {
    signedIn.current = user !== null;
    // Another account at this browser: what the last one left is not theirs.
    if (user) void sweepKeptDrafts(user.id);
  }, [user]);
  const [isLoading, setIsLoading] = useState(false);
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [connectionStatus, setConnectionStatus] =
    useState<ConnectionStatus>("online");
  const currentConnection = React.useRef<ConnectionStatus>("online");
  const failedChecks = React.useRef(0);
  const unauthorizedChecks = React.useRef(0);
  const refreshGeneration = React.useRef(0);
  const retryTimer = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const activeRefresh = React.useRef<{
    controller: AbortController;
    timeout: ReturnType<typeof setTimeout>;
  } | null>(null);
  const router = useRouter();
  const pathname = usePathname();
  const currentPathname = React.useRef(pathname);
  const staticMode = isStaticWebsiteOnly();

  const isAuthenticated = user !== null;
  // This scope also keys the subtree that owns queries, mutations, and drafts.
  const identity = JSON.stringify(
    user ? [user.id, user.system_role, user.permissions?.slice().sort()] : null,
  );

  const updateConnection = useCallback((status: ConnectionStatus) => {
    currentConnection.current = status;
    setConnectionStatus(status);
  }, []);

  useEffect(() => {
    if (connectionStatus !== "reconnected") return;
    const timer = setTimeout(
      () => updateConnection("online"),
      RECONNECTED_NOTICE_MS,
    );
    return () => clearTimeout(timer);
  }, [connectionStatus, updateConnection]);

  const cancelRefresh = useCallback(() => {
    if (retryTimer.current !== null) {
      clearTimeout(retryTimer.current);
      retryTimer.current = null;
    }
    if (activeRefresh.current !== null) {
      clearTimeout(activeRefresh.current.timeout);
      activeRefresh.current.controller.abort();
      activeRefresh.current = null;
    }
  }, []);

  useEffect(() => {
    currentPathname.current = pathname;
  }, [pathname]);

  useEffect(
    () => () => {
      refreshGeneration.current += 1;
      cancelRefresh();
    },
    [cancelRefresh],
  );

  /**
   * Apply a user value supplied by a caller (e.g. banner probe) that has
   * already fetched it. Invalidate earlier refreshes before publishing the
   * new identity so a late response cannot restore another account.
   */
  const applyUser = useCallback(
    (next: User | null) => {
      refreshGeneration.current += 1;
      cancelRefresh();
      failedChecks.current = 0;
      unauthorizedChecks.current = 0;
      if (next === null) {
        clearChatCodes();
        // Only where there was somebody to lose: a page that loads without a
        // session keeps what a sign-in at a service left.
        if (signedIn.current) void forgetKeptDrafts();
        updateConnection("online");
      }
      setUser(next);
      setIsLoading(false);
    },
    [cancelRefresh, updateConnection],
  );

  /**
   * Fetch current user from FastAPI
   * Used when initialUser might be stale (e.g., after tab was inactive)
   */
  const requestRefresh = useCallback(
    async function refresh(attempt = 0) {
      if (staticMode || activeRefresh.current) return;
      const started = Date.now();
      const checkingOutage = currentConnection.current === "unreachable";
      const generation = ++refreshGeneration.current;
      cancelRefresh();
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), REFRESH_TIMEOUT_MS);
      activeRefresh.current = { controller, timeout };
      let couldNotReachGateway = true;

      const schedule = (delay: number, nextAttempt: number) => {
        retryTimer.current = setTimeout(() => {
          retryTimer.current = null;
          if (generation === refreshGeneration.current)
            void refresh(nextAttempt);
        }, delay);
      };
      const nextOutageProbe = () =>
        schedule(
          Math.max(0, OUTAGE_PROBE_INTERVAL_MS - (Date.now() - started)),
          0,
        );

      try {
        setIsLoading(true);
        const res = await fetch("/api/v1/auth/me", {
          credentials: "include",
          cache: "no-store",
          signal: controller.signal,
        });

        if (res.ok) {
          const data = userSchema.parse(await res.json());
          if (generation !== refreshGeneration.current) return;
          applyUser(data);
          if (checkingOutage) updateConnection("reconnected");
        } else if (res.status === 401) {
          const refused: unknown = await res.json().catch(() => undefined);
          if (generation !== refreshGeneration.current) return;
          if (
            checkingOutage &&
            ++unauthorizedChecks.current < OUTAGE_AUTH_FAILURES
          ) {
            nextOutageProbe();
            return;
          }
          // Session expired or invalid
          applyUser(null);
          // Redirect to login if on a protected route
          if (currentPathname.current?.startsWith("/workspace")) {
            router.push(buildLoginUrl(currentReturnPath(), refused));
          }
        } else {
          couldNotReachGateway = res.status >= 500;
          throw new Error("Session check unavailable");
        }
      } catch {
        if (generation !== refreshGeneration.current) return;
        // An uncertain check cannot revoke the last verified identity. Keep
        // its query client and drafts while the server remains authoritative.
        // Do not log a malformed body or provider-supplied error details.
        console.warn("Session check temporarily unavailable");
        unauthorizedChecks.current = 0;
        if (checkingOutage) {
          nextOutageProbe();
          return;
        }
        if (!isAuthenticated) return;
        failedChecks.current = couldNotReachGateway
          ? failedChecks.current + 1
          : 0;
        const retryDelay = REFRESH_RETRY_DELAYS_MS[attempt];
        if (monitorConnection && failedChecks.current >= 2) {
          updateConnection("unreachable");
          schedule(OUTAGE_PROBE_INTERVAL_MS, 0);
        } else if (retryDelay !== undefined) {
          schedule(retryDelay, attempt + 1);
        }
      } finally {
        clearTimeout(timeout);
        if (activeRefresh.current?.controller === controller)
          activeRefresh.current = null;
        if (generation === refreshGeneration.current) setIsLoading(false);
      }
    },
    [
      staticMode,
      router,
      applyUser,
      cancelRefresh,
      isAuthenticated,
      monitorConnection,
      updateConnection,
    ],
  );

  const refreshUser = useCallback(() => requestRefresh(), [requestRefresh]);

  /**
   * Logout - call FastAPI logout endpoint and clear local state
   * Per RFC-001: Immediately clear local state, don't wait for server confirmation
   *
   * When the gateway is unreachable the fetch silently fails — the SPA
   * router.push("/") would leave the user on "/" still holding stale
   * React state and any in-flight SSE / fetch / query subscriptions.
   * We therefore fall back to a hard navigation (window.location.href),
   * which discards all client state the same way the legacy form-POST
   * logout used to.
   */
  const logout = useCallback(
    async (navigation: Navigation = "push") => {
      // Static demos have no session to clear and their root returns to this
      // same workspace layout. Keep it mounted and usable after navigation.
      if (staticMode) {
        router.push("/");
        return;
      }

      // Retire private subscriptions before the request clears the cookie.
      // Rendering a new anonymous workspace while it is pending could fetch
      // this account's data again with the still-valid cookie.
      setIsLoggingOut(true);
      applyUser(null);

      let logoutFailed = false;
      try {
        const res = await fetch("/api/v1/auth/logout", {
          method: "POST",
          credentials: "include",
        });
        if (!res.ok) logoutFailed = true;
      } catch (err) {
        console.error("Logout request failed:", err);
        logoutFailed = true;
      }

      if (logoutFailed && typeof window !== "undefined") {
        // Hard navigation ensures every in-flight subscription is torn down,
        // matching the legacy form-POST logout behaviour during a gateway outage.
        window.location.href = "/";
        return;
      }

      // Leave the workspace layout: its cached root redirect could otherwise
      // return to this deliberately unmounted subtree instead of the login page.
      router[navigation]("/login?signed_out=1");
    },
    [staticMode, router, applyUser],
  );

  /**
   * Handle visibility change - refresh user when tab becomes visible again.
   * Throttled to at most once per 60 s to avoid spamming the backend on rapid tab switches.
   */
  const lastCheckRef = React.useRef(0);

  useEffect(() => {
    if (staticMode) return;

    const handleVisibilityChange = () => {
      if (
        document.visibilityState !== "visible" ||
        user === null ||
        activeRefresh.current ||
        (monitorConnection && retryTimer.current !== null) ||
        currentConnection.current === "unreachable"
      ) {
        return;
      }
      const now = Date.now();
      if (now - lastCheckRef.current < 60_000) return;
      lastCheckRef.current = now;
      void refreshUser();
    };

    document.addEventListener("visibilitychange", handleVisibilityChange);
    return () => {
      document.removeEventListener("visibilitychange", handleVisibilityChange);
    };
  }, [staticMode, user, refreshUser, monitorConnection]);

  const lastSignalCheck = React.useRef<number | null>(null);
  useEffect(() => {
    if (!monitorConnection || staticMode || !isAuthenticated) return;

    const isUnreachable = () => currentConnection.current === "unreachable";
    const check = () => {
      if (
        activeRefresh.current ||
        retryTimer.current !== null ||
        isUnreachable()
      )
        return;
      const now = Date.now();
      if (
        lastSignalCheck.current !== null &&
        now - lastSignalCheck.current < OUTAGE_PROBE_INTERVAL_MS
      ) {
        return;
      }
      lastSignalCheck.current = now;
      void refreshUser();
    };
    const online = () => {
      if (isUnreachable()) {
        if (!activeRefresh.current) void refreshUser();
      } else {
        check();
      }
    };

    const unobserve = observeGatewayFailures({ check, isUnreachable });
    window.addEventListener("offline", check);
    window.addEventListener("online", online);
    return () => {
      window.removeEventListener("offline", check);
      window.removeEventListener("online", online);
      unobserve();
    };
  }, [monitorConnection, staticMode, isAuthenticated, identity, refreshUser]);

  const value: AuthContextType = {
    user,
    isAuthenticated,
    isLoading,
    connectionStatus,
    logout,
    refreshUser,
    applyUser,
  };

  return (
    <AuthContext.Provider value={value}>
      {!staticMode && user?.id && (
        <Suspense fallback={null}>
          <ThemeAccountSync owner={user.id} />
        </Suspense>
      )}
      {!isLoggingOut && <Fragment key={identity}>{children}</Fragment>}
    </AuthContext.Provider>
  );
}

/**
 * Hook to access authentication context
 * Most callers require an AuthProvider. Public fallbacks may have no session.
 */
export function useAuth(optional: true): AuthContextType | undefined;
export function useAuth(): AuthContextType;
export function useAuth(optional?: true): AuthContextType | undefined {
  const context = useContext(AuthContext);
  if (context === undefined && !optional) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
}

/**
 * Hook to require authentication - redirects to login if not authenticated
 * Useful for client-side checks in addition to server-side guards
 */
export function useRequireAuth(): AuthContextType {
  const auth = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (isStaticWebsiteOnly()) return;

    // Only redirect if we're sure user is not authenticated (not just loading)
    if (!auth.isLoading && !auth.isAuthenticated) {
      void sessionLost(currentReturnPath()).then((url) => router.push(url));
    }
  }, [auth.isAuthenticated, auth.isLoading, router]);

  return auth;
}

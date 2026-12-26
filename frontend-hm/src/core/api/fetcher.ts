import { sessionLost } from "@/core/auth/session-lost";

import { UnauthorizedError } from "./errors";
import {
  fetchWithGatewayObservation,
  isGatewayUnreachable,
} from "./gateway-reachability";

/** HTTP methods that the gateway's CSRFMiddleware checks. */
export type StateChangingMethod = "POST" | "PUT" | "DELETE" | "PATCH";

export const STATE_CHANGING_METHODS: ReadonlySet<StateChangingMethod> = new Set(
  ["POST", "PUT", "DELETE", "PATCH"],
);

/** Mirror of the gateway's ``should_check_csrf`` decision. */
export function isStateChangingMethod(method: string): boolean {
  return (STATE_CHANGING_METHODS as ReadonlySet<string>).has(
    method.toUpperCase(),
  );
}

const CSRF_COOKIE_PREFIX = "csrf_token=";

/**
 * Read the ``csrf_token`` cookie set by the gateway at login.
 *
 * SSR-safe: returns ``null`` when ``document`` is undefined so the same
 * helper can be imported from server components without a guard.
 *
 * Uses `String.split` instead of a regex to side-step ESLint's
 * `prefer-regexp-exec` rule and the cookie value's reliable `; `
 * separator (set by the gateway, not the browser, so format is stable).
 */
export function readCsrfCookie(): string | null {
  if (typeof document === "undefined") return null;
  for (const pair of document.cookie.split("; ")) {
    if (pair.startsWith(CSRF_COOKIE_PREFIX)) {
      const value = pair.slice(CSRF_COOKIE_PREFIX.length);
      try {
        return decodeURIComponent(value);
      } catch {
        // Cookies are shared by every app on the same host. A value set or
        // truncated outside the gateway (or a stray `%` escape) is still a
        // string, and throwing here would break every API call — fall back
        // to the raw value.
        return value;
      }
    }
  }
  return null;
}

/**
 * Fetch with credentials and automatic CSRF protection.
 *
 * Two centralized contracts every API call needs:
 *
 * 1. ``credentials: "include"`` so the HttpOnly access_token cookie
 *    accompanies cross-origin SSR-routed requests.
 * 2. ``X-CSRF-Token`` header on state-changing methods (POST/PUT/
 *    DELETE/PATCH), echoed from the ``csrf_token`` cookie. The gateway's
 *    CSRFMiddleware enforces Double Submit Cookie comparison and returns
 *    403 if the header is missing — silently breaking every call site
 *    that uses raw ``fetch()`` instead of this wrapper.
 *
 * Redirects to ``/login`` on 401 unless a session check is verifying recovery.
 * Caller-supplied headers are
 * preserved; the helper only ADDS the CSRF header when it isn't already
 * present, so explicit overrides win.
 */
export async function fetch(
  input: RequestInfo | string,
  init?: RequestInit,
): Promise<Response> {
  const url = typeof input === "string" ? input : input.url;

  // Inject CSRF for state-changing methods. GET/HEAD/OPTIONS/TRACE skip
  // it to mirror the gateway's ``should_check_csrf`` logic exactly.
  let headers = init?.headers;
  if (isStateChangingMethod(init?.method ?? "GET")) {
    const token = readCsrfCookie();
    if (token) {
      // Fresh Headers instance so we don't mutate caller-supplied objects.
      const merged = new Headers(headers);
      if (!merged.has("X-CSRF-Token")) {
        merged.set("X-CSRF-Token", token);
      }
      headers = merged;
    }
  }

  const signal =
    init?.signal ?? (typeof input === "string" ? undefined : input.signal);
  const res = await fetchWithGatewayObservation(url, {
    ...init,
    signal,
    headers,
    credentials: "include",
  });
  // The account can retire after fetch resolves but before this continuation.
  // Its late 401 must not navigate a newer signed-in account to the login page.
  if (signal?.aborted) {
    try {
      void res.body?.cancel().catch(() => undefined);
    } catch {
      /* Discard an already retired response. */
    }
    signal.throwIfAborted();
  }

  if (res.status === 401 && !isGatewayUnreachable()) {
    const refused: unknown = await res.json().catch(() => undefined);
    signal?.throwIfAborted();
    // Include the search string: routes that carry their target in the query
    // (e.g. the standalone artifact viewer) are otherwise unrecoverable after
    // login, which lands on the default workspace instead.
    window.location.href = await sessionLost(
      `${window.location.pathname}${window.location.search}`,
      refused,
    );
    throw new UnauthorizedError();
  }

  return res;
}

/**
 * Build headers for CSRF-protected requests.
 *
 * **Prefer :func:`fetchWithAuth`** for new code — it injects the header
 * automatically on state-changing methods. This helper exists for legacy
 * call sites that need to compose headers manually (e.g. inside
 * `next/server` route handlers that build their own ``Headers`` object).
 *
 * Per RFC-001: Double Submit Cookie pattern.
 */
export function getCsrfHeaders(): HeadersInit {
  const token = readCsrfCookie();
  return token ? { "X-CSRF-Token": token } : {};
}

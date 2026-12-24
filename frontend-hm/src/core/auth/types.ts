import { z } from "zod";

// ── User schema (single source of truth) ──────────────────────────

export const userSchema = z.object({
  id: z.string(),
  // Plain string: the backend owns address validation (pydantic EmailStr at
  // registration, the IdP for OIDC) and accepts forms zod's email() rejects,
  // such as `a&b@example.com`, `a@b.c` and Unicode addresses. Re-checking them
  // here turned those accounts' sessions into gateway_unavailable. Empty is
  // invalid backend-side.
  email: z.string().min(1),
  name: z.string().nullish(),
  system_role: z.enum(["admin", "user"]),
  needs_setup: z.boolean().optional().default(false),
  oauth_provider: z.string().nullable().optional().default(null),
  // Effective route permissions, as GET /api/v1/auth/me reports them.
  // Optional and nullable: absent or null means "not resolved", which this
  // application treats as it did before the backend reported them.
  permissions: z.array(z.string()).nullable().optional(),
});

export type User = Omit<z.infer<typeof userSchema>, "oauth_provider"> & {
  oauth_provider?: string | null;
};

// ── SSR auth result (tagged union) ────────────────────────────────

export type AuthResult =
  | { tag: "authenticated"; user: User }
  | { tag: "needs_setup"; user: User }
  | { tag: "system_setup_required" }
  // ``refused`` is what the gateway answered to a session it would not take.
  | { tag: "unauthenticated"; refused?: unknown }
  | { tag: "gateway_unavailable" }
  | { tag: "config_error"; message: string };

export function assertNever(x: never): never {
  throw new Error(`Unexpected auth result: ${JSON.stringify(x)}`);
}

/**
 * The sign-in address a page leaves for. ``refused`` is the body of the
 * gateway's 401, when there was one: this is the one place where the reason
 * travels on to the address: access was turned off, or an administrator made
 * a new link, which ends every session.
 */
export function buildLoginUrl(returnPath: string, refused?: unknown): string {
  const url = `/login?next=${encodeURIComponent(returnPath)}`;
  const { code } = parseAuthError(refused);
  return code === "account_disabled" || code === "new_link"
    ? `${url}&error=${code}`
    : url;
}

// ── Backend error response parsing ────────────────────────────────

const AUTH_ERROR_CODES = [
  "invalid_credentials",
  "token_expired",
  "token_invalid",
  "user_not_found",
  "email_already_exists",
  "provider_not_found",
  "not_authenticated",
  "system_already_initialized",
  "registration_disabled",
  "sign_on_required",
  "account_disabled",
  "new_link",
  "setup_required",
  "no_seats_left",
] as const;

export type AuthErrorCode = (typeof AUTH_ERROR_CODES)[number];

export interface AuthErrorResponse {
  code: AuthErrorCode;
  message: string;
}

const AuthErrorSchema = z.object({
  code: z.enum(AUTH_ERROR_CODES),
  message: z.string(),
});

const ErrorDetailSchema = z.object({
  msg: z.string(),
  type: z.enum(["value_error"]),
  loc: z.array(z.string()),
});

export function parseAuthError(data: unknown): AuthErrorResponse {
  // Try top-level {code, message} first
  const parsed = AuthErrorSchema.safeParse(data);
  if (parsed.success) return parsed.data;

  // Unwrap FastAPI's {detail: {code, message}} envelope
  if (typeof data === "object" && data !== null && "detail" in data) {
    const detail = (data as Record<string, unknown>).detail;
    const nested = AuthErrorSchema.safeParse(detail);
    if (nested.success) return nested.data;
    // Legacy string-detail responses
    if (typeof detail === "string") {
      return { code: "invalid_credentials", message: detail };
    } else if (Array.isArray(detail)) {
      // Handle list of error details (e.g. from Pydantic validation)
      const firstDetail = detail[0];
      if (typeof firstDetail === "object" && firstDetail !== null) {
        const errorDetail = ErrorDetailSchema.safeParse(firstDetail);
        if (errorDetail.success) {
          return { code: "invalid_credentials", message: errorDetail.data.msg };
        }
      }
    } else if (typeof detail === "object" && detail !== null) {
      const errorDetail = ErrorDetailSchema.safeParse(detail);
      if (errorDetail.success) {
        return { code: "invalid_credentials", message: errorDetail.data.msg };
      }
    }
  }

  return { code: "invalid_credentials", message: "Authentication failed" };
}

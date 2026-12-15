/**
 * Raised after the shared fetcher has started a login redirect for a 401.
 *
 * Callers may use this type to avoid showing a second, misleading API error
 * while the browser is already navigating to the authentication flow.
 */
export class UnauthorizedError extends Error {
  constructor() {
    super("Unauthorized");
    this.name = "UnauthorizedError";
  }
}

export class GatewayApiError extends Error {
  constructor(
    fallback: string,
    readonly code: string,
    readonly detail: string,
    readonly params: Record<string, unknown>,
    readonly status?: number,
  ) {
    super(fallback);
  }
}

/**
 * Throw an Error from a failed Gateway REST response.
 *
 * Preserve structured FastAPI refusals for callers that translate them.
 * Other callers retain the string detail or their existing fallback message.
 * Shared by the domain API modules (channels, scheduled tasks) so the envelope
 * format is interpreted in exactly one place.
 */
export async function throwGatewayApiError(
  response: Response,
  fallback: string,
  { preserveUncodedDetail = false } = {},
): Promise<never> {
  const body = (await response.json().catch(() => ({}))) as {
    detail?: unknown;
  } | null;
  const detail = body?.detail;
  if (
    detail &&
    typeof detail === "object" &&
    "code" in detail &&
    typeof detail.code === "string" &&
    "message" in detail &&
    typeof detail.message === "string"
  ) {
    const params = "params" in detail ? detail.params : null;
    throw new GatewayApiError(
      fallback,
      detail.code,
      detail.message,
      params && typeof params === "object" && !Array.isArray(params)
        ? (params as Record<string, unknown>)
        : {},
    );
  }
  if (preserveUncodedDetail) {
    throw new GatewayApiError(
      fallback,
      "",
      typeof detail === "string" ? detail : "",
      {},
    );
  }
  throw new Error(typeof detail === "string" ? detail : fallback);
}

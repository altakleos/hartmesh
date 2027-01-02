import { createHash } from "node:crypto";

import { isAuthDisabledMode } from "../auth/auth-disabled-user";
import { isStaticWebsiteOnly } from "../static-mode";

import type { ProductIdentity } from "./identity";

export const ground = "#0b5d5e";

// The favicon is a 32px rendering of the same drawing.
export function mark(size: number) {
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="${size}" height="${size}">
    <rect width="32" height="32" fill="${ground}"/>
    <path d="M7 12H25 M7 20H25 M12 7V25 M20 7V25" stroke="white" stroke-width="3" stroke-linecap="round"/>
  </svg>`;
}

export const installationEnabled = () =>
  !isStaticWebsiteOnly() && !isAuthDisabledMode();

export function iconRevision(source: string | null) {
  // Bump the recipe when resampling or compositing changes.
  return createHash("sha256")
    .update(`png-v1:180-on-white-or-${ground}:192:512:`)
    .update(source ?? mark(32))
    .digest("hex");
}

export function touchIcon(identity: ProductIdentity | null) {
  if (!identity || !installationEnabled()) return undefined;
  return `/app-icons/${iconRevision(identity.product.browser_icon)}/180.png`;
}

export function unavailable(status: 404 | 503) {
  return new Response(null, {
    status,
    headers: { "Cache-Control": "no-store" },
  });
}

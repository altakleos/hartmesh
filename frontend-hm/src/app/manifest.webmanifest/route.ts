import { getServerSideProductIdentity } from "@/core/product/server";
import {
  iconRevision,
  installationEnabled,
  unavailable,
} from "@/core/product/web-app";

export const dynamic = "force-dynamic";

export async function GET() {
  if (!installationEnabled()) return unavailable(404);
  const identity = await getServerSideProductIdentity();
  if (!identity) return unavailable(503);
  const revision = iconRevision(identity.product.browser_icon);
  return Response.json(
    {
      id: "/",
      scope: "/",
      start_url: "/workspace",
      display: "standalone",
      name: identity.name,
      short_name: identity.name,
      icons: [192, 512].map((size) => ({
        src: `/app-icons/${revision}/${size}.png`,
        sizes: `${size}x${size}`,
        type: "image/png",
        purpose: "any",
      })),
    },
    {
      headers: {
        "Content-Type": "application/manifest+json",
        "Cache-Control": "no-store",
      },
    },
  );
}

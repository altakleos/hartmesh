import { renderIcon } from "@/core/product/render-icon";
import { getServerSideProductIdentity } from "@/core/product/server";
import {
  iconRevision,
  installationEnabled,
  unavailable,
} from "@/core/product/web-app";

export const dynamic = "force-dynamic";

export async function GET(
  _request: Request,
  context: { params: Promise<{ selector?: string[] }> },
) {
  if (!installationEnabled()) return unavailable(404);
  const { selector } = await context.params;
  if (selector?.length !== 2) return unavailable(404);
  const [revision, file] = selector;
  const size = ([180, 192, 512] as const).find((n) => file === `${n}.png`);
  if (!revision || !/^[a-f0-9]{64}$/.test(revision) || !size) {
    return unavailable(404);
  }
  const identity = await getServerSideProductIdentity();
  if (!identity) return unavailable(503);
  const source = identity.product.browser_icon;
  if (revision !== iconRevision(source)) return unavailable(404);
  try {
    const png = await renderIcon(source, size);
    return new Response(new Uint8Array(png), {
      headers: { "Content-Type": "image/png", "Cache-Control": "no-store" },
    });
  } catch {
    return unavailable(503);
  }
}

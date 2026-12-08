/** Gateway responses needed outside browser request interception. */
import { createServer } from "node:http";

const port = Number(process.env.E2E_PRODUCT_GATEWAY_PORT ?? "3019");
if (!Number.isInteger(port) || port < 1 || port > 65535) {
  throw new Error("E2E_PRODUCT_GATEWAY_PORT must be a TCP port");
}
const configured = process.env.E2E_CONFIGURED_PRODUCT_IDENTITY === "1";
const logo =
  "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jX1sAAAAASUVORK5CYII=";
const identity = configured
  ? {
      schema_version: 1,
      mode: "configured",
      name: "HartMesh",
      product: { name: "HartMesh", logo, browser_icon: logo },
      provider: {
        name: "Example Provider",
        logo,
        support_url: "https://support.example.test/",
      },
    }
  : {
      schema_version: 1,
      mode: "default",
      name: "HartMesh",
      product: { name: "HartMesh", logo: null, browser_icon: null },
      provider: null,
    };
const server = createServer((request, response) => {
  response.setHeader("Content-Type", "application/json");
  response.setHeader("Cache-Control", "no-store");
  if (
    request.method === "GET" &&
    request.url === "/api/v1/auth/product-identity"
  ) {
    response.end(JSON.stringify(identity));
    return;
  }
  // WebKit's native download does not pass through Playwright page routes.
  if (
    request.method === "GET" &&
    request.url ===
      "/api/threads/00000000-0000-0000-0000-000000000001/artifacts/mnt/user-data/outputs/stock-count.xlsx?download=true"
  ) {
    response.setHeader("Content-Type", "application/octet-stream");
    response.setHeader(
      "Content-Disposition",
      'attachment; filename="stock-count.xlsx"',
    );
    response.end("Spreadsheet bytes");
    return;
  }
  if (
    configured &&
    request.method === "GET" &&
    request.url === "/api/v1/auth/me" &&
    request.headers.cookie
      ?.split(/;\s*/)
      .includes("access_token=blocking-screen-session")
  ) {
    response.end(
      JSON.stringify({
        id: "default",
        email: "member@example.test",
        system_role: "user",
      }),
    );
    return;
  }
  if (
    configured &&
    request.method === "POST" &&
    request.url === "/api/v1/auth/logout" &&
    request.headers.cookie
      ?.split(/;\s*/)
      .includes("access_token=stalled-logout-session")
  ) {
    // Leave the legacy logout request unanswered until its client disconnects.
    return;
  }
  response.writeHead(503);
  response.end(
    JSON.stringify({ detail: "Gateway unavailable in browser-mocked suite" }),
  );
});
server.listen(port, "127.0.0.1");
for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => {
    server.closeAllConnections();
    server.close();
  });
}

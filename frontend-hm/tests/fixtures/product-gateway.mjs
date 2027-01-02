/** Gateway responses needed outside browser request interception. */
import { readFileSync } from "node:fs";
import { createServer, request as upstreamRequest } from "node:http";

const port = Number(process.env.E2E_PRODUCT_GATEWAY_PORT ?? "3019");
if (!Number.isInteger(port) || port < 1 || port > 65535) {
  throw new Error("E2E_PRODUCT_GATEWAY_PORT must be a TCP port");
}
const storageRefusalPort = process.env.E2E_STORAGE_REFUSAL_GATEWAY_PORT;
const configured = process.env.E2E_CONFIGURED_PRODUCT_IDENTITY === "1";
const authFixture = configured || process.env.E2E_AUTH_GATEWAY_FIXTURE === "1";
const logo =
  "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jX1sAAAAASUVORK5CYII=";
const signInOutageFixture = process.env.E2E_SIGN_IN_OUTAGE_FIXTURE === "1";
// Keep the browser icon within the Gateway's supported range (32px square).
const browserIcon =
  "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAACXBIWXMAAAPoAAAD6AG1e1JrAAAAO0lEQVRIiWPQdzpFU8QwaoHTaBCdGk1F+qMZ7dRoUaE/Wpo6jVY4+qNVptNoq+LUaMPLabTpeGpQt64BH6rsPf9kzvMAAAAASUVORK5CYII=";
const longProductName = "North Coast Inventory and Planning Group";
const productName = signInOutageFixture ? longProductName : "HartMesh";
let outage = false;
let owner;
const identity = configured
  ? {
      schema_version: 1,
      mode: "configured",
      name: productName,
      product: { name: productName, logo, browser_icon: browserIcon },
      provider: null,
    }
  : {
      schema_version: 1,
      mode: "default",
      name: productName,
      product: { name: productName, logo: null, browser_icon: null },
      provider: null,
    };
const server = createServer((request, response) => {
  response.setHeader("Content-Type", "application/json");
  response.setHeader("Cache-Control", "no-store");
  const url = new URL(request.url, "http://localhost");
  if (
    storageRefusalPort &&
    request.method === "POST" &&
    (url.pathname === "/api/shared/publish" ||
      /^\/api\/threads\/[^/]+\/(files|uploads)$/.test(url.pathname))
  ) {
    const upstream = upstreamRequest(
      {
        hostname: "127.0.0.1",
        port: storageRefusalPort,
        path: request.url,
        method: request.method,
        headers: request.headers,
      },
      (reply) => {
        response.writeHead(reply.statusCode ?? 502, reply.headers);
        reply.pipe(response);
      },
    );
    upstream.on("error", () => response.writeHead(502).end());
    request.pipe(upstream);
    return;
  }
  if (
    signInOutageFixture &&
    request.method === "POST" &&
    url.pathname === "/__test/auth-outage"
  ) {
    const lane = url.searchParams.get("lane");
    if (owner && owner !== lane) {
      response.writeHead(409).end();
      return;
    }
    if (url.searchParams.get("state") === "release") {
      owner = undefined;
      outage = false;
    } else {
      owner = lane;
      outage = url.searchParams.get("state") === "offline";
    }
    response.writeHead(204).end();
    return;
  }
  if (outage) {
    request.socket.destroy();
    return;
  }
  if (signInOutageFixture && request.method === "GET") {
    if (url.pathname === "/api/v1/auth/setup-status") {
      response.end(JSON.stringify({ needs_setup: false, sign_on_only: true }));
      return;
    }
    if (url.pathname === "/api/v1/auth/providers") {
      response.end(
        JSON.stringify({
          providers: [
            { id: "company", display_name: "Work Account", type: "oidc" },
          ],
        }),
      );
      return;
    }
  }
  if (
    request.method === "GET" &&
    request.url === "/api/v1/auth/product-identity"
  ) {
    response.end(JSON.stringify(identity));
    return;
  }
  // Browsers can request native downloads outside Playwright interception.
  const downloads =
    "/api/threads/00000000-0000-0000-0000-000000000001/artifacts/mnt/user-data/outputs/";
  if (request.method === "GET" && request.url?.startsWith(downloads)) {
    const name = request.url.slice(downloads.length).split("?download=true")[0];
    if (
      request.url === `${downloads}${name}?download=true` &&
      (name === "stock-count.xlsx" || name === "sample.xlsx")
    ) {
      response.setHeader("Content-Type", "application/octet-stream");
      response.setHeader(
        "Content-Disposition",
        `attachment; filename="${name}"`,
      );
      response.end(
        name === "sample.xlsx"
          ? readFileSync(new URL("./office/sample.xlsx", import.meta.url))
          : "Spreadsheet bytes",
      );
      return;
    }
  }
  const cookies = request.headers.cookie?.split(/;\s*/) ?? [];
  const admin = cookies.includes("access_token=administrator-screen-session");
  if (
    authFixture &&
    request.method === "GET" &&
    request.url === "/api/v1/auth/me" &&
    (admin || cookies.includes("access_token=blocking-screen-session"))
  ) {
    response.end(
      JSON.stringify({
        id: admin ? "administrator" : "default",
        email: admin ? "administrator@example.test" : "member@example.test",
        system_role: admin ? "admin" : "user",
      }),
    );
    return;
  }
  if (
    authFixture &&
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

import type { IncomingMessage, ServerResponse } from "node:http";

import type { Page } from "@playwright/test";

export async function connectRunStream(page: Page, serverURL: string) {
  // Let each engine consume the real streaming response. Continuing an
  // intercepted request with a new origin buffers the response in WebKit.
  await page.addInitScript((url) => {
    const fetchFromBrowser = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const { pathname } = new URL(
        input instanceof Request ? input.url : input,
        location.href,
      );
      if (!/^\/api\/langgraph\/threads\/[^/]+\/runs\/stream$/.test(pathname)) {
        return fetchFromBrowser(input, init);
      }
      const fixture = new URL(pathname.slice("/api/langgraph".length), url);
      if (!(input instanceof Request)) return fetchFromBrowser(fixture, init);
      const request = new Request(input, init);
      return fetchFromBrowser(fixture, {
        method: request.method,
        headers: request.headers,
        body: await request.arrayBuffer(),
        signal: request.signal,
      });
    };
  }, serverURL);
}

export function acceptStreamRequest(
  request: IncomingMessage,
  response: ServerResponse,
) {
  response.setHeader(
    "Access-Control-Allow-Origin",
    request.headers.origin ?? "*",
  );
  response.setHeader("Access-Control-Allow-Credentials", "true");
  response.setHeader("Access-Control-Allow-Methods", "POST");
  response.setHeader(
    "Access-Control-Allow-Headers",
    request.headers["access-control-request-headers"] ?? "",
  );
  response.setHeader("Access-Control-Expose-Headers", "Content-Location");
  if (request.method === "OPTIONS") {
    response.writeHead(204).end();
    return false;
  }
  return true;
}

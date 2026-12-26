import { createServer } from "node:http";
import { type AddressInfo } from "node:net";

import { expect, test, type APIResponse } from "@playwright/test";

const OWN = {
  "content-security-policy": "frame-ancestors 'self'",
  "x-frame-options": "SAMEORIGIN",
};
const NOBODY = {
  "content-security-policy": "frame-ancestors 'none'",
  "x-frame-options": "DENY",
};

/** Every value sent, so that a header sent twice does not pass for one. */
function protection(response: APIResponse) {
  return response
    .headersArray()
    .map(({ name, value }) => [name.toLowerCase(), value])
    .filter(([name]) => Object.hasOwn(OWN, String(name)))
    .sort();
}

test("every page says once who may show it in a frame", async ({ request }) => {
  for (const path of [
    "/",
    "/login",
    "/setup",
    "/workspace/chats/new",
    "/no-such-page",
  ]) {
    const response = await request.get(path, { maxRedirects: 0 });
    expect(protection(response), path).toEqual(Object.entries(OWN));
  }
  const start = await request.get("/start");
  expect(protection(start)).toEqual(Object.entries(NOBODY));
});

test("what the Gateway answers is passed on as it is", async ({ request }) => {
  const response = await request.get("/api/v1/auth/product-identity");
  expect(protection(response)).toEqual([]);
});

test("the product can frame its own page and another site cannot", async ({
  page,
  baseURL,
}) => {
  const framed = `${baseURL}/login`;
  await page.goto("/no-such-page");
  await page.evaluate((src) => {
    const frame = document.createElement("iframe");
    frame.src = src;
    document.body.append(frame);
  }, framed);
  await expect(page.frameLocator("iframe").locator("body")).toContainText(/\S/);

  const site = createServer((_, response) => {
    response.setHeader("Content-Type", "text/html");
    response.end(`<iframe src="${framed}"></iframe>`);
  });
  await new Promise<void>((resolve) => site.listen(0, "127.0.0.1", resolve));
  try {
    const { port } = site.address() as AddressInfo;
    const refused = page.waitForEvent("console", (message) =>
      message.text().includes("frame-ancestors"),
    );
    await page.goto(`http://127.0.0.1:${port}/`);
    await refused;
  } finally {
    site.closeAllConnections();
    site.close();
  }
});

import { expect, test } from "@playwright/test";

import { mockLangGraphAPI } from "../e2e/utils/mock-api";

const text = "Review the latest delivery.";

test("new chat meets the cold mobile typing and send budgets", async ({
  browser,
  baseURL,
}) => {
  test.setTimeout(150_000);
  const runs: { draft: number; send: number; scriptBytes: number }[] = [];
  for (let index = 0; index < 3; index += 1) {
    const context = await browser.newContext({
      viewport: { width: 360, height: 640 },
      isMobile: true,
      hasTouch: true,
      locale: "en-US",
      baseURL,
    });
    try {
      const page = await context.newPage();
      mockLangGraphAPI(page);
      const cdp = await context.newCDPSession(page);
      await cdp.send("Network.enable");
      await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
      await cdp.send("Emulation.setCPUThrottlingRate", { rate: 4 });
      await cdp.send("Network.emulateNetworkConditionsByRule", {
        offline: false,
        matchedNetworkConditions: [
          `${baseURL}/_next/*`,
          `${baseURL}/workspace/chats/new`,
        ].map((urlPattern) => ({
          urlPattern,
          latency: 2000,
          downloadThroughput: 50_000,
          uploadThroughput: 50_000,
        })),
      });
      const scripts = new Map<string, string>();
      let scriptBytes = 0;
      cdp.on("Network.responseReceived", ({ requestId, type, response }) => {
        if (type === "Script") scripts.set(requestId, response.url);
      });
      cdp.on("Network.loadingFinished", ({ requestId, encodedDataLength }) => {
        if (scripts.has(requestId)) scriptBytes += encodedDataLength;
      });

      const start = performance.now();
      await page.goto("/workspace/chats/new", { waitUntil: "commit" });
      const field = page.getByRole("textbox", { name: "Message" });
      await expect(field).toBeVisible({ timeout: 45_000 });
      const initialField = await field.elementHandle();
      await field.pressSequentially("R");
      await expect(field).toHaveValue("R");
      const draft = performance.now() - start;

      const untilEightSeconds = 8000 - (performance.now() - start);
      if (untilEightSeconds > 0) {
        await new Promise((resolve) => setTimeout(resolve, untilEightSeconds));
      }
      await field.pressSequentially(text.slice(1));
      await field.press("ArrowLeft");
      await field.press("ArrowLeft");
      await expect(field).toHaveValue(text);
      expect(
        await field.evaluate(
          (element: HTMLTextAreaElement) => element.selectionStart,
        ),
      ).toBe(text.length - 2);

      const send = page.getByRole("button", { name: "Send", exact: true });
      await expect(send).toBeEnabled({ timeout: 45_000 });
      const enabled = performance.now() - start;
      runs.push({ draft, send: enabled, scriptBytes });
      expect(
        await field.evaluate((live, early) => live === early, initialField),
      ).toBe(true);
      await expect(field).toHaveValue(text);
      expect(
        await field.evaluate(
          (element) => (element as HTMLTextAreaElement).selectionStart,
        ),
      ).toBe(text.length - 2);

      const submission = page.waitForRequest(
        (request) =>
          request.method() === "POST" &&
          new URL(request.url()).pathname.endsWith("/runs/stream"),
      );
      await send.click();
      expect(JSON.stringify((await submission).postDataJSON())).toContain(text);
    } finally {
      await context.close();
    }
  }
  console.log("Cold new chat trials (ms and transferred bytes)", runs);
  const median = (value: keyof (typeof runs)[number]) =>
    runs.map((run) => run[value]).sort((a, b) => a - b)[1]!;
  expect(median("draft")).toBeLessThanOrEqual(7_000);
  expect(median("send")).toBeLessThanOrEqual(25_000);
  expect(median("scriptBytes")).toBeLessThanOrEqual(750_000);
});

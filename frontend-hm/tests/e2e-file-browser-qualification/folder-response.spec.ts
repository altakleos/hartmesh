import { expect, test } from "@playwright/test";

import { observeFolderReads, takeFolderRead } from "./folder-response";

test("folder evidence belongs to a fresh response consumed by this page", async ({
  page,
}) => {
  const url =
    "https://workspace.test/api/file-browser/v1/personal/folder?path=";
  let requests = 0;
  await page.route("https://workspace.test/**", async (route) => {
    if (route.request().url() === url) {
      requests++;
      await route.fulfill({
        headers: { "x-trace-id": String(requests) },
        json: { files: [requests] },
      });
    } else {
      await route.fulfill({ contentType: "text/html", body: "Files" });
    }
  });
  await observeFolderReads(page);
  await page.goto("https://workspace.test/");
  const response = page.waitForResponse(url);
  const seen = await page.evaluate(async (url) => {
    const result = await fetch(url);
    return result.json() as Promise<unknown>;
  }, url);
  expect(seen).toEqual({ files: [1] });
  expect(await takeFolderRead(page, await response)).toEqual(seen);
  await expect(takeFolderRead(page, await response)).rejects.toThrow();
  const unread = page.waitForResponse(url);
  await page.evaluate(async (url) => {
    await fetch(url);
  }, url);
  await expect(takeFolderRead(page, await unread)).rejects.toThrow();
  // An older Response for the same URL cannot claim a later body's trace.
  await page.evaluate(async (url) => {
    await (await fetch(url)).json();
  }, url);
  await expect(takeFolderRead(page, await unread)).rejects.toThrow();
  expect(requests).toBe(3);
});

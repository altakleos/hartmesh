import {
  expect,
  type Page,
  type Response as PlaywrightResponse,
} from "@playwright/test";

type ObservedWindow = Window & {
  lastFolderRead?: {
    url: string;
    trace: string | null;
    body: Promise<unknown>;
  };
};

// Chromium can release the DevTools body when the query retires, even
// though the app parsed it and rendered the rows. Observe that same read.
// Return the native promise unchanged, without cloning or fetching again.
export async function observeFolderReads(page: Page) {
  await page.addInitScript(() => {
    // eslint-disable-next-line @typescript-eslint/unbound-method -- explicitly bound to the original receiver with call below
    const json = Response.prototype.json;
    Response.prototype.json = function (this: Response) {
      const body = json.call(this) as Promise<unknown>;
      if (this.url.startsWith(location.origin + "/api/file-browser/v1/")) {
        const url = new URL(this.url);
        if (
          /^\/api\/file-browser\/v1\/(personal|shared)\/folder$/.test(
            url.pathname,
          )
        ) {
          (window as ObservedWindow).lastFolderRead = {
            url: this.url,
            trace: this.headers.get("x-trace-id"),
            body,
          };
        }
      }
      return body;
    };
  });
}

export async function takeFolderRead(page: Page, response: PlaywrightResponse) {
  const trace = await response.headerValue("x-trace-id");
  expect(trace).toBeTruthy();
  return page.evaluate(
    ({ url, trace }) => {
      const observed = window as ObservedWindow;
      const read = observed.lastFolderRead;
      delete observed.lastFolderRead;
      if (read?.url !== url || read.trace !== trace)
        throw new Error(
          "Expected the app to consume this exact folder response",
        );
      return read.body;
    },
    { url: response.url(), trace },
  );
}

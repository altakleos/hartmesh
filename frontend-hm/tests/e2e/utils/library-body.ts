import type { Page, Request } from "@playwright/test";

// WebKit can omit file bytes from intercepted writes. These fixtures write
// one text file at a time. Observe the bytes sent to the native transport.
export async function observeLibraryWrites(page: Page) {
  await page.addInitScript(() => {
    window.XMLHttpRequest = class extends XMLHttpRequest {
      override send(body?: XMLHttpRequestBodyInit | Document | null) {
        if (body instanceof Blob || body instanceof FormData)
          Object.assign(window, { lastLibraryPayload: body });
        super.send(body);
      }
    };
  });
}

export async function libraryBody(page: Page, request: Request) {
  return (
    request.postDataBuffer() ??
    Buffer.from(
      await page.evaluate(async () => {
        const blob = (
          window as unknown as Window & { lastLibraryPayload: Blob }
        ).lastLibraryPayload;
        return Array.from(new Uint8Array(await blob.arrayBuffer()));
      }),
    )
  );
}

// WebKit supplies the multipart envelope but can drop its file data. Encode
// the original FormData again and keep the generated boundary with it.
export async function multipartWrite(page: Page, request: Request) {
  if (
    request.method() !== "POST" ||
    !request.headers()["content-type"]?.startsWith("multipart/form-data") ||
    page.context().browser()?.browserType().name() !== "webkit"
  )
    return {};
  const { bytes, type } = await page.evaluate(async () => {
    const form = (
      window as unknown as Window & { lastLibraryPayload: FormData }
    ).lastLibraryPayload;
    const response = new Response(form);
    return {
      bytes: Array.from(new Uint8Array(await response.arrayBuffer())),
      type: response.headers.get("content-type")!,
    };
  });
  return {
    postData: Buffer.from(bytes),
    headers: {
      ...request.headers(),
      "content-type": type,
      "content-length": String(bytes.length),
    },
  };
}

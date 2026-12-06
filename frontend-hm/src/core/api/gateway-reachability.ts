interface GatewayMonitor {
  check: () => void;
  isUnreachable: () => boolean;
}

let monitor: GatewayMonitor | undefined;

/** One signed-in workspace owns verification in this browser tab. */
export function observeGatewayFailures(observer: GatewayMonitor): () => void {
  monitor = observer;
  return () => {
    if (monitor === observer) monitor = undefined;
  };
}

export function isGatewayUnreachable(): boolean {
  return monitor?.isUnreachable() ?? false;
}

function preserveResponseMetadata(
  body: Response,
  original: Response,
): Response {
  const clone = body.clone.bind(body);
  return Object.defineProperties(body, {
    url: { value: original.url },
    type: { value: original.type },
    redirected: { value: original.redirected },
    headers: { value: original.headers },
    clone: { value: () => preserveResponseMetadata(clone(), original) },
  });
}

export async function fetchWithGatewayObservation(
  input: RequestInfo | URL,
  init?: RequestInit,
): Promise<Response> {
  const observer = monitor;
  if (!observer) return globalThis.fetch(input, init);

  const signal =
    init?.signal ?? (input instanceof Request ? input.signal : undefined);
  let reported = false;
  const reportFailure = (error?: unknown) => {
    if (
      reported ||
      monitor !== observer ||
      signal?.aborted ||
      (error instanceof Error && error.name === "AbortError")
    ) {
      return;
    }
    reported = true;
    observer.check();
  };

  let response: Response;
  try {
    response = await globalThis.fetch(input, init);
  } catch (error) {
    reportFailure(error);
    throw error;
  }
  if ([502, 503, 504].includes(response.status)) reportFailure();
  // Chromium can expose a body stream for intercepted no-content responses.
  // The Response constructor still rejects a body for these status codes.
  if (
    !response.body ||
    [204, 205, 304].includes(response.status) ||
    signal?.aborted ||
    monitor !== observer
  ) {
    return response;
  }

  // Observe actual read failures without cloning or draining the upstream body.
  // The caller keeps backpressure, cancellation and the original read error.
  const reader = response.body.getReader();
  let cancelled = false;
  const body = new ReadableStream<Uint8Array>({
    async pull(controller) {
      try {
        const { done, value } = await reader.read();
        if (cancelled) return;
        if (done) controller.close();
        else controller.enqueue(value);
      } catch (error) {
        if (!cancelled) reportFailure(error);
        throw error;
      }
    },
    cancel(reason) {
      cancelled = true;
      return reader.cancel(reason);
    },
  });
  return preserveResponseMetadata(new Response(body, response), response);
}

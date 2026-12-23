import { afterEach, expect, test, rs } from "@rstest/core";

import { takeRefusal } from "@/core/agent-instances/errors";
import {
  cancelActiveThreadRun,
  clearReconnectRun,
  getAPIClient,
  injectCsrfHeader,
  isInactiveRunStreamError,
  isRunNotCancellableError,
  StreamReplayGapError,
} from "@/core/api/api-client";
import {
  observeSubmission,
  submissionErrorOrigin,
} from "@/core/api/submission-lifecycle";

function makeSessionStorage() {
  const values = new Map<string, string>();
  return {
    getItem: rs.fn((key: string) => values.get(key) ?? null),
    removeItem: rs.fn((key: string) => {
      values.delete(key);
    }),
    setItem: rs.fn((key: string, value: string) => {
      values.set(key, value);
    }),
  };
}

test("a first-message thread creation refusal retains its submission origin without wire tokens", async () => {
  rs.stubGlobal("window", { location: { origin: "http://localhost:2026" } });
  const metadata = {};
  const origin = {
    threadId: "create-refusal-thread",
    sequence: 7,
    retired: false,
  };
  const failed = rs.fn();
  observeSubmission({ messages: [] }, metadata, {
    origin,
    created: rs.fn(),
    failed,
  });
  const fetchFn = rs.fn(async () =>
    Response.json({ detail: { code: "files-full" } }, { status: 507 }),
  );
  rs.stubGlobal("fetch", fetchFn);
  let error: unknown;
  try {
    await getAPIClient().threads.create({
      threadId: origin.threadId,
      metadata,
    });
  } catch (failure) {
    error = failure;
  }
  expect(error).toMatchObject({ status: 507 });
  expect(submissionErrorOrigin(error)).toBe(origin);
  expect(failed).toHaveBeenCalledWith(error);
  expect(fetchFn).toHaveBeenCalledTimes(1);
  const init = fetchFn.mock.calls[0] as unknown as [unknown, RequestInit];
  const body = init[1].body;
  if (typeof body !== "string")
    throw new Error("Expected the SDK JSON request body");
  expect(JSON.parse(body)).toMatchObject({
    thread_id: origin.threadId,
    metadata: {},
  });
  expect(Object.keys(metadata)).toEqual([]);
});

function makeSSEResponse(body: string, headers?: HeadersInit) {
  return new Response(body, {
    status: 200,
    headers: {
      "Content-Type": "text/event-stream",
      ...headers,
    },
  });
}

afterEach(() => {
  rs.unstubAllGlobals();
});

const closedWorkspaceFrame = {
  name: "ResidentInterrupted",
  message: "diagnostic only",
  reason: "storage-recovery",
};
const lostCommandFrame = {
  name: "ExecutionUnavailable",
  message: "diagnostic only",
  status: 409,
  reason: "execution-unavailable",
  execution_reason: "workspace-outcome-unverified",
};
test.each([
  ["start", closedWorkspaceFrame],
  ["join", closedWorkspaceFrame],
  ["start", lostCommandFrame],
  ["join", lostCommandFrame],
] as const)(
  "captures a raw refusal frame before yielding it unchanged on %s (%j)",
  async (mode, payload) => {
    const thread = `agent-frame-${mode}-${payload.name}`;
    rs.stubGlobal("window", { location: { origin: "http://localhost:2026" } });
    rs.stubGlobal(
      "fetch",
      rs.fn(async (input: RequestInfo | URL) => {
        const url =
          typeof input === "string"
            ? input
            : input instanceof URL
              ? input.href
              : input.url;
        if (url.endsWith("/runs/run-refusal"))
          return Response.json({ status: "running" });
        return makeSSEResponse(
          `event: error\ndata: ${JSON.stringify(payload)}\n\n`,
        );
      }),
    );
    const stream =
      mode === "start"
        ? getAPIClient(true).runs.stream(thread, "lead_agent")
        : getAPIClient(true).runs.joinStream(thread, "run-refusal");
    const entry = await stream.next();
    expect(entry.value).toMatchObject({ event: "error", data: payload });
    expect(takeRefusal(thread)).toEqual({
      name: payload.name,
      reason: payload.reason,
      detail: payload.message,
      ...("execution_reason" in payload
        ? { status: payload.status, executionReason: payload.execution_reason }
        : {}),
      extra: {},
    });
    expect(takeRefusal(thread)).toBeNull();
    await stream.return(undefined);
  },
);

test.each(["start", "join"])(
  "captures an HTTP refusal and rethrows the original SDK error on %s",
  async (mode) => {
    const thread = `agent-http-${mode}`;
    rs.stubGlobal("window", { location: { origin: "http://localhost:2026" } });
    rs.stubGlobal(
      "fetch",
      rs.fn(async (input: RequestInfo | URL) => {
        const url =
          typeof input === "string"
            ? input
            : input instanceof URL
              ? input.href
              : input.url;
        if (url.endsWith("/runs/run-refusal"))
          return Response.json({ status: "running" });
        return Response.json(
          {
            reason: "execution-unavailable",
            execution_reason: "operator-hold",
            detail: "private diagnostic",
          },
          { status: 409 },
        );
      }),
    );
    const stream =
      mode === "start"
        ? getAPIClient(true).runs.stream(thread, "lead_agent")
        : getAPIClient(true).runs.joinStream(thread, "run-refusal");
    const error: unknown = await stream
      .next()
      .catch((failure: unknown) => failure);
    expect(error).toMatchObject({
      status: 409,
      message: expect.stringContaining("HTTP 409:"),
    });
    expect(takeRefusal(thread)).toEqual({
      status: 409,
      reason: "execution-unavailable",
      executionReason: "operator-hold",
      detail: "private diagnostic",
      extra: { detail: "private diagnostic" },
    });
  },
);

test.each([507, 503])(
  "does not retry a structured storage admission refusal with HTTP %s",
  async (status) => {
    rs.stubGlobal("window", { location: { origin: "http://localhost:2026" } });
    const code = status === 507 ? "files-full" : "storage-unavailable";
    const fetchFn = rs.fn(async () =>
      Response.json(
        {
          detail: {
            code,
            reason: status === 503 ? "space-not-assigned" : undefined,
          },
        },
        { status },
      ),
    );
    rs.stubGlobal("fetch", fetchFn);
    const consume = async () => {
      for await (const event of getAPIClient().runs.stream(
        `storage-refusal-${status}`,
        "lead_agent",
        { input: { messages: [] } },
      ))
        void event;
    };
    await expect(consume()).rejects.toMatchObject({
      status,
      refusal: { code },
    });
    expect(fetchFn).toHaveBeenCalledTimes(1);
  },
);

test("identifies inactive run stream errors", () => {
  const error = Object.assign(
    new Error(
      'HTTP 409: {"detail":"Run run-1 is not active on this worker and cannot be streamed"}',
    ),
    { status: 409 },
  );

  expect(isInactiveRunStreamError(error)).toBe(true);
});

test("does not classify unrelated conflict errors as inactive streams", () => {
  const error = Object.assign(new Error("HTTP 409: run is still active"), {
    status: 409,
  });

  expect(isInactiveRunStreamError(error)).toBe(false);
});

test("clears matching reconnect metadata", () => {
  const sessionStorage = makeSessionStorage();
  sessionStorage.setItem("lg:stream:thread-1", "run-1");
  rs.stubGlobal("window", { sessionStorage });

  clearReconnectRun("thread-1", "run-1");

  expect(sessionStorage.removeItem).toHaveBeenCalledWith("lg:stream:thread-1");
});

test("keeps newer reconnect metadata", () => {
  const sessionStorage = makeSessionStorage();
  sessionStorage.setItem("lg:stream:thread-1", "newer-run");
  rs.stubGlobal("window", { sessionStorage });

  clearReconnectRun("thread-1", "stale-run");

  expect(sessionStorage.removeItem).not.toHaveBeenCalled();
});

test("ignores reconnect metadata storage access failures", () => {
  rs.stubGlobal("window", {
    get sessionStorage() {
      throw new DOMException("Blocked", "SecurityError");
    },
  });

  expect(() => clearReconnectRun("thread-1", "run-1")).not.toThrow();
});

test("clears stale reconnect metadata when join stream cannot be resumed", async () => {
  const sessionStorage = makeSessionStorage();
  sessionStorage.setItem("lg:stream:thread-1", "run-1");
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal(
    "fetch",
    rs.fn(async () => {
      return new Response(
        JSON.stringify({
          detail:
            "Run run-1 is not active on this worker and cannot be streamed",
        }),
        { status: 409 },
      );
    }),
  );

  await expect(
    getAPIClient(true).runs.joinStream("thread-1", "run-1").next(),
  ).resolves.toMatchObject({ done: true });

  expect(sessionStorage.removeItem).toHaveBeenCalledWith("lg:stream:thread-1");
});

test("rethrows unrelated streaming errors", async () => {
  const sessionStorage = makeSessionStorage();
  sessionStorage.setItem("lg:stream:thread-1", "run-1");
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal(
    "fetch",
    rs.fn(async () => {
      return new Response(JSON.stringify({ detail: "run is still active" }), {
        status: 409,
      });
    }),
  );

  await expect(
    getAPIClient(true).runs.joinStream("thread-1", "run-1").next(),
  ).rejects.toThrow("HTTP 409");

  expect(sessionStorage.removeItem).not.toHaveBeenCalled();
});

test("identifies terminal-state cancel conflicts", () => {
  const error = Object.assign(
    new Error(
      'HTTP 409: {"detail":"Run run-1 is not cancellable (status: success)"}',
    ),
    { status: 409 },
  );

  expect(isRunNotCancellableError(error)).toBe(true);
});

test("does not classify not-active-on-worker cancel as terminal", () => {
  // A run still pending/running on another worker is a real cancel failure —
  // it must stay visible and must NOT be swallowed.
  const error = Object.assign(
    new Error(
      'HTTP 409: {"detail":"Run run-1 is not active on this worker and cannot be cancelled"}',
    ),
    { status: 409 },
  );

  expect(isRunNotCancellableError(error)).toBe(false);
});

test("swallows terminal-state cancel 409 and clears stale key", async () => {
  const sessionStorage = makeSessionStorage();
  sessionStorage.setItem("lg:stream:thread-1", "run-1");
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal(
    "fetch",
    rs.fn(async () => {
      return new Response(
        JSON.stringify({
          detail: "Run run-1 is not cancellable (status: success)",
        }),
        { status: 409 },
      );
    }),
  );

  // Resolves (no throw) — cancelling an already-finished run is a no-op.
  await expect(
    getAPIClient(true).runs.cancel("thread-1", "run-1"),
  ).resolves.toBeUndefined();

  expect(sessionStorage.removeItem).toHaveBeenCalledWith("lg:stream:thread-1");
});

test("rethrows not-active-on-worker cancel 409", async () => {
  const sessionStorage = makeSessionStorage();
  sessionStorage.setItem("lg:stream:thread-1", "run-1");
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal(
    "fetch",
    rs.fn(async () => {
      return new Response(
        JSON.stringify({
          detail:
            "Run run-1 is not active on this worker and cannot be cancelled",
        }),
        { status: 409 },
      );
    }),
  );

  await expect(
    getAPIClient(true).runs.cancel("thread-1", "run-1"),
  ).rejects.toThrow("HTTP 409");

  expect(sessionStorage.removeItem).not.toHaveBeenCalled();
});

test("waits for the current run cancellation before forgetting its reconnect key", async () => {
  const sessionStorage = makeSessionStorage();
  sessionStorage.setItem("lg:stream:thread-stop", "run-stop");
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  let finishCancellation!: (response: Response) => void;
  const pending = new Promise<Response>((resolve) => {
    finishCancellation = resolve;
  });
  const fetchFn = rs.fn(
    (_url: string | URL, _options?: RequestInit) => pending,
  );
  rs.stubGlobal("fetch", fetchFn);
  let stopped = false;
  const cancellation = cancelActiveThreadRun("thread-stop").then(() => {
    stopped = true;
  });
  await rs.waitFor(() => expect(fetchFn).toHaveBeenCalledTimes(1));
  const url = new URL(String(fetchFn.mock.calls[0]?.[0]));
  expect(url.pathname).toContain("/threads/thread-stop/runs/run-stop/cancel");
  expect(url.searchParams.get("wait")).toBe("1");
  expect(stopped).toBe(false);
  expect(sessionStorage.getItem("lg:stream:thread-stop")).toBe("run-stop");
  finishCancellation(new Response(null, { status: 204 }));
  await cancellation;
  expect(stopped).toBe(true);
  expect(sessionStorage.getItem("lg:stream:thread-stop")).toBeNull();
});

test("short-circuits reconnect to a terminal run", async () => {
  const sessionStorage = makeSessionStorage();
  sessionStorage.setItem("lg:stream:thread-1", "run-1");
  const fetchFn = rs.fn(async (url: string | URL) => {
    const path = url.toString();
    // Preflight GET /threads/{tid}/runs/{runId} reports a finished run.
    if (path.endsWith("/runs/run-1")) {
      return new Response(JSON.stringify({ status: "success" }), {
        status: 200,
      });
    }
    // If join were attempted it must never run; fail loudly if it does.
    return new Response(JSON.stringify({ detail: "unexpected join" }), {
      status: 500,
    });
  });
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal("fetch", fetchFn);

  const gen = getAPIClient(true).runs.joinStream("thread-1", "run-1");
  await expect(gen.next()).resolves.toMatchObject({ done: true });

  // Preflight only — no stream/join request beyond the GET.
  expect(fetchFn).toHaveBeenCalledTimes(1);
  expect(sessionStorage.removeItem).toHaveBeenCalledWith("lg:stream:thread-1");
});

test("falls back to join when preflight cannot resolve the run", async () => {
  const sessionStorage = makeSessionStorage();
  sessionStorage.setItem("lg:stream:thread-1", "run-1");
  const fetchFn = rs.fn(async (url: string | URL) => {
    const path = url.toString();
    // Preflight GET 404s (record evicted) — must fall back to join.
    if (path.endsWith("/runs/run-1")) {
      return new Response(JSON.stringify({ detail: "Run run-1 not found" }), {
        status: 404,
      });
    }
    // Join then surfaces the inactive-stream 409 and clears the key.
    return new Response(
      JSON.stringify({
        detail: "Run run-1 is not active on this worker and cannot be streamed",
      }),
      { status: 409 },
    );
  });
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal("fetch", fetchFn);

  await expect(
    getAPIClient(true).runs.joinStream("thread-1", "run-1").next(),
  ).resolves.toMatchObject({ done: true });

  expect(sessionStorage.removeItem).toHaveBeenCalledWith("lg:stream:thread-1");
});

test("proceeds to join when the run is still active", async () => {
  // Positive path: a running/pending run must NOT be short-circuited — the
  // preflight must let the real join through so an in-flight stream can be
  // rejoined. Proves the guard does not over-eagerly skip active runs.
  const sessionStorage = makeSessionStorage();
  sessionStorage.setItem("lg:stream:thread-1", "run-1");
  const fetchFn = rs.fn(async (url: string | URL) => {
    const path = url.toString();
    // Preflight GET reports an active run.
    if (path.endsWith("/runs/run-1")) {
      return new Response(JSON.stringify({ status: "running" }), {
        status: 200,
      });
    }
    // The real join is attempted (here it surfaces the inactive-stream 409,
    // which the wrapper catches and clears the key — same path as production).
    return new Response(
      JSON.stringify({
        detail: "Run run-1 is not active on this worker and cannot be streamed",
      }),
      { status: 409 },
    );
  });
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal("fetch", fetchFn);

  await expect(
    getAPIClient(true).runs.joinStream("thread-1", "run-1").next(),
  ).resolves.toMatchObject({ done: true });

  // Two requests: preflight GET + the real join. A short-circuit would be one.
  expect(fetchFn).toHaveBeenCalledTimes(2);
  expect(sessionStorage.removeItem).toHaveBeenCalledWith("lg:stream:thread-1");
});

test("requests incremental modes for initial and rejoined chat streams", async () => {
  const sessionStorage = makeSessionStorage();
  let initialStreamBody: Record<string, unknown> | undefined;
  let joinedStreamModes: unknown;
  const fetchFn = rs.fn(async (url: string | URL, init?: RequestInit) => {
    const requestUrl = new URL(url.toString());
    if (requestUrl.pathname.endsWith("/threads/thread-modes/runs/stream")) {
      if (typeof init?.body !== "string") {
        throw new Error("Expected a JSON request body for the initial stream");
      }
      initialStreamBody = JSON.parse(init.body);
      return makeSSEResponse("event: end\ndata: null\n\n", {
        "Content-Location": "/threads/thread-modes/runs/run-modes",
      });
    }
    if (requestUrl.pathname.endsWith("/runs/run-modes")) {
      return new Response(JSON.stringify({ status: "running" }), {
        status: 200,
      });
    }
    if (requestUrl.pathname.endsWith("/runs/run-modes/stream")) {
      joinedStreamModes = JSON.parse(
        requestUrl.searchParams.get("stream_mode") ?? "null",
      );
      return makeSSEResponse("event: end\ndata: null\n\n");
    }
    return new Response(JSON.stringify({ detail: "unexpected request" }), {
      status: 500,
    });
  });
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal("fetch", fetchFn);

  for await (const _entry of getAPIClient(true).runs.stream(
    "thread-modes",
    "lead_agent",
    { streamMode: ["values"] },
  )) {
    // Drain the initial stream so its lazy request is issued.
    void _entry;
  }
  for await (const _entry of getAPIClient(true).runs.joinStream(
    "thread-modes",
    "run-modes",
    { streamMode: ["values"] },
  )) {
    // Drain the rejoined stream so its lazy request is issued.
    void _entry;
  }

  const incrementalModes = ["messages-tuple", "updates", "custom"];
  expect(initialStreamBody?.stream_mode).toEqual(incrementalModes);
  expect(joinedStreamModes).toEqual(incrementalModes);
});

test("passes AbortSignals through initial and directly-signalled join streams", async () => {
  const sessionStorage = makeSessionStorage();
  const initialController = new AbortController();
  const joinController = new AbortController();
  let initialSignal: AbortSignal | null | undefined;
  let joinSignal: AbortSignal | null | undefined;
  const fetchFn = rs.fn(async (url: string | URL, init?: RequestInit) => {
    const requestUrl = new URL(url.toString());
    if (requestUrl.pathname.endsWith("/threads/thread-signal/runs/stream")) {
      initialSignal = init?.signal;
      return makeSSEResponse("event: end\ndata: null\n\n", {
        "Content-Location": "/threads/thread-signal/runs/run-signal",
      });
    }
    if (requestUrl.pathname.endsWith("/runs/run-signal")) {
      return new Response(JSON.stringify({ status: "running" }), {
        status: 200,
      });
    }
    if (requestUrl.pathname.endsWith("/runs/run-signal/stream")) {
      joinSignal = init?.signal;
      return makeSSEResponse("event: end\ndata: null\n\n");
    }
    return new Response(JSON.stringify({ detail: "unexpected request" }), {
      status: 500,
    });
  });
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal("fetch", fetchFn);

  for await (const _entry of getAPIClient(true).runs.stream(
    "thread-signal",
    "lead_agent",
    { signal: initialController.signal },
  )) {
    void _entry;
  }
  for await (const _entry of getAPIClient(true).runs.joinStream(
    "thread-signal",
    "run-signal",
    joinController.signal,
  )) {
    void _entry;
  }

  expect(initialSignal).toBe(initialController.signal);
  expect(joinSignal).toBe(joinController.signal);
});

test("recovers a join stream gap from durable state and resumes after the retained tail", async () => {
  const sessionStorage = makeSessionStorage();
  sessionStorage.setItem("lg:stream:thread-1", "run-1");
  const gap = {
    code: "stream_replay_gap",
    run_id: "run-1",
    requested_event_id: "1-0",
    earliest_available_event_id: "2-0",
    latest_available_event_id: "3-0",
    recovery: "reload_durable_state",
  };
  const recoveryRequests: RequestInit[] = [];
  const fetchFn = rs.fn(async (url: string | URL, init?: RequestInit) => {
    const path = url.toString();
    if (path.endsWith("/runs/run-1")) {
      return new Response(JSON.stringify({ status: "running" }), {
        status: 200,
      });
    }
    if (path.includes("/runs/run-1/stream")) {
      recoveryRequests.push(init ?? {});
      if (recoveryRequests.length === 1) {
        return makeSSEResponse(`event: gap\ndata: ${JSON.stringify(gap)}\n\n`);
      }
      return makeSSEResponse("event: end\ndata: null\n\n");
    }
    if (path.includes("/threads/thread-1/state")) {
      return new Response(
        JSON.stringify({
          values: { messages: [{ type: "ai", content: "durable" }] },
          next: [],
          tasks: [],
          metadata: {},
          created_at: null,
          checkpoint: {},
          parent_checkpoint: null,
        }),
        { status: 200 },
      );
    }
    return new Response(JSON.stringify({ detail: "unexpected request" }), {
      status: 500,
    });
  });
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal("fetch", fetchFn);

  const received: Array<{ id?: string; event: string; data: unknown }> = [];
  for await (const entry of getAPIClient(true).runs.joinStream(
    "thread-1",
    "run-1",
    { lastEventId: "1-0" },
  )) {
    received.push(entry);
  }

  expect(received).toEqual([
    {
      event: "custom",
      data: { type: "stream_replay_gap", ...gap },
    },
    {
      event: "values",
      data: { messages: [{ type: "ai", content: "durable" }] },
    },
    { event: "end", data: null },
  ]);
  expect(new Headers(recoveryRequests[1]?.headers).get("Last-Event-ID")).toBe(
    "3-0",
  );
});

test("recovers a gap emitted by the initial run stream", async () => {
  const sessionStorage = makeSessionStorage();
  const gap = {
    code: "stream_replay_gap",
    run_id: "run-2",
    requested_event_id: null,
    earliest_available_event_id: "4-0",
    latest_available_event_id: "5-0",
    recovery: "reload_durable_state",
  };
  const recoveryHeaders: Headers[] = [];
  const fetchFn = rs.fn(async (url: string | URL, init?: RequestInit) => {
    const path = url.toString();
    if (path.endsWith("/threads/thread-2/runs/stream")) {
      return makeSSEResponse(`event: gap\ndata: ${JSON.stringify(gap)}\n\n`, {
        "Content-Location": "/threads/thread-2/runs/run-2",
      });
    }
    if (path.includes("/threads/thread-2/state")) {
      return new Response(
        JSON.stringify({
          values: { messages: [{ type: "ai", content: "checkpoint" }] },
        }),
        { status: 200 },
      );
    }
    if (path.includes("/runs/run-2/stream")) {
      recoveryHeaders.push(new Headers(init?.headers));
      return makeSSEResponse("event: end\ndata: null\n\n");
    }
    return new Response(JSON.stringify({ detail: "unexpected request" }), {
      status: 500,
    });
  });
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal("fetch", fetchFn);

  const received: Array<{ id?: string; event: string; data: unknown }> = [];
  for await (const entry of getAPIClient(true).runs.stream(
    "thread-2",
    "lead_agent",
    { streamResumable: true },
  )) {
    received.push(entry);
  }

  expect(received).toEqual([
    {
      event: "custom",
      data: { type: "stream_replay_gap", ...gap },
    },
    {
      event: "values",
      data: { messages: [{ type: "ai", content: "checkpoint" }] },
    },
    { event: "end", data: null },
  ]);
  expect(recoveryHeaders[0]?.get("Last-Event-ID")).toBe("5-0");
});

test("recovers from stream replay gap with null retained bounds", async () => {
  const sessionStorage = makeSessionStorage();
  const gap = {
    code: "stream_replay_gap",
    run_id: "run-null-bounds",
    requested_event_id: "1-0",
    earliest_available_event_id: null,
    latest_available_event_id: null,
    recovery: "reload_durable_state",
  };
  let recoveryLastEventId: string | null = "sentinel";
  const fetchFn = rs.fn(async (url: string | URL, init?: RequestInit) => {
    const path = url.toString();
    if (path.endsWith("/threads/thread-null/runs/stream")) {
      return makeSSEResponse(`event: gap\ndata: ${JSON.stringify(gap)}\n\n`, {
        "Content-Location": "/threads/thread-null/runs/run-null-bounds",
      });
    }
    if (path.includes("/threads/thread-null/state")) {
      return new Response(
        JSON.stringify({
          values: { messages: [{ type: "ai", content: "checkpoint" }] },
        }),
        { status: 200 },
      );
    }
    if (path.includes("/runs/run-null-bounds/stream")) {
      const headers = new Headers(init?.headers);
      recoveryLastEventId = headers.get("Last-Event-ID");
      return makeSSEResponse("event: end\ndata: null\n\n");
    }
    return new Response(JSON.stringify({ detail: "unexpected request" }), {
      status: 500,
    });
  });
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal("fetch", fetchFn);

  const received: Array<{ id?: string; event: string; data: unknown }> = [];
  for await (const entry of getAPIClient(true).runs.stream(
    "thread-null",
    "lead_agent",
    { streamResumable: true },
  )) {
    received.push(entry);
  }

  expect(received).toEqual([
    {
      event: "custom",
      data: { type: "stream_replay_gap", ...gap },
    },
    {
      event: "values",
      data: { messages: [{ type: "ai", content: "checkpoint" }] },
    },
    { event: "end", data: null },
  ]);
  expect(recoveryLastEventId).toBeNull();
});

test("clears reconnect metadata when an initial stream gap resume is inactive", async () => {
  const sessionStorage = makeSessionStorage();
  const gap = {
    code: "stream_replay_gap",
    run_id: "run-inactive-resume",
    requested_event_id: null,
    earliest_available_event_id: "4-0",
    latest_available_event_id: "5-0",
    recovery: "reload_durable_state",
  };
  let recoveryRequests = 0;
  const fetchFn = rs.fn(async (url: string | URL) => {
    const path = url.toString();
    if (path.endsWith("/threads/thread-inactive-resume/runs/stream")) {
      return makeSSEResponse(`event: gap\ndata: ${JSON.stringify(gap)}\n\n`, {
        "Content-Location":
          "/threads/thread-inactive-resume/runs/run-inactive-resume",
      });
    }
    if (path.includes("/threads/thread-inactive-resume/state")) {
      return new Response(
        JSON.stringify({
          values: { messages: [{ type: "ai", content: "checkpoint" }] },
        }),
        { status: 200 },
      );
    }
    if (path.includes("/runs/run-inactive-resume/stream")) {
      recoveryRequests += 1;
      return new Response(
        JSON.stringify({
          detail:
            "Run run-inactive-resume is not active on this worker and cannot be streamed",
        }),
        { status: 409 },
      );
    }
    return new Response(JSON.stringify({ detail: "unexpected request" }), {
      status: 500,
    });
  });
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal("fetch", fetchFn);

  const stream = getAPIClient(true).runs.stream(
    "thread-inactive-resume",
    "lead_agent",
    { streamResumable: true },
  );

  await expect(stream.next()).resolves.toMatchObject({
    done: false,
    value: {
      event: "custom",
      data: { type: "stream_replay_gap", ...gap },
    },
  });
  await expect(stream.next()).resolves.toMatchObject({
    done: false,
    value: {
      event: "values",
      data: { messages: [{ type: "ai", content: "checkpoint" }] },
    },
  });
  await expect(stream.next()).resolves.toMatchObject({ done: true });

  expect(recoveryRequests).toBe(1);
  expect(sessionStorage.getItem("lg:stream:thread-inactive-resume")).toBeNull();
});

test("stops after five consecutive stream gap recoveries", async () => {
  const sessionStorage = makeSessionStorage();
  sessionStorage.setItem("lg:stream:thread-gap-loop", "run-gap-loop");
  let streamCalls = 0;
  let stateCalls = 0;
  const fetchFn = rs.fn(async (url: string | URL) => {
    const path = url.toString();
    if (path.endsWith("/runs/run-gap-loop")) {
      return new Response(JSON.stringify({ status: "running" }), {
        status: 200,
      });
    }
    if (path.includes("/runs/run-gap-loop/stream")) {
      streamCalls += 1;
      const gap = {
        code: "stream_replay_gap",
        run_id: "run-gap-loop",
        requested_event_id: `${streamCalls}-0`,
        earliest_available_event_id: `${streamCalls + 1}-0`,
        latest_available_event_id: `${streamCalls + 2}-0`,
        recovery: "reload_durable_state",
      };
      return makeSSEResponse(`event: gap\ndata: ${JSON.stringify(gap)}\n\n`);
    }
    if (path.includes("/threads/thread-gap-loop/state")) {
      stateCalls += 1;
      return new Response(JSON.stringify({ values: { messages: [] } }), {
        status: 200,
      });
    }
    return new Response(JSON.stringify({ detail: "unexpected request" }), {
      status: 500,
    });
  });
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal("fetch", fetchFn);

  const consume = async () => {
    for await (const entry of getAPIClient(true).runs.joinStream(
      "thread-gap-loop",
      "run-gap-loop",
      { lastEventId: "1-0" },
    )) {
      // Drain until the recovery budget is exhausted.
      void entry;
    }
  };

  await expect(consume()).rejects.toBeInstanceOf(StreamReplayGapError);
  expect(streamCalls).toBe(6);
  expect(stateCalls).toBe(5);
});

test("surfaces durable-state recovery failures as a structured gap error", async () => {
  const sessionStorage = makeSessionStorage();
  sessionStorage.setItem("lg:stream:thread-gap-state", "run-gap-state");
  sessionStorage.setItem.mockClear();
  const gap = {
    code: "stream_replay_gap",
    run_id: "run-gap-state",
    requested_event_id: "1-0",
    earliest_available_event_id: "2-0",
    latest_available_event_id: "3-0",
    recovery: "reload_durable_state",
  };
  const fetchFn = rs.fn(async (url: string | URL) => {
    const path = url.toString();
    if (path.endsWith("/runs/run-gap-state")) {
      return new Response(JSON.stringify({ status: "running" }), {
        status: 200,
      });
    }
    if (path.includes("/runs/run-gap-state/stream")) {
      return makeSSEResponse(`event: gap\ndata: ${JSON.stringify(gap)}\n\n`);
    }
    if (path.includes("/threads/thread-gap-state/state")) {
      return new Response(JSON.stringify({ detail: "state unavailable" }), {
        status: 404,
      });
    }
    return new Response(JSON.stringify({ detail: "unexpected request" }), {
      status: 500,
    });
  });
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal("fetch", fetchFn);

  const consume = async () => {
    for await (const entry of getAPIClient(true).runs.joinStream(
      "thread-gap-state",
      "run-gap-state",
      { lastEventId: "1-0" },
    )) {
      void entry;
    }
  };

  const error = await consume().catch((cause: unknown) => cause);
  expect(error).toBeInstanceOf(StreamReplayGapError);
  expect(error).toMatchObject({
    gap,
    recoveryAttempts: 1,
    recoveryCause: expect.any(Error),
  });
  expect(sessionStorage.removeItem).toHaveBeenCalledWith(
    "lg:stream:thread-gap-state",
  );
  expect(sessionStorage.setItem).not.toHaveBeenCalledWith(
    "lg:stream:thread-gap-state",
    "run-gap-state",
  );
});

test("short-circuits reconnect to an interrupted (user-cancelled) run", async () => {
  // Regression: interrupted is a persisted terminal status written by
  // RunManager.cancel(). Reconnecting to it must short-circuit like other
  // terminal states, otherwise — once the bridge is reaped — joinStream blocks
  // forever and isLoading sticks. Keeps the frontend status set aligned with
  // the backend RunStatus contract.
  const sessionStorage = makeSessionStorage();
  sessionStorage.setItem("lg:stream:thread-1", "run-1");
  const fetchFn = rs.fn(async (url: string | URL) => {
    const path = url.toString();
    if (path.endsWith("/runs/run-1")) {
      return new Response(JSON.stringify({ status: "interrupted" }), {
        status: 200,
      });
    }
    return new Response(JSON.stringify({ detail: "unexpected join" }), {
      status: 500,
    });
  });
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage,
  });
  rs.stubGlobal("fetch", fetchFn);

  const gen = getAPIClient(true).runs.joinStream("thread-1", "run-1");
  await expect(gen.next()).resolves.toMatchObject({ done: true });

  expect(fetchFn).toHaveBeenCalledTimes(1);
  expect(sessionStorage.removeItem).toHaveBeenCalledWith("lg:stream:thread-1");
});

test.each(["metadata", "history"])(
  "recovers a read of %s interrupted before response headers",
  async (kind) => {
    rs.stubGlobal("window", { location: { origin: "http://localhost:2026" } });
    let attempts = 0;
    const fetchFn = rs.fn(async () => {
      if (++attempts === 1) throw new TypeError("Failed to fetch");
      return Response.json(kind === "metadata" ? { thread_id: "case" } : []);
    });
    rs.stubGlobal("fetch", fetchFn);
    const client = getAPIClient();
    const value =
      kind === "metadata"
        ? await client.threads.get("case")
        : await client.threads.getHistory("case", { limit: 1 });
    expect(value).toEqual(kind === "metadata" ? { thread_id: "case" } : []);
    expect(attempts).toBe(2);
  },
);

test("a persistent thread read outage has a bounded retry", async () => {
  const fetchFn = rs.fn(async () => {
    throw new TypeError("Failed to fetch");
  });
  rs.stubGlobal("fetch", fetchFn);
  await expect(getAPIClient().threads.get("case")).rejects.toMatchObject({
    name: "ConnectionError",
  });
  expect(fetchFn).toHaveBeenCalledTimes(2);
});

test("a refused thread history response is not a transport retry", async () => {
  // The SDK can label even an HTTP error a ConnectionError based on the server's text.
  const fetchFn = rs.fn(async () =>
    Response.json({ detail: "Failed to fetch" }, { status: 403 }),
  );
  rs.stubGlobal("fetch", fetchFn);
  await expect(getAPIClient().threads.getHistory("case")).rejects.toThrow();
  expect(fetchFn).toHaveBeenCalledTimes(1);
});

test("a caller aborting during the retry delay prevents another thread read", async () => {
  const controller = new AbortController();
  const fetchFn = rs.fn(async () => {
    setTimeout(() => controller.abort(), 0);
    throw new TypeError("Failed to fetch");
  });
  rs.stubGlobal("fetch", fetchFn);
  await expect(
    getAPIClient().threads.get("case", { signal: controller.signal }),
  ).rejects.toThrow();
  expect(fetchFn).toHaveBeenCalledTimes(1);
});

test.each([
  ["stream", ["/runs/run-1", "/runs/run-1/stream"]],
  ["status", ["/runs/run-1"]],
])(
  "Stop ends a join at once while its %s request is unanswered",
  async (held, expected) => {
    const asked: string[] = [];
    let reach!: () => void;
    const reached = new Promise<void>((resolve) => {
      reach = resolve;
    });
    const fetchFn = rs.fn(async (url: string | URL, init?: RequestInit) => {
      const path = new URL(url).pathname.split("/threads/thread-1")[1]!;
      asked.push(path);
      if (held === "stream" && path === "/runs/run-1")
        return Response.json({ status: "running" });
      // Like a browser: headers never arrive, and a stopped request fails.
      return new Promise<Response>((_, reject) => {
        const fail = () => reject(init?.signal?.reason as Error);
        if (init?.signal?.aborted) return fail();
        init?.signal?.addEventListener("abort", fail);
        reach();
      });
    });
    rs.stubGlobal("window", {
      location: { origin: "http://localhost:2026" },
      sessionStorage: makeSessionStorage(),
    });
    rs.stubGlobal("fetch", fetchFn);
    const controller = new AbortController();
    const joined = getAPIClient(true)
      .runs.joinStream("thread-1", "run-1", { signal: controller.signal })
      .next()
      .catch((error: Error) => error.name);
    await reached;
    controller.abort();
    const ended = await Promise.race([
      joined,
      new Promise((resolve) => setTimeout(resolve, 500, "still joining")),
    ]);
    // Only an abort keeps the chat free of an error.
    expect(ended).toBe("AbortError");
    expect(asked).toEqual(expected);
  },
);

/** Requests of a chat whose server fails in one way, until Stop. */
function stubFailingRun(answer: (path: string) => Response) {
  const asked: string[] = [];
  const storage = makeSessionStorage();
  rs.stubGlobal("window", {
    location: { origin: "http://localhost:2026" },
    sessionStorage: storage,
  });
  rs.stubGlobal("fetch", async (url: string | URL, init?: RequestInit) => {
    if (init?.signal?.aborted) throw init.signal.reason as Error;
    const path = new URL(url).pathname.split("/threads/thread-1")[1]!;
    asked.push(path);
    return answer(path);
  });
  return { asked, storage };
}

const running = () => Response.json({ status: "running" });
const unavailable = () => new Response("down", { status: 503 });
const dropped = () => {
  throw new TypeError("Failed to fetch");
};

test.each<[string, "join" | "send", (path: string) => Response, string]>([
  [
    "the SDK repeats a refused stream request",
    "join",
    (path) => (path.endsWith("/stream") ? unavailable() : running()),
    "/runs/run-1/stream",
  ],
  [
    "the SDK repeats a refused status request",
    "join",
    unavailable,
    "/runs/run-1",
  ],
  [
    "the page waits to join a lost stream again",
    "join",
    (path) => (path.endsWith("/stream") ? dropped() : running()),
    "/runs/run-1/stream",
  ],
  [
    "the page waits to join its own lost answer again",
    "send",
    (path) =>
      path === "/runs/stream"
        ? new Response(
            new ReadableStream({
              start: (controller) =>
                controller.error(new TypeError("network error")),
            }),
            {
              headers: {
                "Content-Type": "text/event-stream",
                "Content-Location": "/threads/thread-1/runs/run-1",
              },
            },
          )
        : unavailable(),
    "/runs/stream",
  ],
])("Stop ends the wait while %s", async (_, kind, answer, last) => {
  const { asked } = stubFailingRun(answer);
  const controller = new AbortController();
  const { signal } = controller;
  const runs = getAPIClient(true).runs;
  const ended = (async () => {
    const stream =
      kind === "join"
        ? runs.joinStream("thread-1", "run-1", { signal })
        : runs.stream("thread-1", "lead_agent", { signal });
    for await (const entry of stream) void entry;
  })().catch((error: Error) => error.name);
  await expect.poll(() => asked.at(-1)).toBe(last);
  await new Promise((resolve) => setTimeout(resolve, 100));
  const before = asked.length;
  controller.abort();
  await expect(
    Promise.race([
      ended,
      new Promise((resolve) => setTimeout(resolve, 100, "still waiting")),
    ]),
  ).resolves.toBe("AbortError");
  // The wait that Stop left behind asks for nothing when it is over.
  await new Promise((resolve) => setTimeout(resolve, 900));
  expect(asked).toHaveLength(before);
});

test.each(["Stop", "leaving the loop"])(
  "%s between two entries lets go of the stream",
  async (how) => {
    stubFailingRun((path) =>
      path.endsWith("/stream")
        ? new Response(
            new ReadableStream({
              start: (controller) =>
                controller.enqueue(
                  new TextEncoder().encode("event: custom\ndata: {}\n\n"),
                ),
            }),
            { headers: { "Content-Type": "text/event-stream" } },
          )
        : running(),
    );
    const release = rs.spyOn(
      ReadableStreamDefaultReader.prototype,
      "releaseLock",
    );
    const controller = new AbortController();
    const entries = getAPIClient(true).runs.joinStream("thread-1", "run-1", {
      signal: controller.signal,
    });
    await expect(entries.next()).resolves.toMatchObject({ done: false });
    release.mockClear();
    if (how === "Stop") {
      controller.abort();
      await expect(entries.next()).rejects.toMatchObject({
        name: "AbortError",
      });
    } else await entries.return(undefined);
    await expect.poll(() => release.mock.calls.length).toBeGreaterThan(0);
    release.mockRestore();
  },
);

test("Stop while the state is read after a replay gap leaves no run to rejoin", async () => {
  let answerState!: (response: Response) => void;
  const { storage } = stubFailingRun((path) =>
    path.endsWith("/stream")
      ? makeSSEResponse(
          `event: gap\ndata: ${JSON.stringify({
            code: "stream_replay_gap",
            run_id: "run-1",
            requested_event_id: null,
            earliest_available_event_id: null,
            latest_available_event_id: null,
            recovery: "reload_durable_state",
          })}\n\n`,
        )
      : path === "/state"
        ? (new Promise<Response>((resolve) => {
            answerState = resolve;
          }) as unknown as Response)
        : running(),
  );
  const controller = new AbortController();
  const entries = getAPIClient(true).runs.joinStream("thread-1", "run-1", {
    signal: controller.signal,
  });
  await entries.next();
  const ended = entries.next().catch((error: Error) => error.name);
  await expect.poll(() => answerState).toBeDefined();
  controller.abort();
  await expect(ended).resolves.toBe("AbortError");
  answerState(Response.json({ values: null }));
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(storage.getItem("lg:stream:thread-1")).toBeNull();
});

test("a transport failure during thread creation does not repeat the write", async () => {
  const fetchFn = rs.fn(async () => {
    throw new TypeError("Failed to fetch");
  });
  rs.stubGlobal("fetch", fetchFn);
  await expect(
    getAPIClient().threads.create({ threadId: "case" }),
  ).rejects.toThrow();
  expect(fetchFn).toHaveBeenCalledTimes(1);
});

test("SDK requests carry the current login cookie and CSRF token on the deployment origin", () => {
  const base = new URL("https://chat.example/api/langgraph/threads");
  rs.stubGlobal("window", { location: { origin: base.origin } });
  const browser = { cookie: "csrf_token=first" };
  rs.stubGlobal("document", browser);
  expect(injectCsrfHeader(base, { method: "GET" })).toMatchObject({
    credentials: "include",
  });
  expect(
    new Headers(injectCsrfHeader(base, { method: "POST" }).headers).get(
      "X-CSRF-Token",
    ),
  ).toBe("first");
  browser.cookie = "csrf_token=rotated";
  expect(
    new Headers(injectCsrfHeader(base, { method: "PATCH" }).headers).get(
      "X-CSRF-Token",
    ),
  ).toBe("rotated");
  const external = injectCsrfHeader(new URL("https://other.example"), {
    method: "DELETE",
    headers: { "X-CSRF-Token": "private", Accept: "application/json" },
  });
  expect(external.credentials).toBe("omit");
  expect(new Headers(external.headers).get("X-CSRF-Token")).toBeNull();
  expect(new Headers(external.headers).get("Accept")).toBe("application/json");
});

import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { StrictMode, useState } from "react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "one", system_role: "admin" } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({ providerName: null, supportURL: null }),
}));
import {
  WebSearch,
  type SearchPage,
} from "@/components/workspace/settings/ai-models/web-search";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { MODELS_QUERY_KEY, useModels } from "@/core/models/hooks";

import { builtIn, chosenOwn, offer } from "../../../../fixtures/web-search";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((finish) => {
    resolve = finish;
  });
  return { promise, resolve };
}
const snapshot = (hasKey = false) =>
  hasKey ? chosenOwn() : { ...builtIn(), offers: [offer] };
function installGateway({
  read,
  write,
}: {
  read?: (signal?: AbortSignal | null) => Promise<Response>;
  write?: Promise<Response>;
} = {}) {
  const calls: { url: string; init?: RequestInit }[] = [];
  rs.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url =
      typeof input === "string"
        ? input
        : input instanceof URL
          ? input.toString()
          : input.url;
    calls.push({ url, init });
    if (url.endsWith("/api/models"))
      return Response.json({
        models: [
          {
            name: "sample",
            display_name: "Sample",
            model: "sample",
            id: "sample",
          },
        ],
        token_usage: { enabled: false },
      });
    if (url.includes("/setup-status"))
      return Response.json({ needs_setup: false, sign_on_only: true });
    if (url.endsWith("/api/ai-models/web-search")) {
      if (init?.method === "POST")
        return write ?? Response.json(snapshot(true));
      return read?.(init?.signal) ?? Response.json(snapshot());
    }
    return new Response(null, { status: 404 });
  });
  return calls;
}
function Settings() {
  const [page, open] = useState<SearchPage>("search");
  return <WebSearch page={page} open={open} />;
}
const clients: QueryClient[] = [];
function ModelObserver() {
  const { models } = useModels();
  return (
    <output data-testid="models">
      {models.map((model) => model.name).join(",")}
    </output>
  );
}
function renderPage(observeModels = false, strict = false) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(queryClient);
  const tree = (showSettings = true) => (
    <QueryClientProvider client={queryClient}>
      <FileActionLifetimeProvider>
        <I18nContext.Provider
          value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
        >
          {showSettings && <Settings />}
          {observeModels && <ModelObserver />}
        </I18nContext.Provider>
      </FileActionLifetimeProvider>
    </QueryClientProvider>
  );
  const rendered = render(strict ? <StrictMode>{tree()}</StrictMode> : tree());
  return {
    ...rendered,
    queryClient,
    closeSettings: () => rendered.rerender(tree(false)),
  };
}

afterEach(() => {
  rs.restoreAllMocks();
  cleanup();
  rs.useRealTimers();
  clients.splice(0).forEach((client) => client.clear());
});
it("aborts an in-flight models query when its owning cache is cleared", async () => {
  const response = deferred<Response>();
  const calls = installGateway();
  const { queryClient } = renderPage(true);
  await waitFor(() =>
    expect(screen.getByTestId("models").textContent).toBe("sample"),
  );
  // Only this request gets the late refusal. The page stays open after the
  // cache is cleared, so it may ask again, and that is answered as before.
  rs.mocked(globalThis.fetch).mockImplementationOnce((_input, init) => {
    calls.push({ url: "pending-models", init });
    return response.promise;
  });
  let refresh!: Promise<void>;
  act(() => {
    refresh = queryClient.invalidateQueries({ queryKey: MODELS_QUERY_KEY });
  });
  const request = calls.find((call) => call.url === "pending-models");
  expect(request?.init?.signal?.aborted).toBe(false);
  const previousLocation = window.location.href;
  act(() => queryClient.clear());
  expect(request?.init?.signal?.aborted).toBe(true);
  await act(async () => {
    response.resolve(new Response(null, { status: 401 }));
    await refresh;
  });
  expect(window.location.href).toBe(previousLocation);
  expect(calls.filter((call) => call.url === "pending-models")).toHaveLength(1);
});

async function press(name: string | RegExp) {
  fireEvent.click(await screen.findByRole("button", { name }));
}

async function add() {
  await press("Add a key");
  await press(offer.name);
  fireEvent.change(screen.getByLabelText("Brook Index key"), {
    target: { value: "fake-search-credential" },
  });
  await press("Check and use this key");
}
describe("Search changes leave the model cache alone", () => {
  it.each(["save", "remove", "refusal", "close", "retire"])(
    "keeps loaded models on %s",
    async (scenario) => {
      const response = deferred<Response>();
      const calls = installGateway({
        read: async () => Response.json(snapshot(scenario === "remove")),
        write: response.promise,
      });
      const { queryClient, closeSettings, unmount } = renderPage(true);
      await waitFor(() =>
        expect(screen.getByTestId("models").textContent).toBe("sample"),
      );
      if (scenario === "remove") {
        await press(/Brook Index key/);
        await press("Remove this key…");
        await press("Remove");
      } else await add();
      if (scenario === "close") closeSettings();
      if (scenario === "retire") unmount();
      const before = calls.length;
      await act(async () =>
        response.resolve(
          scenario === "refusal"
            ? Response.json(
                { detail: { code: "key_refused" } },
                { status: 422 },
              )
            : Response.json({
                ...snapshot(scenario !== "remove"),
                version: 3,
              }),
        ),
      );
      if (scenario === "save")
        expect(await screen.findByText(/key added/)).toBeTruthy();
      if (scenario === "remove")
        expect(await screen.findByText("Key removed.")).toBeTruthy();
      if (scenario === "refusal")
        expect(await screen.findByText(/did not accept/)).toBeTruthy();
      expect(calls.filter((c) => c.url.endsWith("/api/models"))).toHaveLength(
        1,
      );
      expect(calls.some((c) => c.url.endsWith("/test"))).toBe(false);
      expect(calls).toHaveLength(before);
      expect(queryClient.getQueryState(MODELS_QUERY_KEY)?.isInvalidated).toBe(
        false,
      );
    },
  );
});
it("does not remove a key when the administrator declines", async () => {
  const calls = installGateway({
    read: async () => Response.json(snapshot(true)),
  });
  renderPage();
  await press(/Brook Index key/);
  await press("Remove this key…");
  await press("Cancel");
  expect(calls.some((c) => c.init?.method === "POST")).toBe(false);
});
it("shows loading until metadata arrives, including StrictMode replay", async () => {
  const status = deferred<Response>();
  installGateway({ read: () => status.promise });
  renderPage(false, true);
  expect(screen.getByText(/Checking web search/)).toBeTruthy();
  await act(async () => status.resolve(Response.json(snapshot(true))));
  expect(
    await screen.findByRole("button", { name: /Brook Index key/ }),
  ).toBeTruthy();
  expect(screen.queryByText(/added by/)).toBeNull();
});
it.each(["503", "network", "invalid JSON", "invalid status"])(
  "offers Retry after %s without displaying details",
  async (mode) => {
    let reads = 0;
    installGateway({
      read: async () => {
        if (++reads > 1) return Response.json(snapshot());
        if (mode === "network") throw new Error("hidden-reason");
        if (mode === "503")
          return new Response("hidden-reason", { status: 503 });
        return mode === "invalid JSON"
          ? new Response("hidden-reason")
          : Response.json({ reason: "hidden-reason" });
      },
    });
    renderPage();
    expect(
      await screen.findByText(/Web search could not be checked/),
    ).toBeTruthy();
    expect(screen.queryByText(/hidden-reason/)).toBeNull();
    await press("Try again");
    expect(await screen.findByText("Add a key")).toBeTruthy();
  },
);
it.each(["transport", "body", "abort"])(
  "settles a stalled %s and fences its late response",
  async (stall) => {
    rs.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    let reads = 0;
    const response = deferred<Response>();
    const body = deferred<object>();
    const calls = installGateway({
      read: async (signal) => {
        if (++reads > 1) return Response.json(snapshot());
        if (stall === "abort")
          return new Promise<Response>((_, reject) =>
            signal?.addEventListener(
              "abort",
              () => reject(new DOMException("Aborted", "AbortError")),
              { once: true },
            ),
          );
        return stall === "transport"
          ? response.promise
          : ({ ok: true, json: () => body.promise } as unknown as Response);
      },
    });
    renderPage();
    await act(async () => {
      await rs.advanceTimersByTimeAsync(10_010);
    });
    expect(screen.getByText(/Web search could not be checked/)).toBeTruthy();
    expect(
      calls.find((c) => c.url.endsWith("/web-search"))?.init?.signal?.aborted,
    ).toBe(true);
    rs.useRealTimers();
    await press("Try again");
    expect(await screen.findByText("Add a key")).toBeTruthy();
    expect(screen.queryByText(/Web search could not be checked/)).toBeNull();
    const before = calls.length;
    await act(async () => {
      response.resolve(Response.json(snapshot(true)));
      body.resolve(snapshot(true));
    });
    expect(calls).toHaveLength(before);
    expect(screen.queryByText(/Brook Index key/)).toBeNull();
  },
);

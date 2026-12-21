import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { StrictMode } from "react";

type Role = "admin" | "user";
let role: Role = "admin";
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "u-1",
      email: "owner@example.com",
      system_role: role,
      needs_setup: false,
      oauth_provider: null,
    },
    logout: rs.fn(),
  }),
}));

import { ProviderKeysSection } from "@/components/workspace/settings/provider-keys-section";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { MODELS_QUERY_KEY, useModels } from "@/core/models/hooks";

const KEY = "FAKE-CREDENTIAL-SENTINEL-NOT-A-KEY";
const copy = enUS.settings.providerKeys;

type Provider = {
  provider: string;
  variable: string;
  kind: "models" | "tools";
  source: "product" | "environment" | "none";
  product_key: "absent" | "set" | "unreadable";
  wrapped_with: null;
  changed_at: string | null;
  changed_by: string | null;
};

function provider(
  id: string,
  variable: string,
  kind: Provider["kind"],
  source: Provider["source"],
  productKey: Provider["product_key"] = "absent",
): Provider {
  const stored = productKey !== "absent";
  return {
    provider: id,
    variable,
    kind,
    source,
    product_key: productKey,
    wrapped_with: null,
    changed_at: stored ? "2026-09-23T10:00:00+00:00" : null,
    changed_by: stored ? "owner@example.com" : null,
  };
}

type GatewayError = { status: number; code: string; message: string };

function installGateway(
  status: object,
  changeError?: GatewayError,
  putResponse?: Promise<Response>,
  statusRead?: (current: object, init?: RequestInit) => Promise<Response>,
  historyRead?: () => Promise<Response>,
) {
  const calls: { url: string; init?: RequestInit }[] = [];
  let current = status;
  rs.spyOn(globalThis, "fetch").mockImplementation(
    (input: RequestInfo | URL, init?: RequestInit) => {
      const url =
        typeof input === "string"
          ? input
          : input instanceof URL
            ? input.toString()
            : input.url;
      calls.push({ url, init });
      if (url.endsWith("/api/models")) {
        return Promise.resolve(
          Response.json({
            models: [
              {
                name: "sample",
                display_name: "Sample",
                model: "sample",
                id: "sample",
              },
            ],
            token_usage: { enabled: false },
          }),
        );
      }
      if (url.includes("/setup-status")) {
        return Promise.resolve(
          Response.json({ needs_setup: false, sign_on_only: true }),
        );
      }
      if (url.includes("/api/provider-keys/events")) {
        if (historyRead) return historyRead();
        return Promise.resolve(
          Response.json({
            events: [
              {
                event_id: "e-1",
                variable: "SERPER_API_KEY",
                action: "added",
                actor_id: "u-1",
                actor_email: "owner@example.com",
                occurred_at: "2026-09-23T10:00:00+00:00",
              },
            ],
          }),
        );
      }
      if (
        changeError &&
        (init?.method === "PUT" || init?.method === "DELETE")
      ) {
        return Promise.resolve(
          Response.json(
            {
              detail: { code: changeError.code, message: changeError.message },
            },
            { status: changeError.status },
          ),
        );
      }
      if (url.endsWith("/api/provider-keys/serper") && init?.method === "PUT") {
        current = {
          ...(current as { providers: Provider[] }),
          providers: [
            provider("brave", "BRAVE_SEARCH_API_KEY", "tools", "environment"),
            provider("serper", "SERPER_API_KEY", "tools", "product", "set"),
            provider("tavily", "TAVILY_API_KEY", "tools", "none"),
          ],
        };
        return (
          putResponse ??
          Promise.resolve(Response.json({ action: "added", provider: {} }))
        );
      }
      if (
        url.endsWith("/api/provider-keys/brave") &&
        init?.method === "DELETE"
      ) {
        current = {
          ...(current as { providers: Provider[] }),
          providers: (current as { providers: Provider[] }).providers.map(
            (p) =>
              p.provider === "brave"
                ? { ...p, source: "none", product_key: "absent" }
                : p,
          ),
        };
        return Promise.resolve(
          Response.json({
            action: "removed",
            provider: provider(
              "brave",
              "BRAVE_SEARCH_API_KEY",
              "tools",
              "none",
            ),
          }),
        );
      }
      if (url.endsWith("/api/provider-keys")) {
        return (
          statusRead?.(current, init) ?? Promise.resolve(Response.json(current))
        );
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    },
  );
  return calls;
}

const MANAGED = {
  available: true,
  refusal: null,
  wrapping_key: "set",
  providers: [
    provider("brave", "BRAVE_SEARCH_API_KEY", "tools", "environment"),
    provider("serper", "SERPER_API_KEY", "tools", "none"),
    provider("tavily", "TAVILY_API_KEY", "tools", "none"),
  ],
};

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
          {showSettings && <ProviderKeysSection />}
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
  role = "admin";
});

describe("the Provider keys section", () => {
  it("ignores model entries from an older Gateway", async () => {
    installGateway({
      ...MANAGED,
      providers: [
        ...MANAGED.providers,
        provider("archive", "ARCHIVE_API_KEY", "models", "environment"),
      ],
    });
    renderPage();
    expect(await screen.findByTestId("provider-key-tavily")).toBeTruthy();
    expect(screen.queryByTestId("provider-key-archive")).toBeNull();
    expect(screen.queryByText("AI models")).toBeNull();
  });

  it("shows an administrator where each key comes from and sends a new one without keeping it", async () => {
    const calls = installGateway(MANAGED);
    const { container } = renderPage();

    expect(await screen.findByText(copy.title)).toBeTruthy();
    const brave = await screen.findByTestId("provider-key-brave");
    expect(brave.textContent).toContain(copy.sourceEnvironment);
    expect(screen.getByTestId("provider-key-serper").textContent).toContain(
      copy.sourceNone,
    );
    expect(
      await screen.findByText(/owner@example.com added the Serper key/),
    ).toBeTruthy();

    const serper = screen.getByTestId("provider-key-serper");
    fireEvent.click(
      Array.from(serper.querySelectorAll("button")).find(
        (button) => button.textContent === copy.set,
      )!,
    );
    const input = screen.getByLabelText<HTMLInputElement>(
      copy.keyLabel.replace("{provider}", "Serper"),
    );
    expect(input.type).toBe("password");
    fireEvent.change(input, { target: { value: KEY } });
    fireEvent.click(screen.getByRole("button", { name: copy.save }));

    await waitFor(() =>
      expect(screen.getByTestId("provider-key-serper").textContent).toContain(
        copy.sourceProduct,
      ),
    );
    const put = calls.find((call) => call.init?.method === "PUT");
    expect(put?.url).toContain("/api/provider-keys/serper");
    expect(JSON.parse(put?.init?.body as string)).toEqual({ key: KEY });
    expect(screen.getByRole("status").textContent).toContain("Serper");
    // The form closes once the key is sent.
    expect(
      screen.queryByLabelText(copy.keyLabel.replace("{provider}", "Serper")),
    ).toBeNull();
    // Once sent, the key is nowhere on the page, not even in an input's value.
    expect(container.innerHTML).not.toContain(KEY);
    expect(
      Array.from(container.querySelectorAll("input")).some(
        (element) => element.value === KEY,
      ),
    ).toBe(false);
  });

  async function submitSerperKey() {
    const serper = await screen.findByTestId("provider-key-serper");
    fireEvent.click(
      Array.from(serper.querySelectorAll("button")).find(
        (button) => button.textContent === copy.set,
      )!,
    );
    fireEvent.change(
      screen.getByLabelText(copy.keyLabel.replace("{provider}", "Serper")),
      { target: { value: KEY } },
    );
    fireEvent.click(screen.getByRole("button", { name: copy.save }));
  }

  it("shows the Gateway's refusal of a key without echoing the key", async () => {
    installGateway(MANAGED, {
      status: 422,
      code: "key_invalid",
      message: "not one token",
    });
    const { container } = renderPage();
    await submitSerperKey();
    expect(await screen.findByText("not one token")).toBeTruthy();
    expect(container.textContent).not.toContain(KEY);
  });

  it.each(["save", "remove"])(
    "announces a stale provider when attempting to %s a key",
    async (action) => {
      installGateway(
        {
          ...MANAGED,
          providers: [
            provider(
              "brave",
              "BRAVE_SEARCH_API_KEY",
              "tools",
              "product",
              "set",
            ),
            provider("serper", "SERPER_API_KEY", "tools", "none"),
          ],
        },
        { status: 404, code: "unknown_provider", message: "raw refusal" },
      );
      rs.spyOn(window, "confirm").mockReturnValue(true);
      renderPage();
      if (action === "save") await submitSerperKey();
      else
        fireEvent.click(
          await screen.findByRole("button", { name: copy.remove }),
        );
      expect((await screen.findByRole("alert")).textContent).toBe(
        copy.refusalUnknownProvider,
      );
      expect(screen.queryByText("raw refusal")).toBeNull();
    },
  );

  it("says in the administrator's words when the workspace's setup would not take the key", async () => {
    installGateway(MANAGED, {
      status: 422,
      code: "render_refused",
      message:
        "the deployment's configuration would not render: BRAVE_SEARCH_API_KEY",
    });
    renderPage();
    await submitSerperKey();
    expect(await screen.findByText(copy.renderRefused)).toBeTruthy();
    expect(
      screen.queryByText(/BRAVE_SEARCH_API_KEY would not render/),
    ).toBeNull();
  });

  it("gives only the day a key was changed when nobody is recorded as changing it", async () => {
    installGateway({
      ...MANAGED,
      providers: [
        {
          ...provider(
            "brave",
            "BRAVE_SEARCH_API_KEY",
            "tools",
            "product",
            "set",
          ),
          changed_by: "",
        },
        provider("tavily", "TAVILY_API_KEY", "tools", "none"),
      ],
    });
    renderPage();
    const brave = await screen.findByTestId("provider-key-brave");
    const day = new Date("2026-09-23T10:00:00+00:00").toLocaleString();
    expect(within(brave).getByText(/^Changed /).textContent).toBe(
      `Changed ${day}`,
    );
  });

  it("says why keys cannot be set, that a saved key is intact, and still lets one be removed", async () => {
    installGateway({
      available: true,
      refusal: {
        code: "no_wrapping_key",
        message: "HARTMESH_PROVIDER_KEYS_SECRET is not set",
      },
      wrapping_key: "absent",
      providers: [
        provider(
          "brave",
          "BRAVE_SEARCH_API_KEY",
          "tools",
          "none",
          "unreadable",
        ),
        provider("tavily", "TAVILY_API_KEY", "tools", "none"),
      ],
    });
    const { container } = renderPage();
    expect(await screen.findByText(copy.refusalNoWrappingKey)).toBeTruthy();
    // The admin reads what to do, not the variable the deployer sets.
    expect(container.textContent).not.toContain(
      "HARTMESH_PROVIDER_KEYS_SECRET",
    );
    const brave = await screen.findByTestId("provider-key-brave");
    const labels = Array.from(brave.querySelectorAll("button")).map(
      (button) => button.textContent,
    );
    expect(labels).toEqual([copy.remove]);
    expect(brave.textContent).toContain(copy.unreadable);
    // Setting it again is not on offer here; the key is still stored and
    // comes back once the host restores the setting.
    expect(brave.textContent).toContain(copy.unreadableHintHostSetting);
    expect(brave.textContent).not.toContain(copy.unreadableHint);
    expect(screen.queryByRole("button", { name: copy.set })).toBeNull();
  });

  it("says the workspace's own key answers while a saved key cannot be read", async () => {
    installGateway({
      available: true,
      refusal: null,
      wrapping_key: "set",
      providers: [
        provider(
          "brave",
          "BRAVE_SEARCH_API_KEY",
          "tools",
          "environment",
          "unreadable",
        ),
      ],
    });
    renderPage();
    const brave = await screen.findByTestId("provider-key-brave");
    expect(brave.textContent).toContain(copy.unreadable);
    expect(brave.textContent).not.toContain(copy.unreadableHint);
    expect(brave.textContent).toContain(copy.unreadableHintEnvironment);
  });

  it("offers nothing to change where the host chooses the models", async () => {
    installGateway({
      available: true,
      refusal: {
        code: "operator_model_file",
        message: "HARTMESH_MODELS_FILE is set",
      },
      wrapping_key: "set",
      providers: [
        provider(
          "brave",
          "BRAVE_SEARCH_API_KEY",
          "tools",
          "environment",
          "set",
        ),
      ],
    });
    renderPage();
    expect(await screen.findByText(copy.refusalOperatorModelFile)).toBeTruthy();
    const brave = await screen.findByTestId("provider-key-brave");
    // The Gateway refuses a removal here too; the page does not offer one.
    expect(brave.querySelectorAll("button").length).toBe(0);
  });

  it("asks before removing a key, and removes nothing when the administrator declines", async () => {
    const calls = installGateway({
      ...MANAGED,
      providers: [
        provider("brave", "BRAVE_SEARCH_API_KEY", "tools", "product", "set"),
      ],
    });
    const confirm = rs.spyOn(window, "confirm").mockReturnValue(false);
    renderPage();
    const brave = await screen.findByTestId("provider-key-brave");
    const removeButton = () =>
      Array.from(brave.querySelectorAll("button")).find(
        (button) => button.textContent === copy.remove,
      )!;
    fireEvent.click(removeButton());
    expect(confirm).toHaveBeenCalledWith(
      copy.removeConfirm.replace("{provider}", "Brave Search"),
    );
    expect(calls.some((call) => call.init?.method === "DELETE")).toBe(false);

    confirm.mockReturnValue(true);
    fireEvent.click(removeButton());
    await waitFor(() =>
      expect(calls.some((call) => call.init?.method === "DELETE")).toBe(true),
    );
    expect((await screen.findByRole("status")).textContent).toBe(
      copy.removedToNone.replace("{provider}", "Brave Search"),
    );
  });

  it("renders nothing where the deployment does not manage keys in the product", async () => {
    installGateway({
      available: false,
      refusal: { code: "not_available", message: "not here" },
      wrapping_key: null,
      providers: [],
    });
    renderPage();
    await waitFor(() =>
      expect(
        (
          globalThis.fetch as unknown as { mock: { calls: unknown[][] } }
        ).mock.calls.some((call) =>
          String(call[0]).endsWith("/api/provider-keys"),
        ),
      ).toBe(true),
    );
    await waitFor(() => expect(screen.queryByText(copy.title)).toBeNull());
  });

  it("is not offered to someone who is not an administrator", async () => {
    role = "user";
    const calls = installGateway(MANAGED);
    renderPage();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(screen.queryByText(copy.title)).toBeNull();
    expect(calls.some((call) => call.url.includes("/api/provider-keys"))).toBe(
      false,
    );
  });
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((finish) => {
    resolve = finish;
  });
  return { promise, resolve };
}
async function editKey(id = "serper", name = "Serper") {
  const row = await screen.findByTestId(`provider-key-${id}`);
  fireEvent.click(
    Array.from(row.querySelectorAll("button")).find(
      (button) =>
        button.textContent === copy.set || button.textContent === copy.replace,
    )!,
  );
  const input = screen.getByLabelText<HTMLInputElement>(
    copy.keyLabel.replace("{provider}", name),
  );
  fireEvent.change(input, { target: { value: KEY } });
  return input;
}

describe("provider key feedback and catalog freshness", () => {
  it("keeps the model catalog cached after a search key save", async () => {
    const calls = installGateway(MANAGED);
    renderPage(true);
    await waitFor(() =>
      expect(screen.getByTestId("models").textContent).toBe("sample"),
    );
    await editKey();
    fireEvent.click(screen.getByRole("button", { name: copy.save }));
    await screen.findByText(copy.saved.replace("{provider}", "Serper"));
    expect(
      calls.filter((call) => call.url.endsWith("/api/models")),
    ).toHaveLength(1);
    expect(calls.some((call) => call.url.endsWith("/test"))).toBe(false);
  });
  it("keeps the model catalog cached when removing a search key", async () => {
    const calls = installGateway({
      ...MANAGED,
      providers: [
        provider("brave", "BRAVE_SEARCH_API_KEY", "tools", "product", "set"),
      ],
    });
    rs.spyOn(window, "confirm").mockReturnValue(true);
    renderPage(true);
    await waitFor(() =>
      expect(screen.getByTestId("models").textContent).toBe("sample"),
    );
    fireEvent.click(screen.getByRole("button", { name: copy.remove }));
    await screen.findByText(
      copy.removedToNone.replace("{provider}", "Brave Search"),
    );
    expect(
      calls.filter((call) => call.url.endsWith("/api/models")),
    ).toHaveLength(1);
  });
  it("does not invalidate models when a save is refused", async () => {
    const calls = installGateway(MANAGED, {
      status: 422,
      code: "key_invalid",
      message: "invalid key",
    });
    renderPage(true);
    await waitFor(() =>
      expect(screen.getByTestId("models").textContent).toBe("sample"),
    );
    await editKey();
    fireEvent.click(screen.getByRole("button", { name: copy.save }));
    await screen.findByText("invalid key");
    expect(
      calls.filter((call) => call.url.endsWith("/api/models")),
    ).toHaveLength(1);
  });
  it("does not follow a retired account's save with catalog or history requests", async () => {
    const response = deferred<Response>();
    const calls = installGateway(MANAGED, undefined, response.promise);
    const { unmount, queryClient } = renderPage(true);
    await waitFor(() =>
      expect(screen.getByTestId("models").textContent).toBe("sample"),
    );
    await editKey();
    fireEvent.click(screen.getByRole("button", { name: copy.save }));
    unmount();
    const before = calls.length;
    await act(async () => response.resolve(Response.json({ provider: {} })));
    expect(calls).toHaveLength(before);
    expect(queryClient.getQueryState(MODELS_QUERY_KEY)?.isInvalidated).toBe(
      false,
    );
  });
});

it("keeps the catalog cached when a save finishes after closing settings", async () => {
  const response = deferred<Response>();
  const calls = installGateway(MANAGED, undefined, response.promise);
  const { closeSettings } = renderPage(true);
  await waitFor(() =>
    expect(screen.getByTestId("models").textContent).toBe("sample"),
  );
  await editKey();
  fireEvent.click(screen.getByRole("button", { name: copy.save }));
  closeSettings();
  const statusReads = calls.filter((call) =>
    call.url.endsWith("/api/provider-keys"),
  ).length;
  await act(async () => response.resolve(Response.json({ provider: {} })));
  expect(calls.filter((call) => call.url.endsWith("/api/models"))).toHaveLength(
    1,
  );
  expect(
    calls.filter((call) => call.url.endsWith("/api/provider-keys")),
  ).toHaveLength(statusReads);
});

it("aborts an in-flight models query when its owning cache is cleared", async () => {
  const response = deferred<Response>();
  const calls = installGateway(MANAGED);
  const { queryClient } = renderPage(true);
  await waitFor(() =>
    expect(screen.getByTestId("models").textContent).toBe("sample"),
  );
  rs.spyOn(globalThis, "fetch").mockImplementation((_input, init) => {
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

const recoveryCopy = {
  loading: "Checking provider keys…",
  failed: "Provider keys could not be checked. Try again.",
  retry: "Retry",
};

describe("recoverable provider status", () => {
  it("shows loading until the status arrives, including StrictMode replay", async () => {
    const response = deferred<Response>();
    installGateway(MANAGED, undefined, undefined, () => response.promise);
    renderPage(false, true);
    expect(screen.getByText(copy.title)).toBeTruthy();
    expect(screen.getByText(recoveryCopy.loading)).toBeTruthy();
    expect(screen.queryByTestId("provider-key-brave")).toBeNull();
    await act(async () => response.resolve(Response.json(MANAGED)));
    expect(await screen.findByTestId("provider-key-brave")).toBeTruthy();
    expect(screen.queryByText(recoveryCopy.loading)).toBeNull();
  });

  it.each(["503", "network", "invalid JSON", "invalid status"])(
    "offers Retry after %s without displaying response details",
    async (failure) => {
      let reads = 0;
      installGateway(MANAGED, undefined, undefined, async (current) => {
        if (++reads > 1) return Response.json(current);
        if (failure === "network") throw new Error(KEY);
        if (failure === "invalid JSON") return new Response(KEY);
        if (failure === "invalid status")
          return Response.json({ available: true, providers: KEY });
        return new Response(KEY, { status: 503 });
      });
      renderPage();
      expect(await screen.findByText(recoveryCopy.failed)).toBeTruthy();
      expect(document.body.textContent).not.toContain(KEY);
      fireEvent.click(screen.getByRole("button", { name: recoveryCopy.retry }));
      expect(await screen.findByTestId("provider-key-brave")).toBeTruthy();
      expect(screen.queryByText(recoveryCopy.failed)).toBeNull();
      expect(reads).toBe(2);
    },
  );

  it("keeps known rows after a failed post-save refresh, then retries to current metadata", async () => {
    let reads = 0;
    const calls = installGateway(
      MANAGED,
      undefined,
      undefined,
      async (current) => {
        return ++reads === 2
          ? new Response(null, { status: 503 })
          : Response.json(current);
      },
    );
    renderPage(true);
    await editKey();
    fireEvent.click(screen.getByRole("button", { name: copy.save }));
    await screen.findByText(recoveryCopy.failed);
    expect(screen.getByTestId("provider-key-brave")).toBeTruthy();
    expect(screen.getByTestId("provider-key-serper").textContent).toContain(
      copy.sourceNone,
    );
    expect(
      screen.getByText(copy.saved.replace("{provider}", "Serper")),
    ).toBeTruthy();
    expect(
      screen.queryByLabelText(copy.keyLabel.replace("{provider}", "Serper")),
    ).toBeNull();
    expect(
      screen
        .getAllByRole<HTMLButtonElement>("button", { name: copy.set })
        .every((button) => button.disabled),
    ).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: recoveryCopy.retry }));
    await waitFor(() =>
      expect(screen.getByTestId("provider-key-serper").textContent).toContain(
        copy.sourceProduct,
      ),
    );
    expect(calls.filter((call) => call.init?.method === "PUT")).toHaveLength(1);
    expect(screen.queryByText(recoveryCopy.failed)).toBeNull();
  });

  it("keeps status usable when optional change-history cannot be read", async () => {
    installGateway(MANAGED, undefined, undefined, undefined, async () => {
      throw new Error(KEY);
    });
    renderPage();
    expect(await screen.findByTestId("provider-key-brave")).toBeTruthy();
    await editKey();
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: copy.save })
        .disabled,
    ).toBe(false);
    expect(screen.queryByText(recoveryCopy.failed)).toBeNull();
    expect(document.body.textContent).not.toContain(KEY);
  });

  it("keeps a typed draft through a failed refresh after removing another key", async () => {
    let reads = 0;
    installGateway(
      {
        ...MANAGED,
        providers: [
          provider("brave", "BRAVE_SEARCH_API_KEY", "tools", "product", "set"),
          provider("serper", "SERPER_API_KEY", "tools", "none"),
        ],
      },
      undefined,
      undefined,
      async (current) =>
        ++reads === 2
          ? new Response(null, { status: 503 })
          : Response.json(current),
    );
    rs.spyOn(window, "confirm").mockReturnValue(true);
    renderPage();
    const input = await editKey();
    fireEvent.click(screen.getByRole("button", { name: copy.remove }));
    await screen.findByText(recoveryCopy.failed);
    expect(input.value).toBe(KEY);
    expect(input.disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: recoveryCopy.retry }));
    await waitFor(() => expect(input.disabled).toBe(false));
    expect(input.value).toBe(KEY);
  });

  it("hides a deployment that explicitly answers unmanaged after a retry", async () => {
    let reads = 0;
    installGateway(MANAGED, undefined, undefined, async () =>
      ++reads === 1
        ? new Response(null, { status: 503 })
        : Response.json({
            available: false,
            refusal: { code: "not_available", message: "not here" },
            providers: [],
          }),
    );
    renderPage();
    await screen.findByText(recoveryCopy.failed);
    fireEvent.click(screen.getByRole("button", { name: recoveryCopy.retry }));
    await waitFor(() => expect(screen.queryByText(copy.title)).toBeNull());
  });

  it.each(["operator_model_file", "no_wrapping_key"])(
    "preserves a draft but refuses stale Save when Retry reports %s",
    async (code) => {
      let reads = 0;
      const calls = installGateway(
        {
          ...MANAGED,
          providers: [
            provider(
              "brave",
              "BRAVE_SEARCH_API_KEY",
              "tools",
              "product",
              "set",
            ),
            provider("serper", "SERPER_API_KEY", "tools", "none"),
          ],
        },
        undefined,
        undefined,
        async (current) => {
          ++reads;
          if (reads === 2) return new Response(null, { status: 503 });
          return Response.json(
            reads > 2
              ? { ...current, refusal: { code, message: "setup changed" } }
              : current,
          );
        },
      );
      rs.spyOn(window, "confirm").mockReturnValue(true);
      renderPage();
      const input = await editKey();
      fireEvent.click(screen.getByRole("button", { name: copy.remove }));
      await screen.findByText(recoveryCopy.failed);
      fireEvent.click(screen.getByRole("button", { name: recoveryCopy.retry }));
      await waitFor(() =>
        expect(screen.queryByText(recoveryCopy.loading)).toBeNull(),
      );
      expect(input.value).toBe(KEY);
      expect(
        screen.getByRole<HTMLButtonElement>("button", { name: copy.save })
          .disabled,
      ).toBe(true);
      expect(
        screen.getByRole<HTMLButtonElement>("button", { name: copy.cancel })
          .disabled,
      ).toBe(false);
      fireEvent.submit(input.closest("form")!);
      expect(calls.some((call) => call.init?.method === "PUT")).toBe(false);
      expect(calls.some((call) => call.url.endsWith("/test"))).toBe(false);
    },
  );

  it.each(["transport", "body"])(
    "settles a stalled %s even if it ignores abort, and fences its late response",
    async (stall) => {
      rs.useFakeTimers();
      const response = deferred<Response>();
      const body = deferred<object>();
      let reads = 0;
      const calls = installGateway(MANAGED, undefined, undefined, async () => {
        if (++reads > 1) return Response.json({ ...MANAGED, providers: [] });
        return stall === "transport"
          ? response.promise
          : ({ ok: true, json: () => body.promise } as unknown as Response);
      });
      renderPage();
      await act(async () => {
        await rs.advanceTimersByTimeAsync(10_000);
      });
      expect(screen.getByText(recoveryCopy.failed)).toBeTruthy();
      await act(async () => {
        fireEvent.click(
          screen.getByRole("button", { name: recoveryCopy.retry }),
        );
      });
      expect(screen.queryByText(recoveryCopy.failed)).toBeNull();
      const before = calls.length;
      await act(async () => {
        response.resolve(Response.json(MANAGED));
        body.resolve(MANAGED);
      });
      expect(calls).toHaveLength(before);
      expect(screen.queryByTestId("provider-key-brave")).toBeNull();
    },
  );

  it("does not make a successful status depend on a stalled history body", async () => {
    rs.useFakeTimers();
    const body = deferred<object>();
    installGateway(
      MANAGED,
      undefined,
      undefined,
      undefined,
      async () =>
        ({ ok: true, json: () => body.promise }) as unknown as Response,
    );
    renderPage();
    await act(async () => {
      await rs.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByTestId("provider-key-brave")).toBeTruthy();
    expect(screen.queryByText(recoveryCopy.loading)).toBeNull();
    fireEvent.click(
      screen.getByTestId("provider-key-serper").querySelector("button")!,
    );
    fireEvent.change(
      screen.getByLabelText(copy.keyLabel.replace("{provider}", "Serper")),
      { target: { value: KEY } },
    );
    await act(async () => {
      await rs.advanceTimersByTimeAsync(10_000);
    });
    expect(screen.queryByText(recoveryCopy.failed)).toBeNull();
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: copy.save })
        .disabled,
    ).toBe(false);
    await act(async () =>
      body.resolve({
        events: [
          {
            event_id: "late",
            variable: "SERPER_API_KEY",
            action: "added",
            actor_email: KEY,
            actor_id: "u-1",
            occurred_at: "2026-09-23T10:00:00+00:00",
          },
        ],
      }),
    );
    expect(document.body.textContent).not.toContain(KEY);
  });

  it("retires a retried status response with its account and starts the next account empty", async () => {
    const response = deferred<Response>();
    let reads = 0;
    const calls = installGateway(
      MANAGED,
      undefined,
      undefined,
      async (current) => {
        ++reads;
        if (reads === 1) return new Response(null, { status: 503 });
        if (reads === 2) return response.promise;
        return Response.json({ ...current, providers: [] });
      },
    );
    const first = renderPage();
    await screen.findByText(recoveryCopy.failed);
    fireEvent.click(screen.getByRole("button", { name: recoveryCopy.retry }));
    first.unmount();
    expect(
      calls.filter((call) => call.url.endsWith("/api/provider-keys"))[1]?.init
        ?.signal?.aborted,
    ).toBe(true);
    renderPage();
    await waitFor(() =>
      expect(screen.queryByText(recoveryCopy.loading)).toBeNull(),
    );
    const before = calls.length;
    const previousLocation = window.location.href;
    await act(async () =>
      response.resolve(new Response(null, { status: 401 })),
    );
    expect(calls).toHaveLength(before);
    expect(window.location.href).toBe(previousLocation);
    expect(screen.queryByTestId("provider-key-brave")).toBeNull();
  });

  it("retires a response body before it can install rows or request history", async () => {
    const body = deferred<object>();
    const json = rs.fn(() => body.promise);
    const calls = installGateway(
      MANAGED,
      undefined,
      undefined,
      async () => ({ ok: true, json }) as unknown as Response,
    );
    const { unmount } = renderPage();
    await waitFor(() => expect(json).toHaveBeenCalledTimes(1));
    unmount();
    await act(async () => body.resolve(MANAGED));
    expect(
      calls.some((call) => call.url.includes("/provider-keys/events")),
    ).toBe(false);
  });

  it("times out a stalled status request and can retry", async () => {
    rs.useFakeTimers();
    let reads = 0;
    const calls = installGateway(
      MANAGED,
      undefined,
      undefined,
      (current, init) => {
        if (++reads > 1) return Promise.resolve(Response.json(current));
        return new Promise((_resolve, reject) =>
          init?.signal?.addEventListener(
            "abort",
            () => reject(new DOMException("Aborted", "AbortError")),
            { once: true },
          ),
        );
      },
    );
    renderPage();
    await act(async () => {
      await rs.advanceTimersByTimeAsync(10_000);
    });
    expect(screen.getByText(recoveryCopy.failed)).toBeTruthy();
    expect(
      calls.find((call) => call.url.endsWith("/api/provider-keys"))?.init
        ?.signal?.aborted,
    ).toBe(true);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: recoveryCopy.retry }));
    });
    expect(screen.getByTestId("provider-key-brave")).toBeTruthy();
    expect(screen.queryByText(recoveryCopy.failed)).toBeNull();
  });
});

it("explains unsupported tool tests before editing and still allows saving without a probe", async () => {
  const calls = installGateway(MANAGED);
  renderPage();
  const tavily = await screen.findByTestId("provider-key-tavily");
  expect(tavily.textContent).toContain(copy.testNotTestable);
  await editKey("tavily", "Tavily");
  expect(screen.queryByRole("button", { name: "Test key" })).toBeNull();
  expect(
    screen.getByRole<HTMLButtonElement>("button", { name: copy.save }).disabled,
  ).toBe(false);
  expect(calls.some((call) => call.url.endsWith("/test"))).toBe(false);
});

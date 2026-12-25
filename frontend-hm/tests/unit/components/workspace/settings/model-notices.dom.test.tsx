import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import {
  onlineManager,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

import { AIModelsSection } from "@/components/workspace/settings/ai-models/ai-models-section";
import { closeAIModelsLayer } from "@/components/workspace/settings/ai-models/layer";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";

import { key, read, row, PROVIDER } from "../../../../fixtures/ai-models";
import { builtIn } from "../../../../fixtures/web-search";

const env = rs.hoisted(() => ({
  name: "Sample Host" as string | null,
  url: null as string | null,
  request: rs.fn(),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { system_role: "admin", id: "owner" } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({ providerName: env.name, supportURL: env.url }),
}));
rs.mock("@/core/api/fetcher", () => ({ fetch: env.request }));

const owner = { kind: "company", id: "k", model_provider: "relayco" };
const hosted = { kind: "provider", model_provider: "relayco" };
const since = new Date(2020, 8, 3, 15, 5).toISOString();
function incident(kind: string, changes: Record<string, unknown> = {}) {
  return {
    id: "incident",
    kind,
    asks: true,
    since,
    models: ["one"],
    key: owner,
    meanwhile: [{ model: "one", answered_by: "two", through: hosted }],
    nobody_can_reply: false,
    provider_keeps_keys: false,
    ...changes,
  };
}
const own = {
  id: "k",
  provider: "relayco",
  last_four: "5241",
  address: null,
  version: 1,
  models: ["one"],
};
const server = () => ({
  notices: [incident("company_key_limit")],
  keys: [own],
  keyState: "at_limit",
  managed: false,
  problem: null as string | null,
  catalog: true,
  intercept: null as null | {
    suffix: string;
    method: string;
    response: Promise<Response>;
  },
  status: 200,
  code: "",
  check: null as Promise<Response> | null,
  submitted: [] as unknown[],
});
let state = server();
beforeEach(() => {
  env.request.mockImplementation(async (path: string, init: RequestInit) => {
    if (
      state.intercept &&
      path.endsWith(state.intercept.suffix) &&
      (init?.method ?? "GET") === state.intercept.method
    )
      return state.intercept.response;
    const reply = (data: unknown) => Response.json(data);
    if (path.endsWith("/choices") || path.endsWith("/company-model-keys/check"))
      return reply({
        first: false,
        models: ["one", "extra"].map((id) => ({
          id,
          name: id,
          off: false,
          offered: true,
          logo: { picture: null, letter: "E" },
        })),
      });
    if (path.endsWith("/notices/check")) {
      state.submitted.push([init.method, JSON.parse(init.body as string)]);
      if (state.check) return state.check;
      if (state.status !== 200)
        return Response.json(
          { detail: { code: state.code, message: "Hidden server detail" } },
          { status: state.status },
        );
      return reply({
        checks: [{ works: !state.notices.length, kind: "at_limit", at: since }],
        notices: state.notices,
        switched_on: 2,
        asks_for_administrator: true,
      });
    }
    if (path.endsWith("/api/ai-models"))
      return reply(
        read(
          [
            row("one", {
              display_name: "One",
              asked: state.keys.length
                ? [PROVIDER, key("k", "relayco")]
                : [PROVIDER],
            }),
            row("two", { display_name: "Two", default: true }),
          ],
          {
            notices: state.notices,
            keys: state.keys.map((k) => ({ ...k, state: state.keyState })),
            provider_keeps_keys: state.managed,
            problem: state.problem,
          },
        ),
      );
    if (path.endsWith("/company-model-keys"))
      return reply({
        keys: state.keys,
        provider_managed: state.managed,
        problem: state.problem,
      });
    if (path.endsWith("/web-search")) return reply(builtIn());
    // This server doesn't tell where the text goes, so nobody may ask.
    if (path.includes("/where-text-goes")) throw new Error("Asked");
    if (path.endsWith("/catalog"))
      return reply({
        providers: state.catalog
          ? [
              {
                id: "relayco",
                name: "Relayco",
                letter: "R",
                picture: null,
                untested: true,
                passes_on: false,
                key: { starts_with: [], page: null, found: null },
              },
            ]
          : [],
      });
    return reply({ providers: [] });
  });
});
afterEach(() => {
  act(() => closeAIModelsLayer());
  cleanup();
  window.history.replaceState(null, "", "/");
  rs.useRealTimers();
  state = server();
  env.name = "Sample Host";
  env.url = null;
  env.request.mockReset();
});
function mount() {
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <I18nContext.Provider
        value={{ t: enUS, locale: "en-US", setLocale: () => undefined }}
      >
        <FileActionLifetimeProvider>
          <div role="dialog" aria-label="Settings">
            <h1 tabIndex={-1}>AI models</h1>
            <AIModelsSection />
          </div>
        </FileActionLifetimeProvider>
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
  return client;
}
function show() {
  mount();
  return screen.findByRole("button", { name: "Check again" });
}

it.each([
  [
    "company_key_limit",
    owner,
    "Your Relayco key has reached its limit or run out of credit",
    "Raise the limit",
  ],
  [
    "company_key_refused",
    owner,
    "Relayco no longer accepts your key",
    "Replace key",
  ],
  [
    "unknown_refusal",
    owner,
    "Relayco turns messages away",
    "Look at your company's account at Relayco",
  ],
  [
    "unknown_refusal",
    hosted,
    "The models from Sample Host turn messages away",
    "Ask Sample Host.",
  ],
  [
    "model_gone",
    owner,
    "Relayco no longer offers One",
    "Switch it off below and this notice goes.",
  ],
  [
    "model_gone",
    hosted,
    "One from Sample Host is no longer available",
    "Switch it off below and this notice goes.",
  ],
  [
    "provider_key_limit",
    hosted,
    "The AI use Sample Host includes has run out for One",
    "Ask Sample Host.",
  ],
  [
    "provider_key_unanswered",
    hosted,
    "One from Sample Host can't answer",
    "Ask Sample Host.",
  ],
  ["default_unanswered", null, "One can't answer now", "Nothing needs doing."],
] as const)(
  "explains %s with local text",
  async (kind, subject, title, step) => {
    state.notices = [incident(kind, { key: subject })];
    await show();
    const box = screen.getByRole("group", { name: title });
    expect(box.textContent).toContain("Since Sep 3 at 3:05 PM");
    expect(box.textContent).toContain(step);
    if (kind !== "unknown_refusal") expect(box.textContent).toContain("Two");
  },
);

it.each(["company_key_unreadable", "company_key_moved"])(
  "has no guessed date for %s",
  async (kind) => {
    state.notices = [incident(kind, { since: null, meanwhile: [] })];
    await show();
    expect(screen.queryByText(/Since/)).toBeNull();
    expect(screen.getByRole("button", { name: "Replace key" })).toBeTruthy();
  },
);
it("identifies a second key at the same service", async () => {
  state.keys.push({ ...own, id: "other", last_four: "0942" });
  await show();
  expect(
    screen.getByRole("group", { name: /Relayco key ending in 5241/ }),
  ).toBeTruthy();
});
it("distinguishes a backup key from one used first", async () => {
  state.notices = [
    incident("company_key_limit", {
      meanwhile: [{ model: "one", answered_by: "one", through: hosted }],
    }),
  ];
  await show();
  expect(
    screen.getByText(
      /The key can't answer when the models from Sample Host can't/,
    ),
  ).toBeTruthy();
});
it("has a different action for a missing default", async () => {
  state.notices = [incident("model_gone", { models: ["two"], key: hosted })];
  await show();
  expect(screen.getByText(/Choose another default model first/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Default model" })).toBeTruthy();
});
it("leaves replacement to the host on a managed account", async () => {
  state.managed = true;
  state.notices = [
    incident("company_key_refused", { provider_keeps_keys: true }),
  ];
  await show();
  expect(screen.getByText(/Ask Sample Host to replace/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Replace key" })).toBeNull();
});
it("links only to the configured help address and names the paying route", async () => {
  env.url = "https://help.example.test/";
  state.notices = [
    incident("provider_key_limit", {
      key: hosted,
      models: ["one", "two"],
      meanwhile: [
        { model: "one", answered_by: "one", through: { ...owner, key: "k" } },
      ],
    }),
  ];
  await show();
  expect(
    screen
      .getByRole("link", { name: "Contact Sample Host" })
      .getAttribute("href"),
  ).toBe(env.url);
  expect(screen.getByText(/company pays Relayco/)).toBeTruthy();
});
it.each([
  [false, null, true, true],
  [true, null, true, false],
  [false, "secret", true, false],
  [false, null, false, false],
] as const)(
  "offers key setup with management %s, issue %s, listing %s",
  async (managed, problem, catalog, offer) => {
    env.name = null;
    state.keys = [];
    state.managed = managed;
    state.problem = problem;
    state.catalog = catalog;
    state.notices = [
      incident("provider_key_limit", {
        key: hosted,
        models: ["one", "two"],
        nobody_can_reply: true,
        since: new Date().toISOString(),
      }),
    ];
    await show();
    expect(
      screen.getByText(/Since today at .* nobody here can get a reply/),
    ).toBeTruthy();
    expect(screen.getByText(/Ask your provider\./)).toBeTruthy();
    expect(screen.queryByText(/Nothing.*needs doing/)).toBeNull();
    if (offer)
      expect(
        await screen.findByRole("button", { name: "Add a key" }),
      ).toBeTruthy();
    else expect(screen.queryByRole("button", { name: "Add a key" })).toBeNull();
  },
);
it("releases notice controls after an unresponsive lookup and can retry", async () => {
  state.keys = [];
  state.notices = [
    incident("provider_key_limit", { key: hosted, nobody_can_reply: true }),
  ];
  const deadline = new AbortController();
  const timeout = rs
    .spyOn(AbortSignal, "timeout")
    .mockReturnValue(deadline.signal);
  const stalled = new Promise<Response>((_, reject) => {
    deadline.signal.addEventListener("abort", () =>
      reject(new Error("Timed out")),
    );
  });
  try {
    state.intercept = { method: "GET", suffix: "/catalog", response: stalled };
    mount();
    await screen.findByText(/nobody here can get a reply/);
    const lookup = env.request.mock.calls.find(([url]) =>
      String(url).endsWith("/catalog"),
    );
    const signal = (lookup?.[1] as RequestInit).signal;
    expect(timeout).toHaveBeenCalledWith(20_000);
    expect(signal?.aborted).toBe(false);
    deadline.abort();
    expect(signal?.aborted).toBe(true);
    await button("Check again");
    expect(screen.getByText(enUS.aiModels.load.failed)).toBeTruthy();
  } finally {
    timeout.mockRestore();
  }
  const wasOnline = onlineManager.isOnline();
  try {
    onlineManager.setOnline(false);
    state.intercept = {
      method: "GET",
      suffix: "/catalog",
      response: Promise.resolve(new Response(null, { status: 503 })),
    };
    await press("Try again");
    await waitFor(() => {
      const reads = env.request.mock.calls.filter(([url]) =>
        String(url).endsWith("/catalog"),
      );
      expect(reads).toHaveLength(2);
    });
    await button("Check again");
  } finally {
    onlineManager.setOnline(wasOnline);
  }
  state.intercept = null;
  const retry = await button("Try again");
  retry.focus();
  fireEvent.click(retry);
  await button("Add a key");
  await button("Check again");
  expect(document.activeElement?.textContent).toMatch(
    /nobody here can get a reply/,
  );
  expect(document.activeElement?.closest('[role="group"]')).toBeTruthy();
});

it("waits for key choices before placing check next to the setup button", async () => {
  state.keys = [];
  state.notices = [
    incident("provider_key_limit", { key: hosted, nobody_can_reply: true }),
  ];
  let finish!: (value: Response) => void;
  state.intercept = {
    method: "GET",
    suffix: "/catalog",
    response: new Promise((resolve) => {
      finish = resolve;
    }),
  };
  mount();
  await screen.findByText(/nobody here can get a reply/);
  expect(screen.queryByText("Check again")).toBeNull();
  expect(screen.getByText(enUS.aiModels.load.loading)).toBeTruthy();
  finish(new Response(null, { status: 503 }));
  await button("Check again");
  state.intercept = {
    method: "GET",
    suffix: "/catalog",
    response: new Promise((resolve) => {
      finish = resolve;
    }),
  };
  await press("Try again");
  await screen.findByText(enUS.aiModels.load.loading);
  expect(screen.queryByText("Check again")).toBeNull();
  finish(Response.json({ providers: [] }));
  await button("Check again");
});
it.each(["removed", "new occurrence", "still broken"])(
  "does not announce key recovery after a read with no probes and a key %s",
  async (change) => {
    state.notices = [incident("company_key_unreadable")];
    state.keyState = "needs_replacing";
    const trigger = await show();
    state.notices =
      change === "new occurrence"
        ? [incident("company_key_moved", { id: "another" })]
        : [];
    if (change === "removed") state.keys = [];
    state.check = Promise.resolve(
      Response.json({
        checks: [],
        notices: state.notices,
        switched_on: 2,
        asks_for_administrator: true,
      }),
    );
    fireEvent.click(trigger);
    await screen.findByText(enUS.aiModels.changed);
    expect(screen.queryByText("Relayco key works again.")).toBeNull();
  },
);
it("keeps the result with its occurrence and restores heading focus on recovery", async () => {
  const client = mount();
  const button = await screen.findByRole("button", { name: "Check again" });
  fireEvent.click(button);
  await screen.findByText("Checked at 3:05 PM: still at its limit.");
  expect(state.submitted).toEqual([["POST", { notice: "incident" }]]);
  state.notices = [];
  state.keyState = "working";
  button.focus();
  fireEvent.click(button);
  await screen.findByText("Relayco key works again.");
  expect(screen.queryByText("Check again")).toBeNull();
  expect(document.activeElement).toBe(
    screen.getByRole("heading", { level: 1 }),
  );
  state.notices = [incident("company_key_refused", { id: "another" })];
  state.keyState = "refused";
  await client.invalidateQueries({ queryKey: ["ai-models", "owner"] });
  await screen.findByRole("button", { name: "Check again" });
  expect(screen.queryByText("Relayco key works again.")).toBeNull();
});
it("refreshes if the occurrence closed elsewhere", async () => {
  const button = await show();
  state.status = 404;
  state.code = "missing";
  state.notices = [];
  fireEvent.click(button);
  await waitFor(() => expect(screen.queryByText("Check again")).toBeNull());
  expect(screen.getByText(enUS.aiModels.changed)).toBeTruthy();
});
it.each(["busy", "offline", "slow"])(
  "allows recovery after a %s check",
  async (mode) => {
    const button = await show();
    let finish!: (value: Response) => void;
    state.check = new Promise((resolve) => {
      finish = resolve;
    });
    rs.useFakeTimers();
    fireEvent.click(button);
    fireEvent.click(button);
    expect(state.submitted).toHaveLength(1);
    if (mode === "slow") {
      act(() => {
        rs.advanceTimersByTime(10001);
      });
      expect(screen.getByText(enUS.aiModels.company.wait)).toBeTruthy();
    }
    rs.useRealTimers();
    finish(
      mode === "busy"
        ? Response.json({ detail: { code: "busy" } }, { status: 429 })
        : new Response("no reply"),
    );
    await screen.findByRole("alert");
    state.check = null;
    fireEvent.click(button);
    await screen.findByText("Checked at 3:05 PM: still at its limit.");
  },
);

const button = (name: string | RegExp) => screen.findByRole("button", { name });
const press = async (name: string | RegExp) =>
  fireEvent.click(await button(name));
const keys = /Your company's own keys/;
const mockDraft = "draft-value";

it("opens a key with just its own alert", async () => {
  state.notices.push({
    ...incident("provider_key_limit", { key: hosted }),
    id: "other",
  });
  mount();
  await press(keys);
  await press(/Relayco key/);
  await button("Check again");
  expect(screen.getByRole("group", { name: /Your Relayco key/ })).toBeTruthy();
  expect(screen.queryByText(/The AI use/)).toBeNull();
});

it("routes a rejected key directly to replacement", async () => {
  state.notices = [incident("company_key_refused")];
  await show();
  await press("Replace key");
  await screen.findByPlaceholderText("Paste the key");
});

const steps = [
  ["GET", "/ai-models", "list"],
  ["GET", "/company-model-keys", "keys"],
  ["GET", "/web-search", "search"],
  ["PUT", "/switch", "switch"],
  ["PUT", "/default", "default"],
  ["GET", "/catalog", "catalog"],
  ["POST", "/company-model-keys/check", "check"],
  ["POST", "/company-model-keys", "add"],
  ["PUT", "/k/first", "priority"],
  ["POST", "/k/discover", "discover"],
  ["GET", "/k/choices", "choices"],
  ["GET", "/catalog", "replacement catalog"],
  ["PUT", "/k/models", "edit"],
  ["PUT", "/k", "replace"],
  ["DELETE", "/k?version=1", "remove"],
] as const;
async function prepare(step: string) {
  if (["list", "keys", "search"].includes(step)) return null;
  await show();
  if (step === "switch") return screen.getByRole("switch", { name: "One" });
  if (step === "default") {
    await press(/^Default model/);
    return screen.findByRole("radio", { name: /One/ });
  }
  await press(keys);
  if (step === "catalog") return button("Add a key");
  if (step === "check" || step === "add") {
    await press("Add a key");
    await press(/Relayco/);
    fireEvent.change(await screen.findByPlaceholderText("Paste the key"), {
      target: { value: mockDraft },
    });
    if (step === "check") return button("Check the key");
    await press("Check the key");
    return button(/Add 2 models/);
  }
  await press(/Relayco key/);
  if (step === "priority")
    return screen.findByRole("switch", { name: "Use this key first" });
  if (step === "discover") return button("Look for new models");
  if (step === "choices") return button("Models from this key");
  if (step === "edit") {
    await press("Models from this key");
    fireEvent.click(await screen.findByRole("checkbox", { name: "extra" }));
    return button("Done");
  }
  if (step === "replacement catalog") return button("Replace key");
  if (step === "replace") {
    await press("Replace key");
    fireEvent.change(await screen.findByPlaceholderText("Paste the key"), {
      target: { value: mockDraft },
    });
    return button("Replace");
  }
  await press("Remove this key…");
  return button("Remove");
}
for (const interrupted of [false, true]) {
  it.each(steps)(
    `%s %s in %s handles ${interrupted ? "a delay then disconnection" : "refusal"}`,
    async (method, suffix, step) => {
      const trigger = await prepare(step);
      let finish!: (r: Response) => void;
      let reject!: () => void;
      state.intercept = {
        method,
        suffix,
        response: new Promise((resolve, fail) => {
          finish = resolve;
          reject = () => fail(new TypeError("Disconnected"));
        }),
      };
      if (interrupted)
        rs.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
      if (trigger) fireEvent.click(trigger);
      else mount();
      if (interrupted) {
        await act(async () => {
          // The read of web search gives up by itself after ten seconds.
          await rs.advanceTimersByTimeAsync(step === "search" ? 9500 : 10500);
        });
        expect(document.body.textContent).toMatch(
          /taking longer|Still waiting/,
        );
        rs.useRealTimers();
        reject();
      } else
        finish(
          Response.json(
            { detail: { code: "busy", message: "untranslated" } },
            { status: 429 },
          ),
        );
      if (method === "GET") await button("Try again");
      else
        expect((await screen.findByRole("alert")).textContent).toMatch(
          /try|check|later|before|wait/i,
        );
      expect(document.body.textContent).not.toContain("untranslated");
      if (step === "replace" || step === "check")
        expect(screen.getByDisplayValue(mockDraft)).toBeTruthy();
      if (step === "edit" || step === "add")
        expect(
          screen.getByRole("checkbox", { name: "extra", checked: true }),
        ).toBeTruthy();
    },
  );
}

import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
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

/**
 * The AI models section against a mocked gateway: the first screen, its
 * switches and questions, the default model screen and the load states.
 */
const gateway = rs.hoisted(() => ({
  role: "admin",
  posts: [] as RequestInit[],
  save: null as Promise<Response> | null,
  provider: "Northwind Hosting" as string | null,
  read: null as unknown,
  keys: [] as unknown[],
  search: null as unknown,
  failSearch: false,
  failRead: 0,
  hangRead: false,
  reads: 0,
  sent: [] as { route: string; body: unknown }[],
  refuse: null as null | { code: string; status: number },
  refreshUser: rs.fn(),
}));

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "u1", system_role: gateway.role },
    refreshUser: gateway.refreshUser,
  }),
}));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({ providerName: gateway.provider }),
  useFeatures: () => ({ data: false }),
}));
rs.mock("@/core/ai-models/api", () => {
  class AIModelsRefusal extends Error {
    constructor(
      readonly code: string,
      readonly status: number,
    ) {
      super(code);
    }
  }
  const answer = async (route: string, body: unknown) => {
    gateway.sent.push({ route, body });
    if (gateway.refuse) {
      const { code, status } = gateway.refuse;
      gateway.refuse = null;
      throw new AIModelsRefusal(code, status);
    }
  };
  return {
    AIModelsRefusal,
    call: async (route: string, _schema: unknown, init: RequestInit) => {
      if (route.endsWith("/web-search")) {
        if (gateway.failSearch) throw new AIModelsRefusal("unavailable", 503);
        const { builtIn, chosenOwn, offer } =
          await import("../../../../fixtures/web-search");
        if (init.method === "POST") gateway.search = chosenOwn();
        return gateway.search ?? { ...builtIn(), offers: [offer] };
      }
      if (route.endsWith("/catalog")) return { providers: [] };
      gateway.posts.push(init);
      return {
        first: false,
        models: [
          {
            id: "blue",
            name: "Blue",
            offered: true,
            off: false,
            logo: { picture: null, letter: "B" },
          },
        ],
      };
    },
    request: (_route: string, init: RequestInit) => {
      gateway.posts.push(init);
      return gateway.save;
    },
    loadAIModels: async () => {
      gateway.reads++;
      if (gateway.hangRead) return new Promise(() => undefined);
      if (gateway.failRead) {
        gateway.failRead--;
        throw new AIModelsRefusal("", 503);
      }
      const { aiModelsSchema } = await import("@/core/ai-models/types");
      return aiModelsSchema.parse(gateway.read);
    },
    loadCompanyKeys: async () => ({
      keys: gateway.keys,
      provider_managed: false,
      problem: null,
    }),
    loadSummary: async () => ({
      switched_on: 1,
      asks_for_administrator: false,
      notices: [],
    }),
    switchModel: (name: string, on: boolean) => answer("switch", { name, on }),
    chooseDefault: (name: string, from: string | null, pays: boolean) =>
      answer("default", { name, from, pays }),
  };
});

import { AIModelsSection } from "@/components/workspace/settings/ai-models/ai-models-section";
import { closeAIModelsLayer } from "@/components/workspace/settings/ai-models/layer";
import {
  activeSettingsLayer,
  pushSettingsLayer,
} from "@/components/workspace/settings/settings-dialog-store";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

import {
  key,
  PROVIDER,
  read,
  row,
  providerOnly,
  type CompanyKeyFixture,
} from "../../../../fixtures/ai-models";
import { chosenOwn } from "../../../../fixtures/web-search";

const OWN_KEY: CompanyKeyFixture = {
  id: "k1",
  provider: "quillworks",
  address: null,
  last_four: "AB12",
};

function show(chinese = false) {
  const client = new QueryClient();
  const tree = (account: string, open: boolean) => (
    <QueryClientProvider client={client}>
      <I18nContext.Provider
        value={{
          locale: chinese ? "zh-CN" : "en-US",
          setLocale: () => undefined,
          t: chinese ? zhCN : enUS,
        }}
      >
        <FileActionLifetimeProvider key={account}>
          {open && <AIModelsSection />}
        </FileActionLifetimeProvider>
      </I18nContext.Provider>
    </QueryClientProvider>
  );
  const view = render(tree("u1", true));
  return {
    ...view,
    client,
    leave: (account: string) => view.rerender(tree(account, false)),
  };
}

const switchOf = (name: string) => screen.getByRole("switch", { name });

beforeEach(() => {
  gateway.read = providerOnly();
});

afterEach(() => {
  act(() => closeAIModelsLayer());
  cleanup();
  rs.useRealTimers();
  Object.assign(gateway, {
    role: "admin",
    provider: "Northwind Hosting",
    keys: [],
    search: null,
    failSearch: false,
    failRead: 0,
    hangRead: false,
    reads: 0,
    sent: [],
    posts: [],
    save: null,
    refuse: null,
  });
  gateway.refreshUser.mockClear();
  Object.assign(gateway, {});
  window.history.replaceState(null, "", "/");
});

it.each(["u1", "u2"])(
  "finishes a held save only in the original workspace (now %s)",
  async (account) => {
    let finish!: (response: Response) => void;
    gateway.save = new Promise<Response>((resolve) => {
      finish = resolve;
    });
    const { client, leave } = show();
    client.setQueryData(["models"], []);
    const press = async (name: RegExp) =>
      fireEvent.click(await screen.findByRole("button", { name }));
    await press(/Your company's own keys/);
    await press(/Add a key/);
    await press(/Another address/);
    fireEvent.change(await screen.findByLabelText("Address"), {
      target: { value: "https://models.example" },
    });
    fireEvent.change(screen.getByPlaceholderText("Paste the key"), {
      target: { value: "example-token" },
    });
    await press(/Check the key/);
    await press(/Add 1 model/);
    expect(gateway.posts).toHaveLength(2);
    leave(account);
    const before = gateway.reads;
    await act(async () => {
      const result = { id: "blue", ok: true };
      finish(
        new Response(
          [result, { id: "saved", results: [result] }]
            .map((r) => JSON.stringify(r))
            .join("\n"),
        ),
      );
    });
    const retired = account !== "u1";
    if (retired) expect(gateway.reads).toBe(before);
    expect(client.getQueryState(["models"])?.isInvalidated).toBe(!retired);
    for (const post of gateway.posts) {
      expect(post.method).toBe("POST");
      expect(post.signal?.aborted).toBe(retired);
    }
  },
);

describe("the first screen", () => {
  it("says the provider set things up and lists the rows in order", async () => {
    show();
    expect(
      await screen.findByText(
        "Northwind Hosting set up the AI models people here can choose for a message. Nothing here needs doing.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Models people can choose")).toBeTruthy();
    expect(
      screen
        .getAllByRole("switch")
        .map((item) => item.getAttribute("aria-label")),
    ).toEqual([
      "Lumen 4 Flash",
      "Orbit 5",
      "Quarry Max",
      "Glaze 5.4",
      "Kestrel Pro",
      "Glaze 5.3 Flash",
      "Heron Flash",
    ]);
    const first = switchOf("Lumen 4 Flash").closest("li")!;
    expect(within(first).getByText("Default")).toBeTruthy();
    expect(screen.queryByText(/^From /)).toBeNull();
  });

  it("leads on to three rows with their state", async () => {
    gateway.search = chosenOwn();
    show();
    const lead = await screen.findByRole("button", { name: /Default model/ });
    expect(lead.textContent).toContain("Lumen 4 Flash");
    expect(
      screen.getByRole("button", { name: /Your company's own keys/ })
        .textContent,
    ).toContain("None · optional");
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: /Web search/ }).textContent,
      ).toContain("Brook Index"),
    );
    fireEvent.click(screen.getByRole("button", { name: /Web search/ }));
    const search = { name: /Brook Index/ };
    expect(
      (await screen.findByRole<HTMLInputElement>("radio", search)).checked,
    ).toBe(true);
  });

  it.each([
    ["the built-in search when no key is set", false],
    ["the search chosen although the company has a key", true],
  ])("names %s", async (_, withKey) => {
    if (withKey) gateway.search = { ...chosenOwn(), chosen: "builtin" };
    show();
    const lead = await screen.findByRole("button", { name: /Web search/ });
    await waitFor(() =>
      expect(lead.textContent).toContain("Built-in search · No key needed"),
    );
  });

  it.each([
    [false, false],
    [true, false],
    [false, true],
  ])(
    "keeps the row calm for a search set in the configuration (Chinese: %s, after a failure: %s)",
    async (zh, failed) => {
      gateway.search = { source: "configuration" };
      gateway.failSearch = failed;
      show(zh);
      const lead = await screen.findByRole("button", {
        name: zh ? /网页搜索/ : /Web search/,
      });
      const retry = zh ? "重试" : "Try again";
      if (failed) {
        const again = await screen.findByRole("button", { name: retry });
        expect(lead.textContent).toContain("could not be checked");
        expect(lead.querySelector(".bg-warn")).toBeTruthy();
        gateway.failSearch = false;
        fireEvent.click(again);
      }
      await waitFor(() =>
        expect(lead.textContent).toContain(
          zh ? "由 Northwind Hosting 提供" : "From Northwind Hosting",
        ),
      );
      expect(lead.querySelector(".bg-warn")).toBeNull();
      expect(screen.queryByRole("button", { name: retry })).toBeNull();
    },
  );

  it("returns to Web search after a new key without telling of a conflict", async () => {
    show();
    const press = async (name: string | RegExp) => {
      const button = await screen.findByRole("button", { name });
      await waitFor(() => expect(button.hasAttribute("disabled")).toBe(false));
      fireEvent.click(button);
    };
    await press(/Web search/);
    await press("Add a key");
    await press("Brook Index");
    fireEvent.change(screen.getByLabelText("Brook Index key"), {
      target: { value: "sample-key" },
    });
    const told: string[] = [];
    const watch = new MutationObserver(() =>
      told.push(
        ...screen.queryAllByRole("alert").map((node) => node.textContent ?? ""),
      ),
    );
    watch.observe(document.body, { childList: true, subtree: true });
    // A browser reports the move after the answer is on the page.
    const go = window.history.go.bind(window.history);
    const move = rs
      .spyOn(window.history, "go")
      .mockImplementation((delta) => void setTimeout(() => go(delta), 100));
    await press("Check and use this key");
    const search = { name: /Brook Index/ };
    expect(
      (await screen.findByRole<HTMLInputElement>("radio", search)).checked,
    ).toBe(true);
    await waitFor(() =>
      expect(history.state.workspaceSettings.layers).toEqual([
        "ai-models-search",
      ]),
    );
    move.mockRestore();
    watch.disconnect();
    expect(told).toEqual([]);
    act(closeAIModelsLayer);
    expect(
      await screen.findByRole("button", { name: /Web search/ }),
    ).toBeTruthy();
  });

  it("starts at Web search when a reload interrupted a key form", async () => {
    for (const layer of ["search", "searchOffers", "searchAdd"])
      pushSettingsLayer(`ai-models-${layer}`);
    show();
    expect(
      await screen.findByRole("radio", { name: /Built-in search/ }),
    ).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    await waitFor(() => expect(activeSettingsLayer()).toBe("ai-models-search"));
  });

  it("says the source once above the list with a key of the company's", async () => {
    gateway.keys = [OWN_KEY];
    const rows = ["a", "b", "c", "d"].map((name) =>
      row(name, { asked: [PROVIDER, key("k1", "quillworks")] }),
    );
    rows.push(row("e", { asked: [key("k1", "quillworks")] }));
    gateway.read = read(rows, { keys: [{ id: "k1", state: "working" }] });
    show();
    expect(
      await screen.findByText(
        "From Northwind Hosting, then your Quillworks key, unless a model's row says something else.",
      ),
    ).toBeTruthy();
    expect(screen.getByText(enUS.aiModels.top.general)).toBeTruthy();
    expect(screen.getAllByText("Your Quillworks key")).toHaveLength(1);
  });

  it("preserves the disabled model’s position, author and date", async () => {
    gateway.read = read([
      row("a", { default: true }),
      row("b", {
        on: false,
        switched_off: { by: "Robin Vale", at: "2026-12-03T10:00:00Z" },
      }),
      row("c"),
    ]);
    show();
    const off = (await screen.findByRole("switch", { name: "b" })).closest(
      "li",
    )!;
    expect(off.textContent).toContain(
      "Switched off by Robin Vale, Dec 3, 2026",
    );
    expect(switchOf("b").getAttribute("aria-checked")).toBe("false");
  });

  it("says a silent row can't answer and drops the second sentence", async () => {
    gateway.read = read([
      row("a", { default: true }),
      row("b", { answering: false }),
    ]);
    show();
    expect(await screen.findByText("Can't answer now")).toBeTruthy();
    expect(
      screen.getByText(
        "Northwind Hosting set up the AI models people here can choose for a message.",
      ),
    ).toBeTruthy();
  });

  it("avoids reassurance when a notice is active", async () => {
    gateway.read = read([row("a", { default: true })], {
      notices: [{ id: "n1", kind: "model_gone", asks: true }],
    });
    gateway.provider = null;
    show();
    expect(
      await screen.findByText(
        "Your provider set up the AI models people here can choose for a message.",
      ),
    ).toBeTruthy();
  });
});

describe("empty states", () => {
  it.each([
    ["working", "Working"],
    ["at_limit", "At its limit"],
    ["not_answering", "Not answering"],
    ["turns_away", "Turns messages away"],
    ["refused", "Not accepted"],
    ["unused", "Not used: no model is chosen for it."],
    [
      "needs_replacing",
      "This key can no longer be read. Replace it or remove it.",
    ],
  ])("shows %s in the key list", async (state, message) => {
    gateway.read = read([row("a")], { keys: [{ id: "k1", state }] });
    gateway.keys = [
      {
        ...OWN_KEY,
        models: state === "unused" ? [] : ["a"],
        added_at: "2026-03-05T05:00:00Z",
        readable: state !== "needs_replacing",
      },
    ];
    show();
    fireEvent.click(
      await screen.findByRole("button", { name: /Your company's own keys/ }),
    );
    expect(
      await screen.findByText("Quillworks key ending in AB12"),
    ).toBeTruthy();
    expect(screen.getByText(message)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add a key" })).toBeTruthy();
  });

  it.each(["managed", "secret"])(
    "shows the owner of an unavailable key and omits add when %s",
    async (reason) => {
      gateway.read = read([row("a")], {
        provider_keeps_keys: reason === "managed",
        problem: reason === "secret" ? "secret" : null,
        keys: [{ id: "k1", state: "needs_replacing" }],
      });
      gateway.keys = [
        {
          ...OWN_KEY,
          last_four: null,
          models: ["a"],
          added_at: "2026-03-05T05:00:00Z",
          readable: false,
        },
      ];
      show();
      fireEvent.click(
        await screen.findByRole("button", { name: /Your company's own keys/ }),
      );
      expect(await screen.findByText(/Quillworks key, added/)).toBeTruthy();
      expect(
        screen.getByText(/Ask Northwind Hosting to replace it/),
      ).toBeTruthy();
      expect(
        screen.getByText(
          reason === "secret" ? /can't be kept/ : /manages the keys/,
        ),
      ).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Add a key" })).toBeNull();
    },
  );

  it("allows replacement when the destination moves", async () => {
    gateway.read = read([row("a")], {
      keys: [{ id: "k1", state: "needs_replacing" }],
    });
    gateway.keys = [
      {
        ...OWN_KEY,
        version: 7,
        models: ["a"],
        address_changed: true,
        readable: true,
      },
    ];
    show();
    fireEvent.click(
      await screen.findByRole("button", { name: /Your company's own keys/ }),
    );
    fireEvent.click(
      await screen.findByRole("button", {
        name: /address of this model provider has changed/,
      }),
    );
    fireEvent.click(
      await screen.findByRole("button", {
        name: "Replace key",
      }),
    );
    expect(await screen.findByPlaceholderText("Paste the key")).toBeTruthy();
  });

  it("rows empty shows the no-model notice", async () => {
    gateway.read = read([]);
    show();
    expect(await screen.findByText("There is no AI model yet")).toBeTruthy();
    expect(screen.queryByText("Models people can choose")).toBeNull();
    expect(screen.queryByRole("button", { name: /Default model/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Add a key" }));
    expect(await screen.findByText("Where is the key from?")).toBeTruthy();
    expect(
      await screen.findByRole("button", { name: /Another address/ }),
    ).toBeTruthy();
    expect(screen.queryByText("Not tested yet")).toBeNull();
    expect(screen.queryByText(/Tested with/)).toBeNull();
  });

  it("distinguishes disabled models from an empty installation", async () => {
    gateway.read = read([
      row("a", {
        on: false,
        switched_off: { by: null, at: "2026-12-03T10:00:00Z" },
      }),
    ]);
    show();
    expect(await screen.findByText("No AI model is switched on")).toBeTruthy();
    expect(
      screen.getByText(
        "Nobody here can send a message until one is. Switch one on below.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Switched off on Dec 3, 2026")).toBeTruthy();
  });
});

describe("switching", () => {
  it("confirms both counts before disabling a model", async () => {
    show();
    fireEvent.click(await screen.findByRole("switch", { name: "Quarry Max" }));
    const question = await screen.findByRole("dialog", {
      name: "Switch Quarry Max off?",
    });
    expect(question.textContent).toContain(
      "4 people used it in the last 30 days, and 1 custom agent is set to it. They get Lumen 4 Flash until it is switched on again.",
    );
    expect(gateway.sent).toEqual([]);
    fireEvent.click(
      within(question).getByRole("button", { name: "Switch off" }),
    );
    await waitFor(() =>
      expect(gateway.sent).toEqual([
        { route: "switch", body: { name: "quarry-max", on: false } },
      ]),
    );
  });

  it("restores switch focus on cancellation without writing", async () => {
    show();
    fireEvent.click(await screen.findByRole("switch", { name: "Quarry Max" }));
    const question = await screen.findByRole("dialog");
    fireEvent.click(within(question).getByRole("button", { name: "Cancel" }));
    await waitFor(() =>
      expect(document.activeElement).toBe(switchOf("Quarry Max")),
    );
    expect(gateway.sent).toEqual([]);
  });

  it("disables an idle model immediately", async () => {
    show();
    fireEvent.click(await screen.findByRole("switch", { name: "Orbit 5" }));
    await waitFor(() =>
      expect(gateway.sent).toEqual([
        { route: "switch", body: { name: "orbit-5", on: false } },
      ]),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("skips the prompt when only subagents use it", async () => {
    gateway.read = read([
      row("a", { default: true }),
      row("b", { subagents: 4 }),
    ]);
    show();
    fireEvent.click(await screen.findByRole("switch", { name: "b" }));
    await waitFor(() => expect(gateway.sent).toHaveLength(1));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("offers to choose a replacement for the current default", async () => {
    show();
    fireEvent.click(
      await screen.findByRole("switch", { name: "Lumen 4 Flash" }),
    );
    const question = await screen.findByRole("dialog", {
      name: "Lumen 4 Flash is the default model",
    });
    expect(question.textContent).toContain(
      "Choose another default model to switch this one off.",
    );
    fireEvent.click(
      within(question).getByRole("button", { name: "Default model" }),
    );
    expect(
      await screen.findByText(enUS.aiModels.defaultScreen.intro),
    ).toBeTruthy();
    expect(gateway.sent).toEqual([]);
  });

  it.each([false, true])(
    "the last model's sentences with default=%s",
    async (isDefault) => {
      gateway.read = read([
        row("a", { default: isDefault, display_name: "Only One" }),
        row("b", { on: false, switched_off: { by: "Robin Vale", at: null } }),
      ]);
      show();
      fireEvent.click(await screen.findByRole("switch", { name: "Only One" }));
      const question = await screen.findByRole("dialog", {
        name: "Switch another model on first",
      });
      expect(question.textContent).toContain(
        "Only One is the only model switched on. Without one nobody here can send a message.",
      );
      expect(gateway.sent).toEqual([]);
    },
  );

  it("switches a row on at once", async () => {
    gateway.read = read([
      row("a", { default: true }),
      row("b", { on: false, switched_off: { by: "Robin Vale", at: null } }),
    ]);
    show();
    fireEvent.click(await screen.findByRole("switch", { name: "b" }));
    await waitFor(() =>
      expect(gateway.sent).toEqual([
        { route: "switch", body: { name: "b", on: true } },
      ]),
    );
  });

  it("reports errors beside the focused switch", async () => {
    gateway.refuse = { code: "unavailable", status: 503 };
    show();
    fireEvent.click(await screen.findByRole("switch", { name: "Orbit 5" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(
      "The AI models can't be changed right now. Try again in a minute.",
    );
    expect(switchOf("Orbit 5").closest("li")!.contains(alert)).toBe(true);
    await waitFor(() =>
      expect(document.activeElement).toBe(switchOf("Orbit 5")),
    );
  });

  it("announces a refresh after conflicting edits", async () => {
    gateway.refuse = { code: "changed", status: 409 };
    show();
    fireEvent.click(await screen.findByRole("switch", { name: "Orbit 5" }));
    const said = await screen.findByText(
      "This was changed a moment ago. This is how it is now.",
    );
    expect(gateway.reads).toBeGreaterThan(1);
    await waitFor(() => expect(document.activeElement).toBe(said));
  });
});

describe("default model", () => {
  function companyFirst() {
    gateway.keys = [OWN_KEY];
    gateway.read = read(
      [
        row("lumen", { default: true, display_name: "Lumen 4 Flash" }),
        row("quill", {
          display_name: "Quill 2",
          asked: [key("k1", "quillworks"), PROVIDER],
        }),
        row("orbit", { display_name: "Orbit 5" }),
      ],
      { keys: [{ id: "k1", state: "working" }] },
    );
  }

  async function openDefault() {
    show();
    fireEvent.click(
      await screen.findByRole("button", { name: /Default model/ }),
    );
    await screen.findByText(enUS.aiModels.defaultScreen.intro);
  }

  it("shows enabled models, their sources and the current selection", async () => {
    companyFirst();
    await openDefault();
    const chosen = screen.getByRole("radio", { name: /Lumen 4 Flash/ });
    expect((chosen as HTMLInputElement).checked).toBe(true);
    expect(
      screen.getByRole("radio", { name: /Quill 2/ }).closest("label")!
        .textContent,
    ).toContain("Your Quillworks key, then Northwind Hosting");
  });

  it("includes the previous default and approval flag after confirmation", async () => {
    companyFirst();
    await openDefault();
    fireEvent.click(screen.getByRole("radio", { name: /Quill 2/ }));
    const question = await screen.findByRole("dialog", {
      name: "Make Quill 2 the default model?",
    });
    expect(question.textContent).toContain(
      "Everyone who has not chosen a model will use Quill 2. Those conversations go to Quillworks, and your company pays for them.",
    );
    expect(gateway.sent).toEqual([]);
    fireEvent.click(
      within(question).getByRole("button", { name: "Make it the default" }),
    );
    await waitFor(() =>
      expect(gateway.sent).toEqual([
        {
          route: "default",
          body: { name: "quill", from: "lumen", pays: true },
        },
      ]),
    );
  });

  it("preserves the current choice after cancellation", async () => {
    companyFirst();
    await openDefault();
    fireEvent.click(screen.getByRole("radio", { name: /Quill 2/ }));
    const question = await screen.findByRole("dialog");
    fireEvent.click(within(question).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(gateway.sent).toEqual([]);
    expect(
      screen.getByRole<HTMLInputElement>("radio", { name: /Lumen 4 Flash/ })
        .checked,
    ).toBe(true);
  });

  it("applies a provider-funded selection immediately", async () => {
    companyFirst();
    await openDefault();
    fireEvent.click(screen.getByRole("radio", { name: /Orbit 5/ }));
    await waitFor(() =>
      expect(gateway.sent).toEqual([
        {
          route: "default",
          body: { name: "orbit", from: "lumen", pays: false },
        },
      ]),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("asks again after the server refuses an unasked company-paid default", async () => {
    // The page last read Quill 2 as the provider's; a colleague has since
    // made the company's key its first.
    gateway.read = read([
      row("lumen", { default: true, display_name: "Lumen 4 Flash" }),
      row("quill", { display_name: "Quill 2" }),
    ]);
    await openDefault();
    companyFirst();
    gateway.refuse = { code: "company_pays", status: 409 };
    fireEvent.click(screen.getByRole("radio", { name: /Quill 2/ }));
    await waitFor(() =>
      expect(gateway.sent).toEqual([
        {
          route: "default",
          body: { name: "quill", from: "lumen", pays: false },
        },
      ]),
    );
    const question = await screen.findByRole("dialog");
    expect(question.textContent).toContain("Make Quill 2 the default model?");
  });

  it("never asks for payment using stale details after a failed refresh", async () => {
    companyFirst();
    await openDefault();
    gateway.failRead = 1;
    gateway.refuse = { code: "company_pays", status: 409 };
    fireEvent.click(screen.getByRole("radio", { name: /Orbit 5/ }));
    await screen.findByText(enUS.aiModels.load.failed);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(gateway.sent).toEqual([
      { route: "default", body: { name: "orbit", from: "lumen", pays: false } },
    ]);
  });

  it("identifies the substitute when the current selection fails", async () => {
    gateway.read = read([
      row("lumen", {
        default: true,
        answering: false,
        display_name: "Lumen 4 Flash",
      }),
      row("orbit", { display_name: "Orbit 5" }),
    ]);
    (
      gateway.read as { default: { answered_by: string | null } }
    ).default.answered_by = "orbit";
    await openDefault();
    expect(screen.getByText("Lumen 4 Flash can't answer now")).toBeTruthy();
    expect(screen.getByText("People get Orbit 5 in its place.")).toBeTruthy();
  });

  it("says nobody gets a reply when nothing answers in its place", async () => {
    gateway.read = read([row("lumen", { default: true, answering: false })]);
    await openDefault();
    expect(screen.getByText("Nobody here can get a reply.")).toBeTruthy();
  });
});

describe("load", () => {
  it("offers retry after a failed read", async () => {
    gateway.failRead = 1;
    show();
    expect(
      await screen.findByText("The AI models could not be loaded. Try again."),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Models people can choose")).toBeTruthy();
  });

  it("handles a malformed response without rendering partial data", async () => {
    gateway.read = { rows: [{ name: "x" }] };
    show();
    expect(
      await screen.findByText("The AI models could not be loaded. Try again."),
    ).toBeTruthy();
  });

  it("shows progress during a delayed response", async () => {
    rs.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    gateway.hangRead = true;
    show();
    await act(async () => {
      await rs.advanceTimersByTimeAsync(10_500);
    });
    expect(screen.getByText(enUS.aiModels.load.slow)).toBeTruthy();
    expect(screen.queryByText(enUS.aiModels.load.failed)).toBeNull();
  });

  it("reads nothing for someone who is not an administrator", async () => {
    gateway.role = "user";
    const { container } = show();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(container.textContent).toBe("");
    expect(gateway.reads).toBe(0);
  });
});

describe("logos", () => {
  it("uses the supplied initial without changing the accessible name", async () => {
    gateway.read = read([
      row("a", {
        default: true,
        display_name: "Alpha",
        logo: { picture: null, letter: "M" },
      }),
      row("b", {
        display_name: "Beta",
        model_provider: "tallmast",
        logo: { picture: null, letter: "M" },
      }),
    ]);
    show();
    const alpha = (
      await screen.findByRole("switch", { name: "Alpha" })
    ).closest("li")!;
    const beta = switchOf("Beta").closest("li")!;
    const tile = (item: Element) =>
      item.querySelector("[data-theme-part='tile']")!;
    expect(tile(alpha).textContent).toBe("M");
    expect(tile(alpha).outerHTML).toBe(tile(beta).outerHTML);
    expect(tile(alpha).getAttribute("aria-hidden")).toBe("true");
    expect(within(alpha).getByText("Alpha")).toBeTruthy();
  });
});

describe("Chinese", () => {
  it("says each state in whole Chinese sentences", async () => {
    show(true);
    expect(
      await screen.findByText(
        "Northwind Hosting 已设置好这里的人发送消息时可以选择的 AI 模型。这里无需任何操作。",
      ),
    ).toBeTruthy();
    expect(screen.getByText("可选择的模型")).toBeTruthy();
  });
});

const ONLY_ADMIN = "Only an administrator can do this.";

describe("a lost administrator role", () => {
  it.each([
    [false, ONLY_ADMIN],
    [true, "只有管理员可以执行此操作。"],
  ])("is said for a refused switch, in Chinese: %s", async (zh, sentence) => {
    gateway.refuse = { code: "not_administrator", status: 403 };
    show(zh);
    fireEvent.click(await screen.findByRole("switch", { name: "Orbit 5" }));
    expect((await screen.findByRole("alert")).textContent).toBe(sentence);
    expect(gateway.refreshUser).toHaveBeenCalled();
  });

  // The role is read at the request too, and that refusal has no code.
  it("is looked up where the refusal carries no code", async () => {
    gateway.refuse = { code: "", status: 403 };
    show();
    fireEvent.click(await screen.findByRole("switch", { name: "Orbit 5" }));
    await screen.findByRole("alert");
    expect(gateway.refreshUser).toHaveBeenCalled();
  });

  it("is said where it ends the answer to a new key's models", async () => {
    gateway.save = Promise.resolve(
      new Response(
        JSON.stringify({
          id: null,
          results: [],
          code: "not_administrator",
        }),
      ),
    );
    show();
    const press = async (name: RegExp) =>
      fireEvent.click(await screen.findByRole("button", { name }));
    await press(/Your company's own keys/);
    await press(/Add a key/);
    await press(/Another address/);
    fireEvent.change(await screen.findByLabelText("Address"), {
      target: { value: "https://models.example" },
    });
    fireEvent.change(screen.getByPlaceholderText("Paste the key"), {
      target: { value: "example-token" },
    });
    await press(/Check the key/);
    await press(/Add 1 model/);
    expect(await screen.findByText(ONLY_ADMIN)).toBeTruthy();
    expect(gateway.refreshUser).toHaveBeenCalled();
  });
});

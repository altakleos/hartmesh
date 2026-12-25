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

/** "AI models" where the server tells where each model's text goes. */
const gateway = rs.hoisted(() => ({
  respond: rs.fn(),
  said: [] as string[],
}));
rs.mock("sonner", () => ({
  toast: { success: (text: string) => gateway.said.push(text) },
}));
rs.mock("@/core/api/fetcher", () => ({ fetch: gateway.respond }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "u1", system_role: "admin" } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({ providerName: "Hostwell" }),
  useFeatures: () => ({ data: false }),
}));

import { AIModelsSection } from "@/components/workspace/settings/ai-models/ai-models-section";
import { closeAIModelsLayer } from "@/components/workspace/settings/ai-models/layer";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { I18nContext } from "@/core/i18n/context";
import { aiModelsEn } from "@/core/i18n/locales/ai-models-en";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

import { key, read, row } from "../../../../fixtures/ai-models";
import {
  type ModelCompanies,
  NEWCOMER,
  ONWARD,
  RELAY,
  STEADY,
  whereAnswer,
} from "../../../../fixtures/model-companies";
import { builtIn } from "../../../../fixtures/web-search";

type Extra = Parameters<typeof whereAnswer>[1];
const COSTLY = {
  step: "times",
  times: "7",
  prices_of: "2026-01-02",
  included_runs_out_sooner: true,
};
const rows = () => [
  row("Slim", { default: true, ...{ good_for: "most_work" } }),
  row("Plain", { people_last_30_days: 4, ...{ good_for: "most_work" } }),
  row("Bold", {
    on: false,
    answering: false,
    ...{ good_for: "harder_work" },
  }),
];
const companies = (): Record<string, ModelCompanies> => ({
  Slim: { ways: [[RELAY]], maker_left_out: true },
  Plain: { ways: [[RELAY, STEADY]], drops: [STEADY] },
  Bold: { ways: [[RELAY, NEWCOMER]], adds: [NEWCOMER], cost: COSTLY },
});

let models: ReturnType<typeof rows>;
let where: Record<string, ModelCompanies>;
let extra: Extra;
let keys: object[];
let sent: { url: string; body: Record<string, unknown> }[];
let answers: (() => Response)[];
/** What a key's models are said to do, for the screens of a key. */
let choices: object;
let features: () => Response;

const json = (data: unknown, status = 200) => Response.json(data, { status });
const lines = (...all: object[]) =>
  new Response(all.map((line) => JSON.stringify(line)).join("\n"));
const refused = (...brought: object[]) =>
  json({ detail: { code: "new_companies", companies: brought } }, 409);

beforeEach(() => {
  models = rows();
  where = companies();
  extra = { state: "anywhere" };
  keys = [];
  sent = [];
  answers = [];
  features = () => json({ where_text_goes: true });
  gateway.said = [];
  gateway.respond.mockImplementation(
    async (full: string, init?: RequestInit) => {
      const [url] = full.split("?");
      if (init?.method && init.method !== "GET") {
        sent.push({ url: full, body: JSON.parse(init.body as string) });
        const answer = answers.shift();
        if (answer) return answer();
        if (url === "/api/ai-models/switch") {
          const { name, on } = sent.at(-1)!.body;
          const model = models.find((one) => one.name === name)!;
          model.on = model.answering = on === true;
          return json({
            added: on ? (where[model.name]!.adds ?? []) : [],
            gone: on ? [] : (where[model.name]!.drops ?? []),
          });
        }
        return json({});
      }
      switch (url) {
        case "/api/ai-models":
          return json(
            read(models, {
              keys: keys.length ? [{ id: "k1", state: "working" }] : [],
            }),
          );
        case "/api/features":
          return features();
        case "/api/ai-models/where-text-goes":
          return json(whereAnswer(where, extra));
        case "/api/company-model-keys":
          return json({ keys, provider_managed: false, problem: null });
        case "/api/company-model-keys/k1/choices":
          return json(choices);
        case "/api/provider-keys/catalog":
          return json({
            providers: [
              {
                id: "quillworks",
                name: "Quillworks",
                picture: null,
                letter: "Q",
                untested: false,
                passes_on: true,
                key: { starts_with: [], page: null, found: null },
              },
            ],
          });
        default:
          return json(builtIn());
      }
    },
  );
});
afterEach(() => {
  act(() => closeAIModelsLayer());
  cleanup();
  window.history.replaceState(null, "", "/");
});

function show(chinese = false) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <I18nContext.Provider
        value={{
          locale: chinese ? "zh-CN" : "en-US",
          setLocale: () => undefined,
          t: chinese ? zhCN : enUS,
        }}
      >
        <FileActionLifetimeProvider>
          <AIModelsSection />
        </FileActionLifetimeProvider>
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
}
const flip = async (name: string) =>
  fireEvent.click(await screen.findByRole("switch", { name }));
const press = async (name: string | RegExp) =>
  fireEvent.click(await screen.findByRole("button", { name }));
const dialog = () => screen.findByRole("dialog");
const close = async () =>
  fireEvent.click(
    within(await dialog()).getAllByRole("button", {
      name: enUS.aiModels.close,
    })[0]!,
  );
const rowOf = async (name: string) =>
  (await screen.findByRole("switch", { name })).closest("li")!;

describe("the list", () => {
  it("names whom a model's text goes on to, under the headings", async () => {
    extra = { state: "anywhere", included: "20 dollars a month are included." };
    show();
    expect((await rowOf("Plain")).textContent).toContain(
      "Steady Works, based in Farshore",
    );
    expect((await rowOf("Bold")).textContent).toContain(
      "Newcomer, based in the Bay",
    );
    expect((await rowOf("Slim")).textContent).not.toContain("Relayco");
    screen.getByText(
      /^All of them go through Relayco\. It is based in the Bay/,
    );
    screen.getByText("20 dollars a month are included.");
    // Not every country is known: that is nothing to be at ease about.
    expect(document.body.textContent).not.toContain("Nothing here needs doing");
    const [most, harder] = [
      enUS.chatOptions.headings.most_work,
      enUS.chatOptions.headings.harder_work,
    ].map((name) => within(screen.getByRole("list", { name })));
    expect(most!.getAllByRole("switch")).toHaveLength(2);
    expect(harder!.getAllByRole("switch")).toHaveLength(1);
  });

  it("is at ease where every country is known, and has no line where nobody goes on", async () => {
    extra = {};
    where.Plain = where.Bold = { ways: [[RELAY]] };
    show();
    await screen.findByText(/Nothing here needs doing/);
    expect(document.body.textContent).not.toContain("All of them go through");
  });

  it("shows the switch's author unless recipients take the space", async () => {
    const off = { by: "Ann", at: "2026-01-05T10:00:00Z" };
    models[1]!.on = models[2]!.on = false;
    models[1]!.switched_off = models[2]!.switched_off = off;
    where.Plain = { ways: [[RELAY]] };
    show();
    expect((await rowOf("Plain")).textContent).toContain(
      "Switched off by Ann, Jan 5, 2026",
    );
    expect((await rowOf("Bold")).textContent).not.toContain("Ann");
    await press("About Bold");
    expect((await dialog()).textContent).toContain(
      "Switched off by Ann, Jan 5, 2026.",
    );
  });

  it("has no author for `starts_off` or a deleted account", async () => {
    where.Bold = { ways: [[RELAY]] };
    models[1]!.on = false;
    models[1]!.switched_off = { by: null, at: "2026-01-05T10:00:00Z" };
    show();
    expect((await rowOf("Bold")).textContent).not.toContain("off");
    await press("About Bold");
    expect((await dialog()).textContent).toContain("It is switched off now.");
    await close();
    await press("About Plain");
    expect((await dialog()).textContent).toContain(
      "Switched off on Jan 5, 2026.",
    );
  });

  it("puts the source of a company's key behind the company", async () => {
    keys = [
      { id: "k1", provider: "quillworks", address: null, last_four: "AB12" },
    ];
    models[1]!.asked = [key("k1", "quillworks")];
    show();
    expect((await rowOf("Plain")).textContent).toContain(
      "Steady Works, based in Farshore · Your Quillworks key",
    );
  });

  it("says first that a model can't answer", async () => {
    models[1]!.answering = false;
    show();
    const { textContent } = await rowOf("Plain");
    expect(textContent).toContain("Can't answer now");
    expect(textContent).not.toContain("Steady Works");
  });

  it("without the companies says so, lets a model be switched off, and has them again", async () => {
    const whole = gateway.respond.getMockImplementation()!;
    let down = true;
    gateway.respond.mockImplementation(
      async (url: string, init?: RequestInit) =>
        down && url.includes("/where-text-goes")
          ? json({}, 503)
          : whole(url, init),
    );
    show();
    await screen.findByText(aiModelsEn.companies.missing);
    screen.getByText(aiModelsEn.companies.onlyOff);
    expect(screen.queryByRole("button", { name: "About Plain" })).toBeNull();
    const control = (name: string) =>
      screen.getByRole<HTMLButtonElement>("switch", { name });
    expect([control("Plain").disabled, control("Bold").disabled]).toEqual([
      false,
      true,
    ]);
    await flip("Plain");
    await press("Switch off");
    await waitFor(() =>
      expect(gateway.said).toEqual([
        "Plain is off. Nobody's chats go to Steady Works now.",
      ]),
    );
    down = false;
    await press(enUS.aiModels.load.retry);
    await screen.findByRole("button", { name: "About Plain" });
    expect(screen.queryByText(aiModelsEn.companies.missing)).toBeNull();
    expect(control("Bold").disabled).toBe(false);
  });
});

describe("where the server can't say whether it tells", () => {
  const whereAnswers = (answer: () => Response) => {
    const whole = gateway.respond.getMockImplementation()!;
    features = () => json({}, 503);
    gateway.respond.mockImplementation(
      async (url: string, init?: RequestInit) =>
        url.includes("/where-text-goes") ? answer() : whole(url, init),
    );
  };
  it("the page is as before where the route isn't there", async () => {
    whereAnswers(() => json({ detail: "Not Found" }, 404));
    show();
    await flip("Bold");
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toEqual({
      url: "/api/ai-models/switch",
      body: { name: "Bold", on: true },
    });
    expect(screen.queryByText(aiModelsEn.companies.missing)).toBeNull();
    expect(screen.queryByText("Who can see what")).toBeNull();
  });
  it("the page tells where the route does", async () => {
    whereAnswers(() => json(whereAnswer(where, extra)));
    show();
    await screen.findByRole("button", { name: "About Bold" });
  });
  it("the page says that it isn't known where the route fails, too", async () => {
    whereAnswers(() => json({}, 503));
    show();
    await screen.findByText(aiModelsEn.companies.missing);
    expect(
      screen.getByRole<HTMLButtonElement>("switch", { name: "Bold" }).disabled,
    ).toBe(true);
  });
});

describe("an answer that doesn't come", () => {
  it("doesn't keep the page away", async () => {
    const whole = gateway.respond.getMockImplementation()!;
    const limit = rs
      .spyOn(AbortSignal, "timeout")
      .mockReturnValue(AbortSignal.abort());
    gateway.respond.mockImplementation((url: string, init?: RequestInit) =>
      url.includes("/where-text-goes")
        ? new Promise((_, reject) => {
            if (init!.signal!.aborted) reject(new Error("Too late"));
          })
        : whole(url, init),
    );
    show();
    await screen.findByText(aiModelsEn.companies.missing);
    screen.getByRole("switch", { name: "Plain" });
    expect(limit).toHaveBeenCalledWith(8000);
    limit.mockRestore();
  });
});

describe("the details", () => {
  it("say where the text goes, what is known and what it costs, and give the focus back", async () => {
    show();
    const name = await screen.findByRole("button", { name: "About Bold" });
    expect(name.textContent).toBe("Bold");
    name.focus();
    fireEvent.click(name);
    const text = (await dialog()).textContent;
    for (const part of [
      "What people write to it goes to Relayco and Newcomer. It is switched off now.",
      "Newcomer gets the text from Relayco",
      "Relayco says no",
      "Not known. It could be any country",
      "read on February 3, 2026.",
      "A usual question costs about 7 times as much as with Slim. The included AI use runs out sooner.",
      "List prices of January 2, 2026.",
    ])
      expect(text).toContain(part);
    await close();
    await waitFor(() => expect(document.activeElement).toBe(name));
    expect(sent).toEqual([]);
  });

  it("of the default say so, and that its maker doesn't get the text", async () => {
    show();
    await press("About Slim");
    const { textContent } = await dialog();
    expect(textContent).toContain(
      "What people write to it goes to Relayco. The company that made it doesn't get it.",
    );
    expect(textContent).toContain("People get it unless they choose another.");
    expect(textContent).not.toContain("costs");
  });

  it("are there in Chinese", async () => {
    show(true);
    await press("关于 Bold");
    const { textContent } = await dialog();
    expect(textContent).toContain("它目前已关闭。");
    expect(textContent).toContain("未知，可能是任何国家");
    expect(gateway.respond.mock.calls.map(([url]) => url)).toContain(
      "/api/ai-models/where-text-goes?language=zh-CN",
    );
  });
});

describe("a switch", () => {
  it("asks before a new company gets everybody's chats", async () => {
    show();
    await flip("Bold");
    const { textContent } = await dialog();
    for (const part of [
      "Switch Bold on?",
      "Everyone's chats can then go to Newcomer, based in the Bay, even if nobody chooses this model.",
      "Newcomer gets the text from Relayco",
      "A usual question costs about 7 times",
    ])
      expect(textContent).toContain(part);
    expect(textContent).not.toContain("List prices");
    await press("Cancel");
    expect(sent).toEqual([]);
    expect(gateway.said).toEqual([]);

    await flip("Bold");
    await press("Switch on");
    await waitFor(() =>
      expect(gateway.said).toEqual([
        'Bold is on. "Who can see what" names Newcomer now.',
      ]),
    );
    expect(sent).toEqual([
      {
        url: "/api/ai-models/switch?language=en-US",
        body: { name: "Bold", on: true, companies: ["company:Newcomer"] },
      },
    ]);
  });

  it("asks again with whom the server knows of since", async () => {
    show();
    await flip("Bold");
    // The pack has changed: another company than the one in the question.
    answers = [() => refused(STEADY)];
    await press("Switch on");
    await screen.findByText(enUS.aiModels.changed);
    expect(gateway.said).toEqual([]);
    expect((await dialog()).textContent).toContain(
      "Everyone's chats can then go to Steady Works, based in Farshore, even",
    );
    await press("Switch on");
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]!.body.companies).toEqual(["company:Steady Works"]);
    await waitFor(() => expect(gateway.said).toHaveLength(1));
  });

  it("without a new company is on at once, unless the server knows of one", async () => {
    where.Bold = { ways: [[RELAY, ONWARD]] };
    show();
    answers = [() => refused(ONWARD)];
    await flip("Bold");
    expect((await dialog()).textContent).toContain(
      "Everyone's chats can then also go to other companies, and it isn't known which ones, even if",
    );
    await press("Cancel");
    await flip("Bold");
    await waitFor(() => expect(gateway.said).toHaveLength(1));
    expect(sent.map(({ body }) => body.companies)).toEqual([[], []]);
  });

  it("without an answer says so, and nothing of a model that is on", async () => {
    show();
    await flip("Bold");
    answers = [
      () => {
        throw new TypeError("No connection");
      },
    ];
    await press("Switch on");
    await screen.findByText(enUS.aiModels.acts.unanswered);
    expect(gateway.said).toEqual([]);
  });

  it("off says who gets nothing more, only where that is so", async () => {
    show();
    await flip("Plain");
    // All of it is read out as the window opens.
    const { textContent } = document.getElementById(
      (await dialog()).getAttribute("aria-describedby")!,
    )!;
    expect(textContent).toContain("4 people used it in the last 30 days.");
    expect(textContent).toContain(
      "From then on nobody's chats go to Steady Works. What it already has stays there.",
    );
    await press("Switch off");
    await waitFor(() =>
      expect(gateway.said).toEqual([
        "Plain is off. Nobody's chats go to Steady Works now.",
      ]),
    );
    cleanup();
    models = rows();
    where.Plain = { ways: [[RELAY, STEADY]] };
    show();
    await flip("Plain");
    expect((await dialog()).textContent).not.toContain("From then on");
    await press("Switch off");
    await waitFor(() =>
      expect(gateway.said[1]).toBe("Plain is off. Nobody here can use it."),
    );
  });
});

describe("another default", () => {
  const choose = async (name: string) => {
    await press(/^Default model/);
    fireEvent.click(
      await screen.findByRole("radio", { name: new RegExp(name) }),
    );
  };
  it("that costs much more asks once, with the cost", async () => {
    where.Plain!.cost = COSTLY;
    show();
    await choose("Plain");
    const { textContent } = await dialog();
    expect(textContent).toContain("Make Plain the default model?");
    expect(textContent).toContain(enUS.aiModels.pays.confirm);
    expect(textContent).toContain(
      "Everyone who has not chosen a model will use it, and so will memory, tasks and synths.",
    );
    expect(textContent).toContain("about 7 times as much as with Slim");
    await press("Make it the default");
    await waitFor(() => expect(sent).toHaveLength(1));
    // Nobody's money but the included use: that is not the company paying.
    expect(sent[0]!.body).toEqual({ name: "Plain", from: "Slim" });
  });

  it("billed to the customer confirms the cost only", async () => {
    keys = [
      { id: "k1", provider: "quillworks", address: null, last_four: "AB12" },
    ];
    models[1]!.asked = [key("k1", "quillworks")];
    where.Plain!.cost = { billed_by: "Quillworks" };
    show();
    await choose("Plain");
    const { textContent } = await dialog();
    expect(textContent).toContain("and your company pays for them.");
    expect(textContent).not.toContain("memory");
    expect(textContent).not.toContain("for each answer");
  });

  it("that costs less than that doesn't ask", async () => {
    where.Plain!.cost = { ...COSTLY, step: "half_more", times: null };
    show();
    await choose("Plain");
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("a key", () => {
  const QUILL = { ...RELAY, id: "company:Quill", name: "Quill Group" };
  const listing = {
    first: false,
    companies: [QUILL, STEADY, NEWCOMER, ONWARD],
    models: [
      ["known", [STEADY.id], []],
      ["fresh", [NEWCOMER.id], [NEWCOMER.id]],
      ["dark", [ONWARD.id], [ONWARD.id]],
    ].map(([id, runs, adds]) => ({
      id,
      name: id,
      off: false,
      offered: false,
      logo: { picture: null, letter: "M" },
      first: QUILL.id,
      runs,
      adds,
    })),
  };
  const tick = async (name: string) =>
    fireEvent.click(
      await screen.findByRole("checkbox", { name: new RegExp(name) }),
    );

  it("shows its model provider's facts, and names those that are new above the button", async () => {
    extra = { model_providers: { quillworks: { ...QUILL, passes_on: true } } };
    show();
    await press(/Your company's own keys/);
    await press("Add a key");
    await press(/Quillworks/);
    await screen.findByText("Yes, to other companies. Which ones can change");
    screen.getByText("Quill Group");
    screen.getByText(/read on February 3, 2026/);
    fireEvent.change(screen.getByLabelText("Quillworks key"), {
      target: { value: "made-up-value" },
    });
    answers = [() => json(listing)];
    await press("Check the key");
    await tick("known");
    screen.getByText("Steady Works, based in Farshore");
    screen.getByText("Newcomer, based in the Bay");
    expect(document.body.textContent).not.toContain("isn't known");
    expect(document.body.textContent).not.toContain("can then also go");
    await tick("fresh");
    screen.getByText("Everyone's chats can then also go to Newcomer.");
    await tick("dark");
    screen.getByText(
      "Everyone's chats can then also go to Newcomer and other companies that aren't known.",
    );
    await tick("dark");

    // The pack has changed: another one, which nobody was shown.
    const other = { ...NEWCOMER, id: "company:Late", name: "Latecomer" };
    const results = ["known", "fresh"].map((id) => ({ id, ok: true }));
    answers = [
      () =>
        lines(...results, {
          id: null,
          results,
          code: "new_companies",
          companies: [other],
        }),
      () => lines(...results, { id: "k9", results, added: [], gone: [] }),
    ];
    await press("Add 2 models");
    await screen.findByText(enUS.aiModels.changed);
    screen.getByText("Everyone's chats can then also go to Latecomer.");
    await press("Add 2 models");
    await waitFor(() => expect(sent).toHaveLength(3));
    expect(sent.map(({ url }) => url)).toEqual([
      "/api/company-model-keys/check?language=en-US",
      "/api/company-model-keys?language=en-US",
      "/api/company-model-keys?language=en-US",
    ]);
    expect(sent.map(({ body }) => body.companies)).toEqual([
      undefined,
      ["company:Newcomer"],
      ["company:Late"],
    ]);
  });

  it("shows only gaps for a custom address", async () => {
    show();
    await press(/Your company's own keys/);
    await press("Add a key");
    await press(/Another address/);
    expect(document.querySelector("dl")).toBeNull();
    fireEvent.change(await screen.findByLabelText("Address"), {
      target: { value: "https://models.ann.test/v1" },
    });
    const facts = document.querySelector("dl")!;
    expect(facts.parentElement!.textContent).toContain("models.ann.test");
    expect(
      [...facts.querySelectorAll("dd")].map((one) => one.textContent),
    ).toEqual(["Not known", "Not known. It could be any country", "Not known"]);
    expect(document.body.textContent).not.toContain("read on");
  });

  it("names a new company when another of its models is ticked later", async () => {
    keys = [
      {
        id: "k1",
        provider: "quillworks",
        address: null,
        last_four: "AB12",
        models: ["known"],
        version: 3,
        first: false,
      },
    ];
    choices = listing;
    show();
    await press(/Your company's own keys/);
    await press(/Quillworks key/);
    await press(/Models from this key/);
    await tick("fresh");
    screen.getByText("Everyone's chats can then also go to Newcomer.");
    answers = [
      () =>
        lines(
          { id: "fresh", ok: true },
          {
            id: "k1",
            results: [{ id: "fresh", ok: true }],
            code: "new_companies",
            companies: [STEADY],
          },
        ),
    ];
    await press("Done");
    await screen.findByText(enUS.aiModels.changed);
    screen.getByText("Everyone's chats can then also go to Steady Works.");
    expect(sent[0]).toEqual({
      url: "/api/company-model-keys/k1/models?language=en-US",
      body: {
        models: ["known", "fresh"],
        companies: ["company:Newcomer"],
        version: 3,
      },
    });
    // Another choice: whom the server named held for the one before.
    await tick("fresh");
    expect(document.body.textContent).not.toContain("can then also go");
  });

  it("that is replaced names whom its models would bring, and is sent again", async () => {
    keys = [
      {
        id: "k1",
        provider: "quillworks",
        address: null,
        last_four: "AB12",
        models: ["fresh"],
        version: 3,
        first: false,
        address_changed: true,
      },
    ];
    choices = listing;
    show();
    await press(/Your company's own keys/);
    await press(/Quillworks key/);
    await press(enUS.aiModels.company.replace);
    fireEvent.change(await screen.findByLabelText(/Quillworks key/), {
      target: { value: "made-up-value" },
    });
    // What the listing says is of the old address.
    expect(document.body.textContent).not.toContain("can then also go");
    const results = [{ id: "fresh", ok: true }];
    answers = [
      () =>
        lines(...results, {
          id: "k1",
          results,
          replaced: false,
          code: "new_companies",
          companies: [STEADY],
        }),
      () => lines(...results, { id: "k1", results, replaced: true }),
    ];
    await press(aiModelsEn.company.submit);
    await screen.findByText(enUS.aiModels.changed);
    screen.getByText("Everyone's chats can then also go to Steady Works.");
    screen.getByText(/read on January 2, 2026/);
    await press(aiModelsEn.company.submit);
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent.map(({ url, body }) => [url, body.companies])).toEqual([
      ["/api/company-model-keys/k1?language=en-US", []],
      ["/api/company-model-keys/k1?language=en-US", ["company:Steady Works"]],
    ]);
  });
});

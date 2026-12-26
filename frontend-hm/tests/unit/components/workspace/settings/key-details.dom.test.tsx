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

const gateway = rs.hoisted(() => ({
  refreshUser: rs.fn(),
  respond: rs.fn<(url: string, init: RequestInit) => Promise<Response>>(),
  users: rs.fn(async () => ({
    users: [{ id: "person-7", name: "Sam River" }],
  })),
}));
rs.mock("@/core/api/fetcher", () => ({ fetch: gateway.respond }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "reader", system_role: "admin" },
    refreshUser: gateway.refreshUser,
  }),
}));
rs.mock("@/core/people/api", () => ({ getPeople: gateway.users }));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({ providerName: "Northwind" }),
  useFeatures: () => ({ data: false }),
}));

import { AIModelsSection } from "@/components/workspace/settings/ai-models/ai-models-section";
import { closeAIModelsLayer } from "@/components/workspace/settings/ai-models/layer";
import { activeSettingsLayer } from "@/components/workspace/settings/settings-dialog-store";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { I18nContext } from "@/core/i18n/context";
import { aiModelsEn } from "@/core/i18n/locales/ai-models-en";
import { enUS } from "@/core/i18n/locales/en-US";

import { key, PROVIDER, read, row } from "../../../../fixtures/ai-models";
import { builtIn } from "../../../../fixtures/web-search";

const source = key("k1", "relayco");
const shared = row("blue", {
  display_name: "Blue",
  asked: [source, PROVIDER],
  default: true,
});
const exclusive = row("amber", {
  display_name: "Amber",
  asked: [source],
  people_last_30_days: 6,
  custom_agents: 2,
});
const modelChoices = ["blue", "amber", "green"].map((id) => ({
  id,
  name: id[0]!.toUpperCase() + id.slice(1),
  logo: { letter: "X", picture: null },
  off: false,
  offered: id === "amber",
}));
const press = async (name: string | RegExp) =>
  fireEvent.click(await screen.findByRole("button", { name }));
const sample = "fake-new-plain";
const lines = (results: unknown[], end: object = {}) =>
  new Response(
    [...results, { id: "k1", results, ...end }]
      .map((x) => JSON.stringify(x))
      .join("\n"),
  );
const pass = { id: "blue", ok: true };
const lost = { id: "amber", ok: false, code: "model" };
const base = "/api/company-model-keys/k1";

async function show(
  rows = [shared, exclusive],
  patch: object = {},
  notices: object[] = [],
) {
  const item = {
    id: "k1",
    provider: "relayco",
    address: null,
    last_four: "AB12",
    models: ["blue", "amber"],
    added_at: "2026-01-11T11:00:00Z",
    added_by_id: "person-7",
    added_by: "hidden-actor",
    first: false,
    version: 8,
    ...patch,
  };
  const calls: {
    url: string;
    method?: string;
    body: unknown;
    signal?: AbortSignal | null;
  }[] = [];
  const answers: Promise<Response>[] = [];
  const data = read(rows, { keys: [{ id: "k1", state: "working" }] });
  data.keys[0]!.people_last_30_days = 5;
  const keys = [item];
  const reads: Response[] = [];
  gateway.respond.mockImplementation(async (url, init) => {
    if (url === base + "/choices")
      return reads.shift() ?? Response.json({ models: modelChoices });
    if (url.startsWith(base)) {
      calls.push({
        url,
        method: init.method,
        body: typeof init.body === "string" ? JSON.parse(init.body) : null,
        signal: init.signal,
      });
      return (await answers.shift()) ?? Response.error();
    }
    if (url.endsWith("/ai-models")) return Response.json({ ...data, notices });
    if (url.endsWith("/web-search")) return Response.json(builtIn());
    if (url.endsWith("/company-model-keys"))
      return Response.json({ keys, provider_managed: false, problem: null });
    return Response.json({ providers: [] });
  });
  const client = new QueryClient();
  const tree = (open: boolean) => (
    <QueryClientProvider client={client}>
      <I18nContext.Provider
        value={{ t: enUS, locale: "en-US", setLocale: () => undefined }}
      >
        <FileActionLifetimeProvider>
          {open && <AIModelsSection />}
        </FileActionLifetimeProvider>
      </I18nContext.Provider>
    </QueryClientProvider>
  );
  const view = render(tree(true));
  await press(/Your company's own keys/);
  await press(/Relayco key/);
  return {
    item,
    calls,
    answers,
    keys,
    reads,
    leave: () => view.rerender(tree(false)),
  };
}

afterEach(() => {
  act(() => closeAIModelsLayer());
  cleanup();
  rs.clearAllMocks();
  window.history.replaceState(null, "", "/");
});

describe("key details", () => {
  it("looks up the current display name and reads priority across all sources", async () => {
    const { item, answers, calls } = await show();
    expect(await screen.findByText(/added by Sam River, Jan 11/)).toBeTruthy();
    expect(screen.queryByText(/hidden-actor|person-7/)).toBeNull();
    expect(
      screen.getByText(/^The models from Northwind are used first/),
    ).toBeTruthy();
    item.first = true;
    answers.push(Promise.resolve(Response.json({ id: "k1", first: true })));
    fireEvent.click(screen.getByRole("switch", { name: "Use this key first" }));
    expect(
      await screen.findByText(
        /^This key answers first for Blue, and your company pays Relayco/,
      ),
    ).toBeTruthy();
    expect(calls[0]).toMatchObject({
      url: base + "/first",
      method: "PUT",
      body: { version: 8, first: true },
    });
  });
  it("omits unavailable attribution and explains missing overlap", async () => {
    await show([exclusive, row("other")], {
      models: ["amber"],
      added_by_id: null,
      last_four: null,
    });
    expect(await screen.findByText(/added Jan 11/)).toBeTruthy();
    expect(screen.queryByText(/ends in|hidden-actor/)).toBeNull();
    expect(screen.getByText(/Northwind doesn't offer/)).toBeTruthy();
    expect(screen.queryByRole("switch")).toBeNull();
  });
  it("omits priority with only company sources", async () => {
    await show([exclusive]);
    expect(await screen.findByText("Replace key")).toBeTruthy();
    expect(screen.queryByText("Use this key first")).toBeNull();
  });
  it("groups saved models by sources and confirms impact before editing", async () => {
    const { answers, calls } = await show();
    await press("Models from this key");
    const blue = await screen.findByRole("checkbox", { name: "Blue" });
    const amber = screen.getByRole("checkbox", { name: "Amber" });
    expect(
      screen
        .getByText("Northwind already offers")
        .nextElementSibling?.nextElementSibling?.contains(blue),
    ).toBe(true);
    expect((blue as HTMLInputElement).checked).toBe(true);
    fireEvent.click(amber);
    const question = await screen.findByRole("dialog");
    expect(question.textContent).toMatch(/6 people.*2 custom agents.*Blue/);
    expect(question.textContent).not.toContain("switched on again");
    expect((amber as HTMLInputElement).checked).toBe(true);
    fireEvent.click(
      within(question).getByRole("button", { name: "Take it off" }),
    );
    await waitFor(() =>
      expect((amber as HTMLInputElement).checked).toBe(false),
    );
    fireEvent.click(screen.getByRole("checkbox", { name: "Green" }));
    answers.push(
      Promise.resolve(lines([{ id: "green", ok: false, code: "timeout" }])),
    );
    await press("Done");
    expect(
      await screen.findByText(aiModelsEn.company.failure.timeout, {
        exact: false,
      }),
    ).toBeTruthy();
    expect(calls[0]).toMatchObject({
      url: base + "/models",
      method: "PUT",
      body: { version: 8, models: ["blue", "green"] },
    });
  });
  it("requires consent for an empty selection", async () => {
    const { calls, answers } = await show(
      [
        {
          ...exclusive,
          default: true,
          people_last_30_days: 0,
          custom_agents: 0,
        },
      ],
      { models: ["amber"] },
    );
    await press("Models from this key");
    fireEvent.click(await screen.findByRole("checkbox", { name: "Amber" }));
    await press("Done");
    expect((await screen.findByRole("dialog")).textContent).toContain(
      "Nobody here can send",
    );
    expect(calls).toHaveLength(0);
    answers.push(Promise.resolve(lines([])));
    await press("Save");
    await waitFor(() =>
      expect(calls[0]?.body).toEqual({
        version: 8,
        models: [],
        last_model: true,
      }),
    );
  });
  it("retains a shared model after deselection", async () => {
    await show([{ ...shared, people_last_30_days: 1 }, exclusive]);
    await press("Models from this key");
    fireEvent.click(await screen.findByRole("checkbox", { name: "Blue" }));
    expect((await screen.findByRole("dialog")).textContent).toContain(
      "Blue remains available",
    );
  });
  it("prevents losing the default while another active model stays on this key", async () => {
    await show([{ ...shared, asked: [source] }, exclusive]);
    await press("Models from this key");
    fireEvent.click(await screen.findByRole("checkbox", { name: "Blue" }));
    expect((await screen.findByRole("dialog")).textContent).toContain(
      "Blue is the default",
    );
  });
  it("restores the latest selection after a priority change", async () => {
    const { answers, item, calls } = await show();
    await press("Models from this key");
    fireEvent.click(await screen.findByRole("checkbox", { name: "Blue" }));
    item.first = true;
    item.version++;
    answers.push(
      Promise.resolve(
        Response.json({ detail: { code: "changed" } }, { status: 409 }),
      ),
    );
    await press("Done");
    expect(await screen.findByText(enUS.aiModels.changed)).toBeTruthy();
    expect(
      (await screen.findByRole<HTMLInputElement>("checkbox", { name: "Blue" }))
        .checked,
    ).toBe(true);
    expect(calls[0]?.body).toEqual({ models: ["amber"], version: 8 });
  });
  it("recovers from a failed inventory read", async () => {
    const { reads } = await show();
    reads.push(Response.error());
    await press("Models from this key");
    await press("Try again");
    expect(await screen.findByRole("checkbox", { name: "Green" })).toBeTruthy();
  });
  it("clears discovery labels on save", async () => {
    const { answers } = await show();
    answers.push(
      Promise.resolve(
        Response.json({
          models: modelChoices,
          new: ["green"],
          since: "2026-01-12T12:00:00Z",
          reached: 3,
        }),
      ),
      Promise.resolve(lines([])),
    );
    await press("Look for new models");
    await screen.findByText("1 new: Green");
    await press("Models from this key");
    await screen.findByText("New");
    await press("Done");
    await press("Models from this key");
    await screen.findByText("Green");
    expect(screen.queryByText("New")).toBeNull();
  });
  it("links duplicate labels and aliases using source IDs, including multiple rows on the same key", async () => {
    const tagged = (id: string) => ({ ...source, model_id: id });
    await show([
      row("custom-a", {
        display_name: "Twin",
        asked: [tagged("blue"), PROVIDER],
      }),
      row("custom-b", { display_name: "Twin", asked: [tagged("amber")] }),
      row("custom-c", {
        display_name: "Other",
        asked: [tagged("amber")],
        default: true,
      }),
    ]);
    await press("Models from this key");
    fireEvent.click(await screen.findByRole("checkbox", { name: "Amber" }));
    expect((await screen.findByRole("dialog")).textContent).toMatch(
      /Other.*default/,
    );
  });
  it("keeps discovery marks for one visit", async () => {
    const { answers } = await show();
    answers.push(
      Promise.resolve(
        Response.json({
          models: modelChoices,
          new: ["green"],
          since: "2026-01-12T12:00:00Z",
          reached: 3,
        }),
      ),
    );
    await press("Look for new models");
    expect(await screen.findByText("1 new: Green")).toBeTruthy();
    await press("Models from this key");
    expect(await screen.findByText("New")).toBeTruthy();
    act(() => closeAIModelsLayer());
    await screen.findByText("Replace key");
    await press("Models from this key");
    expect(await screen.findByText("New")).toBeTruthy();
    act(() => closeAIModelsLayer());
    await screen.findByText("Replace key");
    act(() => closeAIModelsLayer());
    await press(/Relayco key/);
    await press("Models from this key");
    await screen.findByText("Green");
    expect(screen.queryByText("New")).toBeNull();
  });
  it.each([
    [null, "This key reaches 3 models."],
    ["2026-01-12T12:00:00Z", "No new models since Jan 12, 2026"],
  ])("reports discovery with previous date %s", async (since, message) => {
    const { answers } = await show();
    answers.push(
      Promise.resolve(
        Response.json({ models: modelChoices, new: [], since, reached: 3 }),
      ),
    );
    await press("Look for new models");
    expect(await screen.findByText(String(message))).toBeTruthy();
  });
});

async function replace() {
  const state = await show();
  await press("Replace key");
  fireEvent.change(await screen.findByPlaceholderText("Paste the key"), {
    target: { value: "  " + sample + " " },
  });
  return state;
}
describe("key replacement", () => {
  it.each(["models", "replace"])(
    "returns to the list on a deletion while editing %s",
    async (editor) => {
      const { answers, keys, calls } =
        editor === "replace" ? await replace() : await show();
      if (editor === "models") {
        await press("Models from this key");
        fireEvent.click(await screen.findByRole("checkbox", { name: "Green" }));
      }
      keys.length = 0;
      answers.push(
        Promise.resolve(
          Response.json({ detail: { code: "missing" } }, { status: 404 }),
        ),
      );
      await press(editor === "replace" ? "Replace" : "Done");
      expect(await screen.findByText(enUS.aiModels.changed)).toBeTruthy();
      expect(calls).toHaveLength(1);
      expect(screen.queryByPlaceholderText("Paste the key")).toBeNull();
      await waitFor(() => expect(activeSettingsLayer()).toBe("ai-models-keys"));
      act(() => closeAIModelsLayer());
      await screen.findByRole("button", { name: /Your company's own keys/ });
    },
  );
  it("displays individual results before the summary and keeps the draft on interruption", async () => {
    const { answers, calls } = await replace();
    let stream!: ReadableStreamDefaultController;
    answers.push(
      Promise.resolve(
        new Response(
          new ReadableStream({
            start(controller) {
              stream = controller;
            },
          }),
        ),
      ),
    );
    await press("Replace");
    stream.enqueue(new TextEncoder().encode(JSON.stringify(pass) + "\n"));
    await screen.findByText(/Blue: Works/);
    await press("Replace");
    expect(calls).toHaveLength(1);
    stream.close();
    expect(await screen.findByText(enUS.aiModels.acts.unanswered)).toBeTruthy();
    expect(
      screen
        .getByPlaceholderText<HTMLInputElement>("Paste the key")
        .value.trim(),
    ).toBe(sample);
  });
  it("keeps the previous value on leaving a pending decision", async () => {
    const { answers, calls, leave } = await replace();
    answers.push(
      Promise.resolve(
        lines([pass, lost], { replaced: false, lost: ["amber"] }),
      ),
    );
    await press("Replace");
    await screen.findByText("Keep the old one");
    leave();
    expect(calls).toHaveLength(1);
  });
  it("uses the provider refusal code and offers a next step", async () => {
    const { answers } = await replace();
    answers.push(
      Promise.resolve(
        Response.json(
          { detail: { code: "refused", message: sample } },
          { status: 422 },
        ),
      ),
    );
    await press("Replace");
    expect(
      await screen.findByText(aiModelsEn.company.failure.refused),
    ).toBeTruthy();
    expect(screen.getByText(aiModelsEn.company.next)).toBeTruthy();
    expect(document.body.textContent).not.toContain(sample);
  });
  it("keeps the old selection without another write", async () => {
    const { answers, calls } = await replace();
    answers.push(
      Promise.resolve(
        lines([pass, lost], { replaced: false, lost: ["amber"] }),
      ),
    );
    await press("Replace");
    expect(await screen.findByText(/Amber can't be used with it/)).toBeTruthy();
    await press("Keep the old one");
    await screen.findByText("Replace key");
    expect(calls).toHaveLength(1);
  });
  it("retests only retained entries and accepts a slow result", async () => {
    const { answers, calls } = await replace();
    answers.push(
      Promise.resolve(
        lines([pass, lost], { replaced: false, lost: ["amber"] }),
      ),
      Promise.resolve(
        lines([{ id: "blue", ok: false, code: "timeout" }], { replaced: true }),
      ),
    );
    await press("Replace");
    await press("Use the new key");
    expect(await screen.findByText("The key was replaced.")).toBeTruthy();
    expect(calls.map((c) => c.body)).toEqual([
      { version: 8, key: sample },
      { version: 8, key: sample, models: ["blue"] },
    ]);
    expect(screen.queryByPlaceholderText("Paste the key")).toBeNull();
    expect(document.body.innerHTML).not.toContain(sample);
  });
  it("says that only an administrator can, where the role was lost meanwhile", async () => {
    const { answers } = await replace();
    answers.push(Promise.resolve(lines([], { code: "not_administrator" })));
    await press("Replace");
    expect(
      await screen.findByText("Only an administrator can do this."),
    ).toBeTruthy();
    expect(gateway.refreshUser).toHaveBeenCalled();
  });
  it("keeps the draft when none works", async () => {
    const { answers } = await replace();
    answers.push(
      Promise.resolve(
        lines([{ ...lost, id: "blue" }, lost], {
          replaced: false,
          reason: "none",
        }),
      ),
    );
    await press("Replace");
    expect(await screen.findByText(/The new key was not saved/)).toBeTruthy();
    expect(
      screen
        .getByPlaceholderText<HTMLInputElement>("Paste the key")
        .value.trim(),
    ).toBe(sample);
  });
  it("reports conflicts and refreshes the version before retry", async () => {
    const { answers, item, calls } = await replace();
    item.version = 9;
    answers.push(
      Promise.resolve(
        Response.json({ detail: { code: "changed" } }, { status: 409 }),
      ),
      Promise.resolve(
        lines([pass, { id: "amber", ok: true }], { replaced: true }),
      ),
    );
    await press("Replace");
    expect(await screen.findByText(enUS.aiModels.changed)).toBeTruthy();
    await press("Replace");
    expect(await screen.findByText("The key was replaced.")).toBeTruthy();
    expect(calls[1]?.body).toEqual({ key: sample, version: 9 });
  });
  it("finishes a submitted replacement across navigation", async () => {
    const { answers, calls, leave } = await replace();
    answers.push(new Promise(() => undefined));
    await press("Replace");
    await waitFor(() => expect(calls).toHaveLength(1));
    leave();
    expect(calls[0]?.signal?.aborted).toBe(false);
  });
});
describe("key removal", () => {
  it("states impact, names the account and sends the version", async () => {
    const { answers, calls } = await show();
    await press("Remove this key…");
    const question = await screen.findByRole("dialog");
    expect(question.textContent).toMatch(
      /5 people.*Blue.*delete it in your company's Relayco account/,
    );
    answers.push(Promise.resolve(Response.json({ id: "k1" })));
    await press("Remove");
    await waitFor(() =>
      expect(calls[0]).toMatchObject({
        method: "DELETE",
        url: base + "?version=8",
      }),
    );
  });
  it("leads to default selection before deletion", async () => {
    const { calls } = await show([
      { ...shared, default: false },
      { ...exclusive, default: true },
    ]);
    await press("Remove this key…");
    await press("Default model");
    expect(calls).toHaveLength(0);
    expect(
      await screen.findByText(enUS.aiModels.defaultScreen.intro),
    ).toBeTruthy();
  });
  it("asks before taking away every active source", async () => {
    const { answers, calls } = await show(
      [
        { ...exclusive, default: true },
        { ...shared, default: false, on: false },
      ],
      { models: ["amber"] },
    );
    await press("Remove this key…");
    expect((await screen.findByRole("dialog")).textContent).toContain(
      "Nobody here can send",
    );
    answers.push(Promise.resolve(Response.json({ id: "k1" })));
    await press("Remove");
    await waitFor(() =>
      expect(calls[0]?.url).toBe(base + "?version=8&last_model=1"),
    );
  });
  it.each([
    { id: "k1", alternative: false, outage: true },
    { id: "k2", alternative: false, outage: false },
    { id: "k1", alternative: true, outage: false },
  ])(
    "checks the substitute and other possible answers %j",
    async ({ id, alternative, outage }) => {
      const blue = alternative
        ? { ...shared, asked: [PROVIDER, source, key("k2", "tallmast")] }
        : shared;
      await show([blue, exclusive], {}, [
        {
          id: "note",
          kind: "limit",
          asks: true,
          key: { kind: "provider" },
          models: ["blue"],
          meanwhile: [
            {
              model: "blue",
              through: { kind: "company", key: id, model_provider: "relayco" },
            },
          ],
        },
      ]);
      await press("Remove this key…");
      const question = await screen.findByRole("dialog");
      expect(question.textContent?.includes("nobody here gets a reply")).toBe(
        outage,
      );
      if (outage)
        expect(question.textContent).not.toContain("will still be available");
    },
  );
});

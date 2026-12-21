import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { useState } from "react";

const gateway = rs.hoisted(() => ({
  admin: true,
  branding: {
    providerName: null as string | null,
    supportURL: null as string | null,
  },
  fetch: rs.fn<(url: string, init: RequestInit) => Promise<Response>>(),
}));
rs.mock("@/core/api/fetcher", () => ({ fetch: gateway.fetch }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "one", system_role: gateway.admin ? "admin" : "user" },
  }),
}));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => gateway.branding,
}));

import {
  WebSearch,
  type SearchPage,
} from "@/components/workspace/settings/ai-models/web-search";
import { useSearchLead } from "@/components/workspace/settings/ai-models/web-search-status";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

const builtin = {
  id: "builtin",
  source: "builtin",
  state: "working",
  name: "Native",
  since: null,
  picture: null,
};
const offer = {
  id: "index",
  name: "Maple",
  picture: null,
  found: { en: "Under Billing", zh: "在账单下" },
  page: "https://maple.invalid/keys",
  web_fetch: true,
  verified: "2026-02-04",
};
const company = {
  ...offer,
  id: "company:index",
  source: "company",
  state: "working",
  last_four: "ABCD",
  since: null,
  added_by: null,
  added_at: "2026-10-02",
};
const provider = {
  ...company,
  id: "provider:index",
  source: "provider",
  state: "at_limit",
  since: "2026-11-01T02:00:00Z",
};
const data = {
  version: 8,
  rows: [builtin],
  offers: [offer],
  provider_keeps_keys: false,
  problem: null,
  after_removal: "builtin",
  chosen: "builtin",
  by: null,
  at: null,
};
const owned = {
  ...data,
  offers: [],
  rows: [builtin, company],
  chosen: company.id,
};
function answer(value: unknown, status = 200) {
  gateway.fetch.mockResolvedValueOnce(Response.json(value, { status }));
}
function Settings() {
  const [page, open] = useState<SearchPage>("search");
  return <WebSearch page={page} open={open} onTitle={() => undefined} />;
}
function Lead() {
  const { text, warning } = useSearchLead();
  return <p data-warning={warning}>{text}</p>;
}
function show(zh = false, lead = false) {
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <I18nContext.Provider
        value={{
          locale: zh ? "zh-CN" : "en-US",
          t: zh ? zhCN : enUS,
          setLocale: () => undefined,
        }}
      >
        <FileActionLifetimeProvider>
          {lead ? <Lead /> : <Settings />}
        </FileActionLifetimeProvider>
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
  return client;
}
afterEach(() => {
  cleanup();
  gateway.fetch.mockReset();
  gateway.admin = true;
  gateway.branding = { providerName: null, supportURL: null };
});
async function press(name: string | RegExp) {
  fireEvent.click(await screen.findByRole("button", { name }));
}
function sent() {
  const body = gateway.fetch.mock.calls.at(-1)?.[1].body;
  if (typeof body !== "string") throw new Error("Expected JSON");
  return JSON.parse(body) as unknown;
}

describe("Search settings", () => {
  it("offers support when both searches are silent and no other key can be added", async () => {
    answer({
      ...owned,
      rows: [
        { ...builtin, state: "not_answering" },
        { ...company, state: "not_answering" },
      ],
    });
    show();
    expect(await screen.findByText(/Nobody here can search/)).toBeTruthy();
    expect(screen.getByText("Ask your provider.")).toBeTruthy();
  });
  for (const action of [
    "add",
    "replace",
    "choose",
    "remove",
    "check",
  ] as const) {
    it("handles a long wait and interruption for " + action, async () => {
      answer(
        action === "add"
          ? data
          : action === "check"
            ? { ...owned, rows: [builtin, { ...company, state: "refused" }] }
            : owned,
      );
      show();
      let trigger: HTMLElement;
      if (action === "add" || action === "replace") {
        if (action === "add") {
          await press("Add a key");
          await press("Maple");
        } else {
          await press(/Maple key ending/);
          await press("Replace key");
        }
        fireEvent.change(screen.getByLabelText("Maple key"), {
          target: { value: "held" },
        });
        trigger = screen.getByRole("button", {
          name:
            action === "add" ? "Check and use this key" : "Save the new key",
        });
      } else if (action === "remove") {
        await press(/Maple key ending/);
        await press("Remove this key…");
        trigger = await screen.findByRole("button", {
          name: /^Remove$/,
        });
      } else if (action === "check")
        trigger = await screen.findByRole("button", { name: "Check again" });
      else
        trigger = await screen.findByRole("radio", { name: /Built-in search/ });
      let reject!: () => void;
      const wait = new Promise<Response>((_, fail) => {
        reject = () => fail(new TypeError("Offline"));
      });
      gateway.fetch.mockReturnValueOnce(wait);
      rs.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
      try {
        fireEvent.click(trigger);
        await act(async () => {
          await rs.advanceTimersByTimeAsync(3500);
        });
        expect(screen.getByText(/Still waiting/)).toBeTruthy();
      } finally {
        rs.useRealTimers();
        reject();
      }
      expect(await screen.findByRole("alert")).toBeTruthy();
      if (action === "add" || action === "replace")
        expect(screen.getByDisplayValue("held")).toBeTruthy();
    });
  }
  it("accepts absent help, and rejects credential-bearing addresses", async () => {
    answer({
      ...data,
      offers: [{ ...offer, page: "https://name@maple.invalid/keys" }],
    });
    answer({ ...data, offers: [{ ...offer, page: null, found: null }] });
    show();
    await press("Try again");
    await press("Add a key");
    await press("Maple");
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByLabelText("Maple key")).toBeTruthy();
  });
  it("the lead shows the selected service and a timed warning", async () => {
    answer({ ...data, chosen: provider.id, rows: [builtin, provider] });
    show(false, true);
    expect(
      (await screen.findByText(/Maple has reached its limit.*Since/)).dataset
        .warning,
    ).toBe("true");
  });
  it("only shows the configured support link if no new search is offered", async () => {
    gateway.branding = {
      providerName: "Keeper",
      supportURL: "https://help.invalid",
    };
    answer({
      ...data,
      rows: [{ ...builtin, state: "not_answering" }],
      offers: [],
    });
    show();
    expect(
      (
        await screen.findByRole("link", { name: "Contact Keeper" })
      ).getAttribute("href"),
    ).toBe("https://help.invalid");
    expect(screen.queryByText("Add a key")).toBeNull();
    answer({
      ...data,
      rows: [{ ...builtin, state: "not_answering" }],
      offers: [],
    });
    await press("Check again");
    expect(await screen.findByText(/still no answer/)).toBeTruthy();
  });
  it("shows the message about billing before saving a search-only key", async () => {
    answer({ ...data, offers: [{ ...offer, web_fetch: false }] });
    show();
    await press("Add a key");
    await press("Maple");
    expect(
      screen.getByText(/is sent to Maple, which bills your company/),
    ).toBeTruthy();
    expect(screen.queryByText(/addresses of the pages/)).toBeNull();
  });
  it("removes the chosen key and uses the named service instead", async () => {
    answer({ ...owned, after_removal: "Birch" });
    show();
    await press(/Maple key ending/);
    await press("Remove this key…");
    expect(screen.getByText(/goes back to Birch/)).toBeTruthy();
    answer({
      ...data,
      chosen: provider.id,
      rows: [builtin, { ...provider, name: "Birch", state: "working" }],
    });
    await press("Remove");
    expect(await screen.findByText("Key removed.")).toBeTruthy();
    expect(
      screen.getByRole<HTMLInputElement>("radio", { name: /Birch/ }).checked,
    ).toBe(true);
  });
  it("does not read or offer settings to another reader", () => {
    gateway.admin = false;
    show();
    expect(gateway.fetch).not.toHaveBeenCalled();
    expect(screen.queryByRole("radio")).toBeNull();
  });
  it("keeps a failed entry local, then saves and chooses in one step", async () => {
    answer({ ...data, offers: [{ ...offer, verified: null }] });
    const client = show();
    await press("Add a key");
    expect(screen.getByText("Not tested yet")).toBeTruthy();
    await press("Maple");
    const field = screen.getByLabelText<HTMLInputElement>("Maple key");
    expect(field.type).toBe("password");
    expect(screen.getByRole("link").getAttribute("href")).toBe(offer.page);
    expect(screen.getByText(/addresses of the pages/)).toBeTruthy();
    const key = "synthetic-unshared-value-ABCD";
    fireEvent.change(field, { target: { value: key } });
    for (const [code, line] of [
      ["key_refused", /did not accept/],
      ["slow", /too long/],
      ["not_answering", /did not answer/],
    ] as const) {
      answer({ detail: { code } }, 422);
      await press("Check and use this key");
      expect(await screen.findByText(line)).toBeTruthy();
      expect(field.value).toBe(key);
      expect(field.getAttribute("aria-invalid")).toBe("true");
      expect(field.getAttribute("aria-describedby")).toBe(
        screen.getByRole("alert").id,
      );
    }
    answer(owned);
    await press("Check and use this key");
    expect(await screen.findByText(/Maple key added/)).toBeTruthy();
    expect(
      screen.getByRole<HTMLInputElement>("radio", { name: /Maple/ }).checked,
    ).toBe(true);
    expect(sent()).toEqual({ action: "add", id: "index", version: 8, key });
    expect(JSON.stringify(client.getQueriesData({}))).not.toContain(key);
    expect(screen.queryByText("Add a key")).toBeNull();
  });
  it("allows removing a managed key but hides replacement and addition", async () => {
    answer({ ...owned, provider_keeps_keys: true });
    show();
    await press(/Maple key ending in ABCD/);
    expect(screen.queryByText("Replace key")).toBeNull();
    await press("Remove this key…");
    expect(screen.getByText(/goes back to the built-in search/)).toBeTruthy();
    answer({ detail: { code: "unavailable" } }, 503);
    await press("Remove");
    expect(
      await within(screen.getByRole("dialog")).findByRole("alert"),
    ).toBeTruthy();
    expect(sent()).toEqual({ action: "remove", id: company.id, version: 8 });
  });
  it("gets a fresh snapshot on a manual retry and posts the version with the selection", async () => {
    answer({}, 503);
    answer(owned);
    show();
    await press("Try again");
    answer({ ...owned, chosen: "builtin" });
    fireEvent.click(
      await screen.findByRole("radio", { name: /Built-in search/ }),
    );
    expect(await screen.findByText(/is used for web search now/)).toBeTruthy();
    expect(sent()).toEqual({ action: "choose", id: "builtin", version: 8 });
  });
  it("shows the fallback contact without a named provider", async () => {
    answer({ ...data, chosen: provider.id, rows: [builtin, provider] });
    show();
    expect(await screen.findByText(/Maple has reached its limit/)).toBeTruthy();
    expect(screen.getByText(/Ask your provider\./)).toBeTruthy();
    answer({
      ...data,
      chosen: provider.id,
      rows: [builtin, { ...provider, state: "working", since: null }],
    });
    await press("Check again");
    expect(await screen.findByText(/works again/)).toBeTruthy();
    expect(sent()).toEqual({ action: "check", id: provider.id, version: 8 });
  });
  it("reports the complete outage and retains the other key's remedy", async () => {
    answer({
      ...owned,
      rows: [
        { ...builtin, state: "not_answering" },
        { ...company, state: "at_limit" },
      ],
    });
    show(true);
    expect(
      await screen.findByText("内置搜索没有响应，目前这里无法搜索网页。"),
    ).toBeTruthy();
    expect(screen.getByText(/Maple.*充值/)).toBeTruthy();
  });
  it("replaces a short key without changing the selection", async () => {
    answer({
      ...owned,
      chosen: "builtin",
      rows: [builtin, { ...company, last_four: null }],
    });
    show();
    await press(/^Maple key/);
    await press("Replace key");
    fireEvent.change(screen.getByLabelText("Maple key"), {
      target: { value: "fresh" },
    });
    answer({ ...owned, chosen: "builtin" });
    await press("Save the new key");
    expect(await screen.findByText("The new key works.")).toBeTruthy();
    expect(sent()).toEqual({
      action: "replace",
      id: company.id,
      key: "fresh",
      version: 8,
    });
    expect(
      screen.getByRole<HTMLInputElement>("radio", {
        name: /Built-in search/,
      }).checked,
    ).toBe(true);
  });
});

it("updates the version after a conflict without losing input or replaying a write", async () => {
  answer(data);
  show();
  await press("Add a key");
  await press("Maple");
  const field = screen.getByLabelText<HTMLInputElement>("Maple key");
  fireEvent.change(field, { target: { value: "example" } });
  answer({ detail: { code: "stale" } }, 409);
  answer({ ...data, version: 11 });
  await press("Check and use this key");
  await screen.findByText(/Someone changed web search/);
  expect(gateway.fetch).toHaveBeenCalledTimes(3);
  expect(field.value).toBe("example");
  answer(owned);
  await press("Check and use this key");
  expect(await screen.findByText(/Maple key added/)).toBeTruthy();
  expect(sent()).toEqual({
    action: "add",
    key: "example",
    id: "index",
    version: 11,
  });
});

it("requires a fresh removal confirmation after another administrator acts", async () => {
  answer(owned);
  show();
  await press(/Maple key ending/);
  await press("Remove this key…");
  answer({ detail: { code: "stale" } }, 409);
  answer({ ...owned, version: 12, after_removal: "Birch" });
  await press("Remove");
  await screen.findByText(/Someone changed web search/);
  expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
  await press("Remove this key…");
  expect(screen.getByText(/goes back to Birch/)).toBeTruthy();
});

it("keeps a broken key available for repair but not selection", async () => {
  answer({
    ...owned,
    chosen: "builtin",
    rows: [builtin, { ...company, state: "needs_replacing" }],
  });
  show();
  const radio = await screen.findByRole<HTMLInputElement>("radio", {
    name: /Maple/,
  });
  expect(radio.disabled).toBe(true);
  await press(/Maple key ending/);
  expect(screen.getByText("Remove this key…")).toBeTruthy();
});

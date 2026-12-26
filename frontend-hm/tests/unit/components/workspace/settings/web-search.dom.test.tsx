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
  refreshUser: rs.fn(),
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
    refreshUser: gateway.refreshUser,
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
let goTo: (page: SearchPage) => void;
/** Going back in the browser takes a moment; `slowly` stands for that. */
let slowly = false;
function Settings() {
  const [page, setPage] = useState<SearchPage>("search");
  goTo = (next) => {
    if (slowly) setTimeout(() => setPage(next), 30);
    else setPage(next);
  };
  return <WebSearch page={page} open={goTo} onTitle={() => undefined} />;
}
function Lead() {
  const { text, warning } = useSearchLead();
  return <p data-warning={warning}>{text}</p>;
}
let speak: (zh: boolean) => void;
function Spoken({ first, lead }: { first: boolean; lead: boolean }) {
  const [zh, setZh] = useState(first);
  speak = setZh;
  return (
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
  );
}
function show(zh = false, lead = false) {
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <Spoken first={zh} lead={lead} />
    </QueryClientProvider>,
  );
  return client;
}
afterEach(() => {
  cleanup();
  rs.restoreAllMocks();
  gateway.fetch.mockReset();
  slowly = false;
  gateway.admin = true;
  gateway.branding = { providerName: null, supportURL: null };
});
async function press(name: string | RegExp) {
  fireEvent.click(await screen.findByRole("button", { name }));
}
function posts() {
  return gateway.fetch.mock.calls.flatMap(([, init]) =>
    typeof init.body === "string" ? [JSON.parse(init.body) as unknown] : [],
  );
}
/** The last change; a read may follow it. */
const sent = () => posts().at(-1);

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
  it("offers to replace a refused key of the company's and opens its field", async () => {
    answer({ ...owned, rows: [builtin, { ...company, state: "refused" }] });
    show();
    await press("Replace the key");
    expect(screen.getByLabelText<HTMLInputElement>("Maple key").value).toBe("");
    expect(
      screen.getByRole("button", { name: "Save the new key" }),
    ).toBeTruthy();
  });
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
  it.each([
    [
      false,
      "From Keeper",
      "Keeper manages the keys here. To use a key of your own, ask Keeper.",
    ],
    [
      true,
      "由 Keeper 提供",
      "这里的密钥由 Keeper 管理。如需使用自己的密钥，请联系 Keeper。",
    ],
  ])(
    "calmly tells that the configuration sets the search (Chinese: %s)",
    async (zh, lead, line) => {
      gateway.branding = { providerName: "Keeper", supportURL: null };
      answer({ source: "configuration" });
      show(zh);
      expect(await screen.findByText(line)).toBeTruthy();
      for (const role of ["alert", "status", "button", "radio"])
        expect(screen.queryByRole(role)).toBeNull();
      cleanup();
      answer({ source: "configuration" });
      show(zh, true);
      expect((await screen.findByText(lead)).dataset.warning).toBe("false");
    },
  );
  it("turns calm when Try again finds the search set in the configuration", async () => {
    answer({ detail: { code: "unavailable" } }, 503);
    show();
    await screen.findByText("Web search could not be checked.");
    answer({ source: "configuration" });
    await press("Try again");
    const line =
      "Your provider manages the keys here. To use a key of your own, ask your provider.";
    const told = await screen.findByText(line);
    expect(screen.queryByText("Web search could not be checked.")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
    expect(document.activeElement?.contains(told)).toBe(true);
    expect(document.activeElement).not.toBe(document.body);
  });
  it("turns calm when a change finds the search set in the configuration", async () => {
    answer(owned);
    show();
    const native = await screen.findByRole("radio", {
      name: /Built-in search/,
    });
    answer({ detail: { code: "unavailable" } }, 503);
    answer({ source: "configuration" });
    fireEvent.click(native);
    expect(await screen.findByText(/manages the keys here/)).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("radio")).toBeNull();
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
    answer({ detail: { code: "not_answering" } }, 422);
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
    for (const [code, line, invalid] of [
      ["key_refused", /did not accept/, "true"],
      ["slow", /too long/, "false"],
      ["not_answering", /did not answer/, "false"],
    ] as const) {
      answer({ detail: { code } }, 422);
      await press("Check and use this key");
      expect(await screen.findByText(line)).toBeTruthy();
      expect(field.value).toBe(key);
      expect(field.getAttribute("aria-invalid")).toBe(invalid);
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

const silent = {
  ...builtin,
  state: "not_answering",
  since: "2026-11-01T02:00:00Z",
};
const limited = {
  ...company,
  state: "at_limit",
  since: "2026-11-01T02:00:00Z",
};
const birch = { ...company, id: "company:second", name: "Birch" };
const unknown =
  "The change may have been saved. Check the setting before trying again.";
function refuse(code: string, status = 422) {
  answer({ detail: { code } }, status);
}
/** Hold the next request until the test decides how it ends. */
function hold() {
  let reply!: (value: unknown, status?: number) => void;
  let lose!: () => void;
  gateway.fetch.mockReturnValueOnce(
    new Promise((done, fail) => {
      reply = (value, status = 200) => done(Response.json(value, { status }));
      lose = () => fail(new TypeError("Offline"));
    }),
  );
  return { reply, lose };
}
const settle = () =>
  act(async () => {
    await new Promise((done) => setTimeout(done, 20));
  });
/** The texts there is room for under the button of a notice. */
const roomOf = (line: Element) =>
  [...line.parentElement!.parentElement!.children].flatMap(
    (node) => timeless(node.getAttribute("data-room") ?? "") || [],
  );
const timeless = (text: string | null) =>
  text!.replace(/\d+:\d+( [AP]M)?/g, "TIME");
const follows = (later: Element, earlier: Element) =>
  !!(earlier.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING);
async function typeKey() {
  await press("Add a key");
  await press("Maple");
  const field = screen.getByLabelText<HTMLInputElement>("Maple key");
  fireEvent.change(field, { target: { value: "example" } });
  return field;
}

describe("Choosing a search", () => {
  it("reports below the list and leaves the focus on the choice", async () => {
    answer(owned);
    show();
    const radio = await screen.findByRole("radio", { name: /Built-in search/ });
    radio.focus();
    answer({ ...owned, chosen: "builtin", version: 9 });
    fireEvent.click(radio);
    const line = await screen.findByText(/is used for web search now/);
    expect(follows(line, screen.getByRole("radiogroup"))).toBe(true);
    expect(document.activeElement).toBe(radio);
  });
  it("holds the place of a warning that the choice ends", async () => {
    answer({ ...owned, rows: [builtin, limited, birch] });
    show();
    const list = await screen.findByRole("radiogroup");
    const above = list.previousElementSibling as HTMLElement;
    expect(above.textContent).toContain("has reached its limit");
    rs.spyOn(above, "getBoundingClientRect").mockReturnValue({
      height: 212.5,
    } as DOMRect);
    answer({
      ...owned,
      chosen: birch.id,
      rows: [builtin, limited, birch],
      version: 9,
    });
    fireEvent.click(screen.getByRole("radio", { name: /Birch/ }));
    await screen.findByText("Birch is used for web search now.");
    expect(screen.queryByText(/has reached its limit/)).toBeNull();
    expect(list.previousElementSibling).toBe(above);
    expect(above.style.height).toBe("212.5px");
  });
  it("shows a warning about the new choice below the list", async () => {
    answer({ ...owned, chosen: "builtin", rows: [builtin, limited] });
    show();
    const radio = await screen.findByRole("radio", { name: /Maple/ });
    answer({ ...owned, rows: [builtin, limited], version: 9 });
    fireEvent.click(radio);
    const warning = await screen.findByText(/has reached its limit/);
    expect(follows(warning, screen.getByRole("radiogroup"))).toBe(true);
  });
  it("keeps a refused choice out of the warning about another search", async () => {
    answer({ ...owned, rows: [builtin, limited, birch] });
    show();
    const radio = await screen.findByRole("radio", { name: /Birch/ });
    const { reply } = hold();
    rs.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      fireEvent.click(radio);
      await act(async () => {
        await rs.advanceTimersByTimeAsync(3500);
      });
    } finally {
      rs.useRealTimers();
    }
    const list = screen.getByRole("radiogroup");
    expect(follows(screen.getByText(/Still waiting/), list)).toBe(true);
    expect(screen.getByRole("button", { name: "Check again" })).toBeTruthy();
    expect(screen.queryByText("Checking…")).toBeNull();
    reply({ detail: { code: "invalid" } }, 422);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(
      "Web search could not be changed. Try again.",
    );
    expect(follows(alert, list)).toBe(true);
  });
});

describe("Checking again", () => {
  for (const [code, state, line] of [
    ["key_refused", "refused", /^Checked at .*: still not accepted\.$/],
    ["at_limit", "at_limit", /^Checked at .*: still at its limit\.$/],
    ["not_answering", "not_answering", /^Checked at .*: still no answer\.$/],
    ["slow", "not_answering", /^Checked at .*: still no answer\.$/],
  ] as const) {
    it("repeats the state after the answer " + code, async () => {
      const failing = {
        ...data,
        chosen: provider.id,
        rows: [builtin, { ...provider, state }],
      };
      answer(failing);
      show();
      const button = await screen.findByRole("button", { name: "Check again" });
      refuse(code);
      answer(failing);
      const status = within(screen.getByRole("group")).getByRole("status");
      expect(status.textContent).toBe("");
      expect(screen.getByText(/^Since /)).toBe(status.parentElement);
      const room = roomOf(status);
      fireEvent.click(button);
      const told = await screen.findByText(line);
      // The answer comes right above the button, where there was room for it.
      expect(told).toBe(status);
      expect(screen.queryByText(/^Since /)).toBeNull();
      const places = [
        ...status.closest("[role=group]")!.lastElementChild!.children,
      ];
      expect(places.at(-1)!.contains(button)).toBe(true);
      expect(places.at(-2)!.contains(status)).toBe(true);
      expect(room).toContain(timeless(told.textContent));
      expect(roomOf(told)).toEqual(room);
      expect(screen.queryByRole("alert")).toBeNull();
      expect(gateway.fetch).toHaveBeenCalledTimes(3);
      expect(screen.getByRole("button", { name: "Check again" })).toBe(button);
    });
  }
  it("checks both searches when neither answers", async () => {
    const outage = { ...owned, rows: [silent, limited] };
    answer(outage);
    show();
    await screen.findByText(/Nobody here can search/);
    refuse("not_answering");
    refuse("at_limit");
    answer(outage);
    await press("Check again");
    const line = await screen.findByText(/^Checked at .*: still no answer\.$/);
    expect(roomOf(line)).toContain(timeless(line.textContent));
    // What to do about the second one stays beside it.
    expect(
      within(screen.getByRole("group")).getByText(/^Raise the limit .* Maple/),
    ).toBeTruthy();
    expect(posts()).toEqual([
      { action: "check", id: "builtin", version: 8 },
      { action: "check", id: company.id, version: 8 },
    ]);
  });
  it("says which of the two recovered, and which did not", async () => {
    answer({ ...owned, rows: [silent, limited] });
    show();
    await screen.findByText(/Nobody here can search/);
    refuse("not_answering");
    answer({ ...owned, rows: [silent, limited] });
    answer({ ...owned, rows: [silent, company] });
    await press("Check again");
    const line = await screen.findByText(/Maple works again\./);
    expect(line.textContent).toBe(
      "Built-in search · Not answering\nMaple works again.",
    );
    expect(document.activeElement).toBe(line);
  });
  it("says that one of the two checks was turned away", async () => {
    const outage = { ...owned, rows: [silent, limited] };
    answer(outage);
    show();
    await screen.findByText(/Nobody here can search/);
    refuse("not_answering");
    refuse("too_many", 429);
    answer(outage);
    await press("Check again");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Wait a minute, then try again.");
    expect(roomOf(alert)).toContain(alert.textContent);
    // Half a check is not called one.
    expect(screen.queryByText(/^Checked at/)).toBeNull();
  });
  it("tells a long wait where the answer will come", async () => {
    answer({ ...owned, rows: [builtin, limited] });
    show();
    const group = await screen.findByRole("group");
    const { reply } = hold();
    rs.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      fireEvent.click(within(group).getByRole("button"));
      await act(async () => {
        await rs.advanceTimersByTimeAsync(3500);
      });
    } finally {
      rs.useRealTimers();
    }
    const line = within(group).getByRole("status");
    expect(line.textContent).toMatch(/^Still waiting/);
    expect(roomOf(line)).toContain(line.textContent);
    reply({ detail: { code: "at_limit" } }, 422);
    answer({ ...owned, rows: [builtin, limited] });
    await screen.findByText(/still at its limit/);
    expect(line.textContent).toMatch(/still at its limit/);
  });
  it("says that a check did not finish", async () => {
    answer({ ...owned, rows: [builtin, limited] });
    show();
    await screen.findByText(/has reached its limit/);
    refuse("unavailable", 503);
    answer({ ...owned, rows: [builtin, limited] });
    await press("Check again");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(
      "The check didn't finish. Try again in a minute.",
    );
    expect(screen.getByRole("group").contains(alert)).toBe(true);
    expect(roomOf(alert)).toContain(alert.textContent);
  });
  it("says that a check of older settings did not finish", async () => {
    const failing = { ...owned, rows: [builtin, limited] };
    answer(failing);
    show();
    await screen.findByText(/has reached its limit/);
    refuse("stale", 409);
    answer({ ...failing, version: 9 });
    await press("Check again");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(
      "The check didn't finish. Try again in a minute.",
    );
    expect(roomOf(alert)).toContain(alert.textContent);
  });
  it("does not call a refused check a recovery", async () => {
    answer({ ...owned, rows: [builtin, limited] });
    show();
    await screen.findByText(/has reached its limit/);
    refuse("at_limit");
    answer(owned);
    await press("Check again");
    expect(
      await screen.findByText(/^Checked at .*: still at its limit\.$/),
    ).toBeTruthy();
    expect(screen.queryByText(/works again/)).toBeNull();
  });
  it("claims no check when an unreadable key could not be read again", async () => {
    answer({
      ...owned,
      rows: [builtin, { ...company, state: "needs_replacing" }],
    });
    show();
    await screen.findByText("Maple key needs replacing");
    answer({}, 503);
    await press("Check again");
    await screen.findByText("Web search could not be checked.");
    await settle();
    expect(screen.queryByText(/^Checked at/)).toBeNull();
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toBe(
      "The check didn't finish. Try again in a minute.",
    );
    const notice = screen.getByRole("group", { name: /needs replacing/ });
    expect(notice.contains(alert)).toBe(true);
    // It can be repeated right there.
    answer({ ...owned, version: 9 });
    fireEvent.click(within(notice).getByRole("button", { name: /Check/ }));
    // Only someone else can have given it a key that can be read.
    expect(await screen.findByText(/^This was changed a moment/)).toBeTruthy();
    expect(screen.queryByText("Web search could not be checked.")).toBeNull();
  });
  it("reports a failed read below the list, and allows a retry", async () => {
    const failing = { ...owned, rows: [builtin, limited] };
    answer(failing);
    show();
    await screen.findByText(/has reached its limit/);
    refuse("at_limit");
    answer({}, 503);
    await press("Check again");
    const problem = await screen.findByText("Web search could not be checked.");
    expect(follows(problem, screen.getByRole("radiogroup"))).toBe(true);
    answer(failing);
    await press("Try again");
    await settle();
    expect(screen.queryByText("Web search could not be checked.")).toBeNull();
    refuse("at_limit");
    answer(failing);
    await press("Check again");
    await settle();
    expect(posts()).toHaveLength(2);
  });
  it("names an unreadable key as the list does, and only reads it again", async () => {
    const broken = {
      ...owned,
      rows: [builtin, { ...company, state: "needs_replacing" }],
    };
    answer(broken);
    show();
    const notice = await screen.findByRole("group", {
      name: "Maple key needs replacing",
    });
    expect(
      within(notice).getByText(/This key can no longer be read/),
    ).toBeTruthy();
    expect(screen.queryByText(/does not accept its key/)).toBeNull();
    answer(broken);
    await press("Check again");
    expect(
      await screen.findByText(/^Checked at .*: the key still needs replacing/),
    ).toBeTruthy();
    expect(posts()).toEqual([]);
  });
});

describe("A change that is lost, late or left behind", () => {
  it("shows a save that ends after the page was left", async () => {
    answer(data);
    show();
    await typeKey();
    const { reply } = hold();
    await press("Check and use this key");
    act(() => goTo("search"));
    expect(gateway.fetch.mock.calls.at(-1)![1].signal!.aborted).toBe(false);
    await act(async () => reply({ ...owned, version: 9 }));
    const radio = await screen.findByRole<HTMLInputElement>("radio", {
      name: /Maple/,
    });
    expect(radio.checked).toBe(true);
  });
  it("reads again when a save that was left behind gets no reply", async () => {
    answer(data);
    show();
    await typeKey();
    const { lose } = hold();
    await press("Check and use this key");
    act(() => goTo("search"));
    answer({ ...owned, version: 9 });
    await act(async () => lose());
    expect(await screen.findByRole("radio", { name: /Maple/ })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });
  it("reads again after the time limit", async () => {
    answer(owned);
    show();
    const radio = await screen.findByRole<HTMLInputElement>("radio", {
      name: /Built-in search/,
    });
    const expired = new AbortController();
    const limit = rs
      .spyOn(AbortSignal, "timeout")
      .mockReturnValueOnce(expired.signal);
    gateway.fetch.mockImplementationOnce(
      (_, init) =>
        new Promise((_, fail) => {
          init.signal!.addEventListener("abort", () =>
            fail(init.signal!.reason as Error),
          );
        }),
    );
    fireEvent.click(radio);
    expect(limit).toHaveBeenCalledWith(35_000);
    answer({ ...owned, chosen: "builtin", version: 9 });
    await act(async () =>
      expired.abort(new DOMException("Expired", "TimeoutError")),
    );
    expect((await screen.findByRole("alert")).textContent).toBe(unknown);
    expect(radio.checked).toBe(true);
  });
  it("reads again after a failure of the server", async () => {
    answer(owned);
    show();
    const radio = await screen.findByRole<HTMLInputElement>("radio", {
      name: /Built-in search/,
    });
    refuse("unavailable", 503);
    answer({ ...owned, chosen: "builtin", version: 9 });
    fireEvent.click(radio);
    expect((await screen.findByRole("alert")).textContent).toBe(unknown);
    expect(radio.checked).toBe(true);
  });
  it("does not blame someone else for its own unanswered save", async () => {
    answer(data);
    show();
    await typeKey();
    refuse("unavailable", 503);
    answer({ ...owned, version: 9 });
    await press("Check and use this key");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(unknown);
    expect(document.activeElement).toBe(alert);
  });
  it("does not call its own added key someone else's change", async () => {
    answer(data);
    show();
    await typeKey();
    const alerts: (string | null)[] = [];
    const observer = new MutationObserver(() => {
      for (const alert of document.querySelectorAll("[role=alert]"))
        alerts.push(alert.textContent);
    });
    observer.observe(document.body, { childList: true, subtree: true });
    slowly = true;
    answer({ ...owned, version: 9 });
    await press("Check and use this key");
    expect(await screen.findByText(/Maple key added/)).toBeTruthy();
    observer.disconnect();
    expect(alerts).toEqual([]);
  });
  it("keeps the saved settings when an older read arrives later", async () => {
    answer(owned);
    const client = show();
    const radio = await screen.findByRole<HTMLInputElement>("radio", {
      name: /Built-in search/,
    });
    const save = hold();
    fireEvent.click(radio);
    const read = hold();
    act(() => {
      void client.refetchQueries({ queryKey: ["web-search", "one"] });
    });
    await act(async () =>
      save.reply({ ...owned, chosen: "builtin", version: 9 }),
    );
    await screen.findByText(/is used for web search now/);
    await act(async () => read.reply(owned));
    await settle();
    expect(radio.checked).toBe(true);
  });
  it("keeps the newer settings when an older save arrives later", async () => {
    answer(data);
    const client = show();
    await typeKey();
    const { reply } = hold();
    await press("Check and use this key");
    act(() => goTo("search"));
    answer({ ...data, version: 10 });
    await act(() => client.refetchQueries({ queryKey: ["web-search", "one"] }));
    answer({ ...data, version: 10 });
    await act(async () => reply({ ...owned, version: 9 }));
    await settle();
    expect(screen.queryByRole("radio", { name: /Maple/ })).toBeNull();
  });
  it("starts the read again that an older save interrupted", async () => {
    answer(data);
    const client = show();
    await typeKey();
    const { reply } = hold();
    await press("Check and use this key");
    act(() => goTo("search"));
    answer({ ...data, version: 10 });
    await act(() => client.refetchQueries({ queryKey: ["web-search", "one"] }));
    hold();
    act(() => {
      void client.refetchQueries({ queryKey: ["web-search", "one"] });
    });
    answer({ ...data, rows: [builtin, birch], version: 11 });
    await act(async () => reply({ ...owned, version: 9 }));
    expect(await screen.findByRole("radio", { name: /Birch/ })).toBeTruthy();
  });
});

describe("The list during a visit", () => {
  const cedar = { ...limited, id: "company:third", name: "Cedar" };
  const rows = [builtin, limited, birch, cedar];
  const at = (chosen: string, version: number, extra = {}) => ({
    ...owned,
    rows,
    chosen,
    version,
    ...extra,
  });
  const text = {
    maple: "Maple has reached its limit. The built-in search answers for now.",
    cedar: "Cedar has reached its limit. The built-in search answers for now.",
  };
  /** Open the page, and prove after each step that the list cannot move. */
  async function visit(first: unknown) {
    answer(first);
    show();
    const list = await screen.findByRole("radiogroup");
    const above = list.previousElementSibling as HTMLElement;
    let height = 200;
    rs.spyOn(above, "getBoundingClientRect").mockImplementation(
      () => ({ height: height++ }) as DOMRect,
    );
    return {
      list,
      above,
      still() {
        expect(list.isConnected).toBe(true);
        expect(list.previousElementSibling).toBe(above);
        expect(above.previousElementSibling).toBeNull();
        expect(above.style.height).toBe("200px");
      },
      pick(name: RegExp) {
        fireEvent.click(screen.getByRole("radio", { name }));
      },
      below: (line: string | RegExp) => follows(screen.getByText(line), list),
    };
  }
  it("keeps still when a second choice waits and is refused", async () => {
    const page = await visit(at("builtin", 8));
    answer(at(limited.id, 9));
    page.pick(/Maple/);
    await screen.findByText(text.maple);
    page.still();
    expect(page.below(text.maple)).toBe(true);
    const { reply } = hold();
    page.pick(/Birch/);
    await settle();
    page.still();
    expect(page.below(text.maple)).toBe(true);
    await act(async () => reply({ detail: { code: "invalid" } }, 422));
    await screen.findByRole("alert");
    page.still();
    expect(page.below(text.maple)).toBe(true);
  });
  it("keeps still through a conflict and a third choice", async () => {
    const page = await visit(at("builtin", 8));
    answer(at(limited.id, 9));
    page.pick(/Maple/);
    await screen.findByText(text.maple);
    refuse("stale", 409);
    answer(at(cedar.id, 10));
    page.pick(/Birch/);
    await screen.findByText(/Someone changed web search/);
    page.still();
    expect(page.below(text.cedar)).toBe(true);
    answer(at(birch.id, 11));
    page.pick(/Birch/);
    await screen.findByText("Birch is used for web search now.");
    page.still();
    answer(at(limited.id, 12));
    page.pick(/Maple/);
    await screen.findByText("Maple is used for web search now.");
    page.still();
    expect(page.below(text.maple)).toBe(true);
  });
  it("keeps still when a warning ends, returns and is checked", async () => {
    const page = await visit(at(limited.id, 8));
    refuse("at_limit");
    answer(at(limited.id, 8));
    await press("Check again");
    await screen.findByText(/^Checked at .*: still at its limit\.$/);
    page.still();
    const above = screen.getByRole("group");
    expect(page.above.contains(above)).toBe(true);
    expect(above.contains(screen.getByText(/still at its limit/))).toBe(true);
    answer(at(cedar.id, 9));
    page.pick(/Cedar/);
    await screen.findByText(text.cedar);
    page.still();
    refuse("at_limit");
    answer(at(cedar.id, 9));
    const button = screen.getByRole("button", { name: "Check again" });
    fireEvent.click(button);
    const line = await screen.findByText(/still at its limit/);
    page.still();
    expect(screen.getByRole("group").contains(line)).toBe(true);
    expect(button.isConnected).toBe(true);
    answer(at(limited.id, 10));
    page.pick(/Maple/);
    await screen.findByText(text.maple);
    page.still();
    answer(at(limited.id, 10, { rows: [builtin, company, birch, cedar] }));
    await press("Check again");
    const again = await screen.findByText("Maple works again.");
    page.still();
    expect(document.activeElement).toBe(again);
  });
  it("tells below what ended there, but starts the next visit anew", async () => {
    const page = await visit(at("builtin", 8, { rows: [builtin, limited] }));
    // The space of a result and of a warning stays when either goes.
    const [told, warned] = [1, 2].map((n) => {
      let node: Element = page.list;
      for (let i = 0; i < n; i++) node = node.nextElementSibling!;
      rs.spyOn(node, "getBoundingClientRect").mockImplementation(
        () =>
          ({
            height: Math.max(
              node.childElementCount * 50,
              parseFloat((node as HTMLElement).style.minHeight) || 0,
            ),
          }) as DOMRect,
      );
      return node as HTMLElement;
    });
    answer({ ...owned, rows: [builtin, limited], version: 9 });
    page.pick(/Maple/);
    await screen.findByText(text.maple);
    answer({ ...owned, version: 9 });
    const button = screen.getByRole("button", { name: "Check again" });
    rs.spyOn(button, "getBoundingClientRect").mockReturnValue({
      bottom: 460,
    } as DOMRect);
    fireEvent.click(button);
    const ended = await screen.findByText("Maple works again.");
    expect(ended.style.top).toBe("460px");
    page.still();
    expect(page.below("Maple works again.")).toBe(true);
    expect(told!.childElementCount).toBe(0);
    expect(told!.style.minHeight).toBe("50px");
    expect(warned!.style.minHeight).toBe("50px");
    await press(/Maple key ending/);
    await press("Replace key");
    fireEvent.change(screen.getByLabelText("Maple key"), {
      target: { value: "fresh" },
    });
    answer({ ...owned, version: 10 });
    await press("Save the new key");
    const line = await screen.findByText("The new key works.");
    const list = screen.getByRole("radiogroup");
    expect(follows(list, line)).toBe(true);
    expect((list.previousElementSibling as HTMLElement).style.height).toBe("");
  });
  it("keeps still when the language changes", async () => {
    const page = await visit(at(limited.id, 8));
    refuse("at_limit");
    answer(at(limited.id, 8));
    await press("Check again");
    await screen.findByText(/still at its limit/);
    act(() => speak(true));
    page.still();
    expect(page.above.contains(screen.getByRole("group"))).toBe(true);
  });
  it("tells where the button was that the warning ended", async () => {
    const page = await visit(at(limited.id, 8));
    answer(at(limited.id, 8, { rows: [builtin, company, birch] }));
    const button = screen.getByRole("button", { name: "Check again" });
    rs.spyOn(button, "getBoundingClientRect").mockReturnValue({
      bottom: 160,
    } as DOMRect);
    await press("Check again");
    const line = await screen.findByText("Maple works again.");
    expect(line.style.top).toBe("160px");
    page.still();
    expect(page.above.contains(line)).toBe(true);
    expect(document.activeElement).toBe(line);
  });
  it("keeps the focus when a check changes the warning", async () => {
    const outage = { rows: [silent, limited] };
    const page = await visit(at(limited.id, 8, outage));
    answer(at(limited.id, 8, outage));
    refuse("at_limit");
    answer(at(limited.id, 8));
    await press("Check again");
    const line = await screen.findByText(
      /^Built-in search works again\. Maple · At its limit$/,
    );
    page.still();
    expect(document.activeElement).toBe(line);
    expect(page.below(text.maple)).toBe(true);
  });
  it("keeps still when a change that was left behind arrives", async () => {
    answer({ ...data, rows: [builtin, limited] });
    show();
    await typeKey();
    const { reply } = hold();
    await press("Check and use this key");
    act(() => goTo("search"));
    const list = screen.getByRole("radiogroup");
    const above = list.previousElementSibling as HTMLElement;
    rs.spyOn(above, "getBoundingClientRect").mockReturnValue({
      height: 44,
    } as DOMRect);
    await act(async () => reply(at(limited.id, 9)));
    const warning = await screen.findByText(text.maple);
    expect(above.style.height).toBe("44px");
    expect(follows(warning, list)).toBe(true);
  });
});

describe("Focus after a removal that was refused", () => {
  async function removeStale(next: unknown) {
    answer(owned);
    show();
    await press(/Maple key ending/);
    await press("Remove this key…");
    refuse("stale", 409);
    const { reply } = hold();
    await press("Remove");
    await settle();
    await act(async () => reply(next));
    await screen.findByText(/Someone changed web search/);
    await settle();
  }
  it("returns to the button", async () => {
    await removeStale({ ...owned, version: 9 });
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Remove this key…" }),
    );
  });
  it("goes to the explanation when the key is gone", async () => {
    await removeStale({ ...data, version: 9 });
    expect(document.activeElement).toBe(screen.getByRole("alert"));
  });
});

it("keeps the focus while a failed read is tried again", async () => {
  answer({}, 503);
  show();
  const retry = await screen.findByRole("button", { name: "Try again" });
  retry.focus();
  const first = hold();
  fireEvent.click(retry);
  await settle();
  expect(document.activeElement).not.toBe(document.body);
  await act(async () => first.reply({ ...owned, rows: [builtin, limited] }));
  await screen.findByRole("radiogroup");
  expect(document.activeElement).not.toBe(document.body);
  refuse("at_limit");
  answer({}, 503);
  await press("Check again");
  const again = await screen.findByRole("button", { name: "Try again" });
  again.focus();
  const second = hold();
  fireEvent.click(again);
  fireEvent.click(again);
  await settle();
  expect(document.activeElement).toBe(again);
  await act(async () => second.reply(owned));
  await settle();
  expect(again.isConnected).toBe(false);
  expect(document.activeElement).not.toBe(document.body);
  expect(gateway.fetch).toHaveBeenCalledTimes(5);
});

it("leads back from a page that has nothing to show", async () => {
  answer(owned);
  show();
  await screen.findByRole("radiogroup");
  act(() => goTo("searchKey"));
  expect(screen.getByRole("alert")).toBeTruthy();
  await press("Web search");
  expect(await screen.findByRole("radiogroup")).toBeTruthy();
});

it("marks the field only for a fault of the key", async () => {
  answer(data);
  show();
  const field = await typeKey();
  for (const [code, status, line, invalid] of [
    ["key_refused", 422, /did not accept/, "true"],
    ["slow", 422, /too long/, "false"],
    ["at_limit", 422, /at its limit/, "true"],
    ["too_many", 429, /Wait a minute/, "false"],
    ["invalid_key", 422, /whole key/, "true"],
    ["not_answering", 422, /did not answer/, "false"],
  ] as const) {
    refuse(code, status);
    await press("Check and use this key");
    expect(await screen.findByText(line)).toBeTruthy();
    expect(field.getAttribute("aria-invalid")).toBe(invalid);
  }
});

describe("An old answer after a failed read", () => {
  const failing = { ...owned, rows: [builtin, limited] };
  it("goes when the read is tried again", async () => {
    answer(failing);
    show();
    await screen.findByText(/has reached its limit/);
    refuse("at_limit");
    answer({}, 503);
    await press("Check again");
    await screen.findByText(/still at its limit/);
    answer(failing);
    await press("Try again");
    await settle();
    expect(screen.queryByText(/^Checked at/)).toBeNull();
  });
  it("is not told about a search that just answered", async () => {
    const outage = { ...owned, rows: [silent, limited] };
    answer(outage);
    show();
    await screen.findByText(/Nobody here can search/);
    answer({ ...owned, rows: [builtin, limited] });
    refuse("at_limit");
    answer({}, 503);
    await press("Check again");
    await screen.findByText("Web search could not be checked.");
    await settle();
    expect(screen.queryByText(/still no answer/)).toBeNull();
    expect(
      within(screen.getByRole("group", { name: /Nobody here/ })).getByRole(
        "alert",
      ).textContent,
    ).toBe("The check didn't finish. Try again in a minute.");
  });
  it("is not told when the other of two searches just answered", async () => {
    const outage = { ...owned, rows: [silent, limited] };
    answer(outage);
    show();
    await screen.findByText(/Nobody here can search/);
    refuse("not_answering");
    answer({ ...owned, rows: [silent, company] });
    answer({}, 503);
    await press("Check again");
    await screen.findByText("Web search could not be checked.");
    await settle();
    expect(screen.queryByText(/still no answer/)).toBeNull();
    expect(
      within(screen.getByRole("group", { name: /Nobody here/ })).getByRole(
        "alert",
      ).textContent,
    ).toBe("The check didn't finish. Try again in a minute.");
  });
  it("does not take the focus from a later check", async () => {
    answer(failing);
    show();
    await screen.findByText(/has reached its limit/);
    refuse("at_limit");
    answer({}, 503);
    await press("Check again");
    answer({}, 503);
    await press("Try again");
    await settle();
    const button = screen.getByRole("button", { name: "Check again" });
    button.focus();
    refuse("at_limit");
    answer(failing);
    fireEvent.click(button);
    await settle();
    expect(screen.queryByText("Web search could not be checked.")).toBeNull();
    expect(document.activeElement).toBe(button);
  });
});

it("forgets where the button stood when the width changes during a check", async () => {
  answer({ ...owned, rows: [builtin, limited] });
  show();
  const button = await screen.findByRole("button", { name: "Check again" });
  rs.spyOn(button, "getBoundingClientRect").mockReturnValue({
    bottom: 160,
  } as DOMRect);
  const { reply } = hold();
  fireEvent.click(button);
  const width = window.innerWidth;
  try {
    window.innerWidth = width + 100;
    fireEvent(window, new Event("resize"));
    await act(async () => reply(owned));
    const line = await screen.findByText("Maple works again.");
    expect(line.style.top).toBe("");
  } finally {
    window.innerWidth = width;
  }
});

describe("What an administrator reads", () => {
  it.each([
    [
      "at_limit",
      false,
      "Maple has reached its limit. The built-in search answers for now.",
    ],
    [
      "refused",
      false,
      "Maple does not accept its key. The built-in search answers for now.",
    ],
    [
      "not_answering",
      false,
      "Maple is not answering. The built-in search answers for now.",
    ],
    ["at_limit", true, "Maple 已达到使用上限，目前由内置搜索代替。"],
    ["refused", true, "Maple 不接受其密钥，目前由内置搜索代替。"],
    ["not_answering", true, "Maple 没有响应，目前由内置搜索代替。"],
  ])(
    "warns that the chosen search is %s (Chinese: %s)",
    async (state, zh, line) => {
      answer({ ...owned, rows: [builtin, { ...company, state }] });
      show(zh);
      expect(await screen.findByRole("group", { name: line })).toBeTruthy();
    },
  );

  it.each([
    [
      false,
      "Add a key",
      "Check and use this key",
      "If the key works, every web search here uses it from then on.",
    ],
    [
      true,
      "添加密钥",
      "检查并使用此密钥",
      "如果密钥有效，此后这里的所有网页搜索都会使用它。",
    ],
  ])(
    "warns of the switch before a new key is saved (Chinese: %s)",
    async (zh, add, save, line) => {
      answer(data);
      show(zh);
      await press(add);
      await press("Maple");
      expect(screen.getByRole("button", { name: save })).toBeTruthy();
      expect(screen.getByText(line)).toBeTruthy();
    },
  );

  it.each([
    [
      false,
      /^Maple key ending/,
      "Remove this key…",
      "The key itself goes on working at Maple. If nothing else uses it, delete it in your company's Maple account.",
    ],
    [
      true,
      /^Maple/,
      "移除此密钥…",
      "该密钥在 Maple 仍然有效。如果没有其他用途，请在贵公司的 Maple 账户中将其删除。",
    ],
  ])(
    "says before a removal that the key stays good (Chinese: %s)",
    async (zh, row, remove, line) => {
      answer(owned);
      show(zh);
      await press(row);
      await press(remove);
      expect(
        within(await screen.findByRole("dialog")).getByText(line),
      ).toBeTruthy();
    },
  );

  it.each([
    [
      false,
      "Keeper manages the keys here. To use a key of your own, ask Keeper.",
      "Ask Keeper to replace this key, or remove it.",
    ],
    [
      true,
      "这里的密钥由 Keeper 管理。如需使用自己的密钥，请联系 Keeper。",
      "请让 Keeper 更换此密钥，或者移除它。",
    ],
  ])(
    "names whom to ask about a managed key (Chinese: %s)",
    async (zh, line, hint) => {
      gateway.branding = { providerName: "Keeper", supportURL: null };
      answer({
        ...owned,
        provider_keeps_keys: true,
        rows: [builtin, { ...company, state: "refused" }],
      });
      show(zh);
      expect(await screen.findByText(line)).toBeTruthy();
      expect(screen.getByText(hint)).toBeTruthy();
    },
  );

  it("names the provider beside a search it set up", async () => {
    gateway.branding = { providerName: "Keeper", supportURL: null };
    answer({
      ...data,
      chosen: provider.id,
      rows: [builtin, { ...provider, state: "working", since: null }],
    });
    show();
    const radio = await screen.findByRole("radio", { name: /Maple/ });
    expect(radio.closest("label")!.textContent).toBe("MapleFrom Keeper");
  });

  it("draws the picture an entry brings", async () => {
    const picture = "/api/ai-models/web-search/pictures/index";
    answer({
      ...owned,
      rows: [builtin, { ...company, picture }],
      offers: [{ ...offer, id: "other", name: "Birch", picture }],
    });
    show();
    const drawn = async (name: string | RegExp) =>
      (await screen.findByRole("button", { name }))
        .querySelector("img")
        ?.getAttribute("src");
    expect(await drawn(/^Maple key ending/)).toContain(picture);
    await press("Add a key");
    expect(await drawn("Birch")).toContain(picture);
  });
});

it("says that only an administrator can change a search, once the role is lost", async () => {
  answer({ ...owned, rows: [builtin, limited, birch] });
  show();
  const radio = await screen.findByRole("radio", { name: /Birch/ });
  refuse("not_administrator", 403);
  fireEvent.click(radio);
  expect((await screen.findByRole("alert")).textContent).toBe(
    "Only an administrator can do this.",
  );
  expect(gateway.refreshUser).toHaveBeenCalled();
});

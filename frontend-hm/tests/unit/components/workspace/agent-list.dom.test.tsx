import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";

const state = rs.hoisted(() => ({
  feature: {} as Record<string, unknown>,
  permissions: ["agents:read", "agents:write"],
  query: "",
  role: "user",
  push: rs.fn(),
}));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: state.push }),
  usePathname: () => "/workspace/synths",
  useSearchParams: () => new URLSearchParams(state.query),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "owner-1",
      system_role: state.role,
      permissions: state.permissions,
    },
  }),
}));
rs.mock("@/core/features", () => ({
  useAgentInstances: () => state.feature,
  useBranding: () => ({
    administrator: state.role === "admin",
    providerName: state.role === "admin" ? "Acme" : null,
    providerLabel: state.role === "admin" ? "Acme" : null,
    supportURL: state.role === "admin" ? "https://help.example.test/" : null,
  }),
  useStorage: () => null,
  useDocumentTitle: () => undefined,
}));
rs.mock("@/components/workspace/workspace-container", () => ({
  WorkspaceContainer: ({ children }: { children: React.ReactNode }) => children,
  WorkspaceHeader: () => null,
  WorkspaceBody: ({ children }: { children: React.ReactNode }) => children,
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: (id: string) => (id === "kim" ? "Kim" : id ? "Lee" : null),
  usePersonNames: (ids: string[]) => new Map(ids.map((id) => [id, "Kim"])),
}));
rs.mock("@/components/workspace/people-picker", () => ({
  PeoplePicker: () => null,
}));
rs.mock("@/core/agent-instances/synths", { spy: true });
rs.mock("@/core/agent-instances/api", { spy: true });

import { SynthList } from "@/components/workspace/instances/agent-list";
import * as api from "@/core/agent-instances/api";
import * as synths from "@/core/agent-instances/synths";
import type { SynthView } from "@/core/agent-instances/synths";
import { rememberCreation } from "@/core/agent-instances/unfinished";
import { enUS } from "@/core/i18n/locales/en-US";

import { synthView } from "../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const copy = enUS.synths;
const DATE = "Nov 2, 2026";
const id = (letter: string) => letter.repeat(32);
let mine: SynthView[] = [];
let shared: SynthView[] = [];
let unfinished: synths.UnfinishedSynth[] = [];
let counts: synths.SynthCounts;
let loaded: { mine: string; shared: string };
function show() {
  return renderSynth(<SynthList />);
}
const section = async (name: string) =>
  within(await screen.findByRole("region", { name }));
const card = (name: string) => within(screen.getByRole("link", { name }));
const newButton = () =>
  screen.getByRole<HTMLButtonElement>("button", { name: copy.list.new });
beforeEach(() => {
  localStorage.clear();
  state.query = "";
  state.role = "user";
  state.permissions = ["agents:read", "agents:write"];
  state.feature = {
    known: true,
    enabled: true,
    isLoading: false,
    execution: "ready",
    reason: null,
    synths: { allowed: 10, inUse: 3, perUser: 5, mine: 2 },
  };
  mine = [synthView({ name: "Nova" })];
  shared = [];
  unfinished = [];
  counts = { allowed: 10, in_use: 3, per_user: 5, mine: 2 };
  loaded = { mine: "2026-12-01T10:00:05Z", shared: "2026-12-01T10:00:03Z" };
  rs.mocked(synths.listSynths)
    .mockReset()
    .mockImplementation(async (filter) => ({
      instances: filter === "mine" ? mine : shared,
      synths: counts,
      unfinished: filter === "mine" ? unfinished : [],
      loaded_at: filter === "mine" ? loaded.mine : loaded.shared,
    }));
  rs.mocked(synths.markNoticesSeen).mockReset().mockResolvedValue(undefined);
  rs.mocked(synths.getNotices)
    .mockReset()
    .mockResolvedValue({ new_for_me: 0, ownerless: null });
  rs.mocked(synths.getSharing)
    .mockReset()
    .mockResolvedValue({ owner_id: "owner-1", people: [] });
  rs.mocked(synths.getCompanySynths)
    .mockReset()
    .mockResolvedValue({
      ownerless: [],
      shared: [],
      counts: { allowed: 10, in_use: 3, ownerless: 0, per_user: 5, people: [] },
    });
});
afterEach(cleanSynth);

test("lists Mine and Shared with me, and says on a card of Mine whether it is private or shared", async () => {
  mine = [
    synthView({ id: id("a"), name: "Nova", shared_count: 0 }),
    synthView({ id: id("b"), name: "Orion", sharing: "private" }),
  ];
  shared = [
    synthView({
      id: id("c"),
      name: "Vega",
      access: "shared",
      owner_id: "kim",
      shared_by: "kim",
      is_new: true,
      shared_at: "2026-11-02T10:00:00Z",
    }),
  ];
  show();
  await (await section(copy.list.mine)).findByText("Nova");
  expect(card("Nova").getByText("Shared")).toBeDefined();
  expect(card("Nova").getByText(copy.company.sharedWithNobody)).toBeDefined();
  expect(card("Orion").getByText("Private")).toBeDefined();
  await (await section(copy.list.shared)).findByText("Vega");
  expect(card("Vega").queryByText("Shared")).toBeNull();
  expect(card("Vega").getByText(copy.card.owner("Kim"))).toBeDefined();
  expect(card("Vega").getByText(copy.card.sharedBy("Kim", DATE))).toBeDefined();
  const count = screen.getByText(copy.list.allowance(2, 5));
  expect(
    card("Orion").getByText("Orion").compareDocumentPosition(count) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(screen.queryByText(copy.list.description)).toBeNull();
  expect(document.body.textContent).not.toMatch(
    /AI assistant|AI employee|supervised|Retired/,
  );
});
test.each([
  [{ owner_set_how: "hand-over", owner_set_by: "kim" }, "handedBy"],
  [{ owner_set_how: "assigned", owner_set_by: "kim" }, "assignedBy"],
  [{ owner_set_how: "changed", owner_set_by: "kim" }, "assignedBy"],
  [{ owner_set_how: "changed", owner_set_by: null }, "provider"],
  [{ owner_set_how: "created", owner_set_by: "owner-1" }, null],
  [{ owner_set_how: "upgrade", owner_set_by: null }, null],
  [{ owner_set_how: "returned", owner_set_by: null }, null],
] as const)(
  "a card of Mine says how the person became its owner: %j",
  async (how, line) => {
    mine = [
      synthView({
        ...how,
        owner_since: "2026-11-02T10:00:00Z",
        is_new: !!line,
      }),
    ];
    show();
    await screen.findByText("Nova");
    const lines = {
      handedBy: copy.card.handedBy("Kim", DATE),
      assignedBy: copy.card.assignedBy("Kim", DATE),
      provider: copy.card.assignedWithoutActor(DATE),
    };
    for (const [key, text] of Object.entries(lines))
      expect(card("Nova").queryByText(text) !== null).toBe(key === line);
    expect(card("Nova").queryByText(copy.card.new) !== null).toBe(!!line);
  },
);
test("opening the page marks as seen what its lists had loaded, once, and keeps New on this visit", async () => {
  shared = [synthView({ access: "shared", owner_id: "kim", is_new: true })];
  mine = [];
  const view = show();
  await screen.findByText(copy.card.new);
  await waitFor(() => expect(synths.markNoticesSeen).toHaveBeenCalledOnce());
  // The earlier of the two, so that a share between the two reads stays new.
  expect(rs.mocked(synths.markNoticesSeen).mock.calls[0]![0]).toBe(
    loaded.shared,
  );
  shared = [synthView({ access: "shared", owner_id: "kim", is_new: false })];
  await view.client.invalidateQueries({ queryKey: ["agent-instances"] });
  await waitFor(() => expect(synths.listSynths).toHaveBeenCalledTimes(4));
  expect(screen.getByText(copy.card.new)).toBeDefined();
  expect(synths.markNoticesSeen).toHaveBeenCalledOnce();
});
test("a fresh visit leaves an old transfer off the card", async () => {
  mine = [
    synthView({
      name: "Nova",
      owner_set_how: "hand-over",
      owner_set_by: "kim",
      owner_since: "2026-11-02T10:00:00Z",
      is_new: false,
    }),
  ];
  show();
  await screen.findByRole("link", { name: "Nova" });
  expect(card("Nova").queryByText(copy.card.handedBy("Kim", DATE))).toBeNull();
  expect(card("Nova").queryByText(copy.card.new)).toBeNull();
});

test("an administrator reads that their provider assigned a new synth", async () => {
  state.role = "admin";
  mine = [
    synthView({
      name: "Nova",
      owner_set_how: "changed",
      owner_set_by: null,
      owner_since: "2026-11-02T10:00:00Z",
      is_new: true,
    }),
  ];
  show();
  await screen.findByRole("link", { name: "Nova" });
  expect(
    card("Nova").getByText(copy.card.assignedByProvider("Acme", DATE)),
  ).toBeDefined();
});

test("owning only one shared synth offers no sharing selection", async () => {
  mine = [
    synthView({ name: "Nova" }),
    synthView({ id: id("b"), name: "Orion", sharing: "private" }),
  ];
  shared = [synthView({ id: id("c"), name: "Vega", access: "shared" })];
  show();
  await screen.findByRole("link", { name: "Vega" });
  expect(screen.queryByRole("button", { name: copy.select.start })).toBeNull();
  expect(screen.queryByRole("checkbox")).toBeNull();
});

test("selects only shared synths of the person and shares the selection", async () => {
  mine = [
    synthView({ id: id("a"), name: "Nova" }),
    synthView({ id: id("b"), name: "Orion", sharing: "private" }),
    synthView({ id: id("d"), name: "Lyra" }),
  ];
  shared = [synthView({ id: id("c"), name: "Vega", access: "shared" })];
  show();
  const trigger = await screen.findByRole("button", {
    name: copy.select.start,
  });
  expect(screen.queryByRole("checkbox")).toBeNull();
  fireEvent.click(trigger);
  fireEvent.click(await screen.findByRole("checkbox", { name: "Nova" }));
  expect(screen.queryByRole("checkbox", { name: "Orion" })).toBeNull();
  expect(screen.queryByRole("checkbox", { name: "Vega" })).toBeNull();
  fireEvent.click(screen.getByRole("checkbox", { name: "Lyra" }));
  expect(screen.getByText(copy.select.count(2))).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: copy.select.share }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog.textContent).toContain(copy.share.titleMany(2));
  await waitFor(() => expect(synths.getSharing).toHaveBeenCalledTimes(2));
  expect(rs.mocked(synths.getSharing).mock.calls.map(([id]) => id)).toEqual([
    id("a"),
    id("d"),
  ]);
});
test("explains that there is nothing yet, in both lists", async () => {
  mine = [];
  counts = { ...counts, mine: 0 };
  show();
  await screen.findByText(copy.list.description);
  await screen.findByText(copy.list.mineEmpty);
  await screen.findByText(copy.list.sharedEmpty);
});
test("explains a synth by its work where creating one begins with a job", async () => {
  mine = [];
  counts = { ...counts, mine: 0 };
  state.feature = { ...state.feature, start: true };
  show();
  await screen.findByText(
    "A synth is an AI colleague for one kind of work. It has a name, its own instructions, a memory and its own files.",
  );
  expect(screen.queryByText(copy.list.description)).toBeNull();
});
test("a list that cannot be read says so and reads again", async () => {
  rs.mocked(synths.listSynths).mockRejectedValue(new Error("private"));
  show();
  const alerts = await screen.findAllByText(copy.list.failed);
  expect(alerts).toHaveLength(1);
  expect(screen.getByRole("button", { name: copy.list.retry })).toBeDefined();
  expect(synths.markNoticesSeen).not.toHaveBeenCalled();
  expect(document.body.textContent).not.toContain("private");
});

test("everyone who may create opens the creation page, and nobody else has the button", async () => {
  const view = show();
  await screen.findByText(copy.list.allowance(2, 5));
  fireEvent.click(newButton());
  expect(state.push).toHaveBeenCalledWith("/workspace/synths/new");
  view.unmount();
  state.permissions = ["agents:read"];
  show();
  await screen.findByText(copy.list.allowance(2, 5));
  expect(screen.queryByRole("button", { name: copy.list.new })).toBeNull();
});
test.each([
  [
    "their own limit",
    { mine: 5 },
    () => copy.refusals["synth-owner-limit"].self(5, 5),
  ],
  ["more than the limit", { mine: 7 }, () => copy.list.overAllowance(7, 5)],
  [
    "a full company, owning one",
    { in_use: 10 },
    () => copy.refusals["synth-limit"].owner(10),
  ],
  [
    "a full company, owning none",
    { in_use: 10, mine: 0 },
    () => copy.refusals["synth-limit"].notOwner(10),
  ],
  [
    "a company over its number",
    { in_use: 12 },
    () => copy.company.over(12, 10),
  ],
] as const)(
  "says why nobody can create with %s",
  async (_, change, sentence) => {
    counts = { ...counts, ...change };
    show();
    await screen.findByText(sentence());
    expect(newButton().disabled).toBe(false);
    expect(newButton().getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(newButton());
    expect(screen.queryByText("Creation dialog")).toBeNull();
    expect(
      screen.queryByText(copy.refusals["synth-limit"].administrator("Acme")),
    ).toBeNull();
    expect(screen.queryByRole("link", { name: /Acme/ })).toBeNull();
  },
);
test("an administrator of a full company is also told of the owners page and the provider", async () => {
  state.role = "admin";
  state.feature.administrator = true;
  counts = { ...counts, in_use: 10 };
  show();
  await screen.findByText(copy.refusals["synth-limit"].administrator("Acme"));
  expect(screen.getByRole("link", { name: /Acme/ })).toBeDefined();
});
test("a synth that was not finished counts, and is finished or removed under its own heading", async () => {
  counts = { ...counts, mine: 5 };
  unfinished = [
    { id: id("e"), name: "Draco", created_at: "2026-11-30T00:00:00Z" },
  ];
  rememberCreation("owner-1", {
    creation_id: id("f"),
    name: "Draco",
    sharing: "private",
    brief: "",
  });
  show();
  await screen.findByText(copy.list.limitUnfinished("Draco"));
  expect(screen.getByText(enUS.agentInstances.group.unfinished)).toBeDefined();
  expect(
    screen.getByRole("button", { name: enUS.agentInstances.finishSetup }),
  ).toBeDefined();
});
test("an unfinished synth of another browser can only be removed here", async () => {
  unfinished = [
    { id: id("e"), name: "Draco", created_at: "2026-11-30T00:00:00Z" },
  ];
  show();
  await screen.findByText(enUS.agentInstances.unfinishedElsewhere("Draco"));
  expect(
    screen.queryByRole("button", { name: enUS.agentInstances.finishSetup }),
  ).toBeNull();
});
test("removing an unfinished synth uses the existing removal and reads the lists again", async () => {
  const unfinishedId = id("e");
  unfinished = [
    { id: unfinishedId, name: "Draco", created_at: "2026-11-30T00:00:00Z" },
  ];
  const remove = rs.mocked(api.removeUnfinished);
  remove.mockResolvedValue(undefined);
  show();
  fireEvent.click(
    await screen.findByRole("button", { name: enUS.agentInstances.remove }),
  );
  await waitFor(() => expect(synths.listSynths).toHaveBeenCalledTimes(4));
  expect(remove).toHaveBeenCalledExactlyOnceWith(
    unfinishedId,
    expect.any(AbortSignal),
  );
  expect(
    screen.queryByText(enUS.agentInstances.unfinished("Draco")),
  ).toBeNull();
  remove.mockRestore();
});

test("says where synths are not offered, not available or held", async () => {
  state.feature = { ...state.feature, known: false, enabled: false };
  let view = show();
  expect(screen.getByText(enUS.sidebar.synthsUnavailable)).toBeDefined();
  view.unmount();
  state.feature = {
    ...state.feature,
    known: true,
    enabled: true,
    execution: "unavailable",
    reason: "agents-none",
  };
  view = show();
  await screen.findByText(enUS.sidebar.synthsOff);
  await screen.findByRole("button", { name: copy.list.new });
  expect(newButton().disabled).toBe(false);
  expect(newButton().getAttribute("aria-disabled")).toBe("true");
  fireEvent.click(newButton());
  expect(screen.queryByText("Creation dialog")).toBeNull();
  view.unmount();
  state.feature = { ...state.feature, reason: "operator-hold" };
  show();
  await screen.findByText(copy.list.paused);
  expect(screen.queryByText(/Acme/)).toBeNull();
  expect(screen.getByText(copy.list.pausedHelpMember)).toBeDefined();
});

test("an administrator finds the owners page at the top while a synth has no owner", async () => {
  state.feature.administrator = true;
  rs.mocked(synths.getCompanySynths).mockResolvedValue({
    ownerless: [],
    shared: [],
    counts: { allowed: 10, in_use: 7, ownerless: 3, per_user: 5, people: [] },
  });
  const view = show();
  const line = await screen.findByText(copy.list.companyLink(7, 10, 3));
  expect(
    line.compareDocumentPosition(
      screen.getByRole("region", { name: copy.list.mine }),
    ) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(
    screen
      .getByRole("link", { name: copy.list.companyOpen })
      .getAttribute("href"),
  ).toBe("/workspace/synths/company");
  view.unmount();
  rs.mocked(synths.getCompanySynths).mockResolvedValue({
    ownerless: [],
    shared: [],
    counts: { allowed: 10, in_use: 7, ownerless: 0, per_user: 5, people: [] },
  });
  show();
  const below = await screen.findByText(copy.list.companyLink(7, 10, 0));
  expect(
    below.compareDocumentPosition(
      screen.getByRole("region", { name: copy.list.mine }),
    ) & Node.DOCUMENT_POSITION_PRECEDING,
  ).toBeTruthy();
});
test("nobody else is shown the company's numbers, and nothing reads them", async () => {
  show();
  await screen.findByText("Nova");
  expect(synths.getCompanySynths).not.toHaveBeenCalled();
  expect(
    screen.queryByRole("link", { name: copy.list.companyOpen }),
  ).toBeNull();
});
test("says that a deleted synth's files are still being cleared", async () => {
  state.query = "deleted=Nova&clearing=1";
  show();
  const status = screen.getByRole("status");
  expect(status.textContent).toBe(
    "Nova was deleted. Its files are still being cleared; this takes a few minutes and needs nothing from you.",
  );
  expect(document.activeElement).toBe(status);
});

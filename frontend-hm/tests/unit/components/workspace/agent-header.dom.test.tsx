import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen, waitFor } from "@testing-library/react";

const state = rs.hoisted(() => ({
  feature: {} as Record<string, unknown>,
  role: "user",
  permissions: ["agents:write", "threads:write"],
  push: rs.fn(),
}));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: state.push }),
  usePathname: () => "/workspace/instances",
  useSearchParams: () => new URLSearchParams(),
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
const features = rs.hoisted(() => ({
  useSynthTasks: () => false,
  useAgentInstances: () => state.feature,
  useStorage: () => null,
  useBranding: () => ({
    administrator: state.role === "admin",
    providerName: state.role === "admin" ? "Provider" : null,
    supportURL: null,
  }),
  useTelegram: () => ({ known: false }),
}));
rs.mock("@/core/features", () => features);
rs.mock("@/core/features/hooks", () => features);
rs.mock("@/core/features/synth-start", () => ({ useSynthStart: () => false }));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => "Kim",
  usePersonNames: (ids: string[]) =>
    new Map(
      ids.map((id) => [
        id,
        id === "owner-1" ? "You" : id === "kim" ? "Kim" : "Lee",
      ]),
    ),
}));
rs.mock("@/components/workspace/people-picker", () => ({
  PeoplePicker: () => null,
}));
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  createInstanceConversation: rs.fn(),
}));
rs.mock("@/core/agent-instances/synths", { spy: true });

import { AgentHeader } from "@/components/workspace/instances/agent-header";
import { PeopleSection } from "@/components/workspace/instances/people-section";
import * as api from "@/core/agent-instances/api";
import * as synths from "@/core/agent-instances/synths";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { enUS, synthSettingsEnUS } from "@/core/i18n/locales/en-US";

import { synthDetail } from "../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const copy = enUS.synths;
const DATE = "Nov 2, 2026";
const header = (
  overrides: Partial<SynthDetail> = {},
  lifecyclePending = false,
) => (
  <AgentHeader
    instance={synthDetail({ name: "Nova", ...overrides })}
    lifecyclePending={lifecyclePending}
  />
);
const show = (...args: Parameters<typeof header>) =>
  renderSynth(header(...args));
const start = () =>
  screen.getByRole<HTMLButtonElement>("button", { name: "New conversation" });
beforeEach(() => {
  state.role = "user";
  state.permissions = ["agents:write", "threads:write"];
  state.feature = {
    known: true,
    enabled: true,
    execution: "ready",
    reason: null,
  };
  state.push.mockReset();
  rs.mocked(api.createInstanceConversation)
    .mockReset()
    .mockResolvedValue({ thread_id: "new" });
  rs.mocked(synths.getSharing)
    .mockReset()
    .mockResolvedValue({ owner_id: "owner-1", people: [] });
});
afterEach(cleanSynth);

test("shows whose synth it is, how it is shared, its state and no access level", () => {
  show();
  expect(screen.getByRole("heading", { name: "Nova" })).toBeDefined();
  expect(screen.getByText(copy.sharing.shared)).toBeDefined();
  expect(screen.getByText(/You own this synth/)).toBeDefined();
  expect(
    screen
      .getByRole("link", { name: copy.card.sharedWith(2) })
      .getAttribute("href"),
  ).toContain("tab=settings&section=people");
  expect(screen.queryByText(/Idle.*not used yet/)).toBeNull();
  expect(document.body.textContent).not.toMatch(
    /Can chat|Can see|Can manage|supervised|AI assistant|AI employee|Your access/,
  );
});
test.each([
  ["the owner", {}, () => copy.memoryNoticeForOwner("Nova")],
  [
    "a person it is shared with",
    { access: "shared", owner_id: "kim" },
    () => copy.memoryNotice("Nova", "Kim"),
  ],
  [
    "a synth without an owner",
    { access: "shared", owner_id: null },
    () => copy.memoryNoticeOwnerless("Nova"),
  ],
] as const)(
  "a shared synth says what it remembers to %s, whoever it is shared with",
  (_, overrides, notice) => {
    for (const shared_count of [0, 1, 0]) {
      const view = show({ ...overrides, shared_count });
      expect(screen.getByText(notice())).toBeDefined();
      expect(screen.queryByText(copy.privateNotice("Nova"))).toBeNull();
      view.unmount();
    }
  },
);
test("a private synth says only that it stays its owner's", () => {
  show({ sharing: "private", shared_count: 0 });
  expect(screen.getByText(copy.privateNotice("Nova"))).toBeDefined();
  expect(screen.getByText(copy.sharing.private)).toBeDefined();
  expect(document.body.textContent).not.toContain("remembers");
  expect(screen.queryByRole("button", { name: copy.select.share })).toBeNull();
  expect(screen.queryByText(copy.company.sharedWithNobody)).toBeNull();
});
test("the owner of a shared synth shares it from the header, also while nobody was added", async () => {
  show({ shared_count: 0 });
  expect(screen.getByText(copy.company.sharedWithNobody)).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: copy.select.share }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog.textContent).toContain(copy.share.titleOne("Nova"));
});
const copyButton = () =>
  screen.queryByRole("button", { name: "Make a shared copy" });
const withStart = (synths = { allowed: 9, inUse: 2, perUser: 5, mine: 1 }) => {
  state.feature = { ...state.feature, start: true, synths };
};
test("the owner of a private synth goes from its header to the page for a shared copy", () => {
  withStart();
  show({ sharing: "private" });
  expect(screen.queryByRole("button", { name: "Share" })).toBeNull();
  fireEvent.click(copyButton()!);
  expect(state.push).toHaveBeenCalledWith(
    `/workspace/synths/copy?instance=${"a".repeat(32)}`,
  );
});
test("without a free place the header says why and stays", () => {
  withStart({ allowed: 9, inUse: 7, perUser: 5, mine: 5 });
  const view = show({ sharing: "private" });
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.click(copyButton()!);
  const reason = screen.getByRole("alert");
  expect(reason.textContent).toBe(
    copy.refusals["synth-owner-limit"].self(5, 5),
  );
  expect(copyButton()!.getAttribute("aria-describedby")).toBe(reason.id);
  expect(state.push).not.toHaveBeenCalled();
  // A place that becomes free takes the reason away again.
  withStart();
  view.show(header({ sharing: "private" }));
  expect(screen.queryByRole("alert")).toBeNull();
});
test("while synths are held no copy is begun, and the block says why", () => {
  withStart();
  state.feature = {
    ...state.feature,
    execution: "unavailable",
    reason: "operator-hold",
  };
  show({ sharing: "private" });
  expect(copyButton()!.getAttribute("aria-disabled")).toBe("true");
  fireEvent.click(copyButton()!);
  expect(state.push).not.toHaveBeenCalled();
});
test.each([
  ["this release has no copies", { sharing: "private" }, false, false],
  ["it is shared already", { sharing: "shared" }, true, false],
  [
    "it is somebody else's",
    { sharing: "private", access: "shared" },
    true,
    false,
  ],
  ["it is being changed or deleted", { sharing: "private" }, true, true],
  [
    "it is not finished",
    { sharing: "private", status: "provisioning" },
    true,
    false,
  ],
] as const)("no copy is offered when %s", (_case, synth, open, pending) => {
  if (open) withStart();
  show(synth, pending);
  expect(copyButton()).toBeNull();
});
test("no copy is offered to a person who may create nothing", () => {
  withStart();
  state.permissions = ["threads:write"];
  show({ sharing: "private" });
  expect(copyButton()).toBeNull();
});
test("nobody else is offered sharing", () => {
  show({ access: "shared", owner_id: "kim" });
  expect(screen.queryByRole("button", { name: copy.select.share })).toBeNull();
  expect(screen.getByText(new RegExp(copy.card.owner("Kim")))).toBeDefined();
});
test.each([
  [
    { owner_set_how: "hand-over", owner_set_by: "kim", owner_id: "lee" },
    copy.header.handedOver("Kim", "Nova", "Lee", DATE),
  ],
  [
    { owner_set_how: "assigned", owner_set_by: "kim", owner_id: "lee" },
    copy.header.ownerSet("Kim", "Lee", DATE),
  ],
  [
    { owner_set_how: "changed", owner_set_by: null, owner_id: "lee" },
    copy.header.ownerSetWithoutActor("Lee", DATE),
  ],
  [
    { owner_set_how: "assigned", owner_set_by: "kim", owner_id: "kim" },
    copy.header.ownerSetSelf("Kim", DATE),
  ],
] as const)(
  "says who set the owner and when in Shared with: %j",
  (how, line) => {
    const detail = synthDetail({
      ...how,
      name: "Nova",
      access: "shared",
      owner_since: "2026-11-02T10:00:00Z",
    });
    const view = renderSynth(<AgentHeader instance={detail} />);
    expect(screen.queryByText(line)).toBeNull();
    view.show(<PeopleSection instance={detail} changed={rs.fn()} />);
    expect(screen.getByText(line)).toBeDefined();
  },
);
test.each(["created", "upgrade", "returned"] as const)(
  "says nothing about the owner after %s",
  async (owner_set_how) => {
    const detail = synthDetail({
      name: "Nova",
      owner_set_how,
      owner_set_by: null,
    });
    renderSynth(<PeopleSection instance={detail} changed={rs.fn()} />);
    await screen.findByText(synthSettingsEnUS.unshared("Nova"));
    expect(document.body.textContent).not.toMatch(/handed|made .* the owner/);
  },
);
test("a synth without an owner says since when, and stays usable", () => {
  show({
    access: "shared",
    owner_id: null,
    ownerless_since: "2026-11-02T10:00:00Z",
  });
  expect(screen.getByText(copy.ownerless.title("Nova", DATE))).toBeDefined();
  expect(document.querySelectorAll("[role=status]")[0]?.textContent).toContain(
    copy.ownerless.detail,
  );
  expect(start().disabled).toBe(false);
});
test.each([
  ["the owner", {}, copy.page.pausedOwnerHelp],
  [
    "anyone else",
    { access: "shared", owner_id: "kim" },
    copy.page.pausedReaderHelp("Kim"),
  ],
  [
    "anyone, without an owner",
    { access: "shared", owner_id: null },
    copy.page.pausedNoticeOtherOwnerless("Nova"),
  ],
] as const)(
  "a paused synth says what can be done to %s",
  (_, overrides, text) => {
    show({ ...overrides, status: "suspended" });
    expect(screen.getByText(text)).toBeDefined();
    expect(start().getAttribute("aria-disabled")).toBe("true");
    expect(start().disabled).toBe(false);
  },
);
test.each([
  { status: "provisioning", pending: false, expected: "Not finished" },
  { status: "suspended", pending: true, expected: "Change in progress" },
  { status: "suspended", pending: false, expected: "Paused" },
] as const)("shows $expected for $status / $pending", (row) => {
  show({ status: row.status }, row.pending);
  expect(screen.getByText(row.expected)).toBeDefined();
});
test.each(["starting", "absent"] as const)(
  "workspace %s does not disable a new conversation",
  async (workspace) => {
    show({ home: { state: "available", workspace } });
    fireEvent.click(start());
    await waitFor(() =>
      expect(state.push).toHaveBeenCalledWith("/workspace/chats/new"),
    );
  },
);
test.each([
  ["admin", "Synths are paused by Provider."],
  ["user", "Synths are paused."],
])(
  "deployment holds take priority over local verification for %s",
  (role, message) => {
    state.role = role;
    state.feature.execution = "unavailable";
    state.feature.reason = "operator-hold";
    show({
      execution: { execution: "unavailable", reason: "space-unverified" },
      home: { state: "busy", workspace: "absent" },
    });
    expect(screen.getByText("Cannot work right now")).toBeDefined();
    expect(screen.getAllByText(message).length).toBeGreaterThan(0);
    expect(screen.queryByText(/files did not pass/)).toBeNull();
    expect(start().getAttribute("aria-disabled")).toBe("true");
    expect(start().disabled).toBe(false);
  },
);
test("shows that it is working without saying for whom", () => {
  show({ working: true });
  expect(screen.getByText("Working now")).toBeDefined();
});
test("keeps the same conversation identity for an unanswered retry", async () => {
  rs.mocked(api.createInstanceConversation).mockRejectedValueOnce(
    new TypeError("offline"),
  );
  show();
  fireEvent.click(start());
  await screen.findByRole("alert");
  fireEvent.click(start());
  await waitFor(() => expect(state.push).toHaveBeenCalled());
  const calls = rs.mocked(api.createInstanceConversation).mock.calls;
  expect(calls[0]![1]).toBe(calls[1]![1]);
});
test("a change of access retires a held start without leaving a still-permitted reader busy", async () => {
  let resolve!: (value: { thread_id: string }) => void;
  rs.mocked(api.createInstanceConversation).mockImplementationOnce(
    () =>
      new Promise((done) => {
        resolve = done;
      }),
  );
  const view = show();
  fireEvent.click(start());
  await waitFor(() =>
    expect(api.createInstanceConversation).toHaveBeenCalled(),
  );
  view.show(header({ access: "shared", owner_id: "kim" }));
  resolve({ thread_id: "old" });
  await new Promise((done) => setTimeout(done, 10));
  expect(state.push).not.toHaveBeenCalled();
  expect(start().disabled).toBe(false);
  fireEvent.click(start());
  await waitFor(() =>
    expect(state.push).toHaveBeenCalledWith("/workspace/chats/new"),
  );
});
test("a refused new conversation displays its execution reason and keeps diagnostics private", async () => {
  rs.mocked(api.createInstanceConversation).mockRejectedValue(
    new api.InstanceApiError(
      409,
      "private diagnostic",
      "execution-unavailable",
      "operator-hold",
    ),
  );
  show();
  fireEvent.click(start());
  await screen.findByText("Synths are paused.");
  expect(screen.queryByText("private diagnostic")).toBeNull();
});

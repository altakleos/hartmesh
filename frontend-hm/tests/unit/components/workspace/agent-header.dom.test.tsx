import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen, waitFor } from "@testing-library/react";

const state = rs.hoisted(() => ({
  feature: {} as Record<string, unknown>,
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
      system_role: "user",
      permissions: ["agents:write", "threads:write"],
    },
  }),
}));
const features = rs.hoisted(() => ({
  useAgentInstances: () => state.feature,
  useStorage: () => null,
  useBranding: () => ({ providerName: "Provider", supportURL: null }),
  useTelegram: () => ({ known: false }),
}));
rs.mock("@/core/features", () => features);
rs.mock("@/core/features/hooks", () => features);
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
import * as api from "@/core/agent-instances/api";
import * as synths from "@/core/agent-instances/synths";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { enUS } from "@/core/i18n/locales/en-US";

import { synthDetail } from "../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const copy = enUS.synths;
const DATE = "Nov 2, 2026";
const header = (
  overrides: Partial<SynthDetail> = {},
  lifecyclePending = false,
  brief?: string,
) => (
  <AgentHeader
    instance={synthDetail({ name: "Nova", ...overrides })}
    lifecyclePending={lifecyclePending}
    brief={brief}
  />
);
const show = (...args: Parameters<typeof header>) =>
  renderSynth(header(...args));
const start = () =>
  screen.getByRole<HTMLButtonElement>("button", { name: "New conversation" });
beforeEach(() => {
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
  expect(screen.getByText(/You own Nova/)).toBeDefined();
  expect(
    screen
      .getByRole("link", { name: copy.card.sharedWith(2) })
      .getAttribute("href"),
  ).toContain("tab=settings&section=people");
  expect(screen.getByText(/Idle.*not used yet/)).toBeDefined();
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
  "a shared synth says what it remembers to %s, whoever it is shared with and whatever its brief says",
  (_, overrides, notice) => {
    for (const shared_count of [0, 1, 0])
      for (const brief of ["", "Keep everything to yourself."]) {
        const view = show({ ...overrides, shared_count }, false, brief);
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
    copy.header.ownerSet(copy.header.provider, "Lee", DATE),
  ],
  [
    { owner_set_how: "assigned", owner_set_by: "kim", owner_id: "kim" },
    copy.header.ownerSetSelf("Kim", DATE),
  ],
] as const)("says who set the owner and when: %j", (how, line) => {
  show({ ...how, access: "shared", owner_since: "2026-11-02T10:00:00Z" });
  expect(screen.getByText(line)).toBeDefined();
});
test.each(["created", "upgrade", "returned"] as const)(
  "says nothing about the owner after %s",
  (owner_set_how) => {
    show({ owner_set_how, owner_set_by: null });
    expect(document.body.textContent).not.toMatch(/handed|made .* the owner/);
  },
);
test("a synth without an owner says since when, and stays usable", () => {
  show({
    access: "shared",
    owner_id: null,
    ownerless_since: "2026-11-02T10:00:00Z",
  });
  expect(screen.getByText(copy.ownerless.notice("Nova", DATE))).toBeDefined();
  expect(start().disabled).toBe(false);
});
test.each([
  ["the owner", {}, copy.page.pausedNotice("Nova")],
  [
    "anyone else",
    { access: "shared", owner_id: "kim" },
    copy.page.pausedNoticeOther("Nova", "Kim"),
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
    expect(start().disabled).toBe(true);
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
test("the brief is readable, and only its owner is led to where it changes", () => {
  const view = show({}, false, "Read the reports.");
  expect(screen.getByText("Read the reports.")).toBeDefined();
  expect(screen.getByRole("link", { name: copy.page.editBrief })).toBeDefined();
  view.unmount();
  show({ access: "shared", owner_id: "kim" }, false, "Read the reports.");
  expect(screen.getByText("Read the reports.")).toBeDefined();
  expect(screen.queryByRole("link", { name: copy.page.editBrief })).toBeNull();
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
test("deployment holds take priority over local verification and busy files", () => {
  state.feature.execution = "unavailable";
  state.feature.reason = "operator-hold";
  show({
    execution: { execution: "unavailable", reason: "space-unverified" },
    home: { state: "busy", workspace: "absent" },
  });
  expect(screen.getByText("Cannot work right now")).toBeDefined();
  expect(
    screen.getAllByText("Synths are paused by Provider.").length,
  ).toBeGreaterThan(0);
  expect(screen.queryByText(/files did not pass/)).toBeNull();
  expect(start().disabled).toBe(true);
});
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
  await screen.findByText("Synths are paused by Provider.");
  expect(screen.queryByText("private diagnostic")).toBeNull();
});

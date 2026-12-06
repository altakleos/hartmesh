import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const state = rs.hoisted(() => ({ user: "alice" }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: state.user,
      system_role: "user",
      permissions: ["agents:read", "agents:write", "runs:cancel"],
    },
  }),
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: (id: string) => (id ? "Kim" : null),
  PersonName: () => "Kim",
}));
rs.mock("@/components/workspace/instances/area-files", () => ({
  AreaFiles: ({ area }: { area: { kind: string; work?: string } }) => (
    <p>{`Files of ${area.kind} ${area.work}`}</p>
  ),
}));
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  listWork: rs.fn(),
  getWork: rs.fn(),
  workHistory: rs.fn(),
  delegateWork: rs.fn(),
  commandWork: rs.fn(),
  activateWork: rs.fn(),
}));
rs.mock("@/core/file-areas/workspace-folder", { spy: true });
import { WorkPanel } from "@/components/workspace/instances/work-panel";
import * as api from "@/core/agent-instances/api";
import { pausedRefusal } from "@/core/agent-instances/refusals";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { readWorkspaceFolder } from "@/core/file-areas/workspace-folder";
import { enUS } from "@/core/i18n/locales/en-US";

import { workInstance, workRecord } from "../../../fixtures/agent-work";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const copy = enUS.agentWork;
const instance = workInstance({ name: "Nova", owner_id: "alice" });
const shared = { access: "shared", owner_id: "kim" } as const;
const ROW = "Review the guide · Open · Normal";
function record(overrides: Partial<api.WorkRecord> = {}): api.WorkRecord {
  return {
    ...workRecord(),
    creator_id: "alice",
    success_criteria: "Explain the gaps",
    assignment_revision: 1,
    revision: 1,
    attempt: null,
    ...overrides,
  };
}
type Attempt = NonNullable<api.WorkRecord["attempt"]>;
const attempt = (overrides: Partial<Attempt> = {}): Attempt => ({
  id: "e".repeat(32),
  status: "uncertain",
  instance_generation: 1,
  ...overrides,
});
function panel(
  overrides: Partial<SynthDetail> = {},
  operations: api.LifecycleOperation[] = [],
  canWrite = true,
) {
  return (
    <WorkPanel
      instance={{ ...instance, ...overrides }}
      policy={{ review_required: true }}
      canRead
      canActivate={canWrite}
      canStop={canWrite}
      lifecycleOperations={operations}
      canWrite={canWrite}
      lifecyclePending={false}
    />
  );
}
const show = (...args: Parameters<typeof panel>) => renderSynth(panel(...args));
const open = async (name = ROW) =>
  fireEvent.click(await screen.findByRole("button", { name }));
const press = async (name: string) =>
  fireEvent.click(await screen.findByRole("button", { name }));
function current(value: api.WorkRecord) {
  rs.mocked(api.listWork).mockResolvedValue({ work: [value] });
  rs.mocked(api.getWork).mockResolvedValue(value);
}
beforeEach(() => {
  rs.mocked(readWorkspaceFolder)
    .mockReset()
    .mockResolvedValue({ files: [], count: 0, truncated: false });
  state.user = "alice";
  rs.mocked(api.listWork).mockReset().mockResolvedValue({ work: [] });
  rs.mocked(api.getWork)
    .mockReset()
    .mockImplementation(async () => record());
  rs.mocked(api.workHistory).mockReset().mockResolvedValue({ events: [] });
  rs.mocked(api.delegateWork).mockReset().mockResolvedValue(record());
  rs.mocked(api.commandWork).mockReset().mockResolvedValue(record());
  rs.mocked(api.activateWork).mockReset().mockResolvedValue(record());
});
afterEach(cleanSynth);

it("a person it is shared with gives and starts assignments, and decides nothing", async () => {
  current(record());
  show(shared);
  await open();
  await screen.findByRole("button", { name: "Work on this" });
  expect(screen.getByRole("button", { name: "Add assignment" })).toBeTruthy();
  for (const name of [copy.edit, copy.cancel])
    expect(screen.queryByRole("button", { name })).toBeNull();
  expect(screen.queryByLabelText(copy.priority)).toBeNull();
  expect(screen.queryByLabelText(copy.note)).toBeNull();
  await press("Work on this");
  await waitFor(() => expect(api.activateWork).toHaveBeenCalledTimes(1));
});
it.each([
  "A follow-up assignment was created and has not been started: " +
    "f".repeat(32),
  "The last work on this was interrupted. Check what it changed before you press Resume.",
])("shows the server's next action: %s", async (next_action) => {
  current(record({ next_action }));
  show();
  await open();
  expect(await screen.findByText("Next action: " + next_action)).toBeTruthy();
});

it("only the owner decides, accepts, reopens and asks for changes", async () => {
  const submitted = record({
    status: "submitted",
    review_state: "pending",
    outcome: {
      id: "e".repeat(32),
      statement: "Review completed",
      evidence_revision: 1,
      sources: [],
    },
  });
  const blocked = record({
    status: "blocked",
    blocker: {
      id: "e".repeat(32),
      revision: 1,
      kind: "decision",
      question: "Which guide?",
    },
  });
  for (const [value, row, names] of [
    [
      submitted,
      "Review the guide · Ready for review · Normal",
      [copy.accept, copy.changes_requested],
    ],
    [blocked, "Review the guide · Blocked · Normal", [copy.decide, copy.input]],
    [
      record({ status: "completed" }),
      `Review the guide · ${copy.completed} · Normal`,
      [copy.reopen],
    ],
  ] as const)
    for (const access of ["owner", "shared"] as const) {
      current(value);
      const view = show(access === "owner" ? {} : shared);
      await open(row);
      await screen.findByText("Review the guide", { selector: "h4" });
      for (const name of names)
        expect(screen.queryByRole("button", { name }) !== null).toBe(
          access === "owner",
        );
      view.unmount();
    }
});
it("a shared synth says that everyone with access sees its assignments, and a private one does not", async () => {
  const view = show();
  expect(screen.getByText(copy.sharedNotice("Nova"))).toBeTruthy();
  view.unmount();
  show({ sharing: "private", shared_count: 0 });
  expect(screen.queryByText(copy.sharedNotice("Nova"))).toBeNull();
});
it("every assignment shows its files to everyone with access", async () => {
  current(record());
  show(shared);
  await open();
  expect(
    await screen.findByText(`Files of assignment ${record().id}`),
  ).toBeTruthy();
});
it("an assignment starts without a conversation, and everyone sees who may read the one it runs in", async () => {
  current(
    record({
      attempt: attempt({
        status: "succeeded",
        thread_id: "work-chat",
        conversation_readable: true,
      }),
    }),
  );
  const view = show(shared);
  await open();
  expect(
    (
      await screen.findByRole("link", { name: copy.openConversation })
    ).getAttribute("href"),
  ).toBe("/workspace/chats/work-chat");
  await press("Resume");
  await waitFor(() => expect(api.activateWork).toHaveBeenCalledTimes(1));
  expect(rs.mocked(api.activateWork).mock.calls[0]![2]).toEqual({
    operation_id: expect.any(String),
    expected_revision: 1,
    expected_assignment_revision: 1,
  });
  view.unmount();
  current(
    record({
      attempt: attempt({
        status: "succeeded",
        thread_id: null,
        conversation_readable: false,
      }),
    }),
  );
  show(shared);
  await open();
  await screen.findByText(enUS.synths.work.privateAttempt);
  expect(
    screen.queryByRole("link", { name: copy.openConversation }),
  ).toBeNull();
});
it("a refused start shows fixed copy before a fresh manual start", async () => {
  current(record());
  rs.mocked(api.activateWork).mockRejectedValueOnce(
    new api.InstanceApiError(409, "PRIVATE DIAGNOSTIC", "run-limit"),
  );
  show();
  await open();
  await press("Work on this");
  await screen.findByText(copy.attempt.runLimit("Nova", "Work on this"));
  expect(screen.queryByText(/PRIVATE/)).toBeNull();
  await press("Work on this");
  await waitFor(() => expect(api.activateWork).toHaveBeenCalledTimes(2));
  const calls = rs.mocked(api.activateWork).mock.calls;
  expect(calls[0]![2].operation_id).not.toBe(calls[1]![2].operation_id);
});
it("refreshes a 409 before displaying a refusal and shows a colleague's newly started attempt instead", async () => {
  let value = record();
  rs.mocked(api.listWork).mockImplementation(async () => ({ work: [value] }));
  rs.mocked(api.getWork).mockImplementation(async () => value);
  rs.mocked(api.activateWork).mockImplementationOnce(async () => {
    value = record({
      attempt: attempt({ status: "running", requester_id: "colleague" }),
    });
    throw new api.InstanceApiError(409, "PRIVATE DIAGNOSTIC", "busy");
  });
  show();
  await open();
  await press("Work on this");
  await screen.findByText("Nova's work: Working", { selector: "h5" });
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.queryByText(/PRIVATE/)).toBeNull();
});
it("retires a refusal when a later normal refresh sees a colleague working", async () => {
  let value = record();
  rs.mocked(api.listWork).mockImplementation(async () => ({ work: [value] }));
  rs.mocked(api.getWork).mockImplementation(async () => value);
  rs.mocked(api.activateWork).mockRejectedValueOnce(
    new api.InstanceApiError(409, "PRIVATE", "busy"),
  );
  const view = show();
  await open();
  await press("Work on this");
  await screen.findByText(/Too much is running at once, so Nova/);
  value = record({
    attempt: attempt({ status: "running", requester_id: "colleague" }),
  });
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  await screen.findByText("Nova's work: Working", { selector: "h5" });
  expect(screen.queryByRole("alert")).toBeNull();
  value = record();
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  expect(screen.queryByRole("alert")).toBeNull();
});
const receipt: api.LifecycleOperation = {
  operation_id: "f".repeat(32),
  action: "suspend",
  generation: 1,
  complete: true,
};
async function closeByHand(note: string) {
  fireEvent.click(await screen.findByText("Advanced"));
  fireEvent.change(
    await screen.findByLabelText(copy.containmentReceipt("Nova")),
    {
      target: { value: receipt.operation_id },
    },
  );
  const notes = screen.getAllByLabelText("Note or response");
  fireEvent.change(notes[notes.length - 1]!, { target: { value: note } });
}
it("switching to another unresolved assignment retires the first one's recovery draft", async () => {
  const a = record({ attempt: attempt() });
  const b = record({
    id: "9".repeat(32),
    objective: "Check examples",
    attempt: attempt({ id: "8".repeat(32) }),
  });
  rs.mocked(api.listWork).mockResolvedValue({ work: [a, b] });
  rs.mocked(api.getWork).mockImplementation(async (_instance, id) =>
    id === b.id ? b : a,
  );
  show({}, [receipt]);
  await open();
  await closeByHand("A recovery draft");
  await open("Check examples · Open · Normal");
  await screen.findByText("Check examples", { selector: "h4" });
  expect(screen.queryByDisplayValue("A recovery draft")).toBeNull();
  expect(screen.getByText("Advanced").closest("details")!.open).toBe(false);
  await closeByHand("B recovery");
  await press("Close this by hand");
  await waitFor(() => expect(api.commandWork).toHaveBeenCalledTimes(1));
  expect(rs.mocked(api.commandWork).mock.calls[0]!.slice(0, 2)).toEqual([
    instance.id,
    b.id,
  ]);
  expect(rs.mocked(api.commandWork).mock.calls[0]![2]).toMatchObject({
    attempt_id: b.attempt!.id,
    note: "B recovery",
  });
});
it("allows exact containment recovery while its activation acknowledgement remains pending", async () => {
  let value = record();
  rs.mocked(api.listWork).mockImplementation(async () => ({ work: [value] }));
  rs.mocked(api.getWork).mockImplementation(async () => value);
  rs.mocked(api.activateWork).mockImplementationOnce(
    async (_instance, _work, body) => {
      value = record({
        revision: 2,
        attempt: attempt({
          status: "starting",
          activation_id: body.operation_id,
        }),
      });
      throw new Error("lost acknowledgement");
    },
  );
  const view = show();
  await open();
  await press("Work on this");
  await screen.findByRole("button", { name: "Retry same request" });
  expect(screen.queryByText("Advanced")).toBeNull();
  value = record({
    revision: 2,
    attempt: { ...value.attempt!, status: "uncertain" },
  });
  view.show(panel({}, [receipt]));
  await press("Refresh assignments");
  await closeByHand("Environment contained");
  await press("Close this by hand");
  await waitFor(() => expect(api.commandWork).toHaveBeenCalledTimes(1));
  expect(rs.mocked(api.commandWork).mock.calls[0]?.[2]).toMatchObject({
    action: "reconcile_attempt",
    attempt_id: value.attempt!.id,
    containment_operation_id: receipt.operation_id,
    expected_revision: 2,
    expected_assignment_revision: 1,
  });
  expect(api.activateWork).toHaveBeenCalledTimes(1);
});
it("someone else is told who can close an unresolved attempt", async () => {
  current(record({ attempt: attempt(), updated_at: "2026-10-09T00:00:00Z" }));
  const view = show(shared);
  await open();
  await screen.findByText(copy.unresolvedAsk("Kim"));
  expect(screen.queryByText("Advanced")).toBeNull();
  view.unmount();
  show({ access: "shared", owner_id: null });
  await open();
  await screen.findByText(copy.unresolvedAskOwnerless("Nova"));
});
it("recovers a stale activation rejection when current Work confirms no reservation", async () => {
  current(record());
  rs.mocked(api.activateWork).mockRejectedValue(
    new api.InstanceApiError(409, "Work changed"),
  );
  show();
  await open();
  await press("Work on this");
  expect((await screen.findByRole("alert")).textContent).toBe(
    enUS.agentInstances.operationError,
  );
  await waitFor(() =>
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Work on this" })
        .disabled,
    ).toBe(false),
  );
  expect(
    screen.queryByRole("button", { name: "Retry same request" }),
  ).toBeNull();
  expect(api.activateWork).toHaveBeenCalledTimes(1);
});
it("retries the same activation after a lost acknowledgement", async () => {
  current(record());
  rs.mocked(api.activateWork).mockRejectedValueOnce(new Error("response lost"));
  show();
  await open();
  await press("Work on this");
  await press("Retry same request");
  await waitFor(() => expect(api.activateWork).toHaveBeenCalledTimes(2));
  const calls = rs.mocked(api.activateWork).mock.calls;
  expect(calls[0]![2]).toEqual(calls[1]![2]);
});
it("keeps uncertain completion reports separate from review and forbids replacement", async () => {
  current(
    record({
      attempt: attempt({
        thread_id: "work-chat",
        conversation_readable: true,
        candidate: {
          id: "f".repeat(32),
          statement: "Provisional result",
          evidence_revision: 1,
          sources: [],
        },
      }),
    }),
  );
  show();
  await open();
  expect(await screen.findByText("Provisional result")).toBeTruthy();
  expect(
    screen.getByText(/Completion report awaiting confirmation/),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Resume" })).toBeNull();
  expect(screen.queryByRole("button", { name: copy.accept })).toBeNull();
});
it("delegates records without claiming execution and retries an uncertain response exactly", async () => {
  rs.mocked(api.delegateWork).mockRejectedValueOnce(new Error("response lost"));
  show(shared);
  expect(screen.getByText(copy.recordsOnly("Nova"))).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Objective"), {
    target: { value: "Review the guide" },
  });
  fireEvent.change(screen.getByLabelText("Success criteria"), {
    target: { value: "Explain the gaps" },
  });
  await press("Add assignment");
  await press("Retry same request");
  await waitFor(() => expect(api.delegateWork).toHaveBeenCalledTimes(2));
  const calls = rs.mocked(api.delegateWork).mock.calls;
  expect(calls[0]![1]).toEqual(calls[1]![1]);
  expect(calls[0]![1]).not.toHaveProperty("priority");
  expect(api.commandWork).not.toHaveBeenCalled();
});
it.each([
  ["storage-busy", enUS.agentInstances.filesBusy("Nova")],
  [
    "synth-paused",
    pausedRefusal(enUS, { name: "Nova", isOwner: false, owner: "Kim" }),
  ],
])(
  "an assignment refused with %s says what can be done",
  async (reason, text) => {
    rs.mocked(api.delegateWork).mockRejectedValue(
      new api.InstanceApiError(409, "PRIVATE", reason),
    );
    show(shared);
    fireEvent.change(screen.getByLabelText("Objective"), {
      target: { value: "Review the guide" },
    });
    fireEvent.change(screen.getByLabelText("Success criteria"), {
      target: { value: "Explain the gaps" },
    });
    await press("Add assignment");
    await screen.findByText(text);
    expect(screen.queryByText(/PRIVATE/)).toBeNull();
  },
);
it("retains history and withholds every change without the permission to write", async () => {
  current(record());
  show({}, [], false);
  await open();
  expect(await screen.findByText("Explain the gaps")).toBeTruthy();
  for (const name of ["Add assignment", "Edit assignment", "Work on this"])
    expect(screen.queryByRole("button", { name })).toBeNull();
  fireEvent.click(screen.getByText("History"));
  await waitFor(() => expect(api.workHistory).toHaveBeenCalled());
});
it("sends the displayed row and assignment revisions for the owner's commands", async () => {
  current(record());
  show();
  await open();
  await press("Withdraw assignment");
  await waitFor(() => expect(api.commandWork).toHaveBeenCalledTimes(1));
  expect(rs.mocked(api.commandWork).mock.calls[0]?.[2]).toMatchObject({
    action: "cancel",
    expected_revision: 1,
    expected_assignment_revision: 1,
  });
});
it("retires a pending delegation when the account changes", async () => {
  let resolve!: (value: api.WorkRecord) => void;
  rs.mocked(api.delegateWork).mockImplementationOnce(
    () =>
      new Promise((r) => {
        resolve = r;
      }),
  );
  const view = show();
  fireEvent.change(screen.getByLabelText("Objective"), {
    target: { value: "Private draft" },
  });
  fireEvent.change(screen.getByLabelText("Success criteria"), {
    target: { value: "Current account" },
  });
  await press("Add assignment");
  await waitFor(() => expect(api.delegateWork).toHaveBeenCalledTimes(1));
  const signal = rs.mocked(api.delegateWork).mock.calls[0]?.[2];
  state.user = "bob";
  view.show(panel());
  await act(async () => resolve(record()));
  expect(signal?.aborted).toBe(true);
  expect(screen.queryByDisplayValue("Private draft")).toBeNull();
  expect(api.getWork).not.toHaveBeenCalled();
});
it("requires unchecked-content acknowledgement and invalidates it when the outcome changes", async () => {
  let value = record({
    status: "submitted",
    review_state: "pending",
    outcome: {
      id: "e".repeat(32),
      statement: "Review completed",
      evidence_revision: 1,
      sources: [],
    },
  });
  rs.mocked(api.listWork).mockResolvedValue({ work: [value] });
  rs.mocked(api.getWork).mockImplementation(async () => value);
  const view = show();
  await open("Review the guide · Ready for review · Normal");
  const accept = await screen.findByRole<HTMLButtonElement>("button", {
    name: copy.accept,
  });
  expect(accept.disabled).toBe(true);
  fireEvent.click(
    screen.getByLabelText(/I accept the recorded outcome statement/),
  );
  expect(accept.disabled).toBe(false);
  value = {
    ...value,
    revision: 2,
    outcome: { ...value.outcome!, id: "f".repeat(32), evidence_revision: 2 },
  };
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  await waitFor(() => expect(accept.disabled).toBe(true));
  expect(api.commandWork).not.toHaveBeenCalled();
});
it("requires consent to replace unavailable sources and strips projection fields from retained references", async () => {
  const home = instance.home_id!;
  const source = (path: string) =>
    ({
      kind: "space_file",
      space_id: home,
      path,
      before_upgrade: false,
      current_contents: "not_checked",
    }) as api.VisibleWorkSource;
  current(
    record({
      sources: [
        source("library/first.txt"),
        source("library/second.txt"),
        { kind: "unavailable" },
      ],
    }),
  );
  show();
  await open();
  await press("Edit assignment");
  expect(
    screen.getAllByRole("button", { name: "Add assignment" }),
  ).toHaveLength(1);
  expect(
    screen.getAllByRole("button", { name: "Save assignment" }),
  ).toHaveLength(1);
  const buttons = screen.getAllByRole<HTMLButtonElement>("button", {
    name: "Remove reference",
    hidden: true,
  });
  expect(buttons[0]!.disabled).toBe(true);
  fireEvent.click(screen.getByLabelText(/Replace the reference list/));
  fireEvent.click(buttons[0]!);
  await press("Save assignment");
  await waitFor(() => expect(api.commandWork).toHaveBeenCalledTimes(1));
  expect(
    Reflect.get(rs.mocked(api.commandWork).mock.calls[0]![2], "sources"),
  ).toEqual([
    { kind: "space_file", space_id: home, path: "library/second.txt" },
  ]);
});
it("a new source is chosen from the library, the assignments or Shared, never from a person's files", async () => {
  rs.mocked(readWorkspaceFolder).mockImplementation(async (_area, folder) =>
    folder
      ? {
          files: [{ name: "travel.md", path: "Policies/travel.md" }],
          count: 1,
          truncated: false,
        }
      : {
          files: [],
          directories: [
            {
              name: "Policies",
              path: "Policies",
              kind: "directory" as const,
              modified: 0,
              size: 0,
            },
          ],
          count: 1,
          truncated: false,
          spaceId: "shared",
        },
  );
  show(shared);
  fireEvent.click(screen.getByText(copy.sources));
  await screen.findByRole("option", { name: "Company shared" });
  const place = () => screen.getByLabelText(copy.space);
  expect(
    within(place())
      .getAllByRole("option")
      .map((option) => option.textContent),
  ).toEqual(["—", enUS.synths.library.switch, copy.title, "Company shared"]);
  fireEvent.change(place(), { target: { value: "library" } });
  fireEvent.change(screen.getByLabelText(copy.path), {
    target: { value: "guide.md" },
  });
  await press(copy.addSource);
  await screen.findByRole("option", { name: "Company shared" });
  fireEvent.change(place(), { target: { value: "shared" } });
  await press("Policies/");
  await press("travel.md");
  await press(copy.addSource);
  fireEvent.change(screen.getByLabelText("Objective"), {
    target: { value: "Review" },
  });
  fireEvent.change(screen.getByLabelText("Success criteria"), {
    target: { value: "Gaps" },
  });
  await press("Add assignment");
  await waitFor(() => expect(api.delegateWork).toHaveBeenCalledTimes(1));
  expect(rs.mocked(api.delegateWork).mock.calls[0]![1].sources).toEqual([
    {
      kind: "space_file",
      space_id: instance.home_id,
      path: "library/guide.md",
    },
    {
      kind: "space_file",
      space_id: "shared",
      path: "shared/Policies/travel.md",
    },
  ]);
});
it("Shared is not offered where no Space holds it", async () => {
  show(shared);
  fireEvent.click(screen.getByText(copy.sources));
  await waitFor(() => expect(readWorkspaceFolder).toHaveBeenCalled());
  await screen.findByRole("option", { name: enUS.synths.library.switch });
  expect(screen.queryByRole("option", { name: "Company shared" })).toBeNull();
});
it("lets the owner discard a stale note and answer the current blocker", async () => {
  let value = record({
    status: "blocked",
    blocker: {
      id: "e".repeat(32),
      revision: 1,
      kind: "information",
      question: "Which guide?",
    },
  });
  rs.mocked(api.listWork).mockResolvedValue({ work: [value] });
  rs.mocked(api.getWork).mockImplementation(async () => value);
  const view = show();
  await open("Review the guide · Blocked · Normal");
  fireEvent.change(await screen.findByLabelText("Note or response"), {
    target: { value: "An old response" },
  });
  value = {
    ...value,
    revision: 2,
    blocker: { ...value.blocker!, revision: 2, question: "Which newer guide?" },
  };
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  await press("Reset response for current record");
  fireEvent.change(screen.getByLabelText("Note or response"), {
    target: { value: "Use the newer guide" },
  });
  await press("Supply factual input");
  await waitFor(() => expect(api.commandWork).toHaveBeenCalledTimes(1));
  expect(rs.mocked(api.commandWork).mock.calls[0]?.[2]).toMatchObject({
    expected_revision: 2,
    blocker_revision: 2,
    note: "Use the newer guide",
    action: "input",
  });
});

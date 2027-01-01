import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { useLayoutEffect, useState } from "react";

rs.mock("next/navigation", () => ({ useRouter: () => ({ replace: rs.fn() }) }));
rs.mock("@/core/features", () => ({
  useBranding: () =>
    state.admin ? { administrator: true, providerLabel: "Sample Host" } : {},
  useStorage: () => ({ reason: null }),
}));
rs.mock("@/core/features/hooks", () => ({ useSynthTasks: () => false }));
rs.mock("@/core/agent-instances/agent-files", { spy: true });
rs.mock("@/core/attention/api", () => ({
  respond: rs.fn(),
  markRead: rs.fn(async () => undefined),
  getInput: rs.fn(async (id: string) => ({
    id,
    purpose: "decision",
    state: "pending",
    read_revision: 0,
    question: "Which route?",
    reason: "There are two.",
    expected_response: "Pick a route.",
    choices: ["East", "West"],
    sources: [],
    revision: 1,
  })),
  getResponses: rs.fn(async () => ({ responses: [], has_more: false })),
  listInput: rs.fn(async () => ({ requests: [], has_more: false })),
}));
rs.mock("@/core/file-areas/browser-protocol", { spy: true });
const state = rs.hoisted(() => ({ user: "alice", admin: false }));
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
  usePersonNames: (ids: string[]) => new Map(ids.map((id) => [id, "Kim"])),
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
import { AssignmentPageForm } from "@/components/workspace/instances/assignment-page-form";
import { WorkPanel } from "@/components/workspace/instances/work-panel";
import { readAssignmentView } from "@/core/agent-instances/addresses";
import * as transfers from "@/core/agent-instances/agent-files";
import * as api from "@/core/agent-instances/api";
import { pausedRefusal } from "@/core/agent-instances/refusals";
import type { SynthDetail } from "@/core/agent-instances/synths";
import * as attention from "@/core/attention/api";
import { readAgentFolder } from "@/core/file-areas/browser-protocol";
import { readWorkspaceFolder } from "@/core/file-areas/workspace-folder";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { assignmentResponses } from "@/core/i18n/locales/assignment-responses";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

import { workInstance, workRecord } from "../../../fixtures/agent-work";
import { inputRequest } from "../../../fixtures/attention";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const copy = enUS.agentWork;
const instance = workInstance({ name: "Nova", owner_id: "alice" });
const shared = { access: "shared", owner_id: "kim" } as const;
const ROW = "Review the guide";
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
function RoutedPanel({ args }: { args: Parameters<typeof panel> }) {
  const [search, setSearch] = useState(() => new URLSearchParams());
  useLayoutEffect(() => {
    const push = window.history.pushState.bind(window.history);
    const replace = window.history.replaceState.bind(window.history);
    const update: History["pushState"] = (data, title, url) => {
      push.call(window.history, data, title, url);
      setSearch(new URLSearchParams(location.search));
    };
    window.history.pushState = update;
    window.history.replaceState = update;
    return () => {
      window.history.pushState = push;
      window.history.replaceState = replace;
    };
  }, []);
  return body(search, ...args);
}
function panel(
  overrides: Partial<SynthDetail> = {},
  operations: api.LifecycleOperation[] = [],
  canWrite = true,
) {
  return <RoutedPanel args={[overrides, operations, canWrite]} />;
}
function body(
  search: URLSearchParams,
  overrides: Partial<SynthDetail> = {},
  operations: api.LifecycleOperation[] = [],
  canWrite = true,
) {
  return (
    <WorkPanel
      initialWork={search.get("work") ?? undefined}
      view={readAssignmentView(search)}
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
  fireEvent.click(
    await screen.findByRole("button", {
      name: new RegExp("^" + name.split(" · ")[0]),
    }),
  );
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
  rs.mocked(attention.getResponses)
    .mockReset()
    .mockResolvedValue({ responses: [], has_more: false });
  rs.mocked(attention.listInput)
    .mockReset()
    .mockResolvedValue({
      requests: [],
      has_more: false,
      counts: { pending: 0, answered: 0 },
    });
  state.admin = false;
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
  expect(screen.getByRole("button", { name: "New task" })).toBeTruthy();
  for (const name of ["Edit…", "Withdraw…"])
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
])("keeps the server’s next action off the page: %s", async (next_action) => {
  current(record({ next_action }));
  show();
  await open();
  await screen.findByText("Explain the gaps");
  expect(screen.queryByText("Next action: " + next_action)).toBeNull();
  expect(screen.queryByText(next_action)).toBeNull();
});

it("an assignment without a finish line shows no heading for it", async () => {
  const { brief, doneWhen } = assignmentPagesTranslations("en-US");
  for (const success_criteria of ["Explain the gaps", ""]) {
    current(record({ success_criteria }));
    const view = show();
    await open();
    await screen.findByText(brief);
    expect(screen.queryByText(doneWhen) !== null).toBe(!!success_criteria);
    view.unmount();
    window.history.replaceState(null, "", location.pathname);
  }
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
      ["Accept", "Request changes"],
    ],
    [
      blocked,
      "Review the guide · Blocked · Normal",
      ["Decide only", "Decide and resume"],
    ],
    [
      record({ status: "completed" }),
      `Review the guide · ${copy.completed} · Normal`,
      ["Reopen…"],
    ],
  ] as const)
    for (const access of ["owner", "shared"] as const) {
      current(value);
      const view = show(access === "owner" ? {} : shared);
      await open(row);
      await screen.findByText("Review the guide", { selector: "h1,h2" });
      for (const name of names)
        expect(screen.queryByRole("button", { name }) !== null).toBe(
          access === "owner",
        );
      view.unmount();
    }
});
it("a shared synth says that everyone with access sees its assignments, and a private one does not", async () => {
  const view = show();
  await press("New task");
  expect(screen.getByText(copy.sharedNotice("Nova"))).toBeTruthy();
  view.unmount();
  show({ sharing: "private", shared_count: 0 });
  await press("New task");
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
      await screen.findByRole("link", { name: "Open the conversation" })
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
    screen.queryByRole("link", { name: "Open the conversation" }),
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
  await screen.findByText("Nova is working on this.", { selector: "p" });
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
  await screen.findByText("Nova is working on this.", { selector: "p" });
  expect(screen.queryByRole("alert")).toBeNull();
  value = record();
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  expect(screen.queryByRole("alert")).toBeNull();
});
it.each([
  ["ran and ended meanwhile", { attempt: attempt({ status: "failed" }) }],
  ["was withdrawn", { status: "cancelled" as const }],
])("retires a refused start once the work %s", async (_, later) => {
  let value = record();
  rs.mocked(api.listWork).mockImplementation(async () => ({ work: [value] }));
  rs.mocked(api.getWork).mockImplementation(async () => value);
  rs.mocked(api.activateWork).mockRejectedValueOnce(
    new api.InstanceApiError(409, "PRIVATE", "busy"),
  );
  const view = show();
  await open();
  await press("Work on this");
  const refused = copy.attempt.busy("Nova", "Work on this");
  await screen.findByText(refused);
  value = record({ progress: "Half of it" });
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  expect(screen.getByText(refused)).toBeTruthy();
  value = record(later);
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  await waitFor(() => expect(screen.queryByText(refused)).toBeNull());
});
it("retires a refused command once the assignment stands otherwise", async () => {
  let value = record();
  rs.mocked(api.listWork).mockImplementation(async () => ({ work: [value] }));
  rs.mocked(api.getWork).mockImplementation(async () => value);
  rs.mocked(api.commandWork).mockRejectedValueOnce(
    new api.InstanceApiError(409, "PRIVATE", "unknown-reason"),
  );
  const view = show();
  await open();
  await press("Withdraw…");
  await press("Withdraw");
  const refused = enUS.agentInstances.operationError;
  await screen.findAllByText(refused);
  value = record({ revision: 2, progress: "Half of it" });
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  expect(screen.queryAllByText(refused).length).toBeGreaterThan(0);
  value = record({ revision: 3, status: "cancelled" });
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  await waitFor(() => expect(screen.queryAllByText(refused)).toEqual([]));
});
it("retires an unconfirmed start once the page shows that it runs", async () => {
  let value = record();
  rs.mocked(api.listWork).mockImplementation(async () => ({ work: [value] }));
  rs.mocked(api.getWork).mockImplementation(async () => value);
  rs.mocked(api.activateWork).mockRejectedValueOnce(new TypeError("offline"));
  const view = show();
  await open();
  await press("Work on this");
  await screen.findByText(copy.unconfirmed);
  value = record({
    attempt: attempt({ status: "running", requester_id: "alice" }),
  });
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  await waitFor(() => expect(screen.queryByText(copy.unconfirmed)).toBeNull());
  expect(screen.queryByRole("button", { name: copy.retry })).toBeNull();
});
it("asks no more whether a withdrawal was saved once the page shows it", async () => {
  let value = record();
  rs.mocked(api.listWork).mockImplementation(async () => ({ work: [value] }));
  rs.mocked(api.getWork).mockImplementation(async () => value);
  rs.mocked(api.commandWork).mockRejectedValueOnce(new TypeError("offline"));
  const view = show();
  await open();
  await press("Withdraw…");
  await press("Withdraw");
  await screen.findAllByText(/It is not confirmed that this was saved/);
  value = record({ revision: 2, status: "cancelled" });
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  await waitFor(() =>
    expect(screen.queryAllByText(/It is not confirmed/)).toEqual([]),
  );
  expect(screen.queryByRole("button", { name: copy.retry })).toBeNull();
});
it.each(["start", "withdrawal"])(
  "tells of a lost %s only where it was asked for",
  async (act_) => {
    const other = record({
      id: "9".repeat(32),
      objective: "Count the shelves",
    });
    rs.mocked(api.listWork).mockResolvedValue({ work: [record(), other] });
    rs.mocked(api.getWork).mockImplementation(async (_, id) =>
      id === other.id ? other : record(),
    );
    rs.mocked(api.activateWork).mockRejectedValueOnce(new TypeError("offline"));
    rs.mocked(api.commandWork).mockRejectedValueOnce(new TypeError("offline"));
    show();
    await open();
    if (act_ === "start") await press("Work on this");
    else {
      await press("Withdraw…");
      await press("Withdraw");
    }
    const told = act_ === "start" ? copy.unconfirmed : /It is not confirmed/;
    await screen.findAllByText(told);
    await open("Count the shelves");
    await screen.findByRole("heading", { name: "Count the shelves" });
    expect(screen.queryAllByText(told)).toEqual([]);
    expect(screen.queryByRole("button", { name: copy.retry })).toBeNull();
    // Nothing is locked there without a word.
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Work on this" })
        .disabled,
    ).toBe(false);
    await open();
    expect((await screen.findAllByText(told)).length).toBeGreaterThan(0);
  },
);
const receipt: api.LifecycleOperation = {
  operation_id: "f".repeat(32),
  action: "suspend",
  generation: 1,
  complete: true,
};
async function closeByHand(note: string) {
  await press("Close this by hand");
  fireEvent.change(await screen.findByLabelText("Say what happened"), {
    target: { value: note },
  });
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
  await screen.findByText("Check examples", { selector: "h1,h2" });
  expect(screen.queryByDisplayValue("A recovery draft")).toBeNull();
  expect(screen.queryByLabelText("Say what happened")).toBeNull();
  await closeByHand("B recovery");
  await press("Close the work");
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
  expect(screen.queryByText("Close this by hand")).toBeNull();
  value = record({
    revision: 2,
    attempt: { ...value.attempt!, status: "uncertain" },
  });
  view.show(panel({}, [receipt]));
  await act(async () => {
    await view.client.invalidateQueries();
  });
  await closeByHand("Environment contained");
  await press("Close the work");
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
describe("an assignment that ends while it is edited", () => {
  const typed = "Compare it with the lease";
  const over = {
    cancelled: "This task was withdrawn, so changes can no longer be saved.",
    completed: "This task is done, so changes can no longer be saved.",
  };
  async function change(answer: () => Promise<api.WorkRecord>) {
    let value = record();
    rs.mocked(api.listWork).mockImplementation(async () => ({ work: [value] }));
    rs.mocked(api.getWork).mockImplementation(async () => value);
    rs.mocked(api.commandWork).mockImplementationOnce(answer);
    const view = show();
    await open();
    await press("Edit…");
    fireEvent.change(await screen.findByLabelText("What should be done?"), {
      target: { value: typed },
    });
    return {
      end: async (
        status: keyof typeof over,
        now: Partial<api.WorkRecord> = {},
      ) => {
        value = record({ revision: 2, status, ...now });
        await act(() =>
          view.client.invalidateQueries({ queryKey: ["agent-work"] }),
        );
      },
      at: (status: keyof typeof over) =>
        (value = record({ revision: 2, status })),
    };
  }
  const says = async (status: keyof typeof over) => {
    const box = await screen.findByText(new RegExp("^" + over[status]));
    const field = screen.getByLabelText<HTMLTextAreaElement>(
      "What should be done?",
    );
    expect(field.value).toBe(typed);
    expect(field.readOnly).toBe(true);
    // Text of a field that is switched off cannot be selected everywhere.
    expect(field.matches(":disabled")).toBe(false);
    for (const name of ["Save changes", "Try again"])
      expect(screen.queryByRole("button", { name })).toBeNull();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
    return box;
  };
  it.each(["cancelled", "completed"] as const)(
    "says so instead of a lost answer: %s",
    async (status) => {
      const { end } = await change(() => Promise.reject(new TypeError("x")));
      await press("Save changes");
      const retry = await screen.findByRole("button", { name: "Try again" });
      retry.focus();
      await end(status);
      const box = await says(status);
      expect(document.activeElement).toBe(box);
      fireEvent.submit(box.closest("form")!);
      expect(api.commandWork).toHaveBeenCalledTimes(1);
    },
  );
  it.each([
    ["cancelled", "This task was withdrawn."],
    ["completed", "This task is done."],
  ] as const)(
    "says no more than that where what was typed is stored: %s",
    async (status, sentence) => {
      const { end } = await change(() => Promise.reject(new TypeError("x")));
      await press("Save changes");
      await screen.findByRole("button", { name: "Try again" });
      await end(status, { objective: typed });
      await screen.findByText(sentence);
      expect(screen.queryByText(/no longer be saved|copy what/)).toBeNull();
      expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
      // Nothing is lost by leaving, so nobody is asked.
      await press("Cancel");
      expect(screen.queryByRole("dialog")).toBeNull();
    },
  );
  it("does not call it stored when only a part of it is", async () => {
    const { end } = await change(() => Promise.reject(new TypeError("x")));
    fireEvent.change(screen.getByLabelText("Priority"), {
      target: { value: "urgent" },
    });
    await press("Save changes");
    await screen.findByRole("button", { name: "Try again" });
    await end("cancelled", { objective: typed });
    await says("cancelled");
  });
  it("says so instead of a refusal that comes with it", async () => {
    const changed = await change(() => {
      changed.at("cancelled");
      return Promise.reject(new api.InstanceApiError(409, "x", "work-changed"));
    });
    await press("Save changes");
    await says("cancelled");
    expect(screen.queryByText(/changed while you were reading/)).toBeNull();
  });
  it("says so without anything having been pressed, and leaves the focus", async () => {
    const { end } = await change(async () => record());
    const field = screen.getByLabelText("What should be done?");
    field.focus();
    await end("cancelled");
    await says("cancelled");
    expect(document.activeElement).toBe(field);
  });
});
it.each(["start", "withdrawal"])(
  "keeps the focus when what was said of a lost %s goes",
  async (what) => {
    let value = record();
    rs.mocked(api.listWork).mockImplementation(async () => ({ work: [value] }));
    rs.mocked(api.getWork).mockImplementation(async () => value);
    rs.mocked(api.activateWork).mockRejectedValueOnce(new TypeError("offline"));
    rs.mocked(api.commandWork).mockRejectedValueOnce(new TypeError("offline"));
    const view = show();
    await open();
    if (what === "start") await press("Work on this");
    else {
      await press("Withdraw…");
      await press("Withdraw");
    }
    const retry = await screen.findByRole("button", {
      name: "Retry same request",
    });
    retry.focus();
    value = record(
      what === "start"
        ? {
            revision: 2,
            attempt: attempt({ status: "running", requester_id: "alice" }),
          }
        : { revision: 2, status: "cancelled" },
    );
    await act(() =>
      view.client.invalidateQueries({ queryKey: ["agent-work"] }),
    );
    await waitFor(() => expect(retry.isConnected).toBe(false));
    expect(document.activeElement).toBe(
      what === "start"
        ? screen.getByRole("button", { name: "Stop" })
        : document.querySelector("[data-assignment-status]"),
    );
  },
);
it.each<[string, Partial<NonNullable<api.WorkRecord["attempt"]>>]>([
  ["shows it closed", { status: "failed" }],
  ["shows newer work", { id: "7".repeat(32), status: "running" }],
])(
  "asks no more whether work was closed by hand once the page %s",
  async (_, now) => {
    let value = record({ attempt: attempt() });
    rs.mocked(api.listWork).mockImplementation(async () => ({ work: [value] }));
    rs.mocked(api.getWork).mockImplementation(async () => value);
    rs.mocked(api.commandWork).mockRejectedValueOnce(new TypeError("offline"));
    const view = show({}, [receipt]);
    await open();
    await closeByHand("Environment contained");
    await press("Close the work");
    await screen.findAllByText(/It is not confirmed that this was saved/);
    // Read again as it was, it may still have to be sent once more.
    await act(() =>
      view.client.invalidateQueries({ queryKey: ["agent-work"] }),
    );
    expect(screen.getAllByText(/It is not confirmed/).length).toBeGreaterThan(
      0,
    );
    value = record({ revision: 2, attempt: attempt(now) });
    await act(() =>
      view.client.invalidateQueries({ queryKey: ["agent-work"] }),
    );
    await waitFor(() =>
      expect(screen.queryAllByText(/It is not confirmed/)).toEqual([]),
    );
    expect(screen.queryByRole("button", { name: copy.retry })).toBeNull();
  },
);
it("someone else is told who can close an unresolved attempt", async () => {
  current(record({ attempt: attempt(), updated_at: "2026-10-09T00:00:00Z" }));
  const view = show(shared);
  await open();
  await screen.findByText(copy.unresolvedAsk("Kim"));
  expect(screen.queryByText("Close this by hand")).toBeNull();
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
  expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
});
it("delegates records without claiming execution and retries an uncertain response exactly", async () => {
  rs.mocked(api.delegateWork).mockRejectedValueOnce(new Error("response lost"));
  show(shared);
  expect(screen.queryByText(/is working on this/)).toBeNull();
  await press("New task");
  fireEvent.change(screen.getByLabelText("What should be done?"), {
    target: { value: "Review the guide" },
  });
  fireEvent.change(screen.getByLabelText("How will you know it is done?"), {
    target: { value: "Explain the gaps" },
  });
  await press("Save task");
  await press("Try again");
  await waitFor(() => expect(api.delegateWork).toHaveBeenCalledTimes(2));
  const calls = rs.mocked(api.delegateWork).mock.calls;
  expect(calls[0]![1]).toEqual(calls[1]![1]);
  expect(calls[0]![1]).not.toHaveProperty("priority");
  expect(api.commandWork).not.toHaveBeenCalled();
});
it("a task made from a suggestion says whose words it holds", async () => {
  current(record({ suggestion: { id: "s", statement: "Count the crates" } }));
  show(shared);
  await open();
  await press("New task from this");
  fireEvent.change(
    await screen.findByLabelText("How will you know it is done?"),
    {
      target: { value: "All counted" },
    },
  );
  await press("Save task");
  await waitFor(() => expect(api.delegateWork).toHaveBeenCalledTimes(1));
  expect(rs.mocked(api.delegateWork).mock.calls[0]![1]).toMatchObject({
    words_from: {
      work_id: record().id,
      suggestion: true,
      unaltered: ["words"],
    },
  });
});
for (const [locale, example] of [
  ["en-US", "For example: List the next steps from my notes."],
  ["zh-CN", "例如：根据我的笔记列出接下来要做的事。"],
] as const) {
  it(`${locale} requires an objective even when the example is visible`, async () => {
    const submit = rs.fn();
    await act(async () => {
      renderSynth(
        <AssignmentPageForm
          instance={instance}
          manager
          saving={false}
          submit={submit}
          cancelHref="/workspace"
          leave={() => undefined}
        />,
        locale,
      );
    });
    const copy = assignmentPagesTranslations(locale);
    const field = screen.getByLabelText<HTMLTextAreaElement>(copy.objective);
    expect(field.placeholder).toBe(example);
    expect(field.value).toBe("");
    fireEvent.change(screen.getByLabelText(copy.criteria), {
      target: { value: "All counted" },
    });
    await press(copy.save);
    expect(submit).not.toHaveBeenCalled();
    expect(field.getAttribute("aria-invalid")).toBe("true");
    fireEvent.change(field, { target: { value: "Count the crates" } });
    await press(copy.save);
    expect(submit.mock.calls[0]![0]).toMatchObject({
      objective: "Count the crates",
    });
  });
}
it.each([
  ["the person edits the words", "Count them twice", []],
  ["the synth suggests something else meanwhile", undefined, ["words"]],
])(
  "a suggestion's words are compared with those filled in: %s",
  async (_how, typed, unaltered) => {
    const submit = rs.fn();
    const filled = (suggested: string) => (
      <AssignmentPageForm
        instance={instance}
        manager
        suggested={suggested}
        suggestedFrom={record().id}
        saving={false}
        submit={submit}
        cancelHref="/workspace"
        leave={() => undefined}
      />
    );
    const view = renderSynth(filled("Count the crates"));
    view.show(filled("Count the shelves"));
    if (typed)
      fireEvent.change(screen.getByLabelText("What should be done?"), {
        target: { value: typed },
      });
    fireEvent.change(screen.getByLabelText("How will you know it is done?"), {
      target: { value: "All counted" },
    });
    await press("Save task");
    expect(submit.mock.calls[0]![0]).toMatchObject({
      words_from: { unaltered },
    });
  },
);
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
    await press("New task");
    fireEvent.change(screen.getByLabelText("What should be done?"), {
      target: { value: "Review the guide" },
    });
    fireEvent.change(screen.getByLabelText("How will you know it is done?"), {
      target: { value: "Explain the gaps" },
    });
    await press("Save task");
    await screen.findByText(text);
    expect(screen.queryByText(/PRIVATE/)).toBeNull();
  },
);
it("retains history and withholds every change without the permission to write", async () => {
  current(record());
  show({}, [], false);
  await open();
  expect(await screen.findByText("Explain the gaps")).toBeTruthy();
  for (const name of ["New task", "Edit…", "Work on this"])
    expect(screen.queryByRole("button", { name })).toBeNull();
  fireEvent.click(screen.getByText("History"));
  await waitFor(() => expect(api.workHistory).toHaveBeenCalled());
});
it("sends the displayed row and assignment revisions for the owner's commands", async () => {
  current(record());
  show();
  await open();
  await press("Withdraw…");
  await press("Withdraw");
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
  await press("New task");
  fireEvent.change(screen.getByLabelText("What should be done?"), {
    target: { value: "Private draft" },
  });
  fireEvent.change(screen.getByLabelText("How will you know it is done?"), {
    target: { value: "Current account" },
  });
  await press("Save task");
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
    name: "Accept",
  });
  expect(accept.disabled).toBe(false);
  fireEvent.click(accept);
  await screen.findByText("Tick the box to accept.");
  fireEvent.click(screen.getByLabelText(/I have read this report/));
  expect(accept.disabled).toBe(false);
  value = {
    ...value,
    revision: 2,
    outcome: { ...value.outcome!, id: "f".repeat(32), evidence_revision: 2 },
  };
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  await waitFor(() =>
    expect(
      screen.getByLabelText<HTMLInputElement>(/I have read this report/)
        .checked,
    ).toBe(false),
  );
  fireEvent.click(accept);
  await screen.findByText("Tick the box to accept.");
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
  await press("Edit…");
  expect(screen.getAllByRole("button", { name: "New task" })).toHaveLength(1);
  expect(screen.getAllByRole("button", { name: "Save changes" })).toHaveLength(
    1,
  );
  const buttons = screen.getAllByRole<HTMLButtonElement>("button", {
    name: /Remove .*first.txt/,
    hidden: true,
  });
  expect(buttons[0]!.disabled).toBe(true);
  fireEvent.click(screen.getByLabelText(/Replace the reference list/));
  fireEvent.click(buttons[0]!);
  await press("Save changes");
  await waitFor(() => expect(api.commandWork).toHaveBeenCalledTimes(1));
  expect(
    Reflect.get(rs.mocked(api.commandWork).mock.calls[0]![2], "sources"),
  ).toEqual([
    { kind: "space_file", space_id: home, path: "library/second.txt" },
  ]);
});
it("new sources come from the synth’s own folders, without a path field", async () => {
  const folder = rs.mocked(readAgentFolder).mockImplementation(
    async (_id, path) =>
      ({
        files: path
          ? [
              {
                kind: "file",
                name: "travel.md",
                path: "Policies/travel.md",
                size: 1,
                modified: 0,
              },
            ]
          : [
              {
                kind: "directory",
                name: "Policies",
                path: "Policies",
                size: 0,
                modified: 0,
              },
            ],
        truncated: false,
      }) as Awaited<ReturnType<typeof readAgentFolder>>,
  );
  show(shared);
  await press("New task");
  await press("Add a file");
  await press("Policies");
  await press("travel.md");
  expect(folder.mock.calls.at(-1)?.slice(0, 2)).toEqual([
    instance.id,
    "Policies",
  ]);
  expect(screen.queryByLabelText(copy.path)).toBeNull();
  expect(screen.queryByRole("option", { name: "Company shared" })).toBeNull();
  expect(screen.queryByText("Policies/travel.md")).toBeNull();
  fireEvent.change(screen.getByLabelText("What should be done?"), {
    target: { value: "Review" },
  });
  fireEvent.change(screen.getByLabelText("How will you know it is done?"), {
    target: { value: "Gaps" },
  });
  await press("Save task");
  await waitFor(() => expect(api.delegateWork).toHaveBeenCalledTimes(1));
  expect(rs.mocked(api.delegateWork).mock.calls[0]![1].sources).toEqual([
    {
      kind: "space_file",
      space_id: instance.home_id,
      path: "library/Policies/travel.md",
    },
  ]);
});
it("Shared is not offered where no Space holds it", async () => {
  rs.mocked(readAgentFolder).mockResolvedValue({
    files: [],
    truncated: false,
  } as Awaited<ReturnType<typeof readAgentFolder>>);
  show(shared);
  await press("New task");
  await press("Add a file");
  await screen.findByText("Nova has no files yet.");
  expect(screen.queryByRole("option", { name: "Company shared" })).toBeNull();
});
it("lets the owner keep a draft and answer the current blocker", async () => {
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
  fireEvent.change(await screen.findByLabelText("Your answer"), {
    target: { value: "An old response" },
  });
  value = {
    ...value,
    revision: 2,
    blocker: { ...value.blocker!, revision: 2, question: "Which newer guide?" },
  };
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  expect(screen.getByLabelText<HTMLTextAreaElement>("Your answer").value).toBe(
    "An old response",
  );
  fireEvent.change(screen.getByLabelText("Your answer"), {
    target: { value: "Use the newer guide" },
  });
  await press("Save only");
  await waitFor(() => expect(api.commandWork).toHaveBeenCalledTimes(1));
  expect(rs.mocked(api.commandWork).mock.calls[0]?.[2]).toMatchObject({
    expected_revision: 2,
    blocker_revision: 2,
    note: "Use the newer guide",
    action: "input",
  });
});

function stateRows() {
  return Array.from({ length: 75 }, (_, index) =>
    record({
      id: index.toString(16).padStart(32, "0"),
      objective: "Item " + index,
      status: index >= 15 ? "completed" : index < 2 ? "blocked" : "open",
      question:
        index < 2
          ? {
              purpose: "information",
              asked_at: "2026-01-01T00:00:00Z",
              answered_at: index ? "2026-01-02T00:00:00Z" : null,
            }
          : undefined,
    }),
  );
}
function stateAnswer(
  rows: api.WorkRecord[],
  { state, limit, cursor }: api.WorkPageRequest,
) {
  const selected = rows.filter(
    (row) => (row.status === "completed") === (state === "finished"),
  );
  const offset = Number(cursor ?? 0);
  return {
    work: selected.slice(offset, offset + limit),
    total: selected.length,
    next_cursor:
      offset + limit < selected.length ? String(offset + limit) : null,
  };
}
it("loads all unfinished rows and requests five then twenty older records at a time", async () => {
  const rows = stateRows();
  rs.mocked(api.listWork).mockImplementation(async (_, request) =>
    stateAnswer(rows, request),
  );
  show();
  await screen.findByText("Show older (55 more)");
  expect(screen.getByText("Waiting for you")).toBeTruthy();
  expect(screen.getByText("Answered · not resumed")).toBeTruthy();
  expect(screen.getByText("Item 0")).toBeTruthy();
  for (const size of [5, 10, 15, 20, 25, 45, 60]) {
    await waitFor(() =>
      expect(document.querySelectorAll("[data-assignment-row]")).toHaveLength(
        15 + size,
      ),
    );
    if (size < 60) {
      const button = screen.getByRole("button", {
        name: "Show older (" + (60 - size) + " more)",
      });
      fireEvent.click(button);
      fireEvent.click(button);
      expect(button.getAttribute("aria-busy")).toBe("true");
    }
  }
  expect(
    rs
      .mocked(api.listWork)
      .mock.calls.map(([, q]) => [q.state, q.limit, q.cursor]),
  ).toEqual([
    ["unfinished", 100, null],
    ["finished", 5, null],
    ...["5", "10", "15", "20"].map((c) => ["finished", 5, c]),
    ["finished", 20, "25"],
    ["finished", 20, "45"],
  ]);
  expect(screen.queryByText(/Previous page|Next page|Show older/)).toBeNull();
  expect(api.getWork).not.toHaveBeenCalled();
});
it("waits for every unfinished page before showing a shared list", async () => {
  const rows = Array.from({ length: 120 }, (_, i) =>
    record({ ...stateRows()[0], id: String(i), objective: "Item " + i }),
  );
  let release!: () => void;
  const hold = new Promise<void>((resolve) => {
    release = resolve;
  });
  rs.mocked(api.listWork).mockImplementation(async (_, q) => {
    if (q.cursor) await hold;
    return stateAnswer(rows, q);
  });
  show(shared);
  await waitFor(() => expect(api.listWork).toHaveBeenCalledTimes(3));
  expect(screen.queryByText("Item 0")).toBeNull();
  release();
  await screen.findByText("Item 119");
  expect(document.querySelectorAll("[data-assignment-row]")).toHaveLength(120);
  expect(screen.getByText(/^Waiting for kim/i)).toBeTruthy();
});
it("retries the same finished page and preserves older rows across refreshes", async () => {
  const rows = stateRows();
  let failed: string | null | false = null;
  rs.mocked(api.listWork).mockImplementation(async (_, q) => {
    if (q.state === "finished" && q.cursor === failed)
      throw new Error("read failed");
    return stateAnswer(rows, q);
  });
  const view = show();
  await screen.findByText("The tasks could not be loaded.");
  expect(screen.getByText("Item 0")).toBeTruthy();
  expect(screen.getByRole("heading", { name: /^Done/ })).toBeTruthy();
  failed = "5";
  await press("Try again");
  await press("Show older (55 more)");
  await screen.findByText("The tasks could not be loaded.");
  expect(screen.getByText("Item 19")).toBeTruthy();
  failed = false;
  await press("Try again");
  await screen.findByText("Show older (50 more)");
  expect(screen.getByText("Item 24")).toBeTruthy();
  rows[2]!.status = "completed";
  await act(() => view.client.invalidateQueries());
  await waitFor(() =>
    expect(
      screen
        .getByRole("heading", { name: /^Done/ })
        .nextElementSibling?.querySelectorAll("li"),
    ).toHaveLength(11),
  );
  expect(
    screen.getByRole("heading", { name: /^Done/ }).nextElementSibling
      ?.firstElementChild?.textContent,
  ).toContain("Item 2");
  expect(screen.getByText("Show older (50 more)")).toBeTruthy();
  rows[24]!.status = "open";
  await act(() => view.client.invalidateQueries());
  await waitFor(() =>
    expect(
      screen.getByRole("heading", { name: /^Open/ }).nextElementSibling
        ?.textContent,
    ).toContain("Item 24"),
  );
  expect(screen.getAllByText("Item 24")).toHaveLength(1);
});
it("distinguishes a loading, failed and empty list and lets the person try again", async () => {
  rs.mocked(api.listWork).mockRejectedValueOnce(new Error("service"));
  show();
  expect(
    screen.getByRole("status", { name: "Loading the tasks" }),
  ).toBeTruthy();
  await screen.findByText("The tasks could not be loaded.");
  await press("Try again");
  await screen.findByText("No tasks yet.");
  expect(api.listWork).toHaveBeenCalledTimes(4);
});

it("a note keeps focus and its original revision while a single confirmation is in flight", async () => {
  let value = record({ needs_mandate_reconciliation: true });
  rs.mocked(api.listWork).mockResolvedValue({ work: [value] });
  rs.mocked(api.getWork).mockImplementation(async () => value);
  let release!: (result: api.WorkRecord) => void;
  rs.mocked(api.commandWork).mockImplementation(
    () =>
      new Promise((resolve) => {
        release = resolve;
      }),
  );
  const view = show();
  await open();
  await press("Confirm it still fits");
  const field = screen.getByRole("textbox");
  field.focus();
  fireEvent.change(field, { target: { value: "Still applies" } });
  value = { ...value, revision: 2 };
  await act(async () => {
    await view.client.invalidateQueries();
  });
  expect(document.activeElement).toBe(field);
  expect(screen.getByDisplayValue("Still applies")).toBe(field);
  const send = screen.getByRole("dialog").querySelector("button[type=submit]")!;
  fireEvent.click(send);
  fireEvent.click(send);
  expect(send.getAttribute("aria-busy")).toBe("true");
  expect(api.commandWork).toHaveBeenCalledTimes(1);
  expect(rs.mocked(api.commandWork).mock.calls[0]![2]).toMatchObject({
    expected_revision: 1,
    note: "Still applies",
  });
  value = record({ revision: 3 });
  await act(async () => release(value));
  await screen.findByText("Confirmed. The task can be worked on again.");
});

it("refreshes a refused withdrawal without showing server diagnostics", async () => {
  let value = record();
  rs.mocked(api.listWork).mockImplementation(async () => ({ work: [value] }));
  rs.mocked(api.getWork).mockImplementation(async () => value);
  rs.mocked(api.commandWork).mockImplementation(async () => {
    value = record({ revision: 2, attempt: attempt({ status: "running" }) });
    throw new api.InstanceApiError(409, "server reload", "work-changed");
  });
  show();
  await open();
  await press("Withdraw…");
  await press("Withdraw");
  await screen.findByText("This task changed while you were reading it.");
  await screen.findByText("Nova is working on this.");
  expect(screen.queryByText(/server reload/)).toBeNull();
});

it("a withdrawn assignment cannot be reopened while an attempt is closing", async () => {
  const value = record({
    status: "cancelled",
    attempt: attempt({ status: "stopping" }),
  });
  current(value);
  rs.mocked(api.workHistory).mockResolvedValue({
    events: [
      {
        id: "entry",
        action: "cancel",
        actor_kind: "human",
        actor_id: "alice",
        created_at: value.created_at,
        record: value,
        revision: 1,
        assignment_revision: 1,
        note: null,
      },
    ],
  });
  show();
  await open();
  await screen.findByText(/Withdrawn by Kim,/);
  expect(screen.queryByText("Reopen…")).toBeNull();
});

it.each(["owner", "shared"] as const)(
  "shows the decision with actions only for its owner for %s",
  async (access) => {
    const id = "a".repeat(32);
    current(record({ status: "blocked", human_input_request_id: id }));
    show(access === "owner" ? {} : shared);
    await open();
    await screen.findByText("Which route?");
    for (const text of [
      "Why it is needed",
      "There are two.",
      "What is wanted",
      "Pick a route.",
      "East",
      "West",
    ])
      expect(await screen.findByText(text)).toBeTruthy();
    const link = screen.queryByRole("link", {
      name: "View requests in Attention",
    });
    expect(link).toBeNull();
    if (access === "owner") {
      expect(
        await screen.findByRole("radiogroup", { name: "Your decision" }),
      ).toBeTruthy();
      expect(
        screen.getByRole("textbox", {
          name: "A note with your decision (you can leave it empty)",
        }),
      ).toBeTruthy();
    } else {
      expect(screen.getByText("Only Kim can decide.")).toBeTruthy();
      expect(screen.queryByRole("textbox")).toBeNull();
    }
    expect(screen.queryByText("Request human input")).toBeNull();
  },
);

it("uses the completion event for work reported without review", async () => {
  const value = record({
    status: "completed",
    review_required: false,
    review_state: "reported",
    outcome: {
      id: "report",
      statement: "Five gaps",
      sources: [],
      evidence_revision: 1,
    },
  });
  current(value);
  rs.mocked(api.workHistory).mockResolvedValue({
    events: [
      {
        id: "entry",
        action: "attempt_settled",
        actor_kind: "human",
        actor_id: "alice",
        created_at: "2026-03-10T12:00:00Z",
        record: value,
        revision: 1,
        assignment_revision: 1,
        note: null,
      },
    ],
  });
  show();
  await open();
  await screen.findByText(
    "Done. Nova reported this complete on Mar 10. Nobody was asked to review it.",
  );
  expect(screen.getByText("Five gaps")).toBeTruthy();
  expect(screen.queryByText("Review")).toBeNull();
});

function question(
  id = "f".repeat(32),
  purpose: attention.InputRequest["purpose"] = "information",
): attention.InputRequest {
  return {
    id,
    instance_id: instance.id,
    work_id: record().id,
    instance_name: "Nova",
    work_objective: ROW,
    assignment_revision: 1,
    basis_id: "basis",
    basis_revision: 1,
    revision: 1,
    request_revision: 1,
    purpose,
    question: "Which manual?",
    reason: "Two editions.",
    expected_response: "A title",
    choices: ["Blue", "Green"],
    sources: [],
    state: "pending",
    closed_reason: null,
    creator_id: "alice",
    read_revision: 1,
    can_answer: true,
    can_decide: true,
    can_recover_response: false,
    can_recover_management: false,
    updated_at: "2026-01-01T10:00:00Z",
  };
}
async function answering(
  changes: Partial<api.WorkRecord> = {},
  synth: Partial<SynthDetail> = {},
  purpose: attention.InputRequest["purpose"] = "information",
) {
  const request = question(undefined, purpose);
  current(
    record({
      human_input_request_id: request.id,
      status: "blocked",
      ...changes,
    }),
  );
  rs.mocked(attention.getInput).mockResolvedValue(request);
  rs.mocked(attention.respond).mockReset();
  const view = show(synth);
  await open();
  await screen.findByText("Which manual?");
  if (!synth.access) await screen.findByRole("radio", { name: "Blue" });
  return view;
}
const answerBox = () =>
  screen.getByRole<HTMLTextAreaElement>("textbox", { name: /Add something/ });
it.each(["running", "starting", "stopping", "uncertain"] as const)(
  "keeps answers available but decisions waiting while %s",
  async (status) => {
    const changes = { attempt: attempt({ status }) };
    const view = await answering(changes);
    expect(screen.getByRole("button", { name: "Save answer" })).toBeTruthy();
    expect(
      screen.getByText(
        ["running", "starting"].includes(status)
          ? "Nova is working and will read it."
          : "This saves your answer and starts nothing.",
      ),
    ).toBeTruthy();
    view.unmount();
    await answering(changes, {}, "decision");
    const wait = screen.getByRole("button", { name: "Decide" });
    expect(wait.getAttribute("aria-disabled")).toBe("true");
    expect(wait.className).toContain("aria-disabled:opacity-50");
    expect(screen.queryByText("Nova is working and will read it.")).toBeNull();
    expect(
      document.getElementById(wait.getAttribute("aria-describedby")!)
        ?.textContent,
    ).toContain("You can decide when Nova has stopped working.");
    fireEvent.click(wait);
    expect(api.commandWork).not.toHaveBeenCalled();
  },
);
it.each(["answer", "decision"] as const)(
  "locks the %s and repeats only the identical unconfirmed operation",
  async (kind) => {
    const decision = kind === "decision";
    await answering({}, {}, decision ? "decision" : "information");
    const mock = decision
      ? rs.mocked(api.commandWork)
      : rs.mocked(attention.respond);
    mock.mockRejectedValueOnce(new Error("lost"));
    fireEvent.click(screen.getByRole("radio", { name: "Green" }));
    const button = screen.getByRole("button", {
      name: decision ? "Decide and resume" : "Save and resume",
    });
    fireEvent.click(button);
    fireEvent.click(button);
    expect(mock).toHaveBeenCalledTimes(1);
    expect(api.activateWork).not.toHaveBeenCalled();
    const retry = await screen.findByRole("button", { name: "Try again" });
    await waitFor(() =>
      expect(document.activeElement?.textContent).toMatch(
        /^It is not confirmed/,
      ),
    );
    expect(
      screen.getByRole<HTMLInputElement>("radio", { name: "Green" }).disabled,
    ).toBe(true);
    if (decision)
      rs.mocked(api.commandWork).mockResolvedValue(record({ revision: 2 }));
    else
      rs.mocked(attention.respond).mockResolvedValue({
        ...question(),
        state: "answered",
      });
    fireEvent.click(retry);
    await waitFor(() => expect(api.activateWork).toHaveBeenCalledTimes(1));
    expect(mock).toHaveBeenCalledTimes(2);
    expect(mock.mock.calls[1]![decision ? 2 : 1]).toEqual(
      mock.mock.calls[0]![decision ? 2 : 1],
    );
  },
);
it("keeps text, focus and files across a replacement, clears the choice and sends the new question a file alone", async () => {
  const view = await answering();
  rs.mocked(readAgentFolder).mockResolvedValue({
    files: [
      { kind: "file", name: "manual.md", path: "manual.md", accessible: true },
    ],
    truncated: false,
  } as Awaited<ReturnType<typeof readAgentFolder>>);
  await press("Add a file");
  await press("From Nova’s files");
  await press("manual.md");
  await screen.findByRole("button", { name: "Remove manual.md" });
  await press("Add a file");
  await press("From Nova’s files");
  await screen.findByText(/Already added/);
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  await waitFor(() =>
    expect(document.activeElement?.textContent).toBe("Add a file"),
  );
  fireEvent.click(screen.getByRole("radio", { name: "Blue" }));
  const field = answerBox();
  field.focus();
  fireEvent.change(field, { target: { value: "Edition two" } });
  const other = question("g".repeat(32));
  current(record({ human_input_request_id: other.id, status: "blocked" }));
  rs.mocked(attention.getInput).mockResolvedValue(other);
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  await screen.findByText("Nova changed its question while you were writing.");
  expect(document.activeElement).toBe(field);
  expect(field.value).toBe("Edition two");
  expect(
    screen.getByRole<HTMLInputElement>("radio", { name: "Blue" }).checked,
  ).toBe(false);
  fireEvent.change(field, { target: { value: "" } });
  rs.mocked(attention.respond).mockRejectedValueOnce(
    new api.InstanceApiError(403, "diagnostic"),
  );
  await press("Save only");
  await screen.findByText(enUS.agentInstances.operationError);
  expect(screen.queryByText("diagnostic")).toBeNull();
  expect(screen.getByRole("button", { name: "Remove manual.md" })).toBeTruthy();
  expect(rs.mocked(attention.respond).mock.calls[0]![0]).toBe(other.id);
  expect(rs.mocked(attention.respond).mock.calls[0]![1].sources).toEqual([
    {
      kind: "space_file",
      path: "library/manual.md",
      space_id: instance.home_id,
    },
  ]);
});
it("restores answer text only to its own account and assignment", async () => {
  const view = await answering();
  fireEvent.change(answerBox(), { target: { value: "Keep me" } });
  view.unmount();
  state.user = "bob";
  const other = await answering({}, { owner_id: "bob" });
  expect(answerBox().value).toBe("");
  other.unmount();
  state.user = "alice";
  state.admin = false;
  const elsewhere = await answering({ id: "2".repeat(32) });
  expect(answerBox().value).toBe("");
  elsewhere.unmount();
  await answering();
  expect(answerBox().value).toBe("Keep me");
  fireEvent.change(answerBox(), { target: { value: "" } });
});

it.each(["paused", "full", "pending", "brief", "hold", "running"] as const)(
  "saves without starting when blocked by %s",
  async (block) => {
    const synth: Partial<SynthDetail> =
      block === "paused"
        ? { status: "suspended" }
        : block === "full"
          ? { home: { ...instance.home!, files_full: true } }
          : {};
    const changes: Partial<api.WorkRecord> =
      block === "brief"
        ? { needs_mandate_reconciliation: true }
        : block === "hold"
          ? { execution_available: false, execution_reason: "operator-hold" }
          : {};
    const view = await answering(changes, synth);
    if (block === "running" || block === "pending") {
      if (block === "running") {
        rs.mocked(api.listWork).mockResolvedValue({
          work: [record()],
          work_capacity: { max: 1, in_use: 1, running: [] },
        });
        await act(() =>
          view.client.invalidateQueries({ queryKey: ["agent-work"] }),
        );
      } else
        view.show(
          <WorkPanel
            canActivate
            canWrite
            canRead
            initialWork={record().id}
            instance={instance}
            policy={{ review_required: true }}
            lifecyclePending
          />,
        );
    }
    await screen.findByText("This saves your answer and starts nothing.");
    if (block === "hold")
      expect(
        screen.getByText(/Synths are paused\. You can still read/),
      ).toBeTruthy();
    if (block === "paused")
      expect(
        screen.getAllByText(/Nova is paused. Its tasks cannot start/),
      ).toHaveLength(2);
    expect(screen.queryByText("Save and resume")).toBeNull();
    rs.mocked(attention.respond).mockResolvedValue({
      ...question(),
      state: "answered",
    });
    fireEvent.click(await screen.findByRole("radio", { name: "Blue" }));
    await press("Save answer");
    await waitFor(() => expect(attention.respond).toHaveBeenCalledTimes(1));
    expect(api.activateWork).not.toHaveBeenCalled();
  },
);
it("keeps the saved answer and explains a refused start without submitting again", async () => {
  await answering();
  rs.mocked(attention.respond).mockImplementation(async () => {
    const answered = { ...question(), state: "answered" as const };
    rs.mocked(attention.getInput).mockResolvedValue(answered);
    return answered;
  });
  rs.mocked(api.activateWork).mockImplementationOnce(async () => {
    rs.mocked(api.listWork).mockResolvedValue({
      work: [record()],
      work_capacity: { max: 1, in_use: 1, running: [] },
    });
    throw new api.InstanceApiError(409, "diagnostic", "work-limit");
  });
  fireEvent.click(screen.getByRole("radio", { name: "Green" }));
  await press("Save and resume");
  await screen.findByText("Your answer is saved. Nova could not start.");
  const resume = await screen.findByRole("button", { name: "Resume" });
  await waitFor(() =>
    expect(resume.getAttribute("aria-disabled")).toBe("true"),
  );
  expect(
    document.getElementById(resume.getAttribute("aria-describedby")!)
      ?.textContent,
  ).toBe(copy.workLimit.one);
  fireEvent.click(resume);
  expect(attention.respond).toHaveBeenCalledTimes(1);
  expect(api.activateWork).toHaveBeenCalledTimes(1);
});
it.each([true, false])(
  "refreshes a refused answer with a replacement present: %s",
  async (replaced) => {
    await answering();
    rs.mocked(attention.respond).mockImplementationOnce(async () => {
      const next = question("e".repeat(32));
      current(
        record(
          replaced
            ? { status: "blocked", human_input_request_id: next.id }
            : {},
        ),
      );
      rs.mocked(attention.getInput).mockResolvedValue(next);
      throw new api.InstanceApiError(409, "diagnostic");
    });
    fireEvent.change(answerBox(), { target: { value: "Edition five" } });
    await press("Save and resume");
    await waitFor(() =>
      expect(document.activeElement?.textContent).toContain(
        replaced
          ? "Nova changed its question"
          : "This task changed while you were reading it.",
      ),
    );
    if (replaced) expect(answerBox().value).toBe("Edition five");
    else expect(screen.queryByDisplayValue("Edition five")).toBeNull();
    expect(api.activateWork).not.toHaveBeenCalled();
  },
);
it("keeps a decision note and picks through a conflict, then uses the new revision", async () => {
  const view = await answering({}, {}, "decision");
  const note = screen.getByRole<HTMLTextAreaElement>("textbox", {
    name: /A note with/,
  });
  fireEvent.click(screen.getByRole("radio", { name: "Green" }));
  note.focus();
  fireEvent.change(note, { target: { value: "Current edition" } });
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  expect(document.activeElement).toBe(note);
  rs.mocked(api.commandWork).mockImplementationOnce(async () => {
    current(
      record({
        revision: 2,
        human_input_request_id: question().id,
        status: "blocked",
      }),
    );
    throw new api.InstanceApiError(409, "diagnostic", "work-changed");
  });
  await press("Decide only");
  await screen.findByText("This task changed while you were reading it.");
  expect(note.value).toBe("Current edition");
  await press("Decide only");
  expect(rs.mocked(api.commandWork).mock.calls[1]?.[2]).toMatchObject({
    action: "decide",
    expected_revision: 2,
    note: "Green\n\nCurrent edition",
  });
});
it("preserves focus and explanation through a background update", async () => {
  const view = await answering();
  await press("I can’t answer");
  const reason = await screen.findByRole<HTMLTextAreaElement>("textbox", {
    name: "In a few words, why?",
  });
  fireEvent.change(reason, { target: { value: "Not delivered" } });
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  expect(document.activeElement).toBe(reason);
  expect(reason.value).toBe("Not delivered");
});

it("retains the question while polling sees an answer whose receipt was lost", async () => {
  const view = await answering();
  rs.mocked(attention.respond).mockRejectedValueOnce(new Error("lost"));
  fireEvent.change(answerBox(), { target: { value: "Guide C" } });
  await press("Save only");
  await screen.findByRole("button", { name: "Try again" });
  const answered = { ...question(), state: "answered" as const };
  rs.mocked(attention.getInput).mockResolvedValue(answered);
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  expect(answerBox().value).toBe("Guide C");
  expect(answerBox().disabled).toBe(true);
  rs.mocked(attention.respond).mockResolvedValue(answered);
  await press("Try again");
  await screen.findByText(
    "Your answer is saved. Nova has not picked this up yet.",
  );
  expect(screen.queryByDisplayValue("Guide C")).toBeNull();
  expect(api.activateWork).not.toHaveBeenCalled();
});
it("records a decision without starting on a paused synth", async () => {
  await answering({}, { status: "suspended" }, "decision");
  await screen.findByText("This records your decision and starts nothing.");
  fireEvent.click(screen.getByRole("radio", { name: "Blue" }));
  await press("Decide");
  expect(rs.mocked(api.commandWork).mock.calls[0]?.[2]).toMatchObject({
    action: "decide",
    note: "Blue",
  });
  expect(api.activateWork).not.toHaveBeenCalled();
});
it("sends changes to an older report without starting on a paused synth", async () => {
  current(
    record({
      status: "submitted",
      review_state: "pending",
      outcome: {
        id: "review",
        statement: "Inventory checked",
        sources: [],
        evidence_revision: 1,
      },
    }),
  );
  show({ status: "suspended" });
  await open();
  await press("Request changes");
  await screen.findByText("This sends your request and starts nothing.");
  expect(screen.queryByRole("button", { name: "Add a file" })).toBeNull();
  const field = screen.getByLabelText("What should change?");
  fireEvent.change(field, { target: { value: "Count again" } });
  fireEvent.click(screen.getByRole("button", { name: "Request changes" }));
  await waitFor(() => expect(api.commandWork).toHaveBeenCalledTimes(1));
  expect(rs.mocked(api.commandWork).mock.calls[0]?.[2]).toMatchObject({
    action: "changes_requested",
    note: "Count again",
  });
  expect(api.activateWork).not.toHaveBeenCalled();
});
it("identifies the paused service for an administrator", async () => {
  state.admin = true;
  await answering({
    execution_available: false,
    execution_reason: "operator-hold",
  });
  await screen.findByText(
    /Synths are paused by Sample Host\. You can still read/,
  );
  expect(screen.queryByText("Save and resume")).toBeNull();
});

it.each([
  ["kim", "Waiting for Kim"],
  [null, "Waiting for an owner"],
] as const)(
  "separates outstanding and supplied answers for a reader with owner %s",
  async (owner, title) => {
    const rows = stateRows();
    rs.mocked(api.listWork).mockImplementation(async (_, request) =>
      stateAnswer(rows, request),
    );
    show({ access: "shared", owner_id: owner });
    await screen.findByText("Show older (55 more)");
    expect(screen.getByText(title).nextElementSibling?.textContent).toContain(
      "Item 0",
    );
    const openList = screen.getByRole("list", { name: "Open 14" });
    expect(openList.textContent).toContain("Answered · not resumed");
    expect(openList.textContent).toContain("Item 1");
    expect(screen.getByRole("list", { name: "Done 60" }).children).toHaveLength(
      5,
    );
    expect(api.getWork).not.toHaveBeenCalled();
  },
);

it("reads an open question once on the synth tab, even if the receipt fails", async () => {
  const id = "e".repeat(32);
  rs.mocked(attention.getInput).mockResolvedValue(inputRequest({ id }));
  current(record({ human_input_request_id: id, status: "blocked" }));
  rs.mocked(attention.markRead)
    .mockClear()
    .mockRejectedValueOnce(new Error("silent receipt failure"));
  const { client } = show();
  await open();
  await waitFor(() => expect(attention.markRead).toHaveBeenCalledWith(id, 1));
  await act(() => client.invalidateQueries({ queryKey: ["agent-work"] }));
  expect(attention.markRead).toHaveBeenCalledTimes(1);
  expect(screen.queryByText(/silent receipt failure|Mark read/)).toBeNull();
});

it.each([0, 4])(
  "links to the synth and reads only the addressed version with read revision %s",
  async (read) => {
    const item = record();
    current(item);
    rs.mocked(attention.markRead).mockClear();
    const request = inputRequest({
      revision: 4,
      read_revision: read,
      state: "closed",
    });
    const href = "/workspace/attention?request=" + request.id;
    renderSynth(
      <WorkPanel
        instance={instance}
        canRead
        canWrite
        lifecyclePending={false}
        initialWork={item.id}
        attention={{ href, request }}
      />,
    );
    await screen.findByRole("link", { name: "Nova" });
    expect(attention.markRead).toHaveBeenCalledTimes(read ? 0 : 1);
    if (!read) expect(attention.markRead).toHaveBeenCalledWith(request.id, 4);
    await press("History");
    expect(location.pathname + location.search).toBe(
      href + "&assignment=history",
    );
  },
);

it("keeps one source for a repeated library receipt and submits its saved path", async () => {
  await answering();
  const put = rs.mocked(transfers.putAgentFile).mockResolvedValue({
    path: "delivery (2).txt",
    size: 1,
    sha256: "9".repeat(64),
    deduplicated: true,
  });
  for (let i = 0; i < 2; i++) {
    await press("Add a file");
    await screen.findByRole("button", {
      name: /From this (phone|computer) It is saved in this synth’s files, where everyone it is shared with can open it/,
    });
    fireEvent.change(document.querySelector("input[type=file]")!, {
      target: { files: [new File(["x"], "delivery.txt")] },
    });
    await screen.findByText("Saved as delivery (2).txt");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  }
  expect(
    screen.getAllByRole("button", { name: "Remove delivery (2).txt" }),
  ).toHaveLength(1);
  expect(
    screen.getByText("Saved as delivery (2).txt").getAttribute("role"),
  ).toBe("status");
  expect(put).toHaveBeenCalledTimes(2);
  rs.mocked(attention.respond).mockRejectedValueOnce(
    new api.InstanceApiError(403, "refused"),
  );
  await press("Save only");
  await waitFor(() => expect(attention.respond).toHaveBeenCalledTimes(1));
  expect(rs.mocked(attention.respond).mock.calls[0]![1].sources).toEqual([
    {
      kind: "space_file",
      space_id: instance.home_id,
      path: "library/delivery (2).txt",
    },
  ]);
});
it("announces a failed transfer without announcing every progress update", async () => {
  await answering();
  let reject!: (e: Error) => void;
  rs.mocked(transfers.putAgentFile).mockImplementationOnce(
    (_id, _path, _bytes, _operation, options) => {
      options?.onProgress?.(47);
      return new Promise((_, fail) => {
        reject = fail;
      });
    },
  );
  await press("Add a file");
  fireEvent.change(document.querySelector("input[type=file]")!, {
    target: { files: [new File(["x"], "parcel.txt")] },
  });
  const progress = await screen.findByText("Uploading… 47%");
  expect(progress.closest('[role="status"],[aria-live]')).toBeNull();
  expect(
    screen.getByRole("button", { name: "Remove parcel.txt" }),
  ).toBeDefined();
  act(() =>
    reject(new api.InstanceApiError(503, "private", "file-write-failed")),
  );
  const message = await screen.findByText(
    "parcel.txt could not be saved. Try again.",
  );
  expect(message.closest('[role="alert"]')).not.toBeNull();
});
it("keeps device files out of assignment creation, decisions and explanations", async () => {
  const view = show();
  await press("New task");
  await press("Add a file");
  await screen.findByRole("dialog", { name: "Nova’s files" });
  expect(document.querySelector("input[type=file]")).toBeNull();
  view.unmount();
  current(record({}));
  const edit = show();
  await open();
  await press("Edit…");
  await press("Add a file");
  await screen.findByRole("dialog", { name: "Nova’s files" });
  expect(document.querySelector("input[type=file]")).toBeNull();
  edit.unmount();
  const decision = await answering({}, {}, "decision");
  expect(screen.queryByRole("button", { name: "Add a file" })).toBeNull();
  decision.unmount();
  await answering();
  await press("I can’t answer");
  expect(
    screen.getByRole("dialog").querySelector("input[type=file]"),
  ).toBeNull();
  expect(screen.queryByRole("button", { name: "Add a file" })).toBeNull();
});

it("keeps a change request after dismissal but discards it on Cancel", async () => {
  current(
    record({
      status: "submitted",
      review_state: "pending",
      outcome: {
        id: "result",
        statement: "Counted",
        sources: [],
        evidence_revision: 1,
      },
    }),
  );
  show();
  await open();
  await press("Request changes");
  const label = "What should change?";
  fireEvent.change(screen.getByLabelText(label), {
    target: { value: "Check returns" },
  });
  fireEvent.keyDown(screen.getByLabelText(label), { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await press("Request changes");
  expect(screen.getByLabelText<HTMLTextAreaElement>(label).value).toBe(
    "Check returns",
  );
  await press("Cancel");
  await press("Request changes");
  expect(screen.getByLabelText<HTMLTextAreaElement>(label).value).toBe("");
});

it("keeps the draft and file after explaining why an answer is unavailable", async () => {
  await answering();
  fireEvent.change(answerBox(), { target: { value: "Partial tally" } });
  fireEvent.click(screen.getByRole("radio", { name: "Blue" }));
  rs.mocked(transfers.putAgentFile).mockResolvedValue({
    path: "tally.txt",
    size: 1,
    sha256: "9".repeat(64),
    deduplicated: false,
  });
  await press("Add a file");
  fireEvent.change(document.querySelector("input[type=file]")!, {
    target: { files: [new File(["x"], "tally.txt")] },
  });
  const chip = { name: "Remove tally.txt" };
  await screen.findByRole("button", chip);
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  rs.mocked(attention.respond).mockResolvedValue(question());
  await press("I can’t answer");
  fireEvent.change(screen.getByLabelText("In a few words, why?"), {
    target: { value: "Still counting" },
  });
  await press("Save");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(rs.mocked(attention.respond).mock.calls[0]?.[1]).toMatchObject({
    disposition: "cannot_provide",
    text: "Still counting",
  });
  expect(answerBox().value).toBe("Partial tally");
  expect(
    screen.getByRole<HTMLInputElement>("radio", { name: "Blue" }).checked,
  ).toBe(true);
  expect(screen.getByRole("button", chip)).toBeTruthy();
});

it("does not truncate or send an oversized answer", async () => {
  await answering();
  const text = "b".repeat(4872);
  const field = answerBox();
  expect(field.hasAttribute("maxlength")).toBe(false);
  fireEvent.change(field, { target: { value: text } });
  expect(field.value).toBe(text);
  await screen.findByText(/4,096 characters/);
  await press("Save only");
  expect(attention.respond).not.toHaveBeenCalled();
  fireEvent.change(field, { target: { value: text.slice(0, 4096) } });
  expect(screen.queryByText(/4,096 characters/)).toBeNull();
  rs.mocked(attention.respond).mockResolvedValue({
    ...question(),
    state: "answered",
  });
  await press("Save only");
  await waitFor(() => expect(attention.respond).toHaveBeenCalledTimes(1));
});

it.each([403, 404])(
  "does not restore revoked answers after a %s followed by a network error",
  async (status) => {
    const view = await answering();
    const reload = () =>
      act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
    rs.mocked(api.getWork).mockRejectedValueOnce(
      new api.InstanceApiError(status, "gone"),
    );
    await reload();
    await screen.findByText("This task is not available to you.");
    rs.mocked(api.getWork).mockRejectedValueOnce(
      new api.InstanceApiError(503, "down"),
    );
    await reload();
    expect(screen.queryByText("Which manual?")).toBeNull();
    expect(screen.queryByRole("button", { name: "Edit…" })).toBeNull();
    await reload();
    await screen.findByText("Which manual?");
  },
);

it("does not interrupt a reader elsewhere on the page when an answer arrives", async () => {
  const view = await answering();
  const history = screen.getByRole("button", { name: "History" });
  history.focus();
  rs.mocked(attention.getInput).mockResolvedValue({
    ...question(),
    state: "answered",
  });
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  await screen.findByText("This task changed while you were reading it.");
  expect(document.activeElement).toBe(history);
});

it.each(["decision", "note"])(
  "associates the size error with the oversized %s",
  async (which) => {
    await answering({}, {}, "decision");
    fireEvent.click(screen.getByRole("radio", { name: "Something else" }));
    const decision = screen.getByRole<HTMLTextAreaElement>("textbox", {
      name: "Your decision, in your words",
    });
    const note = screen.getByRole<HTMLTextAreaElement>("textbox", {
      name: /A note with/,
    });
    const [long, short]: [HTMLTextAreaElement, HTMLTextAreaElement] =
      which === "decision" ? [decision, note] : [note, decision];
    fireEvent.change(short, { target: { value: "East" } });
    fireEvent.change(long, { target: { value: "w".repeat(4872) } });
    const error = await screen.findByText(/4,096 characters/);
    expect(long.getAttribute("aria-describedby")).toBe(error.id);
    expect(short.getAttribute("aria-invalid")).toBe("false");
    await press("Decide only");
    expect(document.activeElement).toBe(long);
    expect(api.commandWork).not.toHaveBeenCalled();
  },
);

it.each(["poll", "older"])(
  "retires assignment rows on denied %s even during a partial outage",
  async (mode) => {
    const rows = stateRows();
    let denied = false;
    rs.mocked(api.listWork).mockImplementation(async (_, q) => {
      if (denied)
        throw new api.InstanceApiError(
          q.state === "unfinished" ? 503 : 403,
          "unavailable",
        );
      return stateAnswer(rows, q);
    });
    const view = show();
    await screen.findByText("Show older (55 more)");
    denied = true;
    if (mode === "older") await press("Show older (55 more)");
    else await act(() => view.client.invalidateQueries());
    await screen.findByText("The tasks could not be loaded.");
    expect(screen.queryByText("Item 0")).toBeNull();
    expect(screen.queryByText("Item 19")).toBeNull();
  },
);

function entry(
  value: api.WorkRecord,
  action: string,
  overrides: Partial<api.WorkEvent> = {},
): api.WorkEvent {
  return {
    id: "event",
    action,
    actor_kind: "human",
    actor_id: "alice",
    created_at: value.created_at,
    record: value,
    revision: value.revision,
    assignment_revision: value.assignment_revision,
    note: null,
    ...overrides,
  };
}
it("waits for evidence before reporting that a run returned nothing", async () => {
  const value = record({ attempt: attempt({ status: "succeeded" }) });
  current(value);
  let finish!: (events: api.WorkEvent[]) => void;
  rs.mocked(api.workHistory).mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = (events) => resolve({ events });
      }),
  );
  show();
  await open();
  await screen.findByText(/Not running\. Nova/);
  expect(screen.queryByText(/stopped without reporting/)).toBeNull();
  finish([
    entry(value, "attempt_settled", {
      report: { attempt_id: value.attempt!.id, status: "succeeded" },
    }),
  ]);
  await screen.findByText(/Nova stopped without reporting/);
});
it("distinguishes a candidate that never reached review", async () => {
  const value = record({
    attempt: attempt({
      status: "succeeded",
      candidate: {
        id: "candidate",
        evidence_revision: 1,
        statement: "Check the register.",
        sources: [],
      },
    }),
  });
  current(value);
  rs.mocked(api.workHistory).mockResolvedValue({
    events: [
      entry(value, "attempt_settled", {
        report: { attempt_id: value.attempt!.id, status: "succeeded" },
      }),
    ],
  });
  show();
  await open();
  await screen.findByText(/not submitted for review/);
  await screen.findByText("Check the register.");
});
it("keeps the matching list's start refusal when the detail lacks it", async () => {
  const value = record({
    attempt: attempt({ status: "failed", thread_id: "queue", run_id: "one" }),
  });
  current(value);
  rs.mocked(api.listWork).mockResolvedValue({
    work: [{ ...value, attempt: { ...value.attempt!, did_not_start: true } }],
  });
  show();
  await open();
  await screen.findByText(
    "Too much is running at once, so Nova could not start. Press Resume again in a minute.",
  );
});
it("uses Work on this when an unstarted assignment reopens", async () => {
  const value = record();
  current(value);
  rs.mocked(api.workHistory).mockResolvedValue({
    events: [entry(value, "reopen")],
  });
  show();
  await open();
  await screen.findByText(/Reopened by Kim, .*Work on this/);
  await screen.findByRole("button", { name: "Work on this" });
});
it.each(["alice", "bob"])(
  "attributes decisions to the recorded actor %s",
  async (actor) => {
    const value = record({
      blocker: {
        id: "choice",
        kind: "decision",
        question: "How many?",
        revision: 1,
        resolution: { actor_id: actor, statement: "Two" },
      },
    });
    current(value);
    show();
    await open();
    await screen.findByText(
      actor === "alice" ? /You decided: “Two”/ : /Kim decided: “Two”/,
    );
  },
);
it.each(["alice", "bob"])(
  "attributes answers to the recorded actor %s",
  async (actor) => {
    const q = question();
    current(record({ status: "blocked", human_input_request_id: q.id }));
    rs.mocked(attention.getInput).mockResolvedValue({
      ...q,
      state: "answered",
    });
    rs.mocked(attention.getResponses).mockResolvedValue({
      responses: [
        {
          id: "reply",
          actor_id: actor,
          request_revision: 1,
          disposition: "supplied",
          text: "First",
          sources: [],
          created_at: q.updated_at,
        },
      ],
      has_more: false,
    });
    show();
    await open();
    await screen.findByText(
      actor === "alice" ? /Your answer is saved\. Nova/ : /Kim answered\. Nova/,
    );
  },
);
it("refreshes closed questions and shows the disposition, choice, note and decision author", async () => {
  const value = record();
  current(value);
  const q = { ...question(undefined, "decision"), state: "closed" as const };
  const r = { ...question(), id: "second", state: "closed" as const };
  const next = {
    ...value,
    revision: 2,
    blocker: {
      kind: "decision" as const,
      id: q.basis_id,
      revision: 1,
      question: q.question,
    },
  };
  rs.mocked(api.workHistory).mockResolvedValue({
    events: [
      entry(next, "decide", {
        note: "Pick the first edition.",
        actor_id: "bob",
      }),
    ],
  });
  const view = show();
  await open();
  await waitFor(() => expect(attention.listInput).toHaveBeenCalled());
  rs.mocked(attention.listInput).mockResolvedValue({
    requests: [q, r],
    has_more: false,
    counts: { pending: 0, answered: 0 },
  });
  const reply = {
    actor_id: "bob",
    created_at: q.updated_at,
    request_revision: 1,
    sources: [],
  };
  rs.mocked(attention.getResponses).mockImplementation(async (id) => ({
    responses:
      id === q.id
        ? []
        : [
            { ...reply, id: "one", disposition: "cannot_provide" },
            {
              ...reply,
              id: "two",
              disposition: "supplied",
              choice: "Main branch",
              text: "Open on Saturdays.",
            },
          ],
    has_more: false,
  }));
  current(next);
  await act(() => view.client.invalidateQueries({ queryKey: ["agent-work"] }));
  await screen.findByText("Main branch");
  await screen.findByText("Open on Saturdays.");
  await screen.findByText("I can’t answer");
  const history = await screen.findByRole("region", {
    name: "Questions and answers",
  });
  const decision = await within(history).findByText("Pick the first edition.");
  expect(decision.closest("article")?.textContent).toContain("Kim");
});

it("uses the same local time for the running row and page", async () => {
  const start = new Date(2026, 2, 16, 9, 14).toISOString();
  current(
    record({
      attempt: attempt({
        status: "running",
        started_at: start,
        requester_id: "alice",
      }),
    }),
  );
  show();
  await screen.findByText("Working since 9:14 AM");
  await open();
  await screen.findByText(/Started at 9:14 AM/);
});

it.each(["cancelled", "failed", "succeeded", "candidate"] as const)(
  "does not confuse an old decision with a later %s run",
  async (result) => {
    const value = record({
      blocker: {
        id: "ask",
        revision: 1,
        kind: "decision",
        question: "How many?",
        resolution: { actor_id: "alice", statement: "Two" },
      },
      attempt: attempt({
        status: result === "candidate" ? "succeeded" : result,
        candidate:
          result === "candidate"
            ? {
                id: "fresh",
                statement: "New estimate.",
                sources: [],
                evidence_revision: 1,
              }
            : undefined,
      }),
    });
    current(value);
    rs.mocked(api.workHistory).mockResolvedValue({
      events: [
        entry(value, "attempt_settled", {
          report: {
            attempt_id: value.attempt!.id,
            status: value.attempt!.status,
          },
        }),
        entry(value, "activate"),
        entry(value, "decide", { note: "Two" }),
      ],
    });
    show();
    await open();
    await screen.findByText(
      result === "candidate"
        ? "New estimate."
        : result === "succeeded"
          ? /stopped without reporting/
          : result === "cancelled"
            ? /Stopped. Press Resume/
            : /because of an error/,
    );
    expect(screen.queryByText(/has not continued yet/)).toBeNull();
  },
);
it("finds a decision beyond the first page of events", async () => {
  const q = {
    ...question(undefined, "decision"),
    state: "closed" as const,
    closed_reason: "resolved",
  };
  const value = record({ revision: 54 });
  current(value);
  rs.mocked(attention.listInput).mockResolvedValue({
    requests: [q],
    has_more: false,
    counts: { pending: 0, answered: 0 },
  });
  const previous = record({
    blocker: {
      id: q.basis_id,
      revision: 1,
      kind: "decision",
      question: q.question,
    },
  });
  rs.mocked(api.workHistory).mockImplementation(async (_, __, offset) => ({
    events:
      offset === 50
        ? [
            entry(previous, "decide", {
              note: "Use green instead.",
              actor_id: "bob",
            }),
          ]
        : Array.from({ length: 50 }, (_, index) =>
            entry(value, "progress", {
              id: String(index),
              revision: 54 - index,
            }),
          ),
  }));
  show();
  await open();
  const history = await screen.findByRole("region", {
    name: "Questions and answers",
  });
  await within(history).findByText("Use green instead.");
  expect(history.textContent).toContain("Kim");
});
it("joins multiple new pages of finished assignments to the prior rows in order", async () => {
  const rows = stateRows();
  rs.mocked(api.listWork).mockImplementation(async (_, q) =>
    stateAnswer(rows, q),
  );
  const view = show();
  await screen.findByText("Item 19");
  for (const row of rows.slice(2, 10)) row.status = "completed";
  await act(() => view.client.invalidateQueries());
  const done = screen.getByRole("heading", {
    name: /^Done/,
  }).nextElementSibling!;
  await waitFor(() =>
    expect(
      Array.from(
        done.querySelectorAll("li"),
        (el) => /Item \d+/.exec(el.textContent)?.[0],
      ),
    ).toEqual(
      [2, 3, 4, 5, 6, 7, 8, 9, 15, 16, 17, 18, 19].map((n) => "Item " + n),
    ),
  );
});
it.each(["pending", "answered", "none"] as const)(
  "warns about closing a question on confirmation when its state is %s",
  async (state) => {
    const q = question();
    if (state !== "none")
      rs.mocked(attention.getInput).mockResolvedValue({ ...q, state });
    current(
      record({
        needs_mandate_reconciliation: true,
        status: state === "none" ? "open" : "blocked",
        human_input_request_id: state === "none" ? null : q.id,
      }),
    );
    show();
    await open();
    await press("Confirm it still fits");
    const dialog = await screen.findByRole("dialog");
    const warning =
      "Confirming closes the open question, and Nova will not read the answers to it. If they still matter, put them in the task first.";
    if (state === "none") expect(dialog.textContent).not.toContain(warning);
    else expect(dialog.textContent).toContain(warning);
  },
);

it.each(["empty", "interrupted"])(
  "recovers all completions after an %s read",
  async (mode) => {
    const rows = stateRows().slice(0, mode === "empty" ? 15 : 75);
    let fail = false;
    let release: (() => void) | undefined;
    const retry = new Promise<void>((resolve) => {
      release = resolve;
    });
    let interrupted = false;
    rs.mocked(api.listWork).mockImplementation(async (_, q) => {
      if (fail && q.state === "finished" && q.cursor) {
        fail = false;
        interrupted = true;
        throw new Error("offline");
      }
      if (interrupted && q.state === "finished") await retry;
      return stateAnswer(rows, q);
    });
    const view = show();
    await screen.findByText("Item 0");
    if (mode === "interrupted") {
      await press("Show older (55 more)");
      await screen.findByText("Item 24");
      fail = true;
    }
    for (const row of rows.slice(2, 10)) row.status = "completed";
    await act(() => view.client.invalidateQueries());
    if (mode === "interrupted") {
      await screen.findByText("The tasks could not be loaded.");
      const button = await screen.findByRole("button", { name: "Try again" });
      await press("Try again");
      try {
        await waitFor(() =>
          expect(button.getAttribute("aria-busy")).toBe("true"),
        );
      } finally {
        release?.();
      }
      const older = await screen.findByRole("button", {
        name: "Show older (50 more)",
      });
      await waitFor(() => expect(document.activeElement === older).toBe(true));
    }
    const done = (
      await screen.findByRole("heading", {
        name: /^Done/,
      })
    ).nextElementSibling!;
    const previous =
      mode === "empty" ? [] : Array.from({ length: 10 }, (_, i) => i + 15);
    await waitFor(() =>
      expect(
        Array.from(
          done.querySelectorAll("li"),
          (el) => /Item \d+/.exec(el.textContent)?.[0],
        ),
      ).toEqual([2, 3, 4, 5, 6, 7, 8, 9, ...previous].map((n) => "Item " + n)),
    );
  },
);

it("continues the queued answer after cancelling its upload", async () => {
  await answering();
  rs.mocked(transfers.putAgentFile).mockImplementation(
    () => new Promise<never>(() => undefined),
  );
  rs.mocked(attention.respond).mockResolvedValue({
    ...question(),
    state: "answered",
  });
  fireEvent.change(answerBox(), { target: { value: "Take the local route" } });
  await press("Add a file");
  fireEvent.change(document.querySelector("input[type=file]")!, {
    target: { files: [new File(["text"], "list.txt")] },
  });
  await screen.findByText(/Uploading…/);
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  await press("Save only");
  await screen.findByRole("button", { name: "Saving…" });
  expect(attention.respond).not.toHaveBeenCalled();
  await press("Remove list.txt");
  await waitFor(() => expect(attention.respond).toHaveBeenCalledTimes(1));
  expect(rs.mocked(attention.respond).mock.calls[0]?.[1].sources ?? []).toEqual(
    [],
  );
});
it("puts the failed read beside disabled answer controls", async () => {
  rs.mocked(attention.getResponses).mockRejectedValue(new Error("offline"));
  await answering();
  const reason = await screen.findByText(
    "Its questions and answers could not be loaded.",
  );
  const retry = screen.getByRole("button", { name: "Try again" });
  expect(reason.closest("button")).toBeNull();
  const save = screen.getByRole("button", { name: "Save only" });
  expect(save.hasAttribute("disabled")).toBe(true);
  expect(save.getAttribute("aria-describedby")).toBe(reason.id);
  rs.mocked(attention.getResponses).mockResolvedValue({
    responses: [],
    has_more: false,
  });
  fireEvent.click(retry);
  await waitFor(() => expect(save.hasAttribute("disabled")).toBe(false));
});
it.each(["read", "start"])(
  "explains a saved answer after an unsuccessful %s",
  async (mode) => {
    await answering();
    rs.mocked(attention.respond).mockImplementation(async () => {
      const q = { ...question(), state: "answered" as const };
      rs.mocked(attention.getInput).mockResolvedValue(q);
      if (mode === "read")
        rs.mocked(api.getWork).mockRejectedValueOnce(
          new Error("no connection"),
        );
      return q;
    });
    rs.mocked(api.activateWork).mockRejectedValueOnce(
      new api.InstanceApiError(409, "private", "sources-changed"),
    );
    fireEvent.click(screen.getByRole("radio", { name: "Green" }));
    await press("Save and resume");
    await screen.findByText(
      mode === "read"
        ? "Your answer is saved. Nova was not started."
        : "Your answer is saved. Nova could not start.",
    );
    await screen.findByRole("button", { name: "Resume" });
    expect(screen.queryByText(enUS.agentInstances.operationError)).toBeNull();
    expect(api.activateWork).toHaveBeenCalledTimes(mode === "read" ? 0 : 1);
    expect(attention.respond).toHaveBeenCalledTimes(1);
  },
);
it("clears an optional choice and focuses the file limit", async () => {
  await answering();
  const radio = screen.getByRole<HTMLInputElement>("radio", { name: "Green" });
  fireEvent.click(radio);
  await press("Clear the choice");
  expect(radio.checked).toBe(false);
  expect(document.activeElement === radio).toBe(true);
  for (let i = 0; i < 16; i++) {
    const path = "part" + i + ".txt";
    rs.mocked(transfers.putAgentFile).mockResolvedValue({
      path,
      size: 1,
      sha256: "1".repeat(64),
      deduplicated: false,
    });
    await press("Add a file");
    fireEvent.change(document.querySelector("input[type=file]")!, {
      target: { files: [new File(["x"], path)] },
    });
    await screen.findByRole("button", { name: "Remove " + path });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  }
  const limit = await screen.findByText("16 files is the most for one answer.");
  await waitFor(() => expect(document.activeElement === limit).toBe(true));
  expect(screen.queryByRole("button", { name: "Add a file" })).toBeNull();
}, 15000);
it("names the Chinese assignment actions consistently", () => {
  const pages = assignmentPagesTranslations("zh-CN"),
    labels = assignmentResponses("zh-CN");
  const { resume, activate } = zhCN.agentWork;
  for (const statement of [pages.notStarted("A"), pages.saveHelp])
    expect(statement).toContain("“" + activate + "”");
  for (const statement of [
    pages.notRunning("A"),
    pages.editWorking("A"),
    pages.cantAnswer("A"),
    zhCN.agentWork.stoppedPlain,
    zhCN.attention.answeredHelp,
  ])
    expect(statement).toContain("“" + resume + "”");
  for (const button of [
    labels.saveResume,
    labels.decideResume,
    labels.sendResume,
  ])
    expect(button).toContain(resume);
  expect(JSON.stringify([pages, labels])).not.toMatch(/您|工作说明/);
});

it("keeps the explanation and retry inside an open answer sheet", async () => {
  rs.mocked(attention.getResponses).mockRejectedValue(new Error("offline"));
  await answering();
  await screen.findByText("Its questions and answers could not be loaded.");
  await press("I can’t answer");
  const dialog = within(await screen.findByRole("dialog"));
  const why = dialog.getByRole<HTMLTextAreaElement>("textbox");
  fireEvent.change(why, { target: { value: "The file is unavailable" } });
  const reason = dialog.getByText(
    "Its questions and answers could not be loaded.",
  );
  const save = dialog.getByRole("button", { name: "Save" });
  expect(save.hasAttribute("disabled")).toBe(true);
  expect(save.getAttribute("aria-describedby")).toBe(reason.id);
  rs.mocked(attention.getResponses).mockResolvedValue({
    responses: [],
    has_more: false,
  });
  fireEvent.click(dialog.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(save.hasAttribute("disabled")).toBe(false));
  expect(why.value).toBe("The file is unavailable");
});

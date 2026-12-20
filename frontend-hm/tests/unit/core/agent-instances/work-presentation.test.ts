import { expect, test } from "@rstest/core";

import type { WorkRecord } from "@/core/agent-instances/api";
import {
  assignmentTitle,
  groupAssignments,
  workActivationBlock,
  workAttemptLabel,
  workStopCause,
} from "@/core/agent-instances/work-presentation";

import { workRecord } from "../../../fixtures/agent-work";

test("uses the first line of the assignment and caps it at 120 characters", () => {
  expect(assignmentTitle("Check the catalogue\nList the missing entries")).toBe(
    "Check the catalogue",
  );
  expect(assignmentTitle("文".repeat(121))).toBe(`${"文".repeat(120)}…`);
  expect(assignmentTitle("a".repeat(120))).toBe("a".repeat(120));
});

test("groups assignments using the available row facts and keeps the required ordering", () => {
  const record = workRecord();
  const attempt = record.attempt!;
  const asked = {
    ...record,
    id: "asked",
    status: "blocked",
    blocker: {
      id: "request",
      revision: 1,
      kind: "information",
      question: "Which order?",
    },
  } as const;
  const cancellation = {
    ...record,
    id: "closing",
    status: "cancelled",
    attempt: { ...attempt, status: "stopping" },
  } as const;
  const groups = groupAssignments([
    { ...record, id: "new", attempt: null, due_at: "2026-10-22T09:00:00Z" },
    {
      ...record,
      id: "done-old",
      status: "completed",
      attempt: null,
      updated_at: "2026-10-16T09:00:00Z",
    },
    {
      ...record,
      id: "failed",
      attempt: {
        ...attempt,
        status: "failed",
        settled_at: "2026-10-16T10:00:00Z",
      },
    },
    asked,
    { ...record, id: "working" },
    {
      ...asked,
      id: "decision",
      blocker: { ...asked.blocker, kind: "decision" },
    },
    { ...record, id: "review", status: "submitted" },
    cancellation,
    {
      ...record,
      id: "brief",
      attempt: null,
      needs_mandate_reconciliation: true,
    },
    {
      ...record,
      id: "withdrawn",
      status: "cancelled",
      attempt: null,
      updated_at: "2026-10-17T09:00:00Z",
    },
  ]);

  const statuses = (rows: typeof groups.open) =>
    rows.map((row) => [row.id, row.state, row.date]);
  expect(statuses(groups.waiting)).toEqual([
    ["asked", "question", null],
    ["decision", "decision", null],
    ["review", "review", null],
  ]);
  expect(statuses(groups.open)).toEqual([
    ["working", "working", null],
    ["closing", "withdrawnClosing", null],
    ["failed", "failed", "2026-10-16T10:00:00Z"],
    ["brief", "briefChanged", null],
    ["new", "due", "2026-10-22T09:00:00Z"],
  ]);
  expect(statuses(groups.done)).toEqual([
    ["withdrawn", "withdrawn", null],
    ["done-old", "done", null],
  ]);
});

function view(
  status: NonNullable<WorkRecord["attempt"]>["status"],
): Pick<WorkRecord, "attempt" | "outcome"> {
  return { attempt: { id: "attempt", status }, outcome: null };
}
test.each([
  ["starting", "starting"],
  ["running", "running"],
  ["stopping", "stopping"],
  ["uncertain", "uncertain"],
  ["cancelled", "cancelled"],
  ["failed", "failed"],
  ["succeeded", "noResult"],
] as const)("attempt %s selects %s", (status, label) =>
  expect(workAttemptLabel(view(status))).toBe(label),
);
test("contained status takes precedence, while only known start refusals say did not start", () => {
  const record = view("failed");
  record.attempt!.contained = { reason: "run-orphaned", at: "now" };
  expect(workAttemptLabel(record, "busy")).toBe("contained");
  record.attempt!.contained.reason = "start-failed";
  expect(workAttemptLabel(record)).toBe("notStarted");
  record.attempt!.contained = null;
  for (const reason of [
    "busy",
    "run-limit",
    "restarting",
    "starting-elsewhere",
    "start-failed",
    "files-full",
    "storage-busy",
  ])
    expect(workAttemptLabel(record, reason)).toBe("notStarted");
  expect(workAttemptLabel(record, "private-unknown")).toBe("failed");
});
test("running workspace startup and preserved completion reports have distinct labels", () => {
  const record = view("running");
  record.attempt!.workspace = "starting";
  expect(workAttemptLabel(record)).toBe("starting");
  record.attempt!.status = "succeeded";
  record.attempt!.candidate = {
    id: "outcome",
    statement: "Done",
    evidence_revision: 1,
    sources: [],
  };
  expect(workAttemptLabel(record)).toBe("succeeded");
  record.attempt!.candidate = null;
  record.outcome = {
    id: "outcome",
    statement: "Done",
    evidence_revision: 1,
    sources: [],
  };
  expect(workAttemptLabel(record)).toBe("succeeded");
});
const events = [
  {
    action: "attempt_settled",
    actor_id: "service",
    created_at: "08:00",
    report: { attempt_id: "attempt" },
  },
  { action: "cancel", actor_id: "later", created_at: "07:59" },
  { action: "edit", actor_id: "first", created_at: "07:58" },
  { action: "activate", actor_id: "starter", created_at: "07:57" },
  { action: "stop", actor_id: "old-attempt", created_at: "07:56" },
];
test("the oldest stop/edit/withdraw between the current activation and settlement supplies the cause", () => {
  expect(workStopCause("attempt", events)).toEqual({
    kind: "edit",
    actor: "first",
    at: "07:58",
  });
  expect(
    workStopCause("attempt", [
      events[0]!,
      { action: "stop", actor_id: "sender", created_at: "07:59" },
      events[3]!,
    ]),
  ).toEqual({ kind: "stop", actor: "sender", at: "07:59" });
});
test("missing or misordered brackets stay plain and a complete bracket with no human request means service stop", () => {
  expect(workStopCause("other-attempt", events)).toEqual({ kind: "plain" });
  expect(workStopCause("attempt", events.slice(0, 3))).toEqual({
    kind: "plain",
  });
  expect(workStopCause("attempt", [events[3]!, events[0]!])).toEqual({
    kind: "plain",
  });
  expect(
    workStopCause("attempt", [events[0]!, events[3]!, events[4]!]),
  ).toEqual({ kind: "service" });
});
test("activation notices use their specified precedence instead of hiding the control", () => {
  const state = {
    pending: true,
    status: "suspended",
    execution: false,
    busy: true,
    reconcile: true,
    capacity: { max: 1, in_use: 1 },
  };
  expect(workActivationBlock(state)).toBe("pending");
  state.pending = false;
  expect(workActivationBlock(state)).toBe("paused");
  state.status = "active";
  expect(workActivationBlock(state)).toBe("execution");
  state.execution = true;
  state.busy = false;
  expect(workActivationBlock(state)).toBe("reconcile");
  state.reconcile = false;
  expect(workActivationBlock(state)).toBe("capacity");
  state.capacity.in_use = 0;
  expect(workActivationBlock(state)).toBeNull();
});

test("projects state page facts without using update times as event dates", () => {
  const when = "2026-10-17T11:34:00Z";
  const base = workRecord();
  const attempt = base.attempt!;
  const state = (patch: Partial<WorkRecord>) => {
    const groups = groupAssignments([{ ...base, ...patch }], true);
    const row = [...groups.waiting, ...groups.open, ...groups.done][0]!;
    return [row.state, row.date];
  };
  for (const [action, label] of [
    ["reopen", "reopened"],
    ["edit", "edited"],
    ["changes_requested", "changes"],
    ["decide", "decided"],
  ] as const) {
    expect(state({ attempt: null, last_action: action })).toEqual([
      label,
      null,
    ]);
  }
  expect(
    state({ attempt: { ...attempt, status: "running", started_at: when } }),
  ).toEqual(["working", when]);
  expect(
    state({
      attempt: {
        ...attempt,
        status: "failed",
        did_not_start: true,
        settled_at: when,
      },
    }),
  ).toEqual(["didNotStart", when]);
  expect(
    state({
      status: "submitted",
      attempt: { ...attempt, status: "succeeded", settled_at: when },
    }),
  ).toEqual(["review", when]);
  expect(
    state({ status: "cancelled", attempt: null, withdrawn_at: when }),
  ).toEqual(["withdrawn", when]);
  expect(
    state({
      status: "blocked",
      question: { purpose: "decision", asked_at: when, answered_at: null },
    }),
  ).toEqual(["decision", when]);
  expect(
    state({
      status: "blocked",
      attempt: { ...attempt, status: "succeeded" },
      question: {
        purpose: "information",
        asked_at: base.created_at,
        answered_at: when,
      },
    }),
  ).toEqual(["answered", when]);
  expect(
    state({
      status: "blocked",
      attempt: { ...attempt, status: "running", started_at: when },
      question: {
        purpose: "information",
        asked_at: base.created_at,
        answered_at: when,
      },
    }),
  ).toEqual(["working", when]);
});

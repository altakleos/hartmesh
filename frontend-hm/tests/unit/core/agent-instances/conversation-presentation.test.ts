import type { Message } from "@langchain/langgraph-sdk";
import { expect, test } from "@rstest/core";

import {
  conversationBranches,
  conversationIdentity,
  conversationSendBlock,
  conversationStopAllowed,
  isSomeoneElses,
  senderOf,
} from "@/core/agent-instances/conversation-presentation";

import { synthDetail } from "../../../fixtures/synth";

const binding = {
  id: "a".repeat(32),
  name: "Researcher",
  status: "active" as const,
  requester_id: "reader",
};
const detail = synthDetail({ name: "Researcher" });
const input = {
  binding,
  detail,
  feature: { known: true, enabled: true },
  detailStatus: "ready" as const,
  pendingLifecycle: false,
};
test.each([{ isNew: true }, { isMock: true }, { createdHere: "thread" }])(
  "ordinary local/new/mock conversations retain their capabilities before metadata",
  (extra) => {
    expect(
      conversationIdentity({
        threadId: "thread",
        isNew: false,
        isMock: false,
        row: undefined,
        rowKnown: false,
        ...extra,
      }).legacyCapabilities,
    ).toBe(true);
  },
);
test.each([
  { row: undefined, rowKnown: false },
  { row: {}, rowKnown: true },
  { row: { agent_instance: null }, rowKnown: false },
])("uncertain existing rows cannot authorize legacy controls: %j", (row) => {
  expect(
    conversationIdentity({
      threadId: "thread",
      isNew: false,
      isMock: false,
      ...row,
    }).legacyCapabilities,
  ).toBe(false);
});
test("a loaded canonical ordinary row keeps controls and an agent row binds identity independently of feature flags", () => {
  expect(
    conversationIdentity({
      threadId: "thread",
      isNew: false,
      isMock: false,
      row: { agent_instance: null },
      rowKnown: true,
    }).legacyCapabilities,
  ).toBe(true);
  expect(
    conversationIdentity({
      threadId: "thread",
      isNew: false,
      isMock: false,
      row: { agent_instance: binding },
      rowKnown: true,
    }),
  ).toMatchObject({ legacyCapabilities: false, agent: binding });
});
test("a person who left, or whose synth is gone, sees only that the conversation is withdrawn", () => {
  for (const change of [
    { left: true },
    { detailStatus: "not-found" as const },
    { detail: synthDetail({ status: "deleted" }) },
  ])
    expect(conversationSendBlock({ ...input, ...change })).toBe("withdrawn");
});
test("the conversation of an assignment takes no message from anybody, the owner included", () => {
  expect(conversationSendBlock({ ...input, kind: "assignment" })).toBe(
    "assignment",
  );
  for (const kind of ["conversation", "telegram", null] as const)
    expect(conversationSendBlock({ ...input, kind })).toBeNull();
});
test("a forbidden detail response with the feature off is not mislabeled as withdrawn access", () => {
  const forbidden = {
    ...input,
    detail: null,
    detailStatus: "forbidden" as const,
  };
  expect(
    conversationSendBlock({
      ...forbidden,
      feature: { known: true, enabled: false },
    }),
  ).toBe("model-off");
  expect(conversationSendBlock(forbidden)).toBe("unavailable");
});
test("a starting workspace can admit messages, for the owner and for a person it is shared with", () => {
  for (const access of ["owner", "shared"] as const)
    expect(
      conversationSendBlock({
        ...input,
        detail: synthDetail({
          access,
          home: { state: "available", workspace: "starting" },
        }),
      }),
    ).toBeNull();
});
test("only the owner sees a change in progress instead of the ordinary paused notice", () => {
  const paused = { ...input, pendingLifecycle: true };
  expect(
    conversationSendBlock({
      ...paused,
      detail: synthDetail({ status: "suspended" }),
    }),
  ).toBe("changing");
  expect(
    conversationSendBlock({
      ...paused,
      detail: synthDetail({ status: "suspended", access: "shared" }),
    }),
  ).toBe("suspended");
});
test("full files hold back a new message until there is room", () => {
  expect(conversationSendBlock({ ...input, filesFull: true })).toBe(
    "files-full",
  );
  expect(conversationSendBlock({ ...input, filesFull: false })).toBeNull();
});
test("anyone in a conversation stops a reply, and an assignment is stopped by its requester or the owner", () => {
  const working = {
    assignments: [
      {
        work_id: "work",
        objective: "Research",
        requester_id: "starter",
        started_at: "2026-11-01T00:00:00Z",
      },
    ],
    last_active_at: null,
    open_conversations: 1,
  };
  const shared = synthDetail({ access: "shared", activity: working });
  const allowed = (
    userId: string,
    kind: "conversation" | "assignment",
    synth = shared,
  ) =>
    conversationStopAllowed({ detail: synth, kind, userId, canCancel: true });
  expect(allowed("someone", "conversation")).toBe(true);
  expect(allowed("someone", "assignment")).toBe(false);
  expect(allowed("starter", "assignment")).toBe(true);
  expect(
    allowed("owner-1", "assignment", synthDetail({ activity: working })),
  ).toBe(true);
  expect(
    conversationStopAllowed({
      detail: shared,
      kind: "conversation",
      userId: "starter",
      canCancel: false,
    }),
  ).toBe(false);
});

test("a conversation with a synth is branched only where the person can send, and an ordinary chat as ever", () => {
  expect(conversationBranches(binding, "conversation", null)).toBe(true);
  expect(conversationBranches(binding, "conversation", "suspended")).toBe(
    false,
  );
  expect(conversationBranches(binding, "conversation", "withdrawn")).toBe(
    false,
  );
  for (const kind of ["telegram", "assignment", null] as const)
    expect(conversationBranches(binding, kind, null)).toBe(false);
  expect(conversationBranches(null, null, null)).toBe(true);
});

test("a conversation not yet known to be an ordinary chat or a synth's offers no branch", () => {
  expect(conversationBranches(null, null, "loading")).toBe(false);
});

const message = (additional_kwargs: Record<string, unknown>, run_id = "run") =>
  ({
    type: "human",
    id: "m",
    content: "Hello",
    additional_kwargs,
    run_id,
  }) as unknown as Message;
test("a sender is named only by the stamp the Gateway wrote", () => {
  expect(senderOf(message({ sender_id: "kim", sender_name: "Kim" }))).toEqual({
    id: "kim",
    name: "Kim",
  });
  expect(senderOf(message({ sender_id: "kim" }))).toEqual({
    id: "kim",
    name: null,
  });
  expect(senderOf(message({ name: "Forged" }))).toBeNull();
});
test("another person's message, and a copied one without a stamp, is not the reader's to change", () => {
  expect(isSomeoneElses(message({ sender_id: "kim" }), "reader")).toBe(true);
  expect(isSomeoneElses(message({ sender_id: "reader" }), "reader")).toBe(
    false,
  );
  expect(isSomeoneElses(message({}), "reader")).toBe(false);
  expect(isSomeoneElses(message({}, "branch-seed-1"), "reader")).toBe(true);
  expect(
    isSomeoneElses(message({ sender_id: "reader" }, "branch-seed-1"), "reader"),
  ).toBe(false);
});

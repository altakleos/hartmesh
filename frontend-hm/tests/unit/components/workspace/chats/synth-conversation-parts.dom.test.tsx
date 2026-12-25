import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { screen, waitFor } from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "reader", permissions: ["agents:read"] },
  }),
}));
rs.mock("@/core/features", () => ({
  useBranding: () => ({}),
  useStorage: () => ({ state: "ready", own: "ready", reason: null }),
}));
rs.mock("@/core/agent-instances/synth-files", () => ({
  ...rs.requireActual<typeof files>("@/core/agent-instances/synth-files"),
  listArea: rs.fn(),
  getFileRecovery: rs.fn(),
}));
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  request: rs.fn(),
}));

import { ConversationFilesPanel } from "@/components/workspace/chats/conversation-files-panel";
import { ConversationPrivacy } from "@/components/workspace/chats/conversation-privacy";
import { ConnectionUse } from "@/components/workspace/messages/connection-use";
import * as api from "@/core/agent-instances/api";
import * as files from "@/core/agent-instances/synth-files";
import { enUS } from "@/core/i18n/locales/en-US";

import { answer, memberService } from "../../../../fixtures/connection-rows";
import { choiceWords } from "../../../../fixtures/service-choice";
import { synthDetail, SYNTH_ID } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const copy = enUS.synths;
beforeEach(() => {
  rs.mocked(files.listArea)
    .mockReset()
    .mockResolvedValue({ files: [], truncated: false });
  rs.mocked(files.getFileRecovery)
    .mockReset()
    .mockResolvedValue({ operations: [] });
  rs.mocked(api.request).mockReset();
});
afterEach(cleanSynth);

test("the line under the message box of a shared synth says who reads here and what it remembers, whoever was added", () => {
  for (const shared_count of [0, 3])
    for (const kind of ["conversation", "telegram", null] as const) {
      const view = renderSynth(
        <ConversationPrivacy
          synth={synthDetail({ shared_count })}
          kind={kind}
        />,
      );
      expect(document.body.textContent).toBe(copy.conversation.privacy("Nova"));
      view.unmount();
    }
});
test("that of a private synth says only that it is its owner's", () => {
  renderSynth(
    <ConversationPrivacy
      synth={synthDetail({ sharing: "private" })}
      kind="conversation"
    />,
  );
  expect(document.body.textContent).toBe(copy.privateNotice("Nova"));
  expect(document.body.textContent).not.toMatch(/library|remembers|anyone/);
});
test("the conversation of an assignment has no such line", () => {
  renderSynth(<ConversationPrivacy synth={synthDetail()} kind="assignment" />);
  expect(document.body.textContent).toBe("");
});

async function openFiles(sharing: "private" | "shared") {
  const panel = (open: boolean) => (
    <ConversationFilesPanel
      synth={synthDetail({ sharing })}
      threadId="thread"
      reader={{ name: "Nova", isOwner: false, owner: "Kim" }}
      open={open}
      setOpen={() => undefined}
    />
  );
  const view = renderSynth(panel(false));
  expect(files.listArea).not.toHaveBeenCalled();
  view.show(panel(true));
  await screen.findByText(copy.files.conversationEmpty("Nova"));
}
test("a conversation's files open from its header and say who can open them", async () => {
  await openFiles("shared");
  expect(screen.getByText(copy.files.conversationTitle)).toBeDefined();
  expect(screen.getByText(copy.files.conversationNote("Nova"))).toBeDefined();
  expect(rs.mocked(files.listArea).mock.calls[0]!.slice(0, 2)).toEqual([
    { kind: "conversation", instance: SYNTH_ID, thread: "thread" },
    "",
  ]);
});
test("those of a private synth speak of nobody else", async () => {
  await openFiles("private");
  expect(screen.queryByText(copy.files.conversationNote("Nova"))).toBeNull();
});

test("a step that went through a company connection names it, and any other step says nothing", async () => {
  rs.mocked(api.request).mockResolvedValue([
    {
      content: {
        changes: {
          call_id: "call",
          connection_name: "Calendar",
          outcome: "succeeded",
        },
      },
    },
  ]);
  const step = (callId: string) => (
    <ConnectionUse
      threadId="thread"
      runId="run"
      callId={callId}
      instanceId={SYNTH_ID}
      name="Nova"
    />
  );
  const view = renderSynth(step("call"));
  await screen.findByText(copy.conversation.usedCompany("Calendar"));
  view.show(step("other"));
  expect(document.body.textContent).toBe("");
  expect(rs.mocked(api.request).mock.calls[0]![0]).toContain(
    "/api/threads/thread/runs/run/events?event_types=middleware%3Aconnection_call",
  );
});

test("a private account's step sends its owner to connect a work account only where signing in works now", async () => {
  const kept =
    "This is a private Sample Suite account, and your company allows only work accounts.";
  const remedy =
    " You can connect your work account in Settings > Connections.";
  for (const [changes, text] of [
    [{ sign_in_state: "open" }, kept + remedy],
    [{ sign_in_state: "stopped" }, kept],
    [{ sign_in_state: "ended" }, kept],
    [{ status: "being-set-up" }, kept],
    // Nobody knows the vendor then, so the service's name stands for it.
    [null, kept.replace("Sample Suite", "Sample Mail")],
  ] as const) {
    rs.mocked(api.request).mockImplementation(async (url) => {
      if (!String(url).endsWith("/api/connections"))
        return [
          {
            content: {
              changes: {
                call_id: "call",
                service_name: "Sample Mail",
                outcome: "refused",
                reason: "private-not-allowed",
                scope: "personal",
                owner_user_id: "reader",
              },
            },
          },
        ] as never;
      if (!changes) throw new Error("lost");
      return answer([memberService("sample-mail", changes)], {
        administrator: false,
      }) as never;
    });
    const view = renderSynth(
      <ConnectionUse
        threadId="thread"
        runId="run"
        callId="call"
        instanceId={SYNTH_ID}
        name="Nova"
      />,
    );
    await waitFor(() =>
      expect(
        rs
          .mocked(api.request)
          .mock.calls.some(([url]) => String(url).endsWith("/api/connections")),
      ).toBe(true),
    );
    await waitFor(() => expect(document.body.textContent).toBe(text));
    view.unmount();
    rs.mocked(api.request).mockReset();
  }
});

test("a step that was held back from the company's account names what it is limited to, to everybody", async () => {
  for (const [held_by, choices, told] of [
    [
      "company",
      choiceWords,
      "The company's Sample Mail was not used for one step: it was set to “Look only”.",
    ],
    [
      "synth",
      choiceWords,
      "The company's Sample Mail was not used for one step: it was set to “Look only” for Nova.",
    ],
    [
      "company",
      null,
      "The company's Sample Mail was not used for one step: it was set to “Limited”.",
    ],
    // Nobody could read the choice, so nothing was given.
    [
      undefined,
      choiceWords,
      copy.connections.callRefused.noLongerOffered("Sample Mail"),
    ],
  ] as const) {
    rs.mocked(api.request)
      .mockReset()
      .mockImplementation(
        async (url) =>
          (String(url).includes("/events")
            ? [
                {
                  content: {
                    changes: {
                      call_id: "call",
                      service_id: "sample-mail",
                      service_name: "Sample Mail",
                      outcome: "refused",
                      reason: "held-back",
                      scope: "company",
                      held_by,
                    },
                  },
                },
              ]
            : answer(
                [
                  memberService("sample-mail", {
                    company: { state: "connected", choice: "with" },
                    choices,
                  }),
                ],
                { administrator: false },
              )) as never,
      );
    const view = renderSynth(
      <ConnectionUse
        threadId="thread"
        runId="run"
        callId="call"
        instanceId={SYNTH_ID}
        name="Nova"
      />,
    );
    await waitFor(() => expect(document.body.textContent).toBe(told));
    view.unmount();
  }
});

test("a step that was held back names the choice to its owner, and to nobody else", async () => {
  const name = { en: "Look only", zh: "仅查看" };
  const text = { en: "Reads.", zh: "读取。" };
  const other = { name: { en: "May order", zh: "可以下单" }, text };
  const row = { service_id: "sample-mail", choice: "with" };
  for (const [owner, own, told] of [
    // It says what was set then, although it is set otherwise now.
    [
      "reader",
      { ...row, choices: { without: { name, text }, with: other } },
      "Your Sample Mail was not used for one step: it was set to “Look only” for Nova.",
    ],
    [
      "reader",
      { ...row, choices: null },
      "Your Sample Mail was not used for one step: it was set to “Limited” for Nova.",
    ],
    [
      "reader",
      {
        ...row,
        name: "Sample Mail",
        choices: {
          without: {
            name: { en: "{service} drafts in {product}", zh: "草稿" },
            text,
          },
          with: other,
        },
      },
      "Your Sample Mail was not used for one step: it was set to “Sample Mail drafts in HartMesh” for Nova.",
    ],
    // The person's list cannot be read.
    [
      "reader",
      null,
      "Your Sample Mail was not used for one step: it was set to “Limited” for Nova.",
    ],
    [
      "ana",
      { ...row, choices: { without: { name, text }, with: other } },
      "Ana's Sample Mail was not used for one step: Nova may not do that with it.",
    ],
  ] as const) {
    rs.mocked(api.request).mockReset();
    rs.mocked(api.request).mockImplementation(async (url) => {
      const path = String(url);
      if (path.endsWith("/my-connections")) {
        if (!own) throw new Error("offline");
        return { connections: [own] } as never;
      }
      if (path.includes("/events"))
        return [
          {
            content: {
              changes: {
                call_id: "call",
                service_id: "sample-mail",
                service_name: "Sample Mail",
                outcome: "refused",
                reason: "held-back",
                scope: "personal",
                owner_user_id: owner,
              },
            },
          },
        ] as never;
      return {
        users: [
          { id: "ana", name: "Ana", email: "ana@example.com", active: true },
        ],
      } as never;
    });
    const view = renderSynth(
      <ConnectionUse
        threadId="thread"
        runId="run"
        callId="call"
        instanceId={SYNTH_ID}
        name="Nova"
      />,
    );
    await waitFor(() => expect(document.body.textContent).toBe(told));
    expect(
      rs
        .mocked(api.request)
        .mock.calls.some(([url]) => String(url).endsWith("/my-connections")),
    ).toBe(owner === "reader");
    view.unmount();
  }
});

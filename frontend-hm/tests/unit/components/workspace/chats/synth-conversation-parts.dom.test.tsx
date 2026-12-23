import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { screen, waitFor } from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "reader", permissions: ["*"] } }),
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
    <ConnectionUse threadId="thread" runId="run" callId={callId} name="Nova" />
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
      <ConnectionUse threadId="thread" runId="run" callId="call" name="Nova" />,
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

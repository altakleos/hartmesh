import { afterEach, expect, test, rs } from "@rstest/core";
import { QueryClientProvider, QueryClient } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  renderHook,
  screen,
  waitFor,
} from "@testing-library/react";
import { useRef, useState, type PropsWithChildren } from "react";
import { toast } from "sonner";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "account", system_role: "admin" } }),
}));
rs.mock("@/core/features", () => ({
  useFeatures: () => ({ data: ["read", "publish"], isError: false }),
}));
rs.mock("@/core/threads/hooks", () => ({
  useRenameThread: () => ({ isPending: false, mutateAsync: rs.fn() }),
  useDeleteThread: () => ({ isPending: false, mutateAsync: rs.fn() }),
}));
rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("next/navigation", () => ({ useRouter: () => ({ push: rs.fn() }) }));
rs.mock("sonner", () => ({
  toast: { success: rs.fn(), error: rs.fn(), dismiss: rs.fn() },
}));

import { ChatListOptions } from "@/components/workspace/chat-list-options";
import { ConversationLink } from "@/components/workspace/conversation-link";
import { useSnapshotCopy } from "@/components/workspace/shared-conversations/copy";
import {
  ConversationShareDialog,
  useConversationSharing,
} from "@/components/workspace/shared-conversations/share-trigger";
import { fetch } from "@/core/api/fetcher";
import { I18nProvider } from "@/core/i18n/context";
import { SnapshotError } from "@/core/shared-conversations/api";

import { cleanSynth, renderSynth } from "../../helpers/render-synth";

afterEach(() => {
  cleanup();
  cleanSynth();
  rs.clearAllMocks();
});

test("keeps the last comparison while a reply is being written and reads it when the reply ends", async () => {
  const subject = {
    thread_id: "inventory",
    publication_id: "shared-document",
    published_at: "2026-09-26T16:00:00Z",
    can_remove: true,
  };
  const answer = (current: boolean | null) =>
    Response.json({ conversations: [{ ...subject, current }] });
  const api = rs.mocked(fetch);
  api
    .mockResolvedValueOnce(answer(true))
    .mockResolvedValueOnce(answer(null))
    .mockResolvedValueOnce(answer(false));
  const client = new QueryClient();
  function Wrapper({ children }: PropsWithChildren) {
    return (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
  }
  const { result, rerender, unmount } = renderHook(
    ({ writing }) => useConversationSharing("inventory", true, false, writing),
    { initialProps: { writing: false }, wrapper: Wrapper },
  );
  await waitFor(() => expect(result.current.entry?.current).toBe(true));
  rerender({ writing: true });
  expect(api).toHaveBeenCalledTimes(1);
  await act(async () => {
    await client.invalidateQueries({ queryKey: ["shared-conversations"] });
  });
  expect(api).toHaveBeenCalledTimes(2);
  expect(result.current.entry?.current).toBe(true);

  rerender({ writing: false });
  await waitFor(() => expect(result.current.entry?.current).toBe(false));
  expect(api).toHaveBeenCalledTimes(3);
  expect(api.mock.calls[2]?.[0]).toContain(
    "/api/shared-conversations/mine?thread_id=inventory",
  );
  unmount();
  client.clear();
});

test("the sharing dialog chooses fixed sentences rather than using server detail", () => {
  const { result } = renderHook(useSnapshotCopy, {
    wrapper: ({ children }) => (
      <I18nProvider initialLocale="en-US">{children}</I18nProvider>
    ),
  });
  const refusalCases = [
    ["finish-current-turn", "Wait for the reply to finish, then share."],
    [
      "snapshot-changed",
      "The conversation changed while this was open. Read what is shared again.",
    ],
    ["conversation-empty", "This conversation has no messages to share."],
    [
      "snapshot-file-count",
      "A shared copy can hold up to 64 files. This conversation returned more.",
    ],
    ["snapshot-message-count", "A shared copy can hold up to 10,000 messages."],
    [
      "snapshot-file-limit",
      "One of the files is larger than 20 MB, the most a shared copy can hold for one file.",
    ],
    [
      "snapshot-total-limit",
      "The files are larger than 100 MB together, the most a shared copy can hold.",
    ],
    [
      "snapshot-manifest-limit",
      "This conversation is too long to share as one copy.",
    ],
    [
      "snapshot-transcript-limit",
      "This conversation is too long to share as one copy.",
    ],
    ["snapshot-limit", "This conversation is too long to share as one copy."],
    [
      "snapshot-path-limit",
      "A file's name or folder is too long to share. Rename it in the conversation, then share again.",
    ],
    [
      "snapshot-path-depth",
      "A file's name or folder is too long to share. Rename it in the conversation, then share again.",
    ],
    [
      "snapshot-source-path-limit",
      "A file's name or folder is too long to share. Rename it in the conversation, then share again.",
    ],
    [
      "snapshot-file-changed",
      "A file changed while it was being shared. Try again.",
    ],
    ["shared-busy", "Company shared is busy. Try again in a moment."],
    [
      "snapshot-file-conflict",
      "Another file is already in Company shared under that name. Ask an administrator to remove it.",
    ],
    [
      "unrecorded-file",
      "Another file is already in Company shared under that name. Ask an administrator to remove it.",
    ],
    [
      "conversation-unavailable",
      "This conversation cannot be found. It may have been deleted.",
    ],
  ];
  for (const [code, expected] of refusalCases) {
    const error = new SnapshotError(409, { code, message: "Internal answer" });
    expect(result.current.shareError(error)).toBe(expected);
  }
  expect(
    result.current.shareError(
      new SnapshotError(409, {
        message: "Internal answer",
      }),
    ),
  ).toBe(
    "The conversation changed while it was being shared. Close this and try again.",
  );
  expect(
    result.current.shareError(
      new SnapshotError(409, {
        code: "snapshot-file-conflict",
        publisher: "Drew Patel",
        message: "Internal answer",
      }),
    ),
  ).toBe(
    "Drew Patel already shared a different file under that name. Ask them or an administrator to remove it.",
  );
  expect(
    result.current.shareError(new SnapshotError(500, "Internal answer")),
  ).toBe(
    "The conversation could not be shared, and nothing was changed. Try again.",
  );
});

test("a preserved older copy offers the shared-conversation list instead of Undo", async () => {
  const api = rs.mocked(fetch);
  api.mockImplementation(async (input, init) => {
    if (init?.method === "POST") {
      return Response.json({
        publication_id: "new-copy",
        created_publication_ids: ["new-copy"],
        undo_receipt: "undo-current-only",
        already_shared: false,
        earlier_copy_kept: true,
      });
    }
    if (
      (input instanceof Request ? input.url : input.toString()).includes(
        "/draft",
      )
    ) {
      return Response.json({
        title: "Quarterly stock check",
        snapshot: "frozen-reply",
        message_count: 3,
        files: [],
        already_shared: false,
        publication_id: null,
        replaces: {
          publication_id: "old-copy",
          published_at: "2026-09-30T16:00:00Z",
        },
      });
    }
    return Response.json({ conversations: [] });
  });
  const close = rs.fn();
  function Share() {
    const returnFocus = useRef<HTMLButtonElement>(null);
    const sharing = useConversationSharing("inventory", true, true, false);
    return (
      <ConversationShareDialog
        thread="inventory"
        canExport={false}
        open
        removing={false}
        close={close}
        sharing={sharing}
        returnFocus={returnFocus}
      />
    );
  }
  renderSynth(<Share />);
  const share = await screen.findByRole("button", { name: /^Share$/ });
  await waitFor(() => expect(share).toHaveProperty("disabled", false));
  fireEvent.click(share);
  await waitFor(() => expect(close).toHaveBeenCalledTimes(1));
  expect(toast.success).toHaveBeenCalledExactlyOnceWith(
    "Shared again. The earlier copy could not be removed and is still in Company shared.",
    expect.objectContaining({
      action: expect.objectContaining({ label: "Open Shared conversations" }),
    }),
  );
});

test("only a marked chat warns that its shared copy remains when the chat is deleted", () => {
  const sentence =
    "The copy shared with everyone stays in Company shared until you remove it there.";
  function ListRow({ hasCopy }: { hasCopy: boolean }) {
    const opener = useRef<HTMLButtonElement>(null);
    const [open, setOpen] = useState(false);
    const entry = {
      id: "inventory",
      title: "Stock count",
      href: "/workspace/chats/inventory",
      source: null,
      hasSharedCopy: hasCopy,
    };
    return (
      <>
        <ul>
          <ConversationLink
            entry={entry}
            onOptions={(_, button) => {
              opener.current = button;
              setOpen(true);
            }}
          />
        </ul>
        {open && (
          <ChatListOptions
            entry={entry}
            opener={opener}
            close={() => setOpen(false)}
            focusAfterDelete={rs.fn()}
          />
        )}
      </>
    );
  }
  const view = renderSynth(<ListRow hasCopy />);
  expect(
    screen.getByRole("link", { name: /Stock count.*Shared with everyone/ }),
  ).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "More for Stock count" }));
  fireEvent.click(screen.getByRole("button", { name: "Delete…" }));
  expect(screen.getByText(sentence)).toBeDefined();

  view.show(<ListRow hasCopy={false} />);
  expect(screen.queryByText(sentence)).toBeNull();
  expect(screen.queryByText("Shared with everyone")).toBeNull();
});

import { afterEach, expect, rs, test } from "@rstest/core";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";

import { ConversationFilePicker } from "@/components/workspace/chats/conversation-file-picker";
import { PersonalAttachmentAction } from "@/components/workspace/chats/personal-attachment-action";
import { PersonalAttachmentList } from "@/components/workspace/chats/personal-attachment-list";
import { enUS } from "@/core/i18n/locales/en-US";

let offered = true;
let unavailable = false;
let files: { name: string; path: string; size: number; modified: number }[] =
  [];
let busy = false,
  failed = false;
const retry = rs.fn();
rs.mock("@/core/i18n/hooks", () => ({
  useI18n: () => ({ t: enUS, locale: "en-US" }),
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonNames: () => new Map(),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "reader", role: "user" } }),
}));
rs.mock("@/core/features", () => ({
  useBranding: () => ({ administrator: false }),
  useStorage: () => ({
    state: unavailable ? "unavailable" : "off",
    reason: unavailable ? "inventory-unreadable" : null,
    known: true,
    own: "ready",
  }),
  useFeatures: (select: (f: unknown) => unknown) => ({
    data: select({
      file_browser: {
        versions: [1],
        storage_mode: "ordinary",
        operations: { personal: offered ? ["select"] : [] },
      },
    }),
  }),
}));
rs.mock("@/core/files", () => ({
  useMyFiles: () => ({
    data: { files },
    error: failed ? new Error("private failure") : null,
    isPending: busy,
    refetch: retry,
  }),
}));
const file = (name: string, modified = Date.now() / 1000) => ({
  name: name.split("/").at(-1)!,
  path: name,
  size: 86000,
  modified,
});
afterEach(() => {
  cleanup();
  rs.restoreAllMocks();
  unavailable = false;
  busy = false;
  failed = false;
  offered = true;
  files = [];
});
test("personal storage availability controls the third attachment action", () => {
  const open = rs.fn();
  offered = false;
  const view = render(<PersonalAttachmentAction open={open} />);
  expect(screen.queryByRole("button")).toBeNull();
  offered = true;
  view.rerender(<PersonalAttachmentAction open={open} disabled />);
  const action = screen.getByRole("button", { name: "From My files" });
  expect(action.hasAttribute("disabled")).toBe(true);
  view.rerender(<PersonalAttachmentAction open={open} />);
  fireEvent.click(action);
  expect(open).toHaveBeenCalledTimes(1);
});
test("folders appear before files, then the newest first with kind, size and day", () => {
  files = [file("old.txt", 1), file("Cost.xlsx"), file("Plans/info.md")];
  const enter = rs.fn();
  render(<PersonalAttachmentList folder="" enter={enter} select={rs.fn()} />);
  const rows = screen.getAllByRole("button");
  expect(rows.map((row) => row.getAttribute("aria-label"))).toEqual([
    "Plans",
    "Cost.xlsx",
    "old.txt",
  ]);
  expect(
    within(rows[1]!).getByText("Excel spreadsheet · 86 KB · Today"),
  ).toBeDefined();
  fireEvent.click(rows[0]!);
  expect(enter).toHaveBeenCalledWith("Plans");
});
test("loading, empty, failure and retry keep transport details out of the list", () => {
  const view = () => (
    <PersonalAttachmentList folder="" enter={rs.fn()} select={rs.fn()} />
  );
  busy = true;
  const result = render(view());
  expect(screen.getByRole("status")).toBeDefined();
  busy = false;
  result.rerender(view());
  expect(screen.getByText("Nothing is kept in My files yet.")).toBeDefined();
  failed = true;
  result.rerender(view());
  expect(screen.getByText("Your files could not be loaded.")).toBeDefined();
  expect(screen.queryByText("private failure")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(retry).toHaveBeenCalledTimes(1);
});
for (const large of [true, false]) {
  test(
    large
      ? "an oversize copy is refused before writing"
      : "a deleted file leaves the picker open",
    async () => {
      files = [file("Cost.xlsx")];
      const fetch = rs
        .spyOn(globalThis, "fetch")
        .mockImplementation(async () =>
          Response.json({ detail: "private failure" }, { status: 404 }),
        );
      const saved = rs.fn(),
        close = rs.fn();
      render(
        <ConversationFilePicker
          personal
          account="me"
          destination={{ threadId: "destination" }}
          agentReadAllowed={false}
          close={close}
          onSaved={saved}
          maxBytes={large ? 100 : 100000}
        />,
      );
      fireEvent.click(await screen.findByRole("button", { name: "Cost.xlsx" }));
      await screen.findByText(
        large
          ? "The file exceeds the attachment limit."
          : "Access changed or the file is unavailable.",
      );
      expect(screen.getByRole("dialog")).toBeDefined();
      expect(fetch).toHaveBeenCalledTimes(large ? 0 : 1);
      expect(saved).not.toHaveBeenCalled();
      expect(close).not.toHaveBeenCalled();
    },
  );
}

test("unavailable storage uses the Files explanation", () => {
  unavailable = true;
  render(<PersonalAttachmentList folder="" enter={rs.fn()} select={rs.fn()} />);
  expect(
    screen.getByText(
      /Files are not available right now: the storage could not be read/,
    ),
  ).toBeDefined();
  expect(screen.queryByRole("list")).toBeNull();
});

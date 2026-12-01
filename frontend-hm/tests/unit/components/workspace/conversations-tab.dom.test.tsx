import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen, waitFor } from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "reader", system_role: "user", permissions: ["threads:read"] },
  }),
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: (id: string) => (id === "kim" ? "Kim" : null),
}));
rs.mock("@/core/agent-instances/synths", { spy: true });

import { ConversationsTab } from "@/components/workspace/instances/conversations-tab";
import * as synths from "@/core/agent-instances/synths";
import { enUS } from "@/core/i18n/locales/en-US";

import { synthView } from "../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const copy = enUS.synths.conversations;
const show = (overrides: Partial<synths.SynthView> = {}) =>
  renderSynth(<ConversationsTab instance={synthView(overrides)} />);
const row: synths.SynthConversation = {
  thread_id: "thread",
  requester_id: "reader",
  title: null,
  updated_at: "2026-10-15T12:00:00Z",
  running: false,
  participant_count: 1,
  participant_ids: ["reader"],
};
const answer = (...conversations: synths.SynthConversation[]) =>
  rs
    .mocked(synths.listSynthConversations)
    .mockResolvedValueOnce({ conversations });
beforeEach(() => {
  rs.mocked(synths.listSynthConversations)
    .mockReset()
    .mockResolvedValue({ conversations: [row] });
});
afterEach(cleanSynth);

test("shows who is in each conversation, the reader first, and that only they can read it", async () => {
  answer(
    { ...row, thread_id: "alone" },
    {
      ...row,
      thread_id: "pair",
      title: "Research",
      participant_count: 2,
      participant_ids: ["kim", "reader"],
      running: true,
    },
    {
      ...row,
      thread_id: "many",
      title: "Planning",
      participant_count: 5,
      participant_ids: ["kim", "lee", "reader"],
    },
  );
  show({ access: "shared", owner_id: "kim" });
  await screen.findByRole("link", { name: "Untitled conversation" });
  expect(screen.getByText(copy.people(null, 0))).toBeDefined();
  expect(screen.getByText("You and Kim")).toBeDefined();
  expect(screen.getByText("You, Kim and 3 others")).toBeDefined();
  expect(screen.getByText("Working")).toBeDefined();
  expect(screen.getByText(copy.note)).toBeDefined();
  // A conversation leaves a person's lists from inside it and nowhere else.
  expect(
    screen.getAllByRole("button").map((button) => button.textContent),
  ).toEqual(["Refresh"]);
  expect(
    screen.getByRole("link", { name: "Research" }).getAttribute("href"),
  ).toBe("/workspace/chats/pair");
});
test("says nothing about people for a private synth", async () => {
  show({ sharing: "private", shared_count: 0 });
  await screen.findByRole("link", { name: "Untitled conversation" });
  expect(screen.queryByText(copy.note)).toBeNull();
});
test("says when there is no conversation yet", async () => {
  answer();
  show();
  await screen.findByText(copy.empty("Nova"));
});
test("failed requests show localized copy and refresh on request", async () => {
  rs.mocked(synths.listSynthConversations).mockRejectedValueOnce(
    new Error("private detail"),
  );
  show();
  await screen.findByText(
    "Conversations could not be loaded. Refresh to try again.",
  );
  expect(screen.queryByText("private detail")).toBeNull();
  fireEvent.click(screen.getAllByRole("button", { name: "Refresh" })[0]!);
  await screen.findByRole("link", { name: "Untitled conversation" });
});
test("pages exactly fifty conversations without replacing the first page", async () => {
  answer(
    ...Array.from({ length: 50 }, (_, i) => ({
      ...row,
      thread_id: `first-${i}`,
      title: `First ${i}`,
    })),
  );
  answer({ ...row, thread_id: "last", title: "Last" });
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Load more" }));
  await screen.findByRole("link", { name: "Last" });
  expect(screen.getByRole("link", { name: "First 0" })).toBeDefined();
  expect(rs.mocked(synths.listSynthConversations).mock.calls[1]![1]).toBe(50);
  await waitFor(() =>
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull(),
  );
});

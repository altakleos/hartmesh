import type { Message } from "@langchain/langgraph-sdk";
import { afterEach, expect, test, rs } from "@rstest/core";
import { screen, within } from "@testing-library/react";
import type { ReactNode } from "react";

rs.mock("@/components/ai-elements/conversation", () => ({
  ConversationScrollButton: () => null,
  Conversation: ({ children }: { children: ReactNode }) => (
    <div>{children}</div>
  ),
  ConversationContent: ({ children }: { children: ReactNode }) => (
    <div>{children}</div>
  ),
}));
rs.mock("@/components/workspace/messages/virtual-message-list", () => ({
  VirtualMessageList: ({
    groups,
    renderGroup,
  }: {
    groups: MessageGroup[];
    renderGroup: (group: MessageGroup, index: number) => ReactNode;
  }) => (
    <ol>
      {groups.map((group, index) => (
        <li key={`${group.type}:${group.id}`}>{renderGroup(group, index)}</li>
      ))}
    </ol>
  ),
}));
rs.mock("@/components/workspace/messages/markdown-content", () => ({
  MarkdownContent: ({ content }: { content: string }) => <p>{content}</p>,
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => null,
  usePersonNames: (ids: string[]) =>
    new Map(ids.map((id) => [id, id === "ana" ? "Ana" : "Ben"])),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "ben" } }),
}));
rs.mock("@/core/threads/hooks", () => ({
  ...rs.requireActual<typeof threadHooks>("@/core/threads/hooks"),
  useRunDetail: () => ({ data: undefined, isError: false }),
}));

import { MessageList } from "@/components/workspace/messages/message-list";
import { additionsOf } from "@/core/agent-instances/conversation-notices";
import { enUS } from "@/core/i18n/locales/en-US";
import type { MessageGroup } from "@/core/messages/utils";
import type * as threadHooks from "@/core/threads/hooks";

import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

type Props = React.ComponentProps<typeof MessageList>;
const human = (id: string, text: string, sender?: string, run = "run") =>
  ({
    id,
    type: "human",
    content: text,
    run_id: run,
    additional_kwargs: sender
      ? { sender_id: sender, sender_name: sender === "ana" ? "Ana" : "Ben" }
      : {},
  }) as unknown as Message;
const reply = (id: string, text: string) =>
  ({ id, type: "ai", content: text }) as Message;
function show(messages: Message[], props: Partial<Props> = {}) {
  return renderSynth(
    <MessageList
      threadId="thread"
      synthReader="ben"
      canEdit
      canRegenerate
      onRegenerateMessage={rs.fn()}
      onEditAndRegenerateMessage={rs.fn()}
      onBranchTurn={rs.fn()}
      canBranch
      {...props}
      thread={
        {
          messages,
          isLoading: false,
          isThreadLoading: false,
          values: {},
          getMessagesMetadata: () => undefined,
        } as unknown as Props["thread"]
      }
    />,
  );
}
const rows = () => screen.getAllByRole("listitem").map((row) => within(row));
const offers = (name: string) => screen.queryAllByRole("button", { name });
const EDIT = enUS.common.editAndRerun;
const REGENERATE = enUS.common.regenerate;
const BRANCH = enUS.common.branch;
afterEach(cleanSynth);

test("each message of a synth's conversation names its sender, and none is named from anything but the stamp", () => {
  show([
    human("1", "Hello", "ana"),
    reply("2", "Hi Ana"),
    human("3", "And me", "ben"),
    reply("4", "Hi Ben"),
    human("5", "From before"),
  ]);
  expect(
    screen
      .getAllByTestId("message-sender")
      .map((element) => element.textContent),
  ).toEqual(["Ana", enUS.people.you]);
});
test("an ordinary chat names no senders", () => {
  show([human("1", "Hello", "ana")], { synthReader: undefined });
  expect(screen.queryByTestId("message-sender")).toBeNull();
});
test("a person edits and repeats only their own message and its answer", () => {
  let view = show([human("1", "Hello", "ben"), reply("2", "Hi Ben")]);
  expect(offers(EDIT)).toHaveLength(1);
  expect(offers(REGENERATE)).toHaveLength(1);
  view.unmount();
  view = show([human("1", "Hello", "ana"), reply("2", "Hi Ana")]);
  expect(offers(EDIT)).toHaveLength(0);
  expect(offers(REGENERATE)).toHaveLength(0);
  expect(offers(BRANCH)).toHaveLength(1);
});
test("in a branch the copied messages of others, and those without a stamp, are nobody's to change", () => {
  for (const [sender, offered] of [
    ["ana", 0],
    [undefined, 0],
    ["ben", 1],
  ] as const) {
    const view = show([
      human("1", "Hello", sender, "branch-seed-1"),
      reply("2", "Hi"),
    ]);
    expect(offers(EDIT)).toHaveLength(offered);
    expect(offers(REGENERATE)).toHaveLength(offered);
    view.unmount();
  }
});
test("no branch is offered where none can be made", () => {
  show([human("1", "Hello", "ben"), reply("2", "Hi Ben")], {
    onBranchTurn: undefined,
  });
  expect(offers(BRANCH)).toHaveLength(0);
});
test("that somebody was added stands between the messages at its time and is no message", () => {
  const time = (minute: number) => Date.UTC(2026, 10, 1, 9, minute);
  show(
    [
      human("1", "Hello", "ana"),
      reply("2", "Hi Ana"),
      human("3", "And me", "ben"),
    ],
    {
      notices: additionsOf([
        {
          user_id: "ben",
          added_by: "ana",
          added_at: new Date(time(5)).toISOString(),
        },
      ]),
      messageTimes: new Map([
        ["1", time(1)],
        ["2", time(2)],
        ["3", time(9)],
      ]),
    },
  );
  const line = enUS.synths.conversation.added("Ana", "Ben");
  expect(rows().map((row) => row.queryByText(line) !== null)).toEqual([
    false,
    false,
    true,
  ]);
});

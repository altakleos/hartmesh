import type { Message } from "@langchain/langgraph-sdk";
import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

import { ServiceLeftOutNotice } from "@/components/workspace/connections/service-notices";
import {
  ThreadContext,
  type ThreadContextType,
} from "@/components/workspace/messages/context";
import { MessageList } from "@/components/workspace/messages/message-list";
import { I18nProvider } from "@/core/i18n/context";
import type { MessageGroup } from "@/core/messages/utils";

rs.mock("@/core/artifact-views/report-presentation", () => ({
  reportTurns: () => ({ byGroup: new Map(), turns: [] }),
  useReportDocuments: () => ({ documents: [], pendingPaths: new Set() }),
}));
rs.mock("@/components/workspace/messages/message-group", () => ({
  MessageGroup: () => null,
  getMessageGroupReasoningMessage: () => undefined,
}));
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
    <div>
      {groups.map((group, index) => (
        <div key={`${group.type}:${group.id}`}>{renderGroup(group, index)}</div>
      ))}
    </div>
  ),
}));
// The item mounts the notice for an answer exactly as the real item does.
rs.mock("@/components/workspace/messages/message-list-item", () => ({
  MessageListItem: ({ message }: { message: Message }) =>
    message.type === "ai" ? (
      <ServiceLeftOutNotice answerId={message.id} />
    ) : null,
}));
rs.mock("@/components/workspace/messages/subtask-card", () => ({
  SubtaskCard: () => null,
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "reader", system_role: "user" } }),
}));
rs.mock("@/core/connections/api", () => ({
  loadConnections: rs.fn(() => new Promise(() => undefined)),
}));
rs.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

afterEach(cleanup);

const HELD_BACK = "Sample Suite held back 2 messages under a company policy.";

const SIDE_MESSAGES = [
  { id: "ask", type: "human", content: "Any mail from the printers?" },
  {
    id: "search",
    type: "ai",
    content: "",
    tool_calls: [{ id: "c1", name: "sample-mail_search", args: {} }],
  },
  {
    id: "found",
    type: "tool",
    tool_call_id: "c1",
    name: "sample-mail_search",
    content: "No messages.",
    artifact: {
      service_notice: {
        kind: "left_out",
        service_id: "sample-mail",
        vendor: "Sample Suite",
        lines: [{ en: HELD_BACK, zh: HELD_BACK }],
        admin: null,
      },
    },
  },
  { id: "answer", type: "ai", content: "Nothing I can read." },
] as unknown as Message[];

function thread(messages: Message[]) {
  return {
    messages,
    isLoading: false,
    isThreadLoading: false,
    values: {},
    getMessagesMetadata: () => undefined,
  } as unknown as React.ComponentProps<typeof MessageList>["thread"];
}

describe("held-back items in a message list", () => {
  it("follow the list's own thread, as in the side panel", async () => {
    // The page's thread has no notice; the side panel hands the list its own.
    const page = { thread: thread([]) } as unknown as ThreadContextType;
    await act(async () => {
      render(
        <I18nProvider initialLocale="en-US" productName="Workbench">
          <QueryClientProvider client={new QueryClient()}>
            <ThreadContext.Provider value={page}>
              <MessageList threadId="side" thread={thread(SIDE_MESSAGES)} />
            </ThreadContext.Provider>
          </QueryClientProvider>
        </I18nProvider>,
      );
    });
    expect(await screen.findByText(HELD_BACK)).toBeDefined();
  });
});

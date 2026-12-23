import type { Message } from "@langchain/langgraph-sdk";
import { afterEach, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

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
rs.mock("@/components/ai-elements/conversation", () => ({
  useConversationScroll: () => null,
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
        <div key={group.id}>{renderGroup(group, index)}</div>
      ))}
    </div>
  ),
}));
rs.mock("@/components/workspace/artifacts", () => ({
  useArtifacts: () => ({ autoOpen: false, autoSelect: false }),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "reader", system_role: "user" } }),
}));

afterEach(cleanup);

const ask = (id: string) => ({ id, type: "human", content: "Which day?" });
const answer = (id: string, thought: string, content = "", extra = {}) => ({
  id,
  type: "ai",
  content,
  additional_kwargs: { reasoning_content: thought },
  ...extra,
});

function list(messages: object[], isLoading = false) {
  const thread = {
    messages: messages as Message[],
    isLoading,
    isThreadLoading: false,
    values: {},
    getMessagesMetadata: () => undefined,
  } as unknown as React.ComponentProps<typeof MessageList>["thread"];
  return (
    <I18nProvider initialLocale="en-US" productName="Workbench">
      <QueryClientProvider client={client}>
        <ThreadContext.Provider
          value={{ thread } as unknown as ThreadContextType}
        >
          <MessageList threadId="visit" thread={thread} />
        </ThreadContext.Provider>
      </QueryClientProvider>
    </I18nProvider>
  );
}
const client = new QueryClient({
  defaultOptions: { queries: { enabled: false } },
});
const triggers = () =>
  screen.getAllByRole("button", { name: /^(?:Reasoning|Thinking)$/ });
const expanded = () =>
  triggers().map((button) => button.getAttribute("aria-expanded"));

it("starts closed, while an answer is written and once it is there", () => {
  const view = render(list([ask("a"), answer("one", "Trains first.")], true));
  expect(expanded()).toEqual(["false"]);
  view.rerender(list([ask("a"), answer("one", "Trains first.", "Tuesday.")]));
  expect(expanded()).toEqual(["false"]);
  expect(screen.queryByText("Trains first.")).toBeNull();
});

it("keeps what the reader opened, and the focus, when the answer ends", () => {
  const view = render(list([ask("a"), answer("one", "Trains first.")], true));
  triggers()[0]!.focus();
  fireEvent.click(triggers()[0]!);
  expect(expanded()).toEqual(["true"]);
  view.rerender(
    list([ask("a"), answer("one", "Trains first.", "Tuesday.")], true),
  );
  expect(expanded()).toEqual(["true"]);
  view.rerender(list([ask("a"), answer("one", "Trains first.", "Tuesday.")]));
  expect(expanded()).toEqual(["true"]);
  expect(document.activeElement).toBe(triggers()[0]);

  // The next answer is another one: closed, and it takes no focus.
  view.rerender(
    list(
      [
        ask("a"),
        answer("one", "Trains first.", "Tuesday."),
        ask("b"),
        answer("two", "Now the hotel."),
      ],
      true,
    ),
  );
  expect(expanded()).toEqual(["true", "false"]);
  fireEvent.click(triggers()[0]!);
  expect(expanded()).toEqual(["false", "false"]);
});

it("opens and closes the reasoning of a message without an id", () => {
  const unnamed = { id: undefined };
  render(list([ask("a"), answer("one", "Trains first.", "Tuesday.", unnamed)]));
  fireEvent.click(triggers()[0]!);
  expect(expanded()).toEqual(["true"]);
  expect(screen.getByText("Trains first.")).toBeTruthy();
  fireEvent.click(triggers()[0]!);
  expect(expanded()).toEqual(["false"]);
});

it("does not open the next thought of the same turn", () => {
  const first = answer("one", "Trains first.");
  const view = render(list([ask("a"), first], true));
  fireEvent.click(triggers()[0]!);
  const called = answer("one", "Trains first.", "", {
    tool_calls: [{ id: "c", name: "ls", args: { path: "/" } }],
  });
  const result = { id: "r", type: "tool", tool_call_id: "c", content: "-" };
  view.rerender(
    list([ask("a"), called, result, answer("two", "Now the hotel.")], true),
  );
  expect(expanded()).toEqual(["false"]);
  expect(screen.queryByText("Now the hotel.")).toBeNull();
});

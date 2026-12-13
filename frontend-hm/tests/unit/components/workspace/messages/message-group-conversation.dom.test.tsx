import type { Message } from "@langchain/langgraph-sdk";
import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

const state = rs.hoisted(() => ({
  select: rs.fn(),
  setOpen: rs.fn(),
  role: "user",
  viewer: "reader",
  events: rs.fn(),
}));
rs.mock("@/components/workspace/connections/reconnect-cards", () => ({
  ReconnectCards: ({ cards }: { cards: { service_name: string }[] }) => (
    <aside>{cards.map((c) => c.service_name).join(", ")}</aside>
  ),
}));
rs.mock("@/components/workspace/artifacts", () => ({
  useArtifacts: () => ({
    select: state.select,
    setOpen: state.setOpen,
    autoOpen: true,
    autoSelect: true,
    selectedArtifact: null,
  }),
}));
rs.mock("@/components/workspace/browser-view", () => ({
  useMaybeBrowserView: () => null,
}));
rs.mock("@/components/workspace/messages/markdown-content", () => ({
  MarkdownContent: () => null,
}));
rs.mock("@/core/agent-instances/api", () => ({
  request: state.events,
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: state.viewer, system_role: state.role } }),
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => "Jordan",
}));
// Happy DOM 21 rejects a cancelled animation's `finished` promise, which Motion
// leaves unhandled; this suite checks content and state, not the flip animation.
rs.mock("@/components/workspace/flip-display", () => ({
  FlipDisplay: (props: Parameters<typeof StaticFlipDisplay>[0]) => (
    <StaticFlipDisplay {...props} />
  ),
}));

import {
  ConversationFilesContext,
  type ConversationFilesState,
} from "@/components/workspace/chats/conversation-files";
import { MessageGroup } from "@/components/workspace/messages/message-group";
import { I18nProvider } from "@/core/i18n/context";

import { synthDetail } from "../../../../fixtures/synth";
import { FlipDisplay as StaticFlipDisplay } from "../../../helpers/flip-display";
const binding = {
  id: "a".repeat(32),
  name: "Researcher",
  status: "active" as const,
  requester_id: "reader",
};
const write: Message = {
  id: "write",
  type: "ai",
  content: "",
  tool_calls: [
    {
      id: "call",
      name: "write_file",
      args: {
        path: "/mnt/user-data/outputs/report.md",
        content: "# Report",
        description: "Draft report",
      },
    },
  ],
};
function show(
  value: ConversationFilesState,
  messages: Message[] = [write],
  isLoading = true,
) {
  const client = new QueryClient();
  return render(
    <MessageGroup
      messages={messages}
      threadId="thread"
      isLoading={isLoading}
    />,
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>
          <I18nProvider initialLocale="en-US">
            <ConversationFilesContext.Provider value={value}>
              {children}
            </ConversationFilesContext.Provider>
          </I18nProvider>
        </QueryClientProvider>
      ),
    },
  );
}
test("blocked sites remain visible below collapsed command steps and repeated hosts appear once", () => {
  const messages: Message[] = [];
  for (const [index, host] of [
    "example.test",
    "example.test",
    "other.test",
  ].entries()) {
    messages.push({
      type: "ai",
      id: `call-${index}`,
      content: "",
      tool_calls: [
        { id: `tool-${index}`, name: "bash", args: { command: "read site" } },
      ],
    });
    messages.push({
      type: "tool",
      id: `result-${index}`,
      tool_call_id: `tool-${index}`,
      name: "bash",
      content: "Denied",
      artifact: { sandbox_network_denied: { host, port: 443 } },
    });
  }
  show({ locked: true, sentence: null, agent: binding }, messages, false);
  expect(screen.getAllByText(/Researcher could not reach/)).toHaveLength(2);
  expect(
    screen.getByText(/Researcher could not reach example.test/).textContent,
  ).toContain("Ask Jordan");
  expect(screen.getByTestId("network-denials").closest("[hidden]")).toBeNull();
});
test.each([
  [synthDetail({ name: "Researcher" }), "in a conversation of your own"],
  [
    synthDetail({ name: "Researcher", access: "shared", owner_id: null }),
    "Ask an administrator to assign an owner to Researcher",
  ],
])(
  "blocked-site guidance fits the owner and a synth without one",
  (detail, sentence) => {
    const messages: Message[] = [
      {
        type: "ai",
        id: "command",
        content: "",
        tool_calls: [
          { id: "tool", name: "bash", args: { command: "read site" } },
        ],
      },
      {
        type: "tool",
        id: "result",
        tool_call_id: "tool",
        name: "bash",
        content: "Denied",
        artifact: {
          sandbox_network_denied: { host: "example.test", port: 443 },
        },
      },
    ];
    show(
      {
        locked: true,
        sentence: null,
        agent: binding,
        detail,
        providerLabel: "Provider",
      },
      messages,
      false,
    );
    expect(screen.getByTestId("network-denials").textContent).toContain(
      sentence,
    );
    expect(document.body.textContent).not.toContain("manager");
  },
);
test("the synth's own save names the file, and a refused save does not claim it", () => {
  const saving = (content: string, library_path?: string): Message[] => [
    {
      type: "ai",
      id: "save",
      content: "",
      tool_calls: [
        {
          id: "save-call",
          name: "save_to_library",
          args: {
            path: "/mnt/spaces/home/conversations/thread/outputs/notes.md",
          },
        },
      ],
    },
    {
      type: "tool",
      id: "saved",
      tool_call_id: "save-call",
      name: "save_to_library",
      content,
      ...(library_path && { artifact: { library_path } }),
    },
  ];
  const view = show(
    { locked: false, sentence: null, agent: binding },
    saving("Any text", "reports/notes (2).md"),
    false,
  );
  expect(
    screen.getByText("Researcher saved notes (2).md to the library."),
  ).toBeDefined();
  view.unmount();
  // The text of the result is never read, whatever it says.
  show(
    { locked: false, sentence: null, agent: binding },
    saving("Saved to the library as /mnt/spaces/home/library/notes.md."),
    false,
  );
  expect(screen.queryByText(/Researcher saved/)).toBeNull();
});
const sampleMailCall = {
  id: "request",
  type: "ai",
  content: "",
  run_id: "run",
  tool_calls: [{ id: "call", name: "my_sample_mail_read_message", args: {} }],
} as Message;
const sampleMailReceipt = {
  seq: 1,
  content: {
    changes: {
      call_id: "call",
      scope: "personal",
      owner_user_id: "sender",
      service_name: "Sample Mail",
      outcome: "made",
    },
  },
};
function savedCall(content: Message["content"], callId = "call"): Message[] {
  return [
    sampleMailCall,
    { type: "tool", id: "result", tool_call_id: callId, content },
  ];
}

test.each([
  { kind: "text", content: "Done" },
  { kind: "empty", content: [] },
  {
    kind: "image-only",
    content: [
      {
        type: "image_url" as const,
        image_url: "https://example.test/screenshot.png",
      },
    ],
  },
])(
  "a saved synth call with a $kind result names the account for each viewer",
  async ({ content }) => {
    state.events.mockResolvedValue([sampleMailReceipt]);
    for (const [viewer, label] of [
      ["sender", "Used your Sample Mail"],
      ["reader", "Used Jordan's Sample Mail"],
    ] as const) {
      state.viewer = viewer;
      const view = show(
        { locked: false, sentence: null, agent: binding },
        savedCall(content),
        false,
      );
      expect(await screen.findByText(label)).toBeDefined();
      expect(state.events).toHaveBeenCalledWith(
        expect.stringContaining(
          "/api/threads/thread/runs/run/events?event_types=middleware%3Aconnection_call",
        ),
        expect.anything(),
      );
      view.unmount();
    }
  },
);
test("a synth shows attribution once its own tool result arrives", async () => {
  state.events.mockResolvedValue([sampleMailReceipt]);
  const view = show(
    { locked: false, sentence: null, agent: binding },
    savedCall([], "other"),
    true,
  );
  expect(state.events).not.toHaveBeenCalled();
  view.rerender(
    <MessageGroup
      messages={savedCall([])}
      threadId="thread"
      isLoading={false}
    />,
  );
  expect(await screen.findByText("Used Jordan's Sample Mail")).toBeDefined();
});
test("an ordinary chat does not fetch synth connection receipts", () => {
  show(
    { locked: false, sentence: null, agent: null },
    savedCall("Done"),
    false,
  );
  expect(state.events).not.toHaveBeenCalled();
});
beforeEach(() => {
  state.viewer = "reader";
  state.events.mockReset().mockResolvedValue([]);
  state.select.mockReset();
  state.setOpen.mockReset();
});
afterEach(cleanup);
test.each([
  { locked: true, sentence: null, agent: null },
  { locked: true, sentence: "Ask a manager.", agent: binding },
  { locked: false, sentence: null, agent: binding },
])(
  "withheld artifact views cannot auto-open or open on write steps: %j",
  async (access) => {
    show(access);
    await new Promise((resolve) => setTimeout(resolve, 150));
    expect(state.select).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("/mnt/user-data/outputs/report.md"));
    expect(state.select).not.toHaveBeenCalled();
  },
);
test("ordinary write steps retain automatic opening", async () => {
  show({ locked: false, sentence: null, agent: null });
  await new Promise((resolve) => setTimeout(resolve, 150));
  expect(state.select).toHaveBeenCalledTimes(1);
});
const browser: Message[] = [
  {
    type: "ai",
    id: "view",
    content: "",
    tool_calls: [{ id: "browser-call", name: "browser_snapshot", args: {} }],
  },
  {
    type: "tool",
    id: "result",
    tool_call_id: "browser-call",
    name: "browser_snapshot",
    content: "Captured",
    additional_kwargs: {
      browser_view: {
        screenshot: "/mnt/user-data/outputs/view.png",
        title: "Saved view",
      },
    },
  },
];
test("a historical browser screenshot makes no file request while inspection is locked", () => {
  show(
    { locked: true, sentence: "Ask a manager.", agent: binding },
    browser,
    false,
  );
  expect(document.querySelector("img")).toBeNull();
  expect(screen.getByText("Saved view").getAttribute("title")).toBe(
    "Ask a manager.",
  );
});
test("an inspector opens the historical screenshot as a file without opening a browser panel", () => {
  show({ locked: false, sentence: null, agent: binding }, browser, false);
  expect(
    screen.getByRole("link", { name: "Saved view" }).getAttribute("href"),
  ).toContain("/artifacts/mnt/user-data/outputs/view.png");
});

test.each([null, binding])(
  "places reconnect cards below both ordinary and synth conversation steps",
  (agent) => {
    show(
      { agent, locked: false, sentence: null },
      [
        write,
        {
          type: "tool",
          tool_call_id: "call",
          id: "refused",
          name: "write_file",
          content: "Refused",
          artifact: {
            connection_card: {
              kind: "reconnect",
              scope: "company",
              owner_user_id: null,
              service_id: "crm",
              service_name: "CRM",
            },
          },
        },
      ],
      false,
    );
    expect(screen.getByText("CRM").closest("[hidden]")).toBeNull();
  },
);

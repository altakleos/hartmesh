import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { useContext, type ReactNode } from "react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "reader",
      permissions: [
        "agents:read",
        "agents:write",
        "memory:read",
        "memory:write",
      ],
    },
  }),
}));
rs.mock("@/core/features", () => ({
  useAgentInstances: () => ({
    known: true,
    enabled: true,
    execution: "ready",
    reason: null,
  }),
  useBranding: () => ({}),
  useStorage: () => null,
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => "Kim",
}));
// The real error class, so that a refusal is still read as one.
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  getInstanceMemory: rs.fn(),
  listInstanceMemoryItems: rs.fn(),
  clearInstanceMemory: rs.fn(),
  importInstanceMemory: rs.fn(),
  createInstanceFact: rs.fn(),
  deleteInstanceFact: rs.fn(),
  changeInstanceLifecycle: rs.fn(),
}));
rs.mock("@/core/agent-instances/synths", { spy: true });

import { LifecycleActionsProvider } from "@/components/workspace/instances/lifecycle-actions";
import { MemorySection } from "@/components/workspace/instances/memory-tab";
import * as api from "@/core/agent-instances/api";
import * as synths from "@/core/agent-instances/synths";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { I18nContext, I18nProvider } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import type { MemoryList, UserMemory } from "@/core/memory/types";

import { synthDetail } from "../../../fixtures/synth";

const part = { summary: "Remember this", updatedAt: "2026-10-01" };
const memory: UserMemory = {
  version: "1",
  lastUpdated: "2026-10-01",
  user: {
    workContext: part,
    personalContext: { ...part, summary: "" },
    topOfMind: { ...part, summary: "" },
  },
  history: {
    recentMonths: { ...part, summary: "" },
    earlierContext: { ...part, summary: "" },
    longTermBackground: { ...part, summary: "" },
  },
  facts: [
    {
      id: "fact-one",
      content: "Use concise updates",
      category: "preference",
      confidence: 1,
      createdAt: "2026-10-01",
      source: "manual",
    },
  ],
};
const page = (
  items: { id: string; content: string }[],
  more: Partial<MemoryList> = {},
): MemoryList => ({
  items: items.map((item) => ({ ...item, agent_name: null })),
  found: items.length,
  total: items.length,
  limit: 5000,
  full: [],
  next: null,
  ...more,
});
const listed = () => page(memory.facts);
const made = {
  item: { id: "made", agent_name: null, content: "Start on Mondays" },
  total: 2,
  revision: 2,
};
const gone = { item: null, total: 0, revision: 3 };
const clients: QueryClient[] = [];
/** The Chinese texts as they stand in the locale file. */
function InChinese({ on, children }: { on: boolean; children: ReactNode }) {
  const value = useContext(I18nContext)!;
  return (
    <I18nContext.Provider
      value={on ? { ...value, locale: "zh-CN", t: zhCN } : value}
    >
      {children}
    </I18nContext.Provider>
  );
}
function show(overrides: Partial<SynthDetail> = {}, chinese = false) {
  const client = new QueryClient();
  clients.push(client);
  const instance = synthDetail({
    name: "Researcher",
    generation: 1,
    ...overrides,
  });
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider initialLocale="en-US">
        <InChinese on={chinese}>
          <FileActionLifetimeProvider>
            <LifecycleActionsProvider
              instance={instance}
              operations={[]}
              refresh={rs.fn()}
            >
              <MemorySection instance={instance} />
            </LifecycleActionsProvider>
          </FileActionLifetimeProvider>
        </InChinese>
      </I18nProvider>
    </QueryClientProvider>,
  );
}
beforeEach(() => {
  rs.mocked(api.getInstanceMemory).mockReset().mockResolvedValue(memory);
  rs.mocked(api.listInstanceMemoryItems)
    .mockReset()
    .mockResolvedValue(listed());
  rs.mocked(api.clearInstanceMemory).mockReset().mockResolvedValue({});
  rs.mocked(api.importInstanceMemory).mockReset().mockResolvedValue({});
  rs.mocked(api.createInstanceFact).mockReset().mockResolvedValue(made);
  rs.mocked(api.deleteInstanceFact).mockReset().mockResolvedValue(gone);
  rs.mocked(api.changeInstanceLifecycle).mockReset().mockResolvedValue({
    instance: synthDetail(),
    complete: true,
    operation_id: "token",
  });
  rs.mocked(synths.getSynthDefinition).mockReset().mockResolvedValue({
    revision: "revision",
    brief: "Read the reports.",
    settings: {},
  });
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
});
test("shows the owner what the synth remembers, and no summary, which a synth does not keep", async () => {
  show();
  await screen.findByText("Use concise updates");
  expect(
    screen.getByText(enUS.agentInstances.memoryNotice("Researcher")),
  ).toBeDefined();
  expect(screen.queryByText("Remember this")).toBeNull();
});
test("shows nothing of the memory to anyone but the owner, and reads none", async () => {
  const view = show({ access: "shared" });
  expect(view.container.textContent).toBe("");
  expect(api.listInstanceMemoryItems).not.toHaveBeenCalled();
});
test("a synth that lost its owner, or whose owner changed meanwhile, says so in place of its memory", async () => {
  rs.mocked(api.listInstanceMemoryItems).mockRejectedValue(
    new api.InstanceApiError(409, "DIAGNOSTIC", "ownerless"),
  );
  const view = show();
  await screen.findByText(enUS.synths.refusals.ownerless("Researcher"));
  view.unmount();
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(listed());
  rs.mocked(api.deleteInstanceFact).mockRejectedValueOnce(
    new api.InstanceApiError(403, "DIAGNOSTIC", "not-owner"),
  );
  show();
  fireEvent.click(
    await screen.findByRole("button", {
      name: enUS.agentInstances.removeFact,
    }),
  );
  confirmRemoval();
  await screen.findByText(
    enUS.synths.refusals["not-owner"]("Researcher", "Kim"),
  );
  expect(document.body.textContent).not.toContain("DIAGNOSTIC");
});
test("the switch saves the memory setting with the brief as it is", async () => {
  show();
  const toggle = await screen.findByRole<HTMLButtonElement>("switch", {
    name: enUS.synths.settings.memorySwitch("Researcher"),
  });
  await waitFor(() => expect(toggle.disabled).toBe(false));
  expect(toggle.getAttribute("aria-checked")).toBe("true");
  fireEvent.click(toggle);
  await waitFor(() =>
    expect(api.changeInstanceLifecycle).toHaveBeenCalledOnce(),
  );
  expect(
    rs.mocked(api.changeInstanceLifecycle).mock.calls[0]![1],
  ).toMatchObject({
    action: "adopt",
    brief: "Read the reports.",
    settings: { memory_enabled: false },
    only_if_idle: true,
  });
});
test("says that memory is off and keeps what is stored readable", async () => {
  show({ memory_enabled: false });
  expect(screen.getByText(enUS.synths.memory.off("Researcher"))).toBeDefined();
  await screen.findByText("Use concise updates");
});
test("a paused synth's memory can be read and not changed", async () => {
  show({ status: "suspended" });
  await screen.findByText("Use concise updates");
  expect(screen.getByRole<HTMLButtonElement>("switch").disabled).toBe(true);
  expect(screen.queryByRole("button", { name: "Add fact" })).toBeNull();
});
test("clear memory requires its own action-specific confirmation", async () => {
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Clear memory" }));
  expect(api.clearInstanceMemory).not.toHaveBeenCalled();
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).getByText("Clear Researcher's memory?")).toBeDefined();
  expect(
    within(dialog).getByText(
      "This removes 1 fact. It cannot be undone. Researcher's conversations, library and tasks are not touched.",
    ),
  ).toBeDefined();
  fireEvent.click(within(dialog).getByRole("button", { name: "Clear memory" }));
  await waitFor(() => expect(api.clearInstanceMemory).toHaveBeenCalledOnce());
});
test("after a failed clearing the memory is read again, so nothing that is gone stays on screen", async () => {
  rs.mocked(api.clearInstanceMemory).mockRejectedValueOnce(
    new api.InstanceApiError(500, "DIAGNOSTIC"),
  );
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Clear memory" }));
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(page([]));
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", {
      name: "Clear memory",
    }),
  );
  await waitFor(() =>
    expect(screen.queryByText("Use concise updates")).toBeNull(),
  );
  expect(screen.getAllByText(enUS.agentInstances.operationError)).not.toEqual(
    [],
  );
});
test("an import that is not a memory export is refused before anything is sent", async () => {
  show();
  fireEvent.change(await screen.findByLabelText("Import memory"), {
    target: { value: "not json" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Replace memory" }));
  expect(screen.getByText(enUS.agentInstances.memoryInvalid)).toBeDefined();
  expect(api.importInstanceMemory).not.toHaveBeenCalled();
});
const three = [1, 2, 3].map((n) => ({ id: `f${n}`, content: `Fact ${n}` }));
const addField = () => screen.getByLabelText<HTMLInputElement>("New fact");
const removes = () => screen.queryAllByRole("button", { name: "Remove fact" });
const question = () => screen.getByRole("alertdialog");
const answer = (name: string) =>
  within(question()).getByRole<HTMLButtonElement>("button", { name });
/** Answers the question about one fact with "Remove fact". */
function confirmRemoval() {
  fireEvent.click(answer("Remove fact"));
}
const description = () => {
  const described = document.activeElement?.getAttribute("aria-describedby");
  return document.getElementById(described ?? "")?.textContent;
};
test.each([
  [0, "Fact 2"],
  [2, "Fact 2"],
])(
  "after removing entry %i the next one, or the one before, has the focus",
  async (index, neighbour) => {
    rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(page(three));
    show();
    await screen.findByText("Fact 1");
    rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(
      page(three.filter((_, other) => other !== index)),
    );
    const button = removes()[index]!;
    button.focus();
    fireEvent.click(button);
    confirmRemoval();
    await waitFor(() => expect(removes()).toHaveLength(2));
    await waitFor(() => expect(description()).toBe(neighbour));
  },
);
test("after removing the only entry the field for a new one has the focus", async () => {
  show();
  await screen.findByText("Use concise updates");
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(page([]));
  fireEvent.click(removes()[0]!);
  confirmRemoval();
  await waitFor(() => expect(document.activeElement).toBe(addField()));
});
test("a full memory keeps the field's text and says why nothing was added", async () => {
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(
    page(three, {
      limit: 3,
      full: [{ agent_name: null, only_by_hand: true }],
    }),
  );
  rs.mocked(api.createInstanceFact).mockRejectedValue(
    new api.InstanceApiError(409, "DIAGNOSTIC", undefined, undefined, {
      detail: { code: "memory_full", limit: 3 },
    }),
  );
  show();
  const sentence =
    "This memory is full, and nothing new is remembered. Remove facts you no longer need.";
  await screen.findByText(sentence);
  fireEvent.change(addField(), { target: { value: "One more" } });
  fireEvent.click(screen.getByRole("button", { name: "Add fact" }));
  await waitFor(() => expect(screen.getAllByText(sentence)).toHaveLength(2));
  expect(addField().value).toBe("One more");
  expect(document.body.textContent).not.toContain("DIAGNOSTIC");
});
test("an added entry stands on top and the field is cleared", async () => {
  show();
  await screen.findByText("Use concise updates");
  rs.mocked(api.listInstanceMemoryItems).mockReturnValue(
    new Promise(() => undefined),
  );
  fireEvent.change(addField(), { target: { value: "Start on Mondays" } });
  fireEvent.click(screen.getByRole("button", { name: "Add fact" }));
  await waitFor(() => expect(addField().value).toBe(""));
  expect(screen.getAllByRole("listitem")[0]!.textContent).toContain(
    "Start on Mondays",
  );
});
test("an import with more entries than fit names the limit", async () => {
  rs.mocked(api.importInstanceMemory).mockRejectedValue(
    new api.InstanceApiError(422, "DIAGNOSTIC", undefined, undefined, {
      detail: { code: "memory_too_large", limit: 5000 },
    }),
  );
  show();
  fireEvent.change(await screen.findByLabelText("Import memory"), {
    target: { value: "{}" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Replace memory" }));
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", {
      name: "Replace memory",
    }),
  );
  await screen.findByText(
    "This file has more facts than this memory can hold (5000).",
  );
});
test("the whole memory is read only when it is exported", async () => {
  const blobs: Blob[] = [];
  const create = rs.spyOn(URL, "createObjectURL").mockImplementation((blob) => {
    blobs.push(blob as Blob);
    return "blob:memory";
  });
  show();
  await screen.findByText("Use concise updates");
  expect(api.getInstanceMemory).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Export memory" }));
  await waitFor(() => expect(blobs).toHaveLength(1));
  expect(JSON.parse(await blobs[0]!.text())).toEqual(memory);
  create.mockRestore();
});
test("a removal that finds the entry gone says so and reads the list again", async () => {
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(page(three));
  show();
  await screen.findByText("Fact 1");
  rs.mocked(api.deleteInstanceFact).mockRejectedValue(
    new api.InstanceApiError(404, "DIAGNOSTIC"),
  );
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(
    page([three[0]!, three[2]!]),
  );
  fireEvent.click(removes()[1]!);
  confirmRemoval();
  await screen.findByText("This fact is no longer there.");
  expect(screen.queryByRole("alertdialog")).toBeNull();
  await waitFor(() => expect(removes()).toHaveLength(2));
  expect(screen.queryByText("Fact 2")).toBeNull();
  await waitFor(() => expect(document.activeElement).toBe(addField()));
});
test("after the last further page, a paused synth's first new entry takes the focus", async () => {
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(
    page(three.slice(0, 1), { total: 3, found: 3, next: "after" }),
  );
  show({ status: "suspended" });
  const more = await screen.findByRole("button", { name: "Show more" });
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(
    page(three.slice(1), { total: 3, found: 3 }),
  );
  more.focus();
  fireEvent.click(more);
  await waitFor(() =>
    expect(document.activeElement?.textContent).toBe("Fact 2"),
  );
});
const long = `${"Invented discount rule. ".repeat(60)}\nSecond line.`;
test("removing a fact asks first, shows it in full, and Cancel and Escape keep it", async () => {
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(
    page([{ id: "long", content: long }]),
  );
  show();
  await waitFor(() => expect(removes()).toHaveLength(1));
  for (const close of [
    () => fireEvent.click(answer("Cancel")),
    () => fireEvent.keyDown(document.activeElement!, { key: "Escape" }),
  ]) {
    removes()[0]!.focus();
    fireEvent.click(removes()[0]!);
    expect(within(question()).getByText("Remove this fact?")).toBeDefined();
    expect(
      within(question()).getByText(
        "It is removed at once and cannot be brought back. Conversations keep what was said in them.",
      ),
    ).toBeDefined();
    expect(
      within(question()).getByText(
        (_, element) => element?.textContent === long,
        {
          selector: "p",
        },
      ),
    ).toBeDefined();
    await waitFor(() => expect(document.activeElement).toBe(answer("Cancel")));
    close();
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(removes()[0]));
  }
  expect(api.deleteInstanceFact).not.toHaveBeenCalled();
  expect(removes()).toHaveLength(1);
});
test("after confirming, exactly the fact that was asked about is gone", async () => {
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(page(three));
  show();
  await screen.findByText("Fact 1");
  fireEvent.click(removes()[1]!);
  confirmRemoval();
  await waitFor(() => expect(removes()).toHaveLength(2));
  expect(rs.mocked(api.deleteInstanceFact).mock.calls).toEqual([
    ["a".repeat(32), "f2", expect.anything()],
  ]);
  expect(screen.queryByText("Fact 2")).toBeNull();
});
test("a running removal disables both buttons and is sent once", async () => {
  rs.mocked(api.deleteInstanceFact).mockReturnValue(
    new Promise(() => undefined),
  );
  show();
  await screen.findByText("Use concise updates");
  fireEvent.click(removes()[0]!);
  const send = answer("Remove fact");
  fireEvent.click(send);
  fireEvent.click(send);
  await waitFor(() => expect(send.disabled).toBe(true));
  expect(answer("Cancel").disabled).toBe(true);
  fireEvent.keyDown(document.activeElement ?? document.body, {
    key: "Escape",
  });
  expect(question()).toBeDefined();
  expect(api.deleteInstanceFact).toHaveBeenCalledOnce();
});
test("after a failed removal the dialog stays, and confirming retries", async () => {
  rs.mocked(api.deleteInstanceFact).mockRejectedValueOnce(
    new api.InstanceApiError(500, "DIAGNOSTIC"),
  );
  show();
  await screen.findByText("Use concise updates");
  fireEvent.click(removes()[0]!);
  confirmRemoval();
  await within(question()).findByText(enUS.agentInstances.operationError);
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(page([]));
  await waitFor(() => expect(answer("Remove fact").disabled).toBe(false));
  confirmRemoval();
  await waitFor(() => expect(removes()).toHaveLength(0));
  expect(screen.queryByRole("alertdialog")).toBeNull();
  expect(api.deleteInstanceFact).toHaveBeenCalledTimes(2);
});
test("when the memory cannot be read after a removal, Refresh has the focus", async () => {
  // A full memory is read again after an addition; that read is still open.
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(
    page(three, {
      limit: 3,
      full: [{ agent_name: null, only_by_hand: false }],
    }),
  );
  show();
  await screen.findByText("Fact 1");
  let fail: (error: Error) => void = () => undefined;
  rs.mocked(api.listInstanceMemoryItems)
    .mockImplementationOnce(() => new Promise((_, reject) => (fail = reject)))
    .mockRejectedValue(new api.InstanceApiError(503, "DIAGNOSTIC"));
  fireEvent.change(addField(), { target: { value: "Start on Mondays" } });
  fireEvent.click(screen.getByRole("button", { name: "Add fact" }));
  await screen.findByText("Start on Mondays");
  await waitFor(() => expect(removes()[1]!).toHaveProperty("disabled", false));
  fireEvent.click(removes()[1]!);
  confirmRemoval();
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  fail(new api.InstanceApiError(503, "DIAGNOSTIC"));
  const refresh = await screen.findByRole("button", {
    name: enUS.agentInstances.refresh,
  });
  await waitFor(() => expect(document.activeElement).toBe(refresh));
});
test("a typed new fact stays after a removal", async () => {
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(page(three));
  show();
  await screen.findByText("Fact 1");
  fireEvent.change(addField(), { target: { value: "Not added yet" } });
  fireEvent.click(removes()[0]!);
  confirmRemoval();
  await waitFor(() => expect(removes()).toHaveLength(2));
  expect(addField().value).toBe("Not added yet");
});
test.each(["Clear memory", "Replace memory"])(
  "%s empties the new fact's input",
  async (name) => {
    show();
    await screen.findByText("Use concise updates");
    fireEvent.change(addField(), { target: { value: "Not added yet" } });
    fireEvent.change(screen.getByLabelText("Import memory"), {
      target: { value: "{}" },
    });
    fireEvent.click(screen.getByRole("button", { name }));
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(addField().value).toBe("");
  },
);
test.each([
  [
    0,
    0,
    "There are no facts here now. Researcher's conversations, library and tasks are not touched.",
  ],
  [
    1,
    1,
    "This removes 1 fact. It cannot be undone. Researcher's conversations, library and tasks are not touched.",
  ],
  [
    3,
    3,
    "This removes 3 facts. It cannot be undone. Researcher's conversations, library and tasks are not touched.",
  ],
  [
    3,
    340,
    "This removes 340 facts. It cannot be undone. Researcher's conversations, library and tasks are not touched.",
  ],
])(
  "Clear memory with %i facts drawn and %i in all says so and is sent",
  async (drawn, total, text) => {
    rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(
      page(three.slice(0, drawn), {
        total,
        found: total,
        next: total > drawn ? "after" : null,
      }),
    );
    show();
    fireEvent.click(
      await screen.findByRole("button", { name: "Clear memory" }),
    );
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(text)).toBeDefined();
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Clear memory" }),
    );
    await waitFor(() => expect(api.clearInstanceMemory).toHaveBeenCalledOnce());
  },
);
test("a search does not change the number that Clear memory names", async () => {
  rs.mocked(api.listInstanceMemoryItems).mockImplementation(async (_, query) =>
    query.search
      ? page(three.slice(0, 1), { total: 12, found: 1 })
      : page(three, { total: 12, found: 12 }),
  );
  show();
  fireEvent.change(
    await screen.findByRole("searchbox", {
      name: enUS.settings.memory.searchPlaceholder,
    }),
    { target: { value: "Fact 1" } },
  );
  await waitFor(() => expect(removes()).toHaveLength(1));
  fireEvent.click(screen.getByRole("button", { name: "Clear memory" }));
  expect(screen.getByRole("dialog").textContent).toContain(
    "This removes 12 facts.",
  );
});
test("a failed clearing whose read fails too keeps the number and says why", async () => {
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(page(three));
  rs.mocked(api.clearInstanceMemory).mockRejectedValueOnce(
    new api.InstanceApiError(500, "DIAGNOSTIC"),
  );
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Clear memory" }));
  rs.mocked(api.listInstanceMemoryItems).mockRejectedValue(
    new api.InstanceApiError(503, "DIAGNOSTIC"),
  );
  const dialog = screen.getByRole("dialog");
  fireEvent.click(within(dialog).getByRole("button", { name: "Clear memory" }));
  await screen.findByRole("button", {
    name: enUS.agentInstances.refresh,
    hidden: true,
  });
  expect(dialog.textContent).toContain("This removes 3 facts.");
  expect(
    within(dialog).getByText(enUS.agentInstances.operationError),
  ).toBeDefined();
});
test("Replace memory asks with its own text as before", async () => {
  show();
  fireEvent.change(await screen.findByLabelText("Import memory"), {
    target: { value: "{}" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Replace memory" }));
  expect(
    within(screen.getByRole("dialog")).getByText(
      "This changes everything Researcher remembers and cannot be undone.",
    ),
  ).toBeDefined();
});
test("both questions are in Chinese", async () => {
  show({}, true);
  await screen.findByText("Use concise updates");
  fireEvent.click(screen.getByRole("button", { name: "移除事实" }));
  expect(within(question()).getByText("移除这条事实？")).toBeDefined();
  expect(
    within(question()).getByText(
      "它会立即移除，无法恢复。对话中说过的内容会保留。",
    ),
  ).toBeDefined();
  fireEvent.click(answer("取消"));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  fireEvent.click(screen.getByRole("button", { name: "清空记忆" }));
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).getByText("清空 Researcher 的记忆？")).toBeDefined();
  expect(
    within(dialog).getByText(
      "这将移除 1 条事实，无法撤销。Researcher 的对话、资料库和任务都不会受到影响。",
    ),
  ).toBeDefined();
});
test.each([
  [0, "目前没有事实。Researcher 的对话、资料库和任务都不会受到影响。"],
  [
    3,
    "这将移除 3 条事实，无法撤销。Researcher 的对话、资料库和任务都不会受到影响。",
  ],
])("Clear memory with %i facts is asked in Chinese", async (count, text) => {
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(
    page(three.slice(0, count)),
  );
  show({}, true);
  fireEvent.click(await screen.findByRole("button", { name: "清空记忆" }));
  expect(within(screen.getByRole("dialog")).getByText(text)).toBeDefined();
});

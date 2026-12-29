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
import { I18nProvider } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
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
function show(overrides: Partial<SynthDetail> = {}) {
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
        <FileActionLifetimeProvider>
          <LifecycleActionsProvider
            instance={instance}
            operations={[]}
            refresh={rs.fn()}
          >
            <MemorySection instance={instance} />
          </LifecycleActionsProvider>
        </FileActionLifetimeProvider>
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
  expect(
    within(dialog).getByText(
      "This changes everything Researcher remembers and cannot be undone.",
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
    await waitFor(() => expect(removes()).toHaveLength(2));
    await waitFor(() => {
      const described =
        document.activeElement?.getAttribute("aria-describedby");
      expect(document.getElementById(described!)?.textContent).toBe(neighbour);
    });
  },
);
test("after removing the only entry the field for a new one has the focus", async () => {
  show();
  await screen.findByText("Use concise updates");
  rs.mocked(api.listInstanceMemoryItems).mockResolvedValue(page([]));
  fireEvent.click(removes()[0]!);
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
  await screen.findByText("This fact is no longer there.");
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

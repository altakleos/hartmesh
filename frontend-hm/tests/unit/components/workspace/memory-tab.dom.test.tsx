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
import type { UserMemory } from "@/core/memory/types";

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
const emptyProfile: UserMemory = {
  ...memory,
  user: {
    workContext: { ...part, summary: "" },
    personalContext: { ...part, summary: "" },
    topOfMind: { ...part, summary: "" },
  },
};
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
  rs.mocked(api.clearInstanceMemory).mockReset().mockResolvedValue({});
  rs.mocked(api.importInstanceMemory).mockReset().mockResolvedValue({});
  rs.mocked(api.createInstanceFact).mockReset().mockResolvedValue({});
  rs.mocked(api.changeInstanceLifecycle).mockReset().mockResolvedValue({
    instance: synthDetail(),
    complete: true,
    operation_id: "token",
  });
  rs.mocked(synths.removeMemoryProfile).mockReset().mockResolvedValue();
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
test("shows the owner what the synth remembers, and the summary that older versions kept", async () => {
  show();
  await screen.findByText("Use concise updates");
  expect(
    screen.getByText(enUS.agentInstances.memoryNotice("Researcher")),
  ).toBeDefined();
  expect(screen.getByText(enUS.synths.memory.profileTitle)).toBeDefined();
  expect(screen.getByText("Remember this")).toBeDefined();
});
test("shows nothing of the memory to anyone but the owner, and reads none", async () => {
  const view = show({ access: "shared" });
  expect(view.container.textContent).toBe("");
  expect(api.getInstanceMemory).not.toHaveBeenCalled();
});
test("removes the kept summary once, after its own confirmation", async () => {
  show();
  fireEvent.click(
    await screen.findByRole("button", {
      name: enUS.synths.memory.profileRemove,
    }),
  );
  expect(synths.removeMemoryProfile).not.toHaveBeenCalled();
  const dialog = within(screen.getByRole("dialog"));
  expect(
    dialog.getByText(enUS.synths.memory.profileRemoveBody("Researcher")),
  ).toBeDefined();
  rs.mocked(api.getInstanceMemory).mockResolvedValue(emptyProfile);
  fireEvent.click(
    dialog.getByRole("button", { name: enUS.synths.memory.profileRemove }),
  );
  await waitFor(() =>
    expect(synths.removeMemoryProfile).toHaveBeenCalledWith(
      synthDetail().id,
      expect.any(AbortSignal),
    ),
  );
  await waitFor(() =>
    expect(screen.queryByText(enUS.synths.memory.profileTitle)).toBeNull(),
  );
});
test("a synth that lost its owner, or whose owner changed meanwhile, says so in place of its memory", async () => {
  rs.mocked(api.getInstanceMemory).mockRejectedValue(
    new api.InstanceApiError(409, "DIAGNOSTIC", "ownerless"),
  );
  const view = show();
  await screen.findByText(enUS.synths.refusals.ownerless("Researcher"));
  view.unmount();
  rs.mocked(api.getInstanceMemory).mockResolvedValue(memory);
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
test("a synth with no kept summary shows no summary and no way to write one", async () => {
  rs.mocked(api.getInstanceMemory).mockResolvedValue(emptyProfile);
  show();
  await screen.findByText("Use concise updates");
  expect(screen.queryByText(enUS.synths.memory.profileTitle)).toBeNull();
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
  expect(
    screen.queryByRole("button", { name: enUS.synths.memory.profileRemove }),
  ).toBeNull();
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
  rs.mocked(api.getInstanceMemory).mockResolvedValue({ ...memory, facts: [] });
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

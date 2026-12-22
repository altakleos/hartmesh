import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen, waitFor } from "@testing-library/react";

rs.mock("next/navigation", () => ({
  usePathname: () => "/workspace/instances",
  useSearchParams: () =>
    new URLSearchParams(
      `instance=${"a".repeat(32)}&tab=settings&section=memory`,
    ),
  useRouter: () => ({ replace: rs.fn(), push: rs.fn() }),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "owner-1",
      system_role: "user",
      permissions: ["agents:read", "agents:write", "memory:read"],
    },
  }),
}));
const features = rs.hoisted(() => ({
  useFeatures: () => ({ data: undefined, isPending: false, isError: false }),
  useAgentInstances: () => ({
    known: true,
    enabled: true,
    isLoading: false,
    execution: "ready",
    reason: null,
  }),
  useStorage: () => null,
  useBranding: () => ({}),
  useTelegram: () => ({ known: false }),
  useDocumentTitle: () => undefined,
}));
rs.mock("@/core/features", () => features);
rs.mock("@/core/features/hooks", () => features);
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => "Kim",
  usePersonNames: () => new Map(),
  PersonName: () => <>Kim</>,
}));
rs.mock("@/core/people/hooks", () => ({ usePeople: () => new Map() }));
rs.mock("@/core/models/hooks", () => ({ useModels: () => ({ models: [] }) }));
rs.mock("@/components/workspace/workspace-container", () => ({
  WorkspaceContainer: ({ children }: { children: React.ReactNode }) => children,
  WorkspaceBody: ({ children }: { children: React.ReactNode }) => children,
  WorkspaceHeader: () => null,
}));
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  getInstanceLifecycle: rs.fn(),
  getInstanceMemory: rs.fn(),
  changeInstanceLifecycle: rs.fn(),
  request: rs.fn(),
}));
rs.mock("@/core/agent-instances/synths", () => ({
  ...rs.requireActual<typeof synths>("@/core/agent-instances/synths"),
  getSynth: rs.fn(),
  getSynthDefinition: rs.fn(),
}));

import InstancesPage from "@/app/workspace/instances/page";
import * as api from "@/core/agent-instances/api";
import * as synths from "@/core/agent-instances/synths";
import { enUS } from "@/core/i18n/locales/en-US";

import { synthDetail } from "../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const OFF_SENTENCE =
  "Nova's memory is switched off: it neither learns nor uses what it remembered. You can switch it on in its settings.";

/** What the server holds. */
let stored = true;
let generation = 1;
const answer = (memory = stored) =>
  synthDetail({ name: "Nova", memory_enabled: memory, generation });
const show = () => renderSynth(<InstancesPage />);
const toggle = () =>
  screen.getByRole<HTMLButtonElement>("switch", {
    name: enUS.synths.settings.memorySwitch("Nova"),
  });
/** The settings row "Memory" with its value, as one accessible name. */
const row = () =>
  screen
    .getAllByRole("link")
    .find((link) => link.getAttribute("href")?.includes("section=memory"))!
    .textContent;
const header = () => document.querySelector("header")!.textContent;
const ready = () => waitFor(() => expect(toggle().disabled).toBe(false));

async function agrees(on: boolean) {
  await waitFor(() =>
    expect(toggle().getAttribute("aria-checked")).toBe(String(on)),
  );
  expect(row()).toBe(on ? "MemoryOn" : "MemoryOff");
  expect(header()).toContain(
    on ? enUS.synths.memoryNoticeForOwner("Nova") : OFF_SENTENCE,
  );
  expect(screen.queryByText(enUS.synths.memory.off("Nova")) === null).toBe(on);
}

beforeEach(() => {
  stored = true;
  generation = 1;
  rs.mocked(synths.getSynth)
    .mockReset()
    .mockImplementation(async () => answer());
  rs.mocked(synths.getSynthDefinition).mockReset().mockResolvedValue({
    revision: "revision",
    brief: "Read the reports.",
    settings: {},
  });
  rs.mocked(api.getInstanceLifecycle)
    .mockReset()
    .mockResolvedValue({ operations: [] });
  rs.mocked(api.getInstanceMemory)
    .mockReset()
    .mockReturnValue(new Promise(() => undefined));
  rs.mocked(api.request)
    .mockReset()
    .mockReturnValue(new Promise(() => undefined));
  rs.mocked(api.changeInstanceLifecycle)
    .mockReset()
    .mockImplementation(async (_id, body) => {
      stored = body.settings!.memory_enabled as boolean;
      generation += 1;
      return {
        instance: answer(),
        complete: true,
        operation_id: body.operation_id,
      };
    });
});
afterEach(cleanSynth);

test("the page follows the memory switch at once", async () => {
  const view = show();
  await screen.findByRole("switch");
  await ready();
  await agrees(true);
  for (const on of [false, true]) {
    await ready();
    fireEvent.click(toggle());
    await agrees(on);
    expect(
      rs.mocked(api.changeInstanceLifecycle).mock.lastCall![1].settings,
    ).toEqual({ memory_enabled: on });
  }
  stored = false;
  view.unmount();
  show();
  await screen.findByRole("switch");
  await agrees(false);
});

test("a refused change leaves the switch and the row as they were and says so", async () => {
  rs.mocked(api.changeInstanceLifecycle).mockRejectedValue(
    new api.InstanceApiError(501, "no"),
  );
  show();
  await screen.findByRole("switch");
  await ready();
  fireEvent.click(toggle());
  await screen.findByText(enUS.agentInstances.operationError);
  await agrees(true);
});

test("the switch waits for the synth to be read again before another press", async () => {
  show();
  await screen.findByRole("switch");
  await ready();
  let release: () => void = () => undefined;
  rs.mocked(synths.getSynth).mockImplementation(
    () =>
      new Promise((resolve) => {
        release = () => resolve(answer());
      }),
  );
  fireEvent.click(toggle());
  await waitFor(() => expect(synths.getSynth).toHaveBeenCalledTimes(2));
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(toggle().disabled).toBe(true);
  fireEvent.click(toggle());
  expect(api.changeInstanceLifecycle).toHaveBeenCalledOnce();
  release();
  await ready();
  await agrees(false);
});

test("a reading that fails after a change does not leave the switch blocked", async () => {
  const view = show();
  await screen.findByRole("switch");
  await ready();
  rs.mocked(synths.getSynth).mockRejectedValueOnce(
    new api.InstanceApiError(500, "no"),
  );
  fireEvent.click(toggle());
  await waitFor(() => expect(screen.queryByRole("switch")).toBeNull());
  await view.client.invalidateQueries();
  await screen.findByRole("switch");
  await ready();
  await agrees(false);
});

test("after a conflict the page is as it was", async () => {
  rs.mocked(api.changeInstanceLifecycle).mockRejectedValue(
    new api.InstanceApiError(409, "Stale generation"),
  );
  show();
  await screen.findByRole("switch");
  await ready();
  fireEvent.click(toggle());
  await screen.findByText(enUS.agentInstances.operationError);
  await ready();
  await agrees(true);
});

test("an answer without the value shows neither On nor Off", async () => {
  rs.mocked(synths.getSynth).mockImplementation(async () =>
    synthDetail({ name: "Nova", memory_enabled: undefined }),
  );
  show();
  await screen.findByRole("switch");
  // The brief is read, so only the unknown value holds the switch back.
  await waitFor(() => expect(synths.getSynthDefinition).toHaveBeenCalled());
  await waitFor(() => expect(row()).toBe("Memory"));
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(toggle().disabled).toBe(true);
  expect(screen.queryByText(enUS.synths.memory.off("Nova"))).toBeNull();
  expect(header()).toContain(enUS.synths.memoryNoticeForOwner("Nova"));
});

test("no synth yet, or a failed request, shows no Off", async () => {
  for (const read of [
    () => new Promise<never>(() => undefined),
    () => Promise.reject(new api.InstanceApiError(500, "no")),
  ]) {
    rs.mocked(synths.getSynth).mockImplementation(read);
    const view = show();
    await waitFor(() => expect(synths.getSynth).toHaveBeenCalled());
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByRole("switch")).toBeNull();
    expect(document.body.textContent).not.toMatch(/switched off|Off/);
    view.unmount();
  }
});

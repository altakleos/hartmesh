import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { screen, waitFor } from "@testing-library/react";

const state = rs.hoisted(() => ({
  query: "",
  permissions: ["agents:read", "agents:write", "threads:write", "memory:read"],
  enabled: true,
  replace: rs.fn(),
  work: rs.fn(),
  files: rs.fn(),
}));
rs.mock("next/navigation", () => ({
  usePathname: () => "/workspace/instances",
  useSearchParams: () => new URLSearchParams(state.query),
  useRouter: () => ({ replace: state.replace, push: rs.fn() }),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "owner-1",
      system_role: "user",
      permissions: state.permissions,
    },
  }),
}));
const features = rs.hoisted(() => ({
  useFeatures: () => ({ data: undefined, isPending: false, isError: false }),
  useAgentInstances: () => ({
    known: true,
    enabled: state.enabled,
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
  usePersonName: () => "Colleague",
  usePersonNames: () => new Map(),
}));
rs.mock("@/components/workspace/workspace-container", () => ({
  WorkspaceContainer: ({ children }: { children: React.ReactNode }) => children,
  WorkspaceBody: ({ children }: { children: React.ReactNode }) => children,
  WorkspaceHeader: ({
    breadcrumbSection,
    children,
  }: {
    breadcrumbSection?: { label: string; href: string };
    children?: React.ReactNode;
  }) => (
    <nav>
      {breadcrumbSection && (
        <a href={breadcrumbSection.href}>{breadcrumbSection.label}</a>
      )}
      {children}
    </nav>
  ),
}));
rs.mock("@/components/workspace/instances/work-panel", () => ({
  WorkPanel: (props: unknown) => {
    state.work(props);
    return <p>Assignments shown</p>;
  },
}));
rs.mock("@/components/workspace/instances/conversations-tab", () => ({
  ConversationsTab: () => <p>Conversations shown</p>,
}));
rs.mock("@/components/workspace/instances/files-tab", () => ({
  FilesTab: (props: unknown) => {
    state.files(props);
    return <p>Files shown</p>;
  },
}));
rs.mock("@/components/workspace/instances/settings-tab", () => ({
  SettingsTab: () => <p>Settings shown</p>,
}));
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  getInstanceLifecycle: rs.fn(),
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

import { synthDetail, SYNTH_ID } from "../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const show = () => renderSynth(<InstancesPage />);
beforeEach(() => {
  state.query = `instance=${SYNTH_ID}`;
  state.permissions = [
    "agents:read",
    "agents:write",
    "threads:write",
    "memory:read",
  ];
  state.enabled = true;
  state.replace.mockReset();
  state.work.mockReset();
  state.files.mockReset();
  rs.mocked(synths.getSynth)
    .mockReset()
    .mockResolvedValue(synthDetail({ name: "Researcher" }));
  rs.mocked(synths.getSynthDefinition).mockReset().mockResolvedValue({
    revision: "revision",
    brief: "Read the reports.",
    settings: {},
  });
  rs.mocked(api.getInstanceLifecycle)
    .mockReset()
    .mockResolvedValue({ operations: [] });
});
afterEach(cleanSynth);

test("an address without a synth leads to the list", async () => {
  state.query = "";
  show();
  await waitFor(() =>
    expect(state.replace).toHaveBeenCalledWith("/workspace/synths"),
  );
  expect(synths.getSynth).not.toHaveBeenCalled();
});
test("opens on Conversations with four tabs for everyone with access", async () => {
  for (const access of ["owner", "shared"] as const) {
    rs.mocked(synths.getSynth).mockResolvedValue(
      synthDetail({ name: "Researcher", access }),
    );
    const view = show();
    await screen.findByText("Conversations shown");
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "Conversations",
      "Files",
      "Assignments",
      "Settings",
    ]);
    view.unmount();
  }
});
test("the breadcrumb leads to the list and names the synth", async () => {
  show();
  await screen.findByText("Conversations shown");
  expect(
    screen.getByRole("link", { name: "Synths" }).getAttribute("href"),
  ).toBe("/workspace/synths");
});
test("the former Memory and Access tabs open Settings", async () => {
  for (const tab of ["memory", "access"]) {
    state.query = `instance=${SYNTH_ID}&tab=${tab}`;
    const view = show();
    await screen.findByText("Settings shown");
    view.unmount();
  }
});
test("an address of one assignment opens it whatever the tab says", async () => {
  state.query += `&tab=memory&work=${"c".repeat(32)}`;
  show();
  await screen.findByText("Assignments shown");
  expect(state.work.mock.calls[0]![0]).toMatchObject({
    initialWork: "c".repeat(32),
  });
});
test("the Files tab receives the place and folder of the address", async () => {
  state.query += "&tab=files&place=conversations&folder=a%2Fb";
  show();
  await screen.findByText("Files shown");
  expect(state.files.mock.calls[0]![0]).toMatchObject({
    place: "conversations",
    folder: "a/b",
  });
});
test("a synth just created whose conversation did not open says so", async () => {
  for (const marker of ["added", "employeeAdded"]) {
    state.query = `instance=${SYNTH_ID}&${marker}=1`;
    const view = show();
    await screen.findByText(enUS.synths.create.noConversation("Researcher"));
    view.unmount();
  }
});
test("only the owner reads the changes in progress", async () => {
  rs.mocked(api.getInstanceLifecycle).mockResolvedValue({
    operations: [
      {
        operation_id: "c".repeat(32),
        generation: 1,
        action: "adopt",
        complete: false,
      },
    ],
  });
  const view = show();
  await screen.findByText("Change in progress");
  view.unmount();
  rs.mocked(api.getInstanceLifecycle).mockClear();
  rs.mocked(synths.getSynth).mockResolvedValue(
    synthDetail({ name: "Researcher", access: "shared", owner_id: "kim" }),
  );
  show();
  await screen.findByText("Conversations shown");
  expect(api.getInstanceLifecycle).not.toHaveBeenCalled();
});
test.each([
  ["a deleted synth", () => synthDetail({ status: "deleted" })],
  ["an unknown one", () => new api.InstanceApiError(404, "x", "unavailable")],
  ["a failed read", () => new Error("private detail")],
] as const)(
  "shows the same page for %s, with no tab and no name",
  async (_, result) => {
    const value = result();
    if (value instanceof Error)
      rs.mocked(synths.getSynth).mockRejectedValue(value);
    else rs.mocked(synths.getSynth).mockResolvedValue(value);
    show();
    await screen.findByText(enUS.agentInstances.notFound);
    expect(
      screen
        .getByRole("link", { name: enUS.agentInstances.backToList })
        .getAttribute("href"),
    ).toBe("/workspace/synths");
    expect(screen.queryByRole("tab")).toBeNull();
    expect(screen.queryByText("private detail")).toBeNull();
    expect(screen.queryByText("Nova")).toBeNull();
    expect(synths.getSynthDefinition).not.toHaveBeenCalled();
  },
);
test("losing access while the page is open shows the same page", async () => {
  const view = show();
  await screen.findByText("Conversations shown");
  rs.mocked(synths.getSynth).mockRejectedValue(
    new api.InstanceApiError(404, "x", "unavailable"),
  );
  await view.client.invalidateQueries({ queryKey: ["agent-instances"] });
  await screen.findByText(enUS.agentInstances.notFound);
  expect(screen.queryByText("Researcher")).toBeNull();
});
test("says where synths are not available", () => {
  state.enabled = false;
  show();
  expect(screen.getByText(enUS.sidebar.synthsUnavailable)).toBeDefined();
  expect(synths.getSynth).not.toHaveBeenCalled();
});

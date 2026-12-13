import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";

const state = rs.hoisted(() => ({
  held: false,
  role: "user",
  connections: true,
  push: rs.fn(),
  refresh: rs.fn(),
}));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: state.push }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/workspace/instances",
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "owner-1",
      system_role: state.role,
      permissions: ["agents:read", "agents:write", "memory:read"],
    },
  }),
}));
const features = rs.hoisted(() => ({
  useAgentInstances: () => ({
    known: true,
    enabled: true,
    connections: state.connections,
    execution: state.held ? "unavailable" : "ready",
    reason: state.held ? "operator-hold" : null,
    synths: { perUser: 5, allowed: 10, inUse: 1, mine: 1 },
  }),
  useBranding: () => ({ providerName: "Provider", supportURL: null }),
  useStorage: () => null,
  useFeatures: () => ({ data: undefined, isError: false }),
  useTelegram: () => ({ known: false }),
}));
rs.mock("@/core/features", () => features);
rs.mock("@/core/features/hooks", () => features);
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => "Kim",
  usePersonNames: (ids: string[]) =>
    new Map(ids.map((id) => [id, id === "owner-1" ? "You" : "Kim"])),
  PersonName: () => <>Kim</>,
}));
rs.mock("@/core/people/hooks", () => ({ usePeople: () => new Map() }));
rs.mock("@/core/models/hooks", () => ({ useModels: () => ({ models: [] }) }));
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  changeInstanceLifecycle: rs.fn(),
  getInstanceMemory: rs.fn(),
  renameInstance: rs.fn(),
  request: rs.fn(),
}));
rs.mock("@/core/agent-instances/synths", { spy: true });

import { DeletedAgentNavigation } from "@/components/workspace/instances/delete-agent-dialog";
import {
  LifecycleActionsProvider,
  LifecycleState,
} from "@/components/workspace/instances/lifecycle-actions";
import { SettingsTab } from "@/components/workspace/instances/settings-tab";
import * as api from "@/core/agent-instances/api";
import * as synths from "@/core/agent-instances/synths";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { enUS } from "@/core/i18n/locales/en-US";

import { synthDetail, SYNTH_ID } from "../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const copy = enUS.synths;
const UNCONFIRMED =
  "It is not confirmed that the change was saved. Press Try again; nothing is done twice.";
const REMOVED =
  /Retire|Can chat|Can see all work|Can manage|supervisor|proposal|custom agent|AI employee|AI assistant|accepts assignments/i;
function show(overrides: Partial<SynthDetail> = {}) {
  const instance = synthDetail({
    name: "Researcher",
    generation: 1,
    ...overrides,
  });
  return renderSynth(
    <LifecycleActionsProvider
      instance={instance}
      operations={[]}
      refresh={state.refresh}
    >
      <LifecycleState />
      <DeletedAgentNavigation />
      <SettingsTab />
    </LifecycleActionsProvider>,
  );
}
const dialog = () => within(screen.getByRole("dialog"));
const sent = () =>
  rs.mocked(api.changeInstanceLifecycle).mock.calls.map((call) => call[1]);
beforeEach(() => {
  state.held = false;
  state.role = "user";
  state.connections = true;
  state.push.mockReset();
  state.refresh.mockReset();
  rs.mocked(api.renameInstance).mockReset().mockResolvedValue(synthDetail());
  rs.mocked(api.changeInstanceLifecycle)
    .mockReset()
    .mockResolvedValue({
      instance: synthDetail({ name: "Researcher" }),
      complete: true,
      operation_id: "token",
    });
  rs.mocked(api.getInstanceMemory).mockReset().mockRejectedValue(new Error());
  rs.mocked(synths.getSynthDefinition).mockReset().mockResolvedValue({
    revision: "revision",
    brief: "Read the reports.",
    settings: {},
  });
  rs.mocked(synths.getSharing)
    .mockReset()
    .mockResolvedValue({ owner_id: "owner-1", people: [] });
  rs.mocked(api.request).mockReset().mockResolvedValue({ connections: [] });
});
afterEach(cleanSynth);

test("rename validates the name and remains usable during a deployment hold", async () => {
  state.held = true;
  show();
  const field = screen.getByRole<HTMLInputElement>("textbox", { name: "Name" });
  fireEvent.change(field, { target: { value: " " } });
  fireEvent.click(screen.getByRole("button", { name: "Rename" }));
  expect(screen.getByText("Use a name of 1 to 128 characters.")).toBeDefined();
  expect(api.renameInstance).not.toHaveBeenCalled();
  fireEvent.change(field, { target: { value: "New name" } });
  fireEvent.click(screen.getByRole("button", { name: "Rename" }));
  await waitFor(() =>
    expect(api.renameInstance).toHaveBeenCalledWith(
      SYNTH_ID,
      1,
      "New name",
      expect.any(AbortSignal),
    ),
  );
  await screen.findByText("Renamed.");
  expect(
    screen.getByRole<HTMLButtonElement>("button", { name: "Pause" }).disabled,
  ).toBe(true);
});
test("pause asks for consent and sends one lifecycle action without idle negotiation", async () => {
  show();
  fireEvent.click(screen.getByRole("button", { name: "Pause" }));
  expect(sent()).toHaveLength(0);
  expect(screen.getByText(copy.pause.title("Researcher"))).toBeDefined();
  expect(screen.getByText(copy.pause.body("Researcher"))).toBeDefined();
  fireEvent.click(dialog().getByRole("button", { name: "Pause" }));
  await waitFor(() => expect(sent()).toHaveLength(1));
  expect(sent()[0]!.action).toBe("suspend");
  expect(sent()[0]).not.toHaveProperty("only_if_idle");
});
test.each([
  ["moving", false],
  ["busy", true],
] as const)(
  "while the files are %s, Pause, Resume and Delete are held back: %s",
  (home, held) => {
    for (const [status, names] of [
      ["active", ["Pause", "Delete"]],
      ["suspended", ["Resume", "Delete"]],
    ] as const) {
      const view = show({ status, home: { state: home, workspace: "absent" } });
      for (const name of names)
        expect(
          screen.getByRole<HTMLButtonElement>("button", { name }).disabled,
        ).toBe(held);
      view.unmount();
    }
  },
);
test("the brief cannot be changed while the files are being moved", async () => {
  show({ home: { state: "moving", workspace: "absent" } });
  expect(
    (await screen.findByLabelText<HTMLTextAreaElement>(copy.create.brief))
      .disabled,
  ).toBe(true);
});
test("resume is offered for a paused synth, whose brief cannot be changed", async () => {
  show({ status: "suspended" });
  expect(screen.queryByRole("textbox", { name: copy.create.brief })).toBeNull();
  expect(screen.queryByRole("button", { name: "Pause" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Resume" }));
  await waitFor(() => expect(sent()).toHaveLength(1));
  expect(sent()[0]!.action).toBe("restore");
});
test("delete requires the exact name, warns about what goes, and returns to the list", async () => {
  rs.mocked(api.changeInstanceLifecycle).mockResolvedValue({
    instance: synthDetail({ name: "Researcher" }),
    complete: true,
    operation_id: "token",
    space_released: false,
  });
  show();
  fireEvent.click(screen.getByRole("button", { name: "Delete" }));
  expect(
    dialog().getByText(
      enUS.agentInstances.settings.deleteConfirm("Researcher"),
    ),
  ).toBeDefined();
  const field = dialog().getByRole("textbox", {
    name: "Type Researcher to confirm",
  });
  const button = dialog().getByRole<HTMLButtonElement>("button", {
    name: "Delete",
  });
  fireEvent.change(field, { target: { value: "researcher" } });
  expect(button.disabled).toBe(true);
  fireEvent.change(field, { target: { value: "Researcher" } });
  fireEvent.click(button);
  await waitFor(() =>
    expect(state.push).toHaveBeenCalledWith(
      "/workspace/synths?deleted=Researcher&clearing=1",
    ),
  );
  expect(sent()[0]!.action).toBe("delete");
});
test("an unanswered delete stays in its dialog and repeats the captured request", async () => {
  rs.mocked(api.changeInstanceLifecycle).mockRejectedValueOnce(
    new TypeError("private transport"),
  );
  show();
  fireEvent.click(screen.getByRole("button", { name: "Delete" }));
  fireEvent.change(screen.getByLabelText("Type Researcher to confirm"), {
    target: { value: "Researcher" },
  });
  fireEvent.click(dialog().getByRole("button", { name: "Delete" }));
  await dialog().findByText(UNCONFIRMED);
  fireEvent.click(dialog().getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(sent()).toHaveLength(2));
  expect(sent()[1]).toEqual(sent()[0]);
  expect(screen.queryByText("private transport")).toBeNull();
});
test("unverified files permit Delete and the notice claims no place that frees itself", async () => {
  rs.mocked(api.changeInstanceLifecycle).mockResolvedValue({
    instance: synthDetail({ name: "Researcher" }),
    complete: true,
    operation_id: "token",
    space_released: false,
  });
  show({ execution: { execution: "unavailable", reason: "space-unverified" } });
  expect(
    screen.getByRole<HTMLButtonElement>("button", { name: "Pause" }).disabled,
  ).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Delete" }));
  expect(screen.getByText(/Provider can remove them later/)).toBeDefined();
  fireEvent.change(screen.getByLabelText("Type Researcher to confirm"), {
    target: { value: "Researcher" },
  });
  fireEvent.click(dialog().getByRole("button", { name: "Delete" }));
  await waitFor(() =>
    expect(state.push).toHaveBeenCalledWith(
      "/workspace/synths?deleted=Researcher",
    ),
  );
});

test("saving the brief sends the text as it is, with no source and idle protection", async () => {
  show();
  const field = await screen.findByRole("textbox", { name: copy.create.brief });
  fireEvent.change(field, { target: { value: "New brief" } });
  fireEvent.click(
    screen.getByRole("button", { name: copy.settings.saveBrief }),
  );
  await waitFor(() => expect(sent()).toHaveLength(1));
  expect(sent()[0]).toEqual({
    action: "adopt",
    brief: "New brief",
    settings: {},
    only_if_idle: true,
    generation: 1,
    operation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
  });
  await screen.findByText(enUS.agentInstances.settings.briefApplied);
});
test("a brief may be emptied, and one that is too long is refused before it is sent", async () => {
  show();
  const field = await screen.findByRole("textbox", { name: copy.create.brief });
  const save = screen.getByRole<HTMLButtonElement>("button", {
    name: copy.settings.saveBrief,
  });
  expect(save.disabled).toBe(true);
  fireEvent.change(field, { target: { value: "x".repeat(65_537) } });
  expect(save.disabled).toBe(true);
  expect(
    screen.getByText(enUS.agentInstances.create.briefTooLong),
  ).toBeDefined();
  fireEvent.change(field, { target: { value: "" } });
  expect(save.disabled).toBe(false);
});
test("a changed model is sent with the brief, and only what changed", async () => {
  show();
  await screen.findByRole("textbox", { name: copy.create.brief });
  fireEvent.change(screen.getByLabelText(enUS.agents.settingsTemperature), {
    target: { value: "0.5" },
  });
  fireEvent.click(
    screen.getByRole("button", { name: copy.settings.saveBrief }),
  );
  await waitFor(() => expect(sent()).toHaveLength(1));
  expect(sent()[0]).toMatchObject({
    brief: "Read the reports.",
    settings: { model: null, model_settings: { temperature: 0.5 } },
  });
});
test.each([
  ["shared", true],
  ["private", false],
] as const)(
  "the brief editor of a %s synth says what the brief does, and never the creation suggestion",
  async (sharing, keeps) => {
    show({ sharing, shared_count: 0, owner_set_how: "upgrade" });
    await screen.findByText(copy.settings.briefMemoryHelp("Researcher"));
    expect(
      screen.queryByText(copy.settings.briefKeepHelp("Researcher")) !== null,
    ).toBe(keeps);
    expect(screen.queryByText(copy.create.briefSuggestionHelp)).toBeNull();
  },
);
test("both brief helps say what a brief cannot keep from being remembered", () => {
  const settingsHelp = copy.settings.briefMemoryHelp("Nova");
  expect(settingsHelp).toContain(
    "A line that only says not to pass something on does not keep Nova from remembering it.",
  );
  expect(settingsHelp).toContain("say so in the brief");
  expect(copy.create.briefHelp).toContain(
    "A line that only says not to pass something on does not keep the synth from remembering it.",
  );
  expect(copy.create.briefHelp).toContain("say so in the brief");
});

test("a private synth has its note in place of the list of people and Hand over", async () => {
  show({ sharing: "private" });
  expect(await screen.findByText(copy.private.note)).toBeDefined();
  expect(screen.queryByText(copy.people.heading)).toBeNull();
  expect(
    screen.queryByRole("button", { name: copy.handOver.button }),
  ).toBeNull();
  expect(synths.getSharing).not.toHaveBeenCalled();
});
test("a shared synth has its list of people and Hand over, also while nobody was added", async () => {
  show({ shared_count: 0 });
  await screen.findByText(copy.people.none("Researcher"));
  expect(
    screen.getByRole("button", { name: copy.handOver.button }),
  ).toBeDefined();
  expect(screen.queryByText(copy.private.note)).toBeNull();
});
test("a person with shared access can read company connections but cannot manage them", async () => {
  rs.mocked(synths.getSharing).mockResolvedValue({
    owner_id: "kim",
    people: [{ user_id: "owner-1" }],
  });
  rs.mocked(api.request).mockImplementation(async (url) => ({
    connections: String(url).endsWith("/my-connections")
      ? []
      : [{ name: "Notes", host: null }],
  }));
  show({ access: "shared", owner_id: "kim" });
  await screen.findByText(copy.people.readOnly("Kim", "Researcher"));
  await screen.findByText(
    copy.connections.companyReadOnly("Researcher", "Kim", "Notes"),
  );
  expect(
    screen.getAllByRole("button").map((button) => button.textContent),
  ).toEqual([enUS.agentInstances.connections.active("Researcher", "Notes")]);
  expect(screen.queryAllByRole("textbox")).toHaveLength(0);
  expect(screen.queryAllByRole("switch")).toHaveLength(0);
  expect(synths.getSynthDefinition).not.toHaveBeenCalled();
  expect(api.getInstanceMemory).not.toHaveBeenCalled();
});
test("says that nobody can change a synth without an owner until one is assigned", async () => {
  rs.mocked(synths.getSharing).mockResolvedValue({
    owner_id: null,
    people: [{ user_id: "owner-1" }],
  });
  rs.mocked(api.request).mockImplementation(async (url) => ({
    connections: String(url).endsWith("/my-connections")
      ? []
      : [{ name: "Notes", host: null }],
  }));
  show({ access: "shared", owner_id: null });
  await screen.findByText(copy.people.readOnlyOwnerless("Researcher"));
  await screen.findByText(
    copy.connections.companyReadOnlyOwnerless("Researcher", "Notes"),
  );
});
test.each(["owner", "shared"] as const)(
  "no retired control, access level or supervisor is left for the %s",
  async (access) => {
    show({ access, status: "active" });
    await screen.findByText(copy.people.heading);
    if (access === "owner")
      await screen.findByRole("textbox", { name: copy.create.brief });
    expect(document.body.textContent).not.toMatch(REMOVED);
    expect(screen.queryByText(/^Access$/i)).toBeNull();
    for (const button of screen.queryAllByRole("button"))
      expect(button.textContent).not.toMatch(/Retire|Bring back|Leave/);
  },
);

test.each(["shared", "private"] as const)(
  "the reader sees and changes only their %s synth switches",
  async (sharing) => {
    let granted = false;
    rs.mocked(api.request).mockImplementation(async (url, init) => {
      if (String(url).endsWith("/my-connections/sample-mail")) {
        granted = init?.method === "PUT";
        return undefined;
      }
      if (String(url).endsWith("/my-connections"))
        return {
          connections: [
            {
              service_id: "sample-mail",
              name: "Sample Mail",
              state: "connected",
              granted,
              account_label: "reader@example.test",
              limited: sharing === "shared",
              limit_note: {
                en: "In {name}, your {service} connection can only read.",
                zh: "",
              },
            },
          ],
        };
      return { connections: [] };
    });
    show({ sharing, access: sharing === "shared" ? "shared" : "owner" });
    const toggle = await screen.findByRole("switch", {
      name: "Let Researcher use your Sample Mail",
    });
    expect(toggle.getAttribute("aria-checked")).toBe("false");
    expect(
      Boolean(
        screen.queryByText(
          /The other people in the conversation, now or later/,
        ),
      ),
    ).toBe(sharing === "shared");
    expect(
      Boolean(screen.queryByText(/your Sample Mail connection can only read/)),
    ).toBe(sharing === "shared");
    expect(screen.getByText("reader@example.test")).toBeTruthy();
    fireEvent.click(toggle);
    await waitFor(() =>
      expect(toggle.getAttribute("aria-checked")).toBe("true"),
    );
  },
);

test("switches belonging to a reader remain removable during an installation hold", async () => {
  state.connections = false;
  const row = {
    name: "Sample Mail",
    state: "connected",
    granted: true,
    account_label: null,
    limited: false,
  };
  rs.mocked(api.request).mockImplementation(async (url) => ({
    connections: String(url).endsWith("/my-connections")
      ? [
          { ...row, service_id: "sample-mail" },
          { ...row, name: "Notes", service_id: "sample-notes", granted: false },
        ]
      : [],
  }));
  show({ access: "shared", owner_id: null });
  const mine = await screen.findByRole("switch", {
    name: "Let Researcher use your Sample Mail",
  });
  expect(mine.hasAttribute("disabled")).toBe(false);
  expect(
    screen
      .getByRole("switch", { name: "Let Researcher use your Notes" })
      .hasAttribute("disabled"),
  ).toBe(true);
});

test.each([
  [
    "user",
    "not-connected",
    "There is no Sample Mail connection to change. The page now shows the current state.",
  ],
  [
    "admin",
    "service-off",
    "Sample Mail is switched off. Switch it on under Services first.",
  ],
  ["user", "unexpected", enUS.connections.actionFailed],
])(
  "shows the %s the current result of a refused personal grant (%s)",
  async (role, reason, message) => {
    state.role = role;
    let exists = true;
    rs.mocked(api.request).mockImplementation(async (url, init) => {
      if (init?.method === "PUT") {
        exists = reason !== "not-connected";
        throw new api.InstanceApiError(409, "", reason);
      }
      return {
        connections:
          String(url).endsWith("/my-connections") && exists
            ? [
                {
                  name: "Sample Mail",
                  service_id: "sample-mail",
                  account_label: null,
                  state: "connected",
                  limited: false,
                  granted: false,
                },
              ]
            : [],
      };
    });
    show({ access: "shared" });
    const control = { name: "Let Researcher use your Sample Mail" };
    fireEvent.click(await screen.findByRole("switch", control));
    expect(await screen.findByText(message)).toBeTruthy();
    if (reason === "not-connected")
      await waitFor(() =>
        expect(screen.queryByRole("switch", control)).toBeNull(),
      );
  },
);

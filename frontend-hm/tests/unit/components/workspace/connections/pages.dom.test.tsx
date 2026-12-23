import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { useSyncExternalStore } from "react";

/** The three lists of Connections as pages inside the real Settings window. */
const mock = rs.hoisted(() => ({
  role: "admin",
  load: rs.fn(),
  /** Whether Settings draws "Loading…" in the place of its page. */
  held: false,
  redraw: () => undefined as void,
}));

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "default", system_role: mock.role } }),
}));
rs.mock("@/core/features", () => ({
  useBranding: () => ({ providerName: null }),
  useWorkspacePresentation: () => ({
    isLoading: useSyncExternalStore(
      (redraw) => {
        mock.redraw = redraw;
        return () => undefined;
      },
      () => mock.held,
    ),
  }),
  useAgentInstances: () => ({ known: true, enabled: false }),
}));
rs.mock("@/core/features/hooks", () => ({
  useCustomerAdministration: () => ({ localSkillManagement: false }),
  useTelegram: () => ({ known: false }),
  useFeatures: () => ({ data: undefined }),
  useBranding: () => ({
    providerName: "Example",
    providerLabel: "Example",
    supportURL: null,
  }),
}));
rs.mock("@/core/ai-models/hooks", () => ({
  useAIModelsAttention: () => false,
}));
rs.mock("@/core/notification/hooks", () => ({
  useNotification: () => ({}),
}));
rs.mock("@/core/telegram-bots/hooks", () => ({
  useTelegramBots: () => ({}),
}));
rs.mock("@/core/channels/hooks", () => ({
  useStartingApps: () => ({ isStarting: () => false }),
  useChannelConnections: () => ({ connections: [], isLoading: false }),
  useChannelProviders: () => ({
    providers: [],
    enabled: false,
    isLoading: false,
  }),
}));
rs.mock("@/components/workspace/use-attention", () => ({
  useAttention: () => ({ count: 0, bots: 0 }),
}));
rs.mock("@/components/workspace/settings/settings-row-values", () => ({
  useSettingsRowValues: () => ({}),
}));
rs.mock("@/components/workspace/settings/account-settings-page", () => ({
  AccountSettingsPage: () => null,
}));
rs.mock("@/components/workspace/settings/tool-settings-page", () => ({
  ToolSettingsPage: () => <p>The entries</p>,
}));
rs.mock("@/core/connections/api", () => ({ loadConnections: mock.load }));
rs.mock("@/core/people/hooks", () => ({ usePeople: () => new Map() }));
rs.mock("next/navigation", () => ({ useRouter: () => ({ push: rs.fn() }) }));

import { SettingsDialog } from "@/components/workspace/settings/settings-dialog";
import {
  onSettingsPopState,
  openSettingsDialog,
  syncSettingsLocation,
  useSettingsDialog,
} from "@/components/workspace/settings/settings-dialog-store";
import type { Connections } from "@/core/connections/types";

import {
  adminService,
  answer,
  connection,
  memberService,
} from "../../../../fixtures/connection-rows";

import { mount } from "./support";

const NAMES = ["Services", "Company connections", "Add by address"] as const;
const mail = () => adminService("sample-mail", 1, { company: connection({}) });

function Host() {
  const { open, section, setSettingsOpen } = useSettingsDialog();
  return open ? (
    <SettingsDialog
      open
      onOpenChange={setSettingsOpen}
      defaultSection={section}
    />
  ) : null;
}

const serve = (changes: Partial<Connections> = {}) =>
  mock.load.mockImplementation(async () =>
    mock.role === "admin"
      ? answer([mail()], changes)
      : answer([memberService("sample-mail")], {
          administrator: false,
          ...changes,
        }),
  );

/** Loads the product at an address, as a reload or a link does. */
async function load(query: string) {
  window.history.replaceState(null, "", "/workspace/chats/new" + query);
  syncSettingsLocation();
  return mount(<Host />);
}

/** Opens Settings from the product and goes to Connections. */
async function open() {
  const client = await mount(<Host />);
  await act(async () => openSettingsDialog("connections"));
  await screen.findByRole("button", { name: "Services" });
  return client;
}

const title = (name: string) =>
  screen.findByRole("heading", { level: 2, name });
const row = (name: string) => screen.findByRole("button", { name });
const page = () => new URLSearchParams(window.location.search);
const windows = () => screen.queryAllByRole("dialog");
const travel = (go: () => void) =>
  act(async () => {
    const moved = new Promise((done) =>
      window.addEventListener("popstate", done, { once: true }),
    );
    go();
    await moved;
  });

beforeEach(() => {
  // A desk: the sections of Settings beside the page.
  rs.spyOn(window, "matchMedia").mockImplementation(
    (query) =>
      ({
        matches: query === "(width >= 768px)",
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      }) as unknown as MediaQueryList,
  );
  mock.role = "admin";
  mock.held = false;
  serve();
  window.addEventListener("popstate", onSettingsPopState);
});
afterEach(() => {
  cleanup();
  rs.restoreAllMocks();
  window.removeEventListener("popstate", onSettingsPopState);
  window.history.replaceState(null, "", "/");
  syncSettingsLocation();
});

it.each(NAMES)(
  "opens %s as a page and leaves it one step at a time",
  async (name) => {
    await open();
    for (const leave of [
      () =>
        fireEvent.click(
          screen.getByRole("button", { name: "Back to Settings" }),
        ),
      () =>
        fireEvent.keyDown(document.activeElement!, {
          key: "Escape",
          code: "Escape",
        }),
      () => window.history.back(),
    ]) {
      fireEvent.click(await row(name));
      const heading = await title(name);
      // The window of Settings alone, with the sections beside the page.
      expect(windows()).toHaveLength(1);
      expect(document.activeElement).toBe(heading);
      expect(
        screen
          .getByRole("button", { name: "Connections" })
          .getAttribute("aria-current"),
      ).toBe("page");
      expect(page().get("connections_page")).not.toBeNull();

      await travel(leave);
      await title("Connections");
      expect(page().get("connections_page")).toBeNull();
      expect(page().get("settings")).toBe("connections");
      await waitFor(async () =>
        expect(document.activeElement).toBe(await row(name)),
      );
      expect(
        screen.queryByRole("button", { name: "Back to Settings" }),
      ).toBeNull();
    }
    await travel(() => window.history.forward());
    await title(name);
  },
);

it.each(NAMES)(
  "shows %s again from its address, and leads to Connections",
  async (name) => {
    await open();
    fireEvent.click(await row(name));
    await title(name);
    const address = window.location.search;
    cleanup();
    window.history.replaceState(null, "", "/");
    syncSettingsLocation();

    await load(address);
    await title(name);
    fireEvent.click(screen.getByRole("button", { name: "Back to Settings" }));
    await title("Connections");
    expect(window.location.search).toBe("?settings=connections");
  },
);

/** Back from a list whose page Settings has not drawn yet. */
async function backBeforeThePage() {
  mock.held = true;
  await load("?settings=connections&connections_page=company");
  const leave = screen.getByRole("button", { name: "Back to Settings" });
  leave.focus();
  // Let the window see that the button, and the focus with it, is gone.
  await act(async () => void fireEvent.click(leave));
}
const drawPage = () =>
  act(async () => {
    mock.held = false;
    mock.redraw();
  });

it.each(["(width >= 768px)", "(width < 768px)"])(
  "holds the focus of a Back before the page is there, at %s",
  async (screenSize) => {
    rs.mocked(window.matchMedia).mockImplementation(
      (query) =>
        ({
          matches: query === screenSize,
          addEventListener: () => undefined,
          removeEventListener: () => undefined,
        }) as unknown as MediaQueryList,
    );
    let answered!: () => void;
    const view = answer([mail()]);
    mock.load.mockReturnValue(
      new Promise((resolve) => (answered = () => resolve(view))),
    );
    await backBeforeThePage();
    const heading = await title("Connections");
    expect(document.activeElement).toBe(heading);
    await drawPage();
    await screen.findByText("Loading...");
    expect(document.activeElement).toBe(heading);
    await act(async () => answered());
    const opener = await row("Company connections");
    expect(document.activeElement).toBe(opener);
  },
);

it("leaves the focus where somebody moved it before the page is there", async () => {
  await backBeforeThePage();
  const close = screen.getByRole("button", { name: "Close" });
  close.focus();
  await drawPage();
  await row("Company connections");
  expect(document.activeElement).toBe(close);
});

it("keeps the focus on the section pressed to leave a list before the page is there", async () => {
  mock.held = true;
  await load("?settings=connections&connections_page=company");
  const section = within(screen.getByRole("navigation")).getByRole("button", {
    name: "Connections",
  });
  section.focus();
  await act(async () => void fireEvent.click(section));
  await title("Connections");
  expect(document.activeElement).toBe(section);
  await drawPage();
  await row("Company connections");
  expect(document.activeElement).toBe(section);
});

it("forgets the list once another section is open", async () => {
  await backBeforeThePage();
  const go = (name: string) =>
    act(async () => void fireEvent.click(screen.getByRole("button", { name })));
  await go("Account");
  await go("Connections");
  const heading = await title("Connections");
  heading.focus();
  await drawPage();
  await row("Company connections");
  expect(document.activeElement).toBe(heading);
});

it.each<[string, string, string, Partial<Connections>?]>([
  ["somebody else", "?settings=connections&connections_page=company", "user"],
  ["an unknown name", "?settings=connections&connections_page=x", "admin"],
  ["the old name", "?settings=tools&connections_page=company", "admin"],
  [
    "a row that is not there",
    "?settings=connections&connections_page=services",
    "admin",
    { reason: "no-secret" },
  ],
])("shows Connections to %s", async (_, address, role, changes) => {
  mock.role = role;
  serve(changes);
  await load(address);
  await title("Connections");
  if (role === "admin") await row("Company connections");
  await waitFor(() =>
    expect(document.querySelector("[data-connections-page]")).toBeNull(),
  );
  await title("Connections");
  expect(screen.queryByRole("button", { name: "Back to Settings" })).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

it.each<[string, boolean]>([
  ["Services", false],
  ["Company connections", false],
  ["Company connections", true],
])(
  "brings somebody back from %s who loses the role, window open %s",
  async (name, over) => {
    const client = await open();
    const depth = () => window.history.state.workspaceSettings.depth;
    const root = depth();
    fireEvent.click(await row(name));
    await title(name);
    if (over) {
      fireEvent.click(await row("Details: Sample Mail"));
      await screen.findByRole("dialog", { name: "Sample Mail" });
    }
    serve({ administrator: false });
    await act(() => client.invalidateQueries());
    await title("Connections");
    await waitFor(() => expect(depth()).toBe(root));
    expect(windows()).toHaveLength(1);
    expect(document.querySelector("[data-connections-page]")).toBeNull();
    expect(screen.queryByText("For the company")).toBeNull();
  },
);

it("leaves a page by its section, with no step that changes nothing", async () => {
  await open();
  const root = window.history.state.workspaceSettings.depth;
  fireEvent.click(await row("Services"));
  await title("Services");
  await travel(() =>
    fireEvent.click(screen.getByRole("button", { name: "Connections" })),
  );
  await title("Connections");
  expect(page().get("connections_page")).toBeNull();
  expect(window.history.state.workspaceSettings.depth).toBe(root);

  fireEvent.click(await row("Services"));
  await title("Services");
  await travel(() =>
    fireEvent.click(screen.getByRole("button", { name: "Account" })),
  );
  await title("Account");
  fireEvent.click(screen.getByRole("button", { name: "Connections" }));
  await title("Connections");
  await row("Company connections");
});

it("goes back to Connections past a window that a reload has closed", async () => {
  await open();
  fireEvent.click(await row("Company connections"));
  fireEvent.click(await row("Details: Sample Mail"));
  await screen.findByRole("dialog", { name: "Sample Mail" });
  // As the browser keeps it: the entry of the window, without the window.
  const kept = {
    ...window.history.state,
    workspaceSettings: {
      ...window.history.state.workspaceSettings,
      layers: ["an earlier load"],
    },
  };
  cleanup();
  window.history.replaceState(kept, "");
  await mount(<Host />);
  await title("Company connections");
  await travel(() =>
    fireEvent.click(screen.getByRole("button", { name: "Back to Settings" })),
  );
  await title("Connections");
  expect(page().get("connections_page")).toBeNull();
});

it("closes Settings from a page", async () => {
  await open();
  fireEvent.click(await row("Add by address"));
  await title("Add by address");
  await travel(() =>
    fireEvent.click(
      within(windows()[0]!).getByRole("button", { name: "Close" }),
    ),
  );
  expect(windows()).toHaveLength(0);
  expect(window.location.search).toBe("");
});

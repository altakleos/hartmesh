import { afterEach, describe, expect, it, rs } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
const auth = rs.hoisted(() => ({
  user: {
    id: "alice",
    system_role: "user",
    permissions: ["agents:read"] as string[],
  },
}));
const toast = rs.hoisted(() => ({ success: rs.fn(), error: rs.fn() }));
const agents = rs.hoisted(() => ({
  list: [] as { name: string }[],
  isLoading: false,
}));
const navigation = rs.hoisted(() => ({
  query: "",
  replace: rs.fn(),
  seen: ["", new URLSearchParams()] as [string, URLSearchParams],
}));
rs.mock("next/navigation", () => ({
  usePathname: () => "/workspace",
  useRouter: () => ({ replace: navigation.replace }),
  // The same object until the address changes, as Next's own hook returns.
  useSearchParams: () => {
    const query = window.location.search;
    if (navigation.seen[0] !== query) {
      navigation.seen = [query, new URLSearchParams(query)];
    }
    return navigation.seen[1];
  },
}));
rs.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => auth }));
rs.mock("sonner", () => ({ toast }));
rs.mock("@/core/agents/hooks", () => ({
  useAgents: () => ({ agents: agents.list, isLoading: agents.isLoading }),
}));
const i18n = rs.hoisted(() => ({ t: {} as unknown }));
rs.mock("@/core/i18n/hooks", () => ({
  useI18n: () => ({ t: i18n.t, locale: "en-US" }),
}));

import { setSettingsDialogOpen } from "@/components/workspace/settings";
import {
  getSettingsDialogSnapshot,
  syncSettingsLocation,
} from "@/components/workspace/settings/settings-dialog-store";
import { TelegramBotsSection } from "@/components/workspace/telegram/bots-section";
import {
  discardTelegramConnects,
  holdTelegramConnect,
  resetTelegramPageState,
  telegramConnectEpoch,
  useTelegramPageState,
} from "@/components/workspace/telegram/setup-dialog-store";
import { WorkspaceSettingsDeepLink } from "@/components/workspace/workspace-settings-deep-link";
import { fetch } from "@/core/api/fetcher";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { createEnUS } from "@/core/i18n/locales/en-US";
import { createZhCN } from "@/core/i18n/locales/zh-CN";
import type { BotList, Settings } from "@/core/telegram-bots/api";
import { telegramTargetOf } from "@/core/telegram-bots/web-pages";

import {
  ago,
  instance,
  INSTANCE_FEATURE,
  bot,
  clearClients,
  json,
  listOf,
  queries,
  renderWithClient,
  server,
} from "./support";

i18n.t = createEnUS("HartMesh");

const READY = { enabled: true, bots: "ready", reason: null };
const LIST = "GET /api/telegram-bots";
const ADMIN = "GET /api/telegram-bots/admin/summary";
const SETTINGS: Settings = {
  timezone: "Europe/Lisbon",
  locale: "en-US",
  quiet_enabled: true,
  quiet_start: "21:00",
  quiet_end: "07:00",
  notify: "all",
  summary_enabled: true,
  summary_time: "08:00",
};

function start(
  telegram: unknown,
  list: BotList = listOf([]),
  routes: Record<string, () => Response | Promise<Response>> = {},
) {
  if (navigation.query && !window.location.search) {
    window.history.replaceState(null, "", `/workspace?${navigation.query}`);
  }
  const { calls, handle } = server({
    "GET /api/v1/auth/users?ids=alice": () =>
      json({
        users: [
          {
            id: "alice",
            name: "Alice",
            email: "alice@example.test",
            active: true,
          },
        ],
      }),
    "GET /api/v1/auth/users?ids=bob": () =>
      json({
        users: [
          { id: "bob", name: "Bob", email: "bob@example.test", active: true },
        ],
      }),
    "GET /api/features": () =>
      json({ agents_api: { enabled: true }, telegram }),
    [LIST]: () => json(list),
    ...routes,
  });
  rs.mocked(fetch).mockImplementation(handle);
  renderWithClient(
    <FileActionLifetimeProvider>
      <TelegramBotsSection />
    </FileActionLifetimeProvider>,
  );
  return calls;
}

function OpenedSetup() {
  const { setup } = useTelegramPageState();
  return setup ? (
    <output data-testid="set-up-for">{telegramTargetOf(setup)}</output>
  ) : null;
}
const renderOpened = () => render(<OpenedSetup />);

const rowsShown = () =>
  Array.from(document.querySelectorAll("[data-telegram-row] bdi")).map(
    (element) => element.textContent,
  );

afterEach(() => {
  cleanup();
  clearClients();
  resetTelegramPageState();
  window.history.replaceState(null, "", "/");
  syncSettingsLocation();
  rs.restoreAllMocks();
  rs.mocked(fetch).mockReset();
  toast.success.mockReset();
  toast.error.mockReset();
  auth.user = {
    id: "alice",
    system_role: "user",
    permissions: ["agents:read"],
  };
  agents.list = [];
  agents.isLoading = false;
  navigation.query = "";
  window.history.replaceState(null, "", "/workspace");
  navigation.replace.mockReset();
});

async function openRowAction(action: string, name = "HartMesh") {
  fireEvent.click(
    await screen.findByRole("button", {
      name: `Change setup: ${name}'s bot`,
    }),
  );
  fireEvent.click(await screen.findByRole("button", { name: action }));
}

describe("the Telegram section", () => {
  it("lists the ordinary chat, then custom agents, then what has gone", async () => {
    agents.list = [{ name: "zeta" }, { name: "alpha" }];
    start(
      READY,
      listOf([
        bot({
          id: "gone",
          agent_kind: "custom_agent",
          agent_ref: "deleted",
          agent_name: "deleted",
          health: "agent_unavailable",
        }),
      ]),
    );
    await waitFor(() =>
      expect(rowsShown()).toEqual(["HartMesh", "alpha", "zeta", "deleted"]),
    );
  });

  it("shows the notice of each reason and offers no Connect", async () => {
    const reasons: [string, string][] = [
      ["secret-invalid", "the setting that encrypts their tokens is not valid"],
      ["host-changed", "the move is not confirmed yet"],
      ["polled-elsewhere", "several bots conflict with another program"],
      ["misconfigured", "Telegram is not available right now."],
    ];
    for (const [reason, sentence] of reasons) {
      const calls = start({ enabled: true, bots: "unavailable", reason });
      const status = await screen.findByRole("status");
      expect(status.textContent).toContain(sentence);
      expect(status.textContent).toContain("Ask an administrator.");
      expect(status.textContent).not.toContain(reason);
      await waitFor(() => expect(rowsShown()).toEqual(["HartMesh"]));
      const row = document.querySelector("[data-telegram-row]")!;
      expect(row.textContent).toContain(sentence);
      expect(row.querySelector("button")).toBeNull();
      expect(calls.some(({ url }) => url.endsWith("/admin/summary"))).toBe(
        false,
      );
      cleanup();
      clearClients();
    }
  });

  it.each(["user", "admin"])(
    "shows one setup block for %s with no bot",
    async (role) => {
      auth.user = {
        id: "alice",
        system_role: role,
        permissions: ["agents:read"],
      };
      for (const reason of ["off", "secret-missing"]) {
        start(
          { enabled: reason !== "off", bots: "unavailable", reason },
          listOf([]),
        );
        const status = await screen.findByTestId("telegram-notice");
        await waitFor(() =>
          expect(status.textContent).toContain(
            "Telegram is not set up for your company.",
          ),
        );
        expect(status.textContent).toContain(
          role === "admin"
            ? "to set it up."
            : "Ask an administrator if you want it.",
        );
        expect(status.textContent).not.toContain("Reference for support");
        expect(
          screen.queryByRole("button", { name: /^Connect Telegram/ }),
        ).toBeNull();
        expect(screen.queryByRole("list")).toBeNull();
        cleanup();
        clearClients();
      }
    },
  );

  it("still tells an administrator what to quote when the secret is invalid", async () => {
    auth.user = {
      id: "alice",
      system_role: "admin",
      permissions: ["agents:read"],
    };
    start(
      { enabled: true, bots: "unavailable", reason: "secret-invalid" },
      undefined,
      { [ADMIN]: () => new Response("{}", { status: 403 }) },
    );
    const status = await screen.findByRole("status");
    expect(status.textContent).toContain(
      "Reference for support: secret-invalid",
    );
    expect(status.textContent).toContain("to fix this.");
    expect(status.textContent).not.toContain("Ask an administrator.");
  });

  it("says Telegram is switched off, and that bots are kept when there are some", async () => {
    start(
      { enabled: false, bots: "unavailable", reason: "off" },
      listOf([bot()]),
    );
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toContain(
        "Your bots are kept",
      ),
    );
    expect(screen.getByRole("status").textContent).toContain(
      "Ask an administrator to switch Telegram on.",
    );
    expect(screen.getByText("Paused")).toBeTruthy();
  });

  it("renders nothing without an answer about Telegram", async () => {
    const calls = start(null);
    await waitFor(() => expect(calls.length).toBeGreaterThan(0));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(document.body.textContent).toBe("");
    expect(calls.some(({ url }) => url === "/api/telegram-bots")).toBe(false);
  });

  it("shows the count from two bots before the limit, and the limit's sentence at the limit", async () => {
    start(READY, listOf([bot()], { limits: { per_person: 3, used: 1 } }));
    await screen.findByText(
      /HartMesh and each of your synths can have a separate bot/,
    );
    await screen.findByText("1 of 3 bots");
    cleanup();
    clearClients();

    agents.list = [{ name: "alpha" }];
    start(READY, listOf([bot()], { limits: { per_person: 1, used: 1 } }));
    await screen.findByText("1 of 1 bot");
    await waitFor(() => expect(rowsShown()).toEqual(["HartMesh", "alpha"]));
    expect(
      screen.queryByRole("button", { name: /^Connect Telegram/ }),
    ).toBeNull();
    expect(
      screen.getAllByText(/You have 1 Telegram bot,/).length,
    ).toBeGreaterThan(0);
  });

  it("shows no count while more than two bots can be added", async () => {
    start(READY, listOf([bot()], { limits: { per_person: 4, used: 1 } }));
    await screen.findByText(
      /HartMesh and each of your synths can have a separate bot/,
    );
    await screen.findByText("HartMesh");
    expect(screen.queryByText(/of 4 bots/)).toBeNull();
  });

  it("says nothing about a row until the list has answered", async () => {
    const { handle } = server({
      "GET /api/features": () =>
        json({ agents_api: { enabled: true }, telegram: READY }),
    });
    rs.mocked(fetch).mockImplementation((url, init) =>
      url === LIST.slice(4) ? new Promise(() => undefined) : handle(url, init),
    );
    renderWithClient(
      <FileActionLifetimeProvider>
        <TelegramBotsSection />
      </FileActionLifetimeProvider>,
    );
    await screen.findByText(
      /HartMesh and each of your synths can have a separate bot/,
    );
    expect(screen.queryByText("Not connected")).toBeNull();
    expect(
      screen.queryByRole("button", { name: /^Connect Telegram/ }),
    ).toBeNull();
    screen.getByText("Loading...");
  });

  it("keeps one row per target when a custom agent has the product's name", async () => {
    agents.list = [{ name: "HartMesh" }];
    start(READY, listOf([]));
    await waitFor(() => expect(rowsShown()).toEqual(["HartMesh", "HartMesh"]));
  });

  it("says when the list could not be read, and reads it again on a press", async () => {
    let fail = true;
    start(READY, undefined, {
      [LIST]: () =>
        fail ? new Response("{}", { status: 500 }) : json(listOf([])),
    });
    const retry = await screen.findByRole("button", { name: "Try again" });
    screen.getByText(/could not be loaded/);
    fail = false;
    fireEvent.click(retry);
    await screen.findByRole("button", { name: "Connect Telegram: HartMesh" });
  });

  it("offers That was me only after the conflict ended", async () => {
    start(READY, listOf([bot({ health: "conflict" })]));
    await screen.findByText(/Another program is using this bot's token/);
    expect(screen.queryByRole("button", { name: "That was me" })).toBeNull();
    cleanup();
    clearClients();

    start(READY, listOf([bot({ acts_paused_since: ago(60) })]));
    await screen.findByRole("button", { name: "That was me" });
  });

  it("Remove, Connect a different account and Disconnect all call their routes after the confirmation", async () => {
    const connect = { url: "https://t.me/x?start=code", expires_at: ago(-600) };
    const calls = start(READY, listOf([bot()]), {
      "DELETE /api/telegram-bots/link-a": () =>
        new Response(null, { status: 204 }),
      "POST /api/telegram-bots/link-a/disconnect": () =>
        json({ bot: bot(), connect }),
      "POST /api/telegram-bots/disconnect-all": () => json({ disconnected: 1 }),
    });
    const posted = () =>
      calls.filter(({ method }) => method !== "GET").map(({ url }) => url);

    await openRowAction("Remove bot");
    expect(posted()).toEqual([]);
    fireEvent.click(
      await screen.findByRole("button", { name: "Remove bot", hidden: false }),
    );
    await screen.findByText(
      "Removed. To delete the bot from Telegram, send /deletebot to BotFather.",
    );
    expect(posted()).toEqual(["/api/telegram-bots/link-a"]);

    await openRowAction("Connect a different Telegram account");
    fireEvent.click(
      await screen.findByRole("button", {
        name: "Disconnect and get a new link",
      }),
    );
    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(1));
    expect(posted()[1]).toBe("/api/telegram-bots/link-a/disconnect");

    fireEvent.click(await screen.findByText("Disconnect all bots"));
    await screen.findByText("Disconnect your bot?");
    expect(posted()).toHaveLength(2);
    const buttons = screen.getAllByRole("button", {
      name: "Disconnect all bots",
    });
    fireEvent.click(buttons[buttons.length - 1]!);
    await screen.findByText("All bots are disconnected.");
    expect(posted()[2]).toBe("/api/telegram-bots/disconnect-all");
  });

  it("the administrator's block shows counts and no username", async () => {
    auth.user = {
      id: "alice",
      system_role: "admin",
      permissions: ["agents:read"],
    };
    start(READY, listOf([]), {
      [ADMIN]: () =>
        json({
          enabled: true,
          reason: null,
          bots: 2,
          people: 1,
          polling: 2,
          failing: 0,
          held: 0,
          limits: { per_person: 10, deployment: 100 },
          voice: "available",
          voice_provider: "gemini",
        }),
    });
    await screen.findByText(/2 bots for 1 person: 2 working/);
    screen.getByText("One person can connect up to 10 bots; 100 bots in all.");
    screen.getByText(/Voice notes are turned into text by Google Gemini/);
    expect(document.body.textContent).not.toContain("@");
  });

  it("the administrator's block says who can switch voice notes on", async () => {
    auth.user = {
      id: "alice",
      system_role: "admin",
      permissions: ["agents:read"],
    };
    start(READY, listOf([]), {
      [ADMIN]: () =>
        json({
          enabled: true,
          reason: null,
          bots: 0,
          people: 0,
          polling: 0,
          failing: 0,
          held: 0,
          limits: { per_person: 10, deployment: 100 },
          voice: "unavailable",
          voice_provider: null,
        }),
    });
    await screen.findByText("Nobody has connected a Telegram bot yet.");
    screen.getByText(/Voice notes are not switched on here/);
  });

  it("focuses the row an address names and takes the name out of the address", async () => {
    navigation.query = "settings=channels&telegram=chat";
    const scroll = rs.fn();
    window.HTMLElement.prototype.scrollIntoView = scroll;
    start(READY, listOf([bot()]));
    await waitFor(() =>
      expect(window.location.search).toBe("?settings=channels"),
    );
    expect(document.activeElement?.getAttribute("data-telegram-target")).toBe(
      "chat",
    );
    expect(scroll).toHaveBeenCalled();
  });

  describe("with the link that opens Settings", () => {
    const addressLands = () => {
      window.history.replaceState(null, "", `/workspace?${navigation.query}`);
      navigation.replace.mockImplementation((href: string) => {
        navigation.query = href.split("?")[1] ?? "";
        window.history.replaceState(null, "", href);
      });
    };

    it("leaves a target on the address for a section that mounts late", async () => {
      navigation.query = "settings=channels&telegram=chat";
      addressLands();
      renderOpened();
      render(<WorkspaceSettingsDeepLink />);
      await waitFor(() => expect(getSettingsDialogSnapshot().open).toBe(true));
      // The router answers before the two lazy chunks that hold the section.
      await new Promise((resolve) => setTimeout(resolve, 20));
      expect(window.location.search).toBe(`?${navigation.query}`);
      start(READY, listOf([]));
      await screen.findByTestId("set-up-for");
      expect(screen.getByTestId("set-up-for").textContent).toBe("chat");
      expect(window.location.search).toBe(
        "?settings=channels&telegram=chat&telegram_setup=1",
      );
      expect(window.history.state.telegramSetup).toBe(true);
    });

    it("takes everything off the address when Settings closes", async () => {
      navigation.query = "settings=channels&telegram=chat";
      addressLands();
      render(<WorkspaceSettingsDeepLink />);
      await waitFor(() => expect(getSettingsDialogSnapshot().open).toBe(true));
      act(() => setSettingsDialogOpen(false));
      await waitFor(() => expect(window.location.search).toBe(""));
    });
  });

  it("reads the administrator's counts again with the list", async () => {
    auth.user = {
      id: "alice",
      system_role: "admin",
      permissions: ["agents:read"],
    };
    const calls = start(READY, listOf([]), {
      [ADMIN]: () =>
        json({
          enabled: true,
          reason: null,
          bots: 0,
          people: 0,
          polling: 0,
          failing: 0,
          held: 0,
          limits: { per_person: 10, deployment: 100 },
          voice: "unavailable",
          voice_provider: null,
        }),
    });
    await screen.findByText("Nobody has connected a Telegram bot yet.");
    const reads = () =>
      calls.filter(({ url }) => url.endsWith("/admin/summary")).length;
    const before = reads();
    await act(async () => {
      await queries().invalidateQueries({ queryKey: ["telegram-bots"] });
    });
    expect(reads()).toBeGreaterThan(before);
  });

  it("keeps the rows when a later read fails", async () => {
    let healthy = true;
    start(READY, undefined, {
      [LIST]: () =>
        healthy ? json(listOf([bot()])) : new Response("{}", { status: 500 }),
    });
    await waitFor(() => expect(rowsShown()).toEqual(["HartMesh"]));
    healthy = false;
    await act(async () => {
      await queries().refetchQueries({ queryKey: ["telegram-bots"] });
    });
    expect(rowsShown()).toEqual(["HartMesh"]);
    expect(
      screen.queryByText(
        "Your Telegram bots could not be loaded. Check your connection and refresh.",
      ),
    ).toBeNull();
  });

  it("says so when the first read fails, and offers another", async () => {
    let healthy = false;
    start(READY, undefined, {
      [LIST]: () =>
        healthy ? json(listOf([bot()])) : new Response("{}", { status: 500 }),
    });
    await screen.findByText(
      "Your Telegram bots could not be loaded. Check your connection and refresh.",
    );
    healthy = true;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(rowsShown()).toEqual(["HartMesh"]));
  });

  it("opens the set-up for an address that names a row without a bot", async () => {
    navigation.query = "settings=channels&telegram=custom_agent.alpha";
    agents.list = [{ name: "alpha" }];
    renderOpened();
    start(READY, listOf([]));
    await screen.findByTestId("set-up-for");
    expect(screen.getByTestId("set-up-for").textContent).toBe(
      "custom_agent.alpha",
    );
  });

  it("waits for the custom agents before reading an address", async () => {
    navigation.query = "settings=channels&telegram=custom_agent.alpha";
    agents.isLoading = true;
    renderOpened();
    start(READY, listOf([]));
    await screen.findByRole("button", { name: "Connect Telegram: HartMesh" });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(window.location.search).toBe(`?${navigation.query}`);
    expect(screen.queryByTestId("set-up-for")).toBeNull();
  });

  it("does not open a set-up that could not work", async () => {
    navigation.query = "settings=channels&telegram=chat";
    renderOpened();
    start(
      { enabled: true, bots: "unavailable", reason: "secret-missing" },
      listOf([]),
    );
    await waitFor(() =>
      expect(window.location.search).toBe("?settings=channels"),
    );
    expect(screen.queryByTestId("set-up-for")).toBeNull();
  });

  it("ignores an address that names no row", async () => {
    navigation.query = "settings=channels&telegram=custom_agent.nobody";
    renderOpened();
    start(READY, listOf([]));
    await waitFor(() =>
      expect(window.location.search).toBe("?settings=channels"),
    );
    expect(screen.queryByTestId("set-up-for")).toBeNull();
  });

  it("offers nothing held here after Disconnect all", async () => {
    const expires = ago(-600);
    const waiting = () =>
      bot({
        state: "waiting_connect",
        connected_as: null,
        connect_expires_at: expires,
      });
    let state = listOf([waiting()]);
    start(READY, undefined, {
      [LIST]: () => json(state),
      "POST /api/telegram-bots/link-a/connect": () =>
        json({ url: "https://t.me/x?start=c", expires_at: expires }),
      "POST /api/telegram-bots/disconnect-all": () => {
        state = listOf([waiting()]);
        return json({ disconnected: 1 });
      },
    });
    fireEvent.click(
      await screen.findByRole("button", { name: "Disconnect all bots" }),
    );
    await screen.findByText("Disconnect your bot?");
    holdTelegramConnect(
      "link-a",
      { url: "https://t.me/x?start=old", expires_at: expires },
      telegramConnectEpoch(),
    );
    await screen.findByRole("link", {
      name: "Open the chat",
      hidden: true,
    });
    const buttons = screen.getAllByRole("button", {
      name: "Disconnect all bots",
    });
    fireEvent.click(buttons[buttons.length - 1]!);
    await screen.findByText("All bots are disconnected.");
    await screen.findByRole("button", { name: "Open the chat" });
    expect(screen.queryByRole("link", { name: "Open the chat" })).toBeNull();
  });

  it("drops an address that arrives after Disconnect all", async () => {
    let answer: (response: Response) => void = () => undefined;
    const pending = new Promise<Response>((resolve) => {
      answer = resolve;
    });
    start(
      READY,
      listOf([bot({ state: "waiting_connect", connected_as: null })]),
    );
    const route = rs.mocked(fetch).getMockImplementation()!;
    rs.mocked(fetch).mockImplementation((url, init) =>
      (url as string).endsWith("/connect") ? pending : route(url, init),
    );
    const opened = {
      closed: false,
      close: rs.fn(),
      location: { replace: rs.fn() },
      opener: {},
    };
    rs.spyOn(window, "open").mockReturnValue(opened as unknown as Window);
    fireEvent.click(
      await screen.findByRole("button", { name: "Open the chat" }),
    );
    await waitFor(() =>
      expect(
        rs
          .mocked(fetch)
          .mock.calls.some(([url]) => (url as string).endsWith("/connect")),
      ).toBe(true),
    );
    discardTelegramConnects();
    answer(json({ url: "https://t.me/x?start=dead", expires_at: ago(-600) }));
    await waitFor(() => expect(opened.close).toHaveBeenCalled());
    expect(opened.location.replace).not.toHaveBeenCalled();
    expect(screen.queryByRole("link", { name: "Open the chat" })).toBeNull();
  });

  it("lets a late answer close only its own dialog", async () => {
    let answer: (response: Response) => void = () => undefined;
    const pending = new Promise<Response>((resolve) => {
      answer = resolve;
    });
    agents.list = [{ name: "alpha" }];
    start(
      READY,
      listOf([
        bot(),
        bot({
          id: "link-b",
          agent_kind: "custom_agent",
          agent_ref: "alpha",
          agent_name: "alpha",
        }),
      ]),
    );
    const route = rs.mocked(fetch).getMockImplementation()!;
    rs.mocked(fetch).mockImplementation((url, init) =>
      init?.method === "DELETE" ? pending : route(url, init),
    );
    await openRowAction("Remove bot");
    await screen.findByText("Remove HartMesh's Telegram bot?");
    const confirm = screen.getAllByRole("button", { name: "Remove bot" });
    fireEvent.click(confirm[confirm.length - 1]!);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() =>
      expect(screen.queryByText("Remove HartMesh's Telegram bot?")).toBeNull(),
    );
    await openRowAction("Remove bot", "alpha");
    await screen.findByText("Remove alpha's Telegram bot?");
    answer(new Response(null, { status: 204 }));
    await screen.findByText(
      "Removed. To delete the bot from Telegram, send /deletebot to BotFather.",
    );
    await new Promise((resolve) => setTimeout(resolve, 20));
    screen.getByText("Remove alpha's Telegram bot?");
  });

  it("reads a waiting row as expired when its time passes, with no new answer", async () => {
    const intervals = rs.spyOn(globalThis, "setInterval");
    const now = Date.now();
    start(
      READY,
      listOf([
        bot({
          state: "waiting_connect",
          connected_as: null,
          connect_expires_at: new Date(now + 60_000).toISOString(),
        }),
      ]),
    );
    await screen.findByText("Waiting for you to press Start");
    const tick = intervals.mock.calls.find(([, delay]) => delay === 5000)?.[0];
    rs.spyOn(Date, "now").mockReturnValue(now + 120_000);
    act(() => (tick as () => void)());
    await screen.findByText("The link expired");
  });

  it("leaves the settings block and its time zones out of the clock's tick", async () => {
    const intervals = rs.spyOn(globalThis, "setInterval");
    // The block lists the zones once each time it renders.
    const zones = rs.spyOn(Intl, "supportedValuesOf");
    const now = Date.now();
    start(
      READY,
      listOf(
        [
          bot({
            state: "waiting_connect",
            connected_as: null,
            connect_expires_at: new Date(now + 60_000).toISOString(),
          }),
        ],
        { settings: SETTINGS },
      ),
    );
    await screen.findByText("Waiting for you to press Start");
    await screen.findByText("Messages from your bots");
    const renders = zones.mock.calls.length;
    expect(renders).toBeGreaterThan(0);
    const tick = intervals.mock.calls.find(([, delay]) => delay === 5000)?.[0];
    rs.spyOn(Date, "now").mockReturnValue(now + 120_000);
    act(() => (tick as () => void)());
    // The tick reached the rows, so the section did render again around the block.
    await screen.findByText("The link expired");
    expect(zones.mock.calls.length).toBe(renders);
  });

  it("Try now calls its route and shows no message", async () => {
    const calls = start(READY, listOf([bot({ health: "stopped" })]), {
      "POST /api/telegram-bots/link-a/retry": () => json({ bot: bot() }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Try now" }));
    await waitFor(() =>
      expect(calls.some(({ url }) => url.endsWith("/retry"))).toBe(true),
    );
    expect(
      calls.find(({ url }) => url.endsWith("/retry"))?.body,
    ).toBeUndefined();
    expect(toast.success).not.toHaveBeenCalled();
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("Apply name and picture says it was applied, and Telegram being out of reach", async () => {
    let answer = () => json({ bot: bot() });
    start(READY, listOf([bot({ profile_synced: false })]), {
      "POST /api/telegram-bots/link-a/profile": () => answer(),
    });
    const buttons = await screen.findAllByRole("button", {
      name: "Apply name and picture again",
    });
    fireEvent.click(buttons[0]!);
    await screen.findByText("Name and picture applied.");
    answer = () =>
      json({ detail: "not shown", reason: "telegram-unreachable" }, 502);
    fireEvent.click(buttons[0]!);
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "HartMesh could not reach Telegram. Nothing was saved. Try again in a minute.",
      ),
    );
  });

  it("Use it here on a row asks first, then takes the webhook over", async () => {
    const calls = start(
      READY,
      listOf([bot({ health: "conflict", webhook_host: "x.test" })]),
      {
        "POST /api/telegram-bots/link-a/retry": () => json({ bot: bot() }),
      },
    );
    fireEvent.click(await screen.findByRole("button", { name: "Use it here" }));
    await screen.findByText("Use this bot here?");
    expect(calls.some(({ url }) => url.endsWith("/retry"))).toBe(false);
    const buttons = screen.getAllByRole("button", { name: "Use it here" });
    fireEvent.click(buttons[buttons.length - 1]!);
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "Done. This bot now answers here.",
      ),
    );
    expect(calls.find(({ url }) => url.endsWith("/retry"))?.body).toEqual({
      take_over_webhook: true,
    });
  });

  it("Use it here says it did not work while the webhook is still in place", async () => {
    const held = bot({ health: "conflict", webhook_host: "x.test" });
    const calls = start(READY, listOf([held]), {
      "POST /api/telegram-bots/link-a/retry": () => json({ bot: held }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Use it here" }));
    await screen.findByText("Use this bot here?");
    const buttons = screen.getAllByRole("button", { name: "Use it here" });
    fireEvent.click(buttons[buttons.length - 1]!);
    await waitFor(() =>
      expect(calls.some(({ url }) => url.endsWith("/retry"))).toBe(true),
    );
    await waitFor(() =>
      expect(screen.queryByText("Use this bot here?")).toBeNull(),
    );
    expect(toast.success).not.toHaveBeenCalled();
    expect(toast.error).toHaveBeenCalledWith("That did not work. Try again.");
  });

  it("does not let a stray press close Remove bot", async () => {
    start(READY, listOf([bot()]));
    await openRowAction("Remove bot");
    const dialog = await screen.findByRole("alertdialog");
    expect(screen.queryByRole("button", { name: "Close" })).toBeNull();
    fireEvent.pointerDown(document.body);
    expect(dialog.isConnected).toBe(true);
  });

  it("That was me says nothing when another tab already did it", async () => {
    start(READY, listOf([bot({ acts_paused_since: ago(60) })]), {
      "POST /api/telegram-bots/link-a/acknowledge-conflict": () =>
        json({ detail: "not shown", reason: "no-conflict" }, 409),
    });
    fireEvent.click(await screen.findByRole("button", { name: "That was me" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "Yes, that was me" }),
    );
    await waitFor(() =>
      expect(screen.queryByText("Was the other program yours?")).toBeNull(),
    );
    expect(toast.error).not.toHaveBeenCalled();
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("offers the replacement beside That was me", async () => {
    start(READY, listOf([bot({ acts_paused_since: ago(60) })]));
    fireEvent.click(await screen.findByRole("button", { name: "That was me" }));
    await screen.findByText("Was the other program yours?");
    const paste = screen.getAllByRole("button", { name: "Paste a new token" });
    fireEvent.click(paste[paste.length - 1]!);
    await screen.findByText("Paste a new token for HartMesh's bot");
  });

  it("says when too many links wait, and nothing when the bot is already connected", async () => {
    let reason = "too-many-codes";
    start(READY, listOf([bot({ state: "held" })]), {
      "POST /api/telegram-bots/link-a/connect": () =>
        json({ detail: "not shown", reason }, 409),
    });
    const closed = rs.fn();
    rs.spyOn(window, "open").mockReturnValue({
      closed: false,
      close: closed,
      opener: {},
    } as unknown as Window);
    const reconnect = await screen.findByRole("button", { name: "Reconnect" });
    fireEvent.click(reconnect);
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    expect(toast.error.mock.calls[0]?.[0]).toMatch(/Five of your bots/);
    expect(closed).toHaveBeenCalledTimes(1);

    reason = "already-connected";
    fireEvent.click(await screen.findByRole("button", { name: "Reconnect" }));
    await waitFor(() => expect(closed).toHaveBeenCalledTimes(2));
    expect(toast.error).toHaveBeenCalledTimes(1);
  });

  it("offers Open chat as a link only while the page holds a live address", async () => {
    const expires = ago(-600);
    const calls = start(
      READY,
      listOf([
        bot({
          state: "waiting_connect",
          connected_as: null,
          connect_expires_at: expires,
        }),
      ]),
      {
        "POST /api/telegram-bots/link-a/connect": () =>
          json({ url: "https://t.me/x?start=c", expires_at: expires }),
      },
    );
    const open = await screen.findByRole("button", {
      name: "Open the chat",
    });
    const opened = {
      closed: false,
      location: { replace: rs.fn() },
      opener: {},
    };
    rs.spyOn(window, "open").mockReturnValue(opened as unknown as Window);
    fireEvent.click(open);
    await waitFor(() =>
      expect(opened.location.replace).toHaveBeenCalledWith(
        "https://t.me/x?start=c",
      ),
    );
    expect(calls.some(({ url }) => url.endsWith("/link-a/connect"))).toBe(true);
    const link = await screen.findByRole("link", {
      name: "Open the chat",
    });
    expect(link.getAttribute("href")).toBe("https://t.me/x?start=c");
  });
});

it("discovers own synths before shared ones and custom agents, excluding unfinished targets", async () => {
  agents.list = [{ name: "Custom" }];
  const own = instance({
    id: "11111111111111111111111111111111",
    name: "Zoe",
  });
  const colleague = instance({
    id: "22222222222222222222222222222222",
    name: "Ada",
    owner_id: "bob",
    access: "shared",
  });
  const another = instance({ owner_id: "bob", access: "shared" });
  const unfinished = instance({
    id: "33333333333333333333333333333333",
    name: "Unfinished",
    status: "provisioning",
  });
  start(READY, undefined, {
    "GET /api/features": () =>
      json({
        telegram: READY,
        agents_api: { enabled: true },
        agent_instances: INSTANCE_FEATURE,
      }),
    "GET /api/agent-instances?limit=100&offset=0": () =>
      json({ instances: [colleague, own, unfinished, another] }),
    ...Object.fromEntries(
      [own, colleague, another, unfinished].map((entry) => [
        `GET /api/agent-instances/${entry.id}`,
        () => json(entry),
      ]),
    ),
  });
  await waitFor(() =>
    expect(rowsShown()).toEqual(["HartMesh", "Zoe", "Ada", "Mira", "Custom"]),
  );
  await waitFor(() =>
    expect(
      screen
        .getAllByRole("button", { name: /^Connect Telegram: / })
        .filter((button) => button.getAttribute("aria-disabled") !== "true"),
    ).toHaveLength(5),
  );
});

it("does not open an instance deep link until its current detail permits Connect", async () => {
  navigation.query =
    "settings=channels&telegram=agent.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
  const current = instance({ status: "provisioning" });
  const calls = start(READY, undefined, {
    "GET /api/features": () =>
      json({ telegram: READY, agent_instances: INSTANCE_FEATURE }),
    "GET /api/agent-instances?limit=100&offset=0": () =>
      json({ instances: [instance()] }),
    "GET /api/agent-instances/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa": () =>
      json(current),
  });
  renderOpened();
  await waitFor(() =>
    expect(
      calls.some((c) => c.url.endsWith("/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")),
    ).toBe(true),
  );
  await waitFor(() =>
    expect(window.location.search).toBe("?settings=channels"),
  );
  expect(screen.queryByTestId("set-up-for")).toBeNull();
  const row = document.querySelector(
    '[data-telegram-target="agent.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]',
  )!;
  expect(row.querySelector("bdi")?.textContent).toBe("Mira");
  expect(row.querySelector("button")).toBeNull();
});

it("holds Connect in its place while the synth is read, without a second line", async () => {
  let detailed!: (answer: Response) => void;
  start(READY, undefined, {
    "GET /api/features": () =>
      json({ telegram: READY, agent_instances: INSTANCE_FEATURE }),
    "GET /api/agent-instances?limit=100&offset=0": () =>
      json({ instances: [instance()] }),
    [`GET /api/agent-instances/${"a".repeat(32)}`]: () =>
      new Promise((resolve) => {
        detailed = resolve;
      }),
  });
  renderOpened();
  const connect = await screen.findByRole("button", {
    name: "Connect Telegram: Mira",
  });
  await waitFor(() => expect(detailed).toBeDefined());
  const row = connect.closest("[data-telegram-row]")!;
  const shown = row.textContent;
  expect(shown).toContain("Your synthConnect");
  expect(shown).not.toContain("Loading");
  expect(connect.getAttribute("aria-disabled")).toBe("true");
  fireEvent.click(connect);
  expect(screen.queryByTestId("set-up-for")).toBeNull();
  await act(async () => detailed(json(instance())));
  await waitFor(() =>
    expect(connect.getAttribute("aria-disabled")).not.toBe("true"),
  );
  expect(connect.isConnected).toBe(true);
  expect(row.textContent).toBe(shown);
  fireEvent.click(connect);
  await screen.findByTestId("set-up-for");
});

it("keeps a bot whose target is gone, with Change setup and Remove bot", async () => {
  start(
    READY,
    listOf([
      bot({ agent_kind: "instance", agent_ref: null, agent_name: null }),
    ]),
  );
  await waitFor(() =>
    expect(rowsShown()).toEqual(["HartMesh", "@chat_abc_bot"]),
  );
  const row = document.querySelectorAll<HTMLElement>("[data-telegram-row]")[1]!;
  within(row).getByRole("button", { name: "Remove bot" });
  fireEvent.click(
    within(row).getByRole("button", {
      name: "Change setup: @chat_abc_bot's bot",
    }),
  );
  await screen.findByRole("dialog", { name: "@chat_abc_bot's bot" });
});

it("keeps the focus on Change setup when a waiting bot connects by itself", async () => {
  let list = listOf([
    bot({
      state: "waiting_connect",
      connected_as: null,
      connect_expires_at: ago(-600),
    }),
  ]);
  start(READY, undefined, { [LIST]: () => json(list) });
  const change = await screen.findByRole("button", {
    name: "Change setup: HartMesh's bot",
  });
  change.focus();
  list = listOf([bot()]);
  await act(async () => {
    await queries().invalidateQueries({ queryKey: ["telegram-bots"] });
  });
  await screen.findByRole("link", { name: "Open in Telegram: HartMesh" });
  expect(document.activeElement).toBe(change);
});

it.each([
  ["Telegram is off for the synth", "policy"],
  ["synths cannot run", "execution"],
])(
  "gives the focus to the row after Remove bot where %s, and once only",
  async (_name, cause) => {
    const id = "a".repeat(32);
    const synth = instance({ access: "shared", owner_id: "bob" });
    const policies =
      cause === "policy" ? [{ instance_id: id, policy: "off" as const }] : [];
    let list = listOf([bot({ agent_kind: "instance", agent_ref: id })], {
      policies,
    });
    let execution = cause === "execution" ? "unavailable" : "ready";
    start(READY, undefined, {
      [LIST]: () => json(list),
      "GET /api/features": () =>
        json({
          telegram: READY,
          agent_instances: {
            ...INSTANCE_FEATURE,
            execution,
            reason: execution === "ready" ? null : "operator-hold",
          },
        }),
      "GET /api/agent-instances?limit=100&offset=0": () =>
        json({ instances: [synth] }),
      [`GET /api/agent-instances/${id}`]: () => json(synth),
      "DELETE /api/telegram-bots/link-a": () => {
        list = listOf([], { policies });
        return new Response(null, { status: 204 });
      },
    });
    await waitFor(() => expect(rowsShown()).toContain("Mira"));
    await openRowAction("Remove bot", "Mira");
    const question = await screen.findByRole("alertdialog");
    fireEvent.click(
      within(question).getByRole("button", { name: "Remove bot" }),
    );
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    const row = document.querySelector<HTMLElement>(
      `[data-telegram-target="agent.${id}"]`,
    )!;
    await waitFor(() => expect(document.activeElement).toBe(row));

    // Connect comes back later, when the person is somewhere else.
    const elsewhere = await screen.findByRole("button", {
      name: "Connect Telegram: HartMesh",
    });
    elsewhere.focus();
    list = listOf([]);
    execution = "ready";
    await act(async () => {
      await queries().invalidateQueries();
    });
    await screen.findByRole("button", { name: "Connect Telegram: Mira" });
    expect(document.activeElement).toBe(elsewhere);
  },
);

it("offers no Connect where synths are not offered", async () => {
  start(READY, undefined, {
    "GET /api/features": () =>
      json({
        telegram: READY,
        agent_instances: {
          ...INSTANCE_FEATURE,
          synths: { ...INSTANCE_FEATURE.synths, allowed: 0 },
        },
      }),
    "GET /api/agent-instances?limit=100&offset=0": () =>
      json({ instances: [instance()] }),
    [`GET /api/agent-instances/${"a".repeat(32)}`]: () => json(instance()),
  });
  await waitFor(() => expect(rowsShown()).toContain("Mira"));
  const row = document.querySelector(
    '[data-telegram-target="agent.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]',
  )!;
  await waitFor(() =>
    expect(row.textContent).toContain("Synths are not offered here."),
  );
  expect(row.querySelector("button")).toBeNull();
});

describe.each([
  [
    "English",
    createEnUS,
    {
      off: "You turned Telegram off for Mira.",
      kept: "Your bot is kept and works again when Telegram is turned on.",
      change: "Change it",
    },
  ],
  [
    "Chinese",
    createZhCN,
    {
      off: "你已为 Mira 关闭 Telegram。",
      kept: "你的机器人会保留，重新开启 Telegram 后即可恢复使用。",
      change: "更改",
    },
  ],
] as const)("Telegram turned off for a synth, in %s", (_name, create, own) => {
  const strings = create("HartMesh").telegramBots;
  const SYNTH = "a".repeat(32);

  async function row(withBot: boolean, access: "owner" | "shared") {
    i18n.t = create("HartMesh");
    const synth = instance(
      access === "owner" ? {} : { access, owner_id: "bob" },
    );
    start(
      READY,
      listOf(
        withBot
          ? [
              bot({
                agent_kind: "instance",
                agent_ref: SYNTH,
                health: "policy_off",
                policy: "off",
              }),
            ]
          : [],
        { policies: [{ instance_id: SYNTH, policy: "off" }] },
      ),
      {
        "GET /api/features": () =>
          json({ telegram: READY, agent_instances: INSTANCE_FEATURE }),
        "GET /api/agent-instances?limit=100&offset=0": () =>
          json({ instances: [synth] }),
        [`GET /api/agent-instances/${SYNTH}`]: () => json(synth),
      },
    );
    await waitFor(() => expect(rowsShown()).toContain("Mira"));
    return document.querySelector<HTMLElement>(
      `[data-telegram-target="agent.${SYNTH}"]`,
    )!;
  }
  afterEach(() => {
    i18n.t = createEnUS("HartMesh");
  });

  it.each([true, false])(
    "its owner reads who did it and reaches the setting, with a bot: %s",
    async (withBot) => {
      const shown = await row(withBot, "owner");
      await waitFor(() => expect(shown.textContent).toContain(own.off));
      expect(shown.textContent?.includes(own.kept)).toBe(withBot);
      expect(shown.textContent).not.toContain(
        strings.state.notAllowedConnect({ name: "Mira" }),
      );
      // Nothing is broken, so nothing warns.
      expect(shown.querySelector(".text-warn")).toBeNull();
      expect(
        within(shown)
          .getByRole("link", { name: own.change })
          .getAttribute("href"),
      ).toBe(
        `/workspace/instances?instance=${SYNTH}&tab=settings&section=telegram`,
      );
      if (!withBot) {
        expect(within(shown).queryByRole("button")).toBeNull();
        return;
      }
      // The bot is kept, and so is what could be done with it.
      fireEvent.click(within(shown).getByRole("button"));
      const dialog = await screen.findByRole("dialog", {
        name: strings.row.menuTitle({ name: "Mira" }),
      });
      const acts = Object.values(strings.action);
      expect(
        within(dialog)
          .getAllByRole("button")
          .map((button) => button.textContent ?? "")
          .filter((text) => acts.includes(text)),
      ).toEqual([
        strings.action.pasteToken,
        strings.action.otherAccount,
        strings.action.remove,
      ]);
    },
  );

  it.each([true, false])(
    "others read the usual sentence and has no such button, with a bot: %s",
    async (withBot) => {
      const shown = await row(withBot, "shared");
      const sentence = withBot
        ? strings.state.notAllowed({ name: "Mira" })
        : strings.state.notAllowedConnect({ name: "Mira" });
      await waitFor(() => expect(shown.textContent).toContain(sentence));
      expect(shown.textContent).not.toContain(own.off);
      expect(within(shown).queryByText(own.change)).toBeNull();
      expect(within(shown).queryByRole("link")).toBeNull();
    },
  );
});

it("keeps an instance deep link pending through delayed discovery and current detail", async () => {
  navigation.query = `settings=channels&telegram=agent.${"a".repeat(32)}`;
  let listed!: (answer: Response) => void;
  let detailed!: (answer: Response) => void;
  start(READY, undefined, {
    "GET /api/features": () =>
      json({ telegram: READY, agent_instances: INSTANCE_FEATURE }),
    "GET /api/agent-instances?limit=100&offset=0": () =>
      new Promise((resolve) => {
        listed = resolve;
      }),
    [`GET /api/agent-instances/${"a".repeat(32)}`]: () =>
      new Promise((resolve) => {
        detailed = resolve;
      }),
  });
  renderOpened();
  await waitFor(() => expect(listed).toBeDefined());
  expect(window.location.search).toBe(`?${navigation.query}`);
  await act(async () => listed(json({ instances: [instance()] })));
  await waitFor(() => expect(detailed).toBeDefined());
  expect(screen.queryByTestId("set-up-for")).toBeNull();
  expect(window.location.search).toBe(`?${navigation.query}`);
  await act(async () => detailed(json(instance())));
  await screen.findByTestId("set-up-for");
  expect(window.location.search).toBe(`?${navigation.query}&telegram_setup=1`);
  expect(window.history.state.telegramSetup).toBe(true);
});

it("offers retry after failed discovery without consuming the pending instance deep link", async () => {
  navigation.query = `settings=channels&telegram=agent.${"a".repeat(32)}`;
  let fail = true;
  start(READY, undefined, {
    "GET /api/features": () =>
      json({ telegram: READY, agent_instances: INSTANCE_FEATURE }),
    "GET /api/agent-instances?limit=100&offset=0": () =>
      fail ? json({}, 503) : json({ instances: [instance()] }),
    [`GET /api/agent-instances/${"a".repeat(32)}`]: () => json(instance()),
  });
  renderOpened();
  const retry = await screen.findByRole("button", { name: "Try again" });
  expect(window.location.search).toBe(`?${navigation.query}`);
  fail = false;
  fireEvent.click(retry);
  await screen.findByTestId("set-up-for");
});

it("shows one deployment execution notice before the instance rows", async () => {
  start(READY, undefined, {
    "GET /api/features": () =>
      json({
        telegram: READY,
        agent_instances: {
          ...INSTANCE_FEATURE,
          execution: "unavailable",
          reason: "operator-hold",
        },
      }),
    "GET /api/agent-instances?limit=100&offset=0": () =>
      json({ instances: [instance()] }),
    [`GET /api/agent-instances/${"a".repeat(32)}`]: () => json(instance()),
  });
  const notice = await screen.findByTestId("telegram-instance-notice");
  expect(notice.textContent).toContain("Synths are paused");
  expect(notice.nextElementSibling?.getAttribute("data-telegram-target")).toBe(
    `agent.${"a".repeat(32)}`,
  );
});

const MIRA = "a".repeat(32);

/** One synth of the person's own, with whatever a test changes in its routes. */
function miraRoutes(
  read: () => Response | Promise<Response>,
): Record<string, () => Response | Promise<Response>> {
  return {
    "GET /api/features": () =>
      json({ telegram: READY, agent_instances: INSTANCE_FEATURE }),
    "GET /api/agent-instances?limit=100&offset=0": () =>
      json({ instances: [instance()] }),
    [`GET /api/agent-instances/${MIRA}`]: read,
  };
}

it("keeps Connect when a synth cannot be read again", async () => {
  let reads = 0;
  let fail = false;
  start(
    READY,
    undefined,
    miraRoutes(() => {
      reads += 1;
      return fail ? new Response("{}", { status: 500 }) : json(instance());
    }),
  );
  const connect = await screen.findByRole("button", {
    name: "Connect Telegram: Mira",
  });
  await waitFor(() =>
    expect(connect.getAttribute("aria-disabled")).not.toBe("true"),
  );
  fail = true;
  const before = reads;
  await act(async () => {
    await queries().invalidateQueries();
  });
  expect(reads).toBeGreaterThan(before);
  await new Promise((resolve) => setTimeout(resolve, 20));
  screen.getByRole("button", { name: "Connect Telegram: Mira" });
});

it("gives the focus to the row where a focused Connect turns out blocked", async () => {
  let detailed!: (answer: Response) => void;
  start(
    READY,
    undefined,
    miraRoutes(
      () =>
        new Promise((resolve) => {
          detailed = resolve;
        }),
    ),
  );
  const connect = await screen.findByRole("button", {
    name: "Connect Telegram: Mira",
  });
  await waitFor(() => expect(detailed).toBeDefined());
  const row = connect.closest("[data-telegram-row]");
  connect.focus();
  await act(async () =>
    detailed(
      json(
        instance({
          execution: { execution: "unavailable", reason: "operator-hold" },
        }),
      ),
    ),
  );
  await waitFor(() => expect(connect.isConnected).toBe(false));
  await waitFor(() => expect(document.activeElement).toBe(row));
});

it("leaves the focus where the person went when a removed bot is read late", async () => {
  let list = listOf([bot()]);
  let fail = false;
  agents.list = [{ name: "alpha" }];
  start(READY, undefined, {
    [LIST]: () => (fail ? new Response("{}", { status: 500 }) : json(list)),
    "DELETE /api/telegram-bots/link-a": () => {
      fail = true;
      list = listOf([]);
      return new Response(null, { status: 204 });
    },
  });
  await openRowAction("Remove bot");
  const question = await screen.findByRole("alertdialog");
  fireEvent.click(within(question).getByRole("button", { name: "Remove bot" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  const elsewhere = screen.getByRole("button", {
    name: "Connect Telegram: alpha",
  });
  elsewhere.focus();
  fail = false;
  await act(async () => {
    await queries().invalidateQueries({ queryKey: ["telegram-bots"] });
  });
  await screen.findByRole("button", { name: "Connect Telegram: HartMesh" });
  expect(document.activeElement).toBe(elsewhere);
});

// On a wide screen the Settings window takes the focus when a question closes
// over a list that could not be read.
it("leads on to the row where the focus waits on the window around the list", async () => {
  let list = listOf([bot()]);
  let fail = false;
  start(READY, undefined, {
    [LIST]: () => (fail ? new Response("{}", { status: 500 }) : json(list)),
    "DELETE /api/telegram-bots/link-a": () => {
      fail = true;
      list = listOf([]);
      return new Response(null, { status: 204 });
    },
  });
  await openRowAction("Remove bot");
  const question = await screen.findByRole("alertdialog");
  fireEvent.click(within(question).getByRole("button", { name: "Remove bot" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  const around = document.body.appendChild(document.createElement("div"));
  around.setAttribute("role", "dialog");
  around.tabIndex = -1;
  around.focus();
  fail = false;
  await act(async () => {
    await queries().invalidateQueries({ queryKey: ["telegram-bots"] });
  });
  const connect = await screen.findByRole("button", {
    name: "Connect Telegram: HartMesh",
  });
  expect(document.activeElement).toBe(connect);
  around.remove();
});

it.each([
  ["Paste a new token", "Paste a new token for HartMesh's bot"],
  [
    "Connect a different Telegram account",
    "Connect a different Telegram account?",
  ],
])("names the bot's address in the window of %s", async (act_, title) => {
  start(READY, listOf([bot()]));
  await openRowAction(act_);
  const window_ = await screen.findByRole("dialog", { name: title });
  within(window_).getByText("@chat_abc_bot");
});

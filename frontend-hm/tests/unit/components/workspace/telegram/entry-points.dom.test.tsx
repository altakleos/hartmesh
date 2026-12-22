import { afterEach, describe, expect, it, rs } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import type { ReactNode } from "react";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
const auth = rs.hoisted(() => ({ user: { id: "alice", system_role: "user" } }));
const i18n = rs.hoisted(() => ({ t: {} as unknown }));
const local = rs.hoisted(() => ({
  dismissed: false,
  set: rs.fn(),
  push: rs.fn(),
  openSettings: rs.fn(),
  search: "",
}));
rs.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => auth }));
rs.mock("@/core/i18n/hooks", () => ({ useI18n: () => ({ t: i18n.t }) }));
rs.mock("@/core/settings", () => ({
  useLocalSettings: () => [
    { telegram: { offerDismissed: local.dismissed } },
    local.set,
  ],
}));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: local.push }),
  useSearchParams: () => new URLSearchParams(local.search),
}));
rs.mock("@/components/ui/sidebar", () => ({
  SidebarMenuItem: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
rs.mock("@/components/workspace/settings/settings-dialog-store", () => ({
  openSettingsDialog: local.openSettings,
}));

import { TelegramAgentCardButton } from "@/components/workspace/telegram/agent-card-button";
import {
  resetTelegramPageState,
  useTelegramPageState,
} from "@/components/workspace/telegram/setup-dialog-store";
import { TelegramSidebarRow } from "@/components/workspace/telegram/sidebar-row";
import { TelegramWelcomeCard } from "@/components/workspace/telegram/welcome-card";
import { fetch } from "@/core/api/fetcher";
import { createEnUS } from "@/core/i18n/locales/en-US";
import type { BotList } from "@/core/telegram-bots/api";
import { telegramTargetOf } from "@/core/telegram-bots/web-pages";

import {
  ago,
  bot,
  clearClients,
  json,
  listOf,
  renderWithClient,
  server,
} from "./support";

i18n.t = createEnUS("HartMesh");

const READY = { enabled: true, bots: "ready", reason: null };
const OFF = { enabled: false, bots: "unavailable", reason: "off" };
const MISSING = {
  enabled: true,
  bots: "unavailable",
  reason: "secret-missing",
};

function serve(
  telegram: unknown,
  list: BotList = listOf([]),
  branding: unknown = undefined,
) {
  const { handle } = server({
    "GET /api/features": () =>
      json({ agents_api: { enabled: true }, telegram, branding }),
    "GET /api/telegram-bots": () => json(list),
  });
  rs.mocked(fetch).mockImplementation(handle);
}

function Setup() {
  const { setup } = useTelegramPageState();
  return setup ? (
    <output data-testid="set-up-for">{telegramTargetOf(setup)}</output>
  ) : null;
}

afterEach(() => {
  cleanup();
  clearClients();
  resetTelegramPageState();
  rs.mocked(fetch).mockReset();
  local.dismissed = false;
  local.search = "";
  local.set.mockReset();
  local.push.mockReset();
  local.openSettings.mockReset();
});

const settle = () => new Promise((resolve) => setTimeout(resolve, 30));

describe("the welcome card", () => {
  it("is shown until Not now, which is remembered", async () => {
    serve(READY);
    renderWithClient(<TelegramWelcomeCard />);
    fireEvent.click(await screen.findByRole("button", { name: "Not now" }));
    expect(local.set).toHaveBeenCalledWith("telegram", {
      offerDismissed: true,
    });
    cleanup();
    clearClients();

    local.dismissed = true;
    serve(READY);
    renderWithClient(<TelegramWelcomeCard />);
    await settle();
    expect(screen.queryByTestId("telegram-welcome-card")).toBeNull();
  });

  it("opens the set-up for the ordinary chat", async () => {
    serve(READY);
    render(<Setup />);
    renderWithClient(<TelegramWelcomeCard />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Connect Telegram" }),
    );
    expect(await screen.findByTestId("set-up-for")).toBeTruthy();
    expect(screen.getByTestId("set-up-for").textContent).toBe("chat");
  });

  it("is absent when the ordinary chat has a bot or Telegram is switched off", async () => {
    serve(READY, listOf([bot()]));
    renderWithClient(<TelegramWelcomeCard />);
    await settle();
    expect(screen.queryByTestId("telegram-welcome-card")).toBeNull();
    cleanup();
    clearClients();

    serve(OFF);
    renderWithClient(<TelegramWelcomeCard />);
    await settle();
    expect(screen.queryByTestId("telegram-welcome-card")).toBeNull();
  });

  it("stays out of the page that creates a skill", async () => {
    local.search = "mode=skill";
    serve(READY);
    renderWithClient(<TelegramWelcomeCard />);
    await settle();
    expect(screen.queryByTestId("telegram-welcome-card")).toBeNull();
  });

  it("hides the welcome card when Telegram is unavailable", async () => {
    serve(MISSING);
    renderWithClient(<TelegramWelcomeCard />);
    await settle();
    expect(screen.queryByTestId("telegram-welcome-card")).toBeNull();
  });

  it.each([undefined, { company_name: "Example Services Co." }])(
    "uses the product title and body with branding %j",
    async (branding) => {
      serve(READY, listOf([]), branding);
      renderWithClient(<TelegramWelcomeCard />);
      await screen.findByRole("heading", { name: "Take HartMesh with you" });
      expect(screen.getByText(/Chat with HartMesh on Telegram/)).toBeTruthy();
    },
  );
});

describe("the sidebar row", () => {
  // It reads Connect until the list has answered, so each test waits for its own words.
  const shows = async (list: BotList, words: string) => {
    serve(READY, list);
    renderWithClient(<TelegramSidebarRow />);
    await waitFor(() =>
      expect(screen.getByRole("button").textContent).toBe(words),
    );
  };

  it("reads Connect, the number connected, or the number to check", async () => {
    await shows(listOf([]), "Connect");
    cleanup();
    clearClients();

    await shows(listOf([bot()]), "1 connected");
    cleanup();
    clearClients();

    await shows(listOf([bot({ state: "held" })]), "1 to check");
    cleanup();
    clearClients();

    await shows(
      listOf([
        bot({ id: "a", state: "blocked" }),
        bot({ id: "b", health: "stopped" }),
        bot({ id: "c" }),
      ]),
      "2 to check",
    );
  });

  it("says Press Start for a bot waiting for it, not that none is connected", async () => {
    await shows(
      listOf([
        bot({
          state: "waiting_connect",
          connected_as: null,
          connect_expires_at: ago(-600),
        }),
      ]),
      "Press Start",
    );
  });

  it("keeps counting a bot as connected while Telegram cannot be reached", async () => {
    await shows(listOf([bot({ health: "unreachable" })]), "1 connected");
    cleanup();
    clearClients();

    await shows(
      listOf([
        bot({ id: "a", health: "unreachable" }),
        bot({
          id: "b",
          state: "waiting_connect",
          connected_as: null,
          connect_expires_at: ago(-600),
        }),
      ]),
      "1 connected",
    );
  });

  it("notices a link run out, though no answer changed", async () => {
    rs.useFakeTimers({ toFake: ["setInterval", "Date"] });
    try {
      const running = bot({
        state: "waiting_connect",
        connected_as: null,
        connect_expires_at: ago(-2),
      });
      await shows(listOf([running]), "Press Start");
      act(() => {
        rs.advanceTimersByTime(6000);
      });
      expect(screen.getByRole("button").textContent).toBe("1 to check");
    } finally {
      rs.useRealTimers();
    }
  });

  it("says Paused while Telegram cannot run, whatever a row says", async () => {
    serve(MISSING, listOf([bot()]));
    renderWithClient(<TelegramSidebarRow />);
    await screen.findByRole("button", { name: "Paused" });
  });

  it("opens the section", async () => {
    serve(READY);
    renderWithClient(<TelegramSidebarRow />);
    fireEvent.click(await screen.findByRole("button", { name: "Connect" }));
    expect(local.openSettings).toHaveBeenCalledWith("channels");
  });
});

describe("the agent card's button", () => {
  const custom = bot({
    agent_kind: "custom_agent",
    agent_ref: "helper",
    agent_name: "helper",
  });
  const button = async () => {
    await settle();
    await waitFor(() => expect(screen.getByRole("button")).toBeTruthy());
    return screen.getByRole<HTMLButtonElement>("button");
  };

  it("the card's button reads Connect Telegram, or the short state of the bot", async () => {
    serve(READY);
    render(<Setup />);
    renderWithClient(<TelegramAgentCardButton name="helper" />);
    await settle();
    fireEvent.click(
      await screen.findByRole("button", { name: "Connect Telegram" }),
    );
    expect(await screen.findByTestId("set-up-for")).toBeTruthy();
    expect(screen.getByTestId("set-up-for").textContent).toBe(
      "custom_agent.helper",
    );
    cleanup();
    clearClients();

    serve(READY, listOf([custom]));
    renderWithClient(<TelegramAgentCardButton name="helper" />);
    fireEvent.click(await screen.findByTitle("Telegram: connected"));
    expect(local.push).toHaveBeenCalledWith(
      "/workspace/agents?settings=channels&telegram=custom_agent.helper",
    );
  });

  it("is hidden during company setup for a reader with no bots and keeps the disabled limit state", async () => {
    serve(OFF);
    renderWithClient(<TelegramAgentCardButton name="helper" />);
    await waitFor(() =>
      expect(
        rs
          .mocked(fetch)
          .mock.calls.some(([url]) => url === "/api/telegram-bots"),
      ).toBe(true),
    );
    expect(screen.queryByTitle("Telegram: turned off")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
    cleanup();
    clearClients();

    serve(READY, listOf([bot()], { limits: { per_person: 1, used: 1 } }));
    renderWithClient(<TelegramAgentCardButton name="helper" />);
    await screen.findByTitle("Telegram: not connected");
    expect((await button()).disabled).toBe(true);
  });

  it("offers nothing new while an administrator paused Telegram", async () => {
    const paused = { enabled: true, bots: "unavailable", reason: "off" };
    for (const [list, shown] of [
      [listOf([]), false],
      [listOf([bot()]), false],
      [listOf([custom]), true],
    ] as const) {
      serve(paused, list);
      renderWithClient(
        <>
          <TelegramWelcomeCard />
          <TelegramAgentCardButton name="helper" />
        </>,
      );
      await settle();
      await waitFor(() => expect(!!screen.queryByRole("button")).toBe(shown));
      expect(screen.queryByTestId("telegram-welcome-card")).toBeNull();
      expect(screen.queryByText("Connect Telegram")).toBeNull();
      cleanup();
      clearClients();
    }
  });

  it("is absent without an answer about Telegram", async () => {
    serve(null);
    renderWithClient(<TelegramAgentCardButton name="helper" />);
    await settle();
    expect(screen.queryByRole("button")).toBeNull();
  });
});

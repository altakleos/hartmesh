import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
} from "@testing-library/react";

const state = rs.hoisted(() => ({
  t: {} as unknown,
  known: true,
  reason: null as "off" | "secret-missing" | null,
  paused: false,
  push: rs.fn(),
  user: {
    id: "alice",
    system_role: "user",
    permissions: ["agents:read", "agents:write"],
  },
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: state.user }),
}));
rs.mock("@/core/i18n/hooks", () => ({ useI18n: () => ({ t: state.t }) }));
rs.mock("@/core/features/hooks", () => ({
  useTelegram: () => ({
    known: state.known,
    enabled: state.reason !== "off",
    bots: state.reason || state.paused ? "unavailable" : "ready",
    reason: state.paused ? "off" : state.reason,
  }),
  useAgentInstances: () => ({
    known: true,
    enabled: true,
    execution: "ready",
    reason: null,
    synths: { perUser: 3, allowed: 5 },
  }),
  useBranding: () => ({ providerName: "Acme" }),
  useStorage: () => ({ reason: null }),
}));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: state.push }),
  usePathname: () => "/workspace/instances",
  useSearchParams: () => new URLSearchParams("instance=agent-a&tab=settings"),
}));
import {
  TelegramInstanceConnect,
  TelegramInstanceState,
  TelegramInstanceNote,
  TelegramInstanceTip,
} from "@/components/workspace/telegram/instance-controls";
import {
  resetTelegramPageState,
  useTelegramPageState,
} from "@/components/workspace/telegram/setup-dialog-store";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { createEnUS } from "@/core/i18n/locales/en-US";

import { synthDetail } from "../../../../fixtures/synth";

import { bot, clearClients, json, listOf, renderWithClient } from "./support";
const instance = synthDetail({ id: "agent-a", name: "Mira" });
let bots = listOf([]);
let connected = 2;
function Opened() {
  const { setup } = useTelegramPageState();
  return (
    <output data-testid="target">
      {setup?.kind === "agent" ? setup.id : ""}
    </output>
  );
}
const render = (part: React.ReactNode) =>
  renderWithClient(
    <FileActionLifetimeProvider>
      {part}
      <Opened />
    </FileActionLifetimeProvider>,
  );
beforeEach(() => {
  state.t = createEnUS("HartMesh");
  state.known = true;
  state.reason = null;
  state.paused = false;
  state.user.system_role = "user";
  state.user.permissions = ["agents:read", "agents:write"];
  bots = listOf([]);
  connected = 2;
  rs.stubGlobal(
    "fetch",
    rs.fn(async (url: string) =>
      url.endsWith("/policy")
        ? json({ policy: "allowed", people: 3, connected })
        : json(bots),
    ),
  );
});
afterEach(() => {
  cleanup();
  clearClients();
  resetTelegramPageState();
  rs.unstubAllGlobals();
  rs.clearAllMocks();
});
it("offers Connect and the welcome tip only with current readiness and opens one target", async () => {
  render(
    <>
      <TelegramInstanceConnect instance={instance} />
      <TelegramInstanceTip instance={instance} />
    </>,
  );
  await waitFor(() =>
    expect(
      screen.getByRole<HTMLButtonElement>("button", {
        name: "Connect Telegram",
      }).disabled,
    ).toBe(false),
  );
  fireEvent.click(
    screen.getByRole("button", { name: "Chat with Mira on Telegram." }),
  );
  expect(screen.getByTestId("target").textContent).toBe("agent-a");
});
it("opens a healthy bot and shows its protected state", async () => {
  bots = listOf([
    bot({
      agent_kind: "instance",
      agent_ref: instance.id,
      policy: "protected",
    }),
  ]);
  render(
    <>
      <TelegramInstanceConnect instance={instance} />
      <TelegramInstanceState instance={instance} />
      <TelegramInstanceTip instance={instance} />
    </>,
  );
  expect(
    (
      await screen.findByRole("link", { name: "Open in Telegram" })
    ).getAttribute("href"),
  ).toBe("https://t.me/chat_abc_bot");
  await screen.findByText(
    "Connected as Rosa. What Mira sends cannot be forwarded or saved.",
  );
  expect(screen.queryByText("Chat with Mira on Telegram.")).toBeNull();
});
it("opens settings for a bot needing attention and keeps the instance page query", async () => {
  bots = listOf([
    bot({
      agent_kind: "instance",
      agent_ref: instance.id,
      health: "token_rejected",
    }),
  ]);
  render(<TelegramInstanceConnect instance={instance} />);
  fireEvent.click(
    await screen.findByRole("button", { name: "Telegram settings" }),
  );
  expect(state.push).toHaveBeenCalledWith(
    "/workspace/instances?instance=agent-a&tab=settings&settings=channels&telegram=agent.agent-a",
  );
});
it("disables Connect and hides the tip while the owner keeps Telegram off", async () => {
  bots = listOf([], {
    policies: [{ instance_id: instance.id, policy: "off" }],
  });
  render(
    <>
      <TelegramInstanceConnect instance={instance} />
      <TelegramInstanceTip instance={instance} />
    </>,
  );
  await screen.findByText("You turned Telegram off for Mira.");
  expect(
    screen.getByRole<HTMLButtonElement>("button", { name: "Connect Telegram" })
      .disabled,
  ).toBe(true);
  expect(screen.queryByText("Chat with Mira on Telegram.")).toBeNull();
  // The choice itself stands on this page.
  expect(screen.queryByText("Change it")).toBeNull();
});
it.each([
  [
    "owner",
    true,
    "You turned Telegram off for Mira. Your bot is kept and works again when Telegram is turned on.",
  ],
  [
    "shared",
    true,
    "Telegram is turned off for Mira by Mira's owner. The bot is kept and works again when Telegram is turned on.",
  ],
  ["shared", false, "Telegram is turned off for Mira by Mira's owner."],
] as const)(
  "says on the synth's page to %s, with a bot %s, who turned Telegram off",
  async (access, withBot, sentence) => {
    const synth = { ...instance, access };
    bots = listOf(
      withBot
        ? [
            bot({
              agent_kind: "instance",
              agent_ref: instance.id,
              health: "policy_off",
              policy: "off",
            }),
          ]
        : [],
      { policies: [{ instance_id: instance.id, policy: "off" }] },
    );
    render(
      <>
        <TelegramInstanceState instance={synth} />
        <TelegramInstanceConnect instance={synth} />
      </>,
    );
    await screen.findByText(sentence);
    expect(screen.queryByText("Change it")).toBeNull();
  },
);
it("reads the owner's counts for the rename/delete notes without needing an own bot", async () => {
  render(
    <>
      <TelegramInstanceNote instance={instance} kind="rename" />
      <TelegramInstanceNote instance={instance} kind="delete" />
    </>,
  );
  await screen.findByText("Renaming Mira also renames Mira's Telegram bots.");
  await screen.findByText("2 Telegram bots connected to Mira stop answering.");
  expect(
    rs
      .mocked(fetch)
      .mock.calls.filter(
        ([url]) => typeof url === "string" && url.endsWith("/policy"),
      ),
  ).toHaveLength(1);
});
it.each(["user", "admin"])(
  "hides connecting and its explanation during company setup for %s",
  async (role) => {
    state.user.system_role = role;
    for (const reason of ["off", "secret-missing"] as const) {
      state.reason = reason;
      render(
        <>
          <TelegramInstanceConnect instance={instance} />
          <TelegramInstanceTip instance={instance} />
        </>,
      );
      await waitFor(() =>
        expect(
          rs
            .mocked(fetch)
            .mock.calls.some(([url]) => url === "/api/telegram-bots"),
        ).toBe(true),
      );
      expect(screen.queryByRole("button")).toBeNull();
      expect(
        screen.queryByText(/Telegram is switched off|tokens is missing/),
      ).toBeNull();
      cleanup();
      clearClients();
    }
  },
);

it("offers no new bot while an administrator paused Telegram", async () => {
  state.paused = true;
  bots = listOf([bot()]);
  render(
    <>
      <TelegramInstanceConnect instance={instance} />
      <TelegramInstanceTip instance={instance} />
    </>,
  );
  await waitFor(() => expect(fetch).toHaveBeenCalled());
  await act(async () => undefined);
  expect(screen.queryByRole("button")).toBeNull();
  cleanup();
  clearClients();

  // A bot that this synth already has keeps the way to its settings.
  bots = listOf([bot({ agent_kind: "instance", agent_ref: instance.id })]);
  render(<TelegramInstanceConnect instance={instance} />);
  await screen.findByRole("button", { name: "Telegram settings" });
  expect(screen.queryByRole("button", { name: "Connect Telegram" })).toBeNull();
});

it("does not offer Telegram when feature discovery is unknown", async () => {
  state.known = false;
  render(
    <>
      <TelegramInstanceConnect instance={instance} />
      <TelegramInstanceState instance={instance} />
      <TelegramInstanceTip instance={instance} />
      <TelegramInstanceNote instance={instance} kind="rename" />
    </>,
  );
  await act(async () => undefined);
  expect(screen.queryByRole("button")).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
});

it("shows a load failure instead of leaving Connect on a permanent loading hint", async () => {
  rs.mocked(fetch).mockImplementation(async () =>
    json({ reason: "unavailable" }, 503),
  );
  render(<TelegramInstanceConnect instance={instance} />);
  await screen.findByText(
    "Your Telegram bots could not be loaded. Check your connection and refresh.",
  );
  expect(
    screen.getByRole<HTMLButtonElement>("button", { name: "Connect Telegram" })
      .disabled,
  ).toBe(true);
});
it("omits the owner's notes and policy reads for anyone else", async () => {
  render(
    <TelegramInstanceNote
      instance={{ ...instance, access: "shared" }}
      kind="rename"
    />,
  );
  await act(async () => undefined);
  expect(screen.queryByText(/Renaming Mira/)).toBeNull();
  expect(
    rs
      .mocked(fetch)
      .mock.calls.every(
        ([url]) => typeof url === "string" && !url.endsWith("/policy"),
      ),
  ).toBe(true);
});

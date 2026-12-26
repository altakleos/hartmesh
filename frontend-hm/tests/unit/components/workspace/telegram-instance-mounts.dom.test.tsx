import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type { ReactNode } from "react";

const state = rs.hoisted(() => ({
  held: false,
  role: "user",
  telegramEnabled: true,
  telegramReason: null as "secret-missing" | null,
}));
const features = rs.hoisted(() => ({
  useFeatures: () => ({ data: undefined }),
  useAgentInstances: () => ({
    known: true,
    enabled: true,
    execution: state.held ? "unavailable" : "ready",
    reason: state.held ? "operator-hold" : null,
    synths: { perUser: 3, allowed: 3, inUse: 0, mine: 0 },
  }),
  useTelegram: () => ({
    known: true,
    enabled: state.telegramEnabled,
    bots: state.telegramReason ? "unavailable" : "ready",
    reason: state.telegramReason,
  }),
  useBranding: () => ({ providerName: "Provider", supportURL: null }),
  useStorage: () => ({ reason: null }),
}));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: rs.fn() }),
  usePathname: () => "/workspace/instances",
  useSearchParams: () => new URLSearchParams(),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "owner-1",
      system_role: state.role,
      permissions: ["agents:read", "agents:write", "threads:write"],
    },
  }),
}));
rs.mock("@/core/features/hooks", () => features);
rs.mock("@/core/features", () => features);
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => "Reader",
  usePersonNames: () => new Map([["owner-1", "Reader"]]),
  PersonName: () => <>Reader</>,
}));
rs.mock("@/core/people/hooks", () => ({ usePeople: () => new Map() }));
rs.mock("@/components/workspace/instances/brief-settings", () => ({
  BriefSettings: () => null,
  useDefinition: () => ({ data: undefined, isError: false, isPending: true }),
}));
rs.mock("@/components/workspace/instances/people-section", () => ({
  PeopleSection: () => <section aria-label="people" />,
}));
rs.mock("@/core/telegram-bots/api", { spy: true });

import { AgentHeader } from "@/components/workspace/instances/agent-header";
import { LifecycleActionsProvider } from "@/components/workspace/instances/lifecycle-actions";
import { SettingsTab } from "@/components/workspace/instances/settings-tab";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { I18nProvider } from "@/core/i18n/context";
import * as telegram from "@/core/telegram-bots/api";

import { synthDetail } from "../../../fixtures/synth";

import { bot, listOf } from "./telegram/support";

const instance = synthDetail({ name: "Mira" });
const clients: QueryClient[] = [];
function show(children: ReactNode, detail = instance) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider initialLocale="en-US">
        <FileActionLifetimeProvider>
          <LifecycleActionsProvider
            instance={detail}
            operations={[]}
            refresh={rs.fn()}
          >
            {children}
          </LifecycleActionsProvider>
        </FileActionLifetimeProvider>
      </I18nProvider>
    </QueryClientProvider>,
  );
}
beforeEach(() => {
  state.held = false;
  state.role = "user";
  state.telegramEnabled = true;
  state.telegramReason = null;
  rs.mocked(telegram.listTelegramBots).mockResolvedValue(listOf([]));
  rs.mocked(telegram.getTelegramPolicy).mockResolvedValue({
    policy: "allowed",
    people: 1,
    connected: 1,
  });
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  rs.clearAllMocks();
});

it("offers Connect in Settings independently of paused work and busy files", async () => {
  const paused = synthDetail({
    name: "Mira",
    status: "suspended",
    home: { workspace: "absent", state: "busy" },
  });
  show(
    <>
      <AgentHeader instance={paused} />
      <SettingsTab section="telegram" />
    </>,
    paused,
  );
  const connect = await screen.findByRole<HTMLButtonElement>("button", {
    name: "Connect Telegram",
  });
  await waitFor(() => expect(connect.disabled).toBe(false));
  const start = screen.getByRole<HTMLButtonElement>("button", {
    name: "New conversation",
  });
  expect(start.getAttribute("aria-disabled")).toBe("true");
  expect(
    start.compareDocumentPosition(connect) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});
it("keeps the bot link and state in Settings", async () => {
  rs.mocked(telegram.listTelegramBots).mockResolvedValue(
    listOf([
      bot({
        agent_kind: "instance",
        agent_ref: instance.id,
        agent_name: "Mira",
      }),
    ]),
  );
  const view = show(<AgentHeader instance={instance} />);
  expect(screen.queryByRole("link", { name: "Open in Telegram" })).toBeNull();
  view.unmount();
  show(<SettingsTab section="telegram" />);
  await screen.findByRole("link", { name: "Open in Telegram" });
  await screen.findByText("Connected as Rosa");
});
it("a colleague reads the brief in Settings", () => {
  show(
    <SettingsTab brief="Read the reports." />,
    synthDetail({ access: "shared" }),
  );
  expect(
    screen.getByRole("heading", { name: "Its instructions" }),
  ).toBeDefined();
  expect(
    within(screen.getByRole("region", { name: "Its instructions" })).getByText(
      "Read the reports.",
    ),
  ).toBeDefined();
  expect(
    screen.queryByRole("link", { name: /change the instructions/i }),
  ).toBeNull();
});
it.each([
  ["user", false, null],
  ["admin", false, null],
  ["user", true, "secret-missing"],
  ["admin", true, "secret-missing"],
] as const)(
  "omits Connect for a %s with no bot when Telegram cannot be set up",
  async (role, enabled, reason) => {
    state.role = role;
    state.telegramEnabled = enabled;
    state.telegramReason = reason;
    show(
      <>
        <AgentHeader instance={instance} />
        <SettingsTab section="telegram" />
      </>,
    );
    await screen.findByRole("radio", { name: "Yes" });
    await waitFor(() => expect(telegram.listTelegramBots).toHaveBeenCalled());
    expect(
      screen.queryByRole("button", { name: "Connect Telegram" }),
    ).toBeNull();
    expect(
      screen.queryByText(/setting that encrypts their tokens is missing/),
    ).toBeNull();
  },
);
it("keeps the owner's Telegram setting on every synth, editable during an execution hold", async () => {
  state.held = true;
  for (const sharing of ["shared", "private"] as const) {
    const view = show(
      <SettingsTab section="telegram" />,
      synthDetail({ sharing }),
    );
    const allowed = await screen.findByRole<HTMLInputElement>("radio", {
      name: "Yes",
    });
    expect(allowed.disabled).toBe(false);
    view.unmount();
  }
});
it("shows nobody but the owner the Telegram setting", async () => {
  show(<SettingsTab section="telegram" />, synthDetail({ access: "shared" }));
  await screen.findByRole("region", { name: "Telegram" });
  expect(screen.queryByRole("radio", { name: "Yes" })).toBeNull();
  expect(telegram.getTelegramPolicy).not.toHaveBeenCalled();
});
it("mounts rename and delete notes at their actual decisions", async () => {
  show(<SettingsTab />);
  fireEvent.click(screen.getByRole("button", { name: /^Name / }));
  await screen.findByText(/Renaming Mira also renames Mira's Telegram bots/);
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  fireEvent.click(await screen.findByRole("button", { name: /^Delete… / }));
  await screen.findByText(/Telegram bot connected to Mira stops answering/);
});

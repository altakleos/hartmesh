import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import type { ReactNode } from "react";

const state = rs.hoisted(() => ({ held: false }));
const features = rs.hoisted(() => ({
  useAgentInstances: () => ({
    known: true,
    enabled: true,
    execution: state.held ? "unavailable" : "ready",
    reason: state.held ? "operator-hold" : null,
    synths: { perUser: 3, allowed: 3, inUse: 0, mine: 0 },
  }),
  useTelegram: () => ({
    known: true,
    enabled: true,
    bots: "ready",
    reason: null,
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
      system_role: "user",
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

it("mounts a header Connect independently of paused work and busy files", async () => {
  show(
    <AgentHeader
      instance={synthDetail({
        name: "Mira",
        status: "suspended",
        home: { workspace: "absent", state: "busy" },
      })}
    />,
  );
  const connect = await screen.findByRole<HTMLButtonElement>("button", {
    name: "Connect Telegram",
  });
  await waitFor(() => expect(connect.disabled).toBe(false));
  const start = screen.getByRole<HTMLButtonElement>("button", {
    name: "New conversation",
  });
  expect(start.disabled).toBe(true);
  expect(
    start.compareDocumentPosition(connect) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});
it("mounts the header bot link and current Telegram state", async () => {
  rs.mocked(telegram.listTelegramBots).mockResolvedValue(
    listOf([
      bot({
        agent_kind: "instance",
        agent_ref: instance.id,
        agent_name: "Mira",
      }),
    ]),
  );
  show(<AgentHeader instance={instance} />);
  await screen.findByRole("link", { name: "Open in Telegram" });
  await screen.findByText("Connected as Rosa");
});
it("keeps the owner's Telegram setting on every synth, editable during an execution hold", async () => {
  state.held = true;
  for (const sharing of ["shared", "private"] as const) {
    const view = show(<SettingsTab />, synthDetail({ sharing }));
    const allowed = await screen.findByRole<HTMLInputElement>("radio", {
      name: "Yes",
    });
    expect(allowed.disabled).toBe(false);
    view.unmount();
  }
});
it("shows nobody but the owner the Telegram setting", async () => {
  show(<SettingsTab />, synthDetail({ access: "shared" }));
  await screen.findByRole("region", { name: "people" });
  expect(screen.queryByRole("radio", { name: "Yes" })).toBeNull();
  expect(telegram.getTelegramPolicy).not.toHaveBeenCalled();
});
it("mounts rename and delete notes at their actual decisions", async () => {
  show(<SettingsTab />);
  await screen.findByText(/Renaming Mira also renames Mira's Telegram bots/);
  fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
  await screen.findByText(/Telegram bot connected to Mira stops answering/);
});

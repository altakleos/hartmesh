import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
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

import { ReconnectCards } from "@/components/workspace/connections/reconnect-cards";
import { ConnectionsSettingsPage } from "@/components/workspace/connections/settings-page";
import { SuggestedConnection } from "@/components/workspace/connections/suggested-connection";
import type {
  Connection,
  Connections,
  ServiceView,
  ReconnectCard,
} from "@/core/connections/types";
import { I18nProvider } from "@/core/i18n/context";
const mock = rs.hoisted(() => ({
  id: "ana",
  role: "user",
  load: rs.fn(),
  start: rs.fn(),
  saveKey: rs.fn(),
  saveClient: rs.fn(),
  removeClient: rs.fn(),
  disconnect: rs.fn(),
  check: rs.fn(),
  switch: rs.fn(),
  push: rs.fn(),
}));

it("checks the current service before offering personal sign-in and remembers Not now for one tool call", async () => {
  const card = { serviceId: "gmail", serviceName: "Gmail", callId: "offered" };
  mock.load.mockResolvedValue(catalog([{ ...gmail, personal: null }]));
  const view = mount(<SuggestedConnection card={card} threadId="thread" />);
  fireEvent.click(await screen.findByRole("button", { name: "Connect" }));
  await waitFor(() =>
    expect(mock.start).toHaveBeenCalledWith(
      "gmail",
      "personal",
      false,
      expect.any(AbortSignal),
    ),
  );
  fireEvent.click(await screen.findByRole("button", { name: "Not now" }));
  expect(
    window.localStorage.getItem("connections.dismissed.thread.offered"),
  ).toBe("1");
  view.unmount();
  mount(<SuggestedConnection card={card} threadId="thread" />);
  expect(screen.queryByRole("button", { name: "Connect" })).toBeNull();
  window.localStorage.removeItem("connections.dismissed.thread.offered");
});
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: mock.id, system_role: mock.role } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({ providerName: "Example", supportURL: null }),
}));
rs.mock("@/core/connections/api", () => ({
  loadConnections: mock.load,
  signIn: mock.start,
  checkConnection: mock.check,
  saveKey: mock.saveKey,
  saveClient: mock.saveClient,
  removeClient: mock.removeClient,
  switchService: mock.switch,
  disconnect: mock.disconnect,
}));
rs.mock("next/navigation", () => ({ useRouter: () => ({ push: mock.push }) }));
rs.mock("@/core/people/hooks", () => ({ usePeople: () => new Map() }));
rs.mock("@/components/workspace/settings/tool-settings-page", () => ({
  ToolSettingsPage: () => <h3>Add by address</h3>,
}));
const gmail: ServiceView = {
  name: "Gmail",
  service_id: "gmail",
  icon: null,
  category: "mail-and-calendar",
  description: { en: "Your inbox.", zh: "你的收件箱。" },
  status: "on",
  offered: { personal: "sign-in", company: "sign-in" },
  limited: { personal: false, company: true, shared_synth: true },
  personal: null,
  company: null,
};
const c: Connection = {
  state: "connected",
  state_reason: null,
  account_label: "billing",
  connected_at: "2026-01-03T00:00:00Z",
  connected_by: "ana",
  agent_count: 1,
  can_cancel_at_service: true,
  method: "sign-in",
};
const key: ServiceView = {
  ...gmail,
  service_id: "stripe",
  name: "Stripe",
  offered: { personal: null, company: "key" },
  key_fields: [
    { name: "api_key", label: { en: "Stripe key", zh: "密钥" }, secret: true },
  ],
  category: "payments",
};
const setup: ServiceView = {
  ...gmail,
  setup: {
    state: "ready",
    client: "provided",
    client_key: "google",
    client_id: "same-id",
    scopes: ["scope.one"],
    set_at: "2026-01-03",
    set_by: "host:operator",
    setup_guide: "google",
  },
};
const catalog = (
  rows: ServiceView[],
  changes: Partial<Connections> = {},
): Connections => ({
  services: rows,
  reason: null,
  sign_in: true,
  administrator: mock.role === "admin",
  returned: null,
  return_address: "https://work.example/api/connections/callback",
  ...changes,
});
it.each([
  {
    row: { ...gmail, personal: c },
    message: "Gmail is connected. Ask again to use it.",
  },
  {
    row: { ...gmail, status: "off" as const },
    message: "Gmail cannot be connected right now.",
  },
])(
  "reads the latest account status for a saved offer: $message",
  async ({ row, message }) => {
    mock.load.mockResolvedValue(catalog([row]));
    mount(
      <SuggestedConnection
        card={{ serviceId: "gmail", serviceName: "Gmail", callId: "old" }}
        threadId="saved"
      />,
    );
    expect(await screen.findByText(message)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Connect" })).toBeNull();
    expect(mock.start).not.toHaveBeenCalled();
  },
);
function mount(children: ReactNode = <ConnectionsSettingsPage />) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <I18nProvider initialLocale="en-US" productName="Workbench">
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    </I18nProvider>,
  );
}
beforeEach(() => {
  mock.id = "ana";
  mock.role = "user";
  Object.values(mock).forEach((v) => {
    if (typeof v === "function") v.mockReset();
  });
});
afterEach(cleanup);
describe("Connections settings", () => {
  it("keeps read-only company status and protects a personal account needing administrator repair", async () => {
    mock.load.mockResolvedValue(
      catalog([
        {
          ...gmail,
          status: "being-set-up",
          personal: {
            ...c,
            state: "needs-reconnect",
            state_reason: "secret-unreadable",
          },
          company: { state: "needs-reconnect" },
        },
      ]),
    );
    mount();
    expect(
      await screen.findByText(/Workbench cannot read this connection/),
    ).toBeDefined();
    expect(
      screen.getByText("Needs reconnecting. Ask an administrator."),
    ).toBeDefined();
    expect(screen.queryByRole("button", { name: "Reconnect" })).toBeNull();
    expect(screen.queryByText("Add by address")).toBeNull();
  });
  it("only offers disconnect when the encryption setting is missing, and keeps Add by address under a database outage", async () => {
    mock.role = "admin";
    mock.load.mockResolvedValue(
      catalog([{ ...gmail, personal: c }], {
        reason: "no-secret",
        sign_in: false,
      }),
    );
    mount();
    await screen.findByRole("button", { name: "Disconnect" });
    expect(screen.queryByRole("button", { name: "Check" })).toBeNull();
    expect(screen.queryByRole("switch")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
    const confirm = screen.getByRole("dialog");
    mock.disconnect.mockResolvedValue({ revoked: null });
    fireEvent.click(
      within(confirm).getByRole("button", { name: "Disconnect" }),
    );
    await screen.findByText(/Gmail is disconnected. Gmail keeps a record/);
    cleanup();
    mock.load.mockResolvedValue(
      catalog([], { reason: "no-database", sign_in: false }),
    );
    mount();
    expect(await screen.findByText("Add by address")).toBeDefined();
    expect(screen.queryByText("Services", { exact: true })).toBeNull();
  });
  it("requires an explicit company sign-in confirmation and confirms the service switch off", async () => {
    mock.role = "admin";
    mock.load.mockResolvedValue(catalog([gmail]));
    mount();
    fireEvent.click(
      await screen.findByRole("button", { name: "Connect for the company" }),
    );
    expect(mock.start).not.toHaveBeenCalled();
    expect(screen.getByText(/also when nobody is watching/)).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Continue to Gmail" }));
    await waitFor(() =>
      expect(mock.start).toHaveBeenCalledWith(
        "gmail",
        "company",
        true,
        expect.any(AbortSignal),
      ),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(screen.getByRole("switch"));
    expect(mock.switch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Switch off" }));
    await waitFor(() =>
      expect(mock.switch).toHaveBeenCalledWith(
        "gmail",
        false,
        expect.any(AbortSignal),
      ),
    );
  });
  it("saves a key during a public-host outage and clears its password field when the dialog reopens", async () => {
    mock.role = "admin";
    mock.load.mockResolvedValue(
      catalog([key], { reason: "no-public-host", sign_in: false }),
    );
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Enter key" }));
    const input = screen.getByLabelText<HTMLInputElement>(/Stripe key/);
    expect(input.getAttribute("type")).toBe("password");
    fireEvent.change(input, { target: { value: "test-only" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and check" }));
    await waitFor(() =>
      expect(mock.saveKey).toHaveBeenCalledWith(
        "stripe",
        { api_key: "test-only" },
        expect.any(AbortSignal),
      ),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Enter key" }));
    expect(screen.getByLabelText<HTMLInputElement>(/Stripe key/).value).toBe(
      "",
    );
  });
  it("gives the shared setup guide, preserves the saved ID and requires a secret for a changed ID", async () => {
    mock.role = "admin";
    mock.load.mockResolvedValue(
      catalog([
        setup,
        { ...setup, service_id: "google-calendar", name: "Google Calendar" },
      ]),
    );
    mount();
    fireEvent.click(
      (await screen.findAllByRole("button", { name: "Change setup" }))[0]!,
    );
    expect(
      screen.getByRole("dialog", { name: "Set up Gmail and Google Calendar" }),
    ).toBeDefined();
    expect(screen.getByText(/scope.one/)).toBeDefined();
    const id = screen.getByLabelText<HTMLInputElement>("Client ID");
    expect(id.value).toBe("same-id");
    fireEvent.change(id, { target: { value: "new-id" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(screen.getByRole("alert").textContent).toMatch(
      /Enter the client secret/,
    );
    expect(mock.saveClient).not.toHaveBeenCalled();
    fireEvent.change(id, { target: { value: "same-id" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(mock.saveClient).toHaveBeenCalledWith(
        "google",
        "same-id",
        "",
        expect.any(AbortSignal),
      ),
    );
  });
});
describe("conversation reconnect cards", () => {
  const card: ReconnectCard = {
    kind: "reconnect",
    scope: "company",
    service_name: "Forged name",
    service_id: "stripe",
    owner_user_id: null,
  };
  it("checks current company state and offers only the confirmed key-entry route", async () => {
    mock.role = "admin";
    mock.load.mockResolvedValue(
      catalog([
        {
          ...key,
          company: {
            ...c,
            method: "key",
            state: "needs-reconnect",
            state_reason: "key-refused",
          },
        },
      ]),
    );
    mount(<ReconnectCards cards={[card]} />);
    fireEvent.click(await screen.findByRole("button", { name: "Reconnect" }));
    expect(mock.push).toHaveBeenCalledWith(
      expect.stringContaining("settings=connections"),
    );
    expect(mock.start).not.toHaveBeenCalled();
    expect(screen.queryByText(/Forged name/)).toBeNull();
  });
  it("does not load or display another person's private card", () => {
    mount(
      <ReconnectCards
        cards={[{ ...card, scope: "personal", owner_user_id: "ben" }]}
      />,
    );
    expect(mock.load).not.toHaveBeenCalled();
    expect(screen.queryByText(/reconnecting/)).toBeNull();
  });
});

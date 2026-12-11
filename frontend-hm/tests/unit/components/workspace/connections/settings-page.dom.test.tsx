import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type { ReactNode } from "react";

import { AccountRow } from "@/components/workspace/connections/account-row";
import { ServiceTile } from "@/components/workspace/connections/parts";
import { ReconnectCards } from "@/components/workspace/connections/reconnect-cards";
import { ServiceAdminRow } from "@/components/workspace/connections/service-admin-row";
import { ConnectionsSettingsPage } from "@/components/workspace/connections/settings-page";
import { SuggestedConnection } from "@/components/workspace/connections/suggested-connection";
import type {
  Connection,
  Connections,
  ServiceView,
  ReconnectCard,
} from "@/core/connections/types";
import { I18nProvider } from "@/core/i18n/context";
import { setLocaleInCookie } from "@/core/i18n/cookies";
import type { Locale } from "@/core/i18n/locale";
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
function mount(
  children: ReactNode = <ConnectionsSettingsPage />,
  locale: Locale = "en-US",
) {
  setLocaleInCookie(locale);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <I18nProvider initialLocale={locale} productName="Workbench">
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
async function openListRow(name: string) {
  fireEvent.click(await screen.findByRole("button", { name }));
}

async function openFirstPersonalConnection() {
  const group = (
    await screen.findByRole("heading", {
      name: "Your connections",
    })
  ).closest("section")!;
  fireEvent.click(within(group).getAllByRole("button")[0]!);
}

describe("Connections settings", () => {
  it.each(["en-US", "zh-CN"] as const)(
    "shows company authority and Gmail limits in both %s confirmations",
    async (locale) => {
      mock.role = "admin";
      const zh = locale === "zh-CN";
      const company = {
        ...c,
        state: "needs-reconnect" as const,
        state_reason: "token-refused" as const,
      };
      for (const fromConversation of [false, true]) {
        mock.load.mockResolvedValue(
          catalog([{ ...gmail, company: fromConversation ? company : null }]),
        );
        await act(async () => {
          mount(
            fromConversation ? (
              <ReconnectCards
                cards={[
                  {
                    kind: "reconnect",
                    scope: "company",
                    owner_user_id: null,
                    service_id: "gmail",
                    service_name: "Gmail",
                  },
                ]}
              />
            ) : (
              <ConnectionsSettingsPage />
            ),
            locale,
          );
        });
        const action = fromConversation
          ? zh
            ? "重新连接"
            : "Reconnect"
          : zh
            ? "为公司连接"
            : "Connect for the company";
        if (!fromConversation)
          await openListRow(zh ? "公司连接" : "Company connections");
        fireEvent.click(await screen.findByRole("button", { name: action }));
        const lines = [...screen.getByRole("dialog").querySelectorAll("p")].map(
          (p) => p.textContent,
        );
        expect(lines.at(-2)).toMatch(
          zh ? /属于公司的账号/ : /account that belongs to the company/,
        );
        expect(lines.at(-1)).toBe(
          zh
            ? "公司的 Gmail 连接可以读取邮件、添加标签和撰写草稿，但不能发送、回复或转发。"
            : "The company's Gmail connection can read mail, label it and write drafts. It cannot send, reply or forward.",
        );
        expect(mock.start).not.toHaveBeenCalled();
        cleanup();
      }
    },
  );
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
      await screen.findByText("Needs reconnecting. Ask an administrator."),
    ).toBeDefined();
    await openFirstPersonalConnection();
    expect(
      await screen.findByText(/Workbench cannot read this connection/),
    ).toBeDefined();
    expect(screen.queryByRole("button", { name: "Reconnect" })).toBeNull();
    expect(screen.queryByText("Add by address")).toBeNull();
  });
  it("only offers disconnect when the encryption setting is missing, and keeps Add by address under a database outage", async () => {
    mock.role = "admin";
    mock.load.mockResolvedValue(
      catalog(
        [{ ...gmail, service_id: "hubspot", name: "HubSpot", personal: c }],
        {
          reason: "no-secret",
          sign_in: false,
        },
      ),
    );
    mount();
    await openFirstPersonalConnection();
    await screen.findByRole("button", { name: "Disconnect" });
    expect(screen.queryByRole("button", { name: "Check" })).toBeNull();
    expect(screen.queryByRole("switch")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
    const confirm = screen.getByRole("dialog", { name: /Disconnect/ });
    mock.disconnect.mockResolvedValue({ revoked: null });
    fireEvent.click(
      within(confirm).getByRole("button", { name: "Disconnect" }),
    );
    await screen.findByText(/HubSpot is disconnected. HubSpot keeps a record/);
    cleanup();
    mock.load.mockResolvedValue(
      catalog([], { reason: "no-database", sign_in: false }),
    );
    mount();
    expect(await screen.findByText("Add by address")).toBeDefined();
    expect(screen.queryByText("Services", { exact: true })).toBeNull();
  });
  it.each([
    [
      "en-US",
      "company",
      "gmail",
      "Disconnect",
      /the Google account used to connect Gmail for the company/,
      /both Gmail and Google Calendar for that account/,
    ],
    [
      "zh-CN",
      "company",
      "google-calendar",
      "断开连接",
      /为公司连接 Google Calendar 时使用的 Google 账号/,
      /该账号的 Gmail 和 Google 日历/,
    ],
    [
      "en-US",
      "personal",
      "google-calendar",
      "Disconnect",
      /your Google account/,
      /both Gmail and Google Calendar for that account/,
    ],
    [
      "zh-CN",
      "personal",
      "gmail",
      "断开连接",
      /你的 Google 账号/,
      /该账号的 Gmail 和 Google 日历/,
    ],
  ] as const)(
    "identifies the granting Google account for %s %s %s before and after disconnect",
    async (locale, scope, id, button, grantor, effect) => {
      mock.id = "different-admin";
      mock.role = "admin";
      const name = id === "gmail" ? "Gmail" : "Google Calendar";
      mock.load.mockResolvedValue(
        catalog([
          {
            ...gmail,
            name,
            service_id: id,
            [scope]: {
              ...c,
              connected_by: scope === "company" ? "original-admin" : mock.id,
              can_cancel_at_service: false,
            },
          },
        ]),
      );
      mock.disconnect.mockResolvedValue({ revoked: null });
      mount(<ConnectionsSettingsPage />, locale);
      await openListRow(
        scope === "company"
          ? locale === "zh-CN"
            ? "公司连接"
            : "Company connections"
          : name,
      );
      fireEvent.click(await screen.findByRole("button", { name: button }));
      const dialog = screen.getByRole("dialog", {
        name: new RegExp(name + ".*[?？]$"),
      });
      expect(within(dialog).getByText(grantor).textContent).toMatch(effect);
      fireEvent.click(within(dialog).getByRole("button", { name: button }));
      await waitFor(() => expect(dialog.isConnected).toBe(false));
      expect((await screen.findByText(grantor)).textContent).toMatch(effect);
      expect(mock.disconnect).toHaveBeenCalledWith(
        id,
        scope,
        expect.anything(),
      );
    },
  );
  it("keeps the personal connection while disconnect is pending and after a refusal", async () => {
    const account = {
      ...gmail,
      service_id: "linear",
      name: "Linear",
      personal: c,
    };
    mock.load.mockResolvedValue(catalog([account]));
    let refuse!: (error: Error) => void;
    mock.disconnect.mockImplementation(
      () =>
        new Promise<never>((_, reject) => {
          refuse = reject;
        }),
    );
    mount();
    await openFirstPersonalConnection();
    fireEvent.click(await screen.findByRole("button", { name: "Disconnect" }));
    const dialog = screen.getByRole("dialog", { name: /Disconnect.*[?]$/ });
    fireEvent.click(within(dialog).getByRole("button", { name: "Disconnect" }));
    expect(
      within(dialog)
        .getByRole("button", { name: /Loading/ })
        .hasAttribute("disabled"),
    ).toBe(true);
    expect(screen.queryByText(/Linear is disconnected/)).toBeNull();

    refuse(new Error("Unavailable"));
    expect(await within(dialog).findByRole("alert")).toBeDefined();
    await waitFor(() =>
      expect(
        within(dialog)
          .getByRole("button", { name: "Disconnect" })
          .hasAttribute("disabled"),
      ).toBe(false),
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(
      await within(screen.getByRole("dialog")).findByText(
        /Connected as billing since/,
      ),
    ).toBeDefined();
    expect(screen.queryByRole("button", { name: "Connect" })).toBeNull();
    expect(screen.queryByText(/Linear is disconnected/)).toBeNull();
    expect(mock.disconnect).toHaveBeenCalledTimes(1);
    expect(mock.disconnect).toHaveBeenCalledWith(
      "linear",
      "personal",
      expect.anything(),
    );
  });
  it("reports local removal when the service does not confirm cancellation", async () => {
    const sample: ServiceView = {
      service_id: "sample-board",
      name: "Sample Board",
      icon: null,
      category: null,
      description: null,
      status: "on",
      offered: { personal: "sign-in", company: null },
      limited: { personal: false, company: false, shared_synth: false },
      personal: null,
      company: null,
    };
    mock.load.mockResolvedValue(catalog([{ ...sample, personal: c }]));
    mock.disconnect.mockImplementation(async () => {
      mock.load.mockResolvedValue(catalog([sample]));
      return { revoked: false };
    });
    mount();
    await openFirstPersonalConnection();
    fireEvent.click(await screen.findByRole("button", { name: "Disconnect" }));
    fireEvent.click(
      within(screen.getByRole("dialog", { name: /Disconnect/ })).getByRole(
        "button",
        {
          name: "Disconnect",
        },
      ),
    );
    expect(
      await screen.findByText(
        /Sample Board is disconnected here, but Sample Board did not confirm that it cancelled the access/,
      ),
    ).toBeDefined();
    await openListRow(sample.name);
    expect(
      await screen.findByRole("button", { name: "Connect" }),
    ).toBeDefined();
    expect(screen.queryByRole("dialog", { name: /Disconnect/ })).toBeNull();
    expect(mock.disconnect).toHaveBeenCalledTimes(1);
  });
  it("requires an explicit company sign-in confirmation and confirms the service switch off", async () => {
    mock.role = "admin";
    mock.load.mockResolvedValue(catalog([gmail]));
    mount();
    await openListRow("Company connections");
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
        expect.any(Function),
      ),
    );
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: /Connect.*for the company/ }),
      ).toBeNull(),
    );
    fireEvent.click(
      within(
        screen.getByRole("dialog", { name: "Company connections" }),
      ).getByRole("button", { name: "Close" }),
    );
    await openListRow("Services");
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
    await openListRow("Company connections");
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
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: /Enter.*key/ })).toBeNull(),
    );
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
    await openListRow("Services");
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
describe("changed service destinations", () => {
  const mail: ServiceView = {
    name: "Sample Mail",
    service_id: "sample-mail",
    icon: null,
    category: null,
    description: null,
    status: "on",
    offered: { personal: "sign-in", company: "sign-in" },
    limited: { personal: false, company: false, shared_synth: false },
    company: null,
    personal: {
      ...c,
      state: "needs-reconnect",
      state_reason: "service-moved",
      can_cancel_at_service: false,
    },
  };

  it.each([
    [
      "en-US",
      "Sample Mail changed where it is reached. Press Reconnect and sign in again.",
    ],
    ["zh-CN", "Sample Mail 的连接地址已更改。按“重新连接”并再次登录。"],
  ] as const)(
    "shows why the account needs reconnecting in %s",
    async (locale, text) => {
      mount(
        <AccountRow
          row={mail}
          scope="personal"
          reason={null}
          admin={false}
          person={(id) => id ?? ""}
          notify={() => undefined}
          sheet={{ close: () => undefined, opener: { current: null } }}
        />,
        locale,
      );
      expect(await screen.findByText(text)).toBeDefined();
    },
  );

  it.each([
    [
      "en-US",
      "Change setup",
      "Save",
      "Sample Suite changed where Sample Mail are reached. Open Change setup, enter the client secret again and press Save.",
    ],
    [
      "zh-CN",
      "更改设置",
      "保存",
      "Sample Suite 更改了 Sample Mail 的连接地址。打开“更改设置”，重新输入客户端密钥，然后按“保存”。",
    ],
  ] as const)(
    "requires the provided secret again in %s",
    async (locale, change, save, text) => {
      const row: ServiceView = {
        ...mail,
        status: "being-set-up",
        setup: {
          ...setup.setup!,
          client_key: "sample-suite",
          setup_guide: null,
          vendor: "Sample Suite",
          state: "service-moved",
        },
      };
      mount(
        <ServiceAdminRow
          row={row}
          others={[row]}
          address="https://app.example.com/callback"
          person={(id) => id ?? ""}
          notify={() => undefined}
        />,
        locale,
      );
      expect(await screen.findByText(text)).toBeDefined();
      fireEvent.click(screen.getByRole("button", { name: change }));
      fireEvent.click(screen.getByRole("button", { name: save }));
      expect(screen.getByRole("alert")).toBeDefined();
      expect(mock.saveClient).not.toHaveBeenCalled();
    },
  );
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

it("gives a service a decorative tile and falls back to its initial on an image error", () => {
  const tile = mount(<ServiceTile name="Sample Mail" icon="sample-mail" />);
  const picture = tile.container.querySelector("img");
  expect(picture?.getAttribute("alt")).toBe("");
  expect(picture?.closest("[aria-hidden]")).toBeTruthy();
  expect(picture?.parentElement?.className).toContain("bg-white");
  fireEvent.error(picture!);
  expect(tile.container.textContent).toBe("S");
});

it("does not offer a redundant availability warning when there are no accounts", async () => {
  mock.load.mockResolvedValue(
    catalog([], { reason: "no-secret", sign_in: false }),
  );
  mount();
  expect(
    await screen.findByText(/No services are switched on for your company yet/),
  ).toBeTruthy();
  expect(
    screen.queryByText(/Connecting services is not available right now/),
  ).toBeNull();
  expect(screen.queryByText(/Your connections are kept/)).toBeNull();
});

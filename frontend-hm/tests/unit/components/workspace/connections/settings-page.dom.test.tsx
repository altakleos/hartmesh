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

import {
  exampleService,
  exampleServices,
  sampleCategories,
} from "../../../../fixtures/connection-catalogue";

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
  const card = {
    serviceId: "sample-mail",
    serviceName: "Sample Mail",
    callId: "offered",
  };
  mock.load.mockResolvedValue(catalog([{ ...sampleMail, personal: null }]));
  const view = mount(<SuggestedConnection card={card} threadId="thread" />);
  fireEvent.click(await screen.findByRole("button", { name: "Connect" }));
  await waitFor(() =>
    expect(mock.start).toHaveBeenCalledWith(
      "sample-mail",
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
  useBranding: () => ({
    providerName: mock.role === "admin" ? "Example" : null,
    providerLabel: mock.role === "admin" ? "Example" : null,
    supportURL: null,
  }),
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
const sampleMail = exampleService("sample-mail");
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
const key = exampleService("sample-pay");
const setup: ServiceView = {
  ...sampleMail,
  setup: { ...sampleMail.setup!, state: "ready", client_id: "same-id" },
};
const catalog = (
  rows: ServiceView[],
  changes: Partial<Connections> = {},
): Connections => ({
  // Only an administrator's answer counts the connections.
  services:
    mock.role === "admin"
      ? rows.map((row) => ({
          connection_count: Number(!!row.personal) + Number(!!row.company),
          ...row,
        }))
      : rows,
  catalogue: "ready",
  categories: sampleCategories,
  reason: null,
  sign_in: true,
  administrator: mock.role === "admin",
  returned: null,
  return_address: "https://work.example/api/connections/callback",
  ...changes,
});
it.each([
  {
    row: { ...sampleMail, personal: c },
    message: "Sample Mail is connected. Ask again to use it.",
  },
  {
    row: { ...sampleMail, status: "off" as const },
    message: "Sample Mail cannot be connected right now.",
  },
])(
  "reads the latest account status for a saved offer: $message",
  async ({ row, message }) => {
    mock.load.mockResolvedValue(catalog([row]));
    mount(
      <SuggestedConnection
        card={{
          serviceId: "sample-mail",
          serviceName: "Sample Mail",
          callId: "old",
        }}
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
    "shows company authority and Sample Mail limits in both %s confirmations",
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
          catalog([
            { ...sampleMail, company: fromConversation ? company : null },
          ]),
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
                    service_id: "sample-mail",
                    service_name: "Sample Mail",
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
            ? "为公司连接：Sample Mail"
            : "Connect for the company: Sample Mail";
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
            ? "公司的 Sample Mail 连接可以阅读和起草，但不能发送。"
            : "The company's Sample Mail connection can read and draft. It cannot send.",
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
          ...sampleMail,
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
        [
          {
            ...sampleMail,
            service_id: "sample-crm",
            name: "Sample CRM",
            personal: c,
          },
        ],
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
    await screen.findByText(/Sample CRM is disconnected/);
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
      "sample-mail",
      "Disconnect",
      /the company.s other Sample Suite connection/,
      /ends access to Sample Calendar and Sample Mail/,
    ],
    [
      "zh-CN",
      "company",
      "sample-calendar",
      "断开连接",
      /公司的另一个 Sample Suite 连接/,
      /对 Sample Calendar和Sample Mail/,
    ],
    [
      "en-US",
      "personal",
      "sample-calendar",
      "Disconnect",
      /your Sample Suite account/,
      /ends access to Sample Calendar and Sample Mail/,
    ],
    [
      "zh-CN",
      "personal",
      "sample-mail",
      "断开连接",
      /你的 Sample Suite 账号/,
      /对 Sample Calendar和Sample Mail/,
    ],
  ] as const)(
    "identifies the granting Sample Suite account for %s %s %s before and after disconnect",
    async (locale, scope, id, button, grantor, effect) => {
      mock.id = "different-admin";
      mock.role = "admin";
      const sample = exampleService(id);
      const { name } = sample;
      mock.load.mockResolvedValue(
        catalog([
          {
            ...sample,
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
      if (scope === "company")
        await openListRow(
          locale === "zh-CN" ? `详情：${name}` : `Details: ${name}`,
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
      ...sampleMail,
      service_id: "sample-board",
      name: "Sample Board",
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
    expect(screen.queryByText(/Sample Board is disconnected/)).toBeNull();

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
    expect(screen.queryByText(/Sample Board is disconnected/)).toBeNull();
    expect(mock.disconnect).toHaveBeenCalledTimes(1);
    expect(mock.disconnect).toHaveBeenCalledWith(
      "sample-board",
      "personal",
      expect.anything(),
    );
  });
  it("reports local removal when the service does not confirm cancellation", async () => {
    const sample: ServiceView = {
      service_id: "sample-board",
      name: "Sample Board",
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
    mock.load.mockResolvedValue(catalog([sampleMail]));
    mount();
    await openListRow("Company connections");
    fireEvent.click(
      await screen.findByRole("button", {
        name: "Connect for the company: Sample Mail",
      }),
    );
    expect(mock.start).not.toHaveBeenCalled();
    expect(screen.getByText(/also when nobody is watching/)).toBeDefined();
    fireEvent.click(
      screen.getByRole("button", { name: "Continue to Sample Mail" }),
    );
    await waitFor(() =>
      expect(mock.start).toHaveBeenCalledWith(
        "sample-mail",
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
        "sample-mail",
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
    fireEvent.click(
      await screen.findByRole("button", { name: "Enter key: Sample Pay" }),
    );
    const input = screen.getByLabelText<HTMLInputElement>(/API key/);
    expect(input.getAttribute("type")).toBe("password");
    fireEvent.change(input, { target: { value: "test-only" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and check" }));
    await waitFor(() =>
      expect(mock.saveKey).toHaveBeenCalledWith(
        "sample-pay",
        { api_key: "test-only" },
        expect.any(AbortSignal),
      ),
    );
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: /with a key$/ })).toBeNull(),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Enter key: Sample Pay" }),
    );
    expect(screen.getByLabelText<HTMLInputElement>(/API key/).value).toBe("");
  });
  it("gives the shared setup guide, preserves the saved ID and requires a secret for a changed ID", async () => {
    mock.role = "admin";
    mock.load.mockResolvedValue(
      catalog([setup, exampleService("sample-calendar")]),
    );
    mount();
    await openListRow("Services");
    fireEvent.click(
      await screen.findByRole("button", { name: "Change setup: Sample Mail" }),
    );
    expect(
      screen.getByRole("dialog", {
        name: "Set up Sample Calendar and Sample Mail",
      }),
    ).toBeDefined();
    expect(screen.getByText(/scope\/mail.read/)).toBeDefined();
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
        "sample-suite",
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
    picture: null,
    glyph: null,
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
      "Change setup: Sample Mail",
      "Save",
      "Sample Suite changed where Sample Mail are reached. Open Change setup, enter the client secret again and press Save.",
    ],
    [
      "zh-CN",
      "更改设置：Sample Mail",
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
          guide: null,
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
    service_id: "sample-pay",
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
  it("frees Cancel after a refused sign-in while the list is still being read", async () => {
    mock.role = "admin";
    mock.load.mockResolvedValue(
      catalog([
        {
          ...sampleMail,
          company: {
            ...c,
            state: "needs-reconnect",
            state_reason: "token-refused",
          },
        },
      ]),
    );
    mount(<ReconnectCards cards={[{ ...card, service_id: "sample-mail" }]} />);
    fireEvent.click(await screen.findByRole("button", { name: "Reconnect" }));
    mock.start.mockRejectedValue(new Error("refused"));
    mock.load.mockReturnValue(new Promise(() => undefined));
    const question = within(screen.getByRole("dialog"));
    fireEvent.click(question.getByRole("button", { name: /Continue/ }));
    await question.findByRole("alert");
    const cancel = question.getByRole<HTMLButtonElement>("button", {
      name: "Cancel",
    });
    await waitFor(() => expect(cancel.disabled).toBe(false));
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
  const tile = mount(
    <ServiceTile name={sampleMail.name} picture={sampleMail.picture} />,
  );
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

describe("catalogue-driven connection details", () => {
  it("renders setup steps in order and puts the return address inside its marked step", async () => {
    mock.role = "admin";
    mock.load.mockResolvedValue(
      catalog(
        exampleServices.filter((row) => row.service_id !== key.service_id),
      ),
    );
    mount();
    await openListRow("Services");
    const service = (
      await within(screen.getByRole("dialog", { name: "Services" })).findByText(
        "Sample Mail",
        { exact: true },
      )
    ).closest("li")!;
    fireEvent.click(
      within(service).getByRole("button", { name: "Set up: Sample Mail" }),
    );
    const form = screen.getByRole("dialog");
    const instructions = Array.from(
      form.querySelectorAll<HTMLLIElement>("ol > li"),
    );
    expect(instructions).toHaveLength(3);
    expect(
      [...instructions[0]!.querySelectorAll("strong")].map(
        (node) => node.textContent,
      ),
    ).toEqual(["Apps", "New app"]);
    expect(
      [...instructions[1]!.querySelectorAll("strong")].map(
        (node) => node.textContent,
      ),
    ).toEqual(["Return addresses", "Permissions"]);
    expect(
      [...instructions[2]!.querySelectorAll("strong")].map(
        (node) => node.textContent,
      ),
    ).toEqual(["Create", "App ID", "App secret"]);
    const link = within(instructions[0]!).getByRole("link", {
      name: "console.example.com/apps (opens in a new tab)",
    });
    expect(link.textContent).toBe("console.example.com/apps");
    expect(link.getAttribute("href")).toBe("https://console.example.com/apps");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("referrerpolicy")).toBe("no-referrer");
    expect(within(form).getAllByRole("button", { name: "Copy" })).toEqual([
      within(instructions[1]!).getByRole("button", { name: "Copy" }),
    ]);
    expect(form.textContent).toContain(
      "Only accounts of your company at Sample Suite can connect Sample Calendar and Sample Mail.",
    );
    expect(within(form).getByLabelText("Client ID")).toBeDefined();
    expect(within(form).getByLabelText("Client secret")).toBeDefined();
  });

  it("offers the same form and permissions when no setup instructions are supplied", async () => {
    mock.role = "admin";
    mock.load.mockResolvedValue(
      catalog([
        { ...sampleMail, setup: { ...sampleMail.setup!, guide: null } },
      ]),
    );
    mount();
    await openListRow("Services");
    fireEvent.click(
      await screen.findByRole("button", { name: "Set up: Sample Mail" }),
    );
    const form = screen.getByRole("dialog");
    expect(form.querySelector("ol")).toBeNull();
    expect(form.textContent).toContain(
      "Sample Mail needs an app (an OAuth client) made in your company's own Sample Suite account.",
    );
    expect(form.textContent).toContain(
      "If Sample Suite asks which permissions (scopes) the app needs",
    );
    expect(within(form).getByRole("button", { name: "Copy" })).toBeDefined();
    fireEvent.change(within(form).getByLabelText("Client ID"), {
      target: { value: "test-id" },
    });
    fireEvent.change(within(form).getByLabelText("Client secret"), {
      target: { value: "test-secret" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(mock.saveClient).toHaveBeenCalledWith(
        "sample-suite",
        "test-id",
        "test-secret",
        expect.any(AbortSignal),
      ),
    );
  });

  it("draws unrecognized placeholders and supplied markup as text", async () => {
    const raw = "<img src=x onerror=…> [x](javascript:…) {word}";
    mock.role = "admin";
    mock.load.mockResolvedValue(
      catalog([
        {
          ...sampleMail,
          setup: {
            ...sampleMail.setup!,
            vendor: "**words**",
            guide: {
              note: null,
              steps: [
                {
                  text: { en: `${raw} **At {vendor}**`, zh: raw },
                  link: "http://console.example.com/apps",
                  return_address: false,
                },
              ],
            },
          },
        },
      ]),
    );
    mount();
    await openListRow("Services");
    fireEvent.click(
      await screen.findByRole("button", { name: "Set up: Sample Mail" }),
    );
    const form = screen.getByRole("dialog");
    const step = form.querySelector("ol > li")!;
    expect(step.textContent).toContain(raw);
    expect(step.querySelector("strong")?.textContent).toBe("At **words**");
    expect(step.textContent).toContain("http://console.example.com/apps");
    expect(step.querySelectorAll("a, img")).toHaveLength(0);
    expect(step.querySelectorAll("strong")).toHaveLength(1);
  });

  it.each([
    ["none", "connections-no-list"],
    ["unreadable", "connections-list-unreadable"],
    ["ready", "connections-list-empty"],
  ] as const)(
    "keeps administrator setup by address available when the catalogue is %s",
    async (state, reference) => {
      mock.role = "admin";
      mock.load.mockResolvedValue(
        catalog([], { catalogue: state, categories: [] }),
      );
      mount();
      expect(await screen.findByText("None available")).toBeDefined();
      expect(
        screen.queryByRole("heading", { name: "Add a connection" }),
      ).toBeNull();
      await openListRow("Services");
      const panel = screen.getByRole("dialog");
      expect(panel.textContent).toContain(reference);
      expect(within(panel).queryByRole("switch")).toBeNull();
      fireEvent.click(within(panel).getByRole("button", { name: "Close" }));
      await openListRow("Company connections");
      const company = screen.getByRole("dialog");
      expect(company.textContent).toContain(
        "No service is available to connect.",
      );
      fireEvent.click(within(company).getByRole("button", { name: "Close" }));
      await openListRow("Add by address");
      expect(
        within(screen.getByRole("dialog")).getByRole("heading", {
          name: "Add by address",
          level: 3,
        }),
      ).toBeDefined();
    },
  );

  it.each(["user", "admin"])(
    "keeps a missing service disconnectable and shows only the %s explanation",
    async (role) => {
      mock.role = role;
      mock.load.mockResolvedValue(
        catalog([
          {
            ...sampleMail,
            status: "no-longer-offered",
            personal: { ...c, state: "no-longer-offered" },
          },
        ]),
      );
      mount();
      expect(await screen.findByText("Not available")).toBeDefined();
      await openFirstPersonalConnection();
      const panel = screen.getByRole("dialog");
      expect(panel.textContent).toContain(
        role === "admin"
          ? "works again when Example restores Sample Mail"
          : "nothing uses this connection. It is kept. Ask an administrator.",
      );
      if (role === "user")
        expect(panel.textContent).not.toMatch(/list of services|Example/);
      expect(
        within(panel).getByRole("button", { name: "Disconnect" }),
      ).toBeDefined();
      expect(
        within(panel).queryByRole("button", { name: /Reconnect|Check/ }),
      ).toBeNull();
    },
  );
});

it("uses the supplied category order and places uncategorized services last", async () => {
  const rows = [
    {
      ...exampleService("sample-crm"),
      name: "Sample CRM",
      category: "customers",
    },
    { ...sampleMail, name: "Sample Mail", category: "writing" },
    ...Array.from({ length: 11 }, (_, index) => ({
      ...exampleService("sample-notes"),
      service_id: `sample-notes-${index}`,
      name: `Sample Notes ${index}`,
    })),
  ];
  const categories = sampleCategories
    .filter((item) => ["customers", "writing"].includes(item.id))
    .reverse();
  mock.load.mockResolvedValue(catalog(rows, { categories }));
  mount();
  const section = await screen.findByRole("region", {
    name: "Add a connection",
  });
  expect(
    within(section)
      .getAllByRole("heading", { level: 4 })
      .map((node) => node.textContent),
  ).toEqual(["Customers", "Writing and planning"]);
  expect(
    within(section)
      .getAllByRole("button")
      .slice(0, 3)
      .map((node) => node.getAttribute("aria-label")),
  ).toEqual(["Sample CRM", "Sample Mail", "Sample Notes 0"]);
  cleanup();
  mock.load.mockResolvedValue(catalog(rows, { categories: [] }));
  mount();
  const ungrouped = await screen.findByRole("region", {
    name: "Add a connection",
  });
  expect(
    within(ungrouped).queryAllByRole("heading", { level: 4 }),
  ).toHaveLength(0);
  expect(within(ungrouped).getAllByRole("list")).toHaveLength(1);
});

it("renders the fields and help supplied for a typed key", async () => {
  mock.role = "admin";
  const reach = exampleService("sample-reach");
  mock.load.mockResolvedValue(catalog([reach]));
  mount();
  await openListRow("Company connections");
  fireEvent.click(
    await screen.findByRole("button", { name: "Enter key: Sample Reach" }),
  );
  const dialog = screen.getByRole("dialog", {
    name: "Connect Sample Reach for the company with a key",
  });
  expect(
    within(dialog).getByLabelText("Access token").getAttribute("type"),
  ).toBe("password");
  expect(within(dialog).getByLabelText("Account ID").getAttribute("type")).toBe(
    "text",
  );
  expect(dialog.textContent).toContain(
    "In Sample Reach, create an access token for the account to connect and paste it here.",
  );
  expect(dialog.textContent).toContain(
    "The ID of the Sample Reach account to connect.",
  );
});

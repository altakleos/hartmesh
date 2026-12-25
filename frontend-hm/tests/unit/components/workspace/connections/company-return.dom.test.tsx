import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { StrictMode } from "react";

const mock = rs.hoisted(() => ({
  role: "admin",
  load: rs.fn(),
  toast: rs.fn(),
  replace: rs.fn(),
  seen: ["", new URLSearchParams()] as [string, URLSearchParams],
}));
rs.mock("sonner", () => ({ toast: mock.toast }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "default", system_role: mock.role } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({
    providerName: "Example",
    providerLabel: "Example",
    supportURL: null,
  }),
}));
rs.mock("@/core/connections/api", () => ({ loadConnections: mock.load }));
rs.mock("@/core/people/hooks", () => ({ usePeople: () => new Map() }));
rs.mock("@/components/workspace/settings/tool-settings-page", () => ({
  ToolSettingsPage: () => null,
}));
rs.mock("next/navigation", () => ({
  usePathname: () => window.location.pathname,
  useRouter: () => ({ push: rs.fn(), replace: mock.replace }),
  useSearchParams: () => {
    const query = window.location.search;
    if (mock.seen[0] !== query) mock.seen = [query, new URLSearchParams(query)];
    return mock.seen[1];
  },
}));

import { ConnectionsSettingsPage } from "@/components/workspace/connections/settings-page";
import { WorkspaceConnectionReturn } from "@/components/workspace/connections/workspace-return";
import { syncSettingsLocation } from "@/components/workspace/settings/settings-dialog-store";
import type { Connections, ServiceView } from "@/core/connections/types";

import {
  adminService,
  answer,
  connection,
  memberService,
} from "../../../../fixtures/connection-rows";
import { choiceWords } from "../../../../fixtures/service-choice";

import { leaveList, listPage, mount, pageTitle } from "./support";

const SETTINGS = "/workspace/chats/new?settings=connections";

beforeEach(() => {
  mock.role = "admin";
  mock.load.mockReset();
  mock.toast.mockReset();
  mock.replace.mockReset();
  mock.replace.mockImplementation((address: string) =>
    window.history.replaceState(null, "", address),
  );
});
afterEach(() => {
  cleanup();
  window.history.replaceState(null, "", "/");
  syncSettingsLocation();
});

/** The service sends somebody back; the server tells once what came of it. */
async function comeBack(
  services: ServiceView[],
  returned: Partial<NonNullable<Connections["returned"]>>,
  options: { at?: string; zh?: boolean; until?: Promise<void> } = {},
) {
  let told = false;
  mock.load.mockImplementation(async (_signal?: unknown, once?: boolean) => {
    if (once) await options.until;
    const outcome =
      once && !told
        ? {
            service_id: "sample-mail",
            scope: "company" as const,
            outcome: "connected",
            detail: null,
            ...returned,
          }
        : null;
    if (once) told = true;
    return answer(services, {
      administrator: mock.role === "admin",
      returned: outcome,
    });
  });
  const at = options.at ?? SETTINGS;
  window.history.replaceState(
    null,
    "",
    at + (at.includes("?") ? "&" : "?") + "connection_return=1",
  );
  syncSettingsLocation();
  await mount(
    // A development build runs each effect twice.
    <StrictMode>
      <WorkspaceConnectionReturn />
      {at.startsWith(SETTINGS) && <ConnectionsSettingsPage title={pageTitle} />}
    </StrictMode>,
    options.zh,
  );
}

const mail = (changes: Partial<ServiceView> = {}) =>
  adminService("sample-mail", 0, changes);

for (const zh of [false, true]) {
  const say = (en: string, cn: string) => (zh ? cn : en);
  it.each<[string, ServiceView, string, string, string]>([
    [
      "connected",
      mail({ company: connection() }),
      "connected",
      say("Sample Mail is connected.", "Sample Mail 已连接。"),
      say("Details: Sample Mail", "详情：Sample Mail"),
    ],
    [
      "connected, with an account",
      mail({
        company: connection({ account_label: "office@example.test" }),
      }),
      "connected",
      say(
        "Sample Mail is connected as office@example.test.",
        "Sample Mail 已以 office@example.test 连接。",
      ),
      say("Details: Sample Mail", "详情：Sample Mail"),
    ],
    [
      "connected, with a choice",
      mail({
        company: connection({ choice: "without" }),
        choices: choiceWords,
      }),
      "connected",
      say(
        "Sample Mail is connected. It is set to “Look only”.",
        "Sample Mail 已连接。它设置为“只看”。",
      ),
      say("Details: Sample Mail", "详情：Sample Mail"),
    ],
    [
      "reconnected",
      mail({ company: connection() }),
      "reconnected",
      say(
        "Sample Mail is connected again. Everything that used it works again.",
        "Sample Mail 已重新连接，原先使用它的一切都已恢复。",
      ),
      say("Details: Sample Mail", "详情：Sample Mail"),
    ],
    [
      "cancelled",
      mail(),
      "declined",
      say(
        "Sample Mail was not connected. You did not allow Workbench to use Sample Mail, so nothing was connected. Press Connect again if you want to.",
        "Sample Mail 未连接。 你没有允许 Workbench 使用 Sample Mail，因此未建立连接。如需连接，请重新点击“连接”。",
      ),
      say("Connect for the company: Sample Mail", "为公司连接：Sample Mail"),
    ],
    [
      "refused while reconnecting",
      mail({
        company: connection({
          state: "needs-reconnect",
          state_reason: "token-refused",
        }),
      }),
      "service-refused",
      say(
        "Sample Mail was not connected. Sample Mail did not allow the connection, or its answer named another service than Sample Mail and could not be trusted, so nothing was connected. Check that the account belongs to your company and that the setup of Sample Mail is complete, then try again. If the answer named another service, tell Example.",
        "Sample Mail 未连接。 Sample Mail 未允许此连接，或其响应标明的服务不是 Sample Mail 而无法信任，因此未建立连接。请确认该账号属于公司，且 Sample Mail 的设置已完成，然后重试。如果响应标明的是其他服务，请告知 Example。",
      ),
      say("Reconnect: Sample Mail", "重新连接：Sample Mail"),
    ],
  ])(
    `shows a company sign-in's outcome in the list, Chinese ${zh}: %s`,
    async (_, row, outcome, notice, link) => {
      await comeBack(
        [row, adminService("sample-calendar", 0)],
        { outcome },
        { zh },
      );
      const list = await waitFor(listPage);
      expect(list.dataset.connectionsPage).toBe("company");
      const told = await within(list).findByText(notice);
      expect(told.closest('[role="status"]')).not.toBeNull();
      expect(screen.getAllByText(notice)).toHaveLength(1);
      await waitFor(() =>
        expect(document.activeElement).toBe(
          within(list).getByRole("button", { name: link }),
        ),
      );
      expect(window.location.search).toBe(
        "?settings=connections&connections_page=company",
      );
      // The router would write the address later, over the entry of the list.
      expect(mock.replace).not.toHaveBeenCalled();
      expect(mock.toast).not.toHaveBeenCalled();

      // The browser's Back: the Connections page, with Settings open.
      await act(async () => {
        const moved = new Promise((done) =>
          window.addEventListener("popstate", done, { once: true }),
        );
        window.history.back();
        await moved;
      });
      await waitFor(() => expect(list.isConnected).toBe(false));
      expect(window.location.search).toBe("?settings=connections");
      expect(screen.queryByText(notice)).toBeNull();
      screen.getByRole("button", {
        name: say("Company connections", "公司连接"),
      });
    },
  );
}

it("puts the focus on the list's title where the service was switched off meanwhile", async () => {
  await comeBack([mail({ status: "off" })], { outcome: "service-off" });
  const list = await waitFor(listPage);
  await within(list).findByText(
    "Sample Mail was not connected. Sample Mail is switched off. Switch it on under Services first.",
  );
  await waitFor(() => expect(document.activeElement).toBe(pageTitle.current));
});

it.each([
  [false, "Sample Mail was not connected. Only an administrator can do this."],
  [true, "Sample Mail 未连接。 只有管理员可以执行此操作。"],
])(
  "shows the outcome on the page to a member, Chinese %s",
  async (zh, notice) => {
    mock.role = "user";
    await comeBack(
      [memberService("sample-mail")],
      { outcome: "not-administrator" },
      { zh },
    );
    const told = await screen.findByText(notice);
    expect(told.getAttribute("role")).toBe("status");
    await act(async () => undefined);
    expect(screen.queryByRole("dialog")).toBeNull();
  },
);

it("leaves an open set-up and what was typed in it alone, and tells the outcome on the page", async () => {
  let tell!: () => void;
  const services = [
    mail({ company: connection() }),
    adminService("sample-calendar", 0),
  ];
  await comeBack(services, {}, { until: new Promise((done) => (tell = done)) });
  fireEvent.click(await screen.findByRole("button", { name: "Services" }));
  const list = await waitFor(listPage);
  fireEvent.click(
    within(list).getByRole("button", { name: "Change setup: Sample Mail" }),
  );
  const secret =
    await screen.findByLabelText<HTMLInputElement>("Client secret");
  fireEvent.change(secret, { target: { value: "test-only" } });
  await act(async () => tell());
  const told = await screen.findByText("Sample Mail is connected.");
  expect(told.closest('[role="dialog"]')).toBeNull();
  expect(secret.isConnected).toBe(true);
  expect(secret.value).toBe("test-only");
  expect(listPage().dataset.connectionsPage).toBe("services");
});

it("tells the outcome in the company's list where that is open already", async () => {
  let tell!: () => void;
  await comeBack(
    [mail({ company: connection() })],
    {},
    { until: new Promise((done) => (tell = done)) },
  );
  fireEvent.click(
    await screen.findByRole("button", { name: "Company connections" }),
  );
  const list = await waitFor(listPage);
  await act(async () => tell());
  await within(list).findByText("Sample Mail is connected.");
  expect(screen.getAllByText("Sample Mail is connected.")).toHaveLength(1);
});

it("keeps the other parts of the address in their order", async () => {
  await comeBack(
    [mail({ company: connection() })],
    {},
    {
      at: SETTINGS + "&display=keep",
    },
  );
  await waitFor(listPage);
  expect(window.location.search).toBe(
    "?settings=connections&display=keep&connections_page=company",
  );
});

it("brings a person's own connection back to its row, as before", async () => {
  await comeBack([mail({ personal: connection() })], { scope: "personal" });
  const told = await screen.findByText("Sample Mail is connected.");
  expect(told.getAttribute("role")).toBe("status");
  await waitFor(() =>
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Sample Mail" }),
    ),
  );
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("tells it in the conversation it was asked from, as before", async () => {
  await comeBack(
    [mail({ company: connection() })],
    { outcome: "reconnected" },
    { at: "/workspace/chats/c-1" },
  );
  await waitFor(() =>
    expect(mock.toast).toHaveBeenCalledWith(
      "Sample Mail is connected again. Everything that used it works again. Ask your question again to use it.",
    ),
  );
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(window.location.search).toBe("");
});

it("leads back to Connections after signing in from the list's own page", async () => {
  await comeBack(
    [mail({ company: connection() })],
    {},
    { at: SETTINGS + "&connections_page=company" },
  );
  const list = await waitFor(listPage);
  await within(list).findByText("Sample Mail is connected.");
  expect(window.history.state.workspaceSettings).toMatchObject({
    depth: 2,
    appDepth: 1,
  });
  await leaveList();
  expect(window.location.search).toBe("?settings=connections");
  expect(list.isConnected).toBe(false);
});

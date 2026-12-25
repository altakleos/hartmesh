import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const mock = rs.hoisted(() => ({
  load: rs.fn(),
  switch: rs.fn(),
  saveClient: rs.fn(),
  removeClient: rs.fn(),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "default", system_role: "admin" } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useFeatures: () => ({ data: false }),
  useBranding: () => ({
    providerName: "Example",
    providerLabel: "Example",
    supportURL: null,
  }),
}));
rs.mock("@/core/connections/api", () => ({
  loadConnections: mock.load,
  switchService: mock.switch,
  saveClient: mock.saveClient,
  removeClient: mock.removeClient,
}));
rs.mock("next/navigation", () => ({ useRouter: () => ({ push: rs.fn() }) }));
rs.mock("@/core/people/hooks", () => ({ usePeople: () => new Map() }));
rs.mock("@/components/workspace/settings/tool-settings-page", () => ({
  ToolSettingsPage: () => null,
}));

import { ConnectionsSettingsPage } from "@/components/workspace/connections/settings-page";
import { InstanceApiError } from "@/core/agent-instances/api";
import { refusal } from "@/core/connections/hooks";
import type {
  ClientSetup,
  Connection,
  ServiceView,
} from "@/core/connections/types";
import { connectionsEn } from "@/core/i18n/locales/connections-en";
import { connectionsZh } from "@/core/i18n/locales/connections-zh";

import { exampleService } from "../../../../fixtures/connection-catalogue";
import {
  adminService,
  answer,
  connection,
  withdrawn,
} from "../../../../fixtures/connection-rows";

import {
  leaveAddress,
  leaveList,
  mount,
  openList,
  pageTitle,
  readRow,
} from "./support";

beforeEach(() => Object.values(mock).forEach((call) => call.mockReset()));
afterEach(cleanup);

const byKey = (changes: Partial<Connection> = {}) =>
  connection({ method: "key", ...changes });

const withSetup = (
  state: ClientSetup["state"],
  changes: Partial<ServiceView> = {},
) => {
  const mail = adminService("sample-mail", 5, changes);
  return { ...mail, setup: { ...mail.setup!, state } };
};
const noGuide = (row: ServiceView): ServiceView => ({
  ...row,
  setup: { ...row.setup!, guide: null },
});

for (const zh of [false, true]) {
  const say = (en: string, cn: string) => (zh ? cn : en);
  const services = say("Services", "服务");
  const change = say("Change setup", "更改设置");
  const setUp = say("Set up", "设置");
  const link = (label: string, name = "Sample Mail") => [
    label,
    label + say(": ", "：") + name,
  ];
  const flip = (name: string) =>
    screen.getByRole("switch", {
      name: say(`Switch ${name} on for the company`, `为公司开启 ${name}`),
    });
  async function list(...rows: ServiceView[]) {
    mock.load.mockResolvedValue(answer(rows));
    leaveAddress();
    await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
    return openList(services);
  }

  describe(`the services of the company, Chinese ${zh}`, () => {
    it.each([
      [
        "five connections",
        adminService("sample-mail", 5),
        {
          state: say("5 connected", "已连接 5 个"),
          links: [link(change)],
          on: "true",
        },
      ],
      [
        "nobody",
        adminService("sample-notes", 0),
        {
          state: say("Nobody has connected yet", "还没有人连接"),
          on: "true",
        },
      ],
      [
        "off, two kept",
        adminService("sample-notes", 2, { status: "off" }),
        {
          state: say("Switched off · 2 kept", "已关闭 · 保留 2 个"),
          on: "false",
        },
      ],
      [
        "off, none kept",
        adminService("sample-mail", 0, { status: "off" }),
        {
          state: say("Switched off", "已关闭"),
          links: [link(change)],
          on: "false",
        },
      ],
      [
        "the company alone, connected",
        adminService("sample-pay", 1, { company: byKey() }),
        {
          state: say(
            "For the company only · connected",
            "仅适用于公司 · 已连接",
          ),
          on: "true",
        },
      ],
      [
        "the company alone, to reconnect",
        adminService("sample-pay", 1, {
          company: byKey({
            state: "needs-reconnect",
            state_reason: "key-refused",
          }),
        }),
        {
          state: say(
            "For the company only · Needs reconnecting",
            "仅适用于公司 · 需要重新连接",
          ),
          on: "true",
        },
      ],
      [
        "the company alone, not connected",
        adminService("sample-pay", 0),
        {
          state: say(
            "For the company only · not connected",
            "仅适用于公司 · 未连接",
          ),
          on: "true",
        },
      ],
      [
        // It was offered to people before, and one of them had connected it.
        "the company alone, with a person's connection left",
        adminService("sample-pay", 1),
        {
          state: say(
            "For the company only · not connected",
            "仅适用于公司 · 未连接",
          ),
          on: "true",
        },
      ],
      [
        "the company alone, off",
        adminService("sample-pay", 0, { status: "off" }),
        {
          state: say(
            "For the company only · Switched off",
            "仅适用于公司 · 已关闭",
          ),
          on: "false",
        },
      ],
      [
        "the company alone, off with its connection kept",
        adminService("sample-pay", 1, {
          status: "off",
          company: byKey({ state: "switched-off" }),
        }),
        {
          state: say(
            "For the company only · Switched off · 1 kept",
            "仅适用于公司 · 已关闭 · 保留 1 个",
          ),
          on: "false",
        },
      ],
      [
        "not set up, on",
        {
          ...withSetup("needed", { status: "being-set-up" }),
          connection_count: 0,
        },
        {
          state: say("Not set up", "未设置"),
          links: [link(setUp)],
          on: "true",
          under: [
            say(
              "Nobody can connect it until it is set up.",
              "完成设置后才能连接。",
            ),
          ],
        },
      ],
      [
        "not set up, off",
        { ...withSetup("needed", { status: "off" }), connection_count: 0 },
        {
          state: say("Not set up", "未设置"),
          links: [link(setUp)],
          on: "false",
        },
      ],
      [
        "not set up, on, with connections kept",
        withSetup("needed", { status: "being-set-up" }),
        {
          state: say("Not set up · 5 kept", "未设置 · 保留 5 个"),
          links: [link(setUp)],
          on: "true",
          under: [
            say(
              "Nobody can connect it until it is set up.",
              "完成设置后才能连接。",
            ),
          ],
        },
      ],
      [
        "not set up, off, with connections kept",
        withSetup("needed", { status: "off" }),
        {
          state: say("Not set up · 5 kept", "未设置 · 保留 5 个"),
          links: [link(setUp)],
          on: "false",
        },
      ],
      [
        "untested",
        adminService("sample-mail", 1, { unverified: true }),
        {
          mark: say("Not tested yet", "尚未测试"),
          state: say("1 connected", "已连接 1 个"),
          links: [link(change)],
          on: "true",
        },
      ],
      [
        "withdrawn",
        withdrawn("sample-mail", 2),
        {
          mark: say("Not available", "不可用"),
          state: say("2 kept", "保留 2 个"),
          on: undefined,
        },
      ],
    ])("reads: %s", async (_, row, expected) => {
      const panel = await list(row as ServiceView);
      expect(readRow(panel, (row as ServiceView).name)).toEqual({
        mark: "",
        links: [],
        under: [],
        ...expected,
      });
      // The description belongs to choosing a service, not to this list.
      const description = (row as ServiceView).description;
      if (description)
        expect(panel.textContent).not.toContain(description[zh ? "zh" : "en"]);
      expect(panel.textContent).not.toMatch(
        /For each person|适用于个人|Ready|已就绪|automatically|自动|Sets itself|For testing|仅供测试/,
      );
    });

    const both = say(
      "Sample Calendar and Sample Mail",
      "Sample Calendar和Sample Mail",
    );
    it.each([
      [
        "refused",
        withSetup("refused", { status: "being-set-up" }),
        say(
          `Sample Suite no longer accepts the client saved for ${both}, so nobody can connect or reconnect them.`,
          `Sample Suite 已不再接受为 ${both} 保存的客户端，因此任何人都无法连接或重新连接。`,
        ),
      ],
      [
        "address changed, with a step",
        withSetup("address-changed", { status: "being-set-up" }),
        say(
          "Enter the new return address at Sample Suite where step 2 says",
          "请按第 2 步在 Sample Suite 中填入新的返回地址",
        ),
      ],
      [
        "address changed, without steps",
        noGuide(withSetup("address-changed", { status: "being-set-up" })),
        say(
          "Enter the new return address as the app's redirect address at Sample Suite",
          "请在 Sample Suite 将新的返回地址设为应用的重定向地址",
        ),
      ],
      [
        "set-up unreadable",
        withSetup("unreadable", { status: "being-set-up" }),
        say(
          `The setup of ${both} cannot be read on this installation, so nobody can connect them.`,
          `${both} 的设置无法在本系统读取，因此任何人都无法连接它们。`,
        ),
      ],
      [
        "service moved",
        withSetup("service-moved", { status: "being-set-up" }),
        say(
          `Sample Suite changed where ${both} are reached.`,
          `Sample Suite 更改了 ${both} 的连接地址。`,
        ),
      ],
    ])(
      "explains a faulty set-up, except for a service that is off: %s",
      async (_, row, sentence) => {
        let read = readRow(await list(row), "Sample Mail");
        expect(read.state).toBe(say("5 connected", "已连接 5 个"));
        expect(read.links).toEqual([link(change)]);
        expect(read.under).toHaveLength(1);
        expect(read.under[0]).toContain(sentence);
        cleanup();
        read = readRow(await list({ ...row, status: "off" }), "Sample Mail");
        expect(read.state).toBe(
          say("Switched off · 5 kept", "已关闭 · 保留 5 个"),
        );
        expect(read.under).toEqual([]);
      },
    );

    it("states no number that the server did not give", async () => {
      const rows = [
        adminService("sample-calendar", undefined, { status: "off" }),
        adminService("sample-mail", undefined),
        withdrawn("sample-notes", undefined),
      ];
      const panel = await list(...rows);
      expect(rows.map((row) => readRow(panel, row.name).state)).toEqual([
        say("Switched off", "已关闭"),
        "",
        "",
      ]);
      fireEvent.click(flip("Sample Mail"));
      const question = await screen.findByRole("dialog", {
        name: say("Switch Sample Mail off?", "关闭 Sample Mail？"),
      });
      expect(question.querySelector("p")?.textContent).toBe(
        say(
          "Nobody can connect Sample Mail, and every connection to it stops working at once, the company's and each person's. The connections are kept: switching Sample Mail on again brings them back.",
          "将无人能连接 Sample Mail，它的所有连接（包括公司的和每个人的）都会立即停止使用。这些连接会被保留，重新开启 Sample Mail 后即可恢复。",
        ),
      );
    });

    it("says that it is switching off while it does", async () => {
      await list(adminService("sample-mail", 5));
      mock.switch.mockImplementation(() => new Promise(() => undefined));
      fireEvent.click(flip("Sample Mail"));
      const question = await screen.findByRole("dialog", {
        name: say("Switch Sample Mail off?", "关闭 Sample Mail？"),
      });
      // In Chinese the cross in the corner has the same name.
      const acts = within(question).getAllByRole("button", {
        name: say("Switch off", "关闭"),
      });
      fireEvent.click(
        acts.find((act) => act.getAttribute("type") === "submit")!,
      );
      await within(question).findByRole("button", {
        name: say("Switching off…", "正在关闭…"),
      });
    });

    it("lists refused registrations by name on the row Services", async () => {
      const refused = (name: string, changes: Partial<ServiceView> = {}) =>
        withSetup("refused", { status: "being-set-up", name, ...changes });
      mock.load.mockResolvedValue(
        answer([
          adminService("sample-calendar", 3),
          refused("Sample Notes", { service_id: "sample-notes" }),
          refused("Sample Mail"),
          // Switched off: nothing to put right for now.
          refused("Sample CRM", { service_id: "sample-crm", status: "off" }),
        ]),
      );
      await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
      const entry = await screen.findByRole("button", { name: services });
      const detail = document.getElementById(
        entry.getAttribute("aria-describedby")!,
      )!;
      expect(detail.textContent).toBe(
        say(
          "To check: Sample Mail and Sample Notes",
          "需要处理：Sample Mail和Sample Notes",
        ),
      );
      expect(detail.classList.contains("text-warn")).toBe(true);
    });

    it("says above the list what a switch does", async () => {
      const panel = await list(adminService("sample-mail", 5));
      within(panel).getByText(
        say(
          "People can connect a service only while it is switched on. Switching it off keeps every connection.",
          "只有开启的服务才能连接。关闭后，所有连接都会保留。",
        ),
      );
    });

    it("tells in the set-up who did it, who switched it on and what shares it", async () => {
      const mail = adminService("sample-mail", 5);
      const texts = async (row: ServiceView, label: string) => {
        const panel = await list(row);
        fireEvent.click(
          within(panel).getByRole("button", { name: link(label)[1]! }),
        );
        const setup = await screen.findByRole("dialog", {
          name: say(
            "Set up Sample Calendar and Sample Mail",
            "设置 Sample Calendar和Sample Mail",
          ),
        });
        const text = setup.textContent;
        cleanup();
        return text;
      };
      const by = say(
        "Set up by you on Dec 2, 2026.",
        "你 于 2026年12月2日 完成设置。",
      );
      const on = say(
        "Switched on by you on Dec 3, 2026.",
        "你 于 2026年12月3日 开启。",
      );
      let text = await texts(mail, change);
      expect(text).toContain(by);
      expect(text).toContain(on);
      // The title can be cut off, this sentence cannot.
      expect(text).toContain(
        say(
          "Shares its setup with Sample Calendar.",
          "与 Sample Calendar 共用同一设置。",
        ),
      );
      // While it is off, the server knows only who switched it off.
      text = await texts({ ...mail, status: "off" }, change);
      expect(text).toContain(by);
      expect(text).not.toContain(on);
      text = await texts(
        {
          ...mail,
          status: "being-set-up",
          setup: {
            ...mail.setup!,
            state: "needed",
            set_by: null,
            set_at: null,
          },
        },
        setUp,
      );
      expect(text).toContain(on);
      expect(text).not.toContain(say("Set up by", "完成设置。"));
      text = await texts(
        {
          ...mail,
          enabled_by: "host:operator",
          setup: { ...mail.setup!, set_by: "host:operator" },
        },
        change,
      );
      expect(text).toContain(
        say(
          "Set up by your provider on Dec 2, 2026.",
          "你的服务提供方于 2026年12月2日 完成设置。",
        ),
      );
      expect(text).toContain(
        say(
          "Switched on by your provider on Dec 3, 2026.",
          "你的服务提供方于 2026年12月3日 开启。",
        ),
      );
    });

    it.each([
      [0, "Nobody can connect Sample Mail.", "将无人能连接 Sample Mail。"],
      [
        1,
        "Nobody can connect Sample Mail, and the one connection to it stops working at once. It is kept: switching Sample Mail on again brings it back.",
        "将无人能连接 Sample Mail，它的 1 个连接会立即停止使用。该连接会保留，重新开启 Sample Mail 后即可恢复。",
      ],
      [
        5,
        "Nobody can connect Sample Mail, and all 5 connections to it stop working at once. They are kept: switching Sample Mail on again brings them back.",
        "将无人能连接 Sample Mail，它的 5 个连接会立即停止使用。这些连接会保留，重新开启 Sample Mail 后即可恢复。",
      ],
    ])("asks before switching off with %d connections", async (n, en, cn) => {
      await list(adminService("sample-mail", n));
      fireEvent.click(flip("Sample Mail"));
      const question = await screen.findByRole("dialog", {
        name: say("Switch Sample Mail off?", "关闭 Sample Mail？"),
      });
      expect(
        [...question.querySelectorAll("p")].map((p) => p.textContent),
      ).toEqual([
        say(en, cn),
        say("Switched on by you on Dec 3, 2026.", "你 于 2026年12月3日 开启。"),
      ]);
      const cancel = within(question).getByRole("button", {
        name: say("Cancel", "取消"),
      });
      await waitFor(() => expect(document.activeElement).toBe(cancel));
      fireEvent.click(cancel);
      await waitFor(() => expect(question.isConnected).toBe(false));
      expect(flip("Sample Mail").getAttribute("aria-checked")).toBe("true");
      await waitFor(() =>
        expect(document.activeElement).toBe(flip("Sample Mail")),
      );
      expect(mock.switch).not.toHaveBeenCalled();
    });
  });
}

const flip = () =>
  screen.getByRole("switch", { name: "Switch Sample Mail on for the company" });
async function open(...rows: ServiceView[]) {
  mock.load.mockResolvedValue(answer(rows));
  await mount(<ConnectionsSettingsPage title={pageTitle} />);
  return openList("Services");
}

it("leaves out who switched it on where that is not known", async () => {
  await open(
    adminService("sample-mail", 0, { enabled_by: null, enabled_at: null }),
  );
  fireEvent.click(flip());
  const question = await screen.findByRole("dialog", {
    name: "Switch Sample Mail off?",
  });
  expect([...question.querySelectorAll("p")].map((p) => p.textContent)).toEqual(
    ["Nobody can connect Sample Mail."],
  );
});

it("switches off after the question, and on without one", async () => {
  const row = adminService("sample-mail", 5);
  const panel = await open(row);
  mock.switch.mockImplementation(async (_id: string, on: boolean) => {
    mock.load.mockResolvedValue(
      answer([{ ...row, status: on ? "on" : "off" }]),
    );
  });
  fireEvent.click(flip());
  fireEvent.click(await screen.findByRole("button", { name: "Switch off" }));
  await waitFor(() =>
    expect(flip().getAttribute("aria-checked")).toBe("false"),
  );
  expect(readRow(panel, "Sample Mail").state).toBe("Switched off · 5 kept");
  await waitFor(() => expect(document.activeElement).toBe(flip()));
  fireEvent.click(flip());
  expect(screen.queryByRole("dialog", { name: /off\?/ })).toBeNull();
  await waitFor(() => expect(flip().getAttribute("aria-checked")).toBe("true"));
  expect(document.activeElement).toBe(flip());
  expect(mock.switch.mock.calls.map((call) => call.slice(0, 2))).toEqual([
    ["sample-mail", false],
    ["sample-mail", true],
  ]);
});

it.each([
  ["off", "on" as const, new Error("lost"), /^That did not work/],
  [
    "on",
    "off" as const,
    new InstanceApiError(409, "", "name-taken", undefined, {
      name: "sample-mail",
    }),
    /^A connection added by address is named "sample-mail"/,
  ],
])(
  "a refusal to switch %s stands in the row, with the focus on its switch",
  async (to, status, refusal, sentence) => {
    const panel = await open(adminService("sample-mail", 5, { status }));
    mock.switch.mockRejectedValue(refusal);
    fireEvent.click(flip());
    if (to === "off")
      fireEvent.click(
        await screen.findByRole("button", { name: "Switch off" }),
      );
    const alert = await within(panel).findByRole("alert");
    expect(alert.textContent).toMatch(sentence);
    expect(readRow(panel, "Sample Mail").under).toEqual([alert.textContent]);
    expect(screen.queryByRole("dialog", { name: /off\?/ })).toBeNull();
    expect(flip().getAttribute("aria-checked")).toBe(
      status === "on" ? "true" : "false",
    );
    await waitFor(() => expect(document.activeElement).toBe(flip()));
  },
);

it("says in the open list that a set-up was saved, and returns to its link", async () => {
  const mail = adminService("sample-mail", 0, { status: "being-set-up" });
  const needed = {
    ...mail,
    setup: { ...mail.setup!, state: "needed" as const, client_id: null },
  };
  const panel = await open(needed);
  mock.saveClient.mockImplementation(async () => {
    mock.load.mockResolvedValue(
      answer([
        { ...mail, status: "on", setup: { ...mail.setup!, client_id: "new" } },
      ]),
    );
  });
  fireEvent.click(
    within(panel).getByRole("button", { name: "Set up: Sample Mail" }),
  );
  fireEvent.change(await screen.findByLabelText("Client ID"), {
    target: { value: "new" },
  });
  fireEvent.change(screen.getByLabelText("Client secret"), {
    target: { value: "test-only" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  const saved = await within(panel).findByText(
    "Saved. People can now connect Sample Calendar and Sample Mail.",
  );
  expect(saved.closest('[role="status"]')).not.toBeNull();
  await waitFor(() =>
    expect(document.activeElement).toBe(
      within(panel).getByRole("button", { name: "Change setup: Sample Mail" }),
    ),
  );
});

it("offers Set up again after a set-up was removed", async () => {
  const mail = adminService("sample-mail", 3);
  const panel = await open({
    ...mail,
    setup: { ...mail.setup!, client_id: "saved" },
  });
  fireEvent.click(
    within(panel).getByRole("button", { name: "Change setup: Sample Mail" }),
  );
  fireEvent.click(await screen.findByRole("button", { name: "Remove setup" }));
  const question = await screen.findByRole("dialog", {
    name: "Remove the setup of Sample Calendar and Sample Mail?",
  });
  mock.removeClient.mockImplementation(async () => {
    mock.load.mockResolvedValue(
      answer([
        {
          ...mail,
          status: "being-set-up",
          setup: {
            ...mail.setup!,
            state: "needed",
            client_id: null,
            set_by: null,
            set_at: null,
          },
        },
      ]),
    );
  });
  fireEvent.click(
    within(question).getByRole("button", { name: "Remove setup" }),
  );
  await waitFor(() =>
    expect(readRow(panel, "Sample Mail").state).toBe("Not set up · 3 kept"),
  );
  await waitFor(() =>
    expect(document.activeElement).toBe(
      within(panel).getByRole("button", { name: "Set up: Sample Mail" }),
    ),
  );
});

it("says no refusal once the list shows what was asked for", async () => {
  const mail = adminService("sample-mail", 5);
  const panel = await open(mail);
  let read!: (rows: unknown) => void;
  // The change was made; only its answer was lost.
  mock.switch.mockImplementation(async () => {
    mock.load.mockReturnValue(new Promise((resolve) => (read = resolve)));
    throw new Error("lost");
  });
  fireEvent.click(flip());
  fireEvent.click(await screen.findByRole("button", { name: "Switch off" }));
  await within(panel).findByRole("alert");
  await act(async () => read(answer([{ ...mail, status: "off" }])));
  await waitFor(() =>
    expect(readRow(panel, "Sample Mail")).toMatchObject({
      state: "Switched off · 5 kept",
      under: [],
    }),
  );
  // Somebody else switches it on again: the old refusal does not come back.
  mock.load.mockResolvedValue(answer([mail]));
  await act(async () => {
    window.dispatchEvent(new Event("visibilitychange"));
  });
  await waitFor(() => expect(flip().getAttribute("aria-checked")).toBe("true"));
  expect(readRow(panel, "Sample Mail").under).toEqual([]);
});

it("keeps the refusal of a service that was withdrawn while it was switched on", async () => {
  const mail = adminService("sample-mail", 5, { status: "off" });
  const panel = await open(mail);
  mock.switch.mockImplementation(async () => {
    mock.load.mockResolvedValue(answer([withdrawn("sample-mail", 5)]));
    throw new InstanceApiError(409, "", "setup-needed");
  });
  fireEvent.click(flip());
  await waitFor(() => expect(within(panel).queryByRole("switch")).toBeNull());
  expect(within(panel).getByRole("alert").textContent).toBeTruthy();
});

it("moves the focus to the title after the list was read at the second try", async () => {
  const panel = await open(adminService("sample-mail", 5));
  mock.load.mockRejectedValue(new Error("offline"));
  await act(async () => {
    window.dispatchEvent(new Event("visibilitychange"));
  });
  const alert = await within(panel).findByRole("alert");
  mock.load.mockResolvedValue(answer([adminService("sample-mail", 6)]));
  const again = within(alert).getByRole("button", { name: "Try again" });
  again.focus();
  fireEvent.click(again);
  await waitFor(() => expect(alert.isConnected).toBe(false));
  await waitFor(() => expect(document.activeElement).toBe(pageTitle.current));
});

it("keeps the list and a typed secret when it cannot be read on returning to the page", async () => {
  mock.load.mockResolvedValue(answer([adminService("sample-mail", 5)]));
  const client = await mount(<ConnectionsSettingsPage title={pageTitle} />);
  const panel = await openList("Services");
  fireEvent.click(
    within(panel).getByRole("button", { name: "Change setup: Sample Mail" }),
  );
  const secret =
    await screen.findByLabelText<HTMLInputElement>("Client secret");
  fireEvent.change(secret, { target: { value: "test-only" } });
  mock.load.mockRejectedValue(new Error("offline"));
  await act(() => client.invalidateQueries());
  const alert = await within(panel).findByRole("alert", { hidden: true });
  expect(alert.textContent).toContain("Could not load your connections.");
  expect(secret.isConnected).toBe(true);
  expect(secret.value).toBe("test-only");
  expect(readRow(panel, "Sample Mail").state).toBe("5 connected");
  mock.load.mockResolvedValue(answer([adminService("sample-mail", 6)]));
  fireEvent.click(
    within(alert).getByRole("button", { name: "Try again", hidden: true }),
  );
  await waitFor(() => expect(alert.isConnected).toBe(false));
  expect(readRow(panel, "Sample Mail").state).toBe("6 connected");
  expect(secret.value).toBe("test-only");
});

describe.each<[string, () => Promise<never>]>([
  ["fails", () => Promise.reject(new Error("lost"))],
  ["never ends", () => new Promise(() => undefined)],
])("when the list cannot be read again after a change: it %s", (_, again) => {
  const mail = adminService("sample-mail", 5);
  const calendar = adminService("sample-calendar", 3);
  const without = (row: ServiceView): ServiceView => ({
    ...row,
    status: "being-set-up",
    setup: {
      ...row.setup!,
      state: "needed",
      client_id: null,
      set_by: null,
      set_at: null,
    },
  });
  const answered =
    <T,>(value: T) =>
    async () => {
      mock.load.mockImplementation(again);
      return value;
    };

  it("shows the switch where it was put, and takes the next press", async () => {
    const panel = await open(mail, calendar);
    // The server's answer to a switch carries no number of connections.
    const row = { ...mail };
    delete row.connection_count;
    mock.switch.mockImplementation(
      answered({ ...row, status: "off", enabled_at: "2026-12-04T12:00:00Z" }),
    );
    fireEvent.click(flip());
    fireEvent.click(await screen.findByRole("button", { name: "Switch off" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: /off\?/ })).toBeNull(),
    );
    await act(async () => undefined);
    expect(flip().getAttribute("aria-checked")).toBe("false");
    expect(readRow(panel, "Sample Mail").state).toBe("Switched off · 5 kept");
    expect(readRow(panel, "Sample Calendar").state).toBe("3 connected");
    mock.switch.mockImplementation(answered({ ...row, status: "on" }));
    fireEvent.click(flip());
    await waitFor(() =>
      expect(flip().getAttribute("aria-checked")).toBe("true"),
    );
    expect(readRow(panel, "Sample Mail").state).toBe("5 connected");
  });

  it("shows a refusal, and takes the next press", async () => {
    const panel = await open(mail);
    mock.switch.mockImplementation(async () => {
      mock.load.mockImplementation(again);
      throw new InstanceApiError(500, "");
    });
    fireEvent.click(flip());
    fireEvent.click(await screen.findByRole("button", { name: "Switch off" }));
    await within(panel).findByRole("alert");
    expect(screen.queryByRole("dialog", { name: /off\?/ })).toBeNull();
    expect(flip().getAttribute("aria-checked")).toBe("true");
    expect(flip().getAttribute("aria-disabled")).not.toBe("true");
  });

  it("shows a saved set-up for each service that shares it, and says so", async () => {
    const panel = await open(without(mail), without(calendar));
    mock.saveClient.mockImplementation(
      answered({
        client_key: mail.setup!.client_key,
        client_id: "new",
        source: "provided",
        set_by: "default",
        set_at: "2026-12-04T12:00:00Z",
      }),
    );
    fireEvent.click(
      within(panel).getByRole("button", { name: "Set up: Sample Mail" }),
    );
    fireEvent.change(await screen.findByLabelText("Client ID"), {
      target: { value: "new" },
    });
    fireEvent.change(screen.getByLabelText("Client secret"), {
      target: { value: "test-only" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await within(panel).findByText(
      "Saved. People can now connect Sample Calendar and Sample Mail.",
    );
    await act(async () => undefined);
    for (const [name, state] of [
      ["Sample Mail", "5 connected"],
      ["Sample Calendar", "3 connected"],
    ] as const)
      expect(readRow(panel, name)).toMatchObject({
        state,
        links: [["Change setup", `Change setup: ${name}`]],
        under: [],
      });
    fireEvent.click(
      within(panel).getByRole("button", { name: "Change setup: Sample Mail" }),
    );
    expect(
      (await screen.findByRole("dialog", { name: /^Set up/ })).textContent,
    ).toContain("Set up by you on Dec 4, 2026.");
  });

  it("shows a removed set-up for each service that shared it", async () => {
    const panel = await open(mail, { ...calendar, status: "off" });
    mock.removeClient.mockImplementation(answered(undefined));
    fireEvent.click(
      within(panel).getByRole("button", { name: "Change setup: Sample Mail" }),
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "Remove setup" }),
    );
    const question = await screen.findByRole("dialog", {
      name: "Remove the setup of Sample Calendar and Sample Mail?",
    });
    fireEvent.click(
      within(question).getByRole("button", { name: "Remove setup" }),
    );
    await waitFor(() => expect(question.isConnected).toBe(false));
    await act(async () => undefined);
    for (const [name, kept] of [
      ["Sample Mail", 5],
      ["Sample Calendar", 3],
    ] as const)
      expect(readRow(panel, name)).toMatchObject({
        state: `Not set up · ${kept} kept`,
        links: [["Set up", `Set up: ${name}`]],
      });
  });
});

it("drops the saved notice at the next act, and when the list is closed", async () => {
  const mail = adminService("sample-mail", 0);
  const text = "Saved. People can now connect Sample Calendar and Sample Mail.";
  let panel = await open({
    ...mail,
    setup: { ...mail.setup!, client_id: "saved" },
  });
  const save = async () => {
    fireEvent.click(
      within(panel).getByRole("button", { name: "Change setup: Sample Mail" }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Save" }));
    await within(panel).findByText(text);
  };
  await save();
  fireEvent.click(flip());
  fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryAllByRole("dialog")).toEqual([]));
  expect(screen.queryByText(text)).toBeNull();
  await save();
  await leaveList();
  await waitFor(() => expect(panel.isConnected).toBe(false));
  expect(screen.queryByText(text)).toBeNull();
  panel = await openList("Services");
  expect(screen.queryByText(text)).toBeNull();
});

it("closes the list once an answer says that the reader is no administrator", async () => {
  mock.load.mockResolvedValue(answer([adminService("sample-mail", 5)]));
  const client = await mount(<ConnectionsSettingsPage title={pageTitle} />);
  const panel = await openList("Services");
  mock.load.mockResolvedValue(
    answer([{ ...exampleService("sample-mail"), setup: undefined }], {
      administrator: false,
    }),
  );
  await act(() => client.invalidateQueries());
  await waitFor(() => expect(panel.isConnected).toBe(false));
  expect(screen.queryByRole("switch")).toBeNull();
});

it("sends nobody to a row that does not say how a service is connected", () => {
  for (const [copy, sentence] of [
    [connectionsEn, "{service} cannot be connected this way."],
    [connectionsZh, "{service} 不能以这种方式连接。"],
  ] as const)
    expect(refusal(copy, "kind-not-offered", true)).toBe(sentence);
});

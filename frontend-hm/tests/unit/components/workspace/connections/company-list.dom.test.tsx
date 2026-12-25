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
  start: rs.fn(),
  saveKey: rs.fn(),
  check: rs.fn(),
  disconnect: rs.fn(),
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
  signIn: mock.start,
  saveKey: mock.saveKey,
  checkConnection: mock.check,
  disconnect: mock.disconnect,
}));
rs.mock("next/navigation", () => ({ useRouter: () => ({ push: rs.fn() }) }));
rs.mock("@/core/people/hooks", () => ({ usePeople: () => new Map() }));
rs.mock("@/components/workspace/settings/tool-settings-page", () => ({
  ToolSettingsPage: () => null,
}));

import { ConnectionsSettingsPage } from "@/components/workspace/connections/settings-page";
import { InstanceApiError } from "@/core/agent-instances/api";
import type {
  Connection,
  Connections,
  ServiceView,
} from "@/core/connections/types";

import {
  adminService,
  answer,
  connection,
  memberService,
  withdrawn,
} from "../../../../fixtures/connection-rows";

import {
  leaveList,
  listPage,
  mount,
  openList,
  pageTitle,
  readRow,
} from "./support";

const OFFICE = "office@example.test";

beforeEach(() => Object.values(mock).forEach((call) => call.mockReset()));
afterEach(cleanup);

const byKey = (changes: Partial<Connection> = {}) =>
  connection({ method: "key", ...changes });
const withCompany = (
  id: string,
  company: Connection | null,
  changes: Partial<ServiceView> = {},
) => adminService(id, company ? 1 : 0, { company, ...changes });
const paragraphs = (window: HTMLElement) =>
  [...window.querySelectorAll("p")].map((p) => p.textContent);

for (const zh of [false, true]) {
  const say = (en: string, cn: string) => (zh ? cn : en);
  const title = say("Company connections", "公司连接");
  const named = (label: string, name = "Sample Mail") =>
    label + say(": ", "：") + name;
  const details = (name = "Sample Mail") => [
    say("Details", "详情"),
    named(say("Details", "详情"), name),
  ];
  const reconnect = (name = "Sample Mail") => [
    say("Reconnect", "重新连接"),
    named(say("Reconnect", "重新连接"), name),
  ];
  const connect = [
    say("Connect", "连接"),
    say("Connect for the company: Sample Mail", "为公司连接：Sample Mail"),
  ];
  const enterKey = (name = "Sample Pay") => [
    say("Enter key", "输入密钥"),
    named(say("Enter key", "输入密钥"), name),
  ];
  const broken = say("Needs reconnecting", "需要重新连接");
  const press = (window: HTMLElement, name: string) =>
    fireEvent.click(within(window).getByRole("button", { name }));

  async function list(rows: ServiceView[], changes: Partial<Connections> = {}) {
    mock.load.mockResolvedValue(answer(rows, changes));
    await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
    return openList(title);
  }
  async function open(row: ServiceView, changes: Partial<Connections> = {}) {
    const panel = await list([row], changes);
    press(panel, details(row.name)[1]!);
    return {
      panel,
      window: await screen.findByRole("dialog", { name: row.name }),
    };
  }

  describe(`the company's own connections, Chinese ${zh}`, () => {
    const broke = connection({
      state: "needs-reconnect",
      state_reason: "token-refused",
    });
    it.each<[string, (Connection | null)[], string, boolean?]>([
      ["there is none", [null, null], say("None", "无")],
      ["one works", [connection(), null], say("1 connected", "已连接 1 个")],
      [
        "one is refused",
        [broke, null],
        say("1 needs reconnecting", "1 个连接需要重新连接"),
        true,
      ],
      [
        "two are refused beside none that works",
        [broke, broke],
        say("2 need reconnecting", "2 个连接需要重新连接"),
        true,
      ],
      [
        "one is refused beside one that works",
        [connection(), broke],
        say("1 needs reconnecting", "1 个连接需要重新连接"),
        true,
      ],
      [
        "one is switched off",
        [connection({ state: "switched-off" }), null],
        say("0 connected", "已连接 0 个"),
      ],
    ])(
      "says on the row of the list what there is where %s",
      async (_, [mail, pay], line, warns = false) => {
        mock.load.mockResolvedValue(
          answer([
            withCompany("sample-mail", mail ?? null),
            withCompany("sample-pay", pay ?? null),
          ]),
        );
        await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
        const entry = await screen.findByRole("button", { name: title });
        const said = document.getElementById(
          entry.getAttribute("aria-describedby")!,
        )!;
        expect(said.textContent).toBe(line);
        expect(said.classList.contains("text-warn")).toBe(warns);
      },
    );

    it.each<[string, ServiceView, string, (string | null)[][], string?]>([
      [
        "none, by signing in",
        withCompany("sample-mail", null),
        say("Not connected", "未连接"),
        [connect],
      ],
      [
        "none, by key",
        withCompany("sample-pay", null),
        say("Not connected", "未连接"),
        [enterKey()],
      ],
      [
        "working, with an account",
        withCompany("sample-mail", connection({ account_label: OFFICE })),
        OFFICE,
        [details()],
      ],
      [
        "working, without one",
        withCompany("sample-mail", connection()),
        say("Connected", "已连接"),
        [details()],
      ],
      [
        "working, by key",
        withCompany("sample-pay", byKey()),
        say("Connected", "已连接"),
        [details("Sample Pay")],
      ],
      [
        "refused",
        withCompany(
          "sample-mail",
          connection({
            state: "needs-reconnect",
            state_reason: "token-refused",
            account_label: OFFICE,
          }),
        ),
        broken,
        [reconnect(), details()],
        say(
          "Sample Mail stopped accepting this connection. Nothing uses it until you reconnect. Press Reconnect and sign in again.",
          "Sample Mail 不再接受此连接。在你重新连接之前，不会使用它。请点击“重新连接”并重新登录。",
        ),
      ],
      [
        "client replaced",
        withCompany(
          "sample-mail",
          connection({
            state: "needs-reconnect",
            state_reason: "client-replaced",
          }),
        ),
        broken,
        [reconnect(), details()],
        say(
          "The setup of Sample Mail on this installation was changed, so this connection must be made again. Press Reconnect and sign in again.",
          "本系统中 Sample Mail 的设置已更改，因此需要重新建立此连接。请点击“重新连接”并重新登录。",
        ),
      ],
      [
        "service moved",
        withCompany(
          "sample-mail",
          connection({
            state: "needs-reconnect",
            state_reason: "service-moved",
          }),
        ),
        broken,
        [reconnect(), details()],
        say(
          "Sample Mail changed where it is reached. Press Reconnect and sign in again.",
          "Sample Mail 的连接地址已更改。按“重新连接”并再次登录。",
        ),
      ],
      [
        "unreadable",
        withCompany(
          "sample-mail",
          connection({
            state: "needs-reconnect",
            state_reason: "secret-unreadable",
          }),
        ),
        broken,
        [reconnect(), details()],
        say(
          "Workbench cannot read this connection, because the setting that protects connections changed. If Example restores it, the connection works again without reconnecting; otherwise press Reconnect.",
          "由于保护连接的设置已更改，Workbench 无法读取此连接。如果 Example 恢复该设置，此连接无需重新连接即可恢复；否则请点击“重新连接”。",
        ),
      ],
      [
        "key refused",
        withCompany(
          "sample-pay",
          byKey({ state: "needs-reconnect", state_reason: "key-refused" }),
        ),
        broken,
        [reconnect("Sample Pay"), details("Sample Pay")],
        say(
          "Sample Pay no longer accepts the key. Press Reconnect and enter a new one.",
          "Sample Pay 不再接受该密钥。请点击“重新连接”并输入新密钥。",
        ),
      ],
      [
        "service off",
        withCompany(
          "sample-mail",
          connection({ state: "switched-off", account_label: OFFICE }),
          { status: "off" },
        ),
        say("Switched off by an administrator", "已被管理员关闭"),
        [details()],
      ],
      [
        "withdrawn",
        withdrawn("sample-mail", 1, {
          company: connection({
            state: "no-longer-offered",
            account_label: OFFICE,
          }),
        }),
        say("Not available", "不可用"),
        [details("sample-mail")],
      ],
    ])("reads: %s", async (_, row, state, links, warning) => {
      const panel = await list([row]);
      expect(readRow(panel, row.name)).toEqual({
        mark: "",
        state,
        links,
        on: undefined,
        under: warning ? [warning] : [],
      });
    });

    it("offers no new connection while the installation cannot keep one", async () => {
      const panel = await list(
        [
          withCompany("sample-calendar", null),
          withCompany("sample-mail", connection()),
          withCompany(
            "sample-notes",
            connection({
              state: "needs-reconnect",
              state_reason: "token-refused",
            }),
          ),
        ],
        { reason: "no-secret", sign_in: false },
      );
      expect(panel.querySelectorAll("li")).toHaveLength(2);
      expect(readRow(panel, "Sample Mail").links).toEqual([details()]);
      expect(readRow(panel, "Sample Notes").links).toEqual([
        details("Sample Notes"),
      ]);
      press(panel, details()[1]!);
      const window = await screen.findByRole("dialog", { name: "Sample Mail" });
      within(window).getByRole("button", {
        name: say("Disconnect", "断开连接"),
      });
      expect(
        within(window).queryByRole("button", { name: say("Check", "检查") }),
      ).toBeNull();
    });

    it("holds a sign-in, and not a key, while nobody can be sent back here", async () => {
      const panel = await list(
        [
          withCompany("sample-mail", null),
          withCompany(
            "sample-notes",
            connection({
              state: "needs-reconnect",
              state_reason: "token-refused",
            }),
          ),
          withCompany("sample-pay", null),
        ],
        { reason: "no-public-host", sign_in: false },
      );
      for (const name of [connect[1]!, reconnect("Sample Notes")[1]!]) {
        const held = within(panel).getByRole("button", { name });
        expect(held.getAttribute("aria-disabled")).toBe("true");
        fireEvent.click(held);
      }
      expect(screen.queryByRole("dialog")).toBeNull();
      press(panel, enterKey()[1]!);
      await screen.findByRole("dialog", {
        name: say(
          "Connect Sample Pay for the company with a key",
          "使用密钥为公司连接 Sample Pay",
        ),
      });
    });

    it("asks before it connects, in the words of before", async () => {
      const panel = await list([withCompany("sample-mail", null)]);
      press(panel, connect[1]!);
      const question = await screen.findByRole("dialog", {
        name: say(
          "Connect Sample Mail for the company?",
          "为公司连接 Sample Mail？",
        ),
      });
      expect(paragraphs(question)[0]).toBe(
        say(
          "Everyone in your company can then use this Sample Mail account in their chats.",
          "连接后，公司里的每个人都可以在自己的对话中使用此 Sample Mail 账号。",
        ),
      );
      expect(mock.start).not.toHaveBeenCalled();
      press(question, say("Continue to Sample Mail", "前往 Sample Mail"));
      await waitFor(() =>
        expect(mock.start.mock.calls[0]?.slice(0, 3)).toEqual([
          "sample-mail",
          "company",
          true,
        ]),
      );
    });

    it("says what a service does before its first connection, where only the company has it", async () => {
      const only = { personal: null, company: "sign-in" as const };
      const limited = { personal: false, company: true, shared_synth: false };
      const pay = withCompany("sample-pay", null, { limited });
      const crm = withCompany("sample-crm", null, { offered: only });
      const mail = withCompany("sample-mail", null);
      const panel = await list([pay, crm, mail]);
      const text = zh ? "zh" : "en";
      const asked = async (link: string, name: string) => {
        press(panel, link);
        const window = await screen.findByRole("dialog", { name });
        const lines = paragraphs(window);
        press(window, say("Cancel", "取消"));
        await waitFor(() => expect(window.isConnected).toBe(false));
        return lines;
      };
      const key = await asked(
        enterKey()[1]!,
        say(
          "Connect Sample Pay for the company with a key",
          "使用密钥为公司连接 Sample Pay",
        ),
      );
      expect(key[0]).toBe(pay.description![text]);
      expect(key).toContain(
        say(
          "The company's Sample Pay connection can use only part of what Sample Pay offers.",
          "公司的 Sample Pay 连接只能使用 Sample Pay 的部分功能。",
        ),
      );
      const signIn = (name: string) =>
        asked(
          say(`Connect for the company: ${name}`, `为公司连接：${name}`),
          say(`Connect ${name} for the company?`, `为公司连接 ${name}？`),
        );
      expect((await signIn("Sample CRM"))[0]).toBe(crm.description![text]);
      expect(await signIn("Sample Mail")).not.toContain(
        mail.description![text],
      );
    });

    it("keeps in Details all that is not on the row", async () => {
      const row = withCompany(
        "sample-mail",
        connection({ account_label: OFFICE, agent_count: 2 }),
        {
          note: { en: "Read-only at {service}.", zh: "在 {service} 中只读。" },
          limit_notes: undefined,
          limited: { personal: false, company: true, shared_synth: false },
        },
      );
      const { panel, window } = await open(row);
      const text = window.textContent;
      for (const sentence of [
        row.description![zh ? "zh" : "en"],
        say("Read-only at Sample Mail.", "在 Sample Mail 中只读。"),
        say(
          "The company's Sample Mail connection can use only part of what Sample Mail offers.",
          "公司的 Sample Mail 连接只能使用 Sample Mail 的部分功能。",
        ),
        say("Connected by you on Dec 3, 2026.", "你 于 2026年12月3日 连接。"),
        say(`Company account: ${OFFICE}`, `公司账号：${OFFICE}`),
        say("Switched on for 2 shared synths.", "已为 2 个共享 Synth 开启。"),
      ])
        expect(text).toContain(sentence);
      // What only a person's own connection says.
      expect(text).not.toContain(say("To let a synth use it", "要让 Synth"));
      press(window, say("Done", "完成"));
      await waitFor(() => expect(window.isConnected).toBe(false));
      expect(panel.isConnected).toBe(true);
      await waitFor(() =>
        expect(document.activeElement).toBe(
          within(panel).getByRole("button", { name: details()[1]! }),
        ),
      );
    });

    it.each<[string, ServiceView, string]>([
      [
        "broken",
        withCompany(
          "sample-mail",
          connection({
            state: "needs-reconnect",
            state_reason: "token-refused",
            account_label: OFFICE,
            agent_count: 2,
          }),
        ),
        say(
          "Sample Mail stopped accepting this connection.",
          "Sample Mail 不再接受此连接。",
        ),
      ],
      [
        "off",
        withCompany(
          "sample-mail",
          connection({
            state: "switched-off",
            account_label: OFFICE,
            agent_count: 2,
          }),
          { status: "off" },
        ),
        say(
          "Nothing uses this connection while Sample Mail is switched off. Switch Sample Mail on under Services to use it again.",
          "Sample Mail 关闭期间，不会使用此连接。在「服务」中重新开启 Sample Mail 后即可再次使用。",
        ),
      ],
      [
        "withdrawn",
        withdrawn("sample-mail", 1, {
          company: connection({
            state: "no-longer-offered",
            account_label: OFFICE,
            agent_count: 2,
          }),
        }),
        say(
          "sample-mail is not in this installation's list of services right now",
          "此安装的服务列表目前没有 sample-mail",
        ),
      ],
    ])("says in Details why it does not work: %s", async (kind, row, why) => {
      const { window } = await open(row);
      expect(window.textContent).toContain(why);
      expect(window.textContent).toContain(
        say("Switched on for 2 shared synths.", "已为 2 个共享 Synth 开启。"),
      );
      // What signing in again keeps is said only where one can.
      const again = say(
        "You will go to Sample Mail to sign in again. Everything that uses this connection keeps using it.",
        "你将前往 Sample Mail 重新登录。正在使用此连接的一切都会继续使用它。",
      );
      if (kind === "broken") expect(window.textContent).toContain(again);
      else expect(window.textContent).not.toContain(again);
      expect(window.textContent).toContain(
        say(`Company account: ${OFFICE}`, `公司账号：${OFFICE}`),
      );
      expect(window.textContent).toContain(
        say("Connected by you on Dec 3, 2026.", "你 于 2026年12月3日 连接。"),
      );
      expect(
        within(window).queryByRole("button", { name: say("Check", "检查") }),
      ).toBeNull();
      // The broken one is repaired from here; the others are only closed.
      expect(
        !!within(window).queryByRole("button", {
          name: say("Reconnect", "重新连接"),
        }),
      ).toBe(kind === "broken");
      expect(
        !!within(window).queryByRole("button", { name: say("Done", "完成") }),
      ).toBe(kind !== "broken");
      within(window).getByRole("button", {
        name: say("Disconnect", "断开连接"),
      });
    });

    it.each<[string, ServiceView, string]>([
      [
        "signing in",
        withCompany("sample-mail", broke),
        say("Connect Sample Mail for the company?", "为公司连接 Sample Mail？"),
      ],
      [
        "a key",
        withCompany(
          "sample-pay",
          byKey({ state: "needs-reconnect", state_reason: "key-refused" }),
        ),
        say(
          "Connect Sample Pay for the company with a key",
          "使用密钥为公司连接 Sample Pay",
        ),
      ],
    ])(
      "asks from Details what the row's Reconnect asks, for %s",
      async (_, row, name) => {
        const { window } = await open(row);
        const main = within(window).getByRole("button", {
          name: say("Reconnect", "重新连接"),
        });
        fireEvent.click(main);
        const question = await screen.findByRole("dialog", { name });
        expect(mock.start).not.toHaveBeenCalled();
        press(question, say("Cancel", "取消"));
        await waitFor(() => expect(question.isConnected).toBe(false));
        expect(window.isConnected).toBe(true);
        await waitFor(() => expect(document.activeElement).toBe(main));
      },
    );

    it("keeps Reconnect held where there is no address to come back to", async () => {
      const { window } = await open(withCompany("sample-mail", broke), {
        reason: "no-public-host",
      });
      expect(
        within(window).getByRole<HTMLButtonElement>("button", {
          name: say("Reconnect", "重新连接"),
        }).disabled,
      ).toBe(true);
    });

    it("checks from Details and says there what came of it", async () => {
      const { window } = await open(withCompany("sample-mail", connection()));
      mock.check.mockResolvedValueOnce({ state: "connected", problem: null });
      press(window, say("Check", "检查"));
      await within(window).findByText(say("It works.", "连接正常。"));
      mock.check.mockResolvedValueOnce({
        state: "connected",
        problem: "timeout",
      });
      press(window, say("Check", "检查"));
      await within(window).findByText(
        say(
          "It does not work right now: Sample Mail did not answer in time. Try again in a few minutes.",
          "目前无法使用：Sample Mail 未能及时响应。请几分钟后重试。",
        ),
      );
      expect(mock.check.mock.calls[0]?.slice(0, 2)).toEqual([
        "sample-mail",
        "company",
      ]);
    });

    const keyStays = (name: string) =>
      say(
        `The key itself goes on working at ${name}. If nothing else uses it, delete it in your company's ${name} account.`,
        `密钥本身在 ${name} 仍然有效。如果没有其他用途，请在贵公司的 ${name} 账号中将其删除。`,
      );
    const recordStays = (name: string) =>
      say(
        `${name} keeps a record that you allowed Workbench. To remove it there too, open your ${name} account's settings for connected apps and remove Workbench.`,
        `${name} 仍会记录你曾允许 Workbench 访问。如需一并移除，请在你的 ${name} 账号设置中找到已连接的应用，移除 Workbench。`,
      );
    it.each<[string, ServiceView, string]>([
      ["a key", withCompany("sample-pay", byKey()), keyStays("Sample Pay")],
      [
        "a key, though the service also cancels sign-ins",
        withCompany("sample-pay", byKey({ can_cancel_at_service: true })),
        keyStays("Sample Pay"),
      ],
      [
        "a key, with the service's own note",
        withCompany("sample-reach", byKey()),
        say(
          "Workbench forgets the token. To stop it working everywhere, delete the token in Sample Reach too.",
          adminService("sample-reach", 1)
            .disconnect_note!.company!.zh.replaceAll("{product}", "Workbench")
            .replaceAll("{service}", "Sample Reach"),
        ),
      ],
      [
        "a sign-in",
        withCompany("sample-mail", connection(), {
          disconnect_note: undefined,
        }),
        recordStays("Sample Mail"),
      ],
      // How it was connected decides, not how the service is offered now.
      [
        "a key, where the service now offers to sign in",
        withCompany("sample-mail", byKey(), { disconnect_note: undefined }),
        keyStays("Sample Mail"),
      ],
      [
        "a sign-in, where the service now takes a key",
        withCompany("sample-pay", connection()),
        recordStays("Sample Pay"),
      ],
    ])(
      "says what stays at the service after disconnecting %s",
      async (_, row, note) => {
        const { panel, window } = await open(row);
        press(window, say("Disconnect", "断开连接"));
        const question = await screen.findByRole("dialog", {
          name: say(`Disconnect ${row.name}?`, `断开 ${row.name}？`),
        });
        expect(paragraphs(question)).toEqual([
          say(
            `Workbench deletes the company's ${row.name} connection. Nobody's chats can use it any more.`,
            `Workbench 会删除公司的 ${row.name} 连接，任何人的对话都将无法再使用它。`,
          ),
          note,
        ]);
        mock.disconnect.mockImplementation(async () => {
          mock.load.mockResolvedValue(answer([{ ...row, company: null }]));
          return { revoked: null };
        });
        press(question, say("Disconnect", "断开连接"));
        const done = await within(panel).findByText(
          say(`${row.name} is disconnected.`, `${row.name} 已断开连接。`) +
            " " +
            note,
        );
        expect(done.closest('[role="status"]')).not.toBeNull();
        expect(screen.queryAllByRole("dialog")).toEqual([]);
        const again =
          row.offered.company === "key" ? enterKey(row.name)[1]! : connect[1]!;
        await waitFor(() =>
          expect(document.activeElement).toBe(
            within(panel).getByRole("button", { name: again }),
          ),
        );
      },
    );

    it.each<[number, string | null, string | null]>([
      [0, null, null],
      [
        1,
        say("Switched on for 1 shared synth.", "已为 1 个共享 Synth 开启。"),
        say(
          "1 shared synth loses it now.",
          "1 个共享 Synth 将立即失去此连接。",
        ),
      ],
      [
        2,
        say("Switched on for 2 shared synths.", "已为 2 个共享 Synth 开启。"),
        say(
          "2 shared synths lose it now.",
          "2 个共享 Synth 将立即失去此连接。",
        ),
      ],
    ])(
      "names %i shared synths in Details and before disconnecting",
      async (count, on, lose) => {
        const { window } = await open(
          withCompany("sample-mail", connection({ agent_count: count })),
        );
        const counted = () =>
          paragraphs(screen.getAllByRole("dialog").at(-1)!).filter(
            (text) => text.includes("Synth") || text.includes("synth"),
          );
        expect(counted().filter((text) => /\d/.test(text))).toEqual(
          on ? [on] : [],
        );
        press(window, say("Disconnect", "断开连接"));
        await screen.findByRole("dialog", {
          name: say("Disconnect Sample Mail?", "断开 Sample Mail？"),
        });
        expect(counted().filter((text) => /\d/.test(text))).toEqual(
          lose ? [lose] : [],
        );
      },
    );

    it("asks the service to cancel a sign-in, and says if that failed", async () => {
      const row = withCompany(
        "sample-mail",
        connection({ can_cancel_at_service: true, agent_count: 1 }),
      );
      const { panel, window } = await open(row);
      press(window, say("Disconnect", "断开连接"));
      const question = await screen.findByRole("dialog", {
        name: say("Disconnect Sample Mail?", "断开 Sample Mail？"),
      });
      expect(paragraphs(question).slice(1)).toEqual([
        say(
          "1 shared synth loses it now.",
          "1 个共享 Synth 将立即失去此连接。",
        ),
        say(
          "Workbench also asks Sample Mail to cancel the access you gave it.",
          "Workbench 还会请求 Sample Mail 取消你授予的访问权限。",
        ),
      ]);
      mock.disconnect.mockImplementation(async () => {
        mock.load.mockResolvedValue(answer([{ ...row, company: null }]));
        return { revoked: false };
      });
      press(question, say("Disconnect", "断开连接"));
      await within(panel).findByText(
        say("did not confirm that it cancelled", "未确认已取消访问权限"),
        { exact: false },
      );
    });

    const refusedKey = byKey({
      state: "needs-reconnect",
      state_reason: "key-refused",
    });
    it.each([
      ["was saved", null, enterKey()[1]!, false],
      ["was saved", null, enterKey()[1]!, true],
      [
        "took the place of a refused one",
        refusedKey,
        reconnect("Sample Pay")[1]!,
        false,
      ],
      [
        "took the place of a refused one",
        refusedKey,
        reconnect("Sample Pay")[1]!,
        true,
      ],
    ])(
      "tells in the open list that a key %s (case %#)",
      async (_, company, link, reload) => {
        const row = withCompany("sample-pay", company);
        let panel = await list([row]);
        if (reload) {
          // Loaded anew, the address alone shows the list again.
          cleanup();
          await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
          panel = await waitFor(listPage);
          await within(panel).findByRole("button", { name: link });
        }
        press(panel, link);
        const form = await screen.findByRole("dialog", {
          name: say(
            "Connect Sample Pay for the company with a key",
            "使用密钥为公司连接 Sample Pay",
          ),
        });
        fireEvent.change(form.querySelector("input")!, {
          target: { value: "test-only" },
        });
        mock.saveKey.mockImplementation(async () => {
          mock.load.mockResolvedValue(
            answer([withCompany("sample-pay", byKey())]),
          );
        });
        press(form, say("Save and check", "保存并检查"));
        const saved = await within(panel).findByText(
          say("Sample Pay is connected.", "Sample Pay 已连接。"),
        );
        expect(saved.closest('[role="status"]')).not.toBeNull();
        await waitFor(() =>
          expect(document.activeElement).toBe(
            within(panel).getByRole("button", {
              name: details("Sample Pay")[1]!,
            }),
          ),
        );
      },
    );
  });
}

async function openMail(row: ServiceView) {
  mock.load.mockResolvedValue(answer([row]));
  await mount(<ConnectionsSettingsPage title={pageTitle} />);
  const panel = await openList("Company connections");
  fireEvent.click(
    within(panel).getByRole("button", { name: "Details: Sample Mail" }),
  );
  const window = await screen.findByRole("dialog", { name: "Sample Mail" });
  fireEvent.click(within(window).getByRole("button", { name: "Disconnect" }));
  const question = await screen.findByRole("dialog", {
    name: "Disconnect Sample Mail?",
  });
  return { panel, window, question };
}

it("keeps the question open with a refusal in it", async () => {
  const { panel, window, question } = await openMail(
    withCompany("sample-mail", connection()),
  );
  mock.disconnect.mockRejectedValue(new Error("lost"));
  fireEvent.click(within(question).getByRole("button", { name: "Disconnect" }));
  expect((await within(question).findByRole("alert")).textContent).toBe(
    "That did not work, and nothing was changed. Try again.",
  );
  expect(window.isConnected).toBe(true);
  expect(within(panel).queryByRole("alert", { hidden: true })).toBeNull();
});

const refused = adminService("sample-mail", 0, { status: "being-set-up" });
it.each([
  [
    "is switched off",
    withCompany("sample-mail", connection({ state: "switched-off" }), {
      status: "off",
    }),
  ],
  [
    "cannot be connected before its set-up is changed",
    {
      ...refused,
      company: connection(),
      setup: { ...refused.setup!, state: "refused" as const },
    },
  ],
])(
  "puts the focus on the list's title where a disconnected service %s",
  async (_, row) => {
    const { panel, question } = await openMail(row);
    mock.disconnect.mockImplementation(async () => {
      mock.load.mockResolvedValue(answer([{ ...row, company: null }]));
      return { revoked: null };
    });
    fireEvent.click(
      within(question).getByRole("button", { name: "Disconnect" }),
    );
    await within(panel).findByText(/^Sample Mail is disconnected\./);
    await waitFor(() => expect(document.activeElement).toBe(pageTitle.current));
  },
);

it("closes the question where somebody else disconnected first, and says so in the list", async () => {
  const row = withCompany("sample-mail", connection());
  const { panel, question } = await openMail(row);
  mock.disconnect.mockImplementation(async () => {
    mock.load.mockResolvedValue(answer([{ ...row, company: null }]));
    throw new InstanceApiError(404, "", "not-connected");
  });
  fireEvent.click(within(question).getByRole("button", { name: "Disconnect" }));
  await within(panel).findByText(
    "There is no Sample Mail connection to change. The page now shows the current state.",
  );
  expect(screen.queryAllByRole("dialog")).toEqual([]);
  await waitFor(() =>
    expect(document.activeElement).toBe(
      within(panel).getByRole("button", {
        name: "Connect for the company: Sample Mail",
      }),
    ),
  );
});

it("says no failure where only the answer to a disconnect was lost", async () => {
  const row = withCompany("sample-mail", connection());
  const { panel, question } = await openMail(row);
  mock.disconnect.mockImplementation(async () => {
    mock.load.mockResolvedValue(answer([{ ...row, company: null }]));
    throw new Error("lost");
  });
  fireEvent.click(within(question).getByRole("button", { name: "Disconnect" }));
  await within(panel).findByText(
    "There is no Sample Mail connection to change. The page now shows the current state.",
  );
  expect(screen.queryByText(/nothing was changed/)).toBeNull();
  expect(screen.queryAllByRole("dialog")).toEqual([]);
});

it("closes the windows of a withdrawn service that has left the list", async () => {
  const { panel, question } = await openMail(
    withdrawn("sample-mail", 1, {
      name: "Sample Mail",
      company: connection({ state: "no-longer-offered" }),
    }),
  );
  mock.disconnect.mockImplementation(async () => {
    mock.load.mockResolvedValue(answer([]));
    throw new Error("lost");
  });
  fireEvent.click(within(question).getByRole("button", { name: "Disconnect" }));
  await within(panel).findByText(
    "There is no Sample Mail connection to change. The page now shows the current state.",
  );
  expect(screen.queryByText(/nothing was changed/)).toBeNull();
  expect(screen.queryAllByRole("dialog")).toEqual([]);
  await waitFor(() => expect(document.activeElement).toBe(pageTitle.current));
});

it("says that a key was saved where only the answer to it was lost", async () => {
  mock.load.mockResolvedValue(answer([withCompany("sample-pay", null)]));
  await mount(<ConnectionsSettingsPage title={pageTitle} />);
  const panel = await openList("Company connections");
  fireEvent.click(
    within(panel).getByRole("button", { name: "Enter key: Sample Pay" }),
  );
  const form = await screen.findByRole("dialog", { name: /with a key$/ });
  fireEvent.change(form.querySelector("input")!, {
    target: { value: "test-only" },
  });
  mock.saveKey.mockImplementation(async () => {
    mock.load.mockResolvedValue(answer([withCompany("sample-pay", byKey())]));
    throw new Error("lost");
  });
  fireEvent.click(within(form).getByRole("button", { name: "Save and check" }));
  await within(panel).findByText("Sample Pay is connected.");
  expect(screen.queryByText(/nothing was changed/)).toBeNull();
  expect(screen.queryAllByRole("dialog")).toEqual([]);
  expect(readRow(panel, "Sample Pay").state).toBe("Connected");
});

it.each<[string, "needs-reconnect" | "connected"]>([
  ["closes it all and says so where the key was saved", "connected"],
  ["keeps the refusal where the key was not saved", "needs-reconnect"],
])("after an unanswered new key from Details %s", async (_, state) => {
  const refused = byKey({
    state: "needs-reconnect",
    state_reason: "key-refused",
  });
  mock.load.mockResolvedValue(answer([withCompany("sample-pay", refused)]));
  await mount(<ConnectionsSettingsPage title={pageTitle} />);
  const panel = await openList("Company connections");
  fireEvent.click(
    within(panel).getByRole("button", { name: "Details: Sample Pay" }),
  );
  const details = await screen.findByRole("dialog", { name: "Sample Pay" });
  fireEvent.click(within(details).getByRole("button", { name: "Reconnect" }));
  const form = await screen.findByRole("dialog", { name: /with a key$/ });
  fireEvent.change(form.querySelector("input")!, {
    target: { value: "test-only" },
  });
  mock.saveKey.mockImplementation(async () => {
    if (state === "connected")
      mock.load.mockResolvedValue(answer([withCompany("sample-pay", byKey())]));
    throw new Error("lost");
  });
  const reads = mock.load.mock.calls.length;
  fireEvent.click(within(form).getByRole("button", { name: "Save and check" }));
  if (state === "connected") {
    await within(panel).findByText("Sample Pay is connected.");
    await waitFor(() => expect(screen.queryAllByRole("dialog")).toEqual([]));
    expect(screen.queryByText(/nothing was changed/)).toBeNull();
  } else {
    await within(form).findByRole("alert");
    await waitFor(() =>
      expect(mock.load.mock.calls.length).toBeGreaterThan(reads),
    );
    // The list has been read again, and the refusal still holds.
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(form.isConnected).toBe(true);
    within(form).getByRole("alert");
    expect(screen.queryByText("Sample Pay is connected.")).toBeNull();
  }
});

describe.each<[string, () => Promise<never>]>([
  ["fails", () => Promise.reject(new Error("lost"))],
  ["never ends", () => new Promise(() => undefined)],
])("when the list cannot be read again after an act: it %s", (_, again) => {
  const answered =
    <T,>(value: T) =>
    async () => {
      mock.load.mockImplementation(again);
      return value;
    };

  it("shows a disconnected service, and says what happened", async () => {
    const { panel, question } = await openMail(
      withCompany("sample-mail", connection()),
    );
    mock.disconnect.mockImplementation(answered({ revoked: true }));
    fireEvent.click(
      within(question).getByRole("button", { name: "Disconnect" }),
    );
    await within(panel).findByText("Sample Mail is disconnected.");
    expect(screen.queryAllByRole("dialog")).toEqual([]);
    const link = within(panel).getByRole("button", {
      name: "Connect for the company: Sample Mail",
    });
    await waitFor(() => expect(document.activeElement).toBe(link));
    expect(readRow(panel, "Sample Mail").state).toBe("Not connected");
  });

  it("shows that a person's own connection is gone", async () => {
    mock.load.mockResolvedValue(
      answer([adminService("sample-mail", 1, { personal: connection() })]),
    );
    await mount(<ConnectionsSettingsPage title={pageTitle} />);
    fireEvent.click(await screen.findByRole("button", { name: "Sample Mail" }));
    const window = await screen.findByRole("dialog", { name: "Sample Mail" });
    fireEvent.click(within(window).getByRole("button", { name: "Disconnect" }));
    const question = await screen.findByRole("dialog", {
      name: "Disconnect Sample Mail?",
    });
    mock.disconnect.mockImplementation(answered({ revoked: true }));
    fireEvent.click(
      within(question).getByRole("button", { name: "Disconnect" }),
    );
    await screen.findByText("Sample Mail is disconnected.");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    within(screen.getByRole("region", { name: "Add a connection" })).getByRole(
      "button",
      { name: "Sample Mail" },
    );
  });

  it("shows a connected service after its key was saved", async () => {
    mock.load.mockResolvedValue(answer([withCompany("sample-pay", null)]));
    await mount(<ConnectionsSettingsPage title={pageTitle} />);
    const panel = await openList("Company connections");
    fireEvent.click(
      within(panel).getByRole("button", { name: "Enter key: Sample Pay" }),
    );
    const form = await screen.findByRole("dialog", { name: /with a key$/ });
    fireEvent.change(form.querySelector("input")!, {
      target: { value: "test-only" },
    });
    mock.saveKey.mockImplementation(answered(byKey()));
    fireEvent.click(
      within(form).getByRole("button", { name: "Save and check" }),
    );
    await within(panel).findByText("Sample Pay is connected.");
    expect(readRow(panel, "Sample Pay")).toMatchObject({
      state: "Connected",
      links: [["Details", "Details: Sample Pay"]],
    });
  });

  it("shows a connection that a check found broken", async () => {
    mock.load.mockResolvedValue(
      answer([withCompany("sample-mail", connection())]),
    );
    await mount(<ConnectionsSettingsPage title={pageTitle} />);
    const panel = await openList("Company connections");
    fireEvent.click(
      within(panel).getByRole("button", { name: "Details: Sample Mail" }),
    );
    const window = await screen.findByRole("dialog", { name: "Sample Mail" });
    mock.check.mockImplementation(
      answered({ state: "needs-reconnect", problem: null }),
    );
    fireEvent.click(within(window).getByRole("button", { name: "Check" }));
    await within(window).findByText(/stopped accepting this connection/);
    expect(readRow(panel, "Sample Mail").state).toBe("Needs reconnecting");
  });

  it("asks for a new key where a check found the key refused", async () => {
    mock.load.mockResolvedValue(answer([withCompany("sample-pay", byKey())]));
    await mount(<ConnectionsSettingsPage title={pageTitle} />);
    const panel = await openList("Company connections");
    fireEvent.click(
      within(panel).getByRole("button", { name: "Details: Sample Pay" }),
    );
    const window = await screen.findByRole("dialog", { name: "Sample Pay" });
    mock.check.mockImplementation(
      answered({ state: "needs-reconnect", problem: null }),
    );
    fireEvent.click(within(window).getByRole("button", { name: "Check" }));
    const sentence =
      "Sample Pay no longer accepts the key. Press Reconnect and enter a new one.";
    await within(window).findByText(sentence);
    expect(readRow(panel, "Sample Pay").under).toEqual([sentence]);
  });

  it("lets go of the question after a refused sign-in", async () => {
    mock.load.mockResolvedValue(answer([withCompany("sample-mail", null)]));
    await mount(<ConnectionsSettingsPage title={pageTitle} />);
    const panel = await openList("Company connections");
    fireEvent.click(
      within(panel).getByRole("button", {
        name: "Connect for the company: Sample Mail",
      }),
    );
    const question = await screen.findByRole("dialog", {
      name: "Connect Sample Mail for the company?",
    });
    mock.start.mockImplementation(async () => {
      mock.load.mockImplementation(again);
      throw new InstanceApiError(500, "");
    });
    fireEvent.click(
      within(question).getByRole("button", { name: "Continue to Sample Mail" }),
    );
    await within(question).findByRole("alert");
    const cancel = within(question).getByRole<HTMLButtonElement>("button", {
      name: "Cancel",
    });
    expect(cancel.disabled).toBe(false);
    fireEvent.click(cancel);
    await waitFor(() => expect(question.isConnected).toBe(false));
    expect(screen.queryAllByRole("dialog")).toEqual([]);
  });
});

it.each([
  ["list", false],
  ["list and Details", true],
])("closes the %s once the reader is no administrator", async (_, inside) => {
  mock.load.mockResolvedValue(
    answer([withCompany("sample-mail", connection())]),
  );
  const client = await mount(<ConnectionsSettingsPage title={pageTitle} />);
  const panel = await openList("Company connections");
  if (inside) {
    fireEvent.click(
      within(panel).getByRole("button", { name: "Details: Sample Mail" }),
    );
    await screen.findByRole("dialog", { name: "Sample Mail" });
  }
  mock.load.mockResolvedValue(
    answer(
      [memberService("sample-mail", { company: { state: "connected" } })],
      { administrator: false },
    ),
  );
  await act(() => client.invalidateQueries());
  await waitFor(() => expect(panel.isConnected).toBe(false));
  await screen.findByText("Working");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("drops a list's notice at the next act, and when the list is closed", async () => {
  const { panel, window, question } = await openMail(
    withCompany("sample-mail", connection()),
  );
  mock.disconnect.mockResolvedValue({ revoked: true });
  fireEvent.click(within(question).getByRole("button", { name: "Disconnect" }));
  await within(panel).findByText("Sample Mail is disconnected.");
  await waitFor(() => expect(window.isConnected).toBe(false));
  const details = { name: "Details: Sample Mail" };
  fireEvent.click(within(panel).getByRole("button", details));
  const again = await screen.findByRole("dialog", { name: "Sample Mail" });
  expect(screen.queryByText("Sample Mail is disconnected.")).toBeNull();
  fireEvent.click(within(again).getByRole("button", { name: "Disconnect" }));
  const asked = await screen.findByRole("dialog", {
    name: "Disconnect Sample Mail?",
  });
  fireEvent.click(within(asked).getByRole("button", { name: "Disconnect" }));
  await within(panel).findByText("Sample Mail is disconnected.");
  await waitFor(() => expect(again.isConnected).toBe(false));
  await leaveList();
  await waitFor(() => expect(panel.isConnected).toBe(false));
  expect(screen.queryByText("Sample Mail is disconnected.")).toBeNull();
  const reopened = await openList("Company connections");
  expect(
    within(reopened).queryByText("Sample Mail is disconnected."),
  ).toBeNull();
});

it("shows a refused key in the key's window", async () => {
  mock.load.mockResolvedValue(answer([withCompany("sample-pay", null)]));
  await mount(<ConnectionsSettingsPage title={pageTitle} />);
  const panel = await openList("Company connections");
  fireEvent.click(
    within(panel).getByRole("button", { name: "Enter key: Sample Pay" }),
  );
  const form = await screen.findByRole("dialog", {
    name: "Connect Sample Pay for the company with a key",
  });
  fireEvent.change(form.querySelector("input")!, {
    target: { value: "test-only" },
  });
  mock.saveKey.mockRejectedValue(
    new InstanceApiError(502, "", "service-refused"),
  );
  fireEvent.click(within(form).getByRole("button", { name: "Save and check" }));
  await within(form).findByRole("alert");
  expect(within(panel).queryByRole("alert", { hidden: true })).toBeNull();
});

describe("which account a person's own connection has", () => {
  it.each<[string, boolean, Partial<Connection>, string]>([
    ["told", false, { account_label: OFFICE }, OFFICE],
    ["told", true, { account_label: OFFICE }, OFFICE],
    ["not told", false, {}, "Connected since Dec 3, 2026"],
    ["not told", true, {}, "自 2026年12月3日 起已连接"],
    [
      "told, to reconnect",
      false,
      {
        account_label: OFFICE,
        state: "needs-reconnect",
        state_reason: "token-refused",
      },
      "Needs reconnecting",
    ],
    [
      "told, switched off",
      false,
      { account_label: OFFICE, state: "switched-off" },
      "Switched off by an administrator",
    ],
  ])("%s, Chinese %s", async (_, zh, changes, line) => {
    mock.load.mockResolvedValue(
      answer([
        adminService("sample-mail", 1, { personal: connection(changes) }),
      ]),
    );
    await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
    const row = await screen.findByRole("button", { name: "Sample Mail" });
    expect(row.textContent).toBe("Sample Mail" + line);
    fireEvent.click(row);
    const window = await screen.findByRole("dialog", { name: "Sample Mail" });
    if (changes.account_label && !changes.state)
      expect(window.textContent).toContain(
        zh
          ? `自 2026年12月3日 起以 ${OFFICE} 连接`
          : `Connected as ${OFFICE} since Dec 3, 2026`,
      );
    else expect(window.textContent).toContain(line);
  });
});

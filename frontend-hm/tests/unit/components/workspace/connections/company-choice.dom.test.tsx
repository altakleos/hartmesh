import {
  afterAll,
  afterEach,
  beforeEach,
  describe,
  expect,
  it,
  rs,
} from "@rstest/core";
import {
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "default", system_role: "admin" } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({
    providerName: "Example",
    providerLabel: "Example",
    supportURL: null,
  }),
}));
rs.mock("next/navigation", () => ({ useRouter: () => ({ push: rs.fn() }) }));
rs.mock("@/core/people/hooks", () => ({ usePeople: () => new Map() }));
rs.mock("@/components/workspace/settings/tool-settings-page", () => ({
  ToolSettingsPage: () => null,
}));

import { ReconnectCards } from "@/components/workspace/connections/reconnect-cards";
import { ConnectionsSettingsPage } from "@/components/workspace/connections/settings-page";
import type { Connection, ServiceView } from "@/core/connections/types";

import {
  adminService,
  answer,
  connection,
} from "../../../../fixtures/connection-rows";
import { choiceWords } from "../../../../fixtures/service-choice";

import { mount, openList, pageTitle, readRow } from "./support";

let rows: ServiceView[];
let refuse: Response | undefined;
// What leaves the browser is looked at, not what the page meant to send.
const sent = rs.spyOn(globalThis, "fetch");
afterAll(() => sent.mockRestore());
const reply = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status });
const writes = () =>
  sent.mock.calls
    .filter(([, init]) => init?.method)
    .map(([path, init]) => {
      expect(new Headers(init!.headers).get("content-type")).toBe(
        "application/json",
      );
      return [
        init!.method,
        (path as string).split("/api/connections")[1],
        JSON.parse(init!.body as string) as unknown,
      ];
    });
beforeEach(() => {
  refuse = undefined;
  sent.mockReset().mockImplementation(async (path, init) => {
    if (!init?.method) return reply(200, answer(rows));
    if (refuse) return refuse;
    // The browser would leave for the service now.
    if ((path as string).endsWith("/sign-in")) return new Promise(() => null);
    const at = new URL(path as string, "http://here");
    const key = at.pathname.endsWith("/key");
    const choice = key
      ? at.searchParams.get("choice")
      : (JSON.parse(init.body as string) as { choice: string }).choice;
    rows = rows.map((row) => ({
      ...row,
      company: {
        ...connection({ method: key ? "key" : "sign-in" }),
        ...row.company,
        state: "connected",
        choice: choice ?? (row.company as Connection).choice,
      } as Connection,
    }));
    return reply(200, rows[0]!.company);
  });
});
afterEach(cleanup);

const mail = (
  company: Partial<Connection> | null,
  changes: Partial<ServiceView> = {},
) =>
  adminService("sample-mail", company ? 1 : 0, {
    company: company && connection(company),
    choices: choiceWords,
    approvals_address: null,
    ...changes,
  });
const pay = (company: Partial<Connection> | null) =>
  adminService("sample-pay", company ? 1 : 0, {
    company: company && connection({ method: "key", ...company }),
    choices: choiceWords,
  });
const broken = {
  state: "needs-reconnect",
  state_reason: "token-refused",
  choice: "with",
} as const;

for (const zh of [false, true]) {
  const say = <T,>(en: T, cn: T) => (zh ? cn : en);
  const LOOK = say("Look only", "只看");
  const ORDER = say("May also order", "也可以下单");
  const CHANGE = say("Change what it may do", "更改它可以做什么");
  const SAVE = say("Save", "保存");
  const press = (window: HTMLElement, name: string) =>
    fireEvent.click(within(window).getByRole("button", { name }));
  const radio = (window: HTMLElement, name: string) =>
    within(window).getByRole<HTMLInputElement>("radio", { name });
  const said = (window: HTMLElement) =>
    [...window.querySelectorAll("p")].map((part) => part.textContent);

  async function list(...services: ServiceView[]) {
    rows = services;
    await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
    return openList(say("Company connections", "公司连接"));
  }
  /** Presses a link of the only row, and returns the window it opens. */
  async function open(service: ServiceView, link: RegExp) {
    const panel = await list(service);
    fireEvent.click(within(panel).getByRole("button", { name: link }));
    return screen.findByRole("dialog");
  }
  async function change(company: Partial<Connection>) {
    const details = await open(mail(company), say(/Details/, /详情/));
    press(details, CHANGE);
    return screen.findByRole("dialog", {
      name: say("Sample Mail for the company", "公司的 Sample Mail"),
    });
  }
  describe(`what the company's account may be used for, Chinese ${zh}`, () => {
    it("marks a row with what was chosen, and only where its service has words", async () => {
      const panel = await list(
        mail({ choice: "with" }),
        { ...pay({ choice: "without" }) },
        adminService("sample-notes", 1, {
          company: connection({ choice: "with" }),
          choices: null,
        }),
        adminService("sample-calendar", 1, { company: connection() }),
      );
      expect(readRow(panel, "Sample Mail").mark).toBe(ORDER);
      expect(readRow(panel, "Sample Pay").mark).toBe(LOOK);
      expect(readRow(panel, "Sample Notes").mark).toBe("");
      expect(readRow(panel, "Sample Calendar").mark).toBe("");
    });

    it("asks before signing in, and takes the answer along", async () => {
      const window = await open(mail(null), say(/^Connect/, /^为公司连接/));
      const text = window.textContent;
      const parts = [
        say("Everyone in your company", "公司里的每个人"),
        say("Every synth whose owner", "所有者为其开启"),
        say("What may they do with it?", "对话和 Synth 可以用它做什么？"),
        LOOK,
        ORDER,
        say(
          "Sample Mail asks for everything at once. With “Look only”, Workbench gives no chat, synth or task a way to do more with this account. You can change it later.",
          "Sample Mail 会一次请求全部权限。选择“只看”后，Workbench 不会让任何对话、Synth 或任务用此账号执行更多操作。你可以稍后更改。",
        ),
        say("Sign in with an account", "请使用属于公司的账号"),
      ];
      const places = parts.map((part) => text.indexOf(part));
      expect(places).not.toContain(-1);
      expect(places).toEqual([...places].sort((a, b) => a - b));
      expect(radio(window, LOOK).checked).toBe(true);
      expect(document.activeElement).toBe(within(window).getByRole("heading"));

      fireEvent.click(radio(window, ORDER));
      press(window, say("Continue to Sample Mail", "前往 Sample Mail"));
      await waitFor(() => expect(writes()).toHaveLength(1));
      expect(writes()[0]).toMatchObject([
        "POST",
        "/sample-mail/sign-in",
        { scope: "company", choice: "with" },
      ]);
    });

    it.each([
      ["has nothing to choose", null],
      ["is not asked about yet", undefined],
    ])("signs in as before where a service %s", async (_, choices) => {
      const window = await open(
        mail(null, { choices }),
        say(/^Connect/, /^为公司连接/),
      );
      expect(within(window).queryAllByRole("radio")).toHaveLength(0);
      press(window, say("Continue to Sample Mail", "前往 Sample Mail"));
      await waitFor(() => expect(writes()).toHaveLength(1));
      expect(writes()[0]![2]).not.toHaveProperty("choice");
    });

    it("asks in the window for a key, too, and says afterwards what was set", async () => {
      const window = await open(pay(null), say(/^Enter key/, /^输入密钥/));
      expect(window.textContent).toContain(
        say("Everyone in your company", "公司里的每个人"),
      );
      expect(radio(window, LOOK).checked).toBe(true);
      for (const field of window.querySelectorAll<HTMLInputElement>(
        "input:not([type=radio])",
      ))
        fireEvent.change(field, { target: { value: "invented" } });
      press(window, say("Save and check", "保存并检查"));
      expect(
        await screen.findByText(
          say(
            "Sample Pay is connected. It is set to “Look only”.",
            "Sample Pay 已连接。它设置为“只看”。",
          ),
        ),
      ).toBeDefined();
      expect(writes()[0]!.slice(0, 2)).toEqual([
        "PUT",
        "/sample-pay/key?choice=without",
      ]);
      expect(writes()[0]![2]).not.toHaveProperty("choice");
    });

    const stays = say(
      "It stays set to “May also order”.",
      "它仍然设置为“也可以下单”。",
    );
    it("does not ask again when somebody reconnects, and says what stays", async () => {
      const window = await open(mail(broken), say(/^Reconnect/, /^重新连接/));
      expect(within(window).queryAllByRole("radio")).toHaveLength(0);
      expect(said(window)).toContain(stays);
      press(window, say("Continue to Sample Mail", "前往 Sample Mail"));
      await waitFor(() => expect(writes()).toHaveLength(1));
      expect(writes()[0]![2]).not.toHaveProperty("choice");
    });

    it("does not ask again with a new key", async () => {
      const key = await open(
        pay({ ...broken, state_reason: "key-refused" }),
        say(/^Reconnect/, /^重新连接/),
      );
      expect(within(key).queryAllByRole("radio")).toHaveLength(0);
      expect(said(key)).toContain(stays);
    });

    it("does not ask again from a card in a conversation", async () => {
      rows = [mail(broken)];
      await mount(
        <ReconnectCards
          cards={[
            {
              kind: "reconnect",
              service_id: "sample-mail",
              service_name: "Sample Mail",
              scope: "company",
              owner_user_id: null,
            },
          ]}
        />,
        zh,
      );
      fireEvent.click(
        await screen.findByRole("button", {
          name: say("Reconnect", "重新连接"),
        }),
      );
      const card = await screen.findByRole("dialog");
      expect(within(card).queryAllByRole("radio")).toHaveLength(0);
      expect(said(card)).toContain(stays);
    });

    it.each([
      ["with", undefined, false],
      ["with", 0, false],
      [
        "with",
        1,
        say(
          "1 shared synth can do more today and then no longer can.",
          "目前有 1 个共享 Synth 可以执行更多操作，之后将不能。",
        ),
      ],
      [
        "with",
        3,
        say(
          "3 shared synths can do more today and then no longer can.",
          "目前有 3 个共享 Synth 可以执行更多操作，之后将不能。",
        ),
      ],
      ["without", 3, false],
    ] as const)(
      "says what a change means, from %s with %s that lose something",
      async (choice, losing, lost) => {
        const window = await change({ choice, losing });
        expect(radio(window, choice === "with" ? ORDER : LOOK).checked).toBe(
          true,
        );
        fireEvent.click(radio(window, ORDER));
        expect(said(window)).toEqual([
          say(
            "Everyone's chats can then do this, and so can synths whose owner chose it. It counts from the next message on.",
            "之后，所有人的对话都可以这样做，所有者选择了此项的 Synth 也可以。从下一条消息开始生效。",
          ),
        ]);
        fireEvent.click(radio(window, LOOK));
        expect(said(window)).toEqual([
          [
            say(
              "It counts at once, for everything that uses this account, private synths too.",
              "立即生效，适用于使用此账号的一切操作，包括私有 Synth。",
            ),
            lost,
          ]
            .filter(Boolean)
            .join(say(" ", "")),
        ]);
      },
    );

    it("saves a change from Details, and shows it there", async () => {
      const window = await change({ choice: "with" });
      fireEvent.click(radio(window, LOOK));
      press(window, SAVE);
      await waitFor(() => expect(window.isConnected).toBe(false));
      expect(writes()).toEqual([
        ["PUT", "/sample-mail/choice", { choice: "without" }],
      ]);
      const details = screen.getByRole("dialog");
      await waitFor(() =>
        expect(details.textContent).toContain(
          say("What it may do: Look only", "它可以做什么：只看"),
        ),
      );
      expect(document.activeElement).toBe(
        within(details).getByRole("button", { name: CHANGE }),
      );
    });

    it.each([
      [
        "no-choice",
        say(
          "There is nothing to choose for Sample Mail right now.",
          "Sample Mail 目前没有可选择的设置。",
        ),
      ],
      [
        "not-administrator",
        say("Only an administrator can do this.", "只有管理员可以执行此操作。"),
      ],
    ])("stays open after a refusal: %s", async (reason, text) => {
      refuse = reply(409, { detail: "private diagnostic", reason });
      const window = await change({ choice: "with" });
      fireEvent.click(radio(window, LOOK));
      press(window, SAVE);
      expect((await within(window).findByRole("alert")).textContent).toBe(text);
    });

    it("shows what another administrator chose meanwhile, and writes nothing over it", async () => {
      const window = await change({ choice: "without" });
      fireEvent.click(radio(window, ORDER));
      fireEvent.click(radio(window, LOOK));
      rows = [mail({ choice: "with" })];
      press(window, SAVE);
      expect((await within(window).findByRole("alert")).textContent).toBe(
        say(
          "This was changed in the meantime. You now see the current choice.",
          "此设置在此期间已更改。现在显示的是当前选择。",
        ),
      );
      expect(radio(window, ORDER).checked).toBe(true);
      expect(writes()).toEqual([]);
    });

    it("writes nothing where nothing was picked, whoever chose otherwise meanwhile", async () => {
      const window = await change({ choice: "with" });
      rows = [mail({ choice: "without" })];
      press(window, SAVE);
      await waitFor(() => expect(window.isConnected).toBe(false));
      expect(writes()).toEqual([]);
    });
  });
}

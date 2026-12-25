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
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const account = rs.hoisted(() => ({ role: "user" }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "owner-1",
      system_role: account.role,
      permissions: ["agents:read", "agents:write"],
    },
  }),
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: (id: string) => (id ? "Toni" : null),
}));
rs.mock("@/core/people/hooks", () => ({ usePeople: () => new Map() }));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({
    providerName: "Example",
    providerLabel: "Example",
    supportURL: null,
  }),
}));

import {
  ConnectionsReadOnly,
  OwnerConnections,
} from "@/components/workspace/instances/instance-connections";
import type { ManagedConnection } from "@/core/agent-instances/connections";

import { choiceWords } from "../../../../fixtures/service-choice";
import { synthView } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const GIVEN = {
  given: true,
  given_by: "owner-1",
  given_at: "2026-12-03T10:00:00Z",
};
const shop = (change: Partial<ManagedConnection> = {}): ManagedConnection => ({
  id: "shop",
  name: "sample-shop",
  host: "shop.example",
  service_name: "Sample Shop",
  service_id: "sample-shop",
  description: "Orders.",
  service_description: { en: "Look at orders.", zh: "查看订单。" },
  given: false,
  given_at: null,
  given_by: null,
  can_give: true,
  reason: null,
  choice: null,
  company_choice: "with",
  choices: choiceWords,
  ...change,
});

let rows: unknown[];
let refuse: Response | undefined;
// What leaves the browser is looked at, not what the page meant to send.
const sent = rs.spyOn(globalThis, "fetch");
afterAll(() => sent.mockRestore());
const reply = (status: number, body: unknown = null) =>
  new Response(body === null ? null : JSON.stringify(body), { status });
const writes = () =>
  sent.mock.calls
    .filter(([, init]) => init?.method)
    .map(([path, init]) => [
      init!.method,
      (path as string).split("/connections")[1],
      init!.body &&
      new Headers(init!.headers).get("content-type") === "application/json"
        ? (JSON.parse(init!.body as string) as unknown)
        : init!.body,
    ]);
beforeEach(() => {
  account.role = "user";
  refuse = undefined;
  rows = [shop()];
  sent.mockReset().mockImplementation(async (_, init) => {
    if (!init?.method) return reply(200, { connections: rows });
    if (refuse) return refuse;
    const { choice } = JSON.parse((init.body as string) ?? "{}") as {
      choice?: "with" | "without";
    };
    rows = (rows as ManagedConnection[]).map((row) => ({
      ...row,
      ...GIVEN,
      choice: choice ?? row.choice,
    }));
    return reply(204);
  });
});
afterEach(cleanSynth);

for (const locale of ["en-US", "zh-CN"] as const) {
  const say = <T,>(en: T, cn: T) => (locale === "zh-CN" ? cn : en);
  const LOOK = say("Look only", "只看");
  const ORDER = say("May also order", "也可以下单");
  const CHANGE = say(
    "Change what it may do: Sample Shop",
    "更改它可以做什么：Sample Shop",
  );
  // The first Chinese screen suspends while its words are loaded.
  const show = () =>
    act(async () => {
      renderSynth(<OwnerConnections instance={synthView()} />, locale);
    });
  const row = async () =>
    (await screen.findByText("Sample Shop", { selector: "li bdi" })).closest(
      "li",
    )!;
  const mark = async () =>
    (await row()).querySelector("bdi")!.nextElementSibling?.textContent;
  const radio = (window: HTMLElement, name: string) =>
    within(window).getByRole<HTMLInputElement>("radio", { name });
  const press = (window: HTMLElement, name: string) =>
    fireEvent.click(within(window).getByRole("button", { name }));
  const SAVE = say("Save", "保存");
  async function change() {
    fireEvent.click(await screen.findByRole("button", { name: CHANGE }));
    return screen.findByRole("dialog", {
      name: say("Sample Shop for Nova", "Nova 使用的 Sample Shop"),
    });
  }

  describe(`what a synth may do with the company's account, ${locale}`, () => {
    it.each([
      ["with", "with", ORDER],
      ["with", "without", LOOK],
      ["without", "with", LOOK],
      ["without", "without", LOOK],
      ["with", null, undefined],
      [null, "with", undefined],
    ] as const)(
      "marks the row with what holds: %s and the company's %s",
      async (choice, company_choice, holds) => {
        rows = [shop({ ...GIVEN, choice, company_choice })];
        await show();
        expect(await mark()).toBe(holds);
        const links = within(await row()).getAllByRole("button");
        expect(links.map((link) => link.textContent)).toEqual([
          say("Details", "详情"),
          say("Change what it may do", "更改它可以做什么"),
        ]);
      },
    );

    it("has neither mark nor link while it is off, or where there is nothing to choose", async () => {
      for (const off of [
        shop(),
        shop({ ...GIVEN, choice: "with", choices: null }),
        shop({ ...GIVEN, choice: undefined, choices: undefined }),
      ]) {
        rows = [off];
        await show();
        expect(await mark()).toBeUndefined();
        expect(screen.queryByRole("button", { name: CHANGE })).toBeNull();
        cleanSynth();
      }
    });

    it("asks before switching on, and takes the answer along", async () => {
      await show();
      fireEvent.click(await screen.findByRole("switch"));
      const window = await screen.findByRole("dialog");
      const text = window.textContent;
      const places = [
        say("Look at orders.", "查看订单。"),
        say("What may Nova do with it?", "Nova 可以用它做什么？"),
        LOOK,
        ORDER,
      ].map((part) => text.indexOf(part));
      expect(places).not.toContain(-1);
      expect(places).toEqual([...places].sort((a, b) => a - b));
      expect(radio(window, LOOK).checked).toBe(true);
      fireEvent.click(radio(window, ORDER));
      press(window, say("Switch on", "开启"));
      await waitFor(() =>
        expect(writes()).toEqual([["PUT", "/shop", { choice: "with" }]]),
      );
      await waitFor(async () => expect(await mark()).toBe(ORDER));
    });

    it("forgets what was picked and cancelled", async () => {
      await show();
      const control = await screen.findByRole("switch");
      fireEvent.click(control);
      let window = await screen.findByRole("dialog");
      fireEvent.click(radio(window, ORDER));
      press(window, say("Cancel", "取消"));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      fireEvent.click(control);
      window = await screen.findByRole("dialog");
      expect(radio(window, LOOK).checked).toBe(true);
      expect(writes()).toEqual([]);
    });

    it("switches on as before where there is nothing to choose", async () => {
      rows = [shop({ choices: null, company_choice: null })];
      await show();
      fireEvent.click(await screen.findByRole("switch"));
      const window = await screen.findByRole("dialog");
      expect(within(window).queryAllByRole("radio")).toHaveLength(0);
      press(window, say("Switch on", "开启"));
      await waitFor(() =>
        expect(writes()).toEqual([["PUT", "/shop", undefined]]),
      );
    });

    it("writes nothing where nothing was picked, whatever was chosen meanwhile", async () => {
      rows = [shop({ ...GIVEN, choice: "with" })];
      await show();
      const window = await change();
      rows = [shop({ ...GIVEN, choice: "without" })];
      press(window, SAVE);
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(writes()).toEqual([]);
    });

    it("saves a change, and says from when it counts", async () => {
      rows = [shop({ ...GIVEN, choice: "with" })];
      await show();
      const window = await change();
      expect(window.textContent).toContain(
        say("It counts from the next message on.", "从下一条消息开始生效。"),
      );
      fireEvent.click(radio(window, LOOK));
      expect(window.textContent).toContain(
        say("It counts at once.", "立即生效。"),
      );
      press(window, SAVE);
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(writes()).toEqual([
        ["PUT", "/shop/choice", { choice: "without" }],
      ]);
      await waitFor(async () => expect(await mark()).toBe(LOOK));
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: CHANGE }),
      );
    });

    const limits = [
      [
        "admin",
        say(
          "Not with the company's account. You can change that under Company connections.",
          "公司的账号不允许此操作。你可以在“公司连接”中更改。",
        ),
      ],
      [
        "user",
        say(
          "Not with the company's account. An administrator can change that.",
          "公司的账号不允许此操作。管理员可以更改。",
        ),
      ],
    ];
    it.each(limits as [string, string][])(
      "shows what the company does not allow, and who can change it: %s",
      async (role, text) => {
        account.role = role;
        rows = [shop({ ...GIVEN, choice: "with", company_choice: "without" })];
        await show();
        const window = await change();
        expect(radio(window, LOOK).checked).toBe(true);
        expect(radio(window, ORDER).disabled).toBe(true);
        expect(window.textContent).toContain(text);
        expect(
          within(window)
            .getAllByRole("button")
            .map((button) => button.textContent),
        ).toEqual([say("Done", "完成")]);
        press(window, say("Done", "完成"));
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
        expect(writes()).toEqual([]);
        cleanSynth();

        rows = [shop({ company_choice: "without" })];
        await show();
        fireEvent.click(await screen.findByRole("switch"));
        const question = await screen.findByRole("dialog");
        expect(radio(question, ORDER).disabled).toBe(true);
        expect(question.textContent).toContain(text);
      },
    );

    it.each([
      [
        "not-switched-on",
        say(
          "Sample Shop is switched off for Nova. Switch it on first.",
          "Sample Shop 已对 Nova 关闭。请先将其开启。",
        ),
      ],
      [
        "no-choice",
        say(
          "There is nothing to choose for Sample Shop right now.",
          "Sample Shop 目前没有可选择的设置。",
        ),
      ],
      ["company-choice", limits[1]![1]],
      [
        "removed",
        say(
          "There is no Sample Shop connection to change. The page now shows the current state.",
          "没有可更改的 Sample Shop 连接。页面已显示当前状态。",
        ),
      ],
    ])("says why a choice was refused: %s", async (reason, text) => {
      refuse = reply(409, { detail: "private diagnostic", reason });
      rows = [shop({ ...GIVEN, choice: "without" })];
      await show();
      const window = await change();
      fireEvent.click(radio(window, ORDER));
      press(window, SAVE);
      expect((await within(window).findByRole("alert")).textContent).toBe(text);
    });

    it.each([
      ["the button", () => within(document.body).getByText(SAVE)],
      ["the choice", () => screen.getByRole("radio", { name: ORDER })],
    ])(
      "says once what the company stopped allowing while it was being saved from %s",
      async (_, from) => {
        rows = [shop({ ...GIVEN, choice: "without" })];
        await show();
        const window = await change();
        fireEvent.click(radio(window, ORDER));
        from().focus();
        sent.mockImplementation(async (_, init) => {
          if (!init?.method) return reply(200, { connections: rows });
          rows = [
            shop({ ...GIVEN, choice: "without", company_choice: "without" }),
          ];
          return reply(409, { detail: "private", reason: "company-choice" });
        });
        press(window, SAVE);
        await within(window).findByRole("button", {
          name: say("Done", "完成"),
        });
        const text = limits[1]![1]!;
        expect(within(window).getAllByText(text)).toHaveLength(1);
        const alert = within(window).getByRole("alert");
        expect(alert.textContent).toBe(text);
        expect(alert.classList.contains("text-bad")).toBe(true);
        expect(document.activeElement).toBe(
          within(window).getByRole("button", { name: say("Done", "完成") }),
        );
        expect(radio(window, ORDER).disabled).toBe(true);
        expect(radio(window, LOOK).checked).toBe(true);
      },
    );

    it("says on the row why it was not switched on with that choice", async () => {
      refuse = reply(409, { detail: "private", reason: "company-choice" });
      await show();
      fireEvent.click(await screen.findByRole("switch"));
      const window = await screen.findByRole("dialog");
      fireEvent.click(radio(window, ORDER));
      press(window, say("Switch on", "开启"));
      expect((await screen.findByRole("alert")).textContent).toBe(
        limits[1]![1],
      );
    });

    it("names what holds behind each connection for everybody else", async () => {
      rows = [
        {
          name: "sample-shop",
          service_name: "Sample Shop",
          choice: "with",
          company_choice: "without",
          choices: choiceWords,
        },
        { name: "parts", service_name: null },
      ];
      await act(async () => {
        renderSynth(<ConnectionsReadOnly instance={synthView()} />, locale);
      });
      expect(
        await screen.findByText(
          say(
            /Sample Shop \(“Look only”\), parts/,
            /Sample Shop（“只看”）.*parts/,
          ),
        ),
      ).toBeDefined();
    });
  });
}

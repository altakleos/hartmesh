import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
const auth = rs.hoisted(() => ({
  user: { id: "admin-1", system_role: "admin", permissions: [] as string[] },
}));
rs.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => auth }));
rs.mock("@/core/agents/hooks", () => ({
  useAgents: () => ({ agents: [], isLoading: false }),
}));
const navigation = rs.hoisted(() => ({
  seen: ["", new URLSearchParams()] as [string, URLSearchParams],
}));
rs.mock("next/navigation", () => ({
  usePathname: () => "/workspace",
  useRouter: () => ({ replace: rs.fn(), push: rs.fn() }),
  useSearchParams: () => {
    const query = window.location.search;
    if (navigation.seen[0] !== query)
      navigation.seen = [query, new URLSearchParams(query)];
    return navigation.seen[1];
  },
}));

import { openChatApp } from "@/components/workspace/settings/settings-dialog-store";
import { fetch } from "@/core/api/fetcher";
import type { ChannelProvider } from "@/core/channels/types";
import { enUS } from "@/core/i18n/locales/en-US";
import type { AdminSummary } from "@/core/telegram-bots/api";

import {
  account,
  app,
  bot,
  closeChannels,
  Installation,
  openChannels,
  PAUSED,
  PROVIDER_OFF,
  queries,
  READY,
  summary,
} from "./support";

let place: Installation;
beforeEach(() => {
  place = new Installation();
  auth.user = { id: "admin-1", system_role: "admin", permissions: [] };
  rs.mocked(fetch).mockImplementation((...args) =>
    place.fetch(...(args as Parameters<typeof globalThis.fetch>)),
  );
});
afterEach(closeChannels);

const text = () => document.body.textContent ?? "";
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const row = (name: string) =>
  screen
    .getAllByRole("listitem")
    .find((item) => item.querySelector("bdi")?.textContent === name)!;
const names = () =>
  screen
    .getAllByRole("listitem")
    .map((item) => item.querySelector("bdi")?.textContent);
const question = () => screen.getAllByRole("dialog").at(-1)!;

for (const zh of [false, true]) {
  const say = (en: string, cn: string) => (zh ? cn : en);
  const flip = (name: string) =>
    screen.getByRole("switch", {
      name: say(`Switch ${name} on for the company`, `为公司开启 ${name}`),
    });

  describe(`the company's apps, Chinese ${zh}`, () => {
    it.each([
      [[app(), app({ provider: "qq" })], READY, [3, 3, 0]],
      [[app(), app({ provider: "qq", switched_on: false })], READY, [2, 3, 0]],
      [[app({ configured: false, switched_on: false })], READY, [1, 2, 0]],
      [[app({ switched_on: undefined })], PROVIDER_OFF, [1, 2, 0]],
      [[app()], PAUSED, [1, 2, 0]],
      [[app()], null, [1, 1, 0]],
      [[app({ running: false })], READY, [2, 2, 1]],
      [
        [app({ running: false }), app({ provider: "qq", running: false })],
        READY,
        [3, 3, 2],
      ],
      [
        [app(), app({ provider: "qq", withdrawn: true, running: false })],
        READY,
        [2, 2, 0],
      ],
      [[app({ switched_on: false, running: false })], PAUSED, [0, 2, 0]],
    ] as const)(
      "counts what is on, case %#",
      async (apps, telegram, counts) => {
        const [on, all, faulty] = counts;
        place.apps = [...apps];
        place.telegram = telegram;
        place.summary = summary({ switched_on: telegram !== PAUSED });
        openChannels("", { zh });
        const entry = await screen.findByRole("button", {
          name: new RegExp(say("Apps for the company", "公司的应用")),
        });
        const first = on
          ? say(`${on} of ${all} switched on`, `已开启 ${on} 项，共 ${all} 项`)
          : say("None switched on", "尚未开启任何应用");
        const rest = !faulty
          ? ""
          : say(
              `, ${faulty} ${faulty === 1 ? "needs" : "need"} attention`,
              `，${faulty} 项需要处理`,
            );
        await waitFor(() =>
          expect(entry.textContent).toBe(
            say("Apps for the company", "公司的应用") + first + rest,
          ),
        );
      },
    );

    it("lists Telegram first, then the apps in the order they came", async () => {
      place.apps = [
        app({ provider: "wecom", display_name: "WeCom" }),
        app({ provider: "discord", display_name: "Discord" }),
        app(),
      ];
      openChannels("company", { zh });
      await waitFor(() =>
        expect(names()).toEqual(["Telegram", "WeCom", "Discord", "Slack"]),
      );
      expect(text()).toContain(
        say(
          "People can connect an app only while it is switched on. Switching it off keeps every account and bot.",
          "只有开启的应用才能连接。关闭后，所有账号和机器人都会保留。",
        ),
      );
    });

    it.each([
      [{ connected_count: 1 }, "1 account connected", "已连接 1 个账号"],
      [{ connected_count: 4 }, "4 accounts connected", "已连接 4 个账号"],
      [{ connected_count: 0 }, "Nobody has connected yet", "还没有人连接"],
      [
        { switched_on: false, running: false, connected_count: 1 },
        "Switched off · 1 account kept",
        "已关闭 · 保留 1 个账号",
      ],
      [
        { switched_on: false, running: false, connected_count: 4 },
        "Switched off · 4 accounts kept",
        "已关闭 · 保留 4 个账号",
      ],
      [
        { switched_on: false, running: false, connected_count: 0 },
        "Switched off",
        "已关闭",
      ],
      [
        { configured: false, switched_on: false, running: false },
        "Not set up",
        "未设置",
      ],
      [
        { withdrawn: true, enabled: false, running: false },
        "No longer offered",
        "不再提供",
      ],
    ] as [Partial<ChannelProvider>, string, string][])(
      "says the state of a shared app %#",
      async (overrides, en, cn) => {
        place.apps = [app(overrides)];
        openChannels("company", { zh });
        await waitFor(() => expect(row("Slack")).toBeTruthy());
        const item = within(row("Slack"));
        item.getByText(say(en, cn), { exact: true });
        const configured = overrides.configured !== false;
        const label = overrides.withdrawn
          ? say("Remove the keys", "移除密钥")
          : configured
            ? say("Change setup", "更改设置")
            : say("Set up", "设置");
        const link = item.getByRole("button", {
          name: `${label}${say(": ", "：")}Slack`,
        });
        expect(link.textContent).toBe(label);
        if (overrides.withdrawn) expect(item.queryByRole("switch")).toBeNull();
        else
          expect(flip("Slack").getAttribute("aria-checked")).toBe(
            String(configured && overrides.switched_on !== false),
          );
      },
    );

    it.each([
      [{ bots: 1 }, "1 bot connected", "已连接 1 个机器人"],
      [{ bots: 3 }, "3 bots connected", "已连接 3 个机器人"],
      [{ bots: 0 }, "Nobody has connected yet", "还没有人连接"],
      [
        { bots: 1, switched_on: false },
        "Switched off · 1 bot kept",
        "已关闭 · 保留 1 个机器人",
      ],
      [
        { bots: 3, switched_on: false },
        "Switched off · 3 bots kept",
        "已关闭 · 保留 3 个机器人",
      ],
      [{ bots: 0, switched_on: false }, "Switched off", "已关闭"],
    ] as [Partial<AdminSummary>, string, string][])(
      "says the state of Telegram %#",
      async (overrides, en, cn) => {
        place.summary = summary(overrides);
        place.telegram = overrides.switched_on === false ? PAUSED : READY;
        openChannels("company", { zh });
        await waitFor(() => expect(row("Telegram")).toBeTruthy());
        const item = within(row("Telegram"));
        item.getByText(say(en, cn), { exact: true });
        item.getByRole("button", {
          name: say("Details: Telegram", "详情：Telegram"),
        });
        expect(flip("Telegram").getAttribute("aria-checked")).toBe(
          String(overrides.switched_on !== false),
        );
      },
    );

    it("gives Telegram no switch while the provider keeps it off", async () => {
      place.apps = [app()];
      place.telegram = PROVIDER_OFF;
      place.summary = summary({ enabled: false, reason: "off" });
      openChannels("company", { zh });
      await waitFor(() => expect(row("Telegram")).toBeTruthy());
      const item = within(row("Telegram"));
      item.getByText(
        say(
          "Switched off by Harbor. Ask Harbor to switch it on.",
          "已由 Harbor 关闭。请联系 Harbor 开启。",
        ),
      );
      expect(item.queryByRole("switch")).toBeNull();
    });

    it("marks an untested app and one that is on and does not run", async () => {
      place.apps = [
        app({ unverified: true, running: false }),
        app({
          provider: "qq",
          display_name: "QQ",
          running: false,
          switched_on: false,
        }),
      ];
      openChannels("company", { zh });
      await waitFor(() => expect(row("Slack")).toBeTruthy());
      const item = within(row("Slack"));
      item.getByText(say("Not tested yet", "尚未测试"), { exact: true });
      const warning = say(
        "Not running. Check the keys. If they are right, ask Harbor.",
        "未运行。请检查密钥。如果密钥正确，请咨询Harbor。",
      );
      expect(item.getByText(warning).className).toContain("text-warn");
      expect(row("QQ").textContent).not.toContain(warning);
    });

    it.each([
      ["Slack", 0, "Nobody can connect Slack.", "将无人能连接 Slack。"],
      [
        "Slack",
        1,
        "Nobody can connect Slack, and the one connected account stops working at once. It is kept: switching Slack on again brings it back. Messages sent in between are not answered.",
        "将无人能连接 Slack，已连接的 1 个账号会立即停止使用。该账号会保留，重新开启 Slack 后即可恢复。期间发送的消息不会得到回复。",
      ],
      [
        "Slack",
        4,
        "Nobody can connect Slack, and all 4 connected accounts stop working at once. They are kept: switching Slack on again brings them back. Messages sent in between are not answered.",
        "将无人能连接 Slack，已连接的 4 个账号会立即停止使用。这些账号会保留，重新开启 Slack 后即可恢复。期间发送的消息不会得到回复。",
      ],
      [
        "Telegram",
        0,
        "Nobody can connect Telegram.",
        "将无人能连接 Telegram。",
      ],
      [
        "Telegram",
        1,
        "Nobody can connect Telegram, and the one connected bot stops working at once. It is kept: switching Telegram on again brings it back. Messages sent in between are not answered.",
        "将无人能连接 Telegram，已连接的 1 个机器人会立即停止使用。该机器人会保留，重新开启 Telegram 后即可恢复。期间发送的消息不会得到回复。",
      ],
      [
        "Telegram",
        3,
        "Nobody can connect Telegram, and all 3 connected bots stop working at once. They are kept: switching Telegram on again brings them back. Messages sent in between are not answered.",
        "将无人能连接 Telegram，已连接的 3 个机器人会立即停止使用。这些机器人会保留，重新开启 Telegram 后即可恢复。期间发送的消息不会得到回复。",
      ],
    ])("asks before switching %s off, %i", async (name, count, en, cn) => {
      place.apps = [app({ connected_count: count })];
      place.summary = summary({ bots: count });
      openChannels("company", { zh });
      await waitFor(() => expect(row(name)).toBeTruthy());
      fireEvent.click(flip(name));
      const asked = within(question());
      asked.getByText(say(`Switch ${name} off?`, `关闭 ${name}？`));
      asked.getByText(say(en, cn), { exact: true });
      const cancel = asked.getByRole("button", { name: say("Cancel", "取消") });
      await waitFor(() => expect(document.activeElement).toBe(cancel));
      asked.getByRole("button", { name: say("Switch off", "关闭") });
      expect(place.calls.some((call) => call.startsWith("PUT"))).toBe(false);
      fireEvent.click(cancel);
      await waitFor(() => expect(document.activeElement).toBe(flip(name)));
      expect(flip(name).getAttribute("aria-checked")).toBe("true");
    });

    it.each(["Slack", "Telegram"])(
      "switches %s off after the question and on without one",
      async (name) => {
        place.apps = [app()];
        openChannels("company", { zh });
        await waitFor(() => expect(row(name)).toBeTruthy());
        let finish!: () => void;
        const held = new Promise<void>((resolve) => {
          finish = resolve;
        });
        const path =
          name === "Slack"
            ? "PUT /api/channels/slack/switch"
            : "PUT /api/telegram-bots/admin/switch";
        rs.mocked(fetch).mockImplementation(async (...args) => {
          const [url, init] = args as Parameters<typeof globalThis.fetch>;
          if (init?.method === "PUT") await held;
          return place.fetch(url, init);
        });
        fireEvent.click(flip(name));
        fireEvent.click(
          within(question()).getByRole("button", {
            name: say("Switch off", "关闭"),
          }),
        );
        const busy = await within(question()).findByRole("button", {
          name: say("Switching off…", "正在关闭…"),
        });
        fireEvent.click(busy);
        finish();
        await waitFor(() =>
          expect(flip(name).getAttribute("aria-checked")).toBe("false"),
        );
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
        await waitFor(() => expect(document.activeElement).toBe(flip(name)));
        expect(place.calls.filter((call) => call === path)).toHaveLength(1);

        fireEvent.click(flip(name));
        expect(screen.queryByRole("dialog")).toBeNull();
        await waitFor(() =>
          expect(flip(name).getAttribute("aria-checked")).toBe("true"),
        );
        expect(document.activeElement).toBe(flip(name));
      },
    );

    it.each([
      ["Slack", "/api/channels/slack/switch"],
      ["Telegram", "/api/telegram-bots/admin/switch"],
    ])("keeps a refusal in the row of %s", async (name, path) => {
      place.apps = [app()];
      place.answers[`PUT ${path}`] = () => new Response("{}", { status: 500 });
      openChannels("company", { zh });
      await waitFor(() => expect(row(name)).toBeTruthy());
      fireEvent.click(flip(name));
      const read =
        name === "Slack"
          ? "/api/channels/providers"
          : "/api/telegram-bots/admin/summary";
      const before = place.reads(read);
      fireEvent.click(
        within(question()).getByRole("button", {
          name: say("Switch off", "关闭"),
        }),
      );
      const alert = await screen.findByRole("alert");
      expect(alert.textContent).toBe(
        say(
          `${name} could not be switched off. Try again.`,
          `无法关闭 ${name}。请重试。`,
        ),
      );
      expect(row(name).contains(alert)).toBe(true);
      expect(place.reads(read)).toBeGreaterThan(before);
      expect(flip(name).getAttribute("aria-checked")).toBe("true");
      await waitFor(() => expect(document.activeElement).toBe(flip(name)));
    });

    it("keeps a refusal to switch on in its row", async () => {
      place.apps = [app({ switched_on: false, running: false })];
      place.answers["PUT /api/channels/slack/switch"] = () =>
        new Response("{}", { status: 409 });
      openChannels("company", { zh });
      await waitFor(() => expect(row("Slack")).toBeTruthy());
      fireEvent.click(flip("Slack"));
      const alert = await within(row("Slack")).findByRole("alert");
      expect(alert.textContent).toBe(
        say(
          "Slack could not be switched on. Try again.",
          "无法开启 Slack。请重试。",
        ),
      );
      expect(flip("Slack").getAttribute("aria-checked")).toBe("false");
      expect(document.activeElement).toBe(flip("Slack"));
    });

    it("changes the setup with Save", async () => {
      place.apps = [app()];
      openChannels("company", { zh });
      await waitFor(() => expect(row("Slack")).toBeTruthy());
      const link = button(say("Change setup: Slack", "更改设置：Slack"));
      fireEvent.click(link);
      const form = within(question());
      form.getByText(say("Change setup: Slack", "更改设置：Slack"));
      form.getByRole("button", { name: say("Save", "保存") });
      form.getByRole("button", { name: say("Remove the keys", "移除密钥") });
      fireEvent.click(
        form.getByRole("button", { name: say("Cancel", "取消") }),
      );
      await waitFor(() => expect(document.activeElement).toBe(link));
    });

    it.each([
      ["admin-1", "you", "你"],
      ["named", "Alex Moreau", "Alex Moreau"],
      ["unnamed", "unnamed@example.test", "unnamed@example.test"],
      ["left", "a former colleague", "一位前同事"],
    ])("says who switched it on, %s", async (id, en, cn) => {
      place.people = [
        { id: "named", name: "Alex Moreau", email: "n@example.test" },
        { id: "unnamed", name: " ", email: "unnamed@example.test" },
        { id: "left", name: "Sam", email: "s@example.test", active: false },
      ];
      place.apps = [
        app({ switched_by: id, switched_at: "2026-12-03T12:00:00Z" }),
      ];
      openChannels("company", { zh });
      await waitFor(() => expect(row("Slack")).toBeTruthy());
      fireEvent.click(button(say("Change setup: Slack", "更改设置：Slack")));
      await within(question()).findByText(
        say(
          `Switched on by ${en} on Dec 3, 2026.`,
          `${cn} 于 2026年12月3日 开启。`,
        ),
      );
    });

    it("does not say who switched it on while that is unknown", async () => {
      place.apps = [
        app({ switched_by: "nobody", switched_at: "2026-12-03T12:00:00Z" }),
        app({ provider: "qq", display_name: "QQ" }),
      ];
      openChannels("company", { zh });
      await waitFor(() => expect(row("Slack")).toBeTruthy());
      fireEvent.click(button(say("Change setup: Slack", "更改设置：Slack")));
      await waitFor(() =>
        expect(place.reads("/api/v1/auth/users?ids=nobody")).toBe(1),
      );
      await act(() => Promise.resolve());
      expect(question().textContent).not.toMatch(/Switched on by|于 .* 开启/);
    });

    it("opens the setup from the switch of an app without keys", async () => {
      place.apps = [app({ configured: false, switched_on: false })];
      openChannels("company", { zh });
      await waitFor(() => expect(row("Slack")).toBeTruthy());
      fireEvent.click(flip("Slack"));
      const form = within(question());
      form.getByRole("button", { name: say("Save and start", "保存并启动") });
      expect(
        form.queryByRole("button", {
          name: say("Remove the keys", "移除密钥"),
        }),
      ).toBeNull();
      fireEvent.click(
        form.getByRole("button", { name: say("Cancel", "取消") }),
      );
      await waitFor(() => expect(document.activeElement).toBe(flip("Slack")));
      expect(flip("Slack").getAttribute("aria-checked")).toBe("false");
      expect(place.calls.some((call) => /^(PUT|POST)/.test(call))).toBe(false);
    });

    it.each([
      [
        0,
        true,
        "The saved keys are deleted. To use Slack again, an administrator enters keys and each person connects again. Conversations stay in Chats.",
        "已保存的密钥将被删除。要再次使用 Slack，管理员需要输入密钥，每个人需要重新连接。对话仍保留在聊天中。",
      ],
      [
        1,
        true,
        "The saved keys are deleted, and the connected account is disconnected. To use Slack again, an administrator enters keys and each person connects again. Conversations stay in Chats.",
        "已保存的密钥将被删除，已连接的 1 个账号将断开连接。要再次使用 Slack，管理员需要输入密钥，每个人需要重新连接。对话仍保留在聊天中。",
      ],
      [
        4,
        false,
        "The saved keys are deleted, and all 4 connected accounts are disconnected. To use Slack again, an administrator enters keys and each person connects again. Conversations stay in Chats.",
        "已保存的密钥将被删除，已连接的 4 个账号将断开连接。要再次使用 Slack，管理员需要输入密钥，每个人需要重新连接。对话仍保留在聊天中。",
      ],
    ])(
      "removes the keys of %i accounts, switched on %s",
      async (count, on, en, cn) => {
        place.apps = [
          app({ connected_count: count, switched_on: on, running: on }),
        ];
        openChannels("company", { zh });
        await waitFor(() => expect(row("Slack")).toBeTruthy());
        fireEvent.click(button(say("Change setup: Slack", "更改设置：Slack")));
        const label = say("Remove the keys", "移除密钥");
        fireEvent.click(
          within(question()).getByRole("button", { name: label }),
        );
        const asked = within(question());
        asked.getByText(say("Remove the Slack keys?", "移除 Slack 的密钥？"));
        asked.getByText(say(en, cn), { exact: true });
        expect(
          asked.queryByText(
            say(
              "To stop Slack for a while, switch it off instead. Nothing is lost then.",
              "如果只想暂停 Slack，请改为关闭它，这样不会丢失任何内容。",
            ),
          ) !== null,
        ).toBe(on);
        let finish!: () => void;
        const held = new Promise<void>((resolve) => {
          finish = resolve;
        });
        rs.mocked(fetch).mockImplementation(async (...args) => {
          const [url, init] = args as Parameters<typeof globalThis.fetch>;
          if (init?.method === "DELETE") await held;
          return place.fetch(url, init);
        });
        fireEvent.click(asked.getByRole("button", { name: label }));
        await asked.findByRole("button", {
          name: say("Removing…", "正在移除…"),
        });
        finish();
        const said = say(
          "The Slack keys are removed, and every account is disconnected.",
          "Slack 的密钥已移除，所有账号均已断开连接。",
        );
        await waitFor(() => expect(text()).toContain(said));
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
        within(row("Slack")).getByText(say("Not set up", "未设置"));
        await waitFor(() => expect(document.activeElement?.tagName).toBe("H2"));
      },
    );

    it("asks at once before removing the keys of a withdrawn app", async () => {
      place.apps = [app({ withdrawn: true, enabled: false, running: false })];
      openChannels("company", { zh });
      await waitFor(() => expect(row("Slack")).toBeTruthy());
      const link = button(say("Remove the keys: Slack", "移除密钥：Slack"));
      fireEvent.click(link);
      const asked = within(question());
      asked.getByText(say("Remove the Slack keys?", "移除 Slack 的密钥？"));
      expect(asked.queryByText(/switch it off instead|改为关闭/)).toBeNull();
      fireEvent.click(
        asked.getByRole("button", { name: say("Cancel", "取消") }),
      );
      await waitFor(() => expect(document.activeElement).toBe(link));
      fireEvent.click(link);
      fireEvent.click(
        within(question()).getByRole("button", {
          name: say("Remove the keys", "移除密钥"),
        }),
      );
      await waitFor(() =>
        expect(text()).toContain(
          say(
            "The Slack keys are removed, and every account is disconnected.",
            "Slack 的密钥已移除，所有账号均已断开连接。",
          ),
        ),
      );
      expect(row("Slack")).toBeUndefined();
    });

    it.each([
      [
        { bots: 3, people: 2, polling: 2, failing: 1, held: 0 },
        "3 bots for 2 people: 2 working, 1 needs its owner's attention.",
        "2 人共 3 个机器人：2 个正常运行，1 个需要所有者处理。",
      ],
      [
        { bots: 1, people: 1, polling: 1, failing: 0, held: 0 },
        "1 bot for 1 person: 1 working.",
        "1 人共 1 个机器人：1 个正常运行。",
      ],
      [
        { bots: 5, people: 3, polling: 0, failing: 3, held: 2 },
        "5 bots for 3 people: 3 need their owner's attention, 2 paused because access was turned off.",
        "3 人共 5 个机器人：3 个需要所有者处理，2 个因访问权限被关闭而暂停。",
      ],
      [
        { bots: 2, people: 2, polling: 0, failing: 0, held: 0 },
        "2 bots for 2 people.",
        "2 人共 2 个机器人。",
      ],
      [
        { bots: 3, people: 2, polling: 0, failing: 1, switched_on: false },
        "3 bots for 2 people. They answer again when Telegram is switched on.",
        "2 人共 3 个机器人。Telegram 开启后会恢复回答。",
      ],
      [
        { bots: 1, people: 1, polling: 0, failing: 0, switched_on: false },
        "1 bot for 1 person. It answers again when Telegram is switched on.",
        "1 人共 1 个机器人。Telegram 开启后会恢复回答。",
      ],
      [
        { bots: 0, people: 0, polling: 0, failing: 0 },
        "Nobody has connected a Telegram bot yet.",
        "还没有人连接 Telegram 机器人。",
      ],
    ])("tells the company about its bots %#", async (counts, en, cn) => {
      place.apps = [app()];
      place.summary = summary(counts);
      openChannels("company", { zh });
      await waitFor(() => expect(row("Telegram")).toBeTruthy());
      fireEvent.click(button(say("Details: Telegram", "详情：Telegram")));
      const heading = await screen.findByRole("heading", { level: 2 });
      await waitFor(() =>
        expect(heading.textContent).toBe(
          say("Telegram for the company", "公司的 Telegram"),
        ),
      );
      const page = await waitFor(() => {
        const found = text();
        expect(found).toContain(say(en, cn));
        return found;
      });
      const parts = [
        say(en, cn),
        say("Bots are personal.", "机器人属于个人。"),
        say("Limits", "限制"),
        say(
          "One person can connect up to 10 bots; 200 bots in all.",
          "每人最多可连接 10 个机器人；总共 200 个。",
        ),
        say("Voice notes", "语音消息"),
        say("Voice notes are not switched on here.", "这里尚未开启语音消息。"),
      ].map((part) => page.indexOf(part));
      expect(parts.every((at) => at >= 0)).toBe(true);
      expect(parts).toEqual([...parts].sort((a, b) => a - b));
    });

    it("has the same pages where Telegram is the only app", async () => {
      openChannels("", { zh });
      const entry = await screen.findByRole("button", {
        name: new RegExp(say("Apps for the company", "公司的应用")),
      });
      screen.getByRole("heading", {
        name: say("For administrators", "管理员专用"),
      });
      await waitFor(() =>
        expect(entry.textContent).toContain(
          say("1 of 1 switched on", "已开启 1 项，共 1 项"),
        ),
      );
      expect(text()).not.toContain(say("2 working", "2 个正常运行"));
      fireEvent.click(entry);
      await waitFor(() => expect(names()).toEqual(["Telegram"]));
      fireEvent.click(button(say("Details: Telegram", "详情：Telegram")));
      await waitFor(() =>
        expect(text()).toContain(say("2 working", "2 个正常运行")),
      );
    });
  });
}

it("starts again from the stored switch when a late answer was lost", async () => {
  place.apps = [app()];
  place.answers["PUT /api/channels/slack/switch"] = () => {
    Object.assign(place.apps[0]!, { switched_on: false, running: false });
    throw new TypeError("the answer was lost");
  };
  openChannels("company");
  await waitFor(() => expect(row("Slack")).toBeTruthy());
  const flip = () =>
    screen.getByRole("switch", { name: /Switch Slack on for the company/ });
  fireEvent.click(flip());
  fireEvent.click(
    within(question()).getByRole("button", { name: "Switch off" }),
  );
  await waitFor(() =>
    expect(flip().getAttribute("aria-checked")).toBe("false"),
  );
  expect(screen.queryByRole("alert")).toBeNull();
});

it("shows a switch that was accepted even when the list cannot be read", async () => {
  place.apps = [app()];
  openChannels("company");
  await waitFor(() => expect(row("Slack")).toBeTruthy());
  const flip = () =>
    screen.getByRole("switch", { name: /Switch Slack on for the company/ });
  place.answers["GET /api/channels/providers"] = () =>
    new Response("{}", { status: 500 });
  fireEvent.click(flip());
  fireEvent.click(
    within(question()).getByRole("button", { name: "Switch off" }),
  );
  await waitFor(() =>
    expect(flip().getAttribute("aria-checked")).toBe("false"),
  );
  expect(row("Slack").querySelector('[role="alert"]')).toBeNull();
});

it("gives an app that was just switched on a moment before it warns", async () => {
  place.apps = [app({ switched_on: false, running: false })];
  place.answers["PUT /api/channels/slack/switch"] = () => {
    place.apps[0]!.switched_on = true;
    return new Response('{"switched_on":true}');
  };
  openChannels("company");
  await waitFor(() => expect(row("Slack")).toBeTruthy());
  const flip = () =>
    screen.getByRole("switch", { name: /Switch Slack on for the company/ });
  fireEvent.click(flip());
  await waitFor(() => expect(flip().getAttribute("aria-checked")).toBe("true"));
  expect(row("Slack").textContent).not.toContain("Not running");
});

/** Answers each request after its own time, as the server read it then. */
function slowly(times: (key: string) => number) {
  rs.mocked(fetch).mockImplementation(async (...args) => {
    const [url, init] = args as [string, RequestInit | undefined];
    const key = `${init?.method ?? "GET"} ${url}`;
    const reading = key.startsWith("GET");
    const answer = reading ? await place.fetch(url, init) : undefined;
    await new Promise((resolve) => setTimeout(resolve, times(key)));
    return answer ?? place.fetch(url, init);
  });
}
const OFF = { switched_on: false, running: false };
const flipOf = (name: string) =>
  screen.getByRole("switch", { name: `Switch ${name} on for the company` });

it.each([
  ["while the first list is read again", 150],
  ["at the same moment", 0],
  ["after the first list is read again", 450],
])("keeps two switches apart, the second stored %s", async (_when, second) => {
  place.apps = [app(OFF), app({ provider: "qq", display_name: "QQ", ...OFF })];
  openChannels("company");
  await waitFor(() => expect(row("QQ")).toBeTruthy());
  slowly((key) =>
    key === "GET /api/channels/providers"
      ? 300
      : key.startsWith("PUT /api/channels/qq")
        ? second
        : 0,
  );
  fireEvent.click(flipOf("Slack"));
  fireEvent.click(flipOf("QQ"));
  const refused: string[] = [];
  await waitFor(
    () => {
      refused.push(
        ...screen.queryAllByRole("alert").map((item) => item.textContent),
      );
      for (const name of ["Slack", "QQ"]) {
        expect(flipOf(name).getAttribute("aria-checked")).toBe("true");
        expect(flipOf(name).getAttribute("aria-disabled")).toBe("false");
      }
    },
    { timeout: 3_000 },
  );
  refused.push(
    ...screen.queryAllByRole("alert").map((item) => item.textContent),
  );
  expect(refused).toEqual([]);
});

it("says the keys are removed while another app is being switched", async () => {
  place.telegram = null;
  place.apps = [app(), app({ provider: "qq", display_name: "QQ", ...OFF })];
  openChannels("company");
  await waitFor(() => expect(row("QQ")).toBeTruthy());
  slowly((key) =>
    key === "GET /api/channels/providers"
      ? 300
      : key.startsWith("PUT")
        ? 150
        : 0,
  );
  fireEvent.click(flipOf("QQ"));
  fireEvent.click(button("Change setup: Slack"));
  for (let press = 0; press < 2; press++)
    fireEvent.click(
      within(question()).getByRole("button", { name: "Remove the keys" }),
    );
  await waitFor(
    () =>
      expect(screen.getByRole("status").textContent).toBe(
        "The Slack keys are removed, and every account is disconnected.",
      ),
    { timeout: 3_000 },
  );
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await waitFor(() =>
    expect(flipOf("QQ").getAttribute("aria-disabled")).toBe("false"),
  );
  expect(screen.queryByRole("alert")).toBeNull();
  expect(row("Slack").textContent).toContain("Not set up");
});

describe("an app that has not signed in yet", () => {
  const start = async (path = "company") => {
    place.answers["PUT /api/channels/slack/switch"] = () => {
      place.apps[0]!.switched_on = true;
      return new Response('{"switched_on":true}');
    };
    openChannels(path);
    if (!path)
      fireEvent.click(
        await screen.findByRole("button", { name: /^Apps for the company/ }),
      );
    await waitFor(() => expect(row("Slack")).toBeTruthy());
    fireEvent.click(flipOf("Slack"));
    await waitFor(() =>
      expect(flipOf("Slack").getAttribute("aria-disabled")).toBe("false"),
    );
    expect(flipOf("Slack").getAttribute("aria-checked")).toBe("true");
  };
  const back = async () => {
    act(() => window.history.back());
    await screen.findByText(/Write to HartMesh from an app you already use/);
  };
  const overview = () =>
    `${button(/^Apps for the company/).textContent} ${button(/^Slack/).textContent}`;
  const pass = (time: number) =>
    act(() => rs.advanceTimersByTimeAsync(time)) as Promise<unknown>;

  beforeEach(() => {
    place.telegram = null;
    place.apps = [app(OFF)];
    rs.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    closeChannels();
    rs.useRealTimers();
  });

  it("is no fault on the overview, which follows it", async () => {
    await start("");
    await back();
    expect(overview()).toContain("1 of 1 switched on");
    expect(overview()).not.toMatch(/attention|not working/i);
    place.apps[0]!.running = true;
    await pass(6_000);
    // Read again while it was starting, so it is known to run, not only spared.
    await pass(15_000);
    expect(overview()).not.toMatch(/attention|not working/i);
    const reads = place.reads("/api/channels/providers");
    await pass(20_000);
    expect(place.reads("/api/channels/providers")).toBe(reads);
  });

  it("is a fault on the overview when it still does not run", async () => {
    await start("");
    await back();
    await pass(17_000);
    expect(overview()).toContain("1 of 1 switched on, 1 needs attention");
    expect(overview()).toContain("Not working at the moment");
    place.apps[0]!.running = true;
    await pass(6_000);
    expect(overview()).not.toMatch(/attention|not working/i);
  });

  it("keeps its time when the list is opened again", async () => {
    await start("");
    await back();
    fireEvent.click(button(/^Apps for the company/));
    await waitFor(() => expect(row("Slack")).toBeTruthy());
    expect(row("Slack").textContent).not.toContain("Not running");
    await pass(17_000);
    expect(row("Slack").textContent).toContain("Not running");
  });

  it("is no fault on the app's own page until its time is over", async () => {
    await start();
    act(() => openChatApp("slack"));
    await waitFor(() =>
      expect(screen.getByRole("heading", { level: 2 }).textContent).toBe(
        "Slack",
      ),
    );
    expect(text()).not.toContain("not working");
    expect(
      screen.getAllByRole("status").map((line) => line.textContent),
    ).toContain(enUS.common.loading);
    await pass(17_000);
    expect(text()).toContain("Slack is not working at the moment.");
  });

  it("does not warn while the accounts are still being read", async () => {
    slowly((key) => (key === "GET /api/channels/connections" ? 400 : 0));
    place.answers["PUT /api/channels/slack/switch"] = () => {
      place.apps[0]!.switched_on = true;
      return new Response('{"switched_on":true}');
    };
    openChannels("company");
    await waitFor(() => expect(row("Slack")).toBeTruthy());
    fireEvent.click(flipOf("Slack"));
    await waitFor(() =>
      expect(flipOf("Slack").getAttribute("aria-checked")).toBe("true"),
    );
    expect(flipOf("Slack").getAttribute("aria-disabled")).toBe("true");
    expect(row("Slack").textContent).not.toContain("Not running");
  });

  it("starts its time again with each switch", async () => {
    place.answers["PUT /api/channels/slack/switch"] = () => {
      const app = place.apps[0]!;
      app.switched_on = !app.switched_on;
      return new Response(JSON.stringify({ switched_on: app.switched_on }));
    };
    openChannels("company");
    await waitFor(() => expect(row("Slack")).toBeTruthy());
    const settled = (on: boolean) =>
      waitFor(() => {
        expect(flipOf("Slack").getAttribute("aria-checked")).toBe(String(on));
        expect(flipOf("Slack").getAttribute("aria-disabled")).toBe("false");
      });
    fireEvent.click(flipOf("Slack"));
    await settled(true);
    await pass(8_000);
    fireEvent.click(flipOf("Slack"));
    fireEvent.click(
      within(question()).getByRole("button", { name: "Switch off" }),
    );
    await settled(false);
    fireEvent.click(flipOf("Slack"));
    await settled(true);
    await pass(9_000);
    expect(row("Slack").textContent).not.toContain("Not running");
    await pass(8_000);
    expect(row("Slack").textContent).toContain("Not running");
  });

  it("gives Telegram the same time, and follows it on the overview", async () => {
    place.apps = [];
    place.telegram = PAUSED;
    place.summary = summary({ switched_on: false });
    const starting = { enabled: true, bots: "unavailable", reason: "unknown" };
    place.answers["PUT /api/telegram-bots/admin/switch"] = () => {
      place.summary = summary({ switched_on: true });
      place.telegram = starting;
      return new Response('{"switched_on":true}');
    };
    const company = () =>
      screen.getAllByRole("button", { name: /^Apps for the company/ }).at(-1)!
        .textContent;
    openChannels("");
    await waitFor(() => expect(company()).toContain("None switched on"));
    fireEvent.click(
      screen.getAllByRole("button", { name: /^Apps for the company/ }).at(-1)!,
    );
    await waitFor(() => expect(row("Telegram")).toBeTruthy());
    fireEvent.click(flipOf("Telegram"));
    await waitFor(() =>
      expect(flipOf("Telegram").getAttribute("aria-checked")).toBe("true"),
    );
    act(() => window.history.back());
    await waitFor(() => expect(company()).toContain("1 of 1 switched on"));
    expect(company()).not.toContain("attention");
    await pass(17_000);
    expect(company()).toContain("1 needs attention");
    place.telegram = READY;
    await pass(6_000);
    expect(company()).not.toContain("attention");
  });
});

it("forgets the waiting code of an app that is switched off", async () => {
  sessionStorage.setItem(
    "pendingChatCodes",
    JSON.stringify({
      owner: "admin-1",
      codes: Object.fromEntries(
        ["slack", "qq"].map((id) => [
          id,
          {
            code: "x",
            previous: [],
            attempt: "receipt",
            until: Date.now() + 60_000,
          },
        ]),
      ),
    }),
  );
  place.apps = [app(), app({ provider: "qq", display_name: "QQ" })];
  openChannels("company");
  await waitFor(() => expect(row("Slack")).toBeTruthy());
  fireEvent.click(
    screen.getByRole("switch", { name: /Switch Slack on for the company/ }),
  );
  fireEvent.click(
    within(question()).getByRole("button", { name: "Switch off" }),
  );
  await waitFor(() =>
    expect(sessionStorage.getItem("pendingChatCodes")).not.toContain("slack"),
  );
  expect(sessionStorage.getItem("pendingChatCodes")).toContain("qq");
});

it.each(["company/slack", "company/unknown"])(
  "leads %s to the list, one step below the apps",
  async (path) => {
    place.apps = [app()];
    openChannels(path);
    await waitFor(() => expect(names()).toEqual(["Telegram", "Slack"]));
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe(
      "Apps for the company",
    );
    const { backFromChatApp } =
      await import("@/components/workspace/settings/settings-dialog-store");
    act(() => backFromChatApp());
    await screen.findByText(/Write to HartMesh from an app you already use/);
    expect(window.location.search).toBe("?settings=channels");
  },
);

it("keeps the company's pages and numbers from everybody else", async () => {
  auth.user = { id: "member-1", system_role: "user", permissions: [] };
  place.admin = false;
  place.apps = [app({ switched_by: "somebody" })];
  place.bots = [bot()];
  for (const path of ["", "company", "company/slack", "company/telegram"]) {
    openChannels(path, { admin: false });
    await screen.findByText(/Write to HartMesh from an app you already use/);
    expect(screen.queryByText("Apps for the company")).toBeNull();
    expect(screen.queryByText("For administrators")).toBeNull();
    expect(screen.queryByRole("switch")).toBeNull();
    expect(text()).not.toContain("somebody");
    closeChannels();
  }
  expect(place.calls.some((call) => call.includes("admin"))).toBe(false);
});

it("offers another read when the bots could not be counted", async () => {
  place.apps = [app()];
  place.answers["GET /api/telegram-bots/admin/summary"] = () =>
    new Response("{}", { status: 500 });
  openChannels("company");
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("The apps could not be loaded.");
  expect(names()).toEqual(["Slack"]);
  place.answers = {};
  fireEvent.click(button("Try again"));
  await waitFor(() => expect(names()).toEqual(["Telegram", "Slack"]));
  expect(screen.queryByRole("alert")).toBeNull();
});

it("notices by itself that a stopped app runs again", async () => {
  place.apps = [app({ running: false })];
  rs.useFakeTimers({ shouldAdvanceTime: true });
  try {
    openChannels("company");
    await waitFor(() =>
      expect(row("Slack").textContent).toContain("Not running"),
    );
    place.apps[0]!.running = true;
    await act(() => rs.advanceTimersByTimeAsync(6_000));
    await waitFor(() =>
      expect(row("Slack").textContent).not.toContain("Not running"),
    );
  } finally {
    closeChannels();
    rs.useRealTimers();
  }
});

it("keeps the page of an installation whose apps its configuration decides", async () => {
  place.apps = [
    app({
      running: undefined,
      switched_on: undefined,
      connected_count: undefined,
    }),
  ];
  openChannels("");
  await screen.findByRole("region", { name: "Slack" });
  await screen.findByText(/3 bots for 2 people: 2 working, 1 need/);
  screen.getByText("Telegram at your company");
  expect(screen.queryByText("Apps for the company")).toBeNull();
  expect(screen.queryByText("For administrators")).toBeNull();
});

it("keeps an open form when the list cannot be read again", async () => {
  place.apps = [app()];
  openChannels("company");
  await waitFor(() => expect(row("Slack")).toBeTruthy());
  fireEvent.click(button("Change setup: Slack"));
  fireEvent.change(screen.getByLabelText("Bot token"), {
    target: { value: "sample" },
  });
  place.answers["GET /api/channels/providers"] = () =>
    new Response("{}", { status: 500 });
  await act(async () => {
    await queries().refetchQueries({ queryKey: ["channelProviders"] });
  });
  expect(screen.getByLabelText<HTMLInputElement>("Bot token").value).toBe(
    "sample",
  );
});

it("lists nobody's account in the company's pages", async () => {
  place.apps = [app()];
  place.accounts = [account()];
  openChannels("company");
  await waitFor(() => expect(row("Slack")).toBeTruthy());
  expect(text()).not.toContain("Robin Vale");
});

it("drops a refusal once the switch has moved", async () => {
  place.apps = [app()];
  place.answers["PUT /api/channels/slack/switch"] = () =>
    new Response("{}", { status: 500 });
  openChannels("company");
  await waitFor(() => expect(row("Slack")).toBeTruthy());
  fireEvent.click(flipOf("Slack"));
  fireEvent.click(
    within(question()).getByRole("button", { name: "Switch off" }),
  );
  await screen.findByRole("alert");
  // Another administrator switches it off.
  Object.assign(place.apps[0]!, OFF);
  await act(() => queries().refetchQueries({ queryKey: ["channelProviders"] }));
  await waitFor(() =>
    expect(flipOf("Slack").getAttribute("aria-checked")).toBe("false"),
  );
  expect(screen.queryByRole("alert")).toBeNull();
});

it("leaves a switch alone when an older read answers late", async () => {
  // A second stopped app keeps the page following after the first is off.
  place.apps = [
    app({ running: false }),
    app({ provider: "qq", display_name: "QQ", running: false }),
  ];
  rs.useFakeTimers({ shouldAdvanceTime: true });
  try {
    openChannels("company");
    await waitFor(() => expect(row("Slack")).toBeTruthy());
    // The next read is the one that follows a stopped app; hold its answer.
    let release!: () => void;
    const held = new Promise<void>((resolve) => (release = resolve));
    let holding = true;
    rs.mocked(fetch).mockImplementation(async (...args) => {
      const [url, init] = args as Parameters<typeof globalThis.fetch>;
      const answer = await place.fetch(url, init);
      if (holding && url === "/api/channels/providers") {
        holding = false;
        await held;
      }
      return answer;
    });
    await act(() => rs.advanceTimersByTimeAsync(5_000));
    expect(holding).toBe(false);
    fireEvent.click(flipOf("Slack"));
    fireEvent.click(
      within(question()).getByRole("button", { name: "Switch off" }),
    );
    await waitFor(() =>
      expect(flipOf("Slack").getAttribute("aria-checked")).toBe("false"),
    );
    await act(async () => {
      release();
      await rs.advanceTimersByTimeAsync(100);
    });
    expect(flipOf("Slack").getAttribute("aria-checked")).toBe("false");
  } finally {
    closeChannels();
    rs.useRealTimers();
  }
});

it("notices by itself that Telegram's trouble has ended", async () => {
  place.telegram = { enabled: true, bots: "unavailable", reason: "unknown" };
  rs.useFakeTimers({ shouldAdvanceTime: true });
  try {
    openChannels("company");
    const trouble = enUS.telegramBots.unavailable.unknown;
    await waitFor(() => expect(row("Telegram").textContent).toContain(trouble));
    place.telegram = READY;
    await act(() => rs.advanceTimersByTimeAsync(6_000));
    await waitFor(() =>
      expect(row("Telegram").textContent).not.toContain(trouble),
    );
  } finally {
    closeChannels();
    rs.useRealTimers();
  }
});

it("waits for a save as long as the server may take to answer it", async () => {
  rs.useFakeTimers({ shouldAdvanceTime: true });
  try {
    place.apps = [app({ ...OFF, configured: false, connected_count: 0 })];
    place.answers["POST /api/channels/slack/runtime-config"] = () =>
      new Promise<Response>((resolve) =>
        setTimeout(() => resolve(new Response("{}", { status: 400 })), 110_000),
      ) as unknown as Response;
    openChannels("company");
    await waitFor(() => expect(row("Slack")).toBeTruthy());
    fireEvent.click(flipOf("Slack"));
    fireEvent.change(screen.getByLabelText("Bot token"), {
      target: { value: "sample" },
    });
    fireEvent.click(button("Save and start"));
    await act(() => rs.advanceTimersByTimeAsync(111_000));
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain(
        "did not start with these keys",
      ),
    );
  } finally {
    closeChannels();
    rs.useRealTimers();
  }
});

it("closes the setup once the first keys have started the app", async () => {
  place.apps = [app({ ...OFF, configured: false, connected_count: 0 })];
  place.answers["POST /api/channels/slack/runtime-config"] = () => {
    Object.assign(place.apps[0]!, {
      configured: true,
      running: true,
      switched_on: true,
    });
    return new Response(JSON.stringify(place.apps[0]));
  };
  openChannels("company");
  await waitFor(() => expect(row("Slack")).toBeTruthy());
  fireEvent.click(flipOf("Slack"));
  fireEvent.change(screen.getByLabelText("Bot token"), {
    target: { value: "sample" },
  });
  fireEvent.click(button("Save and start"));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(flipOf("Slack").getAttribute("aria-checked")).toBe("true");
  expect(row("Slack").textContent).toContain("Nobody has connected yet");
  expect(screen.queryByRole("alert")).toBeNull();
});

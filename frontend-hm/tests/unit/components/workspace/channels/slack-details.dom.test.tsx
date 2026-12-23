import {
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  rs,
} from "@rstest/core";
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

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
const mock = rs.hoisted(() => ({
  user: { id: "admin-1", system_role: "admin", permissions: [] as string[] },
  seen: ["", new URLSearchParams()] as [string, URLSearchParams],
}));
rs.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => mock }));
rs.mock("@/core/agents/hooks", () => ({
  useAgents: () => ({ agents: [], isLoading: false }),
}));
rs.mock("next/navigation", () => ({
  usePathname: () => "/workspace",
  useRouter: () => ({ replace: rs.fn(), push: rs.fn() }),
  useSearchParams: () => {
    const query = window.location.search;
    if (mock.seen[0] !== query) mock.seen = [query, new URLSearchParams(query)];
    return mock.seen[1];
  },
}));

import { backFromChatApp } from "@/components/workspace/settings/settings-dialog-store";
import { useAttention } from "@/components/workspace/use-attention";
import { fetch } from "@/core/api/fetcher";
import { loadTickets, storeTickets } from "@/core/channels/code-store";
import { channelProviderQueryKey } from "@/core/channels/hooks";
import type { ChannelProvider, SharedChatApp } from "@/core/channels/types";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";

import {
  account,
  app,
  closeChannels,
  Installation,
  openChannels,
  queries,
} from "./support";

const MAPLE = { id: "T1", name: "Maple Works" };
const shared = (changes: Partial<SharedChatApp> = {}): SharedChatApp => ({
  in_use: "provider",
  workspace: MAPLE,
  state: "open",
  tested: true,
  own_offered: true,
  removed: false,
  kept: false,
  ...changes,
});
const slack = (
  offer: Partial<SharedChatApp> = {},
  changes: Partial<ChannelProvider> = {},
) => app({ shared_app: shared(offer), ...changes });
const down = (
  offer: Partial<SharedChatApp>,
  reason?: ChannelProvider["reason"],
  changes: Partial<ChannelProvider> = {},
) => slack(offer, { running: false, connectable: false, reason, ...changes });
const own = (offer: Partial<SharedChatApp> = {}) =>
  slack({ in_use: "own", workspace: null, ...offer });

const APP = "/api/channels/slack/app";
const SIGN_IN = `POST ${APP}/sign-in`;
const BACK = `PUT ${APP}`;
const REMOVE = `DELETE ${APP}/kept`;
const DISCONNECT = `DELETE ${APP}`;
const DIRECTORY = "GET /api/channels/providers";
const SAVE = "POST /api/channels/slack/runtime-config";
const SETUP = "company/slack/setup";
const THERE = "https://sign-in.example.test/slack/authorize?state=made-up";

const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), { status });
const done = () => new Response(null, { status: 204 });
const refuses =
  (reason: string, status = 409) =>
  () =>
    json({ detail: "hidden words", reason }, status);
const loses = () => Promise.reject(new TypeError("lost"));

let place: Installation;
let sent: unknown[];
let opened: string[];
let told: string | null;
// React keeps the timer that its first `act` finds: not one of the made-up ones.
beforeAll(() => act(async () => undefined));
beforeEach(() => {
  mock.user.system_role = "admin";
  place = new Installation();
  place.telegram = null;
  sent = [];
  opened = [];
  told = null;
  place.answers[`GET ${APP}/return`] = () => {
    const returned = told && { outcome: told };
    told = null;
    return json({ returned, question: null });
  };
  place.answers[SIGN_IN] = () => json({ authorize_url: THERE });
  rs.mocked(fetch).mockImplementation(async (...args) => {
    const [url, init] = args as Parameters<typeof globalThis.fetch>;
    if (typeof init?.body === "string") sent.push(JSON.parse(init.body));
    return place.fetch(url, init);
  });
  rs.spyOn(window.location, "assign").mockImplementation((url) => {
    opened.push(String(url));
  });
});
afterEach(() => {
  closeChannels();
  rs.restoreAllMocks();
});

const button = (name: string) => screen.getByRole("button", { name });
const press = async (name: string) =>
  fireEvent.click(await screen.findByRole("button", { name }));
const heading = () => screen.getByRole("heading", { level: 2 }).textContent;
const path = () => new URLSearchParams(window.location.search).get("chat_app");
const calls = (key: string) => place.calls.filter((x) => x === key).length;
const quiet = () => waitFor(() => expect(queries().isFetching()).toBe(0));
const buttons = () =>
  [...document.querySelectorAll("section button")].map((x) => x.textContent);
const page = () => document.querySelector("section")!.textContent;

for (const zh of [false, true]) {
  const say = (en: string, cn: string) => (zh ? cn : en);
  const open = (at = SETUP, returning = false) =>
    openChannels(at, { zh, returning });
  const OWN = say("Use your own Slack app instead", "改用自己的 Slack 应用");
  const SWITCH_BACK = say("Switch back", "切换回去");
  const OLD = say("Switch back to your old app", "切换回旧应用");
  const DROP = say("Remove its keys", "移除其密钥");
  const DONE = say("Done", "完成");
  const LEAVE = say("Disconnect Slack", "断开 Slack");
  const ADD = say("Add to Slack", "添加到 Slack");
  const CANCEL = say("Cancel", "取消");
  const ADD_TITLE = say("Add HartMesh to Slack", "将 HartMesh 添加到 Slack");
  const HERE = say(
    "HartMesh is in your company's Slack.",
    "HartMesh 已在贵公司的 Slack 中。",
  );
  const KEPT = say(
    "Your old Slack app is off. Its keys are kept, so you can go back.",
    "旧的 Slack 应用已停用。其密钥仍保留，可随时切换回去。",
  );
  const ACCOUNTS = say("Every account is kept.", "所有账号都会保留。");
  const WHEN = say(
    "Ask Harbor when it comes back.",
    "请向 Harbor 询问何时恢复。",
  );
  const NOT_USED = say(
    "HartMesh can't be used in Slack right now.",
    "HartMesh 目前无法在 Slack 中使用。",
  );
  const NOT_ADDED = say(
    "HartMesh can't be added to Slack right now.",
    "目前无法将 HartMesh 添加到 Slack。",
  );
  const DETAILS = say("Open “Details”.", "请打开“详情”。");
  const LINE = say(
    "Slack's messages do not arrive right now.",
    "目前收不到 Slack 的消息。",
  );
  const LINE_MORE = say(
    "Nothing needs to be done here: it works again by itself. If this goes on, tell Harbor.",
    "无需任何操作，它会自动恢复。如果问题持续，请告知 Harbor。",
  );
  const AGAIN = say("That did not work. Try again.", "操作未成功。请重试。");
  const CHANGED = say(
    "Nothing was done, because Slack was changed in the meantime. This page shows how it is now.",
    "未执行任何操作，因为 Slack 在此期间已被更改。此页面显示的是当前状态。",
  );
  const s = zh ? "" : " ";

  describe(`the provider's app in use, Chinese ${zh}`, () => {
    type Row = {
      entry: () => ChannelProvider;
      title?: string;
      row: string;
      page: string[];
      not?: string[];
      buttons: string[];
    };
    const STATES: Record<string, Row> = {
      working: {
        entry: () => slack(),
        row: "",
        page: [HERE, "Maple Works"],
        not: [KEPT],
        buttons: [OWN, DONE, LEAVE],
      },
      "working, with the old keys": {
        entry: () => slack({ kept: true }),
        row: "",
        page: [HERE, "Maple Works", KEPT],
        buttons: [SWITCH_BACK, DROP, DONE, LEAVE],
      },
      "working, while no other company can add it": {
        entry: () => slack({ state: "stopped" }),
        row: "",
        page: [HERE],
        not: [NOT_ADDED],
        buttons: [OWN, DONE, LEAVE],
      },
      "working, the only way": {
        entry: () => slack({ own_offered: false }),
        row: "",
        page: [HERE],
        buttons: [DONE, LEAVE],
      },
      "a line that is only just down": {
        entry: () => down({}),
        row: "",
        page: [HERE],
        not: [LINE],
        buttons: [OWN, DONE, LEAVE],
      },
      "a line that is down": {
        entry: () => down({ kept: true }, "line-down"),
        row: LINE + s + LINE_MORE,
        page: [LINE, LINE_MORE, KEPT],
        not: [HERE],
        buttons: [SWITCH_BACK, DROP, DONE, LEAVE],
      },
      removed: {
        entry: () => down({ removed: true }, "app-removed"),
        title: ADD_TITLE,
        row: say(
          "HartMesh was removed in Slack, so nothing is answered. Open “Details” and add it again.",
          "HartMesh 已在 Slack 中被移除，因此不会回复。请打开“详情”重新添加。",
        ),
        page: [
          say(
            "HartMesh was removed in Slack. Add it again, and everything works as before.",
            "HartMesh 已在 Slack 中被移除。重新添加后一切照旧。",
          ),
        ],
        not: [HERE],
        buttons: [ADD, LEAVE],
      },
      "removed, with the old keys": {
        entry: () => down({ removed: true, kept: true }, "app-removed"),
        title: ADD_TITLE,
        row: say("add it again", "重新添加"),
        page: [KEPT],
        buttons: [SWITCH_BACK, DROP, ADD, LEAVE],
      },
      "removed, and it can't be added again": {
        entry: () => down({ removed: true, state: "stopped" }, "app-removed"),
        row: say(
          "HartMesh was removed in Slack, so nothing is answered. Open “Details”.",
          "HartMesh 已在 Slack 中被移除，因此不会回复。请打开“详情”。",
        ),
        page: [NOT_ADDED, ACCOUNTS, WHEN],
        not: [HERE],
        buttons: [OWN, DONE, LEAVE],
      },
      "removed, not added again, with the old keys": {
        entry: () =>
          down({ removed: true, state: "stopped", kept: true }, "app-removed"),
        row: DETAILS,
        page: [NOT_ADDED],
        not: [KEPT],
        buttons: [OLD, DONE, LEAVE],
      },
      ended: {
        entry: () => down({ state: "ended", tested: false }, "app-ended"),
        row: NOT_USED + s + ACCOUNTS + s + DETAILS,
        page: [NOT_USED, ACCOUNTS, WHEN],
        not: [HERE, say("Not tested yet", "尚未测试")],
        buttons: [OWN, DONE, LEAVE],
      },
      "ended, without an account": {
        entry: () =>
          down({ state: "ended" }, "app-ended", { connected_count: 0 }),
        row: NOT_USED + s + DETAILS,
        page: [NOT_USED, WHEN],
        not: [ACCOUNTS],
        buttons: [OWN, DONE, LEAVE],
      },
      "ended, with the old keys": {
        entry: () => down({ state: "ended", kept: true }, "app-ended"),
        row: NOT_USED,
        page: [NOT_USED],
        not: [KEPT],
        buttons: [OLD, DONE, LEAVE],
      },
      // Keys of an own app are not taken here, but the kept ones would still run.
      "ended, with the old keys and no new ones": {
        entry: () =>
          down(
            { state: "ended", own_offered: false, kept: true },
            "app-ended",
            { enabled: true },
          ),
        row: NOT_USED,
        page: [NOT_USED],
        buttons: [OLD, DONE, LEAVE],
      },
      "not offered any more": {
        entry: () =>
          down(
            { state: "ended", own_offered: false, kept: true },
            "app-ended",
            {
              enabled: false,
            },
          ),
        row: NOT_USED,
        page: [NOT_USED],
        // The old app would not run here either.
        buttons: [DONE, LEAVE],
      },
      "switched off": {
        entry: () => down({}, undefined, { switched_on: false }),
        row: "",
        page: [
          HERE,
          say(
            "Slack is switched off for your company.",
            "你的公司已关闭 Slack。",
          ),
        ],
        buttons: [OWN, DONE, LEAVE],
      },
    };
    describe.each(Object.entries(STATES))("%s", (_, state) => {
      it("has its page", async () => {
        place.apps = [state.entry()];
        open();
        await quiet();
        expect(heading()).toBe(state.title ?? "Slack");
        for (const text of state.page) expect(page()).toContain(text);
        for (const text of state.not ?? []) expect(page()).not.toContain(text);
        expect(buttons()).toEqual(state.buttons);
        expect(document.querySelector("input")).toBeNull();
      });

      it("has its row", async () => {
        place.apps = [state.entry()];
        open("company");
        const row = await screen.findByRole("listitem");
        const warning = row.querySelector(".text-warn");
        if (state.row) expect(warning!.textContent).toContain(state.row);
        else expect(warning).toBeNull();
        fireEvent.click(
          within(row).getByRole("button", {
            name: say("Details: Slack", "详情：Slack"),
          }),
        );
        expect(path()).toBe(SETUP);
      });
    });

    it("shows on the row that nobody has tried the app in use", async () => {
      const mark = say("Not tested yet", "尚未测试");
      place.apps = [slack({ tested: false }, { unverified: false })];
      open("company");
      await screen.findByText(mark);
      cleanup();
      place.apps = [slack({}, { unverified: true })];
      open("company");
      await screen.findByRole("listitem");
      expect(screen.queryByText(mark)).toBeNull();
    });

    it("says what saving keys of one's own does", async () => {
      place.apps = [slack({}, { connected_count: 0 })];
      open("company/slack/own");
      await screen.findByRole("button", {
        name: say("Save and start", "保存并启动"),
      });
      expect(page()).toContain(
        say(
          "When you save, your own app takes over. In each channel, type /invite @HartMesh once more.",
          "保存后将由自己的应用接管。请在每个频道中再次输入 /invite @HartMesh。",
        ),
      );
      cleanup();
      place.apps = [slack()];
      open();
      await press(OWN);
      expect(path()).toBe("company/slack/own");
      expect(heading()).toBe(say("Set up Slack", "设置 Slack"));
      expect(page()).toContain(
        say(
          "When you save, your own app takes over. Everyone stays connected if your app is in the same workspace. In each channel, type /invite @HartMesh once more.",
          "保存后将由自己的应用接管。如果该应用属于同一工作区，所有人保持连接。请在每个频道中再次输入 /invite @HartMesh。",
        ),
      );
      expect(
        screen.queryByRole("button", {
          name: say("Remove the keys", "移除密钥"),
        }),
      ).toBeNull();
      fireEvent.click(
        button(say("Back to the simple way", "返回更简单的方式")),
      );
      expect(path()).toBe(SETUP);
      expect(page()).toContain(HERE);
    });

    it("blames no keys where an own app is not offered any more", async () => {
      place.apps = [slack()];
      place.answers[SAVE] = refuses("way-not-offered");
      open("company/slack/own");
      const save = await screen.findByRole("button", {
        name: say("Save and start", "保存并启动"),
      });
      fireEvent.submit((save as HTMLButtonElement).form!);
      expect((await screen.findByRole("alert")).textContent).toBe(
        say(
          "The keys were not saved, because an app of your own can't be used here any more. Ask Harbor.",
          "密钥未保存，因为这里已不能再使用自己的应用。请咨询Harbor。",
        ),
      );
    });

    it("promises no start by a save while Slack is switched off", async () => {
      place.apps = [down({}, undefined, { switched_on: false })];
      open("company/slack/own");
      await screen.findByRole("button", { name: say("Save", "保存") });
    });

    it.each(["ended", "stopped"] as const)(
      "calls the way back a simple one only where it works: %s",
      async (state) => {
        place.apps = [
          down({ state, removed: state === "stopped" }, "app-ended"),
        ];
        open("company/slack/own");
        await press(say("Back", "返回"));
        expect(path()).toBe(SETUP);
      },
    );

    it("does not take a lost save for done while the provider's app runs", async () => {
      place.apps = [slack()];
      place.answers[SAVE] = loses;
      open("company/slack/own");
      await screen.findByRole("button", {
        name: say("Save and start", "保存并启动"),
      });
      const field = document.querySelector("input")!;
      fireEvent.change(field, { target: { value: "made-up" } });
      fireEvent.submit(field.form!);
      await screen.findByText(
        say(
          "The key change could not be confirmed. Check the app and try again.",
          "无法确认密钥是否已更改。请检查应用并重试。",
        ),
      );
      expect(path()).toBe("company/slack/own");
      // The next one is stored, and its answer lost as well.
      place.answers[SAVE] = () => {
        place.apps = [own()];
        return loses();
      };
      fireEvent.submit(field.form!);
      await waitFor(() => expect(path()).toBe("company/slack/ready"));
    });

    it("says that it was not added again", async () => {
      told = "declined";
      place.apps = [down({ removed: true }, "app-removed")];
      open(SETUP, true);
      expect((await screen.findByRole("alert")).textContent).toBe(
        say(
          "Slack was not added. You pressed Cancel there.",
          "未添加 Slack。你在 Slack 中点击了取消。",
        ),
      );
      button(ADD);
      fireEvent.click(button(ADD));
      await waitFor(() => expect(opened).toEqual([THERE]));
    });

    it.each([
      ["a line that is back", () => down({}, "line-down"), LINE],
      ["an app that is back", () => down({ state: "ended" }), NOT_USED],
      ["an app added elsewhere", () => down({ removed: true }), ADD],
    ])("notices by itself %s", async (_, entry, before) => {
      rs.useFakeTimers({ shouldAdvanceTime: true });
      try {
        place.apps = [entry()];
        open();
        await waitFor(() => expect(page()).toContain(before));
        place.apps = [slack()];
        await act(() => rs.advanceTimersByTimeAsync(6_000));
        await waitFor(() => expect(page()).toContain(HERE));
        expect(page()).not.toContain(before);
        // It runs: nothing more is asked.
        const reads = calls(DIRECTORY);
        await act(() => rs.advanceTimersByTimeAsync(12_000));
        expect(calls(DIRECTORY)).toBe(reads);
      } finally {
        closeChannels();
        rs.useRealTimers();
      }
    });

    it("closes with Done", async () => {
      place.apps = [slack()];
      open("company");
      await press(say("Details: Slack", "详情：Slack"));
      await press(DONE);
      await waitFor(() => expect(path()).toBe("company"));
    });
  });

  describe(`the simpler way, Chinese ${zh}`, () => {
    const SIMPLER = say("There is a simpler way", "有更简单的方式");
    const SWITCH = say("Switch", "切换");
    const GO = say("Go on to Slack", "前往 Slack");
    const question = () =>
      screen.findByRole("dialog", {
        name: say("Switch to the simpler way?", "切换到更简单的方式？"),
      });

    it("is offered above the keys, asks, and leads to Slack", async () => {
      place.apps = [own()];
      open();
      await screen.findByRole("button", { name: SWITCH });
      expect(heading()).toBe(say("Change the Slack keys", "更改 Slack 的密钥"));
      await press(SWITCH);
      expect(page()).toContain(
        SIMPLER +
          say(
            "No keys to look after. Everyone stays connected.",
            "无需管理密钥。所有人保持连接。",
          ),
      );
      const asked = await question();
      expect(asked.textContent).toContain(
        say(
          "Everyone stays connected. In each channel, type /invite @HartMesh once more.",
          "所有人保持连接。请在每个频道中再次输入 /invite @HartMesh。",
        ),
      );
      expect(within(asked).getByText("/invite @HartMesh").tagName).toBe(
        "STRONG",
      );
      fireEvent.click(within(asked).getByRole("button", { name: CANCEL }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(calls(SIGN_IN)).toBe(0);
      await press(SWITCH);
      fireEvent.click(
        within(await question()).getByRole("button", { name: GO }),
      );
      await waitFor(() => expect(opened).toEqual([THERE]));
      button(say("Opening Slack…", "正在打开 Slack…"));
    });

    it("promises nobody anything where no account is connected", async () => {
      place.apps = [{ ...own(), connected_count: 0 }];
      open();
      await press(SWITCH);
      expect(page()).not.toContain(say("Everyone stays", "所有人保持"));
      expect((await question()).textContent).not.toContain(
        say("Everyone stays", "所有人保持"),
      );
    });

    it("is marked while nobody has tried it", async () => {
      place.apps = [own({ tested: false })];
      open();
      await screen.findByText(say("Not tested yet", "尚未测试"));
    });

    it.each(["stopped", "ended"] as const)(
      "is not offered while the provider's app is %s",
      async (state) => {
        place.apps = [own({ state })];
        open();
        await screen.findByRole("button", { name: say("Save", "保存") });
        expect(screen.queryByText(SIMPLER)).toBeNull();
      },
    );

    it("keeps the question where Slack cannot be reached", async () => {
      place.apps = [own()];
      place.answers[SIGN_IN] = refuses("sign-in-unreachable", 502);
      open();
      await press(SWITCH);
      const asked = await question();
      fireEvent.click(within(asked).getByRole("button", { name: GO }));
      expect((await within(asked).findByRole("alert")).textContent).toBe(
        say(
          "Slack cannot be added right now, so nothing was changed. Try again in a few minutes. If it goes on, tell Harbor.",
          "目前无法添加 Slack，因此未做任何更改。请几分钟后重试。如果问题持续，请告知 Harbor。",
        ),
      );
      within(asked).getByRole("button", { name: GO });
    });

    it.each(["sign-in-stopped", "way-not-offered"])(
      "goes with its question where the server says %s",
      async (reason) => {
        place.apps = [own()];
        place.answers[SIGN_IN] = refuses(reason);
        open();
        await press(SWITCH);
        fireEvent.click(
          within(await question()).getByRole("button", { name: GO }),
        );
        expect((await screen.findByRole("alert")).textContent).toBe(
          NOT_ADDED + ACCOUNTS + s + WHEN,
        );
        expect(screen.queryByRole("dialog")).toBeNull();
        expect(screen.queryByText(SIMPLER)).toBeNull();
        button(say("Save", "保存"));
        await waitFor(() => expect(document.activeElement!.tagName).toBe("H2"));
      },
    );

    it("says over the keys in use that nothing came of it", async () => {
      told = "declined";
      place.apps = [own()];
      open(SETUP, true);
      expect((await screen.findByRole("alert")).textContent).toBe(
        say(
          "Slack was not added. You pressed Cancel there.",
          "未添加 Slack。你在 Slack 中点击了取消。",
        ),
      );
      button(SWITCH);
    });
  });

  describe(`the way back to the old app, Chinese ${zh}`, () => {
    const question = () =>
      screen.findByRole("dialog", {
        name: say(
          "Switch back to your old Slack app?",
          "切换回旧的 Slack 应用？",
        ),
      });
    const went = () => {
      place.apps = [own()];
      return json({ outcome: "own" });
    };
    // Also true of an own app with other keys, which the list cannot tell apart.
    const RETURNED = say(
      "Slack uses your own app again.",
      "Slack 已重新使用自己的应用。",
    );
    const STAYS = say("Everyone stays connected.", "所有人保持连接。");
    const RECONNECT = say(
      "People who use HartMesh in Slack will have to connect their accounts again.",
      "在 Slack 中使用 HartMesh 的人需要重新连接自己的账号。",
    );
    const PLACES = say(
      "It is still in the channels it was in.",
      "它仍在原来的频道中。",
    );

    it.each([
      ["everybody stays", { back_keeps_accounts: true }, 4, STAYS + s + PLACES],
      ["not", { back_keeps_accounts: false }, 4, RECONNECT + s + PLACES],
      ["the server does not say", {}, 4, RECONNECT + s + PLACES],
      ["nobody is connected", { back_keeps_accounts: true }, 0, PLACES],
    ])(
      "says what becomes of the accounts: %s",
      async (_, offer, connected_count, text) => {
        place.apps = [slack({ kept: true, ...offer }, { connected_count })];
        open();
        await press(SWITCH_BACK);
        expect((await question()).querySelector("p")!.textContent).toBe(text);
      },
    );

    it("is not told where somebody else saved other keys", async () => {
      place.apps = [slack({ kept: true })];
      place.answers[BACK] = () => {
        went();
        return refuses("app-changed")();
      };
      open();
      await press(SWITCH_BACK);
      fireEvent.click(
        within(await question()).getByRole("button", { name: SWITCH_BACK }),
      );
      expect((await screen.findByRole("alert")).textContent).toBe(CHANGED);
      expect(path()).toBe(SETUP);
      expect(screen.queryByText(RETURNED)).toBeNull();
    });

    it("ends a code that nobody has used yet", async () => {
      storeTickets(mock.user.id, {
        slack: {
          code: "made-up",
          previous: [],
          attempt: "a",
          until: Date.now() + 60_000,
        },
      });
      place.apps = [slack({ kept: true })];
      place.answers[BACK] = went;
      open();
      await press(SWITCH_BACK);
      fireEvent.click(
        within(await question()).getByRole("button", { name: SWITCH_BACK }),
      );
      await screen.findByText(RETURNED);
      expect(loadTickets(mock.user.id)).toEqual({});
    });

    it("is told where only the first of two answers was lost", async () => {
      place.apps = [slack({ kept: true })];
      place.answers[BACK] = loses;
      open();
      await press(SWITCH_BACK);
      const asked = await question();
      fireEvent.click(within(asked).getByRole("button", { name: SWITCH_BACK }));
      await within(asked).findByRole("alert");
      place.answers[BACK] = () => {
        went();
        return refuses("app-changed")();
      };
      fireEvent.click(within(asked).getByRole("button", { name: SWITCH_BACK }));
      await screen.findByText(RETURNED);
    });

    it("is not told any more once a page was opened", async () => {
      place.apps = [slack({ kept: true })];
      place.answers[BACK] = went;
      open("company");
      await press(say("Details: Slack", "详情：Slack"));
      await press(SWITCH_BACK);
      fireEvent.click(
        within(await question()).getByRole("button", { name: SWITCH_BACK }),
      );
      await screen.findByText(RETURNED);
      await press(say("Change setup: Slack", "更改设置：Slack"));
      await screen.findByRole("button", { name: say("Save", "保存") });
      act(() => backFromChatApp());
      await screen.findByRole("button", {
        name: say("Change setup: Slack", "更改设置：Slack"),
      });
      expect(screen.queryByText(RETURNED)).toBeNull();
    });

    it("believes the server where somebody changed it back since", async () => {
      place.apps = [slack({ kept: true })];
      place.answers[BACK] = () => json({ outcome: "own" });
      open();
      await press(SWITCH_BACK);
      fireEvent.click(
        within(await question()).getByRole("button", { name: SWITCH_BACK }),
      );
      await screen.findByRole("button", {
        name: say("Details: Slack", "详情：Slack"),
      });
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(screen.queryByText(RETURNED)).toBeNull();
    });

    it.each(["stopped", "ended"] as const)(
      "says that nothing was done where Slack is gone and %s",
      async (state) => {
        place.apps = [slack({ kept: true, state })];
        place.answers[BACK] = () => {
          place.apps = [
            slack(
              { in_use: null, workspace: null, state },
              { configured: false, running: false, connected_count: 0 },
            ),
          ];
          return refuses("app-changed")();
        };
        open();
        await press(state === "ended" ? OLD : SWITCH_BACK);
        fireEvent.click(
          within(await question()).getByRole("button", { name: SWITCH_BACK }),
        );
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
        await quiet();
        expect(page()).toContain(NOT_ADDED);
        expect(page()).toContain(CHANGED);
        expect(path()).toBe(SETUP);
      },
    );

    it.each([
      [
        "in use",
        () => slack({ kept: true, back_keeps_accounts: true }),
        SWITCH_BACK,
      ],
      [
        "ended",
        () =>
          down(
            { kept: true, state: "ended", back_keeps_accounts: true },
            "app-ended",
          ),
        OLD,
      ],
    ])("asks, and changes over: %s", async (_, entry, link) => {
      place.apps = [entry()];
      place.answers[BACK] = went;
      open("company");
      await press(say("Details: Slack", "详情：Slack"));
      await press(link);
      const asked = await question();
      expect(asked.textContent).toContain(
        say(
          "Everyone stays connected. It is still in the channels it was in.",
          "所有人保持连接。它仍在原来的频道中。",
        ),
      );
      expect(calls(BACK)).toBe(0);
      fireEvent.click(within(asked).getByRole("button", { name: SWITCH_BACK }));
      await waitFor(() => expect(path()).toBe("company"));
      expect(sent).toEqual([{ use: "own" }]);
      await screen.findByText(RETURNED);
      expect(screen.queryByRole("dialog")).toBeNull();
      button(say("Change setup: Slack", "更改设置：Slack"));
    });

    // Then nothing is said about the provider's app any more.
    it.each([
      ["heard", () => json({ outcome: "own" })],
      ["lost", loses],
    ])("leaves an app that is not offered: %s", async (_, answer) => {
      place.apps = [
        down({ kept: true, state: "ended", own_offered: false }, "app-ended"),
      ];
      place.answers[BACK] = () => {
        place.apps = [app()];
        return answer();
      };
      open();
      await press(OLD);
      fireEvent.click(
        within(await question()).getByRole("button", { name: SWITCH_BACK }),
      );
      await screen.findByText(RETURNED);
      button(say("Change setup: Slack", "更改设置：Slack"));
    });

    it("takes a lost answer for what the list shows", async () => {
      place.apps = [slack({ kept: true })];
      place.answers[BACK] = () => {
        went();
        return loses();
      };
      open();
      await press(SWITCH_BACK);
      fireEvent.click(
        within(await question()).getByRole("button", { name: SWITCH_BACK }),
      );
      await screen.findByText(RETURNED);
    });

    it("reads again on Cancel after an answer was lost", async () => {
      place.apps = [slack({ kept: true })];
      place.answers[BACK] = loses;
      open();
      await press(SWITCH_BACK);
      const asked = await question();
      fireEvent.click(within(asked).getByRole("button", { name: SWITCH_BACK }));
      expect((await within(asked).findByRole("alert")).textContent).toBe(AGAIN);
      // It was stored after all, a moment later.
      went();
      fireEvent.click(within(asked).getByRole("button", { name: CANCEL }));
      await screen.findByText(RETURNED);
      expect(calls(BACK)).toBe(1);
    });

    it("stays where a lost answer was no change, also on Cancel", async () => {
      place.apps = [slack({ kept: true })];
      place.answers[BACK] = loses;
      open();
      await press(SWITCH_BACK);
      const asked = await question();
      fireEvent.click(within(asked).getByRole("button", { name: SWITCH_BACK }));
      await within(asked).findByRole("alert");
      const reads = calls(DIRECTORY);
      fireEvent.click(within(asked).getByRole("button", { name: CANCEL }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      await waitFor(() => expect(calls(DIRECTORY)).toBeGreaterThan(reads));
      await quiet();
      expect(path()).toBe(SETUP);
      expect(page()).toContain(HERE);
    });

    it("keeps the question while the page cannot tell", async () => {
      place.apps = [slack({ kept: true })];
      place.answers[BACK] = () => {
        went();
        place.answers[DIRECTORY] = loses;
        return loses();
      };
      open();
      await press(SWITCH_BACK);
      const asked = await question();
      fireEvent.click(within(asked).getByRole("button", { name: SWITCH_BACK }));
      expect((await within(asked).findByRole("alert")).textContent).toBe(AGAIN);
    });

    it.each([
      ["its keys were removed", () => slack()],
      [
        "Slack was disconnected",
        () =>
          slack(
            { in_use: null, workspace: null },
            { configured: false, running: false },
          ),
      ],
    ])("says that nothing was done where %s", async (_, now) => {
      place.apps = [slack({ kept: true })];
      place.answers[BACK] = () => {
        place.apps = [now()];
        return refuses("app-changed")();
      };
      open();
      await press(SWITCH_BACK);
      fireEvent.click(
        within(await question()).getByRole("button", { name: SWITCH_BACK }),
      );
      expect((await screen.findByRole("alert")).textContent).toBe(CHANGED);
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(path()).toBe(SETUP);
    });

    it("tells somebody who is no administrator any more", async () => {
      place.apps = [slack({ kept: true })];
      place.answers[BACK] = refuses("not-administrator", 403);
      open();
      await press(SWITCH_BACK);
      const asked = await question();
      fireEvent.click(within(asked).getByRole("button", { name: SWITCH_BACK }));
      expect((await within(asked).findByRole("alert")).textContent).toBe(
        say("Only an administrator can do this.", "只有管理员可以执行此操作。"),
      );
      // What the server shows them says nothing of whose app it is.
      place.apps = [app({ shared_app: undefined, connected_count: undefined })];
      fireEvent.click(within(asked).getByRole("button", { name: CANCEL }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      await quiet();
      expect(screen.queryByText(RETURNED)).toBeNull();
    });
  });

  describe(`the keys of the old app, Chinese ${zh}`, () => {
    const GONE = say(
      "The keys of the old app are removed.",
      "旧应用的密钥已移除。",
    );
    const drop = () => {
      place.apps = [slack()];
      return done();
    };

    it("are removed, and the provider's app stays", async () => {
      place.apps = [slack({ kept: true })];
      place.answers[REMOVE] = drop;
      open();
      await press(DROP);
      button(say("Removing…", "正在移除…"));
      expect((await screen.findByText(GONE)).closest("[role=status]")).not.toBe(
        null,
      );
      expect(screen.queryByText(KEPT)).toBeNull();
      // Nothing to press comes to stand where the pointer still is.
      expect(buttons()).toEqual([DONE, LEAVE]);
      expect(page()).toContain(HERE);
      expect(document.activeElement!.tagName).toBe("H2");
      expect(calls(REMOVE)).toBe(1);
    });

    it("are removed also where the answer was lost", async () => {
      place.apps = [slack({ kept: true })];
      place.answers[REMOVE] = () => {
        void drop();
        return loses();
      };
      open();
      await press(DROP);
      await screen.findByText(GONE);
    });

    it("stay where that did not work", async () => {
      place.apps = [slack({ kept: true })];
      place.answers[REMOVE] = loses;
      open();
      await press(DROP);
      expect((await screen.findByRole("alert")).textContent).toBe(
        say(
          "The keys could not be removed. Try again.",
          "无法移除密钥。请重试。",
        ),
      );
      button(DROP);
      place.answers[REMOVE] = drop;
      fireEvent.click(button(DROP));
      await screen.findByText(GONE);
      expect(screen.queryByRole("alert")).toBeNull();
    });

    it("leave their room, so that nothing below comes under the pointer", async () => {
      rs.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(
        96,
      );
      place.apps = [slack({ kept: true })];
      place.answers[REMOVE] = drop;
      open();
      await press(DROP);
      const box = (await screen.findByText(GONE)).parentElement!;
      expect(box.style.minHeight).toBe("96px");
    });

    it("ask nobody to try again who is no administrator any more", async () => {
      place.apps = [slack({ kept: true })];
      place.answers[REMOVE] = refuses("not-administrator", 403);
      open();
      await press(DROP);
      expect((await screen.findByRole("alert")).textContent).toBe(
        say("Only an administrator can do this.", "只有管理员可以执行此操作。"),
      );
    });

    it("are not said to be removed where the old app is used again", async () => {
      place.apps = [slack({ kept: true })];
      place.answers[REMOVE] = () => {
        place.apps = [own()];
        return refuses("app-changed")();
      };
      open();
      await press(DROP);
      expect((await screen.findByRole("alert")).textContent).toBe(CHANGED);
      button(say("Save", "保存"));
      await waitFor(() => expect(document.activeElement!.tagName).toBe("H2"));
    });
  });

  describe(`disconnecting, Chinese ${zh}`, () => {
    const question = () =>
      screen.findByRole("dialog", {
        name: say("Disconnect Slack?", "断开 Slack？"),
      });
    const gone = () => {
      place.apps = [
        slack(
          { in_use: null, workspace: null },
          { configured: false, running: false, connected_count: 0 },
        ),
      ];
      place.accounts = [];
      return done();
    };
    const PAUSE = say(
      "To stop for a while, switch Slack off instead.",
      "如需暂停，请改为关闭 Slack。",
    );
    const OUT = say(
      "Slack is disconnected, and so is every account.",
      "Slack 已断开，所有账号也已断开连接。",
    );
    const OUT_ALONE = say("Slack is disconnected.", "Slack 已断开。");
    const KEYS = say(
      "The old app's keys are removed too.",
      "旧应用的密钥也会移除。",
    );
    const LEAVES = {
      0: say(
        "HartMesh leaves your company's Slack.",
        "HartMesh 将离开贵公司的 Slack。",
      ),
      1: say(
        "HartMesh leaves your company's Slack, and the connected account is disconnected.",
        "HartMesh 将离开贵公司的 Slack，已连接的 1 个账号将断开连接。",
      ),
      4: say(
        "HartMesh leaves your company's Slack, and all 4 accounts are disconnected.",
        "HartMesh 将离开贵公司的 Slack，全部 4 个账号将断开连接。",
      ),
    };
    const CHATS = say("Conversations stay in Chats.", "对话仍保留在“对话”中。");

    for (const count of [0, 1, 4] as const)
      it(`says what goes, with ${count} accounts`, async () => {
        const kept = count === 4;
        place.apps = [slack({ kept }, { connected_count: count })];
        place.answers[DISCONNECT] = gone;
        open("company");
        await press(say("Details: Slack", "详情：Slack"));
        await press(LEAVE);
        const asked = await question();
        expect(
          [...asked.querySelectorAll("p")].map((x) => x.textContent),
        ).toEqual([LEAVES[count] + s + CHATS + (kept ? s + KEYS : ""), PAUSE]);
        expect(calls(DISCONNECT)).toBe(0);
        fireEvent.click(within(asked).getByRole("button", { name: LEAVE }));
        await screen.findByText(count ? OUT : OUT_ALONE);
        expect(path()).toBe("company");
        button(say("Set up: Slack", "设置：Slack"));
        await waitFor(() => expect(document.activeElement!.tagName).toBe("H2"));
      });

    it.each([
      [
        "removed",
        () => down({ removed: true }, "app-removed"),
        say("All 4 accounts are disconnected.", "全部 4 个账号将断开连接。"),
      ],
      [
        "removed, one account",
        () => down({ removed: true }, "app-removed", { connected_count: 1 }),
        say(
          "The connected account is disconnected.",
          "已连接的 1 个账号将断开连接。",
        ),
      ],
      ["ended", () => down({ state: "ended" }, "app-ended"), LEAVES[4]],
      [
        "switched off",
        () => down({}, undefined, { switched_on: false }),
        LEAVES[4],
      ],
    ])("says only what is true where it is %s", async (_, entry, first) => {
      place.apps = [entry()];
      open();
      await press(LEAVE);
      const asked = await question();
      expect(
        [...asked.querySelectorAll("p")].map((x) => x.textContent),
      ).toEqual([first + s + CHATS]);
    });

    it("deletes nothing where the provider's side does not answer", async () => {
      place.apps = [slack()];
      place.answers[DISCONNECT] = refuses("sign-in-unreachable", 502);
      open();
      await press(LEAVE);
      const asked = await question();
      fireEvent.click(within(asked).getByRole("button", { name: LEAVE }));
      expect((await within(asked).findByRole("alert")).textContent).toBe(
        say(
          "Slack could not be disconnected right now, so nothing was changed. Try again in a few minutes. If it goes on, tell Harbor.",
          "目前无法断开 Slack，因此未做任何更改。请几分钟后重试。如果问题持续，请告知 Harbor。",
        ),
      );
      place.answers[DISCONNECT] = gone;
      fireEvent.click(within(asked).getByRole("button", { name: LEAVE }));
      await screen.findByText(OUT);
    });

    it("takes a lost answer for what the list shows", async () => {
      place.apps = [slack()];
      place.answers[DISCONNECT] = () => {
        gone();
        return loses();
      };
      open();
      await press(LEAVE);
      fireEvent.click(
        within(await question()).getByRole("button", { name: LEAVE }),
      );
      await screen.findByText(OUT);
    });

    it("reads again on Cancel after an answer was lost", async () => {
      place.apps = [slack()];
      place.answers[DISCONNECT] = loses;
      open();
      await press(LEAVE);
      const asked = await question();
      fireEvent.click(within(asked).getByRole("button", { name: LEAVE }));
      expect((await within(asked).findByRole("alert")).textContent).toBe(AGAIN);
      gone();
      fireEvent.click(within(asked).getByRole("button", { name: CANCEL }));
      await screen.findByText(OUT);
      expect(calls(DISCONNECT)).toBe(1);
    });

    it("says that nothing was done where somebody else uses the old app", async () => {
      place.apps = [slack({ kept: true })];
      place.answers[DISCONNECT] = () => {
        place.apps = [own()];
        return refuses("app-changed")();
      };
      open();
      await press(LEAVE);
      fireEvent.click(
        within(await question()).getByRole("button", { name: LEAVE }),
      );
      expect((await screen.findByRole("alert")).textContent).toBe(CHANGED);
      expect(path()).toBe(SETUP);
    });

    // Done, and somebody else has set Slack up before the list was read.
    it.each([
      [
        "with their own app",
        own,
        say("Change setup: Slack", "更改设置：Slack"),
      ],
      ["again", () => slack(), say("Details: Slack", "详情：Slack")],
    ])("claims nothing false once Slack is set up %s", async (_, now, row) => {
      place.apps = [slack({ kept: true })];
      place.answers[DISCONNECT] = () => {
        place.apps = [now()];
        return done();
      };
      open();
      await press(LEAVE);
      fireEvent.click(
        within(await question()).getByRole("button", { name: LEAVE }),
      );
      await screen.findByRole("button", { name: row });
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(screen.queryByText(CHANGED)).toBeNull();
      expect(screen.queryByText(OUT)).toBeNull();
    });

    it("waits as long as the server may take", async () => {
      rs.useFakeTimers({ shouldAdvanceTime: true });
      try {
        place.apps = [slack()];
        place.answers[DISCONNECT] = () =>
          new Promise<Response>((resolve) =>
            setTimeout(() => resolve(gone()), 70_000),
          );
        open();
        await press(LEAVE);
        const asked = await question();
        fireEvent.click(within(asked).getByRole("button", { name: LEAVE }));
        await act(() => rs.advanceTimersByTimeAsync(69_000));
        expect(within(asked).queryByRole("alert")).toBeNull();
        await act(() => rs.advanceTimersByTimeAsync(2_000));
        await screen.findByText(OUT);
      } finally {
        closeChannels();
        rs.useRealTimers();
      }
    });

    it("believes the answer where the list cannot be read", async () => {
      place.apps = [slack()];
      place.answers[DISCONNECT] = () => {
        gone();
        place.answers[DIRECTORY] = loses;
        return done();
      };
      open();
      await press(LEAVE);
      fireEvent.click(
        within(await question()).getByRole("button", { name: LEAVE }),
      );
      await screen.findByText(OUT);
      button(say("Set up: Slack", "设置：Slack"));
    });
  });

  describe(`somebody who is no administrator, Chinese ${zh}`, () => {
    const member = (entry: ChannelProvider, at: string) => {
      mock.user.system_role = "user";
      place.admin = false;
      place.accounts = [account()];
      // The server keeps both from them.
      delete entry.shared_app;
      delete entry.reason;
      place.apps = [entry];
      openChannels(at, { zh, admin: false });
    };
    const STOPPED = say("Not working at the moment", "暂时无法使用");
    it.each([
      ["removed", () => down({ removed: true }, "app-removed"), STOPPED],
      ["ended", () => down({ state: "ended" }, "app-ended"), STOPPED],
      ["down", () => down({}, "line-down"), STOPPED],
      [
        "not offered any more",
        () => down({ state: "ended" }, "app-ended", { enabled: false }),
        STOPPED,
      ],
      ["working", () => slack(), say("1 account connected", "已连接 1 个账号")],
      [
        "switched off",
        () => down({}, undefined, { switched_on: false }),
        say("Switched off", "已关闭"),
      ],
    ])("reads today's words where it is %s", async (name, entry, state) => {
      member(entry(), "");
      const row = await screen.findByRole("button", { name: /Slack/ });
      await waitFor(() => expect(row.textContent).toContain(state));
      expect(page()).not.toContain("Harbor");
      closeChannels();
      member(entry(), "slack");
      await quiet();
      const text = page();
      expect(text).not.toContain("Harbor");
      if (state === STOPPED)
        expect(text).toContain(say("Ask an administrator", "请咨询管理员"));
      expect(text).not.toContain(LEAVE);
      closeChannels();
      // Its page for administrators is none of theirs.
      member(entry(), SETUP);
      await quiet();
      expect(page()).not.toContain(HERE);
      expect(page()).not.toContain("Harbor");
      expect(name).toBeTruthy();
      expect(place.calls.join()).not.toContain(APP);
    });
  });
}

describe("what asks for attention", () => {
  const Mark = () => <output>{useAttention().channels ?? "nothing"}</output>;
  it.each([
    ["removed", () => down({ removed: true }, "app-removed"), true],
    ["ended", () => down({ state: "ended" }, "app-ended"), true],
    [
      "not offered any more",
      () => down({ state: "ended" }, "app-ended", { enabled: false }),
      true,
    ],
    ["a line that is down", () => down({}, "line-down"), false],
    ["a line that is only just down", () => down({}), false],
    [
      "switched off",
      () => down({ removed: true }, undefined, { switched_on: false }),
      false,
    ],
    [
      "the own app that stopped",
      () => ({ ...own(), running: false, connectable: false }),
      true,
    ],
  ])("%s", async (_, entry, marked) => {
    place.apps = [entry()];
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <I18nContext.Provider
          value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
        >
          <Mark />
        </I18nContext.Provider>
      </QueryClientProvider>,
    );
    await waitFor(() => {
      const read = client.getQueryState(channelProviderQueryKey);
      expect(read?.status).toBe("success");
    });
    // What was read is shown by the end of this.
    await act(async () => undefined);
    expect(screen.getByRole("status").textContent.includes("Slack")).toBe(
      marked,
    );
    cleanup();
    client.clear();
    openChannels("");
    await screen.findByText("Apps for the company");
    await quiet();
    expect(page().includes("attention")).toBe(marked);
  });
});

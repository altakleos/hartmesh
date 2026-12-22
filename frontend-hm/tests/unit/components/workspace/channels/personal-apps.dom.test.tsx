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
  user: { id: "member-1", system_role: "user", permissions: [] as string[] },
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

import { fetch } from "@/core/api/fetcher";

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
  rs.mocked(fetch).mockImplementation((...args) =>
    place.fetch(...(args as Parameters<typeof globalThis.fetch>)),
  );
});
afterEach(closeChannels);

const text = () => document.body.textContent ?? "";
const as = (admin: boolean) => {
  place.admin = admin;
  auth.user = {
    id: admin ? "admin-1" : "member-1",
    system_role: admin ? "admin" : "user",
    permissions: [],
  };
};
const OFF = { switched_on: false, running: false, connectable: false };
const KEYLESS = { ...OFF, configured: false };
const pause = () => {
  Object.assign(place.apps[0]!, OFF);
};
const ticket = () =>
  sessionStorage.setItem(
    "pendingChatCodes",
    JSON.stringify({
      owner: auth.user.id,
      codes: {
        slack: {
          code: "Ab_-0123456789abcdefgh",
          previous: [],
          attempt: "receipt",
          until: Date.now() + 600_000,
        },
      },
    }),
  );

for (const zh of [false, true])
  for (const admin of [false, true]) {
    const say = (en: string, cn: string) => (zh ? cn : en);
    const company = () =>
      screen.queryByRole("button", {
        name: say("Apps for the company", "公司的应用"),
      });
    /** Nobody who can switch an app on is sent to somebody else. */
    const ends = (ask: string) => {
      // Who is told to ask nobody is not left with an empty line instead.
      expect(
        [...document.querySelectorAll(".bg-warn-bg p")].filter(
          (line) => !line.textContent,
        ),
      ).toEqual([]);
      if (admin) {
        expect(text()).not.toMatch(
          /Ask an administrator|管理员开启|咨询管理员/,
        );
        expect(company()).toBeTruthy();
      } else {
        expect(text()).toContain(ask);
        expect(company()).toBeNull();
      }
    };
    const open = (path: string) => openChannels(path, { zh, admin });

    describe(`a person's apps, administrator ${admin}, Chinese ${zh}`, () => {
      it("keeps a switched off app in the list only for an account in it", async () => {
        as(admin);
        place.apps = [
          app(OFF),
          app({ ...OFF, provider: "qq", display_name: "QQ" }),
          app({ provider: "wecom", display_name: "WeCom" }),
        ];
        place.accounts = [account()];
        open("");
        const slack = await screen.findByRole("button", { name: /^Slack/ });
        expect(slack.textContent).toContain(
          `Slack${say("Switched off", "已关闭")}`,
        );
        screen.getByRole("button", { name: /^WeCom/ });
        expect(screen.queryByRole("button", { name: /^QQ/ })).toBeNull();
      });

      it("lists a paused Telegram only for somebody with a bot", async () => {
        as(admin);
        place.apps = [app()];
        place.telegram = PAUSED;
        place.summary = summary({ switched_on: false });
        open("");
        await screen.findByRole("button", { name: /^Slack/ });
        expect(screen.queryByRole("button", { name: /^Telegram/ })).toBeNull();
        closeChannels();
        place.bots = [bot()];
        open("");
        await screen.findByRole("button", { name: /^Telegram/ });
      });

      it("explains an app with an account that is switched off", async () => {
        as(admin);
        place.apps = [app(OFF)];
        place.accounts = [account()];
        open("slack");
        await screen.findByText(
          say(
            "Slack is switched off for your company.",
            "你的公司已关闭 Slack。",
          ),
        );
        await waitFor(() =>
          expect(text()).toContain(
            say(
              "Your account is kept, and works again when it is switched on.",
              "你的账号会保留，开启后即可恢复使用。",
            ),
          ),
        );
        ends(
          say("Ask an administrator to switch it on.", "请联系管理员开启。"),
        );
        screen.getByRole("button", { name: say("Disconnect", "断开连接") });
        expect(
          screen.queryByRole("button", { name: /Connect Slack|连接 Slack/ }),
        ).toBeNull();
      });

      it("disconnects an account while the app is switched off", async () => {
        as(admin);
        place.apps = [app(OFF)];
        place.accounts = [account()];
        place.answers["DELETE /api/channels/connections/first"] = () => {
          place.accounts = [];
          return new Response(null, { status: 204 });
        };
        open("slack");
        const label = say("Disconnect", "断开连接");
        fireEvent.click(await screen.findByRole("button", { name: label }));
        fireEvent.click(
          within(screen.getByRole("dialog")).getByRole("button", {
            name: label,
          }),
        );
        await screen.findByText(
          say("Robin Vale is disconnected.", "Robin Vale 已断开连接。"),
        );
      });

      it("explains an app without an account that is switched off", async () => {
        as(admin);
        place.apps = [app(OFF)];
        open("slack");
        await screen.findByText(
          say(
            "Slack is switched off for your company.",
            "你的公司已关闭 Slack。",
          ),
        );
        expect(text()).not.toMatch(/is kept|会保留/);
        ends(
          say("Ask an administrator to switch it on.", "请联系管理员开启。"),
        );
      });

      it("explains an app without keys", async () => {
        as(admin);
        place.apps = [
          app({ ...KEYLESS, provider: "wecom", display_name: "WeCom" }),
          app(),
        ];
        open("wecom");
        await screen.findByText(
          say("WeCom is not set up here.", "WeCom 尚未在此设置。"),
        );
        expect(screen.getByRole("heading", { level: 2 }).textContent).toBe(
          "WeCom",
        );
        ends(say("Ask an administrator.", "请咨询管理员。"));
      });

      it("explains an app that is on and does not run", async () => {
        as(admin);
        place.apps = [app({ running: false })];
        place.accounts = [account()];
        open("slack");
        await screen.findByText(
          say("Slack is not working at the moment.", "Slack 暂时无法使用。"),
        );
        ends(say("Ask an administrator.", "请咨询管理员。"));
      });

      it("ends the wait for a code when the app is switched off", async () => {
        as(admin);
        ticket();
        place.apps = [app()];
        open("slack/connect");
        await screen.findByText(/connect Ab_-0123456789abcdefgh/);
        pause();
        await act(() =>
          queries().refetchQueries({ queryKey: ["channelProviders"] }),
        );
        await screen.findByText(
          say(
            "Slack was switched off for your company.",
            "你的公司已关闭 Slack。",
          ),
        );
        await waitFor(() =>
          expect(text()).toContain(
            say("Nothing was connected.", "未连接任何账号。"),
          ),
        );
        ends(say("Ask an administrator.", "请咨询管理员。"));
        expect(text()).not.toContain("Ab_-0123456789abcdefgh");
        expect(sessionStorage.getItem("pendingChatCodes")).toBeNull();
        const receipt = "/api/channels/slack/connect/receipt";
        const asked = place.reads(receipt);
        await new Promise((resolve) => setTimeout(resolve, 2_300));
        expect(place.reads(receipt)).toBe(asked);
      });

      it("ends the wait for a code when the keys are removed", async () => {
        as(admin);
        ticket();
        place.apps = [app()];
        open("slack/connect");
        await screen.findByText(/connect Ab_-0123456789abcdefgh/);
        Object.assign(place.apps[0]!, KEYLESS);
        await act(() =>
          queries().refetchQueries({ queryKey: ["channelProviders"] }),
        );
        await screen.findByText(
          say("This code no longer works.", "此验证码已失效。"),
        );
        await waitFor(() =>
          expect(text()).toContain(
            say(
              "Slack is not set up here any more, so nothing was connected.",
              "Slack 已不在此设置，因此未连接任何账号。",
            ),
          ),
        );
        ends(say("Ask an administrator.", "请咨询管理员。"));
        expect(sessionStorage.getItem("pendingChatCodes")).toBeNull();
      });

      it("says so when every app is switched off", async () => {
        as(admin);
        place.apps = [app(OFF)];
        place.telegram = PAUSED;
        place.summary = summary({ switched_on: false });
        open("");
        await screen.findByText(
          admin
            ? say(
                "Every chat app is switched off. Switch one on under “Apps for the company”.",
                "所有聊天应用都已关闭。请在“公司的应用”中开启。",
              )
            : say(
                "No chat app is available here at the moment. Ask an administrator.",
                "目前没有可用的聊天应用。请咨询管理员。",
              ),
        );
      });

      it("explains a Telegram that an administrator paused", async () => {
        as(admin);
        place.apps = [app()];
        place.telegram = PAUSED;
        place.summary = summary({ switched_on: false });
        for (const kept of [false, true]) {
          place.bots = kept ? [bot()] : [];
          open("telegram");
          const notice = await screen.findByTestId("telegram-notice");
          await waitFor(() =>
            expect(/Your bots are kept|机器人会保留/.test(text())).toBe(kept),
          );
          expect(notice.textContent).toContain(
            say(
              "Telegram is switched off for your company.",
              "你的公司已关闭 Telegram。",
            ),
          );
          expect(text()).not.toContain("Harbor");
          expect(
            screen.queryByRole("button", {
              name: /Connect Telegram|连接 Telegram/,
            }),
          ).toBeNull();
          ends(
            say(
              "Ask an administrator to switch Telegram on.",
              "请联系管理员开启 Telegram。",
            ),
          );
          if (kept)
            screen.getByRole("button", {
              name: say("Disconnect all bots", "断开所有机器人"),
            });
          closeChannels();
        }
      });
    });
  }

it("leads an administrator from a stopped app to the company's list", async () => {
  as(true);
  place.apps = [app({ running: false })];
  openChannels("slack");
  fireEvent.click(
    await screen.findByRole("button", { name: "Apps for the company" }),
  );
  await screen.findByRole("switch", {
    name: "Switch Slack on for the company",
  });
});

it("notices the switch by itself while a code is waiting", async () => {
  as(false);
  ticket();
  place.apps = [app()];
  rs.useFakeTimers({ shouldAdvanceTime: true });
  try {
    openChannels("slack/connect", { admin: false });
    await screen.findByText(/connect Ab_-0123456789abcdefgh/);
    pause();
    await act(() => rs.advanceTimersByTimeAsync(6_000));
    await screen.findAllByText("Slack was switched off for your company.");
  } finally {
    closeChannels();
    rs.useRealTimers();
  }
});

it("does not lose an account that connected just before the switch", async () => {
  as(false);
  ticket();
  place.apps = [app()];
  openChannels("slack/connect", { admin: false });
  await screen.findByText(/connect Ab_-0123456789abcdefgh/);
  place.receipt = "first";
  place.accounts = [account()];
  pause();
  await act(() => queries().refetchQueries({ queryKey: ["channelProviders"] }));
  await waitFor(() => expect(text()).toContain("Connected: Robin Vale."));
  expect(text()).not.toContain("Nothing was connected");
});

it("does not say no app is available while the accounts are still read", async () => {
  as(false);
  place.telegram = null;
  place.apps = [app(OFF)];
  let release!: () => void;
  const held = new Promise<void>((resolve) => (release = resolve));
  place.answers["GET /api/channels/connections"] = async () => {
    await held;
    return Response.json({ connections: [] });
  };
  openChannels("", { admin: false });
  await waitFor(() =>
    expect(queries().getQueryData(["channelProviders"])).toBeTruthy(),
  );
  await act(() => Promise.resolve());
  expect(text()).not.toContain("No chat app is available");
  release();
  await screen.findByText(/No chat app is available/);
});

it.each([false, true])(
  "does not claim that nothing was connected when that is unknown, administrator %s",
  async (admin) => {
    as(admin);
    ticket();
    place.apps = [app()];
    openChannels("slack/connect", { admin });
    await screen.findByText(/connect Ab_-0123456789abcdefgh/);
    place.answers["GET /api/channels/slack/connect/receipt"] = () =>
      new Response("{}", { status: 500 });
    pause();
    await act(() =>
      queries().refetchQueries({ queryKey: ["channelProviders"] }),
    );
    await screen.findAllByText("Slack was switched off for your company.");
    await waitFor(() =>
      expect(sessionStorage.getItem("pendingChatCodes")).toBeNull(),
    );
    expect(text()).not.toContain("Nothing was connected");
    expect(text().includes("Ask an administrator.")).toBe(!admin);
    // Nothing to say to an administrator, so no empty line stands there.
    expect(
      [...document.querySelectorAll(".bg-warn-bg p")].filter(
        (line) => !line.textContent,
      ),
    ).toEqual([]);
  },
);

it("keeps the texts of a Telegram the provider switched off", async () => {
  as(true);
  place.telegram = PROVIDER_OFF;
  place.bots = [bot()];
  openChannels("telegram");
  const notice = await screen.findByTestId("telegram-notice");
  await waitFor(() =>
    expect(notice.textContent).toContain("Your bots are kept"),
  );
  expect(notice.textContent).toContain("Ask Harbor to switch Telegram on.");
  expect(
    within(notice).queryByRole("button", { name: "Apps for the company" }),
  ).toBeNull();
});

it("follows the pause that the list of bots reports first", async () => {
  as(false);
  place.apps = [app()];
  place.telegram = READY;
  place.bots = [bot()];
  openChannels("telegram", { admin: false });
  await screen.findByText("Connected as Rosa");
  place.telegram = PAUSED;
  place.summary = summary({ switched_on: false });
  await act(() => queries().refetchQueries({ queryKey: ["telegram-bots"] }));
  await screen.findByText(/Telegram is switched off for your company/);
});

it("does not call every app unavailable when the accounts cannot be read", async () => {
  as(false);
  place.telegram = null;
  place.apps = [app(OFF)];
  place.answers["GET /api/channels/connections"] = () =>
    new Response("{}", { status: 500 });
  openChannels("", { admin: false });
  await screen.findByText("The apps could not be loaded.");
  expect(text()).not.toMatch(/No chat app is available|is switched off/);
});

it.each(["constructor", "toString"])(
  "shows the apps for an address that names no app, %s",
  async (path) => {
    as(false);
    place.apps = [app()];
    openChannels(path, { admin: false });
    await screen.findByRole("button", { name: /^Slack/ });
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe(
      "Settings",
    );
  },
);

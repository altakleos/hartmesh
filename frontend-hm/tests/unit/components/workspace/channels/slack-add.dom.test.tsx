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
const mock = rs.hoisted(() => ({
  user: { id: "admin-1", system_role: "admin", permissions: [] as string[] },
  toast: rs.fn(),
  seen: ["", new URLSearchParams()] as [string, URLSearchParams],
}));
rs.mock("sonner", () => ({ toast: mock.toast }));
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

import {
  backFromChatApp,
  replaceChatApp,
} from "@/components/workspace/settings/settings-dialog-store";
import { fetch } from "@/core/api/fetcher";
import type { ChannelProvider, SharedChatApp } from "@/core/channels/types";

import {
  account,
  app,
  closeChannels,
  Installation,
  openChannels,
} from "./support";

const shared = (changes: Partial<SharedChatApp> = {}): SharedChatApp => ({
  in_use: null,
  workspace: null,
  state: "open",
  tested: true,
  own_offered: true,
  ...changes,
});
const fresh = (
  offer: Partial<SharedChatApp> = {},
  changes: Partial<ChannelProvider> = {},
) =>
  app({
    configured: false,
    running: false,
    switched_on: false,
    connected_count: 0,
    credential_values: {},
    shared_app: shared(offer),
    ...changes,
  });
const SIGN_IN = "POST /api/channels/slack/app/sign-in";
const RETURN = "GET /api/channels/slack/app/return";
const USE = "PUT /api/channels/slack/app";
const LEAVE = "DELETE /api/channels/slack/app/held/held-1";
const SETUP = "company/slack/setup";
const THERE = "https://sign-in.example.test/slack/authorize?state=made-up";

const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), { status });
const refuses =
  (reason: string, status = 409) =>
  () =>
    json({ detail: "hidden words", reason }, status);
const loses = () => Promise.reject(new TypeError("lost"));

let place: Installation;
let sent: unknown[];
let opened: string[];
/** What the server still has to tell. */
let told: string | null;
const MAPLE = { id: "T2", name: "Maple Works" };
let question: {
  id: string;
  workspace: typeof MAPLE;
  expires_at: string;
} | null;
const asked = () => ({
  id: "held-1",
  workspace: MAPLE,
  expires_at: "2026-12-23T12:00:00Z",
});
beforeEach(() => {
  mock.user.system_role = "admin";
  mock.toast.mockReset();
  place = new Installation();
  place.telegram = null;
  sent = [];
  opened = [];
  told = null;
  question = null;
  place.answers[RETURN] = () => {
    const returned = told && { outcome: told };
    told = null;
    return json({ returned, question });
  };
  place.answers[SIGN_IN] = () => json({ authorize_url: THERE });
  place.answers[LEAVE] = () => {
    question = null;
    return new Response(null, { status: 204 });
  };
  rs.mocked(fetch).mockImplementation(async (...args) => {
    const [url, init] = args as Parameters<typeof globalThis.fetch>;
    if (init?.method === "PUT" && typeof init.body === "string")
      sent.push(JSON.parse(init.body));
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
const heading = () => screen.getByRole("heading", { level: 2 }).textContent;
const path = () => new URLSearchParams(window.location.search).get("chat_app");
const calls = (key: string) => place.calls.filter((x) => x === key).length;

for (const zh of [false, true]) {
  const say = (en: string, cn: string) => (zh ? cn : en);
  const add = say("Add to Slack", "添加到 Slack");
  const instead = say(
    "Use your own Slack app instead",
    "改用自己的 Slack 应用",
  );
  const simple = say("Back to the simple way", "返回更简单的方式");
  const untested = say("Not tested yet", "尚未测试");
  const STOPPED = say(
    "HartMesh can't be added to Slack right now.",
    "目前无法将 HartMesh 添加到 Slack。",
  );
  const WHEN = say(
    "Ask Harbor when it comes back.",
    "请向 Harbor 询问何时恢复。",
  );
  const open = (at = SETUP, returning = false) =>
    openChannels(at, { zh, returning });

  describe(`the provider's app, Chinese ${zh}`, () => {
    it("is one sentence and one button", async () => {
      place.apps = [fresh()];
      open();
      await screen.findByRole("button", { name: add });
      expect(heading()).toBe(
        say("Add HartMesh to Slack", "将 HartMesh 添加到 Slack"),
      );
      expect(screen.getByText("Allow").tagName).toBe("STRONG");
      expect(screen.getByText("Allow").parentElement!.textContent).toBe(
        say(
          "Slack opens. Press Allow, and that's it.",
          "Slack 将打开。点击 Allow 即可。",
        ),
      );
      expect(document.querySelector("input")).toBeNull();
      expect(screen.queryByText(untested)).toBeNull();
      expect(screen.queryByRole("alert")).toBeNull();
    });

    it("says that nobody has tried it yet", async () => {
      place.apps = [fresh({ tested: false })];
      open();
      await screen.findByText(untested);
    });

    it("gives way to the company's own app and back", async () => {
      place.apps = [fresh()];
      open();
      fireEvent.click(await screen.findByRole("button", { name: instead }));
      expect(heading()).toBe(say("Set up Slack", "设置 Slack"));
      expect(path()).toBe("company/slack/own");
      button(say("Save and start", "保存并启动"));
      expect(screen.queryByRole("button", { name: add })).toBeNull();
      fireEvent.click(button(simple));
      button(add);
      expect(path()).toBe(SETUP);
    });

    it("stands alone where a company cannot set up its own", async () => {
      place.apps = [fresh({ own_offered: false })];
      open("company/slack/own");
      await screen.findByRole("button", { name: add });
      expect(heading()).toContain("HartMesh");
      expect(screen.queryByRole("button", { name: instead })).toBeNull();
      expect(document.querySelector("input")).toBeNull();
    });

    it("opens Slack once, and holds the button meanwhile", async () => {
      place.apps = [fresh()];
      let answer!: (response: Response) => void;
      place.answers[SIGN_IN] = () =>
        new Promise((resolve) => (answer = resolve));
      open();
      const press = await screen.findByRole("button", { name: add });
      fireEvent.click(press);
      expect(press.textContent).toBe(say("Opening Slack…", "正在打开 Slack…"));
      expect(press.getAttribute("aria-disabled")).toBe("true");
      expect(document.activeElement).toBe(press);
      fireEvent.click(press);
      expect(calls(SIGN_IN)).toBe(1);
      await act(async () => answer(json({ authorize_url: THERE })));
      await waitFor(() => expect(opened).toEqual([THERE]));
      expect(press.getAttribute("aria-disabled")).toBe("true");
      // The browser shows the page again as it was.
      act(() => {
        const event = new Event("pageshow");
        Object.assign(event, { persisted: true });
        window.dispatchEvent(event);
      });
      expect(press.textContent).toBe(add);
    });

    it.each([
      [
        "an address that is not safe",
        () => json({ authorize_url: "http://sign-in.example.test/" }),
      ],
      ["a lost answer", loses],
      ["the service that is down", refuses("sign-in-unreachable", 502)],
      ["a word it does not know", refuses("something-new")],
    ])("stays and says so after %s", async (_, answer) => {
      place.apps = [fresh()];
      place.answers[SIGN_IN] = answer;
      open();
      const press = await screen.findByRole("button", { name: add });
      fireEvent.click(press);
      expect((await screen.findByRole("alert")).textContent).toBe(
        say(
          "Slack cannot be added right now, so nothing was changed. Try again in a few minutes. If it goes on, tell Harbor.",
          "目前无法添加 Slack，因此未做任何更改。请几分钟后重试。如果问题持续，请告知 Harbor。",
        ),
      );
      expect(document.activeElement).toBe(press);
      expect(press.textContent).toBe(add);
      expect(opened).toEqual([]);
      expect(document.body.textContent).not.toContain("hidden words");
    });

    it("does not open Slack for somebody who has left the page", async () => {
      place.apps = [fresh()];
      let answer!: (response: Response) => void;
      place.answers[SIGN_IN] = () =>
        new Promise((resolve) => (answer = resolve));
      open();
      fireEvent.click(await screen.findByRole("button", { name: add }));
      act(() => backFromChatApp());
      await waitFor(() => expect(path()).toBe("company/slack"));
      await act(async () => answer(json({ authorize_url: THERE })));
      expect(opened).toEqual([]);
    });

    it.each(["sign-in-stopped", "way-not-offered"])(
      "has no button any more once the server says %s, though the offer is gone",
      async (reason) => {
        place.apps = [fresh()];
        place.answers[SIGN_IN] = () => {
          delete place.apps[0]!.shared_app;
          return refuses(reason)();
        };
        open();
        const press = await screen.findByRole("button", { name: add });
        press.focus();
        fireEvent.click(press);
        expect((await screen.findByRole("alert")).textContent).toBe(
          STOPPED + WHEN,
        );
        await waitFor(() =>
          expect(place.reads("/api/channels/providers")).toBe(2),
        );
        expect(screen.queryByRole("button", { name: add })).toBeNull();
        await waitFor(() => expect(document.activeElement!.tagName).toBe("H2"));
        button(say("Done", "完成"));
        fireEvent.click(button(instead));
        await screen.findByRole("button", {
          name: say("Save and start", "保存并启动"),
        });
        fireEvent.click(button(say("Back", "返回")));
        screen.getByText(STOPPED);
      },
    );

    it.each(["stopped", "ended"] as const)(
      "is not offered while the provider's word is %s",
      async (state) => {
        place.apps = [fresh({ state }, { connected_count: 2 })];
        open();
        await screen.findByText(STOPPED);
        screen.getByText(
          say(
            "Every account is kept. Ask Harbor when it comes back.",
            "所有账号都会保留。请向 Harbor 询问何时恢复。",
          ),
        );
        expect(screen.queryByRole("button", { name: add })).toBeNull();
        button(instead);
      },
    );

    it.each([
      [
        "approval",
        "Waiting for approval",
        "等待批准",
        "An owner of your Slack was asked. Slack tells you when it is approved. Then press the button again.",
        "已向贵公司 Slack 的所有者发出请求。批准后 Slack 会通知你，然后请再次点击按钮。",
      ],
      [
        "workspace-taken",
        "This Slack is already connected elsewhere.",
        "此 Slack 已在别处连接。",
        "It can belong to one HartMesh only. Disconnect it there first, or ask Harbor.",
        "它只能属于一个 HartMesh。请先在那里断开，或联系 Harbor。",
      ],
      [
        "organisation",
        "HartMesh can't be added to a whole Slack organisation.",
        "无法将 HartMesh 添加到整个 Slack 组织。",
        "Choose one workspace in Slack.",
        "请在 Slack 中选择一个工作区。",
      ],
      [
        "declined",
        "Slack was not added. You pressed Cancel there.",
        "未添加 Slack。你在 Slack 中点击了取消。",
        "",
        "",
      ],
      [
        "state-expired",
        "Slack was not added, because it took longer than 15 minutes. Press the button again.",
        "未添加 Slack，因为操作超过了 15 分钟。请再次点击按钮。",
        "",
        "",
      ],
      [
        "state-invalid",
        "Slack was not added, and nothing was changed. Press the button again.",
        "未添加 Slack，也未做任何更改。请再次点击按钮。",
        "",
        "",
      ],
    ])("tells what came of the way there: %s", async (outcome, ...words) => {
      const [en, cn, more, mehr] = words;
      told = outcome;
      place.apps = [fresh()];
      open(SETUP, true);
      expect((await screen.findByRole("alert")).textContent).toBe(
        say(en + more, cn + mehr),
      );
      button(add);
      expect(window.location.search).not.toContain("channel_return");
      expect(path()).toBe(SETUP);
      expect(calls(RETURN)).toBe(1);
      // A condition stays over the look at the other way; a refusal does not.
      fireEvent.click(button(instead));
      expect(screen.queryByText(say(en, cn))).toBeNull();
      fireEvent.click(button(simple));
      expect(!!screen.queryByText(say(en, cn))).toBe(!!more);
    });

    it("tells what came of it once", async () => {
      told = "approval";
      place.apps = [fresh()];
      open(SETUP, true);
      await screen.findByRole("alert");
      act(() => replaceChatApp("company"));
      expect(screen.queryByRole("button", { name: add })).toBeNull();
      act(() => replaceChatApp(SETUP));
      await screen.findByRole("button", { name: add });
      expect(screen.queryByRole("alert")).toBeNull();
    });

    it("says above the keys in use that nothing came of it", async () => {
      told = "declined";
      place.apps = [app({ shared_app: shared({ in_use: "own" }) })];
      open(SETUP, true);
      expect((await screen.findByRole("alert")).textContent).toBe(
        say(
          "Slack was not added. You pressed Cancel there.",
          "未添加 Slack。你在 Slack 中点击了取消。",
        ),
      );
      expect(heading()).toBe(say("Change the Slack keys", "更改 Slack 的密钥"));
      button(say("Save", "保存"));
    });

    it("leads to the page that says that Slack is on, though it still starts", async () => {
      told = "added";
      place.apps = [
        app({
          running: false,
          bot_name: "Skipper",
          shared_app: shared({ in_use: "provider" }),
        }),
      ];
      open("company/slack/ready", true);
      await screen.findByText(say("Slack is on.", "Slack 已开启。"));
      screen.getByText(
        say(
          "In Slack people find it under the name Skipper.",
          "在 Slack 中，它的名称是 Skipper。",
        ),
      );
      expect(window.location.search).not.toContain("channel_return");
    });

    describe("in another workspace than before", () => {
      const own = () => {
        question = asked();
        place.accounts = [account()];
        place.apps = [app({ shared_app: shared({ in_use: "own" }) })];
      };
      const use = say("Use Maple Works", "使用 Maple Works");
      const dialog = () =>
        screen.findByRole("dialog", {
          name: say("Use another Slack?", "使用另一个 Slack？"),
        });
      const taken = () => {
        question = null;
        place.apps[0]!.shared_app = shared({
          in_use: "provider",
          workspace: MAPLE,
        });
        place.apps[0]!.connected_count = 0;
        return json({ outcome: "added" });
      };

      it("asks, also after a reload, and changes over", async () => {
        own();
        place.answers[USE] = taken;
        open();
        const shown = await dialog();
        within(shown).getByText(
          say(
            "Maple Works is not the Slack you used before. Everyone connects again.",
            "Maple Works 不是之前使用的 Slack。每个人需要重新连接。",
          ),
        );
        expect(sent).toEqual([]);
        fireEvent.click(within(shown).getByRole("button", { name: use }));
        await screen.findByText(say("Slack is on.", "Slack 已开启。"));
        expect(sent).toEqual([{ use: "held", id: "held-1" }]);
        expect(path()).toBe("company/slack/ready");
        expect(screen.queryByRole("dialog")).toBeNull();
        expect(calls(LEAVE)).toBe(0);
      });

      it.each([
        ["another name", "Birch Studio", "Maple Works"],
        ["the same name", "Maple Works", "Maple Works (T2)"],
      ])("tells it from the one in use, with %s", async (_, name, shown) => {
        own();
        place.apps = [
          app({
            shared_app: shared({
              in_use: "provider",
              workspace: { id: "T1", name },
            }),
          }),
        ];
        open();
        const asks = await dialog();
        within(asks).getByText(
          say(
            `${shown} is not the Slack you used before. Everyone connects again.`,
            `${shown} 不是之前使用的 Slack。每个人需要重新连接。`,
          ),
        );
        within(asks).getByRole("button", {
          name: say(`Use ${shown}`, `使用 ${shown}`),
        });
      });

      it("asks nobody to try again who is no administrator any more", async () => {
        own();
        place.answers[LEAVE] = refuses("not-administrator", 403);
        open();
        fireEvent.click(
          within(await dialog()).getByRole("button", {
            name: say("Cancel", "取消"),
          }),
        );
        expect((await screen.findByRole("alert")).textContent).toBe(
          say(
            "Only an administrator can do this.",
            "只有管理员可以执行此操作。",
          ),
        );
        expect(screen.queryByRole("dialog")).toBeNull();
      });

      it("leaves it on Cancel, and the keys in use stay", async () => {
        own();
        open();
        const shown = await dialog();
        fireEvent.click(
          within(shown).getByRole("button", { name: say("Cancel", "取消") }),
        );
        await waitFor(() => expect(calls(LEAVE)).toBe(1));
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
        button(say("Save", "保存"));
        expect(calls(USE)).toBe(0);
        await waitFor(() => expect(document.activeElement!.tagName).toBe("H2"));
      });

      it("asks again where Cancel did not reach the server", async () => {
        own();
        const leaves = place.answers[LEAVE]!;
        place.answers[LEAVE] = loses;
        open();
        const cancel = say("Cancel", "取消");
        fireEvent.click(
          within(await dialog()).getByRole("button", { name: cancel }),
        );
        expect((await screen.findByRole("alert")).textContent).toBe(
          say("That did not work. Try again.", "操作未成功。请重试。"),
        );
        place.answers[LEAVE] = leaves;
        fireEvent.click(
          within(await dialog()).getByRole("button", { name: cancel }),
        );
        await waitFor(() => expect(calls(LEAVE)).toBe(2));
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      });

      it("takes a lost answer for what the list shows", async () => {
        own();
        place.answers[USE] = () => {
          taken();
          return loses();
        };
        open();
        fireEvent.click(
          within(await dialog()).getByRole("button", { name: use }),
        );
        await screen.findByText(say("Slack is on.", "Slack 已开启。"));
      });

      it.each([
        [
          "nothing was heard",
          loses,
          "That did not work. Try again.",
          "操作未成功。请重试。",
        ],
        [
          "the provider stopped it",
          refuses("sign-in-stopped"),
          `${STOPPED} ${WHEN}`,
          `${STOPPED} ${WHEN}`,
        ],
      ])("keeps the question where %s", async (_, answer, en, cn) => {
        own();
        place.answers[USE] = answer;
        open();
        const shown = await dialog();
        fireEvent.click(within(shown).getByRole("button", { name: use }));
        expect((await within(shown).findByRole("alert")).textContent).toBe(
          say(en, cn),
        );
        expect(path()).toBe(SETUP);
      });

      const cancel = say("Cancel", "取消");
      const DIRECTORY = "GET /api/channels/providers";
      const AGAIN = say(
        "That did not work. Try again.",
        "操作未成功。请重试。",
      );
      const OVER = say(
        "Nothing was done, because this question is no longer open. This page shows how Slack is now.",
        "未执行任何操作，因为这个问题已失效。此页面显示的是 Slack 当前的状态。",
      );
      const press = async (name: string) =>
        fireEvent.click(within(await dialog()).getByRole("button", { name }));

      describe.each([
        ["Use", use, USE],
        ["Cancel", cancel, LEAVE],
      ])("that is no longer open, by %s", (answer, name, route) => {
        it.each([
          ["the own app", null],
          ["another Slack", { id: "T1", name: "Birch Studio" }],
          // Names are not unique; only the id tells two apart.
          ["another Slack of the same name", { ...MAPLE, id: "T1" }],
        ])(
          "says that nothing was done, with %s in use",
          async (_, workspace) => {
            own();
            place.answers[route] = () => {
              question = null;
              place.apps = [
                app({
                  shared_app: shared({
                    in_use: workspace ? "provider" : "own",
                    workspace,
                  }),
                }),
              ];
              return refuses("app-changed")();
            };
            open();
            await press(name);
            expect((await screen.findByRole("alert")).textContent).toBe(OVER);
            expect(screen.queryByRole("dialog")).toBeNull();
            expect(path()).toBe(SETUP);
            expect(mock.toast).not.toHaveBeenCalled();
          },
        );

        it("shows that the other Slack is in use by now", async () => {
          own();
          open();
          await dialog();
          taken();
          place.answers[route] = refuses("app-changed");
          await press(name);
          await screen.findByText(say("Slack is on.", "Slack 已开启。"));
          expect(path()).toBe("company/slack/ready");
          expect(screen.queryByRole("dialog")).toBeNull();
          if (answer === "Cancel")
            expect(mock.toast).toHaveBeenCalledWith(
              say(
                "Slack was already changed to Maple Works. Everyone connects again.",
                "Slack 已改为 Maple Works。每个人需要重新连接。",
              ),
            );
          else expect(mock.toast).not.toHaveBeenCalled();
        });

        it("keeps the question while the page cannot tell", async () => {
          own();
          open();
          await dialog();
          taken();
          place.answers[route] = refuses("app-changed");
          place.answers[DIRECTORY] = loses;
          await press(name);
          expect(
            (await within(await dialog()).findByRole("alert")).textContent,
          ).toBe(AGAIN);
          delete place.answers[DIRECTORY];
          await press(name);
          await screen.findByText(say("Slack is on.", "Slack 已开启。"));
        });

        it("shows a use that was stored unheard", async () => {
          own();
          const reads = place.answers[RETURN]!;
          place.answers[USE] = () => {
            taken();
            place.answers[DIRECTORY] = loses;
            place.answers[RETURN] = loses;
            return loses();
          };
          open();
          await press(use);
          await waitFor(() => screen.getByText(AGAIN), { timeout: 4000 });
          delete place.answers[DIRECTORY];
          place.answers[RETURN] = reads;
          place.answers[route] = refuses("app-changed");
          await press(name);
          await screen.findByText(say("Slack is on.", "Slack 已开启。"));
        });
      });

      it("does not take a lost use for done while the question is open", async () => {
        own();
        place.apps = [
          app({
            shared_app: shared({
              in_use: "provider",
              workspace: MAPLE,
            }),
          }),
        ];
        place.answers[USE] = loses;
        open();
        await press(use);
        expect(
          (await within(await dialog()).findByRole("alert")).textContent,
        ).toBe(AGAIN);
        expect(path()).toBe(SETUP);
      });

      it.each(["Birch Studio", "Maple Works"])(
        "does not take a lost use for done with another Slack in use, %s",
        async (name) => {
          own();
          place.apps = [
            app({
              shared_app: shared({
                in_use: "provider",
                workspace: { id: "T1", name },
              }),
            }),
          ];
          place.answers[USE] = () => {
            question = null;
            return loses();
          };
          open();
          await press(name === MAPLE.name ? `${use} (T2)` : use);
          expect((await screen.findByText(OVER)).getAttribute("role")).toBe(
            "alert",
          );
          expect(path()).toBe(SETUP);
        },
      );

      it("does not go without a word when only the apps cannot be read", async () => {
        own();
        place.answers[USE] = () => {
          taken();
          place.answers[DIRECTORY] = loses;
          return loses();
        };
        open();
        await press(use);
        await waitFor(() => expect(calls(RETURN)).toBe(2));
        await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
        within(screen.getByRole("dialog")).getByText(AGAIN);
      });
    });

    it.each([
      [
        "approval",
        "Waiting for approvalAn owner of your Slack was asked. Slack tells you when it is approved.",
        "等待批准已向贵公司 Slack 的所有者发出请求。批准后 Slack 会通知你。",
      ],
      [
        "state-expired",
        "Slack was not added, because it took longer than 15 minutes.",
        "未添加 Slack，因为操作超过了 15 分钟。",
      ],
      [
        "state-invalid",
        "Slack was not added, and nothing was changed.",
        "未添加 Slack，也未做任何更改。",
      ],
    ])("names no button where there is none: %s", async (outcome, en, cn) => {
      told = outcome;
      place.apps = [app({ shared_app: shared({ in_use: "own" }) })];
      open(SETUP, true);
      expect((await screen.findByRole("alert")).textContent).toBe(say(en, cn));
    });

    it("has no second way where nothing is offered", async () => {
      place.apps = [app({ configured: false, switched_on: false })];
      open("company/slack/own");
      await waitFor(() => expect(path()).toBe("company"));
    });

    it("offers to read again what could not be read", async () => {
      place.apps = [fresh()];
      const answers = place.answers[RETURN]!;
      place.answers[RETURN] = loses;
      open();
      await waitFor(() => screen.getByRole("alert"), { timeout: 4000 });
      question = asked();
      place.answers[RETURN] = answers;
      fireEvent.click(button(say("Try again", "重试")));
      await screen.findByRole("dialog");
    });
  });
}

it("sends somebody who is no administrator any more to their own page", async () => {
  mock.user.system_role = "user";
  place.admin = false;
  place.apps = [app()];
  openChannels(SETUP, { admin: false, returning: true });
  await waitFor(() =>
    expect(mock.toast).toHaveBeenCalledWith(
      "Only an administrator can do this.",
    ),
  );
  expect(calls(RETURN)).toBe(0);
  expect(window.location.search).not.toContain("channel_return");
});

it("moves on where another administrator has added it", async () => {
  place.apps = [fresh()];
  openChannels(SETUP);
  await screen.findByRole("button", { name: "Add to Slack" });
  place.apps = [app({ shared_app: shared({ in_use: "provider" }) })];
  const { queries } = await import("./support");
  await act(() => queries().refetchQueries());
  await screen.findByText("Slack is on.");
  expect(path()).toBe("company/slack/ready");
});

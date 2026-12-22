import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";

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
  closeChannels,
  Installation,
  openChannels,
  queries,
} from "./support";

const CODE = "Ab_-0123456789abcdefgh";
const MESSAGE = `connect ${CODE}`;
const OPEN = "https://chat.example.test/to?bot=1";
const find = { en: "look for **Skipper** there", zh: "在那里找 **Skipper**" };
const slack = (overrides = {}) =>
  app({ bot_name: "Skipper", open: OPEN, find, ...overrides });

let place: Installation;
/** What was put on the clipboard and what was opened, in the order it was. */
let done: string[];
/** Whether the browser lets a press copy. */
let allowed: boolean;
const writeText = rs.fn(async (value: string) => {
  if (!allowed) throw new Error("refused");
  done.push(`copy ${value}`);
});

function press(event: Event) {
  const link = event.target;
  if (!(link instanceof HTMLAnchorElement)) return;
  event.preventDefault();
  done.push(`open ${link.href} ${link.target} ${link.rel}`.trim());
}

beforeEach(() => {
  place = new Installation();
  place.admin = false;
  auth.user = { id: "member-1", system_role: "user", permissions: [] };
  done = [];
  allowed = true;
  writeText.mockClear();
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText },
  });
  // As a browser does: it copies within the press, or says that it did not.
  document.execCommand = () => {
    if (!allowed) return false;
    let value = window.getSelection()!.toString();
    const event = new Event("copy", { cancelable: true });
    Object.defineProperty(event, "clipboardData", {
      value: { setData: (_: string, text: string) => (value = text) },
    });
    document.dispatchEvent(event);
    done.push(`copy ${value}`);
    return true;
  };
  document.addEventListener("click", press, true);
  rs.mocked(fetch).mockImplementation((...args) =>
    place.fetch(...(args as Parameters<typeof globalThis.fetch>)),
  );
  for (const id of ["slack", "discord"])
    place.answers[`POST /api/channels/${id}/connect`] = () =>
      new Response(
        JSON.stringify({
          provider: id,
          mode: "binding_code",
          code: CODE,
          attempt_id: "receipt",
          instruction: "",
          expires_in: 600,
        }),
      );
});
afterEach(() => {
  document.removeEventListener("click", press, true);
  closeChannels();
});

const text = () => document.body.textContent ?? "";
const button = (name: string) => screen.getByRole("button", { name });
const issued = () =>
  place.calls.filter((call) => call.startsWith("POST ")).length;

for (const zh of [false, true])
  describe(`connecting and first use, Chinese ${zh}`, () => {
    const say = (en: string, cn: string) => (zh ? cn : en);
    const open = (path: string) => openChannels(path, { zh, admin: false });
    const copyAndOpen = say("Copy and open Slack", "复制并打开 Slack");
    const again = say("Copied. Open Slack again", "已复制。再次打开 Slack");
    const opened = `open ${OPEN} _blank noopener noreferrer`;
    const reply = say(
      "The answer comes as a reply under your message. To go on, reply there. The conversation is in Chats here too.",
      "回答会以回复的形式出现在你的消息下方。要继续对话，请在那里回复。此对话也会显示在这里的聊天中。",
    );

    async function connecting() {
      open("slack");
      fireEvent.click(
        await screen.findByRole("button", {
          name: say("Connect Slack", "连接 Slack"),
        }),
      );
      await screen.findByText(MESSAGE);
    }

    it("copies and opens in one press, and keeps the other way", async () => {
      place.apps = [slack()];
      await connecting();
      const sentence = screen.getByText(
        (_, element) =>
          element?.textContent ===
          say(
            "Send this message to Skipper in Slack, as a direct message.",
            "在 Slack 中通过私信将这条消息发送给 Skipper。",
          ),
      );
      expect(sentence.querySelector("strong")!.textContent).toBe("Skipper");
      expect(document.activeElement).toBe(sentence);
      fireEvent.click(button(copyAndOpen));
      // Nothing was waited for: a later opening would be blocked.
      expect(done).toEqual([`copy ${MESSAGE}`, opened]);
      expect(button(again)).toBeTruthy();
      expect(text()).toContain(
        say(
          "Slack is on another device? Copy the message and look for Skipper there.",
          "Slack 在另一台设备上？请复制消息，然后在那里找 Skipper。",
        ),
      );
      done = [];
      fireEvent.click(button(say("Copy the message", "复制消息")));
      expect(done).toEqual([`copy ${MESSAGE}`]);
      expect(text()).toContain(
        say("Waiting for your message in Slack…", "正在等待你在 Slack 中"),
      );
    });

    it("opens nothing where copying is refused", async () => {
      allowed = false;
      place.apps = [slack()];
      await connecting();
      fireEvent.click(button(copyAndOpen));
      expect((await screen.findByRole("alert")).textContent).toBe(
        say("Select the message and copy it.", "请选择并复制消息。"),
      );
      expect(window.getSelection()!.toString()).toBe(MESSAGE);
      expect(document.activeElement).toBe(screen.getByText(MESSAGE));
      expect(done).toEqual([]);
      expect(button(copyAndOpen)).toBeTruthy();
    });

    it("copies only for an empty list to open", async () => {
      place.apps = [slack({ open: null })];
      await connecting();
      fireEvent.click(button(say("Copy the message", "复制消息")));
      expect(done).toEqual([`copy ${MESSAGE}`]);
      expect(button(say("Copied", "已复制"))).toBeTruthy();
      expect(text()).not.toContain(say("another device", "另一台设备"));
    });

    it("suggests a first message once connected", async () => {
      place.apps = [slack()];
      await connecting();
      place.receipt = "first";
      place.accounts = [account()];
      await screen.findByText(
        say("Try it now", "现在试一试"),
        {},
        { timeout: 4000 },
      );
      screen.getByText(
        say(
          "Write to Skipper in Slack, for example:",
          "在 Slack 中向 Skipper 发送消息，例如：",
        ),
      );
      const example = say("What can you help me with?", "你能帮我做什么？");
      screen.getByText(example);
      screen.getByText(reply);
      done = [];
      fireEvent.click(button(copyAndOpen));
      expect(done).toEqual([`copy ${example}`, opened]);
      expect(button(say("Done", "完成"))).toBeTruthy();
    });

    it("speaks of a reply only for an app with threads", async () => {
      place.apps = [
        app({ provider: "discord", display_name: "Discord", bot_name: "Sk" }),
      ];
      open("discord/connect");
      fireEvent.click(
        await screen.findByRole("button", {
          name: say("Connect Discord", "连接 Discord"),
        }),
      );
      await screen.findByText(MESSAGE);
      place.receipt = "first";
      place.accounts = [account({ provider: "discord" })];
      await screen.findByText(
        say(
          "The conversation is in Chats here too.",
          "此对话也会显示在这里的聊天中。",
        ),
        {},
        { timeout: 4000 },
      );
      expect(screen.queryByText(reply)).toBeNull();
    });

    it("leads from the page of an account to the bot", async () => {
      place.apps = [slack()];
      place.accounts = [account()];
      open("slack");
      await screen.findByText(
        say("Write to Skipper in Slack.", "在 Slack 中向 Skipper 发送消息。"),
      );
      screen.getByText(
        say(
          "To go on with a conversation, reply in its thread; in a channel, mention @Skipper again. A new message starts a new conversation.",
          "要继续对话，请在其消息列中回复；在频道中还需要再次提及 @Skipper。新消息会开始新的对话。",
        ),
      );
      fireEvent.click(button(say("Open Slack", "打开 Slack")));
      expect(done).toEqual([opened]);
    });

    it("says nothing of threads or a link where there is neither", async () => {
      place.apps = [
        app({ provider: "discord", display_name: "Discord", bot_name: "Sk" }),
      ];
      place.accounts = [account({ provider: "discord" })];
      open("discord");
      await screen.findByText(
        say("Write to Sk in Discord.", "在 Discord 中向 Sk 发送消息。"),
      );
      expect(
        screen.queryByRole("button", { name: /^(Open|打开) / }),
      ).toBeNull();
      expect(text()).not.toContain("@Sk");
    });

    it.each([false, true])(
      "says why the list is empty, administrator %s",
      async (admin) => {
        place.admin = admin;
        auth.user = {
          id: admin ? "admin-1" : "member-1",
          system_role: admin ? "admin" : "user",
          permissions: [],
        };
        place.telegram = null;
        place.apps = [
          slack({
            configured: false,
            running: false,
            switched_on: false,
            connectable: false,
            open: null,
          }),
        ];
        openChannels("", { zh, admin });
        await screen.findByText(
          admin
            ? say(
                "No chat app is set up yet. Set one up under “Apps for the company”. Then you and everyone else can connect an account here.",
                "尚未设置聊天应用。请在“公司的应用”中设置。之后你和其他人就可以在这里连接账号。",
              )
            : say(
                "No chat app is set up here yet. Ask an administrator.",
                "这里尚未设置聊天应用。请咨询管理员。",
              ),
        );
      },
    );
  });

/** Connects the account that the waiting page asked for. */
const confirm = () => {
  place.receipt = "first";
  place.accounts = [account()];
};
const tryIt = () =>
  screen.findByRole("heading", { name: "Try it now" }, { timeout: 4000 });
const copyAndOpen = "Copy and open Slack";
const after = (first: Node, second: Node) =>
  !!(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING);

async function waiting(overrides = {}) {
  place.apps = [slack(overrides)];
  openChannels("slack", { admin: false });
  fireEvent.click(await screen.findByRole("button", { name: "Connect Slack" }));
  await screen.findByText(/connect Ab_/);
}

it("says what to write first to who closed the wait and came back", async () => {
  await waiting();
  fireEvent.click(button("Close"));
  await screen.findByRole("button", { name: "Waiting for your message" });
  confirm();
  await tryIt();
  expect(text()).toContain("Connected: Robin Vale.");
  expect(screen.queryByText("Write to Skipper in Slack.")).toBeNull();
  expect(screen.queryByRole("button", { name: "Open Slack" })).toBeNull();
  screen.getByRole("button", { name: copyAndOpen });
});

it("keeps the focus on the page when the account connects", async () => {
  await waiting();
  button(copyAndOpen).focus();
  confirm();
  const heading = await tryIt();
  await waitFor(() => expect(document.activeElement).toBe(heading));
});

it("says that the message was copied, and not that the app was opened", async () => {
  await waiting();
  expect(text()).not.toContain("Copied");
  fireEvent.click(button("Copy the message"));
  expect(
    screen.getAllByRole("status").map((status) => status.textContent),
  ).toContain("Copied");
  expect(button(copyAndOpen)).toBeTruthy();
});

it("puts a sentence about the message under it, for an unnamed bot", async () => {
  await waiting({ bot_name: null });
  const sentence = screen.getByText(/direct message to your company's bot/);
  expect(after(screen.getByText(MESSAGE), sentence)).toBe(true);
  expect(document.activeElement).toBe(sentence);
});

it("opens no bot for a message that belongs in a group", async () => {
  place.apps = [slack({ proactive_group_notifications: true })];
  openChannels("slack", { admin: false });
  fireEvent.change(await screen.findByRole("textbox"), {
    target: { value: "Night shift" },
  });
  fireEvent.click(button("Connect Slack"));
  const message = await screen.findByText(`/${MESSAGE}`);
  expect(
    after(
      message,
      screen.getByText("Send it in the Night shift group in Slack."),
    ),
  ).toBe(true);
  fireEvent.click(button("Copy the message"));
  expect(done).toEqual([`copy /${MESSAGE}`]);
  expect(screen.queryByRole("button", { name: /open/i })).toBeNull();
});

it("shows one bar at the foot of a code that has run out", async () => {
  place.answers["POST /api/channels/slack/connect"] = () =>
    new Response(
      JSON.stringify({
        provider: "slack",
        code: CODE,
        attempt_id: "receipt",
        expires_in: 0.05,
      }),
    );
  place.apps = [slack()];
  openChannels("slack/connect", { admin: false });
  fireEvent.click(await screen.findByRole("button", { name: "Connect Slack" }));
  await screen.findByRole("button", { name: "Get a new code" });
  expect(document.querySelectorAll(".border-t")).toHaveLength(1);
});

const ready = async (overrides = {}) => {
  place.admin = true;
  auth.user = { id: "admin-1", system_role: "admin", permissions: [] };
  place.apps = [slack(overrides)];
  openChannels("company/slack/ready");
  fireEvent.click(
    await screen.findByRole("button", { name: "Connect my account" }),
  );
};

it("waits for the group where there is one to fill in", async () => {
  await ready({ proactive_group_notifications: true });
  await screen.findByRole("textbox");
  await act(() => new Promise((resolve) => setTimeout(resolve, 100)));
  expect(issued()).toBe(0);
  expect(document.querySelectorAll(".border-t")).toHaveLength(1);
});

it("connects once the app that was asked for runs", async () => {
  await ready({ running: false });
  await waitFor(() =>
    expect(window.location.search).toContain("slack%2Fconnect"),
  );
  expect(issued()).toBe(0);
  place.apps = [slack()];
  await act(() => queries().refetchQueries({ queryKey: ["channelProviders"] }));
  await screen.findByText(MESSAGE);
  expect(issued()).toBe(1);
});

it("goes from the set-up to the connecting without another press", async () => {
  place.admin = true;
  auth.user = { id: "admin-1", system_role: "admin", permissions: [] };
  place.apps = [slack()];
  openChannels("company/slack/ready");
  fireEvent.click(
    await screen.findByRole("button", { name: "Connect my account" }),
  );
  await screen.findByText(MESSAGE);
  expect(issued()).toBe(1);
  // Back and in again shows the same code, and asks for no other.
  window.history.back();
  await screen.findByRole("button", { name: "Connect my account" });
  fireEvent.click(button("Connect my account"));
  await screen.findByText(MESSAGE);
  await waitFor(() => expect(issued()).toBe(1));
});

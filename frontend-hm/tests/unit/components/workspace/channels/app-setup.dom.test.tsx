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

import {
  backFromChatApp,
  openChatApp,
} from "@/components/workspace/settings/settings-dialog-store";
import { fetch } from "@/core/api/fetcher";
import type { ChannelGuide, ChannelProvider } from "@/core/channels/types";

import {
  account,
  app,
  closeChannels,
  Installation,
  openChannels,
  queries,
} from "./support";

const both = (en: string) => ({ en, zh: `中 ${en}` });

const guide: ChannelGuide = {
  intro: both("Make a **paper** app first."),
  steps: [
    {
      title: both("Build it"),
      text: both("The site opens."),
      link: {
        label: both("Visit the maker"),
        url: "https://maker.example.test/new",
      },
      do: [both("Pick a **shop**."), both("Press Go.")],
      note: both("Two notices are expected."),
      paste: {
        label: both("Nothing filled in?"),
        text: both("Copy them by hand."),
        settings: '{\n  "name": "Harbor"\n}',
      },
      key: null,
    },
    {
      title: both("Door key"),
      text: null,
      link: null,
      do: [both("Copy the door key.")],
      note: null,
      paste: null,
      key: "app_token",
    },
    {
      title: both("Bot key"),
      text: null,
      link: null,
      do: [both("Copy the bot key.")],
      note: null,
      paste: null,
      key: "bot_token",
    },
  ],
  keys: {
    app_token: { begins: "xapp-", again: both("Find the **door** again.") },
    bot_token: { begins: "xoxb-", again: both("Find the bot again.") },
  },
  refusals: {},
  channel: {
    title: both("In a room"),
    text: both("Type **/ask @Harbor** there."),
  },
};

const fields = [
  { name: "bot_token", label: "Bot token", type: "password", required: true },
  { name: "app_token", label: "App token", type: "password", required: true },
];
const fresh = (overrides: Partial<ChannelProvider> = {}) =>
  app({
    configured: false,
    running: false,
    switched_on: false,
    connected_count: 0,
    credential_fields: fields,
    credential_values: {},
    guide,
    ...overrides,
  });
const running = (overrides: Partial<ChannelProvider> = {}) =>
  app({
    credential_fields: fields,
    credential_values: {
      bot_token: "********",
      app_token: "********",
    },
    bot_name: "Skipper",
    guide,
    ...overrides,
  });

let place: Installation;
let sent: Record<string, string>[];
let copied: string[];
let refuseCopy: boolean;
const SAVE = "POST /api/channels/slack/runtime-config";
beforeEach(() => {
  place = new Installation();
  place.telegram = null;
  sent = [];
  copied = [];
  refuseCopy = false;
  rs.mocked(fetch).mockImplementation(async (...args) => {
    const [url, init] = args as Parameters<typeof globalThis.fetch>;
    if (init?.method === "POST" && typeof init.body === "string")
      sent.push(
        (JSON.parse(init.body) as { values: Record<string, string> }).values,
      );
    return place.fetch(url, init);
  });
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: {
      writeText: async (value: string) => {
        if (refuseCopy) throw new Error("refused");
        copied.push(value);
      },
    },
  });
});
afterEach(closeChannels);

const button = (name: string) => screen.getByRole("button", { name });
const heading = () => screen.getByRole("heading", { level: 2 }).textContent;
const input = (label: string) => screen.getByLabelText<HTMLInputElement>(label);
const started = () => {
  place.answers[SAVE] = () => {
    Object.assign(place.apps[0]!, {
      configured: true,
      running: true,
      switched_on: true,
      bot_name: "Skipper",
    });
    return new Response(JSON.stringify(place.apps[0]));
  };
};
const refused = (code: string, at: string[]) => () =>
  new Response(
    JSON.stringify({
      detail: { code, message: "hidden words", params: { fields: at } },
    }),
    { status: 400 },
  );

for (const zh of [false, true]) {
  const say = (en: string, cn: string) => (zh ? cn : en);
  const pack = (en: string) => (zh ? `中 ${en}` : en);
  const bot = say("Bot token", "机器人令牌");
  const door = say("App token", "应用令牌");
  const save = say("Save and start", "保存并启动");
  async function setup(overrides: Partial<ChannelProvider> = {}) {
    place.apps = [fresh(overrides)];
    openChannels("company/slack/setup", { zh });
    await screen.findByRole("button", { name: save });
  }
  const type = (label: string, value: string) =>
    fireEvent.change(input(label), { target: { value } });

  describe(`setting up, Chinese ${zh}`, () => {
    it("puts every key's field under the instructions for it", async () => {
      await setup();
      expect(heading()).toBe(say("Set up Slack", "设置 Slack"));
      expect(screen.queryByRole("dialog")).toBeNull();
      const text = document.body.textContent;
      const order = [
        "paper",
        "Build it",
        "The site opens.",
        "Visit the maker",
        "Pick a ",
        "Press Go.",
        "Two notices are expected.",
        "Nothing filled in?",
        "Door key",
        "Copy the door key.",
        "Bot key",
        "Copy the bot key.",
        say("Secret keys are not shown again.", "秘密密钥不会再次显示。"),
      ];
      const at = order.map((piece) => text.indexOf(piece));
      expect(at.every((place) => place >= 0)).toBe(true);
      expect(at).toEqual([...at].sort((a, b) => a - b));
      expect(text).not.toContain("**");
      expect(screen.getByText("shop").tagName).toBe("STRONG");
      const link = screen.getByRole("link", { name: pack("Visit the maker") });
      expect(link.getAttribute("href")).toBe("https://maker.example.test/new");
      expect(link.getAttribute("target")).toBe("_blank");
      expect(link.getAttribute("rel")).toContain("noopener");
      expect(link.getAttribute("rel")).toContain("noreferrer");
      const steps = screen
        .getAllByRole("listitem")
        .filter((item) => item.querySelector("h3"));
      expect(within(steps[1]!).getByLabelText(door)).toBe(input(door));
      expect(within(steps[2]!).getByLabelText(bot)).toBe(input(bot));
      for (const [label, begins] of [
        [door, "xapp-"],
        [bot, "xoxb-"],
      ] as const) {
        const described = input(label).getAttribute("aria-describedby")!;
        expect(document.getElementById(described)!.textContent).toBe(
          say(`Begins with ${begins}`, `以 ${begins} 开头`),
        );
        expect(input(label).type).toBe("password");
      }
    });

    it("opens the settings to copy, and selects them where that is refused", async () => {
      await setup();
      const open = button(pack("Nothing filled in?"));
      expect(open.getAttribute("aria-expanded")).toBe("false");
      expect(screen.queryByText(pack("Copy them by hand."))).toBeNull();
      fireEvent.click(open);
      expect(open.getAttribute("aria-expanded")).toBe("true");
      screen.getByText(pack("Copy them by hand."));
      const box = document.querySelector("pre")!;
      expect(box.textContent).toBe('{\n  "name": "Harbor"\n}');
      expect(box.tabIndex).toBe(0);
      fireEvent.click(button(say("Copy the settings", "复制设置")));
      await screen.findByRole("button", { name: say("Copied", "已复制") });
      expect(copied).toEqual(['{\n  "name": "Harbor"\n}']);
      expect(
        screen
          .getAllByRole("status")
          .some((item) => item.textContent === say("Copied", "已复制")),
      ).toBe(true);
      refuseCopy = true;
      fireEvent.click(button(say("Copied", "已复制")));
      expect((await screen.findByRole("alert")).textContent).toBe(
        say("Select the settings and copy them.", "请选择并复制设置。"),
      );
      expect(window.getSelection()!.toString()).toContain('"Harbor"');
      expect(document.activeElement).toBe(box);
    });

    it("shows a plain form without a guide", async () => {
      await setup({ guide: undefined });
      screen.getByText(
        say(
          "Enter the keys of your company's Slack app. Secret keys are not shown again.",
          "输入公司 Slack 应用的密钥。秘密密钥不会再次显示。",
        ),
      );
      expect(input(bot).required).toBe(true);
      expect(input(door).required).toBe(true);
      expect(screen.queryByRole("link")).toBeNull();
    });

    it("asks for the one key of an app that has only one", async () => {
      await setup({
        credential_fields: [fields[0]!],
        guide: {
          ...guide,
          steps: guide.steps.filter((step) => step.key !== "app_token"),
          keys: { bot_token: guide.keys.bot_token! },
        },
      });
      fireEvent.click(button(save));
      expect((await screen.findByRole("alert")).textContent).toBe(
        say("Enter the key.", "请输入密钥。"),
      );
      await waitFor(() => expect(document.activeElement).toBe(input(bot)));
      expect(sent).toEqual([]);
    });

    it.each([
      ["", "", "Enter both keys.", "请输入两个密钥。", "door"],
      ["xoxb-1", " ", "Enter both keys.", "请输入两个密钥。", "door"],
      [
        " xapp-1\n",
        "\n xoxb-1 ",
        "The two keys are the wrong way round. The bot token begins with xoxb-, the app token with xapp-.",
        "两个密钥填反了。机器人令牌以 xoxb- 开头，应用令牌以 xapp- 开头。",
        "door",
      ],
      [
        "xoxb-1",
        "xoxb-1",
        "This is the bot token again. The app token begins with xapp-.",
        "这里又是机器人令牌。应用令牌以 xapp- 开头。",
        "door",
      ],
      [
        "xapp-1",
        "xapp-1",
        "This is the app token again. The bot token begins with xoxb-.",
        "这里又是应用令牌。机器人令牌以 xoxb- 开头。",
        "bot",
      ],
      [
        "nonsense",
        "xapp-1",
        "This is not a bot token. It begins with xoxb-.",
        "这不是机器人令牌。它以 xoxb- 开头。",
        "bot",
      ],
      [
        "xoxb-1",
        "xoxe.xapp-1",
        "This is not an app token. It begins with xapp-.",
        "这不是应用令牌。它以 xapp- 开头。",
        "door",
      ],
    ])(
      "checks '%s' and '%s' before anything is sent",
      async (first, second, en, cn, focused) => {
        await setup();
        type(bot, first);
        type(door, second);
        fireEvent.click(button(save));
        expect((await screen.findByRole("alert")).textContent).toBe(
          say(en, cn),
        );
        const wrong = input(focused === "bot" ? bot : door);
        await waitFor(() => expect(document.activeElement).toBe(wrong));
        expect(wrong.getAttribute("aria-invalid")).toBe("true");
        expect(sent).toEqual([]);
        expect(input(bot).value).toBe(first.replace(/\n/g, ""));
        expect(input(door).value).toBe(second.replace(/\n/g, ""));
      },
    );

    it.each([
      [
        "bot-token-refused",
        ["bot_token"],
        "Slack refused the bot token. Copy it again.",
        "Slack 拒绝了机器人令牌。请重新复制。",
      ],
      [
        "app-token-refused",
        ["app_token"],
        "Slack refused the app token. Copy it again.",
        "Slack 拒绝了应用令牌。请重新复制。",
      ],
      [
        "app-token-scope",
        ["app_token"],
        "The app token lacks a permission. Make a new one with it.",
        "应用令牌缺少一项权限。请创建带有该权限的新令牌。",
      ],
      [
        "no-connection",
        [],
        "Slack accepts the keys but opens no connection. Check the app's settings there.",
        "Slack 接受了密钥，但没有建立连接。请在 Slack 中检查应用的设置。",
      ],
    ])("says why the service refused: %s", async (code, at, en, cn) => {
      for (const own of [false, true]) {
        closeChannels();
        place.answers[SAVE] = refused(code, at);
        await setup({
          guide: own
            ? { ...guide, refusals: { [code]: both("The **pack** says so.") } }
            : guide,
        });
        type(bot, "xoxb-1");
        type(door, "xapp-1");
        fireEvent.click(button(save));
        const alert = await screen.findByRole("alert");
        expect(alert.textContent).toBe(
          own ? pack("The pack says so.") : say(en, cn),
        );
        const target = at.length
          ? input(at[0] === "bot_token" ? bot : door)
          : button(save);
        await waitFor(() => expect(document.activeElement).toBe(target));
        expect(input(bot).value).toBe("xoxb-1");
        expect(input(door).value).toBe("xapp-1");
      }
    });

    it("reads the server's own check the same way, and keeps other refusals", async () => {
      await setup({ guide: { ...guide, keys: {} } });
      type(bot, "xoxb-1");
      type(door, "other");
      place.answers[SAVE] = refused("key-wrong", ["app_token"]);
      fireEvent.click(button(save));
      const alert = await screen.findByRole("alert");
      // Nothing says how the key begins, so only the general sentence is true.
      const general = say(
        "Slack did not start with these keys. Check them and save again.",
        "Slack 未能使用这些密钥启动。请检查后重新保存。",
      );
      expect(alert.textContent).toBe(general);
      place.answers[SAVE] = () => new Response("{}", { status: 424 });
      fireEvent.click(button(save));
      await waitFor(() =>
        expect(screen.getByRole("alert").textContent).toBe(
          say(
            "Slack could not be reached, so the keys were not saved. Try again.",
            "无法连接 Slack，密钥未保存。请重试。",
          ),
        ),
      );
    });

    it("says what comes next after the keys started the app", async () => {
      started();
      await setup();
      type(bot, " xoxb-1 ");
      type(door, "xapp-1 ");
      fireEvent.click(button(save));
      await screen.findByText(say("Slack is on.", "Slack 已开启。"));
      expect(sent).toEqual([{ bot_token: "xoxb-1", app_token: "xapp-1" }]);
      expect(window.location.search).toContain("company%2Fslack%2Fready");
      expect(window.location.href).not.toContain("xoxb");
      expect(JSON.stringify(window.history.state)).not.toContain("xoxb");
      expect(JSON.stringify({ ...sessionStorage })).not.toContain("xoxb");
      expect(JSON.stringify({ ...localStorage })).not.toContain("xoxb");
      expect(heading()).toBe("Slack");
      screen.getByText(
        say(
          "In Slack people find it under the name Skipper.",
          "在 Slack 中，它的名称是 Skipper。",
        ),
      );
      screen.getByText(say("Connect your own account", "连接你自己的账号"));
      screen.getByText(
        say(
          "It takes one message. You see at once whether everything works.",
          "只需发送一条消息，马上就能看到是否一切正常。",
        ),
      );
      screen.getByText(
        say(
          "Each person connects their own account. A message you can send them:",
          "每个人连接自己的账号。你可以发送这条消息：",
        ),
      );
      const message = say(
        "You can now write to HartMesh from Slack. In HartMesh, open Settings, then Channels, then Slack, and press Connect.",
        "现在可以在 Slack 中向 HartMesh 发送消息。请在 HartMesh 中依次打开“设置”、“渠道”、“Slack”，然后按“连接”。",
      );
      const box = screen.getByText(message);
      fireEvent.click(button(say("Copy", "复制")));
      await screen.findByRole("button", { name: say("Copied", "已复制") });
      expect(copied).toEqual([message]);
      refuseCopy = true;
      fireEvent.click(button(say("Copied", "已复制")));
      expect((await screen.findByRole("alert")).textContent).toBe(
        say("Select the message and copy it.", "请选择并复制消息。"),
      );
      expect(window.getSelection()!.toString()).toBe(message);
      expect(document.activeElement).toBe(box);
      screen.getByText(pack("In a room"));
      expect(screen.getByText("/ask @Harbor").tagName).toBe("STRONG");
      fireEvent.click(button(say("Done", "完成")));
      await waitFor(() =>
        expect(
          screen.getByRole("switch", {
            name: say("Switch Slack on for the company", "为公司开启 Slack"),
          }),
        ).toBeTruthy(),
      );
      expect(window.location.search).not.toContain("ready");
    });

    it("says it is at work during a long save, and may be left", async () => {
      let answer!: () => void;
      const held = new Promise<void>((resolve) => (answer = resolve));
      place.answers[SAVE] = async () => {
        await held;
        Object.assign(place.apps[0]!, {
          configured: true,
          running: true,
          switched_on: true,
        });
        return new Response(JSON.stringify(place.apps[0]));
      };
      await setup();
      type(bot, "xoxb-1");
      type(door, "xapp-1");
      fireEvent.click(button(save));
      const busy = await screen.findByRole("button", {
        name: say("Checking the connection…", "正在检查连接…"),
      });
      expect(busy.getAttribute("aria-disabled")).toBe("true");
      act(() => backFromChatApp());
      const flip = () =>
        screen.getByRole("switch", {
          name: say("Switch Slack on for the company", "为公司开启 Slack"),
        });
      await waitFor(() =>
        expect(flip().getAttribute("aria-checked")).toBe("false"),
      );
      answer();
      await waitFor(() =>
        expect(flip().getAttribute("aria-checked")).toBe("true"),
      );
      // The answer does not pull somebody who left back to the app's page.
      expect(window.location.search).not.toContain("ready");
    });

    it.each(["setup", "ready"])(
      "says that the apps could not be read on the %s page",
      async (page) => {
        place.apps = [running()];
        place.answers["GET /api/channels/providers"] = () =>
          new Response("{}", { status: 500 });
        openChannels(`company/slack/${page}`, { zh });
        const alert = await screen.findByRole("alert");
        expect(alert.textContent).toContain(
          say("The apps could not be loaded.", "无法加载应用。"),
        );
        place.answers = {};
        fireEvent.click(button(say("Try again", "重试")));
        await screen.findByRole("button", {
          name: page === "setup" ? say("Save", "保存") : say("Done", "完成"),
        });
      },
    );

    it("leaves a filled-in field as it was out of the check", async () => {
      await setup({
        credential_values: { bot_token: "old-1" },
        credential_fields: [{ ...fields[0]!, type: "text" }, fields[1]!],
      });
      type(door, "xapp-1");
      fireEvent.click(button(save));
      await waitFor(() =>
        expect(sent).toEqual([{ bot_token: "old-1", app_token: "xapp-1" }]),
      );
    });

    it("leads on when the app comes on by another way than the form", async () => {
      await setup();
      Object.assign(place.apps[0]!, {
        configured: true,
        running: true,
        switched_on: true,
      });
      await act(() =>
        queries().refetchQueries({ queryKey: ["channelProviders"] }),
      );
      await screen.findByText(say("Slack is on.", "Slack 已开启。"));
      expect(heading()).toBe("Slack");
    });

    it("shows the wait again to somebody who comes back during a save", async () => {
      let answer!: () => void;
      const held = new Promise<void>((resolve) => (answer = resolve));
      place.answers[SAVE] = async () => {
        await held;
        Object.assign(place.apps[0]!, {
          configured: true,
          running: true,
          switched_on: true,
        });
        return new Response(JSON.stringify(place.apps[0]));
      };
      await setup();
      type(bot, "xoxb-1");
      type(door, "xapp-1");
      fireEvent.click(button(save));
      const wait = say("Checking the connection…", "正在检查连接…");
      await screen.findByRole("button", { name: wait });
      expect(screen.getByRole("status").textContent).toBe(wait);
      act(() => backFromChatApp());
      await screen.findByRole("switch", {
        name: say("Switch Slack on for the company", "为公司开启 Slack"),
      });
      act(() => openChatApp("company/slack/setup"));
      const busy = await screen.findByRole("button", { name: wait });
      expect(input(bot).value).toBe("");
      expect(input(bot).readOnly).toBe(true);
      fireEvent.click(busy);
      expect(sent).toHaveLength(1);
      expect(JSON.stringify(queries().getQueryCache().getAll())).not.toContain(
        "xoxb-1",
      );
      answer();
      await screen.findByText(say("Slack is on.", "Slack 已开启。"));
    });

    it("ties the error to its field", async () => {
      await setup();
      type(bot, "nonsense");
      type(door, "xapp-1");
      fireEvent.click(button(save));
      const alert = await screen.findByRole("alert");
      const described = input(bot).getAttribute("aria-describedby")!;
      expect(described.split(" ")).toContain(alert.id);
      expect(input(door).getAttribute("aria-describedby")).not.toContain(
        alert.id,
      );
    });

    it("notices on the ready page that the app runs after all", async () => {
      place.apps = [running({ running: false })];
      rs.useFakeTimers({ shouldAdvanceTime: true });
      try {
        openChannels("company/slack/ready", { zh });
        await screen.findByText(
          say("Not working at the moment", "暂时无法使用"),
        );
        place.apps[0]!.running = true;
        await act(() => rs.advanceTimersByTimeAsync(6_000));
        await screen.findByText(say("Slack is on.", "Slack 已开启。"));
      } finally {
        closeChannels();
        rs.useRealTimers();
      }
    });

    it("goes on from a save once the open question is closed", async () => {
      let answer!: () => void;
      const held = new Promise<void>((resolve) => (answer = resolve));
      place.answers[SAVE] = async () => {
        await held;
        return new Response(JSON.stringify(place.apps[0]));
      };
      place.apps = [running()];
      openChannels("company/slack/setup", { zh });
      await screen.findByRole("button", { name: say("Save", "保存") });
      type(bot, "xoxb-1");
      type(door, "xapp-1");
      fireEvent.click(button(say("Save", "保存")));
      fireEvent.click(button(say("Remove the keys", "移除密钥")));
      const question = within(screen.getByRole("dialog"));
      const reads = place.reads("/api/channels/providers");
      answer();
      await waitFor(() =>
        expect(place.reads("/api/channels/providers")).toBeGreaterThan(reads),
      );
      await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
      expect(window.location.search).toContain("setup");
      fireEvent.click(
        question.getByRole("button", { name: say("Cancel", "取消") }),
      );
      await screen.findByRole("switch", {
        name: say("Switch Slack on for the company", "为公司开启 Slack"),
      });
    });

    it("leads to the connecting there is, unless an account is there", async () => {
      place.apps = [running()];
      openChannels("company/slack/ready", { zh });
      const connect = await screen.findByRole("button", {
        name: say("Connect my account", "连接我的账号"),
      });
      fireEvent.click(connect);
      await waitFor(() =>
        expect(place.calls).toContain("POST /api/channels/slack/connect"),
      );
      expect(window.location.search).toContain("slack%2Fconnect");
      closeChannels();
      place.accounts = [account()];
      openChannels("company/slack/ready", { zh });
      await screen.findByText(say("Tell the others", "告诉其他人"));
      await waitFor(() =>
        expect(
          screen.queryByText(
            say("Connect your own account", "连接你自己的账号"),
          ),
        ).toBeNull(),
      );
    });

    it("links to Tell the others from a running app", async () => {
      place.apps = [
        running(),
        running({ provider: "qq", display_name: "QQ", running: false }),
      ];
      openChannels("company", { zh });
      const label = say("Tell the others", "告诉其他人");
      const link = await screen.findByRole("button", {
        name: `${label}${say(": ", "：")}Slack`,
      });
      expect(
        screen.queryByRole("button", {
          name: `${label}${say(": ", "：")}QQ`,
        }),
      ).toBeNull();
      fireEvent.click(link);
      await screen.findByText(say("Slack is on.", "Slack 已开启。"));
    });

    it("tells an administrator that the connection was switched off", async () => {
      const own = {
        ...guide,
        refusals: { "link-disabled": both("The **switch** is off there.") },
      };
      place.apps = [
        running({ running: false, reason: "link-disabled", guide: own }),
        running({
          provider: "qq",
          display_name: "QQ",
          running: false,
          reason: "link-disabled",
        }),
      ];
      openChannels("company", { zh });
      await waitFor(() =>
        expect(document.body.textContent).toContain(
          pack("The switch is off there."),
        ),
      );
      const general = say("Not running.", "未运行。");
      const rows = screen.getAllByRole("listitem");
      expect(rows[0]!.textContent).not.toContain(general);
      expect(rows[1]!.textContent).toContain(general);
    });

    it("asks only where each key is when the keys change", async () => {
      place.apps = [running()];
      openChannels("company/slack/setup", { zh });
      await screen.findByRole("button", { name: say("Save", "保存") });
      expect(heading()).toBe(say("Change the Slack keys", "更改 Slack 的密钥"));
      screen.getByText(
        say(
          "The keys in use stay until new ones work.",
          "新密钥可用之前，继续使用现有密钥。",
        ),
      );
      const text = document.body.textContent;
      expect(text).not.toContain("Build it");
      expect(text).toContain("Find the bot again.");
      expect(text.indexOf("door")).toBeLessThan(text.indexOf(door));
      expect(text.indexOf(door)).toBeLessThan(
        text.indexOf("Find the bot again."),
      );
      expect(input(bot).value).toBe("");
      button(say("Remove the keys", "移除密钥"));
    });
  });
}

it.each(["company/slack/ready", "company/unknown/setup"])(
  "leaves %s where there is nothing to say",
  async (path) => {
    place.apps = [fresh()];
    openChannels(path);
    await screen.findByRole("switch", {
      name: "Switch Slack on for the company",
    });
    expect(window.location.search).toContain("chat_app=company");
    expect(window.location.search).not.toContain("%2F");
  },
);

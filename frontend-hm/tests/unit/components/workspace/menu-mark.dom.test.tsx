import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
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

/**
 * The attention mark: its count, the spoken label, the account window and the
 * rows of Settings are checked together, since they all state the same faults.
 */
rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
const auth = rs.hoisted(() => ({
  user: {
    id: "alice",
    name: "Robin Vale",
    email: "robin@example.test",
    system_role: "user",
    permissions: ["agents:read"],
  },
  logout: () => undefined,
}));
rs.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => auth }));
rs.mock("next/navigation", () => ({
  usePathname: () => "/workspace",
  useRouter: () => ({ push: rs.fn(), replace: rs.fn() }),
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
const product = rs.hoisted(() => ({ mode: "default" }));
rs.mock("@/core/product/context", () => ({
  useProductIdentity: () => product,
}));
rs.mock("@/core/notification/hooks", () => ({ useNotification: () => ({}) }));
rs.mock("@/core/appearance/context", () => ({
  useAppearance: () => ({ choice: "light", enabled: false }),
}));
rs.mock("@/components/workspace/settings/account-settings-page", () => ({
  AccountSettingsPage: () => null,
}));
// The menu's other parts have tests of their own; here only their places count.
rs.mock("@/components/workspace/workspace-header", () => ({
  WorkspaceHeader: () => <p data-part="header" />,
}));
rs.mock("@/components/workspace/workspace-nav-chat-list", () => ({
  WorkspaceNavChatList: () => <p data-part="places" />,
}));
rs.mock("@/components/workspace/plugin-navigation", () => ({
  PluginNavigation: () => <p data-part="extensions" />,
}));
rs.mock("@/components/workspace/recent-chat-list", () => ({
  RecentChatList: () => <p data-part="recent" />,
}));

import { SidebarProvider, useSidebar } from "@/components/ui/sidebar";
import { SettingsDialog } from "@/components/workspace/settings/settings-dialog";
import {
  setSettingsDialogOpen,
  syncSettingsLocation,
  useSettingsDialog,
} from "@/components/workspace/settings/settings-dialog-store";
import { WorkspaceSidebar } from "@/components/workspace/workspace-sidebar";
import { fetch } from "@/core/api/fetcher";
import { useStartingApps } from "@/core/channels/hooks";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

import {
  account,
  app,
  Installation,
  PAUSED,
  PROVIDER_OFF,
  READY,
} from "./channels/support";
import { ago, bot, instance, json } from "./telegram/support";

const NO_FAULT = { services: [] as string[], aiModels: false };
let place: Installation;
let faults: typeof NO_FAULT;
let client: QueryClient;

function features() {
  return json({
    agents_api: { enabled: false },
    telegram: place.telegram,
    branding: { provider: { display_name: "Harbor" } },
    connection_sign_in: {
      enabled: true,
      reason: null,
      attention: faults.services.length,
      attention_services: faults.services,
    },
    ...(place.admin && { ai_models_attention: faults.aiModels }),
  });
}

function viewport(width: number) {
  (
    window as unknown as {
      happyDOM: { setViewport: (size: { width: number }) => void };
    }
  ).happyDOM.setViewport({ width });
}

function become(role: "admin" | "user") {
  place.admin = role === "admin";
  auth.user = { ...auth.user, system_role: role };
}

beforeEach(() => {
  place = new Installation();
  faults = { ...NO_FAULT };
  become("admin");
  place.apps = [app()];
  place.answers["GET /api/features"] = features;
  place.answers["GET /api/connections"] = () => json({ services: [] });
  rs.mocked(fetch).mockImplementation((...args) =>
    place.fetch(...(args as Parameters<typeof globalThis.fetch>)),
  );
});

afterEach(() => {
  cleanup();
  client.clear();
  rs.useRealTimers();
  rs.restoreAllMocks();
  product.mode = "default";
  viewport(1024);
  setSettingsDialogOpen(false);
  window.history.replaceState(null, "", "/workspace");
  act(() => syncSettingsLocation());
});

function Settings() {
  const { open, section } = useSettingsDialog();
  return open ? (
    <SettingsDialog
      open
      defaultSection={section}
      onOpenChange={setSettingsDialogOpen}
    />
  ) : null;
}

function Toggle() {
  const { toggleSidebar } = useSidebar();
  const { begin } = useStartingApps();
  return (
    <>
      <button onClick={toggleSidebar}>Fold the menu</button>
      <button onClick={() => begin("discord")}>Switch Discord on</button>
    </>
  );
}

function show({ zh = false, menuOpen = true } = {}) {
  client = new QueryClient({
    defaultOptions: { queries: { retry: false, retryDelay: 0 } },
  });
  return render(
    <QueryClientProvider client={client}>
      <I18nContext.Provider
        value={{
          locale: zh ? "zh-CN" : "en-US",
          setLocale: () => undefined,
          t: zh ? zhCN : enUS,
        }}
      >
        <SidebarProvider defaultOpen={menuOpen}>
          <WorkspaceSidebar />
          <Toggle />
        </SidebarProvider>
        <Settings />
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
}

const pass = (milliseconds: number) =>
  act(() => rs.advanceTimersByTimeAsync(milliseconds));

const nameButton = () =>
  screen.getByRole("button", {
    name: /Settings and more|设置及更多/,
    hidden: true,
  });
const mark = (element: Element) =>
  element.querySelector("[data-mark='attention']");
const spoken = (zh: boolean, n: number) =>
  (zh
    ? "已登录为 Robin Vale。设置及更多"
    : "Signed in as Robin Vale. Settings and more") +
  (n ? (zh ? `。${n} 项需要处理` : `. ${n} to check`) : "");

/** Every read the page asks for has answered, and what it said is drawn. */
async function settled() {
  await waitFor(() => {
    expect(place.calls.some((call) => call.endsWith("/api/features"))).toBe(
      true,
    );
    expect(client.isFetching()).toBe(0);
  });
  await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
  await waitFor(() => expect(client.isFetching()).toBe(0));
}

async function expectName(zh: boolean, n: number) {
  await waitFor(() =>
    expect(nameButton().getAttribute("aria-label")).toBe(spoken(zh, n)),
  );
  const dot = mark(nameButton());
  expect(!!dot).toBe(n > 0);
  // The button already says it in words; the mark is decoration.
  if (dot) expect(dot.getAttribute("aria-hidden")).toBe("true");
}

function openWindow() {
  fireEvent.click(nameButton());
  return within(screen.getByRole("dialog", { name: "Robin Vale" })).getByRole(
    "button",
    { name: /^(?:Settings|设置)/ },
  );
}

/** The value under a row's name in Settings, as it is read out. */
function rowValue(name: string) {
  const row = screen.getByRole("button", { name });
  const id = row.getAttribute("aria-describedby");
  return id ? document.getElementById(id) : null;
}

const stopped = (overrides: Parameters<typeof app>[0] = {}) =>
  app({
    provider: "discord",
    display_name: "Discord",
    running: false,
    connectable: false,
    unavailable_reason: "Discord channel is configured but is not running.",
    ...overrides,
  });
/** An installation without a pack, whose configuration decides the apps. */
const local = { switched_on: undefined, personal_binding_enabled: false };
const heldBot = (overrides = {}) => bot({ state: "held", ...overrides });

describe("the menu without a list of chat apps", () => {
  it.each([
    ["several apps", () => undefined],
    ["Telegram alone", () => void (place.apps = [])],
    [
      "none",
      () => {
        place.apps = [];
        place.telegram = null;
      },
    ],
    [
      "no pack",
      () => {
        place.apps = [app({ ...local, connection_status: "connected" })];
      },
    ],
  ] as const)(
    "%s: nothing stands between the places and the chats",
    async (_, set) => {
      set();
      show();
      await settled();
      const menu = screen.getByRole("navigation", { name: "Workspace" });
      expect(
        [...menu.querySelectorAll("[data-part]")].map((part) =>
          part.getAttribute("data-part"),
        ),
      ).toEqual(["header", "places", "extensions", "recent"]);
      // All that is left to press is the person's own name.
      expect(within(menu).getAllByRole("button")).toEqual([nameButton()]);
      expect(menu.textContent).not.toMatch(/Channels|Telegram|Slack/);
    },
  );

  it("still lists every chat app in Settings", async () => {
    place.accounts = [account()];
    show();
    await settled();
    fireEvent.click(openWindow());
    fireEvent.click(await screen.findByRole("button", { name: "Channels" }));
    for (const name of [/^Telegram/, /^Slack/, /^Apps for the company/])
      expect(await screen.findByRole("button", { name })).toBeTruthy();
  });
});

for (const zh of [false, true]) {
  const say = (en: string, cn: string) => (zh ? cn : en);
  const list = (names: string) =>
    say(
      `To check: ${names}`,
      `需要处理：${names.replaceAll(", and ", "和").replaceAll(" and ", "和").replaceAll(", ", "、").replace("AI models", "AI 模型")}`,
    );

  describe(`the red dot and its names, Chinese ${zh}`, () => {
    const service = () => void (faults.services = ["Sample Mail"]);
    const bots = () =>
      void (place.bots = [
        heldBot(),
        heldBot({ id: "link-b", health: "token_rejected" }),
      ]);
    const company = () => void (place.apps = [app(), stopped()]);
    const models = () => void (faults.aiModels = true);

    it.each([
      ["a service", "admin", [service], 1, "Sample Mail", ""],
      ["two bots", "admin", [bots], 1, "Telegram", "Telegram"],
      ["an app", "admin", [company], 1, "Discord", "Discord"],
      ["the AI models", "admin", [models], 1, "AI models", ""],
      [
        "all of it",
        "admin",
        [service, bots, company, models],
        4,
        "Telegram, Discord, Sample Mail, and AI models",
        "Telegram and Discord",
      ],
      [
        "all of it",
        "user",
        [service, bots, company, models],
        2,
        "Telegram and Sample Mail",
        "Telegram",
      ],
      ["an app", "user", [company], 0, "", ""],
      ["the AI models", "user", [models], 0, "", ""],
    ] as const)("%s, for %s", async (_, role, set, count, names, channels) => {
      become(role);
      set.forEach((fault) => fault());
      // What the server would never send to this person is not believed.
      if (role === "user") {
        place.answers["GET /api/features"] = async () =>
          json({
            ...((await features().json()) as object),
            ai_models_attention: faults.aiModels,
          });
      }
      show({ zh });
      await settled();
      await expectName(zh, count);

      const settings = openWindow();
      expect(settings.textContent).toBe(
        say("Settings", "设置") + (count ? ` ${list(names)}` : ""),
      );
      expect(!!mark(settings)).toBe(count > 0);
      expect(screen.queryByRole("img")).toBeNull();

      fireEvent.click(settings);
      const section = say("Channels", "渠道");
      await screen.findByRole("button", { name: section });
      if (channels)
        await waitFor(() =>
          expect(rowValue(section)?.textContent).toBe(list(channels)),
        );
      else {
        await settled();
        expect(rowValue(section)?.textContent).toBe(
          say("Not connected", "未连接"),
        );
      }
      expect(rowValue(section)!.classList.contains("text-warn")).toBe(
        channels !== "",
      );
    });

    it("adds the bots to the Telegram row only", async () => {
      become("user");
      place.apps = [];
      place.bots = [
        heldBot(),
        heldBot({ id: "link-b" }),
        bot({ id: "link-c" }),
      ];
      show({ zh });
      await settled();
      await expectName(zh, 1);
      const settings = openWindow();
      expect(settings.textContent).toContain(list("Telegram"));
      fireEvent.click(settings);
      const words = say("2 to check", "2 个需要处理");
      await waitFor(() =>
        expect(rowValue("Telegram")?.textContent).toBe(words),
      );
      expect(rowValue("Telegram")!.classList.contains("text-warn")).toBe(true);
    });

    it("says on Telegram's row in Channels how many bots to check", async () => {
      place.bots = [bot(), heldBot({ id: "link-b" })];
      show({ zh });
      await settled();
      fireEvent.click(openWindow());
      fireEvent.click(
        await screen.findByRole("button", { name: say("Channels", "渠道") }),
      );
      const row = await screen.findByRole("button", { name: /^Telegram/ });
      await waitFor(() =>
        // Without a picture the app's first letter stands before its name.
        expect(row.textContent).toBe(
          "TTelegram" + say("1 to check", "1 个需要处理"),
        ),
      );
    });

    it.each([
      [
        "with an app the configuration decides",
        () => void (place.apps = [app(local)]),
      ],
      [
        "while the apps cannot be read",
        () => {
          product.mode = "pack";
          place.answers["GET /api/channels/providers"] = () => json({}, 500);
        },
      ],
    ] as const)("names Telegram on the row Channels %s", async (_, set) => {
      set();
      place.bots = [heldBot()];
      show({ zh });
      await settled();
      await expectName(zh, 1);
      const settings = openWindow();
      expect(settings.textContent).toContain(list("Telegram"));
      fireEvent.click(settings);
      await waitFor(() =>
        expect(rowValue(say("Channels", "渠道"))?.textContent).toBe(
          list("Telegram"),
        ),
      );
    });
  });
}

/** A connections answer with one account of the person's own that broke. */
const oneBroken = () =>
  json({
    services: [{ personal: { state: "needs-reconnect" }, company: null }],
  });

describe.each([false, true])("the line under Connections, Chinese %s", (zh) => {
  const say = (en: string, cn: string) => (zh ? cn : en);
  const section = say("Connections", "连接");

  async function openRows() {
    place.answers["GET /api/connections"] = oneBroken;
    show({ zh });
    await settled();
    const settings = openWindow();
    const window = settings.textContent;
    fireEvent.click(settings);
    await screen.findByRole("button", { name: section });
    return window;
  }

  it.each(["admin", "user"] as const)(
    "names what to check as the window does, to %s",
    async (role) => {
      become(role);
      faults.services = ["Sample Mail", "Sample Pay"];
      const words = say(
        "To check: Sample Mail and Sample Pay",
        "需要处理：Sample Mail和Sample Pay",
      );
      expect(await openRows()).toContain(words);
      await waitFor(() => expect(rowValue(section)?.textContent).toBe(words));
      expect(rowValue(section)!.classList.contains("text-warn")).toBe(true);
      // The names are read whole.
      expect(rowValue(section)!.classList.contains("truncate")).toBe(false);
    },
  );

  it("keeps the count of what this person cannot put right", async () => {
    become("user");
    await openRows();
    await waitFor(() =>
      expect(rowValue(section)?.textContent).toBe(
        say("1 needs reconnecting", "1 个连接需要重新连接"),
      ),
    );
    expect(rowValue(section)!.classList.contains("text-warn")).toBe(false);
  });

  it("adds the section to a name that is in both lists", async () => {
    place.apps = [app(), stopped({ display_name: "Slack" })];
    faults.services = ["Sample Mail", "Slack"];
    const channels = say("Channels", "渠道");
    const names = say(
      "To check: Slack (Channels), Sample Mail, and Slack (Connections)",
      "需要处理：Slack（渠道）、Sample Mail和Slack（连接）",
    );
    expect(await openRows()).toContain(names);
    // Each row names one section, so nothing there is alike.
    await waitFor(() =>
      expect(rowValue(channels)?.textContent).toBe(
        say("To check: Slack", "需要处理：Slack"),
      ),
    );
    expect(rowValue(section)?.textContent).toBe(
      say("To check: Sample Mail and Slack", "需要处理：Sample Mail和Slack"),
    );
  });
});

describe("the row Channels beside an app that is switched off", () => {
  const off = { switched_on: false, running: false, connectable: false };
  const qq = () => account({ id: "second", provider: "qq" });
  it.each([
    [false, [account(), qq()], "QQ"],
    [false, [account()], "1 account kept"],
    [false, [account(), account({ id: "third" })], "2 accounts kept"],
    [true, [account()], "保留 1 个账号"],
    [true, [account(), account({ id: "third" })], "保留 2 个账号"],
  ])("says what works or is kept, Chinese %s, case %#", async (...row) => {
    const [zh, accounts, words] = row;
    place.apps = [app(off), app({ provider: "qq", display_name: "QQ" })];
    place.accounts = accounts;
    place.telegram = null;
    show({ zh });
    await settled();
    fireEvent.click(openWindow());
    const name = zh ? "渠道" : "Channels";
    await screen.findByRole("button", { name });
    await waitFor(() => expect(rowValue(name)?.textContent).toBe(words));
  });
});

describe("what is not marked", () => {
  const waiting = {
    state: "waiting_connect",
    connected_as: null,
    connect_expires_at: ago(-600),
  } as const;
  it.each([
    [
      "an app switched off",
      () => {
        place.apps = [
          stopped({ switched_on: false, unavailable_reason: undefined }),
        ];
      },
    ],
    [
      "an app without keys",
      () => {
        place.apps = [stopped({ configured: false, switched_on: false })];
      },
    ],
    [
      "an app no longer offered",
      () => void (place.apps = [stopped({ withdrawn: true })]),
    ],
    [
      // Nothing is known against it, so people may still connect it.
      "an app whose state could not be read",
      () => {
        place.apps = [
          stopped({ connectable: true, unavailable_reason: undefined }),
        ];
      },
    ],
    [
      "Telegram among the apps, not running, while the bots are well",
      () => {
        place.apps = [
          stopped({ provider: "telegram", display_name: "Telegram" }),
        ];
        place.bots = [bot()];
      },
    ],
    [
      "Telegram switched off here",
      () => {
        place.telegram = PAUSED;
        place.bots = [heldBot()];
      },
    ],
    [
      "Telegram, which this installation turned off",
      () => {
        place.telegram = PROVIDER_OFF;
        place.bots = [heldBot()];
      },
    ],
    ...[
      "secret-missing",
      "secret-invalid",
      "host-changed",
      "polled-elsewhere",
      "misconfigured",
    ]
      // The provider repairs these, and the person has nothing to press.
      .map(
        (reason) =>
          [
            `Telegram stopped by ${reason}`,
            () => {
              place.telegram = { enabled: true, bots: "unavailable", reason };
              place.bots = [heldBot()];
            },
          ] as const,
      ),
    [
      "a bot nobody has started yet",
      () => void (place.bots = [bot({ ...waiting })]),
    ],
    [
      "a bot while Telegram cannot be reached",
      () => void (place.bots = [bot({ health: "unreachable" })]),
    ],
    [
      "services an older server counts without their names",
      () => {
        place.answers["GET /api/features"] = () =>
          json({ telegram: READY, connection_sign_in: { attention: 2 } });
      },
    ],
  ] as const)("%s", async (_, set) => {
    set();
    show();
    await settled();
    await expectName(false, 0);
    expect(openWindow().textContent).toBe("Settings");
  });

  const refused = () => json({}, 500);
  it.each([
    ["/api/features", 0],
    ["/api/channels/providers", 3],
    ["/api/telegram-bots", 3],
  ] as const)(
    "no mark and no error appear when %s cannot be read",
    async (path, rest) => {
      place.apps = [app(), stopped()];
      place.bots = [heldBot()];
      faults = { services: ["Sample Mail"], aiModels: true };
      place.answers[`GET ${path}`] = refused;
      show();
      await settled();
      // Without the first read nobody knows whether Telegram is offered.
      await expectName(false, path === "/api/features" ? 1 : rest);
      expect(screen.queryByRole("alert")).toBeNull();
    },
  );

  it.each([
    ["is paused", "agent_unavailable", "suspended", 0],
    ["could not be read", "agent_unavailable", 500, 0],
    ["is gone", "agent_unavailable", 404, 1],
    // A refused token is this person's to replace, whatever the synth does.
    ["is paused, with a refused token", "token_rejected", "suspended", 1],
    ["could not be read, with a refused token", "token_rejected", 500, 1],
  ] as const)("a bot whose synth %s", async (_, health, answer, count) => {
    const target = instance({ status: "suspended" });
    place.answers[`GET /api/agent-instances/${target.id}`] = () =>
      typeof answer === "number" ? json({}, answer) : json(target);
    place.bots = [
      bot({ agent_kind: "instance", agent_ref: target.id, health }),
    ];
    show();
    await settled();
    await expectName(false, count);
  });

  it("a bot whose synth is still being read", async () => {
    const target = instance();
    let answer!: (response: Response) => void;
    place.answers[`GET /api/agent-instances/${target.id}`] = () =>
      new Promise<Response>((resolve) => (answer = resolve));
    place.bots = [
      bot({
        agent_kind: "instance",
        agent_ref: target.id,
        health: "agent_unavailable",
      }),
    ];
    show();
    await waitFor(() => expect(answer).toBeTruthy());
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    await expectName(false, 0);
    answer(json({}, 404));
    await expectName(false, 1);
  });

  it("Telegram twice, when it stands among the apps as well", async () => {
    place.apps = [stopped({ provider: "telegram", display_name: "Telegram" })];
    place.bots = [heldBot()];
    show();
    await settled();
    await expectName(false, 1);
    expect(openWindow().textContent).toBe("Settings To check: Telegram");
  });

  it("an app that was switched on a moment ago", async () => {
    rs.useFakeTimers();
    place.apps = [stopped()];
    show();
    fireEvent.click(screen.getByRole("button", { name: "Switch Discord on" }));
    for (const wait of [100, 14_000]) {
      await pass(wait);
      expect(mark(nameButton())).toBeNull();
    }
    await pass(2_000);
    expect(nameButton().getAttribute("aria-label")).toBe(spoken(false, 1));
  });
});

describe("the reads behind the mark", () => {
  const paths = [
    "/api/features",
    "/api/channels/providers",
    "/api/telegram-bots",
  ];
  /** What the menu with the list asked for when a page was opened. */
  const RELEASED = { features: 2, providers: 1, bots: 1, synth: 1, other: 0 };

  function count(synth: string) {
    const reads = (path: string) => place.reads(path);
    const known = [...paths, `/api/agent-instances/${synth}`];
    return {
      features: reads(paths[0]!),
      providers: reads(paths[1]!),
      bots: reads(paths[2]!),
      synth: reads(known[3]!),
      other: place.calls.filter(
        (call) => !known.some((path) => call === `GET ${path}`),
      ).length,
    };
  }

  it.each(["admin", "user"] as const)(
    "a page asks no more than before, for %s",
    async (role) => {
      become(role);
      const target = instance();
      place.answers[`GET /api/agent-instances/${target.id}`] = () =>
        json(target);
      place.apps = [app(), stopped()];
      place.bots = [
        heldBot(),
        bot({ id: "link-b", agent_kind: "instance", agent_ref: target.id }),
      ];
      faults = { services: ["Sample Mail"], aiModels: true };
      show();
      await settled();
      const now = count(target.id);
      for (const [what, reads] of Object.entries(RELEASED))
        expect(now[what as keyof typeof now], what).toBeLessThanOrEqual(reads);
    },
  );

  it("a folded menu does not ask for the bots until it is opened", async () => {
    place.bots = [heldBot()];
    show({ menuOpen: false });
    await settled();
    expect(place.reads("/api/telegram-bots")).toBe(0);
    fireEvent.click(screen.getByRole("button", { name: "Fold the menu" }));
    await expectName(false, 1);
  });

  it.each([
    ["switched off here", PAUSED],
    ["turned off for the installation", PROVIDER_OFF],
    [
      "stopped",
      { enabled: true, bots: "unavailable", reason: "secret-missing" },
    ],
  ] as const)("Telegram %s: nobody asks for the bots", async (_, telegram) => {
    place.telegram = telegram;
    place.bots = [heldBot()];
    show();
    await settled();
    expect(paths.map((path) => place.reads(path))).toEqual([1, 1, 0]);
  });

  it("on a phone, opening the menu triggers the reads and the window lists the names", async () => {
    viewport(360);
    place.apps = [stopped()];
    place.bots = [heldBot()];
    faults.services = ["Sample Mail"];
    show();
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(paths.map((path) => place.reads(path))).toEqual([0, 0, 0]);

    fireEvent.click(screen.getByRole("button", { name: "Fold the menu" }));
    await expectName(false, 3);
    // Pressing the name closes the sheet the name stands in.
    expect(openWindow().textContent).toBe(
      "Settings To check: Telegram, Discord, and Sample Mail",
    );
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Menu" })).toBeNull(),
    );
    // The window still follows what is repaired elsewhere.
    place.apps = [app()];
    place.bots = [bot()];
    faults = { ...NO_FAULT };
    act(() => void window.dispatchEvent(new Event("visibilitychange")));
    await waitFor(() => expect(screen.queryByText(/To check/)).toBeNull());
  });

  const FAULTS = [
    [
      "a service",
      () => void (faults.services = ["Sample Mail"]),
      "/api/features",
    ],
    ["a bot", () => void (place.bots = [heldBot()]), "/api/telegram-bots"],
    [
      "an app",
      () => void (place.apps = [stopped()]),
      "/api/channels/providers",
    ],
    ["the AI models", () => void (faults.aiModels = true), "/api/features"],
  ] as const;

  it.each(FAULTS)(
    "a re-read that fails takes the mark of %s away until one succeeds",
    async (_, set, path) => {
      rs.useFakeTimers();
      set();
      show();
      await pass(100);
      expect(nameButton().getAttribute("aria-label")).toBe(spoken(false, 1));

      const answer = place.answers[`GET ${path}`];
      place.answers[`GET ${path}`] = () => json({}, 500);
      await pass(16_000);
      expect(nameButton().getAttribute("aria-label")).toBe(spoken(false, 0));
      expect(mark(nameButton())).toBeNull();
      expect(screen.queryByRole("alert")).toBeNull();

      if (answer) place.answers[`GET ${path}`] = answer;
      else delete place.answers[`GET ${path}`];
      await pass(16_000);
      expect(nameButton().getAttribute("aria-label")).toBe(spoken(false, 1));
    },
  );

  it("a tab out of sight asks nothing", async () => {
    rs.useFakeTimers();
    FAULTS.forEach(([, set]) => set());
    show();
    await pass(100);
    expect(nameButton().getAttribute("aria-label")).toBe(spoken(false, 4));
    rs.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    rs.spyOn(document, "hidden", "get").mockReturnValue(true);
    window.dispatchEvent(new Event("visibilitychange"));
    const before = place.calls.length;
    await pass(60_000);
    expect(place.calls.length).toBe(before);
  });

  it("asks about a stopped app less often where each read tries to start it", async () => {
    rs.useFakeTimers();
    place.apps = [stopped(local)];
    show();
    await pass(100);
    expect(nameButton().getAttribute("aria-label")).toBe(spoken(false, 1));
    await pass(50_000);
    expect(place.reads("/api/channels/providers")).toBe(1);
    await pass(15_000);
    expect(place.reads("/api/channels/providers")).toBe(2);
  });

  it("never asks again about the apps for somebody who cannot repair them", async () => {
    rs.useFakeTimers();
    become("user");
    place.apps = [stopped()];
    show();
    await pass(120_000);
    expect(place.reads("/api/channels/providers")).toBe(1);
  });

  it.each(FAULTS.map(([what, set]) => [what, set] as const))(
    "the mark goes by itself once %s is repaired elsewhere",
    async (_, set) => {
      rs.useFakeTimers();
      set();
      show();
      await pass(100);
      expect(nameButton().getAttribute("aria-label")).toBe(spoken(false, 1));
      expect(openWindow().textContent).toContain("To check: ");

      faults = { ...NO_FAULT };
      place.bots = [bot()];
      place.apps = [app()];
      await pass(20_000);
      expect(nameButton().getAttribute("aria-label")).toBe(spoken(false, 0));
      expect(mark(nameButton())).toBeNull();
      expect(screen.queryByText(/To check/)).toBeNull();
    },
  );

  it("a mark that stands asks only where its fault is, and nothing asks without one", async () => {
    rs.useFakeTimers();
    place.bots = [heldBot()];
    show();
    await pass(100);
    const before = paths.map((path) => place.reads(path));
    await pass(60_000);
    const after = paths.map((path) => place.reads(path));
    expect(after.slice(0, 2)).toEqual(before.slice(0, 2));
    expect(after[2]).toBeGreaterThan(before[2]!);

    place.bots = [bot()];
    await pass(20_000);
    const quiet = place.calls.length;
    await pass(60_000);
    expect(place.calls.length).toBe(quiet);
  });

  it("a link that runs out is marked, though no answer changed", async () => {
    rs.useFakeTimers();
    place.bots = [
      bot({
        state: "waiting_connect",
        connected_as: null,
        connect_expires_at: ago(-2),
      }),
    ];
    show();
    await pass(100);
    expect(mark(nameButton())).toBeNull();
    await pass(6_000);
    expect(nameButton().getAttribute("aria-label")).toBe(spoken(false, 1));
  });
});

describe.each([false, true])("the line under Channels, Chinese %s", (zh) => {
  const say = (en: string, cn: string) => (zh ? cn : en);
  const section = say("Channels", "渠道");
  const nothing = say("Not connected", "未连接");
  const off = () =>
    app({
      switched_on: false,
      running: false,
      connectable: false,
    });
  const line = async () => {
    show({ zh });
    await settled();
    fireEvent.click(openWindow());
    await screen.findByRole("button", { name: section });
    await settled();
    return rowValue(section)?.textContent;
  };

  it.each([
    [
      "a Telegram bot alone",
      () => void (place.bots = [bot()]),
      "Telegram",
      "Telegram",
    ],
    [
      "a bot and an account, sorted as on the page",
      () => {
        place.apps = [app(), app({ provider: "telegram", display_name: "TG" })];
        place.accounts = [account()];
        place.bots = [bot()];
      },
      "Slack, Telegram",
      "Slack、Telegram",
    ],
    [
      "Telegram first where the answer does not place it",
      () => {
        place.accounts = [account()];
        place.bots = [bot(), bot({ id: "link-b" })];
      },
      "Telegram, Slack",
      "Telegram、Slack",
    ],
    [
      "an account of an app that is stopped, for a person",
      () => {
        become("user");
        place.apps = [stopped()];
        place.accounts = [account({ provider: "discord" })];
      },
      "1 account kept",
      "保留 1 个账号",
    ],
    [
      "an account of an app that is withdrawn",
      () => {
        place.apps = [app({ withdrawn: true, connectable: false })];
        place.accounts = [account()];
      },
      "1 account kept",
      "保留 1 个账号",
    ],
    [
      "a bot while the installation cannot run Telegram",
      () => {
        place.telegram = {
          ...READY,
          bots: "unavailable",
          reason: "secret-missing",
        };
        place.bots = [bot()];
      },
      "1 account kept",
      "保留 1 个账号",
    ],
    [
      "a kept account beside a working bot",
      () => {
        place.apps = [off()];
        place.accounts = [account()];
        place.bots = [bot()];
      },
      "Telegram",
      "Telegram",
    ],
    [
      "a bot kept while Telegram is switched off",
      () => {
        place.telegram = PAUSED;
        place.bots = [bot()];
      },
      "1 account kept",
      "保留 1 个账号",
    ],
    [
      "a kept account beside a bot that waits",
      () => {
        place.apps = [off()];
        place.accounts = [account()];
        place.bots = [bot({ state: "waiting_connect", connected_as: null })];
      },
      "1 account kept",
      "保留 1 个账号",
    ],
    [
      "a bot that only waits for Start",
      () =>
        void (place.bots = [
          bot({
            state: "waiting_connect",
            connected_as: null,
            connect_expires_at: ago(-600),
          }),
        ]),
      "Waiting for you to press Start",
      "等待你按下开始",
    ],
    [
      "a waiting bot whose Start cannot work, Telegram being off",
      () => {
        place.telegram = PAUSED;
        place.bots = [bot({ state: "waiting_connect", connected_as: null })];
      },
      "Not connected",
      "未连接",
    ],
    ["nothing at all", () => undefined, "Not connected", "未连接"],
  ] as const)("%s", async (_, set, en, cn) => {
    set();
    expect(await line()).toBe(say(en, cn));
  });

  it("names an app that is just starting", async () => {
    place.apps = [stopped()];
    place.accounts = [account({ provider: "discord" })];
    show({ zh });
    await settled();
    fireEvent.click(screen.getByText("Switch Discord on"));
    fireEvent.click(openWindow());
    await screen.findByRole("button", { name: section });
    await waitFor(() => expect(rowValue(section)?.textContent).toBe("Discord"));
  });

  it.each([
    ["being read", () => new Promise<Response>(() => undefined)],
    ["not to be read", () => json({}, 500)],
  ])("does not deny a bot while the bots are %s", async (_, answer) => {
    place.answers["GET /api/telegram-bots"] = answer;
    show({ zh });
    await waitFor(() =>
      expect(place.reads("/api/channels/providers")).toBeGreaterThan(0),
    );
    fireEvent.click(openWindow());
    await screen.findByRole("button", { name: section });
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(rowValue(section)?.textContent ?? "").not.toContain(nothing);
  });

  it("does not deny a bot where the installation gives no answer about Telegram", async () => {
    place.answers["GET /api/features"] = () => json({}, 500);
    place.bots = [bot()];
    show({ zh });
    // The first read and its two repeats.
    await waitFor(() =>
      expect(place.reads("/api/features")).toBeGreaterThanOrEqual(3),
    );
    fireEvent.click(openWindow());
    await screen.findByRole("button", { name: section });
    await act(() => new Promise((resolve) => setTimeout(resolve, 100)));
    expect(rowValue(section)?.textContent ?? "").not.toContain(nothing);
  });

  it("warns on the Channels list where an app or a bot does not work", async () => {
    place.apps = [app(), stopped()];
    place.bots = [heldBot()];
    show({ zh });
    await settled();
    fireEvent.click(openWindow());
    fireEvent.click(await screen.findByRole("button", { name: section }));
    const words = [
      say("1 to check", "1 个需要处理"),
      say("Not working at the moment", "暂时无法使用"),
    ];
    for (const text of words)
      expect(
        (await screen.findByText(text)).classList.contains("text-warn"),
      ).toBe(true);
    expect(
      screen
        .getByText(say("Not connected", "未连接"))
        .classList.contains("text-warn"),
    ).toBe(false);
  });
});

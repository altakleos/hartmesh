import { afterEach, describe, expect, it, rs } from "@rstest/core";
import {
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
const i18n = rs.hoisted(() => ({ t: {} as unknown, locale: "en-US" }));
rs.mock("@/core/i18n/hooks", () => ({ useI18n: () => i18n }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "alice", system_role: "user" } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({
    administrator: false,
    providerName: null,
    providerLabel: null,
    supportURL: null,
  }),
  useTelegram: () => ({ known: true }),
  useStorage: () => ({ reason: null }),
}));

import { TelegramBotRow } from "@/components/workspace/telegram/bot-row";
import { fetch } from "@/core/api/fetcher";
import { CLOSED_TELEGRAM } from "@/core/features/api";
import { createEnUS } from "@/core/i18n/locales/en-US";
import { createZhCN } from "@/core/i18n/locales/zh-CN";
import type { Bot } from "@/core/telegram-bots/api";
import { rowOf, type RowInput } from "@/core/telegram-bots/rows";
import type { TelegramStrings } from "@/core/telegram-bots/text";
import type { AgentTarget } from "@/core/telegram-bots/web-pages";

import {
  ago,
  bot,
  type Call,
  clearClients,
  instance,
  json,
  renderWithClient,
  server,
} from "./support";

const LONG = "Conversations of the workshop, warehouse and office together";
const SYNTH = instance();
const SHARED = { access: "shared" as const, owner_id: "bob" };
const READY = {
  ...CLOSED_TELEGRAM,
  known: true,
  enabled: true,
  bots: "ready" as const,
};
const READER = { admin: false, provider: "Acme" };
const WAITING = { state: "waiting_connect", connected_as: null };
const WORDS = {
  en: {
    t: createEnUS("HartMesh"),
    locale: "en-US",
    colon: ": ",
    open: "Open",
    connect: "Connect",
    change: "Change setup",
    openLong: "Open in Telegram",
    connectLong: "Connect Telegram",
  },
  zh: {
    t: createZhCN("HartMesh"),
    locale: "zh-CN",
    colon: "：",
    open: "打开",
    connect: "连接",
    change: "更改设置",
    openLong: "在 Telegram 中打开",
    connectLong: "连接 Telegram",
  },
};
type Language = keyof typeof WORDS;
type Act = keyof TelegramStrings["action"];

const ALL: Act[] = ["pasteToken", "applyProfile", "otherAccount", "remove"];
const FAULTY: Act[] = ["pasteToken", "otherAccount", "remove"];
const UNBOUND: Act[] = ["pasteToken", "applyProfile", "remove"];

interface State {
  bot: Partial<Bot>;
  input?: Partial<RowInput>;
  target?: "custom_agent" | "chat";
  /** Stands beside the links; the words "kind" mean whose the synth is. */
  line?: "kind" | ((strings: TelegramStrings) => string);
  open?: boolean;
  /** Stand under the row, whole. */
  sentences?: (strings: TelegramStrings, name: string) => string[];
  buttons?: Act[];
  /** All of them ask for something, or as many as this from the first on. */
  warn?: boolean | number;
  setup: Act[];
}

const STATES: Record<string, State> = {
  "switched off for everybody": {
    bot: {},
    input: { feature: { ...READY, enabled: false, reason: "off" } },
    line: (s) => s.state.sectionPaused,
    setup: ["otherAccount", "remove"],
  },
  "a state this page does not know": {
    bot: { health: "newer" },
    sentences: (s) => [s.unavailable.unknown],
    setup: FAULTY,
  },
  held: {
    bot: { state: "held" },
    sentences: (s) => [s.state.held],
    buttons: ["reconnect"],
    warn: true,
    setup: UNBOUND,
  },
  "tokens nobody can open": {
    bot: {},
    input: {
      feature: { ...READY, bots: "unavailable", reason: "secret-missing" },
    },
    sentences: (s) => [s.state.unreadableHost({ provider: "Acme" })],
    setup: ["otherAccount", "remove"],
  },
  "its own token cannot be opened": {
    bot: { health: "secret_unreadable" },
    sentences: (s) => [s.state.unreadableKey],
    buttons: ["pasteToken"],
    warn: true,
    setup: FAULTY,
  },
  "token rejected": {
    bot: { health: "token_rejected" },
    sentences: (s) => [s.state.tokenRejected],
    buttons: ["pasteToken"],
    warn: true,
    setup: FAULTY,
  },
  "used by another service": {
    bot: { health: "conflict", webhook_host: "x.test" },
    sentences: (s) => [s.state.conflictWebhook],
    buttons: ["useHere"],
    warn: true,
    setup: FAULTY,
  },
  "used by another program": {
    bot: { health: "conflict" },
    sentences: (s) => [s.state.conflict, s.state.conflictFix.pasted],
    buttons: ["pasteToken"],
    warn: true,
    setup: FAULTY,
  },
  "no longer checked": {
    bot: { health: "conflict", probing_ended: true },
    sentences: (s) => [
      s.state.conflict,
      s.state.conflictFix.pasted,
      s.state.conflictStopped,
    ],
    buttons: ["pasteToken", "tryNow"],
    warn: true,
    setup: FAULTY,
  },
  stopped: {
    bot: { health: "stopped" },
    sentences: (s) => [s.state.stopped(READER)],
    buttons: ["tryNow"],
    warn: true,
    setup: FAULTY,
  },
  "Telegram out of reach": {
    bot: { health: "unreachable" },
    sentences: (s) => [s.state.unreachable],
    setup: FAULTY,
  },
  "turned off by somebody else": {
    bot: { health: "policy_off" },
    input: {
      instance: { ...SYNTH, access: "shared", owner_id: null },
    },
    sentences: (s, name) => [s.state.notAllowed({ name })],
    setup: FAULTY,
  },
  "access lost": {
    bot: {},
    input: { instance: null },
    line: undefined,
    sentences: (s, name) => [s.state.noAccess({ name })],
    buttons: ["remove"],
    warn: true,
    setup: ALL,
  },
  "its custom agent is gone": {
    bot: { health: "agent_unavailable" },
    target: "custom_agent",
    sentences: (s, name) => [s.state.agentGone({ name })],
    buttons: ["remove"],
    warn: true,
    setup: FAULTY,
  },
  "the synth is paused": {
    bot: {},
    input: { instance: { ...SYNTH, status: "suspended" } },
    open: true,
    sentences: (s, name) => [s.state.paused({ name })],
    setup: ALL,
  },
  "blocked in Telegram": {
    bot: { state: "blocked" },
    open: true,
    sentences: (s, name) => [s.state.blocked({ name })],
    warn: true,
    setup: ALL,
  },
  "being set up": {
    bot: { ...WAITING, profile_synced: false, created_at: ago(1) },
    line: (s) => s.state.preparing,
    setup: UNBOUND,
  },
  "link expired": {
    bot: { ...WAITING, connect_expires_at: ago(1) },
    sentences: (s) => [s.state.expired],
    buttons: ["newLink"],
    warn: true,
    setup: UNBOUND,
  },
  "waits for Start": {
    bot: { ...WAITING, connect_expires_at: ago(-600) },
    sentences: (s) => [s.state.waiting],
    buttons: ["openChat"],
    setup: UNBOUND,
  },
  "replaced by another bot": {
    bot: { ...WAITING, connect_expires_at: ago(-600) },
    input: { replaced: true },
    sentences: (s, name) => [s.state.replaced({ name })],
    buttons: ["openChat"],
    setup: UNBOUND,
  },
  "after another program": {
    bot: { acts_paused_since: "2026-01-01T00:00:00Z" },
    sentences: (s) => [
      s.state.afterConflict.agent({
        time: new Date("2026-01-01T00:00:00Z").toLocaleString(),
      }),
    ],
    buttons: ["thatWasMe", "pasteToken"],
    warn: true,
    setup: ALL,
  },
  "the synth cannot work": {
    bot: {},
    input: {
      execution: { execution: "unavailable", reason: "operator-hold" },
    },
    open: true,
    sentences: (s, name) => [s.state.cannotWork({ name })],
    setup: ALL,
  },
  "a message was not delivered": {
    bot: { delivery_failed: 1 },
    open: true,
    sentences: (s) => [s.state.deliveryFailed],
    warn: true,
    setup: ALL,
  },
  "one not delivered while others arrive late": {
    bot: { delivery_failed: 1, limited_since: ago(60) },
    open: true,
    sentences: (s) => [s.state.deliveryFailed, s.state.limited],
    warn: 1,
    setup: ALL,
  },
  "messages arrive late": {
    bot: { limited_since: ago(60), delivery_degraded: true },
    open: true,
    sentences: (s) => [s.state.limited, s.state.deliveryPending],
    setup: ALL,
  },
  "the ordinary chat, token rejected": {
    bot: { health: "token_rejected" },
    target: "chat",
    sentences: (s) => [s.state.tokenRejected],
    buttons: ["pasteToken"],
    warn: true,
    setup: FAULTY,
  },
  "a custom agent, connected": {
    bot: {},
    target: "custom_agent",
    line: (s) => s.state.connected({ telegramName: "Rosa" }),
    open: true,
    setup: ALL,
  },
  "waits for Start of its creator": {
    bot: { ...WAITING, bind_mode: "creator" },
    sentences: (s) => [s.state.waiting],
    buttons: ["openChat"],
    setup: UNBOUND,
  },
  "name out of date": {
    bot: { profile_synced: false },
    sentences: (s) => [s.state.profileStale],
    buttons: ["applyProfile"],
    warn: true,
    setup: ALL,
  },
  protected: {
    bot: { policy: "protected" },
    open: true,
    sentences: (s, name) => [
      s.state.connectedProtected({ name, telegramName: "Rosa" }),
    ],
    setup: ALL,
  },
  connected: {
    bot: {},
    line: (s) => s.state.connected({ telegramName: "Rosa" }),
    open: true,
    setup: ALL,
  },
};

const onDialog = rs.fn();

function draw(
  language: Language,
  name: string,
  { bot: fields, input, target: kind }: Omit<State, "setup">,
  options: { noBot?: boolean; blocked?: string } = {},
) {
  Object.assign(i18n, {
    t: WORDS[language].t,
    locale: WORDS[language].locale,
  });
  const { calls, handle } = server({
    "GET /api/v1/auth/users?ids=bob": () =>
      json({
        users: [
          { id: "bob", name: "Bob", email: "bob@example.test", active: true },
        ],
      }),
    "POST /api/telegram-bots/link-a/connect": () =>
      json({ url: "https://t.me/x?start=c", expires_at: ago(-600) }),
  });
  rs.mocked(fetch).mockImplementation(handle);
  const target: AgentTarget =
    kind === "chat"
      ? { kind: "chat" }
      : kind === "custom_agent"
        ? { kind: "custom_agent", name }
        : { kind: "agent", id: SYNTH.id, name };
  const synth =
    kind || input?.instance === null
      ? undefined
      : { ...SYNTH, ...input?.instance, name };
  const link = options.noBot
    ? null
    : bot({
        agent_kind:
          kind === "chat" ? "lead_agent" : (kind ?? ("instance" as const)),
        agent_ref:
          kind === "chat"
            ? "lead_agent"
            : kind === "custom_agent"
              ? name
              : SYNTH.id,
        ...fields,
      });
  renderWithClient(
    <ul>
      <TelegramBotRow
        row={{ target, name, bot: link, instance: synth }}
        view={rowOf({
          name,
          bot: link,
          feature: READY,
          reader: READER,
          now: Date.now(),
          ...input,
          ...(kind ? {} : { instance: synth ?? null }),
        })}
        now={Date.now()}
        disabledBecause={options.blocked ?? null}
        onDialog={onDialog}
      />
    </ul>,
  );
  const row = document.querySelector<HTMLElement>("[data-telegram-row]")!;
  return { row, line: row.firstElementChild as HTMLElement, calls };
}

/** What stands beside the picture: the name, the state and the links. */
const words = (line: HTMLElement) => line.children[1]?.textContent;
const controls = (part: HTMLElement) => [
  ...part.querySelectorAll<HTMLElement>("a, button"),
];

afterEach(() => {
  cleanup();
  clearClients();
  onDialog.mockReset();
  rs.restoreAllMocks();
  rs.mocked(fetch).mockReset();
});

describe.each(["en", "zh"] as const)("a bot's low row, %s", (language) => {
  const say = WORDS[language];
  const strings = say.t.telegramBots;

  describe.each([["Mira"], [LONG]])("named %s", (name) => {
    it.each(Object.entries(STATES))("%s", async (_state, state) => {
      const { row, line } = draw(language, name, state);
      const kind = state.target
        ? state.target === "chat"
          ? ""
          : strings.kind.custom_agent
        : state.input?.instance === null
          ? ""
          : state.input?.instance?.access === "shared"
            ? strings.kind.synthOwnerless
            : strings.kind.synth;
      const beside =
        typeof state.line === "function" ? state.line(strings) : kind;
      expect(words(line)).toBe(
        name + beside + (state.open ? say.open : "") + say.change,
      );
      // The row has two parts, the picture and the words.
      expect(line.children).toHaveLength(2);

      const sentences = state.sentences?.(strings, name) ?? [];
      for (const [place, sentence] of sentences.entries()) {
        const shown = within(row).getByText(sentence);
        expect(line.contains(shown)).toBe(false);
        expect(shown.closest(".text-warn") !== null).toBe(
          typeof state.warn === "number" ? place < state.warn : !!state.warn,
        );
      }
      expect(
        controls(row)
          .filter((control) => !line.contains(control))
          .map((control) => control.textContent),
      ).toEqual((state.buttons ?? []).map((act) => strings.action[act]));

      const setup = within(line).getByRole("button", {
        name: say.change + say.colon + strings.row.menuTitle({ name }),
      });
      if (state.open)
        expect(
          within(line)
            .getByRole("link", { name: say.openLong + say.colon + name })
            .getAttribute("href"),
        ).toBe("https://t.me/chat_abc_bot");
      // The address and the last message left the row.
      expect(row.textContent).not.toContain("@chat_abc_bot");
      expect(row.textContent).not.toContain(strings.row.neverUsed);

      fireEvent.click(setup);
      const dialog = await screen.findByRole("dialog", {
        name: strings.row.menuTitle({ name }),
      });
      // The address stands right under the title, and the acts after it.
      const said = dialog.textContent ?? "";
      const title = strings.row.menuTitle({ name });
      expect(said.indexOf("@chat_abc_bot")).toBe(
        said.indexOf(title) + title.length,
      );
      expect(said.indexOf(strings.action[state.setup[0]!])).toBeGreaterThan(
        said.indexOf("@chat_abc_bot"),
      );
      expect(said.includes(strings.row.neverUsed)).toBe(
        (state.bot.state ?? "connected") === "connected",
      );
      expect(
        within(dialog)
          .getAllByRole("button")
          .map((button) => button.textContent)
          .filter((text) => Object.values(strings.action).includes(text ?? "")),
      ).toEqual(state.setup.map((act) => strings.action[act]));
    });

    it("without a bot, says whose the synth is and offers Connect", async () => {
      const { line, row } = draw(language, name, { bot: {} }, { noBot: true });
      expect(words(line)).toBe(name + strings.kind.synth + say.connect);
      within(line).getByRole("button", {
        name: say.connectLong + say.colon + name,
      });
      expect(controls(row)).toHaveLength(1);
    });
  });

  it("without a bot, names a colleague's synth by its owner", async () => {
    const { line } = draw(
      language,
      "Mira",
      { bot: {}, input: { instance: { ...SYNTH, ...SHARED } } },
      { noBot: true },
    );
    await waitFor(() =>
      expect(words(line)).toBe(
        `Mira${strings.kind.synthOwned({ owner: "Bob" })}${say.connect}`,
      ),
    );
  });

  it("without a bot, says of the ordinary chat that it is not connected", () => {
    const { line } = draw(
      language,
      "HartMesh",
      { bot: {}, target: "chat" },
      { noBot: true },
    );
    expect(words(line)).toBe(`HartMesh${strings.state.none}${say.connect}`);
  });

  it("says why nothing can be connected, and offers nothing to press", () => {
    const { row, line } = draw(
      language,
      "Mira",
      { bot: {} },
      { noBot: true, blocked: strings.refusal.ceiling },
    );
    expect(words(line)).toBe(`Mira${strings.kind.synth}`);
    expect(line.contains(within(row).getByText(strings.refusal.ceiling))).toBe(
      false,
    );
    expect(controls(row)).toHaveLength(0);
  });
});

describe("the acts of a low row", () => {
  const strings = WORDS.en.t.telegramBots;
  const settled = () => new Promise((resolve) => setTimeout(resolve, 20));
  const changes = (calls: Call[]) =>
    calls.filter(({ method }) => method !== "GET");

  it.each([
    ["Paste a new token", "token"],
    ["Connect a different Telegram account", "otherAccount"],
    ["Remove bot", "remove"],
  ])("Change setup leads from %s to its question", async (act, kind) => {
    const { calls } = draw("en", "Mira", STATES.connected!);
    fireEvent.click(
      screen.getByRole("button", { name: "Change setup: Mira's bot" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Mira's bot" });
    fireEvent.click(within(dialog).getByRole("button", { name: act }));
    expect(onDialog).toHaveBeenCalledTimes(1);
    expect(onDialog.mock.calls[0]?.[0]).toMatchObject({ kind, name: "Mira" });
    await settled();
    expect(changes(calls)).toEqual([]);
  });

  it("Change setup applies the name and picture again", async () => {
    const { calls } = draw("en", "Mira", STATES.connected!);
    fireEvent.click(
      screen.getByRole("button", { name: "Change setup: Mira's bot" }),
    );
    fireEvent.click(
      await screen.findByRole("button", { name: strings.action.applyProfile }),
    );
    await waitFor(() =>
      expect(calls.map(({ method, url }) => `${method} ${url}`)).toContain(
        "POST /api/telegram-bots/link-a/profile",
      ),
    );
  });

  it.each([
    ["token rejected", "Paste a new token", "token"],
    ["used by another service", "Use it here", "useHere"],
    ["after another program", "That was me", "thatWasMe"],
    ["access lost", "Remove bot", "remove"],
  ])("%s: %s asks first", async (state, act, kind) => {
    const { calls } = draw("en", "Mira", STATES[state]!);
    fireEvent.click(screen.getByRole("button", { name: act }));
    expect(onDialog.mock.calls[0]?.[0]).toMatchObject({ kind, name: "Mira" });
    await settled();
    expect(changes(calls)).toEqual([]);
  });

  it("opens the chat of a bot its creator made by a link, with nothing to ask", () => {
    draw("en", "Mira", STATES["waits for Start of its creator"]!);
    expect(
      screen.getByRole("link", { name: "Open the chat" }).getAttribute("href"),
    ).toBe("https://t.me/chat_abc_bot");
  });

  it.each([
    ["stopped", "Try now", "retry"],
    ["held", "Reconnect", "connect"],
    ["waits for Start", "Open the chat", "connect"],
    ["link expired", "Get a new link", "connect"],
    ["name out of date", "Apply name and picture again", "profile"],
  ])("%s: %s asks the server at once", async (state, act, path) => {
    rs.spyOn(window, "open").mockReturnValue(null);
    const { calls } = draw("en", "Mira", STATES[state]!);
    fireEvent.click(screen.getByRole("button", { name: act }));
    await waitFor(() =>
      expect(calls.map(({ method, url }) => `${method} ${url}`)).toContain(
        `POST /api/telegram-bots/link-a/${path}`,
      ),
    );
  });

  it("Change setup says when the last message came", async () => {
    const today = new Date();
    draw("en", "Mira", {
      bot: { last_update_at: today.toISOString() },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Change setup: Mira's bot" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Mira's bot" });
    const time = new Intl.DateTimeFormat("en-US", {
      hour: "numeric",
      minute: "2-digit",
    }).format(today);
    expect(dialog.textContent).toContain(strings.row.lastToday({ time }));
    expect(dialog.textContent).not.toContain("No message yet");
  });

  it("keeps the note about a name Telegram cuts under the row", () => {
    const { row, line } = draw("en", "N".repeat(70), STATES.connected!);
    const note = within(row).getByText(/Telegram shows names up to 64/);
    expect(line.contains(note)).toBe(false);
    expect(note.closest(".text-warn")).toBeNull();
  });
});

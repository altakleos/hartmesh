import {
  afterEach,
  beforeEach,
  describe,
  expect,
  rs,
  test,
} from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";

import type { ChoiceContext } from "@/core/models/chat-choice";
import type { Choice } from "@/core/models/chat-choice-api";
import type { Model } from "@/core/models/types";
import type { ChatChoicePlace } from "@/core/models/use-chat-choice";

const fetchMock = rs.hoisted(() => rs.fn());
const signedIn = rs.hoisted(() => ({ id: "ann" }));
rs.mock("@/core/api/fetcher", () => ({ fetch: fetchMock }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: signedIn.id, system_role: "user" } }),
}));

const row = (name: string, extra: Partial<Model> = {}): Model => ({
  id: name,
  name,
  model: name,
  display_name: name,
  supports_thinking: true,
  ...extra,
});
const NEW = "/api/model-choices/new-chats";
const of = (chat: string) => `/api/threads/${chat}/model-choice`;
const NOTHING: Choice = { model_name: null, mode: null };
const LARGE: Choice = { model_name: "large", mode: "ultra" };
const SMALL: Choice = { model_name: "small", mode: null };

/** What the server does with choices, for one person. */
class Server {
  open: boolean | "no answer" = true;
  models = [row("usual", { default: true }), row("small"), row("large")];
  rows = new Map<string, Choice>();
  /** Chats that are there, whether or not anything was chosen for them. */
  chats = new Set<string>();
  /** Of these, the ones in which the person has not written yet. */
  begin = new Set<string>();
  /** Paths that answer with an error when they are read. */
  unreadable: string[] = [];
  setting: Choice | null = null;
  /** Called before each save; it may wait or fail. */
  onSave: () => Promise<void> = async () => undefined;
  failsHandover = false;
  readonly calls: { method: string; path: string; body: unknown }[] = [];

  async answer(url: string, init: RequestInit = {}): Promise<Response> {
    const { pathname } = new URL(url, "http://test");
    const method = init.method ?? "GET";
    const body: unknown =
      typeof init.body === "string" ? JSON.parse(init.body) : undefined;
    this.calls.push({ method, path: pathname, body });
    const reply = (value: unknown, status = 200) =>
      new Response(status === 204 ? null : JSON.stringify(value), { status });
    const kept = (choice: Choice | null | undefined) =>
      reply({ ...(choice ?? NOTHING), kept: !!choice });

    if (pathname === "/api/features") {
      if (this.open === "no answer") throw new Error("offline");
      return reply({ ...(this.open ? { chat_model_choice: true } : {}) });
    }
    if (pathname === "/api/models") return reply({ models: this.models });
    if (pathname === "/api/model-choices/from-browser") {
      if (this.failsHandover) return reply({ detail: "down" }, 500);
      const { chats, general, new_chats } = body as {
        chats: Record<string, string>;
        general: Choice;
        new_chats: Choice;
      };
      for (const chat of this.chats) {
        const model_name = chats[chat] ?? general.model_name;
        if (!this.rows.has(chat) && (model_name ?? general.mode))
          this.rows.set(chat, { model_name, mode: general.mode });
      }
      if (!this.setting && (new_chats.model_name ?? new_chats.mode))
        this.setting = new_chats;
      return reply(null, 204);
    }
    if (method === "PUT") {
      await this.onSave();
      if (pathname === NEW) this.setting = body as Choice;
      else {
        const chat = pathname.split("/")[3]!;
        if (!this.chats.has(chat)) return reply({ detail: "none" }, 404);
        this.rows.set(chat, body as Choice);
      }
      return kept(body as Choice);
    }
    if (this.unreadable.includes(pathname))
      return reply({ detail: "down" }, 502);
    if (pathname === NEW) return kept(this.setting);
    const chat = pathname.split("/")[3]!;
    const row = this.rows.get(chat);
    return !row && this.begin.has(chat)
      ? reply({ ...NOTHING, kept: false, begins: true })
      : kept(row);
  }

  /** A message is in: what it named is kept where nothing is, and what somebody chose over what is there. */
  takes(chat: string, sent: ChoiceContext) {
    this.chats.add(chat);
    const { chosen, model_name = null, mode = null } = sent.model_choice;
    const told: Choice = { model_name, mode };
    const row = this.rows.get(chat);
    const holds =
      row ?? (this.begin.has(chat) ? this.setting : null) ?? told ?? NOTHING;
    this.begin.delete(chat);
    this.rows.set(chat, chosen || (sent.mode && !row) ? told : holds);
  }

  saves(path: string) {
    return this.calls
      .filter((call) => call.method === "PUT" && call.path === path)
      .map((call) => call.body);
  }
}

let server: Server;

beforeEach(() => {
  localStorage.clear();
  signedIn.id = "ann";
  server = new Server();
  fetchMock.mockReset();
  fetchMock.mockImplementation((url: string, init?: RequestInit) =>
    server.answer(url, init),
  );
  rs.resetModules();
});
afterEach(() => {
  cleanup();
  localStorage.clear();
});

/** One browser: its own page, with what it stored. */
async function browser() {
  const { useChatChoice } = await import("@/core/models/use-chat-choice");
  const client = new QueryClient({
    defaultOptions: { queries: { retryDelay: 1 } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return {
    client,
    /** A page with the chat `id`; `go` leads it to another. */
    async at(id: string, place: Partial<ChatChoicePlace> = {}) {
      const page = renderHook(
        (props: { id: string } & ChatChoicePlace) =>
          useChatChoice(props.id, props),
        {
          wrapper,
          initialProps: { id, isNew: false, ...place },
        },
      );
      const ready = () =>
        waitFor(() => expect(page.result.current?.isLoading).toBe(false));
      await ready();
      return {
        now: () => page.result.current!,
        page,
        async go(id: string, place: Partial<ChatChoicePlace> = {}) {
          page.rerender({ id, isNew: false, ...place });
          await ready();
        },
      };
    },
  };
}

describe("while the server doesn't keep choices", () => {
  test("nothing is asked, saved or handed over, and the browser's settings hold", async () => {
    server.open = false;
    localStorage.setItem("deerflow.model-pick", "large");
    const { useChatChoice } = await import("@/core/models/use-chat-choice");
    const client = new QueryClient();
    const { result } = renderHook(
      () => useChatChoice("one", { isNew: false }),
      {
        wrapper: ({ children }: { children: ReactNode }) => (
          <QueryClientProvider client={client}>{children}</QueryClientProvider>
        ),
      },
    );
    await waitFor(() => expect(server.calls).toHaveLength(1));
    await act(async () => undefined);
    expect(result.current).toBeNull();
    expect(server.calls.map((call) => call.path)).toEqual(["/api/features"]);
    expect(localStorage.length).toBe(1);
  });
});

describe("records by chat", () => {
  test("two chats keep their own, and another device sees the same", async () => {
    server.chats = new Set(["one", "two"]);
    server.rows.set("two", SMALL);
    const here = await browser();
    const chat = await here.at("one");
    expect(chat.now().choice).toEqual(NOTHING);
    act(() => chat.now().choose(LARGE));
    expect(chat.now().context).toMatchObject({
      model_name: "large",
      mode: "ultra",
    });
    await waitFor(() => expect(chat.now().unsaved).toBeNull());
    await chat.go("two");
    expect(chat.now().choice).toEqual(SMALL);
    await chat.go("one");
    expect(chat.now().choice).toEqual(LARGE);

    rs.resetModules();
    const there = await browser();
    expect((await there.at("one")).now().choice).toEqual(LARGE);
  });

  test("two browsers end up with one another's picks, including a chat started while one was closed", async () => {
    server.chats = new Set(["one"]);
    const there = await browser();
    const away = await there.at("one");

    rs.resetModules();
    const here = await browser();
    const begun = await here.at("new-1", { isNew: true });
    const chat = await here.at("one");
    /** What a browser says of itself; nothing here asks the client to read. */
    const happens = (event: string) =>
      act(async () => {
        window.dispatchEvent(new Event(event));
      });
    const picks = async (choice: Choice) => {
      act(() => chat.now().choose(choice));
      await waitFor(() => expect(server.rows.get("one")).toEqual(choice));
    };

    // Without a network a device keeps what it had, and reads anew once back.
    // (One window stands for both, so the other's saves still go out.)
    await happens("offline");
    act(() => begun.now().choose(SMALL));
    server.takes("new-1", begun.now().context);
    await picks(LARGE);
    expect(away.now().choice).toEqual(NOTHING);
    await happens("online");
    await waitFor(() => expect(away.now().choice).toEqual(LARGE));
    // Coming back to the window.
    await picks(SMALL);
    await happens("visibilitychange");
    await waitFor(() => expect(away.now().choice).toEqual(SMALL));
    // Opening a chat, one never seen there and then one seen before.
    await away.go("new-1");
    await waitFor(() => expect(away.now().choice).toEqual(SMALL));
    await picks(LARGE);
    await away.go("one");
    await waitFor(() => expect(away.now().choice).toEqual(LARGE));
    rs.resetModules();
    const reloaded = await (await browser()).at("new-1");
    expect(reloaded.now().choice).toEqual(SMALL);
    await reloaded.go("one");
    expect(reloaded.now().choice).toEqual(LARGE);
  });

  test("the usual thinking time and the default empty it, and the page still says so", async () => {
    server.chats = new Set(["one"]);
    server.rows.set("one", LARGE);
    const chat = await (await browser()).at("one");
    act(() => chat.now().choose({ mode: null }));
    act(() => chat.now().choose({ model_name: null }));
    await waitFor(() => expect(server.rows.get("one")).toEqual(NOTHING));
    // The server follows a page that names neither, so the mode is always said.
    expect(chat.now().context).toEqual({
      model_name: undefined,
      mode: "pro",
      model_choice: NOTHING,
    });
  });

  test("keeps a record whose model was removed", async () => {
    server.chats = new Set(["one"]);
    server.rows.set("one", { model_name: "gone", mode: null });
    const chat = await (await browser()).at("one");
    expect(chat.now().context.model_name).toBe("gone");
    expect(server.saves(of("one"))).toEqual([]);
  });
});

describe("a chat that begins", () => {
  test("its first message brings what was chosen for it, and it holds until the server is seen to keep it", async () => {
    server.setting = SMALL;
    const chat = await (await browser()).at("new-1", { isNew: true });
    expect(chat.now().choice).toEqual(SMALL);
    expect(chat.now().context.model_choice).toEqual(SMALL);
    act(() => chat.now().choose({ model_name: "large" }));
    const { context } = chat.now();
    expect(context.model_choice).toEqual({ ...named("large"), chosen: true });
    act(() => chat.now().admitted("new-1", chat.now().context.model_choice));
    // The page asks before the server has written it.
    await chat.go("new-1");
    await act(async () => undefined);
    expect(chat.now().choice).toEqual(named("large"));
    server.takes("new-1", context);
    await waitFor(
      () => expect(chat.now().context.model_choice).toEqual(named("large")),
      { timeout: 3000 },
    );
    expect(server.setting).toEqual(SMALL);
    expect(server.calls.some((call) => call.method === "PUT")).toBe(false);
  });

  test("tells what it takes over from the setting, or that there is nothing, and saves nothing itself", async () => {
    for (const setting of [SMALL, null]) {
      server.setting = setting;
      const id = setting ? "with" : "without";
      const chat = await (await browser()).at(id, { isNew: true });
      const { context } = chat.now();
      expect(context.mode).toBe("pro");
      expect(context.model_choice).toEqual(setting ?? NOTHING);
      server.takes(id, context);
      act(() => chat.now().admitted(id, chat.now().context.model_choice));
      // Changed right after it: this chat has begun already.
      server.setting = LARGE;
      await chat.go(id);
      expect(chat.now().choice).toEqual(setting ?? NOTHING);
      expect(server.calls.some((call) => call.method === "PUT")).toBe(false);
      cleanup();
      rs.resetModules();
    }
  });

  test("a choice made elsewhere after the message is never written over", async () => {
    server.chats.add("one");
    server.begin.add("one");
    localStorage.setItem("deerflow.model-choice.handed-over.ann", "1");
    const chat = await (await browser()).at("one");
    act(() => chat.now().choose(LARGE));
    server.takes("one", chat.now().context);
    // The page doesn't get to ask before somebody chooses in another tab.
    server.unreadable = [of("one")];
    act(() => chat.now().admitted("one", chat.now().context.model_choice));
    await act(async () => undefined);
    expect(chat.now().choice).toEqual(LARGE);
    server.rows.set("one", SMALL);
    server.unreadable = [];
    await waitFor(() => expect(chat.now().choice).toEqual(SMALL), {
      timeout: 3000,
    });
    await act(async () => undefined);
    expect(chat.now().unsaved).toBeNull();
    expect(server.saves(of("one"))).toEqual([]);
    expect(server.rows.get("one")).toEqual(SMALL);
  });

  test("a choice that a message brought and the server lost is said, and saved only when asked to", async () => {
    server.chats.add("one");
    server.begin.add("one");
    localStorage.setItem("deerflow.model-choice.handed-over.ann", "1");
    const chat = await (await browser()).at("one");
    act(() => chat.now().choose(LARGE));
    act(() => chat.now().admitted("one", chat.now().context.model_choice));
    await waitFor(() => expect(chat.now().unsaved).toBe("failed"), {
      timeout: 8000,
    });
    expect(chat.now().choice).toEqual(LARGE);
    expect(server.saves(of("one"))).toEqual([]);
    act(() => chat.now().retry());
    await waitFor(() => expect(server.rows.get("one")).toEqual(LARGE));
    await waitFor(() => expect(chat.now().unsaved).toBeNull());
  }, 15_000);

  test("what is chosen after the message has gone, before the server has taken it, is saved then", async () => {
    server.setting = null;
    const chat = await (await browser()).at("new-1", { isNew: true });
    act(() => chat.now().choose(LARGE));
    const { context } = chat.now();
    act(() => chat.now().choose(SMALL));
    server.takes("new-1", context);
    act(() => chat.now().admitted("new-1", context.model_choice));
    await chat.go("new-1");
    await waitFor(() => expect(chat.now().unsaved).toBeNull());
    expect(chat.now().choice).toEqual(SMALL);
    expect(server.rows.get("new-1")).toEqual(SMALL);
  });

  test("a run that this page did not send leaves a choice that isn't saved as it is", async () => {
    server.chats.add("one");
    server.rows.set("one", SMALL);
    const chat = await (await browser()).at("one");
    server.onSave = () => Promise.reject(new Error("down"));
    act(() => chat.now().choose(LARGE));
    await waitFor(() => expect(chat.now().unsaved).toBe("failed"));
    act(() => chat.now().admitted("one"));
    expect(chat.now()).toMatchObject({ choice: LARGE, unsaved: "failed" });
  });

  test("somebody who was added to one and has not written yet starts with the setting", async () => {
    server.setting = SMALL;
    server.chats.add("others");
    server.begin.add("others");
    localStorage.setItem("deerflow.model-choice.handed-over.ann", "1");
    const chat = await (await browser()).at("others");
    expect(chat.now().choice).toEqual(SMALL);
  });

  test("leaves nothing behind when no message was sent", async () => {
    const chat = await (await browser()).at("new-1", { isNew: true });
    act(() => chat.now().choose(LARGE));
    await chat.go("new-2", { isNew: true });
    expect(chat.now().choice).toEqual(NOTHING);
    await chat.go("new-1", { isNew: true });
    expect(chat.now().choice).toEqual(NOTHING);
    expect(server.calls.some((call) => call.method === "PUT")).toBe(false);
  });

  test("a synth's chat without a message counts as one that begins", async () => {
    server.setting = SMALL;
    server.chats.add("synth");
    // It was made after this browser had handed over.
    localStorage.setItem("deerflow.model-choice.handed-over.ann", "1");
    server.begin.add("synth");
    const chat = await (await browser()).at("synth");
    expect(chat.now().choice).toEqual(SMALL);
    act(() => chat.now().choose(LARGE));
    await act(async () => undefined);
    expect(server.saves(of("synth"))).toEqual([]);
    server.takes("synth", chat.now().context);
    act(() => chat.now().admitted("synth", chat.now().context.model_choice));
    await waitFor(() => expect(chat.now().context.model_choice).toEqual(LARGE));
    expect(server.saves(of("synth"))).toEqual([]);
  });

  test("a chat that has gone on without a choice doesn't get the setting", async () => {
    server.setting = SMALL;
    server.chats.add("older");
    const chat = await (await browser()).at("older");
    server.rows.delete("older");
    act(() => chat.page.rerender({ id: "older", isNew: false }));
    expect(chat.now().choice).toEqual(NOTHING);
  });

  test("an agent's fixed model overrides the initial values", async () => {
    server.setting = LARGE;
    const place = { isNew: true, agentModel: "small" };
    const chat = await (await browser()).at("new-1", place);
    expect(chat.now().choice).toEqual(NOTHING);
    expect(chat.now().newChats).toBeNull();
    expect(server.calls.map((call) => call.path)).not.toContain(NEW);
  });
});

describe("while it isn't known what holds", () => {
  const SAYS_NOTHING = {
    model_name: undefined,
    mode: undefined,
    model_choice: {},
  };
  beforeEach(() =>
    localStorage.setItem("deerflow.model-choice.handed-over.ann", "1"),
  );
  const puts = () => server.calls.filter((call) => call.method === "PUT");

  test("a chat that can't be read names nothing, saves nothing, and takes no choice", async () => {
    server.chats.add("one");
    server.rows.set("one", LARGE);
    server.unreadable = [of("one")];
    const chat = await (await browser()).at("one");
    expect(chat.now()).toMatchObject({ isUnread: true, choice: NOTHING });
    expect(chat.now().context).toEqual(SAYS_NOTHING);
    act(() => chat.now().choose({ mode: "flash" }));
    act(() => chat.now().admitted("one", chat.now().context.model_choice));
    await act(async () => undefined);
    expect(chat.now().context).toEqual(SAYS_NOTHING);
    expect(puts()).toEqual([]);

    server.unreadable = [];
    act(() => chat.now().retry());
    await waitFor(() => expect(chat.now().choice).toEqual(LARGE));
    expect(chat.now().isUnread).toBe(false);
    expect(server.rows.get("one")).toEqual(LARGE);
  });

  test("the same for a new chat when the setting can't be read; afterwards it is as the server took it", async () => {
    server.setting = SMALL;
    server.unreadable = [NEW];
    const chat = await (await browser()).at("new-1", { isNew: true });
    const { context } = chat.now();
    expect([chat.now().isUnread, chat.now().newChats]).toEqual([true, null]);
    expect(context).toEqual(SAYS_NOTHING);
    server.begin.add("new-1");
    server.takes("new-1", context);
    act(() => chat.now().admitted("new-1", chat.now().context.model_choice));
    await chat.go("new-1");
    await waitFor(() => expect(chat.now().choice).toEqual(SMALL));
    expect(puts()).toEqual([]);
  });

  test("and while it is still being read", async () => {
    server.chats.add("one");
    server.rows.set("one", LARGE);
    let release: () => void = () => undefined;
    const waits = new Promise<void>((resolve) => (release = resolve));
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url.includes("model-choice")) await waits;
      return server.answer(url, init);
    });
    const { useChatChoice } = await import("@/core/models/use-chat-choice");
    const client = new QueryClient();
    const { result } = renderHook(
      () => useChatChoice("one", { isNew: false }),
      {
        wrapper: ({ children }: { children: ReactNode }) => (
          <QueryClientProvider client={client}>{children}</QueryClientProvider>
        ),
      },
    );
    await waitFor(() => expect(result.current?.isLoading).toBe(true));
    expect(result.current!.context).toEqual(SAYS_NOTHING);
    // A question's card or a repeated answer is sent all the same.
    act(() =>
      result.current!.admitted("one", result.current!.context.model_choice),
    );
    await act(async () => release());
    await waitFor(() => expect(result.current?.choice).toEqual(LARGE));
    expect(puts()).toEqual([]);
  });

  test("without an answer for five seconds it counts as one that can't be read, until the answer comes", async () => {
    server.chats.add("one");
    server.rows.set("one", LARGE);
    let silent = [of("one"), NEW];
    let release: () => void = () => undefined;
    const waits = new Promise<void>((resolve) => (release = resolve));
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (silent.some((path) => url.endsWith(path))) await waits;
      return server.answer(url, init);
    });
    const { useChatChoice } = await import("@/core/models/use-chat-choice");
    const client = new QueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(
      () => useChatChoice("one", { isNew: false }),
      { wrapper },
    );
    await waitFor(() => expect(result.current?.isLoading).toBe(true));
    expect(result.current!.newChatsState).toBe("loading");
    await waitFor(() => expect(result.current?.isUnread).toBe(true), {
      timeout: 7000,
    });
    expect(result.current).toMatchObject({
      isLoading: false,
      context: SAYS_NOTHING,
    });
    // Trying again asks anew; the setting still has no answer.
    silent = [NEW];
    act(() => result.current!.retry());
    await waitFor(() => expect(result.current?.choice).toEqual(LARGE));
    expect(result.current).toMatchObject({
      isUnread: false,
      newChatsState: "unread",
      newChats: null,
    });
    await act(async () => release());
    await waitFor(() => expect(result.current?.newChatsState).toBe("known"));
    expect(puts()).toEqual([]);
  }, 15_000);

  test("an agent that can't be read says nothing about a chat that begins", async () => {
    server.setting = SMALL;
    const place = { isNew: true, isUnread: true };
    const chat = await (await browser()).at("new-1", place);
    expect(chat.now().isUnread).toBe(true);
    expect(chat.now().context).toEqual(SAYS_NOTHING);
  });

  test("sends local values unconfirmed until the import", async () => {
    localStorage.clear();
    localStorage.setItem("deerflow.model-pick", "large");
    server.failsHandover = true;
    server.unreadable = [of("one")];
    const chat = await (await browser()).at("one");
    await waitFor(() => expect(chat.now().isUnread).toBe(true));
    expect(chat.now().context).toEqual({
      ...SAYS_NOTHING,
      model_choice: named("large"),
    });
  });

  test("a chat's own choice holds whether or not the browser can hand over", async () => {
    localStorage.clear();
    localStorage.setItem("deerflow.model-pick", "small");
    server.failsHandover = true;
    server.rows.set("one", LARGE);
    const chat = await (await browser()).at("one");
    expect(chat.now().choice).toEqual(LARGE);
  });
});

describe("what new chats start with", () => {
  test("changes no chat, neither one that is there nor the one it is set in", async () => {
    server.chats = new Set(["one"]);
    server.rows.set("one", LARGE);
    const here = await browser();
    const chat = await here.at("one");
    act(() => chat.now().setNewChats(LARGE));
    await waitFor(() => expect(server.setting).toEqual(LARGE));
    act(() => chat.now().choose(SMALL));
    await waitFor(() => expect(server.rows.get("one")).toEqual(SMALL));
    expect(server.setting).toEqual(LARGE);

    await chat.go("new-1", { isNew: true });
    expect(chat.now().choice).toEqual(LARGE);
    act(() => chat.now().setNewChats(NOTHING));
    // Emptying it leaves this chat as its button says.
    expect(chat.now().choice).toEqual(LARGE);
    await waitFor(() => expect(server.setting).toEqual(NOTHING));
    await chat.go("new-2", { isNew: true });
    expect(chat.now().choice).toEqual(NOTHING);
  });
});

describe("a chat open elsewhere", () => {
  test("keeps its model while another browser changes the saved default", async () => {
    server.chats = new Set(["one", "two"]);
    server.rows.set("one", SMALL);
    server.rows.set("two", LARGE);
    const there = await browser();
    const open = await there.at("two");
    rs.resetModules();
    const here = await browser();
    const chat = await here.at("one");

    const reread = () =>
      act(async () => {
        await there.client.invalidateQueries();
        await here.client.invalidateQueries();
      });
    const unchanged = () => {
      expect(open.now().context.model_choice).toEqual(LARGE);
      expect(chat.now().context.model_choice).toEqual(SMALL);
    };
    for (const setting of [SMALL, NOTHING]) {
      act(() => chat.now().setNewChats(setting));
      await waitFor(() => expect(server.setting).toEqual(setting));
      await reread();
      unchanged();
      server.models = [row("usual"), row("small"), row("large")].map((one) =>
        one.name === (setting === NOTHING ? "large" : "small")
          ? { ...one, default: true }
          : one,
      );
      await reread();
      unchanged();
    }
    expect(server.saves(of("two"))).toEqual([]);
  });
});

describe("a save", () => {
  test("that fails is said, and the choice holds for the next message, which tries again", async () => {
    server.chats = new Set(["one"]);
    server.rows.set("one", SMALL);
    const chat = await (await browser()).at("one");
    server.onSave = () => Promise.reject(new Error("down"));
    act(() => chat.now().choose(LARGE));
    await waitFor(() => expect(chat.now().unsaved).toBe("failed"));
    expect(chat.now().context).toMatchObject({
      model_name: "large",
      mode: "ultra",
    });
    expect(server.rows.get("one")).toEqual(SMALL);
    server.onSave = async () => undefined;
    server.takes("one", chat.now().context);
    act(() => chat.now().admitted("one", chat.now().context.model_choice));
    await waitFor(() => expect(chat.now().unsaved).toBeNull());
    expect(server.rows.get("one")).toEqual(LARGE);
  });

  test("that takes long holds, and an older answer doesn't come back over it", async () => {
    server.chats = new Set(["one"]);
    const here = await browser();
    const chat = await here.at("one");
    let release: () => void = () => undefined;
    server.onSave = () => new Promise((resolve) => (release = resolve));
    act(() => chat.now().choose(LARGE));
    await waitFor(() => expect(server.saves(of("one"))).toHaveLength(1));
    expect(chat.now().unsaved).toBe("saving");
    await act(() => here.client.refetchQueries());
    expect(chat.now().choice).toEqual(LARGE);
    // Chosen again meanwhile: only the last one counts.
    act(() => chat.now().choose(SMALL));
    server.onSave = async () => undefined;
    await act(async () => release());
    await waitFor(() => expect(chat.now().unsaved).toBeNull());
    expect(chat.now().choice).toEqual(SMALL);
    expect(server.rows.get("one")).toEqual(SMALL);
  });
});

describe("import of local values", () => {
  const general = (name: string) =>
    localStorage.setItem("deerflow.model-pick", name);
  const own = (chat: string, name: string) =>
    localStorage.setItem(`deerflow.model-pick.thread.${chat}`, name);
  const thinking = (mode: string) =>
    localStorage.setItem(
      "deerflow.local-settings",
      JSON.stringify({ context: { mode } }),
    );

  test.each([
    ["a general choice", () => general("large"), named("large"), "large"],
    ["choices for some chats", () => own("one", "small"), NOTHING, "small"],
    [
      "both",
      () => {
        general("large");
        own("one", "small");
      },
      named("large"),
      "small",
    ],
    ["neither", () => undefined, NOTHING, null],
  ] as const)("with %s", async (_, stored, setting, one) => {
    server.chats = new Set(["one", "two"]);
    stored();
    const before = { ...localStorage };
    const chat = await (await browser()).at("one");
    expect(chat.now().choice).toEqual({ model_name: one, mode: null });
    await chat.go("two");
    // No entry for the chat: the general value applies.
    expect(chat.now().choice).toEqual(setting);
    await chat.go("new-1", { isNew: true });
    expect(chat.now().choice).toEqual(setting);
    // The older copy stays as it is and is not read again.
    expect(localStorage).toMatchObject(before);
    localStorage.setItem("deerflow.model-pick", "small");
    await chat.go("one");
    expect(chat.now().choice).toEqual({ model_name: one, mode: null });
    expect(
      server.calls.filter((call) => call.path.endsWith("/from-browser")),
    ).toHaveLength(1);
  });

  test("a second browser with others changes nothing", async () => {
    server.chats = new Set(["one"]);
    general("large");
    await (await browser()).at("one");
    cleanup();
    localStorage.clear();
    rs.resetModules();
    general("small");
    own("one", "small");
    const chat = await (await browser()).at("one");
    expect(chat.now().choice).toEqual({ model_name: "large", mode: null });
    expect(server.setting).toEqual({ model_name: "large", mode: null });
  });

  test("skips a thinking time the page had filled in", async () => {
    server.models = [row("usual", { default: true, supports_thinking: false })];
    thinking("flash");
    await (await browser()).at("one");
    expect(server.calls.find((call) => call.method === "POST")?.body).toEqual({
      chats: {},
      general: NOTHING,
      new_chats: NOTHING,
    });
  });

  test("a chosen one is; the default by its name counts for chats that are there, since an agent may have a model of its own", async () => {
    thinking("ultra");
    general("usual");
    await (await browser()).at("one");
    expect(server.calls.find((call) => call.method === "POST")?.body).toEqual({
      chats: {},
      general: { model_name: "usual", mode: "ultra" },
      new_chats: { model_name: null, mode: "ultra" },
    });
  });

  test("names that no server takes don't stop it", async () => {
    general("a\u0000b");
    own("one", "x".repeat(300));
    own("two", "small");
    await (await browser()).at("one");
    expect(server.calls.find((call) => call.method === "POST")?.body).toEqual({
      chats: { two: "small" },
      general: NOTHING,
      new_chats: NOTHING,
    });
  });

  test("while it can't be handed over the browser's own holds, and the next visit tries again", async () => {
    server.failsHandover = true;
    server.chats = new Set(["one", "two"]);
    general("large");
    own("one", "small");
    const chat = await (await browser()).at("one");
    expect(chat.now().choice.model_name).toBe("small");
    await chat.go("two");
    expect(chat.now().choice.model_name).toBe("large");
    cleanup();
    rs.resetModules();
    server.failsHandover = false;
    const later = await (await browser()).at("one");
    expect(later.now().choice.model_name).toBe("small");
    expect(server.rows.get("two")?.model_name).toBe("large");
  });

  test("two people in one browser each hand over", async () => {
    general("large");
    await (await browser()).at("one");
    cleanup();
    rs.resetModules();
    signedIn.id = "ben";
    server.setting = null;
    await (await browser()).at("one");
    expect(server.setting).toEqual({ model_name: "large", mode: null });
  });

  test("a browser that has handed over doesn't go back to its copy while the server is silent", async () => {
    general("large");
    localStorage.setItem("deerflow.model-choice.handed-over.ann", "1");
    server.open = "no answer";
    server.rows.set("one", SMALL);
    const chat = await (await browser()).at("one");
    expect(chat.now().choice).toEqual(SMALL);
  });
});

function named(name: string): Choice {
  return { model_name: name, mode: null };
}

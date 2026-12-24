import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const refreshUser = rs.fn(() => Promise.resolve());
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "iris.vale", email: "iris@example.com", system_role: "admin" },
    refreshUser,
  }),
}));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined }),
}));

import { PeoplePage } from "@/components/workspace/settings/people/people-page";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import { wholeDay } from "@/core/i18n/unbroken";
import type { Account, Accounts } from "@/core/people/accounts";

import {
  account,
  accounts,
  administrator,
  linked,
  reader,
  turnedOff,
  withRoles,
} from "../../../../../fixtures/accounts";

let view: Accounts | Response;
let done: boolean;
let provider: string | null;
let posts: { path: string; body: Record<string, unknown> }[];
let answer: () => Promise<Response>;
let client: QueryClient;

const refuses = (status: number, code: string) => () =>
  Promise.resolve(
    Response.json({ detail: { code, message: "x" } }, { status }),
  );
const lost = () => Promise.reject(new TypeError("Failed to fetch"));
/** The answer to an act, which the next list agrees with. */
const becomes = (person: Account) => () => {
  view = accounts([me(), person]);
  return Promise.resolve(Response.json({ act: { done: true }, person }));
};

const me = (changes: Partial<Account> = {}) =>
  withRoles(
    reader({
      administrator: administrator("start"),
      why_not: { turn_off: "self" },
      ...changes,
    }),
  );
const blake = (changes: Partial<Account> = {}) =>
  withRoles(account({ may: ["turn_off", "make_administrator"], ...changes }));
const made = (changes: Partial<Account> = {}) =>
  blake({
    administrator: administrator("here"),
    may: ["turn_off", "no_longer_administrator"],
    ...changes,
  });

beforeEach(() => {
  posts = [];
  done = false;
  provider = "Acme";
  rs.useFakeTimers({
    now: new Date("2026-12-22T12:00:00Z"),
    toFake: ["Date"],
  });
  rs.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
    const url = input instanceof Request ? input.url : input.toString();
    if (url.includes("/api/features"))
      return Promise.resolve(
        Response.json({
          branding: {
            provider: provider && {
              display_name: provider,
              support_url: "https://support.example.com/help",
            },
          },
        }),
      );
    if (init?.method === "POST") {
      posts.push({
        path: new URL(url, window.location.href).pathname,
        body: JSON.parse(init.body as string) as Record<string, unknown>,
      });
      return answer();
    }
    return Promise.resolve(
      view instanceof Response
        ? view.clone()
        : Response.json({
            ...view,
            act: { act_id: "x", act: null, done, at: null },
          }),
    );
  });
});
afterEach(() => {
  cleanup();
  refreshUser.mockClear();
  rs.useRealTimers();
  rs.restoreAllMocks();
});

function show(first: Accounts, zh = false) {
  view = first;
  client = new QueryClient();
  return render(
    <I18nContext.Provider
      value={{
        locale: zh ? "zh-CN" : "en-US",
        setLocale: () => undefined,
        t: zh ? zhCN : enUS,
      }}
    >
      <QueryClientProvider client={client}>
        <PeoplePage
          page={undefined}
          title={{ current: null }}
          focusSection={() => undefined}
        />
      </QueryClientProvider>
    </I18nContext.Provider>,
  );
}
async function open(name = "Blake Rivers", zh = false) {
  fireEvent.click(
    await screen.findByRole("button", {
      name: (zh ? "详情：" : "Details: ") + name,
    }),
  );
  return screen.findByRole("dialog", { name });
}
const labels = (window: HTMLElement) =>
  within(window)
    .getAllByRole("button")
    .map((control) => control.textContent);
const press = (scope: HTMLElement, name: string) =>
  fireEvent.click(within(scope).getByRole("button", { name }));
const front = () => fireEvent(window, new Event("focus"));
const own = () =>
  screen.getByLabelText<HTMLInputElement>(/^(Your own password|你自己的密码)$/);
const type = (value: string) => fireEvent.change(own(), { target: { value } });

const MAKE = "Make Blake Rivers an administrator?";
const BACK = "Blake Rivers: no longer an administrator?";
async function ask(person: Account, changes: Partial<Accounts> = {}) {
  show(accounts([me(), person], changes));
  const details = await open();
  const back = person.administrator !== null;
  press(details, back ? "No longer an administrator" : "Make administrator");
  return screen.findByRole("dialog", { name: back ? BACK : MAKE });
}

describe("where the Gateway says nothing of it", () => {
  it.each<[string, Account]>([
    ["provider", account({ administrator: { set_by: "provider" } })],
    ["password", account({ administrator: { set_by: null } })],
    ["nobody", account()],
  ])("Details are as before: %s", async (_, person) => {
    show(accounts([reader(), person]));
    const details = await open();
    expect(details.textContent).not.toMatch(
      /since the start|made by|decides|Make administrator|No longer/,
    );
    expect(labels(details)).toEqual(["Done", "Turn off account", "Close"]);
    expect(!!within(details).queryByText("Administrator")).toBe(
      person.administrator?.set_by === null,
    );
    press(details, "Done");
    const mine = await open("Iris Vale");
    expect(mine.textContent).toContain("You can't turn off your own account.");
    expect(mine.textContent).not.toContain("only administrator");
  });
});

describe("what Details say of the role", () => {
  const claims = { make_administrator: "claim_decides" } as const;
  it.each<[string, Account, string, string, string[]]>([
    [
      "made by the reader",
      made(),
      "Administrator, made by you, December 20.",
      wholeDay("管理员，由你于 12月20日设定。"),
      ["No longer an administrator"],
    ],
    [
      "made by the provider",
      made({
        administrator: administrator("here", {
          by: { kind: "provider", name: null },
        }),
      }),
      "Administrator, made by Acme, December 20.",
      wholeDay("管理员，由 Acme 于 12月20日设定。"),
      ["No longer an administrator"],
    ],
    [
      "made by somebody who is gone, on no known day",
      made({ administrator: administrator("here", { by: null, at: "soon" }) }),
      "Administrator, made by an administrator.",
      "管理员，由一位管理员设定。",
      ["No longer an administrator"],
    ],
    [
      "since the start",
      made({ administrator: administrator("start") }),
      "Administrator since the start.",
      "从一开始就是管理员。",
      ["No longer an administrator"],
    ],
    [
      "from the provider's list",
      blake({
        administrator: administrator("provider"),
        may: ["turn_off"],
        why_not: { no_longer_administrator: "set_by_provider" },
      }),
      "Administrator, set by Acme. Only Acme can change that.",
      "管理员，由 Acme 设定。只有 Acme 可以更改。",
      [],
    ],
    [
      "decided at each sign-in",
      blake({
        administrator: administrator("claim"),
        may: ["turn_off"],
        why_not: { no_longer_administrator: "claim_decides" },
      }),
      "Administrator. Acme decides who is an administrator.",
      "管理员。由 Acme 决定谁是管理员。",
      [],
    ],
    [
      "decided at each sign-in, and is none",
      blake({ may: ["turn_off"], why_not: claims }),
      "Acme decides who is an administrator.",
      "由 Acme 决定谁是管理员。",
      [],
    ],
    [
      "limited by the provider",
      blake({
        may: ["turn_off"],
        why_not: { make_administrator: "role_limit" },
      }),
      "Acme has set that Blake can't be an administrator.",
      "Acme 已设定 Blake 不能成为管理员。",
      [],
    ],
    [
      "the last one",
      blake({
        administrator: administrator("start"),
        may: [],
        why_not: {
          turn_off: "last_administrator",
          no_longer_administrator: "last_administrator",
        },
      }),
      "Blake Rivers is the only administrator. Make somebody else an administrator first.",
      "Blake Rivers 是唯一的管理员。请先将其他人设为管理员。",
      [],
    ],
  ])("%s", async (_, person, english, chinese, buttons) => {
    const { unmount } = show(accounts([me(), person]));
    const details = await open();
    // The name of the provider comes with an answer of its own.
    expect(await within(details).findByText(english)).toBeTruthy();
    expect(labels(details)).toEqual([
      ...buttons,
      "Done",
      ...(person.may.includes("turn_off") ? ["Turn off account"] : []),
      "Close",
    ]);
    // Said once: the sentence stands in for the mark.
    expect(within(details).queryByText("Administrator")).toBeNull();
    expect(details.textContent).not.toContain("so this account");
    unmount();
    show(accounts([me(), person]), true);
    expect(
      await within(await open("Blake Rivers", true)).findByText(chinese),
    ).toBeTruthy();
  });

  it("starts a sentence with a capital though the provider has no name", async () => {
    provider = null;
    show(accounts([me(), blake({ why_not: claims, may: [] })]));
    expect((await open()).textContent).toContain(
      "Your service provider decides who is an administrator.",
    );
  });

  it("still says why the last one, set by the provider, can't be turned off", async () => {
    show(
      accounts([
        me(),
        blake({
          administrator: administrator("provider"),
          may: [],
          why_not: {
            turn_off: "last_administrator",
            no_longer_administrator: "set_by_provider",
          },
        }),
      ]),
    );
    expect((await open()).textContent).toContain(
      "Blake Rivers is the only administrator, so this account can't be turned off.",
    );
  });

  it.each<[string, Account]>([
    [
      "has not signed in",
      blake({
        not_signed_in_yet: true,
        may: [],
        why_not: { make_administrator: "not_signed_in_yet" },
      }),
    ],
    [
      "has a link that waits",
      withRoles(
        linked(
          {},
          {
            may: ["turn_off"],
            why_not: { make_administrator: "not_signed_in_yet" },
          },
        ),
      ),
    ],
    [
      "is off",
      withRoles(
        turnedOff({ why_not: { make_administrator: "claim_decides" } }),
      ),
    ],
  ])("nothing of somebody who %s", async (_, person) => {
    show(accounts([me(), person]));
    expect((await open()).textContent).not.toMatch(/administrator/i);
  });

  it("marks everybody who is one in the list", async () => {
    show(
      accounts([
        me(),
        made(),
        blake({ name: "Casey Holm", administrator: administrator("claim") }),
        blake({ name: "Toni Vale" }),
      ]),
    );
    await screen.findByText("Casey Holm");
    expect(screen.getAllByText("Administrator")).toHaveLength(3);
  });
});

describe("one's own Details", () => {
  const only = { turn_off: "self_only_administrator" } as const;
  it.each<[string, Partial<Account>, string, string]>([
    [
      "a password",
      {},
      "You are the only administrator. If you lose your password, only Acme can help you back in. Make one more person an administrator.",
      "你是唯一的管理员。如果忘记密码，只有 Acme 可以帮助你重新登录。请再设一位管理员。",
    ],
    [
      "a company account",
      { sign_in: "company", administrator: administrator("provider") },
      "You are the only administrator. Make one more person an administrator.",
      "你是唯一的管理员。请再设一位管理员。",
    ],
  ])("of the only one, with %s", async (_, changes, english, chinese) => {
    const mine = me({ ...changes, why_not: only });
    const { unmount } = show(accounts([mine, blake()]));
    const details = await open("Iris Vale");
    expect(await within(details).findByText(english)).toBeTruthy();
    expect(details.textContent).toContain(
      "You can't turn off your own account.",
    );
    expect(labels(details)).toEqual(["Your account", "Done", "Close"]);
    unmount();
    show(accounts([mine, blake()]), true);
    expect(
      await within(await open("Iris Vale", true)).findByText(chinese),
    ).toBeTruthy();
  });

  it("asks for nobody more where that is not decided here", async () => {
    show(
      accounts([
        me({
          sign_in: "company",
          administrator: administrator("claim"),
          why_not: only,
        }),
      ]),
    );
    const details = await open("Iris Vale");
    await within(details).findByText(
      "Administrator. Acme decides who is an administrator.",
    );
    expect(details.textContent).not.toContain("only administrator");
  });

  it("of one among several", async () => {
    show(accounts([me(), made()]));
    const details = await open("Iris Vale");
    expect(
      within(details).getByText("Administrator since the start."),
    ).toBeTruthy();
    expect(details.textContent).not.toContain("only administrator");
  });
});

describe("making somebody an administrator", () => {
  const WITH_LINKS =
    "Administrators add people, make new links, turn accounts off and delete them, and change the company's settings.";
  const WITHOUT =
    "Administrators add people, turn accounts off and delete them, and change the company's settings.";

  it.each([
    [true, WITH_LINKS],
    [false, WITHOUT],
  ])("asks first; passwords: %s", async (password, sentence) => {
    const question = await ask(blake(), {
      begin: { password, company: password ? null : { name: "Example ID" } },
    });
    expect(within(question).getByText(sentence)).toBeTruthy();
    expect(
      within(question).getByText(
        "From their own account, they can't open anybody's private synths, or chats and files that were not shared.",
      ),
    ).toBeTruthy();
    expect(screen.queryByLabelText("Your own password")).toBeNull();
    expect(posts).toEqual([]);
    answer = becomes(made());
    press(question, "Make administrator");
    const details = await screen.findByRole("dialog", { name: "Blake Rivers" });
    await within(details).findByText(
      "Administrator, made by you, December 20.",
    );
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(document.activeElement).toBe(
      within(details).getByRole("heading", { name: "Blake Rivers" }),
    );
    expect(posts).toEqual([
      {
        path: "/api/v1/people/blake.rivers/make-administrator",
        body: { act_id: expect.stringMatching(/^[0-9a-f-]{36}$/) },
      },
    ]);
  });

  it("asks in Chinese", async () => {
    show(accounts([me(), blake()]), true);
    press(await open("Blake Rivers", true), "设为管理员");
    const question = await screen.findByRole("dialog", {
      name: "将 Blake Rivers 设为管理员？",
    });
    expect(question.textContent).toContain(
      "管理员可以添加人员、生成新链接、停用和删除账号，并更改公司设置。",
    );
    expect(question.textContent).toContain(
      "管理员使用自己的账号时，无法打开任何人的私有 Synth，也无法打开未共享的对话和文件。",
    );
  });

  it("asks for one's own password, and keeps it only until it closes", async () => {
    const question = await ask(blake({ own_password_for_role: true }));
    expect(document.activeElement).toBe(own());
    expect(question.textContent).not.toContain("so this asks for");
    const confirm = within(question).getByRole<HTMLButtonElement>("button", {
      name: "Make administrator",
    });
    expect(confirm.disabled).toBe(true);
    type("wrong one");
    answer = refuses(403, "own_password_wrong");
    fireEvent.click(confirm);
    expect((await screen.findByRole("alert")).textContent).toBe(
      "That is not your password.",
    );
    expect(own().getAttribute("aria-invalid")).toBe("true");
    expect(document.activeElement).toBe(own());
    answer = refuses(429, "too_many_tries");
    fireEvent.click(confirm);
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toBe(
        "Too many tries. Wait a few minutes, then try again.",
      ),
    );
    press(question, "Cancel");
    press(await screen.findByRole("dialog"), "Make administrator");
    await screen.findByRole("dialog", { name: MAKE });
    expect(own().value).toBe("");
    expect(screen.queryByRole("alert")).toBeNull();
    type("right one");
    answer = becomes(made());
    press(screen.getByRole("dialog", { name: MAKE }), "Make administrator");
    await screen.findByText("Administrator, made by you, December 20.");
    expect(posts.map(({ body }) => body.own_password)).toEqual([
      "wrong one",
      "wrong one",
      "right one",
    ]);
    expect(
      JSON.stringify(
        client
          .getQueryCache()
          .getAll()
          .map((q) => q.state),
      ),
    ).not.toContain("right one");
  });

  it("asks for the password when the Gateway wants it only then", async () => {
    const question = await ask(blake());
    answer = refuses(403, "own_password_required");
    press(question, "Make administrator");
    await waitFor(() => expect(document.activeElement).toBe(own()));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says in the question that it was not done", async () => {
    const question = await ask(blake());
    answer = refuses(503, "busy");
    press(question, "Make administrator");
    expect((await within(question).findByRole("alert")).textContent).toBe(
      "It could not be changed. Try again.",
    );
  });

  it("puts the reason where the button was once the list knows it", async () => {
    const question = await ask(blake());
    answer = () => {
      view = accounts([
        me(),
        blake({ may: [], why_not: { make_administrator: "role_limit" } }),
      ]);
      return refuses(409, "role_limit")();
    };
    press(question, "Make administrator");
    await screen.findByText(/has set that Blake can't be an administrator\.$/);
    expect(screen.queryByRole("dialog", { name: MAKE })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("taking it back", () => {
  it("tells beforehand what stays with the person", async () => {
    const question = await ask(made());
    expect(
      within(question).getByText(
        "Blake keeps everything of their own, and can no longer manage people or the company's settings.",
      ),
    ).toBeTruthy();
    answer = becomes(blake());
    press(question, "No longer an administrator");
    await waitFor(() =>
      expect(
        within(screen.getByRole("dialog")).queryByText("Make administrator"),
      ).toBeTruthy(),
    );
    expect(document.activeElement?.textContent).toBe("Blake Rivers");
    expect(posts.map(({ path }) => path)).toEqual([
      "/api/v1/people/blake.rivers/no-longer-administrator",
    ]);
  });

  it("asks in Chinese, for one's own password too", async () => {
    show(accounts([me(), made({ own_password_for_role: true })]), true);
    press(await open("Blake Rivers", true), "取消管理员身份");
    const question = await screen.findByRole("dialog", {
      name: "取消 Blake Rivers 的管理员身份？",
    });
    expect(question.textContent).toContain(
      "Blake 会保留自己的所有内容，但不能再管理人员或公司设置。",
    );
    expect(document.activeElement).toBe(own());
  });

  it("says that somebody has to stay", async () => {
    const question = await ask(made());
    answer = refuses(409, "last_administrator");
    press(question, "No longer an administrator");
    expect((await within(question).findByRole("alert")).textContent).toBe(
      "Blake Rivers is the only administrator. Make somebody else an administrator first.",
    );
  });

  it("empties the page without a word once the reader has lost the role", async () => {
    const question = await ask(made());
    answer = refuses(403, "not_allowed");
    view = new Response(null, { status: 503 });
    press(question, "No longer an administrator");
    await waitFor(() => expect(refreshUser).toHaveBeenCalled());
    expect(document.body.textContent).toBe("");
  });

  it("is done once, though the answer was lost", async () => {
    const question = await ask(made());
    answer = lost;
    press(question, "No longer an administrator");
    expect(
      await screen.findByText(/^It was not saved/, undefined, {
        timeout: 9_000,
      }),
    ).toBeTruthy();
    // It arrived all the same.
    done = true;
    view = accounts([me(), blake()]);
    front();
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: BACK })).toBeNull(),
    );
    expect(screen.queryByText(/^It was not saved/)).toBeNull();
    expect(screen.getByText("Make administrator")).toBeTruthy();
  }, 15_000);

  it("repeats the act with its own id until the list says what became of it", async () => {
    const question = await ask(made());
    answer = lost;
    press(question, "No longer an administrator");
    await screen.findByText(/^It was not saved/, undefined, { timeout: 9_000 });
    answer = becomes(blake());
    press(question, "No longer an administrator");
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]!.body.act_id).toBe(posts[0]!.body.act_id);
  }, 15_000);
});

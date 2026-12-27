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

const refreshUser = rs.fn(() => Promise.resolve());
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "iris.vale", email: "iris@example.com", system_role: "admin" },
    refreshUser,
  }),
}));
const push = rs.fn();
rs.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

import { PeoplePage } from "@/components/workspace/settings/people/people-page";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import { plain, wholeDay } from "@/core/i18n/unbroken";
import type { Account, Accounts, Deleted, Who } from "@/core/people/accounts";

import {
  account,
  accounts,
  deleted,
  reader,
  turnedOff,
} from "../../../../../fixtures/accounts";

let list: () => Accounts | Response;
let answer: (url: string) => Promise<Response>;
let reads: number;
let posts: { url: string; act_id: string }[];

beforeEach(() => {
  reads = 0;
  posts = [];
  rs.spyOn(window, "matchMedia").mockImplementation(
    () =>
      ({
        matches: false,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      }) as unknown as MediaQueryList,
  );
  rs.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
    const url = input instanceof Request ? input.url : input.toString();
    if (url.includes("/api/features"))
      return Promise.resolve(
        Response.json({
          branding: {
            provider: {
              display_name: "Acme",
              support_url: "https://support.example.com/help",
            },
          },
        }),
      );
    if (init?.method === "POST") {
      posts.push({
        url,
        ...(JSON.parse(init.body as string) as { act_id: string }),
      });
      return answer(url);
    }
    reads += 1;
    const now = list();
    return Promise.resolve(now instanceof Response ? now : Response.json(now));
  });
});
afterEach(() => {
  cleanup();
  refreshUser.mockClear();
  push.mockClear();
  rs.useRealTimers();
  rs.restoreAllMocks();
});

function show(first: Accounts | Response, zh = false, page?: string) {
  list = () => (first instanceof Response ? first.clone() : first);
  const title = { current: null as HTMLHeadingElement | null };
  return render(
    <I18nContext.Provider
      value={{
        locale: zh ? "zh-CN" : "en-US",
        setLocale: () => undefined,
        t: zh ? zhCN : enUS,
      }}
    >
      <QueryClientProvider client={new QueryClient()}>
        <h2
          tabIndex={-1}
          ref={(element) => {
            title.current = element;
          }}
        >
          Title
        </h2>
        <PeoplePage page={page} title={title} focusSection={() => undefined} />
      </QueryClientProvider>
    </I18nContext.Provider>,
  );
}
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const row = async (name: string) =>
  (await screen.findByText(name, { selector: "bdi" })).closest("li")!;
async function open(name: string, zh = false) {
  fireEvent.click(
    await screen.findByRole("button", {
      name: (zh ? "详情：" : "Details: ") + name,
    }),
  );
  return screen.findByRole("dialog", { name });
}

const by = (kind: Who["kind"], name: string | null = null): Who => ({
  kind,
  name,
});
const AT = "2026-10-05T12:00:00Z";
const OFF_LINES = [
  "Turned off by you, December 15.",
  "Everything is kept, and the seat stays taken.",
];

/** What each state says in its row and in Details, and what it offers. */
const STATES: [
  string,
  Account,
  {
    row: string;
    mark?: true;
    says: string[];
    acts: string[];
    never?: string[];
  },
][] = [
  [
    "oneself, the only administrator",
    reader(),
    {
      row: "You",
      mark: true,
      says: ["You can't turn off your own account."],
      never: ["Another administrator can."],
      acts: ["Your account", "Done"],
    },
  ],
  [
    "oneself, one of several administrators",
    reader({ why_not: { turn_off: "self" } }),
    {
      row: "You",
      mark: true,
      says: ["You can't turn off your own account. Another administrator can."],
      acts: ["Your account", "Done"],
    },
  ],
  [
    "on, with everything known",
    account({
      last_sign_in_at: "2026-11-12T12:00:00Z",
      synths: { shared: 2, private: 1, need_owner: 0 },
      came: { how: "added", by: by("person", "Priya Nair"), at: AT },
    }),
    {
      row: "blake.rivers@example.com",
      says: [
        "Last signed in November 12.",
        "Owns 2 shared synths and 1 private one.",
        "Added by Priya Nair, October 5.",
      ],
      acts: ["Done", "Turn off account"],
    },
  ],
  [
    "on, with nothing known",
    account(),
    {
      row: "blake.rivers@example.com",
      says: [],
      never: ["Last signed in", "Owns", "Added", "Here since", "Not signed in"],
      acts: ["Done", "Turn off account"],
    },
  ],
  [
    "on, turned on again by somebody whose account is gone",
    account({
      last_change: { act: "turned_on", by: by("gone"), at: AT },
      came: { how: "here", by: null, at: AT },
    }),
    {
      row: "blake.rivers@example.com",
      says: [
        "Here since October 5.",
        "Turned on again by an administrator, October 5.",
      ],
      acts: ["Done", "Turn off account"],
    },
  ],
  [
    "without a name",
    account({ name: null, email: "mill@example.com" }),
    { row: "", says: [], acts: ["Done", "Turn off account"] },
  ],
  [
    "a company account that has been silent for long",
    account({
      sign_in: "company",
      long_silent: true,
      last_sign_in_at: "2026-11-02T12:00:00Z",
      came: { how: "first_sign_in", by: null, at: AT },
    }),
    {
      row: "Last signed in November 2",
      says: ["Last signed in November 2.", "First signed in October 5."],
      acts: ["Done", "Turn off account"],
    },
  ],
  [
    "an administrator the operator named",
    account({ administrator: { set_by: "provider" } }),
    {
      row: "blake.rivers@example.com",
      mark: true,
      says: ["Administrator, set by Acme. Only Acme can change that."],
      acts: ["Done", "Turn off account"],
    },
  ],
  [
    "the only administrator who can sign in",
    account({
      administrator: { set_by: null },
      may: [],
      why_not: { turn_off: "last_administrator" },
    }),
    {
      row: "blake.rivers@example.com",
      mark: true,
      says: [
        "Blake Rivers is the only administrator, so this account can't be turned off.",
      ],
      acts: ["Done"],
    },
  ],
  [
    "not signed in yet",
    account({
      group: "waiting",
      not_signed_in_yet: true,
      may: ["turn_off", "delete"],
      delete_loses: "nothing",
      came: { how: "let_in", by: by("you"), at: AT },
    }),
    {
      row: "Not signed in yet",
      says: ["Not signed in yet.", "Let in again by you, October 5."],
      acts: ["Done", "Delete account"],
    },
  ],
  [
    "not signed in yet, and not to be deleted before it is off",
    account({
      group: "waiting",
      not_signed_in_yet: true,
      may: ["turn_off"],
      delete_loses: "everything",
    }),
    {
      row: "Not signed in yet",
      says: ["Not signed in yet."],
      acts: ["Done", "Turn off account"],
    },
  ],
  [
    "off",
    turnedOff({ synths: { shared: 0, private: 3, need_owner: 2 } }),
    {
      row: "Turned off",
      says: [
        ...OFF_LINES,
        "Owns 3 private synths.",
        "2 shared synths need a new owner.",
        "They keep working for the people they are shared with.",
      ],
      never: ["seats are still in use"],
      acts: ["Choose", "Turn on again", "Done", "Delete account"],
    },
  ],
  [
    "off by the provider",
    turnedOff({
      last_change: { act: "turned_off", by: by("provider"), at: AT },
    }),
    {
      row: "Turned off",
      says: ["Turned off by Acme, October 5.", OFF_LINES[1]!],
      acts: ["Turn on again", "Done", "Delete account"],
    },
  ],
  [
    "off, and never signed in",
    turnedOff({ not_signed_in_yet: true }),
    {
      row: "Turned off",
      says: ["Not signed in yet.", ...OFF_LINES],
      acts: ["Turn on again", "Done", "Delete account"],
    },
  ],
  [
    "off, stopping",
    turnedOff({
      work: { state: "stopping", can_retry: false, repeated: false },
    }),
    {
      row: "Turned off · stopping the work",
      says: [
        "Stopping Blake's work…",
        "Blake can't sign in any more. You can close this.",
        ...OFF_LINES,
      ],
      acts: ["Turn on again", "Done", "Delete account"],
    },
  ],
  [
    "off, not stopped, and trying again can help",
    turnedOff({
      work: { state: "unconfirmed", can_retry: true, repeated: false },
    }),
    {
      row: "Turned off · some work may still be running",
      says: [
        "Some work may still be running.",
        "Blake can't sign in any more, but something Blake had started did not stop.",
      ],
      never: ["It did not stop. Try again in a few minutes."],
      acts: ["Try again", "Turn on again", "Done", "Delete account"],
    },
  ],
  [
    "off, not stopped after another try",
    turnedOff({
      work: { state: "unconfirmed", can_retry: true, repeated: true },
    }),
    {
      row: "Turned off · some work may still be running",
      says: ["It did not stop. Try again in a few minutes."],
      acts: ["Try again", "Turn on again", "Done", "Delete account"],
    },
  ],
  [
    "off, not stopped, and trying again cannot help",
    turnedOff({
      work: { state: "unconfirmed", can_retry: false, repeated: true },
    }),
    {
      row: "Turned off · some work may still be running",
      says: ["Some work may still be running."],
      never: ["Try again in a few minutes"],
      acts: ["Turn on again", "Done", "Delete account"],
    },
  ],
  [
    "cannot sign in here",
    account({
      state: "cannot_sign_in",
      may: ["delete"],
      delete_loses: "everything",
    }),
    {
      row: "Can't sign in",
      says: [
        "Can't sign in. People here use their company account now, and this account has only a password. It still takes a seat.",
      ],
      acts: ["Done", "Delete account"],
    },
  ],
  [
    "a state from a newer server",
    account({ state: "resting" as "on", may: [] }),
    { row: "blake.rivers@example.com", says: [], acts: ["Done"] },
  ],
];

describe("each state", () => {
  beforeEach(() => {
    rs.useFakeTimers({
      now: new Date("2026-12-22T12:00:00Z"),
      toFake: ["Date"],
    });
  });
  it.each(STATES)("%s", async (_, person, expected) => {
    show(accounts([person]));
    const name = person.name ?? person.email;
    const item = await row(name);
    const words = item.querySelector(".min-w-0")!;
    // What the row says, without the picture's letters.
    expect(plain(words.textContent)).toBe(
      name + (expected.mark ? "Administrator" : "") + expected.row + "Details",
    );
    const window = await open(name);
    for (const sentence of expected.says)
      expect(within(window).getByText(sentence)).toBeTruthy();
    for (const sentence of expected.never ?? [])
      expect(window.textContent).not.toContain(sentence);
    expect(
      within(window)
        .getAllByRole("button")
        .map((control) => control.textContent),
    ).toEqual([...expected.acts, "Close"]);
  });

  it("reads the same in Chinese", async () => {
    show(
      accounts([
        turnedOff({
          last_sign_in_at: "2026-12-14T12:00:00Z",
          synths: { shared: 1, private: 2, need_owner: 2 },
          work: { state: "stopping", can_retry: false, repeated: false },
        }),
      ]),
      true,
    );
    expect((await row("Blake Rivers")).textContent).toContain(
      "已停用 · 正在停止运行中的工作",
    );
    const window = await open("Blake Rivers", true);
    for (const sentence of [
      "正在停止为 Blake 运行的工作…",
      "已共享的同事仍可继续使用它们。",
      "Blake 已无法登录。你可以关闭此窗口。",
      "由你于 12月15日停用。",
      "所有内容都会保留，席位仍被占用。",
      "上次登录：12月14日。",
      "拥有 1 个共享 Synth 和 2 个私有 Synth。",
      "2 个共享 Synth 需要新的所有者。",
    ])
      expect(within(window).getByText(wholeDay(sentence))).toBeTruthy();
  });

  it("puts no space after a day in Chinese", async () => {
    const at = "2026-12-15T12:00:00Z";
    const ben = by("person", "Ben Berg");
    const link = { state: "over", by: ben, at } as const;
    for (const [person, sentences] of [
      [
        account({
          came: { how: "added", by: ben, at },
          last_change: { act: "turned_on", by: ben, at },
        }),
        ["由 Ben Berg 于 12月15日添加。", "由 Ben Berg 于 12月15日重新启用。"],
      ],
      [
        account({
          came: { how: "let_in", by: by("you"), at },
          link: { ...link, kind: "new", last_day: "2026-12-19" },
        }),
        [
          "由你于 12月15日重新允许登录。",
          "Ben Berg 于 12月15日生成了新链接。",
          "新链接已于 12月19日过期。旧密码已失效。",
        ],
      ],
      [
        account({
          came: { how: "here", by: null, at },
          not_signed_in_yet: true,
          link: { ...link, kind: "first", last_day: "2026-12-19" },
        }),
        ["12月15日加入。", "尚未登录。链接已于 12月19日过期。"],
      ],
    ] as const) {
      show(accounts([person]), true);
      const window = await open("Blake Rivers", true);
      for (const sentence of sentences)
        expect(within(window).getByText(wholeDay(sentence))).toBeTruthy();
      cleanup();
    }
  });

  it.each([
    [
      true,
      true,
      "无法登录。这里现在使用公司账号登录，而此账号只有密码。它仍占用一个席位。",
    ],
    [true, false, "无法登录。这里现在使用公司账号登录，而此账号只有密码。"],
    [
      false,
      false,
      "Can't sign in. People here use their company account now, and this account has only a password.",
    ],
  ])(
    "says why an account cannot sign in: Chinese %s, seats %s",
    async (zh, seats, sentence) => {
      show(
        accounts(
          [account({ state: "cannot_sign_in", may: ["delete"] })],
          seats ? {} : { seats: null },
        ),
        zh,
      );
      expect(
        within(await open("Blake Rivers", zh)).getByText(sentence),
      ).toBeTruthy();
    },
  );
});

describe("above the list", () => {
  const people = [reader(), account()];
  const company = { password: false, company: { name: "Example ID" } };
  const says = async (view: Accounts) => {
    show(view);
    await row("Iris Vale");
    return document.body.textContent;
  };
  it("counts seats, and offers to add a person where passwords are used", async () => {
    expect(await says(accounts(people))).toContain("2 of 200 seats in use");
    expect(button("Add a person")).toBeTruthy();
    expect(document.body.textContent).not.toContain("company account");
  });
  it("counts people where no seats are counted", async () => {
    expect(await says(accounts(people, { seats: null }))).toContain("2 people");
  });
  it("explains the company sign-in instead of offering the form", async () => {
    expect(await says(accounts(people, { begin: company }))).toContain(
      "People get an account when they first sign in with their company account. They appear here after that.",
    );
    expect(screen.queryByRole("button", { name: "Add a person" })).toBeNull();
  });
  it.each([
    [
      "passwords",
      { password: true, company: null },
      "All 2 seats are in use. Ask Acme for more seats, or delete the account of somebody who has left.",
    ],
    [
      "the company account",
      company,
      "All 2 seats are in use, so nobody new can sign in. Ask Acme for more seats, or delete the account of somebody who has left.",
    ],
  ])(
    "says what to do when all seats are taken, with %s",
    async (_, begin, sentence) => {
      const seats = { in_use: 2, allowed: 2, state: "full" as const };
      show(accounts(people, { begin, seats }));
      expect(await screen.findByText(sentence)).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Add a person" })).toBeNull();
      expect(screen.queryByText(/People get an account/)).toBeNull();
      expect(screen.getByRole("link").getAttribute("href")).toBe(
        "https://support.example.com/help",
      );
    },
  );
  it("keeps the released sentence when the seats do not suffice", async () => {
    const seats = { in_use: 3, allowed: 2, state: "over" as const };
    expect(await says(accounts(people, { seats }))).toContain(
      enUS.settings.account.seats(3, 2),
    );
  });
  describe("with a single seat", () => {
    const seats = { in_use: 1, allowed: 1, state: "full" as const };
    const english = async (view: Accounts, sentence: string) => {
      show(view);
      expect(await screen.findByText(sentence)).toBeTruthy();
    };
    it.each([
      [
        "free",
        accounts([reader()], { seats: { ...seats, state: "free" } }),
        "1 of 1 seat in use",
      ],
      [
        "taken, with passwords",
        accounts([reader()], { seats }),
        "The only seat is in use. Ask Acme for more seats, or delete the account of somebody who has left.",
      ],
      [
        "taken, with the company account",
        accounts([reader()], { seats, begin: company }),
        "The only seat is in use, so nobody new can sign in. Ask Acme for more seats, or delete the account of somebody who has left.",
      ],
      [
        "taken twice",
        accounts(people, { seats: { ...seats, in_use: 2, state: "over" } }),
        "2 accounts, 1 seat. Each account takes one seat, and the accounts beyond it work without files.",
      ],
    ])("counts it as one: %s", (_, view, sentence) => english(view, sentence));
    it("counts it as one in Details, and in Chinese", async () => {
      show(accounts([turnedOff()], { seats }));
      expect((await open("Blake Rivers")).textContent).toContain(
        "The only seat is still in use.",
      );
      cleanup();
      show(accounts([turnedOff()], { seats }), true);
      expect(
        await screen.findByText(
          "唯一的席位已被使用。请联系 Acme 增加席位，或自行删除已离职人员的账号。",
        ),
      ).toBeTruthy();
      expect((await open("Blake Rivers", true)).textContent).toContain(
        "唯一的席位仍在使用中。",
      );
    });
  });
  it.each([
    [enUS, 8, 6, "8 accounts, 6 seats"],
    [enUS, 2, 1, "2 accounts, 1 seat"],
    [enUS, 6, 6, "6 of 6 seats in use"],
    [zhCN, 8, 6, "8 个账号，6 个席位"],
    [zhCN, 6, 6, "已使用 6 个席位，共 6 个"],
  ])("counts on the row in Settings: %#", (t, accounts, seats, words) => {
    expect(t.settings.navigation.seats(accounts, seats)).toBe(words);
  });
  it("says in Chinese who adds seats and who deletes, and how a seat becomes free", async () => {
    const seats = { in_use: 2, allowed: 2, state: "full" as const };
    show(accounts([reader(), account()], { seats, begin: COMPANY }), true);
    expect(
      await screen.findByText(
        "全部 2 个席位均已使用，新同事无法登录。请联系 Acme 增加席位，或自行删除已离职人员的账号。",
      ),
    ).toBeTruthy();
    await open("Blake Rivers", true);
    fireEvent.click(button("停用账号"));
    expect(
      await screen.findByText(
        "Blake 会在所有设备上退出登录，且无法再登录。为 Blake 运行的工作会停止。",
      ),
    ).toBeTruthy();
    expect(
      await screen.findByText(
        "所有内容都会保留，席位仍被占用。你可以随时重新启用。如需释放席位，请之后再删除该账号。",
      ),
    ).toBeTruthy();
  });
  it("says in Details that turning off did not free a seat", async () => {
    show(
      accounts([reader(), turnedOff()], {
        seats: { in_use: 2, allowed: 2, state: "full" },
      }),
    );
    const window = await open("Blake Rivers");
    expect(window.textContent).toContain("All 2 seats are still in use.");
  });
  it("says when there is nobody else", async () => {
    expect(await says(accounts([reader()]))).toContain("Only you so far.");
    cleanup();
    expect(await says(accounts(people))).not.toContain("Only you so far.");
  });
});

describe("finding somebody", () => {
  const crowd = (n: number) =>
    Array.from({ length: n }, (_, i) =>
      account({
        name: `Person ${String(i).padStart(3, "0")}`,
        id: `p${i}`,
        email: `box${i}@example.com`,
      }),
    );
  it("has no field for 19 people", async () => {
    show(accounts(crowd(19)));
    await row("Person 000");
    expect(screen.queryByRole("searchbox")).toBeNull();
  });
  it("filters a hundred rows at each keystroke", async () => {
    show(accounts(crowd(100)));
    await row("Person 000");
    expect(screen.getAllByRole("listitem")).toHaveLength(100);
    const field = screen.getByRole("searchbox", { name: "Find a person" });
    fireEvent.change(field, { target: { value: " pERSON 04" } });
    expect(screen.getAllByRole("listitem")).toHaveLength(10);
    fireEvent.change(field, { target: { value: "box77@" } });
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    fireEvent.change(field, { target: { value: "nobody" } });
    expect(screen.getByRole("status").textContent).toBe(
      "No one by that name or address.",
    );
    cleanup();
    show(accounts(crowd(20)), true);
    await row("Person 000");
    fireEvent.change(screen.getByRole("searchbox"), {
      target: { value: "nobody" },
    });
    expect(screen.getByRole("status").textContent).toBe(
      "没有匹配的姓名或邮箱地址。",
    );
  });
});

describe("reading", () => {
  it("offers another try, says when it failed again, and then shows the list", async () => {
    show(new Response(null, { status: 503 }));
    expect(screen.getByRole("status").textContent).toBe(enUS.common.loading);
    const retry = await screen.findByRole(
      "button",
      { name: "Try again" },
      { timeout: 4000 },
    );
    expect(screen.getByText("The people could not be loaded.")).toBeTruthy();
    fireEvent.click(retry);
    expect(
      await screen.findByText(
        "The people could still not be loaded.",
        {},
        { timeout: 4000 },
      ),
    ).toBeTruthy();
    expect(document.activeElement).toBe(button("Try again"));
    list = () => accounts([reader()]);
    fireEvent.click(button("Try again"));
    await row("Iris Vale");
    expect(screen.queryByText(/could still not/)).toBeNull();
    expect(document.activeElement?.textContent).toBe("Title");
  });

  it("refreshes on a focus event", async () => {
    show(accounts([reader(), account()]));
    await row("Blake Rivers");
    list = () => accounts([reader(), turnedOff()]);
    act(() => void window.dispatchEvent(new Event("focus")));
    await waitFor(async () =>
      expect((await row("Blake Rivers")).textContent).toContain("Turned off"),
    );
  });

  it("keeps the old list when it cannot be read again", async () => {
    show(accounts([reader()]));
    await row("Iris Vale");
    list = () => new Response(null, { status: 503 });
    act(() => void window.dispatchEvent(new Event("focus")));
    expect(
      await screen.findByText(
        "The people could not be loaded.",
        {},
        { timeout: 4000 },
      ),
    ).toBeTruthy();
    expect(await row("Iris Vale")).toBeTruthy();
  });

  it("empties the page for a demoted administrator, also after a failed read", async () => {
    show(accounts([reader(), account()]));
    await open("Blake Rivers");
    list = () =>
      Response.json({ detail: { code: "not_allowed" } }, { status: 403 });
    act(() => void window.dispatchEvent(new Event("focus")));
    await waitFor(() => expect(refreshUser).toHaveBeenCalled());
    expect(document.body.textContent).not.toContain("Blake Rivers");
    expect(document.body.textContent).not.toContain("Iris Vale");

    // A read that fails says nothing about who may see it.
    list = () => new Response(null, { status: 503 });
    const before = reads;
    act(() => void window.dispatchEvent(new Event("focus")));
    await waitFor(() => expect(reads).toBe(before + 2), { timeout: 4000 });
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(document.body.textContent).toBe("Title");
    list = () => accounts([reader()]);
    act(() => void window.dispatchEvent(new Event("focus")));
    expect(await row("Iris Vale")).toBeTruthy();
  });

  it.each([
    ["stopping", 3],
    ["unconfirmed", 15],
  ] as const)(
    "looks every so often while work is %s",
    async (state, seconds) => {
      rs.useFakeTimers();
      const pass = (ms: number) => act(() => rs.advanceTimersByTimeAsync(ms));
      show(
        accounts([
          turnedOff({ work: { state, can_retry: false, repeated: false } }),
        ]),
      );
      await pass(10);
      expect(reads).toBe(1);
      await pass(seconds * 1000 - 500);
      expect(reads).toBe(1);
      list = () => accounts([turnedOff()]);
      await pass(600);
      expect(reads).toBe(2);
      await pass(60_000);
      expect(reads).toBe(2);
    },
  );
});

describe("words this page does not know", () => {
  it("shows only the name and the address for a state", async () => {
    show(
      accounts([
        account({
          state: "paused" as "on",
          last_sign_in_at: AT,
          administrator: { set_by: null },
          may: ["turn_off", "turn_on"],
          work: { state: "unconfirmed", can_retry: true, repeated: false },
        }),
      ]),
    );
    const window = await open("Blake Rivers");
    expect(window.textContent).toBe(
      "Blake Riversblake.rivers@example.comDoneClose",
    );
  });
  it("keeps the mark, and gives no reason", async () => {
    show(
      accounts([
        account({
          administrator: { set_by: "rule" as "provider" },
          may: [],
          why_not: { turn_off: "rule" as "self" },
        }),
      ]),
    );
    const window = await open("Blake Rivers");
    expect(within(window).getByText("Administrator")).toBeTruthy();
    expect(window.textContent).not.toContain("only administrator");
  });
});

describe("turning off and on", () => {
  const done = (person: Account) =>
    Response.json({ act: { act_id: "x", done: true }, person });
  async function ask(person = account()) {
    show(accounts([reader(), person]));
    await open(person.name ?? person.email);
    fireEvent.click(button("Turn off account"));
    return screen.findByRole("dialog", { name: /^Turn off the account of/ });
  }
  // By the keyboard: a pointer has to rest on the question first.
  const confirm = () => {
    // The question starts on "Cancel", and a browser takes the focus from a
    // button that waits.
    button("Turn off").focus();
    fireEvent.click(button("Turn off"));
  };

  it("sends nothing before the question is confirmed, and Cancel returns the focus", async () => {
    const question = await ask(
      account({ synths: { shared: 2, private: 0, need_owner: 0 } }),
    );
    for (const sentence of [
      "Turn off the account of Blake Rivers?",
      "Blake is signed out and can't sign in. Work running for Blake stops.",
      "Everything is kept, and the seat stays taken. You can turn it on again at any time. To free the seat, delete the account afterwards.",
      "Blake owns 2 shared synths. They need a new owner afterwards.",
    ])
      expect(within(question).getByText(sentence)).toBeTruthy();
    expect(question.textContent).not.toContain("has left");
    fireEvent.click(button("Cancel"));
    await waitFor(() =>
      expect(document.activeElement).toBe(button("Turn off account")),
    );
    expect(posts).toEqual([]);
  });

  it.each([
    [
      { password: false, company: { name: "Example ID" } },
      "If Blake has left, close their account at Example ID too.",
    ],
    [
      { password: true, company: { name: null } },
      "If Blake has left, close their company account too.",
    ],
  ])("names the company account to close, too", async (begin, sentence) => {
    show(accounts([account({ sign_in: "company" })], { begin }));
    await open("Blake Rivers");
    fireEvent.click(button("Turn off account"));
    const said = await screen.findByText(/^If Blake has left/);
    expect(said.textContent).toBe(sentence);
  });

  it("shows Details as they are then, with the focus on the name, and reads the list again", async () => {
    await ask();
    answer = () => {
      list = () => accounts([reader(), turnedOff()]);
      return Promise.resolve(done(turnedOff()));
    };
    const before = reads;
    confirm();
    expect(await screen.findByText(/^Turned off by you/)).toBeTruthy();
    expect(screen.queryByText(/^Turn off the account/)).toBeNull();
    await waitFor(() => {
      expect(document.activeElement?.textContent).toBe("Blake Rivers");
      expect(reads).toBeGreaterThan(before);
    });
    // Whoever presses the main button once more lets nobody back in.
    expect(button("Done").dataset.variant).toBe("default");
    expect(button("Turn on again").dataset.variant).toBe("outline");
    expect(button("Turn on again").nextElementSibling).toBe(button("Done"));
    answer = () => {
      list = () => accounts([reader(), account()]);
      return Promise.resolve(done(account()));
    };
    fireEvent.click(button("Turn on again"));
    await screen.findByRole("button", { name: "Turn off account" });
    await waitFor(() =>
      expect(document.activeElement?.textContent).toBe("Blake Rivers"),
    );
    expect(posts.map(({ url }) => url.split("/").at(-1))).toEqual([
      "turn-off",
      "turn-on",
    ]);
    fireEvent.click(button("Done"));
    await waitFor(() =>
      expect(document.activeElement).toBe(button("Details: Blake Rivers")),
    );
  });

  it.each([
    ["busy", "The account could not be turned off. Try again."],
    [
      "last_administrator",
      "Blake Rivers is the only administrator, so this account can't be turned off.",
    ],
  ])("says in the question what was refused: %s", async (code, sentence) => {
    await ask();
    answer = () =>
      Promise.resolve(Response.json({ detail: { code } }, { status: 409 }));
    confirm();
    expect((await screen.findByRole("alert")).textContent).toBe(sentence);
    await waitFor(() =>
      expect(document.activeElement).toBe(button("Turn off")),
    );
    // Refused is over: the next press is a new act.
    confirm();
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]!.act_id).not.toBe(posts[0]!.act_id);
  });

  it("sends the same act again where nobody knows of the first", async () => {
    await ask();
    answer = () => Promise.reject(new TypeError("Failed to fetch"));
    confirm();
    expect(
      (await screen.findByRole("alert", {}, { timeout: 9000 })).textContent,
    ).toBe("It was not saved. Check your connection and try again.");
    answer = () => Promise.resolve(done(turnedOff()));
    confirm();
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]!.act_id).toBe(posts[0]!.act_id);
  }, 15_000);

  const front = () => act(() => void window.dispatchEvent(new Event("focus")));
  /** Turns off, and nobody hears of it. */
  async function lose() {
    await ask();
    answer = () => Promise.reject(new TypeError("Failed to fetch"));
    confirm();
    await screen.findByText(/^It was not saved/, {}, { timeout: 9000 });
  }

  it("makes a new act once the list shows the lost one done late", async () => {
    await lose();
    list = () => accounts([turnedOff()]);
    front();
    fireEvent.click(
      await screen.findByRole("button", { name: "Turn on again" }),
    );
    // The way back on is lost here, too, but somebody else goes it.
    await waitFor(() => expect(posts).toHaveLength(2));
    await screen.findByText(/^It was not saved/, {}, { timeout: 9000 });
    list = () => accounts([account()]);
    front();
    fireEvent.click(
      await screen.findByRole("button", { name: "Turn off account" }),
    );
    await screen.findByText(/^Turn off the account of/);
    confirm();
    await waitFor(() => expect(posts).toHaveLength(3));
    expect(new Set(posts.map(({ act_id }) => act_id)).size).toBe(3);
  }, 25_000);

  it("makes a new act after a change by another administrator", async () => {
    await lose();
    list = () =>
      accounts([
        account({
          last_change: {
            act: "turned_on",
            by: by("person", "Zoe Hart"),
            at: AT,
          },
        }),
      ]);
    front();
    await waitFor(() =>
      expect(screen.queryByText(/^It was not saved/)).toBeNull(),
    );
    confirm();
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]!.act_id).not.toBe(posts[0]!.act_id);
  }, 15_000);

  it("repeats a try with a new act once the list says that the lost one was done", async () => {
    const stuck = turnedOff({
      work: { state: "unconfirmed", can_retry: true, repeated: true },
    });
    show(accounts([stuck]));
    await open("Blake Rivers");
    answer = () => Promise.reject(new TypeError("Failed to fetch"));
    fireEvent.click(button("Try again"));
    await screen.findByText(/^It was not saved/, {}, { timeout: 9000 });
    list = () =>
      accounts([stuck], {
        act: {
          act_id: posts[0]!.act_id,
          act: "turned_off",
          done: true,
          at: AT,
        },
      });
    front();
    await waitFor(() =>
      expect(screen.queryByText(/^It was not saved/)).toBeNull(),
    );
    answer = () => Promise.resolve(done(stuck));
    fireEvent.click(button("Try again"));
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]!.act_id).not.toBe(posts[0]!.act_id);
  }, 15_000);

  it("forgets the list when the act is not allowed any more", async () => {
    await ask();
    answer = () =>
      Promise.resolve(
        Response.json({ detail: { code: "not_allowed" } }, { status: 403 }),
      );
    list = () => new Response(null, { status: 503 });
    confirm();
    await waitFor(() => expect(refreshUser).toHaveBeenCalled());
    expect(document.body.textContent).not.toContain("Blake Rivers");
  });

  it("claims nothing when the answer shows the account still on", async () => {
    await ask();
    answer = () => Promise.resolve(done(account()));
    const before = reads;
    confirm();
    expect((await screen.findByRole("alert")).textContent).toBe(
      "The account could not be turned off. Try again.",
    );
    await waitFor(() => expect(reads).toBeGreaterThan(before));
    confirm();
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]!.act_id).not.toBe(posts[0]!.act_id);
  });

  it.each(["busy", null])(
    "says nothing of a failed try once the account is off, code %s",
    async (code) => {
      if (code) {
        await ask();
        answer = () =>
          Promise.resolve(Response.json({ detail: { code } }, { status: 503 }));
        confirm();
        await screen.findByRole("alert");
      } else await lose();
      list = () =>
        accounts([
          turnedOff({
            work: { state: "unconfirmed", can_retry: true, repeated: false },
          }),
        ]);
      front();
      const window = await screen.findByText(/^Turned off by you/);
      await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
      expect(window.closest("[role=dialog]")!.textContent).not.toMatch(
        /not saved|did not stop\. Try/,
      );
    },
    15_000,
  );

  it("keeps the question closed when another administrator reverts his change", async () => {
    await ask();
    list = () => accounts([turnedOff()]);
    front();
    await screen.findByText(/^Turned off by you/);
    list = () => accounts([account()]);
    front();
    await screen.findByRole("button", { name: "Turn off account" });
    expect(screen.queryByText(/^Turn off the account of/)).toBeNull();
  });

  it("looks no more for a lost act once Details is closed", async () => {
    show(accounts([turnedOff()]));
    await open("Blake Rivers");
    answer = () => Promise.reject(new TypeError("Failed to fetch"));
    fireEvent.click(button("Turn on again"));
    await screen.findByText(/^It was not saved/, {}, { timeout: 9000 });
    fireEvent.click(button("Done"));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const before = reads;
    await act(() => new Promise((resolve) => setTimeout(resolve, 5_500)));
    expect(reads).toBe(before);
  }, 20_000);

  it("closes the question when somebody else has answered it", async () => {
    await ask();
    list = () =>
      accounts([
        reader(),
        turnedOff({
          last_change: {
            act: "turned_off",
            by: by("person", "Priya Nair"),
            at: AT,
          },
        }),
      ]);
    act(() => void window.dispatchEvent(new Event("focus")));
    expect(await screen.findByText(/^Turned off by Priya Nair/)).toBeTruthy();
    expect(screen.queryByText(/^Turn off the account/)).toBeNull();
  });

  it("closes Details of an account that is gone", async () => {
    show(accounts([reader(), account()]));
    await open("Blake Rivers");
    list = () => accounts([reader()]);
    act(() => void window.dispatchEvent(new Event("focus")));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() =>
      expect(document.activeElement?.textContent).toBe("Title"),
    );
  });

  it("repeats the act where work did not stop", async () => {
    const stuck = turnedOff({
      work: { state: "unconfirmed", can_retry: true, repeated: false },
    });
    const stopping = turnedOff({
      work: { state: "stopping", can_retry: false, repeated: false },
    });
    show(accounts([stuck]));
    await open("Blake Rivers");
    answer = () => {
      list = () => accounts([stopping]);
      return Promise.resolve(done(stopping));
    };
    fireEvent.click(button("Try again"));
    expect(await screen.findByText("Stopping Blake's work…")).toBeTruthy();
    expect(posts[0]!.url).toMatch(/turn-off$/);
    await waitFor(() =>
      expect(document.activeElement?.textContent).toBe("Blake Rivers"),
    );
  });
});

const COMPANY = { password: false, company: { name: "Example ID" } };
const refusal = (code: string, status = 409) =>
  Promise.resolve(Response.json({ detail: { code } }, { status }));
const lostAnswer = () => Promise.reject(new TypeError("Failed to fetch"));
const press = (name: string) => {
  button(name).focus();
  fireEvent.click(button(name));
};
const comeBack = () => act(() => void window.dispatchEvent(new Event("focus")));

describe("deleting an account", () => {
  const waiting = (changes: Partial<Account> = {}) =>
    account({
      group: "waiting",
      not_signed_in_yet: true,
      may: ["turn_off", "delete"],
      delete_loses: "nothing",
      ...changes,
    });
  async function ask(person = turnedOff(), zh = false) {
    show(accounts([reader(), person], { begin: COMPANY }), zh);
    await open("Blake Rivers", zh);
    fireEvent.click(button(zh ? "删除账号" : "Delete account"));
    return screen.findByRole("dialog", { name: /^Delete the|^删除/ });
  }
  const gone = (rows: Deleted[] = []) => {
    answer = () => {
      list = () => accounts([reader()], { begin: COMPANY, deleted: rows });
      return Promise.resolve(
        Response.json({ act: { act_id: "x", done: true }, person: null }),
      );
    };
  };

  it("says what goes and what stays before the button, and starts on Cancel", async () => {
    const question = await ask();
    expect(question.textContent).toBe(
      "Delete the account of Blake Rivers?" +
        "This frees the seat and deletes Blake's files, chats, private synths and connections. It can't be undone." +
        "Shared synths, conversations other people are still in, and files Blake shared with everyone, stay." +
        "Delete account and filesCancelClose",
    );
    expect(within(question).getByText("It can't be undone.").tagName).toBe(
      "STRONG",
    );
    expect(document.activeElement).toBe(button("Cancel"));
    fireEvent.click(button("Cancel"));
    await waitFor(() =>
      expect(document.activeElement).toBe(button("Delete account")),
    );
    expect(posts).toEqual([]);
  });

  it.each([
    [
      "company",
      "Blake has not signed in yet, so nothing is lost. After that, Blake can't sign in.",
    ],
    ["password", "Blake never signed in, so nothing is lost."],
  ] as const)(
    "says that nothing is lost where nobody signed in: %s",
    async (sign_in, sentence) => {
      const question = await ask(waiting({ sign_in }));
      expect(question.textContent).toBe(
        `Delete the account of Blake Rivers?${sentence}Delete accountCancelClose`,
      );
    },
  );

  it("asks in Chinese", async () => {
    expect((await ask(turnedOff(), true)).textContent).toContain(
      "这会释放席位，并删除 Blake 的文件、对话、私有 Synth 和连接。此操作无法撤销。" +
        "共享 Synth、仍有其他人参与的对话，以及 Blake 与所有人共享的文件会保留。删除账号和文件",
    );
  });

  it("shows the list without the person, says so above it, and opens Deleted", async () => {
    await ask();
    gone([deleted()]);
    press("Delete account and files");
    const said = await screen.findByText(
      "The account and files of Blake Rivers are deleted. The seat is free.",
    );
    await waitFor(() => expect(document.activeElement).toBe(said));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(posts[0]!.url).toMatch(/people\/blake\.rivers\/delete$/);
    expect(button("Deleted (1)").getAttribute("aria-expanded")).toBe("true");
    expect(button("Let Blake Rivers in again")).toBeTruthy();
    // It holds until something else is done.
    await open("Iris Vale");
    expect(screen.queryByText(/are deleted\. The seat/)).toBeNull();
  });

  it("says less where nothing was lost, and has no group with passwords", async () => {
    await ask(waiting());
    gone();
    press("Delete account");
    expect(
      await screen.findByText("The account of Blake Rivers is deleted."),
    ).toBeTruthy();
    expect(screen.queryByText(/^Deleted \(/)).toBeNull();
  });

  it("speaks of a loss, or of none, only where that is known", async () => {
    await ask();
    answer = () => refusal("busy", 503);
    press("Delete account and files");
    expect((await screen.findByRole("alert")).textContent).toBe(
      "The account could not be deleted. Nothing was lost. Try again.",
    );
    await waitFor(() =>
      expect(document.activeElement).toBe(button("Delete account and files")),
    );
    answer = lostAnswer;
    press("Delete account and files");
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]!.act_id).not.toBe(posts[0]!.act_id);
    expect(
      (await screen.findByText(/^It was not saved/, {}, { timeout: 9000 }))
        .textContent,
    ).toBe("It was not saved. Check your connection and try again.");
    expect(document.body.textContent).not.toContain("Nothing was lost");
    // Only one of the two can delete.
    press("Delete account and files");
    await waitFor(() => expect(posts).toHaveLength(3));
    expect(posts[2]!.act_id).toBe(posts[1]!.act_id);
  }, 20_000);

  it("closes a question that has become the wrong one, and keeps the refusal", async () => {
    await ask(waiting());
    list = () =>
      accounts([
        reader(),
        waiting({ not_signed_in_yet: false, delete_loses: "everything" }),
      ]);
    answer = () => refusal("has_data");
    press("Delete account");
    await waitFor(() =>
      expect(screen.queryByText(/so nothing is lost/)).toBeNull(),
    );
    expect(screen.getByRole("alert").textContent).toBe(
      "The account could not be deleted. Nothing was lost. Try again.",
    );
    fireEvent.click(button("Delete account"));
    expect(
      await screen.findByRole("button", { name: "Delete account and files" }),
    ).toBeTruthy();
  });

  it("reports a deletion that arrived late, and sends nothing for a new account of the same address", async () => {
    await ask();
    answer = lostAnswer;
    press("Delete account and files");
    await screen.findByText(/^It was not saved/, {}, { timeout: 9000 });
    list = () =>
      accounts([reader(), waiting({ id: "new-blake" })], {
        act: { act_id: posts[0]!.act_id, act: "deleted", done: true, at: null },
        // The account that is gone keeps its id there.
        deleted: [deleted({ id: "blake.rivers" })],
      });
    comeBack();
    const said = await screen.findByText(/^The account and files of Blake/);
    await waitFor(() => expect(document.activeElement).toBe(said));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(posts).toHaveLength(1);
  }, 15_000);

  /** Loses a deletion, leaves its question and Details, and lets it arrive. */
  async function late(before: () => HTMLElement) {
    const crowd = Array.from({ length: 20 }, (_, i) =>
      account({ name: `Person ${i}`, id: `p${i}` }),
    );
    show(accounts([reader(), turnedOff(), ...crowd]));
    await open("Blake Rivers");
    fireEvent.click(button("Delete account"));
    await screen.findByRole("dialog", { name: /^Delete the/ });
    answer = lostAnswer;
    press("Delete account and files");
    await screen.findByText(/^It was not saved/, {}, { timeout: 9000 });
    fireEvent.click(button("Cancel"));
    await waitFor(() =>
      expect(document.activeElement).toBe(button("Delete account")),
    );
    fireEvent.click(button("Done"));
    const details = button("Details: Blake Rivers");
    await waitFor(() => expect(document.activeElement).toBe(details));
    const place = before();
    place.focus();
    list = () =>
      accounts([reader(), ...crowd], {
        act: { act_id: posts[0]!.act_id, act: "deleted", done: true, at: null },
      });
    comeBack();
    const said = await screen.findByText(/^The account and files of Blake/);
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    return { said, place };
  }
  it("leaves the focus with somebody who types when a deletion arrives late", async () => {
    const { place } = await late(() => screen.getByRole("searchbox"));
    expect(document.activeElement).toBe(place);
  }, 15_000);
  it("takes the focus of a row that goes with a late deletion", async () => {
    const { said, place } = await late(() => button("Details: Blake Rivers"));
    expect(place.isConnected).toBe(false);
    expect(document.activeElement).toBe(said);
  }, 15_000);

  it("claims that nothing was lost only while the list can say so", async () => {
    await ask();
    answer = () => {
      list = () => new Response("", { status: 500 });
      return refusal("not_found", 404);
    };
    press("Delete account and files");
    await waitFor(() => expect(posts).toHaveLength(1));
    const question = screen.getByRole("dialog", { name: /^Delete the/ });
    const seen = new Set<string>();
    await waitFor(
      () => {
        const alert = within(question).queryByRole("alert");
        if (alert) seen.add(alert.textContent);
        expect(alert).toBeTruthy();
      },
      { timeout: 5000 },
    );
    expect([...seen]).toEqual(["The people could not be loaded."]);
  }, 10_000);

  it("claims no deletion that somebody else made", async () => {
    await ask();
    list = () => accounts([reader()]);
    comeBack();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(document.body.textContent).not.toContain("deleted");
  });
});

describe("who was deleted", () => {
  // Weeks after the days below: a day is told with its year only when it is far.
  beforeEach(() => {
    rs.useFakeTimers({
      now: new Date("2026-12-22T12:00:00Z"),
      toFake: ["Date"],
    });
  });
  const view = (row: Partial<Deleted> = {}, changes: Partial<Accounts> = {}) =>
    accounts([reader()], {
      begin: COMPANY,
      deleted: [deleted(row)],
      ...changes,
    });
  async function group() {
    fireEvent.click(await screen.findByRole("button", { name: "Deleted (1)" }));
  }
  async function ask(row?: Partial<Deleted>, changes?: Partial<Accounts>) {
    show(view(row, changes));
    await group();
    fireEvent.click(button("Let Blake Rivers in again"));
    return screen.findByRole("dialog", { name: "Let Blake Rivers in again?" });
  }

  it("stands folded after the list, and names the day", async () => {
    show(view());
    await row("Iris Vale");
    expect(screen.queryByText("Blake Rivers")).toBeNull();
    await group();
    expect(plain((await row("Blake Rivers")).textContent)).toContain(
      "Deleted December 15",
    );
    expect(button("Deleted (1)").getAttribute("aria-expanded")).toBe("true");
  });
  it("is absent without anybody in it", async () => {
    show(accounts([reader()], { begin: COMPANY }));
    await row("Iris Vale");
    expect(document.body.textContent).not.toContain("Deleted");
  });
  it("shows the address alone, no wrong day, and no button that can't work", async () => {
    show(view({ name: null, deleted_at: "soon", may: [] }));
    await group();
    const item = await row("blake.rivers@example.com");
    expect(within(item).queryByRole("button")).toBeNull();
    expect(item.textContent).not.toContain("Deleted");
  });

  it("asks, lets in, and says so above the list", async () => {
    const question = await ask();
    expect(question.textContent).toContain(
      "Blake can then sign in with the company account, and starts with an empty account. It takes one seat.",
    );
    expect(document.activeElement).toBe(button("Cancel"));
    const back = account({ id: "new-blake", not_signed_in_yet: true });
    answer = () => {
      list = () => accounts([back, reader()], { begin: COMPANY });
      return Promise.resolve(
        Response.json({ act: { act_id: "x", done: true }, person: back }),
      );
    };
    press("Let in again");
    const said = await screen.findByText("Blake Rivers can sign in again.");
    await waitFor(() => expect(document.activeElement).toBe(said));
    expect(posts[0]!.url).toMatch(/people\/old-blake\/let-in$/);
    expect(screen.queryByText("Deleted (1)")).toBeNull();
    expect((await row("Blake Rivers")).textContent).toContain(
      "Not signed in yet",
    );
  });

  const seats = { in_use: 2, allowed: 2, state: "full" as const };
  const FULL =
    "All 2 seats are in use. Ask Acme for more seats, or delete the account of somebody who has left.";
  it.each([
    ["no_seat", FULL],
    [
      "address_taken",
      "blake.rivers@example.com belongs to another account now.",
    ],
  ] as const)(
    "only closes where it is known not to work: %s",
    async (why, sentence) => {
      const question = await ask(
        { may: [], why_not: { let_in: why } },
        { seats },
      );
      expect(question.textContent).toBe(
        `Let Blake Rivers in again?${sentence}CloseClose`,
      );
      fireEvent.click(within(question).getAllByRole("button")[0]!);
      await waitFor(() =>
        expect(document.activeElement).toBe(
          button("Let Blake Rivers in again"),
        ),
      );
    },
  );
  it.each([
    ["no_seat", FULL],
    [
      "address_taken",
      "blake.rivers@example.com belongs to another account now.",
    ],
  ])("says it, too, where only the server knew: %s", async (code, sentence) => {
    await ask(undefined, { seats: { ...seats, state: "free" } });
    answer = () => refusal(code);
    press("Let in again");
    expect(await screen.findByText(sentence)).toBeTruthy();
    expect(screen.queryByText(/It takes one seat/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
    await waitFor(() =>
      expect(document.activeElement?.closest("[role=dialog]")).toBeTruthy(),
    );
  });
  it.each(["given", "lost"])(
    "lets in one of two with the same address, with the answer %s",
    async (how) => {
      show(
        accounts([reader()], {
          begin: COMPANY,
          deleted: [
            deleted({ id: "old-blake" }),
            deleted({ id: "older-blake", name: "Blake Senior" }),
          ],
        }),
      );
      fireEvent.click(await screen.findByRole("button", { name: /^Deleted/ }));
      fireEvent.click(button("Let Blake Rivers in again"));
      await screen.findByRole("dialog", { name: /^Let Blake/ });
      const back = account({ id: "new-blake", not_signed_in_yet: true });
      answer = () => {
        list = () =>
          accounts([back, reader()], {
            begin: COMPANY,
            deleted: [deleted({ id: "older-blake", name: "Blake Senior" })],
            act: {
              act_id: posts[0]!.act_id,
              act: "let_in",
              done: true,
              at: null,
            },
          });
        return how === "lost"
          ? lostAnswer()
          : Promise.resolve(
              Response.json({ act: { act_id: "x", done: true }, person: back }),
            );
      };
      press("Let in again");
      const said = await screen.findByText("Blake Rivers can sign in again.");
      await waitFor(() => expect(document.activeElement).toBe(said));
      expect(await row("Blake Senior")).toBeTruthy();
      expect(button("Deleted (1)")).toBeTruthy();
      expect(posts).toHaveLength(1);
    },
  );
  it("claims nothing of somebody who was deleted once more", async () => {
    await ask();
    answer = lostAnswer;
    press("Let in again");
    await screen.findByText(/^It was not saved/, {}, { timeout: 9000 });
    list = () =>
      view(
        { id: "blake-once-more", deleted_at: "2026-12-20T10:00:00Z" },
        {
          act: {
            act_id: posts[0]!.act_id,
            act: "let_in",
            done: true,
            at: null,
          },
        },
      );
    comeBack();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await screen.findByText("Deleted December 20");
    expect(screen.queryByText(/can sign in again/)).toBeNull();
  }, 15_000);
  it("takes the sentence back once they are deleted again", async () => {
    await ask();
    const back = account({ id: "new-blake", not_signed_in_yet: true });
    answer = () => {
      list = () => accounts([back, reader()], { begin: COMPANY });
      return Promise.resolve(
        Response.json({ act: { act_id: "x", done: true }, person: back }),
      );
    };
    press("Let in again");
    await screen.findByText("Blake Rivers can sign in again.");
    list = () => view({ id: "new-blake" });
    comeBack();
    await waitFor(() =>
      expect(screen.queryByText(/can sign in again/)).toBeNull(),
    );
  });
  it("sends a lost one again as the same act", async () => {
    await ask();
    answer = lostAnswer;
    press("Let in again");
    await screen.findByText(/^It was not saved/, {}, { timeout: 9000 });
    press("Let in again");
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]!.act_id).toBe(posts[0]!.act_id);
  }, 15_000);
});

describe("seats in the sentences", () => {
  const free = { in_use: 2, allowed: 5, state: "free" as const };
  const none = { begin: COMPANY, seats: null };

  it.each([
    [
      false,
      "Everything is kept.",
      "Everything is kept. You can turn it on again at any time.",
      "This deletes Blake's files, chats, private synths and connections. It",
      "starts with an empty account.",
    ],
    [
      true,
      "所有内容都会保留。",
      "所有内容都会保留。你可以随时重新启用。",
      "这会删除 Blake 的文件、对话、私有 Synth 和连接。此",
      "从一个空账号开始。",
    ],
  ])(
    "are left out where none are counted (Chinese: %s)",
    async (zh, kept, keeps, goes, starts) => {
      const say = (en: string, cn: string) => (zh ? cn : en);
      const seen = () => document.body.textContent;
      show(accounts([turnedOff()], none), zh);
      await open("Blake Rivers", zh);
      expect(screen.getByText(kept)).toBeTruthy();
      fireEvent.click(button(say("Delete account", "删除账号")));
      await screen.findByRole("dialog", { name: /^Delete the|^删除/ });
      expect(seen()).toContain(goes);
      expect(seen()).not.toMatch(/seat|席位/);
      cleanup();
      show(accounts([account()], none), zh);
      await open("Blake Rivers", zh);
      fireEvent.click(button(say("Turn off account", "停用账号")));
      expect(await screen.findByText(keeps)).toBeTruthy();
      expect(seen()).not.toMatch(/seat|席位/);
      cleanup();
      show(accounts([reader()], { ...none, deleted: [deleted()] }), zh);
      fireEvent.click(
        await screen.findByRole("button", {
          name: say("Deleted (1)", "已删除（1）"),
        }),
      );
      fireEvent.click(
        button(say("Let Blake Rivers in again", "重新允许 Blake Rivers 登录")),
      );
      expect((await screen.findByRole("dialog")).textContent).toContain(starts);
      expect(seen()).not.toMatch(/seat|席位/);
    },
  );

  it.each([
    ["none are counted", null, false],
    ["one is free", free, true],
    ["all are taken again", { in_use: 5, allowed: 5, state: "full" }, false],
    [
      "there are still more accounts",
      { in_use: 6, allowed: 5, state: "over" },
      false,
    ],
  ] as const)(
    "a deletion frees one for others only then: %s",
    async (_, seats, frees) => {
      for (const zh of [false, true]) {
        show(accounts([reader(), turnedOff()], { seats }), zh);
        await open("Blake Rivers", zh);
        fireEvent.click(button(zh ? "删除账号" : "Delete account"));
        await screen.findByRole("dialog", { name: /^Delete the|^删除/ });
        answer = () => {
          list = () => accounts([reader()], { seats });
          return Promise.resolve(
            Response.json({ act: { act_id: "x", done: true }, person: null }),
          );
        };
        press(zh ? "删除账号和文件" : "Delete account and files");
        const said = await screen.findByText(
          /^The account and files of|的账号和文件已删除/,
        );
        expect(said.textContent).toBe(
          zh
            ? `Blake Rivers 的账号和文件已删除${frees ? "，席位已释放" : ""}。`
            : `The account and files of Blake Rivers are deleted.${frees ? " The seat is free." : ""}`,
        );
        cleanup();
      }
    },
  );
});

describe("the message for a new person", () => {
  const MESSAGE =
    "HartMesh is our AI assistant for work. Open\n\n" +
    `${window.location.origin}\n\n` +
    "and press “Continue with Example ID”. Use your work account, not your private one.";
  const block = async () => {
    const found = await screen.findByText(/is our AI assistant|我们工作用的/);
    return plain(found.textContent);
  };
  const touch = (coarse: boolean) =>
    rs.spyOn(window, "matchMedia").mockImplementation(
      (query) =>
        ({
          matches: coarse && query.includes("coarse"),
          addEventListener: () => undefined,
          removeEventListener: () => undefined,
        }) as unknown as MediaQueryList,
    );
  const share = rs.fn<(data: { text: string }) => Promise<void>>();
  const copied = rs.fn<(text: string) => Promise<void>>();
  beforeEach(() => {
    share.mockReset().mockResolvedValue(undefined);
    copied.mockReset().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", {
      value: share,
      configurable: true,
    });
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: copied },
      configurable: true,
    });
  });
  afterEach(() => {
    Reflect.deleteProperty(navigator, "share");
    Reflect.deleteProperty(navigator, "clipboard");
  });
  const page = (begin: Accounts["begin"] = COMPANY, zh = false) =>
    show(accounts([reader()], { begin }), zh, "message");

  it.each([
    ["free", COMPANY, true],
    ["full", COMPANY, false],
    ["free", { password: true, company: null }, false],
  ] as const)("is offered with seats %s", async (state, begin, offered) => {
    show(
      accounts([reader()], { begin, seats: { in_use: 1, allowed: 5, state } }),
    );
    await row("Iris Vale");
    expect(
      screen.queryAllByRole("button", { name: "Message for a new person" }),
    ).toHaveLength(offered ? 1 : 0);
  });
  it("copies and shares exactly what stands there", async () => {
    touch(true);
    page();
    expect(await block()).toBe(MESSAGE);
    // No mark stands alone at the start of a line.
    expect(screen.getByText(/^Example ID/).textContent).toBe("Example ID”.");
    expect(
      screen.getAllByRole("button").map(({ textContent }) => textContent),
    ).toEqual(["Send…", "Copy message", "Done"]);
    fireEvent.click(button("Send…"));
    await waitFor(() => expect(share).toHaveBeenCalledWith({ text: MESSAGE }));
    fireEvent.click(button("Copy message"));
    await screen.findByRole("button", { name: "Copied" });
    expect(copied).toHaveBeenCalledWith(MESSAGE);
    expect(screen.getByRole("status").textContent).toBe("Copied");
  });
  it("offers to send only on a device that is touched and can share", async () => {
    touch(false);
    page();
    await block();
    expect(screen.queryByRole("button", { name: "Send…" })).toBeNull();
    cleanup();
    touch(true);
    Reflect.deleteProperty(navigator, "share");
    page();
    await block();
    expect(screen.queryByRole("button", { name: "Send…" })).toBeNull();
  });
  it("takes a closed sheet for no error, and another failure for a way that is shut", async () => {
    touch(true);
    page();
    await block();
    share.mockRejectedValueOnce(new DOMException("closed", "AbortError"));
    fireEvent.click(button("Send…"));
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(button("Send…")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    // Pressed twice while the sheet opens: the first press goes on.
    share.mockRejectedValueOnce(new DOMException("busy", "InvalidStateError"));
    fireEvent.click(button("Send…"));
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(button("Send…")).toBeTruthy();
    share.mockRejectedValueOnce(new DOMException("no", "NotAllowedError"));
    fireEvent.click(button("Send…"));
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Send…" })).toBeNull(),
    );
    expect(document.activeElement).toBe(button("Copy message"));
  });
  it("says when it could not be copied", async () => {
    copied.mockRejectedValue(new Error("denied"));
    page();
    await block();
    fireEvent.click(button("Copy message"));
    expect((await screen.findByRole("alert")).textContent).toBe(
      enUS.clipboard.failedToCopyToClipboard,
    );
  });
  it("names the button of the sign-in page in the reader's language, or none", async () => {
    page({ password: false, company: { name: null } });
    expect(await block()).toBe(
      `HartMesh is our AI assistant for work. Open\n\n${window.location.origin}\n\nand sign in with your company account. Use your work account, not your private one.`,
    );
    cleanup();
    page(COMPANY, true);
    expect(await block()).toBe(
      `HartMesh 是我们工作用的 AI 助手。请打开\n\n${window.location.origin}\n\n然后点击“使用 Example ID 继续”。请使用你的工作账号，不要使用私人账号。`,
    );
  });
  it("shows no message at its address where it is not offered", async () => {
    page({ password: true, company: null });
    await waitFor(() => expect(reads).toBe(1));
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(document.body.textContent).not.toContain("AI assistant");
  });
});

import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";

import { wholeDay } from "@/core/i18n/unbroken";
import {
  type Account,
  carryOut,
  dayText,
  firstName,
  inOrder,
  momentText,
  readAccounts,
} from "@/core/people/accounts";

import {
  account,
  accounts,
  deleted,
  turnedOff,
} from "../../../fixtures/accounts";

describe("the order of the list", () => {
  it("has who still has to sign in first and who is off last, each by name", () => {
    const people = [
      turnedOff({ name: "Abel Moss" }),
      account({ name: "Zoe Hart" }),
      account({ name: null, email: "mill@example.com" }),
      account({ name: "Émile Roy" }),
      account({ name: "Yan Peck", group: "waiting", not_signed_in_yet: true }),
      account({ name: "Finn Dale" }),
    ];
    expect(
      inOrder(people, "en-US").map(({ name, email }) => name ?? email),
    ).toEqual([
      "Yan Peck",
      "Émile Roy",
      "Finn Dale",
      "mill@example.com",
      "Zoe Hart",
      "Abel Moss",
    ]);
  });

  it("puts a group it does not know among the others", () => {
    const people = [
      turnedOff({ name: "Abel Moss" }),
      account({ name: "Zoe Hart", group: "later" as "on" }),
    ];
    expect(inOrder(people, "en-US").map(({ name }) => name)).toEqual([
      "Zoe Hart",
      "Abel Moss",
    ]);
  });
});

it("calls somebody by the first name, or by the address", () => {
  expect(firstName(account({ name: "Blake Rivers" }))).toBe("Blake");
  expect(firstName(account({ name: "王小明" }))).toBe("王小明");
  expect(firstName(account({ name: null, email: "a@example.com" }))).toBe(
    "a@example.com",
  );
});

describe("dates", () => {
  const now = new Date(2026, 11, 22, 9, 40);
  const at = (...parts: [number, number, number, number, number]) =>
    new Date(...parts).toISOString();
  it.each([
    [at(2026, 11, 22, 8, 12), "today at 8:12 AM", "今天 08:12"],
    [at(2026, 11, 21, 17, 40), "yesterday at 5:40 PM", "昨天 17:40"],
    [at(2026, 10, 12, 13, 5), "November 12", wholeDay("11月12日")],
    [at(2025, 10, 12, 13, 5), "November 12, 2025", wholeDay("2025年11月12日")],
  ])("%s", (value, english, chinese) => {
    expect(momentText(value, "en-US", now).replace(/\s/g, " ")).toBe(english);
    expect(momentText(value, "zh-CN", now)).toBe(chinese);
  });
  it("names the day alone where no time belongs, and keeps it on one line", () => {
    expect(dayText(at(2026, 11, 22, 8, 12), "en-US", now)).toBe(
      "December\u00a022",
    );
  });
});

describe("carrying out an act", () => {
  const ID = "blake.rivers";
  const BLAKE = { id: ID, email: "blake.rivers@example.com" };
  let posts: { url: string; body: unknown }[];
  let reads: string[];
  let post: () => Promise<Response>;
  let done: () => boolean | Error;

  beforeEach(() => {
    posts = [];
    reads = [];
    done = () => false;
    rs.useFakeTimers();
    rs.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = input instanceof Request ? input.url : input.toString();
      if (init?.method === "POST") {
        posts.push({ url, body: JSON.parse(init.body as string) });
        return post();
      }
      reads.push(url);
      const answer = done();
      if (answer instanceof Error) return Promise.reject(answer);
      return Promise.resolve(
        Response.json(
          accounts([answer ? turnedOff() : account()], {
            act: { act_id: "act-1", act: null, done: answer, at: null },
          }),
        ),
      );
    });
  });
  afterEach(() => {
    rs.useRealTimers();
    rs.restoreAllMocks();
  });
  const lost = () => Promise.reject(new TypeError("Failed to fetch"));
  const refuse = (status: number, detail: unknown) => () =>
    Promise.resolve(Response.json({ detail }, { status }));
  async function outcome() {
    const result = carryOut(BLAKE, "turn_off", "act-1");
    await rs.advanceTimersByTimeAsync(40_000);
    return result;
  }

  it("sends the act's own id, and takes the person from the answer", async () => {
    post = () =>
      Promise.resolve(
        Response.json({
          act: { act_id: "act-1", done: true },
          person: turnedOff(),
        }),
      );
    expect(await outcome()).toEqual({ kind: "done", person: turnedOff() });
    expect(posts).toEqual([
      {
        url: expect.stringMatching(
          /\/api\/v1\/people\/blake\.rivers\/turn-off$/,
        ),
        body: { act_id: "act-1" },
      },
    ]);
    expect(reads).toEqual([]);
  });

  it.each([
    [409, "last_administrator"],
    [404, "not_found"],
    [503, "busy"],
  ])("takes %s with the code %s as refused", async (status, code) => {
    post = refuse(status, { code, message: "for the log" });
    expect(await outcome()).toEqual({ kind: "refused", code });
    expect(reads).toEqual([]);
  });

  it("finds an act done whose answer was lost", async () => {
    post = lost;
    done = () => reads.length > 1;
    expect(await outcome()).toMatchObject({
      kind: "done",
      accounts: { people: [{ state: "off" }] },
    });
    expect(reads[0]).toMatch(/\/api\/v1\/people\?act_id=act-1$/);
    expect(posts).toHaveLength(1);
  });

  it.each([
    ["no answer", lost],
    ["a status without a code", refuse(503, "Service Unavailable")],
    ["a code it does not know", refuse(500, { code: "odd" })],
    ["a broken answer", () => Promise.resolve(new Response("<html>"))],
  ])("says that nothing was saved after %s, once looked", async (_, answer) => {
    post = answer;
    expect(await outcome()).toEqual({ kind: "unsaved" });
    expect(reads).toHaveLength(3);
  });

  it("claims nothing where the list cannot be read either", async () => {
    post = lost;
    done = () => new TypeError("Failed to fetch");
    expect(await outcome()).toEqual({ kind: "unread" });
  });

  it.each([
    [
      "in the answer",
      () => Promise.resolve(Response.json({ person: account() })),
    ],
    ["in the list", lost],
  ])(
    "does not call it done while the account is still on %s",
    async (_, answer) => {
      post = answer;
      // Done once, and changed again since.
      rs.mocked(globalThis.fetch).mockImplementation((_input, init) =>
        init?.method === "POST"
          ? post()
          : Promise.resolve(
              Response.json(
                accounts([account()], {
                  act: { act_id: "act-1", act: null, done: true, at: null },
                }),
              ),
            ),
      );
      expect(await outcome()).toEqual({ kind: "refused", code: "act_id_used" });
    },
  );

  describe("when it is a deletion or a way back in", () => {
    const answers = (body: unknown, list = accounts([])) => {
      rs.mocked(globalThis.fetch).mockImplementation((_input, init) => {
        if (init?.method !== "POST")
          return Promise.resolve(
            Response.json({
              ...list,
              act: { act_id: "act-1", act: null, done: true, at: null },
            }),
          );
        return body instanceof Error
          ? Promise.reject(body)
          : Promise.resolve(Response.json(body));
      });
    };
    const ends = async (act: "delete" | "let_in") => {
      const result = carryOut(BLAKE, act, "act-1");
      await rs.advanceTimersByTimeAsync(40_000);
      return result;
    };
    const cut = new TypeError("Failed to fetch");
    const notDone = { kind: "refused", code: "act_id_used" };

    it("takes an answer without a person as deleted", async () => {
      answers({ act: { act_id: "act-1", done: true }, person: null });
      expect(await ends("delete")).toEqual({ kind: "done", person: null });
      answers({ act: { act_id: "act-1", done: true }, person: account() });
      expect(await ends("delete")).toEqual(notDone);
    });
    it("asks the list where the answer names no person at all", async () => {
      answers({}, accounts([account()]));
      expect(await ends("delete")).toEqual(notDone);
    });
    it("finds a deletion in the list by the missing id, whoever has the address by now", async () => {
      answers(cut, accounts([account({ id: "new-blake" })]));
      expect(await ends("delete")).toMatchObject({ kind: "done" });
      answers(cut, accounts([turnedOff()]));
      expect(await ends("delete")).toEqual(notDone);
    });
    it("finds a way back in by the act, whoever else has the address", async () => {
      answers({ person: account({ id: "new-blake" }) });
      expect(await ends("let_in")).toMatchObject({ kind: "done" });
      answers(cut, accounts([account({ id: "new-blake" })]));
      expect(await ends("let_in")).toMatchObject({ kind: "done" });
      const other = deleted({ id: "other-blake", email: BLAKE.email });
      answers(cut, accounts([], { deleted: [other] }));
      expect(await ends("let_in")).toMatchObject({ kind: "done" });
      // The very one still stands there.
      answers(cut, accounts([], { deleted: [deleted({ id: BLAKE.id })] }));
      expect(await ends("let_in")).toEqual(notDone);
    });
  });

  it.each([
    ["make_administrator", "make-administrator", true],
    ["no_longer_administrator", "no-longer-administrator", false],
  ] as const)("%s goes by the role alone", async (act, path, isOne) => {
    const one = account({ administrator: { set_by: "here" } });
    const [after, before] = isOne ? [one, account()] : [account(), one];
    const ends = async (body: unknown, people: Account[]) => {
      posts = [];
      rs.mocked(globalThis.fetch).mockImplementation((input, init) => {
        if (init?.method !== "POST")
          return Promise.resolve(
            Response.json(
              accounts(people, {
                act: { act_id: "act-1", act: null, done: true, at: null },
              }),
            ),
          );
        const url = input instanceof Request ? input.url : input.toString();
        posts.push({ url, body: JSON.parse(init.body as string) });
        return body instanceof Error
          ? Promise.reject(body)
          : Promise.resolve(Response.json(body));
      });
      const result = carryOut(BLAKE, act, "act-1", { own_password: "mine" });
      await rs.advanceTimersByTimeAsync(40_000);
      return result;
    };
    const cut = new TypeError("Failed to fetch");
    const notDone = { kind: "refused", code: "act_id_used" };
    expect(await ends({ person: after }, [])).toEqual({
      kind: "done",
      person: after,
    });
    expect(posts).toEqual([
      {
        url: expect.stringMatching(new RegExp(`/people/${ID}/${path}$`)),
        body: { act_id: "act-1", own_password: "mine" },
      },
    ]);
    expect(await ends({ person: before }, [])).toEqual(notDone);
    expect(await ends(cut, [after])).toMatchObject({ kind: "done" });
    expect(await ends(cut, [before])).toEqual(notDone);
    expect(await ends(cut, [])).toEqual(notDone);
  });

  it("comes to an end within 30 seconds where nothing answers at all", async () => {
    rs.spyOn(AbortSignal, "timeout").mockImplementation((ms) => {
      const stop = new AbortController();
      setTimeout(() => stop.abort(new Error("timeout")), ms);
      return stop.signal;
    });
    rs.mocked(globalThis.fetch).mockImplementation(
      (_input, init) =>
        new Promise((_, reject) =>
          init!.signal!.addEventListener("abort", () =>
            reject(new Error("timeout")),
          ),
        ),
    );
    let result: unknown;
    void carryOut(BLAKE, "turn_off", "act-1").then((end) => (result = end));
    await rs.advanceTimersByTimeAsync(19_000);
    expect(result).toBeUndefined();
    await rs.advanceTimersByTimeAsync(11_000);
    expect(result).toEqual({ kind: "unread" });
  });

  it("asks the list while an answer is slow", async () => {
    post = () => new Promise(() => undefined);
    done = () => reads.length > 1;
    const result = carryOut(BLAKE, "turn_off", "act-1");
    await rs.advanceTimersByTimeAsync(9_000);
    expect(reads).toHaveLength(0);
    await rs.advanceTimersByTimeAsync(5_000);
    expect(await result).toMatchObject({ kind: "done" });
  });
});

it("leaves out what it cannot read, and keeps the rest", async () => {
  const at = "someday";
  const fetch = rs.spyOn(globalThis, "fetch").mockImplementation(() =>
    Promise.resolve(
      Response.json({
        ...accounts([]),
        deleted: [null, { ...deleted({ deleted_at: at }), may: undefined }],
        people: [
          null,
          account({
            last_sign_in_at: at,
            last_change: {
              act: "turned_on",
              by: { kind: "you", name: null },
              at,
            },
            came: { how: "here", by: null, at },
          }),
        ],
      }),
    ),
  );
  const read = await readAccounts();
  expect(read.people).toEqual([account()]);
  expect(read.deleted).toEqual([deleted({ deleted_at: null, may: [] })]);
  fetch.mockRestore();
});

it("refuses an answer that is no list of people", async () => {
  const fetch = rs
    .spyOn(globalThis, "fetch")
    .mockImplementation(() => Promise.resolve(Response.json({ people: null })));
  await expect(readAccounts()).rejects.toThrow();
  fetch.mockRestore();
});

it("takes somebody's own address for no name", async () => {
  const same = { name: "Ana@Example.com", email: "ana@example.com" };
  const fetch = rs
    .spyOn(globalThis, "fetch")
    .mockImplementation(() =>
      Promise.resolve(
        Response.json(
          accounts([account(same), account()], { deleted: [deleted(same)] }),
        ),
      ),
    );
  const { people, deleted: gone } = await readAccounts();
  expect(people.map(({ name }) => name)).toEqual([null, "Blake Rivers"]);
  expect(gone[0]!.name).toBeNull();
  fetch.mockRestore();
});

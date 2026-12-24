import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";

import { plain } from "@/core/i18n/unbroken";
import {
  type Account,
  carryOut,
  lastDayText,
  readAccounts,
} from "@/core/people/accounts";
import { addPerson, makeLink } from "@/core/people/links";

import {
  account,
  accounts,
  fromOlderGateway,
  linked,
} from "../../../fixtures/accounts";

const KEY = "synthetic-key-0001";
let posts: { url: string; body: Record<string, unknown> }[];
let post: () => Promise<Response>;
let people: () => Account[] | Error;
let done: boolean;

beforeEach(() => {
  posts = [];
  people = () => [account()];
  done = false;
  rs.useFakeTimers({ now: new Date(2026, 11, 3, 23, 50) });
  rs.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
    const url = input instanceof Request ? input.url : input.toString();
    if (init?.method === "POST") {
      posts.push({
        url,
        body: JSON.parse(init.body as string) as Record<string, unknown>,
      });
      return post();
    }
    const now = people();
    if (now instanceof Error) return Promise.reject(now);
    return Promise.resolve(
      Response.json(
        accounts(now, {
          act: { act_id: "act-1", act: null, done, at: null },
        }),
      ),
    );
  });
});
afterEach(() => {
  rs.useRealTimers();
  rs.restoreAllMocks();
});
const answers =
  (body: unknown, status = 200) =>
  () =>
    Promise.resolve(Response.json(body, { status }));
const refuses = (status: number, code: string) =>
  answers({ detail: { code, message: "x" } }, status);
const lost = () => Promise.reject(new TypeError("Failed to fetch"));
async function after<T>(sent: Promise<T>) {
  await rs.advanceTimersByTimeAsync(40_000);
  return sent;
}

describe("adding a person", () => {
  const add = (name = "") => after(addPerson(" Casey@Example.com ", name));

  it("sends the day it is here, and the name only if there is one", async () => {
    post = answers(
      {
        id: "c1",
        address: "casey@example.com",
        key: KEY,
        last_day: "2026-12-10",
      },
      201,
    );
    expect(await add(" Casey Holm ")).toEqual({
      kind: "made",
      link: {
        kind: "first",
        person: { id: "c1", name: "Casey Holm", email: "casey@example.com" },
        key: KEY,
        lastDay: "2026-12-10",
        another: false,
      },
    });
    await add();
    expect(posts.map(({ body }) => body)).toEqual([
      { email: "Casey@Example.com", name: "Casey Holm", today: "2026-12-03" },
      { email: "Casey@Example.com", name: null, today: "2026-12-03" },
    ]);
    expect(posts[0]!.url).toMatch(/\/api\/v1\/auth\/users$/);
  });
  it.each([
    [400, "email_already_exists"],
    [409, "no_seats_left"],
    [422, "not_an_address"],
    [422, "wrong_date"],
    [422, "not_understood"],
    [403, "not_allowed"],
    [503, "busy"],
  ])("tells the refusal %s %s", async (status, code) => {
    post = refuses(status, code);
    expect(await add()).toEqual({ kind: "refused", code });
  });
  it("looks into the list when no answer came", async () => {
    post = lost;
    expect(await add()).toEqual({ kind: "unsaved" });
    people = () => [account({ email: "casey@example.com" })];
    expect(await add()).toEqual({ kind: "here" });
    people = () => new TypeError("Failed to fetch");
    expect(await add()).toEqual({ kind: "unread" });
    expect(posts).toHaveLength(3);
  });
  it("takes an answer without a link for a lost one", async () => {
    post = answers({ id: "c1", address: "casey@example.com" }, 201);
    people = () => [account({ email: "casey@example.com" })];
    expect(await add()).toEqual({ kind: "here" });
  });
});

describe("making a new link", () => {
  const BLAKE = account();
  const make = (password?: string) => after(makeLink(BLAKE, "act-1", password));

  it("sends one's own password only if it was asked for", async () => {
    post = answers({
      key: KEY,
      last_day: "2026-12-10",
      instead_of_another: true,
    });
    expect(await make()).toEqual({
      kind: "made",
      link: {
        kind: "new",
        person: {
          id: "blake.rivers",
          name: "Blake Rivers",
          email: "blake.rivers@example.com",
        },
        key: KEY,
        lastDay: "2026-12-10",
        another: true,
      },
    });
    await make("mine");
    expect(posts.map(({ body }) => body)).toEqual([
      { act_id: "act-1", today: "2026-12-03" },
      { act_id: "act-1", today: "2026-12-03", own_password: "mine" },
    ]);
    expect(posts[0]!.url).toMatch(
      /\/api\/v1\/people\/blake\.rivers\/new-link$/,
    );
  });
  it.each([
    [403, "own_password_required"],
    [403, "own_password_wrong"],
    [403, "sign_on_required"],
    [409, "turned_off"],
    [409, "company_account"],
    [429, "too_many_tries"],
  ])("tells the refusal %s %s", async (status, code) => {
    post = refuses(status, code);
    expect(await make()).toEqual({ kind: "refused", code });
  });
  it("says of a lost answer whether a link was made", async () => {
    post = lost;
    expect(await make()).toEqual({ kind: "unsaved" });
    done = true;
    expect(await make()).toEqual({ kind: "unseen" });
    people = () => new TypeError("Failed to fetch");
    expect(await make()).toEqual({ kind: "unread" });
  });
});

describe("changing a name", () => {
  const rename = (name: string | null) =>
    after(carryOut(account(), "rename", "act-1", { name }));

  it("sends the name, and takes the person from the answer", async () => {
    const person = account({ name: "Blake Moor" });
    post = answers({ act: { act_id: "act-1", done: true }, person });
    expect(await rename("Blake Moor")).toEqual({ kind: "done", person });
    await rename(null);
    expect(posts.map(({ body }) => body)).toEqual([
      { act_id: "act-1", name: "Blake Moor" },
      { act_id: "act-1", name: null },
    ]);
    expect(posts[0]!.url).toMatch(/\/api\/v1\/people\/blake\.rivers\/name$/);
  });
  it("finds it done in the list", async () => {
    post = lost;
    done = true;
    expect(await rename("Blake Moor")).toMatchObject({ kind: "done" });
  });
});

describe("what the list says about links", () => {
  it("knows an older server by the missing field", async () => {
    expect((await readAccounts()).links).toBe(true);
    people = () => [fromOlderGateway(account())];
    const now = await readAccounts();
    expect(now.links).toBe(false);
    expect(now.people[0]).toMatchObject({ link: null, own_password: false });
  });
  it("leaves out a day and a time it cannot read", async () => {
    people = () => [linked({ last_day: "soon", at: "never" })];
    expect((await readAccounts()).people[0]!.link).toMatchObject({
      last_day: null,
      at: null,
    });
  });
  it("names the last day as it is written, wherever that is read", () => {
    const now = new Date(2026, 11, 3);
    const day = (locale: string) =>
      plain(lastDayText("2026-12-10", locale, now));
    expect(day("en-US")).toBe("December 10");
    expect(day("zh-CN")).toBe("12月10日");
  });
});

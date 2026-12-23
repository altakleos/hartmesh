import { awaitAbortable } from "@/core/api/abort";
import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

/** Who did something: the reader, another administrator, or the provider. */
export interface Who {
  kind: "you" | "person" | "provider" | "gone";
  name: string | null;
}

export type AccountAct = "turn_off" | "turn_on" | "delete";

/**
 * One row of the list. The Gateway decides what an administrator may do with
 * it and gives the reason; null means that it has no answer.
 */
export interface Account {
  id: string;
  name: string | null;
  email: string;
  you: boolean;
  sign_in: "password" | "company";
  state: "on" | "off" | "cannot_sign_in";
  /** True only if there is no doubt. */
  not_signed_in_yet: boolean;
  group: "waiting" | "on" | "off";
  last_sign_in_at: string | null;
  long_silent: boolean;
  administrator: { set_by: "provider" | null } | null;
  last_change: { act: "turned_off" | "turned_on"; by: Who; at: string } | null;
  came: {
    how: "added" | "first_sign_in" | "let_in" | "here";
    by: Who | null;
    at: string;
  } | null;
  synths: { shared: number; private: number; need_owner: number } | null;
  /** What turning off has to stop, until that has ended. */
  work: {
    state: "stopping" | "unconfirmed";
    can_retry: boolean;
    repeated: boolean;
  } | null;
  may: AccountAct[];
  why_not: {
    turn_off?: "self" | "self_only_administrator" | "last_administrator";
  };
  delete_loses: "nothing" | "everything" | null;
}

/** Seats and people come from one read, so that they agree. */
export interface Accounts {
  seats: {
    in_use: number;
    allowed: number;
    state: "free" | "full" | "over";
  } | null;
  /** How new people get an account. */
  begin: { password: boolean; company: { name: string | null } | null };
  people: Account[];
  deleted: unknown[];
  act: {
    act_id: string;
    act: string | null;
    done: boolean;
    at: string | null;
  } | null;
}

const REFUSALS = [
  "self",
  "last_administrator",
  "cannot_sign_in",
  "not_off",
  "act_id_used",
  "not_found",
  "not_allowed",
  "busy",
] as const;
export type AccountRefusal = (typeof REFUSALS)[number];

/** The Gateway said no, and changed nothing. */
export class AccountRefused extends Error {
  constructor(public code: AccountRefusal) {
    super(`Refused: ${code}`);
    this.name = "AccountRefused";
  }
}

/** What came for one person, without what this page cannot read. */
function readable(row: Account | null | undefined): Account | null {
  if (typeof row?.id !== "string" || typeof row.email !== "string") return null;
  const dated = <T extends { at: string }>(fact: T | null) =>
    fact && !Number.isNaN(Date.parse(fact.at)) ? fact : null;
  const signIn = row.last_sign_in_at;
  // Of a state it does not know, only who it is.
  const known = ["on", "off", "cannot_sign_in"].includes(row.state);
  return {
    ...row,
    last_sign_in_at: signIn && dated({ at: signIn }) && signIn,
    last_change: dated(row.last_change),
    came: dated(row.came),
    ...(!known && {
      you: false,
      not_signed_in_yet: false,
      last_sign_in_at: null,
      administrator: null,
      last_change: null,
      came: null,
      synths: null,
      work: null,
      may: [],
      why_not: {},
    }),
  };
}

async function call(path: string, init?: RequestInit): Promise<unknown> {
  const signal = AbortSignal.any([
    AbortSignal.timeout(20_000),
    ...(init?.signal ? [init.signal] : []),
  ]);
  const response = await fetch(`${getBackendBaseURL()}/api/v1/people${path}`, {
    cache: "no-store",
    ...init,
    signal,
  });
  const body = (await awaitAbortable(response.json(), signal).catch(
    (error: unknown) => {
      if (signal.aborted) throw error;
      return null;
    },
  )) as { detail?: { code?: unknown } } | null;
  if (response.ok) return body;
  const code = REFUSALS.find((known) => known === body?.detail?.code);
  // Any other answer does not say whether something was changed.
  throw code
    ? new AccountRefused(code)
    : new Error(`People: status ${response.status}`);
}

/** With an act's id, the answer also says whether that act was done. */
export async function readAccounts(actId?: string, signal?: AbortSignal) {
  const body = (await call(actId ? `?act_id=${actId}` : "", {
    signal,
  })) as Accounts | null;
  if (!Array.isArray(body?.people)) throw new Error("People: broken answer");
  return {
    ...body,
    people: body.people.map(readable).filter((person) => person !== null),
  };
}

export type Outcome =
  | { kind: "done"; person?: Account; accounts?: Accounts }
  | { kind: "refused"; code: AccountRefusal }
  /** The list says that it was not done. */
  | { kind: "unsaved" }
  /** Neither the act nor the list was answered, so nobody can say. */
  | { kind: "unread" };

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Sends one act and learns its outcome. A lost answer proves nothing, so the
 * list decides. It gets several looks, because a slow request may arrive after
 * the first.
 */
export async function carryOut(
  id: string,
  act: Exclude<AccountAct, "delete">,
  actId: string,
): Promise<Outcome> {
  const look = (signal?: AbortSignal) =>
    readAccounts(actId, signal).catch(() => null);
  // An act that was done can have been undone since. Only the state that was
  // asked for is a success; otherwise the next press is a new act.
  const ended = (person?: Account | null, accounts?: Accounts): Outcome =>
    person?.state === (act === "turn_off" ? "off" : "on")
      ? { kind: "done", ...(accounts ? { accounts } : { person }) }
      : { kind: "refused", code: "act_id_used" };
  const doneIn = (accounts: Accounts | null) =>
    accounts?.act?.done
      ? ended(
          accounts.people.find((person) => person.id === id),
          accounts,
        )
      : null;
  let open = true;
  const sent = call(
    `/${encodeURIComponent(id)}/${act === "turn_off" ? "turn-off" : "turn-on"}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ act_id: actId }),
    },
  )
    .then(
      (body): Outcome | null => {
        const person = readable((body as { person?: Account } | null)?.person);
        return person && ended(person);
      },
      (error: unknown): Outcome | null =>
        error instanceof AccountRefused
          ? { kind: "refused", code: error.code }
          : null,
    )
    .finally(() => (open = false));
  const asked = (async () => {
    await wait(10_000);
    while (open) {
      const found = doneIn(await look());
      if (found) return found;
      await wait(3_000);
    }
    return sent;
  })();
  const answer = await Promise.race([sent, asked]);
  if (answer) return answer;
  let read = false;
  // Nobody waits longer than this for a connection that hangs.
  const limit = AbortSignal.timeout(8_000);
  for (const pause of [0, 2_000, 3_000]) {
    if (limit.aborted) break;
    await wait(pause);
    const accounts = await look(limit);
    const found = doneIn(accounts);
    if (found) return found;
    read = accounts !== null;
  }
  return { kind: read ? "unsaved" : "unread" };
}

export const fullName = (person: Account) => person.name ?? person.email;

export const firstName = (person: Account) =>
  person.name?.trim().split(/\s+/)[0] ?? person.email;

const PLACES: Record<string, number> = { waiting: 0, on: 1, off: 2 };

/** Who still has to sign in, then everybody, then who is off, each by name. */
export function inOrder(people: Account[], locale: string) {
  const names = new Intl.Collator(locale);
  const place = ({ group }: Account) => PLACES[group] ?? 1;
  return [...people].sort(
    (a, b) => place(a) - place(b) || names.compare(fullName(a), fullName(b)),
  );
}

/** The day, with the year only where it could be misread. */
export function dayText(value: string, locale: string, now = new Date()) {
  const day = new Date(value);
  const far = Math.abs(now.getTime() - day.getTime()) > 200 * 86_400_000;
  return new Intl.DateTimeFormat(locale, {
    month: "long",
    day: "numeric",
    ...(far && { year: "numeric" }),
  }).format(day);
}

/** The same with the time for today and yesterday. */
export function momentText(value: string, locale: string, now = new Date()) {
  const day = new Date(value);
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  const zh = locale === "zh-CN";
  const near =
    day.toDateString() === now.toDateString()
      ? zh
        ? "今天"
        : "today at"
      : day.toDateString() === yesterday.toDateString()
        ? zh
          ? "昨天"
          : "yesterday at"
        : null;
  if (!near) return dayText(value, locale, now);
  const time = new Intl.DateTimeFormat(locale, {
    hour: zh ? "2-digit" : "numeric",
    minute: "2-digit",
  }).format(day);
  return `${near} ${time}`;
}

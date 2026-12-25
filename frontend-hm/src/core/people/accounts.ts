import { awaitAbortable } from "@/core/api/abort";
import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";
import { wholeDay } from "@/core/i18n/unbroken";

/** Who did something: the reader, another administrator, or the provider. */
export interface Who {
  kind: "you" | "person" | "provider" | "gone";
  name: string | null;
}

/** Whether somebody is an administrator. */
export const ROLE_ACTS = [
  "make_administrator",
  "no_longer_administrator",
] as const;
export type RoleAct = (typeof ROLE_ACTS)[number];

export type AccountAct = "turn_off" | "turn_on" | "delete" | "rename" | RoleAct;

/** The last link made for somebody to choose a password with, until it is used. */
export interface AccountLink {
  /** Whether it was made with the account. */
  kind: "first" | "new";
  state: "open" | "over";
  /** A plain day, as 2026-01-31. None if the link ended before it. */
  last_day: string | null;
  by: Who | null;
  at: string | null;
}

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
  administrator: {
    /** Null of an older Gateway, which knows only of the provider's list. */
    set_by: "provider" | "claim" | "here" | "start" | null;
    by?: Who | null;
    at?: string | null;
  } | null;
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
  /** Whoever has one has no password. */
  link: AccountLink | null;
  /** A new link is made only with the reader's own password. */
  own_password: boolean;
  /**
   * The same before the role is changed. Missing while the Gateway lets nobody
   * here do that.
   */
  own_password_for_role?: boolean;
  may: (
    | "turn_off"
    | "turn_on"
    | "delete"
    | "new_link"
    | "change_name"
    | RoleAct
  )[];
  why_not: {
    turn_off?: "self" | "self_only_administrator" | "last_administrator";
    make_administrator?:
      | "claim_decides"
      | "turned_off"
      | "role_limit"
      | "cannot_sign_in"
      | "not_signed_in_yet";
    no_longer_administrator?:
      | "claim_decides"
      | "cannot_sign_in"
      | "set_by_provider"
      | "last_administrator";
  };
  delete_loses: "nothing" | "everything" | null;
}

/** Somebody deleted, whose company account stays shut out until let in again. */
export interface Deleted {
  /** Of the account that is gone. Whoever is let in gets a new one. */
  id: string;
  name: string | null;
  email: string;
  deleted_at: string | null;
  may: "let_in"[];
  why_not: { let_in?: "no_seat" | "address_taken" };
}

/** What can be done to somebody, whether their account is there or gone. */
export type Act = AccountAct | "let_in";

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
  deleted: Deleted[];
  /** Whether the Gateway makes links. An older one gives one-time passwords. */
  links?: boolean;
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
  "has_data",
  "no_seat",
  "address_taken",
  "act_id_used",
  "email_already_exists",
  "no_seats_left",
  "not_an_address",
  "wrong_date",
  "own_password_required",
  "own_password_wrong",
  "too_many_tries",
  "turned_off",
  "company_account",
  "sign_on_required",
  "not_signed_in_yet",
  "role_limit",
  "claim_decides",
  "set_by_provider",
  "not_understood",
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

/** A plain day. Which one it is does not depend on where it is read. */
export const DAY = /^\d{4}-\d\d-\d\d$/;

/** An address in the place of a name would be read twice, and greeted. */
const nameOf = ({ name, email }: Pick<Account, "name" | "email">) =>
  name?.trim().toLowerCase() === email.toLowerCase() ? null : name;

/** What came for one person, without what this page cannot read. */
function readable(row: Account | null | undefined): Account | null {
  if (typeof row?.id !== "string" || typeof row.email !== "string") return null;
  const dated = <T extends { at: string }>(fact: T | null) =>
    fact && !Number.isNaN(Date.parse(fact.at)) ? fact : null;
  const signIn = row.last_sign_in_at;
  // Of a state it does not know, only who it is.
  const known = ["on", "off", "cannot_sign_in"].includes(row.state);
  const link = row.link ?? null;
  const role = row.administrator ?? null;
  return {
    ...row,
    name: nameOf(row),
    link: link && {
      ...link,
      last_day: DAY.test(link.last_day ?? "") ? link.last_day : null,
      at: Number.isNaN(Date.parse(link.at ?? "")) ? null : link.at,
    },
    own_password: row.own_password ?? false,
    administrator:
      role?.at && Number.isNaN(Date.parse(role.at))
        ? { ...role, at: null }
        : role,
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
      link: null,
      may: [],
      why_not: {},
    }),
  };
}

function readableDeleted(row: Deleted | null | undefined): Deleted | null {
  if (typeof row?.id !== "string" || typeof row.email !== "string") return null;
  const dated = !Number.isNaN(Date.parse(row.deleted_at ?? ""));
  return {
    ...row,
    name: nameOf(row),
    deleted_at: dated ? row.deleted_at : null,
    may: row.may ?? [],
    why_not: row.why_not ?? {},
  };
}

export async function request(
  path: string,
  init?: RequestInit,
): Promise<unknown> {
  const signal = AbortSignal.any([
    AbortSignal.timeout(20_000),
    ...(init?.signal ? [init.signal] : []),
  ]);
  const response = await fetch(getBackendBaseURL() + path, {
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

const call = (path: string, init?: RequestInit) =>
  request(`/api/v1/people${path}`, init);

/** With an act's id, the answer also says whether that act was done. */
export async function readAccounts(actId?: string, signal?: AbortSignal) {
  const body = (await call(actId ? `?act_id=${actId}` : "", {
    signal,
  })) as Accounts | null;
  if (!Array.isArray(body?.people)) throw new Error("People: broken answer");
  return {
    ...body,
    links: body.people.some((person) => person?.link !== undefined),
    people: body.people.map(readable).filter((person) => person !== null),
    deleted: (body.deleted ?? [])
      .map(readableDeleted)
      .filter((row) => row !== null),
  };
}

export type Outcome =
  /** Null stands for an account that is gone. */
  | {
      kind: "done";
      person?: Account | null;
      accounts?: Accounts;
      /** One's own name as it is now. */
      name?: string | null;
    }
  | { kind: "refused"; code: AccountRefusal }
  /** The list says that it was not done. */
  | { kind: "unsaved" }
  /** Neither the act nor the list was answered, so nobody can say. */
  | { kind: "unread" };

const PATHS: Record<Act, string> = {
  turn_off: "turn-off",
  turn_on: "turn-on",
  delete: "delete",
  let_in: "let-in",
  rename: "name",
  make_administrator: "make-administrator",
  no_longer_administrator: "no-longer-administrator",
};

/** What an act takes along: the new name, or the proof of who asks. */
export type Change = { name: string | null } | { own_password: string };

export const wait = (ms: number) =>
  new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Learns the outcome of what is being sent. A lost answer proves nothing, so
 * `look` decides: the outcome once it is done, null while it is not, undefined
 * where nobody answered. It gets several looks, because a slow request may
 * arrive after the first.
 */
async function learn(
  sending: Promise<Outcome | null>,
  look: (signal?: AbortSignal) => Promise<Outcome | null | undefined>,
): Promise<Outcome> {
  let open = true;
  const sent = sending.finally(() => (open = false));
  const asked = (async () => {
    await wait(10_000);
    while (open) {
      const found = await look();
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
    const found = await look(limit);
    if (found) return found;
    read = found === null;
  }
  return { kind: read ? "unsaved" : "unread" };
}

const refusal = (error: unknown): Outcome | null =>
  error instanceof AccountRefused
    ? { kind: "refused", code: error.code }
    : null;

const OWN_NAME = "/api/v1/auth/name";

/** One's own name, with one press's id, as ``carryOut`` sends an act. */
export function saveOwnName(
  name: string | null,
  actId: string,
): Promise<Outcome> {
  const stored = (body: unknown): Outcome | null => {
    const now = (body as { name?: unknown } | null)?.name;
    return now === null || typeof now === "string"
      ? { kind: "done", name: now }
      : null;
  };
  return learn(
    request(OWN_NAME, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ act_id: actId, name }),
    }).then(stored, refusal),
    (signal) =>
      request(`${OWN_NAME}?act_id=${actId}`, { signal }).then(
        (body) =>
          (body as { done?: unknown } | null)?.done === true
            ? stored(body)
            : null,
        () => undefined,
      ),
  );
}

/** Sends one act and learns its outcome from the list. */
export async function carryOut(
  { id }: Pick<Account, "id">,
  act: Act,
  actId: string,
  change?: Change,
): Promise<Outcome> {
  // An act that was done can have been undone since. Only the state that was
  // asked for is a success; otherwise the next press is a new act.
  const ended = (asked: boolean, now: Omit<Outcome, "kind">): Outcome =>
    asked ? { kind: "done", ...now } : { kind: "refused", code: "act_id_used" };
  const wanted = act === "delete" ? null : act === "turn_off" ? "off" : "on";
  // The Gateway cleans a name, so the list cannot be compared with it.
  const holds = (person?: Account | null) =>
    act === "rename"
      ? !!person
      : act === "make_administrator" || act === "no_longer_administrator"
        ? !!person && !!person.administrator === (act === "make_administrator")
        : (person?.state ?? null) === wanted;
  const doneIn = (accounts: Accounts | null) => {
    if (!accounts?.act?.done) return null;
    return ended(
      act === "let_in"
        ? // Others who were deleted can have had the same address.
          !accounts.deleted.some((row) => row.id === id)
        : holds(accounts.people.find((row) => row.id === id)),
      { accounts },
    );
  };
  return learn(
    call(`/${encodeURIComponent(id)}/${PATHS[act]}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ act_id: actId, ...change }),
    }).then((body) => {
      const answer = (body as { person?: Account | null } | null)?.person;
      const person = readable(answer);
      // An answer that names nobody has to say so.
      return person || (act === "delete" && answer === null)
        ? ended(holds(person), { person })
        : null;
    }, refusal),
    async (signal) => {
      const accounts = await readAccounts(actId, signal).catch(() => null);
      return accounts ? doneIn(accounts) : undefined;
    },
  );
}

type Named = Pick<Account, "name" | "email">;

export const fullName = (person: Named) => person.name ?? person.email;

export const firstName = (person: Named) =>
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
  return wholeDay(
    new Intl.DateTimeFormat(locale, {
      month: "long",
      day: "numeric",
      ...(far && { year: "numeric" }),
    }).format(day),
  );
}

/** A plain day: midday here, so that no time zone moves it. */
export const lastDayText = (day: string, locale: string, now?: Date) =>
  dayText(`${day}T12:00`, locale, now);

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

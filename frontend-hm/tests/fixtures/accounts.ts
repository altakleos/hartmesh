import type { Account, Accounts, Deleted } from "@/core/people/accounts";

/** Somebody who is on and signs in with a password. */
export function account(changes: Partial<Account> = {}): Account {
  const name = changes.name === undefined ? "Blake Rivers" : changes.name;
  const word = (name ?? "someone").toLowerCase().replaceAll(" ", ".");
  return {
    id: word,
    name,
    email: `${word}@example.com`,
    you: false,
    sign_in: "password",
    state: "on",
    not_signed_in_yet: false,
    group: "on",
    last_sign_in_at: null,
    long_silent: false,
    administrator: null,
    last_change: null,
    came: null,
    synths: null,
    work: null,
    link: null,
    own_password: false,
    may: ["turn_off"],
    why_not: {},
    delete_loses: null,
    ...changes,
  };
}

/** The administrator who looks at the page. */
export const reader = (changes: Partial<Account> = {}) =>
  account({
    name: "Iris Vale",
    you: true,
    administrator: { set_by: null },
    may: [],
    why_not: { turn_off: "self_only_administrator" },
    ...changes,
  });

export const turnedOff = (changes: Partial<Account> = {}) =>
  account({
    state: "off",
    group: "off",
    may: ["turn_on", "delete"],
    delete_loses: "everything",
    last_change: {
      act: "turned_off",
      by: { kind: "you", name: null },
      at: "2026-12-15T10:00:00Z",
    },
    ...changes,
  });

/** Somebody with a link that was not used, and so without a password. */
export const linked = (
  link: Partial<NonNullable<Account["link"]>> = {},
  changes: Partial<Account> = {},
) =>
  account({
    group: "waiting",
    may: ["turn_off", "new_link", "change_name"],
    link: {
      kind: "new",
      state: "open",
      last_day: "2026-12-29",
      by: { kind: "you", name: null },
      at: "2026-12-22T10:00:00Z",
      ...link,
    },
    ...changes,
  });

/** The same from a Gateway that knows no links yet. */
export function fromOlderGateway(person: Account): Account {
  const older: Partial<Account> = { ...person };
  delete older.link;
  delete older.own_password;
  return older as Account;
}

/** The same from a Gateway that has the acts for the role. */
export const withRoles = (person: Account): Account => ({
  own_password_for_role: false,
  ...person,
});

/** Where somebody's role comes from. Only an act has somebody who did it. */
export const administrator = (
  set_by: "here" | "start" | "provider" | "claim",
  changes: Partial<NonNullable<Account["administrator"]>> = {},
): NonNullable<Account["administrator"]> => ({
  set_by,
  by: set_by === "here" ? { kind: "you", name: null } : null,
  at: set_by === "here" ? "2026-12-20T10:00:00Z" : null,
  ...changes,
});

/** Somebody whose company account is shut out since the deletion. */
export function deleted(changes: Partial<Deleted> = {}): Deleted {
  return {
    id: "old-blake",
    name: "Blake Rivers",
    email: "blake.rivers@example.com",
    deleted_at: "2026-12-15T10:00:00Z",
    may: ["let_in"],
    why_not: {},
    ...changes,
  };
}

export function accounts(
  people: Account[],
  changes: Partial<Accounts> = {},
): Accounts {
  return {
    seats: { in_use: people.length, allowed: 200, state: "free" },
    begin: { password: true, company: null },
    people,
    deleted: [],
    act: null,
    ...changes,
  };
}

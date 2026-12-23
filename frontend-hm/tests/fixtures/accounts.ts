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

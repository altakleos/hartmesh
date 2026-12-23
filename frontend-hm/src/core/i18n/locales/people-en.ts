const s = (n: number) => (n === 1 ? "" : "s");

/** Who has a single seat reads no plural. */
const all = (m: number, verb: string) =>
  m === 1 ? `The only seat is ${verb}` : `All ${m} seats are ${verb}`;

export const peopleEn = {
  seats: (n: number, m: number) => `${n} of ${m} seat${s(m)} in use`,
  people: (n: number) => (n === 1 ? "1 person" : `${n} people`),
  company:
    "People get an account when they first sign in with their company account. They appear here after that.",
  full: (m: number, provider: string) =>
    `${all(m, "in use")}. Ask ${provider} for more seats, or delete the account of somebody who has left.`,
  fullCompany: (m: number, provider: string) =>
    `${all(m, "in use")}, so nobody new can sign in. Ask ${provider} for more seats, or delete the account of somebody who has left.`,
  /** Two accounts and more, where there is a single seat. */
  overOne: (n: number) =>
    `${n} accounts, 1 seat. Each account takes one seat, and the accounts beyond it work without files.`,
  find: "Find a person",
  nobody: "No one by that name or address.",
  alone: "Only you so far.",
  failed: "The people could not be loaded.",
  stillFailed: "The people could still not be loaded.",
  retry: "Try again",
  administrator: "Administrator",
  details: "Details",
  detailsOf: (full: string) => `Details: ${full}`,
  done: "Done",
  row: {
    waiting: "Not signed in yet",
    you: "You",
    silent: (date: string) => `Last signed in ${date}`,
    off: "Turned off",
    stopping: "Turned off · stopping the work",
    unconfirmed: "Turned off · some work may still be running",
    barred: "Can't sign in",
  },
  who: { you: "you", gone: "an administrator" },
  facts: {
    waiting: "Not signed in yet.",
    barred: "Can't sign in.",
    lastSignIn: (when: string) => `Last signed in ${when}.`,
    synths: (shared: number, own: number) =>
      shared && own
        ? `Owns ${shared} shared synth${s(shared)} and ${own} private one${s(own)}.`
        : shared
          ? `Owns ${shared} shared synth${s(shared)}.`
          : `Owns ${own} private synth${s(own)}.`,
    firstSignIn: (date: string) => `First signed in ${date}.`,
    added: (who: string, date: string) => `Added by ${who}, ${date}.`,
    here: (date: string) => `Here since ${date}.`,
    letIn: (who: string, date: string) => `Let in again by ${who}, ${date}.`,
    turnedOff: (who: string, date: string) => `Turned off by ${who}, ${date}.`,
    turnedOn: (who: string, date: string) =>
      `Turned on again by ${who}, ${date}.`,
    kept: "Everything is kept, and the seat stays taken.",
    stillFull: (m: number) => `${all(m, "still in use")}.`,
    byProvider: (provider: string) =>
      `Administrator, set by ${provider}. Only ${provider} can change that.`,
  },
  work: {
    stopping: (name: string) => `Stopping ${name}'s work…`,
    canClose: (name: string) =>
      `${name} can't sign in any more. You can close this.`,
    unconfirmed: "Some work may still be running.",
    didNotStop: (name: string) =>
      `${name} can't sign in any more, but something ${name} had started did not stop.`,
    again: "It did not stop. Try again in a few minutes.",
  },
  owners: {
    needed: (n: number) =>
      n === 1
        ? "1 shared synth needs a new owner."
        : `${n} shared synths need a new owner.`,
    keepWorking: (n: number): string =>
      n === 1
        ? "It keeps working for the people it is shared with."
        : "They keep working for the people they are shared with.",
    choose: "Choose",
  },
  self: {
    only: "You can't turn off your own account.",
    others: "You can't turn off your own account. Another administrator can.",
    account: "Your account",
  },
  off: {
    button: "Turn off account",
    title: (full: string) => `Turn off the account of ${full}?`,
    signedOut: (name: string) =>
      `${name} is signed out and can't sign in. Work running for ${name} stops.`,
    kept: "Everything is kept, and the seat stays taken. You can turn it on again at any time.",
    synths: (name: string, n: number) =>
      n === 1
        ? `${name} owns 1 shared synth. It needs a new owner afterwards.`
        : `${name} owns ${n} shared synths. They need a new owner afterwards.`,
    closeAt: (name: string, signIn: string) =>
      `If ${name} has left, close their account at ${signIn} too.`,
    closeCompany: (name: string) =>
      `If ${name} has left, close their company account too.`,
    confirm: "Turn off",
  },
  on: "Turn on again",
  refused: {
    off: "The account could not be turned off. Try again.",
    on: "The account could not be turned on. Try again.",
    unsaved: "It was not saved. Check your connection and try again.",
    lastAdministrator: (full: string) =>
      `${full} is the only administrator, so this account can't be turned off.`,
  },
};

export type PeopleCopy = typeof peopleEn;

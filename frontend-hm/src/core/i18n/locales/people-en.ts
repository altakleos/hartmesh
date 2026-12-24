const s = (n: number) => (n === 1 ? "" : "s");

/** Who has a single seat reads no plural. */
const all = (m: number, verb: string) =>
  m === 1 ? `The only seat is ${verb}` : `All ${m} seats are ${verb}`;

/** Seats are spoken of only where they are counted. */
const staysTaken = (seats: boolean) =>
  seats ? ", and the seat stays taken" : "";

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
    linkOpen: "New link not used yet",
    linkOver: "Link has expired",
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
    firstOpen: (date: string) =>
      `Not signed in yet. The link works until ${date}.`,
    firstOver: (date: string) =>
      `Not signed in yet. The link ran out on ${date}.`,
    newOpen: (date: string) =>
      `The new link is not used yet. It works until ${date}.`,
    newOver: (date: string) =>
      `The new link ran out on ${date}. The old password no longer works.`,
    /** It ended before its day. */
    linkOver: "The link no longer works. Make a new one.",
    linkBy: (who: string, date: string) => `New link made by ${who}, ${date}.`,
    barred: (seats: boolean) =>
      `Can't sign in. People here use their company account now, and this account has only a password.${seats ? " It still takes a seat." : ""}`,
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
    kept: (seats: boolean) => `Everything is kept${staysTaken(seats)}.`,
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
    kept: (seats: boolean) =>
      `Everything is kept${staysTaken(seats)}. You can turn it on again at any time.${seats ? " To free the seat, delete the account afterwards." : ""}`,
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
  add: {
    title: "Add a person",
    email: "Their email address",
    nameHint:
      "Optional. It tells people apart in the list, and you can correct it later.",
    confirm: "Add person",
    pending: "Adding…",
    empty: "Type their email address.",
    noAddress: "This is not an email address.",
    here: (address: string) => `${address} is here already.`,
    off: (full: string | null) =>
      `${full ? `${full} is turned off.` : "The account is turned off."} Turn the account on again instead.`,
  },
  name: {
    label: "Name",
    change: "Change name",
    add: "Add a name",
    hint: "Everybody here can see this name.",
    confirm: "Save",
  },
  link: {
    button: "New link",
    spoken: (full: string) => `New link for ${full}`,
    title: (full: string) => `Make a new link for ${full}?`,
    explains: (name: string) =>
      `${name}'s present password stops working at once, and ${name} is signed out everywhere. You then send ${name} the new link.`,
    confirm: "Make new link",
    administrator: (name: string) =>
      `${name} is an administrator, so this asks for your own password.`,
    ownPassword: "Your own password",
  },
  delete: {
    button: "Delete account",
    title: (full: string) => `Delete the account of ${full}?`,
    goes: (name: string, seats: boolean) =>
      `This ${seats ? "frees the seat and " : ""}deletes ${name}'s files, chats, private synths and connections. `,
    forGood: "It can't be undone.",
    stays: (name: string) =>
      `Shared synths, conversations other people are still in, and files ${name} shared with everyone, stay.`,
    confirm: "Delete account and files",
    unused: (name: string) => `${name} never signed in, so nothing is lost.`,
    linkStops: (name: string) => ` A link made for ${name} stops working.`,
    unusedCompany: (name: string) =>
      `${name} has not signed in yet, so nothing is lost. After that, ${name} can't sign in.`,
    done: (full: string, free: boolean) =>
      `The account and files of ${full} are deleted.${free ? " The seat is free." : ""}`,
    doneUnused: (full: string) => `The account of ${full} is deleted.`,
  },
  role: {
    make: "Make administrator",
    back: "No longer an administrator",
    makeTitle: (full: string) => `Make ${full} an administrator?`,
    can: (passwords: boolean) =>
      `Administrators add people, ${passwords ? "make new links, " : ""}turn accounts off and delete them, and change the company's settings.`,
    cannot:
      "From their own account, they can't open anybody's private synths, or chats and files that were not shared.",
    backTitle: (full: string) => `${full}: no longer an administrator?`,
    keeps: (name: string) =>
      `${name} keeps everything of their own, and can no longer manage people or the company's settings.`,
    madeBy: (who: string, date: string | null) =>
      `Administrator, made by ${who}${date ? `, ${date}` : ""}.`,
    start: "Administrator since the start.",
    /** Before the next one, of somebody who is an administrator. */
    is: "Administrator. ",
    claim: (provider: string) => `${provider} decides who is an administrator.`,
    limit: (provider: string, name: string) =>
      `${provider} has set that ${name} can't be an administrator.`,
    /** Whoever has a password can lose it. */
    only: (provider: string | null) =>
      `You are the only administrator. ${
        provider
          ? `If you lose your password, only ${provider} can help you back in. `
          : ""
      }Make one more person an administrator.`,
    last: (full: string) =>
      `${full} is the only administrator. Make somebody else an administrator first.`,
    failed: "It could not be changed. Try again.",
  },
  deleted: {
    group: (n: number) => `Deleted (${n})`,
    on: (date: string) => `Deleted ${date}`,
  },
  letIn: {
    button: "Let in again",
    spoken: (full: string) => `Let ${full} in again`,
    title: (full: string) => `Let ${full} in again?`,
    explains: (name: string, seats: boolean) =>
      `${name} can then sign in with the company account, and starts with an empty account.${seats ? " It takes one seat." : ""}`,
    done: (full: string) => `${full} can sign in again.`,
    taken: (address: string) => `${address} belongs to another account now.`,
  },
  close: "Close",
  message: {
    explains: (product: string) =>
      `Send this to a new person yourself, for example in a chat. ${product} sends no email.`,
    /** Without the button's name there is more than one way in, or none known. */
    text: (product: string, address: string, button: string | null) =>
      `${product} is our AI assistant for work. Open\n\n${address}\n\nand ${
        button ? `press “${button}”` : "sign in with your company account"
      }. Use your work account, not your private one.`,
    titleFor: (name: string) => `Message for ${name}`,
    explainsFor: (name: string, product: string) =>
      `Send this to ${name} yourself, for example in a chat or by text message. ${product} sends no email.`,
    /** It carries a link. Nobody is greeted by an address. */
    withLink: (of: {
      kind: "first" | "new";
      name: string | null;
      product: string;
      link: string;
      date: string;
      address: string;
      email: string;
    }) =>
      `Hi${of.name ? ` ${of.name}` : ""}, ${
        of.kind === "first"
          ? `${of.product} is our AI assistant for work. Choose your password here:`
          : `here is your new link for ${of.product}. Choose a new password here:`
      }\n\n${of.link}\n\nThis link is only for you. It works until ${of.date}.\nLater you sign in at ${of.address} with ${of.email}.`,
    onlyNow: "The link is shown only now. If it gets lost, make a new one.",
    another: "The link you sent before no longer works.",
    send: "Send…",
    copy: "Copy message",
    copied: "Copied",
  },
  returned: {
    title: "Your account is on again.",
    schedules: (n: number) => `${n} schedule${s(n)}`,
    connections: (n: number) => `${n} connection${s(n)}`,
    work: (things: string[]) => `These work again: ${things.join(", ")}.`,
    ok: "OK",
  },
  refused: {
    off: "The account could not be turned off. Try again.",
    on: "The account could not be turned on. Try again.",
    delete: "The account could not be deleted. Nothing was lost. Try again.",
    letIn: (full: string) => `${full} could not be let in again. Try again.`,
    add: "The person could not be added. Try again.",
    name: "The name could not be saved. Try again.",
    nameIsAddress: "A name can't be an email address.",
    link: "The link could not be made. Try again.",
    ownPassword: "That is not your password.",
    date: "The date on this device is wrong. Correct it and try again.",
    /** Its one answer was lost on the way. */
    unseen:
      "The new link was made, but it did not arrive here. Make another one.",
    unsaved: "It was not saved. Check your connection and try again.",
    lastAdministrator: (full: string) =>
      `${full} is the only administrator, so this account can't be turned off.`,
  },
};

export type PeopleCopy = typeof peopleEn;

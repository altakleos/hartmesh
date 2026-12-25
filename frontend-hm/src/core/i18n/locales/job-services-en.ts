/** The words for the services a synth's job needs, on its card and around a sign-in from there. */
export const jobServicesEn = {
  connect: "Connect",
  setUp: "Set up",
  loadFailed: "Could not load the services this job needs.",
  mentioned: "You mentioned it.",
  withoutIt: "Without it, paste or attach what it needs.",
  uses: "It uses {account}, and only when you send it a message.",
  usesNameless: "It uses your account, and only when you send it a message.",
  colleagues:
    "Colleagues can't use your account, but {name} may tell them what it finds there.",
  off: "Your account {account} is connected. Switch it on here to let {name} use it.",
  offNameless:
    "Your account is connected. Switch it on here to let {name} use it.",
  everything: "It can do everything {service} offers.",
  ask: "Not switched on at your company. Ask an administrator.",
  setUpFirst:
    "Not set up at your company yet. You do that once, for everybody.",
  question: {
    title: "Connect {service}",
    go: "You will go to {vendor} to sign in and allow {product} to use your account. Then you come back here.",
    provider:
      "{vendor} will name {provider}, the company that runs {product} for you.",
    then: "{name} can then use your {service} when you send it a message, and only then. You can switch it off in its settings.",
    limit:
      'With "{choice}", {product} gives {name} no way to do more. Your own chats still can.',
    switchesOn:
      "As the administrator you also switch {service} on for the company here: colleagues can then connect their own. Nobody else gets into yours.",
    next: "Continue to {vendor}",
  },
  back: {
    on: "{service} is connected as {account}. {name} can use it from your next message on.",
    onNameless:
      "{service} is connected. {name} can use it from your next message on.",
    notOn:
      "{service} is connected as {account}. It is not switched on for a synth.",
    notOnNameless: "{service} is connected. It is not switched on for a synth.",
    nothing: "{service} was not connected. Nothing has changed.",
  },
};
export type JobServicesCopy = typeof jobServicesEn;

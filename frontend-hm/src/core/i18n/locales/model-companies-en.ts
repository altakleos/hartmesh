/**
 * What the section "AI models" says of the companies a model's text goes to,
 * and of what it costs. Every case is one whole sentence. "Not known" stands
 * wherever nothing is known; `backend/docs/WHERE_TEXT_GOES.md` says from what.
 */
export const modelCompaniesEn = {
  /** Under a model's name: whom its chats go to. The details name them all. */
  row: {
    one: "Chats go to {company}",
    two: "Chats go to {company} and {other}",
    maker: "Chats go to {company}, then {maker} or others",
    more: "Chats go to {company} and other companies",
  },
  nobodyKnows: "It isn't known where the text goes",
  /** Stand in a list of names for whom nobody can name. */
  unknownCompany: "a company that isn't known",
  unknownCompanies: "other companies that aren't known",
  /** Above the list: whose key answers, where most rows would repeat it. */
  above: {
    provider: {
      named: "Unless noted, the models come from {provider}.",
      unnamed: "Unless noted, the models come from your provider.",
    },
    providerThenKey: {
      named:
        "{provider}'s models answer first. Your {modelProvider} key answers when they can't.",
      namedFour:
        "{provider}'s models answer first. Your {modelProvider} key ending in {four} answers when they can't.",
      unnamed:
        "Your provider's models answer first. Your {modelProvider} key answers when they can't.",
      unnamedFour:
        "Your provider's models answer first. Your {modelProvider} key ending in {four} answers when they can't.",
    },
    keyThenProvider: {
      named:
        "Your {modelProvider} key answers first. {provider}'s models answer when it can't.",
      namedFour:
        "Your {modelProvider} key ending in {four} answers first. {provider}'s models answer when it can't.",
      unnamed:
        "Your {modelProvider} key answers first. Your provider's models answer when it can't.",
      unnamedFour:
        "Your {modelProvider} key ending in {four} answers first. Your provider's models answer when it can't.",
    },
    key: {
      plain: "Unless noted, your {modelProvider} key answers.",
      four: "Unless noted, your {modelProvider} key ending in {four} answers.",
    },
    twoKeys: {
      plain:
        "Your {modelProvider} key answers first. Your {other} key answers when it can't.",
      firstFour:
        "Your {modelProvider} key ending in {four} answers first. Your {other} key answers when it can't.",
      secondFour:
        "Your {modelProvider} key answers first. Your {other} key ending in {otherFour} answers when it can't.",
      bothFour:
        "Your {modelProvider} key ending in {four} answers first. Your {other} key ending in {otherFour} answers when it can't.",
    },
  },
  about: "About {model}",
  goes: {
    to: "What people write to it goes to {companies}.",
    oneOf:
      "What people write to it goes to {company}, and from there to {companies}.",
    onward:
      "What people write to it goes to {company}, and from there to other companies. It isn't known which ones.",
    unknown: "It isn't known where the text goes that people write to it.",
    off: "It is switched off now.",
    offBy: "Switched off by {person}, {day}.",
    offOn: "Switched off on {day}.",
    maker: "The company that made it doesn't get it.",
    default: "People get it unless they choose another.",
  },
  facts: {
    via: "gets the text from {company}",
    viaMaybe: "can get the text from {company}",
    based: "Based in",
    handles: "Handles it in",
    passes: "Passes it on",
    trains: "Trains AI with it",
    unknown: "Not known",
    seat: "{country}",
    seatOwner: "{country}, but its owner is in {owner}",
    ownerOnly: "Not known, but its owner is in {owner}",
    anywhere: "Not known. It could be any country",
    anywhereNote: "Not known. It could be any country. {note}",
    places: "{places}",
    placesNote: "{places}. {note}",
    mostly: "Mostly {places}, it says",
    mostlyNote: "Mostly {places}, it says. {note}",
    onward: "Yes, to other companies. Which ones can change",
    trainsNo: "{company} says no",
    trainsMay: "It may",
    read: "From what the companies themselves publish, read on {date}.",
    readSome: "For {companies}, it isn't known when that was read.",
    readUnknown:
      "From what the companies themselves publish. It isn't known when that was read.",
  },
  cost: {
    much_less: "A usual question costs much less than with {default}.",
    quarter:
      "A usual question costs about a quarter as much as with {default}.",
    half: "A usual question costs about half as much as with {default}.",
    same: "A usual question costs about the same as with {default}.",
    times: "A usual question costs about {n} times as much as with {default}.",
    budget: "The monthly budget runs out faster.",
    prices: "Prices as of {date}.",
    billed: "{modelProvider} bills your company for each answer.",
  },
  /** Beside every switch: how much a model costs, measured by the default. */
  beside: {
    times: "{n}×",
    spoken: "Costs about {n} times as much as the default model",
    baseline: "What the others are compared with",
    /** Above the list, in place of the released sentence. ** marks what is bold. */
    help: "Switch one off and nobody here can use it. **2×** means a question costs about twice as much as with the default model.",
    helpBudget:
      "Switch one off and nobody here can use it. **2×** means a question costs about twice as much as with the default model, so the budget runs out faster.",
  },
  on: {
    title: "Switch {model} on?",
    confirm: "Switch on",
    plain: "Everyone's chats can then go to {company},",
    based: "Everyone's chats can then go to {company}, based in {country},",
    owned:
      "Everyone's chats can then go to {company}, whose owner is in {owner},",
    both: "Everyone's chats can then go to {company}, based in {country}, but its owner is in {owner},",
    several: "Everyone's chats can then go to {companies}, too,",
    oneOf: "Everyone's chats can then go to {companies},",
    onward:
      "Everyone's chats can then also go to other companies, and it isn't known which ones,",
    rest: "even if nobody chooses this model. It also answers when another one can't.",
  },
  off: {
    one: "From then on nobody's chats go to {companies}. What it already has stays there.",
    many: "From then on nobody's chats go to {companies}. What they already have stays there.",
  },
  done: {
    on: "{model} is on. People can choose it.",
    named: '{model} is on. "Who can see what" names {companies} now.',
    off: "{model} is off. Nobody here can use it.",
    gone: "{model} is off. Nobody's chats go to {companies} now.",
  },
  /** After a key was saved, behind what was said of it. */
  keyNamed: '"Who can see what" names {companies} now.',
  who: {
    title: "Who can see what",
    state: "What everyone here can read about where chats go",
  },
  dear: "Everyone who has not chosen a model will use it, and so will memory, tasks and synths.",
  /** Above the button of a key's models. */
  /** In place of all that, while it can't be read. */
  missing:
    "Which companies get what people write, and what each model costs, can't be read right now.",
  onlyOff: "You can still switch a model off, but not on.",
  keyAdds: "Everyone's chats can then also go to {companies}.",
};

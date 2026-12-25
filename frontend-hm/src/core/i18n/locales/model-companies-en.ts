/**
 * What the section "AI models" says of the companies a model's text goes to,
 * and of what it costs. Every case is one whole sentence. "Not known" stands
 * wherever nothing is known; `backend/docs/WHERE_TEXT_GOES.md` says from what.
 */
export const modelCompaniesEn = {
  /** A company in a row: with where it is based, whose owner is elsewhere. */
  at: {
    plain: "{company}",
    based: "{company}, based in {country}",
    owned: "{company}, its owner is in {owner}",
    both: "{company}, based in {country}, but its owner is in {owner}",
  },
  oneOf: {
    plain: "One of {n} companies",
    based: "One of {n} companies, all based in {country}",
  },
  onward: "Goes on to other companies. It isn't known which ones",
  nobodyKnows: "It isn't known where the text goes",
  /** Stand in a list of names for whom nobody can name. */
  unknownCompany: "a company that isn't known",
  unknownCompanies: "other companies that aren't known",
  through: {
    plain:
      "All of them go through {company}. It isn't known where it is based. Where a row names a second company, the text goes there, too.",
    based:
      "All of them go through {company}. It is based in {country}. Where a row names a second company, the text goes there, too.",
    owned:
      "All of them go through {company}. It isn't known where it is based, but its owner is in {owner}. Where a row names a second company, the text goes there, too.",
    both: "All of them go through {company}. It is based in {country}, but its owner is in {owner}. Where a row names a second company, the text goes there, too.",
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
  },
  cost: {
    much_less: "A usual question costs much less than with {default}.",
    quarter:
      "A usual question costs about a quarter as much as with {default}.",
    half: "A usual question costs about half as much as with {default}.",
    same: "A usual question costs about the same as with {default}.",
    half_more:
      "A usual question costs about half as much again as with {default}.",
    times: "A usual question costs about {n} times as much as with {default}.",
    sooner: "The included AI use runs out sooner.",
    prices: "List prices of {date}.",
    billed: "{modelProvider} bills your company for each answer.",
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

/**
 * The "AI models" section in Settings. Every sentence is one whole entry per
 * case; none is built from another. Names travel in `{placeholders}`.
 */
export const aiModelsEn = {
  section: "AI models",
  entry: {
    one: "1 model on",
    many: "{n} models on",
    attention: "Needs attention",
  },
  top: {
    general:
      "The AI models people here can choose for a message. If one can't answer, another does, and the chat says so.",
    named:
      "{provider} set up the AI models people here can choose for a message. Nothing here needs doing.",
    unnamed:
      "Your provider set up the AI models people here can choose for a message. Nothing here needs doing.",
    namedShort:
      "{provider} set up the AI models people here can choose for a message.",
    unnamedShort:
      "Your provider set up the AI models people here can choose for a message.",
  },
  list: "Models people can choose",
  listHelp:
    "Switch one off and nobody here can use it, for example a costly one.",
  badge: "Default",
  source: {
    provider: { named: "From {provider}", unnamed: "From your provider" },
    providerThenKey: {
      named: "From {provider}, then your {modelProvider} key",
      namedFour:
        "From {provider}, then your {modelProvider} key ending in {four}",
      unnamed: "From your provider, then your {modelProvider} key",
      unnamedFour:
        "From your provider, then your {modelProvider} key ending in {four}",
    },
    keyThenProvider: {
      named: "Your {modelProvider} key, then {provider}",
      namedFour: "Your {modelProvider} key ending in {four}, then {provider}",
      unnamed: "Your {modelProvider} key, then your provider",
      unnamedFour:
        "Your {modelProvider} key ending in {four}, then your provider",
    },
    key: {
      plain: "Your {modelProvider} key",
      four: "Your {modelProvider} key ending in {four}",
    },
    twoKeys: {
      plain: "Your {modelProvider} key, then your {other} key",
      firstFour:
        "Your {modelProvider} key ending in {four}, then your {other} key",
      secondFour:
        "Your {modelProvider} key, then your {other} key ending in {otherFour}",
      bothFour:
        "Your {modelProvider} key ending in {four}, then your {other} key ending in {otherFour}",
    },
  },
  above: {
    provider: {
      named: "From {provider}, unless a model's row says something else.",
      unnamed: "From your provider, unless a model's row says something else.",
    },
    providerThenKey: {
      named:
        "From {provider}, then your {modelProvider} key, unless a model's row says something else.",
      namedFour:
        "From {provider}, then your {modelProvider} key ending in {four}, unless a model's row says something else.",
      unnamed:
        "From your provider, then your {modelProvider} key, unless a model's row says something else.",
      unnamedFour:
        "From your provider, then your {modelProvider} key ending in {four}, unless a model's row says something else.",
    },
    keyThenProvider: {
      named:
        "Your {modelProvider} key, then {provider}, unless a model's row says something else.",
      namedFour:
        "Your {modelProvider} key ending in {four}, then {provider}, unless a model's row says something else.",
      unnamed:
        "Your {modelProvider} key, then your provider, unless a model's row says something else.",
      unnamedFour:
        "Your {modelProvider} key ending in {four}, then your provider, unless a model's row says something else.",
    },
    key: {
      plain:
        "Your {modelProvider} key, unless a model's row says something else.",
      four: "Your {modelProvider} key ending in {four}, unless a model's row says something else.",
    },
    twoKeys: {
      plain:
        "Your {modelProvider} key, then your {other} key, unless a model's row says something else.",
      firstFour:
        "Your {modelProvider} key ending in {four}, then your {other} key, unless a model's row says something else.",
      secondFour:
        "Your {modelProvider} key, then your {other} key ending in {otherFour}, unless a model's row says something else.",
      bothFour:
        "Your {modelProvider} key ending in {four}, then your {other} key ending in {otherFour}, unless a model's row says something else.",
    },
  },
  switchedOff: "Switched off by {person}, {day}",
  switchedOffOn: "Switched off on {day}",
  silent: "Can't answer now",
  off: {
    title: "Switch {model} off?",
    confirm: "Switch off",
    both: "{n} people used it in the last 30 days, and {m} custom agents are set to it. They get {default} until it is switched on again.",
    bothOnePerson:
      "1 person used it in the last 30 days, and {m} custom agents are set to it. They get {default} until it is switched on again.",
    bothOneAgent:
      "{n} people used it in the last 30 days, and 1 custom agent is set to it. They get {default} until it is switched on again.",
    bothOneEach:
      "1 person used it in the last 30 days, and 1 custom agent is set to it. They get {default} until it is switched on again.",
    people:
      "{n} people used it in the last 30 days. They get {default} until it is switched on again.",
    onePerson:
      "1 person used it in the last 30 days. They get {default} until it is switched on again.",
    agents:
      "{m} custom agents are set to it. They get {default} until it is switched on again.",
    oneAgent:
      "1 custom agent is set to it. It gets {default} until it is switched on again.",
  },
  isDefault: {
    title: "{model} is the default model",
    body: "Choose another default model to switch this one off.",
  },
  last: {
    title: "Switch another model on first",
    body: "{model} is the only model switched on. Without one nobody here can send a message.",
  },
  close: "Close",
  company: {
    fallback: "your provider",
    unnamed: "Your provider",
    intro:
      "If your company has its own account with a model provider, such as Anthropic or OpenAI, you can add its key here.",
    optional:
      "Most companies never need to. The models from {provider} work without one.",
    managed:
      "{name} manages the keys here. To use a key of your own, ask {provider}.",
    secret: "Keys can't be kept on this installation yet. Ask {provider}.",
    four: "{name} key ending in {four}",
    short: "{name} key, added {day}",
    count: "{n} models",
    single: "1 model",
    state: {
      working: "Working",
      unused: "Not used: no model is chosen for it.",
      at_limit: "At its limit",
      refused: "Not accepted",
      not_answering: "Not answering",
      turns_away: "Turns messages away",
      needs_replacing:
        "This key can no longer be read. Replace it or remove it.",
    },
    unreadable:
      "This key can no longer be read. Ask {provider} to replace it, or remove it.",
    changed:
      "The address of this model provider has changed. Enter the key again.",
    changedManaged:
      "The address of this model provider has changed. Ask {provider} to replace the key, or remove it.",
    step: "{n} of 3",
    choose: "Where is the key from?",
    tested: "Tested with {product}",
    untested: "Not tested yet",
    elsewhere: "Somewhere else",
    custom: "Another address",
    help: "For a model provider that isn't listed. Its help pages must say that it works with apps made for OpenAI.",
    address: "Address",
    destination: "that address",
    field: "{name} key",
    key: "Key",
    paste: "Paste the key",
    account: "From your company's account at that model provider.",
    open: "Open that page",
    privacy:
      "A saved key is never shown again, apart from its last four characters.",
    hidden: "A saved key is never shown again.",
    sent: "Conversations go to {name}.",
    bills:
      "When one of these models answers, also in place of another model, the whole conversation and its files are sent to {name}, which bills your company for it.",
    relay:
      "When one of these models answers, also in place of another model, the whole conversation and its files are sent to {name}, which passes them on to whoever runs each model, and bills your company for it.",
    trust: "Add only a model provider your company trusts.",
    hint: "This looks like a key from {name}.",
    choice: "You chose {name}. A key works only where it is from.",
    change: "Change to {name}",
    checking: "Checking…",
    check: "Check the key",
    wait: "This is taking longer than usual. You can wait or go back.",
    invalid: "Check the key and try again.",
    url: "Enter an address starting with https://.",
    busy: "Too many checks. Try again in a minute.",
    duplicate: "This key is already here. Check your company's keys.",
    empty: "No models were found. Try another key.",
    next: "Check the key or try again later.",
    pick: "Which models from this key?",
    find: "Find a model",
    many: "This key reaches {n} models. Tick only the ones people here should get.",
    existing: "{name} already offers",
    backup:
      "People keep using the models from {provider}. Your key answers when they can't, also when the AI use {provider} includes has run out. Your company pays {name} for those answers.",
    first:
      "Your key answers first for these, and your company pays {name} for them. The models from {provider} answer when your key can't.",
    off: "Switched off here. It stays off.",
    fresh: "New for people here",
    newCost: "Added to everyone's menu. Your company pays {name} for them.",
    unknown:
      "Not known here. People can write to it, but can't send it pictures.",
    nomatch: "No matches. Try a different name.",
    tooMany: "Choose up to 100 models.",
    cost: "Each model is tested with one short message as it is added. {name} may charge for it.",
    add: "Add models",
    addOne: "Add 1 model",
    addMany: "Add {n} models",
    testing: "Testing the models…",
    progress: "Sending one short message",
    works: "Works",
    textOnly: "Works · no pictures",
    failure: {
      address: "This address is not allowed.",
      refused: "The model provider did not accept this key.",
      limit: "This key is at its limit.",
      model: "This model can't be used with this key.",
      not_now:
        "The model provider isn't taking requests with this key now. The key may be out of credit, or too many were sent.",
      no_answer: "The model provider did not answer.",
      timeout: "The model provider took too long to answer.",
    },
    partial: "{n} of {m} could not be added. The others are added.",
    none: "No model could be added, so the key was not saved.",
    retry: "Back to the key",
    done: "Done",
    pending: "Still adding the key.",
    added: "Added.",
    now: "People can choose {models} from now on.",
    nowFirst: "For the models {provider} also has, your key is used first.",
    nowBackup: "Your key answers when the models from {provider} can't.",
    back: "Back to AI models",
  },
  lead: {
    default: "Default model",
    keys: "Your company's own keys",
    search: "Web search",
    none: "None",
    noKeys: "None · optional",
    keysKept: "Kept by {provider}",
    keysKeptUnnamed: "Kept by your provider",
    keysOne: "1 key · working",
    keysMany: "{n} keys · working",
    keyReplace: "{modelProvider} key needs replacing",
    keyLimit: "{modelProvider} key is at its limit",
    keyRefused: "{modelProvider} key is not accepted",
    keySilent: "{modelProvider} is not answering",
    builtIn: "Built-in search",
  },
  noModel: {
    title: "There is no AI model yet",
    add: "Nobody here can send a message until there is one. Add a key from your company's account with a model provider, or ask {provider} to set a model up.",
    addUnnamed:
      "Nobody here can send a message until there is one. Add a key from your company's account with a model provider, or ask your provider to set a model up.",
    ask: "Nobody here can send a message until there is one. Ask {provider} to set one up.",
    askUnnamed:
      "Nobody here can send a message until there is one. Ask your provider to set one up.",
    button: "Add a key",
  },
  noneOn: {
    title: "No AI model is switched on",
    body: "Nobody here can send a message until one is. Switch one on below.",
  },
  defaultScreen: {
    intro:
      "People get this model unless they choose another. It also answers when another model can't.",
    silent: "{model} can't answer now",
    standIn: "People get {model} in its place.",
    nobody: "Nobody here can get a reply.",
    chosen: "Chosen",
  },
  pays: {
    title: "Make {model} the default model?",
    body: "Everyone who has not chosen a model will use {model}. Those conversations go to {modelProvider}, and your company pays for them.",
    confirm: "Make it the default",
  },
  load: {
    failed: "The AI models could not be loaded. Try again.",
    retry: "Try again",
    search: "Checking web search…",
    searchFailed: "Web search could not be checked.",
    loading: "Loading the AI models…",
    slow: "This is taking longer than usual. The page keeps waiting for an answer.",
  },
  changed: "This was changed a moment ago. This is how it is now.",
  acts: {
    working: "Saving…",
    slow: "Still waiting for an answer. Nothing else needs doing.",
    offFailed: "{model} could not be switched off. Try again.",
    onFailed: "{model} could not be switched on. Try again.",
    defaultFailed: "{model} could not be made the default. Try again.",
    unanswered:
      "The change may have been saved. Check the setting before trying again.",
    unavailable:
      "The AI models can't be changed right now. Try again in a minute.",
    gone: "{model} is no longer here. The list shows what there is now.",
    switchedOff: "{model} is switched off. Switch it on first.",
  },
};

export const modelSummaryEn = {
  section: "AI models",
  notices: {
    open: "Open AI models",
    dismiss: "Dismiss: {title}",
    unanswered: "No AI model can answer right now. Your message is kept here.",
    noModel: "No AI model is set up here yet.",
    general: "AI models need attention",
    limit: "Your {name} key has reached its limit or run out of credit",
    limitFour:
      "Your {name} key ending in {four} has reached its limit or run out of credit",
    credit: "Raise the limit or add credit at {name}, then check again.",
    refused: "{name} no longer accepts your key",
    refusedFour: "{name} no longer accepts your key ending in {four}",
    replace: "Paste a new key from your company's account at {name}.",
    managed: "Ask {provider} to replace this key, or remove it.",
    spent: "The AI use {provider} includes has run out",
    someSpent: "The AI use {provider} includes has run out for {models}",
    down: "The models from {provider} can't answer",
    someDown: "{models} from {provider} can't answer",
    gone: "{name} no longer offers {models}",
    withdrawn: "{models} from {provider} is no longer available",
    switchOff: "Switch it off below and this notice goes.",
    choose: "Choose another default model first.",
    unknown: "{name} turns messages away",
    unknownFour: "{name} turns messages away on your key ending in {four}",
    unknownHost: "The models from {provider} turn messages away",
    reason:
      "The reason is not known here. Look at your company's account at {name}, then check again.",
    noReason: "The reason is not known here.",
    today: "Since today at {time}",
    earlier: "Since {day} at {time}",
    nobodyToday: "Since today at {time} nobody here can get a reply.",
    nobodyEarlier: "Since {day} at {time} nobody here can get a reply.",
    tryKey: "A key of your own would answer at times like this.",
    standIn: "People get {model} until it answers again. Nothing needs doing.",
    other: "People who choose {models} get {model}.",
    silent: "People who choose {models} get no reply.",
    hostAnswers: "The models from {provider} answer in its place.",
    backup: "The key can't answer when the models from {provider} can't.",
    keyAnswers:
      "Your {name} key answers instead, and your company pays {name} for it.",
    hostModels: "For {models}, the models from {provider} answer instead.",
    keyModels:
      "For {models}, your {name} key answers instead, and your company pays {name} for it.",
    contact: "Contact {provider}",
    ask: "Ask {provider}.",
    askUnnamed: "Ask your provider.",
    check: "Check again",
    stillLimit: "Checked at {time}: still at its limit.",
    stillRefused: "Checked at {time}: still not accepted.",
    stillSilent: "Checked at {time}: still no answer.",
    stillGone: "Checked at {time}: still not offered.",
    stillUnknown: "Checked at {time}: still turning messages away.",
    stillBroken: "Checked at {time}: the key still needs replacing.",
    failed: "The check didn't finish. Try again in a minute.",
    works: "{name} key works again.",
    answered: "{models} can answer again.",
    resolved: "The issue has cleared.",
  },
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
    models: "Models from this key",
    replace: "Replace key",
    fallback: "your provider",
    four: "{name} key ending in {four}",
    step: "{n} of 3",
    custom: "Another address",
    field: "{name} key",
    wait: "This is taking longer than usual. You can wait or go back.",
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

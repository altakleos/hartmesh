import { modelCompaniesEn } from "./model-companies-en";
import { modelSummaryEn } from "./model-summary-en";
/**
 * The "AI models" section in Settings. Every sentence is one whole entry per
 * case; none is built from another. Names travel in `{placeholders}`.
 */
export const aiModelsEn = {
  ...modelSummaryEn,
  companies: modelCompaniesEn,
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
  company: {
    ...modelSummaryEn.company,
    usagePeople: "{n} people used {model} in the past 30 days.",
    usageOne: "1 person used {model} in the past 30 days.",
    usageAgents: "{m} custom agents use {model}.",
    usageAgent: "1 custom agent uses {model}.",
    instead: "They get {model} instead.",
    available: "{model} remains available through another key.",
    ends: "ends in {four}",
    by: "added by {person}, {day}",
    date: "added {day}",
    priority: "Use this key first",
    standard:
      "The models from {provider} are used first. This key answers when they can't.",
    preferred:
      "This key answers first for {models}, and your company pays {name} for them. The models from {provider} answer when it can't.",
    noOverlap:
      "{name} doesn't offer any of these models, so only this key answers for them. Add a model you both have, and you can choose here.",
    discover: "Look for new models",
    looking: "Looking…",
    found: "{n} new: {names}",
    mark: "New",
    unchanged: "No new models since {day}",
    reaches: "This key reaches {n} models.",
    submit: "Replace",
    replaced: "The key was replaced.",
    lost: "The new key works for {n} of {m} models. {models} can't be used with it.",
    use: "Use the new key",
    keep: "Keep the old one",
    notSaved: "The new key was not saved. The old one is still here.",
    remove: "Remove this key…",
    removeTitle: "Remove the {name} key?",
    confirm: "Remove",
    removed: "Key removed.",
    deleted: "You'll need to enter the key again to use it here.",
    accountAfter:
      "The key itself goes on working at {name}. If nothing else uses it, delete it in your company's {name} account.",
    outage:
      "The models from {provider} can't answer now. If you remove this key, nobody here gets a reply.",
    last: "Nobody here can send a message until another model is set up.",
    defaultTitle: "Choose a different default model",
    held: "{model} is the default. It needs this key. Change the default to continue.",
    destinationLine:
      "When one of these models answers, the conversation is sent to {name}.",
    people:
      "{n} people used these models in the past 30 days. They get {model} instead.",
    person:
      "1 person used these models in the past 30 days. They get {model} instead.",
    used: "{n} people used these models in the past 30 days.",
    usedOnce: "1 person used these models in the past 30 days.",
    leave: "These models will go away: {models}.",
    stay: "These models will still be available: {models}.",
    untick: "Stop using this key for {model}?",
    takeOff: "Take it off",
    save: "Save",
    saveTitle: "Save without an active model?",
    result: "{model}: {status}",
    modelSaved: "Model selection saved.",
    selectAgain: "Review the selected models and try again.",
    unnamed: "Your provider",
    intro:
      "If your company has its own account with a model provider, such as Anthropic or OpenAI, you can add its key here.",
    optional:
      "Most companies never need to. The models from {provider} work without one.",
    managed:
      "{name} manages the keys here. To use a key of your own, ask {provider}.",
    secret: "Keys can't be kept on this installation yet. Ask {provider}.",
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
    choose: "Where is the key from?",
    tested: "Tested with {product}",
    untested: "Not tested yet",
    elsewhere: "Somewhere else",
    help: "For a model provider that isn't listed. Its help pages must say that it works with apps made for OpenAI.",
    address: "Address",
    destination: "that address",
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
};

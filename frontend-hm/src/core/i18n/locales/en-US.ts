export { createEnUS, enUS } from "./en-US-base";

export const synthSettingsEnUS = {
  empty: "Empty",
  people: (count: number) =>
    count === 0 ? "Nobody yet" : count === 1 ? "1 person" : `${count} people`,
  switchedOn: (count: number) => (count ? `${count} switched on` : "None"),
  memory: "Memory",
  on: "On",
  off: "Off",
  pauseRow: "Pause…",
  pauseHint: "Nobody can talk to it until you resume it",
  resumeHint: "Paused now. Nobody can talk to it.",
  handOverRow: "Hand over…",
  handOverHint: "Make a colleague its owner",
  deleteRow: "Delete…",
  deleteHint: "Removes it, its memory and all its files",
  automatic: (name: string) =>
    `Nothing starts ${name} on a schedule. It works when someone sends a message or starts an assignment.`,
  renameTitle: "Rename this synth",
  renameHelp: "The name people see wherever this synth appears.",
  nameMissing: "Type a name for this synth.",
  pauseImpact: (name: string) =>
    `Nobody can talk to ${name} or start its assignments while it is paused. Conversations, the library and the memory stay readable to the people who can read them now.`,
  pauseHelp: "You can resume it at any time.",
  paused: (name: string) => `${name} is paused.`,
  briefMemory: (name: string) =>
    `This brief also guides what ${name} remembers. A line that only says not to pass something on does not keep it from remembering it. If you want something not remembered, say so in the brief.`,
  advanced: "Advanced settings",
  advancedHelp:
    "Most synths never need these. Leave a field empty to use the company's usual setting.",
  model: "AI model",
  defaultModel: "The company's usual model",
  variation: "Variation",
  defaultNumber: "The model's usual",
  variationHelp:
    "How much the wording of answers varies, from 0 (least) to 2. Engineers call this temperature.",
  longest: "Longest answer",
  longestHelp: "In tokens. A token is about four characters.",
  briefReader: (owner: string, name: string) =>
    `The standing instructions ${owner} gave ${name}. Only its owner can change them.`,
  briefOwnerless: (name: string) =>
    `The standing instructions of ${name}. Only its owner can change them.`,
  addPeople: "Add people",
  unshared: (name: string) =>
    `${name} is not shared with anyone yet. Only you can use it.`,
  providerActor: "Your provider",
  handOverWithoutActor: (date: string) => `This was handed to you, ${date}`,
  removeUnnamed: (name: string) => `Remove this person from ${name}?`,
  removeImpact: (name: string) =>
    `They can no longer open ${name}, their conversations with it, or the files of those conversations. A reply running for them stops.`,
  removeCanShareAgain: (name: string) =>
    `If you share ${name} with them again later, their conversations come back.`,
  removed: (person: string, name: string) =>
    `${person} was removed from ${name}.`,
  peopleItIsSharedWith: "People it is shared with",
  someoneElse: "Someone else",
  chooseOwner: "Choose who will own it first.",
  handOverGets: (person: string, name: string) =>
    `${person} gets ${name}: its brief, memory, library, assignments, settings and the people it is shared with. They do not get any conversation they are not in.`,
  handOverImmediate: "It happens at once, and they are not asked.",
  handOverBack: "Only they can hand it back.",
  handOverStays:
    "You stay on the list of people it is shared with, so your conversations stay yours, until they remove you.",
  chooseSomeoneElse: "Choose someone else",
  deleteTitle: (name: string) => `Delete ${name}?`,
  deleteImpact: (name: string) =>
    `This removes ${name}, its memory, its library and all its files. Nobody can open conversations with it any more. Its place is free for a new synth once its files are cleared, which takes a few minutes.`,
  cannotUndo: "This cannot be undone.",
  deleteConfirm: "Type the synth's name to confirm",
  itsName: (name: string) => `Its name is: ${name}`,
  wrongName: (name: string) => `That is not its name. Type: ${name}`,
};

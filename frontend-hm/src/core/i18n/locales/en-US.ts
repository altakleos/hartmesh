import { smallSize } from "./en-US-base";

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
  removeKeeps: (first: string) => `It keeps what ${first} told it.`,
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

// Loaded only by the workspace Files views.
export const workspaceFilesEnUS = {
  personal: "My files",
  company: "Company shared",
  synths: "Synths",
  personalAudience: "Only you can open these files.",
  sharedAudience:
    "Everyone at the company can open these, including through synths.",
  synthAudience:
    "Each synth keeps its own files. A row opens them on the synth’s page.",
  ownSynth: "Your synth",
  backTo: (name: string) => `Back to ${name}`,
  ownedBy: (name: string) => `Owned by ${name}`,
  folderPath: "Where this folder is",
  search: "Search",
  searchPlace: (name: string) => `Search ${name}`,
  order: "Order",
  newest: "Newest",
  name: "Name",
  largest: "Largest",
  inFolder: (name: string) => `In ${name}`,
  showMore: "Show 100 more",
  countShown: (shown: number, total: number) =>
    `${shown} of ${total} files shown`,
  limit: (count: string) => `Only the first ${count} files are listed here.`,
  matches: (count: number) =>
    `${count} ${count === 1 ? "file" : "files"} found`,
  personalEmpty: "Nothing is kept here yet.",
  personalEmptyHint:
    "When a chat returns a file, open it and press “Save to My files”.",
  sharedEmpty: "Nothing is shared yet.",
  sharedEmptyHint:
    "To share a file with everyone at the company, open it and choose “Share with everyone”.",
  noMatch: (query: string) => `No file here matches “${query}”.`,
  clearSearch: "Clear the search",
  personalFailed: "Your files could not be loaded.",
  sharedFailed: "Company shared could not be loaded.",
  tryAgain: "Try again",
  folderGone: "This folder is no longer here.",
  folderGoneHint:
    "It may have been emptied: a folder is shown only while it holds a file.",
  updateFailed: "The list could not be updated just now.",
  factsFailed: "The file details could not be loaded.",
  fileGone: "This file is no longer here.",
  closeFile: "Close this file",
  personalFileAudience: "Only you can open this file.",
  sharedFileAudience:
    "Everyone at the company can open this file, including through synths.",

  readerTable: "Slide the table sideways to see every column.",
  readerIntro:
    "A copy for everyone at the company. It shows the conversation as it was when it was shared.",
  readerBy: (person: string, date: string) => `Shared by ${person} on ${date}`,
  readerMessages: (n: number) => `${n} ${n === 1 ? "message" : "messages"}`,
  readerFiles: (n: number) => `${n} ${n === 1 ? "file" : "files"}`,
  readerContinue:
    "Starts a chat of your own from a copy of these messages. The shared copy does not change.",
  readerFileHeading: "Files in this conversation",
  readerAudience: (title: string) =>
    `From the shared conversation “${title}”. Everyone at the company can open it.`,
  readerMore: "More for this shared conversation",
  readerOriginal: "Open your conversation",
  readerOriginalHint: "The conversation this copy was made from",
  readerRemove: (person: string, date: string) =>
    `${person} shared it on ${date}. Nobody at the company will be able to open it or its files in Company shared.`,
  readerRemoved: (title: string) => `Removed “${title}” from Company shared.`,
  readerGone: "This conversation is no longer shared.",
  readerGoneDetail: (person: string, date: string) =>
    `${person} shared it on ${date}. It has since been removed from Company shared.`,
  readerMissing: "This shared conversation cannot be found.",
  readerWrongLink: "The link may be wrong.",
  readerFailed: "The conversation could not be loaded.",
  readerDamaged:
    "This shared conversation cannot be shown. Its files can still be opened.",
  readerRetry: "Try again",
  sharedConversations: "Shared conversations",
  sharedConversationCount: (count: number) =>
    `${count} ${count === 1 ? "conversation" : "conversations"}`,
  sharedConversationDescription:
    "Copies of conversations that colleagues shared with everyone at the company.",
  sharedConversationsEmpty: "No conversation is shared yet.",
  sharedConversationsEmptyHint:
    "To share one, open the conversation's menu and choose “Share conversation with everyone…”.",
  sharedConversationListFailed: "Shared conversations could not be loaded.",
  noSharedFiles: "No file is shared yet.",
  sharedByOn: (person: string, day: string) => `${person} shared it on ${day}.`,
  sharedBy: (person: string) => `Shared by ${person}`,
  sharedByYou: "Shared by you",
  sharedByNobody: "Nobody is recorded as having shared this file.",
  sharedByWhen: (person: string, day: string) =>
    `Shared by ${person} ${day === "Today" || day === "Yesterday" ? day.toLowerCase() : `on ${day}`}.`,
  today: "Today",
  yesterday: "Yesterday",
  changed: (day: string, time: string) =>
    `Changed ${sentenceDay(day)}, ${time}`,
  smallSize,
  shareDetail:
    "Everyone at the company can open a copy, including through synths. You can undo it.",
  shareFailed: "The file could not be shared, and nothing was changed.",
  undone: "No longer shared with everyone.",
  sharedRow: "Shared with everyone",
  earlierSharedRow: "An earlier version is shared with everyone",
  sharedSince: (day: string) =>
    `Shared with everyone at the company since ${sentenceDay(day)}.`,
  sharedSinceToday: "Shared with everyone at the company since today.",
  shareDay: (day: string) => `Shared since ${sentenceDay(day)}`,
  openCompanyCopy: "Open it in Company shared",
  earlierShare: "An earlier version of this file is shared with everyone,",
  changedAfterShare: (day: string) =>
    `as it was on ${day}. This file has changed since.`,
  reshare: "Share this version instead",
  reshareDetail: (day: string) => `The version shared on ${day} is replaced.`,
  stopSharing: "Stop sharing",
  stopShareUnavailable: "Sharing cannot be stopped right now.",
  stopShareFailed: "Sharing could not be stopped. Try again.",
  stoppedSharing:
    "No longer shared with everyone. Your own copy is still here.",
  alreadySharedHere:
    "You already share this same file with everyone. Nothing was added.",
  alreadySharedBy: (person: string) =>
    `${person} already shares this same file with everyone. Nothing was added.`,
  alreadySharedUnknown:
    "This same file is already shared with everyone. Nothing was added.",
  remove: "Remove from Company shared…",
  removeTitle: "Remove this file from Company shared?",
  removeFailed: (name: string) =>
    `“${name}” could not be removed from Company shared. Try again.`,
  removeImpact:
    "Nobody at the company will be able to open it in Company shared, and synths will no longer find it.",
  ownCopyStays: "Your own files do not change.",
  noOwnCopiesChange: "Nobody's own files change.",
  youSharedOn: (day: string) =>
    `You shared it ${day === "Today" || day === "Yesterday" ? day.toLowerCase() : `on ${day}`}.`,
  downloading: (name: string) => `Downloading ${name}…`,
  libraryCount: (count: number) =>
    `${count} ${count === 1 ? "file" : "files"} in its library`,
  pdfPage: (page: number, total: number) => `Page ${page} of ${total}`,
  previousPdfPage: "Previous page",
  nextPdfPage: "Next page",
  kinds: {
    folder: "Folder",
    text: "Text document",
    pdf: "PDF",
    picture: "Picture",
    audio: "Audio",
    video: "Video",
    word: "Word document",
    excel: "Excel spreadsheet",
    slides: "PowerPoint presentation",
    csv: "CSV file",
    other: "File",
  },
};

function sentenceDay(day: string) {
  return day === "Today" || day === "Yesterday" ? day.toLowerCase() : day;
}

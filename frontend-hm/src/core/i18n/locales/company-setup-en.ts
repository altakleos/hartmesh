const s = (n: number) => (n === 1 ? "" : "s");
// The words for a provider without a name are the one value that needs a capital.
const opening = (provider: string) =>
  provider === "your service provider"
    ? provider.charAt(0).toUpperCase() + provider.slice(1)
    : provider;

export const companySetupEn = {
  title: (product: string) => `Set up ${product} for your company`,
  entry: (product: string) => `Set up ${product}`,
  intro:
    "In any order. None of it has to be done today, and only administrators see this page.",
  tools: "Connect your company's tools",
  nothingConnected: (names: string[]) =>
    names.length > 2
      ? `${names[0]}, ${names[1]} and ${names.length - 2} more. Nothing is connected yet.`
      : `${names.join(" and ")}. Nothing is connected yet.`,
  connected: (names: string, n: number) =>
    `${names} ${n === 1 ? "is" : "are"} connected.`,
  people: "Add your people",
  alone: (free: number | null) =>
    free
      ? `Only you so far. ${free} more can have an account.`
      : "Only you so far.",
  several: (n: number, free: number | null) =>
    free === null ? `${n} people` : `${n} people · ${free} seat${s(free)} free`,
  full: (seats: number) =>
    seats === 1 ? "The only seat is in use" : `All ${seats} seats are in use`,
  apps: (names: string) => `Use it in ${names}`,
  noneOn: "Nothing is switched on yet",
  on: (names: string, n: number) => `${names} ${n === 1 ? "is" : "are"} on`,
  inUse: "In use",
  anyApp: "Use it in a chat app",
  unchecked: "This couldn't be checked.",
  again: (names: string, n: number) =>
    `${names} ${n === 1 ? "needs" : "need"} to be connected again.`,
  pageFailed: "This page could not be loaded.",
  retry: "Try again",
  goodToKnow: "Good to know",
  aiModels: "AI models",
  help: "Help, and what it costs",
  runs: (provider: string, product: string) =>
    `${provider} runs ${product} for your company`,
  allInUse: "Everything here is in use.",
  allInUseHelp:
    "Put this page away when you no longer need it. All of it is in Settings, too.",
  putAway: "Put this page away",
  isAway: "The page is put away. All of it is in Settings.",
  bringBack: "Bring it back",
  showAgain: "Show the page again",
  failed: "That could not be saved. Try again.",
  hello: (name: string | null) => (name ? `Welcome, ${name}.` : "Welcome."),
  under: (product: string) =>
    `${product} is your company's AI assistant. Ask it something, give it a file, or let it take a job off your hands.`,
  shares: (owner: string) => `${owner} shares it with you. Ask it something.`,
  notOpened: "The conversation could not be started. Try again.",
  rowNothing: "Tools, people and chat apps, when it suits you",
  rowConnected: (names: string) => `${names} connected`,
  rowPeople: (n: number) => `${n} people`,
  whoLink: "Who can see what I write?",
  whoTitle: "Who can see what",
  whoSecond: "Chats, synths, and where everything is kept",
  who: {
    failed: "What stands here could not be loaded.",
    loading: "Loading…",
    open: 'Open "Who can see what"',
    chats: "Your chats",
    chatsText: {
      administrator:
        "Nobody else at your company can open them, and you can't open other people's. Only somebody signed in as that person could. If you share a chat or a file, everyone at your company can open a copy.",
      person:
        "Nobody else at your company can open them, not even an administrator. Only somebody signed in as you could. If you share a chat or a file, everyone at your company can open a copy.",
    },
    inGroups:
      "If you talk to the AI in a group of a chat app, everyone in that group reads what you write and the answers.",
    // Two sentences of one paragraph.
    then: (first: string, second: string) => `${first} ${second}`,
    kept: "Where it is kept",
    keptByProvider: (provider: string) =>
      `On a server that ${provider} runs for your company alone. ${opening(provider)} can read what is kept there, chats included.`,
    keptText:
      "On your company's own server. The IT company that runs it can read what is kept there, chats included. An administrator can't.",
    synths: "Synths",
    synthsText: {
      administrator:
        "A synth is an AI colleague that somebody here has set up. A private one is yours alone, and nobody else sees it. A shared one can remember what it learns from everyone, and use that and the files it is given with any of them. Only the person who gives it a task can open the task, unless they open it to everyone who can use the synth. Its owner sees whose tasks there are, not what they say. A conversation with it is read by the people in it.",
      person:
        "A synth is an AI colleague that somebody here has set up. A private one is yours alone, and administrators can't open it. A shared one can remember what it learns from everyone, and use that and the files it is given with any of them. Only the person who gives it a task can open the task, unless they open it to everyone who can use the synth. Its owner sees whose tasks there are, not what they say. A conversation with it is read by the people in it.",
    },
    models: "The AI models",
    modelsText: (product: string) =>
      `To answer, ${product} sends the conversation, its files and what it remembers about you to the companies that run the AI models.`,
    chose: (provider: string) => `${opening(provider)} chose the models.`,
  },
};

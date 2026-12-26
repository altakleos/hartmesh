/** The words of the pages that make a synth, which no other page loads. */
export const synthStartEn = {
  synth: "Synth",
  instructions: "Its instructions",
  readRest: "Read the rest, or change them",
  sentence: {
    added:
      "Its instructions now begin with this, so that it keeps private things to itself:",
    quoted: (sentence: string) => `"${sentence}"`,
    canSlip: "It can still slip. Don't tell it what a colleague must not know.",
    takeOut: "Take it out",
    missing: "Its instructions don't say what it should keep to itself.",
    add: "Add a sentence about that",
  },
  cannotSee:
    "At first it can't see your own files or your mail, only what is in Company shared.",
  worksBest: (needs: string) => `This job works best with: ${needs}.`,
  keptOpen: "What you typed is kept here as long as this page is open.",
  jobs: "Start from one of these",
  orJobs: "Or start from one of these",
  own: {
    question: "What should it do?",
    placeholder:
      "For example: write quotes from my notes, in the form we always use",
    help: "Two or three sentences are enough. Its instructions are written from them, and you can read them before it is created.",
    goOn: "Go on",
    empty: "Say in a few words what it should do.",
    tooLong: (longest: number) =>
      `That is too long. Keep it to ${longest.toLocaleString("en-US")} characters.`,
    writing: "Writing its instructions…",
    stop: "Stop",
    asTheyAre: "Use my words as they are",
    failed: "Its instructions could not be written. Your words are still here.",
    unanswered:
      "No AI model can answer right now. Your words are kept here. Ask an administrator.",
    again: "Try again",
    noModel: (jobs: boolean) =>
      `Nothing can be written for you right now, because no AI model is ready. ${jobs ? "Choose a job below, or write its instructions yourself." : "Write its instructions yourself."}`,
    notAllowed: (jobs: boolean) =>
      `You can't use the AI model for this. ${jobs ? "Choose a job below, or write its instructions yourself." : "Write its instructions yourself."}`,
    off: (jobs: boolean) =>
      `Instructions can no longer be written for you here. ${jobs ? "Choose a job below, or write its instructions yourself." : "Write its instructions yourself."}`,
    fromWords:
      "Written from your words. Read them, and change what doesn't fit, now or later.",
    yourWords: "Your own words.",
  },
  byHand: "Write its instructions yourself",
  purpose: "What it should do",
  change: "Change",
  ownInstructions: "You write its instructions yourself.",
  fromJob: "Read them, and change what doesn't fit, now or later.",
  inOwnWords:
    "What it does and how, in a few sentences. You can leave this empty.",
  namePlaceholder: "For example: Quote writer",
  jobChanged:
    "This job has changed. Read it again before you create the synth.",
  who: {
    help: 'Not sure? Keep "Only me". You can make a copy for colleagues later.',
    private: "Nobody else can use it, now or later.",
    shared:
      "You choose them once it is created. They can't open your conversations, but it may tell them things you told it. It can't become yours alone later.",
    administrator:
      "An administrator of your company can take it over, and then sees what it remembers.",
  },
  replace: {
    title: "Replace its instructions?",
    help: "You changed them. If you go on, new ones take their place, and your changes are not kept.",
    keep: "Keep mine",
    replace: "Replace it",
  },
  copy: {
    title: (name: string) => `A shared copy of ${name}`,
    who: "You and the colleagues you choose can use the copy. They can't open your conversations, but it may tell them things you told it.",
    what: (name: string) =>
      `Only its instructions and what the job needs are copied. ${name} keeps its memory, files, conversations and connections, and stays yours alone.`,
    readable: "Your colleagues can read them. Take out what is only for you.",
    named: (name: string) => `${name} (shared)`,
    onlyPrivate: "Only a private synth can be copied.",
  },
  /** The first conversation: who is there, and what its job still needs. */
  welcome: {
    memory: "It remembers from one conversation to the next.",
    memoryOff:
      "It keeps files from one conversation to the next, but its memory is switched off.",
    onlyYou: "Only you can use it.",
    notShared: "You haven't shared it yet.",
    sharedWith: (names: string) => `Shared with ${names}.`,
    sharedWithMany: (count: number) => `Shared with ${count} people.`,
    share: "Share it",
    written:
      "Your first message to it is written below. Change it if you like, and send it.",
    empty: "Give it its first piece of work. You can attach files.",
  },
  card: {
    needs: "Give it what this job needs",
    has: "It has what this job needs",
    message: (name: string) =>
      `${name} gets it with your message. When you have a newer one, attach that.`,
    attached: (file: string) => `${file} is attached to your message below.`,
    sent: (file: string) =>
      `It has ${file} for this conversation. Attach it again in another one.`,
    keeps: "It keeps the file for every conversation.",
    kept: (file: string) => `It has ${file}, in every conversation.`,
    /** After it, for those who can't see that the button works now. */
    goOn: "You can continue now.",
    time: "A time to start by itself",
    /** Until a synth can be given a task at set times. */
    notByItself: (words: string) =>
      `You said "${words}". It can't start by itself yet: write to it when you want the work done.`,
    youSaid: (words: string) => `You said "${words}".`,
    untilTask: (words: string) =>
      `You said "${words}". Until you give it a task that repeats, it works only when you write to it.`,
    setTime: "Set a time",
    repeats: "It has a task that repeats.",
    notYourOwn: (service: string) =>
      `Such a task doesn't use your own ${service}.`,
    add: "Add a file",
    remove: "Remove",
    hide: "Hide this",
    failed: "That could not be saved. Try again.",
  },
  /** Before leaving for a sign-in, where the browser can't keep the files. */
  notKept: {
    title: "Your attached files can't be kept while you are away.",
    again: "Attach them again afterwards.",
    go: "Continue",
    /** On the way back, when they were kept for too short. */
    over: "Your attached files are no longer here.",
    overAgain: "They were kept for 15 minutes. Attach them again.",
  },
};
export type SynthStartCopy = typeof synthStartEn;

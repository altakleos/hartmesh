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
    "It can't see your own files or your mail, only what is in Company shared.",
  worksBest: (needs: string) => `This job works best with: ${needs}.`,
  keptOpen: "What you typed is kept here as long as this page is open.",
  copy: {
    title: (name: string) => `A shared copy of ${name}`,
    who: "You and the colleagues you choose can use the copy. They can't open your conversations, but it may tell them things you told it.",
    what: (name: string) =>
      `Only its instructions and what the job needs are copied. ${name} keeps its memory, files, conversations and connections, and stays yours alone.`,
    readable: "Your colleagues can read them. Take out what is only for you.",
    named: (name: string) => `${name} (shared)`,
    onlyPrivate: "Only a private synth can be copied.",
  },
};
export type SynthStartCopy = typeof synthStartEn;

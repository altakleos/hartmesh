/** Words of the window "Options for this chat" and of its button. */
export interface ChatOptionsTranslations {
  title: string;
  /** The button's whole name; `thinking` null for a model that thinks one way. */
  button: (model: string, thinking: string | null) => string;
  headings: { most_work: string; harder_work: string; others: string };
  /** How long it holds. `agent`: the chat's agent has a model of its own. */
  holds: (
    next: { model: string; thinking: string | null },
    agent: string | null,
  ) => string;
  newChatsToo: string;
  useForNewChats: string;
  saving: string;
  notSaved: string;
  retry: string;
  /** What holds for this chat could not be read; there may be no choice at all. */
  notKnown: string;
  /** Only what new chats start with could not be read. */
  newChatsNotKnown: string;
  /** The same, said in the chat beside it, which has to wait. */
  sideNotKnown: string;
  /** Names in a sentence, with the number of those left out. */
  names: (names: readonly string[], more: number) => string;
  goesToOne: (company: string) => string;
  canGoTo: (companies: string, others: boolean) => string;
  goesNobodyKnows: string;
  companiesNotLoaded: string;
  whoLink: string;
  /** For a colleague, in place of the name of the product's provider. */
  yourProvider: string;
  addedAddress: string;
}

const list = new Intl.ListFormat("en-GB", { type: "conjunction" });

export const chatOptionsEn: ChatOptionsTranslations = {
  title: "Options for this chat",
  button: (model, thinking) =>
    thinking === null
      ? `Options for this chat. Model: ${model}`
      : `Options for this chat. Thinking: ${thinking}. Model: ${model}`,
  headings: {
    most_work: "For most work",
    harder_work: "If an answer isn't good enough",
    others: "Others",
  },
  holds: ({ model, thinking }, agent) =>
    `This holds for this chat. A new chat ${agent === null ? "" : `with ${agent} `}starts with ${model}${thinking === null ? "" : ` and "${thinking}"`}.`,
  newChatsToo: "New chats start like this, too.",
  useForNewChats: "Use for new chats, too",
  saving: "Still saving.",
  notSaved: "Not saved. Your next message still goes with this choice.",
  retry: "Try again",
  notKnown:
    "The options could not be loaded. Your next message goes with the saved ones.",
  newChatsNotKnown: "What new chats start with could not be loaded.",
  sideNotKnown:
    "The options could not be loaded. Try again in the options for this chat.",
  names: (names, more) =>
    list.format(more > 0 ? [...names, `${more} more`] : names),
  goesToOne: (company) => `What you write goes to ${company}.`,
  canGoTo: (companies, others) =>
    `Whichever model you choose, what you write can go to ${companies}${others ? ", and to others that aren't known" : ""}.`,
  goesNobodyKnows: "It isn't known which companies get what you write.",
  companiesNotLoaded:
    "Which companies get what you write could not be loaded. Open this window again.",
  whoLink: "Who can see what",
  yourProvider: "the IT company that runs your company's server",
  addedAddress: "an address your administrator added",
};

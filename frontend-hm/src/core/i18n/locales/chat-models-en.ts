/** Words about the chat's AI models: the menu, failed answers, no model. */
export interface ChatModelsTranslations {
  substitution: (asked: string, answered: string) => string;
  noPictures: (asked: string, answered: string) => string;
  discontinued: (model: string, answered: string) => string;
  scheduledFailure: string;
  /** Mark on the row the server answers with when nothing is picked. */
  defaultMark: string;
  /** Mark on a currently silent row. */
  notAnsweringMark: string;
  /** An option of the model menu: its name, then its marks. */
  option: (model: string, marks: readonly string[]) => string;
  /** Below the field while its displayed row is silent yet another works. */
  notAnsweringLine: (model: string) => string;
  /** A failed answer that no model could give. */
  unanswered: string;
  /** A failed answer whose model refused the message. */
  notAccepted: (model: string) => string;
  /** A failed answer whose conversation outgrew the model. Nothing gives it yet. */
  tooLong: (model: string) => string;
  /** Where the composer is, while no model can be offered. */
  noModel: string;
  /** While a model call is tried again. */
  stillWorking: string;
}

export const chatModelsEn: ChatModelsTranslations = {
  substitution: (asked, answered) =>
    `${asked} could not answer, so ${answered} did.`,
  noPictures: (asked, answered) =>
    `${asked} could not answer, so ${answered} did, without the pictures.`,
  discontinued: (model, answered) =>
    `${model} is no longer offered here, so ${answered} answered.`,
  scheduledFailure:
    "No AI model could answer when this task ran. Ask an administrator, then run it again.",
  defaultMark: "Default",
  notAnsweringMark: "Not answering now",
  option: (model, marks) => [model, ...marks].join(" · "),
  notAnsweringLine: (model) =>
    `${model} is not answering now. Another model answers.`,
  unanswered:
    "No AI model can answer right now. Your message is kept here. Ask an administrator.",
  notAccepted: (model) =>
    `${model} did not accept this message. Change it, choose another model, or start a new chat.`,
  tooLong: (model) =>
    `This conversation is too long for ${model} to go on. Start a new chat.`,
  noModel: "No AI model is set up here yet. Ask an administrator.",
  stillWorking: "Still working on it. The AI model is slow to answer.",
};

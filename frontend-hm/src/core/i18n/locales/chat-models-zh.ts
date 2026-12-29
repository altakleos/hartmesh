import type { ChatModelsTranslations } from "./chat-models-en";

export const chatModelsZh: ChatModelsTranslations = {
  substitution: (asked, answered) =>
    `${asked} 未能回答，因此由 ${answered} 回答。`,
  noPictures: (asked, answered) =>
    `${asked} 未能回答，因此由 ${answered} 回答，但它看不到图片。`,
  discontinued: (model, answered) =>
    `这里不再提供 ${model}，因此由 ${answered} 回答。`,
  scheduledFailure:
    "此任务运行时没有 AI 模型可以回答。请联系管理员，然后重新运行。",
  defaultMark: "默认",
  notAnsweringMark: "暂时无法回答",
  option: (model, marks) => [model, ...marks].join(" · "),
  notAnsweringLine: (model) => `${model} 暂时无法回答，将由其他模型回答。`,
  unanswered: "现在没有 AI 模型可以回答。你的消息已保留在这里。请联系管理员。",
  notAccepted: (model) =>
    `${model} 没有接受这条消息。请修改消息、选择其他模型，或开始新的对话。`,
  tooLong: (model) =>
    `这段对话对 ${model} 来说太长，无法继续。请开始新的对话。`,
  noModel: "这里尚未设置 AI 模型。请联系管理员。",
  stillWorking: "仍在处理。AI 模型响应较慢。",
};

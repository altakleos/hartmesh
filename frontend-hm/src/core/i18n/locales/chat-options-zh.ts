import type { ChatOptionsTranslations } from "./chat-options-en";

/** A Chinese name follows without a space. */
const after = (name: string) =>
  /^\p{Script=Han}/u.test(name) ? name : ` ${name}`;

export const chatOptionsZh: ChatOptionsTranslations = {
  title: "此对话的选项",
  button: (model, thinking) =>
    thinking === null
      ? `此对话的选项。模型：${model}`
      : `此对话的选项。思考时间：${thinking}。模型：${model}`,
  headings: {
    most_work: "适合大多数工作",
    harder_work: "回答不够好时",
    others: "其他",
  },
  holds: ({ model, thinking }, agent) =>
    `仅对此对话有效。${agent === null ? "" : `与 ${agent} 的`}新对话会使用 ${model}${thinking === null ? "" : `，思考时间为“${thinking}”`}。`,
  newChatsToo: "新对话也会这样开始。",
  useForNewChats: "也用于新对话",
  saving: "仍在保存。",
  notSaved: "未保存。你的下一条消息仍会使用此选择。",
  retry: "重试",
  notKnown: "无法加载选项。你的下一条消息会使用已保存的选项。",
  newChatsNotKnown: "无法加载新对话开始时使用的选项。",
  sideNotKnown: "无法加载选项。请在此对话的选项中重试。",
  names: (names, more) => {
    const all = more > 0 ? [...names, `另外 ${more} 家`] : names;
    const last = all.at(-1) ?? "";
    return all.length < 2
      ? last
      : `${all.slice(0, -1).join("、")} 和${after(last)}`;
  },
  goesToOne: (company) => `你写的内容会发送给${after(company)}。`,
  canGoTo: (companies, others) =>
    `无论选择哪个模型，你写的内容都可能发送给${after(companies)}${others ? "，以及其他尚不清楚的公司" : ""}。`,
  goesNobodyKnows: "尚不清楚哪些公司会收到你写的内容。",
  companiesNotLoaded: "无法加载哪些公司会收到你写的内容。请重新打开此窗口。",
  whoLink: "谁能看到什么",
  yourProvider: "运行你公司服务器的 IT 公司",
  addedAddress: "管理员添加的一个地址",
};

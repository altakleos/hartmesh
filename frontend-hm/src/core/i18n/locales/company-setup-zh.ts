import type { companySetupEn } from "./company-setup-en";

export const companySetupZh: typeof companySetupEn = {
  title: (product) => `为公司设置 ${product}`,
  entry: (product) => `设置 ${product}`,
  intro: "顺序不限，也不必今天完成。只有管理员能看到此页面。",
  tools: "连接公司的工具",
  nothingConnected: (names) =>
    names.length > 2
      ? `${names[0]}、${names[1]} 等 ${names.length} 项服务。尚未连接。`
      : `${names.join("、")}。尚未连接。`,
  connected: (names) => `已连接 ${names}。`,
  people: "添加人员",
  alone: (free) =>
    free ? `目前只有你。还可以有 ${free} 人拥有账号。` : "目前只有你。",
  several: (n, free) =>
    free === null ? `${n} 人` : `${n} 人 · 剩余 ${free} 个席位`,
  full: (seats) => `全部 ${seats} 个席位均已使用`,
  apps: (names) => `在 ${names} 中使用`,
  noneOn: "尚未开启",
  on: (names) => `已开启 ${names}`,
  inUse: "使用中",
  anyApp: "在聊天应用中使用",
  unchecked: "暂时无法检查。",
  again: (names) => `${names} 需要重新连接。`,
  pageFailed: "无法加载此页面。",
  retry: "重试",
  goodToKnow: "其他信息",
  aiModels: "AI 模型",
  help: "帮助与费用",
  runs: (provider, product) => `${provider} 为你的公司运行 ${product}`,
  allInUse: "这里的各项都已在使用。",
  allInUseHelp: "不再需要时，可以收起此页面。所有内容也都在设置中。",
  putAway: "收起此页面",
  isAway: "页面已收起。所有内容都在设置中。",
  bringBack: "恢复页面",
  showAgain: "重新显示此页面",
  failed: "未能保存，请重试。",
  hello: (name) => (name ? `${name}，欢迎你。` : "欢迎你。"),
  under: (product) =>
    `${product} 是你公司的 AI 助手。你可以向它提问，给它文件，或把工作交给它。`,
  shares: (owner) => `${owner} 与你共享了它。向它提个问题吧。`,
  notOpened: "未能开始对话，请重试。",
  rowNothing: "工具、人员和聊天应用，方便时再设置",
  rowConnected: (names) => `已连接 ${names}`,
  rowPeople: (n) => `${n} 人`,
  whoLink: "谁能看到我写的内容？",
  whoTitle: "谁能看到什么",
  whoSecond: "对话、Synth，以及内容保存在哪里",
  who: {
    failed: "无法加载此处的内容。",
    loading: "正在加载…",
    open: "打开“谁能看到什么”",
    chats: "你的对话",
    chatsText: {
      administrator:
        "公司里没有其他人能打开你的对话，你也无法打开他人的对话。只有以本人身份登录才能打开。如果你分享对话或文件，公司所有人都可以打开其副本。",
      person:
        "公司里没有其他人能打开你的对话，管理员也不能。只有以你的身份登录才能打开。如果你分享对话或文件，公司所有人都可以打开其副本。",
    },
    inGroups:
      "如果你在聊天应用的群组中与 AI 对话，群组里的每个人都能看到你写的内容和回答。",
    then: (first, second) => `${first}${second}`,
    kept: "内容保存在哪里",
    keptByProvider: (provider) =>
      `保存在 ${provider} 专为你的公司运行的服务器上。${provider} 能够阅读其中保存的内容，包括对话。`,
    keptText:
      "保存在你公司专用的服务器上。运行该服务器的 IT 公司能够阅读其中保存的内容，包括对话。管理员不能。",
    synths: "Synth",
    synthsText: {
      administrator:
        "Synth 是由公司里的人设置的 AI 同事。私有的 Synth 只属于你，其他人看不到。共享的 Synth 可以记住从每个人那里了解到的内容，并在与其中任何人的对话中使用这些内容和收到的文件。只有交办任务的人能打开该任务，除非本人将其开放给所有能使用该 Synth 的人。它的所有者能看到有谁的任务，但看不到内容。与它的对话，只有对话中的人能阅读。",
      person:
        "Synth 是由公司里的人设置的 AI 同事。私有的 Synth 只属于你，管理员无法打开。共享的 Synth 可以记住从每个人那里了解到的内容，并在与其中任何人的对话中使用这些内容和收到的文件。只有交办任务的人能打开该任务，除非本人将其开放给所有能使用该 Synth 的人。它的所有者能看到有谁的任务，但看不到内容。与它的对话，只有对话中的人能阅读。",
    },
    models: "AI 模型",
    modelsText: (product) =>
      `为了回答，${product} 会将对话、其中的文件以及它记住的关于你的内容发送给运行 AI 模型的公司。`,
    chose: (provider) => `模型由 ${provider} 选择。`,
  },
};

import type { aiModelsEn } from "./ai-models-en";

export const aiModelsZh: typeof aiModelsEn = {
  section: "AI 模型",
  entry: {
    one: "已开启 1 个模型",
    many: "已开启 {n} 个模型",
    attention: "需要处理",
  },
  top: {
    general:
      "这里的人发送消息时可以选择这些 AI 模型。如果某个模型无法回答，会由另一个模型回答，对话中也会说明。",
    named:
      "{provider} 已设置好这里的人发送消息时可以选择的 AI 模型。这里无需任何操作。",
    unnamed:
      "你的服务提供方已设置好这里的人发送消息时可以选择的 AI 模型。这里无需任何操作。",
    namedShort: "{provider} 已设置好这里的人发送消息时可以选择的 AI 模型。",
    unnamedShort:
      "你的服务提供方已设置好这里的人发送消息时可以选择的 AI 模型。",
  },
  list: "可选择的模型",
  listHelp: "关闭某个模型后，这里的任何人都无法使用它，例如费用较高的模型。",
  badge: "默认",
  source: {
    provider: { named: "由 {provider} 提供", unnamed: "由你的服务提供方提供" },
    providerThenKey: {
      named: "先由 {provider} 提供，再用你的 {modelProvider} 密钥",
      namedFour:
        "先由 {provider} 提供，再用你的 {modelProvider} 密钥（尾号 {four}）",
      unnamed: "先由你的服务提供方提供，再用你的 {modelProvider} 密钥",
      unnamedFour:
        "先由你的服务提供方提供，再用你的 {modelProvider} 密钥（尾号 {four}）",
    },
    keyThenProvider: {
      named: "先用你的 {modelProvider} 密钥，再由 {provider} 提供",
      namedFour:
        "先用你的 {modelProvider} 密钥（尾号 {four}），再由 {provider} 提供",
      unnamed: "先用你的 {modelProvider} 密钥，再由你的服务提供方提供",
      unnamedFour:
        "先用你的 {modelProvider} 密钥（尾号 {four}），再由你的服务提供方提供",
    },
    key: {
      plain: "用你的 {modelProvider} 密钥",
      four: "用你的 {modelProvider} 密钥（尾号 {four}）",
    },
    twoKeys: {
      plain: "先用你的 {modelProvider} 密钥，再用你的 {other} 密钥",
      firstFour:
        "先用你的 {modelProvider} 密钥（尾号 {four}），再用你的 {other} 密钥",
      secondFour:
        "先用你的 {modelProvider} 密钥，再用你的 {other} 密钥（尾号 {otherFour}）",
      bothFour:
        "先用你的 {modelProvider} 密钥（尾号 {four}），再用你的 {other} 密钥（尾号 {otherFour}）",
    },
  },
  above: {
    provider: {
      named: "由 {provider} 提供，除非某个模型的行中另有说明。",
      unnamed: "由你的服务提供方提供，除非某个模型的行中另有说明。",
    },
    providerThenKey: {
      named:
        "先由 {provider} 提供，再用你的 {modelProvider} 密钥，除非某个模型的行中另有说明。",
      namedFour:
        "先由 {provider} 提供，再用你的 {modelProvider} 密钥（尾号 {four}），除非某个模型的行中另有说明。",
      unnamed:
        "先由你的服务提供方提供，再用你的 {modelProvider} 密钥，除非某个模型的行中另有说明。",
      unnamedFour:
        "先由你的服务提供方提供，再用你的 {modelProvider} 密钥（尾号 {four}），除非某个模型的行中另有说明。",
    },
    keyThenProvider: {
      named:
        "先用你的 {modelProvider} 密钥，再由 {provider} 提供，除非某个模型的行中另有说明。",
      namedFour:
        "先用你的 {modelProvider} 密钥（尾号 {four}），再由 {provider} 提供，除非某个模型的行中另有说明。",
      unnamed:
        "先用你的 {modelProvider} 密钥，再由你的服务提供方提供，除非某个模型的行中另有说明。",
      unnamedFour:
        "先用你的 {modelProvider} 密钥（尾号 {four}），再由你的服务提供方提供，除非某个模型的行中另有说明。",
    },
    key: {
      plain: "用你的 {modelProvider} 密钥，除非某个模型的行中另有说明。",
      four: "用你的 {modelProvider} 密钥（尾号 {four}），除非某个模型的行中另有说明。",
    },
    twoKeys: {
      plain:
        "先用你的 {modelProvider} 密钥，再用你的 {other} 密钥，除非某个模型的行中另有说明。",
      firstFour:
        "先用你的 {modelProvider} 密钥（尾号 {four}），再用你的 {other} 密钥，除非某个模型的行中另有说明。",
      secondFour:
        "先用你的 {modelProvider} 密钥，再用你的 {other} 密钥（尾号 {otherFour}），除非某个模型的行中另有说明。",
      bothFour:
        "先用你的 {modelProvider} 密钥（尾号 {four}），再用你的 {other} 密钥（尾号 {otherFour}），除非某个模型的行中另有说明。",
    },
  },
  switchedOff: "由 {person} 于 {day} 关闭",
  switchedOffOn: "已于 {day} 关闭",
  silent: "现在无法回答",
  off: {
    title: "要关闭 {model} 吗？",
    confirm: "关闭",
    both: "过去 30 天有 {n} 人使用过它，并有 {m} 个自定义智能体设置为使用它。在它重新开启前，他们会改用 {default}。",
    bothOnePerson:
      "过去 30 天有 1 人使用过它，并有 {m} 个自定义智能体设置为使用它。在它重新开启前，他们会改用 {default}。",
    bothOneAgent:
      "过去 30 天有 {n} 人使用过它，并有 1 个自定义智能体设置为使用它。在它重新开启前，他们会改用 {default}。",
    bothOneEach:
      "过去 30 天有 1 人使用过它，并有 1 个自定义智能体设置为使用它。在它重新开启前，他们会改用 {default}。",
    people:
      "过去 30 天有 {n} 人使用过它。在它重新开启前，他们会改用 {default}。",
    onePerson:
      "过去 30 天有 1 人使用过它。在它重新开启前，这个人会改用 {default}。",
    agents:
      "有 {m} 个自定义智能体设置为使用它。在它重新开启前，它们会改用 {default}。",
    oneAgent:
      "有 1 个自定义智能体设置为使用它。在它重新开启前，它会改用 {default}。",
  },
  isDefault: {
    title: "{model} 是默认模型",
    body: "请先选择另一个默认模型，再关闭这个模型。",
  },
  last: {
    title: "请先开启另一个模型",
    body: "{model} 是唯一开启的模型。没有开启的模型，这里的任何人都无法发送消息。",
  },
  close: "关闭",
  lead: {
    default: "默认模型",
    keys: "你公司自己的密钥",
    search: "网页搜索",
    none: "无",
    noKeys: "无 · 可选",
    keysKept: "由 {provider} 保管",
    keysKeptUnnamed: "由你的服务提供方保管",
    keysOne: "1 个密钥 · 正常",
    keysMany: "{n} 个密钥 · 正常",
    keyReplace: "{modelProvider} 密钥需要更换",
    keyLimit: "{modelProvider} 密钥已达到上限",
    keyRefused: "{modelProvider} 密钥未被接受",
    keySilent: "{modelProvider} 没有回应",
    builtIn: "内置搜索",
  },
  noModel: {
    title: "还没有 AI 模型",
    add: "有了模型之前，这里的任何人都无法发送消息。请添加你公司在某个模型提供商账户中的密钥，或请 {provider} 设置一个模型。",
    addUnnamed:
      "有了模型之前，这里的任何人都无法发送消息。请添加你公司在某个模型提供商账户中的密钥，或请你的服务提供方设置一个模型。",
    ask: "有了模型之前，这里的任何人都无法发送消息。请 {provider} 设置一个模型。",
    askUnnamed:
      "有了模型之前，这里的任何人都无法发送消息。请你的服务提供方设置一个模型。",
    button: "添加密钥",
  },
  noneOn: {
    title: "没有开启任何 AI 模型",
    body: "在开启一个模型之前，这里的任何人都无法发送消息。请在下方开启一个。",
  },
  defaultScreen: {
    intro:
      "除非另选模型，大家都会使用这个模型。其他模型无法回答时，也由它回答。",
    silent: "{model} 现在无法回答",
    standIn: "大家会改用 {model}。",
    nobody: "这里的任何人都无法收到回复。",
    chosen: "已选择",
  },
  pays: {
    title: "要将 {model} 设为默认模型吗？",
    body: "所有未选择模型的人都会使用 {model}。这些对话会发送到 {modelProvider}，费用由你的公司支付。",
    confirm: "设为默认",
  },
  load: {
    failed: "无法加载 AI 模型。请重试。",
    retry: "重试",
    search: "正在检查网页搜索…",
    searchFailed: "无法检查网页搜索。",
    loading: "正在加载 AI 模型…",
    slow: "这比平时慢。页面会继续等待回应。",
  },
  changed: "刚才有人更改了这里。现在显示的是最新状态。",
  acts: {
    working: "正在保存…",
    slow: "仍在等待回应。无需其他操作。",
    offFailed: "无法关闭 {model}。请重试。",
    onFailed: "无法开启 {model}。请重试。",
    defaultFailed: "无法将 {model} 设为默认模型。请重试。",
    unanswered: "更改可能已经保存。请先检查设置，再决定是否重试。",
    unavailable: "现在无法更改 AI 模型。请一分钟后重试。",
    gone: "{model} 已不在这里。列表显示的是现在的模型。",
    switchedOff: "{model} 已关闭。请先开启它。",
  },
};

import type { modelCompaniesEn } from "./model-companies-en";

export const modelCompaniesZh: typeof modelCompaniesEn = {
  row: {
    one: "对话会发送给 {company}",
    two: "对话会发送给 {company} 和 {other}",
    maker: "对话会发送给 {company}，再转给 {maker} 或其他公司",
    more: "对话会发送给 {company} 和其他公司",
  },
  nobodyKnows: "尚不清楚内容会发送到哪里",
  unknownCompany: "一家尚不清楚的公司",
  unknownCompanies: "尚不清楚的其他公司",
  above: {
    provider: {
      named: "除非另有说明，模型均由 {provider} 提供。",
      unnamed: "除非另有说明，模型均由你的服务提供方提供。",
    },
    providerThenKey: {
      named:
        "先由 {provider} 提供的模型回答，无法回答时由你的 {modelProvider} 密钥回答。",
      namedFour:
        "先由 {provider} 提供的模型回答，无法回答时由你的 {modelProvider} 密钥（尾号 {four}）回答。",
      unnamed:
        "先由你的服务提供方提供的模型回答，无法回答时由你的 {modelProvider} 密钥回答。",
      unnamedFour:
        "先由你的服务提供方提供的模型回答，无法回答时由你的 {modelProvider} 密钥（尾号 {four}）回答。",
    },
    keyThenProvider: {
      named:
        "先由你的 {modelProvider} 密钥回答，无法回答时由 {provider} 提供的模型回答。",
      namedFour:
        "先由你的 {modelProvider} 密钥（尾号 {four}）回答，无法回答时由 {provider} 提供的模型回答。",
      unnamed:
        "先由你的 {modelProvider} 密钥回答，无法回答时由你的服务提供方提供的模型回答。",
      unnamedFour:
        "先由你的 {modelProvider} 密钥（尾号 {four}）回答，无法回答时由你的服务提供方提供的模型回答。",
    },
    key: {
      plain: "除非另有说明，均由你的 {modelProvider} 密钥回答。",
      four: "除非另有说明，均由你的 {modelProvider} 密钥（尾号 {four}）回答。",
    },
    twoKeys: {
      plain:
        "先由你的 {modelProvider} 密钥回答，无法回答时由你的 {other} 密钥回答。",
      firstFour:
        "先由你的 {modelProvider} 密钥（尾号 {four}）回答，无法回答时由你的 {other} 密钥回答。",
      secondFour:
        "先由你的 {modelProvider} 密钥回答，无法回答时由你的 {other} 密钥（尾号 {otherFour}）回答。",
      bothFour:
        "先由你的 {modelProvider} 密钥（尾号 {four}）回答，无法回答时由你的 {other} 密钥（尾号 {otherFour}）回答。",
    },
  },
  about: "关于 {model}",
  goes: {
    to: "大家写给它的内容会发送给 {companies}。",
    oneOf: "大家写给它的内容会发送给 {company}，再由它转给 {companies}。",
    onward:
      "大家写给它的内容会发送给 {company}，再由它转给其他公司，具体是哪些尚不清楚。",
    unknown: "尚不清楚大家写给它的内容会发送到哪里。",
    off: "它目前已关闭。",
    offBy: "由 {person} 于 {day} 关闭。",
    offOn: "已于 {day} 关闭。",
    maker: "开发它的公司不会收到这些内容。",
    default: "除非另选模型，大家都会使用它。",
  },
  facts: {
    via: "从 {company} 收到内容",
    viaMaybe: "可能从 {company} 收到内容",
    based: "总部所在地",
    handles: "处理地点",
    passes: "是否转交",
    trains: "是否用于训练 AI",
    unknown: "未知",
    seat: "{country}",
    seatOwner: "{country}，但其母公司位于{owner}",
    ownerOnly: "未知，但其母公司位于{owner}",
    anywhere: "未知，可能是任何国家",
    anywhereNote: "未知，可能是任何国家。{note}",
    places: "{places}",
    placesNote: "{places}。{note}",
    mostly: "据其说明，主要在{places}",
    mostlyNote: "据其说明，主要在{places}。{note}",
    onward: "会转交给其他公司，具体是哪些可能会变",
    trainsNo: "{company} 表示不会",
    trainsMay: "有可能",
    read: "依据各公司自行公布的信息，查阅日期：{date}。",
    readSome: "{companies} 的信息何时查阅，尚不清楚。",
    readUnknown: "依据各公司自行公布的信息，何时查阅尚不清楚。",
  },
  cost: {
    much_less: "一个普通问题的费用远低于 {default}。",
    quarter: "一个普通问题的费用约为 {default} 的四分之一。",
    half: "一个普通问题的费用约为 {default} 的一半。",
    same: "一个普通问题的费用与 {default} 大致相同。",
    times: "一个普通问题的费用约为 {default} 的 {n} 倍。",
    budget: "每月预算会更快用完。",
    prices: "价格截至 {date}。",
    billed: "每次回答都由 {modelProvider} 向你的公司收费。",
  },
  beside: {
    times: "{n}×",
    spoken: "费用约为默认模型的 {n} 倍",
    baseline: "其他模型以此为比较基准",
    help: "关闭某个模型后，这里的任何人都无法使用它。**2×** 表示一个问题的费用约为默认模型的两倍。",
    helpBudget:
      "关闭某个模型后，这里的任何人都无法使用它。**2×** 表示一个问题的费用约为默认模型的两倍，因此预算会更快用完。",
  },
  on: {
    title: "要开启 {model} 吗？",
    confirm: "开启",
    plain: "之后，所有人的对话都可能发送给 {company}，",
    based: "之后，所有人的对话都可能发送给 {company}（总部位于{country}），",
    owned: "之后，所有人的对话都可能发送给 {company}（其母公司位于{owner}），",
    both: "之后，所有人的对话都可能发送给 {company}（总部位于{country}，但其母公司位于{owner}），",
    several: "之后，所有人的对话也都可能发送给 {companies}，",
    oneOf: "之后，所有人的对话都可能发送给 {companies}，",
    onward: "之后，所有人的对话还可能被转交给其他公司，具体是哪些尚不清楚，",
    rest: "即使没有人选择这个模型。其他模型无法回答时，它也会回答。",
  },
  off: {
    one: "此后不会再有对话发送给 {companies}。已经收到的内容仍会保留在那里。",
    many: "此后不会再有对话发送给 {companies}。已经收到的内容仍会保留在那里。",
  },
  done: {
    on: "{model} 已开启。大家可以选择它。",
    named: "{model} 已开启。“谁能看到什么”现在列出了 {companies}。",
    off: "{model} 已关闭。这里的任何人都无法使用它。",
    gone: "{model} 已关闭。现在不会再有对话发送给 {companies}。",
  },
  keyNamed: "“谁能看到什么”现在列出了 {companies}。",
  who: {
    title: "谁能看到什么",
    state: "大家可以在这里了解对话会发送到哪里",
  },
  dear: "没有选择模型的人都会使用它，记忆、任务和 Synth 也会使用它。",
  /** In place of all that, while it can't be read. */
  missing: "目前无法读取哪些公司会收到大家写的内容，也无法读取各模型的费用。",
  onlyOff: "你仍然可以关闭模型，但不能开启。",
  keyAdds: "之后，所有人的对话也都可能发送给 {companies}。",
};

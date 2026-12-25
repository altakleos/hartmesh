import type { aiModelsEn } from "./ai-models-en";
import { modelCompaniesZh } from "./model-companies-zh";
import { modelSummaryZh } from "./model-summary-zh";

export const aiModelsZh: typeof aiModelsEn = {
  ...modelSummaryZh,
  companies: modelCompaniesZh,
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
  company: {
    ...modelSummaryZh.company,
    usagePeople: "过去 30 天内有 {n} 人使用过 {model}。",
    usageOne: "过去 30 天内有 1 人使用过 {model}。",
    usageAgents: "{m} 个自定义智能体使用 {model}。",
    usageAgent: "1 个自定义智能体使用 {model}。",
    instead: "他们会改用 {model}。",
    available: "仍可通过其他密钥使用 {model}。",
    ends: "末尾为 {four}",
    by: "由 {person} 于 {day} 添加",
    date: "于 {day} 添加",
    priority: "优先使用此密钥",
    standard:
      "优先使用 {provider} 提供的模型。它们无法回答时，使用此密钥回答。",
    preferred:
      "{models} 优先使用此密钥回答，由你的公司向 {name} 付费。此密钥无法回答时，改由 {provider} 提供的模型回答。",
    noOverlap:
      "{name} 不提供这些模型，所以只能使用此密钥回答。添加双方都有的模型后，你就可以在这里选择了。",
    discover: "查找新模型",
    looking: "正在查找…",
    found: "找到 {n} 个新模型：{names}",
    mark: "新",
    unchanged: "自 {day} 以来没有新模型",
    reaches: "此密钥可使用 {n} 个模型。",
    submit: "更换",
    replaced: "密钥已更换。",
    lost: "新密钥可用于 {m} 个模型中的 {n} 个。{models} 无法使用新密钥。",
    use: "使用新密钥",
    keep: "保留旧密钥",
    notSaved: "未保存新密钥。这里仍保留旧密钥。",
    remove: "移除此密钥…",
    removeTitle: "要移除 {name} 密钥吗？",
    confirm: "移除",
    removed: "已移除密钥。",
    deleted: "要在这里再次使用此密钥，需要重新输入。",
    accountAfter:
      "密钥本身在 {name} 仍然有效。如果其他地方都不用它了，请在你公司的 {name} 账户中删除它。",
    outage:
      "{provider} 提供的模型现在无法回答。如果移除此密钥，这里的任何人都无法收到回复。",
    last: "在设置另一个模型之前，这里的任何人都无法发送消息。",
    defaultTitle: "请选择其他默认模型",
    held: "{model} 是默认模型，且只能使用此密钥。请先更改默认模型。",
    destinationLine: "其中任一模型回答时，对话会发送给 {name}。",
    people: "过去 30 天内有 {n} 人使用过这些模型。他们会改用 {model}。",
    person: "过去 30 天内有 1 人使用过这些模型。该用户会改用 {model}。",
    used: "过去 30 天内有 {n} 人使用过这些模型。",
    usedOnce: "过去 30 天内有 1 人使用过这些模型。",
    leave: "以下模型将不再可用：{models}。",
    stay: "以下模型仍然可用：{models}。",
    untick: "要停止为 {model} 使用此密钥吗？",
    takeOff: "移除模型",
    save: "保存",
    saveTitle: "要在没有可用模型的情况下保存吗？",
    result: "{model}：{status}",
    modelSaved: "已保存所选模型。",
    selectAgain: "请检查所选模型并重试。",
    unnamed: "你的服务提供方",
    intro:
      "如果你的公司在模型提供商（如 Anthropic 或 OpenAI）有自己的账户，你可以在这里添加该账户的密钥。",
    optional:
      "大多数公司无需添加密钥。不添加密钥也能使用 {provider} 提供的模型。",
    managed:
      "这里的密钥由 {name} 管理。如需使用自己的密钥，请联系 {provider}。",
    secret: "此安装目前无法保存密钥。请联系 {provider}。",
    short: "{name} 密钥，添加于 {day}",
    count: "{n} 个模型",
    single: "1 个模型",
    state: {
      working: "正常",
      unused: "未使用：尚未为此密钥选择模型。",
      at_limit: "已达到使用上限",
      refused: "密钥被拒绝",
      not_answering: "没有响应",
      turns_away: "拒收消息",
      needs_replacing: "无法再读取此密钥。请替换或移除它。",
    },
    unreadable: "无法再读取此密钥。请联系 {provider} 替换它，或移除它。",
    changed: "此模型提供商的地址已更改。请重新输入密钥。",
    changedManaged:
      "此模型提供商的地址已更改。请联系 {provider} 替换密钥，或移除它。",
    choose: "密钥来自哪里？",
    tested: "已通过 {product} 测试",
    untested: "尚未测试",
    elsewhere: "其他来源",
    help: "用于未列出的模型提供商。其帮助页面必须说明可与面向 OpenAI 开发的应用配合使用。",
    address: "地址",
    destination: "该地址",
    key: "密钥",
    paste: "粘贴密钥",
    account: "可在你公司在该模型提供商的账户中找到密钥。",
    open: "打开该页面",
    privacy: "密钥保存后，只会显示最后四个字符。",
    hidden: "密钥保存后不会再次显示。",
    sent: "对话会发送给 {name}。",
    bills:
      "只要其中一个模型回答，包括代替其他模型回答时，整个对话及其文件都会发送给 {name}，由其向你的公司收费。",
    relay:
      "只要其中一个模型回答，包括代替其他模型回答时，整个对话及其文件都会发送给 {name}，由其转发给各模型的运营方，并向你的公司收费。",
    trust: "请只添加你公司信任的模型提供商。",
    hint: "这似乎是来自 {name} 的密钥。",
    choice: "你选择了 {name}。密钥只能用于提供它的模型提供商。",
    change: "改为 {name}",
    checking: "正在检查…",
    check: "检查密钥",
    invalid: "请检查密钥并重试。",
    url: "请输入以 https:// 开头的地址。",
    busy: "检查次数过多。请稍等一分钟再试。",
    duplicate: "此密钥已存在。请查看你公司的密钥。",
    empty: "未找到模型。请尝试其他密钥。",
    next: "请检查密钥或稍后重试。",
    pick: "要使用此密钥的哪些模型？",
    find: "查找模型",
    many: "此密钥可使用 {n} 个模型。请只勾选这里的人应该能使用的模型。",
    existing: "{name} 已提供",
    backup:
      "大家会继续使用 {provider} 提供的模型。当这些模型无法回答时（包括用完 {provider} 提供的 AI 用量后），会使用你的密钥回答。你的公司会为这些回答向 {name} 付费。",
    first:
      "这些模型会优先使用你的密钥回答，由你的公司向 {name} 付费。你的密钥无法回答时，改由 {provider} 提供的模型回答。",
    off: "这里已关闭此模型。添加后仍保持关闭。",
    fresh: "这里的人可以使用的新模型",
    newCost: "会添加到每个人的菜单中。你的公司向 {name} 付费。",
    unknown: "这里不认识此模型。大家可以向它发送文字，但不能发送图片。",
    nomatch: "没有匹配项。请尝试其他名称。",
    tooMany: "最多可选择 100 个模型。",
    cost: "添加时会向每个模型发送一条简短消息进行测试。{name} 可能会为此收费。",
    add: "添加模型",
    addOne: "添加 1 个模型",
    addMany: "添加 {n} 个模型",
    testing: "正在测试模型…",
    progress: "正在发送一条简短消息",
    works: "可用",
    textOnly: "可用 · 不支持图片",
    failure: {
      address: "不允许使用此地址。",
      refused: "模型提供商未接受此密钥。",
      limit: "此密钥已达到使用上限。",
      model: "此密钥无法使用该模型。",
      not_now:
        "模型提供商目前不接受此密钥的请求。可能是额度已用完，或请求过多。",
      no_answer: "模型提供商没有响应。",
      timeout: "模型提供商响应超时。",
    },
    partial: "{m} 个模型中有 {n} 个无法添加。其余模型已添加。",
    none: "未能添加任何模型，因此未保存密钥。",
    retry: "返回密钥",
    done: "完成",
    pending: "仍在添加密钥。",
    added: "已添加。",
    now: "大家现在可以选择 {models}。",
    nowFirst: "对于 {provider} 也提供的模型，会优先使用你的密钥。",
    nowBackup: "{provider} 提供的模型无法回答时，会使用你的密钥回答。",
    back: "返回 AI 模型",
  },
};

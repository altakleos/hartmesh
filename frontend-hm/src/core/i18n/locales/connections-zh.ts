import {
  connectionRefusalsZh,
  signInAgainRefusalsZh,
} from "./connection-refusals-zh";

const companyActs =
  "所有者为其开启此连接的每个 Synth 都会以此账号行事，即使无人在场也是如此。";

const heldBack =
  "有一个步骤没有使用你的 {service}：当时你为 {name} 设置的是“{choice}”。";

export const connectionsZh = {
  synth: {
    heading: "你的连接",
    intro:
      "开启你自己的某个连接后，{name} 只会在你发送消息时使用它，并以你的账号行事。其他人看不到也无法更改你的开关。",
    memory:
      "对话中的其他人（包括以后加入的人）都会看到你的连接带回的内容。{name} 从中了解到的内容会被当作你告诉它的内容：它会进入 {name} 的记忆，并可能在与现在或以后的任何共享对象交谈时用到。",
    empty:
      "你还没有自己的连接。请先在“设置 > 连接”中连接服务，再回到这里开启。",
    switchLabel: "允许 {name} 使用你的 {service}",
    removedNote:
      "当你失去对 {name} 的访问权限、你的账号被停用或你断开该服务时，开关会被移除，且不会恢复。",
    activeOwn: "你的 {service}",
    usedOwn: "使用了你的 {service}",
    usedOther: "使用了 {person} 的 {service}",
    otherNeedsReconnect:
      "{person} 的 {service} 需要重新连接，因此未被使用。只有 {person} 可以重新连接。",
    otherAskAdministrator:
      "{person} 的 {service} 需要重新连接，因此未被使用。需要管理员先处理。",
    choice: {
      question: "它可以用你的 {service} 做什么？",
      change: "更改它可以做什么",
      title: "{name} 使用的 {service}",
      counts: "从你的下一条消息开始生效。",
      changed: "此设置在此期间已更改。现在显示的是当前选择。",
      refused: {
        "not-switched-on": "{service} 已对 {name} 关闭。请先将其开启。",
        "no-choice": "{service} 目前没有可选择的设置。",
      },
      limited: "受限",
    },
    callRefused: {
      "held-back":
        "有一个步骤没有使用 {person} 的 {service}：{name} 无权用它执行此操作。",
      "not-granted": "未使用 {person} 的 {service}：它已对 {name} 关闭。",
      "not-requester":
        "未使用 {person} 的 {service}：只有当本人发送消息时，{name} 才会使用其个人连接。",
      "account-off": "未使用 {person} 的 {service}：{person} 的账号已停用。",
      removed: "未使用 {person} 的 {service}：它已断开连接。",
      "switched-off":
        "未使用 {person} 的 {service}：管理员已为公司关闭 {service}。",
      "no-longer-offered":
        "未使用 {person} 的 {service}：此处目前无法使用 {service}。",
      busy: "未使用 {person} 的 {service}：该连接正在续期且等待超时，因此未发送任何内容。请稍后重试。",
      other:
        "{person} 的 {service} 没有返回 {name} 可用的结果。请先检查该服务，再重试。",
    },
    ownCallRefused: {
      "held-back": heldBack,
      "not-granted": "未使用 你的 {service}：它已对 {name} 关闭。",
      "not-requester":
        "未使用 你的 {service}：只有当本人发送消息时，{name} 才会使用其个人连接。",
      "account-off": "未使用 你的 {service}：你的账号已停用。",
      removed: "未使用 你的 {service}：它已断开连接。",
      "switched-off": "未使用 你的 {service}：管理员已为公司关闭 {service}。",
      "no-longer-offered":
        "未使用 你的 {service}：此处目前无法使用 {service}。",
      busy: "未使用 你的 {service}：该连接正在续期且等待超时，因此未发送任何内容。请稍后重试。",
      other:
        "你的 {service} 没有返回 {name} 可用的结果。请先检查该服务，再重试。",
    },
  },
  refusals: connectionRefusalsZh,
  againRefusals: signInAgainRefusalsZh,
  suggest: {
    line: "建议连接 {service}",
    title: "连接 {service}？",
    body: "{service} 可以帮上忙。连接你自己的 {service} 账号，然后再问一次。",
    notNow: "暂不",
    connected: "{service} 已连接。请再问一次以使用它。",
    unavailable: "目前无法连接 {service}。",
  },
  byAddress: {
    helpNoList:
      "输入服务的 MCP 服务器地址和令牌。每个人的聊天都可以使用你添加的连接。",
    reservedName:
      "此名称保留给服务列表中的服务，或以 my_ 开头。请选择其他名称。",
    heading: "按地址添加",
    help: "适用于服务列表以外的服务：输入其 MCP 服务器地址和令牌。你在这里添加的连接，所有人的对话都可以使用。列表中的服务请改用“连接”。",
  },
  limit: {
    company: "公司的 {service} 连接只能使用 {service} 的部分功能。",
    personal: "你的 {service} 连接只能使用 {service} 的部分功能。",
    sharedSynth:
      "在 {name} 中，你的 {service} 连接只能使用 {service} 的部分功能。",
  },
  catalogue: {
    none: "此安装还没有服务列表，因此目前没有可开启或连接的服务。请联系 {provider}，让其添加公司需要的服务。",
    unreadable:
      "无法读取此安装的服务列表，因此无法开启或连接列表中的服务，也不会使用现有连接。连接仍保留。请联系 {provider} 修复。",
    noneToConnect: "没有可连接的服务。",
  },
  state: {
    connected: "已连接",
    needsReconnect: "需要重新连接",
    switchedOff: "已被管理员关闭",
    noLongerOffered: "不可用",
    needsReconnectHelp:
      "{service} 不再接受此连接。在你重新连接之前，不会使用它。请点击“重新连接”并重新登录。",
    serviceMovedHelp: "{service} 的连接地址已更改。按“重新连接”并再次登录。",
    clientReplacedHelp:
      "本系统中 {service} 的设置已更改，因此需要重新建立此连接。请点击“重新连接”并重新登录。",
    keyRefusedHelpForAdmin:
      "{service} 不再接受该密钥。请点击“重新连接”并输入新密钥。",
    secretUnreadableHelp:
      "{product} 目前无法在本系统读取此连接，因此不会使用它。请联系管理员。",
    secretUnreadableHelpForAdmin:
      "由于保护连接的设置已更改，{product} 无法读取此连接。如果 {provider} 恢复该设置，此连接无需重新连接即可恢复；否则请点击“重新连接”。",
    switchedOffHelp:
      "{service} 关闭期间，不会使用此连接。管理员重新开启 {service} 后，它会恢复可用。",
    switchedOffHelpForAdmin:
      "{service} 关闭期间，不会使用此连接。在「服务」中重新开启 {service} 后即可再次使用。",
    noLongerOfferedHelpForAdmin:
      "此安装的服务列表目前没有 {service}，因此不会使用这条连接。连接仍保留，{provider} 恢复 {service} 后即可再次使用。如果服务已撤下，请断开连接。",
    noLongerOfferedHelp:
      "此处目前无法使用 {service}，因此不会使用这条连接。连接仍保留。请联系管理员。",
  },
  section: "连接",
  page: {
    title: "连接",
    description:
      "连接你工作中使用的服务，{product} 就能在你的对话、自定义智能体以及你为其开启这些连接的每个 Synth 中替你使用它们。你在服务自己的页面登录，无需在这里输入密码。",
  },
  sheets: {
    done: "完成",
    details: "详情",
    add: "添加连接",
    notConnected: "未连接",
    opening: "正在打开 {service}…",
    useInSynth: "要让 Synth 使用这个连接，请在该 Synth 的设置中开启它。",
    forCompany: "公司设置",
    switchedOn: "已开启 {n} 项，共 {m} 项",
    noneSwitchedOn: "尚未开启服务",
    connected: "已连接 {n} 个",
    none: "无",
  },
  connect: "连接",
  connectHelp:
    "你将前往 {service} 登录，并允许 {product} 使用你的账号，然后返回此页。",
  row: {
    connectedAs: "自 {date} 起以 {account} 连接",
    connectedOn: "自 {date} 起已连接",
  },
  check: "检查",
  checking: "正在检查…",
  checkOk: "连接正常。",
  checkProblem: {
    unreachable: "目前无法使用：无法访问 {service}。请几分钟后重试。",
    timeout: "目前无法使用：{service} 未能及时响应。请几分钟后重试。",
    "not-mcp":
      "目前无法使用：{service} 的响应不符合预期。如果问题持续，请联系管理员。",
    refused:
      "{service} 有响应，但拒绝列出此账号可执行的操作。请在 {service} 检查该账号的权限。",
  },
  reconnect: "重新连接",
  reconnectHelp:
    "你将前往 {service} 重新登录。正在使用此连接的一切都会继续使用它。",
  disconnect: {
    button: "断开连接",
    title: "断开 {service}？",
    body: "{product} 会删除此连接，你的对话、自定义智能体以及你为其开启此连接的每个 Synth 将不再使用你的 {service} 账号。",
    revokes: "{product} 还会请求 {service} 取消你授予的访问权限。",
    removeThere:
      "{service} 仍会记录你曾允许 {product} 访问。如需一并移除，请在你的 {service} 账号设置中找到已连接的应用，移除 {product}。",
    notConfirmed:
      "{service} 已在此断开，但 {service} 未确认已取消访问权限。为稳妥起见，请在你的 {service} 账号设置中移除 {product}。",
    done: "{service} 已断开连接。",
  },
  empty: "公司尚未开启任何服务。管理员开启后，服务会显示在这里。",
  loadFailed: "无法加载你的连接。请检查网络后重试。",
  retry: "重试",
  actionFailed: "操作未成功，未做任何更改。请重试。",
  unavailable: {
    notice: "目前无法连接服务。请联系管理员。",
    kept: "你的连接会被保留，问题解决后即可恢复使用。",
    noPublicHostForAdmin:
      "你的系统没有可供服务在登录后返回的网址，因此任何人都无法通过登录连接或重新连接服务，也无法保存服务的设置。仍可输入密钥和更改开关，已有的连接仍可使用。",
    noSecretForAdmin:
      "你的系统缺少用于保护连接的设置，因此无法建立连接或输入密钥，已有的连接也无法使用。这些连接会被保留。",
    noDatabaseForAdmin:
      "你的系统未使用可存放连接的数据库，因此无法建立连接，也不会使用任何连接。",
  },
  /** What people read of their connections where the provider's app can be used. */
  signIn: {
    again: "重新登录",
    workAccount: "使用工作账号",
    works: "可正常使用。方便时请重新登录",
    moved:
      "{name} 有了新的登录方式。你的连接仍可使用。方便时请重新登录，其他都不变。",
    movedCompany:
      "{name} 有了新的登录方式。此连接仍可使用。方便时请用公司账号重新登录，其他都不变。",
    /** The old app was removed. */
    stops: "即将停止。请重新登录",
    stopping:
      "{name} 的登录方式已更改。此连接会在约一小时内停止。请重新登录，其他都不变。",
    stoppingCompany:
      "{name} 的登录方式已更改。此连接会在约一小时内停止。请用公司账号重新登录，其他都不变。",
    state: {
      "app-unavailable": "目前不可用",
      "private-not-allowed": "不允许使用私人账号",
    },
    kept: "{name} 目前不可用，因此不会使用此连接。连接会保留。请联系管理员。",
    keptForAdmin:
      "{name} 目前不可用，因此不会使用此连接。连接会保留。请联系 {provider}，或使用自己的 {vendor} 应用：在“服务”中打开“详情”。",
    private:
      "{account} 是私人 {vendor} 账号，而贵公司只允许工作账号。不会使用此连接。连接会保留。",
    privateForAdmin:
      "{account} 是私人 {vendor} 账号，因此不会使用此连接。连接会保留。如需允许私人账号，请在“服务”中打开 {name} 的“详情”。",
    /** Stands for an account whose name is not known. */
    account: "此账号",
    checkUnreachable: "目前无法使用。无需任何操作，它会自动恢复。",
    chat: {
      unavailable: "{name} 目前不可用。请联系管理员。",
      unavailableForAdmin: "{name} 目前不可用。请联系 {provider}。",
      private: "{account} 是私人 {vendor} 账号，而贵公司只允许工作账号。",
      privateOwn: "你可以在“设置 > 连接”中连接工作账号。",
      privateForAdmin: "请在“设置 > 连接”中连接工作账号。",
      privateCompany: "请联系管理员。",
    },
  },
  companyView: {
    heading: "公司连接",
    help: "公司已连接以下账号，你的对话也可以使用它们。这些连接由管理员管理。",
    working: "正常",
    needsReconnect: "需要重新连接。请联系管理员。",
  },
  admin: {
    yourHeading: "你的连接",
    yourHelp:
      "你自己的账号，会在你的对话、自定义智能体以及你为其开启这些连接的每个 Synth 中为你所用。",
    yourEmpty: "目前没有可连接的服务。请在「服务」中开启。",
  },
  company: {
    heading: "公司连接",
    help: "属于公司的账号。所有人的对话都可以使用，开启了这些连接的每个 Synth 也可以使用。",
    connect: "为公司连接",
    connectedBy: "{person} 于 {date} 连接。",
    empty: "尚未开启任何提供公司连接的服务。请在「服务」中开启。",
    warnTitle: "为公司连接 {service}？",
    warnEveryone:
      "连接后，公司里的每个人都可以在自己的对话中使用此 {service} 账号。",
    warnAgents: `${companyActs}行动前不会征求任何人的同意。`,
    warnAccount:
      "请使用属于公司的账号登录，不要使用你的个人账号。即使你离开公司，此连接也会保留。",
    continue: "前往 {service}",
    alsoOn: "这也会在此处开启 {service}，让大家可以连接自己的账号。",
    alsoOnCompanyOnly: "这也会在此处开启 {service}。",
    switchMoved: "{service} 在此处的开启状态已发生变化。请重新阅读后再继续。",
    noneOffered: "这里没有支持公司连接的服务。",
    disconnectBody:
      "{product} 会删除公司的 {service} 连接，任何人的对话都将无法再使用它。",
    disconnectAgents: "{count} 个共享 Synth 将立即失去此连接。",
    disconnectAgentsOne: "1 个共享 Synth 将立即失去此连接。",
    choice: {
      connecting: "对话和 Synth 可以用它做什么？",
      later:
        "选择“{choice}”后，{product} 不会让任何对话、Synth 或任务用此账号执行更多操作。你可以稍后更改。",
      set: "它设置为“{choice}”。",
      stays: "它仍然设置为“{choice}”。",
      may: "它可以做什么：{choice}",
      title: "公司的 {service}",
      question: "对话、Synth 和任务可以用它做什么？",
      without: "立即生效，适用于使用此账号的一切操作，包括私有 Synth。",
      losing: "目前有 {count} 个共享 Synth 可以执行更多操作，之后将不能。",
      losingOne: "目前有 1 个共享 Synth 可以执行更多操作，之后将不能。",
      with: "之后，所有人的对话都可以这样做，所有者选择了此项的 Synth 也可以。从下一条消息开始生效。",
      synth: {
        question: "{name} 可以用它做什么？",
        without: "立即生效。",
        with: "从下一条消息开始生效。",
        limitForAdmin: "公司的账号不允许此操作。你可以在“公司连接”中更改。",
        limit: "公司的账号不允许此操作。管理员可以更改。",
      },
      named: "{service}（“{choice}”）",
      callHeldBack:
        "有一个步骤没有使用公司的 {service}：当时它设置为“{choice}”。",
      callHeldBackBySynth:
        "有一个步骤没有使用公司的 {service}：当时它为 {name} 设置的是“{choice}”。",
    },
  },
  key: {
    enter: "输入密钥",
    title: "使用密钥为公司连接 {service}",
    intro:
      "{service} 的公司连接不支持登录方式。请在 {service} 中创建密钥并粘贴到此处。密钥会加密保存，之后不再显示。",
    save: "保存并检查",
    staysThere:
      "密钥本身在 {service} 仍然有效。如果没有其他用途，请在贵公司的 {service} 账号中将其删除。",
  },
  services: {
    heading: "服务",
    help: "只有开启的服务才能连接。关闭后，所有连接都会保留。",
    noneAvailable: "没有可用服务",
    nobody: "还没有人连接",
    notSetUp: "未设置",
    switchedOff: "已关闭",
    kept: "保留 {n} 个",
    companyOnly: "仅适用于公司",
    companyConnected: "已连接",
    companyNotConnected: "未连接",
    setup: {
      unreadable:
        "{services} 的设置无法在本系统读取，因此任何人都无法连接它们。无需重新设置。请联系 {provider} 恢复保护连接的设置。",
      "service-moved":
        "{vendor} 更改了 {services} 的连接地址。打开“更改设置”，重新输入客户端密钥，然后按“保存”。",
      needed: "完成设置后才能连接。",
      done: "{person} 于 {date} 完成设置。",
      shared: "与 {services} 共用同一设置。",
      addressChangedNoStep:
        "此安装的返回地址已更改。在 {vendor} 中更新地址前，无人可以连接 {services}。请在 {vendor} 将新的返回地址设为应用的重定向地址，然后打开“更改设置”并按“保存”。可以不填密钥。",
      addressChanged:
        "当前系统的返回地址已更改，在 {vendor} 中同步修改之前，任何人都无法连接 {services}。请按第 {step} 步在 {vendor} 中填入新的返回地址，然后打开“更改设置”并点击“保存”。密钥可以留空。",
      open: "设置",
      change: "更改设置",
      doneByProvider: "你的服务提供方于 {date} 完成设置。",
    },
    unverified: "尚未测试",
    switchLabel: "为公司开启 {service}",
    switchedOnBy: "{person} 于 {date} 开启。",
    switchedOnByProvider: "你的服务提供方于 {date} 开启。",
    offTitle: "关闭 {service}？",
    offBody:
      "将无人能连接 {service}，它的所有连接（包括公司的和每个人的）都会立即停止使用。这些连接会被保留，重新开启 {service} 后即可恢复。",
    offNone: "将无人能连接 {service}。",
    offOne:
      "将无人能连接 {service}，它的 1 个连接会立即停止使用。该连接会保留，重新开启 {service} 后即可恢复。",
    offSeveral:
      "将无人能连接 {service}，它的 {n} 个连接会立即停止使用。这些连接会保留，重新开启 {service} 后即可恢复。",
    off: "关闭",
    switchingOff: "正在关闭…",
  },
  /** The provider's app, as administrators see it under Services. */
  app: {
    ready: "可以使用。大家只需使用 {vendor} 登录。",
    trouble: "登录遇到问题？",
    useOwn: "改用自己的 {vendor} 应用",
    back: "返回简单方式",
    simpler: "有更简单的方式",
    simplerBody: "大家只需使用 {vendor} 登录。",
    everyoneStays: "所有人保持连接。",
    switch: "切换",
    switching: "正在切换…",
    switched: "已完成。现在大家只需使用 {vendor} 登录。",
    useOld: "重新使用旧的 {vendor} 应用",
    usingOld: "已完成。大家重新使用自己的 {vendor} 应用登录。",
    oldUsers: "仍有 {n} 个连接在使用旧的 {vendor} 应用。",
    oldUser: "仍有 1 个连接在使用旧的 {vendor} 应用。",
    oldUnused: "已经没有人使用旧的 {vendor} 应用。",
    remove: "移除旧应用",
    removeTitle: "移除旧的 {vendor} 应用？",
    removeSeveral:
      "仍有 {n} 个连接在使用它。它们会在约一小时内停止，每个人需要重新登录。",
    removeOne:
      "仍有 1 个连接在使用它。它会在约一小时内停止，使用者需要重新登录。",
    removeNone: "已经没有人使用它。",
    /** Ends the question at "Remove setup", where the old app is in use. */
    removeThen: "之后，大家只需使用 {vendor} 登录。",
    removeConfirm: "移除",
    removed: "旧的 {vendor} 应用已移除。",
    rowState: {
      stopped: "目前暂停新的登录。请打开“详情”。",
      ended: "目前无人可以使用。请打开“详情”。",
    },
    state: {
      stopped:
        "目前暂停新的登录。已连接的人保持连接。请向 {provider} 询问何时恢复。",
      ended: "目前不可用。所有连接都会保留。请向 {provider} 询问何时恢复。",
    },
    private: "私人 {vendor} 账号",
    privateOff: "只有工作账号可以连接。",
    privateOn: "任何 {vendor} 账号都可以连接。",
    privateTitle: "只允许工作账号？",
    privateSeveral:
      "已连接 {n} 个私人 {vendor} 账号。它们会立即停止工作。连接会保留：重新允许私人账号后即可恢复。",
    privateOne:
      "已连接 1 个私人 {vendor} 账号。它会立即停止工作。连接会保留：重新允许私人账号后即可恢复。",
    privateConfirm: "只允许工作账号",
    failed: "无法保存更改。请重试。",
    notAvailable: "目前无法登录 {vendor}。请联系 {provider}。",
    backInUse: "大家重新使用自己的 {vendor} 应用登录，因此未移除。",
  },
  setup: {
    introNoGuide:
      "公司只需设置一次。{service} 需要在公司自己的 {vendor} 账户中创建一个应用（OAuth 客户端）。创建时，请将下方的返回地址设为重定向地址，然后粘贴获得的客户端 ID 和密钥。",
    scopesNoGuide:
      "如果 {vendor} 询问应用需要哪些权限（范围），请填写：{scopes}",
    returnAddressHelpNoGuide:
      "请将此地址原样粘贴为应用的重定向地址，必须逐字一致。",
    linkNewTab: "{address}（在新标签页中打开）",
    refused:
      "{vendor} 已不再接受为 {services} 保存的客户端，因此任何人都无法连接或重新连接。请在 {vendor} 创建新客户端，然后打开“更改设置”并保存其 ID 和密钥。",
    title: "设置 {services}",
    intro:
      "此操作只需为公司完成一次。{service} 需要在公司自己的 {vendor} 账号中创建一个应用。请按以下步骤操作，然后粘贴得到的两个值。",
    returnAddress: "返回地址",
    returnAddressHelp: "请在步骤指明的位置原样粘贴，必须逐字一致。",
    copy: "复制",
    clientId: "客户端 ID",
    clientSecret: "客户端密钥",
    secretHelp: "加密保存，之后在任何地方都不会再显示。",
    secretSaved:
      "留空即可保留已保存的密钥。更换客户端 ID 时需要输入对应的密钥。",
    secretNeeded:
      "请输入客户端密钥。已保存的密钥只适用于相同的客户端 ID，此处无法使用。",
    save: "保存",
    saved: "已保存。现在可以连接 {services}。",
    remove: "移除设置",
    removeTitle: "移除 {services} 的设置？",
    removeBody:
      "在重新设置之前，任何人都无法连接 {services}。已有的连接会继续工作，直到下次续期；从那时起需要重新连接，完成新的设置后才能重新连接。",
    wait: "在 {vendor} 的更改可能需要一段时间才能生效。如果设置后立即连接失败，请稍后再试。",
  },
  return: {
    connected: "{service} 已连接。",
    connectedAs: "{service} 已以 {account} 连接。",
    reconnected: "{service} 已重新连接，原先使用它的一切都已恢复。",
    askAgain: "请重新提出你的问题以使用它。",
    failed: "{service} 未连接。",
    still: "没有任何更改。{name} 仍保持连接。",
    serviceSaid: "{service} 返回的信息：{detail}",
  },
  card: {
    reconnectTitle: "{service} 需要重新连接",
    reconnectOwn:
      "你的 {service} 连接已失效，因此未被使用。请重新连接，然后再问一次。",
    reconnectCompany:
      "公司的 {service} 连接已失效，因此未被使用。请重新连接，然后再问一次。",
    askAdmin:
      "公司的 {service} 连接已失效，因此未被使用。请联系管理员在“设置 > 连接”中重新连接。",
    done: "{service} 已重新连接。请再问一次以使用它。",
    gone: "此连接已被更改或移除。请打开“设置 > 连接”查看当前状态。",
  },
  call: {
    needsReconnectOwn:
      "未使用 {service}：你的 {service} 连接需要重新连接。请在网页版 {product} 的“设置 > 连接”中重新连接，然后再问一次。",
    askAdministrator:
      "未使用 {service}：{product} 目前无法读取你的 {service} 连接。请联系管理员。重新连接无法修复此问题，不要让对方重新连接。",
    askAdministratorSetup:
      "未使用 {service}：你的 {service} 连接需要重新连接，但管理员必须先为公司重新设置 {service}。请联系管理员。现在重新连接不会成功，暂时不要让对方重新连接。",
    needsReconnectCompany:
      "未使用 {service}：公司的 {service} 连接需要重新连接。管理员可以在网页版 {product} 的“设置 > 连接”中重新连接。",
    busy: "未使用 {service}：该连接正在续期且等待超时，因此未发送任何内容。请稍后重试。此连接无需重新连接，不要让对方重新连接。",
  },
  agent: {
    account: "公司账号：{account}",
  },
  answers: {
    leftOutAskAdmin: "如需查看，请联系管理员。",
    blockedTitle: "已被 {vendor} 阻止",
    blockedBody:
      "贵公司的 {vendor} 管理员不允许 {product} 执行此操作，因此未执行任何操作。",
    blockedAskAdmin: "如需此操作，请联系管理员。",
    approvalsWindow:
      "你在 {vendor} 选择的“始终允许”会在那里保留 90 天。如需查看或撤销，请打开 {address} 并选择 Permissions。",
    approvalsDisconnect:
      "你选择的“始终允许”会保留在 {vendor}，直到你在 {address} 将其删除，或保留 90 天。",
    companyActs,
    approvalsCompany:
      "{vendor} 可能会要求提出请求的人先批准某项操作，例如发送邮件，每次都会询问。无人在场时，此类操作不会执行。",
  },
  question: {
    loadFailed: "无法加载服务的最新状态。",
    waiting: "正在等待 {name} 回答 {vendor} 的问题。",
    title: "{vendor} 请你先确认",
    attribution: "以下内容由 {vendor} 提供，你的回答将发送给 {vendor}。",
    more: "更多选项",
    sending: "请稍候…",
    allowedOnce: "你仅允许了这一次。",
    allowedAlways: "你已允许，并选择了“{choice}”。{vendor} 不会再为此询问你。",
    declined: "你没有允许，因此没有执行任何操作。",
    chose: "你选择了“{choice}”。",
    heldBack,
    unsure:
      "尚不清楚你的回答是否已送达 {service}。请先在该服务中确认，再重试。",
    expired:
      "{vendor} 的问题已过期，因此没有执行任何操作。如仍需要，请重新提出。",
    companyMember:
      "这是公司的 {service}，所有人的聊天都会使用它。只有管理员可以始终允许。",
    companyAdmin:
      "这是公司的 {service}，所有人的聊天都会使用它。如果你选择始终允许，{vendor} 将不再询问任何使用它的人。",
  },
};

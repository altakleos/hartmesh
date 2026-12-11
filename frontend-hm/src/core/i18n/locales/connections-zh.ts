import { connectionRefusalsZh } from "./connection-refusals";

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
    callRefused: {
      "not-granted": "未使用 {person} 的 {service}：它已对 {name} 关闭。",
      "not-requester":
        "未使用 {person} 的 {service}：只有当本人发送消息时，{name} 才会使用其个人连接。",
      "account-off": "未使用 {person} 的 {service}：{person} 的账号已停用。",
      removed: "未使用 {person} 的 {service}：它已断开连接。",
      "switched-off":
        "未使用 {person} 的 {service}：管理员已为公司关闭 {service}。",
      "no-longer-offered":
        "未使用 {person} 的 {service}：{product} 已不再提供 {service}。",
      busy: "未使用 {person} 的 {service}：该连接正在续期且等待超时，因此未发送任何内容。请稍后重试。",
      other:
        "{person} 的 {service} 没有返回 {name} 可用的结果。请先检查该服务，再重试。",
    },
    ownCallRefused: {
      "not-granted": "未使用 你的 {service}：它已对 {name} 关闭。",
      "not-requester":
        "未使用 你的 {service}：只有当本人发送消息时，{name} 才会使用其个人连接。",
      "account-off": "未使用 你的 {service}：你的账号已停用。",
      removed: "未使用 你的 {service}：它已断开连接。",
      "switched-off": "未使用 你的 {service}：管理员已为公司关闭 {service}。",
      "no-longer-offered":
        "未使用 你的 {service}：{product} 已不再提供 {service}。",
      busy: "未使用 你的 {service}：该连接正在续期且等待超时，因此未发送任何内容。请稍后重试。",
      other:
        "你的 {service} 没有返回 {name} 可用的结果。请先检查该服务，再重试。",
    },
  },
  refusals: connectionRefusalsZh,
  suggest: {
    line: "建议连接 {service}",
    title: "连接 {service}？",
    body: "{service} 可以帮上忙。连接你自己的 {service} 账号，然后再问一次。",
    notNow: "暂不",
    connected: "{service} 已连接。请再问一次以使用它。",
    unavailable: "目前无法连接 {service}。",
  },
  byAddress: {
    reservedName: "此名称已留给上方列表中的服务，或以 my_ 开头。请换一个名称。",
    heading: "按地址添加",
    help: "适用于上方列表以外的服务：输入其 MCP 服务器地址和令牌。你在这里添加的连接，所有人的对话都可以使用。列表中的服务请改用“连接”。",
  },
  state: {
    connected: "已连接",
    needsReconnect: "需要重新连接",
    switchedOff: "已被管理员关闭",
    beingSetUp: "正在设置",
    noLongerOffered: "已不再提供",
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
    noLongerOfferedHelp:
      "{product} 已不再提供 {service}，因此不会使用此连接。你只能断开它。",
  },
  section: "连接",
  page: {
    title: "连接",
    description:
      "连接你工作中使用的服务，{product} 就能在你的对话、自定义智能体以及你为其开启这些连接的每个 Synth 中替你使用它们。你在服务自己的页面登录，无需在这里输入密码。",
  },
  category: {
    "mail-and-calendar": "邮件和日历",
    crm: "客户和销售",
    documents: "文档和笔记",
    projects: "项目和任务",
    design: "设计",
    payments: "付款",
    marketing: "营销",
  },
  sheets: {
    done: "完成",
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
    removeAtGoogle:
      "在此断开连接后，你的另一个 Google 连接仍然可用。从你的 Google 账号中移除 {product}，会同时撤销对该账号的 Gmail 和 Google 日历的访问权限。",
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
  limits: {
    gmail: {
      company:
        "公司的 Gmail 连接可以读取邮件、添加标签和撰写草稿，但不能发送、回复或转发。",
      sharedSynth: "在 {name} 中，你的 Gmail 连接不能发送、回复或转发邮件。",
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
    connectedBy: "{person} 于 {date} 连接",
    empty: "尚未开启任何提供公司连接的服务。请在「服务」中开启。",
    warnTitle: "为公司连接 {service}？",
    warnEveryone:
      "连接后，公司里的每个人都可以在自己的对话中使用此 {service} 账号。",
    warnAgents:
      "所有者为其开启此连接的每个 Synth 都会以此账号行事，即使无人在场也是如此。行动前不会征求任何人的同意。",
    warnAccount:
      "请使用属于公司的账号登录，不要使用你的个人账号。即使你离开公司，此连接也会保留。",
    continue: "前往 {service}",
    disconnectBody:
      "{product} 会删除公司的 {service} 连接，任何人的对话都将无法再使用它。",
    removeAtGoogle:
      "在此断开连接后，另一个 Google 连接仍然可用。如需在 Google 撤销授权，请联系为公司连接 {service} 时使用的 Google 账号的持有人，让其从该账号中移除 {product}。这会同时撤销对该账号的 Gmail 和 Google 日历的访问权限。",
    disconnectAgents: "{count} 个 Synth 将立即失去此连接。",
    disconnectAgentsOne: "1 个 Synth 将立即失去此连接。",
  },
  key: {
    enter: "输入密钥",
    title: "使用密钥为公司连接 {service}",
    intro:
      "{service} 的公司连接不支持登录方式。请在 {service} 中创建密钥并粘贴到此处。密钥会加密保存，之后不再显示。",
    save: "保存并检查",
    stripe: {
      api_keyHelp:
        "在 Stripe 控制台中为 {product} 创建智能体 API 密钥并粘贴到此处。自 2027 年 1 月 11 日起，Stripe 只接受智能体密钥。",
    },
    highlevel: {
      tokenHelp:
        "在 HighLevel 中为要连接的子账户创建私有集成，并将其令牌粘贴到此处。",
      location_idHelp: "要连接的 HighLevel 位置（子账户）的 ID。",
    },
  },
  services: {
    heading: "服务",
    help: "只有开启服务后才能连接它。关闭服务会立即停用它的所有连接，包括公司的和每个人的，但会保留这些连接；重新开启后即可恢复。",
    kinds: {
      both: "适用于个人和公司",
      personal: "仅适用于个人",
      company: "仅适用于公司",
      companyKey: "公司连接需使用密钥",
    },
    setup: {
      ready: "已就绪",
      registers: "首次有人连接时会自动完成设置。",
      registered: "已自动完成设置",
      unreadable:
        "{services} 的设置无法在本系统读取，因此任何人都无法连接它们。无需重新设置。请联系 {provider} 恢复保护连接的设置。",
      "service-moved":
        "{vendor} 更改了 {services} 的连接地址。打开“更改设置”，重新输入客户端密钥，然后按“保存”。",
      needed:
        "需要完成设置后才能连接。在此之前，尚未连接此服务的其他人看不到它。",
      done: "{person} 于 {date} 完成设置",
      addressChanged:
        "当前系统的返回地址已更改，在 {vendor} 中同步修改之前，任何人都无法连接 {services}。请按第 {step} 步在 {vendor} 中填入新的返回地址，然后打开“更改设置”并点击“保存”。密钥可以留空。",
      shared: "与 {services} 共用同一设置。",
      open: "设置",
      change: "更改设置",
      doneByProvider: "你的服务提供方于 {date} 完成设置",
    },
    unverified: "未经验证，仅供测试。",
    switchLabel: "为公司开启 {service}",
    switchedOnBy: "{person} 于 {date} 开启",
    switchedOnByProvider: "你的服务提供方于 {date} 开启",
    offTitle: "关闭 {service}？",
    offBody:
      "将无人能连接 {service}，它的所有连接（包括公司的和每个人的）都会立即停止使用。这些连接会被保留，重新开启 {service} 后即可恢复。",
    off: "关闭",
  },
  setup: {
    refused:
      "{vendor} 不再接受为 {services} 保存的客户端，因此任何人都无法连接或重新连接它们。请按“更改设置”中的步骤在 {vendor} 中重新创建客户端，并保存它的 ID 和密钥。",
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
    wait: "{vendor} 的更改可能需要几分钟到几小时才能生效。如果设置后立即连接失败，请稍后再试。",
    google: {
      "1": "打开 console.cloud.google.com，使用公司 Google Workspace 账号登录。新建一个属于公司组织的项目。",
      "2": "在项目的 API 库中逐一启用以下各项：gmail.googleapis.com、gmailmcp.googleapis.com、calendar-json.googleapis.com、calendarmcp.googleapis.com。",
      "3": "打开 **Google Auth Platform**，进入 **Branding**，点击 **Get Started**。应用名称填写 {product}，支持邮箱填写你的邮箱。在 **Audience** 中选择 **Internal**。",
      "4": "打开 **Data Access**，逐一添加以下范围，然后保存：{scopes}",
      "5": "打开 **Clients**，点击 **Create Client**。选择 **Web application**，名称填写 {product}。在 **Authorized redirect URIs** 中原样添加下方的返回地址。勾选 **Use this client for an AI-powered agent**。然后创建。",
      "6": "Google 现在会显示客户端 ID 和客户端密钥。请将两者复制到下方字段中。Google 只会显示这一次密钥。",
      "7": "Google Workspace 管理员打开 admin.google.com，依次进入 **Security** > **Access and data control** > **API controls**，选择 **Trust internal apps**，或将 {product} 客户端标记为 **Trusted**。否则无法连接 Gmail。",
      note: "只有公司 Google Workspace 内的账号可以连接。若六个月无人使用，Google 会自动删除该客户端，届时需要重新设置。",
    },
    hubspot: {
      "1": "登录公司的 HubSpot 账号。在主导航中点击 **Development**，然后在左侧栏点击 **MCP Connectors**。",
      "2": "点击 **Create MCP connector**。**Name** 填写 {product}。**Redirect URL** 原样粘贴下方的返回地址。点击 **Create**。",
      "3": "HubSpot 会打开该连接器的页面。请将 **Client ID** 和 **Client secret** 复制到下方字段中。",
      note: "大家登录时会选择要连接的 HubSpot 账号。请提醒他们选择公司的账号。",
    },
  },
  return: {
    connected: "{service} 已连接。",
    connectedAs: "{service} 已以 {account} 连接。",
    reconnected: "{service} 已重新连接，原先使用它的一切都已恢复。",
    askAgain: "请重新提出你的问题以使用它。",
    failed: "{service} 未连接。",
    serviceSaid: "{service} 返回的信息：{detail}",
  },
  mark: "有 {count} 个连接需要重新连接",
  markOne: "有 1 个连接需要重新连接",
  markForAdmin: "有 {count} 个连接或设置需要你处理",
  markForAdminOne: "有 1 个连接或设置需要你处理",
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
};

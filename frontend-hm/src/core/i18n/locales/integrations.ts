type IntegrationCopy = {
  title: string;
  description: string;
  refresh: string;
  install: string;
  reinstall: string;
  installing: string;
  ready: string;
  pending: string;
  available: string;
  unavailable: string;
  connected: string;
  loadFailed: string;
  adminRequired: string;
  lark: {
    title: string;
    description: string;
    skillPack: string;
    gatewayCli: string;
    auth: string;
    sandboxRuntime: string;
    sandboxRuntimeInitContainer: string;
    sandboxRuntimeBroker: string;
    sandboxRuntimeGatewayDownload: string;
    sandboxRuntimeNotReady: string;
    notInstalled: string;
    skillsInstalled: (installed: number, expected: number) => string;
    installedVersion: (version: string) => string;
    updateAvailable: (version: string) => string;
    runtimeVersionMismatch: string;
    authNotConfigured: string;
    authConfigured: string;
    authConfiguredFor: (user: string) => string;
    connect: string;
    authStarting: string;
    checkingConnection: string;
    connectedAction: string;
    requestPermissions: string;
    alreadyConnected: string;
    changeAppButton: string;
    changeAppTitle: string;
    changeAppDescription: string;
    changeAppIdLabel: string;
    changeAppSecretLabel: string;
    changeAppAuthResetNote: string;
    changeAppSubmit: string;
    changeAppReRegister: string;
    changeAppSwitched: string;
    brandFeishu: string;
    brandLark: string;
    connectionStarted: string;
    connectionReady: string;
    authStarted: string;
    authorizationStillPending: string;
    permissionTitle: string;
    permissionDescription: string;
    authDomains: Record<
      | "approval"
      | "apps"
      | "attendance"
      | "base"
      | "calendar"
      | "contact"
      | "docs"
      | "drive"
      | "event"
      | "im"
      | "mail"
      | "markdown"
      | "mindnotes"
      | "minutes"
      | "note"
      | "okr"
      | "sheets"
      | "slides"
      | "task"
      | "vc"
      | "wiki"
      | "all",
      { label: string; description: string }
    >;
    customScopeLabel: string;
    customScopePlaceholder: string;
    customScopeDescription: string;
    openConnectionLinkTitle: string;
    openConnectionLinkDescription: string;
    openAuthLinkTitle: string;
    openAuthLinkDescription: string;
    waitingAuthTitle: string;
    waitingAuthDescription: string;
    openAuthLink: string;
    copyAuthLink: string;
    completeAuth: string;
    continueAuth: string;
    preparingAuthorization: string;
    completingAuth: string;
    authExpiresIn: (seconds: number) => string;
    installingTitle: string;
    installingDescription: string;
    installNextTitle: string;
    installNextDescription: string;
    cliNextTitle: string;
    cliNextDescription: string;
    configuredTitle: string;
    configuredDescription: string;
    connectedTitle: string;
    connectedDescription: string;
    authNextTitle: string;
    authNextDescription: string;
  };
};

export function integrationsEn(product: string): IntegrationCopy {
  return {
    title: "Integrations",
    description:
      "Connect third-party tools and work platforms so agents can use them directly.",
    refresh: "Refresh",
    install: "Install",
    reinstall: "Reinstall",
    installing: "Installing...",
    ready: "Ready",
    pending: "Pending",
    available: "Available",
    unavailable: "Unavailable",
    connected: "Connected",
    loadFailed: "Failed to load integration status",
    adminRequired: "Admin privileges are required to install integrations.",
    lark: {
      title: "Lark / Feishu CLI",
      description:
        "Install the official Lark/Feishu agent skills and let agents use Lark after authorization.",
      skillPack: "Skill pack",
      gatewayCli: "Gateway CLI",
      auth: "Auth",
      sandboxRuntime: "Sandbox runtime",
      sandboxRuntimeInitContainer: "Provisioned by init container",
      sandboxRuntimeBroker: "Provisioned by broker sidecar",
      sandboxRuntimeGatewayDownload: "Provisioned by Gateway",
      sandboxRuntimeNotReady:
        "Not ready — lark-cli may be missing at chat time",
      notInstalled: "Not installed",
      skillsInstalled: (installed, expected) =>
        `${installed}/${expected} skills installed`,
      installedVersion: (version) => `Installed: ${version}`,
      updateAvailable: (version) =>
        `Update available: ${version} — admin reinstall updates the managed Gateway CLI and skill pack`,
      runtimeVersionMismatch:
        "Skill pack version differs from the Gateway runtime lark-cli; admin reinstall attempts to update the managed Gateway CLI and realign the skill pack",
      authNotConfigured: "Not connected",
      authConfigured: "Credentials configured (not live-verified)",
      authConfiguredFor: (user) =>
        `${user} · credentials configured (not live-verified)`,
      connect: "Connect Lark",
      authStarting: "Opening connection link...",
      checkingConnection: "Checking connection...",
      connectedAction: "Reconnect Lark",
      requestPermissions: "Request permissions",
      alreadyConnected:
        "Lark is already connected. If authorization expires, refresh the status and reconnect.",
      changeAppButton: "Change Lark app",
      changeAppTitle: "Switch to a different Lark app",
      changeAppDescription: `Point your ${product} account at a different Lark/Feishu app. This only affects your account; other users are not changed.`,
      changeAppIdLabel: "App ID",
      changeAppSecretLabel: "App Secret",
      changeAppAuthResetNote:
        "Switching revokes the previous app's authorization. You will authorize the new app next.",
      changeAppSubmit: "Switch app",
      changeAppReRegister: "Re-register in browser",
      changeAppSwitched:
        "Lark app switched. Reconnect to authorize the new app.",
      brandFeishu: "Feishu",
      brandLark: "Lark",
      connectionStarted: "Connection link opened",
      connectionReady: "Connection is ready. Opening authorization...",
      authStarted: `Authorization page opened. ${product} will detect completion automatically.`,
      authorizationStillPending: `Authorization is not complete yet. Finish it in the browser; ${product} keeps checking automatically. You can click "I completed authorization" if the page does not update.`,
      permissionTitle: "Authorization scope",
      permissionDescription: `By default, ${product} only completes the base sign-in and does not request any business permissions. Select the domains you need here; connected users can re-authorize to add more (scopes accumulate).`,
      authDomains: {
        calendar: {
          label: "Calendar",
          description: "Events, free/busy, RSVP, and meeting-room scheduling.",
        },
        im: {
          label: "Messenger",
          description:
            "Send/reply messages, manage group chats, search history, download media.",
        },
        docs: {
          label: "Docs",
          description: "Create, read, update, and search documents.",
        },
        drive: {
          label: "Drive",
          description:
            "Upload/download files, search docs & wiki, manage comments.",
        },
        sheets: {
          label: "Sheets",
          description: "Read, write, append, find, and export spreadsheets.",
        },
        base: {
          label: "Base",
          description:
            "Bitable tables, fields, records, views, dashboards, and workflows.",
        },
        wiki: {
          label: "Wiki",
          description: "Knowledge spaces, nodes, and wiki documents.",
        },
        task: {
          label: "Tasks",
          description: "Tasks, task lists, subtasks, comments, and reminders.",
        },
        mail: {
          label: "Mail",
          description:
            "Browse, search, read, send, reply, forward, and manage drafts.",
        },
        vc: {
          label: "Meetings",
          description: "Meeting records, minutes artifacts, and recordings.",
        },
        minutes: {
          label: "Minutes",
          description: "Meeting minutes content and transcripts.",
        },
        note: {
          label: "Notes",
          description: "Meeting notes and related content.",
        },
        slides: {
          label: "Slides",
          description: "Presentations and slide content.",
        },
        markdown: {
          label: "Markdown",
          description:
            "Create, fetch, patch, and overwrite Drive-native .md files.",
        },
        mindnotes: {
          label: "Mind notes",
          description: "Mind notes content.",
        },
        contact: {
          label: "Contacts",
          description: "Look up users by name/email/phone and read profiles.",
        },
        approval: {
          label: "Approval",
          description:
            "Query and act on approval tasks; cancel and CC instances.",
        },
        attendance: {
          label: "Attendance",
          description: "Query personal attendance check-in records.",
        },
        okr: {
          label: "OKR",
          description:
            "Objectives, key results, alignments, indicators, and progress.",
        },
        event: {
          label: "Events",
          description: "Subscribe to and consume real-time platform events.",
        },
        apps: {
          label: "Apps",
          description:
            "Create Spark/Miaoda apps, publish sites, and manage access scope.",
        },
        all: {
          label: "All",
          description:
            "Request every business domain supported by lark-cli. Use this only when the missing permission is unclear.",
        },
      },
      customScopeLabel: "Exact OAuth scope",
      customScopePlaceholder: "For example calendar:calendar.event:read",
      customScopeDescription:
        "Advanced: if an error reports a missing scope, paste it here. Examples: calendar:calendar.event:read, calendar:calendar.free_busy:read.",
      openConnectionLinkTitle: "Continue connecting Lark",
      openConnectionLinkDescription:
        "The first connection needs one browser confirmation from Lark. Open the link below and finish the prompt, then return here to continue authorization.",
      openAuthLinkTitle: "Authorize Lark in your browser",
      openAuthLinkDescription: `Open the link below to authorize. ${product} keeps checking automatically and will save the connection after approval.`,
      waitingAuthTitle: "Waiting for Lark authorization",
      waitingAuthDescription: `Finish authorization in the browser page that just opened. ${product} will update this panel automatically; the button below is only a fallback.`,
      openAuthLink: "Open link",
      copyAuthLink: "Copy link",
      completeAuth: "I completed authorization",
      continueAuth: "I completed browser confirmation, continue",
      preparingAuthorization: "Preparing authorization...",
      completingAuth: "Checking...",
      authExpiresIn: (seconds) =>
        `This link expires in about ${seconds} seconds.`,
      installingTitle: "Installing official skill pack",
      installingDescription:
        "This usually finishes within 30 seconds; slower networks may take about 1 minute. The status refreshes automatically when installation completes.",
      installNextTitle: "Install the official skill pack first",
      installNextDescription:
        "After installation, /lark-doc, /lark-im, /lark-sheets and related skills appear in the skill index.",
      cliNextTitle: "Install Gateway CLI",
      cliNextDescription:
        "The skill pack is installed, but the Gateway cannot find lark-cli. Admin reinstall attempts to download the managed Gateway CLI; offline deployments can use an image with @larksuite/cli built in.",
      configuredTitle: "Lark credentials are configured locally",
      configuredDescription:
        "Credentials are present, but their current validity has not been checked with Lark. Reconnect to refresh and live-verify authorization.",
      connectedTitle: "Lark authorization is live-verified",
      connectedDescription:
        "The current user's authorization was verified with Lark during this connection flow. Reconnect whenever you need to refresh it or add permissions.",
      authNextTitle: "Complete browser authorization next",
      authNextDescription: `Click “Connect Lark”; ${product} checks the current status first and opens browser authorization only when disconnected or expired.`,
    },
  };
}

export function integrationsZh(product: string): IntegrationCopy {
  return {
    title: "集成",
    description: "连接第三方工具和办公生态，让 Agent 能直接使用对应能力。",
    refresh: "刷新",
    install: "安装",
    reinstall: "重新安装",
    installing: "安装中...",
    ready: "就绪",
    pending: "待处理",
    available: "可用",
    unavailable: "不可用",
    connected: "已连接",
    loadFailed: "加载集成状态失败",
    adminRequired: "需要管理员权限才能安装集成。",
    lark: {
      title: "Lark / 飞书 CLI",
      description:
        "安装官方 Lark/Feishu Agent Skills，并在授权后让 Agent 直接使用飞书能力。",
      skillPack: "技能包",
      gatewayCli: "Gateway CLI",
      auth: "授权",
      sandboxRuntime: "沙箱运行时",
      sandboxRuntimeInitContainer: "由 init container 提供",
      sandboxRuntimeBroker: "由 broker sidecar 提供",
      sandboxRuntimeGatewayDownload: "由 Gateway 提供",
      sandboxRuntimeNotReady: "未就绪 —— 对话时 lark-cli 可能不可用",
      notInstalled: "尚未安装",
      skillsInstalled: (installed, expected) =>
        `已安装 ${installed}/${expected} 个技能`,
      installedVersion: (version) => `已安装版本：${version}`,
      updateAvailable: (version) =>
        `有新版本：${version} —— 管理员重新安装会更新 managed Gateway CLI 和技能包`,
      runtimeVersionMismatch:
        "技能包版本与 Gateway 运行时 lark-cli 不一致；管理员重新安装会尝试更新 managed Gateway CLI 并重新对齐技能包",
      authNotConfigured: "尚未连接",
      authConfigured: "凭证已配置（未实时验证）",
      authConfiguredFor: (user) => `${user} · 凭证已配置（未实时验证）`,
      connect: "连接飞书",
      authStarting: "正在打开连接链接...",
      checkingConnection: "正在检查连接状态...",
      connectedAction: "重新连接飞书",
      requestPermissions: "申请新权限",
      alreadyConnected:
        "飞书已连接，无需重复授权。如果授权已过期，刷新状态后可重新连接。",
      changeAppButton: "切换飞书 Bot",
      changeAppTitle: "切换到其他飞书 App",
      changeAppDescription: `把你的 ${product} 账号指向另一个 Lark/飞书 App。只影响你自己的账号，不影响其他用户。`,
      changeAppIdLabel: "App ID",
      changeAppSecretLabel: "App Secret",
      changeAppAuthResetNote: "切换时会撤销旧 App 的授权，随后需要授权新 App。",
      changeAppSubmit: "切换 App",
      changeAppReRegister: "在浏览器重新注册",
      changeAppSwitched: "已切换飞书 App。请重新连接以授权新 App。",
      brandFeishu: "飞书",
      brandLark: "Lark",
      connectionStarted: "连接链接已打开",
      connectionReady: "连接准备已完成，正在打开授权链接",
      authStarted: `授权页已打开，${product} 会自动检测授权结果。`,
      authorizationStillPending: `还没有检测到授权完成。请在浏览器完成授权；${product} 会继续自动检测。如果页面没有更新，可点击“我已完成授权”。`,
      permissionTitle: "授权范围",
      permissionDescription:
        "默认只完成基础登录，不会申请任何业务权限。按需在这里勾选要授权的业务域；已连接用户可以重新授权继续追加（scope 会累积）。",
      authDomains: {
        calendar: {
          label: "日历",
          description: "日程、忙闲、日程回复与会议室预定。",
        },
        im: {
          label: "消息",
          description: "收发/回复消息、管理群聊、搜索记录、下载媒体。",
        },
        docs: {
          label: "文档",
          description: "创建、读取、编辑和搜索云文档。",
        },
        drive: {
          label: "云空间",
          description: "上传/下载文件、搜索文档与知识库、管理评论。",
        },
        sheets: {
          label: "电子表格",
          description: "读取、写入、追加、查找和导出电子表格。",
        },
        base: {
          label: "多维表格",
          description: "多维表格的表、字段、记录、视图、仪表盘与工作流。",
        },
        wiki: {
          label: "知识库",
          description: "知识空间、节点与知识库文档。",
        },
        task: {
          label: "任务",
          description: "任务、清单、子任务、评论与提醒。",
        },
        mail: {
          label: "邮件",
          description: "浏览、搜索、阅读、发送、回复、转发与管理草稿。",
        },
        vc: {
          label: "视频会议",
          description: "会议记录、纪要产物与录制。",
        },
        minutes: {
          label: "妙记",
          description: "会议纪要内容与逐字稿。",
        },
        note: {
          label: "笔记",
          description: "会议笔记及相关内容。",
        },
        slides: {
          label: "幻灯片",
          description: "演示文稿与幻灯片内容。",
        },
        markdown: {
          label: "Markdown",
          description: "创建、获取、局部修改和覆盖云盘原生 .md 文件。",
        },
        mindnotes: {
          label: "思维笔记",
          description: "思维笔记内容。",
        },
        contact: {
          label: "通讯录",
          description: "按姓名/邮箱/电话查用户并读取资料。",
        },
        approval: {
          label: "审批",
          description: "查询和处理审批任务、撤销与抄送实例。",
        },
        attendance: {
          label: "考勤",
          description: "查询个人考勤打卡记录。",
        },
        okr: {
          label: "OKR",
          description: "目标、关键结果、对齐、指标与进展。",
        },
        event: {
          label: "实时事件",
          description: "订阅并消费平台实时事件。",
        },
        apps: {
          label: "妙搭应用",
          description: "创建 Spark/妙搭应用、发布站点并管理可见范围。",
        },
        all: {
          label: "全部",
          description:
            "申请 lark-cli 支持的全部业务域权限。仅在不确定缺哪个权限时使用。",
        },
      },
      customScopeLabel: "具体 OAuth scope",
      customScopePlaceholder: "例如 calendar:calendar.event:read",
      customScopeDescription:
        "高级用法：如果错误里给出了缺失 scope，可直接填在这里。例如 calendar:calendar.event:read、calendar:calendar.free_busy:read。",
      openConnectionLinkTitle: "继续完成飞书连接",
      openConnectionLinkDescription:
        "首次连接需要在浏览器里完成一次飞书确认。打开下面的链接按提示完成；完成后回到这里继续授权。",
      openAuthLinkTitle: "在浏览器中完成飞书授权",
      openAuthLinkDescription: `打开下面的链接完成授权。${product} 会持续自动检测，并在授权通过后保存连接状态。`,
      waitingAuthTitle: "等待飞书授权完成",
      waitingAuthDescription: `请在刚打开的浏览器页面完成授权。${product} 会自动更新这里的状态；下方按钮只是兜底操作。`,
      openAuthLink: "打开链接",
      copyAuthLink: "复制链接",
      completeAuth: "我已完成授权",
      continueAuth: "我已完成浏览器确认，继续授权",
      preparingAuthorization: "正在准备授权...",
      completingAuth: "确认中...",
      authExpiresIn: (seconds) => `链接将在约 ${seconds} 秒后过期。`,
      installingTitle: "正在安装官方技能包",
      installingDescription:
        "通常 30 秒内完成，网络较慢时可能需要约 1 分钟。安装完成后会自动刷新状态。",
      installNextTitle: "先安装官方技能包",
      installNextDescription:
        "安装后，/lark-doc、/lark-im、/lark-sheets 等技能会出现在技能索引中。",
      cliNextTitle: "需要安装 Gateway CLI",
      cliNextDescription:
        "技能包已安装，但 Gateway 找不到 lark-cli。管理员重新安装集成会尝试下载 managed Gateway CLI；离线部署可使用内置 @larksuite/cli 的镜像。",
      configuredTitle: "飞书凭证已在本地配置",
      configuredDescription:
        "当前只确认本地存在凭证，尚未向飞书实时验证有效性。重新连接可刷新并实时验证授权。",
      connectedTitle: "飞书授权已实时验证",
      connectedDescription:
        "本次连接流程已向飞书验证当前用户授权。需要刷新授权或追加权限时，可重新连接。",
      authNextTitle: "下一步完成浏览器授权",
      authNextDescription: `点击“连接飞书”后，${product} 会先检查当前状态；未连接或授权过期时会拉起浏览器授权。`,
    },
  };
}

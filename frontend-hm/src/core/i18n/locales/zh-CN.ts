import { DEFAULT_PRODUCT_NAME } from "@/core/product";

import { connectionsZh } from "./connections-zh";
import type { synthSettingsEnUS, workspaceFilesEnUS } from "./en-US";
import type { Translations } from "./types";

export function createZhCN(product: string): Translations {
  const storageWait = (provider: string | null) =>
    provider
      ? `在 ${provider} 修复前，对话可以继续，但无法使用文件。`
      : "修复前，对话可以继续，但无法使用文件。";
  return {
    connections: connectionsZh,
    people: {
      you: "你",
      youInline: "你",
      formerNamed: (person) => `${person}（已停用）`,
      former: "一位前同事",
      unknown: "一位同事",
    },
    attention: {
      navCount: (pending) => `${pending} 条等待你回复`,
      waitingOwner: (name) => `${name} 无所有者，它的问题会等待下一位所有者。`,
      title: "关注事项",
      pending: "需要你的输入",
      answered: "等待核查",
      all: "共享请求",
      empty: "此视图暂无请求。",
      unavailable: "当前部署或权限不支持关注事项。",
      notice: (name) =>
        `回复会被保存，但不会启动任何工作。要让 ${name ?? "该 Synth"} 继续，请打开任务并点击“恢复执行”。`,
      question: "问题",
      reason: "原因",
      expected: "预期回复",
      information: "信息",
      decision: "决定",
      review: "结果审核",
      create: "请求人类输入",
      purpose: "用途",
      choices: "选项（可选，每行一个）",
      shared: (name) => `共享给 ${name} 的每个人都可以阅读问题和回复。`,
      send: "提交回复",
      supplied: "已提供信息",
      cannot_provide: "无法提供",
      text: "回复",
      choice: "选项",
      disposition: "回复类型",
      read: "标记已读",
      readNotice: "阅读不会解决此请求。",
      history: "请求历史",
      responses: "人类回复",
      withdraw: "撤回请求",
      note: "决定或撤回原因",
      decide: "记录正式决定",
      accept: "接受结果陈述",
      ack: "我已审核此确切结果陈述及回复。尚未核查来源的当前内容。",
      refresh: "刷新",
      reset: "放弃过期表单并重新加载",
      stale: "请求已更改。回复前请检查当前问题。",
      retry: "重试原提交",
      unconfirmed: "尚未确认是否已保存。请重试相同的提交；不会重复保存。",
      saved: "已保存",
      closed: "已关闭",
      back: "上一页",
      next: "下一页",
      openWork: "打开任务",
      file: "现有文件引用",
      space: "存储空间",
      path: "相对文件路径",
      fileNotice: (name) =>
        `引用指向${name}已经拥有的文件；不会将文件交给${name}。请先通过${name}的文件标签页或与${name}的对话附件交付文件，再在这里引用。`,
      requestLink: "在关注事项中查看请求",
      unchecked: "尚未核查文件当前内容。",
      noAssessment: (name) =>
        `回复已保存。要让${name}使用此回复，请打开任务并点击恢复。`,
      outcome: "已报告的结果陈述",
      state: "请求状态",
      activity: "最近活动",
      sources: "来源引用",
      noPermission: "你没有查看请求的权限。",
      unavailableStill: (name) =>
        `你仍然可以阅读问题并回复。回复会一直保留，直到 ${name ?? "Synth"} 可以再次工作。`,
      loadError: "无法加载请求。请检查连接并刷新。",
      emptyPending:
        "没有需要你处理的事项。当 Synth 需要你提供文件、信息或决定时，问题会显示在这里。",
      savedAt: (time) => `已于${time}保存。`,
      readCurrent: "你已阅读最新版本。",
      readStale: "阅读后已有更改。",
      sourceUnavailable: "你已无法访问此文件。",
      closedReason: {
        resolved: "已回答并检查",
        superseded: "已由新问题替代",
        withdrawn: "已撤回",
      },
      event: {
        create: "已提问",
        respond: "已回复",
        route: "接收人已更改",
        withdraw: "问题已撤回",
        assess: "回复已检查",
        decide: "已记录决定",
        accept: "已接受结果",
        edit: "已关闭：任务已编辑",
        cancel: "已关闭：任务已撤回",
        reopen: "已关闭：任务已重新开放",
        changes_requested: "已关闭：已要求更改",
        reconcile_mandate: "已按更新后的职责说明检查",
        other: "已更新",
      },
    },
    assignmentCard: {
      title: (name) => `${name} 提议的任务`,
      deadline: "提及的截止时间",
      note: (name) =>
        `此提议来自与 ${name} 的 Telegram 对话，请在那里确认或放弃。此消息没有保存或启动任务。已确认的任务会显示在任务标签页。`,
      audience: (name) =>
        `共享给 ${name} 的每个人都将看到此任务及其备注和结果。这里提到的本对话文件会被复制到任务中。`,
      audiencePrivate: "这里提到的本对话文件会被复制到任务中。",
    },
    agentWork: {
      stopPending: (name) => `正在停止${name}的工作，可能需要一分钟。`,
      stopNothing: (name) => `没有需要停止的工作：${name}已经停止处理此任务。`,
      stopFailed: "无法停止工作，请重试。",
      reconcileAttempt: "手动关闭此工作",
      containmentReceipt: (name) => `关闭${name}工作环境的更改`,
      containmentNotice: (name) =>
        `仅在工作持续未确认时使用。此操作记录${name}的工作环境已关闭，不会将工作标为完成，也不会重新启动${name}。`,
      responsibilities: "职责",
      currentWork: "本页当前工作",
      needsInput: "本页待关注工作",
      recentOutcomes: "本页近期结果",
      activate: "执行此工作",
      resume: "恢复执行",
      recoverActivation: "再次尝试启动",
      execution: (name) => `${name}的工作`,
      openConversation: "打开任务的对话",
      candidate: "完成报告正在等待确认；尚未提交审核。",
      uncertain: (name) =>
        `${name}的最后一步没有返回结果。正在安全关闭${name}的工作环境，通常不到一分钟。`,
      suggestion: "建议的后续工作",
      delegateSuggestion: "准备委派",
      attemptStatus: {
        starting: "正在启动",
        running: "正在工作",
        stopping: "正在停止…",
        uncertain: "正在确认发生了什么",
        succeeded: "已结束",
        failed: "失败",
        cancelled: "已停止",
        contained: "已中断",
        notStarted: "未启动",
        noResult: "结束但没有结果",
      },
      resetResponse: "为当前记录重置回复",
      replaceUnavailable: "替换引用列表，包括删除不可访问的引用。",
      title: "任务",
      recordsOnly: (name) =>
        `保存任务不会启动工作。点击“执行此工作”或“恢复”后，${name}才开始工作。`,
      reviewRequired: "要求人工审核",
      responsibility: "职责",
      objective: "目标",
      criteria: "成功标准",
      priority: "优先级",
      due: "截止时间（本地时间；不会自动启动）",
      delegate: "添加任务",
      sharedNotice: (name) =>
        `共享给 ${name} 的每个人都可以看到每个任务及其备注、问题、回答、结果和文件。请只写你愿意共享的内容。`,
      empty: "暂无任务。",
      open: "待处理",
      blocked: "受阻",
      submitted: "待审核",
      completed: "已完成",
      cancelled: "已取消",
      low: "低",
      normal: "普通",
      high: "高",
      urgent: "紧急",
      edit: "编辑任务",
      save: "保存任务",
      cancelEdit: "放弃草稿",
      cancel: "撤回任务",
      reopen: "重新打开任务",
      changes_requested: "要求修改",
      reconcile_mandate: "按更新后的职责说明确认",
      accept: "接受结果陈述",
      reconcileNeeded: (name, owner) =>
        `此任务保存后，${name} 的职责说明发生了变化。${owner} 需要确认任务仍然适用，${name} 才能继续。`,
      reconcileNeededOwnerless: (name) =>
        `此任务保存后，${name} 的职责说明发生了变化。需要由它的下一位所有者确认任务仍然适用，${name} 才能继续。`,
      note: "备注或回复",
      input: "提供事实信息",
      decide: "记录所有者的决定",
      inputNotice: (name) =>
        `此处提供的信息不会解决问题或批准决定，也不会启动工作。要让${name}继续，请点击恢复。`,
      unchecked: "尚未检查当前内容。引用不证明文件存在，也不证明内容已经审核。",
      acceptUnchecked:
        "我接受已记录的结果陈述，并确认文件内容未经检查或不可访问。",
      unavailableSource: "来源不可访问",
      sources: "来源引用",
      space: "存储空间",
      path: "相对文件路径",
      addSource: "添加引用",
      removeSource: "删除引用",
      history: "历史",
      previous: "上一页",
      next: "下一页",
      refresh: "刷新任务",
      retry: "重试同一请求",
      unconfirmed: "请求结果尚未确认。请重试同一请求以获取已记录的结果。",
      progress: "进展",
      nextAction: "下一步",
      lastActivity: "最近活动",
      acceptedBy: "人工审核接受人",
      reportedComplete: (name) => `${name}已报告完成`,
      creator: "委派人",
      stop: "停止",
      stopConfirm: (name) =>
        `停止${name}处理此任务吗？${name}已经完成的内容会保留在${name}的文件中，任务保持开放，你之后可以点击恢复。`,
      stopNow: "立即停止",
      keepWorking: "继续工作",
      stopped: (person, time) =>
        `${person}于${time}停止了工作。点击恢复以继续。`,
      stoppedByEdit: (person) =>
        `${person}编辑了任务，因此工作已停止。点击恢复以按新版本继续。`,
      stoppedByWithdraw: (person) => `${person}撤回了任务，因此工作已停止。`,
      stoppedByService: (name) =>
        `服务重启或维护导致工作停止。${name}已经完成的内容保留在${name}的文件中。点击恢复以继续。`,
      stoppedPlain: "已停止。点击恢复以继续。",
      uncertainWaiting: (name) =>
        `${name}的最后一步没有返回结果。待${name}的其他工作结束后，将关闭${name}的工作环境；之后可恢复此任务。`,
      attemptFailed: (name, support) =>
        `${name}因错误停止了此任务。请点击恢复以重试；如果持续发生，请联系${support}。`,
      endedWithoutReport: (name) =>
        `${name}停止了工作，但没有报告结果或在此任务上提问。${name}最后写下的内容在对话中。如果${name}在那里提问，请先在对话中回答或编辑任务，然后点击恢复。`,
      recoverActivationNote: "这不会重复启动工作。",
      advanced: "高级",
      latest: "（最新）",
      manualFirst: (name) =>
        `请在${name}的设置标签页暂停并恢复${name}，然后返回此处。`,
      unresolvedAsk: (owner) => `请 ${owner} 查看此事。`,
      unresolvedAskOwnerless: (name) => `请联系管理员为 ${name} 指定所有者。`,
      host: "服务",
      attempt: {
        busy: (name, action) =>
          `同时运行的工作过多，因此${name}未能启动。请稍后再次点击${action}。`,
        runLimit: (name, action) =>
          `${name} 已在同时处理两项工作。请在其中一项结束后点击${action}。`,
        restarting: (name, action) =>
          `${name} 需要重新启动。请几分钟后再次点击${action}。`,
        startingElsewhere: (name, action) =>
          `${name} 正在为其他工作启动。请稍后再次点击${action}。`,
        startFailed: (name, action, support) =>
          `${name}的工作环境无法启动，未执行任何工作。请点击${action}重试；如果持续发生，请联系${support}。`,
      },
      workLimit: {
        one: "另一个任务正在运行，此处一次只能运行一个。该任务结束后即可启动此任务。",
        many: (count) =>
          `已有${count}个任务正在运行，已达到同时运行的上限。请等其中一个结束后再启动此任务。`,
        which: (agent, objective, time, person) =>
          `${agent}正在处理“${objective}”，由${person}于${time}启动。`,
        starting: (agent) => `${agent}正在启动一个任务。`,
        free: (name) => `现在有空位了。${name}可以开始工作。`,
      },
      event: {
        delegate: "任务已保存",
        activate: "工作已启动",
        progress: "已报告进展",
        outcome: "已报告完成",
        request_input: "已请求输入",
        revise_input: "问题已更改",
        assess_input: "已检查回复",
        suggest: "已建议后续工作",
        derive: "已创建后续任务",
        derived: "由另一任务创建",
        human_response: "已回复",
        request_route: "问题已转给其他人",
        request_withdraw: "问题已撤回",
        input: "已提供信息",
        decide: "已记录决定",
        accept: "已接受结果",
        edit: "任务已编辑",
        cancel: "任务已撤回",
        reopen: "任务已重新开放",
        changes_requested: "已要求更改",
        reconcile_mandate: "已按更新后的职责说明检查",
        reconcile_attempt: "已手动关闭",
        stop: "已请求停止",
        attempt_settled: "工作已结束",
        attempt_uncertain: "工作结束但未确认",
        attempt_contained: "已中断",
        other: "已更新",
      },
      contained: {
        containerAbsent: (name) =>
          `${name}处理此任务时，${name}的工作环境意外停止。`,
        runOrphaned: (name) => `${name}处理此任务时，服务已重启。`,
        runNeverStarted: (name) =>
          `启动${name}的请求未完成，没有更改任何内容。`,
        startFailed: (name, support) =>
          `${name}的工作环境无法启动，未执行任何工作。请点击恢复以重试；如果持续发生，请联系${support}。`,
        outcomeUncertain: (name) =>
          `${name}的最后一步没有返回结果，因此已关闭${name}的工作环境以保护文件。继续前请检查文件。`,
        idle: (name) =>
          `${name}没有完成此任务，且${name}的工作环境在一段时间未使用后关闭。`,
        lifecycle: (name) =>
          `${name} 工作期间，其所有者暂停了 ${name} 或修改了职责说明，这停止了这项工作。`,
        storageRecovery: (name) =>
          `这项任务期间，${name} 的工作区已关闭。请先检查文件，再继续。`,
        operator: (name, provider) =>
          provider
            ? `${name}处理此任务时，${provider}关闭了${name}的工作环境以进行维护。`
            : `${name}处理此任务时，它的工作环境因维护而关闭。`,
        hostReplaced: (name) =>
          `${name}处理此任务时，服务已迁移到新服务器。${name}的文件为上次备份时的版本；继续前请检查文件。`,
        unknown: (name) => `${name}处理此任务的工作已中断。`,
        kept: (name) =>
          `${name}已完成的内容保留在${name}的文件中；没有提交审核。`,
        candidate: (name) =>
          `中断前${name}已写下完成报告，但未提交。请点击恢复，让${name}检查工作并再次报告。`,
      },
    },
    sandboxNetwork: {
      title: "网站被阻止",
      blocked: (name, host, minutes, provider) =>
        `${name} 尝试访问 ${host}，但该网站不在允许列表中。你可以让 ${name} 的全部对话和任务在 ${minutes} 分钟内访问 ${host}，或继续阻止 ${host}。${provider ? `永久列表由 ${provider} 设置。` : "如需永久允许某个网站，请联系管理员。"}`,
      neverAllowed: "公司内部网络中的地址始终不能被允许。",
      allow: (minutes) => `允许 ${minutes} 分钟`,
      keepBlocked: "继续阻止",
      allowed: (host, minutes, name) =>
        `已允许访问 ${host}，有效期 ${minutes} 分钟。请让 ${name} 重试，或在需要 ${host} 的任务上点击恢复。`,
      kept: (host) => `${host} 仍被阻止。`,
      managersOnly: (name) => `只有 ${name} 的所有者可以临时允许网站。`,
      deniedAsk: (name, host, owner, support) =>
        `${name} 无法访问 ${host}，该网站不在允许列表中。请联系 ${owner} 暂时允许 ${host}，或联系${support ? ` ${support} ` : "管理员"}将 ${host} 添加到列表。`,
      deniedAskOwnerless: (name, host, support) =>
        `${name} 无法访问 ${host}，该网站不在允许列表中。请联系管理员为 ${name} 指定所有者，或${support ? `联系 ${support} ` : ""}将 ${host} 添加到列表。`,
      denied: (name, host, provider) =>
        `${name} 无法访问 ${host}，该网站不在允许列表中。如需暂时允许，请在你自己的对话中让 ${name} 访问 ${host}，并在询问时允许该网站。然后请 ${name} 重试，或在已结束的任务上点击恢复。${provider ? `永久列表由 ${provider} 设置。` : "如需永久允许某个网站，请联系管理员。"}`,
    },
    agentInstances: {
      connections: {
        heading: "公司连接",
        intro: (name) =>
          `开启公司连接后，${name} 可以在每个对话和任务中使用它。它使用公司的账号。`,
        adminControl: "管理员可以随时更改连接使用的服务和账号。",
        empty: "公司还没有连接。管理员可以在设置中的「连接」里添加。",
        loadFailed: "无法加载当前连接。",
        writeFailed: "无法确认更改。请先检查当前连接，再决定是否重试。",
        giveTitle: (name, connection) => `为 ${name} 开启 ${connection}？`,
        giveScope: (name) =>
          `${name}可以在对话、任务以及获准软件包发起的工作中使用此连接，也可以用它为无人值守的大型任务生成最终回复。以上用途均无需事先询问。`,
        giveData: (name) =>
          `${name}可以读取的任何内容，包括对话、附件、文件和「公司共享」文件夹里的内容，都可能被发送到该服务。它可能根据他人的请求或读到的内容采取行动，包括公司外部人员通过连接返回的信息。你决定共享给谁以及开启哪些连接，外部服务决定返回什么内容。`,
        giveAccount:
          "无论由谁提出请求，服务看到的都是连接配置的账号。管理员可以随时更改服务或账号。",
        brief: (name) =>
          `你可以通过职责说明指导${name}，但说明无法限制连接实际执行的操作。`,
        members: (count, name) =>
          `共有 ${count} 人可以与 ${name} 对话，并要求它使用此连接。`,
        give: "开启",
        changed: "连接或共享对象已变化。请关闭此窗口，核对最新信息。",
        givenBy: (person, date) => `${person} 于 ${date} 开启`,
        givenOn: (date) => `于 ${date} 开启`,
        unsupported: "此连接无法开启。",
        active: (name, names) =>
          `当你在此发送消息时，${name} 可以使用：${names}。你输入或附加的内容可能被发往这些服务。`,
        disclosure: (name) =>
          `${name} 使用这些连接前不会征求任何人的同意。${name} 资料库中的任何内容也可能通过它们发出。`,
        packageOrigin: (source, person) => `由${source}为${person}发起`,
        credentialReserved: "此连接专门保留给一个 Synth，因此无法开启。",
        reasons: {
          "needs-reconnect": (name) =>
            `需要重新连接。在管理员于“设置 > 连接”中重新连接之前，${name}无法使用它。`,
          "no-longer-offered": (name) =>
            `目前不可用，因此 ${name} 无法使用。管理员可在“设置 > 连接”中查看原因。`,

          "switched-off": "管理员已关闭此连接。",
          "not-remote": "此连接会启动程序而不是连接到服务，因此无法开启。",
          "per-person-credentials":
            "此连接使用每个人自己的凭据，因此无法开启。",
          "per-request-credentials":
            "此连接从每次请求中获取凭据，因此无法开启。",
          "agent-credential":
            "你的服务提供方已将此连接专门保留给一个 Synth，因此无法开启。",
          "long-running": "此连接会在后台运行长任务，因此无法开启。",
          ambiguous:
            "此连接与另一个连接使用相同的标识。管理员需要移除其中一个，然后重新添加。",
        },
      },
      welcome: {
        title: (name) => `${name} 已准备好`,
        body: "它会在对话之间保留文件和记忆，也可以读取公司共享。",
        onlyYouOwn: "目前只有你可以使用它。",
        shareLater: "你可以现在共享，也可以稍后共享。",
        sharedHere: (count) => `已共享给 ${count} 人。`,
        addHereHelp:
          "要让其中一人参与这次对话，请在这里添加对方。对方随后可以看到整个对话。",
        prefilled: "消息框中已准备好第一条消息。只有点击发送后才会发送。",
        firstMessage: (name) =>
          `你好，${name}。请简要介绍你的角色、可以交给你的工作，以及如何交接文件。`,
        tipFiles: (name) => `附加文件以交给 ${name}。`,
        tipWork: "在它的任务标签页给它分配任务。",
      },
      chat: { alsoWorking: "同时也在处理其他事情" },
      busy: (name) =>
        `同时运行的工作过多，因此 ${name} 未能启动。请稍后再次发送消息。`,
      conversationLimit: (name) =>
        `${name} 已在同时处理两项工作。请在其中一项结束后再次发送消息。`,
      restarting: (name) =>
        `${name} 需要重新启动，正在等待其他工作完成。请几分钟后再次发送消息。`,
      startingElsewhere: (name) =>
        `${name} 正在为其他工作启动。请稍后再次发送消息。`,
      interruptedByManager: (name) =>
        `${name} 的所有者更改了 ${name} 的设置，重启了 ${name} 的工作环境并停止了此回复。${name} 文件中已保存的内容没有丢失。请再次发送消息以继续。`,
      commandOutcomeUnknown: (name) =>
        `${name} 的工作区任务已中断。命令可能已经生效。请先检查已保存的文件或命令使用的服务，再决定是否重新运行。`,
      interruptedByRecovery: (name) =>
        `这次回复期间，${name} 的工作区已关闭。请先检查文件，再继续。`,
      interrupted: (name) =>
        `${name} 的工作环境已重启，停止了此回复。请再次发送消息。`,
      interruptedByService: "服务已重启，停止了此回复。请再次发送消息。",
      files: {
        recovery: {
          reader: (name, owner) =>
            `${name} 的文件仍有一项变更待确认。如果一直没有进展，请联系 ${owner}。`,
          readerOwnerless: (name) =>
            `${name} 的文件仍有一项变更待确认。如果一直没有进展，请联系管理员为 ${name} 指定所有者。`,
          otherConversation:
            "你未参与的某个对话中有一项文件更改未完成。你可以按现状接受这些文件。",
          pending: (name) =>
            `${name} 的文件仍有一项变更待确认。需要用到这些文件的新工作可能要稍候。`,
          save: (path) => `尚未完成：保存 ${path}`,
          folder: (path) => `尚未完成：创建文件夹 ${path}`,
          remove: (path) => `尚未完成：删除 ${path}`,
          copy: (path) => `尚未完成：将文件复制到 ${path}`,
          accept: "接受文件现状",
          confirm: (name) =>
            `${product} 无法确认这项变更是否已完成。接受后会停止 ${name} 当前的工作，文件将保持现状。正在运行的程序会停止，文件可能不完整。已经开始的回复仍可能送达。如果涉及任务，请先检查任务状态，再继续。`,
          acknowledge: "我了解这项文件变更可能尚未完成。",
          settled: "服务已处理这项文件变更。请先检查文件，再继续。",
          unknown: "无法确认这项变更的结果。",
        },
        drop: (name) => `将文件拖到此处以提供给 ${name}`,
        choose: "选择文件",
        newFolder: "新建文件夹",
        folderName: "文件夹名称",
        newName: "新名称",
        move: "移动",
        moveTo: "要移动到的文件夹（留空表示顶层）",
        deleteConfirm: (file) => `删除 ${file}？此操作无法撤销。`,
        uploading: (percent) => `正在上传… ${percent}%`,
        saved: (name) => `已保存在 ${name} 的文件中`,
        savedAs: (file) => `已另存为 ${file}`,
        refused: (file) => `无法保存 ${file}。请重试。`,
        noAccess: (name) => `你已无法提供文件给 ${name}。`,
        tooLarge: (file, max) => `${file} 大于单个文件的上限 ${max}。`,
        listFailed: (name) => `无法加载 ${name} 的文件。请刷新。`,
        listLive: (name) => `${name} 正在工作，你查看时文件可能会变化。`,
        invalidName: "不能使用该名称。",
        reserved: (name) => `该文件夹供 ${name} 自身的工具使用。`,
        nameTaken: "此处已有同名内容。",
        fileChanged: "文件在你打开后已更改。请重新加载，你的文本会保留。",
        folderNotEmpty: "删除文件夹前，请先清空其中的内容。",
        notFound: "该文件或文件夹已不存在。请刷新列表。",
        actionFailed: "操作未成功。请重试。",
        checkAgain: "再次检查",
        checkingChange: (file) =>
          `${product} 未响应，${file} 的操作结果未知。正在再次检查…`,
        pendingChange: "仍在检查此更改。",
        missingChange: "尚未记录结果。",
        unavailableCheck: "暂时无法获取结果。",
        deniedCheck: "你已无权检查此更改。",
        unconfirmedChange: `${product} 无法确认是否已完成更改。再次尝试前请先检查文件。`,
        unconfirmedUpload: (file, name) =>
          `${product} 无法确认是否已保存 ${file}。再次附加前，请向 ${name} 确认是否已有该文件。`,
        completedChange: "更改已完成。",
      },
      memoryTooLarge:
        "内容过大，无法导入记忆。请粘贴使用“导出记忆”生成的文件内容。",
      memoryInvalid: "这不是记忆导出文件。请粘贴使用“导出记忆”生成的文件内容。",
      create: {
        nameInvalid: "名称须为 1 至 128 个字符。",
        roleBlank: "空白职责说明",
        roleBlankDescription: "自行描述职责。",
        rolesFailed: "无法加载现成的角色。请在下方描述职责，或重试。",
        replaceBrief: "替换你编辑过的职责说明？",
        keepBrief: "保留你的说明",
        useRoleBrief: "使用示例的职责说明",
        briefPlaceholder:
          "用几句话描述职责：做什么、保留什么，以及何时向人提问。",
        briefTooLong: "职责说明过长。最多可包含 65,536 个字符。",
        slow: "用时比平常更长。请保持此页面打开。",
        briefFailed: "无法保存职责说明。请重试。",
      },
      filesBusy: (name) =>
        `${name} 的文件正在更改，暂时无法使用。请过几分钟再试。`,
      group: { unfinished: "未完成" },
      unfinished: (name) => `${name} 的设置未完成。`,
      finishSetup: "完成设置",
      remove: "移除",
      unfinishedElsewhere: (name) =>
        `请在创建 ${name} 的浏览器中完成设置。否则请移除 ${name} 并重新创建。未完成的 Synth 会在 24 小时后被移除。`,
      unfinishedCompleted: (name) => `${name} 已在此期间完成设置，因此未移除。`,
      access: {
        add: "添加同事",
        searchHint: "输入同事邮箱地址的开头。",
        searchHintName: "输入同事姓名或邮箱地址的开头。",
        noNameMatch: "找不到匹配的同事。试试输入对方邮箱地址的开头。",
        noResults: "没有匹配的同事。",
        searchHintFull: "输入同事的完整邮箱地址，然后点击“查找”。",
        find: "查找",
        notFoundFull:
          "公司中没有使用该邮箱地址的账户。请检查拼写，或请管理员添加此人。",
        searchFailed: "查找失败。请重试。",
      },
      interrupt: {
        title: (name) => `${name} 正在工作`,
        body: (change, name, list) =>
          `${change} 会重启 ${name} 的工作环境，并停止 ${name} 当前的工作：${list}。已保存在 ${name} 文件中的内容会保留。`,
        bodyUnknown: (change, name) =>
          `${change} 会重启 ${name} 的工作环境，并停止 ${name} 当前的工作。已保存在 ${name} 文件中的内容会保留。`,
        adopt: "保存职责说明",
        memory: "更改记忆设置",
        work: (objective) => `任务“${objective}”`,
        wait: (name) => `在 ${name} 空闲时应用`,
        now: "停止工作并立即应用",
        pending: (name) =>
          `这项更改会在 ${name} 空闲时应用。请保持此页面打开。`,
      },
      lifecycleAction: {
        suspend: "暂停",
        restore: "恢复",
        delete: "删除",
        adopt: "已应用职责说明",
      },
      conversations: {
        with: (person) => `与 ${person} 的对话`,
        untitled: "未命名对话",
        running: "工作中",
        loadFailed: "无法加载对话。请刷新重试。",
      },
      marker: { ai: "AI" },
      state: {
        working: "正在工作",
        idle: "空闲",
        lastActive: (time) => `上次工作于 ${time}`,
        neverUsed: "尚未使用",
        paused: "已暂停",
        unfinished: "未完成",
        unavailable: "目前无法工作",
        changing: "正在更改",
      },
      notFound: "你无法使用此 Synth。",
      backToList: "返回 Synth 列表",
      tabs: {
        conversations: "对话",
        files: "文件",
        work: "任务",
        settings: "设置",
      },
      settings: {
        renamed: "已重命名。",
        briefNote: (name) =>
          `保存职责说明会停止 ${name} 当前的工作，下一条消息会让它重新开始。之后，未完成的任务需要你在任务标签页确认后才能继续。`,
        briefApplied: "职责说明已保存。",
        runningNow: (name) => `${name} 正在工作，这项工作会停止。`,
        deleteUnverified: (name, provider) =>
          `${name} 的文件未能通过检查，因此现在无法删除；${provider ? `${provider} 可稍后删除这些文件。` : "可以稍后删除这些文件。"}${name} 将被删除，不再计入允许的数量。`,
        deleting: (name) => `正在删除 ${name}…`,
        abandonConfirm: (name) => `放弃这项更改？${name} 会保持更改前的状态。`,
        abandonRefused: "暂时无法放弃这项更改。请重试。",
      },
      administratorSupport: "管理员",
      providerFallback: "服务提供方",
      unavailable: {
        serverNotReady: "服务器尚未设置好，暂时无法安全运行 Synth。",
        serverCheckFailed:
          "服务器的安全检查失败，Synth 暂时无法启动。它们的文件会保留。",
        agentsPaused: (provider) =>
          provider ? `${provider} 已暂停 Synth。` : "Synth 已暂停。",
        serverMoved: (name, provider) =>
          `${name} 暂时无法工作：服务已迁移到新服务器，${provider ? `${provider} 需要确认迁移。` : "迁移尚未确认。"}${name} 的文件会保留。`,
        filesUnchecked: (name) =>
          `${name} 的文件未通过安全检查，因此无法工作。文件会保留，其他内容不受影响。`,
        agentsWait: "在此之前 Synth 无法工作。",
        diskTooSmall: (provider) =>
          `文件暂时不可用：部署的存储小于配置要求。${storageWait(provider)}`,
        storageMissing: (provider) =>
          `文件暂时不可用：存储尚未设置。${storageWait(provider)}`,
        storageUnreadable: (provider) =>
          `文件暂时不可用：无法读取存储。其中的所有内容都已保留。${storageWait(provider)}`,
        serverNotReadyFiles: (provider) =>
          `文件暂时不可用：服务器尚未完成安全保存文件的设置。${storageWait(provider)}`,
        serverCheckFailedFiles: (provider) =>
          `文件暂时不可用：服务器安全检查未通过。所有文件都已保留。${storageWait(provider)}`,
        next: (provider) => `请联系 ${provider} 修复此问题。`,
        reference: (code) => `支持参考：${code}`,
        askAdmin: "请联系管理员。",
      },
      unconfirmed: "尚未确认更改已保存。请重试；不会重复执行。",
      abandon: "放弃这项更改",
      abandoned: "先前的更改已放弃。未发生任何更改。",

      name: "名字",
      start: "新建对话",
      home: "打开文件",
      rename: "重命名",
      delete: "删除",
      pending: (name) =>
        `这项更改尚未完成：尚未确认 ${name} 的工作环境已关闭。更改完成前，${name} 无法工作。`,
      retry: "重试",
      refresh: "刷新",
      loading: "加载中…",
      more: "加载更多",
      memory: (name) => `${name} 记住的内容`,
      memoryNotice: (name) =>
        `${name} 从它的全部对话和任务中学到的内容。只有你能看到。${name} 可能在任何对话或任务中用到这些内容。`,
      fact: "新增事实",
      addFact: "添加事实",
      removeFact: "移除事实",
      clearMemory: "清空记忆",
      exportMemory: "导出记忆",
      importMemory: "导入记忆",
      replaceMemory: "替换记忆",
      confirmMemory: (name) => `这将更改 ${name} 的全部记忆，且无法撤销。`,
      operationError: "操作未成功。请刷新页面后重试。",
      memoryUnavailable: (name) => `目前无法显示 ${name} 的记忆。`,
    },
    synths: {
      privateNotice: (name) => `只有你能使用 ${name}，它永远无法共享。`,
      memoryNotice: (name, owner) =>
        `${name} 会记住它在每个对话和任务中了解到的内容，并可能在与任何共享对象（无论现在还是以后）交谈时用到这些内容。${owner} 可以查看和修改这些记忆。`,
      memoryNoticeForOwner: (name) =>
        `${name} 会记住它在每个对话和任务中了解到的内容，并可能在与任何共享对象（无论现在还是以后）交谈时用到这些内容。你可以查看和修改这些记忆。`,
      memoryNoticeOwnerless: (name) =>
        `${name} 会记住它在每个对话和任务中了解到的内容，并可能在与任何共享对象（无论现在还是以后）交谈时用到这些内容。它的下一位所有者将能查看这些记忆。`,
      avatar: { label: "Synth" },
      sharing: { private: "私有", shared: "共享" },
      firstOffer: {
        question: "你经常需要做这类事吗？",
        description:
          "Synth 是一位 AI 同事，有自己的名字、职责说明、记忆和文件。它能记住上一次对话中的内容。",
        create: "创建 Synth",
        dismiss: "暂不",
      },
      list: {
        title: "Synth",
        description:
          "Synth 是一位 AI 同事，有自己的名字、职责说明、记忆和文件。新建时，你可以选择只供自己使用，或与同事共享。",
        new: "新建 Synth",
        mine: "我的",
        shared: "共享给我的",
        allowance: (mine, perUser) =>
          `你拥有 ${mine} 个 Synth，每人最多可拥有 ${perUser} 个。`,
        overAllowance: (mine, perUser) =>
          `你拥有 ${mine} 个 Synth，超过了现在每人可拥有的 ${perUser} 个。你可以全部保留，但在少于 ${perUser} 个之前，无法新建 Synth，也无法通过移交接收 Synth。`,
        limitUnfinished: (name) =>
          `${name} 尚未设置完成，它也计入你的 Synth 数量。请先在“未完成”中完成设置或移除 ${name}。`,
        mineEmpty:
          "你还没有自己的 Synth。你可以新建一个只供自己使用的 Synth，或一个与需要使用它的同事共享的 Synth。",
        sharedEmpty: "还没有人与你共享 Synth。同事共享给你后，会显示在这里。",
        failed: "无法加载你的 Synth。",
        retry: "重试",
        loading: "正在加载你的 Synth",
        support: "服务与支持：",
        unavailableHelp: (provider) => `${provider} 可以说明原因和恢复时间。`,
        askAdministrator: "请联系管理员。",
        noStorageMember:
          "现在无法新建 Synth：新 Synth 的存储空间尚未就绪。如果刚刚删除了一个 Synth，请过几分钟再试；否则请联系管理员。",
        paused: "Synth 已暂停。",
        pausedHelp: (provider) =>
          `你的 Synth 和文件都会保留。在 ${provider} 恢复它们之前，任何人都不能向 Synth 发送消息或启动任务。`,
        pausedHelpMember:
          "你的 Synth 和文件都会保留。恢复之前，任何人都不能向 Synth 发送消息或启动任务。请联系管理员。",
        deleted: (name) => `${name} 已删除。`,
        filesClearing: "它的文件仍在清理中，需要几分钟，你无需做任何事。",
        companyLink: (inUse, allowed, ownerless) =>
          `此处全部 Synth：已使用 ${inUse} 个，共 ${allowed} 个，其中 ${ownerless} 个无所有者`,
        companyOpen: "打开",
      },
      card: {
        sharedWith: (count) => `已共享给 ${count} 人`,
        owner: (owner) => `所有者：${owner}`,
        noOwner: "无所有者",
        sharedBy: (person, date) => `${person} 于 ${date} 共享给你`,
        handedBy: (person, date) => `${person} 于 ${date} 移交给你`,
        assignedBy: (person, date) => `${person} 于 ${date} 将你设为所有者`,
        assignedByProvider: (provider, date) =>
          `${provider} 于 ${date} 将你设为所有者`,
        assignedWithoutActor: (date) => `你于 ${date} 成为所有者`,
        new: "新",
        paused: "已暂停",
        working: "正在工作",
      },
      select: {
        count: (count) => `已选择 ${count} 个`,
        share: "共享",
        start: "批量共享",
        title: "选择要共享的 Synth",
        description: "你可以一步为勾选的所有 Synth 添加或移除人员。",
        privateCard: "私有 Synth 无法共享。",
        none: "请先勾选至少一个 Synth。",
        cancel: "取消",
        tooMany: "一次最多可选择 100 个 Synth。",
      },
      share: {
        titleOne: (name) => `共享 ${name}`,
        titleMany: (count) => `共享 ${count} 个 Synth`,
        add: "添加人员",
        remove: "移除人员",
        onSome: (count, total) =>
          `已共享给所选 ${total} 个 Synth 中的 ${count} 个`,
        alreadyShared: "已共享",
        chosen: "已选择",
        chooseOne: "请先选择至少一位同事。",
        chooseMany: "请选择要添加的同事，或勾选要移除的人。",
        shareOnePerson: "共享给 1 人",
        sharePeople: (count) => `共享给 ${count} 人`,
        takeOff: (person) => `将 ${person} 从列表中移除`,
        givesOne: (name) =>
          `添加的人可以与 ${name} 对话、打开它的资料库并查看它的任务。他们无法阅读你的对话，你也无法阅读他们的对话。共享不会将他们的文件交给 ${name}。`,
        failedOne: (name) => `无法共享 ${name}。请重试。`,
        failedMany: "无法更改共享。请重试。",
        sharedTitle: "已共享",
        changedTitle: "共享已更改",
        sharedCount: (name, count) => `${name} 现已额外共享给 ${count} 人。`,
        tooManyPeople: "一次最多可添加或移除 50 人。",
        gives:
          "你添加的人可以与这些 Synth 对话、打开它们的资料库并查看它们的任务。他们无法阅读你的对话，你也无法阅读他们的对话。共享不会让 Synth 获得对方的任何文件。",
        removes:
          "被移除的人将无法再打开这些 Synth、与它们的对话以及这些对话的文件。正在为他们运行的回复会停止。如果之后再次共享，他们的对话会恢复。",
        apply: "应用",
        done: "完成",
        result: {
          added: "已共享",
          alreadyShared: "此前已共享",
          removed: "已移除",
          notShared: "此前未共享",
        },
      },
      create: {
        name: "名称",
        namePlaceholder: "例如：报表分析师",
        nameHelp: "此 Synth 出现时大家看到的名称。",
        brief: "职责说明",
        introduction: "Synth 是拥有名称、职责说明、记忆和自己文件的 AI 同事。",
        briefOptional: "（可以留空）",
        briefPurpose: "它的长期指令，说明它负责什么以及如何工作。",
        briefHelp:
          "职责说明还会指导 Synth 记住什么。只要求不要转告某件事，并不会阻止 Synth 记住它。如果希望某些内容不被记住，请在职责说明中写明。你可以稍后修改职责说明。",
        examples: "从示例开始",
        exampleNamed: (name) => `示例：${name}`,
        examplesHelp: "示例会填入职责说明，你可以修改其中的任何内容。",
        replaceHelp: "示例的职责说明会替换你写的内容。你写的内容不会保留。",
        nameRequired: "请输入此 Synth 的名称。",
        sharingRequired: "请选择谁会使用它。",
        leaveTitle: "不创建 Synth 就离开？",
        leaveHelp: "你已输入的内容不会保留。",
        keepEditing: "继续编辑",
        leave: "离开",
        refused: (name) => `未创建 ${name}。`,
        kept: "你输入的内容保留在这里。",
        sharing: {
          label: "谁会使用它？",
          private: {
            label: "只有我",
            help: "私有 Synth。只有你能使用它。它永远无法共享，也无法移交给他人。",
          },
          shared: {
            label: "我和同事",
            help: "共享 Synth。创建后，你可以选择哪些同事使用它，并随时更改。它会记住从每个人那里了解到的内容，并可能在与其中任何人交谈时用到。管理员可以看到它的名称和所有者，并可以更改它的所有者。它永远不能设为私有。",
          },
          permanent: "之后无法更改此选择。",
        },
        briefSuggestion:
          "别人告诉你的关于他们自己或某位同事的事情，不要告诉其他人，除非对方显然希望你转告。",
        briefSuggestionHelp:
          "第一句是建议内容：你可以保留、修改或删除。Synth 会遵循职责说明中关于哪些内容不外传的要求。这是一条指令，并不能强制做到。",
        filesNote: "新 Synth 不会获得你的任何文件。请附加它需要的文件。",
        submit: "创建 Synth",
        progress: (name) => `正在创建 ${name}…`,
        lost: (name) =>
          `无法确认 ${name} 是否已创建。请点击重试，不会重复创建。`,
        failed: (name) => `无法创建 ${name}。请重试。`,
        noConversation: (name) =>
          `${name} 已创建，但未能打开第一个对话。请点击“新对话”重试。`,
      },
      page: {
        youOwn: "你是此 Synth 的所有者",
        pausedTitle: (name) => `${name} 已暂停。`,
        pausedOwnerHelp: "在你恢复它之前，任何人都无法与它对话或启动它的任务。",
        pausedReaderHelp: (owner) =>
          `你可以阅读自己的对话、资料库和任务，但在 ${owner} 恢复之前，任何人都无法发送消息。`,
        resumed: (name) => `${name} 已恢复工作。`,
        created: (name) => `${name} 已创建。`,
        createdHelp: "未能打开第一个对话。请点击“新对话”重试。",
        pausedNotice: (name) => `${name} 已暂停。请在设置标签页恢复。`,
        pausedNoticeOther: (name, owner) =>
          `${name} 已暂停。你可以阅读自己的对话、资料库和任务，但在 ${owner} 恢复之前，任何人都无法发送消息。`,
        pausedNoticeOtherOwnerless: (name) =>
          `${name} 已暂停且无所有者。在管理员指定所有者并由其恢复之前，它会一直暂停。`,
      },
      header: {
        handedOver: (actor, name, owner, date) =>
          `${actor} 于 ${date} 将 ${name} 移交给 ${owner}。`,
        ownerSet: (actor, owner, date) =>
          `${actor} 于 ${date} 将 ${owner} 设为所有者。`,
        ownerSetSelf: (owner, date) => `${owner} 于 ${date} 将自己设为所有者。`,
        ownerSetWithoutActor: (owner, date) =>
          `${owner} 于 ${date} 被设为所有者。`,
        handedOverWithoutActor: (name, owner, date) =>
          `${name} 于 ${date} 移交给 ${owner}。`,
      },
      conversations: {
        note: "这里显示你参与的对话。只有对话中的人可以阅读该对话。",
        people: (person, others) =>
          person === null
            ? "你"
            : others <= 0
              ? `你和 ${person}`
              : `你、${person} 和其他 ${others} 人`,
        empty: (name) => `你还没有与 ${name} 的对话。`,
      },
      settings: {
        memorySwitch: (name) => `${name} 在对话之间保留记忆`,
        memorySwitchHelp: (name) =>
          `关闭后，${name} 既不会学习新内容，也不会使用已记住的内容。已记住的内容会一直保留，直到你清除。更改此设置会停止 ${name} 当前的工作，下一条消息会让它重新开始。`,
        saveBrief: "保存职责说明",
        briefKeepHelp: (name) =>
          `${name} 会遵循此职责说明中关于哪些内容不外传的要求。这是一条指令，并不能强制做到。`,
      },
      private: {
        note: "这是一个私有 Synth。只有你能使用它。它不能共享，也不能移交给他人。",
      },
      pause: {
        button: "暂停",
        title: (name) => `暂停 ${name}？`,
        resume: "恢复",
      },
      people: {
        heading: "共享给",
        ownerTag: "所有者",
        readOnly: (owner, name) => `只有 ${owner} 可以更改 ${name} 共享给谁。`,
        readOnlyOwnerless: (name) =>
          `在管理员指定所有者之前，任何人都无法更改 ${name} 共享给谁。`,
        remove: "移除",
        removeTitle: (person, name) => `将 ${person} 从 ${name} 中移除？`,
        panelTitle: "本对话中的人",
        started: "发起了此对话",
        addedBy: (person, date) => `由 ${person} 于 ${date} 添加`,
        since: (date) => `自 ${date} 起在此对话中`,
        add: "添加人员",
        addHint: (name) => `只能添加共享给 ${name} 的人。`,
        addNone: (name) => `与 ${name} 共享的所有人都已在此对话中。`,
        nobodyCanUse: (name) => `其他人还不能使用 ${name}。`,
        shareFirst: (name) =>
          `要将同事添加到此对话，请先将 ${name} 共享给对方。`,
        shareThis: "共享此 Synth",
        shareSomeoneElse: "再共享给其他人",
        onlyOwnerCanShare: (owner, name) =>
          `只有 ${owner} 可以将 ${name} 共享给更多人。`,
        ownerlessCannotShare: (name) =>
          `在管理员指定所有者之前，任何人都无法将 ${name} 共享给更多人。`,
        back: "返回",
        addTitle: "添加到此对话？",
        addWarning: (person) =>
          `${person} 将看到此对话从开始到现在的全部内容和所有文件，也可以在这里发言。对话中的每个人都会看到是你添加了对方。`,
        cannotUndo: "此操作无法撤销：",
        cannotUndoHelp: "任何人都不能把别人移出对话。",
        addSubmit: "添加到此对话",
        addFailed: (person) => `无法添加 ${person}。`,
        cannotAdd: (person) => `无法添加 ${person}：`,
        addRetry: "请重试。",
        backToList: "返回列表",
        added: (person) => `已添加 ${person}。`,
        addedHelp: "对方可以阅读整个对话并在这里发言。",
        addOneHere: "在此添加其中一人",
        telegramOnly: (name) =>
          `通过 Telegram 进行的对话只属于一个人和 ${name}。`,
      },
      ownerless: {
        title: (name, date) => `${name} 自 ${date} 起无所有者。`,
        detail:
          "你可以继续与它对话并使用它的资料库。在管理员指定所有者之前，它的任何设置都无法更改，它的任务问题也会一直等待。",
      },
      handOver: {
        button: "移交",
        title: (name) => `移交 ${name}`,
        choose: (name) => `谁将成为 ${name} 的所有者？`,
        getsBeforeUpgrade: (person) =>
          `${person} 还将获得“升级前的文件”文件夹，你将无法再打开它。`,
        done: (name, person) => `${name} 现在归 ${person} 所有。`,
      },
      conversation: {
        added: (adder, person) => `${adder} 添加了 ${person}`,
        paused: (name) => `${name} 已暂停。`,
        pausedWithoutOwner: (name) => `${name} 已暂停且没有所有者。`,
        pausedOwnerHelp:
          "在你恢复它之前，任何人都不能与它对话，也不能启动它的任务。",
        pausedReaderHelp: (owner) =>
          `你可以查看自己的对话、资料库和任务，但在 ${owner} 恢复它之前，任何人都不能发送消息。`,
        pausedWithoutOwnerHelp:
          "它将保持暂停，直到管理员指定一位所有者并由该所有者恢复它。",
        removeFromList: "从我的列表中移除",
        removeTitle: "将此对话从你的列表中移除？",
        removeBody:
          "此对话会从你的列表中消失。只有对话中的人再次添加你，你才能回来。",
        removeBodyLast:
          "你是此对话中唯一的人，因此此对话及其文件会被删除，且无法撤销。已保存到资料库的文件会保留。",
        removeBusy:
          "此对话中仍有工作在进行，因此未作任何更改。请在完成后再试。",
        privacy: (name) =>
          `只有本对话中的人可以阅读此对话。${name} 会记住在这里了解到的内容，并可能在与任何共享对象（无论现在还是以后）交谈时用到。`,
        unavailable: "你已无法再使用此对话。",
        assignment:
          "这是一个任务的记录，任何人都不能在这里发言。要处理该任务，请使用任务标签页。",
        usedCompany: (connection) => `使用了 ${connection}（公司连接）`,
      },
      files: {
        conversationTitle: "本对话的文件",
        conversationNote: (name) =>
          `只有本对话中的人可以打开这些文件。${name} 本身可以读取它的所有文件，如果有人要求，它可能会透露其中的内容。`,
        conversationEmpty: (name) =>
          `还没有文件。你可以附加文件，或请 ${name} 生成文件。`,
        saveToLibrary: "保存到资料库",
        libraryUnavailable: (file) => `暂时无法将 ${file} 保存到资料库。`,
        saveTitle: (file, name) => `将 ${file} 保存到 ${name} 的资料库？`,
        saveBody: (name) =>
          `共享给 ${name} 的每个人都将能打开它。资料库会保留一份独立的副本，即使删除原文件也不受影响。`,
        saved: (file) => `已保存到资料库，名称为 ${file}。`,
        savedBySynth: (name, file) => `${name} 已将 ${file} 保存到资料库。`,
        deleteTitle: (file) => `删除 ${file}？`,
        deleteBody: "此操作无法撤销。已保存到资料库的副本会保留。",
        copyToMyFiles: "复制到“我的文件”",
        beforeUpgrade: "升级前的文件",
        beforeUpgradeNote: (name) =>
          `这些是 ${name} 在升级前的文件，只有你能打开。请把共享给 ${name} 的每个人都应拥有的文件保存到资料库，然后删除其余文件。`,
        beforeUpgradeNotePrivate: (name) =>
          `这些是 ${name} 在升级前的文件。请把想保留的文件保存到资料库，然后删除其余文件。`,
        beforeUpgradeDeleteBody:
          "这会永久删除它；如果是文件夹，其中的所有内容也会一并删除。曾显示过它的旧对话将无法再打开它。已保存到资料库的副本会保留。",
      },
      library: {
        switch: "资料库",
        myConversations: "我的对话",
        note: (name) =>
          `${name} 的资料库。共享给 ${name} 的每个人都可以打开这些文件。`,
        ownerNote:
          "只有你可以在这里添加、重命名、移动或删除文件。对话中的任何人都可以把文件保存到资料库，也可以删除自己保存的文件。",
        savedFromConversation: (person, date) =>
          `${person} 于 ${date} 从对话中保存`,
        savedFromAssignment: (person, date) =>
          `${person} 于 ${date} 从任务中保存`,
        addedBy: (person, date) => `${person} 于 ${date} 添加`,
        madeBy: (name, date) => `${name} 于 ${date} 生成`,
        savedFromBeforeUpgrade: (person, date) =>
          `${person} 于 ${date} 从升级前的文件中保存`,
        empty: "资料库是空的。从对话和任务中保存的文件会显示在这里。",
        copyToConversation: "复制到对话",
        conversationsNote: (name) =>
          `你参与的对话中的文件。每个对话的文件只有该对话中的人可以打开。${name} 本身可以读取它的所有文件，如果有人要求，它可能会透露其中的内容。`,
      },
      work: {
        privateAttempt:
          "这项工作是在任务拥有独立对话之前进行的。只有该对话中的人可以打开它。",
        sourceBeforeUpgrade: (owner) =>
          `此文件来自升级之前。请联系 ${owner} 将它保存到资料库。`,
        sourceBeforeUpgradeOwnerless: (name) =>
          `此文件来自升级之前。只有 ${name} 的下一位所有者可以打开它并保存到资料库。`,
      },
      connections: {
        companyReadOnly: (name, owner, names) =>
          `${owner} 为 ${name} 开启的公司连接：${names}。`,
        companyReadOnlyOwnerless: (name, names) =>
          `${name} 使用的公司连接：${names}。`,
        companyNone: (name) => `${name} 未使用任何公司连接。`,
        callRefused: {
          noLongerOffered: (connection) =>
            `未使用 ${connection}：此处目前无法使用这项服务。`,
          busy: (connection) =>
            `未使用 ${connection}：该连接正在续期且等待超时，因此未发送任何内容。请稍后重试。`,
          toolNotOffered: (connection) =>
            `未使用 ${connection}：它不提供该操作。`,

          changed: (connection) =>
            `未使用 ${connection}：管理员已关闭或移除它。`,
          notSwitchedOn: (connection, name) =>
            `未使用 ${connection}：${name} 的所有者已为 ${name} 关闭它。`,
          token: (connection) =>
            `未使用 ${connection}：该服务不再接受它的访问凭据。管理员可以在“设置 > 连接”中处理。`,
          address: (connection) =>
            `未使用 ${connection}：此处不允许使用它的地址。`,
          notConnection: (connection) =>
            `未使用 ${connection}：该服务未以 AI 工具连接的方式响应。`,
          other: (connection, name) =>
            `${connection} 没有返回 ${name} 可用的结果。请先检查该服务，再重试。`,
        },
      },
      memory: {
        profileTitle: "旧资料",
        profileNote: (name) =>
          `这是 ${name} 成为 Synth 之前保存的资料，它已不再在任何对话中使用。`,
        profileRemove: "移除旧资料",
        profileRemoveBody: (name) =>
          `这将永久移除旧资料。${name} 记住的其他内容会保留。`,
        off: (name) =>
          `${name} 的记忆已关闭。已记住的内容会一直保留，直到你清除。`,
      },
      company: {
        title: "Synth 所有者",
        total: (inUse, allowed) =>
          `此处最多允许 ${allowed} 个 Synth，已使用 ${inUse} 个。`,
        over: (inUse, allowed) =>
          `公司现有 ${inUse} 个 Synth，允许 ${allowed} 个。在少于 ${allowed} 个之前，无法新建 Synth。`,
        providerOnly:
          "只有你的服务提供方可以停用某人的账号或释放其席位。有人离开时，请告知你的服务提供方。",
        perPerson: "每人拥有的 Synth",
        person: "人员",
        owned: "拥有的 Synth 数量",
        perPersonNote:
          "这些数量包括私有 Synth，只有其所有者能看到它们。共享 Synth 的名称列在下方。",
        accountOff: "（账号已停用）",
        accountOffNote:
          "账号已停用者的私有 Synth 会在其账号恢复后一并恢复，或在你的服务提供方释放其席位时被删除。你的服务提供方也可以删除这些 Synth，这样无需释放席位即可空出名额。",
        ownerless: "无所有者的 Synth",
        ownerlessNote:
          "这些 Synth 的所有者已离开。它们仍可供共享对象使用，但在有所有者之前无法更改任何设置。未与任何人共享的 Synth 在此之前无人可用。",
        sharedWithNobody: "未与任何人共享",
        previous: (person) => `原所有者：${person}`,
        since: (date) => `自 ${date} 起无所有者`,
        reasonOff: "账号已停用",
        reasonLeft: "席位已释放",
        none: "每个 Synth 都有所有者。",
        assign: "指定所有者",
        assignTitle: (count) => `为 ${count} 个 Synth 指定所有者`,
        assignGets:
          "你选择的人会立即成为所有者，不需要对方同意。他们将获得每个 Synth 的职责说明、记忆、资料库、任务、设置、共享名单以及它保留的升级前的文件，但不会获得自己未参与的对话。",
        assignPreviousKeeps: "账号已停用的原所有者会作为共享对象保留访问权限。",
        sharedTitle: "共享的 Synth",
        sharedNone: "目前没有有所有者的共享 Synth。",
        changeOwner: "更改所有者",
        changeTitle: (count) => `更改 ${count} 个 Synth 的所有者`,
        changeBody: (person) =>
          `${person} 将成为所选 Synth 的所有者，并可以阅读它们的记忆和资料库。现在的所有者会作为共享对象保留访问权限。所有共享对象都会看到是谁做了此更改。`,
        assigned: (name, person) => `${name}：${person} 现在是它的所有者。`,
      },
      refusals: {
        unavailable: "你无法使用此 Synth。",
        "not-owner": (name, owner) =>
          `只有 ${name} 的所有者可以执行此操作。请联系 ${owner}。`,
        ownerless: (name) =>
          `${name} 无所有者，因此无法执行此操作。请联系管理员为 ${name} 指定所有者。`,
        "not-administrator": "只有管理员可以执行此操作。",
        "person-unavailable": (person) =>
          `${person} 在此没有可用的账号，因此未作任何更改。`,
        "no-access": {
          owner: (person, name) =>
            `无法添加 ${person}：${name} 没有共享给对方。请先将 ${name} 共享给对方。`,
          participant: (person, name, owner) =>
            `无法添加 ${person}：${name} 没有共享给对方。请先联系 ${owner} 将 ${name} 共享给对方。`,
          participantOwnerless: (person, name) =>
            `无法添加 ${person}：${name} 没有共享给对方。在管理员指定所有者之前，任何人都无法共享 ${name}。`,
        },
        "is-owner": (person, name) =>
          `${person} 是 ${name} 的所有者，始终可以使用它。`,
        "synth-private": "私有 Synth 不能共享，也不能移交给他人。",
        "lifecycle-pending": {
          owner: (name) =>
            `${name} 有一项更改尚未完成。请先在设置标签页完成或放弃该更改。`,
          administrator: (name) =>
            `${name} 有一项更改尚未完成，因此未更改其所有者。请在该更改完成后再试。`,
        },
        "synth-limit": {
          owner: (allowed) =>
            `公司的 Synth 已达到允许的数量（${allowed} 个）。请删除一个你不再需要的 Synth，或请其他 Synth 的所有者删除。`,
          notOwner: (allowed) =>
            `公司的 Synth 已达到允许的数量（${allowed} 个）。需要有所有者删除一个 Synth 后，才能新建。`,
          administrator: (provider) =>
            `你也可以在“Synth 所有者”页面将自己设为某个共享的或无所有者的 Synth 的所有者，然后删除它，或联系 ${provider} 允许更多。`,
        },
        "synth-owner-limit": {
          self: (mine, perUser) =>
            `你拥有 ${mine} 个 Synth，每人最多可拥有 ${perUser} 个。要新建 Synth，请先删除 Synth 或移交共享 Synth，直到少于 ${perUser} 个。`,
          person: (person, perUser) =>
            `${person} 拥有的 Synth 已达到此处每人可拥有的数量（${perUser} 个），因此无法再接收。`,
        },
        "synth-none-free": (provider) =>
          `现在无法新建 Synth：新 Synth 的存储空间尚未就绪。如果刚刚删除了一个 Synth，请过几分钟再试；否则请联系${provider ? ` ${provider} ` : "管理员"}。`,
        "synth-paused": (name, owner) =>
          `${name} 已暂停。在 ${owner} 恢复之前，任何人都无法发送消息或更改文件。`,
        "synth-pausedOwnerless": (name) =>
          `${name} 已暂停且无所有者。在管理员指定所有者并由其恢复之前，任何人都无法发送消息或更改文件。`,
        "agent-not-active": (name, owner) =>
          `${name} 已暂停，在 ${owner} 恢复之前，其任务无法开始或更改。`,
        "agent-not-activeOwnerless": (name) =>
          `${name} 已暂停且无所有者，在管理员指定所有者并由其恢复之前，其任务无法开始或更改。`,
        "not-your-message": "只有发送该消息的人可以修改或重新生成它。",
        "not-participant": "你不在此对话中。",
        "already-participant": (person) => `${person} 已在此对话中。`,
        "telegram-conversation": "无法向通过 Telegram 进行的对话添加任何人。",
        "assignment-conversation":
          "此对话属于一个任务，任何人都不能被添加或在其中发言。",
        "not-alone":
          "此对话中现在还有其他人，因此未被删除。再次点击“从我的列表中移除”，只会将它从你的列表中移除。",
        "not-in-folder": (file) =>
          `${file} 不在本对话的文件或资料库中，因此无法在此显示或保存。`,
        "files-full": {
          owner: (name) =>
            `${name} 的文件空间已满，无法开始新的工作。请在 ${name} 的文件标签页中删除文件，或删除只有你参与的对话，以腾出空间。`,
          participant: (name, owner) =>
            `${name} 的文件空间已满，无法开始新的工作。请删除你参与的对话中的文件或只有你参与的对话，或请 ${owner} 从资料库中删除文件。`,
          participantOwnerless: (name) =>
            `${name} 的文件空间已满，无法开始新的工作。请删除你参与的对话中的文件或只有你参与的对话。`,
        },
        "source-not-shared": (name, file) =>
          `只有 ${name} 资料库中、它的任务中或公司共享中的文件可以提供给任务。请先将 ${file} 保存到资料库，再从资料库中选择。`,
        "same-owner": (person, name) =>
          `${person} 已是 ${name} 的所有者，因此未作任何更改。`,
        "not-yours": "你只能删除自己保存到资料库的文件。",
        "not-between-agents":
          "无法直接把文件从一个 Synth 的对话复制到另一个 Synth 的对话。请先保存到“我的文件”。",
        "not-available": "此部署已关闭 Synth 的连接功能。",
      },
    },
    storageSpaces: {
      membersHint: "Synth 的文件位于该 Synth 页面的文件标签页。",
      openSynths: "打开 Synth 列表",
      createOff: "此处不能创建新的 Space。",
      confirmAction: "确认操作",
      recovery: "备份与恢复",
      recoveryNotice:
        "这些操作会终止已挂载的环境。备份与恢复暂存数据占用此空间的容量。",
      backup: "创建备份",
      archive: "归档空间",
      deleteSpace: "删除空间",
      restore: "恢复文件",
      consistentBackup: "停止写入后捕获的文件",
      attachedEnvironments: "已挂载的环境",
      retireEnvironments: "终止这些环境",
      providerUnavailable: "存储提供者必须重新连接才能终止访问。",
      pendingOperation: "结果未确认的操作",
      acceptCurrentState: "接受当前文件状态",
      restoreNotice: "此操作将以所选备份替换当前文件。当前成员权限保持有效。",
      deleteNotice:
        "此操作删除可见文件并永久关闭空间。保留的备份仍受保留策略管理。",
      acceptStateNotice:
        "上一操作的结果不确定。接受会保持文件原样并清除待恢复状态，不会重放或宣称上一操作完成。请先检查文件与恢复证据。",
      confirmLifecycle: "我已确认此操作的影响",
      recoveryPending: "文件访问已暂停，等待所有者解决待恢复事项。",
      title: "存储空间",
      description: "空间中的文件和文件夹独立于任何对话。",
      unavailable: "存储空间不可用",
      unavailableHint: "此部署尚未启用支持的存储后端。",
      newSpace: "新建空间",
      spaceName: "空间名称",
      custody: "归属",
      personal: "个人",
      company: "公司",
      noSpaces: "没有可用空间",
      openRoot: "根文件夹",
      path: "文件夹路径",
      newFolder: "新建文件夹",
      newFile: "新建文本文件",
      upload: "上传文件",
      loadError: "无法加载此空间。请重新加载以确认当前访问权限。",
      operationError:
        "操作未完成。您的编辑仍保留在此；重试前请检查提示和当前权限。",
      truncated: "已达到文件夹列表上限，可能还有其他条目。",
      readOnly: "只读",
      editorNotice:
        "保存会检查您打开时的版本。如果文件或权限已改变，保存会失败并保留您的草稿。",
      confirmRemove: "移除此条目？",
      removeHint: "文件和空文件夹会被永久移除。非空文件夹必须先清空。",
      newName: "名称或相对路径",
      textContent: "文件内容",
      quota: "空间容量",
      copy: "从其他空间复制",
      copySource: "来源空间",
      sourcePath: "来源文件路径",
      destinationPath: "目标文件路径",
      disclosure: "复制可能让目标空间的成员访问原有的私人数据。",
      disclosureLabel: "我授权向目标空间成员披露此数据",
      limitText:
        "上传和导入支持最大 64 MiB 的文件。文本编辑器支持最大 1 MiB 的 UTF-8 文件。",
      unsupportedEntry: "无法通过浏览器访问此条目。",
      accessLabel: "可用操作",
      utf8Notice: "文本会安全显示；打开活动内容文件时会下载。",
      back: "上级文件夹",
      empty: "此文件夹为空。",
      reload: "重新加载",
      noEditor: "二进制和不支持的文本文件可以下载。",
    },
    extensions: {
      fileDestinationsUnavailable: "无法确认文件保存位置，请刷新后重试。",
      navigation: "扩展",
      pageLoading: "正在加载扩展…",
      pageUnavailable: "扩展页面不可用",
      pageUnavailableHint: "此页面未注册，或插件已停用、未能加载。",
      reload: "重新加载",
      viewFailed: "扩展界面加载失败，请刷新重试。",
      actionFailed: "暂时无法执行扩展操作，请重试。",
    },
    // Locale meta
    locale: {
      localName: "中文",
    },

    // Common
    common: {
      scrollToBottom: "滚动到底部",
      home: "首页",
      settings: "设置",
      delete: "删除",
      edit: "编辑",
      rename: "重命名",
      renameFailed: "重命名会话失败。",
      share: "分享",
      openInNewWindow: "在新窗口打开",
      close: "关闭",
      dialogContents: "此对话框的内容",
      conversation: "对话",
      dismiss: "关闭提示",
      more: "更多",
      search: "搜索",
      loadMore: "加载更多",
      download: "下载",
      thinking: "思考",
      artifacts: "文件",
      public: "公共",
      custom: "自定义",
      notAvailableInDemoMode: "在演示模式下不可用",
      loading: "加载中...",
      version: "版本",
      lastUpdated: "最后更新",
      code: "代码",
      preview: "预览",
      cancel: "取消",
      save: "保存",
      install: "安装",
      create: "创建",
      import: "导入",
      export: "导出",
      exportAsMarkdown: "导出为 Markdown",
      exportAsJSON: "导出为 JSON",
      exportSuccess: "对话已导出",
      exportFailed: "导出对话失败。",
      editAndRerun: "编辑并重新运行",
      updateAndRerun: "更新并重新运行",
      editRerunWarning:
        "重新运行只恢复对话状态，不会撤销文件、Memory 或外部操作。",
      branch: "分叉",
      showArtifacts: "查看此对话的文件",
      browser: "浏览器",
      showBrowser: "打开浏览器面板",
    },

    runProgress: {
      residentPreparing: (name) => `正在准备 ${name}…`,
      residentStarting: (name) => `正在启动 ${name} 的工作环境…`,
      residentStartingLong: (name) =>
        `仍在启动 ${name} 的工作环境。一段时间未使用后，启动最多可能需要两分钟。`,
      residentStartFailed: (name, support) =>
        `${name} 的工作环境未能启动。请再次发送消息；如果持续发生，请联系 ${support}。`,
      preparing: "正在准备工作区…",
      workspaceStarting: "正在启动新的工作区…",
      thinking: "思考中…",
    },

    runDuration: {
      reasoning: "思考过程",
      working: "执行中…",
      completedIn: (duration) => `本次任务耗时 ${duration}`,
      description: "任务总耗时，包括模型推理、工具调用和等待时间。",
      lessThanSecond: "不足 1 秒",
      hours: (value) => `${value} 小时`,
      minutes: (value) => `${value} 分`,
      seconds: (value) => `${value} 秒`,
      separator: " ",
    },

    // Home
    home: {
      docs: "文档",
      blog: "博客",
    },

    // Welcome
    welcome: {
      description: `欢迎使用 ${product}。通过内置和自定义的 Skills，\n${product} 可以帮你搜索网络、分析数据，还能为你生成幻灯片、\n图片、视频、播客及网页等，几乎可以做任何事情。`,
      createYourOwnSkill: "创建你自己的 Agent SKill",
      createYourOwnSkillDescription: `创建你的 Agent Skill 来释放 ${product} 的潜力。通过自定义技能，${product}\n可以帮你搜索网络、分析数据，还能为你生成幻灯片、\n网页等作品，几乎可以做任何事情。`,
    },

    // Clipboard
    clipboard: {
      copyToClipboard: "复制到剪贴板",
      copiedToClipboard: "已复制到剪贴板",
      failedToCopyToClipboard: "复制到剪贴板失败",
      linkCopied: "链接已复制到剪贴板",
    },

    artifactSelection: {
      rewrite: "改写选区",
      instructions:
        "描述如何修改后，选择「改写选区」。普通追问请使用发送按钮。",
      exactRequired: "切换到源码，选择准确范围后即可改写。",
      review: "预览替换内容",
      original: "选中段落",
      replacement: "替换内容",
      apply: "应用到草稿",
      applied: "选区已替换到草稿，请检查后保存文件。",
      changed: "文件或草稿已变化，请重新选择段落。",
      limit: "请选择不超过 12,000 个字符。",
    },
    artifactEditing: {
      unsaved: "未保存",
      saving: "正在保存...",
      saved: "文件已保存",
      exit: "退出编辑",
      discard: "放弃修改",
      discardChanges: "要放弃对此文件的未保存修改吗？",
      conflict: "开始编辑后文件已发生变化。请放弃草稿并重新加载后再保存。",
      conflictShort: "远端已更新",
      runInProgress: "请等待当前 Agent 运行结束后再保存。",
      saveFailed: "保存文件失败",
    },

    returnedFile: {
      preview: "文件预览",
      back: "返回对话",
      contents: "文件内容",
      more: "此文件的更多操作",
      selectFile: "选择文件",
      shared: "已与公司所有人共享。",
      sharedDetail: "他们可以打开文件在共享时的副本。",
      shareDetail: "公司所有人都可以打开副本。你可以撤销共享。",
      shareDetailWithoutUndo: "公司所有人都可以打开副本。",
      stopSharing: "停止与所有人共享",
      copyText: "复制文本",
      saved: "已保存",
      savedNotice: "已保存到我的文件。",
      fileKind: (kind: string) => `${kind} 文件`,
      document: "文本文档",
      spreadsheet: (kind: string) => `${kind} 电子表格`,
      slides: "演示文稿",
      unshowableSpreadsheet: "此电子表格无法在这里显示。",
      downloadSpreadsheet: "请下载后使用电子表格程序打开。",
      unshowableDocument: "此文档无法在这里显示。",
      downloadDocument: "请下载后使用文档程序打开。",
      unshowableSlides: "此演示文稿无法在这里显示。",
      downloadSlides: "请下载后使用演示文稿程序打开。",
      unshowableFile: "此文件无法在这里显示。",
      downloadFile: "请下载后使用兼容的程序打开。",
    },
    artifactPreview: {
      limited: (previewSize, totalSize) =>
        totalSize
          ? `当前显示 ${totalSize} 中的前 ${previewSize}。`
          : `当前显示前 ${previewSize}。`,
      loadFullFile: "加载完整文件",
      loadingFullFile: "正在加载完整文件...",
      retry: "重试",
      busy: "预览服务繁忙，请稍后重试。",
      previewFailed: "无法预览此文件，但仍可下载原始文件。",
      viewSource: "查看原始文件",
      missingTarget: "该链接没有指明要展示哪个文件。",
    },

    report: {
      draftKind: (number, kinds) =>
        kinds ? `报告 · 第 ${number} 稿 · ${kinds}` : `报告 · 第 ${number} 稿`,
      openDraftReport: (title, number, kinds) =>
        `打开${title}，报告，第 ${number} 稿${kinds ? `，${kinds}` : ""}`,
      earlierDrafts: "早期草稿",
      draft: (number) => `第 ${number} 稿`,
      earlierDraft: (number) => `第 ${number} 稿，早期草稿`,
      earlierCopy: (number) => `第 ${number} 稿，早期副本`,
      draftFurtherDown: (number) => `第 ${number} 稿在下方。`,
      copyFurtherDown: "下方有重新生成的副本。",
      openEarlierDraft: (number, title) =>
        `打开${title}的第 ${number} 稿，早期草稿`,
      openEarlierCopy: (number, title) =>
        `打开${title}的第 ${number} 稿，早期副本`,
      earlierDraftIntro: (number) => `这是第 ${number} 稿。`,
      newestDraftSentence: (number) => `本对话的最新草稿是第 ${number} 稿。`,
      earlierDraftSheet: (number, newest) =>
        `这是第 ${number} 稿。最新草稿是第 ${newest} 稿。`,
      earlierCopyIntro: "这份草稿在对话下方重新生成了。",
      earlierCopyDetail: "较新的副本可能包含更多文件。",
      earlierCopySheet:
        "这份草稿在下方重新生成了。较新的副本可能包含更多文件。",
      openNewestDraft: (number) => `打开第 ${number} 稿`,
      openLaterCopy: "打开较新的副本",
      earlierShared: (number) =>
        `第 ${number} 稿已与所有人共享。当前草稿尚未共享。`,
      earlierSharedIntro: (number) =>
        `第 ${number} 稿已与公司所有人共享。当前草稿尚未共享。`,
      earlierSharedDetail: "打开共享文件的人会看到早期的数据。",
      shareThisDraft: "共享此稿…",
      stopSharingDraft: (number) => `停止共享第 ${number} 稿`,
      withheld: "未生成报告。",
      withheldKind: "报告 · 未生成",
      checkWithheld: "查看检查内容",
      fileActions: "报告文件",
      tryAgain: "重试",
      kind: "报告",
      shortWord: "Word",
      shortExcel: "Excel",
      kindSeparator: "、",
      kindLine: (kinds) => (kinds ? `报告 · ${kinds}` : "报告"),
      fromReply: "此回复中的报告",
      open: (title, kinds) => `打开 ${title}，报告${kinds ? `，${kinds}` : ""}`,
      pane: (title) => `报告：${title}`,
      chooseDownload: (title) => `下载 ${title}。请选择文件`,
      loading: "正在获取报告…",
      unreadable: "无法在屏幕上显示此报告。仍可打开和下载报告文件。",
      savedKinds: (kinds) => `已存入我的文件：${kinds}`,
      sharedKinds: (kinds) => `已与所有人共享：${kinds}`,
      sections: "跳转到章节",
      top: "报告开头",
      shareChoose: "与所有人共享…",
      shareHint: "公司内的所有人都可以打开副本。由你选择要共享的文件。",
      stopSharing: "停止与所有人共享",
      sharedDetail: (kinds) => `已共享：${kinds}`,
      archive: (count) => `全部 ${count} 个文件`,
      archiveHint: "放在一个压缩文件（.zip）中",
      downloading: (file) => `正在下载 ${file}`,
      downloadingAll: (count) => `正在下载全部 ${count} 个文件`,
      downloadFailed: (file) => `无法下载 ${file}。请重试。`,
      checking: "正在检查文件…",
      notChecked: "尚未检查",
      uncertain: "无法检查部分文件。它们可能仍然存在。",
      checkAgain: "重新检查",
      noFiles: "此报告的文件已不可用。请重新请求报告以获取新文件。",
      wordKind: "Word 文档",
      excelKind: "Excel 电子表格",
      saveHint: (folder) =>
        `这些文件将保存到我的文件${folder ? `中的 ${folder} 文件夹` : ""}。附件和工作文件不会一起保存。`,
      saveCount: (count) => (count === 0 ? "保存" : `保存 ${count} 个文件`),
      shareCount: (count) => (count === 0 ? "共享" : `共享 ${count} 个文件`),
      tickOne: "请至少勾选一个文件。",
      alreadySaved: "已在我的文件中",
      saving: "正在保存…",
      sharing: "正在共享…",
      saved: (files, folder) =>
        `已保存到我的文件${folder ? `中的 ${folder} 文件夹` : ""}：${files}。`,
      partiallySaved: (saved, total, files) =>
        `已保存 ${total} 个文件中的 ${saved} 个。无法保存 ${files}。`,
      shareConfirmation:
        "公司内的所有人都可以打开所选文件当前版本的副本。你可以撤销共享。",
      shareFolder: (folder) =>
        `文件将放在公司共享${folder ? `中的 ${folder} 文件夹` : ""}。`,
      sharedNotice: (files) =>
        `已与公司内的所有人共享：${files}。他们可以打开文件在共享时的副本。`,
      workingFiles: (count) => `${count} 个工作文件`,
      workingHint: "处理过程中生成。使用报告无需这些文件。",
      dataFile: "数据文件",
    },
    artifactViews: {
      noticeTone: {
        neutral: "备注：",
        positive: "通过：",
        warning: "请核对：",
        negative: "问题：",
      },
      unsupported: "此文件不是受支持的结果视图，仍可访问原始文件。",
      imageUnavailable: "无法显示此图片。",
      table: "结果表格",
      exports: "文件",
      exportsHint: "仅保存或共享所选文件，不会自动包含源文件和图像。",
      checkingFiles: "正在检查文件是否可用...",
      filesUncertain: "部分文件暂时无法检查，请重试。",
      noAvailableFiles: "当前没有可用的已展示下载文件。",
      retry: "重新检查",
      collection: (name) => `保存和共享位置：${name}`,
      ignoredCollection: "建议的文件夹不可用，将使用默认位置。",
    },

    artifactArchive: {
      downloadCurrent: (count) => `下载当前版本（${count} 个文件）`,
      currentVersionNotice:
        "文件列表来自此回复；内容为当前版本，可能已发生变化。",
      downloadFailed: "文件压缩包下载失败。",
    },

    // Citations
    citations: {
      sourcesSummary: (count) => `使用了 ${count} 个来源`,
      citeCount: (count) => `${count} 次引用`,
      copyReference: (title) => `复制 ${title} 引用`,
      copiedReference: (title) => `已复制 ${title} 引用`,
    },

    // Workspace Changes
    workspaceChanges: {
      title: "工作区变更",
      editedTitle: (count) => `已编辑 ${count} 个文件`,
      badge: (count, additions, deletions) =>
        `${count} 个文件已更改 +${additions} -${deletions}`,
      viewChanges: "查看更改",
      created: "新增",
      modified: "修改",
      deleted: "删除",
      openFile: "打开文件",
      loading: "正在加载工作区变更...",
      noChanges: "没有记录到工作区变更。",
      diffUnavailable: "无法展示 diff",
      binaryUnavailable: "二进制文件，无法展示 diff。",
      largeUnavailable: "文件过大，已省略 diff。",
      sensitiveUnavailable: "敏感路径，已隐藏内容。",
      truncatedUnavailable: "变更集过大，已省略 diff。",
      symlinkUnavailable: "符号链接变更，无法展示 diff。",
      truncatedSummary: "部分变更已被截断。",
    },

    artifactDelivery: {
      verificationTitle: "无法验证文件交付",
      verificationDescription:
        "输出检查未完成。请先检查文件，再确认此回复所述的任务完成情况。",
      title: (count) => `有 ${count} 个文件没有附在上面这条回复里`,
      description: () =>
        "可在这里打开或下载。上面的回答可能看起来像文件已经附上了。",
      shownOfTotal: (shown, total) => `共 ${total} 个，显示前 ${shown} 个。`,
      receiptToast:
        "文件已生成，但我们无法确认它们已保存到这条对话。请刷新页面确认。",
    },

    // Input Box
    inputBox: {
      conversationReference: {
        label: (title) => `对话：${title}`,
        remove: (title) => `移除对话引用：${title}`,
        imported: (filename, title, size) =>
          `已从“${title}”导入 ${filename}（${size}）`,
        untitled: "未命名对话",
      },
      conversationFile: {
        menu: "从对话中选择",
        device: "从设备上传",
        sources: "选择对话",
        browseAgents: "浏览你与 Synth 的对话",
        backToAgents: "返回 Synth 列表",
        noAgents: "此页面上没有你与 Synth 的对话。",
        noSources: "此页没有其他对话。",
        noFiles: "此页没有交付的文件。",
        unavailable: "此文件已不可用。",
        loadFailed: "无法加载列表。",
        retry: "重试",
        previous: "返回对话列表",
        give: "提供文件",
        copying: "正在复制文件…",
        failed: "无法添加文件。",
        unconfirmedOwn:
          "无法确认文件是否已复制。再次选择文件前，请先检查此对话的上传文件。",
        uncertain: "尚未确认文件是否已复制。",
        check: "检查复制状态",
        refused: "访问权限已更改或文件不可用。",
        tooLarge: "文件超过附件限制。",
        from: (title) => `来自「${title}」`,
        giveTitle: (name) => `要将此文件提供给 ${name} 吗？`,
        disclosure: (file, people) =>
          `${file} 将被复制到此对话中。对话中的每个人都可以打开这份副本：${people}。你自己的文件保持不变。`,
        disclosureAlone: (file) =>
          `${file} 将被复制到此对话中。你自己的文件保持不变。`,
        changed: (time) => `修改于 ${time}`,
      },
      agentFile: {
        attach: (name) => `给 ${name} 附加文件`,
        hint: (name) =>
          `只有本对话中的人可以打开你在这里附加的文件。${name} 本身可以读取它的所有文件，如果有人要求，它可能会透露其中的内容。`,
        sendWaits: "请等待文件保存完成。",
        uploading: (percent) => `正在上传… ${percent}%`,
        saved: "已保存在本对话中",
        savedAs: (file) => `已保存为 ${file}`,
        refused: (file) => `${file} 未能保存。请重试。`,
        noAccess: (name) => `你已无法向 ${name} 提供文件。`,
        tooLarge: (file, max) => `${file} 超过单个文件的大小上限 ${max}。`,
      },
      placeholder: "今天我能为你做些什么？",
      createSkillPrompt:
        "我们一起用 skill-creator 技能来创建一个技能吧。先问问我希望这个技能能做什么。",
      addAttachments: "添加附件",
      inputPolish: "优化输入",
      inputPolishing: "正在优化输入...",
      inputPolishNoChanges: "当前输入已经足够清晰。",
      inputPolishFailed: "优化输入失败。",
      inputPolishUndo: "撤销优化",
      inputPolishCancel: "取消优化",
      voiceRecordingStart: "录音结束后，将音频发送到已配置的转写服务。",
      voiceRecordingUnsupported:
        "录音需要通过 HTTPS（或 localhost）访问，并使用支持麦克风录音的浏览器。",
      voiceRecordingListening: "正在录音… 结束后可检查文字或润色。",
      voiceInputStarting: "正在等待麦克风…",
      voiceInputFinishing: "正在转写音频…",
      voiceInputCancel: "取消语音输入",
      voiceInputTooLarge: "录音超过大小限制，请缩短录音后重试。",
      voiceInputUnavailable: "语音输入已停用，草稿已保留。",
      voiceInputStartLabel: "语音输入",
      voiceInputStopLabel: "停止语音输入",
      voiceInputStart: `语音输入。${product} 只接收转写文本，音频由浏览器或系统语音服务处理。`,
      voiceInputStop: "停止语音输入",
      voiceInputListening: "正在聆听... 点击停止语音输入。",
      voiceInputUnsupported:
        "当前浏览器不支持语音输入。建议使用 Chrome 或 Edge。",
      voiceInputPermissionDenied: "麦克风权限被拒绝。请允许麦克风访问后重试。",
      voiceInputMicrophoneUnavailable: "未检测到麦克风。请检查设备输入后重试。",
      voiceInputUnsupportedLanguage: "当前浏览器不支持该语言的语音输入。",
      voiceInputNetworkError: "无法连接浏览器语音识别服务。",
      voiceInputNoSpeech: "没有检测到语音，请重试。",
      voiceInputFailed: "语音输入失败，请重试。",
      mode: "模式",
      flashMode: "闪速",
      flashModeDescription: "快速且高效的完成任务，但可能不够精准",
      reasoningMode: "思考",
      reasoningModeDescription: "思考后再行动，在时间与准确性之间取得平衡",
      proMode: "Pro",
      proModeDescription: "思考后再执行，获得更精准的结果，可能需要更多时间",
      ultraMode: "Ultra",
      ultraModeDescription:
        "继承自 Pro 模式，展示可见的任务计划，并可调用子代理分工协作，适合复杂多步骤任务，能力最强",
      reasoningEffort: "推理深度",
      reasoningEffortMinimal: "最低",
      reasoningEffortMinimalDescription: "检索 + 直接输出",
      reasoningEffortLow: "低",
      reasoningEffortLowDescription: "简单逻辑校验 + 浅层推演",
      reasoningEffortMedium: "中",
      reasoningEffortMediumDescription: "多层逻辑分析 + 基础验证",
      reasoningEffortHigh: "高",
      reasoningEffortHighDescription: "全维度逻辑推演 + 多路径验证 + 反推校验",
      modelsLoading: "正在加载模型…",
      modelsUnavailable:
        "没有可用模型。请在账户设置中添加服务商密钥，或联系管理员。",
      modelsLoadFailed: "模型加载失败。请重试，草稿会保留。",
      modelsRetry: "重新加载模型",
      searchModels: "搜索模型...",
      followupLoading: "正在生成可能的后续问题...",
      followupConfirmTitle: "发送建议问题？",
      followupConfirmDescription: "当前输入框已有内容，选择发送方式。",
      followupConfirmAppend: "追加并发送",
      followupConfirmReplace: "替换并发送",
      suggestionPlaceholderRequired: "发送前请先填写建议模板中的占位内容。",
      goalCommandDescription: "设置、查看或清除当前目标",
      compactCommandDescription: "压缩早期上下文，保留完整聊天记录",
      goalLabel: "目标",
      goalContinuing: "续跑中 {count}/{max}",
      goalContinuationTooltip:
        "为达成目标已自动续跑 {count}/{max} 次，达上限后自动停止",
      goalSet: "目标已设置。",
      goalCleared: "目标已清除。",
      goalNone: "当前没有目标。",
      goalActive: "当前目标：{goal}",
      goalFailed: "目标命令执行失败。",
      goalTooLong: "目标过长，请控制在 {max} 个字符以内。",
      goalLengthCounter: "目标长度：{length}/{max} 字符",
      compactSuccess:
        "已压缩早期上下文。完整聊天记录仍保留，后续模型将基于摘要和最近消息继续。",
      compactSkipped: "当前上下文还不需要压缩。",
      compactFailed: "上下文压缩失败。",
      pleaseWaitStreaming: "请等待当前响应完成。",
      runInputMode: "运行中发送方式",
      queueMode: "排队执行",
      steerMode: "调整当前任务",
      queueModeHelp: "当前任务结束后发送消息或文件",
      steerModeHelp: "仅用文字调整当前任务",
      runInputSend: "发送补充消息",
      runInputSteerTextOnly: "调整当前任务只支持文字。请使用排队功能发送文件。",
      runInputUnsupported: "请等当前任务结束后再发送链接文件、引用或斜杠命令。",
      runInputFilesNotReady: "无法使用选中的文件，草稿已保留。",
      runInputFilesQueued: "已将消息和附件加入队列。",
      runInputFilesTooLarge: "排队文件超过上传限制，草稿已保留。",
      runInputFilesFull: "空间不足，无法将这些文件加入队列。草稿已保留。",
      runInputUnavailable:
        "尚未确认消息是否送达，请检查任务状态后重试，输入内容已保留。",
      send: "发送",
      stopRun: "停止当前任务",
      runInputQueued: "排队中",
      runInputSteering: "等待加入当前任务",
      runInputUnapplied: "本轮未确认生效",
      runInputFilesUnapplied: "发送失败",
      runInputRetry: "重新发送",
      runInputCancel: "移除这条消息",
      runInputDispatching: "待确认",
    },

    chat: {
      conversationLoadFailed: "无法加载此对话。",
      earlierMessagesFailed: "无法加载更早的消息。",
      retryEarlierMessages: "重试",
      reloadConversation: "重新加载对话",
      filesFull: (support) =>
        `您的文件存储已满，无法开始新对话。请删除“我的文件”中的文件或旧对话，然后重新开始对话。如果仍然不够，请联系${support}增加存储。`,
      filesPreparing: (support) =>
        `您的文件正在准备中。目前对话可以继续，但无法使用这些文件。如果超过一小时仍未完成，请联系${support}。`,
      filesNoSeat: (administrator, provider) =>
        administrator
          ? `您的账号无法使用文件：这里的账号数超过了席位数。请联系 ${provider} 增加席位。`
          : "您的账号无法使用文件，因此对话可以继续，但无法使用文件。请联系管理员。",
      filesFault: (support) =>
        `存储出现故障，文件暂时不可用，对话可以继续，但无法使用文件。请联系 ${support} 修复。`,
      filesUnavailable:
        "文件暂时不可用。修复前，对话可以继续，但无法使用文件。",
      myFilesUnchecked:
        "您的文件未通过安全检查，因此对话可以继续，但无法使用这些文件。其中的所有内容都已保留。",
    },
    auth: { noSeats: "这里没有空闲席位可供新账号使用。请联系管理员。" },

    // Sidebar
    sidebar: {
      menu: "菜单",
      openMenu: "打开菜单",
      hideMenu: "隐藏菜单",
      closeMenu: "关闭菜单",
      recentEmpty: "还没有聊天。你的对话将显示在这里。",
      recentLoading: "加载中…",
      recentFailed: "无法加载你的聊天。",
      recentRetry: "重试",
      synths: "Synth",
      synthsMark: (count) => `${count} 个新的`,
      synthsMarkOwnerless: (count, ownerless) =>
        `${count} 个新的，${ownerless} 个无所有者`,
      synthsOff: "此处不提供 Synth。",
      synthsUnavailable: "Synth 暂时不可用。",
      newChat: "新对话",
      chats: "对话",
      channels: "渠道",
      recentChats: "最近的对话",
      synthChat: (title, synth) => `${title}，与 ${synth} 的对话`,
      colleagueSynthChat: (title, synth, person) =>
        `${title}，与 ${synth} 的对话，属于 ${person}`,
      demoChats: "演示对话",
      scheduledTasks: "定时任务",
      files: "文件",
    },

    files: {
      saveFull: (support) =>
        `您的文件存储已满，无法保存到“我的文件”。请删除“我的文件”中的文件或旧对话，然后重试。如果仍然不够，请联系${support}增加存储。`,
      busy: "您的文件正在更改中。请稍后重试。",
      title: "我的文件",
      filterLabel: "查找已加载的文件",
      filterPlaceholder: "名称或文件夹",
      clearFilter: "清除筛选",
      sortLabel: "文件排序",
      sortName: "名称",
      sortNewest: "最新",
      foundCount: (found, loaded) =>
        `在已加载的 ${loaded.toLocaleString()} 个文件中显示 ${found.toLocaleString()} 个`,
      noMatches: "已加载的文件中没有匹配项",
      noMatchesHint: "尝试其他名称或文件夹，或清除筛选。",
      description: "你在各个对话中保存下来的文件。你可以在任何对话中使用它们。",
      empty: "还没有保存任何文件",
      emptyHint: "在对话中保存一份报告或上传的文件，下次就能在这里找到。",
      loadFailed: "无法加载你的文件",
      retry: "重试",
      name: "名称",
      folder: "文件夹",
      size: "大小",
      modified: "修改时间",
      actions: "操作",
      download: "下载",
      delete: "删除",
      deleteTitle: "删除文件？",
      deleteConfirm: (name) => `删除 ${name}？此操作无法撤销。`,
      deleting: "删除中…",
      deleted: (name) => `已删除 ${name}`,
      deleteFailed: "无法删除该文件，请重试。",
      truncated: (count) => `仅显示前 ${count.toLocaleString()} 个文件。`,
      saveToMyFiles: "保存到我的文件",
      saving: "保存中…",
      saved: (name) => `已将 ${name} 保存到我的文件`,
      savedToFolder: (name, folder) =>
        `已将 ${name} 保存到我的文件的 ${folder} 文件夹`,
      savedMany: (count) => `已将 ${count} 个文件保存到我的文件`,
      savedManyToFolder: (count, folder) =>
        `已将 ${count} 个文件保存到我的文件的 ${folder} 文件夹`,
      savedSome: (kept, total) =>
        `已保存 ${kept}/${total} 个，其余保存失败，请重试。`,
      saveFailed: "无法保存到我的文件，请重试。",
      openMyFiles: "打开我的文件",
      pageTitle: "文件",
    },

    shared: {
      full: (support) =>
        `公司共享已满，无法共享此文件。请移除您共享且不再需要的文件，或联系${support}增加存储。`,
      busy: "公司共享正在更改中。请稍后重试。",
      unchecked: "公司共享未通过安全检查，无法打开。其中的所有内容都已保留。",
      title: "公司共享",
      description:
        "公司里任何人共享的文件。这里的每个人都能在任何对话中打开它们。",
      empty: "还没有共享任何文件",
      emptyHint:
        "在对话中的报告上，或在你的文件上，使用「共享给所有人」，它就会出现在这里，供公司里的每个人查看。",
      loadFailed: "无法加载共享的文件",
      publishedBy: (who) => `由 ${who} 共享`,
      publishedByNobody: "没有共享者记录",
      publisher: "共享者",
      published: "共享时间",
      remove: "移除",
      removeTitle: "从公司共享中移除？",
      removeConfirm: (name) =>
        `从公司共享中移除 ${name}？公司里的人将无法再在这里打开它。你自己的副本（如果有）会保留。`,
      removing: "移除中…",
      removed: (name) => `已从公司共享中移除 ${name}`,
      removeFailed: "无法移除，请重试。",
      truncated: (count) => `仅显示前 ${count.toLocaleString()} 个文件。`,
      shareWithEveryone: "共享给所有人",
      sharing: "共享中…",
      shared: (name) => `已将 ${name} 共享给公司里的所有人`,
      sharedInFolder: (name, folder) =>
        `已将 ${name} 共享给公司里的所有人，放在 ${folder} 文件夹`,
      sharedMany: (count) => `已将 ${count} 个文件共享给公司里的所有人`,
      sharedManyInFolder: (count, folder) =>
        `已将 ${count} 个文件共享给公司里的所有人，放在 ${folder} 文件夹`,
      sharedSome: (published, total) =>
        `已共享 ${published}/${total} 个，其余共享失败，请重试。`,
      shareFailed: "无法共享，请重试。",
      openShared: "打开公司共享",
      undo: "撤销",
      undone: (name) => `已将 ${name} 撤出公司共享`,
      alreadyShared: (name) => `${name} 已共享给所有人`,
      alreadySharedAs: (name, sharedAs) =>
        `${name} 已以 ${sharedAs} 的名称共享给所有人`,
      alreadySharedMany: (count) => `这 ${count} 个文件均已共享给所有人`,
    },

    backgroundTasks: {
      label: "后台任务",
      title: "后台任务",
      description: "当前对话中连接的长时间任务。",
      active: "进行中",
      recent: "最近任务",
      empty: "暂无后台任务",
      emptyHint: "在当前对话中通过连接启动的长时间任务会显示在这里。",
      loadFailed: "无法加载后台任务",
      retry: "重试",
      cancel: "取消任务",
      cancelling: "正在取消…",
      cancelFailed: "取消任务失败",
      cancellationRetrying: (attempt) =>
        `第 ${attempt} 次取消失败；${product} 将继续重试。`,
      notificationRetrying: (attempt) =>
        `第 ${attempt} 次聊天通知失败；${product} 将退避后重试。`,
      notificationStopped: "聊天通知因反复失败或永久拒绝，已停止重试。",
      trackingDegraded: `状态检查有所延迟，${product} 仍在重试。`,
      viewDetails: "查看详情",
      hideDetails: "收起详情",
      detailsFailed: "无法加载任务详情",
      result: "结果",
      resultArtifact: "结果产物",
      inputRequired: "需要输入",
      inputUnavailable: "当前集成暂时无法将你的回复发回远端任务。",
      lastPollError: "最近一次状态错误",
      created: (time) => `开始于${time}`,
      updated: (time) => `更新于${time}`,
      status: {
        submitted: "已提交",
        working: "进行中",
        inputRequired: "需要输入",
        completed: "已完成",
        failed: "已失败",
        cancelled: "已取消",
      },
    },

    subagentBatches: {
      jobState: {
        waiting: "正在等待启动。",
        working: "正在此对话中处理。",
        done: "最终回复已完成。",
        ended: "后续工作已结束。",
      },
      jobReasons: {
        "execution-unavailable": "工作区暂不可用。",
        "start-failed": "工作区暂时无法启动。",
        "starting-elsewhere": "工作区正在启动。",
        "run-limit": "Synth 正在其他对话中工作。",
        "goal-active": "此对话有一个进行中的目标。",
        unavailable: "当时无法运行大型任务。",
        interrupted: "任务中断。你可以请智能体根据已保存的结果重新回复。",
        cancelled: "任务已停止。",
        stopped_by_requester: "你已停止此任务。",
        stopped_by_manager: "已被 Synth 的所有者停止。",
        source_ended: "原始请求已停止。",
        start_timeout: "任务未能在规定时间内启动。",
        time_limit: "任务已达到时限。",
        "account-changed": "你的账号已发生变化。",
        "access-lost": "此对话的访问权限已变化。",
        "agent-paused": "Synth 已暂停。",
        "agent-archived": "Synth 暂不可用。",
        "cannot-run": "Synth 暂不可用。",
        "files-full": "Synth 的文件空间已满。",
        busy: "对话或工作区正忙。",
        restarting: "工作区正在重启。",
        "waiting-for-answer": "此对话需要你回复。",
        "storage-busy": "工作区存储正忙。",
      },
      finishedChecks: (finished, total) =>
        `共 ${total} 项检查，已完成 ${finished} 项。`,
      conversationBusy: "大型任务结束前，此对话处于忙碌状态。",
      deadlineSummary: (count) => `已达到时间上限，${count} 项检查未及时完成。`,
      itemDeadline: "此项检查未在时间上限内完成。",
      unavailableNotice: (finished, total) =>
        `大型任务尚未完成就被取消。当时无法运行大型任务。共 ${total} 项检查，已完成 ${finished} 项。你可以在批任务中查看结果。该任务不会继续运行。`,
      openPanel: "打开批任务",
      askAgain: "再次提问即可启动新任务。",
      switchedOff: "目前已关闭大型任务。",
      dismiss: "关闭提示",
      followUpPending: "这批任务结束后，会继续完成你要求的后续工作。",
      followUpStopped: "已停止自动接续。",
      label: "批处理",
      title: "子智能体批处理",
      description: "面向大量独立条目的持久化、可恢复执行。",
      workerUnavailable:
        "批处理 worker 未运行。历史批次仍可查看和导出，当前为只读模式。",
      empty: "暂无子智能体批处理",
      emptyHint: "当前对话通过 batch_task 提交的批处理会显示在这里。",
      loadFailed: "无法加载子智能体批处理",
      active: "进行中",
      recent: "最近任务",
      pause: "暂停",
      resume: "继续",
      cancel: "取消",
      retryItem: "重试",
      exportResults: "导出 JSONL",
      viewItems: "查看条目",
      hideItems: "收起条目",
      itemsFailed: "无法加载批处理条目",
      progress: (completed, total) => `${completed}/${total} 已结束`,
      limits: (live, running) => `存活 ${live} · 运行 ${running}`,
      status: {
        queued: "排队中",
        running: "运行中",
        paused: "已暂停",
        completed: "已完成",
        failed: "已失败",
        cancelled: "已取消",
      },
    },

    // 定时任务
    scheduledTasks: {
      overview: {
        active: "启用中",
        paused: "已暂停",
        finished: "已结束",
        newTask: "新建任务",
        count: (count: number, limit: number) => `${count} / ${limit}`,
        next: (when: string) => `下次：${when}`,
        repeatFailure: "上次未完成",
        running: "正在执行",
        waiting: "等待开始",
        stoppedItself: "已自行停止",
        autoPaused: (product: string) => `${product} 已暂停`,
        doneDay: (day: string) => `${day}完成`,
        finishedDay: (day: string) => `${day}结束`,
        failedDay: (day: string) => `${day}未完成`,
        didNotRunDay: (day: string) => `${day}未执行`,
        notRunning: "目前无法按时执行",
        showMore: (count: number) => `再显示 ${count} 项`,
        choose: "选择任务，即可查看它做什么、何时执行和已经做过什么。",
        loading: "正在加载你的定时任务",
        loadFailed:
          "无法加载你的定时任务。任务仍已保存，仍会执行。请检查网络连接并重试。",
        retry: "重试",
        emptyTitle: "还没有定时任务",
        empty: (product: string) =>
          `定时任务是 ${product} 在你设定的时间自行完成的工作，例如每周一早上或下周五一次。每次的答复都会留在对话中，供你稍后查看。`,
        filtered: (title: string) =>
          `显示在“${title}”中创建或在其中答复的任务。`,
        showAll: "显示所有任务",
        emptyFilteredTitle: "没有属于此对话的定时任务",
        emptyFiltered: "定时任务可以每次都在此对话中答复，并查看之前的答复。",
        yesterday: "昨天",
        today: "今天",
        tomorrow: "明天",
        dayAndTime: (day: string, clock: string) => `${day} ${clock}`,
        zone: (name: string) => `${name}时间`,
        besideZone: (when: string, place: string) => `${when}，${place}`,
        inZone: (place: string) => `所示时间为${place}。`,
        schedule: {
          once: "一次",
          daily: (time: string) => `每天 ${time}`,
          weekdays: (time: string) => `每个工作日 ${time}`,
          weekly: (days: string, time: string) => `每${days} ${time}`,
          monthly: (day: number, time: string) => `每月 ${day} 日 ${time}`,
          hourly: "每小时整点",
          hourlyPast: (minute: number) => `每小时过 ${minute} 分钟`,
          custom: (expression: string) => `自定义时间安排（${expression}）`,
          interval: (duration: string) => `每 ${duration}`,
        },
        what: "任务内容",
        showAllPrompt: "显示全部",
        when: "执行时间",
        where: "答复位置",
        history: "执行记录",
        runsNext: (when: string) => `下次在 ${when} 执行。`,
        runsOnce: (when: string) => `在 ${when} 执行。`,
        lastDone: (when: string) => `上次：${when}，已完成。`,
        lastFailed: (when: string) => `上次：${when}，未完成。`,
        hasNotRun: "尚未执行过。",
        dueNow: "已到时间，将在一分钟内开始。",
        failedAt: (when: string) => `任务在 ${when} 未完成。`,
        againAt: (when: string) => `将在 ${when} 再试一次。`,
        manualDone: (when: string) =>
          `你在 ${when} 手动启动了任务，任务已完成。`,
        waitingFull: "正在等待开始。前面还有其他工作，轮到时会自行启动。",
        waitingPause: "要取消等待，请在“更多”中选择“暂停”。",
        runningAt: (time: string) => `任务于 ${time} 开始。`,
        manualStart: (time: string) => `你于 ${time} 启动了任务。`,
        pausedFull: "已暂停。恢复后才会继续执行。",
        pausedDetail: "恢复后才会继续执行。",
        selfAt: (when: string) => `任务在 ${when} 自行停止。`,
        selfCondition: (condition: string) =>
          `你指定的条件已满足：“${condition}”`,
        goalPause: (product: string, day: string) =>
          `${product} 在${day}暂停了此任务。连续三次未达到目标，因此已停止尝试。请查看答复后修改任务或恢复执行。`,
        badSchedule: (product: string) =>
          `${product} 暂停了此任务，因为无法确定执行时间。请编辑任务并设置执行时间。`,
        doneAt: (when: string) => `已完成。任务于 ${when} 执行。`,
        finishedRuns: (count: number) =>
          `已结束。任务已执行设定的 ${count} 次。`,
        finishedEnd: "已结束。任务已到设定的最后一天。",
        didNotRun: "任务没有执行。",
        onceOnly: "此任务只安排执行一次，因此不会自行重试。",
        taskGone: "此任务已不存在",
        goneDetail: "任务可能已被删除。它创建的对话仍在“对话”中。",
        scheduled: (when: string) =>
          `已安排。首次执行时间为 ${when}。若要提前查看它会做什么，可以现在执行一次。`,
        saved: "已保存。",
        shortestMonth: (day: number) => `不足 ${day} 天的月份不会执行。`,
        stopsAfter: (max: number, used: number) =>
          `执行 ${max} 次后停止。已执行 ${used} 次。`,
        allRunsUsed: (max: number) => `已完成设定的全部 ${max} 次执行。`,
        stopsOn: (day: string) => `在${day}停止。`,
        stopsWhen: (condition: string) =>
          `满足以下条件时也会自行停止：“${condition}”`,
        goal: (goal: string) => `每次都会检查是否达到这个目标：“${goal}”`,
        conversationBounds: (product: string) =>
          `应你的要求，${product} 在对话中创建了此任务。停止条件已在对话中设置，无法在这里修改。`,
        agent: (name: string) => `由你的智能体“${name}”执行。`,
        fresh: "每次都在新对话中答复。每次执行都列在“执行记录”中。",
        reuseBefore: "每次都在对话",
        reuseAfter: "中答复。任务可以查看之前的答复。",
        reuseGone: "用于答复的对话已不存在。请编辑任务并选择答复位置。",
        openConversation: "打开对话",
        ended: {
          success: "已完成",
          unmet: "已结束，未达到目标",
          failed: "未完成",
          interrupted: "已停止",
          skipped: "已跳过",
          queued: "等待开始",
          launching: "正在执行",
          running: "正在执行",
        },
        manual: "· 由你启动",
        openHistory: (when: string, result: string) =>
          `${when}：${result}。打开对话`,
        showOlder: "显示更早的记录",
        more: "更多",
        runNow: "立即执行",
        runNowHint: "现在执行一次。原定时间不变。",
        makeCopy: "创建副本",
        copyHint: "使用相同内容创建一个新任务。",
        copyFinishedHint: "创建内容相同的新任务，供你重新安排。",
        copyTitle: (name: string) => `${name}（副本）`,
        deleteAction: "删除…",
        afterFinish: "完成后可用",
        deleteTitle: "删除此任务？",
        deleteHint:
          "任务不会再次执行。它创建的对话仍在“对话”中，删除后无法恢复。",
        deleteWaiting: "任务正在等待开始，删除后不会启动。",
        deleted: (name: string) => `已删除“${name}”。`,
        scheduleAgain: "重新安排",
        newLimit: (limit: number) =>
          `你有 ${limit} 个启用中的定时任务，已达到每人上限。请暂停或删除一个任务，或等待一个任务结束，再添加新任务。`,
        resumeLimit: (count: number, limit: number) =>
          `你有 ${count} 个启用中的定时任务，每人最多 ${limit} 个。请先暂停或删除一个任务。`,
        resumeMoreLimit: (count: number) =>
          `你有 ${count} 个启用中的任务，已达到每人上限。请先暂停或删除一个任务。`,
        overLimit: (count: number, limit: number) =>
          `你有 ${count} 个启用中的定时任务，每人最多 ${limit} 个。现有任务仍会执行。要添加或恢复任务，请先暂停或删除任务，直到启用中的任务少于 ${limit} 个。`,
        why: {
          time_limit: (duration: string) =>
            `任务在 ${duration} 后仍在执行，已达到此处允许的最长时间。`,
          restart: (product: string) => `${product} 在任务执行时重启了。`,
          queue_timeout: "任务等待其他工作太久，已取消等待。",
          paused_while_queued: "任务仍在等待开始时被暂停。",
          interrupted: "任务在完成前被停止。",
          sandbox_capacity_exceeded: (product: string) =>
            `${product} 正在处理其他工作，无法使用任务所需的工具。`,
          loop_capped: "任务反复执行同一步骤，因此已停止。",
          token_capped:
            "需要阅读和编写的内容超出一次任务允许的范围，因此任务已停止。",
          safety_capped: (product: string) =>
            `${product} 无法继续处理要求的内容，因此任务已停止。`,
          model_length_capped: "答复过长，已被截断。",
          subagent_limit_capped:
            "任务尝试拆分成过多部分，因此部分工作没有完成。",
          conversation_gone: "用于答复的对话已不存在。",
          unknown: "任务执行时出现了问题。",
        },
        advice: {
          less: "请减少工作量，或拆分成两个任务。",
          runNow: "按“立即执行”重试。",
          precise: "请更具体地说明任务内容，然后重试。",
          check: "请检查任务要求。",
          shorter: "请要求更简短的答复。",
          editPlace: "请编辑任务并选择答复位置。",
          unknown: (who: string) =>
            `按“立即执行”重试。如果再次发生，请告诉${who}。`,
          admin: "管理员",
        },
        pageRefusal: {
          task_running: "此任务正在执行。请在完成后重试。",
          run_queued:
            "此任务正在等待开始。请在完成后重试，或在“更多”中选择“暂停”以取消等待。",
          task_changed: "此任务已在别处更改，此处已显示最新内容。请重新更改。",
          task_finished: "此任务已结束。请选择“重新安排”以设置新的时间。",
          scheduler_unavailable: "定时任务目前不可用。请几分钟后重试。",
          trigger_failed: "无法启动任务。没有任何更改。请重试。",
          endTime:
            "此任务的最后一天已过，无法在此页更改。请选择“创建副本”来创建新任务。",
          times: (maximum: number) =>
            `此任务已完成全部 ${maximum} 次执行，无法在此页增加次数。请选择“创建副本”来创建新任务。`,
          quota: (limit: number) =>
            `未恢复任务。你有 ${limit} 个启用中的定时任务，已达到每人上限。请先暂停或删除一个任务。`,
          unavailable: (who: string) =>
            `现在无法添加任务。此处未运行定时任务，添加后也无法执行。${who}`,
          other: (product: string, who: string) =>
            `${product} 未接受此操作。请重试。如果再次发生，请告诉${who}。`,
        },
        schedulerCopy: {
          not_running:
            "定时任务目前没有运行。任务已保存，修复前不会到达执行时间。你仍可立即执行已有任务，但无法添加任务。",
          disabled_by_configuration:
            "此处已关闭定时任务。任务已保存，但不会按时执行。你仍可立即执行已有任务，但无法添加任务。",
          unavailable: "此处无法运行定时任务。任务已保存，但无法执行。",
          taskNotRunning:
            "定时任务目前没有运行。此任务已保存，修复前不会到达执行时间。你仍可自行启动此任务。",
          taskDisabled:
            "此处已关闭定时任务。此任务已保存，但不会按时执行。你仍可自行启动此任务。",
          taskUnavailable: "此处无法运行定时任务。此任务已保存，但无法执行。",
          askStart: (provider: string) => `请联系 ${provider} 恢复运行。`,
          askSwitchOn: (provider: string) =>
            `请联系 ${provider} 开启定时任务。`,
          askAdd: (provider: string) => `请联系 ${provider} 添加定时任务支持。`,
        },
        askAdmin: "请联系管理员。",
        showDetails: "详细信息",
        detail: (message: string) => `详细信息：${message}`,
      },
      quota: {
        count: (count, limit) =>
          `启用和运行中的定时任务：${count} 项，上限 ${limit} 项`,
        atLimit:
          "请先暂停或删除一项启用的任务，或等一项任务完成，再添加或恢复任务。",
        aboveLimit: (count, limit) =>
          `你有 ${count} 项定时任务处于启用或运行状态，上限为 ${limit} 项。现有任务会继续运行。若要添加或恢复任务，请先暂停或删除任务，直到启用和运行的任务少于 ${limit} 项。`,
      },
      refusals: {
        quota: (limit) =>
          `启用和运行中的定时任务上限为 ${limit} 项。请暂停或删除一项任务，或等一项任务完成后重试。`,
        quotaWithoutLimit:
          "启用和运行中的定时任务已达到上限。请暂停或删除一项任务，或等一项任务完成后重试。",
        messages: {
          once_in_past: "请为这项一次性任务选择将来的时间。",
          once_too_soon: "离任务开始的时间太近。请选择更晚的时间后重试。",
          once_time_passed:
            "这项一次性任务的原定时间已过。请选择将来的时间后重试。",
          invalid_request:
            "任务未能保存，因为有内容不符合要求。请检查各项填写内容后重试。",
          invalid_schedule:
            "计划无效。请检查 cron 表达式，或在“重复方式”中选择预设。",
          invalid_schedule_type:
            "此处不支持这种计划。请在“重复方式”中选择一种，或创建单次任务。",
          invalid_timezone: "无法识别该时区。请检查“时区”字段。",
          interval_too_short: "任务的重复间隔不能短于{minimumInterval}。",
          interval_too_long: "任务的重复间隔不能长于{maximumInterval}。",
          invalid_context_mode: "请选择“新线程”或“复用线程”。",
          reuse_thread_requires_thread:
            "复用线程需要指定一个对话。请输入线程 ID，或选择“新线程”。",
          thread_not_found:
            "找不到该对话，或它不属于你。请检查线程 ID，或选择“新线程”。",
          invalid_assistant: "此任务指定的智能体无法使用。",
          unknown_assistant: "此任务指定的智能体不存在，可能已被删除。",
          invalid_goal: "目标不符合要求，最多可填写 {characterLimit} 个字符。",
          goal_requires_fresh_thread:
            "有目标的任务每次都要新建线程。请选择“新线程”。",
          invalid_stop_condition:
            "停止条件不符合要求，最多可填写 {characterLimit} 个字符。",
          invalid_notification_group:
            "无法通知该群组。请选择你自己已连接的群组。",
          invalid_max_runs: "最大运行次数必须是大于零的整数。",
          end_at_in_past: "结束时间必须是将来的时间。",
          end_at_before_first_run:
            "结束时间早于首次运行。请设置更晚的结束时间。",
          frequent_requires_limit:
            "每小时运行超过一次的任务必须设置结束时间或最大运行次数，此页面无法设置这两项。请指定一个固定的分钟值，使任务每小时最多运行一次。",
          max_runs_not_above_used:
            "此任务已运行 {runsUsed} 次。请将最大运行次数设置为大于 {runsUsed}。",
          limits_exhausted:
            "此任务已用完全部 {maximumRuns} 次运行机会，此页面无法增加次数。请用“复制”创建新任务。",
          task_not_found:
            "此任务已不存在，可能已被删除。请重新加载页面以查看你的任务。",
          task_running: "此任务正在运行。请等待本次运行结束后重试。",
          run_queued:
            "此任务有一次运行正在等待开始。请等待运行结束后重试，或按“暂停”取消等待中的运行。",
          task_changed:
            "此任务在此期间已在别处被修改。请重新加载页面后再修改。",
          task_finished: "此任务已完成。按“恢复”可让它重新按计划运行。",
          scheduler_not_running:
            "现在无法创建新任务。当前没有服务执行定时计划，任务将无法运行。请联系管理员。",
          scheduler_unavailable: "定时任务暂不可用。请过几分钟再试。",
          trigger_failed: "任务未能启动。请重试。",
        },
        endTimeExhausted:
          "此任务的结束时间已过，此页面无法更改结束时间。请用“复制”创建新任务。",
        generic: "未能完成定时任务操作。",
      },
      notice: {
        failed: (title, day, time) => `“${title}”在${day} ${time}未完成。`,
        failures: (title, count, day, time) =>
          `“${title}”有 ${count} 次未完成，最近一次是在${day} ${time}。`,
        paused: (product, title, day) => `${product}在${day}暂停了“${title}”。`,
        failedTasks: (count) => `有 ${count} 个定时任务未完成。`,
        pausedTasks: (count) => `有 ${count} 个定时任务已暂停。`,
        mixedTasks: (count, failed, paused) =>
          `有 ${count} 个定时任务需要查看：${failed} 个未完成，${paused} 个已暂停。`,
        failedMark: (count) => `定时任务：${count} 个任务未完成`,
        pausedMark: (count) => `定时任务：${count} 个任务已暂停`,
        mixedMark: (count) => `定时任务：${count} 个任务需要查看`,
        timeInZone: (time, zone) =>
          `${time}（${zone === "UTC" ? zone : `${zone} 时间`}）`,
        open: "打开任务",
        openList: "打开定时任务",
        dismiss: "关闭通知",
        dismissFailed: "无法清除任务通知，请重试。",
      },
      outcome: {
        failing: "运行失败",
        openConversation: "打开对话",
        details: "错误详情",
        unknownFailure: "任务未能完成。请查看详情后重试。",
        noConversation: "本次运行未启动对话。",
        errors: {
          restarted: "任务完成前服务器已重启。请重试。",
          lease_lost: "任务运行期间服务器停止响应。请重试。",
          queue_timeout: "任务等待启动的时间过长。请稍后重试。",
          paused_while_queued: "任务在启动前已暂停。准备好后可以恢复。",
          deleted_while_queued:
            "任务在启动前已删除。如仍有需要，请创建新任务。",
          end_reached:
            "任务已达到预定的结束条件。如需再次运行，请设置新的计划。",
          interrupted: "任务在完成前已停止。如有需要，可以再次运行。",
          agent_stop: "任务已达到停止条件。请检查该条件后再恢复。",
          consecutive_unmet: "任务连续三次未达到目标。请检查目标后再恢复。",
          schedule_invalid: "无法计算下次运行时间。请修正计划后再恢复。",
          stopped_early: "任务在完成前停止。请检查任务后重试。",
          sandbox_capacity_exceeded: "没有可用的任务执行空间。请稍后重试。",
          loop_capped: "任务反复执行相同操作后停止。请修改指令后重试。",
          token_capped: "任务用完了可用的文本额度。请缩短指令后重试。",
          safety_capped: "模型拒绝继续。请检查指令后再试。",
          model_length_capped: "回答超过长度限制。请缩短回答要求后重试。",
          subagent_limit_capped:
            "任务需要的协作者超过可用数量。请将其拆成较小的任务后重试。",
          time_limit: "任务超过了运行时限。请尝试更短的任务。",
        },
      },
      scheduleType: {
        cron: "重复",
        once: "单次",
      },
      preset: {
        label: "重复方式",
        hourly: "每小时",
        daily: "每天",
        weekly: "每周",
        monthly: "每月",
        custom: "自定义 cron",
      },
      fields: {
        minute: "分钟",
        time: "时间",
        weekday: "在",
        dayOfMonth: "几号",
        cron: "cron 表达式",
        cronPlaceholder: "0 9 * * *",
        runAt: "运行时间",
        timezone: "时区",
      },
      weekdays: {
        mon: "周一",
        tue: "周二",
        wed: "周三",
        thu: "周四",
        fri: "周五",
        sat: "周六",
        sun: "周日",
      },
      preview: "预览",
      cronHelp: "打开 crontab.guru",
      create: {
        title: "创建定时任务",
        taskTitle: "任务标题",
        prompt: "提示词",
        submit: "创建",
        fillRequired: "请填写所有必填项",
      },
      context: {
        fresh: "新线程",
        reuse: "复用线程",
        threadIdPlaceholder: "线程 ID",
        reuseNoticeTitle: "使用该线程的历史对话",
        reuseNoticeDescription: `如果触发时该线程正在运行，${product} 会将本次执行排队，并在线程空闲后启动；超过配置的最长等待时间后会标记为失败。`,
      },
      scheduler: {
        offTitle: "定时执行已关闭",
        offDescription:
          "你的定时任务仍然保存着，但没有任何程序在执行它们，所显示的时间不会自动触发。你仍可以用“立即触发”手动运行一次。需要管理员重新开启定时执行。",
        unavailableTitle: "没有任何程序在执行这些定时任务",
        unavailableDescription:
          "你的定时任务仍然保存着，但此工作区没有调度程序，所显示的时间不会触发。需要管理员添加调度程序。",
        stoppedTitle: "调度程序已停止",
        stoppedDescription:
          "定时执行已开启，但此处没有调度程序在运行，所显示的时间不会自动触发。你仍可以用“立即触发”手动运行一次。需要管理员将其重新启动。",
        overdue: "该时间已过去",
      },
      actions: {
        edit: "编辑",
        cancelEdit: "取消编辑",
        pause: "暂停",
        resume: "恢复",
        trigger: "立即触发",
        duplicate: "复制",
        duplicateTitleSuffix: "（副本）",
        delete: "删除",
      },
      deleteConfirm: "确定要删除该定时任务吗？此操作不可撤销。",
      errors: {
        create: "创建定时任务失败",
        update: "更新定时任务失败",
        pause: "暂停定时任务失败",
        resume: "恢复定时任务失败",
        trigger: "触发定时任务失败",
        delete: "删除定时任务失败",
      },
      edit: {
        titlePlaceholder: "编辑标题",
        promptPlaceholder: "编辑提示词",
        submit: "保存编辑",
      },
    },

    // Agents
    agents: {
      title: "自定义智能体",
      description: "创建和管理具有专属 Prompt 与能力的自定义智能体。",
      newAgent: "新建智能体",
      emptyTitle: "还没有自定义智能体",
      emptyDescription: "创建你的第一个自定义智能体，设置专属系统提示词。",
      featureDisabledTitle: "智能体功能未启用",
      featureDisabledDescription: "该功能未在此服务器上启用，请联系管理员。",
      chat: "对话",
      delete: "删除",
      deleteConfirm: "确定要删除该智能体吗？此操作不可撤销。",
      deleteSuccess: "智能体已删除",
      newChat: "新对话",
      createPageTitle: "设计你的智能体",
      createPageSubtitle: "描述你想要的智能体，我来帮你通过对话创建。",
      nameStepTitle: "给新智能体起个名字",
      nameStepHint:
        "只允许字母、数字和连字符，存储时自动转为小写（例如 code-reviewer）",
      nameStepPlaceholder: "例如 code-reviewer",
      nameStepContinue: "继续",
      nameStepInvalidError: "名称无效，只允许字母、数字和连字符",
      nameStepAlreadyExistsError: "已存在同名智能体",
      nameStepNetworkError: "网络请求失败，请检查网络或后端连接",
      nameStepCheckError: "无法验证名称可用性，请稍后重试",
      nameStepCheckErrorWithDetail: "名称校验失败：{detail}",
      nameStepApiDisabledError:
        "服务器未开启自定义智能体管理功能，请联系管理员。",
      nameStepBootstrapMessage:
        "新智能体的名称是 {name}。请先帮我设计它的用途、行为方式和 SOUL.md，再保存它。",
      save: "保存智能体",
      saving: "正在保存智能体...",
      saveRequested: `已提交保存请求，${product} 正在根据当前对话生成并保存初版智能体。`,
      saveHint:
        "你可以在右上角的菜单里随时保存这个智能体，就算目前还只是初稿也可以。",
      saveCommandMessage:
        "请现在根据我们目前已经讨论的全部内容保存这个自定义智能体。这就是我明确的保存确认。如果仍有少量细节缺失，请根据上下文做出合理假设，生成一份简洁的英文初始 SOUL.md，并直接调用 setup_agent，不要再向我索要额外确认。",
      agentCreatedPendingRefresh: `智能体已创建，但 ${product} 暂时还无法读取到它。请稍后刷新当前页面。`,
      more: "更多操作",
      agentCreated: "智能体已创建！",
      startChatting: "开始对话",
      backToGallery: "返回 Gallery",
      settings: "模型设置",
      settingsTitle: "模型设置",
      settingsDescription:
        "为该智能体选择默认模型和生成参数，修改在下一条消息生效。",
      settingsModel: "默认模型",
      settingsModelDefault: "使用全局默认",
      settingsTemperature: "温度",
      settingsTemperatureHint: "0 = 确定性输出，越高越发散（0–2）。",
      settingsMaxTokens: "最大输出 token",
      settingsMaxTokensPlaceholder: "继承模型配置",
      settingsThinking: "思考模式",
      settingsThinkingOn: "开启",
      settingsThinkingOff: "关闭",
      settingsReasoningEffort: "推理强度",
      settingsInherit: "继承",
      settingsSaved: "模型设置已保存",
      settingsInvalidTemperature: "温度必须在 0 到 2 之间",
      settingsInvalidMaxTokens: "最大输出 token 必须为不超过 200,000 的正整数",
    },

    // Breadcrumb
    breadcrumb: {
      workspace: "工作区",
      chats: "对话",
    },

    blocking: {
      notFoundDetail: "对话或文件可能已被删除，也可能是地址输入有误。",
      supportLine: (provider) => `服务与支持：${provider}`,
      supportName: (provider) => `${provider} 支持`,
      loadingWorkspace: "正在加载工作区",
      notFoundTitle: "未找到页面",
      notFoundMessage: "此地址无法打开页面。",
      goToStart: "返回首页",
      errorTitle: "页面暂不可用",
      errorMessage: "无法加载此页面。",
      retry: "重试",
    },

    // Workspace
    workspace: {
      settingsSignedIn: (person) => `已登录为 ${person}。设置及更多`,
      signedInAs: (address) => `已登录为 ${address}`,
      skipToMessage: "跳到消息输入框",
      skipToContent: "跳到内容",
      offlineHeading: `${product} 无法连接到服务器。`,
      offlineUnknownHeading: "无法连接到服务器。",
      offlineBody: "服务器响应后才能打开此页面。系统每隔几秒会自动重试。",
      offlineLastTried: (time, seconds) =>
        `上次尝试时间为 ${time}。将在 ${seconds} 秒后重试。`,
      offlineTryNow: "立即重试",
      providerSupport: (providerName) => `联系 ${providerName} 支持`,
      settingsAndMore: "设置和更多",
      about: `关于 ${product}`,
      logout: "退出登录",
      gatewayUnavailable: "网关暂时不可用。",
      gatewayUnavailableRetrying: "正在后台重试…",
      connectionUnreachable: `${product} 无法连接到服务器。你现在执行的操作可能无法保存或发送。正在重试…`,
      connectionRestored: "已重新连接。",
      modelLoadFailed:
        "模型列表加载失败，模型选择和 Token 用量信息可能暂时不可用。",
      modelLoadRetry: "重试",
      modelLoadRetrying: "正在重试…",
    },

    // Download all my data
    accountExport: {
      menuItem: "下载我的全部数据",
      title: "下载我的全部数据",
      description: `${product} 中你的数据副本，包括对话和其中的文件、我的文件、${product} 对你的记忆、计划任务和设置。下载中附有完整清单。`,
      onlyYours:
        "只包含你自己的内容，不含他人的内容，也不含你保存的密码、密钥或连接设置。",
      closeAnytime: "准备可能需要一些时间。你可以关闭后再回来。",
      keepsGoing: "你可以关闭后再回来。准备工作将继续进行。",
      start: "准备我的下载",
      preparing: "正在准备你的下载…",
      stop: "停止准备",
      stopped: "已停止。未生成下载。",
      deleted: "下载已删除。你账户中的内容未被删除。",
      singleFile: "你的下载",
      download: "下载",
      downloaded: "已下载",
      lessThanMB: "小于 1 MB",
      keptWhileDownloading: "文件下载期间会保留此副本。",
      allDownloaded:
        "全部文件已下载。此副本将在几分钟后删除，在此之前可以再次下载任意文件。你账户中的内容不会被删除。",
      whatIsInside: "包含哪些内容",
      deleteNow: "删除此下载",
      deleteFailed: "无法删除此下载。请重试。",
      gone: "之前的下载已删除。你可以重新准备。",
      noSpace: `${product} 的空间不足，无法准备下载。请联系管理员。`,
      failed: "无法准备你的下载。请重试。",
      tryAgain: "重试",
      busy: "正在为其他人准备下载。请几分钟后重试。",
      unavailable: "此处不提供下载全部数据的功能。",
      loadFailed: `${product} 无法检查你的下载。`,
      conversationsProgress: (done: number, total: number) =>
        `对话：${done}/${total}`,
      filesProgress: (done: number, total: number) => `文件：${done}/${total}`,
      ready: (time: string) =>
        `你的下载已准备好，包含截至 ${time} 的所有内容。`,
      part: (number: number, count: number) =>
        `第 ${number} 部分，共 ${count} 部分`,
      downloadPart: (number: number, count: number) =>
        `下载第 ${number} 部分，共 ${count} 部分`,
      multiPart: (count: number) =>
        `共 ${count} 个文件。请全部下载，然后在同一个文件夹中打开。`,
      megabytes: (amount: string) => `${amount} MB`,
      gigabytes: (amount: string) => `${amount} GB`,
      availableUntil: (time: string) =>
        `保留至 ${time}。开始下载后，保留时间会延长。`,
      todayAt: (time: string) => `今天 ${time}`,
      skipped: (count: number) =>
        `有 ${count} 项未能包含在内。下载中的说明列出了这些项目及原因。`,
      noSpaceAdmin: (provider: string) =>
        `${product} 的空间不足，无法准备下载。请联系 ${provider} 增加空间。`,
    },

    // Conversation
    reply: {
      copy: "复制",
      copied: "已复制。",
      more: "更多",
      menuTitle: "此回复",
      again: "再问一次",
      againFailed: "未能开始新的回复。请重试。",
      againDetail: "为同一条消息重新撰写回复",
      edit: "编辑我的消息并再问一次",
      editDetail: "文件、记忆以及已在外部执行的操作不会撤销",
      branchDetail: "从此回复创建你自己的新对话，并复制其中的文件",
      stopped: "你停止了此回复。",
      stoppedDetail: "回复尚未完成。",
      stoppedBeforeReply: "回复开始前，你停止了这次请求。",
      reconnecting: "此回复尚未完成。",
      reconnectingDetail: (product) =>
        `撰写回复时连接中断。${product} 正在尝试获取剩余内容。`,
      interrupted: "此回复未完成。",
      interruptedDetail: "撰写回复时连接中断，无法获取剩余内容。",
      working: "正在处理…",
      workingStep: (sentence) => `${sentence}…`,
      elapsedSeconds: (seconds) => `${seconds} 秒`,
      stepDidNotFinish: (sentence) => `未完成：${sentence}`,
      showSteps: "显示步骤",
      hideSteps: "隐藏步骤",
      stepCount: (count) => `${count} 个步骤`,
      filesRead: (count) => `读取了 ${count} 个文件`,
      filesCreated: (count) => `生成了 ${count} 个文件`,
      filesReadAndCreated: (read, created) =>
        `读取了 ${read} 个文件，生成了 ${created} 个文件`,
      tableName: (subject) => `表格：${subject}。横向滚动查看更多列。`,
      tableHint: "右侧还有更多列，请横向滚动表格。",
      tableEnd: "已到表格末尾。",
      openFile: (name, kind) => `打开 ${name}，${kind}`,
      downloadFile: (name) => `下载 ${name}`,
      downloadBoth: "下载两个文件",
      downloadAll: (count) => `下载全部 ${count} 个文件`,
      word: "Word 文档",
      excel: "Excel 电子表格",
      powerpoint: "PowerPoint 演示文稿",
      pdf: "PDF",
      text: "文本文档",
      picture: "图片",
      genericFile: (extension) => `${extension} 文件`,
      unnamedKind: "文件",
      shared: "已与所有人共享",
      saved: "已存入我的文件",
    },
    newChat: {
      heading: "新对话",
      gettingReady: (product: string) => `${product} 正在准备…`,
      waitingToSend: (product: string) =>
        `你可以先开始输入。${product} 准备好后，按发送即可发送消息。`,
      attach: "添加文件并提问",
      attachDetail: "电子表格、PDF、文档或照片",
      voice: "把问题说出来",
      voiceDetail: "你的话会转成文字显示在输入框中，供你检查",
      type: "输入问题",
      typeDetail: "用自己的话提问",
    },
    composer: {
      message: "消息",
      placeholder: "输入消息",
      attach: "附件",
      attachTitle: "添加文件",
      device: "选择文件或拍照",
      speak: "说出你的消息",
      options: "此消息的选项",
      optionsShort: "选项",
      modelAnswersOneWay: (model) =>
        `${model} 只有一种回答方式。若需要更审慎或更详尽的回答，请选择另一个模型。`,
      care: "回答的详尽程度",
      quick: "快速",
      quickHelp: "立即回答，适合简单问题，但可能遗漏复杂问题中的细节。",
      careful: "仔细",
      carefulHelp: "想清楚再回答，需要更多时间。",
      thorough: "深入",
      thoroughHelp:
        "制定可见的计划并分工处理。最耗时，适合需要多个步骤的大任务。",
      advanced: "更多设置",
      polish: "改善我的消息措辞",
      polishHelp: "发送前可以查看修改后的措辞，也可以撤销。",
      stop: "停止",
      timing: "何时发送下一条消息",
      queue: "等这次回答结束后发送",
      queueHelp: "回答结束后发送消息。可随消息一起发送文件。",
      steer: "用于这次回答",
      steerHelp: "改变当前正在撰写的回答。仅限文字。",
      queued: "等待中。回答结束后会发送。",
      steering: "等待用于这次回答。",
      applied: "已用于上面的回答。",
      unapplied: "未使用：回答先结束了。",
      notSent: "未发送。",
      signedOut: "你已退出登录。请重新登录后再发送。你的消息已保留在这里。",
      signIn: "登录",
      retry: "重新发送",
      longTitle: "这段对话越来越长了。",
      longDetail: "如果要换一个话题，新对话可以更好地回答。",
      model: "模型",
      failed: "你的消息已保留在这里。请重试。",
      answering: (setting) => `此消息的选项。回答方式：${setting}`,
      attachFor: (name) => `为 ${name} 添加文件`,
      limits: (count, single, total) =>
        `最多 ${count} 个文件，单个不超过 ${single}，合计不超过 ${total}`,
      remove: (name) => `移除 ${name}`,
      stillWriting: (product) =>
        `${product} 仍在撰写这段对话的回答。请等待或停止当前回答，再重新发送。`,
      offline: (product) => `${product} 无法连接服务器。你的消息已保留在这里。`,
      notAdded: (name) => `未添加 ${name}。`,
      notAddedCount: (count) => `有 ${count} 个文件未添加。`,
      oneLimit: (size) => `它超过了单个文件的上限 ${size}。`,
      countLimit: (count) => `每条消息最多可附加 ${count} 个文件。`,
      totalLimit: (size) => `每条消息的文件总大小上限是 ${size}。`,
    },

    chatHeader: {
      downloadFile: (name) => `下载 ${name}`,
      closeBrowser: "关闭浏览器面板",
      more: "此对话的更多操作",
      files: "文件",
      filesTitle: "此对话中的文件",
      fileCount: (n) => `${n} 个文件`,
      noFiles: "此对话暂无文件。",
      download: "下载此对话",
      markdown: "文本（Markdown）",
      json: "数据（JSON）",
      scheduled: "此对话的定时任务",
      active: "正在运行",
      activeCount: (n) => `${n} 个任务正在运行`,
      rename: "重命名此对话",
      name: "名称",
      emptyName: "请输入此对话的名称。",
      delete: "删除对话…",
      deleteConfirm: (title) => `删除“${title}”？此操作无法撤销。`,
      deleted: "对话已删除。",
      share: "与公司所有人分享对话…",
      shareHint: "公司里的所有人都可以阅读此副本",
      stopShare: "停止分享此对话",
      sharedHint: "已与公司所有人分享",
      shared: "已在“对话”中与公司所有人分享。",
      unshared: "已停止分享。",
      outside:
        "要发给公司外部人员，请使用此对话菜单中的“下载此对话”下载对话记录。",
      peopleControl: (n) => `此对话中的人员：${n} 人`,
      peopleCount: (n) => `${n} 人`,
      openSynth: (name) => `打开 ${name} 的页面`,
      synthFiles: "此对话的文件",
      leave: "从我的列表中移除…",
      you: "（你）",
    },

    conversation: {
      noMessages: "还没有消息",
      startConversation: "开始新的对话以查看消息",
      branchCreated: "已创建分叉对话",
      branchFailed: "创建分叉对话失败。",
      streamReplayGap: "部分实时更新已过期，已从持久化状态恢复对话。",
      sandboxBusy: "沙箱暂时不可用，请稍后重试。",
      streamServerError: (status) =>
        `服务暂时不可用（HTTP ${status}），请稍后重试。`,
      outlineLabel: "对话章节",
      outlineAttachmentFallback: "图片或文件消息",
    },

    // Chats
    chats: {
      searchChats: "搜索聊天",
      clearSearch: "清除搜索",
      emptyTitle: "还没有聊天。",
      emptyHint: (product) => "问问 " + product + "，开始第一次聊天。",
      loadFailed: "无法加载聊天。",
      today: "今天",
      yesterday: "昨天",
      moreForChat: (title) => "“" + title + "”的更多操作",
      renameChatTitle: "重命名此聊天",
      chatName: "名称",
      missingChatName: "请为聊天命名。",
      deleteChatAction: "删除…",
      deleteChatTitle: "删除此聊天？",
      deleteChatHint:
        "此聊天及其文件将被删除，无法恢复。你保存到“我的文件”的文件会保留。",
      deletedChat: (title) => "已删除“" + title + "”。",
      deleteChat: "删除对话？",
      deleteConfirm: (title) => `删除“${title}”及其侧边对话？此操作无法撤销。`,
      deleteFailed: "无法删除对话，请重试。",
      deleting: "正在删除…",
      conversations: "对话",
      messages: "消息",
      userRole: "用户",
      assistantRole: "助手",
      readingHistory: "正在读取你之前的对话，结果可能不完整。",
      stillReading: "仍在读取，请稍等一分钟再搜索。",
      messagesUnavailable: "目前无法获取消息搜索结果。",
      noMatchingMessages: "没有找到匹配的消息。",
      messageContext: "消息上下文",
      openConversation: "打开对话",
      messageUnavailable: "这条消息已不可用。",
      contextFailed: "无法加载上下文消息。",
      branchLabel: (title, parentTitle) => `${title}，分叉自 ${parentTitle}`,
      moreResults: "更多结果",
      moreResultsFailed: "暂时无法加载更多结果。",
      searchFailed: "对话搜索暂时不可用。",
      retrySearch: "重试",
      searching: "正在搜索…",
      noMatchingTitle: (query) => "没有与“" + query + "”匹配的聊天。",
      loadingMore: "正在加载...",
      loadOlderChats: "加载更早的对话",
      pinChat: "置顶对话",
      unpinChat: "取消置顶",
      pinFailed: "无法置顶此对话。请重试。",
      unpinFailed: "无法取消置顶此对话。请重试。",
      pinChatFailed: "更新对话置顶状态失败",
    },

    // Sidecar
    sidecar: {
      title: "侧边对话",
      open: "打开侧边对话",
      close: "关闭侧边对话",
      delete: "删除侧边对话",
      deleteConfirm:
        "确定要删除该侧边对话吗？此操作不可撤销。如果只是想隐藏，请使用顶部的侧边对话开关。",
      deleteSuccess: "侧边对话已删除",
      deleteFailed: "删除侧边对话失败。",
      addToConversation: "添加到对话",
      askInSideChat: "在侧边聊天中提问",
      reference: "引用",
      selectedTextFragment: "{count} 个已选文本片段",
      selectedTextFragments: "{count} 个已选文本片段",
      clearReferences: "清除已选引用",
      emptyTitle: "继续深入追问",
      emptyDescription: "基于引用内容单独追问。",
      placeholder: "继续深入追问...",
      send: "发送",
      sendFailed: "侧边对话发送失败。",
      noContext: "未选择上下文",
      continuing: "继续当前侧边对话",
      selectionCrossesMessages:
        "选区跨越了多条消息，请在同一条回复内选择要引用的文本。",
    },

    // Channels
    channels: {
      title: "渠道",
      connect: "连接",
      modify: "修改",
      reconnect: "重新连接",
      disconnect: "断开连接",
      connected: "已连接",
      notConnected: "未连接",
      pending: "待完成",
      revoked: "已断开",
      disabled: "已停用",
      unconfigured: "未配置",
      unavailable: "当前无法使用渠道连接。",
      unavailableShort: "不可用",
      setupTitle: (name: string) => `连接 ${name}`,
      setupEditTitle: (name: string) => `修改 ${name}`,
      setupDescription:
        "填写当前服务进程需要的配置值。这些内容不会写入 config.yaml。",
      saveAndConnect: "保存并连接",
      saveChanges: "保存修改",
      descriptions: {
        buzz: `通过 ${product} 智能体接收 Buzz 频道消息和私聊。`,
        telegram: `通过 ${product} Bot 接收 Telegram 私聊消息。`,
        slack: "接收 Slack 工作区消息和提及。",
        discord: `通过 ${product} Bot 接收 Discord 服务器消息。`,
        feishu: `通过 ${product} 应用接收飞书和 Lark 消息。`,
        dingtalk: `通过 ${product} Bot 接收钉钉 Stream Push 消息。`,
        wechat: `通过 ${product} Bot 接收微信 iLink 消息。`,
        wecom: `通过 ${product} AI Bot 接收企业微信消息。`,
      },
      connectedAs: (name: string) => `已连接为 ${name}。`,
    },

    // Page titles (document title)
    pages: {
      appName: product,
      chats: "对话",
      newChat: "新对话",
      untitled: "未命名",
    },

    // Tool calls
    toolCalls: {
      moreSteps: (count: number) => `查看其他 ${count} 个步骤`,
      lessSteps: "隐藏步骤",
      executeCommand: "执行命令",
      presentFiles: "展示文件",
      showWebPage: "提供页面链接",
      proposeAssignment: "提议任务",
      needYourHelp: "需要你的协助",
      useTool: (toolName: string) => `使用 “${toolName}” 工具`,
      searchFor: (query: string) => `搜索 “${query}”`,
      searchForRelatedInfo: "搜索相关信息",
      searchForRelatedImages: "搜索相关图片",
      searchForRelatedImagesFor: (query: string) => `搜索相关图片 “${query}”`,
      searchOnWebFor: (query: string) => `在网络上搜索 “${query}”`,
      viewWebPage: "查看网页",
      listFolder: "列出文件夹",
      readFile: "读取文件",
      writeFile: "写入文件",
      clickToViewContent: "点击查看文件内容",
      writeTodos: "更新 To-do 列表",
      skillInstallTooltip: `安装技能并使其可在 ${product} 中使用`,
      browserNavigate: (url: string) => `在浏览器中打开 ${url}`,
      browserNavigateGeneric: "在浏览器中打开页面",
      browserClick: "在浏览器中点击元素",
      browserType: "在浏览器中输入内容",
      browserSnapshot: "在浏览器中读取页面",
      browserGetText: "在浏览器中读取页面文本",
      browserBack: "在浏览器中返回上一页",
      browserScreenshot: "浏览器截图",
      browserClose: "关闭浏览器",
    },

    humanInput: {
      submitFailed: "你的回答未发送。请重试。",
      answered: "已回答",
      pending: "发送中...",
      readOnly: "只读",
      otherLabel: "其他回答",
      otherPlaceholder: "输入其他回答...",
      submit: "提交",
      emptyError: "请输入回答后再提交。",
      requiredError: "请填写所有必填字段后再提交。",
      requiredA11yLabel: "必填",
      selectPlaceholder: "请选择...",
      answeredValue: (value: string) => `已回答：${value}`,
    },

    uploads: {
      filesFull: (file, support) =>
        `您的文件存储已满，未添加 ${file}。请删除“我的文件”中的文件或旧对话，然后重试。如果仍然不够，请联系${support}增加存储。`,
      uploading: "上传中...",
      uploadingFiles: "文件上传中，请稍候...",
      limitsHint: (
        maxFiles: number,
        maxFileSize: string,
        maxTotalSize: string,
      ) =>
        `添加附件（最多 ${maxFiles} 个，单文件不超过 ${maxFileSize}，总计不超过 ${maxTotalSize}）。支持常规文件类型；macOS .app 应先压缩。`,
      filesTooLarge: (files: string, maxFileSize: string) =>
        `${files} 超过单文件 ${maxFileSize} 的限制，未被添加。`,
      tooManyFiles: (count: number, maxFiles: number) =>
        `有 ${count} 个文件未被添加；一次最多添加 ${maxFiles} 个文件。`,
      totalSizeTooLarge: (count: number, maxTotalSize: string) =>
        `有 ${count} 个文件未被添加；附件总大小不能超过 ${maxTotalSize}。`,
    },

    subtasks: {
      subtask: "子任务",
      executing: (count: number) =>
        `${count > 1 ? "并行" : ""}执行 ${count} 个子任务`,
      in_progress: "子任务运行中",
      completed: "子任务已完成",
      failed: "子任务失败",
    },

    // Token Usage
    tokenUsage: {
      title: "Token 用量",
      label: "Tokens",
      input: "输入",
      output: "输出",
      total: "总计",
      view: "显示方式",
      unavailable:
        "暂无 Token 用量。只有模型成功返回且供应商提供 usage_metadata 时才会显示。",
      unavailableShort: "未返回用量",
      collecting: "统计中",
      note: "顶部总量优先使用后端持久化的线程用量；当当前回复仍在流式返回时，还会叠加可见的进行中用量。每轮和调试用量只来自当前可见消息，可能与平台账单页不完全一致。",
      presets: {
        off: "关闭",
        summary: "总览",
        perTurn: "每轮",
        debug: "调试",
      },
      presetDescriptions: {
        off: "隐藏顶部和会话内的 token 展示。",
        summary: "只在顶部显示当前对话累计 token。",
        perTurn: "显示顶部累计，并为每轮 assistant 回复显示一条汇总 token。",
        debug: "显示顶部累计，并展示按步骤归类的 token 调试信息。",
      },
      finalAnswer: "最终回复",
      stepTotal: "步骤总计",
      sharedAttribution: "该 token 由此步骤中的多个动作共同消耗",
      subagent: (description: string) => `子任务：${description}`,
      startTodo: (content: string) => `开始 To-do：${content}`,
      completeTodo: (content: string) => `完成 To-do：${content}`,
      updateTodo: (content: string) => `更新 To-do：${content}`,
      removeTodo: (content: string) => `移除 To-do：${content}`,
    },

    contextUsage: {
      label: "上下文",
      title: "上下文窗口",
      badgeAriaLabel: (percentage: string) => `上下文窗口已使用 ${percentage}%`,
    },

    // Shortcuts
    shortcuts: {
      searchActions: "搜索操作...",
      noResults: "未找到结果。",
      actions: "操作",
      keyboardShortcuts: "键盘快捷键",
      keyboardShortcutsDescription: `使用键盘快捷键更快地操作 ${product}。`,
      openCommandPalette: "打开命令面板",
      toggleSidebar: "显示或隐藏菜单",
    },

    // Settings
    settings: {
      providerEnablement: "自定义功能需要服务提供方启用。",
      customizationUnavailable: "这里无法更改此设置。请联系管理员。",
      title: "设置",
      sections: {
        account: "账号",
        appearance: "外观",
        channels: "渠道",
        integrations: "集成",
        memory: "记忆",
        tools: "工具",
        subagents: "子智能体",
        skills: "技能",
        notification: "通知",
        customAgents: "自定义智能体",
        about: "关于",
        people: "人员和席位",
        providerKeys: "服务提供方密钥",
      },
      navigation: {
        sectionsLabel: "设置分类",
        back: "返回设置",
        more: "更多",
        administrators: "管理员设置",
        system: "跟随此设备",
        notificationsUnavailable: "此浏览器不支持通知",
        notificationsBlocked: "此浏览器已阻止通知",
        on: "已开启",
        off: "已关闭",
        telegramUnavailable: "公司尚未设置",
        telegramNotConnected: "未连接",
        telegramWaiting: "等待你按下开始",
        telegramDisconnected: "已断开连接",
        bots: (n: number) => `已连接 ${n} 个机器人`,
        facts: (n: number) => `${n} 条记忆`,
        noFacts: "暂无记忆",
        reconnect: (n: number) => `${n} 个连接需要重新连接`,
        connected: (n: number) => `已连接 ${n} 个`,
        noneConnected: "尚无连接",
        noConnectionsEnabled: "没有已启用的服务",
        version: "版本",
        versionAndSupport: "版本与支持",
        advanced: "适合进阶使用",
        seats: (n: number, m: number) => `已使用 ${n} 个席位，共 ${m} 个`,
      },
      customAgents: {
        body: "自定义智能体是一组保存好的指令、模型和工具，供你自己的对话使用。它没有自己的文件或记忆，只有你能使用。大多数人只需要 Synth。",
        open: "打开自定义智能体",
      },
      memory: {
        title: "记忆",
        description: `${product} 从对话中了解了哪些关于你的信息。它会用这些信息更好地回答你。`,
        inShort: "简而言之",
        facts: "事实",
        addFact: "添加事实",
        factTitle: "关于你的一条事实",
        editFactTitle: "修改这条事实",
        addFactSuccess: "已添加。",
        editFactSuccess: "已保存。",
        clearAll: "忘记所有内容",
        clearWarning: "删除摘要和所有事实。此操作无法撤销。",
        clearAllConfirmTitle: `忘记 ${product} 记得的所有关于你的信息？`,
        clearAllSuccess: "已忘记所有内容。",
        factDeleteConfirmTitle: "删除这条事实？",
        factDeleteConfirmDescription: "它会立即删除，无法恢复。",
        factDeleteSuccess: "已删除。",
        factContentLabel: `${product} 应记住的内容`,
        factValidationContent: `请输入 ${product} 应记住的内容。`,
        noFacts: "没有事实。",
        summaryReadOnly: `此摘要由 ${product} 自行撰写，无法在这里修改。选择“忘记所有内容”可删除它。`,
        memoryFullyEmpty: `暂时没有内容。${product} 会在使用过程中逐渐补充。你也可以自行添加。`,
        searchPlaceholder: "搜索记住的内容",
        noMatches: "没有匹配项。",
        loadFailed: "无法加载记忆。",
        changeUnconfirmed:
          "无法确认更改已保存。请选择“重试”，操作不会重复执行。",
        addAction: "添加",
        change: "修改",
        deleteAction: "删除事实",
        openConversation: "打开对话",
        unknownDate: "日期未知",
        clearAllConfirmDescription: (count) =>
          `这将删除摘要和 ${count} 条事实，无法撤销。你的对话、文件和合成助手的记忆都不会受到影响。`,
        manualRow: (date) => `由你添加 · ${date}`,
        conversationRow: (date) => `来自对话 · ${date}`,
        manualOrigin: (date) => `由你于 ${date} 添加。`,
        conversationOrigin: (date) => `来自 ${date} 的对话。`,
        tryAgain: "重试",
        markdown: {
          overview: "概览",
          userContext: "用户上下文",
          work: "工作",
          personal: "个人",
          topOfMind: "近期关注（Top of mind）",
          historyBackground: "历史背景",
          recentMonths: "近几个月",
          earlierContext: "更早上下文",
          longTermBackground: "长期背景",
          updatedAt: "更新于",
          facts: "事实",
          empty: "（空）",
          table: {
            category: "类别",
            confidence: "置信度",
            confidenceLevel: {
              veryHigh: "极高",
              high: "较高",
              normal: "一般",
              unknown: "未知",
            },
            content: "内容",
            source: "来源",
            createdAt: "创建时间",
            view: "查看",
          },
        },
      },
      appearance: {
        namedTheme: "主题",
        chooseTheme: "选择主题",
        sameVersions: "这个主题在浅色和深色下看起来相同。",
        syncHint:
          "无论在哪里登录，都会使用同一个主题。浅色或深色和语言设置保存在此浏览器中。",
        category: "类别",
        categoryCount: (category: string, count: number) =>
          `${category}（${count}）`,
        themesIn: (category: string) => `${category}中的主题`,
        defaultCategory: (category: string) => `${category} · 默认主题`,
        theDefault: "默认主题",
        using: (theme: string) => `正在使用 ${theme}。`,
        usingChanged: (theme: string, original: string) =>
          `现在使用 ${theme}。之前使用 ${original}。`,
        undo: "撤销",
        done: "完成",
        themeTitle: "浅色或深色",
        system: "与此设备相同",
        light: "浅色",
        dark: "深色",
        languageTitle: "语言",
        browserHint: "浅色或深色外观和语言设置都保存在此浏览器中。",
      },
      about: {
        askAdministrator: "如果有问题或缺少内容，请询问管理员。",
        providedBy: (provider) => `由 ${provider} 为您的公司提供。`,
        support: "服务和支持",
        opensSupport: (provider) => `打开 ${provider} 的支持页面`,
        version: "版本",
        copy: "复制",
        copied: "已复制",
        copyFailed: "无法复制版本号。",
        versionHint: "管理员可能会请您提供版本号。",
        providerVersionHint: (provider) => `${provider} 可能会请您提供版本号。`,
        unnamedProviderVersionHint: "您的服务提供商可能会请您提供版本号。",
      },
      tools: {
        connection: {
          givenCount: (n) => `已为 ${n} 个 Synth 开启`,
          changedFor: (n) => `此更改将在这 ${n} 个 Synth 的下一次操作时生效。`,
          removeGiven: (name, n) =>
            `要移除「${name}」吗？聊天中将无法使用其工具，${n} 个 Synth 将失去此连接。日后即使添加同名连接，它们的所有者也需要重新开启。`,
          discardJson: "放弃表单更改并打开 JSON 编辑器",
          changed: "编辑期间此连接已更改。请重新打开以查看当前设置。",
          add: "添加连接",
          edit: "编辑连接",
          formDescription: "使用外部服务的 MCP 地址建立连接。",
          name: "名称",
          url: "地址",
          token: "令牌（可选）",
          description: "说明（可选）",
          tokenHelp: "外部服务会将操作归属于此令牌所属的账号。请使用服务账号。",
          more: "更多选项",
          transport: "传输方式",
          http: "标准（HTTP）",
          sse: "服务器发送事件（SSE）",
          json: "改为粘贴 JSON 定义",
          saveCheck: "保存并检查",
          check: "检查",
          checking: "正在检查连接…",
          saved: "已保存。",
          unavailable: "未能完成检查。",
          nameRule: "请输入 1 至 48 个英文字母、数字、连字符或下划线。",
          duplicate: "此连接名称已被使用。",
          secureAddress: "请输入不包含登录凭据的 HTTPS 地址。",
          tokenFormat:
            "请使用 ASCII 字符，不能包含换行符、控制字符或首尾空格。",
          literal: "请输入不以 $ 开头的值。",
          reasons: {
            unreachable: "此地址没有响应。",
            refused: "连接遭到拒绝。请确认连接已启用且凭据有效。",
            "not-mcp": "服务未返回 MCP 响应。",
            timeout: "服务未能及时响应。",
            "bad-token-format": "已保存的令牌格式不受支持。",
            "address-not-public": "部署的连接策略不允许使用此服务地址。",
          },
          connected: (n) => `已连接，共 ${n} 个工具。`,
        },
        title: "工具",
        description: "个人对话、自定义智能体和定时任务使用各自配置的连接。",
        agentGrantScope:
          "Synth 的所有者可以在该 Synth 的设置标签页为它开启公司连接。开启后，该连接可用于该 Synth 的每个对话和任务。",
        adminRequired: "需要管理员权限才能管理 MCP 工具。",
        empty: "尚未按地址添加任何连接。",
        addServer: "添加服务器",
        addServerDescription:
          "粘贴 MCP 服务器提供的 JSON 定义。直接的服务器映射和带 `mcpServers` 外层的写法都可以。已有名称请通过“编辑”修改。",
        addServerPlaceholder: `{
  "mcpServers": {
    "my-server": {
      "command": "npx",
      "args": ["-y", "@my-org/my-mcp-server"]
    }
  }
}`,
        serverDefinitionLabel: "MCP 服务器 JSON 定义",
        definitionEmpty: "请粘贴 MCP 服务器定义。",
        definitionInvalidJson: "请输入有效的 JSON。",
        definitionRootNotObject:
          "请输入描述一个或多个 MCP 服务器的 JSON 对象。",
        definitionNoServers: "定义中未找到 MCP 服务器。",
        definitionServerNotObject: "服务器“{name}”的配置必须是 JSON 对象。",
        editServer: "编辑 MCP 服务器",
        editServerDescription:
          "编辑“{name}”的完整 JSON 定义。服务器名称不可修改；如需重命名，请添加新服务器后移除当前服务器。",
        editSingleServer: "每次只能编辑一个 MCP 服务器。",
        editServerNameMismatch: "编辑时请保留现有服务器名称“{name}”。",
        serverAlreadyExists: "MCP 服务器“{name}”已存在，请使用“编辑”。",
        removeServer: "移除 MCP 服务器",
        removeServerDescription:
          "确定移除“{name}”吗？聊天、自定义智能体和 Synth 将无法再使用它的工具。",
        unnamedServer: "（空名称）",
      },
      subagents: {
        title: "子智能体",
        description:
          "可由 Lead Agent 和已授权 Custom Agent 派遣、执行边界明确任务的复用型工作智能体。",
        executionNote:
          "每次调用都使用全新的临时上下文，没有独立持久会话或记忆，也不能向用户追问。系统提示词只改变工作方式；工具和技能才提供实际能力。",
        adminNote:
          "你可以查看目录；只有管理员可以添加、编辑、启停或删除子智能体。",
        create: "添加子智能体",
        empty: "暂无可用子智能体。",
        sourceBuiltin: "内置",
        sourceConfig: "config.yaml",
        sourceManaged: "设置页管理",
        conflict: "名称冲突，已从运行时排除",
        overridden: "部分运行参数已被 config.yaml 覆盖",
        createTitle: "添加子智能体",
        editTitle: "编辑子智能体",
        name: "名称",
        nameHint: "仅可使用字母、数字和连字符。",
        displayName: "显示名称",
        descriptionLabel: "派遣说明",
        systemPrompt: "系统提示词",
        model: "模型",
        inheritModel: "继承调用者模型",
        tools: "允许的工具（逗号分隔）",
        skills: "技能（逗号分隔）",
        listModeAll: "继承全部可用项",
        listModeNone: "全部禁用",
        listModeSelected: "仅允许指定名称",
        listNamesPlaceholder: "多个名称用逗号分隔",
        maxTurns: "最大轮次",
        timeout: "超时时间（秒）",
        created: "子智能体已创建",
        saved: "子智能体已保存",
        deleted: "子智能体已删除",
        deleteConfirm:
          "确定删除这个子智能体吗？Custom Agent 可能仍保留对该名称的引用；以同名重建后，这些绑定会重新生效。此操作无法撤销。",
        bindingTitle: "子智能体权限",
        bindingDescription:
          "选择这个 Custom Agent 可以派遣哪些子智能体；服务端会强制执行该范围。",
        allAllowed: "全部已启用子智能体",
        noneAllowed: "不允许使用子智能体",
        selectedAllowed: "仅允许选中的子智能体",
        missing: "已缺失或不可用；取消勾选后移除",
      },
      channels: {
        title: "渠道",
        description: `连接可在浏览器外向 ${product} 发送消息的即时通讯账号。`,
        disabled:
          "当前服务器未启用渠道连接。请联系管理员开启 channel_connections。",
      },
      integrations: {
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
          changeAppAuthResetNote:
            "切换时会撤销旧 App 的授权，随后需要授权新 App。",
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
      },
      skills: {
        provided: "已提供",
        bundledPublic: "内置公共技能",
        publicToggleScope: "启用或停用内置公共技能会影响此部署中的所有用户。",
        privateSkills: "个人",
        cloneProvided: "复制已提供技能",
        cloneTitle: "创建个人技能副本",
        cloneDescription: "已提供的技能保持不变。副本仅属于你的工作区。",
        sourceLabel: "已提供技能",
        nameLabel: "个人副本名称",
        overrideLabel: "在我的工作区中覆盖已提供的名称",
        overrideDescription: `这只会更改你使用的版本。随 ${product} 提供的版本保持不变。`,
        copyAction: "创建个人副本",
        copyPending: "正在创建副本…",
        sourcePlaceholder: "选择已提供技能",
        previewFiles: "此副本包含 {count} 个文件",
        privateOrigin: "{name} 的个人副本",
        baselineOverride: "在你的工作区中覆盖已提供的版本",
        copySuccess: "已创建个人副本。",
        archiveOverride: "允许此归档在我的工作区中覆盖已提供名称",
        title: "技能",
        description: "管理 Agent Skill 配置和启用状态。",
        createSkill: "新建技能",
        emptyTitle: "还没有技能",
        emptyDescription:
          "创建草稿、复制已提供技能，或将 .skill 归档导入你的工作区。",
        emptyButton: "创建你的第一个技能",
        adminRequired: "登录以访问你的个人技能。",
        installAdminRequired: "提供方需要为你的账户启用个人技能管理。",
        installUnavailable: "你的账号尚未启用个人技能安装。请联系管理员。",
        installFromFile: "安装 .skill",
        installingArchive: "正在安装…",
        invalidArchive: "请选择扩展名为 .skill 的文件。",
        archiveTooLarge: "技能包大小不能超过 100 MiB。",
        installFailed: "安装技能包失败。",
      },
      notification: {
        title: "回答准备好时通知我",
        description: "仅当您在查看其他内容时，此浏览器才会发出通知。",
        requestPermission: "第一次开启时，浏览器会询问您是否允许通知。",
        denied: `此浏览器正在阻止来自 ${product} 的通知。`,
        deniedHint: "请在浏览器设置中允许此网站发送通知，然后返回此处。",
        testButton: "发送测试通知",
        testTitle: product,
        testBody: "这是一条测试通知。",
        notSupported: "此浏览器无法显示通知。",
        notSupportedHint: "无需在此开启。",
        sent: "已发送。通知显示在此窗口之外。",
        browserHint:
          "此设置保存在此浏览器中。您使用的其他浏览器和设备有各自的设置。",
      },
      account: {
        seats: (count, max) =>
          count > max
            ? `${count.toLocaleString()} 个账号，${max.toLocaleString()} 个席位。每个账号占用一个席位，超过席位数的账号可以继续对话，但无法使用文件。`
            : `已使用 ${max.toLocaleString()} 个席位中的 ${count.toLocaleString()} 个。每个账号占用一个席位。`,
        noSeats: (max, provider) =>
          `全部${max === null ? "" : " " + max.toLocaleString() + " 个"}席位都已使用，无法添加账号。请联系 ${provider} 增加席位，或告知 ${provider} 哪些人的账号已不再需要。`,
        noSeatsSignOn: (max, provider) =>
          `全部 ${max.toLocaleString()} 个席位都已使用，新用户无法登录。请联系 ${provider} 增加席位，或告知 ${provider} 哪些人的账号已不再需要。`,
        companySignInNamed: (name) =>
          `您使用公司账号（${name}）登录。您的姓名和密码保存在该账号中，不在 ${product} 中。`,
        companySignIn: `您使用公司账号登录。您的姓名和密码保存在该账号中，不在 ${product} 中。`,
        passwordSignIn: "您使用此邮箱地址和密码登录。",
        administrator: "您是公司的管理员。",
        downloadHint: `您在 ${product} 中的数据副本`,
        changePasswordTitle: "更改密码",
        currentPassword: "当前密码",
        newPassword: "新密码",
        passwordHint: "至少 8 个字符。",
        showPasswords: "显示密码",
        passwordSessions: "更改密码会让您在所有其他浏览器中退出登录。",
        passwordCurrentRequired: "请输入当前密码。",
        passwordTooShort: "请使用至少 8 个字符。",
        passwordCurrentWrong: "这不是您的当前密码。",
        passwordTooCommon: "此密码过于常见，请另选一个。",
        passwordFailed: "无法更改密码，请重试。",
        passwordChangedSuccess:
          "密码已更改。您已在其他登录过的浏览器中退出登录。",
        networkError: "网络错误，请重试。",
        signOut: "退出登录",
        signOutHint: "仅在此浏览器中退出登录。其他浏览器和设备仍保持登录。",
        addPersonTitle: "添加成员",
        addPersonDescription:
          "为团队成员创建账号。对方先用一次性密码登录一次，然后设置自己的密码。",
        addPersonEmail: "对方的邮箱地址",
        addPersonSubmit: "添加成员",
        addPersonAdding: "添加中...",
        addPersonAdded: "已添加 {email}。",
        addPersonOneTimePassword: "一次性密码",
        addPersonHandOver:
          "请亲自交给对方。此密码只显示这一次，对方设置自己的密码后即失效。",
        addPersonCopy: "复制",
        addPersonCopied: "已复制",
        addPersonAnother: "再添加一位",
      },
      providerKeys: {
        title: "服务商密钥",
        description:
          "用于 AI 模型和网页搜索的密钥。在此设置的密钥会从下一条消息起替代工作区原有密钥，保存后不会再次显示。你可以选择先测试密钥；保存时不会自动测试。",
        loading: "正在检查服务商密钥…",
        loadError: "无法检查服务商密钥。请重试。",
        retry: "重试",
        groupModels: "AI 模型",
        groupTools: "网页搜索与抓取",
        sourceProduct: "你的密钥",
        sourceEnvironment: "初始配置",
        sourceNone: "无密钥",
        unreadable: "已保存的密钥无法读取",
        unreadableHint:
          "这里保存的密钥无法用本工作区的加密密钥打开，因此在你重新设置之前，该服务商没有密钥。移除它将恢复使用工作区初始配置的密钥（如有）。",
        unreadableHintHostSetting:
          "你保存的密钥仍然存储着，但本工作区目前无法打开它，因此该服务商没有密钥。托管你工作区的人恢复其密钥加密设置后，它会重新生效。移除它会永久丢弃该密钥。",
        refusalNoWrappingKey:
          "目前无法在这里保存密钥：本工作区尚未设置密钥加密。需要由托管你工作区的人进行设置。",
        refusalWrappingKeyInvalid:
          "目前无法在这里保存密钥：本工作区的密钥加密设置无效。需要由托管你工作区的人进行修复。",
        refusalOperatorModelFile:
          "托管你工作区的人负责选择 AI 模型，因此服务商密钥在那里管理，而不是在这里。",
        renderRefused:
          "无法保存此密钥：你的工作区配置不接受它。没有做任何更改。",
        removeConfirm:
          "移除 {provider} 密钥？密钥无法再次显示，以后要使用需要重新粘贴。",
        changed: "{who} 于 {date} 修改",
        set: "添加密钥",
        replace: "替换密钥",
        remove: "移除",
        save: "保存密钥",
        saving: "保存中...",
        cancel: "取消",
        keyLabel: "{provider} 密钥",
        keyPlaceholder: "粘贴密钥",
        test: "测试密钥",
        testing: "正在测试…",
        testHint:
          "可选：向服务商发送一个简短请求，不会保存密钥，服务商可能收取费用。",
        testAccepted: "服务商已接受此密钥。密钥尚未保存。",
        testRejected: "服务商拒绝了此密钥。你可以修改，也可以继续保存。",
        testInconclusive: "服务商未能确认此密钥。你可以重试，也可以继续保存。",
        testTimeout: "服务商未能及时响应。你可以重试，也可以继续保存密钥。",
        testRateLimited: "服务商正在限制请求。稍等后重试，也可以继续保存密钥。",
        testNotTestable: "此服务商不支持在这里测试密钥。你仍可保存密钥。",
        testError: "密钥测试未完成。你可以重试，也可以继续保存。",
        saved: "已保存。你的下一条消息将使用你的 {provider} 密钥。",
        removedToEnvironment:
          "已移除。{provider} 已恢复使用工作区初始配置的密钥。",
        removedToNone: "已移除。{provider} 现在没有密钥。",
        recentChanges: "最近的修改",
        eventAdded: "{who} 添加了 {provider} 密钥",
        eventReplaced: "{who} 替换了 {provider} 密钥",
        eventRemoved: "{who} 移除了 {provider} 密钥",
      },
      acknowledge: {
        emptyTitle: "致谢",
        emptyDescription: "相关的致谢信息会展示在这里。",
      },
    },
    login: {
      signInTitle: "登录",
      createAccountTitle: "创建新账号",
      email: "电子邮箱地址",
      password: "密码",
      signupEmail: "邮箱",
      signupEmailPlaceholder: "you@example.com",
      signupPasswordPlaceholder: "•••••••",
      showPassword: "显示",
      hidePassword: "隐藏",
      rememberMe: "在此设备上保持登录",
      rememberMeDescription: "在多人共用的电脑上请勿勾选。",
      setupRememberMe: "保持登录",
      setupRememberMeDescription: `下次打开 ${product} 时尽量保持当前会话，仅保存邮箱，不保存密码。`,
      pleaseWait: "请稍候...",
      signIn: "登录",
      setupSignIn: "登录",
      signingIn: "正在登录…",
      createAccount: "创建账号",
      createAdminAccount: "创建管理员账号",
      adminSetupRequiredTitle: "需要先完成管理员初始化",
      adminSetupRequiredDescription: `${product} 需要先创建管理员账号，然后才能创建新的普通账号。`,
      orContinueWith: "或使用以下方式登录",
      companyAccount: "请使用你的公司账号。",
      continueWith: (name: string) => (name ? `使用 ${name} 继续` : "继续"),
      opening: (name: string) => (name ? `正在打开 ${name}…` : "正在打开…"),
      troubleSigningIn: "无法登录？请联系你所在公司的管理员。",
      signedOut: "你已退出登录。",
      noAccountSignUp: "还没有账号？立即注册",
      haveAccountSignIn: "已有账号？立即登录",
      networkError: "网络错误，请重试。",
      serviceUnavailableTitle: "服务暂时不可用",
      serviceUnavailableDescription:
        "网关响应时间过长。请确认服务正在运行，然后重试。",
      retry: "重试",
      offlineBody: "服务器响应后才能登录。此页面每隔几秒会自动重试。",
      offlineCountdown: (seconds: number) => `${seconds} 秒后重试。`,
      offlineTrying: "正在重试…",
      emailRequired: "请输入你的电子邮箱地址。",
      passwordRequired: "请输入你的密码。",
      invalidCredentials: ["邮箱地址和密码不匹配。", "请检查后重试。"],
      tooManyTries: ["尝试次数过多。", "请等几分钟后再试。"],
      passwordsUnavailable: [
        `${product} 目前无法处理任何登录请求。`,
        "请稍后再试。",
      ],
      failed: ["登录未完成。", "请重试。"],
      accessOff: [
        `你使用 ${product} 的权限已被关闭。`,
        "如需恢复，请联系你所在公司的管理员。",
      ],
      noAccess: [
        `你没有使用 ${product} 的权限。`,
        "请联系你所在公司的管理员。",
      ],
      noSeats: [
        "你所在公司的席位已满，",
        "新账号无法登录。请联系你所在公司的管理员。",
      ],
      emailUnusable: [
        `你的公司账号未向 ${product} 提供可用的邮箱地址。`,
        "请联系你所在公司的管理员。",
      ],
      emailTaken: [
        "这个邮箱地址已属于此处的另一个账号。",
        "请联系你所在公司的管理员。",
      ],
      companyAccountDenied: [
        "此账号无法使用公司账号登录。",
        "请联系你所在公司的管理员。",
      ],
      noSignInOffered: [
        `${product} 目前没有可用的登录方式。`,
        "请联系你所在公司的管理员。",
      ],
    },
    telegramBots: {
      policy: {
        heading: "Telegram",
        count: ({ name, connected, people }) =>
          connected === 0
            ? `还没有人为 ${name} 连接 Telegram 机器人。`
            : `可以使用 ${name} 的 ${people} 人中，有 ${connected} 人已连接 Telegram 机器人。`,
        label: ({ name }) => `允许大家在 Telegram 上与 ${name} 聊天吗？`,
        allowed: {
          title: "是",
          help: ({ name }) =>
            `所有可以使用 ${name} 的人都可以连接 Telegram 机器人。${name} 发送的内容可以像普通 Telegram 消息一样转发和保存。`,
        },
        protected: {
          title: "是，但不允许转发或保存",
          help: ({ name }) =>
            `Telegram 会阻止转发或保存 ${name} 发送的内容，包括文件。${name} 主动发送的消息需要点按后才显示详情；对用户消息的回复则正常显示。如需在 Telegram 之外使用文件，请在 ${product} 中打开。仍然可以截图。`,
        },
        off: {
          title: "否",
          help: ({ name }) =>
            `任何人都不能在 Telegram 上与 ${name} 聊天。已连接的机器人会停止回复，并告知一次原因。${product} 中的对话不受影响。`,
        },
        save: "保存",
        offConfirm: {
          title: ({ name }) => `为 ${name} 关闭 Telegram？`,
          none: "还没有人连接机器人。关闭后将无法连接。",
          some: ({ count }) =>
            `${count} 个机器人将立即停止回复，并在 Telegram 中通知各自的用户一次。重新开启 Telegram 后即可恢复，无需重新设置。`,
          button: "关闭",
        },
        saved: {
          allowed: ({ name }) =>
            `已保存。大家可以在 Telegram 上与 ${name} 聊天。`,
          protected: ({ name }) =>
            `已保存。从现在起，Telegram 会阻止转发和保存 ${name} 发送的内容。主动发送的消息需要点按后才显示详情；对用户消息的回复则正常显示。已发送的消息不受影响。`,
          off: ({ name }) => `已保存。${name} 的 Telegram 机器人已停止回复。`,
        },
        failed: "无法保存设置，请重试。",
      },
      sectionLabel: "Telegram",
      chatName: `${product}`,
      list: {
        intro: `${product} 和您的每个 Synth 都可以在 Telegram 中有一个单独的机器人，只回答您。`,
        introWithCustomAgents: `${product}、您的每个 Synth 和每个自定义智能体，都可以在 Telegram 中有一个单独的机器人，只回答您。`,
        count: ({ used, limit }) => `${used} / ${limit} 个机器人`,
      },
      kind: {
        synth: "你的 Synth",
        synthOwned: ({ owner }) => `Synth，所有者：${owner}`,
        synthOwnerless: "Synth，无所有者",
        custom_agent: "自定义智能体",
      },
      row: {
        lastUsed: ({ date, time }) => `最后一条消息：${date} ${time}`,
        lastToday: ({ time }) => `最后一条消息：今天 ${time}`,
        menuTitle: ({ name }) => `${name} 的机器人`,
        neverUsed: "还没有消息",
        menu: ({ name }) => `${name} 的机器人的更多操作`,
      },
      short: {
        none: "未连接",
        connected: "已连接",
        waiting: "等待按下 Start",
        attention: "需要处理",
        off: "已关闭",
      },
      card: {
        state: ({ state }) => `Telegram：${state}`,
      },
      page: {
        label: "Telegram",
        renameNote: ({ name }) =>
          `重命名 ${name} 也会重命名其 Telegram 机器人。`,
        deleteNote: ({ name, count }) =>
          `连接到 ${name} 的 ${count} 个 Telegram 机器人将停止回复。`,
      },
      action: {
        settings: "Telegram 设置",
        connect: "连接 Telegram",
        open: "在 Telegram 中打开",
        openChat: "打开聊天",
        newLink: "获取新链接",
        reconnect: "重新连接",
        pasteToken: "粘贴新令牌",
        applyProfile: "重新应用名称和头像",
        otherAccount: "连接其他 Telegram 账号",
        disconnect: "断开连接",
        remove: "移除机器人",
        tryAgain: "重试",
        tryNow: "立即重试",
        thatWasMe: "那是我",
        useHere: "在这里使用",
      },
      offer: {
        tip: ({ name }) => `在 Telegram 上与 ${name} 聊天。`,
        chatTitle: `随身带上 ${product}`,
        chatBody: `在 Telegram 上与 ${product} 聊天：在手机上提问、发送文件并获得回答。设置需要几分钟。`,
        later: "以后再说",
      },
      sidebar: {
        label: "Telegram",
        connect: "连接",
        connected: ({ count }) => `已连接 ${count} 个`,
        attention: ({ count }) => `${count} 个需要处理`,
        waiting: "待按 Start",
        paused: "已暂停",
      },
      notice: {
        agentDeleted: ({ name }) =>
          `${name} 已被删除，其 Telegram 机器人已断开连接。你可以在 BotFather 中用 /deletebot 删除留下的机器人。`,
      },
      setup: {
        protected: ({ name }) =>
          `${name} 的所有者已为 ${name} 在 Telegram 上关闭转发和保存。${name} 主动发送的消息需要点按后才显示详情。`,
        title: ({ name }) => `将 ${name} 连接到 Telegram`,
        step: ({ number }) => `第 ${number} 步，共 3 步`,
        continue: "继续",
        intro: ({ name }) =>
          `${name} 会在您的 Telegram 中获得一个机器人，只回答您。设置需要几分钟。`,
        fault: "此机器人目前无法连接。可在 Telegram 设置中处理。",
        onPhone: "只在手机上使用 Telegram？请在手机上完成此设置。",
        onPhoneLink: "在手机上继续",
        onPhoneQr: "用手机相机扫描并登录，此设置会在手机上打开。",
        before: {
          synth: ({ name }) =>
            `只有你和 ${name} 可以阅读此对话，无论在这里还是在 ${product} 网页版。任何人都无法被添加到此对话。${name} 保存到资料库的文件，共享给 ${name} 的每个人都可以打开。`,
          title: "连接之前",
          points: [
            `您和 ${product} 发送的内容（包括文件和语音消息）经过 Telegram 的服务器，并保存在您的 Telegram 账号中，直到您删除它们。`,
            `机器人聊天没有端到端加密，Telegram 可以读取，${product} 无法代您删除。`,
            "通知可能会在手机锁屏时显示消息开头。您可以在 Telegram 和手机设置中隐藏预览。",
            "能打开您 Telegram 的人都可以冒用您的身份给机器人发消息。请使用屏幕锁。",
            "如果手机丢失，请在另一台设备的 Telegram 设置中进入「设备」以结束该会话，并在此断开机器人。",
          ],
          voice: ({ transcriber }) =>
            `语音消息由 ${transcriber} 转换为文字，你需要先在聊天中同意使用该服务。如果服务更换，会再次询问你。${product} 不保留录音。`,
          again: "Telegram 能读取哪些内容，请参阅“连接之前”。",
          show: "查看",
        },
        step1: {
          title: "在 Telegram 中创建机器人",
          intro:
            "使用 Telegram 自己的工具 BotFather 创建机器人。下方按钮会复制机器人的用户名并打开 BotFather。请在其中按以下步骤操作：",
          haveToken: "我已有令牌",
          copiedMark: "已复制",
          open: "复制用户名并打开 BotFather",
          copied: ({ username }) =>
            `已复制 ${username}。BotFather 将在 Telegram 中打开。`,
          a: "如果看到「开始」，请点击，然后发送 /newbot。",
          b: ({ botName }) =>
            `BotFather 会询问名称。请输入 ${botName}。打错也没关系：${product} 会设置最终的名称和头像。`,
          c: ({ username }) =>
            `BotFather 会询问用户名。请粘贴你复制的用户名：${username}`,
          copyAgain: "复制",
          another: "换一个用户名",
          d: "BotFather 会回复一个令牌，这是一串带冒号的长代码。点按令牌进行复制，然后回到此页面。",
          public: "在 Telegram 上找到此机器人的任何人都能看到它的名称和头像。",
          helpTitle: "在 BotFather 中遇到问题？",
          helpTaken:
            "如果 BotFather 提示用户名已被占用，请在这里换一个再粘贴。",
          helpTooMany:
            "如果 BotFather 提示机器人太多：Telegram 每个账号最多 20 个。请用 /deletebot 删除一个不再使用的机器人。",
          helpCopy:
            "如果点按令牌无法复制，请长按消息并选择“复制”。粘贴 BotFather 的整条消息也可以。",
        },
        step2: {
          title: "粘贴令牌",
          back: "再次查看 BotFather 步骤",
          label: "机器人令牌",
          placeholder: "123456789:AAE…",
          paste: "粘贴",
          check: "检查",
          hint: `${product} 会加密保存令牌，并且不再显示。`,
          checking: "正在向 Telegram 确认…",
        },
        timezone: {
          ask: "你的浏览器没有提供所在时区。请选择：",
          label: "时区",
        },
        step3: {
          title: "打开聊天并点击「开始」",
          qr: "也可以用手机扫描此二维码，在手机上打开聊天。",
          chatIntro: ({ username }) =>
            `这是 @${username}。您需要在 Telegram 中点击一次「开始」，机器人才可以给您发消息。`,
          waiting: "正在等待你在 Telegram 中按 Start…",
          hint: "没有反应？请使用此页面上的按钮，而不是 BotFather 发送的链接，然后按聊天底部的 Start。",
          expired: "此链接已过期。请获取新链接，然后点击「开始」。",
        },
        done: {
          title: ({ name }) => `${name} 已在 Telegram 上`,
          body: ({ telegramName }) =>
            `已连接为 ${telegramName}。聊天已就绪：请在那里发送第一条消息。聊天内容也会显示在此处的对话列表中。`,
          notYou: "不是你的 Telegram 账号？",
          locale: ({ language, timezone }) =>
            `机器人消息使用${language}；时间使用 ${timezone}。`,
          quiet: ({ start, end }) =>
            `有事需要你处理时，你的 Synth 可能会主动发消息：${start} 到 ${end} 静音送达，但你在过去 30 分钟内发过消息或按过按钮的聊天除外。`,
          change: "更改",
          profileLater: `名称和头像暂时无法设置。${product} 会再次尝试。`,
          next: ({ nextName }) => `下一个：${nextName}`,
          close: "完成",
        },
      },
      transcriber: {
        openai: "OpenAI",
        gemini: "Google Gemini",
      },
      refusal: {
        format:
          "这不是机器人令牌。令牌形如 123456789:AAE… 请从 BotFather 的最后一条消息中重新复制。",
        rejected:
          "Telegram 不认识此令牌。请从 BotFather 复制最新的令牌并重新粘贴。",
        inUseSelf: ({ other, name }) =>
          `此机器人已连接到 ${other}。一个机器人只服务一个聊天，请为 ${name} 创建另一个机器人。`,
        inUseOther:
          "公司里已有其他人连接了此机器人。请在 BotFather 中创建你自己的机器人。",
        agentLinked: ({ name }) => `你已有 ${name} 的机器人。`,
        webhook:
          "此机器人已连接到其他服务。如果在这里使用，该服务将不再收到此机器人的消息。",
        unreachable: `${product} 无法连接 Telegram。没有保存任何内容。请一分钟后重试。`,
        tooManyCodes:
          "你有五个机器人正在等待按下 Start。请在这些聊天中按 Start，然后重试。",
        agentGone: ({ name }) => `你已无法使用 ${name}，因此无法连接机器人。`,
        ceiling: "你的账号不能连接机器人。请询问管理员。",
        noTimezone: "请选择你的时区，然后重试。",
        gone: "此机器人已不在你的列表中。请刷新页面。",
        failed: "操作没有成功。请重试。",
      },
      state: {
        notAllowed: ({ name }) =>
          `${name} 的所有者已为 ${name} 关闭 Telegram。机器人会保留，重新开启 Telegram 后即可恢复。`,
        notAllowedConnect: ({ name }) =>
          `${name} 的所有者已为 ${name} 关闭 Telegram。`,
        noAccess: ({ name }) =>
          `你已失去对 ${name} 的访问权限，因此此机器人不再回复。`,
        paused: ({ name }) => `已连接。${name} 已暂停，恢复后会继续回复。`,
        cannotWork: ({ name }) => `已连接。${name} 目前无法工作。`,
        connectedProtected: ({ name, telegramName }) =>
          `已连接为 ${telegramName}。${name} 发送的内容不能转发或保存。`,
        sectionPaused: "已暂停",
        none: "未连接",
        preparing: "正在设置…",
        waiting: "等待你按下 Start",
        expired: "链接已过期",
        replaced: ({ name }) =>
          `新机器人。请打开聊天并按一次 Start。与 ${name} 的早期对话仍保留在 ${product} 中。`,
        connected: ({ telegramName }) => `已连接为 ${telegramName}`,
        profileStale: "已连接。Telegram 上的名称或头像已过期。",
        held: "在你的访问权限被关闭时已暂停。请重新连接以继续使用此机器人。",
        blocked: ({ name }) =>
          `你在 Telegram 中屏蔽了此机器人，因此 ${name} 无法给你发消息。请打开聊天并解除屏蔽。`,
        conflict:
          "另一个程序正在使用此机器人的令牌，因此此机器人没有回答。如果那不是你，令牌可能已泄露。",
        conflictFix: {
          pasted:
            "要更换令牌，请向 BotFather 发送 /revoke，选择此机器人，然后在这里粘贴新令牌。",
        },
        conflictStopped: "已在 24 小时后停止检查。",
        conflictWebhook: `此机器人已连接到其他服务，因此没有内容到达 ${product}。`,
        afterConflict: {
          agent: ({ time }) =>
            `另一个程序于 ${time} 开始使用此机器人的令牌。现已停止，机器人已恢复回复。作出决定、接受结果、允许访问被阻止网站，以及修改或撤回任务的操作仍暂停，直到你点击“那是我”或更换令牌。`,
          chat: ({ time }) =>
            `另一个程序在 ${time} 开始使用此机器人的令牌。现在已停止，机器人恢复回答。在你按下“那是我”或更换令牌之前，此机器人上仍暂停允许访问被阻止的网站。`,
          custom_agent: ({ time }) =>
            `另一个程序在 ${time} 开始使用此机器人的令牌。现在已停止，机器人恢复回答。在你按下“那是我”或更换令牌之前，此机器人上仍暂停允许访问被阻止的网站。`,
        },
        tokenRejected:
          "Telegram 不再接受此机器人的令牌。这通常发生在 BotFather 中执行 /revoke 或 /deletebot 之后。请粘贴新令牌，或移除此机器人。",
        unreachable: `${product} 目前无法连接 Telegram，正在继续尝试。`,
        limited: `Telegram 正在限制此机器人，因此部分消息会延迟到达。已保存的消息会在 Telegram 允许时重试。每条回答也都保留在 ${product} 的对话中。`,
        deliveryPending:
          "消息已保存，正在等待发送。将重试发送，不会启动新的工作。",
        deliveryFailed:
          "一条已保存的消息无法发送。请在聊天中按通知下方的“重试发送”。不会启动新的工作。",
        stopped: ({ admin, provider }) =>
          `此机器人因内部错误已停止。请按“立即重试”。如果再次停止，请联系${admin ? ` ${provider} ` : "管理员"}查看。`,
        unreadableHost: ({ provider }) =>
          `此机器人的令牌仍在保存，但目前无法打开，因此机器人没有回答。${provider ? `${provider} 恢复用于加密令牌的设置后，机器人会恢复工作。` : "请联系管理员。"}移除机器人会永久丢弃令牌。`,
        unreadableKey:
          "此机器人保存的令牌无法用这里当前的加密密钥打开，因此机器人没有回答。请粘贴新令牌以恢复机器人。",
        agentGone: ({ name }) => `${name} 已不存在，因此此机器人不再回答。`,
      },
      profile: {
        nameCut: ({ shortened }) =>
          `Telegram 显示的名称最多 64 个字符；此机器人名为 ${shortened}。`,
      },
      token: {
        title: ({ name }) => `为 ${name} 的机器人粘贴新令牌`,
        body: "如需新令牌，请向 BotFather 发送 /revoke 并选择此机器人。同一机器人的新令牌不会改变其他内容。其他机器人的令牌会在新连接保存后替换此机器人：之后你需要打开新聊天并按一次 Start。如果保存失败，你当前的机器人会保留。",
        retryPaste: "操作可能没有完成。请重新粘贴同一令牌，不会重复执行。",
        pasteOnceMore: "请再粘贴一次同一令牌，即可在这里使用此机器人。",
        completedRemoved: "替换已完成，该机器人后来被移除。机器人列表已刷新。",
        completedChanged:
          "此令牌更改之前已完成。此后机器人又发生了变化。现在显示的是当前状态。",
        replaceFailed: "替换没有成功。你当前的机器人没有变化。",
        savedRetry:
          "令牌已保存，但此机器人无法启动。请在它所在的行选择“立即重试”。",
        same: "这就是此机器人现有的令牌，因此没有任何更改。如需新令牌，请向 BotFather 发送 /revoke，选择此机器人，然后在这里粘贴 BotFather 回复中的令牌。",
      },
      confirm: {
        useHere: {
          title: "在这里使用此机器人？",
          body: "其他服务将不再收到此机器人的消息。",
        },
        thatWasMe: {
          title: "另一个程序是你的吗？",
          body: "只有当你自己用此机器人的令牌运行过其他程序（例如测试或其他工具）时才确认。如果不是，可能有其他人持有令牌：请改为更换令牌。",
          button: "是的，那是我",
        },
        otherAccount: {
          title: "连接其他 Telegram 账号？",
          body: ({ telegramName }) =>
            `此机器人会立即停止回答 ${telegramName}。不会再向该账号发送新回复，但已发送到 Telegram 的消息仍可能到达。之后你会获得一个新链接，用你想要的 Telegram 账号打开。`,
          button: "断开连接并获取新链接",
        },
        remove: {
          title: ({ name }) => `移除 ${name} 的 Telegram 机器人？`,
          body: ({ name }) =>
            `机器人会立即停止回答，令牌也会从 ${product} 中删除。不会再发送新回复；已发送到 Telegram 的消息仍可能到达。你与 ${name} 的对话会保留在 ${product} 中。机器人本身会保留在你的 Telegram 账号中，直到你在 BotFather 中用 /deletebot 删除。`,
          button: "移除机器人",
        },
        lost: {
          title: ({ count }) =>
            count === 1 ? "断开你的机器人？" : `断开全部 ${count} 个机器人？`,
          body: ({ count }) =>
            count === 1
              ? "机器人会立即停止回答。不会再向已断开的账号发送新回复；已发送到 Telegram 的消息仍可能到达。准备好后，请在此页面重新连接。"
              : "机器人会立即停止回答。不会再向已断开的账号发送新回复；已发送到 Telegram 的消息仍可能到达。准备好后，请在此页面重新连接每个机器人。",
        },
      },
      lost: {
        title: "手机丢失了？",
        body: "立即断开所有机器人的连接。不会删除任何内容，你可以在此页面重新连接每个机器人。",
        button: "断开所有机器人",
      },
      toast: {
        tokenReplaced: ({ name }) =>
          `令牌已更换。${name} 继续在同一聊天中回答。`,
        botReplaced: "机器人已替换。请从它所在的行打开聊天。",
        profileApplied: "名称和头像已应用。",
        thatWasMe: "已确认。此机器人的暂停已结束。",
        usedHere: "完成。此机器人现在在这里回答。",
        disconnected:
          "已断开连接。请用你想要的 Telegram 账号打开聊天并按 Start。",
        removed:
          "已移除。要从 Telegram 删除机器人，请向 BotFather 发送 /deletebot。",
        lost: "所有机器人都已断开连接。",
      },
      unavailable: {
        off: ({ admin, provider }) =>
          `你的公司已关闭 Telegram。请联系${admin ? ` ${provider} ` : "管理员"}开启 Telegram。`,
        offKept: ({ admin, provider }) =>
          `你的公司已关闭 Telegram。你的机器人会保留，在 Telegram 开启后恢复回答。请联系${admin ? ` ${provider} ` : "管理员"}开启 Telegram。`,
        notSetUp: `您的公司尚未设置 Telegram。设置后，您可以在手机的 Telegram 应用中与 ${product} 聊天。`,
        setupAskAdmin: "如需使用，请询问管理员。",
        setupAskProvider: ({ provider }) => `请联系 ${provider} 设置。`,
        secretMissing: "目前无法添加 Telegram 机器人：缺少用于加密令牌的设置。",
        secretInvalid: "目前无法添加 Telegram 机器人：用于加密令牌的设置无效。",
        hostChanged: ({ provider }) =>
          provider
            ? `Telegram 已暂停，需由 ${provider} 确认应由哪台服务器连接 Telegram。已有的机器人设置已保留。`
            : "Telegram 已暂停：服务已迁移到新服务器，但迁移尚未确认。已有的机器人设置已保留。请联系管理员。",
        polledElsewhere:
          "Telegram 在这里已暂停，因为多个机器人与另一个程序冲突。你的机器人会保留。",
        unknown: "Telegram 目前不可用。",
        askAdmin: "请询问管理员。",
        next: ({ provider }) => `请联系 ${provider} 解决此问题。`,
        reference: ({ code }) => `支持参考：${code}`,
        limitPerson: ({ count }) =>
          `你有 ${count} 个 Telegram 机器人，已达到这里每人的上限。请移除一个不再使用的机器人后再添加。`,
        limitAll: ({ admin, provider }) =>
          `这里无法再添加 Telegram 机器人：已达到上限。请移除一个不再使用的机器人，或联系${admin ? ` ${provider} 提高上限` : "管理员"}。`,
        loadError: "无法加载你的 Telegram 机器人。请检查网络并刷新。",
      },
      prefs: {
        title: "来自机器人的消息",
        language: {
          label: "机器人消息的语言",
          body: "更改后，每个机器人的描述和命令也会随之更改。",
        },
        timezone: {
          label: "时区",
          body: "在你连接第一个机器人时取自此浏览器。",
        },
        intro:
          "这些设置适用于你的所有 Telegram 机器人。对你发送的消息的回复始终会送达。",
        notify: {
          label: "你的 Synth 可以主动向你发送哪些消息",
          all: "问题、结果和故障",
          questions: "仅需要你回答的问题",
          none: "不主动发送",
        },
        quiet: {
          label: "静音时段",
          body: ({ start, end }) =>
            `从 ${start} 到 ${end}，消息会静音送达，但你在过去 30 分钟内发过消息或按过按钮的聊天除外。消息不会被延迟。`,
          from: "从",
          to: "到",
          same: "两个时间必须不同。",
        },
        summary: {
          label: "晨间摘要",
          body: ({ time }) =>
            `每天 ${time}，有事要报告的 Synth 会静音发送一条摘要：已完成的工作和等待你处理的事项。没有内容时不会发送。`,
          at: "时间",
        },
        mute: "要让某个机器人静音，请在 Telegram 中将该聊天设为静音。",
        badTime: "请使用 21:00 这样的时间格式。",
        inChat:
          "在任何机器人聊天中使用 /settings 也能修改这些设置，但时区除外。",
        saved: "已保存。",
        failed: "无法保存。请重试。",
      },
      admin: {
        title: "你公司的 Telegram",
        counts: ({ people, bots, polling, failing, held }) =>
          `${people} 人共 ${bots} 个机器人：${polling} 个正常运行，${failing} 个需要所有者处理，${held} 个因访问权限被关闭而暂停。`,
        none: "还没有人连接 Telegram 机器人。",
        limits: ({ perPerson, limit }) =>
          `每人最多可连接 ${perPerson} 个机器人；总共 ${limit} 个。`,
        private:
          "机器人属于个人。除所有者外，没有人能看到机器人的用户名，也没有人能看到令牌。",
        voiceOn: ({ transcriber }) =>
          `语音消息由 ${transcriber} 转换为文字，这是这里已在使用的 AI 服务之一。每个人在发送第一段录音前都要在聊天中同意；如果该服务更换，会再次询问。`,
        voiceOff: ({ provider }) =>
          `这里尚未开启语音消息。当这里设置的某个 AI 模型直接来自 OpenAI 或 Google 时，${provider} 可以开启。`,
      },
      webPage: {
        work: "任务",
        memory: "打开记忆",
        conversations: "打开对话列表",
        addSynth: "新建 Synth",
        telegram: "打开 Telegram 设置",
        scheduled: "打开定时任务",
        account: "打开账号",
      },
    },
  };
}

/** The dictionary for a deployment that names no product. */
export const zhCN = createZhCN(DEFAULT_PRODUCT_NAME);

// Vocabulary used only by the sections of a synth's Settings.
export const synthSettingsZhCN: typeof synthSettingsEnUS = {
  empty: "空",
  people: (count) => (count === 0 ? "尚未与任何人共享" : `${count} 人`),
  switchedOn: (count) => (count ? `已开启 ${count} 个` : "无"),
  memory: "记忆",
  on: "开启",
  off: "关闭",
  pauseRow: "暂停…",
  pauseHint: "恢复前，任何人都无法与它对话",
  resumeHint: "已暂停。任何人都无法与它对话。",
  handOverRow: "移交…",
  handOverHint: "让一位同事成为它的所有者",
  deleteRow: "删除…",
  deleteHint: "删除它、它的记忆和所有文件",
  automatic: (name) =>
    `${name} 不会按计划自动启动。有人发送消息或启动任务时，它才会工作。`,
  renameTitle: "重命名此 Synth",
  renameHelp: "其他人会在显示此 Synth 的各处看到这个名称。",
  nameMissing: "请输入此 Synth 的名称。",
  pauseImpact: (name) =>
    `暂停期间，任何人都无法与 ${name} 对话或启动它的任务。目前有权查看其对话、资料库和记忆的人仍可查看。`,
  pauseHelp: "你可以随时恢复它。",
  paused: (name) => `${name} 已暂停。`,
  briefMemory: (name) =>
    `这份说明也会指导 ${name} 记住什么。仅写明不得转述，并不能阻止它记住内容。如果不想让它记住某些内容，请在说明中写明。`,
  advanced: "高级设置",
  advancedHelp: "大多数 Synth 不需要这些设置。留空即可使用公司的常规设置。",
  model: "AI 模型",
  defaultModel: "公司的常规模型",
  variation: "措辞变化",
  defaultNumber: "模型的常规设置",
  variationHelp: "回答措辞的变化程度，从 0（最小）到 2。工程上称为温度。",
  longest: "最长回答",
  longestHelp: "以词元计。一个词元约为四个字符。",
  briefReader: (owner, name) =>
    `${owner} 为 ${name} 设定的长期说明。只有所有者可以更改。`,
  briefOwnerless: (name) => `${name} 的长期说明。只有所有者可以更改。`,
  addPeople: "添加同事",
  unshared: (name) => `${name} 尚未与任何人共享。只有你可以使用它。`,
  providerActor: "你的服务提供方",
  handOverWithoutActor: (date) => `已于 ${date} 移交给你`,
  removeUnnamed: (name) => `要将这位同事从 ${name} 中移除吗？`,
  removeImpact: (name) =>
    `对方将无法打开 ${name}、与它的对话或这些对话中的文件。正在为对方生成的回复会停止。`,
  removeCanShareAgain: (name) =>
    `如果以后再次与对方共享 ${name}，对方的对话会恢复。`,
  removed: (person, name) => `已将 ${person} 从 ${name} 中移除。`,
  peopleItIsSharedWith: "已共享的同事",
  someoneElse: "其他同事",
  chooseOwner: "请先选择新的所有者。",
  handOverGets: (person, name) =>
    `${person} 将接管 ${name}，包括它的说明、记忆、资料库、任务、设置和共享对象。对方无权查看自己未参与的对话。`,
  handOverImmediate: "移交立即生效，无需对方确认。",
  handOverBack: "只有对方能将它移交给你。",
  handOverStays:
    "你会留在共享列表中，因此仍可查看自己的对话，直到对方将你移除。",
  chooseSomeoneElse: "选择其他同事",
  deleteTitle: (name) => `要删除 ${name} 吗？`,
  deleteImpact: (name) =>
    `这会删除 ${name}、它的记忆、资料库和所有文件。之后任何人都无法打开与它的对话。清理文件需要几分钟，完成后可以创建新的 Synth。`,
  cannotUndo: "此操作无法撤销。",
  deleteConfirm: "输入 Synth 的名称以确认",
  itsName: (name) => `它的名称是：${name}`,
  wrongName: (name) => `名称不匹配。请输入：${name}`,
};

// Loaded only by the workspace Files views.
export const workspaceFilesZhCN: typeof workspaceFilesEnUS = {
  personal: "我的文件",
  company: "公司共享",
  synths: "Synth",
  personalAudience: "只有你可以打开这些文件。",
  sharedAudience: "公司中的所有人都可以打开这些文件，也可以通过 Synth 打开。",
  synthAudience: "每个 Synth 保管自己的文件。选择一行可在其页面打开文件。",
  ownSynth: "你的 Synth",
  backTo: (name: string) => `返回${name}`,
  ownedBy: (name: string) => `由 ${name} 拥有`,
  folderPath: "此文件夹的位置",
  search: "搜索",
  searchPlace: (name: string) => `搜索${name}`,
  order: "排序",
  newest: "最新",
  name: "名称",
  largest: "最大",
  inFolder: (name: string) => `位于 ${name}`,
  showMore: "再显示 100 个",
  countShown: (shown: number, total: number) =>
    `已显示 ${shown} 个文件，共 ${total} 个`,
  limit: (count: string) => `这里只列出前 ${count} 个文件。`,
  matches: (count: number) => `找到 ${count} 个文件`,
  personalEmpty: "这里还没有保存的文件。",
  personalEmptyHint: "聊天返回文件后，打开它并选择“保存到我的文件”。",
  sharedEmpty: "还没有共享的文件。",
  sharedEmptyHint:
    "要与公司中的所有人共享文件，请打开文件并选择“与所有人共享”。",
  noMatch: (query: string) => `这里没有与“${query}”匹配的文件。`,
  clearSearch: "清除搜索",
  personalFailed: "无法加载你的文件。",
  sharedFailed: "无法加载公司共享文件。",
  tryAgain: "重试",
  folderGone: "此文件夹已不在这里。",
  folderGoneHint: "它可能已被清空。只有包含文件的文件夹才会显示。",
  fileGone: "此文件已不在这里。",
  closeFile: "关闭此文件",
  personalFileAudience: "只有你可以打开此文件。",
  sharedFileAudience: "公司中的所有人都可以打开此文件，也可以通过 Synth 打开。",
  sharedBy: (person: string) => `由 ${person} 共享`,
  sharedByYou: "由你共享",
  sharedByNobody: "没有此文件的共享者记录。",
  sharedByWhen: (person: string, day: string) =>
    `${person} 于 ${day} 共享了此文件。`,
  today: "今天",
  yesterday: "昨天",
  changed: (day: string, time: string) => `更改于 ${day}，${time}`,
  smallSize: "小于 1 KB",
  shareDetail:
    "公司中的所有人都可以打开副本，也可以通过 Synth 打开。你可以撤销共享。",
  shareFailed: "无法共享此文件，未进行任何更改。",
  undone: "已停止与所有人共享。",
  remove: "从公司共享中移除…",
  removeTitle: "要从公司共享中移除此文件吗？",
  removeFailed: (name: string) => `无法从公司共享移除“${name}”。请重试。`,
  removeImpact:
    "公司中的所有人都无法再从公司共享打开此文件，Synth 也无法再找到它。",
  ownCopyStays: "你自己的副本仍保留在我的文件中。",
  noOwnCopiesChange: "所有人的个人文件都不会更改。",
  youSharedOn: (day: string) => `你于 ${day} 共享了此文件。`,
  downloading: (name: string) => `正在下载 ${name}…`,
  libraryCount: (count: number) => `资料库中有 ${count} 个文件`,
  pdfPage: (page: number, total: number) => `第 ${page} 页，共 ${total} 页`,
  previousPdfPage: "上一页",
  nextPdfPage: "下一页",
  kinds: {
    folder: "文件夹",
    text: "文本文档",
    pdf: "PDF",
    picture: "图片",
    audio: "音频",
    video: "视频",
    word: "Word 文档",
    excel: "Excel 电子表格",
    slides: "PowerPoint 演示文稿",
    csv: "CSV 文件",
    other: "文件",
  },
};

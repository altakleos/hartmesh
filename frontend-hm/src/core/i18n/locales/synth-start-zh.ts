import type { SynthStartCopy } from "./synth-start-en";

export const synthStartZh: SynthStartCopy = {
  synth: "Synth",
  instructions: "职责说明",
  readRest: "阅读全文或修改",
  sentence: {
    added: "它的职责说明现在以这句话开头，让它不把私事说出去：",
    quoted: (sentence) => `“${sentence}”`,
    canSlip: "它仍有可能说漏。不能让同事知道的事，请不要告诉它。",
    takeOut: "去掉这句话",
    missing: "它的职责说明没有写明哪些内容不外传。",
    add: "添加一句说明",
  },
  cannotSee: "一开始它看不到你自己的文件或邮件，只能看到公司共享中的内容。",
  worksBest: (needs) => `这项工作最好配合：${needs}。`,
  keptOpen: "在此页面关闭之前，你输入的内容会保留在这里。",
  jobs: "从以下工作开始",
  orJobs: "或从以下工作开始",
  own: {
    question: "它应该做什么？",
    placeholder: "例如：根据我的笔记写报价单，按我们一直用的格式",
    help: "两三句话就够了。我们会据此写出它的职责说明，创建之前你可以先阅读。",
    goOn: "继续",
    empty: "请用几句话说明它应该做什么。",
    tooLong: (longest) =>
      `内容过长。最多可包含 ${longest.toLocaleString("en-US")} 个字符。`,
    writing: "正在写职责说明…",
    stop: "停止",
    asTheyAre: "直接使用我写的内容",
    failed: "未能写出职责说明。你写的内容还在这里。",
    unanswered:
      "现在没有 AI 模型可以回答。你写的内容已保留在这里。请联系管理员。",
    again: "重试",
    noModel: (jobs) =>
      `目前没有可用的 AI 模型，因此无法为你代写。${jobs ? "请从下面选择一项工作，或自己写职责说明。" : "请自己写职责说明。"}`,
    notAllowed: (jobs) =>
      `你无法使用此功能所需的 AI 模型。${jobs ? "请从下面选择一项工作，或自己写职责说明。" : "请自己写职责说明。"}`,
    off: (jobs) =>
      `这里已不再代写职责说明。${jobs ? "请从下面选择一项工作，或自己写职责说明。" : "请自己写职责说明。"}`,
    fromWords:
      "根据你的话写成。请阅读，并修改不合适的地方。现在或以后都可以改。",
    yourWords: "你自己写的内容。",
  },
  byHand: "自己写职责说明",
  purpose: "它要做什么",
  change: "更改",
  ownInstructions: "你自己写它的职责说明。",
  fromJob: "请阅读，并修改不合适的地方。现在或以后都可以改。",
  inOwnWords: "用几句话说明它做什么、怎么做。可以留空。",
  namePlaceholder: "例如：报价助手",
  jobChanged: "此工作已更改。请重新阅读后再创建。",
  who: {
    help: "不确定？请保留“只有我”。以后可以为同事创建一个副本。",
    private: "无论现在还是以后，其他人都不能使用它。",
    shared:
      "创建后由你选择同事。他们无法打开你的对话，但它可能会把你告诉它的内容告诉他们。以后不能再改为只有你使用。",
    administrator: "公司的管理员可以接管它，之后能看到它记住的内容。",
  },
  replace: {
    title: "替换它的职责说明？",
    help: "你修改过职责说明。如果继续，新的说明会取而代之，你的修改不会保留。",
    keep: "保留我的",
    replace: "替换",
  },
  copy: {
    title: (name) => `${name} 的共享副本`,
    who: "你和你选择的同事可以使用这个副本。他们无法打开你的对话，但它可能会把你告诉它的内容告诉他们。",
    what: (name) =>
      `只复制职责说明和这项工作的需求。${name} 会保留自己的记忆、文件、对话和连接，并且仍然只属于你。`,
    readable: "你的同事可以阅读。请去掉只给你自己看的内容。",
    named: (name) => `${name}（共享）`,
    onlyPrivate: "只能复制私有 Synth。",
  },
  /** The first conversation: who is there, and what its job still needs. */
  welcome: {
    memory: "它会把记住的内容从一次对话带到下一次。",
    memoryOff: "它会在对话之间保留文件，但它的记忆已关闭。",
    onlyYou: "只有你可以使用它。",
    notShared: "你还没有共享它。",
    sharedWith: (names: string) => `已与 ${names} 共享。`,
    sharedWithMany: (count: number) => `已与 ${count} 人共享。`,
    share: "共享它",
    written: "给它的第一条消息已写在下面。你可以修改，然后发送。",
    empty: "把第一项工作交给它吧。你可以附加文件。",
  },
  card: {
    needs: "提供这项工作需要的内容",
    has: "这项工作需要的内容已齐全",
    message: (name: string) =>
      `${name} 会随你的消息收到它。有新版本时，请附上新的。`,
    attached: (file: string) => `${file} 已附加到下面的消息中。`,
    sent: (file: string) =>
      `它已有 ${file}，供本次对话使用。在其他对话中请重新附上。`,
    keeps: "它会保留此文件，供每次对话使用。",
    kept: (file: string) => `它已有 ${file}，每次对话都能使用。`,
    goOn: "现在可以继续。",
    time: "自动开始的时间",
    notByItself: (words: string) =>
      `你提到了“${words}”。它目前还不能自动开始：需要它工作时，请给它发消息。`,
    youSaid: (words: string) => `你提到了“${words}”。`,
    untilTask: (words: string) =>
      `你提到了“${words}”。在你给它安排重复任务之前，它只在你给它发消息时工作。`,
    setTime: "设置时间",
    repeats: "它已有重复任务。",
    notYourOwn: (service: string) => `这类任务不会使用你自己的 ${service}。`,
    add: "添加文件",
    remove: "移除",
    hide: "隐藏",
    failed: "未能保存。请重试。",
  },
  /** Before leaving for a sign-in, where the browser can't keep the files. */
  notKept: {
    title: "你离开期间无法保留附加的文件。",
    again: "请在返回后重新附加。",
    go: "继续",
    over: "你附加的文件已不在这里。",
    overAgain: "文件只保留 15 分钟。请重新附加。",
  },
};

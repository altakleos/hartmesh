import type { Locale } from "../locale";

const en = {
  back: "Back",
  phone: "From this phone",
  computer: "From this computer",
  library: (name: string) => `From ${name}’s files`,
  saveHere: "It is saved in this synth’s files",
  saveShared:
    "It is saved in this synth’s files, where everyone it is shared with can open it",
  pausedFiles: (name: string, owner: boolean) =>
    owner
      ? `${name} is paused, so nobody can change its files. Resume it on the Settings tab.`
      : `${name} is paused, so nobody can change its files.`,

  choose: "Choose one",
  clearChoice: "Clear the choice",
  saving: "Saving…",
  fileLimit: "16 files is the most for one answer.",
  notStarted: (name: string) =>
    `Your answer is saved. ${name} was not started.`,
  answer: "Your answer",
  extra: "Add something (you can leave it empty)",
  files: "Files added",
  share: (name: string) =>
    `Everyone ${name} is shared with can read questions and answers.`,
  save: "Save answer",
  saveOnly: "Save only",
  saveResume: "Save and resume",
  working: (name: string) => `${name} is working and will read it.`,
  noStart: "This saves your answer and starts nothing.",
  empty: "Type an answer or add a file.",
  emptyChoices: "Type an answer, choose one or add a file.",
  answered: (time: string) => `You answered, ${time}`,
  by: (who: string, time: string) => `${who} answered, ${time}`,
  cant: "I can’t answer",
  why: "In a few words, why?",
  cantTitle: "You can’t answer this",
  explain: "Write a few words.",
  whyHelp: (name: string) =>
    `This is saved with the question, where everyone ${name} is shared with can read it.`,
  whyHelpAlone: "This is saved with the question.",
  decision: "Your decision",
  other: "Something else",
  words: "Your decision, in your words",
  write: "Write your decision.",
  note: "A note with your decision (you can leave it empty)",
  decide: "Decide",
  decideOnly: "Decide only",
  decideResume: "Decide and resume",
  wait: (name: string) => `You can decide when ${name} has stopped working.`,
  noDecisionStart: "This records your decision and starts nothing.",
  chooseDecision:
    "Choose one, or choose Something else and write your decision.",
  tick: "I have read this report. Nobody has checked the files for me.",
  accept: "Accept",
  changes: "Request changes",
  unticked: "Tick the box to accept.",
  meaning: (name: string) =>
    `Accepting marks the assignment done. You accept what ${name} reported; open the files first if they matter.`,
  change: "What should change?",
  changeHelp: (name: string) => `${name} gets this with the assignment.`,
  changeOnce: (day: string) =>
    `This changes the result of ${day} only. To change what it does every time, edit the task.`,
  changeEmpty: "Say what should change.",
  send: "Send only",
  sendResume: "Send and resume",
  noChangesStart: "This sends your request and starts nothing.",
  saved: (name: string) => `Your answer is saved. ${name} could not start.`,
  decided: (value: string, name: string) =>
    `You decided: “${value}”. ${name} could not start.`,
  requested: (value: string, name: string) =>
    `Changes requested: “${value}”. ${name} could not start.`,
  unknownAnswer:
    "It is not confirmed that your answer was saved. Press Try again; nothing is saved twice.",
  unknownDecision:
    "It is not confirmed that your decision was saved. Press Try again; nothing is saved twice.",
  unknown:
    "It is not confirmed that this was saved. Press Try again; nothing is saved twice.",
  changed: (name: string) =>
    `${name} changed its question while you were writing.`,
  kept: "What you typed is kept. Read the question again before you save.",
  tooLong: "Keep the decision and note together within 4,096 characters.",
};
const zh: typeof en = {
  back: "返回",
  phone: "从这部手机",
  computer: "从这台电脑",
  library: (name: string) => `从${name}的文件中选择`,
  saveHere: "文件将保存到此 Synth 的文件中",
  saveShared:
    "文件将保存到此 Synth 的文件中，所有可以使用该 Synth 的人都能打开它",
  pausedFiles: (name: string, owner: boolean) =>
    owner
      ? `${name}已暂停，任何人都无法更改其文件。请在“设置”选项卡中恢复运行。`
      : `${name}已暂停，任何人都无法更改其文件。`,

  choose: "请选择一项",
  clearChoice: "清除选择",
  saving: "正在保存…",
  fileLimit: "每个回答最多可添加 16 个文件。",
  notStarted: (name) => `回答已保存。${name} 未启动。`,
  answer: "你的回答",
  extra: "补充说明（可留空）",
  files: "已添加的文件",
  share: (name) => `所有获准共享 ${name} 的人都可以阅读问题和回答。`,
  save: "保存回答",
  saveOnly: "仅保存",
  saveResume: "保存并恢复执行",
  working: (name) => `${name} 正在工作，会阅读你的回答。`,
  noStart: "只保存回答，不启动工作。",
  empty: "请输入回答或添加文件。",
  emptyChoices: "请输入回答、选择一项或添加文件。",
  answered: (time) => `你已回答，${time}`,
  by: (who, time) => `${who} 已回答，${time}`,
  cant: "我无法回答",
  why: "请简述原因",
  cantTitle: "你无法回答这个问题",
  explain: "请写几句话。",
  whyHelp: (name) =>
    `原因将随问题一起保存，所有获准共享 ${name} 的人都可以阅读。`,
  whyHelpAlone: "原因将随问题一起保存。",
  decision: "你的决定",
  other: "其他",
  words: "用自己的话写下决定",
  write: "请写下你的决定。",
  note: "决定备注（可留空）",
  decide: "确认决定",
  decideOnly: "仅记录决定",
  decideResume: "记录决定并恢复执行",
  wait: (name) => `请等 ${name} 停止工作后再做决定。`,
  noDecisionStart: "只记录决定，不启动工作。",
  chooseDecision: "请选择一项，或选择“其他”并写下决定。",
  tick: "我已阅读报告。没有人为我检查文件。",
  accept: "接受",
  changes: "要求修改",
  unticked: "请勾选复选框以接受。",
  meaning: (name) =>
    `接受后任务将标为完成。你接受的是 ${name} 报告的内容，若文件重要，请先打开查看。`,
  change: "需要修改什么？",
  changeHelp: (name) => `${name} 将随任务一起收到此要求。`,
  changeOnce: (day) =>
    `这只会修改${day}的结果。要更改每次执行的内容，请编辑任务。`,
  changeEmpty: "请说明要修改什么。",
  send: "仅发送",
  sendResume: "发送并恢复执行",
  noChangesStart: "只发送修改要求，不启动工作。",
  saved: (name) => `回答已保存。${name} 无法启动。`,
  decided: (value, name) => `你已决定：“${value}”。${name} 无法启动。`,
  requested: (value, name) => `已要求修改：“${value}”。${name} 无法启动。`,
  unknownAnswer: "尚未确认回答是否已保存。请重试，不会重复保存。",
  unknownDecision: "尚未确认决定是否已保存。请重试，不会重复保存。",
  unknown: "尚未确认是否已保存。请重试，不会重复保存。",
  changed: (name) => `在你输入时，${name} 更改了问题。`,
  kept: "已保留输入内容。保存前请重新阅读问题。",
  tooLong: "决定和备注合计不能超过 4,096 个字符。",
};
export const assignmentResponses = (locale: Locale) =>
  locale === "zh-CN" ? zh : en;

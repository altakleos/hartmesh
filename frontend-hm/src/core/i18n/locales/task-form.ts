import type { Locale } from "../locale";

const taskFormEnglish = {
  newScheduled: "New scheduled task",
  newTask: "New task",
  what: "What should be done?",
  example: "Say what to do and what a good result looks like.",
  needWords: "Say what should be done.",
  tooLong: (name: string, count: string) =>
    `${name} can take up to ${count} characters. Shorten this, or put the rest in a file.`,
  who: "Who does it?",
  yours: "Your synths",
  shared: "Shared with you",
  paused: (name: string) => `${name} (paused)`,
  noOwner: (name: string) => `${name} (no owner)`,
  gone: (name: string) => `${name} is not available to you any more.`,
  fileGone: (file: string) =>
    `${file} is not there any more. Remove it, or add another file.`,
  filesNow:
    "Files from a conversation can only go with a task that starts now. Remove them, or choose Now.",
  filesHidden:
    "This task also uses files you cannot open. Remove those, too, or leave the list as it was.",
  fixed: "This can't be changed. To give it to someone else, use Make a copy.",
  changed:
    "This task changed while you were reading it. Save again to keep your changes.",
  openedMeanwhile:
    "This task was opened to everyone in the meantime. Save again if they may see your changes, or turn the switch off first.",
  closedMeanwhile:
    "This task was closed to others in the meantime. Save again to keep your changes.",
  savedNotOpen: "Your changes are saved. It isn't open to everyone yet.",
  discardClosed:
    "This task is no longer open to everyone; that is saved. What else you changed is not kept.",
  missing:
    "This task can't be saved any more. It was removed, or you can no longer open it. Copy what you want to keep.",
  noDue: "Remove the due date",
  deadline: (day: string) => `Deadline: ${day}.`,
  seenByYou:
    "Only you see this task and its results. It cannot ask you anything.",
  onlyYouOpen:
    "Only you can open this task. Questions and the result come to you.",
  everyoneOpens: (name: string) =>
    `Everyone who can use ${name}, now or later, can open this task and answer its questions. The result comes to you.`,
  remembers: (name: string) =>
    `${name} remembers what it learns, and may use it with anyone it is shared with.`,
  remembersAlone: (name: string) =>
    `${name} remembers what it learns, and uses it only with you.`,
  productUses: (product: string) =>
    `${product} can use what your chats use: your files, the web and your company's connections.`,
  synthUses: (name: string, connections: string[]) =>
    `${name} can use ${new Intl.ListFormat("en-US").format(connections)}.`,
  when: "When?",
  now: "Now",
  once: "Once",
  repeats: "Repeats",
  startsReviewed: (name: string) =>
    `${name} starts at once. You review the result before it counts as done.`,
  starts: (name: string) => `${name} starts at once.`,
  colleague: (name: string, owner: string) =>
    `Now. Only ${owner} can set times for ${name}.`,
  chatBefore: (product: string) => `For something ${product} should do now, `,
  chatLink: "start a chat",
  chatAfter: ".",
  runs: (schedule: string, zone: string) => `Runs ${schedule}, ${zone}.`,
  runsOnce: (when: string, zone: string) => `Runs ${when}, ${zone}.`,
  first: (when: string) => ` First: ${when}.`,
  resultWaitsEach: "Each result waits in Attention until you open it.",
  resultReviewed: "You review the result before it counts as done.",
  resultWaits: "The result waits in Attention until you open it.",
  answerEach: "The answer is a new conversation in Chats each time.",
  answerOnce: "The answer is a new conversation in Chats.",
  answersAlone:
    "Each answer stands alone. The task's page shows the last one and lists those before it under Earlier.",
  details: "Details",
  done: "How will you know it is done? (you can leave it empty)",
  start: "Start",
};

export type TaskFormTexts = typeof taskFormEnglish;

const taskFormChinese: TaskFormTexts = {
  newScheduled: "新建定时任务",
  newTask: "新建任务",
  what: "需要做什么？",
  example: "说明要做什么，以及怎样的结果才算好。",
  needWords: "请说明需要做什么。",
  tooLong: (name, count) =>
    `${name} 最多可接收 ${count} 个字符。请缩短内容，或将其余部分放入文件。`,
  who: "由谁来做？",
  yours: "你的 Synth",
  shared: "与你共享",
  paused: (name) => `${name}（已暂停）`,
  noOwner: (name) => `${name}（没有所有者）`,
  gone: (name) => `你已无法再使用 ${name}。`,
  fileGone: (file) => `找不到 ${file}。请移除它，或添加其他文件。`,
  filesNow:
    "对话中的文件只能随立即开始的任务一起提供。请移除它们，或选择“现在”。",
  filesHidden:
    "此任务还使用了你无法打开的文件。请一并移除它们，或保持原来的列表。",
  fixed: "此项无法更改。要交给别人，请使用“创建副本”。",
  changed: "此任务在你阅读期间已更改。再次保存即可保留你的更改。",
  openedMeanwhile:
    "此任务在此期间已对所有人开放。如果他们可以看到你的更改，请再次保存；否则请先关闭该开关。",
  closedMeanwhile: "此任务在此期间已不再对他人开放。再次保存即可保留你的更改。",
  savedNotOpen: "你的更改已保存，但尚未对所有人开放。",
  discardClosed: "此任务已不再对所有人开放，这一点已保存。其他更改不会保留。",
  missing:
    "此任务已无法保存。它已被移除，或者你已无法打开它。请复制你想保留的内容。",
  noDue: "移除截止时间",
  deadline: (day) => `截止时间：${day}。`,
  seenByYou: "只有你能看到此任务及其结果。它无法向你提问。",
  onlyYouOpen: "只有你能打开此任务。问题和结果都会发给你。",
  everyoneOpens: (name) =>
    `所有能使用 ${name} 的人，无论现在还是以后，都能打开此任务并回答它的问题。结果会发给你。`,
  remembers: (name) =>
    `${name} 会记住了解到的内容，并可能在与任何共享对象交谈时用到。`,
  remembersAlone: (name) =>
    `${name} 会记住了解到的内容，并且只在与你交谈时使用。`,
  productUses: (product) =>
    `${product} 可以使用你的对话能使用的资源：你的文件、网络和公司的连接。`,
  synthUses: (name, connections) =>
    `${name} 可以使用 ${connections.join("、")}。`,
  when: "什么时候？",
  now: "现在",
  once: "单次",
  repeats: "重复",
  startsReviewed: (name) => `${name} 会立即开始。由你审核结果，任务才算完成。`,
  starts: (name) => `${name} 会立即开始。`,
  colleague: (name, owner) => `现在。只有 ${owner} 可以为 ${name} 设定时间。`,
  chatBefore: (product) => `如果要 ${product} 现在就做，请`,
  chatLink: "发起对话",
  chatAfter: "。",
  runs: (schedule, zone) => `${schedule} 执行（${zone}）。`,
  runsOnce: (when, zone) => `在${when} 执行（${zone}）。`,
  first: (when) => `首次：${when}。`,
  resultWaitsEach: "每次的结果都会在“关注事项”中等你打开。",
  resultReviewed: "由你审核结果，任务才算完成。",
  resultWaits: "结果会在“关注事项”中等你打开。",
  answerEach: "每次的回答都是“对话”中的一个新对话。",
  answerOnce: "回答是“对话”中的一个新对话。",
  answersAlone:
    "每个回答相互独立。任务页面会显示最近一次的回答，之前的列在“更早”中。",
  details: "详细设置",
  done: "如何判断任务已经完成？（可以不填）",
  start: "开始",
};

export function taskFormTranslations(locale: Locale): TaskFormTexts {
  return locale === "zh-CN" ? taskFormChinese : taskFormEnglish;
}

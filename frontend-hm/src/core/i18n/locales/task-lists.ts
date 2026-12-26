import type { Locale } from "../locale";

const taskListsEnglish = {
  empty: (product: string) =>
    `A scheduled task is something ${product} or one of your synths does at a time you set, with nobody watching: every Monday morning, or once next Friday.`,
  elsewhere: "Tasks without a set time are on each synth's Tasks tab.",
  limit: (count: number) =>
    `You have ${count} active scheduled tasks, the most each person can have here. To add one, pause or remove a task, or wait for one to finish.`,
  overLimit: (count: number, limit: number) =>
    `You have ${count} active scheduled tasks and the most each person can have here is ${limit}. They keep running. To add or resume one, pause or remove tasks until fewer than ${limit} are active.`,
  openToEveryone: "open to everyone",
  /** What a colleague reads below the list. */
  yours: "You see your own tasks, and those that are open to everyone.",
  /** Other people's closed tasks, as the synth's owner sees them. */
  others: {
    title: "Other people's tasks",
    task: (giver: string) => `${giver}'s task`,
    given: (day: string) => `Given ${day}`,
    workingSince: (time: string) => `Working since ${time}`,
    waitingToStart: "Waiting to start",
    waitingFor: (giver: string, day: string) =>
      `Waiting for ${giver} since ${day}`,
    didNotFinish: (day: string | null) =>
      day ? `Did not finish ${day}` : "Did not finish",
    notResumed: (day: string) => `Not resumed since ${day}`,
    onlyGiver: (giver: string) => `Only ${giver} can open this task.`,
    inAttention: (giver: string) =>
      `Only ${giver} can open this task, and finds this in Attention.`,
    stopDescription: (name: string, giver: string) =>
      `Stop ${name} working on this? What it has done so far stays in its files, and ${giver} can resume it later.`,
    newerWork: (name: string) =>
      `The work you wanted to stop has already ended. ${name} is working on this again.`,
  },
  tasks: "Tasks",
  loading: "Loading the tasks",
  loadFailed: "The tasks could not be loaded.",
  choose: "Choose a task to read it.",
  noTasks: "No tasks yet.",
  whatForOwner: (name: string) =>
    `A task is a piece of work ${name} does on its own and reports on, now or at times you set.`,
  whatForOthers: (name: string, owner: string) =>
    `A task is a piece of work ${name} does on its own and reports on, now or at times ${owner} sets.`,
  what: (name: string) =>
    `A task is a piece of work ${name} does on its own and reports on.`,
  pausedOwner: (name: string) =>
    `${name} is paused. Its tasks cannot start until you resume it.`,
  pausedReader: (name: string, owner: string) =>
    `${name} is paused. Its tasks cannot start until ${owner} resumes it.`,
  scheduled: "Scheduled",
  givenBy: (person: string) => `Given by ${person}`,
  newResult: "New result",
  offOwner: "Off until you resume it",
  offReader: (owner: string) => `Off until ${owner} resumes it`,
  offNobody: "Off until the next owner resumes it",
  synthPaused: (name: string) => `${name} is paused`,
  waitsReview: (owner: string) => `Waiting for ${owner} to review`,
  withdrawn: (day: string) => `Withdrawn ${day}`,
  /** In a synth's settings, about the scheduled tasks it has. */
  worksWhen: (name: string) =>
    `${name} works when someone sends a message or gives it a task, and at the times of its scheduled tasks.`,
  withPause: (count: number) =>
    count === 1
      ? "Its scheduled task does not run either."
      : `Its ${count} scheduled tasks do not run either.`,
  withHandOver: (count: number, firstName: string) =>
    count === 1
      ? `Its scheduled task is off until ${firstName} resumes it. ${firstName} can then read it, with all results.`
      : `Its ${count} scheduled tasks are off until ${firstName} resumes them. ${firstName} can then read them, with all results.`,
  /** Of a synth at work on what the reader cannot open. */
  somethingElse: (name: string) => `${name} is working on something else.`,
  /** What people get with a synth, or with several. */
  sharing: (name?: string) =>
    name
      ? `The people you add can talk to ${name}, open its library and see the tasks that are open to everyone. They cannot read your conversations, and you cannot read theirs. Sharing gives ${name} none of their files.`
      : "The people you add can talk to these synths, open their library and see the tasks that are open to everyone. They cannot read your conversations, and you cannot read theirs. Sharing gives the synths none of their files.",
};
export type TaskListTexts = typeof taskListsEnglish;

const taskListsChinese: TaskListTexts = {
  empty: (product) =>
    `定时任务是 ${product} 或你的某个 Synth 在你设定的时间自行完成的工作，例如每周一早上或下周五一次。`,
  elsewhere: "没有设定时间的任务在各个 Synth 的“任务”标签页中。",
  limit: (count) =>
    `你有 ${count} 个启用中的定时任务，已达到每人上限。要新建任务，请暂停或移除一个任务，或等待一个任务结束。`,
  overLimit: (count, limit) =>
    `你有 ${count} 个启用中的定时任务，每人最多 ${limit} 个。现有任务仍会执行。要添加或恢复任务，请先暂停或移除任务，直到启用中的任务少于 ${limit} 个。`,
  openToEveryone: "对所有人开放",
  yours: "这里显示你自己的任务，以及对所有人开放的任务。",
  others: {
    title: "其他人的任务",
    task: (giver) => `${giver} 的任务`,
    given: (day) => `${day}安排`,
    workingSince: (time) => `从 ${time} 开始工作`,
    waitingToStart: "等待开始",
    waitingFor: (giver, day) => `自${day}起等待 ${giver}`,
    didNotFinish: (day) => (day ? `${day}未完成` : "未完成"),
    notResumed: (day) => `自${day}起未恢复执行`,
    onlyGiver: (giver) => `只有 ${giver} 能打开此任务。`,
    inAttention: (giver) =>
      `只有 ${giver} 能打开此任务，并会在“关注事项”中看到。`,
    stopDescription: (name, giver) =>
      `要停止${name}处理此任务吗？已完成的内容会保留在其文件中，${giver} 之后可以恢复执行。`,
    newerWork: (name) => `你想停止的工作已经结束。${name} 正在重新处理此任务。`,
  },
  tasks: "任务",
  loading: "正在加载任务",
  loadFailed: "无法加载任务。",
  choose: "选择一项任务查看。",
  noTasks: "还没有任务。",
  whatForOwner: (name) =>
    `任务是 ${name} 独立完成并汇报的工作，可以现在做，也可以在你设定的时间做。`,
  whatForOthers: (name, owner) =>
    `任务是 ${name} 独立完成并汇报的工作，可以现在做，也可以在 ${owner} 设定的时间做。`,
  what: (name) => `任务是 ${name} 独立完成并汇报的工作。`,
  pausedOwner: (name) => `${name} 已暂停。恢复后才能启动它的任务。`,
  pausedReader: (name, owner) =>
    `${name} 已暂停。${owner} 恢复它后才能启动任务。`,
  scheduled: "定时",
  givenBy: (person) => `由 ${person} 安排`,
  newResult: "新结果",
  offOwner: "已关闭，等你恢复",
  offReader: (owner) => `已关闭，等待 ${owner} 恢复`,
  offNobody: "已关闭，等待下一位所有者恢复",
  synthPaused: (name) => `${name} 已暂停`,
  waitsReview: (owner) => `等待 ${owner} 审核`,
  withdrawn: (day) => `${day}撤回`,
  worksWhen: (name) =>
    `有人发送消息或交给 ${name} 任务时，它会工作；它也会按定时任务设定的时间工作。`,
  withPause: (count) =>
    count === 1
      ? "它的定时任务也不会执行。"
      : `它的 ${count} 个定时任务也不会执行。`,
  withHandOver: (count, firstName) =>
    count === 1
      ? `它的定时任务将关闭，直到 ${firstName} 恢复。此后，${firstName} 可以阅读它及其全部结果。`
      : `它的 ${count} 个定时任务将关闭，直到 ${firstName} 恢复。此后，${firstName} 可以阅读它们及其全部结果。`,
  somethingElse: (name) => `${name} 正在处理其他工作。`,
  sharing: (name) =>
    name
      ? `添加的人可以与 ${name} 对话、打开它的资料库，并查看对所有人开放的任务。他们无法阅读你的对话，你也无法阅读他们的对话。共享不会将他们的文件交给 ${name}。`
      : "你添加的人可以与这些 Synth 对话、打开它们的资料库，并查看对所有人开放的任务。他们无法阅读你的对话，你也无法阅读他们的对话。共享不会让 Synth 获得对方的任何文件。",
};

export function taskListsTranslations(locale: Locale): TaskListTexts {
  return locale === "zh-CN" ? taskListsChinese : taskListsEnglish;
}

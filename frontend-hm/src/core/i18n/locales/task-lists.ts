import type { Locale } from "../locale";

const taskListsEnglish = {
  empty: (product: string) =>
    `A scheduled task is something ${product} or one of your synths does at a time you set, with nobody watching: every Monday morning, or once next Friday.`,
  elsewhere: "Tasks without a set time are on each synth's Tasks tab.",
  limit: (count: number) =>
    `You have ${count} active scheduled tasks, the most each person can have here. To add one, pause or remove a task, or wait for one to finish.`,
  overLimit: (count: number, limit: number) =>
    `You have ${count} active scheduled tasks and the most each person can have here is ${limit}. They keep running. To add or resume one, pause or remove tasks until fewer than ${limit} are active.`,
  shared: "shared",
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
      ? `Its scheduled task is off until ${firstName} resumes it.`
      : `Its ${count} scheduled tasks are off until ${firstName} resumes them.`,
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
  shared: "已共享",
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
      ? `它的定时任务将关闭，直到 ${firstName} 恢复。`
      : `它的 ${count} 个定时任务将关闭，直到 ${firstName} 恢复。`,
};

export function taskListsTranslations(locale: Locale): TaskListTexts {
  return locale === "zh-CN" ? taskListsChinese : taskListsEnglish;
}

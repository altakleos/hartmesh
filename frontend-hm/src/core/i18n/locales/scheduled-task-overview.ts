import type { Locale } from "../locale";

import { interruptedReplyEn } from "./interrupted-reply";
import { interruptedReplyZh } from "./interrupted-reply-zh";

const scheduledTaskOverviewEnglish = {
  active: "Active",
  paused: "Paused",
  finished: "Finished",
  newTask: "New task",
  count: (count: number, limit: number) => `${count} of ${limit}`,
  next: (when: string) => `Next: ${when}`,
  repeatFailure: "Did not finish last time",
  running: "Running now",
  waiting: "Waiting to start",
  stoppedItself: "Stopped itself",
  autoPaused: (product: string) => `Paused by ${product}`,
  doneDay: (day: string) => `Done ${day}`,
  finishedDay: (day: string) => `Finished ${day}`,
  failedDay: (day: string) => `Did not finish ${day}`,
  didNotRunDay: (day: string) => `Did not run ${day}`,
  notRunning: "Not running now",
  showMore: (count: number) => `Show ${count} more`,
  choose:
    "Choose a task to see what it does, when it runs and what it has done.",
  loading: "Loading your scheduled tasks",
  loadFailed:
    "Your scheduled tasks could not be loaded. They are still saved, and they still run. Check your connection and try again.",
  retry: "Try again",
  emptyTitle: "No scheduled tasks yet",
  empty: (product: string) =>
    `A scheduled task is something ${product} does at a time you set, with nobody watching: every Monday morning, or once next Friday. Each time, it answers in a conversation you can read later.`,
  filtered: (title: string) =>
    `Showing the tasks made in “${title}” or answering in it.`,
  showAll: "Show all tasks",
  emptyFilteredTitle: "No scheduled task belongs to this conversation",
  emptyFiltered:
    "A scheduled task can add its answer to this conversation each time it runs, and read what it answered before.",
  yesterday: "yesterday",
  today: "today",
  tomorrow: "tomorrow",
  dayAndTime: (day: string, clock: string) => `${day} at ${clock}`,
  zone: (name: string) => `${name} time`,
  besideZone: (when: string, place: string) => `${when}, ${place}`,
  inZone: (place: string) => `Times are in ${place}.`,
  schedule: {
    once: "Once",
    daily: (time: string) => `Every day at ${time}`,
    weekdays: (time: string) => `Every weekday at ${time}`,
    weekly: (days: string, time: string) => `Every ${days} at ${time}`,
    monthly: (day: number, time: string) =>
      `Every month on the ${day}${[11, 12, 13].includes(day) ? "th" : (({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[day % 10] ?? "th")} at ${time}`,
    hourly: "Every hour, on the hour",
    hourlyPast: (minute: number) => `Every hour at ${minute} minutes past`,
    custom: (expression: string) => `A custom schedule (${expression})`,
    interval: (duration: string) => `Every ${duration}`,
  },
  what: "What it does",
  showAllPrompt: "Show all of it",
  when: "When",
  where: "Where it answers",
  history: "History",
  historyFailed: "Its runs could not be loaded.",
  nameFailed: "The conversation's name could not be loaded.",
  runsNext: (when: string) => `Runs next ${when}.`,
  runsOnce: (when: string) => `Runs ${when}.`,
  lastDone: (when: string) => `Last time: ${when}, done.`,
  lastFailed: (when: string) => `Last time: ${when}, it did not finish.`,
  hasNotRun: "It has not run yet.",
  dueNow: "Due now. It starts within a minute.",
  failedAt: (when: string) => `It did not finish ${when}.`,
  againAt: (when: string) => `It will try again ${when}.`,
  manualDone: (when: string) => `You ran it yourself ${when}, and it finished.`,
  waitingFull:
    "Waiting to start. Other work is ahead of it. It starts by itself when its turn comes.",
  waitingPause: "To take it out of the line, choose Pause under More.",
  runningAt: (time: string) => `It started at ${time}.`,
  manualStart: (time: string) => `You started it at ${time}.`,
  pausedFull: "Paused. It will not run until you resume it.",
  pausedDetail: "It will not run until you resume it.",
  selfAt: (when: string) => `It stopped itself ${when}.`,
  selfCondition: (condition: string) =>
    `What you told it to wait for had happened: “${condition}”`,
  goalPause: (product: string, day: string) =>
    `${product} paused this task ${day}. It missed its goal three times in a row. Look at what it answered, then change what it does or resume it.`,
  badSchedule: (product: string) =>
    `${product} paused this task: it can no longer work out when to run it. Edit the task and set when it runs.`,
  doneAt: (when: string) => `Done. It ran ${when}.`,
  finishedRuns: (count: number) =>
    `Finished. It has run the ${count} times it was given.`,
  scheduleEnded: "The schedule has ended.",
  finishedEnd: "Finished. It reached the last day it was given.",
  didNotRun: "It did not run.",
  onceOnly: "It was set to run once, so it will not try again by itself.",
  taskGone: "This task no longer exists",
  goneDetail:
    "It may have been deleted. The conversations it made are still in Chats.",
  scheduled: (when: string) =>
    `Scheduled. It runs first ${when}. To see what it does before then, run it once now.`,
  saved: "Saved.",
  shortestMonth: (day: number) =>
    `In a month with fewer than ${day} days it does not run.`,
  stopsAfter: (max: number, used: number) =>
    `It stops after ${max} times. It has run ${used}.`,
  allRunsUsed: (max: number) =>
    `It was given ${max} times, and has run them all.`,
  stopsOn: (day: string) => `It stops on ${day}.`,
  stopsWhen: (condition: string) =>
    `It also stops itself when this has happened: “${condition}”`,
  goal: (goal: string) =>
    `Each time, it checks itself against this goal: “${goal}”`,
  conversationBounds: (product: string) =>
    `${product} set this task up in a conversation, at your request. What it stops at was set there and cannot be changed on this page.`,
  agent: (name: string) => `Your agent “${name}” does it.`,
  fresh: "In a new conversation each time. Each one is a row under History.",
  reuseBefore: "In the conversation ",
  reuseAfter: ", every time. It can read what it answered before.",
  reuseGone:
    "The conversation it answered in is gone. Edit the task and choose where it answers.",
  openConversation: "Open the conversation",
  interruptedGoal: "Interrupted, goal not reached",
  ended: {
    success: "Done",
    unmet: "Finished, goal not reached",
    failed: "Did not finish",
    interrupted: "Stopped",
    skipped: "Skipped",
    queued: "Waiting to start",
    launching: "Running now",
    running: "Running now",
  },
  manual: "· started by you",
  openHistory: (when: string, result: string) =>
    `${when}: ${result}. Open the conversation`,
  showOlder: "Show older",
  more: "More",
  runNow: "Run now",
  runNowHint: "Once, now. Its times stay as they are.",
  makeCopy: "Make a copy",
  copyHint: "A new task that starts with the same words.",
  copyFinishedHint: "A new task with the same words, for you to schedule.",
  copyTitle: (name: string) => `${name} (copy)`,
  deleteAction: "Delete…",
  afterFinish: "When it has finished",
  deleteTitle: "Delete this task?",
  deleteHint:
    "It will not run again. The conversations it made stay in Chats. A deleted task cannot be brought back.",
  deleteWaiting: "It is waiting to start, and it will not start.",
  deleted: (name: string) => `Deleted “${name}”.`,
  scheduleAgain: "Schedule it again",
  newLimit: (limit: number) =>
    `You have ${limit} active scheduled tasks, the most each person can have here. To add one, pause or delete a task, or wait for one to finish.`,
  resumeLimit: (count: number, limit: number) =>
    `You have ${count} active scheduled tasks, and the most each person can have here is ${limit}. Pause or delete one first.`,
  resumeMoreLimit: (count: number) =>
    `You have ${count} active tasks, the most each person can have here. Pause or delete one first.`,
  overLimit: (count: number, limit: number) =>
    `You have ${count} active scheduled tasks and the most each person can have here is ${limit}. They keep running. To add or resume one, pause or delete tasks until fewer than ${limit} are active.`,
  interruptedReply: interruptedReplyEn,
  why: {
    time_limit: (duration: string) =>
      `It was still working after ${duration}, the longest a task may work here.`,
    restart: (product: string) => `${product} restarted while it was working.`,
    queue_timeout: "It waited too long behind other tasks and was given up.",
    paused_while_queued: "It was waiting to start when the task was paused.",
    interrupted: "It was stopped before it finished.",
    sandbox_capacity_exceeded: (product: string) =>
      `${product} was busy with other work, so the task's tools could not run.`,
    loop_capped: "It kept repeating the same step, so it was stopped.",
    token_capped:
      "It had more to read and write than one task may, so it stopped.",
    safety_capped: (product: string) =>
      `${product} would not go on with what it was asked, so it stopped.`,
    model_length_capped: "Its answer was too long and was cut off.",
    subagent_limit_capped:
      "It tried to split the work into more parts than a task may, so some of it was not done.",
    conversation_gone: "The conversation it answers in is gone.",
    unknown: "Something went wrong while it was working.",
  },
  advice: {
    less: "Give it less to do, or split it into two tasks.",
    runNow: "Press Run now to try again.",
    precise: "Say more exactly what it should do, then run it again.",
    check: "Check what the task asks for.",
    shorter: "Ask for a shorter answer.",
    editPlace: "Edit the task and choose where it answers.",
    unknown: (who: string) =>
      `Press Run now to try again. If it happens again, tell ${who}.`,
    admin: "an administrator",
  },
  pageRefusal: {
    task_running: "This task is running now. Try again when it has finished.",
    run_queued:
      "This task is waiting to start. Try again when it has finished, or choose Pause under More to take it out of the line.",
    task_changed:
      "This task was changed somewhere else in the meantime. Here it is as it is now. Make your change again.",
    task_finished:
      "This task has finished. Use Schedule it again to give it a new time.",
    scheduler_unavailable:
      "Scheduled tasks are not available right now. Try again in a few minutes.",
    trigger_failed:
      "The task could not be started. Nothing has changed. Try again.",
    endTime:
      "This task's last day has passed, and this page cannot change it. Use Make a copy to start a new one.",
    times: (maximum: number) =>
      `This task has run all ${maximum} of its times, and this page cannot raise that number. Use Make a copy to start a new one.`,
    quota: (limit: number) =>
      `It was not resumed. You have ${limit} active scheduled tasks, the most each person can have here. Pause or delete a task first.`,
    unavailable: (who: string) =>
      `A task cannot be added now. Scheduled tasks are not running here, so it would never run. ${who}`,
    other: (product: string, who: string) =>
      `${product} did not accept this. Try again. If it happens again, tell ${who}.`,
  },
  schedulerCopy: {
    not_running:
      "Scheduled tasks are not running here right now. Your tasks are saved, and their times will not arrive until this is fixed. You can still start one yourself with Run now, and you cannot add a task.",
    disabled_by_configuration:
      "Scheduled tasks are switched off here. Your tasks are saved, and their times will not arrive. You can still start one yourself with Run now, and you cannot add a task.",
    unavailable:
      "Scheduled tasks cannot run here. Your tasks are saved, and nothing can run them.",
    taskNotRunning:
      "Scheduled tasks are not running here right now. This task is saved, and its time will not arrive until this is fixed. You can still start it yourself.",
    taskDisabled:
      "Scheduled tasks are switched off here. This task is saved, and its time will not arrive. You can still start it yourself.",
    taskUnavailable:
      "Scheduled tasks cannot run here. This task is saved, and nothing can run it.",
    askStart: (provider: string) => `Ask ${provider} to start them again.`,
    askSwitchOn: (provider: string) => `Ask ${provider} to switch them on.`,
    askAdd: (provider: string) => `Ask ${provider} to add them.`,
  },
  askAdmin: "Ask an administrator.",
  showDetails: "Details",
  detail: (message: string) => `Detail: ${message}`,
};

export type ScheduledTaskOverviewCopy = typeof scheduledTaskOverviewEnglish;

const scheduledTaskOverviewChinese: ScheduledTaskOverviewCopy = {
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
  filtered: (title: string) => `显示在“${title}”中创建或在其中答复的任务。`,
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
  historyFailed: "无法加载执行记录。",
  nameFailed: "无法加载对话名称。",
  runsNext: (when: string) => `下次在 ${when} 执行。`,
  runsOnce: (when: string) => `在 ${when} 执行。`,
  lastDone: (when: string) => `上次：${when}，已完成。`,
  lastFailed: (when: string) => `上次：${when}，未完成。`,
  hasNotRun: "尚未执行过。",
  dueNow: "已到时间，将在一分钟内开始。",
  failedAt: (when: string) => `任务在 ${when} 未完成。`,
  againAt: (when: string) => `将在 ${when} 再试一次。`,
  manualDone: (when: string) => `你在 ${when} 手动启动了任务，任务已完成。`,
  waitingFull: "正在等待开始。前面还有其他工作，轮到时会自行启动。",
  waitingPause: "要取消等待，请在“更多”中选择“暂停”。",
  runningAt: (time: string) => `任务于 ${time} 开始。`,
  manualStart: (time: string) => `你于 ${time} 启动了任务。`,
  pausedFull: "已暂停。恢复后才会继续执行。",
  pausedDetail: "恢复后才会继续执行。",
  selfAt: (when: string) => `任务在 ${when} 自行停止。`,
  selfCondition: (condition: string) => `你指定的条件已满足：“${condition}”`,
  goalPause: (product: string, day: string) =>
    `${product} 在${day}暂停了此任务。连续三次未达到目标，因此已停止尝试。请查看答复后修改任务或恢复执行。`,
  badSchedule: (product: string) =>
    `${product} 暂停了此任务，因为无法确定执行时间。请编辑任务并设置执行时间。`,
  doneAt: (when: string) => `已完成。任务于 ${when} 执行。`,
  finishedRuns: (count: number) => `已结束。任务已执行设定的 ${count} 次。`,
  scheduleEnded: "此计划已结束。",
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
  interruptedGoal: "已中断，未达到目标",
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
  openHistory: (when: string, result: string) => `${when}：${result}。打开对话`,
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
  deleteHint: "任务不会再次执行。它创建的对话仍在“对话”中，删除后无法恢复。",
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
  interruptedReply: interruptedReplyZh,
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
    subagent_limit_capped: "任务尝试拆分成过多部分，因此部分工作没有完成。",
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
    unknown: (who: string) => `按“立即执行”重试。如果再次发生，请告诉${who}。`,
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
    askSwitchOn: (provider: string) => `请联系 ${provider} 开启定时任务。`,
    askAdd: (provider: string) => `请联系 ${provider} 添加定时任务支持。`,
  },
  askAdmin: "请联系管理员。",
  showDetails: "详细信息",
  detail: (message: string) => `详细信息：${message}`,
};

export function scheduledTaskOverviewTranslations(
  locale: Locale,
): ScheduledTaskOverviewCopy {
  return locale === "zh-CN"
    ? scheduledTaskOverviewChinese
    : scheduledTaskOverviewEnglish;
}

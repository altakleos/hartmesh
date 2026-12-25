import type { Locale } from "../locale";

/** What a box says first, and what stands beneath it. */
type Told = [string, string?];

const taskPageEnglish = {
  /** Who can open it, beneath its name. */
  opens: { onlyYou: "Only you", everyone: "Open to everyone" },
  open: {
    switch: "Open to everyone",
    onlyYou: "Only you can open this task.",
    everyone: (name: string) =>
      `Everyone who can use ${name}, now or later, can open this task and answer its questions.`,
    title: "Open to everyone?",
    meaning: (name: string) =>
      `Everyone who can use ${name}, now or later, can then open this whole task, with its results and files, and is asked its questions.`,
    names: (names: string) => `Today that is ${names}.`,
    people: (count: number) =>
      `Today that is ${count} ${count === 1 ? "person" : "people"}.`,
    nobody: "Today nobody else can use it.",
    ask: "Ask everyone",
    askTitle: "Ask everyone?",
    askMeaning: (name: string) =>
      `Everyone who can use ${name}, now or later, can then open this whole task, with its results and files, and is asked this question.`,
    asked: (name: string) =>
      `Everyone who can use ${name} is asked. The first answer is enough.`,
    askedFor: (name: string, giver: string) =>
      `${name} is working on this for ${giver}, and asks everyone who can use it. The first answer is enough.`,
    faster: (person: string) => `${person} has already answered this.`,
    fasterUnknown: "Somebody else has already answered this.",
    nobodyResumes: "Nobody can resume it at the moment.",
  },
  /** Why it waits for the synth's owner. */
  left: {
    accountOff: (giver: string) =>
      `Waiting for you. ${giver} gave this task. Their account is turned off, so it has come to you.`,
    deleted:
      "Waiting for you. The person who gave this task has left, so it has come to you.",
  },
  theTask: "The task",
  made: (day: string) => `Made ${day}`,
  withdrawn: (person: string, day: string): Told => [
    `Withdrawn by ${person}, ${day}.`,
    "It does not run again. Its results stay here.",
  ],
  offHanded: (previous: string, name: string): Told => [
    `Off. ${previous} gave you ${name}, and with it this task.`,
    "It runs again when you resume it. Read first what it does.",
  ],
  offOwned: (name: string): Told => [
    `Off. You own ${name} now, and with it this task.`,
    "It runs again when you resume it. Read first what it does.",
  ],
  offReader: (name: string, owner: string): Told => [
    `Off. ${name} belongs to ${owner} now.`,
    `It runs again when ${owner} resumes it.`,
  ],
  offNobody: (name: string): Told => [
    `Off. ${name} has no owner.`,
    "It runs again when the next owner resumes it.",
  ],
  pausedReader: (owner: string): Told => [
    `Paused. It runs again when ${owner} resumes it.`,
  ],
  synthPaused: (name: string) =>
    `${name} is paused, so this task does not run.`,
  resumeSynth: (name: string) =>
    `Resume ${name} on its Settings tab. Times missed until then are not made up.`,
  onlyOwner: (owner: string) => `Only ${owner} can resume it.`,
  /** `why` is a released sentence. */
  held: (why: string): Told => [
    `${why.replace(/\.$/, "")}, so this task does not run.`,
    "Times missed until then are not made up.",
  ],
  skipped: (when: string) => `Skipped ${when}.`,
  waits: {
    question: (name: string, day: string) =>
      `${name} is still waiting for your answer from ${day}.`,
    questionOf: (name: string, owner: string, day: string) =>
      `${name} is still waiting for ${owner}'s answer from ${day}.`,
    answered: (name: string) =>
      `${name} has the answer to its question, but nobody pressed Resume.`,
    changes: (name: string) =>
      `${name} has the changes asked for, but nobody pressed Resume.`,
    working: (name: string) => `${name} was still working on the time before.`,
  },
  answerBelow: "Answer below, and it goes on with that.",
  resumeBelow: "Press Resume below, and it goes on with that.",
  /** What the two buttons called Resume are to a screen reader. */
  resumeTimes: "Resume the scheduled times",
  resumeWork: "Resume the unfinished work",
  /** Before a time was skipped for it. */
  skipsIfOpen: (next: string) =>
    `If this is still open ${next}, that time is skipped.`,
  doesNotRun: (next: string) => `It will not run ${next}.`,
  notAllowed:
    "Your account does not have the permission for this. Ask an administrator.",
  notAllowedOf: (owner: string) =>
    `${owner}'s account does not have the permission for this. Only an administrator can change that.`,
  nextTime: (next: string) => `The next time is ${next}.`,
  runsAgain: (next: string) => `It runs again ${next}.`,
  first: (next: string) => `Scheduled. It runs first ${next}.`,
  tryIt: "To see what it does before then, run it once now.",
  lastStopped: (when: string) => `Last time: ${when}, stopped.`,
  didNotRun: (when: string, name: string) =>
    `It did not run ${when}, because ${name} was paused.`,
  didNotStart: (when: string) => `It did not start ${when}.`,
  didNotFinish: (when: string) => `It did not finish ${when}.`,
  fileGone: (file: string, name: string) =>
    `"${file}" is no longer in ${name}'s files.`,
  otherFile: "Edit the task and choose another file, or remove it.",
  error: (name: string): Told => [
    `${name} stopped because of an error.`,
    `What ${name} had done is kept in its files.`,
  ],
  tooLong: "It took too long.",
  limit: (name: string, limit: string) =>
    `${name} was still working after ${limit}, the longest a scheduled task may take.`,
  less: "Give it less to do, or split it into two tasks.",
  interrupted: (name: string): Told => [
    `${name} was paused while it was working.`,
  ],
  newer: (name: string) =>
    `${name} has worked on this again since. The page stays here because of what you typed.`,
  showNewest: "Show the newest",
  /** The page of an earlier time leads back to it. */
  task: "Task",
  itsConversation: "The task’s conversation",
  earlier: "Earlier",
  freshEach:
    "In a new conversation each time. The answers before the last one are listed under Earlier.",
  /** How a time before ended; `.` closes each where more follows it. */
  row: {
    done: "Done",
    didNotFinish: "Did not finish",
    stopped: "Stopped",
    asked: "Asked a question",
  },
  startedBy: (row: string, person: string) => `${row} · started by ${person}`,
  followed: (row: string, words: string) => `${row}. ${words}`,
  missed: (why: string) => `Skipped: ${why}`,
  /** `relative` is a day such as yesterday. */
  missedTimes: (count: number, day: string, relative: boolean, why: string) =>
    `Skipped ${count} times, the last ${relative ? "" : "on "}${day}: ${why}`,
  why: {
    question: (day: string) => `the question from ${day} was still open.`,
    notResumed: (day: string) => `the work from ${day} was not resumed.`,
    paused: (name: string) => `${name} was paused.`,
    working: (name: string) => `${name} was still working.`,
  },
  withdraw: "Withdraw",
  withdrawAction: "Withdraw…",
  withdrawTitle: "Withdraw this task?",
  withdrawHelp:
    "It will not run again. Its results stay on this page, and everyone who can see them now still can.",
  stopsWorking: (name: string) => `${name} stops working on it.`,
};
export type TaskPageTexts = typeof taskPageEnglish;

const taskPageChinese: TaskPageTexts = {
  opens: { onlyYou: "仅限你", everyone: "对所有人开放" },
  open: {
    switch: "对所有人开放",
    onlyYou: "只有你能打开此任务。",
    everyone: (name) =>
      `所有能使用 ${name} 的人，无论现在还是以后，都能打开此任务并回答它的问题。`,
    title: "对所有人开放？",
    meaning: (name) =>
      `此后，所有能使用 ${name} 的人，无论现在还是以后，都能打开整个任务，包括结果和文件，并会收到它的问题。`,
    names: (names) => `目前是 ${names}。`,
    people: (count) => `目前有 ${count} 人。`,
    nobody: "目前没有其他人能使用它。",
    ask: "询问所有人",
    askTitle: "询问所有人？",
    askMeaning: (name) =>
      `此后，所有能使用 ${name} 的人，无论现在还是以后，都能打开整个任务，包括结果和文件，并会收到这个问题。`,
    asked: (name) => `已询问所有能使用 ${name} 的人。有一人回答即可。`,
    askedFor: (name, giver) =>
      `${name} 正在为 ${giver} 处理此任务，并询问所有能使用它的人。有一人回答即可。`,
    faster: (person) => `${person} 已经回答了。`,
    fasterUnknown: "已经有人回答了。",
    nobodyResumes: "目前没有人可以恢复它。",
  },
  left: {
    accountOff: (giver) =>
      `等待你处理。此任务由 ${giver} 交办。对方的账号已停用，因此转给了你。`,
    deleted: "等待你处理。交办此任务的人已离开，因此转给了你。",
  },
  theTask: "任务",
  made: (day) => `${day}创建`,
  withdrawn: (person, day) => [
    `${person}于${day}撤回。`,
    "它不会再执行。结果保留在这里。",
  ],
  offHanded: (previous, name) => [
    `已关闭。${previous} 把 ${name} 连同此任务交给了你。`,
    "你恢复后，它才会继续执行。请先看看它会做什么。",
  ],
  offOwned: (name) => [
    `已关闭。${name} 现在归你所有，此任务也一并归你。`,
    "你恢复后，它才会继续执行。请先看看它会做什么。",
  ],
  offReader: (name, owner) => [
    `已关闭。${name} 现在归 ${owner} 所有。`,
    `${owner} 恢复后，它才会继续执行。`,
  ],
  offNobody: (name) => [
    `已关闭。${name} 没有所有者。`,
    "下一位所有者恢复后，它才会继续执行。",
  ],
  pausedReader: (owner) => [`已暂停。${owner} 恢复后，它才会继续执行。`],
  synthPaused: (name) => `${name} 已暂停，因此此任务不会执行。`,
  resumeSynth: (name) =>
    `请在它的“设置”标签页中恢复 ${name}。在此之前错过的时间不会补上。`,
  onlyOwner: (owner) => `只有 ${owner} 可以恢复它。`,
  held: (why) => [
    `${why.replace(/。$/, "")}，因此此任务不会执行。`,
    "在此之前错过的时间不会补上。",
  ],
  skipped: (when) => `${when} 已跳过。`,
  waits: {
    question: (name, day) => `${name} 仍在等待你回答${day}的问题。`,
    questionOf: (name, owner, day) =>
      `${name} 仍在等待 ${owner} 回答${day}的问题。`,
    answered: (name) => `${name} 已收到问题的答案，但还没有人按“恢复执行”。`,
    changes: (name) => `${name} 已收到修改要求，但还没有人按“恢复执行”。`,
    working: (name) => `${name} 当时仍在处理上一次的工作。`,
  },
  answerBelow: "在下方回答后，它会继续。",
  resumeBelow: "在下方按“恢复执行”后，它会继续。",
  resumeTimes: "恢复定时执行",
  resumeWork: "恢复执行未完成的工作",
  skipsIfOpen: (next) => `如果到 ${next} 时仍未完成，那一次会被跳过。`,
  doesNotRun: (next) => `${next} 不会执行。`,
  notAllowed: "你的账号没有执行此操作的权限。请联系管理员。",
  notAllowedOf: (owner) =>
    `${owner} 的账号没有执行此操作的权限。只有管理员可以更改。`,
  nextTime: (next) => `下次执行时间为 ${next}。`,
  runsAgain: (next) => `将在 ${next} 再次执行。`,
  first: (next) => `已安排。首次执行时间为 ${next}。`,
  tryIt: "若要提前查看它会做什么，可以现在执行一次。",
  lastStopped: (when) => `上次：${when}，已停止。`,
  didNotRun: (when, name) => `${when} 未执行，因为 ${name} 当时处于暂停状态。`,
  didNotStart: (when) => `${when} 未能开始。`,
  didNotFinish: (when) => `${when} 未完成。`,
  fileGone: (file, name) => `“${file}”已不在 ${name} 的文件中。`,
  otherFile: "请编辑任务，选择其他文件或移除它。",
  error: (name) => [`${name} 因出错而停止。`, "已完成的内容保留在它的文件中。"],
  tooLong: "用时过长。",
  limit: (name, limit) =>
    `${name} 工作了 ${limit} 仍未完成，这是定时任务允许的最长时间。`,
  less: "请减少任务内容，或拆成两个任务。",
  interrupted: (name) => [`${name} 在工作时被暂停。`],
  newer: (name) =>
    `${name} 之后又处理了此任务。因为你已输入内容，页面停留在这里。`,
  showNewest: "显示最新结果",
  task: "任务",
  itsConversation: "任务对话",
  earlier: "更早",
  freshEach: "每次都在新对话中答复。最近一次之前的答复列在“更早”中。",
  row: {
    done: "已完成",
    didNotFinish: "未完成",
    stopped: "已停止",
    asked: "提出了问题",
  },
  startedBy: (row, person) => `${row} · 由 ${person} 启动`,
  followed: (row, words) => `${row}。${words}`,
  missed: (why) => `已跳过：${why}`,
  missedTimes: (count, day, _relative, why) =>
    `已跳过 ${count} 次，最近一次为${day}：${why}`,
  why: {
    question: (day) => `${day}的问题仍未回答。`,
    notResumed: (day) => `${day}的工作尚未恢复执行。`,
    paused: (name) => `${name} 已暂停。`,
    working: (name) => `${name} 仍在工作。`,
  },
  withdraw: "撤回",
  withdrawAction: "撤回…",
  withdrawTitle: "撤回此任务？",
  withdrawHelp:
    "它不会再执行。结果会保留在此页面，现在能看到的人以后仍能看到。",
  stopsWorking: (name) => `${name} 将停止处理此任务。`,
};

export function taskPageTranslations(locale: Locale): TaskPageTexts {
  return locale === "zh-CN" ? taskPageChinese : taskPageEnglish;
}

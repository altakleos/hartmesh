import { useI18n } from "../hooks";
import type { Locale } from "../locale";

// Its own module, so that only the pages which show these words carry them.
export type SubagentBatchesTranslations = {
  providerPause: string;
  jobState: Record<"waiting" | "working" | "done" | "ended", string>;
  jobReasons: Record<string, string>;
  finishedChecks: (finished: number, total: number) => string;
  conversationBusy: string;
  deadlineSummary: (count: number) => string;
  itemDeadline: string;
  unavailableNotice: (finished: number, total: number) => string;
  openPanel: string;
  askAgain: string;
  switchedOff: string;
  dismiss: string;
  followUpPending: string;
  followUpStopped: string;
  label: string;
  title: string;
  description: string;
  workerUnavailable: string;
  empty: string;
  emptyHint: string;
  loadFailed: string;
  active: string;
  recent: string;
  pause: string;
  resume: string;
  cancel: string;
  retryItem: string;
  retryNeedsWorker: string;
  exportResults: string;
  viewItems: string;
  hideItems: string;
  itemsFailed: string;
  progress: (completed: number, total: number) => string;
  limits: (live: number, running: number) => string;
  status: {
    queued: string;
    running: string;
    paused: string;
    completed: string;
    failed: string;
    cancelled: string;
  };
};

const english = (): SubagentBatchesTranslations => ({
  providerPause:
    "Three attempts failed because the model was unavailable. Resume when the model is available again.",
  jobState: {
    waiting: "Waiting to start.",
    working: "Working in this conversation.",
    done: "Final reply completed.",
    ended: "The follow-up ended.",
  },
  jobReasons: {
    "execution-unavailable": "The workspace is unavailable.",
    "start-failed": "The workspace could not start yet.",
    "starting-elsewhere": "The workspace is starting.",
    "run-limit": "The synth is working in other conversations.",
    "goal-active": "A goal is active in this conversation.",
    unavailable: "Large jobs were unavailable.",
    interrupted:
      "Work was interrupted. You can ask for a new reply using the saved results.",
    cancelled: "The job was stopped.",
    stopped_by_requester: "Stopped by you.",
    stopped_by_manager: "Stopped by the synth's owner.",
    source_ended: "The original request stopped.",
    start_timeout: "The job could not start within the allowed time.",
    time_limit: "The job reached its time limit.",
    "account-changed": "Your account changed.",
    "access-lost": "Access to this conversation changed.",
    "agent-paused": "The synth is paused.",
    "agent-archived": "The synth is unavailable.",
    "cannot-run": "The synth is unavailable.",
    "files-full": "The synth's file storage is full.",
    busy: "The conversation or workspace is busy.",
    restarting: "The workspace is restarting.",
    "waiting-for-answer": "A response is needed in this conversation.",
    "storage-busy": "The workspace storage is busy.",
  },
  finishedChecks: (finished, total) =>
    `${finished} of ${total} checks finished.`,
  conversationBusy: "This conversation is busy until the large job ends.",
  deadlineSummary: (count) =>
    `Time limit reached. ${count === 1 ? "1 check did" : `${count} checks did`} not finish in time.`,
  itemDeadline: "This check did not finish before the time limit.",
  unavailableNotice: (finished, total) =>
    `This large job was cancelled before it finished. Large jobs were unavailable. ${finished} of ${total} checks finished. You can read the results in Batches. Nothing more will run for this job.`,
  openPanel: "Open Batches",
  askAgain: "Ask again to start a new job.",
  switchedOff: "Large jobs are switched off here for now.",
  dismiss: "Dismiss",
  followUpPending: "The requested follow-up will continue after this batch.",
  followUpStopped: "Automatic follow-up has stopped.",
  label: "Batches",
  title: "Subagent batches",
  description: "Durable, restart-safe work for many independent items.",
  workerUnavailable:
    "The batch worker is not running. Historical batches remain available in read-only mode.",
  empty: "No subagent batches yet",
  emptyHint: "Explicit batch_task submissions in this chat will appear here.",
  loadFailed: "Couldn't load subagent batches",
  active: "Active",
  recent: "Recent",
  pause: "Pause",
  resume: "Resume",
  cancel: "Cancel",
  retryItem: "Retry",
  retryNeedsWorker: "You can retry when the batch worker is running.",
  exportResults: "Export JSONL",
  viewItems: "View items",
  hideItems: "Hide items",
  itemsFailed: "Couldn't load batch items",
  progress: (completed, total) => `${completed} of ${total} ended`,
  limits: (live, running) => `Up to ${live} active · up to ${running} running`,
  status: {
    queued: "Queued",
    running: "Running",
    paused: "Paused",
    completed: "Ended",
    failed: "Failed",
    cancelled: "Cancelled",
  },
});

const chinese = (): SubagentBatchesTranslations => ({
  providerPause: "模型暂时不可用，已导致三次尝试失败。请在模型恢复后继续。",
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
    unavailable: "当时无法运行大型作业。",
    interrupted: "作业中断。你可以请智能体根据已保存的结果重新回复。",
    cancelled: "作业已停止。",
    stopped_by_requester: "你已停止此作业。",
    stopped_by_manager: "已被 Synth 的所有者停止。",
    source_ended: "原始请求已停止。",
    start_timeout: "作业未能在规定时间内启动。",
    time_limit: "作业已达到时限。",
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
  conversationBusy: "大型作业结束前，此对话处于忙碌状态。",
  deadlineSummary: (count) => `已达到时间上限，${count} 项检查未及时完成。`,
  itemDeadline: "此项检查未在时间上限内完成。",
  unavailableNotice: (finished, total) =>
    `大型作业尚未完成就被取消。当时无法运行大型作业。共 ${total} 项检查，已完成 ${finished} 项。你可以在批处理中查看结果。该作业不会继续运行。`,
  openPanel: "打开批处理",
  askAgain: "再次提问即可启动新作业。",
  switchedOff: "目前已关闭大型作业。",
  dismiss: "关闭提示",
  followUpPending: "这批作业结束后，会继续完成你要求的后续工作。",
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
  retryNeedsWorker: "批处理 worker 运行后即可重试。",
  exportResults: "导出 JSONL",
  viewItems: "查看条目",
  hideItems: "收起条目",
  itemsFailed: "无法加载批处理条目",
  progress: (completed, total) => `${completed}/${total} 已结束`,
  limits: (live, running) =>
    `最多 ${live} 项处于活动状态 · 最多同时运行 ${running} 项`,
  status: {
    queued: "排队中",
    running: "运行中",
    paused: "已暂停",
    completed: "已结束",
    failed: "已失败",
    cancelled: "已取消",
  },
});

export function subagentBatchesTranslations(
  locale: Locale,
): SubagentBatchesTranslations {
  return (locale === "zh-CN" ? chinese : english)();
}

export function useSubagentBatchesCopy(): SubagentBatchesTranslations {
  const { locale } = useI18n();
  return subagentBatchesTranslations(locale);
}

export const interruptedReplyEn = {
  label: "Interrupted",
  reviewRetry: "Review retry",
  retryConflict:
    "This item could not be retried. Check the latest result before trying again.",
  jobEnded: "The job ended before this check finished.",
  retryTitle: (key: string) => `Retry “${key}”?`,
  retryWarning:
    "Retrying starts this item over. Earlier actions may run again. Check the results before you retry.",
  batch: "Includes interrupted items",
  reason: "The reply was interrupted. The actions in that reply did not run.",
  review: "Check the earlier results in the conversation before continuing.",
  goal: "Goal not met. The last reply was interrupted before its actions could run.",
};

export const interruptedReplyZh: typeof interruptedReplyEn = {
  label: "已中断",
  reviewRetry: "查看重试说明",
  retryConflict: "未能重试这一项。请先查看最新结果，再决定是否重试。",
  jobEnded: "任务结束时，此项检查尚未完成。",
  retryTitle: (key) => `要重试“${key}”吗？`,
  retryWarning:
    "重试会从头开始处理这一项，先前的操作可能会重复执行。请先核对已有结果。",
  batch: "部分条目已中断",
  reason: "回复已中断，这条回复中计划的操作没有执行。",
  review: "请先查看对话中此前的结果，再决定下一步。",
  goal: "未达到目标。上一条回复中断了，其中计划的操作没有执行。",
};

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

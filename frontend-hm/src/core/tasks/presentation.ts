import { formatTokenCount, type TokenUsage } from "@/core/messages/usage";
import type { Model } from "@/core/models/types";

/** Resolve the card label when a provider omits the task tool's optional description. */
export function resolveSubtaskDescription(
  description: unknown,
  prompt: unknown,
  fallback: string,
): string {
  if (typeof description === "string" && description.trim()) {
    return description.trim();
  }
  if (typeof prompt === "string" && prompt.trim()) {
    return prompt.trim();
  }
  return fallback;
}

/** Return the user-facing label for a configured subagent model. */
export function resolveSubtaskModelLabel(
  modelName: string | undefined,
  models: Model[],
): string | undefined {
  if (!modelName) {
    return undefined;
  }
  return (
    models.find((model) => model.name === modelName)?.display_name ?? modelName
  );
}

export function formatSubtaskTokenUsage(
  usage: TokenUsage | undefined,
): string | undefined {
  return usage ? formatTokenCount(usage.totalTokens) : undefined;
}

// The guard adds a final text block to the answer. It survives in result
// briefs and in short batch previews. Only remove that block for a known
// interruption. Saved text can be in a different language from the viewer.
const interruptionNotices = [
  "This reply was interrupted. Its planned actions did not run. Check earlier results before continuing.",
  "这条回复中断了，回复中计划的操作没有执行。继续前，请先检查此前的结果。",
];

export function interruptedResultText(text: string | null | undefined) {
  if (!text) return "";
  for (const notice of interruptionNotices) {
    if (text === notice) return "";
    if (text.endsWith("\n" + notice))
      return text.slice(0, -notice.length).trimEnd();
  }
  return text;
}

import type { Message } from "@langchain/langgraph-sdk";
import { CoinsIcon } from "lucide-react";

import { useI18n } from "@/core/i18n/hooks";
import { accumulateUsage, formatTokenCount } from "@/core/messages/usage";
import { cn } from "@/lib/utils";

function TokenUsageSummary({
  className,
  inputTokens,
  outputTokens,
  totalTokens,
}: {
  className?: string;
  inputTokens?: number;
  outputTokens?: number;
  totalTokens?: number;
}) {
  const { t } = useI18n();

  return (
    <div
      className={cn(
        "text-muted-foreground border-border/60 mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 border-t pt-2 text-[11px]",
        className,
      )}
    >
      <span className="inline-flex items-center gap-1 font-medium">
        <CoinsIcon className="size-3" />
        {t.tokenUsage.label}
      </span>
      <span>
        {t.tokenUsage.input}: {formatTokenCount(inputTokens ?? 0)}
      </span>
      <span>
        {t.tokenUsage.output}: {formatTokenCount(outputTokens ?? 0)}
      </span>
      <span className="font-medium">
        {t.tokenUsage.total}: {formatTokenCount(totalTokens ?? 0)}
      </span>
    </div>
  );
}

export function MessageTokenUsageList({
  className,
  enabled = false,
  isLoading: _isLoading = false,
  messages,
}: {
  className?: string;
  enabled?: boolean;
  isLoading?: boolean;
  messages: Message[];
}) {
  if (!enabled) {
    return null;
  }

  const aiMessages = messages.filter((message) => message.type === "ai");

  if (aiMessages.length === 0) {
    return null;
  }

  const usage = accumulateUsage(aiMessages);

  if (!usage) {
    return null;
  }

  return (
    <TokenUsageSummary
      className={className}
      inputTokens={usage.inputTokens}
      outputTokens={usage.outputTokens}
      totalTokens={usage.totalTokens}
    />
  );
}

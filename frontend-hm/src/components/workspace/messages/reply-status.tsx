"use client";

import { Button } from "@/components/ui/button";
import { StatusBlock } from "@/components/ui/status-block";
import { useProductName } from "@/core/i18n/context";
import { useI18n } from "@/core/i18n/hooks";
import type { ReplyIssue } from "@/core/threads/types";

export function ReplyStatus({
  issue,
  again,
}: {
  issue: ReplyIssue["kind"] | "stoppedBeforeReply";
  again?: () => void;
}) {
  const { t } = useI18n();
  const product = useProductName();
  const copy = t.reply;
  const detail = {
    stopped: copy.stoppedDetail,
    stoppedBeforeReply: null,
    reconnecting: copy.reconnectingDetail(product),
    interrupted: copy.interruptedDetail,
  }[issue];
  return (
    <StatusBlock
      kind="incomplete"
      role="status"
      inlineTitle
      title={copy[issue]}
      action={
        issue !== "reconnecting" &&
        again && (
          <Button type="button" variant="outline" onClick={again}>
            {copy.again}
          </Button>
        )
      }
    >
      {detail}
    </StatusBlock>
  );
}

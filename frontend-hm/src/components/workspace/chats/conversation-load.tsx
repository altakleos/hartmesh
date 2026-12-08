"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { StatusBlock } from "@/components/ui/status-block";
import { useI18n } from "@/core/i18n/hooks";

type InitialRead = {
  pending: boolean;
  failed: boolean;
};

export function useConversationLoad(
  threadId: string | null,
  read: InitialRead,
) {
  const [settledThread, setSettledThread] = useState<string | null>(null);
  const [expiredThread, setExpiredThread] = useState<string | null>(null);
  const pending = read.pending && threadId !== settledThread;

  useEffect(() => {
    if (!threadId || threadId === settledThread || read.failed) return;
    if (!pending) {
      setSettledThread(threadId);
      return;
    }
    const timeout = window.setTimeout(() => setExpiredThread(threadId), 7_500);
    return () => window.clearTimeout(timeout);
  }, [pending, read.failed, settledThread, threadId]);

  if (!threadId || threadId === settledThread) return "ready";
  if (read.failed || expiredThread === threadId) return "failed";
  return pending ? "loading" : "ready";
}

export function ConversationLoadNotice() {
  const { t } = useI18n();
  return (
    <div className="mx-auto w-full max-w-[720px] px-3 pt-8 sm:px-4">
      <StatusBlock
        kind="failed"
        role="alert"
        title={t.chat.conversationLoadFailed}
        action={
          <Button
            type="button"
            variant="outline"
            onClick={() => window.location.reload()}
          >
            {t.chat.reloadConversation}
          </Button>
        }
      />
    </div>
  );
}

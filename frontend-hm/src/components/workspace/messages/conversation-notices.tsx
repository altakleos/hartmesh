"use client";

import { usePersonNames } from "@/components/workspace/person-name";
import type { ConversationNotice } from "@/core/agent-instances/conversation-notices";
import { useI18n } from "@/core/i18n/hooks";

export function ConversationNotices({
  notices,
}: {
  notices: readonly ConversationNotice[];
}) {
  const { t } = useI18n();
  const names = usePersonNames(
    notices.flatMap((notice) => [notice.adder, notice.person]),
  );
  return (
    <>
      {notices.map((notice) => (
        <p
          key={notice.key}
          className="text-muted-foreground text-center text-xs"
          data-testid="conversation-notice"
        >
          {t.synths.conversation.added(
            names.get(notice.adder, "sentence") ?? "…",
            names.get(notice.person) ?? "…",
          )}
        </p>
      ))}
    </>
  );
}

"use client";

import Link from "next/link";
import type { ReactNode } from "react";

import { AgentAvatar } from "@/components/workspace/instances/agent-avatar";
import { ConnectionDisclosure } from "@/components/workspace/instances/instance-connections";
import { synthURL } from "@/core/agent-instances/addresses";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { useI18n } from "@/core/i18n/hooks";
import type { AgentThread } from "@/core/threads/types";

export function ConversationAgentHeader({
  binding,
  detail,
  title,
  people,
  alsoWorking,
  showConnections = false,
}: {
  binding: NonNullable<AgentThread["agent_instance"]>;
  detail: SynthDetail | null;
  title: ReactNode;
  /** The people line, which opens the people panel. */
  people?: ReactNode;
  alsoWorking: boolean;
  showConnections?: boolean;
}) {
  const { t } = useI18n();
  return (
    <div className="flex min-w-0 items-center gap-3">
      <AgentAvatar instance={binding} />
      <div className="min-w-0">
        <div className="flex min-w-0 items-center gap-2">
          <Link className="truncate underline" href={synthURL(binding.id)}>
            {binding.name}
          </Link>
          <div className="min-w-0 truncate">{title}</div>
        </div>
        <div className="text-muted-foreground flex flex-wrap gap-x-3 text-xs">
          {people}
          {alsoWorking && <span>{t.agentInstances.chat.alsoWorking}</span>}
        </div>
        {showConnections && detail?.status === "active" && (
          <ConnectionDisclosure key={detail.id} instance={detail} />
        )}
      </div>
    </div>
  );
}

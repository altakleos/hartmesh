"use client";

import { useConversationFiles } from "@/components/workspace/chats/conversation-files";
import { usePersonName } from "@/components/workspace/person-name";
import { isOwner } from "@/core/agent-instances/synths";
import { useI18n } from "@/core/i18n/hooks";

export function NetworkDenials({ hosts }: { hosts: string[] }) {
  const { t } = useI18n();
  const { agent, detail, providerName } = useConversationFiles();
  const owner = usePersonName(detail?.owner_id ?? "", true);
  if (!agent) return null;
  const copy = t.sandboxNetwork;
  const provider = providerName ?? t.agentInstances.providerFallback;
  const sentence = (host: string) =>
    detail && isOwner(detail)
      ? copy.denied(agent.name, host, provider)
      : detail?.owner_id === null
        ? copy.deniedAskOwnerless(agent.name, host, provider)
        : copy.deniedAsk(agent.name, host, owner ?? "…", provider);
  return (
    <div className="space-y-2 px-4 pb-2 text-sm" data-testid="network-denials">
      {hosts.map((host) => (
        <p key={host}>{sentence(host)}</p>
      ))}
    </div>
  );
}

"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { usePromptInputController } from "@/components/ai-elements/prompt-input";
import { AgentAvatar } from "@/components/workspace/instances/agent-avatar";
import { TelegramInstanceTip } from "@/components/workspace/telegram/instance-controls";
import { synthURL } from "@/core/agent-instances/addresses";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { useI18n } from "@/core/i18n/hooks";
import type { AgentThread } from "@/core/threads/types";

type Binding = NonNullable<AgentThread["agent_instance"]>;

/** The empty state: a card in the first conversation, only who it is in later ones. */
export function AgentWelcome({
  binding,
  detail,
  threadId,
  onReady,
}: {
  binding: Binding;
  detail: SynthDetail | null;
  threadId: string;
  onReady?: () => void;
}) {
  const { t } = useI18n();
  const copy = t.agentInstances.welcome;
  const search = useSearchParams();
  const { textInput } = usePromptInputController();
  const consumed = useRef<string | null>(null);
  const [tookWelcome, setTookWelcome] = useState(false);
  const [welcomed] = useState(search.get("welcome") === "1");
  const firstMessage = copy.firstMessage(binding.name);
  useEffect(() => {
    if (
      search.get("welcome") !== "1" ||
      consumed.current === threadId ||
      window.location.pathname !==
        `/workspace/chats/${encodeURIComponent(threadId)}`
    )
      return;
    consumed.current = threadId;
    if (!textInput.value.trim()) {
      textInput.setInput(firstMessage);
      setTookWelcome(true);
    }
    onReady?.();
    const url = new URL(window.location.href);
    url.searchParams.delete("welcome");
    history.replaceState(null, "", url.pathname + url.search + url.hash);
  }, [search, threadId, firstMessage, textInput, onReady]);
  const first =
    welcomed || (detail !== null && detail.activity.open_conversations <= 1);
  return (
    <section className="mx-auto flex w-full max-w-2xl flex-col gap-3 overflow-y-auto px-6 pt-20 pb-6">
      <div className="flex items-center gap-3">
        <AgentAvatar instance={binding} />
        <h1 className="text-xl font-semibold">
          {first ? copy.title(binding.name) : binding.name}
        </h1>
      </div>
      {first && (
        <>
          <p>{copy.body(binding.name)}</p>
          {detail?.sharing === "private" && (
            <p>{t.synths.privateNotice(binding.name)}</p>
          )}
          <p>{copy.sharedReadable(binding.name)}</p>
        </>
      )}
      {tookWelcome && textInput.value === firstMessage && (
        <p role="status">{copy.prefilled}</p>
      )}
      {first && (
        <>
          <ul className="space-y-2">
            <li>{copy.tipFiles(binding.name)}</li>
            <li>
              <Link
                className="underline"
                href={synthURL(binding.id, { tab: "work" })}
              >
                {copy.tipWork(binding.name)}
              </Link>
            </li>
          </ul>
          {detail && <TelegramInstanceTip instance={detail} />}
        </>
      )}
    </section>
  );
}

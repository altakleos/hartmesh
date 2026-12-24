"use client";

import { UserRoundPlus } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { usePromptInputController } from "@/components/ai-elements/prompt-input";
import { Button } from "@/components/ui/button";
import { StatusBlock } from "@/components/ui/status-block";
import { AgentAvatar } from "@/components/workspace/instances/agent-avatar";
import { ShareDialog } from "@/components/workspace/instances/share-dialog";
import { usePersonName } from "@/components/workspace/person-name";
import { TelegramInstanceTip } from "@/components/workspace/telegram/instance-controls";
import { synthURL } from "@/core/agent-instances/addresses";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { useSynthStart } from "@/core/features/synth-start";
import { useI18n } from "@/core/i18n/hooks";
import type { AgentThread } from "@/core/threads/types";

type Binding = NonNullable<AgentThread["agent_instance"]>;

/** The empty state: a card in the first conversation, only who it is in later ones. */
export function AgentWelcome({
  binding,
  detail,
  threadId,
  canAddPeople,
  onAddPeople,
  onPrefilled,
  refreshSynth,
}: {
  binding: Binding;
  detail: SynthDetail | null;
  threadId: string;
  canAddPeople?: boolean;
  onAddPeople?: (opener: HTMLButtonElement) => void;
  onPrefilled?: (value: string) => void;
  refreshSynth?: () => void;
}) {
  const { t } = useI18n();
  const { user } = useAuth();
  const copy = t.agentInstances.welcome;
  const people = t.synths.people;
  const search = useSearchParams();
  const { textInput } = usePromptInputController();
  const consumed = useRef<string | null>(null);
  const [welcomed] = useState(search.get("welcome") === "1");
  const [sharing, setSharing] = useState(false);
  const [sharedHere, setSharedHere] = useState(0);
  const returnToAdd = useRef<HTMLButtonElement>(null);
  const shareButton = useRef<HTMLButtonElement>(null);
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
      onPrefilled?.(firstMessage);
    }
    const url = new URL(window.location.href);
    url.searchParams.delete("welcome");
    history.replaceState(null, "", url.pathname + url.search + url.hash);
  }, [search, threadId, firstMessage, textInput, onPrefilled]);

  const first =
    welcomed || (detail !== null && detail.activity.open_conversations <= 1);
  const mayShare =
    first &&
    detail !== null &&
    isOwner(detail) &&
    detail.sharing === "shared" &&
    (detail.status === "active" || detail.status === "suspended") &&
    hasCeiling(user?.permissions, "agents:write");
  const start = useSynthStart();
  const colleagues =
    start && detail !== null && detail.sharing === "shared" && !isOwner(detail);
  const ownerName = usePersonName(
    colleagues ? (detail.owner_id ?? "") : "",
    "sentence",
  );
  const owner = colleagues && detail.owner_id === null ? "" : ownerName;
  const showInvitation =
    mayShare && (detail.shared_count === 0 || sharedHere > 0);
  useEffect(() => {
    if (!sharing && sharedHere > 0)
      returnToAdd.current?.focus({ preventScroll: true });
  }, [sharedHere, sharing]);

  return (
    <section className="mx-auto flex w-full max-w-2xl flex-col gap-3 overflow-y-auto px-4 pt-4 pb-6 md:px-6 md:pt-5">
      <div className="flex items-center gap-3">
        <AgentAvatar instance={binding} />
        <h2 className="text-xl font-semibold wrap-anywhere">
          {first ? copy.title(binding.name) : binding.name}
        </h2>
      </div>
      {colleagues && owner !== null && (
        <p className="wrap-anywhere">
          {detail.owner_id
            ? copy.sharedBy(owner)
            : detail.memory_enabled === false
              ? t.synths.memoryOffOwnerless(binding.name)
              : t.synths.memoryNoticeOwnerless(binding.name)}
        </p>
      )}
      {first && (
        <>
          {showInvitation &&
            (sharedHere > 0 && !sharing ? (
              <StatusBlock
                kind="kept"
                className="[&_strong]:font-bold"
                role="status"
                inlineTitle
                title={copy.sharedHere(sharedHere)}
                action={
                  canAddPeople && (
                    <Button
                      ref={returnToAdd}
                      type="button"
                      variant="outline"
                      onClick={(event) => onAddPeople?.(event.currentTarget)}
                    >
                      {people.add}
                    </Button>
                  )
                }
              >
                {copy.addHereHelp}
              </StatusBlock>
            ) : (
              <div className="bg-accent rounded-[var(--card-radius)] p-3 text-sm">
                <div className="flex items-start gap-2">
                  <UserRoundPlus
                    aria-hidden="true"
                    className="text-primary mt-0.5 size-4 shrink-0"
                  />
                  <div className="min-w-0">
                    <p>
                      <strong className="font-bold">{copy.onlyYouOwn}</strong>{" "}
                      {copy.shareLater}
                    </p>
                    <Button
                      ref={shareButton}
                      type="button"
                      variant="outline"
                      className="mt-2"
                      onClick={() => setSharing(true)}
                    >
                      <UserRoundPlus aria-hidden="true" />
                      {people.shareThis}
                    </Button>
                  </div>
                </div>
              </div>
            ))}
          <p>
            {detail?.memory_enabled === false ? copy.bodyMemoryOff : copy.body}
          </p>
          {detail?.sharing === "private" && (
            <p>{t.synths.privateNotice(binding.name)}</p>
          )}
          <ul className="space-y-2">
            <li>{copy.tipFiles(binding.name)}</li>
            <li>
              <Link
                className="control-target text-primary inline-flex items-center underline"
                href={synthURL(binding.id, { tab: "work" })}
              >
                {copy.tipWork}
              </Link>
            </li>
          </ul>
          {detail && <TelegramInstanceTip instance={detail} />}
        </>
      )}
      {sharing && mayShare && (
        <ShareDialog
          synths={[detail]}
          onClose={() => setSharing(false)}
          changed={() => refreshSynth?.()}
          onPeopleAdded={setSharedHere}
          returnFocus={shareButton}
          focusAfterChange={returnToAdd}
        />
      )}
    </section>
  );
}

export function PrefilledMessageNotice({ value }: { value: string }) {
  const { textInput } = usePromptInputController();
  const { t } = useI18n();
  if (textInput.value !== value) return null;
  return (
    <p role="status" className="text-muted-foreground mt-2 mb-1 text-xs">
      {t.agentInstances.welcome.prefilled}
    </p>
  );
}

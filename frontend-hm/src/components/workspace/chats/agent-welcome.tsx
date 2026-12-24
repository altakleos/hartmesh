"use client";

import { UserRoundPlus } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { usePromptInputController } from "@/components/ai-elements/prompt-input";
import { Button } from "@/components/ui/button";
import { StatusBlock } from "@/components/ui/status-block";
import { AgentAvatar } from "@/components/workspace/instances/agent-avatar";
import { useSynthSharing } from "@/components/workspace/instances/people-section";
import { ShareDialog } from "@/components/workspace/instances/share-dialog";
import { useSynthStartCopy } from "@/components/workspace/instances/use-synth-start-copy";
import { usePersonName } from "@/components/workspace/person-name";
import { TelegramInstanceTip } from "@/components/workspace/telegram/instance-controls";
import { synthURL } from "@/core/agent-instances/addresses";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { usePeople } from "@/core/people/hooks";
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
  card,
}: {
  binding: Binding;
  detail: SynthDetail | null;
  threadId: string;
  canAddPeople?: boolean;
  onAddPeople?: (opener: HTMLButtonElement) => void;
  onPrefilled?: (value: string) => void;
  refreshSynth?: () => void;
  /** What the job still needs, under the welcome. */
  card?: React.ReactNode;
}) {
  const { t, locale } = useI18n();
  const { user } = useAuth();
  const start = useAgentInstances().start === true;
  const words = useSynthStartCopy().welcome;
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
  // With a job's own first message, the box waits until the synth is read.
  const firstMessage = !start
    ? copy.firstMessage(binding.name)
    : detail === null
      ? null
      : (detail.job?.first?.[locale === "zh-CN" ? "zh" : "en"] ?? "");
  useEffect(() => {
    if (
      firstMessage === null ||
      search.get("welcome") !== "1" ||
      consumed.current === threadId ||
      window.location.pathname !==
        `/workspace/chats/${encodeURIComponent(threadId)}`
    )
      return;
    consumed.current = threadId;
    if (firstMessage && !textInput.value.trim()) {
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
  const colleagues =
    detail !== null && detail.sharing === "shared" && !isOwner(detail);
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

  const added = (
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
  );
  const dialog = sharing && mayShare && (
    <ShareDialog
      synths={[detail]}
      onClose={() => setSharing(false)}
      changed={() => refreshSynth?.()}
      onPeopleAdded={setSharedHere}
      returnFocus={shareButton}
      focusAfterChange={returnToAdd}
    />
  );

  if (start)
    return (
      <section className="mx-auto flex w-full max-w-2xl flex-col gap-3 overflow-y-auto px-4 pt-4 pb-6 md:px-6 md:pt-5">
        <div className="bg-accent rounded-[var(--card-radius)] p-3">
          <div className="flex items-center gap-3">
            <AgentAvatar instance={binding} />
            <h2 className="font-semibold wrap-anywhere">
              {first ? copy.title(binding.name) : binding.name}
            </h2>
          </div>
          {colleagues && owner !== null && (
            <p className="mt-2 wrap-anywhere">
              {detail.owner_id
                ? copy.sharedBy(owner)
                : detail.memory_enabled === false
                  ? t.synths.memoryOffOwnerless(binding.name)
                  : t.synths.memoryNoticeOwnerless(binding.name)}
            </p>
          )}
          {first && detail && (
            <div className="mt-2 space-y-2 text-sm wrap-anywhere">
              {!colleagues && (
                <p>
                  {detail.memory_enabled === false
                    ? words.memoryOff
                    : words.memory}{" "}
                  <WhoLine synth={detail} />
                </p>
              )}
              <p>
                {detail.job?.first && isOwner(detail)
                  ? words.written
                  : words.empty}
              </p>
              {showInvitation && sharedHere === 0 && (
                <Button
                  ref={shareButton}
                  type="button"
                  variant="outline"
                  onClick={() => setSharing(true)}
                >
                  <UserRoundPlus aria-hidden="true" />
                  {words.share}
                </Button>
              )}
              {detail && <TelegramInstanceTip instance={detail} />}
            </div>
          )}
        </div>
        {first && showInvitation && sharedHere > 0 && !sharing && added}
        {card}
        {dialog}
      </section>
    );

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
              added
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
      {dialog}
    </section>
  );
}

/** Who can use it, for its owner. */
function WhoLine({ synth }: { synth: SynthDetail }) {
  const words = useSynthStartCopy().welcome;
  if (synth.sharing === "private") return words.onlyYou;
  if (!isOwner(synth)) return null;
  if (synth.shared_count === 0) return words.notShared;
  // Three are named; more are counted.
  return synth.shared_count <= 3 ? (
    <Named synth={synth} />
  ) : (
    words.sharedWithMany(synth.shared_count)
  );
}

function Named({ synth }: { synth: SynthDetail }) {
  const words = useSynthStartCopy().welcome;
  const { locale } = useI18n();
  const { query } = useSynthSharing(synth);
  const ids = query.data?.people.map((one) => one.user_id) ?? [];
  const directory = usePeople(ids);
  const names = ids.flatMap((id) => {
    const found = directory.get(id);
    const person = found?.status === "ready" ? found.person : null;
    if (!person) return [];
    const name = person.name?.trim();
    return [name?.length ? name : person.email];
  });
  // Never a list that leaves somebody out.
  return names.length === synth.shared_count
    ? words.sharedWith(new Intl.ListFormat(locale).format(names))
    : words.sharedWithMany(synth.shared_count);
}

export function PrefilledMessageNotice({ value }: { value: string }) {
  const { textInput } = usePromptInputController();
  const { t } = useI18n();
  const start = useAgentInstances().start === true;
  // With a job's message the welcome says it already.
  if (start || textInput.value !== value) return null;
  return (
    <p role="status" className="text-muted-foreground mt-2 mb-1 text-xs">
      {t.agentInstances.welcome.prefilled}
    </p>
  );
}

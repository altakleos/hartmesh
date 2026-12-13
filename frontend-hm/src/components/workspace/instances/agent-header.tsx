"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useId, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { usePersonNames } from "@/components/workspace/person-name";
import {
  TelegramInstanceConnect,
  TelegramInstanceState,
} from "@/components/workspace/telegram/instance-controls";
import { synthURL } from "@/core/agent-instances/addresses";
import * as api from "@/core/agent-instances/api";
import { dateText, dateTimeText } from "@/core/agent-instances/dates";
import {
  agentBlock,
  hasCeiling,
  type AgentBlock,
} from "@/core/agent-instances/presentation";
import { pausedNotice, synthRefusal } from "@/core/agent-instances/refusals";
import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances, useBranding, useStorage } from "@/core/features";
import { EXECUTION_REASONS } from "@/core/features/api";
import { useI18n } from "@/core/i18n/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import { AgentAvatar } from "./agent-avatar";
import { ExecutionNotice } from "./execution-notice";
import { ConnectionDisclosure } from "./instance-connections";
import { ShareDialog } from "./share-dialog";

export function AgentAvailabilityNotice({
  instance,
  block,
}: {
  instance: { name: string };
  block: AgentBlock;
}) {
  const { user } = useAuth();
  const branding = useBranding();
  const storage = useStorage();
  return (
    <ExecutionNotice
      area="agent"
      name={instance.name}
      reason={block.reason}
      busy={block.busy}
      administrator={user?.system_role === "admin"}
      provider={branding.providerName}
      supportURL={branding.supportURL}
      storageReason={storage?.reason}
    />
  );
}

type HeaderProps = {
  instance: SynthDetail;
  lifecyclePending?: boolean;
  brief?: string;
  changed?: () => void;
};
export function AgentHeader(props: HeaderProps) {
  const { user } = useAuth();
  return (
    <HeaderContent
      key={`${user?.id}:${user?.system_role}:${user?.permissions?.join(",")}:${props.instance.id}:${props.instance.access}`}
      {...props}
    />
  );
}

function StateLine({
  instance,
  lifecyclePending,
  block,
}: {
  instance: SynthDetail;
  lifecyclePending: boolean;
  block: AgentBlock | null;
}) {
  const { t, locale } = useI18n();
  const copy = t.agentInstances.state;
  const status = instance.status;
  const last = instance.activity.last_active_at;
  return (
    <p role="status">
      {status === "provisioning"
        ? copy.unfinished
        : lifecyclePending
          ? copy.changing
          : status === "suspended"
            ? copy.paused
            : block
              ? copy.unavailable
              : instance.working
                ? copy.working
                : `${copy.idle}, ${last ? copy.lastActive(dateTimeText(last, locale)) : copy.neverUsed}`}
    </p>
  );
}

/** Says who made the present owner the owner, until that changes again. */
function OwnerSetLine({
  instance,
  names,
}: {
  instance: SynthDetail;
  names: ReadonlyMap<string, string | null>;
}) {
  const { t, locale } = useI18n();
  const copy = t.synths.header;
  const how = instance.owner_set_how;
  if (
    instance.owner_id === null ||
    (how !== "hand-over" && how !== "assigned" && how !== "changed")
  )
    return null;
  const date = dateText(instance.owner_since, locale);
  const owner = names.get(instance.owner_id) ?? "…";
  const actor =
    instance.owner_set_by === null
      ? copy.provider
      : (names.get(instance.owner_set_by) ?? "…");
  return (
    <p className="text-muted-foreground text-sm">
      {how === "hand-over"
        ? copy.handedOver(actor, instance.name, owner, date)
        : instance.owner_set_by === instance.owner_id
          ? copy.ownerSetSelf(owner, date)
          : copy.ownerSet(actor, owner, date)}
    </p>
  );
}

function HeaderContent({
  instance,
  lifecyclePending = false,
  brief,
  changed,
}: HeaderProps) {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const copy = t.agentInstances;
  const synths = t.synths;
  const feature = useAgentInstances();
  const router = useRouter();
  const owner = isOwner(instance);
  const shared = instance.sharing === "shared";
  const names = usePersonNames(
    [instance.owner_id, instance.owner_set_by].filter((id) => id !== null),
  );
  const ownerName =
    instance.owner_id === null ? null : (names.get(instance.owner_id) ?? "…");
  const reader = { name: instance.name, isOwner: owner, owner: ownerName };
  const block = agentBlock(instance, feature);
  const captureSignal = useSpaceActionSignal(
    `${instance.id}:${instance.access}`,
  );
  const busyRef = useRef(false);
  const creation = useRef<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sharing, setSharing] = useState(false);
  const shareTrigger = useRef<HTMLButtonElement>(null);
  const [error, setError] = useState<api.InstanceApiError | true | null>(null);
  const hintId = useId();
  const status = instance.status;
  const usable = status === "active" || status === "suspended";
  const canWrite =
    hasCeiling(user?.permissions, "agents:write") &&
    hasCeiling(user?.permissions, "threads:write");
  const disabled =
    busy || !!block || lifecyclePending || status !== "active" || !canWrite;
  async function start() {
    if (busyRef.current || disabled) return;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    const signal = captureSignal();
    creation.current ??= api.operationID();
    try {
      const chat = await awaitAbortable(
        api.createInstanceConversation(instance.id, creation.current, signal),
        signal,
      );
      signal.throwIfAborted();
      router.push(`/workspace/chats/${encodeURIComponent(chat.thread_id)}`);
    } catch (failure) {
      if (signal.aborted) return;
      if (failure instanceof api.InstanceApiError) creation.current = null;
      setError(failure instanceof api.InstanceApiError ? failure : true);
      if (failure instanceof api.InstanceApiError) changed?.();
    } finally {
      if (!signal.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }
  const sharedWith =
    instance.shared_count === 0
      ? synths.company.sharedWithNobody
      : synths.card.sharedWith(instance.shared_count);
  return (
    <header className="space-y-4 rounded-lg border p-4">
      <div className="flex items-start gap-4">
        <AgentAvatar instance={instance} />
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-2xl font-semibold break-words">
              {instance.name}
            </h1>
            <Badge variant="outline">
              {shared ? synths.sharing.shared : synths.sharing.private}
            </Badge>
          </div>
          <p className="[overflow-wrap:anywhere]">
            {owner
              ? synths.page.youOwn(instance.name)
              : ownerName === null
                ? synths.card.noOwner
                : synths.card.owner(ownerName)}
            {shared && (
              <>
                {" · "}
                <Link
                  className="underline"
                  href={synthURL(instance.id, {
                    tab: "settings",
                    section: "people",
                  })}
                >
                  {sharedWith}
                </Link>
              </>
            )}
          </p>
          <OwnerSetLine instance={instance} names={names} />
          <StateLine
            instance={instance}
            lifecyclePending={lifecyclePending}
            block={block}
          />
          <p className="text-muted-foreground text-xs">
            {!shared
              ? synths.privateNotice(instance.name)
              : owner
                ? synths.memoryNoticeForOwner(instance.name)
                : ownerName === null
                  ? synths.memoryNoticeOwnerless(instance.name)
                  : synths.memoryNotice(instance.name, ownerName)}
          </p>
        </div>
      </div>
      {usable && (
        <div id={hintId} className="space-y-2">
          {status === "suspended" && !lifecyclePending && (
            <p>{pausedNotice(t, reader)}</p>
          )}
          {status === "active" && ownerName === null && (
            <p>
              {synths.ownerless.notice(
                instance.name,
                dateText(instance.ownerless_since, locale),
              )}
            </p>
          )}
          {lifecyclePending && <p>{copy.pending(instance.name)}</p>}
          {block && (
            <AgentAvailabilityNotice instance={instance} block={block} />
          )}
        </div>
      )}
      {feature.connections && status === "active" && (
        <ConnectionDisclosure instance={instance} />
      )}
      <TelegramInstanceState instance={instance} />
      {usable && (
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            disabled={disabled}
            aria-describedby={hintId}
            onClick={() => void start()}
          >
            {copy.start}
          </Button>
          {owner && shared && hasCeiling(user?.permissions, "agents:write") && (
            <Button
              type="button"
              variant="outline"
              ref={shareTrigger}
              onClick={() => setSharing(true)}
            >
              {synths.select.share}
            </Button>
          )}
        </div>
      )}
      <TelegramInstanceConnect instance={instance} />
      {brief !== undefined && usable && (
        <details>
          <summary>{synths.create.brief}</summary>
          <p className="mt-2 whitespace-pre-wrap">{brief}</p>
          {owner && (
            <p className="mt-2">
              <Link
                className="underline"
                href={synthURL(instance.id, { tab: "settings" })}
              >
                {synths.page.editBrief}
              </Link>
            </p>
          )}
        </details>
      )}
      {sharing && (
        <ShareDialog
          synths={[instance]}
          onClose={() => setSharing(false)}
          returnFocus={shareTrigger}
          changed={() => changed?.()}
        />
      )}
      {error &&
        (error !== true && error.reason === "execution-unavailable" ? (
          <AgentAvailabilityNotice
            instance={instance}
            block={{
              reason:
                EXECUTION_REASONS.find(
                  (reason) => reason === error.executionReason,
                ) ?? null,
              busy: false,
            }}
          />
        ) : (
          <p role="alert">
            {(error === true ? null : synthRefusal(t, error.reason, reader)) ??
              copy.operationError}
          </p>
        ))}
    </header>
  );
}

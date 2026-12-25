"use client";

import { SquarePen, UserRoundPlus } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  type ReactNode,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { StatusBlock } from "@/components/ui/status-block";
import { usePersonNames } from "@/components/workspace/person-name";
import { synthURL } from "@/core/agent-instances/addresses";
import * as api from "@/core/agent-instances/api";
import { mayCopy } from "@/core/agent-instances/copies";
import { dateText } from "@/core/agent-instances/dates";
import {
  agentBlock,
  hasCeiling,
  type AgentBlock,
} from "@/core/agent-instances/presentation";
import { synthRefusal } from "@/core/agent-instances/refusals";
import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances, useBranding, useStorage } from "@/core/features";
import { EXECUTION_REASONS } from "@/core/features/api";
import { useI18n } from "@/core/i18n/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import { cn } from "@/lib/utils";

import { AgentAvatar } from "./agent-avatar";
import { ExecutionNotice } from "./execution-notice";
import { NARROW_BUTTON } from "./narrow-button";
import { NoPlaceNotice } from "./no-place-notice";
import { ShareDialog } from "./share-dialog";
import { useSharedCopy } from "./use-shared-copy";

export function AgentAvailabilityNotice({
  instance,
  block,
  sentenceOnly,
}: {
  sentenceOnly?: boolean;
  instance: { name: string };
  block: AgentBlock;
}) {
  const { t } = useI18n();
  const branding = useBranding();
  const storage = useStorage();
  const administrator = branding.administrator;
  return (
    <ExecutionNotice
      sentenceOnly={sentenceOnly}
      area="agent"
      name={instance.name}
      reason={block.reason}
      busy={block.busy}
      administrator={administrator}
      operatorHoldMessage={administrator ? undefined : t.synths.list.paused}
      provider={branding.providerName}
      supportURL={branding.supportURL}
      storageReason={storage?.reason}
    />
  );
}

type HeaderProps = {
  instance: SynthDetail;
  lifecyclePending?: boolean;
  createdWithoutConversation?: boolean;
  resumed?: boolean;
  resume?: () => void;
  resumeUnavailable?: boolean;
  lifecycleState?: ReactNode;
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

function HeaderContent({
  instance,
  lifecyclePending = false,
  createdWithoutConversation,
  resumed,
  resume,
  resumeUnavailable,
  lifecycleState,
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
  const names = usePersonNames(instance.owner_id ? [instance.owner_id] : []);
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
  const startButton = useRef<HTMLButtonElement>(null);
  const buttonBeforeError = useRef<number | undefined>(undefined);
  const expandedScroller = useRef<HTMLElement>(null);
  const [error, setError] = useState<api.InstanceApiError | true | null>(null);
  const hintId = useId();
  const noPlaceId = useId();
  const sharedCopy = useSharedCopy();
  // A change that is not finished may be the synth's deletion.
  const copyOffered =
    sharedCopy.offered && mayCopy(instance) && !lifecyclePending;
  const success = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (resumed) success.current?.focus({ preventScroll: true });
  }, [resumed]);
  useLayoutEffect(() => {
    const before = buttonBeforeError.current;
    buttonBeforeError.current = undefined;
    const button = startButton.current;
    const scroller = button?.closest<HTMLElement>("[data-synth-detail-scroll]");
    if (before === undefined || !button || !scroller) return;
    const destination =
      scroller.scrollTop + button.getBoundingClientRect().top - before;
    const end = scroller.lastElementChild?.getBoundingClientRect().bottom;
    if (
      end !== undefined &&
      destination > scroller.scrollHeight - scroller.clientHeight
    ) {
      const contentEnd =
        end - scroller.getBoundingClientRect().top + scroller.scrollTop;
      const bottomPadding = Number.parseFloat(
        getComputedStyle(scroller).paddingBottom,
      );
      const shortfall =
        destination + scroller.clientHeight - contentEnd - bottomPadding;
      if (shortfall > 0) {
        const previousRoom =
          Number.parseFloat(
            scroller.style.getPropertyValue("--synth-refusal-room"),
          ) || 0;
        scroller.style.setProperty(
          "--synth-refusal-room",
          `${previousRoom + Math.ceil(shortfall)}px`,
        );
        expandedScroller.current = scroller;
      }
    }
    scroller.scrollTop = destination;
  }, [error]);
  useEffect(
    () => () => {
      expandedScroller.current?.style.removeProperty("--synth-refusal-room");
    },
    [],
  );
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
      buttonBeforeError.current =
        startButton.current?.getBoundingClientRect().top;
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
  const state =
    status === "provisioning"
      ? copy.state.unfinished
      : lifecyclePending
        ? copy.state.changing
        : status === "suspended"
          ? copy.state.paused
          : block
            ? copy.state.unavailable
            : instance.working
              ? copy.state.working
              : null;
  const described = !!block || lifecyclePending || status === "suspended";
  return (
    <header className="grid gap-3">
      <div className="flex items-start gap-3">
        <AgentAvatar instance={instance} className="size-11" />
        <div className="min-w-0 space-y-1.5">
          <h1
            id="synth-page-name"
            tabIndex={-1}
            className="text-[22px] leading-7 font-semibold wrap-anywhere outline-none"
          >
            {instance.name}
          </h1>
          <div className="flex flex-wrap gap-1.5">
            <Badge variant="outline">
              {shared ? synths.sharing.shared : synths.sharing.private}
            </Badge>
            {state && (
              <Badge variant="secondary" role="status">
                {state}
              </Badge>
            )}
          </div>
        </div>
      </div>
      <p
        className={
          shared ? "-my-2 text-sm wrap-anywhere" : "text-sm wrap-anywhere"
        }
      >
        {owner
          ? synths.page.youOwn
          : ownerName === null
            ? synths.card.noOwner
            : synths.card.owner(ownerName)}
        {shared && (
          <>
            {" · "}
            <Link
              className="text-primary inline-flex min-h-(--control-target-size) items-center wrap-anywhere underline"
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
      <p className="text-muted-foreground text-[13px] leading-5 wrap-anywhere">
        {!shared
          ? synths.privateNotice(instance.name)
          : instance.memory_enabled === false
            ? owner
              ? synths.memoryOffForOwner(instance.name)
              : ownerName === null
                ? synths.memoryOffOwnerless(instance.name)
                : synths.memoryOff(instance.name)
            : owner
              ? synths.memoryNoticeForOwner(instance.name)
              : ownerName === null
                ? synths.memoryNoticeOwnerless(instance.name)
                : synths.memoryNotice(
                    instance.name,
                    names.get(instance.owner_id ?? "", "sentence") ?? ownerName,
                  )}
      </p>
      {createdWithoutConversation && owner && (
        <StatusBlock
          kind="kept"
          role="status"
          inlineTitle
          title={synths.page.created(instance.name)}
        >
          {synths.page.createdHelp}
        </StatusBlock>
      )}
      {(described || ownerName === null) && usable && (
        <div id={hintId} className="@container space-y-2">
          {status === "suspended" && (
            <StatusBlock
              kind="incomplete"
              role="status"
              inlineTitle
              title={
                ownerName === null
                  ? synths.page.pausedNoticeOtherOwnerless(instance.name)
                  : synths.page.pausedTitle(instance.name)
              }
              action={
                owner &&
                resume && (
                  <Button
                    type="button"
                    variant="outline"
                    className={NARROW_BUTTON}
                    disabled={resumeUnavailable}
                    onClick={resume}
                  >
                    {synths.pause.resume}
                  </Button>
                )
              }
            >
              {owner
                ? synths.page.pausedOwnerHelp
                : ownerName !== null
                  ? synths.page.pausedReaderHelp(ownerName)
                  : undefined}
            </StatusBlock>
          )}
          {status === "active" && ownerName === null && (
            <StatusBlock
              kind="incomplete"
              role="status"
              inlineTitle
              title={synths.ownerless.title(
                instance.name,
                dateText(instance.ownerless_since, locale),
              )}
            >
              {synths.ownerless.detail}
            </StatusBlock>
          )}
          {lifecyclePending && !lifecycleState && (
            <p role="status">{copy.pending(instance.name)}</p>
          )}
          {block && (
            <AgentAvailabilityNotice instance={instance} block={block} />
          )}
          {lifecyclePending && lifecycleState}
        </div>
      )}
      {!lifecyclePending && lifecycleState}
      {resumed && (
        <StatusBlock
          ref={success}
          kind="kept"
          role="status"
          tabIndex={-1}
          title={synths.page.resumed(instance.name)}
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
          <StatusBlock
            kind="failed"
            role="alert"
            title={
              (error === true ? null : synthRefusal(t, error.reason, reader)) ??
              copy.operationError
            }
          />
        ))}
      {copyOffered && sharedCopy.noPlace && (
        <NoPlaceNotice id={noPlaceId} sentences={sharedCopy.noPlace} />
      )}
      {usable && (
        <div className="@container">
          <div className="flex flex-wrap gap-2">
            <Button
              ref={startButton}
              type="button"
              className={cn(
                "min-w-fit flex-[1.08] aria-disabled:opacity-50 md:flex-none @max-[13rem]:basis-full",
                NARROW_BUTTON,
              )}
              aria-disabled={disabled || undefined}
              aria-describedby={described ? hintId : undefined}
              onClick={() => void start()}
            >
              <SquarePen aria-hidden />
              {copy.start}
            </Button>
            {owner &&
              shared &&
              hasCeiling(user?.permissions, "agents:write") && (
                <Button
                  type="button"
                  variant="outline"
                  className={cn(
                    "min-w-fit flex-1 md:flex-none @max-[13rem]:basis-full",
                    NARROW_BUTTON,
                  )}
                  ref={shareTrigger}
                  onClick={() => setSharing(true)}
                >
                  <UserRoundPlus aria-hidden />
                  {synths.select.share}
                </Button>
              )}
            {copyOffered && (
              <Button
                type="button"
                variant="outline"
                className={cn(
                  "min-w-fit flex-1 aria-disabled:opacity-50 md:flex-none @max-[13rem]:basis-full",
                  NARROW_BUTTON,
                )}
                aria-disabled={!!block || undefined}
                aria-describedby={
                  block ? hintId : sharedCopy.noPlace ? noPlaceId : undefined
                }
                onClick={() => {
                  if (block) return;
                  sharedCopy.start(instance.id, (page) => router.push(page));
                }}
              >
                {synths.page.makeCopy}
              </Button>
            )}
          </div>
        </div>
      )}
      {sharing && (
        <ShareDialog
          synths={[instance]}
          onClose={() => setSharing(false)}
          returnFocus={shareTrigger}
          changed={() => changed?.()}
        />
      )}
    </header>
  );
}

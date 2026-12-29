"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import * as api from "@/core/agent-instances/api";
import { readRefusal } from "@/core/agent-instances/errors";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { synthRefusal } from "@/core/agent-instances/refusals";
import {
  isOwner,
  removeMemoryProfile,
  type SynthView,
} from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import { useDefinition } from "./brief-settings";
import { useLifecycleActions } from "./lifecycle-actions";
import { NARROW_BUTTON } from "./narrow-button";
import { useRefusalReader } from "./refusal-reader";

type Props = {
  instance: SynthView;
  lifecyclePending?: boolean;
  switchDisabled?: boolean;
};

/** What the synth remembers. Only its owner is ever shown it. */
export function MemorySection(props: Props) {
  const { user } = useAuth();
  if (!isOwner(props.instance)) return null;
  return (
    <>
      <MemorySwitch
        instance={props.instance}
        disabled={props.switchDisabled === true}
      />
      <MemoryContent
        key={`${user?.id}:${user?.permissions?.join(",")}:${props.instance.id}:${props.instance.generation}`}
        {...props}
      />
    </>
  );
}

function MemorySwitch({
  instance,
  disabled,
}: {
  instance: SynthView;
  disabled: boolean;
}) {
  const actions = useLifecycleActions();
  const { t } = useI18n();
  const copy = t.synths.settings;
  const definition = useDefinition();
  const id = useId();
  const brief = definition.isError ? undefined : definition.data?.brief;
  // Accepted, and the synth not read again yet: it still has the old value.
  const applied = actions.lastApplied;
  const unread =
    applied?.purpose === "memory" &&
    applied.body.generation >= instance.generation;
  return (
    <div className="@container space-y-2">
      <div className="flex items-center justify-between gap-3 @max-[13rem]:flex-wrap">
        <label htmlFor={id} className="min-w-0 wrap-anywhere">
          {copy.memorySwitch(instance.name)}
        </label>
        <Switch
          id={id}
          checked={instance.memory_enabled === true}
          disabled={
            disabled ||
            unread ||
            instance.memory_enabled === undefined ||
            brief === undefined ||
            instance.status !== "active" ||
            !actions.canManage
          }
          onCheckedChange={(enabled) => {
            if (brief === undefined) return;
            void actions.change(
              {
                action: "adopt",
                brief,
                settings: { memory_enabled: enabled },
                only_if_idle: true,
              },
              "memory",
            );
          }}
        />
      </div>
      <p className="text-muted-foreground text-sm">
        {copy.memorySwitchHelp(instance.name)}
      </p>
      {instance.memory_enabled === false && (
        <p role="status">{t.synths.memory.off(instance.name)}</p>
      )}
    </div>
  );
}

type Confirmation =
  | { action: "clear" }
  | { action: "replace"; document: unknown }
  | { action: "profile" };

function MemoryContent({ instance, lifecyclePending = false }: Props) {
  const { user } = useAuth();
  const { t } = useI18n();
  const copy = t.agentInstances;
  const client = useQueryClient();
  const id = useId();
  const captureSignal = useSpaceActionSignal();
  const canRead = !!user && hasCeiling(user.permissions, "memory:read");
  const writable =
    canRead &&
    hasCeiling(user?.permissions, "memory:write") &&
    instance.status === "active" &&
    !lifecyclePending;
  const key = [
    "agent-instances",
    user?.id,
    user?.system_role,
    user?.permissions,
    instance.id,
    "memory",
    instance.generation,
  ];
  const memory = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => api.getInstanceMemory(instance.id, signal),
    enabled: canRead,
    retry: false,
    staleTime: 0,
  });
  const [fact, setFact] = useState("");
  const [text, setText] = useState("");
  const [confirmation, setConfirmation] = useState<Confirmation>();
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [error, setError] = useState<string>();
  const reader = useRefusalReader(instance);
  // A synth whose owner changed, or that lost its owner, refuses in words of its own.
  const refusal = (failure: unknown) =>
    synthRefusal(t, readRefusal(failure)?.reason, reader);
  async function run(
    work: (signal: AbortSignal) => Promise<unknown>,
    clearing = false,
  ) {
    if (!writable || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(undefined);
    const signal = captureSignal();
    try {
      await awaitAbortable(work(signal), signal);
      signal.throwIfAborted();
      setConfirmation(undefined);
      setFact("");
      await client.invalidateQueries({ queryKey: key });
    } catch (failure) {
      if (!signal.aborted) {
        setError(refusal(failure) ?? copy.operationError);
        // Often it is empty all the same: what failed is the removal of what nobody reads any more.
        if (clearing) void client.invalidateQueries({ queryKey: key });
      }
    } finally {
      if (!signal.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }
  function replace() {
    setError(undefined);
    if (new TextEncoder().encode(text).length > 4 * 1024 * 1024) {
      setError(copy.memoryTooLarge);
      return;
    }
    try {
      const document: unknown = JSON.parse(text);
      setConfirmation({ action: "replace", document });
    } catch {
      setError(copy.memoryInvalid);
    }
  }
  function confirmed(choice: Confirmation, signal: AbortSignal) {
    return choice.action === "clear"
      ? api.clearInstanceMemory(instance.id, signal)
      : choice.action === "profile"
        ? removeMemoryProfile(instance.id, signal)
        : api.importInstanceMemory(instance.id, choice.document, signal);
  }
  if (!canRead) return null;
  const data = !memory.isError ? memory.data : undefined;
  const markdown = t.settings.memory.markdown;
  const profile = data
    ? [
        [markdown.work, data.user.workContext.summary],
        [markdown.personal, data.user.personalContext.summary],
        [markdown.topOfMind, data.user.topOfMind.summary],
        [markdown.recentMonths, data.history.recentMonths.summary],
        [markdown.earlierContext, data.history.earlierContext.summary],
        [markdown.longTermBackground, data.history.longTermBackground.summary],
      ].filter(([, summary]) => summary)
    : [];
  const confirmLabel =
    confirmation?.action === "clear"
      ? copy.clearMemory
      : confirmation?.action === "profile"
        ? t.synths.memory.profileRemove
        : copy.replaceMemory;
  return (
    <div className="@container space-y-4">
      <p>{copy.memoryNotice(instance.name)}</p>
      {memory.isPending && <p role="status">{copy.loading}</p>}
      {memory.isError && (
        <div role="alert">
          <p>
            {refusal(memory.error) ?? copy.memoryUnavailable(instance.name)}
          </p>
          <Button
            type="button"
            variant="outline"
            onClick={() => void memory.refetch()}
          >
            {copy.refresh}
          </Button>
        </div>
      )}
      {data && (
        <>
          <ul className="space-y-2">
            {data.facts.map((value) => (
              <li
                data-theme-part="card"
                key={value.id}
                className="flex items-start justify-between gap-3 rounded border p-2"
              >
                <p className="whitespace-pre-wrap">{value.content}</p>
                {writable && (
                  <Button
                    type="button"
                    variant="outline"
                    disabled={busy}
                    onClick={() =>
                      void run((signal) =>
                        api.deleteInstanceFact(instance.id, value.id, signal),
                      )
                    }
                  >
                    {copy.removeFact}
                  </Button>
                )}
              </li>
            ))}
          </ul>
          {profile.length > 0 && (
            <section
              className="space-y-3"
              aria-label={t.synths.memory.profileTitle}
            >
              <h4 className="font-medium">{t.synths.memory.profileTitle}</h4>
              <p>{t.synths.memory.profileNote(instance.name)}</p>
              <dl className="grid gap-3 sm:grid-cols-2">
                {profile.map(([label, summary]) => (
                  <div key={label}>
                    <dt className="font-medium">{label}</dt>
                    <dd className="whitespace-pre-wrap">{summary}</dd>
                  </div>
                ))}
              </dl>
              {writable && (
                <Button
                  type="button"
                  variant="outline"
                  disabled={busy}
                  onClick={() => {
                    setError(undefined);
                    setConfirmation({ action: "profile" });
                  }}
                >
                  {t.synths.memory.profileRemove}
                </Button>
              )}
            </section>
          )}
          <Button
            type="button"
            variant="outline"
            className={NARROW_BUTTON}
            onClick={() => {
              const url = URL.createObjectURL(
                new Blob([JSON.stringify(data, null, 2)], {
                  type: "application/json",
                }),
              );
              const anchor = document.createElement("a");
              anchor.href = url;
              anchor.download = "instance-memory.json";
              anchor.click();
              URL.revokeObjectURL(url);
            }}
          >
            {copy.exportMemory}
          </Button>
          {writable && (
            <div className="space-y-3">
              <label htmlFor={`${id}-fact`}>{copy.fact}</label>
              <Input
                id={`${id}-fact`}
                value={fact}
                disabled={busy}
                onChange={(event) => setFact(event.target.value)}
              />
              <Button
                type="button"
                disabled={busy || !fact.trim()}
                onClick={() =>
                  void run((signal) =>
                    api.createInstanceFact(instance.id, fact, signal),
                  )
                }
              >
                {copy.addFact}
              </Button>
              <div>
                <Button
                  type="button"
                  variant="outline"
                  disabled={busy}
                  onClick={() => {
                    setError(undefined);
                    setConfirmation({ action: "clear" });
                  }}
                >
                  {copy.clearMemory}
                </Button>
              </div>
              <label htmlFor={`${id}-import`}>{copy.importMemory}</label>
              <Textarea
                id={`${id}-import`}
                className="min-h-24"
                value={text}
                disabled={busy}
                onChange={(event) => setText(event.target.value)}
              />
              <Button
                type="button"
                variant="outline"
                className={NARROW_BUTTON}
                disabled={busy || !text.trim()}
                onClick={replace}
              >
                {copy.replaceMemory}
              </Button>
            </div>
          )}
        </>
      )}
      {error && !confirmation && <p role="alert">{error}</p>}
      <Dialog
        open={!!confirmation}
        onOpenChange={(open) => {
          if (!open && !busy) setConfirmation(undefined);
        }}
      >
        <DialogContent showCloseButton={!busy}>
          <DialogTitle>{confirmLabel}</DialogTitle>
          <DialogDescription>
            {confirmation?.action === "profile"
              ? t.synths.memory.profileRemoveBody(instance.name)
              : copy.confirmMemory(instance.name)}
          </DialogDescription>
          {error && <p role="alert">{error}</p>}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={() => setConfirmation(undefined)}
            >
              {t.common.cancel}
            </Button>
            <Button
              type="button"
              disabled={busy}
              onClick={() => {
                if (confirmation)
                  void run(
                    (signal) => confirmed(confirmation, signal),
                    confirmation.action === "clear",
                  );
              }}
            >
              {confirmLabel}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

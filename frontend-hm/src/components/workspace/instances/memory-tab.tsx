"use client";

import { useEffect, useId, useRef, useState } from "react";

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
import {
  MemoryFullNotices,
  MemoryListEnd,
  MemorySearch,
  useListSearch,
} from "@/components/workspace/memory-list-parts";
import * as api from "@/core/agent-instances/api";
import { readRefusal } from "@/core/agent-instances/errors";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { synthRefusal } from "@/core/agent-instances/refusals";
import { isOwner, type SynthView } from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { useItemList } from "@/core/memory/hooks";
import { itemKey } from "@/core/memory/items";
import type { MemoryItem } from "@/core/memory/types";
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
  | { action: "replace"; document: unknown };

/** Asks before one fact is removed; it shows the fact in full. */
function RemoveQuestion({
  fact,
  busy,
  error,
  onCancel,
  onConfirm,
  onCloseAutoFocus,
}: {
  fact: string;
  busy: boolean;
  error?: string;
  onCancel: () => void;
  onConfirm: () => void;
  onCloseAutoFocus: (event: Event) => void;
}) {
  const { t } = useI18n();
  const cancel = useRef<HTMLButtonElement>(null);
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onCancel();
      }}
    >
      <DialogContent
        role="alertdialog"
        showCloseButton={false}
        className="wrap-anywhere"
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          cancel.current?.focus();
        }}
        onCloseAutoFocus={onCloseAutoFocus}
        onInteractOutside={(event) => event.preventDefault()}
      >
        <DialogTitle>{t.agentInstances.removeFactTitle}</DialogTitle>
        <p
          tabIndex={0}
          className="bg-muted max-h-48 overflow-y-auto rounded-lg p-3 text-sm whitespace-pre-wrap"
        >
          {fact}
        </p>
        <DialogDescription>
          {t.agentInstances.removeFactDescription}
        </DialogDescription>
        {error && <p role="alert">{error}</p>}
        <DialogFooter>
          <Button
            ref={cancel}
            type="button"
            variant="outline"
            disabled={busy}
            onClick={onCancel}
          >
            {t.common.cancel}
          </Button>
          <Button
            type="button"
            variant="destructive"
            disabled={busy}
            onClick={onConfirm}
          >
            {t.agentInstances.removeFact}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** The refusals of the memory routes that have words of their own. */
function memoryRefusal(failure: unknown) {
  if (!(failure instanceof api.InstanceApiError)) return undefined;
  return failure.extra?.detail as { code?: string; limit?: number } | undefined;
}

function MemoryContent(props: Props) {
  const { user } = useAuth();
  if (!user || !hasCeiling(user.permissions, "memory:read")) return null;
  return <Memory {...props} />;
}

function Memory({ instance, lifecyclePending = false }: Props) {
  const { user } = useAuth();
  const { t } = useI18n();
  const copy = t.agentInstances;
  const memoryCopy = t.settings.memory;
  const id = useId();
  const captureSignal = useSpaceActionSignal();
  const writable =
    hasCeiling(user?.permissions, "memory:write") &&
    instance.status === "active" &&
    !lifecyclePending;
  const [state, list] = useItemList((query) =>
    api.listInstanceMemoryItems(instance.id, query, captureSignal()),
  );
  const search = useListSearch(list);
  const [fact, setFact] = useState("");
  const [text, setText] = useState("");
  const [confirmation, setConfirmation] = useState<Confirmation>();
  const [removing, setRemoving] = useState<MemoryItem>();
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [error, setError] = useState<string>();
  const removeButtons = useRef(new Map<string, HTMLButtonElement>());
  const rowElements = useRef(new Map<string, HTMLLIElement>());
  const field = useRef<HTMLInputElement>(null);
  const refresh = useRef<HTMLButtonElement>(null);
  /** Where focus goes when the question about a fact closes; `""` is the field. */
  const focusAfter = useRef("");
  const removedOne = useRef(false);
  const unread = state.failed?.kind === "reload";
  // The memory could not be read after a removal: no list and no field are left.
  useEffect(() => {
    if (
      unread &&
      removedOne.current &&
      document.activeElement === document.body
    )
      refresh.current?.focus();
  }, [unread]);
  const reader = useRefusalReader(instance);
  // A synth whose owner changed, or that lost its owner, refuses in words of its own.
  const refusal = (failure: unknown) =>
    synthRefusal(t, readRefusal(failure)?.reason, reader);
  /** *work* writes and answers what the page then does with it. */
  async function run(
    work: (signal: AbortSignal) => Promise<() => void>,
    clearing = false,
    removal = false,
  ) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(undefined);
    const signal = captureSignal();
    try {
      const apply = await awaitAbortable(work(signal), signal);
      signal.throwIfAborted();
      setConfirmation(undefined);
      apply();
    } catch (failure) {
      if (!signal.aborted) {
        const detail = memoryRefusal(failure);
        const gone =
          removal &&
          failure instanceof api.InstanceApiError &&
          failure.status === 404 &&
          !refusal(failure);
        if (gone) {
          // Removed elsewhere since it was read.
          focusAfter.current = "";
          setRemoving(undefined);
          list.reload();
        }
        setError(
          gone
            ? memoryCopy.factGone
            : detail?.code === "memory_full"
              ? memoryCopy.fullByHand
              : detail?.code === "memory_too_large" && detail.limit
                ? copy.memoryImportTooMany(detail.limit)
                : (refusal(failure) ?? copy.operationError),
        );
        // Often it is empty all the same: what failed is the removal of what nobody reads any more.
        if (clearing) list.reload();
      }
    } finally {
      if (!signal.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }
  function add() {
    void run(async (signal) => {
      const { item } = await api.createInstanceFact(instance.id, fact, signal);
      return () => {
        if (item) list.added(item);
        setFact("");
        search.clear();
      };
    });
  }
  function remove(item: MemoryItem) {
    void run(
      async (signal) => {
        await api.deleteInstanceFact(instance.id, item.id, signal);
        return () => {
          const rows = list.getSnapshot().items;
          const index = rows.findIndex((row) => itemKey(row) === itemKey(item));
          const next = rows[index + 1] ?? rows[index - 1];
          focusAfter.current = next ? itemKey(next) : "";
          removedOne.current = true;
          setRemoving(undefined);
          list.removed(item);
        };
      },
      false,
      true,
    );
  }
  /** The whole memory is read only when it is asked for. */
  function exportAll() {
    void run(async (signal) => {
      const memory = await api.getInstanceMemory(instance.id, signal);
      return () => {
        const url = URL.createObjectURL(
          new Blob([JSON.stringify(memory, null, 2)], {
            type: "application/json",
          }),
        );
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = "instance-memory.json";
        anchor.click();
        URL.revokeObjectURL(url);
      };
    });
  }
  function replace() {
    setError(undefined);
    if (new TextEncoder().encode(text).length > 32 * 1024 * 1024) {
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
  function confirmed(choice: Confirmation) {
    void run(async (signal) => {
      if (choice.action === "clear")
        await api.clearInstanceMemory(instance.id, signal);
      else await api.importInstanceMemory(instance.id, choice.document, signal);
      return () => {
        if (choice.action === "clear") list.cleared();
        else list.reload();
        setFact("");
        search.clear();
      };
    }, choice.action === "clear");
  }
  const unavailable = !state.loaded || unread;
  // What the dialog said stays while it closes.
  const asked = useRef({ title: "", text: "", label: "" });
  if (confirmation?.action === "clear")
    asked.current = {
      title: copy.clearMemoryTitle(instance.name),
      // The number of the last read that succeeded, of all facts.
      text: copy.clearMemoryDescription(instance.name, state.total),
      label: copy.clearMemory,
    };
  else if (confirmation)
    asked.current = {
      title: copy.replaceMemory,
      text: copy.confirmMemory(instance.name),
      label: copy.replaceMemory,
    };
  return (
    <div className="@container space-y-4">
      <p>{copy.memoryNotice(instance.name)}</p>
      {unavailable && !state.failed && <p role="status">{copy.loading}</p>}
      {unavailable && state.failed && (
        <div role="alert">
          <p>
            {refusal(state.failed.error) ??
              copy.memoryUnavailable(instance.name)}
          </p>
          <Button
            ref={refresh}
            type="button"
            variant="outline"
            onClick={() => list.retry()}
          >
            {copy.refresh}
          </Button>
        </div>
      )}
      {!unavailable && (
        <>
          <MemoryFullNotices full={state.full} />
          <MemorySearch state={state} search={search} />
          <ul className="space-y-2">
            {state.items.map((item, index) => (
              <li
                data-theme-part="card"
                key={itemKey(item)}
                ref={(element) => {
                  if (element) rowElements.current.set(itemKey(item), element);
                  else rowElements.current.delete(itemKey(item));
                }}
                // Where the reader cannot remove, the row itself takes focus.
                tabIndex={writable ? undefined : -1}
                className="flex items-start justify-between gap-3 rounded border p-2"
              >
                <p
                  id={`${id}-item-${index}`}
                  className="min-w-0 wrap-anywhere whitespace-pre-wrap"
                >
                  {item.content}
                </p>
                {writable && (
                  <Button
                    ref={(element) => {
                      const key = itemKey(item);
                      if (element) removeButtons.current.set(key, element);
                      else removeButtons.current.delete(key);
                    }}
                    type="button"
                    variant="outline"
                    disabled={busy}
                    aria-describedby={`${id}-item-${index}`}
                    onClick={() => {
                      setError(undefined);
                      focusAfter.current = itemKey(item);
                      setRemoving(item);
                    }}
                  >
                    {copy.removeFact}
                  </Button>
                )}
              </li>
            ))}
          </ul>
          {!state.items.length && state.search && !state.next && (
            <p className="text-muted-foreground text-sm">
              {memoryCopy.noMatches}
            </p>
          )}
          <MemoryListEnd
            state={state}
            list={list}
            focusEntry={(index) => {
              const item = list.getSnapshot().items[index];
              if (!item) return;
              const key = itemKey(item);
              (
                removeButtons.current.get(key) ?? rowElements.current.get(key)
              )?.focus();
            }}
          />
          <Button
            type="button"
            variant="outline"
            className={NARROW_BUTTON}
            disabled={busy}
            onClick={exportAll}
          >
            {copy.exportMemory}
          </Button>
          {writable && (
            <div className="space-y-3">
              <label htmlFor={`${id}-fact`}>{copy.fact}</label>
              <Input
                ref={field}
                id={`${id}-fact`}
                value={fact}
                disabled={busy}
                onChange={(event) => setFact(event.target.value)}
              />
              <Button
                type="button"
                disabled={busy || !fact.trim()}
                onClick={add}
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
      {error && !confirmation && !removing && <p role="alert">{error}</p>}
      {removing && (
        <RemoveQuestion
          fact={removing.content}
          busy={busy}
          error={error}
          onCancel={() => setRemoving(undefined)}
          onConfirm={() => remove(removing)}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            (
              removeButtons.current.get(focusAfter.current) ??
              field.current ??
              refresh.current
            )?.focus();
          }}
        />
      )}
      <Dialog
        open={!!confirmation}
        onOpenChange={(open) => {
          if (!open && !busy) setConfirmation(undefined);
        }}
      >
        <DialogContent showCloseButton={!busy} className="wrap-anywhere">
          <DialogTitle>{asked.current.title}</DialogTitle>
          <DialogDescription>{asked.current.text}</DialogDescription>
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
                if (confirmation) confirmed(confirmation);
              }}
            >
              {asked.current.label}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

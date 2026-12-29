"use client";

import { ChevronRightIcon, InfoIcon, PlusIcon } from "lucide-react";
import Link from "next/link";
import { useCallback, useId, useRef, useState, type RefCallback } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import {
  fold,
  MemoryFullNotices,
  MemoryListEnd,
  MemorySearch,
  useListSearch,
} from "@/components/workspace/memory-list-parts";
import { useI18n } from "@/core/i18n/hooks";
import { useClearMemory, useMemoryItems } from "@/core/memory/hooks";
import {
  addMemoryItem,
  changeMemoryItem,
  itemKey,
  MemoryRequestError,
  removeMemoryItem,
} from "@/core/memory/items";
import type { MemoryItem } from "@/core/memory/types";
import { useThreadMetadata } from "@/core/threads/hooks";
import { pathOfThread } from "@/core/threads/utils";

import { closeSettingsLayers } from "./settings-dialog-store";

type Sheet =
  | { kind: "fact"; item: MemoryItem }
  | { kind: "add" }
  | { kind: "forget" };

const DATE_OPTIONS = { month: "short", day: "numeric" } as const;
const THREAD_ID = /^[A-Za-z0-9_-]{1,64}$/;
const NON_CONVERSATION_SOURCES = new Set([
  "manual",
  "import",
  "unknown",
  "conversation",
  "consolidation",
]);

/** By hand, imported, or learned: the origin says it, the older source field where there is none. */
function itemKind({ origin, source }: MemoryItem) {
  if (origin) {
    if (origin.kind === "hand" || origin.kind === "import") return origin.kind;
    return "conversation";
  }
  if (source === "manual") return "hand";
  return source === "import" ? "import" : "conversation";
}

function itemThread({ origin, source }: MemoryItem) {
  const thread = origin?.thread ?? source;
  return thread &&
    THREAD_ID.test(thread) &&
    !NON_CONVERSATION_SOURCES.has(thread)
    ? thread
    : null;
}

function useStamp() {
  const { t, locale } = useI18n();
  const format = new Intl.DateTimeFormat(locale, DATE_OPTIONS);
  return (value: string | undefined) => {
    const date = new Date(value ?? "");
    return Number.isNaN(date.getTime())
      ? t.settings.memory.unknownDate
      : format.format(date);
  };
}

function FactOrigin({
  item,
  linkRef,
}: {
  item: MemoryItem;
  linkRef: RefCallback<HTMLAnchorElement>;
}) {
  const { t } = useI18n();
  const copy = t.settings.memory;
  const stampOf = useStamp();
  const kind = itemKind(item);
  const threadId = kind === "conversation" ? itemThread(item) : null;
  const thread = useThreadMetadata(threadId);
  const stamp = stampOf(item.origin?.at ?? item.createdAt);
  const agent = item.agent_name ?? undefined;
  return (
    <div className="text-muted-foreground text-sm">
      <span>
        {kind === "hand"
          ? copy.manualOrigin(stamp, agent)
          : kind === "import"
            ? [copy.importedRow(stamp), agent].filter(Boolean).join(" · ")
            : copy.conversationOrigin(stamp, agent)}
      </span>{" "}
      {threadId &&
        !thread.isFetching &&
        !thread.isError &&
        thread.data?.thread_id === threadId && (
          <Link
            ref={linkRef}
            href={pathOfThread(thread.data)}
            className="control-target text-primary inline-flex items-center align-middle underline"
          >
            {copy.openConversation}
          </Link>
        )}
    </div>
  );
}

/** What the item said before, the latest change first. */
function EarlierTexts({ item }: { item: MemoryItem }) {
  const { t } = useI18n();
  const stampOf = useStamp();
  if (!item.earlier?.length) return null;
  return (
    <ul className="text-muted-foreground space-y-1 border-l-2 pl-3 text-sm">
      {[...item.earlier].reverse().map((earlier, index) => (
        <li key={index} className="whitespace-pre-wrap">
          {t.settings.memory.before(stampOf(earlier.until), earlier.content)}
        </li>
      ))}
    </ul>
  );
}

function MemoryConfirmation({
  title,
  body,
  fact,
  action,
  busy,
  failed,
  onClose,
  onConfirm,
  onCloseAutoFocus,
}: {
  title: string;
  body: string;
  fact?: string;
  action: string;
  busy: boolean;
  failed: boolean;
  onClose: () => void;
  onConfirm: () => void;
  onCloseAutoFocus?: (event: Event) => void;
}) {
  const { t } = useI18n();
  const cancel = useRef<HTMLButtonElement>(null);
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <DialogContent
        role="alertdialog"
        showCloseButton={false}
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          cancel.current?.focus();
        }}
        onCloseAutoFocus={onCloseAutoFocus}
        onInteractOutside={(event) => event.preventDefault()}
        className="[overflow-wrap:anywhere]"
      >
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          {fact && (
            <p className="bg-muted max-h-48 overflow-y-auto rounded-lg p-3 text-sm whitespace-pre-wrap">
              {fact}
            </p>
          )}
          <DialogDescription>{body}</DialogDescription>
        </DialogHeader>
        {failed && <p role="alert">{t.settings.memory.changeUnconfirmed}</p>}
        <DialogFooter>
          <Button
            ref={cancel}
            type="button"
            variant="outline"
            disabled={busy}
            onClick={onClose}
          >
            {t.common.cancel}
          </Button>
          <Button
            type="button"
            variant="destructive"
            disabled={busy}
            onClick={onConfirm}
          >
            {failed ? t.settings.memory.tryAgain : action}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function MemorySettingsPage() {
  const { t } = useI18n();
  const copy = t.settings.memory;
  const [state, list] = useMemoryItems();
  const search = useListSearch(list);
  const clear = useClearMemory();
  const stampOf = useStamp();
  const [sheet, setSheet] = useState<Sheet | null>(null);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [emptyDraft, setEmptyDraft] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [failed, setFailed] = useState(false);
  const [noRoom, setNoRoom] = useState(false);
  const [gone, setGone] = useState(false);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const pending = useRef(false);
  const opener = useRef<HTMLElement | null>(null);
  const focusAfter = useRef<string | null>(null);
  const add = useRef<HTMLButtonElement>(null);
  const rowButtons = useRef(new Map<string, HTMLButtonElement>());
  const field = useRef<HTMLTextAreaElement>(null);
  const changeFact = useRef<HTMLButtonElement>(null);
  const factSource = useRef<HTMLAnchorElement>(null);
  const waitingForFactSource = useRef(false);
  const recordFactSource = useCallback((link: HTMLAnchorElement | null) => {
    factSource.current = link;
    if (
      link &&
      waitingForFactSource.current &&
      link.ownerDocument.activeElement === changeFact.current
    ) {
      waitingForFactSource.current = false;
      link.focus();
    }
  }, []);
  const contentId = useId();
  const contentErrorId = useId();

  const { items, summary } = state;
  const unavailable = !state.loaded || state.failed?.kind === "reload";
  const empty = !summary.length && !state.total;
  const selected = sheet?.kind === "fact" ? sheet.item : null;
  const showingForm = editing || sheet?.kind === "add";

  function open(next: Sheet, element: HTMLElement) {
    opener.current = element;
    focusAfter.current = null;
    waitingForFactSource.current = false;
    setFailed(false);
    setNoRoom(false);
    setEmptyDraft(false);
    setGone(false);
    setEditing(false);
    setDraft(next.kind === "fact" ? next.item.content : "");
    setSheet(next);
  }

  function close() {
    if (!pending.current) setSheet(null);
  }

  function keepFactFocus() {
    waitingForFactSource.current = false;
  }

  function focusResult(event: Event) {
    if (focusAfter.current === null) return;
    event.preventDefault();
    const result = rowButtons.current.get(focusAfter.current) ?? add.current;
    result?.focus({ preventScroll: true });
    focusAfter.current = null;
  }

  function finish(message: string, target = "") {
    focusAfter.current = target;
    setStatus(message);
    setFailed(false);
    setSheet(null);
  }

  async function write(work: () => Promise<void>) {
    pending.current = true;
    setBusy(true);
    setFailed(false);
    setNoRoom(false);
    setGone(false);
    try {
      await work();
    } catch (error) {
      if (error instanceof MemoryRequestError && error.code === "memory_full")
        setNoRoom(true);
      else if (
        selected &&
        error instanceof MemoryRequestError &&
        error.status === 404
      ) {
        // Removed elsewhere since it was read.
        list.reload();
        if (deleteOpen)
          closeSettingsLayers(() => {
            setDeleteOpen(false);
            finish(copy.factGone);
          });
        // A change keeps the sheet and what was typed in it.
        else setGone(true);
      } else setFailed(true);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function save() {
    if (pending.current) return;
    const content = draft.trim();
    if (!content) {
      setEmptyDraft(true);
      field.current?.focus();
      return;
    }
    setEmptyDraft(false);
    await write(async () => {
      if (selected) {
        const { item } = await changeMemoryItem(selected, {
          content,
          category: selected.category,
          confidence: selected.confidence,
        });
        if (item) list.changed(selected, item);
        if (!fold(content).includes(fold(search.text.trim()))) search.clear();
        finish(copy.editFactSuccess, itemKey(item ?? selected));
      } else {
        const { item } = await addMemoryItem({
          content,
          category: "preference",
          confidence: 0.8,
        });
        if (item) list.added(item);
        search.clear();
        finish(copy.addFactSuccess, item ? itemKey(item) : "");
      }
    });
  }

  async function erase() {
    if (pending.current) return;
    await write(async () => {
      if (selected) {
        await removeMemoryItem(selected);
        const rows = list.getSnapshot().items;
        const index = rows.findIndex(
          (item) => itemKey(item) === itemKey(selected),
        );
        const next = rows[index + 1] ?? rows[index - 1];
        list.removed(selected);
        closeSettingsLayers(() => {
          setDeleteOpen(false);
          finish(copy.factDeleteSuccess, next ? itemKey(next) : "");
        });
      } else {
        await clear.mutateAsync();
        list.cleared();
        search.clear();
        finish(copy.clearAllSuccess);
      }
    });
  }

  function startEditing() {
    setEditing(true);
    setFailed(false);
    setGone(false);
    setNoRoom(false);
    setEmptyDraft(false);
    requestAnimationFrame(() => field.current?.focus());
  }

  const addButton = (
    <Button
      ref={add}
      type="button"
      variant="outline"
      onClick={(event) => open({ kind: "add" }, event.currentTarget)}
    >
      <PlusIcon aria-hidden />
      {copy.addFact}
    </Button>
  );

  return (
    <div className="space-y-5 [overflow-wrap:anywhere]">
      <p className="text-sm">{copy.description}</p>
      <p role="status" className={status ? "text-ok text-sm" : "sr-only"}>
        {status}
      </p>
      {unavailable ? (
        state.failed ? (
          <div className="bg-muted space-y-2 rounded-lg p-3 text-sm">
            <p>{copy.loadFailed}</p>
            <Button
              type="button"
              variant="outline"
              onClick={() => list.retry()}
            >
              {copy.tryAgain}
            </Button>
          </div>
        ) : (
          <p className="text-muted-foreground text-sm">{t.common.loading}</p>
        )
      ) : empty ? (
        <div className="bg-accent flex items-start gap-2 rounded-lg p-3 text-sm">
          <InfoIcon
            className="text-primary mt-0.5 size-4 shrink-0"
            aria-hidden
          />
          <div className="space-y-3">
            <p>{copy.memoryFullyEmpty}</p>
            {addButton}
          </div>
        </div>
      ) : (
        <>
          {!!summary.length && (
            <section className="space-y-2">
              <h3 className="font-semibold">{copy.inShort}</h3>
              <div className="bg-muted space-y-2 rounded-lg p-3 text-sm whitespace-pre-line">
                {summary.map((paragraph, index) => (
                  <p key={index}>{paragraph}</p>
                ))}
              </div>
              <p className="text-muted-foreground text-xs">
                {copy.summaryReadOnly}
              </p>
            </section>
          )}
          <section className="space-y-2">
            <h3 className="font-semibold">{copy.facts}</h3>
            <MemoryFullNotices full={state.full} />
            <MemorySearch state={state} search={search} />
            {items.length ? (
              <ul className="divide-y border-y">
                {items.map((item) => {
                  const key = itemKey(item);
                  const stamp = stampOf(item.origin?.at ?? item.createdAt);
                  const kind = itemKind(item);
                  const row =
                    kind === "hand"
                      ? copy.manualRow(stamp)
                      : kind === "import"
                        ? copy.importedRow(stamp)
                        : copy.conversationRow(stamp);
                  return (
                    <li key={key}>
                      <Button
                        ref={(element) => {
                          if (element) rowButtons.current.set(key, element);
                          else rowButtons.current.delete(key);
                        }}
                        type="button"
                        variant="ghost"
                        className="h-auto w-full justify-between gap-2 rounded-none px-1 py-2 text-left whitespace-normal"
                        onClick={(event) =>
                          open({ kind: "fact", item }, event.currentTarget)
                        }
                      >
                        <span className="min-w-0 space-y-1">
                          <span className="line-clamp-2 [overflow-wrap:anywhere]">
                            {item.content}
                          </span>
                          <span className="text-muted-foreground block text-xs">
                            {[row, item.agent_name].filter(Boolean).join(" · ")}
                          </span>
                        </span>
                        <ChevronRightIcon aria-hidden />
                      </Button>
                    </li>
                  );
                })}
              </ul>
            ) : (
              !state.next && (
                <p className="text-muted-foreground text-sm">
                  {state.search ? copy.noMatches : copy.noFacts}
                </p>
              )
            )}
            <MemoryListEnd
              state={state}
              list={list}
              focusEntry={(index) => {
                const item = list.getSnapshot().items[index];
                if (item) rowButtons.current.get(itemKey(item))?.focus();
              }}
            />
            {addButton}
          </section>
          <div className="space-y-2 border-t pt-4">
            <Button
              type="button"
              variant="destructive"
              onClick={(event) => open({ kind: "forget" }, event.currentTarget)}
            >
              {copy.clearAll}
            </Button>
            <p className="text-muted-foreground text-xs">
              {summary.length ? copy.clearWarning : copy.clearFactsWarning}
            </p>
          </div>
        </>
      )}

      {sheet?.kind === "forget" && (
        <MemoryConfirmation
          title={copy.clearAllConfirmTitle}
          body={copy.clearAllConfirmDescription(
            state.total,
            summary.length > 0,
          )}
          action={copy.clearAll}
          busy={busy}
          failed={failed}
          onClose={close}
          onConfirm={() => void erase()}
          onCloseAutoFocus={focusResult}
        />
      )}
      {sheet && sheet.kind !== "forget" && (
        <Dialog
          open
          onOpenChange={(open) => {
            if (!open) close();
          }}
        >
          <DialogContent
            aria-describedby={undefined}
            returnFocus={opener}
            onOpenAutoFocus={(event) => {
              if (!selected || showingForm) return;
              const action = factSource.current ?? changeFact.current;
              if (!action) return;
              event.preventDefault();
              waitingForFactSource.current = factSource.current === null;
              action.focus();
            }}
            onCloseAutoFocus={focusResult}
            className="[overflow-wrap:anywhere]"
          >
            <DialogHeader>
              <DialogTitle>
                {sheet.kind === "add"
                  ? copy.addFact
                  : editing
                    ? copy.editFactTitle
                    : copy.factTitle}
              </DialogTitle>
            </DialogHeader>
            {showingForm ? (
              <form
                className="space-y-2"
                id={contentId}
                onSubmit={(event) => {
                  event.preventDefault();
                  void save();
                }}
              >
                <label
                  className="text-sm font-medium"
                  htmlFor={`${contentId}-text`}
                >
                  {copy.factContentLabel}
                </label>
                <Textarea
                  ref={field}
                  id={`${contentId}-text`}
                  rows={4}
                  value={draft}
                  aria-invalid={emptyDraft || undefined}
                  aria-describedby={emptyDraft ? contentErrorId : undefined}
                  onChange={(event) => {
                    setDraft(event.target.value);
                    setEmptyDraft(false);
                    setFailed(false);
                    setNoRoom(false);
                  }}
                />
                {emptyDraft && (
                  <p
                    role="alert"
                    id={contentErrorId}
                    className="text-destructive text-sm"
                  >
                    {copy.factValidationContent}
                  </p>
                )}
                {failed && (
                  <p role="alert" className="text-sm">
                    {copy.changeUnconfirmed}
                  </p>
                )}
                {gone && (
                  <p role="alert" className="text-sm">
                    {copy.factGone}
                  </p>
                )}
                {noRoom && (
                  <p role="alert" className="text-sm">
                    {copy.fullByHand}
                  </p>
                )}
              </form>
            ) : selected ? (
              <div className="space-y-3">
                <p className="text-sm whitespace-pre-wrap">
                  {selected.content}
                </p>
                <FactOrigin item={selected} linkRef={recordFactSource} />
                <EarlierTexts item={selected} />
              </div>
            ) : null}
            <DialogFooter
              className={showingForm ? undefined : "grid grid-cols-2 md:flex"}
            >
              {showingForm ? (
                <>
                  <Button
                    type="button"
                    variant="outline"
                    disabled={busy}
                    onClick={() => {
                      if (sheet.kind === "add") close();
                      else {
                        setEditing(false);
                        setFailed(false);
                        setDraft(selected?.content ?? "");
                      }
                    }}
                  >
                    {t.common.cancel}
                  </Button>
                  <Button form={contentId} type="submit" disabled={busy}>
                    {failed
                      ? copy.tryAgain
                      : sheet.kind === "add"
                        ? copy.addAction
                        : t.common.save}
                  </Button>
                </>
              ) : (
                <>
                  <Button
                    type="button"
                    variant="destructive"
                    onClick={() => {
                      setFailed(false);
                      setDeleteOpen(true);
                    }}
                  >
                    {t.common.delete}
                  </Button>
                  <Button
                    ref={changeFact}
                    type="button"
                    variant="outline"
                    onBlur={keepFactFocus}
                    onKeyDown={keepFactFocus}
                    onPointerDown={keepFactFocus}
                    onClick={(event) => {
                      event.preventDefault();
                      startEditing();
                    }}
                  >
                    {copy.change}
                  </Button>
                </>
              )}
            </DialogFooter>
            {deleteOpen && selected && (
              <MemoryConfirmation
                title={copy.factDeleteConfirmTitle}
                body={copy.factDeleteConfirmDescription}
                fact={selected.content}
                action={copy.deleteAction}
                busy={busy}
                failed={failed}
                onClose={() => {
                  setFailed(false);
                  setDeleteOpen(false);
                }}
                onConfirm={() => void erase()}
              />
            )}
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}

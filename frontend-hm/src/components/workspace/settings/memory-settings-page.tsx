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
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useI18n } from "@/core/i18n/hooks";
import {
  useClearMemory,
  useCreateMemoryFact,
  useDeleteMemoryFact,
  useMemory,
  useUpdateMemoryFact,
} from "@/core/memory/hooks";
import type { MemoryFact, UserMemory } from "@/core/memory/types";
import { useThreadMetadata } from "@/core/threads/hooks";
import { pathOfThread } from "@/core/threads/utils";

import { closeSettingsLayers } from "./settings-dialog-store";

type Sheet =
  | { kind: "fact"; fact: MemoryFact }
  | { kind: "add" }
  | { kind: "forget" };

const DATE_OPTIONS = { month: "short", day: "numeric" } as const;
const THREAD_ID = /^[A-Za-z0-9_-]{1,64}$/;
const NON_CONVERSATION_SOURCES = new Set([
  "manual",
  "unknown",
  "conversation",
  "consolidation",
]);

function summaryParagraphs({ user, history }: UserMemory) {
  return [
    user.workContext,
    user.personalContext,
    user.topOfMind,
    history.recentMonths,
    history.earlierContext,
    history.longTermBackground,
  ]
    .map(({ summary }) => summary.trim())
    .filter(Boolean);
}

function FactOrigin({
  fact,
  linkRef,
}: {
  fact: MemoryFact;
  linkRef: RefCallback<HTMLAnchorElement>;
}) {
  const { t, locale } = useI18n();
  const copy = t.settings.memory;
  const threadId =
    THREAD_ID.test(fact.source) && !NON_CONVERSATION_SOURCES.has(fact.source)
      ? fact.source
      : null;
  const thread = useThreadMetadata(threadId);
  const date = new Date(fact.createdAt);
  const stamp = Number.isNaN(date.getTime())
    ? copy.unknownDate
    : new Intl.DateTimeFormat(locale, DATE_OPTIONS).format(date);
  return (
    <div className="text-muted-foreground text-sm">
      <span>
        {fact.source === "manual"
          ? copy.manualOrigin(stamp)
          : copy.conversationOrigin(stamp)}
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
            <p className="bg-muted rounded-lg p-3 text-sm whitespace-pre-wrap">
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
  const { t, locale } = useI18n();
  const copy = t.settings.memory;
  const { memory, error, isLoading, refetch } = useMemory();
  const create = useCreateMemoryFact();
  const update = useUpdateMemoryFact();
  const remove = useDeleteMemoryFact();
  const clear = useClearMemory();
  const [sheet, setSheet] = useState<Sheet | null>(null);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [emptyDraft, setEmptyDraft] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [failed, setFailed] = useState(false);
  const [status, setStatus] = useState("");
  const [latestAddition, setLatestAddition] = useState<string>();
  const [search, setSearch] = useState("");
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

  const stored = memory?.facts ?? [];
  const latest = stored.find((fact) => fact.id === latestAddition);
  const facts = latest
    ? [latest, ...stored.filter((fact) => fact !== latest)]
    : stored;
  const summary = memory ? summaryParagraphs(memory) : [];
  const searching = facts.length >= 10;
  const query = searching ? search.trim().toLocaleLowerCase(locale) : "";
  const visible = facts.filter(({ content }) =>
    content.toLocaleLowerCase(locale).includes(query),
  );
  const empty = !summary.length && !facts.length;
  const selected = sheet?.kind === "fact" ? sheet.fact : null;
  const showingForm = editing || sheet?.kind === "add";
  const busy =
    create.isPending || update.isPending || remove.isPending || clear.isPending;
  const date = new Intl.DateTimeFormat(locale, DATE_OPTIONS);

  function open(next: Sheet, element: HTMLElement) {
    opener.current = element;
    focusAfter.current = null;
    waitingForFactSource.current = false;
    setFailed(false);
    setEmptyDraft(false);
    setEditing(false);
    setDraft(next.kind === "fact" ? next.fact.content : "");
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

  async function save() {
    if (pending.current) return;
    const content = draft.trim();
    if (!content) {
      setEmptyDraft(true);
      field.current?.focus();
      return;
    }
    setEmptyDraft(false);
    setFailed(false);
    pending.current = true;
    try {
      if (selected) {
        await update.mutateAsync({
          factId: selected.id,
          input: {
            content,
            category: selected.category,
            confidence: selected.confidence,
          },
        });
        if (!content.toLocaleLowerCase(locale).includes(query)) setSearch("");
        finish(copy.editFactSuccess, selected.id);
      } else {
        const after = await create.mutateAsync({
          content,
          category: "context",
          confidence: 0.8,
        });
        const prior = new Set(facts.map(({ id }) => id));
        const inserted = after.facts.find(
          ({ id, content: value }) => !prior.has(id) && value === content,
        );
        setSearch("");
        setLatestAddition(inserted?.id);
        finish(copy.addFactSuccess, inserted?.id);
      }
    } catch {
      setFailed(true);
    } finally {
      pending.current = false;
    }
  }

  async function erase() {
    if (pending.current) return;
    pending.current = true;
    setFailed(false);
    try {
      if (selected) {
        await remove.mutateAsync(selected.id);
        const index = visible.findIndex(({ id }) => id === selected.id);
        const target = visible[index + 1]?.id ?? visible[index - 1]?.id ?? "";
        closeSettingsLayers(() => {
          setDeleteOpen(false);
          finish(copy.factDeleteSuccess, target);
        });
      } else {
        await clear.mutateAsync();
        setSearch("");
        finish(copy.clearAllSuccess);
      }
    } catch {
      setFailed(true);
    } finally {
      pending.current = false;
    }
  }

  function startEditing() {
    setEditing(true);
    setFailed(false);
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
      {isLoading ? (
        <p className="text-muted-foreground text-sm">{t.common.loading}</p>
      ) : error && !memory ? (
        <div className="bg-muted space-y-2 rounded-lg p-3 text-sm">
          <p>{copy.loadFailed}</p>
          <Button
            type="button"
            variant="outline"
            onClick={() => void refetch()}
          >
            {t.settings.memory.tryAgain}
          </Button>
        </div>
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
            {searching && (
              <Input
                type="search"
                aria-label={copy.searchPlaceholder}
                placeholder={copy.searchPlaceholder}
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            )}
            {visible.length ? (
              <ul className="divide-y border-y">
                {visible.map((fact) => {
                  const createdAt = new Date(fact.createdAt);
                  const stamp = Number.isNaN(createdAt.getTime())
                    ? copy.unknownDate
                    : date.format(createdAt);
                  return (
                    <li key={fact.id}>
                      <Button
                        ref={(element) => {
                          if (element) rowButtons.current.set(fact.id, element);
                          else rowButtons.current.delete(fact.id);
                        }}
                        type="button"
                        variant="ghost"
                        className="h-auto w-full justify-between gap-2 rounded-none px-1 py-2 text-left whitespace-normal"
                        onClick={(event) =>
                          open({ kind: "fact", fact }, event.currentTarget)
                        }
                      >
                        <span className="min-w-0 space-y-1">
                          <span className="line-clamp-2 [overflow-wrap:anywhere]">
                            {fact.content}
                          </span>
                          <span className="text-muted-foreground block text-xs">
                            {fact.source === "manual"
                              ? copy.manualRow(stamp)
                              : copy.conversationRow(stamp)}
                          </span>
                        </span>
                        <ChevronRightIcon aria-hidden />
                      </Button>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="text-muted-foreground text-sm">
                {query ? copy.noMatches : copy.noFacts}
              </p>
            )}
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
            <p className="text-muted-foreground text-xs">{copy.clearWarning}</p>
          </div>
        </>
      )}

      {sheet?.kind === "forget" && (
        <MemoryConfirmation
          title={copy.clearAllConfirmTitle}
          body={copy.clearAllConfirmDescription(facts.length)}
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
              </form>
            ) : selected ? (
              <div className="space-y-3">
                <p className="text-sm whitespace-pre-wrap">
                  {selected.content}
                </p>
                <FactOrigin fact={selected} linkRef={recordFactSource} />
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
                      ? t.settings.memory.tryAgain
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

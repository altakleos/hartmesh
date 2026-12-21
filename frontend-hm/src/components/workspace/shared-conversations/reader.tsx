"use client";
import { useQueryClient } from "@tanstack/react-query";
import {
  ChevronLeftIcon,
  Ellipsis,
  TriangleAlert,
  Download,
  Users,
  Folder,
  ChevronRight,
  SquarePen,
  MessageSquare,
  Trash2,
} from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, useRef, useLayoutEffect, type ReactNode } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
  DialogTrigger,
} from "@/components/ui/dialog";
import { takeWorkspaceDialogDepth } from "@/components/ui/dialog-history";
import { SidebarTrigger } from "@/components/ui/sidebar";
import { WorkspaceFileDetail } from "@/components/workspace/file-browser/workspace-file-detail";
import {
  fileKind,
  workspaceFileHref,
  displayFileDay,
} from "@/components/workspace/file-browser/workspace-files-list";
import { MarkdownContent } from "@/components/workspace/messages/markdown-content";
import { ReplyTable } from "@/components/workspace/messages/reply-table";
import { usePersonNames } from "@/components/workspace/person-name";
import { useAuth } from "@/core/auth/AuthProvider";
import { browserHref } from "@/core/file-areas/browser";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useI18n } from "@/core/i18n/hooks";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";
import { sentenceSubject } from "@/core/i18n/sentence-subject";
import { caption } from "@/core/messages/model-line";
import {
  continueSnapshot,
  SnapshotError,
  removeSnapshot,
  sharedConversationsHref,
  snapshotHref,
  snapshotMemberHref,
  snapshotRecoveryFolder,
} from "@/core/shared-conversations/api";
import { saveContinuedDraft } from "@/core/shared-conversations/handoff";
import {
  useOwnSnapshots,
  retainedSharedFilesKey,
  useSharing,
  useSnapshotDetail,
  useRefreshShared,
} from "@/core/shared-conversations/hooks";
import {
  continueTarget,
  sameTarget,
  validAnswerer,
  type Answerer,
  type ContinueTarget,
  type Snapshot,
} from "@/core/shared-conversations/protocol";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import { getSessionComposerDraftStorage } from "@/core/threads/composer-draft";
import { getFileIcon } from "@/core/utils/files";
import { useIsMobile } from "@/hooks/use-mobile";

import { useSnapshotCopy } from "./copy";

function useReaderCopy() {
  const copy = useSnapshotCopy();
  const reader = workspaceFilesTranslations(copy.locale);
  return { ...copy, reader, group: reader.sharedConversations };
}

function ConversationTable({ children }: { children?: ReactNode }) {
  const w = useReaderCopy();
  return <ReplyTable hint={w.reader.readerTable}>{children}</ReplyTable>;
}
const messageMarkup = {
  table: ConversationTable,
  h1: ({ children }: { children?: ReactNode }) => (
    <h3 className="text-lg font-semibold">{children}</h3>
  ),
};
function Bar({ actions, back }: { actions?: ReactNode; back?: ReactNode }) {
  const w = useReaderCopy();
  return (
    <header
      data-theme-part="bar"
      className="flex h-14 shrink-0 items-center gap-1 border-b px-2 sm:px-4"
    >
      <SidebarTrigger />
      {back ?? (
        <Link
          className="control-target inline-flex min-w-0 items-center gap-1 px-2 text-sm font-semibold"
          href={sharedConversationsHref}
        >
          <ChevronLeftIcon aria-hidden className="size-4 shrink-0" />
          {w.group}
        </Link>
      )}
      {actions}
    </header>
  );
}

function usePublisher(id?: string | null, legacy?: string | null) {
  const { user } = useAuth();
  const { t } = useI18n();
  const names = usePersonNames(id ? [id] : [], true);
  const own = !!id && user?.id === id;
  const legacyName = legacy && !legacy.includes("@") ? legacy : null;
  const label = id ? (names.get(id) ?? "…") : (legacyName ?? t.people.former);
  return {
    own,
    label,
    author: own ? t.people.you : label,
    subject: id
      ? (names.get(id, "sentence") ?? "…")
      : sentenceSubject(legacyName, t.people.former),
    admin: user?.system_role === "admin",
  };
}
function longDate(value: string, locale: string) {
  return new Intl.DateTimeFormat(locale, { dateStyle: "long" }).format(
    new Date(value),
  );
}
const titleStyle = "text-xl font-semibold tracking-tight wrap-anywhere";
const rowStyle =
  "control-target hover:bg-accent flex w-full min-w-0 items-center gap-3 px-2 py-3 text-start text-sm wrap-anywhere";
export function SnapshotReader({ id }: { id: string }) {
  const w = useReaderCopy(),
    words = w.reader;
  const access = useSharing(),
    canRead = access.can("read");
  const detail = useSnapshotDetail(id, canRead, access.scope);
  const row = canRead && !detail.isError ? detail.data : undefined;
  const removed = row && "removed" in row ? row : null;
  const publisher = usePublisher(removed?.publisher_id, removed?.publisher);
  const heading = useRef<HTMLHeadingElement>(null);
  const loading = !access.settled || (canRead && detail.isPending);
  const error = detail.error;
  const folder = canRead ? snapshotRecoveryFolder(error, id) : null;
  const missing =
    error instanceof SnapshotError &&
    error.status === 404 &&
    !!error.detail &&
    typeof error.detail === "object" &&
    "code" in error.detail &&
    error.detail.code === "snapshot-unavailable";
  useLayoutEffect(() => {
    if (!loading) heading.current?.focus({ preventScroll: true });
  }, [loading, id, removed, missing]);
  if (row && !("removed" in row) && access.account)
    return (
      <ActiveSnapshot
        key={JSON.stringify([access.scope, id])}
        row={row}
        account={access.account}
        scope={access.scope}
        canContinue={access.can("continue")}
        refresh={() => void detail.refetch()}
      />
    );
  const title = removed
    ? words.readerGone
    : missing
      ? words.readerMissing
      : folder
        ? folder.path
            .split("/")
            .at(-1)
            ?.replace(/ · [a-f0-9]{8}$/, "")
        : words.readerFailed;
  return (
    <div className="flex h-full min-w-0 flex-col max-md:[--control-target-size:44px]">
      <Bar />
      <div className="mx-auto min-h-0 w-full max-w-[672px] space-y-4 overflow-y-auto px-4 py-8 sm:px-6">
        {loading ? (
          <div role="status" aria-label={w.loading} className="space-y-4">
            {["w-2/3", "w-full", "w-5/6", "w-full", "w-3/5"].map((width, i) => (
              <div
                key={i}
                className={`bg-border h-3 rounded-full first:h-6 ${width}`}
              />
            ))}
          </div>
        ) : (
          <>
            <h1
              data-shared-conversations-heading
              tabIndex={-1}
              ref={heading}
              className={titleStyle}
            >
              {title}
            </h1>
            {folder ? (
              <>
                <p
                  className="bg-warn-bg flex items-start gap-3 rounded-lg p-3 text-sm"
                  role="alert"
                >
                  <TriangleAlert
                    aria-hidden
                    className="mt-0.5 size-4 shrink-0"
                  />
                  {words.readerDamaged}
                </p>
                <h2 className="text-lg font-semibold">
                  {words.readerFileHeading}
                </h2>
                <ul className="divide-y border-y">
                  {folder.entries.map((name) => {
                    const dir = name.endsWith("/");
                    const path = folder.path + "/" + name;
                    const href = dir
                      ? browserHref("shared", path.slice(0, -1))
                      : workspaceFileHref("shared", folder.path, path);
                    return (
                      <li key={name}>
                        <Link className={rowStyle} href={href}>
                          <span
                            aria-hidden
                            data-theme-part="tile"
                            className="bg-accent text-primary grid size-9 shrink-0 place-items-center rounded-lg"
                          >
                            {dir ? (
                              <Folder className="size-4" />
                            ) : (
                              getFileIcon(name, "size-4")
                            )}
                          </span>
                          <span className="min-w-0 font-semibold">
                            {name}
                            <span className="text-muted-foreground block text-xs font-normal">
                              {words.kinds[dir ? "folder" : fileKind(name)]}
                            </span>
                          </span>
                          <ChevronRight
                            aria-hidden
                            className="ms-auto size-4 shrink-0"
                          />
                        </Link>
                      </li>
                    );
                  })}
                </ul>
                {folder.truncated && <p>{w.moreFolderFiles}</p>}
                <Link
                  className={rowStyle}
                  href={browserHref("shared", folder.path)}
                >
                  {w.folderFiles}
                </Link>
              </>
            ) : removed || missing ? (
              <>
                <p>
                  {removed
                    ? words.readerGoneDetail(
                        publisher.subject,
                        longDate(removed.published_at, w.locale),
                      )
                    : words.readerWrongLink}
                </p>
                <Button asChild variant="outline">
                  <Link href={sharedConversationsHref}>{w.group}</Link>
                </Button>
              </>
            ) : (
              <div
                role="alert"
                className="bg-bad-bg flex items-center gap-3 rounded-lg p-3"
              >
                <TriangleAlert
                  aria-hidden
                  className="text-destructive size-5 shrink-0"
                />
                <Button
                  variant="outline"
                  onClick={() => {
                    heading.current?.focus();
                    if (canRead) void detail.refetch();
                    else void access.refresh();
                  }}
                >
                  {words.readerRetry}
                </Button>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
function ActiveSnapshot({
  row,
  account,
  scope,
  canContinue,
  refresh,
}: {
  row: Snapshot;
  account: string;
  scope: string;
  canContinue: boolean;
  refresh: () => void;
}) {
  const { t } = useI18n();
  const w = useReaderCopy(),
    client = useQueryClient(),
    router = useRouter(),
    lifetime = useFileActionLifetime(),
    capture = useSpaceActionSignal(row.publication_id),
    refreshLists = useRefreshShared();
  const [pending, setPending] = useState(false),
    [removing, setRemoving] = useState(false),
    [failure, setFailure] = useState<string | null>(null);
  const requestRef = useRef<{ id: string; target: ContinueTarget } | null>(
    null,
  );
  const [changed, setChanged] = useState<{
    at: Snapshot;
    value: Answerer | null;
  } | null>(null);
  const choice = changed?.at === row ? changed.value : row.answerer;
  const answerer =
    validAnswerer(choice) &&
    (choice.kind === "assistant" || choice.id === row.with?.id)
      ? choice
      : null;
  const keepCopies = row.with
    ? w.copies + " " + w.agentCopies(row.with.name)
    : w.copies;
  const [atEnd, setAtEnd] = useState(false);
  const errorLine = useRef<HTMLParagraphElement>(null);
  useLayoutEffect(() => {
    if (failure) errorLine.current?.scrollIntoView({ block: "nearest" });
  }, [failure]);
  const onContinue = async (lower = false) => {
    setAtEnd(lower);
    if (!answerer || pending) return;
    const target = continueTarget(answerer);
    const signal = capture();
    setPending(true);
    setFailure(null);
    const store = getSessionComposerDraftStorage(),
      key = JSON.stringify([
        "shared-conversation-request",
        account,
        row.publication_id,
      ]);
    try {
      let attempt = requestRef.current;
      if (!attempt) {
        try {
          const raw = store?.getItem(key);
          if (raw && /^[a-f0-9-]{36}$/.test(raw))
            attempt = { id: raw, target: { kind: "assistant" } };
          else if (raw) {
            const v = JSON.parse(raw) as { id: string; target: ContinueTarget };
            if (
              /^[a-f0-9-]{36}$/.test(v.id) &&
              v.target &&
              (v.target.kind === "assistant" ||
                (v.target.kind === "agent" && typeof v.target.id === "string"))
            )
              attempt = v;
          }
        } catch {
          /* use this visit's request */
        }
      }
      if (!attempt || !sameTarget(attempt.target, target))
        attempt = { id: crypto.randomUUID(), target };
      requestRef.current = attempt;
      try {
        store?.setItem(key, JSON.stringify(attempt));
      } catch {
        /* retain in memory */
      }
      const result = await continueSnapshot(
        row.publication_id,
        attempt.id,
        signal,
        target,
      );
      if (signal.aborted) return;
      if (
        !validAnswerer(result.answerer) ||
        !sameTarget(result.answerer, target) ||
        !result.thread_id
      )
        throw new Error("Conversation response changed");
      saveContinuedDraft(
        client,
        account,
        row.publication_id,
        attempt.id,
        row.title,
        result,
      );
      try {
        store?.removeItem(key);
      } catch {
        /* the same request remains replayable */
      }
      requestRef.current = null;
      router.push("/workspace/chats/" + encodeURIComponent(result.thread_id));
    } catch (e) {
      if (!signal.aborted) {
        if (
          e instanceof SnapshotError &&
          e.status === 409 &&
          e.detail &&
          typeof e.detail === "object" &&
          "code" in e.detail &&
          e.detail.code === "answerer_changed"
        ) {
          setChanged({
            at: row,
            value:
              "answerer" in e.detail && validAnswerer(e.detail.answerer)
                ? e.detail.answerer
                : null,
          });
          requestRef.current = null;
          try {
            store?.removeItem(key);
          } catch {
            /* the next confirmed choice has its own request */
          }
          setFailure(w.changedAnswerer);
        } else setFailure(w.error(e, false));
        refresh();
      }
    } finally {
      if (!signal.aborted) setPending(false);
    }
  };
  const remove = async () => {
    setAtEnd(false);
    const signal = capture();
    setPending(true);
    setFailure(null);
    try {
      const result = await removeSnapshot(row.publication_id, signal);
      if (signal.aborted) return;
      toast.dismiss("shared-copy-" + row.publication_id);
      lifetime.toasts.delete("shared-copy-" + row.publication_id);
      client.setQueryData(retainedSharedFilesKey(scope), result.retained);
      client.setQueryData(["removed-snapshot", scope], {
        index:
          client.getQueryData<number>([
            "snapshot-position",
            scope,
            row.publication_id,
          ]) ?? 0,
      });
      if (!result.retained.length)
        lifetime.toasts.add(
          toast.success(w.reader.readerRemoved(row.title || w.untitled)),
        );
      if (takeWorkspaceDialogDepth()) router.replace(sharedConversationsHref);
      else router.push(sharedConversationsHref);
    } catch {
      if (!signal.aborted) setFailure(w.error(null));
    } finally {
      if (!signal.aborted) {
        setRemoving(false);
        setMenu(false);
        setPending(false);
        void refreshLists();
        refresh();
      }
    }
  };
  const words = w.reader;
  const [menu, setMenu] = useState(false);
  const viewer = usePublisher(row.publisher_id, row.publisher);
  const mine = useOwnSnapshots(viewer.own, scope);
  const original = mine.query.data?.conversations.find(
    (item) => item.publication_id === row.publication_id,
  )?.thread_id;
  const date = longDate(row.published_at, w.locale);
  const title = row.title || w.untitled;
  const narrow = useIsMobile(1024);
  const search = useSearchParams();
  const fileId = search.get("file");
  const selected = row.files.find(
    (f) =>
      f.available &&
      f.shared_path &&
      f.publication_id &&
      f.publication_id === fileId,
  );
  const mobileFile = narrow && !!selected;
  const heading = useRef<HTMLHeadingElement>(null);
  const filesHeading = useRef<HTMLHeadingElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const lastFile = useRef<HTMLAnchorElement | null>(null);
  const list = useRef<HTMLDivElement>(null);
  const listTop = useRef(0);
  useLayoutEffect(() => {
    if (selected) return;
    if (lastFile.current?.isConnected) {
      if (list.current) list.current.scrollTop = listTop.current;
      lastFile.current.focus({ preventScroll: true });
      lastFile.current = null;
    } else heading.current?.focus({ preventScroll: true });
  }, [selected]);
  useLayoutEffect(() => {
    if (removing) cancel.current?.focus({ preventScroll: true });
  }, [removing]);
  function closeFile() {
    if (history.state?.snapshotFile === row.publication_id) history.back();
    else router.replace(snapshotHref(row.publication_id), { scroll: false });
  }
  const label =
    answerer?.kind === "agent" ? w.continueWith(answerer.name) : w.continue;
  const available = row.files.filter((file) => file.available).length;
  const hint =
    answerer?.kind === "assistant" && row.with
      ? (w.reason(row.with.name, answerer.reason) ?? w.fallback(row.with.name))
      : answerer?.kind === "agent" && available
        ? w.intoHome(answerer.name, available)
        : words.readerContinue;
  const warning = failure && (
    <p
      ref={errorLine}
      role="alert"
      className={
        "flex items-start gap-2 rounded-lg p-3 text-sm " +
        (failure === w.changedAnswerer ? "bg-warn-bg" : "bg-bad-bg")
      }
    >
      <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
      {failure}
    </p>
  );
  const next = (lower: boolean) =>
    canContinue &&
    answerer && (
      <div className="space-y-2">
        <Button
          className="h-auto max-w-full wrap-anywhere whitespace-normal"
          disabled={pending}
          onClick={() => void onContinue(lower)}
        >
          <SquarePen aria-hidden />
          {label}
        </Button>
        <p className="text-muted-foreground text-xs">{hint}</p>
      </div>
    );
  const more = viewer.own || viewer.admin;
  const menuActions = more && (
    <Dialog
      open={menu}
      onOpenChange={(open) => {
        if (!pending) {
          setMenu(open);
          setRemoving(false);
        }
      }}
    >
      <DialogTrigger asChild>
        <Button
          className="ms-auto shrink-0"
          ref={trigger}
          variant="ghost"
          size="icon"
          aria-label={words.readerMore}
        >
          <Ellipsis aria-hidden />
        </Button>
      </DialogTrigger>
      <DialogContent
        className="min-w-0 wrap-anywhere"
        onCloseAutoFocus={(e) => {
          e.preventDefault();
          trigger.current?.focus({ preventScroll: true });
        }}
      >
        <DialogHeader>
          <DialogTitle className="text-base">
            {removing ? w.removeTitle : title}
          </DialogTitle>
          {removing && <p className="font-semibold">{title}</p>}
          <DialogDescription
            className={removing ? "text-foreground" : "sr-only"}
          >
            {removing
              ? words.readerRemove(viewer.subject, date)
              : words.readerMore}
          </DialogDescription>
        </DialogHeader>
        {removing ? (
          <>
            <p className="text-sm">{keepCopies}</p>
            <DialogFooter className="grid grid-cols-2 md:flex">
              <Button
                ref={cancel}
                variant="outline"
                disabled={pending}
                onClick={() => setMenu(false)}
              >
                {w.cancel}
              </Button>
              <Button
                variant="destructive"
                disabled={pending}
                onClick={() => void remove()}
              >
                {w.remove}
              </Button>
            </DialogFooter>
          </>
        ) : (
          <div className="divide-y">
            {canContinue && answerer && (
              <button
                className={rowStyle}
                disabled={pending}
                onClick={() => {
                  setMenu(false);
                  void onContinue();
                }}
              >
                <SquarePen aria-hidden className="size-5 shrink-0" />
                <span className="min-w-0 font-semibold">
                  {label}
                  <span className="text-muted-foreground block text-xs font-normal">
                    {hint}
                  </span>
                </span>
              </button>
            )}
            {viewer.own && original && (
              <Link
                className={rowStyle}
                href={"/workspace/chats/" + encodeURIComponent(original)}
              >
                <MessageSquare aria-hidden className="size-5 shrink-0" />
                <span className="min-w-0 font-semibold">
                  {words.readerOriginal}
                  <span className="text-muted-foreground block text-xs font-normal">
                    {words.readerOriginalHint}
                  </span>
                </span>
              </Link>
            )}
            {row.can_remove && (
              <button
                className={rowStyle + " text-destructive"}
                disabled={pending}
                onClick={() => setRemoving(true)}
              >
                <Trash2 aria-hidden className="size-5 shrink-0" />
                {words.remove}
              </button>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
  return (
    <div className="flex h-full min-w-0 flex-col max-md:[--control-target-size:44px]">
      {mobileFile ? (
        <Bar
          back={
            <button
              className="control-target flex min-w-0 items-center gap-1 text-sm font-semibold"
              onClick={closeFile}
            >
              <ChevronLeftIcon aria-hidden className="size-4 shrink-0" />
              <span className="truncate" title={title}>
                {title}
              </span>
            </button>
          }
        />
      ) : (
        <Bar actions={menuActions} />
      )}
      <div className="flex min-h-0 min-w-0 flex-1">
        <div
          hidden={mobileFile}
          ref={list}
          className={
            selected
              ? "w-[400px] min-w-0 shrink-0 overflow-y-auto overscroll-contain border-e"
              : "min-w-0 flex-1 overflow-y-auto overscroll-contain"
          }
        >
          <article className="mx-auto max-w-[672px] space-y-4 px-4 py-6 wrap-anywhere sm:px-6">
            <header className="space-y-2">
              <h1
                data-shared-conversations-heading
                className={titleStyle}
                ref={heading}
                tabIndex={-1}
              >
                {title}
              </h1>
              <p className="text-muted-foreground text-xs">
                {words.readerBy(viewer.label, date)}
              </p>
              <p className="flex gap-2 text-xs">
                <Users aria-hidden className="mt-0.5 size-4 shrink-0" />
                {words.readerIntro}
              </p>
              <p className="text-muted-foreground text-xs">
                {words.readerMessages(row.messages.length)} ·{" "}
                {row.files.length ? (
                  <a
                    className="control-target text-primary inline-flex items-center underline"
                    href="#conversation-files"
                    onClick={(e) => {
                      e.preventDefault();
                      filesHeading.current?.scrollIntoView({ block: "start" });
                      filesHeading.current?.focus({ preventScroll: true });
                    }}
                  >
                    {words.readerFiles(row.files.length)}
                  </a>
                ) : (
                  words.readerFiles(0)
                )}
              </p>
            </header>
            {!atEnd && warning}
            {next(false)}
            <ol className="divide-y border-y">
              {row.messages.map((m, i) => (
                <li key={i} className="min-w-0 space-y-2 py-4">
                  <h2
                    data-theme-name=""
                    className="text-muted-foreground text-xs font-semibold"
                  >
                    {m.type === "human"
                      ? viewer.author
                      : (row.with?.name ?? w.product)}
                  </h2>
                  {m.line && (
                    <p className="border-primary/30 text-muted-foreground border-s-[3px] ps-2.5 text-sm wrap-anywhere">
                      {caption(m.line, t.chatModels)}
                    </p>
                  )}
                  {m.failure ? (
                    <p>
                      {m.failure.kind === "too_long" && m.failure.model
                        ? t.chatModels.tooLong(m.failure.model)
                        : m.failure.kind === "not_accepted" && m.failure.model
                          ? t.chatModels.notAccepted(m.failure.model)
                          : t.chatModels.unanswered}
                    </p>
                  ) : (
                    <MarkdownContent
                      className={
                        m.type === "human" ? "theme-message" : "theme-answer"
                      }
                      components={messageMarkup}
                      content={m.content}
                      isLoading={false}
                    />
                  )}
                </li>
              ))}
            </ol>
            {row.messages.length > 3 && (
              <>
                {atEnd && warning}
                {next(true)}
              </>
            )}
            {row.files.length > 0 && (
              <section>
                <h2
                  data-shared-conversations-heading
                  ref={filesHeading}
                  id="conversation-files"
                  tabIndex={-1}
                  className="mb-2 text-lg font-semibold"
                >
                  {words.readerFileHeading}
                </h2>
                <ul className="divide-y border-y">
                  {row.files.map((file) => {
                    const name = file.path.split("/").at(-1) ?? file.path;
                    const sameName = row.files.some(
                      (other) =>
                        other !== file && other.path.split("/").at(-1) === name,
                    );
                    const displayName = sameName
                      ? file.path.replace(/^files\//, "")
                      : name;
                    const live =
                      file.available && file.publication_id && file.shared_path;
                    const body = (
                      <>
                        <span
                          aria-hidden
                          data-theme-part="tile"
                          className="bg-accent text-primary grid size-9 shrink-0 place-items-center rounded-lg"
                        >
                          {getFileIcon(name, "size-4")}
                        </span>
                        <span className="min-w-0 font-semibold">
                          <span className="wrap-anywhere">{displayName}</span>
                          <span className="text-muted-foreground block text-xs font-normal">
                            {live
                              ? words.kinds[fileKind(name)] +
                                " · " +
                                displayFileDay(
                                  new Date(row.published_at),
                                  w.locale,
                                  words,
                                )
                              : w.missing}
                          </span>
                        </span>
                        {live && (
                          <ChevronRight
                            aria-hidden
                            className="ms-auto size-4 shrink-0"
                          />
                        )}
                      </>
                    );
                    const href =
                      snapshotHref(row.publication_id) +
                      "?file=" +
                      encodeURIComponent(file.publication_id ?? "");
                    return (
                      <li key={file.path}>
                        {live ? (
                          <a
                            className={rowStyle + " aria-current:bg-accent"}
                            aria-current={
                              selected === file ? "page" : undefined
                            }
                            href={href}
                            onClick={(event) => {
                              if (
                                event.button !== 0 ||
                                event.metaKey ||
                                event.ctrlKey ||
                                event.altKey ||
                                event.shiftKey
                              )
                                return;
                              event.preventDefault();
                              lastFile.current = event.currentTarget;
                              listTop.current = list.current?.scrollTop ?? 0;
                              if (selected)
                                history.replaceState(
                                  { snapshotFile: row.publication_id },
                                  "",
                                  href,
                                );
                              else
                                history.pushState(
                                  { snapshotFile: row.publication_id },
                                  "",
                                  href,
                                );
                            }}
                          >
                            {body}
                          </a>
                        ) : (
                          <div className={rowStyle + " text-muted-foreground"}>
                            {body}
                          </div>
                        )}
                      </li>
                    );
                  })}
                </ul>
              </section>
            )}
          </article>
        </div>
        {selected?.publication_id && selected.shared_path && (
          <WorkspaceFileDetail
            key={selected.publication_id}
            secondaryHeading={!narrow}
            file={{
              path: selected.shared_path,
              name: selected.path.split("/").at(-1) ?? selected.path,
              size: selected.size,
              modified: new Date(row.published_at).getTime() / 1000,
              kind: "file",
            }}
            place="shared"
            previewHref={snapshotMemberHref(
              row.publication_id,
              selected.publication_id,
            )}
            contentURL={snapshotMemberHref(
              row.publication_id,
              selected.publication_id,
            )}
            audience={words.readerAudience(title)}
            allowKindActions={false}
            downloadControl={
              <Button asChild className="flex-1">
                <a
                  download
                  href={snapshotMemberHref(
                    row.publication_id,
                    selected.publication_id,
                    true,
                  )}
                >
                  <Download aria-hidden />
                  {w.download}
                </a>
              </Button>
            }
            onClose={closeFile}
            onGlobalFailure={() => refresh()}
          />
        )}
      </div>
    </div>
  );
}

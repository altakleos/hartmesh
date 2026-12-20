"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  CircleCheckIcon,
  Trash2Icon,
  TriangleAlertIcon,
  UsersIcon,
} from "lucide-react";
import Link from "next/link";
import { useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { DialogFooter } from "@/components/ui/dialog";
import { StatusBlock } from "@/components/ui/status-block";
import { usePersonName } from "@/components/workspace/person-name";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  installedFileCollection,
  isFileFilingReady,
} from "@/core/extensions/filing";
import type { useFrontendExtensions } from "@/core/extensions/hooks";
import { parentFolder, type BrowserRow } from "@/core/file-areas/browser";
import {
  useBrowserProtocol,
  usePersonalFileRemoval,
} from "@/core/file-areas/browser-protocol";
import { useStorageCopy } from "@/core/file-areas/storage-copy";
import {
  readStorageRefusal,
  type StorageRefusal,
} from "@/core/file-areas/storage-state";
import {
  MY_FILES_QUERY_KEY,
  MY_FILES_VIRTUAL_PREFIX,
  MyFilesRequestError,
  useDeleteMyFile,
  type usePersonalFileSelection,
  type PersonalFileShare,
} from "@/core/files";
import { useI18n } from "@/core/i18n/hooks";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";
import {
  removeSharedFile,
  SHARED_FILES_QUERY_KEY,
  SharedRequestError,
  usePublishToShared,
  useRemoveSharedFile,
  type SharedFileInfo,
} from "@/core/shared";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import { WorkspaceFileDetail } from "./workspace-file-detail";
import { displayFileDay, workspaceFileHref } from "./workspace-files-list";

type ActionReceipt =
  | {
      kind: "published" | "replaced" | "already";
      file: SharedFileInfo;
      operationId: string;
      recordedAt: number;
    }
  | { kind: "undone" | "stopped"; publication: string };

export function WorkspacePersonalFileDetail({
  file,
  folder,
  close,
  onDeleted,
  onGlobalFailure,
  pluginQuery,
  selection,
  updateNotice,
}: {
  file: BrowserRow;
  selection: ReturnType<typeof usePersonalFileSelection>;
  updateNotice: React.ReactNode;
  folder: string;
  close: () => void;
  onDeleted: (file: BrowserRow) => void;
  onGlobalFailure: (refusal: StorageRefusal) => void;
  pluginQuery: ReturnType<typeof useFrontendExtensions>;
}) {
  const { t, locale } = useI18n();
  const copy = workspaceFilesTranslations(locale);
  const { user } = useAuth();
  const client = useQueryClient();
  const protocol = useBrowserProtocol();
  const select = protocol.supports("personal", "select");
  const factsFailed = select && selection.isError;
  const shared = selection.isSuccess ? selection.data.shared : undefined;
  const canDelete = usePersonalFileRemoval();
  const deletion = useDeleteMyFile();
  const openedRevision = useRef<string | null>(null);
  const [deleteQuestion, setDeleteQuestion] = useState<"ask" | "failed" | null>(
    null,
  );
  const [fileChanged, setFileChanged] = useState(false);
  const [reopening, setReopening] = useState(false);
  const [previewVersion, setPreviewVersion] = useState<string>();
  const cancelDelete = useRef<HTMLButtonElement>(null);
  const reopenFile = useRef<HTMLButtonElement>(null);
  const publish = usePublishToShared();
  const remove = useRemoveSharedFile();
  const storageCopy = useStorageCopy("shared");
  const capture = useSpaceActionSignal(file.path);
  const busy = useRef(false);
  const [removing, setRemoving] = useState(false);
  const [shareFailure, setShareFailure] = useState<{
    text: string;
    retry: boolean;
  } | null>(null);
  const failureTarget = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (shareFailure) failureTarget.current?.focus();
  }, [shareFailure]);
  const [stopFailed, setStopFailed] = useState(false);
  const [lastReceipt, setReceipt] = useState<ActionReceipt | null>(null);
  const removalIntent = useRef<{
    publication: string;
    operation: string;
  } | null>(null);
  const more = useRef<HTMLButtonElement>(null);
  const undo = useRef<HTMLButtonElement>(null);
  const sharedFileLink = useRef<HTMLAnchorElement>(null);
  const focusOnClose = useRef<"undo" | "copy" | "reopen" | null>(null);
  const focusAfterInlineShare = useRef(false);
  const receipt =
    (lastReceipt?.kind === "published" || lastReceipt?.kind === "replaced") &&
    !!lastReceipt.file.publication_id &&
    selection.isSuccess &&
    selection.dataUpdatedAt > lastReceipt.recordedAt &&
    (!shared?.current ||
      shared.publication_id !== lastReceipt.file.publication_id)
      ? null
      : lastReceipt;
  const publishedBy =
    receipt?.kind === "already" ? receipt.file.published_by_id : null;
  const publisherName = usePersonName(publishedBy ?? "", "sentence");
  const canShare =
    !!user &&
    hasCeiling(user.permissions, "threads:write") &&
    isFileFilingReady(pluginQuery);
  const canStop =
    !!shared?.can_remove &&
    !!user &&
    hasCeiling(user.permissions, "threads:delete") &&
    protocol.supports("shared", "remove") &&
    (protocol.ordinary || (remove.enabled && !!shared.revision));
  const canUndo =
    receipt?.kind === "published" &&
    remove.enabled &&
    !!receipt.file.can_remove &&
    !!receipt.file.revision &&
    !!receipt.file.publication_id;
  const working = publish.isPending || removing || deletion.isPending;

  useLayoutEffect(() => {
    if (!openedRevision.current && selection.isSuccess)
      openedRevision.current = selection.data.revision;
  }, [selection.data, selection.isSuccess]);

  useLayoutEffect(() => {
    if (deleteQuestion === "ask")
      cancelDelete.current?.focus({ preventScroll: true });
  }, [deleteQuestion]);

  useLayoutEffect(() => {
    if (!focusAfterInlineShare.current) return;
    focusAfterInlineShare.current = false;
    sharedFileLink.current?.focus({ preventScroll: true });
  }, [receipt]);

  function refreshPersonal() {
    void client.invalidateQueries({ queryKey: MY_FILES_QUERY_KEY });
  }

  async function share(afterClose?: () => void) {
    if (busy.current || !canShare) return;
    const signal = capture();
    busy.current = true;
    setShareFailure(null);
    setStopFailed(false);
    const virtual = `${MY_FILES_VIRTUAL_PREFIX}/${file.path}`;
    try {
      const result = await publish.mutateAsync({
        path: virtual,
        folder: installedFileCollection(pluginQuery.data ?? [], {
          filepath: virtual,
          destination: "shared",
          presented: [],
        }),
      });
      if (signal.aborted) return;
      const kind = result.alreadyShared
        ? "already"
        : result.file.replaced_publication_id
          ? "replaced"
          : "published";
      setReceipt({
        kind,
        file: result.file,
        operationId: crypto.randomUUID().replaceAll("-", ""),
        recordedAt: Date.now(),
      });
      refreshPersonal();
      if (afterClose) {
        focusOnClose.current = kind === "published" ? "undo" : "copy";
        afterClose();
      } else {
        focusAfterInlineShare.current = true;
      }
    } catch (failure) {
      if (signal.aborted) return;
      const full = readStorageRefusal(failure)?.code === "files-full";
      setShareFailure({
        text: full
          ? storageCopy.message(failure, copy.shareFailed)
          : copy.shareFailed,
        retry: !full,
      });
    } finally {
      busy.current = false;
    }
  }

  async function stop(target: PersonalFileShare, afterClose?: () => void) {
    if (busy.current || !canStop) return;
    const signal = capture();
    busy.current = true;
    setRemoving(true);
    setStopFailed(false);
    let intent = removalIntent.current;
    if (intent?.publication !== target.publication_id) {
      intent = {
        publication: target.publication_id,
        operation: crypto.randomUUID().replaceAll("-", ""),
      };
      removalIntent.current = intent;
    }
    try {
      if (protocol.ordinary) {
        await removeSharedFile(target.path, target.publication_id, signal);
        void client.invalidateQueries({ queryKey: SHARED_FILES_QUERY_KEY });
        void client.invalidateQueries({ queryKey: ["file-browser"] });
      } else {
        await remove.mutateAsync({
          selection: {
            ...target,
            can_remove: true,
            name: target.path.split("/").at(-1)!,
            revision: target.revision!,
          },
          operationId: intent.operation,
        });
      }
      if (signal.aborted) return;
      removalIntent.current = null;
      setReceipt({ kind: "stopped", publication: target.publication_id });
      refreshPersonal();
    } catch (failure) {
      if (signal.aborted) return;
      setStopFailed(true);
      if (
        failure instanceof SharedRequestError &&
        [404, 409, 412].includes(failure.status)
      )
        refreshPersonal();
    } finally {
      busy.current = false;
      if (!signal.aborted) {
        setRemoving(false);
        if (afterClose) afterClose();
        else more.current?.focus({ preventScroll: true });
      }
    }
  }

  async function undoShare() {
    if (busy.current || !canUndo || receipt?.kind !== "published") return;
    const published = receipt.file;
    const signal = capture();
    busy.current = true;
    setRemoving(true);
    setStopFailed(false);
    try {
      await remove.mutateAsync({
        selection: {
          path: published.path,
          name: published.name,
          can_remove: true,
          revision: published.revision!,
          publication_id: published.publication_id!,
        },
        operationId: receipt.operationId,
      });
      if (!signal.aborted) {
        setReceipt({ kind: "undone", publication: published.publication_id! });
        refreshPersonal();
        more.current?.focus({ preventScroll: true });
      }
    } catch {
      if (!signal.aborted) setStopFailed(true);
    } finally {
      busy.current = false;
      if (!signal.aborted) setRemoving(false);
    }
  }

  async function confirmDelete(afterClose: () => void) {
    const revision = openedRevision.current;
    if (busy.current || !canDelete || !revision || fileChanged) return;
    const signal = capture();
    busy.current = true;
    try {
      await deletion.mutateAsync({ path: file.path, revision, signal });
      if (!signal.aborted) onDeleted(file);
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof MyFilesRequestError && error.fileChanged) {
        setFileChanged(true);
        focusOnClose.current = "reopen";
        afterClose();
      } else {
        setDeleteQuestion("failed");
      }
    } finally {
      busy.current = false;
    }
  }

  async function reopen() {
    if (busy.current) return;
    const signal = capture();
    busy.current = true;
    setReopening(true);
    try {
      const result = await selection.refetch();
      if (signal.aborted || !result.isSuccess || !result.data.revision) return;
      openedRevision.current = result.data.revision;
      setPreviewVersion(crypto.randomUUID());
      setFileChanged(false);
      refreshPersonal();
    } finally {
      busy.current = false;
      if (!signal.aborted) setReopening(false);
    }
  }

  function openCopy(path: string) {
    return (
      <Button variant="outline" asChild>
        <Link
          ref={sharedFileLink}
          href={workspaceFileHref("shared", parentFolder(path), path)}
          scroll={false}
        >
          {copy.openCompanyCopy}
        </Link>
      </Button>
    );
  }

  function shareProblem(retry: () => void, inMenu = false) {
    if (!shareFailure) return null;
    return (
      <div
        ref={inMenu ? failureTarget : undefined}
        tabIndex={-1}
        className="bg-bad-bg text-bad flex min-w-0 flex-wrap items-start gap-2 rounded-lg p-3 text-sm"
        role="alert"
      >
        <TriangleAlertIcon className="mt-0.5 size-4 shrink-0" aria-hidden />
        <p className="min-w-0 wrap-anywhere">{shareFailure.text}</p>
        {shareFailure.retry && (
          <Button variant="outline" disabled={working} onClick={retry}>
            {copy.tryAgain}
          </Button>
        )}
      </div>
    );
  }

  const day = shared
    ? displayFileDay(new Date(shared.published_at), locale, copy)
    : "";
  const originalDay =
    shared && (day === copy.today || day === copy.yesterday)
      ? new Intl.DateTimeFormat(locale, {
          month: "short",
          day: "numeric",
        }).format(new Date(shared.published_at))
      : day;
  const lastRemoval =
    (receipt?.kind === "stopped" || receipt?.kind === "undone") &&
    (!shared || shared.publication_id === receipt.publication);
  const recordedShare = lastRemoval ? undefined : shared;
  let notice: React.ReactNode = null;
  if (receipt?.kind === "published") {
    notice = (
      <StatusBlock
        kind="kept"
        role="status"
        title={t.returnedFile.shared}
        action={
          canUndo && (
            <Button
              ref={undo}
              variant="outline"
              disabled={working}
              onClick={() => void undoShare()}
            >
              {t.shared.undo}
            </Button>
          )
        }
      >
        <p>{t.returnedFile.sharedDetail}</p>
      </StatusBlock>
    );
  } else if (receipt?.kind === "replaced") {
    notice = (
      <StatusBlock
        kind="shared"
        role="status"
        title={copy.sharedSinceToday}
        action={openCopy(receipt.file.path)}
      >
        <p>{t.returnedFile.sharedDetail}</p>
      </StatusBlock>
    );
  } else if (receipt?.kind === "already") {
    const already =
      publishedBy === user?.id && publishedBy
        ? copy.alreadySharedHere
        : publisherName
          ? copy.alreadySharedBy(publisherName)
          : copy.alreadySharedUnknown;
    notice = (
      <StatusBlock
        kind="shared"
        role="status"
        title={already}
        action={openCopy(receipt.file.path)}
      />
    );
  } else if (lastRemoval) {
    notice =
      receipt.kind === "undone" ? (
        <p role="status" className="bg-ok-bg text-ok rounded-xl p-3 text-sm">
          {copy.undone}
        </p>
      ) : (
        <p
          role="status"
          className="text-ok flex min-w-0 items-start gap-2 text-sm"
        >
          <CircleCheckIcon aria-hidden className="mt-0.5 size-4 shrink-0" />
          <span className="min-w-0 wrap-anywhere">{copy.stoppedSharing}</span>
        </p>
      );
  } else if (recordedShare?.current) {
    notice = (
      <StatusBlock
        kind="shared"
        role="status"
        title={
          day === copy.today ? copy.sharedSinceToday : copy.sharedSince(day)
        }
        action={openCopy(recordedShare.path)}
      >
        <p>{t.returnedFile.sharedDetail}</p>
      </StatusBlock>
    );
  } else if (recordedShare) {
    notice = (
      <StatusBlock
        kind="incomplete"
        className="text-foreground [&>div:first-child>svg]:text-warn"
        role="status"
        inlineTitle
        title={copy.earlierShare}
        action={
          <div className="flex flex-wrap gap-2">
            {canShare && (
              <Button
                variant="outline"
                disabled={working}
                onClick={() => void share()}
              >
                {copy.reshare}
              </Button>
            )}
            <Button
              variant="outline"
              disabled={!canStop || working}
              onClick={() => void stop(recordedShare)}
            >
              {copy.stopSharing}
            </Button>
            {!canStop && <p className="w-full">{copy.stopShareUnavailable}</p>}
          </div>
        }
      >
        {copy.changedAfterShare(originalDay)}
      </StatusBlock>
    );
  }

  function actions(afterClose: () => void) {
    return (
      <div className="space-y-2">
        {!recordedShare?.current && canShare && (
          <Button
            variant="outline"
            className="h-auto w-full justify-start py-2 text-left whitespace-normal"
            disabled={working || !!shareFailure}
            onClick={() => void share(afterClose)}
          >
            <UsersIcon aria-hidden />
            <span className="min-w-0 wrap-anywhere">
              {recordedShare ? copy.reshare : t.shared.shareWithEveryone}
              <span className="text-muted-foreground mt-1 block text-sm font-normal">
                {recordedShare
                  ? copy.reshareDetail(originalDay)
                  : copy.shareDetail}
              </span>
            </span>
          </Button>
        )}
        {recordedShare && (
          <Button
            variant="outline"
            className="h-auto w-full justify-start py-2 text-left whitespace-normal"
            disabled={working || !canStop}
            onClick={() => void stop(recordedShare, afterClose)}
          >
            <UsersIcon aria-hidden />
            <span className="min-w-0 wrap-anywhere">
              {recordedShare.current
                ? t.returnedFile.stopSharing
                : copy.stopSharing}
              {(!canStop || recordedShare.current) && (
                <span className="text-muted-foreground mt-1 block text-sm font-normal">
                  {canStop ? copy.shareDay(day) : copy.stopShareUnavailable}
                </span>
              )}
            </span>
          </Button>
        )}
        {shareProblem(() => void share(afterClose), true)}
        {canDelete && !fileChanged && (
          <div className="mt-3 border-t pt-3">
            <Button
              type="button"
              variant="ghost"
              className="text-bad w-full justify-start"
              disabled={working || !selection.data?.revision}
              onClick={() => setDeleteQuestion("ask")}
            >
              <Trash2Icon aria-hidden />
              {t.files.deleteAction}
            </Button>
          </div>
        )}
      </div>
    );
  }

  const confirmation = deleteQuestion
    ? {
        title: t.files.deleteTitle,
        description: file.name,
        emphasizedDescription: true,
        body: (closeQuestion: () => void) => (
          <>
            <div className="space-y-3 text-[15px] leading-6 wrap-anywhere">
              <p>{t.files.deleteConfirm}</p>
              {(!!recordedShare ||
                receipt?.kind === "published" ||
                receipt?.kind === "replaced") && (
                <p>{t.files.deleteSharedCopyStays}</p>
              )}
              {deleteQuestion === "failed" && (
                <p className="text-bad" role="alert">
                  {t.files.deleteFailed}
                </p>
              )}
            </div>
            <DialogFooter className="-mx-[var(--dialog-padding)] border-t px-[var(--dialog-padding)] max-md:flex-nowrap max-md:*:flex-1">
              <Button
                ref={cancelDelete}
                variant="outline"
                disabled={working}
                onClick={closeQuestion}
              >
                {t.common.cancel}
              </Button>
              <Button
                variant="outline"
                className="border-bad text-bad hover:text-bad"
                aria-disabled={working || !canDelete}
                onClick={() => void confirmDelete(closeQuestion)}
              >
                {deletion.isPending ? t.files.deleting : t.files.delete}
              </Button>
            </DialogFooter>
          </>
        ),
      }
    : undefined;

  return (
    <WorkspaceFileDetail
      file={file}
      place="personal"
      onClose={close}
      previewHref={workspaceFileHref("personal", folder, file.path)}
      onGlobalFailure={onGlobalFailure}
      previewVersion={previewVersion}
      priorityNotice={
        factsFailed ? (
          <StatusBlock
            role="alert"
            kind="failed"
            title={copy.factsFailed}
            action={
              <Button
                variant="outline"
                onClick={() =>
                  void (fileChanged ? reopen() : selection.refetch())
                }
              >
                {copy.tryAgain}
              </Button>
            }
          />
        ) : (
          fileChanged && (
            <StatusBlock
              kind="incomplete"
              className="text-foreground [&>div:first-child>svg]:text-warn"
              role="alert"
              title={
                <span className="font-normal">{t.files.deleteChanged}</span>
              }
              action={
                <Button
                  ref={reopenFile}
                  variant="outline"
                  aria-disabled={reopening}
                  onClick={() => void reopen()}
                >
                  {t.files.openAgain}
                </Button>
              }
            />
          )
        )
      }
      audience={
        recordedShare ||
        receipt?.kind === "already" ||
        receipt?.kind === "published" ||
        receipt?.kind === "replaced" ||
        (select && !selection.isSuccess && !receipt)
          ? null
          : undefined
      }
      notice={
        <>
          {updateNotice}
          {notice}
          {stopFailed && (
            <StatusBlock
              kind="failed"
              role="alert"
              title={copy.stopShareFailed}
            />
          )}
          {recordedShare &&
            !recordedShare.current &&
            shareProblem(() => void share())}
        </>
      }
      moreButton={more}
      confirmation={confirmation}
      onActionsDismiss={() => {
        setDeleteQuestion(null);
        setShareFailure(null);
      }}
      onActionsCloseAutoFocus={(event) => {
        const target =
          focusOnClose.current === "undo"
            ? undo.current
            : focusOnClose.current === "copy"
              ? sharedFileLink.current
              : focusOnClose.current === "reopen"
                ? reopenFile.current
                : null;
        focusOnClose.current = null;
        if (target) {
          event.preventDefault();
          target.focus({ preventScroll: true });
        }
      }}
      actions={
        !factsFailed && (canShare || recordedShare || canDelete)
          ? actions
          : undefined
      }
      working={working}
    />
  );
}

"use client";

import {
  CheckIcon,
  ChevronLeftIcon,
  DownloadIcon,
  EllipsisIcon,
  ListIcon,
  TriangleAlertIcon,
  UsersIcon,
  XIcon,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MouseEvent,
} from "react";

import { Artifact, ArtifactHeader } from "@/components/ai-elements/artifact";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { takeWorkspaceDialogDepth } from "@/components/ui/dialog-history";
import { useThread } from "@/components/workspace/messages/context";
import {
  isArtifactViewPath,
  recordedPresentedPaths,
  viewCollection,
  type ArtifactViewExport,
} from "@/core/artifact-views/contract";
import {
  earlierDraftCopy,
  reportKindLine,
} from "@/core/artifact-views/report-draft-labels";
import {
  indexReportDrafts,
  type ReportDraftPosition,
} from "@/core/artifact-views/report-drafts";
import {
  reportKinds,
  reportTurns,
  useReportDocument,
  useReportDocuments,
  type ReturnedReport,
  useReportExportFiles,
  type ReportDocument,
} from "@/core/artifact-views/report-presentation";
import { sharedEarlierDraft } from "@/core/artifact-views/report-sharing";
import type { ConversationPublication } from "@/core/artifacts/conversation-sharing";
import { useArtifactFileReceipts } from "@/core/artifacts/file-receipts";
import { useAuth } from "@/core/auth/AuthProvider";
import { useStorage } from "@/core/features";
import { parentFolder } from "@/core/file-areas/browser";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useKeepInMyFiles } from "@/core/files/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { getMessageGroups } from "@/core/messages/utils";
import {
  useConversationShareRemoval,
  useShareWithEveryone,
} from "@/core/shared";
import { isStaticWebsiteOnly } from "@/core/static-mode";
import { cn } from "@/lib/utils";

import { ArtifactFileList } from "./artifact-file-list";
import { ArtifactView } from "./artifact-view";
import { useArtifacts } from "./context";
import {
  reportFileKind,
  ReportDownloadRows,
  useReportDownload,
} from "./report-download";
import {
  EarlierDraftBanner,
  ReportDraftWarning,
} from "./report-draft-callouts";

type ReportProps = {
  filepath: string;
  threadId: string;
  overlay?: boolean;
  className?: string;
};
type Panel = "download" | "save" | "share" | "more" | "sections";
type SaveResult = {
  requested: ArtifactViewExport[];
  saved: ArtifactViewExport[];
  failed: ArtifactViewExport[];
  folder?: string;
};

export function ReportFileDetail({
  filepath,
  threadId,
  overlay,
  className,
}: ReportProps) {
  const { t } = useI18n();
  const { thread, isMock } = useThread();
  const { open, setOpen, select } = useArtifacts();
  const document = useReportDocument(threadId, filepath, isMock);
  const turns = reportTurns(getMessageGroups(thread.messages)).turns;
  const { documents } = useReportDocuments(
    threadId,
    document.data?.view.revision && !document.data.view.outcome
      ? turns.flatMap(({ files }) => files)
      : [],
    isMock,
  );
  const draftGroup = indexReportDrafts(documents).get(filepath);
  const close = useCallback(() => setOpen(false), [setOpen]);

  useEffect(() => {
    if (!open || overlay) return;
    const onKey = (event: KeyboardEvent) => {
      if (
        event.key !== "Escape" ||
        event.defaultPrevented ||
        window.document.querySelector('[role="dialog"][data-state="open"]')
      )
        return;
      event.preventDefault();
      close();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, overlay, close]);

  if (document.data)
    return (
      <ReportPane
        key={JSON.stringify([threadId, filepath, document.data.sha256])}
        report={document.data}
        draftGroup={draftGroup}
        select={select}
        filepath={filepath}
        threadId={threadId}
        className={className}
        overlay={overlay}
        close={close}
      />
    );

  const turn = !document.isPending
    ? turns.find(({ files }) => files.includes(filepath))
    : undefined;
  const otherFiles =
    turn?.files.filter((path) => !isArtifactViewPath(path)) ?? [];
  return (
    <Artifact
      className={cn("rounded-none border-0 shadow-none", className)}
      data-testid="returned-file-view"
    >
      <ReportHeader title={t.report.kind} close={close} overlay={overlay} />
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
        <p role="status" className="text-muted-foreground text-sm">
          {document.isPending ? t.report.loading : t.report.unreadable}
        </p>
        {otherFiles.length > 0 && (
          <ArtifactFileList
            archiveDownloadsEnabled={false}
            files={otherFiles}
            threadId={threadId}
          />
        )}
      </div>
    </Artifact>
  );
}

function ReportHeader({
  title,
  kind,
  overlay,
  close,
}: {
  title: string;
  kind?: string;
  overlay?: boolean;
  close: () => void;
}) {
  const { t } = useI18n();
  return (
    <ArtifactHeader className="bg-background min-h-14 shrink-0 justify-start gap-2 px-2 py-1">
      <Button
        size="icon"
        variant="ghost"
        onClick={close}
        aria-label={overlay ? t.returnedFile.back : t.common.close}
      >
        {overlay ? <ChevronLeftIcon /> : <XIcon />}
      </Button>
      <div className="min-w-0 wrap-anywhere">
        <h2 className="font-semibold">{title}</h2>
        {kind && <p className="text-muted-foreground text-xs">{kind}</p>}
      </div>
    </ArtifactHeader>
  );
}

function ReportPane({
  report,
  filepath,
  threadId,
  overlay,
  className,
  close,
  draftGroup,
  select,
}: ReportProps & {
  report: ReportDocument;
  close: () => void;
  draftGroup?: ReportDraftPosition<ReturnedReport>;
  select: (path: string) => void;
}) {
  const router = useRouter();
  const { t, locale } = useI18n();
  const { user } = useAuth();
  const { thread, isMock } = useThread();
  const lifetime = useFileActionLifetime();
  const present = recordedPresentedPaths(thread.messages);
  const live = useReportExportFiles({
    report,
    filepath,
    threadId,
    presented: present,
    isMock,
    runSettled: !thread.isLoading,
  });
  const { collection } = viewCollection(report.view);
  const kind = reportKindLine(
    report.view,
    reportKinds(live.settled ? live.files : live.eligible, t),
    t,
  );
  const number = report.view.revision?.number;
  const newer = draftGroup?.laterCopy ?? draftGroup?.current;
  const newerNumber = newer?.view.revision?.number;
  const earlier =
    number && newer && newerNumber && newer.filepath !== filepath
      ? earlierDraftCopy(number, newerNumber, report.view.title, t)
      : undefined;
  const receipts = useArtifactFileReceipts(threadId);
  const earlierShared =
    !earlier && draftGroup
      ? sharedEarlierDraft(draftGroup.earlier, live.eligible, present, receipts)
      : undefined;
  const keep = useKeepInMyFiles(threadId);
  const share = useShareWithEveryone(threadId, "inline");
  const remove = useConversationShareRemoval();
  const storage = useStorage();
  const storageReady =
    storage.state === "off" ||
    (storage.state !== "unavailable" && storage.own === "ready");
  const mutable = !isMock && !isStaticWebsiteOnly();
  const [panel, setPanel] = useState<Panel | null>(null);
  const [choice, setChoice] = useState<Set<string>>(new Set());
  const [emptySelection, setEmptySelection] = useState(false);
  const [pending, setPending] = useState(false);
  const [saved, setSaved] = useState<SaveResult | null>(null);
  const [sharedNotice, setSharedNotice] = useState<ConversationPublication[]>(
    [],
  );
  const operation = useRef(false);
  const undoIds = useRef(new Map<string, string>());
  const opener = useRef<HTMLButtonElement>(null);
  const reading = useRef<HTMLElement>(null);
  const nextSection = useRef<number | "top" | null>(null);
  const download = useReportDownload(threadId, isMock);
  const sharedFiles = live.eligible.filter(
    ({ path }) => receipts[path]?.published,
  );
  const removable = (files: readonly ArtifactViewExport[]) =>
    files.filter(({ path }) => remove.canRemove(receipts[path]?.publication));
  const reversible = removable(sharedFiles);
  const earlierReversible = removable(earlierShared?.files ?? []);
  const names = (files: readonly ArtifactViewExport[]) =>
    new Intl.ListFormat(locale).format(files.map(({ label }) => label));
  const fullySaved =
    live.files.length > 0 &&
    live.files.every(({ path }) => receipts[path]?.kept);
  const canStop = reversible.length > 0;
  const inlineReversible = sharedNotice.filter(
    (publication) =>
      publication.revision &&
      remove.canRemove(publication) &&
      reversible.some(
        ({ path }) =>
          receipts[path]?.publication?.publication_id ===
          publication.publication_id,
      ),
  );
  const canUndo = remove.canUndoInline && inlineReversible.length > 0;
  const initialTargets = (mode: Panel) =>
    live.files.filter(({ path }) => mode !== "save" || !receipts[path]?.kept);

  function open(mode: Panel, event: MouseEvent<HTMLButtonElement>) {
    opener.current = event.currentTarget;
    setEmptySelection(false);
    setChoice(new Set(initialTargets(mode).map(({ path }) => path)));
    setPanel(mode);
  }

  async function saveFiles(files: ArtifactViewExport[], previous?: SaveResult) {
    if (operation.current || !storageReady) return;
    operation.current = true;
    setPending(true);
    const complete: ArtifactViewExport[] = [...(previous?.saved ?? [])];
    const failed: ArtifactViewExport[] = [];
    let folder = previous?.folder;
    try {
      for (const file of files) {
        if (!lifetime.active) return;
        try {
          const result = await keep.mutateAsync({
            path: file.path,
            folder: collection,
          });
          folder ??= parentFolder(result.path);
          complete.push(file);
        } catch {
          failed.push(file);
        }
      }
      if (lifetime.active) {
        const requested = previous?.requested ?? files;
        setSaved({
          requested,
          saved: requested.filter((file) => complete.includes(file)),
          failed,
          folder,
        });
        setPanel(null);
      }
    } finally {
      operation.current = false;
      if (lifetime.active) setPending(false);
    }
  }

  async function shareFiles(files: ArtifactViewExport[]) {
    if (operation.current || !share.available) return;
    operation.current = true;
    setPending(true);
    try {
      const published = await share.share(
        files.map(({ path }) => path),
        collection,
      );
      if (lifetime.active && published.length) {
        setSharedNotice(published);
        setPanel(null);
      }
    } finally {
      operation.current = false;
      if (lifetime.active) setPending(false);
    }
  }

  function publicationsOf(files: readonly ArtifactViewExport[]) {
    return files.flatMap(({ path }) => {
      const publication = receipts[path]?.publication;
      return publication ? [publication] : [];
    });
  }

  async function undoSharing(files = publicationsOf(reversible)) {
    if (!files.length || operation.current) return;
    operation.current = true;
    setPending(true);
    try {
      const publications = new Set<string>();
      for (const publication of files) {
        if (!lifetime.active) break;
        const publicationId = publication.publication_id!;
        if (publications.has(publicationId)) continue;
        publications.add(publicationId);
        const selection = `${publicationId}:${publication.revision ?? ""}`;
        let operationId = undoIds.current.get(selection);
        if (!operationId) {
          operationId = crypto.randomUUID().replaceAll("-", "");
          undoIds.current.set(selection, operationId);
        }
        await remove.mutateAsync(publication, operationId);
      }
    } finally {
      operation.current = false;
      if (lifetime.active) setPending(false);
    }
  }

  const chosen = initialTargets(panel ?? "more").filter(({ path }) =>
    choice.has(path),
  );
  const visibleShareNotice = sharedFiles.filter(({ path }) =>
    sharedNotice.some(
      (publication) =>
        publication.path === receipts[path]?.published &&
        publication.publication_id ===
          receipts[path]?.publication?.publication_id,
    ),
  );
  const headings = report.view.blocks.flatMap(({ heading }, index) =>
    heading ? [{ heading, index }] : [],
  );

  return (
    <Artifact
      className={cn("rounded-none border-0 shadow-none", className)}
      role="region"
      aria-label={t.report.pane(report.view.title)}
      data-testid="returned-file-view"
    >
      <ReportHeader
        title={report.view.title}
        kind={kind}
        overlay={overlay}
        close={close}
      />
      {(saved !== null || visibleShareNotice.length > 0) && (
        <div className="grid shrink-0 gap-2 px-4 pt-3">
          {saved && (
            <div
              className={cn(
                "flex items-start gap-2 rounded-lg p-3 text-sm",
                saved.failed.length ? "bg-warn-bg" : "bg-ok-bg",
              )}
            >
              {saved.failed.length ? (
                <TriangleAlertIcon
                  className="text-warn mt-0.5 size-4 shrink-0"
                  aria-hidden="true"
                />
              ) : (
                <CheckIcon
                  className="text-ok mt-0.5 size-4 shrink-0"
                  aria-hidden="true"
                />
              )}
              <div className="min-w-0 wrap-anywhere">
                <p role="status">
                  {saved.failed.length
                    ? t.report.partiallySaved(
                        saved.saved.length,
                        saved.requested.length,
                        names(saved.failed),
                      )
                    : t.report.saved(names(saved.saved), saved.folder)}
                </p>
                <div className="mt-2 flex flex-wrap gap-2">
                  {saved.failed.length > 0 && (
                    <Button
                      variant="outline"
                      disabled={pending}
                      onClick={() => void saveFiles(saved.failed, saved)}
                    >
                      {t.report.tryAgain}
                    </Button>
                  )}
                  {saved.saved.length > 0 && (
                    <Button variant="outline" asChild>
                      <Link
                        href="/workspace/files"
                        onNavigate={(event) => {
                          if (takeWorkspaceDialogDepth()) {
                            event.preventDefault();
                            router.replace("/workspace/files");
                          }
                          close();
                        }}
                      >
                        {t.files.openMyFiles}
                      </Link>
                    </Button>
                  )}
                </div>
              </div>
            </div>
          )}
          {visibleShareNotice.length > 0 && (
            <div className="bg-ok-bg flex items-start gap-2 rounded-lg p-3 text-sm">
              <CheckIcon
                className="text-ok mt-0.5 size-4 shrink-0"
                aria-hidden="true"
              />
              <div className="min-w-0 wrap-anywhere">
                <p role="status">
                  {t.report.sharedNotice(names(visibleShareNotice))}
                </p>
                {canUndo && (
                  <Button
                    variant="outline"
                    className="mt-2"
                    disabled={pending}
                    onClick={() => {
                      void undoSharing(inlineReversible).catch(() => undefined);
                    }}
                  >
                    {t.shared.undo}
                  </Button>
                )}
              </div>
            </div>
          )}
        </div>
      )}
      <div className="min-h-0 flex-1">
        <ArtifactView
          readingRef={reading}
          beforeContents={
            earlier && newer ? (
              <EarlierDraftBanner
                copy={earlier}
                onOpen={() => select(newer.filepath)}
              />
            ) : earlierShared ? (
              <ReportDraftWarning
                intro={t.report.earlierSharedIntro(earlierShared.number)}
                detail={t.report.earlierSharedDetail}
              >
                <Button
                  variant="outline"
                  disabled={!share.available || !live.files.length}
                  onClick={(event) => open("share", event)}
                >
                  {t.report.shareThisDraft}
                </Button>
                <Button
                  variant="outline"
                  disabled={pending || !earlierReversible.length}
                  onClick={() =>
                    void undoSharing(publicationsOf(earlierReversible)).catch(
                      () => undefined,
                    )
                  }
                >
                  {t.report.stopSharingDraft(earlierShared.number)}
                </Button>
              </ReportDraftWarning>
            ) : undefined
          }
          showFileControls={false}
          view={report.view}
          filepath={filepath}
          threadId={threadId}
          contentHash={report.sha256}
          viewerId={user?.id}
          artifacts={present}
          presentedKnown={!thread.isThreadLoading}
          runSettled={!thread.isLoading}
          isMock={isMock}
        />
      </div>
      <div
        role="group"
        aria-label={t.report.fileActions}
        className="border-border flex shrink-0 items-stretch gap-1 border-t p-2 pb-[max(0.5rem,env(safe-area-inset-bottom))] sm:gap-2"
        data-testid="returned-file-actions"
      >
        {live.eligible.length > 0 && (
          <Button
            variant="outline"
            className="min-w-0 grow px-2"
            onClick={async (event) => {
              if (
                !earlier &&
                live.eligible.length === 1 &&
                !live.checking &&
                live.files.length === 1
              ) {
                opener.current = event.currentTarget;
                if (!(await download.download(live.files)))
                  setPanel("download");
              } else {
                open("download", event);
              }
            }}
          >
            <DownloadIcon className="max-[359px]:hidden" aria-hidden="true" />
            {t.common.download}
          </Button>
        )}
        {live.eligible.length > 0 && mutable && (
          <Button
            variant="outline"
            className="min-w-0 grow px-2"
            disabled={
              fullySaved || !storageReady || pending || live.files.length === 0
            }
            onClick={(event) => {
              if (
                !earlier &&
                live.eligible.length === 1 &&
                live.files.length === 1
              )
                void saveFiles(live.files);
              else open("save", event);
            }}
          >
            {fullySaved ? t.returnedFile.saved : t.files.saveToMyFiles}
          </Button>
        )}
        <Button
          variant="outline"
          className="min-w-11 px-2"
          onClick={(event) => open("more", event)}
        >
          <EllipsisIcon className="max-[479px]:hidden" aria-hidden="true" />
          {t.common.more}
        </Button>
      </div>
      <Dialog
        open={panel !== null}
        onOpenChange={(open) => {
          if (!open && !pending) setPanel(null);
        }}
      >
        <DialogContent
          className="gap-2"
          returnFocus={opener}
          aria-describedby={undefined}
          onCloseAutoFocus={(event) => {
            if (nextSection.current === null) return;
            const target = reading.current?.querySelector<HTMLElement>(
              `[data-view-section="${nextSection.current}"]`,
            );
            nextSection.current = null;
            if (!target || !reading.current) return;
            event.preventDefault();
            const viewport = reading.current;
            viewport.style.setProperty("--view-scroll-tail", "0px");
            const top =
              viewport.scrollTop +
              target.getBoundingClientRect().top -
              viewport.getBoundingClientRect().top;
            const gap = Math.max(
              0,
              top + viewport.clientHeight - viewport.scrollHeight,
            );
            viewport.style.setProperty(
              "--view-scroll-tail",
              `${Math.ceil(gap)}px`,
            );
            viewport.scrollTop = top;
            target.focus({ preventScroll: true });
          }}
        >
          <DialogHeader>
            <DialogTitle className="wrap-anywhere">
              {panel === "download"
                ? t.common.download
                : panel === "save"
                  ? t.files.saveToMyFiles
                  : panel === "share"
                    ? t.shared.shareWithEveryone
                    : panel === "sections"
                      ? t.report.sections
                      : report.view.title}
            </DialogTitle>
          </DialogHeader>
          {earlier &&
            (panel === "download" || panel === "save" || panel === "share") && (
              <p
                className="bg-warn-bg flex items-start gap-2 rounded-lg p-2 text-sm"
                role="note"
              >
                <TriangleAlertIcon
                  aria-hidden="true"
                  className="text-warn mt-0.5 size-4 shrink-0"
                />
                {earlier.sheet}
              </p>
            )}
          {panel === "download" && (
            <ReportDownloadRows
              {...live}
              action={download}
              onClose={() => setPanel(null)}
            />
          )}
          {panel === "more" && (
            <>
              <Button
                variant="ghost"
                className="w-full justify-start"
                onClick={() => setPanel("sections")}
              >
                <ListIcon aria-hidden="true" />
                {t.report.sections}
              </Button>
              {live.eligible.length > 0 && mutable && (
                <Button
                  variant="ghost"
                  className="h-auto w-full justify-start p-2 text-left whitespace-normal"
                  disabled={
                    pending ||
                    (!canStop && (!share.available || !live.files.length))
                  }
                  onClick={() => {
                    if (canStop) {
                      setPanel(null);
                      void undoSharing().catch(() => undefined);
                    } else if (!earlier && live.eligible.length === 1) {
                      setPanel(null);
                      void shareFiles(live.files);
                    } else {
                      setChoice(new Set(live.files.map(({ path }) => path)));
                      setEmptySelection(false);
                      setPanel("share");
                    }
                  }}
                >
                  <UsersIcon aria-hidden="true" />
                  <span className="min-w-0 wrap-anywhere">
                    <span className="block">
                      {canStop
                        ? t.report.stopSharing
                        : live.eligible.length === 1
                          ? t.shared.shareWithEveryone
                          : t.report.shareChoose}
                    </span>
                    <span className="text-muted-foreground block text-xs">
                      {canStop
                        ? t.report.sharedDetail(reportKinds(sharedFiles, t))
                        : t.report.shareHint}
                    </span>
                  </span>
                </Button>
              )}
            </>
          )}
          {panel === "sections" && (
            <ul className="grid gap-1">
              {[
                { heading: t.report.top, index: "top" as const },
                ...headings,
              ].map(({ heading, index }) => (
                <li key={index}>
                  <Button
                    variant="ghost"
                    className="h-auto w-full justify-start p-2 text-left whitespace-normal"
                    onClick={() => {
                      nextSection.current = index;
                      setPanel(null);
                    }}
                  >
                    {heading}
                  </Button>
                </li>
              ))}
            </ul>
          )}
          {(panel === "save" || panel === "share") && (
            <>
              {panel === "share" && (
                <p className="text-sm">{t.report.shareConfirmation}</p>
              )}
              <fieldset className="min-w-0">
                <legend className="sr-only">{t.chatHeader.files}</legend>
                {live.files.map((file) => {
                  const already =
                    panel === "save" && Boolean(receipts[file.path]?.kept);
                  return (
                    <label
                      key={file.path}
                      className="flex min-h-11 min-w-0 cursor-pointer items-center gap-2 py-1 text-sm"
                    >
                      <input
                        type="checkbox"
                        className="control-target shrink-0"
                        disabled={already || pending}
                        checked={already || choice.has(file.path)}
                        onChange={(event) => {
                          const next = new Set(choice);
                          if (event.target.checked) next.add(file.path);
                          else next.delete(file.path);
                          setChoice(next);
                          setEmptySelection(false);
                        }}
                      />
                      <span className="min-w-0 wrap-anywhere">
                        <span className="block">{file.label}</span>
                        <span className="text-muted-foreground block text-xs">
                          {already
                            ? t.report.alreadySaved
                            : reportFileKind(file.path, t)}
                        </span>
                      </span>
                    </label>
                  );
                })}
              </fieldset>
              {emptySelection && (
                <p role="alert" className="text-bad text-sm">
                  {t.report.tickOne}
                </p>
              )}
              <p className="text-muted-foreground text-sm">
                {panel === "save"
                  ? t.report.saveHint(collection)
                  : t.report.shareFolder(collection)}
              </p>
              <DialogFooter>
                <Button
                  variant="outline"
                  disabled={pending}
                  onClick={() => setPanel(null)}
                >
                  {t.common.cancel}
                </Button>
                <Button
                  disabled={pending}
                  onClick={() => {
                    if (!chosen.length) {
                      setEmptySelection(true);
                    } else if (panel === "save") {
                      void saveFiles(chosen);
                    } else {
                      void shareFiles(chosen);
                    }
                  }}
                >
                  {panel === "save"
                    ? pending
                      ? t.report.saving
                      : t.report.saveCount(chosen.length)
                    : pending
                      ? t.report.sharing
                      : t.report.shareCount(chosen.length)}
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>
    </Artifact>
  );
}

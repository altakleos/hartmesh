"use client";

import { CheckIcon, DownloadIcon, FileChartColumnIcon } from "lucide-react";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useConversationFiles } from "@/components/workspace/chats/conversation-files";
import { useThread } from "@/components/workspace/messages/context";
import {
  isArtifactViewPath,
  recordedPresentedPaths,
} from "@/core/artifact-views/contract";
import {
  earlierDraftCopy,
  reportKindLine,
} from "@/core/artifact-views/report-draft-labels";
import type { indexReportDrafts } from "@/core/artifact-views/report-drafts";
import {
  reportExportCandidates,
  reportKinds,
  useReportExportFiles,
  type ReportDocument,
  type ReturnedReport,
} from "@/core/artifact-views/report-presentation";
import { sharedEarlierDraft } from "@/core/artifact-views/report-sharing";
import { useArtifactFileReceipts } from "@/core/artifacts/file-receipts";
import { useI18n } from "@/core/i18n/hooks";

import { ArtifactFileList } from "./artifact-file-list";
import { useArtifacts } from "./context";
import { ReportDownloadRows, useReportDownload } from "./report-download";
import { EarlierDraftRow, WithheldReport } from "./report-draft-callouts";

export function ReportReplyFiles({
  threadId,
  files,
  runtime,
  documents: allDocuments,
  pendingPaths,
  drafts,
}: {
  threadId: string;
  files: string[];
  runtime: string[];
  documents: ReturnedReport[];
  pendingPaths: ReadonlySet<string>;
  drafts: ReturnType<typeof indexReportDrafts<ReturnedReport>>;
}) {
  const { t } = useI18n();
  const { thread } = useThread();
  const conversation = useConversationFiles();
  const { openPreviewFrom } = useArtifacts();
  const documents = allDocuments.filter(({ filepath }) =>
    files.includes(filepath),
  );
  if (
    files.some((path) => pendingPaths.has(path)) ||
    (pendingPaths.size > 0 &&
      documents.some(({ view }) => view.revision && !view.outcome))
  ) {
    return (
      <Card role="status" className="min-h-[74px] gap-2 p-2">
        <span>{t.report.loading}</span>
        <div aria-hidden="true" className="grid animate-pulse gap-1.5">
          <span className="bg-muted h-2 w-2/3 rounded-full" />
          <span className="bg-muted h-2 w-2/5 rounded-full" />
        </div>
      </Card>
    );
  }
  const hidden = new Set(documents.length ? runtime : []);
  for (const { filepath, view } of documents) {
    for (const { path } of reportExportCandidates(filepath, view, files))
      hidden.add(path);
  }
  const ordinary = files.filter(
    (path) => !isArtifactViewPath(path) && !hidden.has(path),
  );
  const invalid = documents.length < files.filter(isArtifactViewPath).length;
  const presented = recordedPresentedPaths(thread.messages);
  return (
    <div className="flex min-w-0 flex-col gap-2">
      {invalid && (
        <p role="status" className="text-muted-foreground text-sm">
          {t.report.unreadable}
        </p>
      )}
      {!!documents.length && (
        <ul
          aria-label={t.report.fromReply}
          className="flex min-w-0 flex-col gap-2"
        >
          {documents.map(({ filepath, ...report }) => {
            const onOpen = (event: React.MouseEvent<HTMLButtonElement>) =>
              openPreviewFrom(filepath, event.currentTarget);
            if (report.view.outcome === "withheld") {
              const reason = report.view.blocks.flatMap((block) =>
                block.type === "notice" && block.tone === "negative"
                  ? [block.text]
                  : [],
              )[0];
              return (
                <WithheldReport
                  key={filepath}
                  filepath={filepath}
                  reason={reason}
                  disabled={conversation.locked}
                  onOpen={onOpen}
                />
              );
            }
            const group = drafts.get(filepath);
            const number = report.view.revision?.number;
            const newer = group?.laterCopy ?? group?.current;
            const newerNumber = newer?.view.revision?.number;
            if (number && newerNumber && group?.current.filepath !== filepath) {
              return (
                <EarlierDraftRow
                  key={filepath}
                  filepath={filepath}
                  copy={earlierDraftCopy(
                    number,
                    newerNumber,
                    report.view.title,
                    t,
                  )}
                  disabled={conversation.locked}
                  onOpen={onOpen}
                />
              );
            }
            return (
              <ReportCard
                key={filepath}
                report={report}
                threadId={threadId}
                filepath={filepath}
                presented={presented}
                earlier={group?.earlier}
              />
            );
          })}
        </ul>
      )}
      {!!ordinary.length && (
        <ArtifactFileList
          archiveDownloadsEnabled={false}
          files={ordinary}
          threadId={threadId}
        />
      )}
    </div>
  );
}

function ReportCard({
  report,
  threadId,
  filepath,
  presented,
  earlier,
}: {
  report: ReportDocument;
  threadId: string;
  filepath: string;
  presented: string[];
  earlier?: ReturnedReport[];
}) {
  const { t } = useI18n();
  const { thread, isMock } = useThread();
  const { openPreviewFrom } = useArtifacts();
  const conversation = useConversationFiles();
  const receipts = useArtifactFileReceipts(threadId);
  const live = useReportExportFiles({
    report,
    filepath,
    threadId,
    presented,
    isMock,
    runSettled: !thread.isLoading,
  });
  const displayFiles = live.settled ? live.files : live.eligible;
  const kinds = reportKinds(displayFiles, t);
  const saved = reportKinds(
    live.eligible.filter(({ path }) => receipts[path]?.kept),
    t,
  );
  const shared = reportKinds(
    live.eligible.filter(({ path }) => receipts[path]?.published),
    t,
  );
  const title = report.view.title;
  const number = report.view.revision?.number;
  const earlierShared = sharedEarlierDraft(
    earlier ?? [],
    live.eligible,
    presented,
    receipts,
  )?.number;
  const [downloadOpen, setDownloadOpen] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const download = useReportDownload(threadId, isMock);
  const multiple = live.eligible.length > 1;

  return (
    <li className="min-w-0">
      <Card className="min-h-[74px] gap-1 p-2">
        <div className="flex min-w-0 items-center gap-1">
          <Button
            type="button"
            variant="ghost"
            disabled={conversation.locked}
            className="h-auto min-h-12 min-w-0 flex-1 justify-start gap-2 px-2 text-left whitespace-normal"
            aria-label={
              number
                ? t.report.openDraftReport(title, number, kinds)
                : t.report.open(title, kinds)
            }
            data-slot="artifact-preview-trigger"
            data-artifact-path={filepath}
            onClick={(event) => openPreviewFrom(filepath, event.currentTarget)}
          >
            <span
              data-theme-part="tile"
              aria-hidden="true"
              className="bg-muted text-primary rounded-md p-2"
            >
              <FileChartColumnIcon className="size-4" />
            </span>
            <span className="min-w-0 wrap-anywhere">
              <span className="block font-medium">{title}</span>
              <span className="text-muted-foreground block text-xs font-normal">
                {reportKindLine(report.view, kinds, t)}
              </span>
            </span>
          </Button>
          {live.eligible.length > 0 && !conversation.locked && (
            <Button
              ref={opener}
              type="button"
              variant="ghost"
              size="icon"
              disabled={download.downloading}
              aria-label={
                multiple
                  ? t.report.chooseDownload(title)
                  : t.reply.downloadFile(title)
              }
              onClick={async () => {
                download.clearFailure();
                if (
                  multiple ||
                  live.checking ||
                  live.files.length !== 1 ||
                  !(await download.download(live.files))
                ) {
                  setDownloadOpen(true);
                }
              }}
            >
              <DownloadIcon aria-hidden="true" />
            </Button>
          )}
        </div>
      </Card>
      {(saved || shared || earlierShared) && (
        <div className="text-muted-foreground mt-1 grid gap-0.5 px-2 text-xs wrap-anywhere">
          {saved && (
            <span className="flex items-start gap-1.5">
              <CheckIcon
                className="text-ok mt-0.5 size-3 shrink-0"
                aria-hidden="true"
              />
              {t.report.savedKinds(saved)}
            </span>
          )}
          {shared && (
            <span className="flex items-start gap-1.5">
              <CheckIcon
                className="text-ok mt-0.5 size-3 shrink-0"
                aria-hidden="true"
              />
              {t.report.sharedKinds(shared)}
            </span>
          )}
          {earlierShared ? (
            <span>{t.report.earlierShared(earlierShared)}</span>
          ) : null}
        </div>
      )}
      <Dialog open={downloadOpen} onOpenChange={setDownloadOpen}>
        <DialogContent returnFocus={opener} aria-describedby={undefined}>
          <DialogHeader>
            <DialogTitle>{t.common.download}</DialogTitle>
          </DialogHeader>
          <ReportDownloadRows
            {...live}
            action={download}
            onClose={() => setDownloadOpen(false)}
          />
        </DialogContent>
      </Dialog>
    </li>
  );
}

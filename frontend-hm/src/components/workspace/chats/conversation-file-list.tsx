import { ChevronRight, Download, FileChartColumnIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { useThread } from "@/components/workspace/messages/context";
import {
  isArtifactViewPath,
  recordedPresentedPaths,
} from "@/core/artifact-views/contract";
import { reportKindLine } from "@/core/artifact-views/report-draft-labels";
import { indexReportDrafts } from "@/core/artifact-views/report-drafts";
import {
  reportExportCandidates,
  reportKinds,
  reportTurns,
  useReportDocuments,
  useReportExportFiles,
  type ReportDocument,
} from "@/core/artifact-views/report-presentation";
import { useArtifactFileReceipts } from "@/core/artifacts/file-receipts";
import { urlOfArtifact } from "@/core/artifacts/utils";
import { useI18n } from "@/core/i18n/hooks";
import { getMessageGroups } from "@/core/messages/utils";
import {
  getFileExtensionDisplayName,
  getFileIcon,
  getFileName,
} from "@/core/utils/files";
import { cn } from "@/lib/utils";

import { ConversationActionRow } from "./conversation-action-row";

export function ConversationFileList({
  files,
  threadId,
  preview,
}: {
  files: string[];
  threadId: string;
  preview: (file: string) => void;
}) {
  const { t } = useI18n();
  const { isMock, thread } = useThread();
  const receipts = useArtifactFileReceipts(threadId);
  const { turns } = reportTurns(getMessageGroups(thread.messages));
  const candidates = [
    ...new Set([...files, ...turns.flatMap((turn) => turn.files)]),
  ];
  const { pending, documents } = useReportDocuments(
    threadId,
    candidates,
    isMock,
  );
  const drafts = indexReportDrafts(documents);
  const earlier = documents.filter(({ filepath }) => {
    const group = drafts.get(filepath);
    return group !== undefined && group.current.filepath !== filepath;
  });
  const earlierPaths = new Set(earlier.map(({ filepath }) => filepath));
  const working = new Set(candidates.filter(isArtifactViewPath));
  const hidden = new Set<string>();
  for (const { filepath, view } of documents) {
    const turn = turns.find(({ files: turnFiles }) =>
      turnFiles.includes(filepath),
    );
    for (const runtime of turn?.runtime ?? []) working.add(runtime);
    for (const { path } of reportExportCandidates(filepath, view, candidates)) {
      hidden.add(path);
      working.delete(path);
    }
  }
  const ordinary = files.filter(
    (path) => !hidden.has(path) && !working.has(path),
  );
  if (pending)
    return (
      <p role="status" className="text-muted-foreground text-sm">
        {t.report.loading}
      </p>
    );
  if (!ordinary.length && !documents.length && !working.size)
    return (
      <p className="text-muted-foreground text-sm">{t.chatHeader.noFiles}</p>
    );

  return (
    <ul className="grid gap-2">
      {documents
        .filter(({ filepath }) => !earlierPaths.has(filepath))
        .map(({ filepath, ...report }) => (
          <ReportIndexRow
            key={filepath}
            report={report}
            filepath={filepath}
            threadId={threadId}
            preview={preview}
          />
        ))}
      {ordinary.map((file) => {
        const name = getFileName(file);
        return (
          <li
            data-theme-part="card"
            key={file}
            className="border-border flex items-stretch rounded-lg border"
          >
            <div className="min-w-0 flex-1">
              <ConversationActionRow
                icon={getFileIcon(file, "size-5")}
                detail={
                  receipts[file]?.published ? (
                    <span>
                      {getFileExtensionDisplayName(file)}
                      <span className="block">{t.reply.shared}</span>
                    </span>
                  ) : (
                    getFileExtensionDisplayName(file)
                  )
                }
                onClick={() => preview(file)}
              >
                <span className="font-medium">{name}</span>
                <ChevronRight
                  aria-hidden
                  className="text-muted-foreground ml-1 inline size-3"
                />
              </ConversationActionRow>
            </div>
            <Button
              variant="ghost"
              size="icon"
              className="h-auto self-stretch rounded-l-none border-l"
              asChild
            >
              <a
                href={urlOfArtifact({
                  filepath: file,
                  threadId,
                  download: true,
                  isMock,
                })}
                aria-label={t.chatHeader.downloadFile(name)}
                title={t.chatHeader.downloadFile(name)}
                download
              >
                <Download />
              </a>
            </Button>
          </li>
        );
      })}
      {earlier.length > 0 && (
        <li className="grid gap-2">
          <h3
            id="earlier-report-drafts"
            className="text-muted-foreground px-2 text-xs font-semibold"
          >
            {t.report.earlierDrafts}
          </h3>
          <ul className="grid gap-2" aria-labelledby="earlier-report-drafts">
            {earlier.map(({ filepath, ...report }) => {
              const number = report.view.revision!.number;
              const laterCopy = drafts.get(filepath)?.laterCopy;
              return (
                <ReportIndexRow
                  key={filepath}
                  report={report}
                  filepath={filepath}
                  threadId={threadId}
                  preview={preview}
                  earlierTitle={
                    laterCopy
                      ? t.report.earlierCopy(number)
                      : t.report.draft(number)
                  }
                />
              );
            })}
          </ul>
        </li>
      )}
      {!!working.size && (
        <li>
          <details>
            <summary className="hover:bg-muted min-h-11 cursor-pointer rounded-md p-2">
              <span className="font-medium">
                {t.report.workingFiles(working.size)}
              </span>
              <span className="text-muted-foreground block pl-4 text-xs">
                {t.report.workingHint}
              </span>
            </summary>
            <ul className="grid gap-1">
              {[...working].map((filepath) => {
                const name = getFileName(filepath);
                return (
                  <li key={filepath}>
                    <Button
                      asChild
                      variant="ghost"
                      className="h-auto w-full justify-start p-2 text-left whitespace-normal"
                    >
                      <a
                        href={urlOfArtifact({
                          filepath,
                          threadId,
                          download: true,
                          isMock,
                        })}
                        download
                        aria-label={t.chatHeader.downloadFile(name)}
                      >
                        <Download aria-hidden="true" />
                        <span className="min-w-0 wrap-anywhere">
                          <span className="block">{name}</span>
                          <span className="text-muted-foreground block text-xs">
                            {filepath.toLowerCase().endsWith(".json")
                              ? t.report.dataFile
                              : getFileExtensionDisplayName(filepath)}
                          </span>
                        </span>
                      </a>
                    </Button>
                  </li>
                );
              })}
            </ul>
          </details>
        </li>
      )}
    </ul>
  );
}

function ReportIndexRow({
  report,
  filepath,
  threadId,
  preview,
  earlierTitle,
}: {
  report: ReportDocument;
  filepath: string;
  threadId: string;
  preview: (file: string) => void;
  earlierTitle?: string;
}) {
  const { t } = useI18n();
  const { thread, isMock } = useThread();
  const receipts = useArtifactFileReceipts(threadId);
  const live = useReportExportFiles({
    report,
    filepath,
    threadId,
    isMock,
    presented: recordedPresentedPaths(thread.messages),
    runSettled: !thread.isLoading,
  });
  const shared = live.eligible.some(({ path }) => receipts[path]?.published);
  const kind = reportKindLine(
    report.view,
    reportKinds(live.settled ? live.files : live.eligible, t),
    t,
  );
  return (
    <li
      data-theme-part={report.view.revision ? undefined : "card"}
      className={cn(
        "rounded-lg",
        !report.view.revision && "border-border border",
      )}
    >
      <ConversationActionRow
        icon={<FileChartColumnIcon />}
        detail={
          earlierTitle ? (
            shared && t.reply.shared
          ) : (
            <span>
              {kind}
              {shared && <span className="block">{t.reply.shared}</span>}
            </span>
          )
        }
        onClick={() => preview(filepath)}
      >
        <span className="font-medium wrap-anywhere">
          {earlierTitle ?? report.view.title}
        </span>
      </ConversationActionRow>
    </li>
  );
}

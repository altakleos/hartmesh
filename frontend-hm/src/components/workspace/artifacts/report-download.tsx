"use client";

import { ArchiveIcon, DownloadIcon, TriangleAlertIcon } from "lucide-react";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { fetch } from "@/core/api/fetcher";
import type { ArtifactViewExport } from "@/core/artifact-views/contract";
import { archivePresentedFiles } from "@/core/artifacts/api";
import { replyFileKind } from "@/core/artifacts/file-kind";
import { urlOfArtifact } from "@/core/artifacts/utils";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useI18n } from "@/core/i18n/hooks";
import { getFileName } from "@/core/utils/files";

export function reportFileKind(
  path: string,
  t: ReturnType<typeof useI18n>["t"],
) {
  const extension = path.split(".").at(-1)?.toLowerCase();
  if (extension === "doc" || extension === "docx") return t.report.wordKind;
  if (extension === "xls" || extension === "xlsx") return t.report.excelKind;
  return replyFileKind(path, t.reply);
}

export function useReportDownload(threadId: string, isMock?: boolean) {
  const { t } = useI18n();
  const lifetime = useFileActionLifetime();
  const pending = useRef(false);
  const [downloading, setDownloading] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  async function download(files: readonly ArtifactViewExport[]) {
    if (pending.current || !files.length || !lifetime.active) return false;
    const first = files[0]!;
    const signal = lifetime.signal;
    pending.current = true;
    setFailure(null);
    setDownloading(true);
    try {
      const result =
        files.length === 1
          ? await downloadFile(first.path, signal)
          : await archivePresentedFiles(
              threadId,
              files.map((file) => file.path),
              signal,
            );
      if (!lifetime.active || signal.aborted) return false;
      const url = URL.createObjectURL(result.blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = result.filename;
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      lifetime.toasts.add(
        toast.info(
          files.length === 1
            ? t.report.downloading(first.label)
            : t.report.downloadingAll(files.length),
        ),
      );
      return true;
    } catch {
      if (lifetime.active)
        setFailure(files.length === 1 ? first.path : "archive");
      return false;
    } finally {
      pending.current = false;
      if (lifetime.active) setDownloading(false);
    }
  }

  async function downloadFile(filepath: string, signal: AbortSignal) {
    const response = await fetch(
      urlOfArtifact({ filepath, threadId, isMock, download: true }),
      { signal },
    );
    if (!response.ok)
      throw new Error(`File download failed: ${response.status}`);
    return { blob: await response.blob(), filename: getFileName(filepath) };
  }

  return {
    download,
    downloading,
    failure,
    clearFailure: () => setFailure(null),
  };
}

export function ReportDownloadRows({
  eligible,
  files,
  unchecked,
  checking,
  uncertain,
  retry,
  action,
  onClose,
}: {
  eligible: readonly ArtifactViewExport[];
  files: readonly ArtifactViewExport[];
  unchecked: readonly ArtifactViewExport[];
  checking: boolean;
  uncertain: boolean;
  retry: () => void;
  action: ReturnType<typeof useReportDownload>;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const start = async (selection: readonly ArtifactViewExport[]) => {
    if (await action.download(selection)) onClose();
  };
  if (checking)
    return (
      <p role="status" className="text-muted-foreground text-sm">
        {t.report.checking}
      </p>
    );
  const displayed = eligible.filter(
    (item) =>
      files.some(({ path }) => path === item.path) ||
      unchecked.some(({ path }) => path === item.path),
  );
  return (
    <div className="grid min-w-0 gap-2">
      {uncertain && (
        <div className="bg-warn-bg rounded-lg p-3 text-sm">
          <p role="status" className="flex items-start gap-2">
            <TriangleAlertIcon
              className="text-warn mt-0.5 size-4 shrink-0"
              aria-hidden="true"
            />
            {t.report.uncertain}
          </p>
          <Button variant="outline" className="mt-2" onClick={retry}>
            {t.report.checkAgain}
          </Button>
        </div>
      )}
      {!files.length && !uncertain && (
        <p role="status" className="bg-warn-bg rounded-lg p-3 text-sm">
          {t.report.noFiles}
        </p>
      )}
      <ul className="grid gap-1">
        {displayed.map((file) => {
          const unavailable = unchecked.some((item) => item.path === file.path);
          return (
            <li key={file.path}>
              <Button
                variant="ghost"
                disabled={unavailable || action.downloading}
                className="h-auto w-full justify-start p-2 text-left whitespace-normal"
                onClick={() => void start([file])}
              >
                <DownloadIcon aria-hidden="true" />
                <span className="min-w-0 wrap-anywhere">
                  <span className="block">{file.label}</span>
                  <span className="text-muted-foreground block text-xs">
                    {unavailable
                      ? t.report.notChecked
                      : reportFileKind(file.path, t)}
                  </span>
                </span>
              </Button>
              {action.failure === file.path && (
                <p role="alert" className="text-bad px-7 text-sm">
                  {t.report.downloadFailed(file.label)}
                </p>
              )}
            </li>
          );
        })}
        {files.length > 1 && (
          <li className="border-border mt-1 border-t pt-1">
            <Button
              variant="ghost"
              disabled={action.downloading}
              className="h-auto w-full justify-start p-2 text-left whitespace-normal"
              onClick={() => void start(files)}
            >
              <ArchiveIcon aria-hidden="true" />
              <span>
                <span className="block">{t.report.archive(files.length)}</span>
                <span className="text-muted-foreground block text-xs">
                  {t.report.archiveHint}
                </span>
              </span>
            </Button>
            {action.failure === "archive" && (
              <p role="alert" className="text-bad px-7 text-sm">
                {t.report.downloadFailed(t.report.archive(files.length))}
              </p>
            )}
          </li>
        )}
      </ul>
    </div>
  );
}

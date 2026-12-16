import { ChevronRightIcon, FolderIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  displayFileDay,
  displayFileSize,
  fileKind,
} from "@/components/workspace/file-browser/workspace-files-list";
import { useStorage } from "@/core/features";
import { boundedBrowserRows } from "@/core/file-areas/browser";
import { useBrowserProtocol } from "@/core/file-areas/browser-protocol";
import { fileAreaNotice } from "@/core/file-areas/storage-state";
import { useMyFiles } from "@/core/files";
import { useI18n } from "@/core/i18n/hooks";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";
import type { PresentedFile } from "@/core/threads/conversation-file-import";
import { getFileIcon } from "@/core/utils/files";

import { FilesStateNotice } from "./files-state-notice";

export function PersonalAttachmentList({
  folder,
  enter,
  select,
}: {
  folder: string;
  enter: (path: string) => void;
  select: (file: PresentedFile) => void;
}) {
  const { t, locale } = useI18n();
  const copy = workspaceFilesTranslations(locale);
  const storage = useStorage();
  const direct = useBrowserProtocol().supports("personal", "folder");
  const { data, isPending, error, refetch } = useMyFiles(
    direct ? folder : undefined,
  );
  const notice = fileAreaNotice(storage, error, "files");
  if (notice) return <FilesStateNotice refusal={notice} />;
  if (isPending)
    return (
      <div role="status" aria-label={t.common.loading} className="space-y-2">
        {[0, 1, 2].map((i) => (
          <div key={i} className="bg-muted h-14 rounded-lg" />
        ))}
      </div>
    );
  if (error || !data)
    return (
      <div role="alert">
        <p>{copy.personalFailed}</p>
        <Button type="button" variant="outline" onClick={() => void refetch()}>
          {copy.tryAgain}
        </Button>
      </div>
    );
  const rows = boundedBrowserRows(
    [
      ...(data.directories ?? []),
      ...data.files.map((file) => ({ ...file, kind: "file" as const })),
    ],
    { folder, query: "", order: "newest", locale, virtual: !direct },
  );
  if (!rows.length) return <p>{t.inputBox.conversationFile.mineEmpty}</p>;
  return (
    <ul className="divide-y border-y">
      {rows.map((row) => {
        const directory = row.kind === "directory";
        return (
          <li key={row.path}>
            <button
              type="button"
              className="control-target hover:bg-muted flex min-h-11 w-full items-center gap-3 px-2 py-2 text-left text-sm"
              aria-label={row.name}
              disabled={
                row.accessible === false || (!directory && row.kind !== "file")
              }
              onClick={() =>
                directory
                  ? enter(row.path)
                  : select({
                      filename: row.name,
                      path: row.path,
                      modified: row.modified,
                      size: row.size,
                      run_id: "",
                      available: true,
                    })
              }
            >
              <span
                data-theme-part="tile"
                aria-hidden
                className="bg-accent text-primary grid size-9 shrink-0 place-items-center rounded-lg"
              >
                {directory ? (
                  <FolderIcon className="size-4" />
                ) : (
                  getFileIcon(row.name, "size-4")
                )}
              </span>
              <span className="min-w-0 grow wrap-anywhere">
                <span className="block font-semibold">{row.name}</span>
                <span className="text-muted-foreground block text-sm">
                  {directory
                    ? copy.kinds.folder
                    : [
                        copy.kinds[fileKind(row.name)],
                        displayFileSize(row.size, locale, copy.smallSize),
                        displayFileDay(
                          new Date(row.modified * 1000),
                          locale,
                          copy,
                        ),
                      ].join(" · ")}
                </span>
              </span>
              {directory && (
                <ChevronRightIcon aria-hidden className="size-4 shrink-0" />
              )}
            </button>
          </li>
        );
      })}
    </ul>
  );
}

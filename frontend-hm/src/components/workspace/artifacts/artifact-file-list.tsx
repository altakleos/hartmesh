import { useQuery } from "@tanstack/react-query";
import { DownloadIcon, LoaderIcon, PackageIcon } from "lucide-react";
import { useCallback, useState } from "react";
import { toast } from "sonner";

import { useConversationScroll } from "@/components/ai-elements/conversation";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useConversationFiles } from "@/components/workspace/chats/conversation-files";
import { filesBlocked } from "@/core/agent-instances/presentation";
import {
  archivePresentedFiles,
  ArtifactRequestError,
  downloadArtifactArchive,
  getArtifactArchiveManifest,
  MAX_ARTIFACT_ARCHIVE_FILES,
} from "@/core/artifacts/api";
import { replyFileKind } from "@/core/artifacts/file-kind";
import { useArtifactFileReceipts } from "@/core/artifacts/file-receipts";
import { urlOfArtifact } from "@/core/artifacts/utils";
import { useCustomerAdministration } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { usePublicProvider } from "@/core/product/provider-presentation";
import { installSkill, SkillRequestError } from "@/core/skills/api";
import { isStaticWebsiteOnly } from "@/core/static-mode";
import { getFileIcon, getFileName } from "@/core/utils/files";
import { cn } from "@/lib/utils";

import { useArtifacts } from "./context";
import { SynthFileActions } from "./synth-file-actions";

export function ArtifactFileList({
  archiveDownloadsEnabled = true,
  bulkDownloadEnabled = true,
  className,
  files,
  runId,
  // Off for a list the assistant chose *not* to present: a one-click admin
  // install belongs behind a deliberate presentation, not behind copy that
  // invites recovering work the turn dropped.
  skillInstallEnabled = true,
  threadId,
}: {
  archiveDownloadsEnabled?: boolean;
  bulkDownloadEnabled?: boolean;
  className?: string;
  files: string[];
  runId?: string;
  skillInstallEnabled?: boolean;
  threadId: string;
}) {
  const { t } = useI18n();
  const { administrator: providerDetailsVisible } = usePublicProvider();
  const receipts = useArtifactFileReceipts(threadId);
  const conversation = useConversationFiles();
  const archiveAllowed =
    archiveDownloadsEnabled && !conversation.agent && !conversation.locked;
  // Nothing of a synth opens while its files are being changed or moved.
  const moving = !!conversation.detail && filesBlocked(conversation.detail);
  const { localSkillManagement: canInstallSkill } = useCustomerAdministration();
  const { openPreviewFrom } = useArtifacts();
  const scroll = useConversationScroll();
  const canOpenPreview = !conversation.locked && !conversation.agent;
  const [downloadingArchive, setDownloadingArchive] = useState(false);
  const [installingFile, setInstallingFile] = useState<string | null>(null);
  const staticWebsiteOnly = isStaticWebsiteOnly();
  const { data: archiveManifest } = useQuery({
    queryKey: ["artifact-archive-manifest", threadId, runId],
    queryFn: () => getArtifactArchiveManifest({ threadId, runId: runId! }),
    enabled: archiveAllowed && runId !== undefined && !staticWebsiteOnly,
    retry: false,
    staleTime: Infinity,
  });
  const archiveCount = archiveManifest?.fileCount;

  const handleInstallSkill = useCallback(
    async (e: React.MouseEvent, filepath: string) => {
      e.stopPropagation();
      e.preventDefault();

      if (installingFile) return;

      setInstallingFile(filepath);
      try {
        const result = await installSkill({
          thread_id: threadId,
          path: filepath,
        });
        if (result.success) {
          toast.success(result.message);
        } else {
          toast.error(result.message || "Failed to install skill");
        }
      } catch (error) {
        console.error("Failed to install skill:", error);
        if (error instanceof SkillRequestError && error.isAdminRequired) {
          toast.error(
            providerDetailsVisible
              ? t.settings.skills.installAdminRequired
              : t.settings.skills.installUnavailable,
          );
        } else {
          toast.error("Failed to install skill");
        }
      } finally {
        setInstallingFile(null);
      }
    },
    [threadId, installingFile, providerDetailsVisible, t],
  );

  const canDownloadArchive =
    archiveAllowed &&
    archiveCount !== undefined &&
    archiveCount > 1 &&
    archiveCount <= MAX_ARTIFACT_ARCHIVE_FILES &&
    !staticWebsiteOnly;

  const handleDownloadArchive = useCallback(async () => {
    if (downloadingArchive) return;

    setDownloadingArchive(true);
    let objectUrl: string | undefined;
    try {
      const { blob, filename } =
        canDownloadArchive && runId
          ? await downloadArtifactArchive({ threadId, runId })
          : await archivePresentedFiles(threadId, files);
      objectUrl = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = objectUrl;
      link.download = filename;
      document.body.append(link);
      link.click();
      link.remove();
    } catch (error) {
      console.error("Failed to download artifact archive:", error);
      toast.error(
        error instanceof ArtifactRequestError
          ? error.message
          : t.artifactArchive.downloadFailed,
      );
    } finally {
      if (objectUrl) {
        const url = objectUrl;
        if (canDownloadArchive) URL.revokeObjectURL(url);
        else window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
      }
      setDownloadingArchive(false);
    }
  }, [canDownloadArchive, downloadingArchive, files, runId, t, threadId]);

  function downloadFile(path: string) {
    const link = document.createElement("a");
    link.href = urlOfArtifact({ filepath: path, threadId, download: true });
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    document.body.append(link);
    link.click();
    link.remove();
  }

  const downloadCount = canDownloadArchive ? archiveCount : files.length;

  return (
    <div className={cn("flex w-full flex-col gap-2", className)}>
      <ul className="flex w-full flex-col gap-2">
        {files.map((file) => {
          const name = getFileName(file);
          const kind = replyFileKind(name, t.reply);
          const receipt = receipts[file];
          const info = [
            kind,
            receipt?.published && t.reply.shared,
            receipt?.kept && t.reply.saved,
          ]
            .filter(Boolean)
            .join(" · ");
          return (
            <li key={file} className="min-w-0">
              <Card
                className="flex flex-col gap-1 p-2"
                aria-disabled={conversation.locked || undefined}
              >
                <div className="flex min-w-0 flex-wrap items-center gap-1">
                  <Button
                    data-slot="artifact-preview-trigger"
                    data-artifact-path={file}
                    type="button"
                    variant="ghost"
                    aria-label={t.reply.openFile(name, kind)}
                    className="h-auto min-h-11 min-w-0 flex-1 justify-start gap-2 px-2 text-left whitespace-normal"
                    disabled={conversation.locked || moving}
                    onClick={(event) => {
                      if (canOpenPreview)
                        openPreviewFrom(
                          file,
                          event.currentTarget,
                          event.detail === 0 ? "keyboard" : "pointer",
                          ...(scroll ? [scroll] : []),
                        );
                      else if (conversation.agent) {
                        window.open(
                          urlOfArtifact({ filepath: file, threadId }),
                          "_blank",
                          "noopener,noreferrer",
                        );
                      }
                    }}
                  >
                    <span
                      data-theme-part="tile"
                      aria-hidden="true"
                      className="bg-muted rounded-md p-2"
                    >
                      {getFileIcon(file, "size-4")}
                    </span>
                    <span className="min-w-0 wrap-anywhere">
                      <span className="block font-medium">{name}</span>
                      <span className="text-muted-foreground block text-xs font-normal">
                        {info}
                      </span>
                    </span>
                  </Button>
                  {!conversation.locked && !moving && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      aria-label={t.reply.downloadFile(name)}
                      onClick={() => downloadFile(file)}
                    >
                      <DownloadIcon />
                    </Button>
                  )}
                  {!conversation.locked &&
                    skillInstallEnabled &&
                    file.endsWith(".skill") &&
                    canInstallSkill && (
                      <Button
                        variant="ghost"
                        disabled={installingFile === file || staticWebsiteOnly}
                        onClick={(event) => handleInstallSkill(event, file)}
                      >
                        {installingFile === file ? (
                          <LoaderIcon className="animate-spin" />
                        ) : (
                          <PackageIcon />
                        )}
                        {t.common.install}
                      </Button>
                    )}
                </div>
                {conversation.detail &&
                  !conversation.locked &&
                  (moving ? (
                    <p className="text-sm" role="status">
                      {t.agentInstances.filesBusy(conversation.detail.name)}
                    </p>
                  ) : (
                    <SynthFileActions
                      synth={conversation.detail}
                      threadId={threadId}
                      file={file}
                    />
                  ))}
              </Card>
            </li>
          );
        })}
      </ul>
      {bulkDownloadEnabled &&
        downloadCount > 1 &&
        !conversation.locked &&
        !moving &&
        !staticWebsiteOnly && (
          <div className="flex flex-col items-start gap-1">
            <Button
              type="button"
              variant="outline"
              disabled={downloadingArchive}
              onClick={() => void handleDownloadArchive()}
            >
              {downloadingArchive ? (
                <LoaderIcon className="animate-spin" />
              ) : (
                <DownloadIcon />
              )}
              {downloadCount === 2
                ? t.reply.downloadBoth
                : t.reply.downloadAll(downloadCount)}
            </Button>
            {canDownloadArchive && (
              <p className="text-muted-foreground text-xs">
                {t.artifactArchive.currentVersionNotice}
              </p>
            )}
          </div>
        )}
      {conversation.locked && conversation.sentence && (
        <p>{conversation.sentence}</p>
      )}
    </div>
  );
}

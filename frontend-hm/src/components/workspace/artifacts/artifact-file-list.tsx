import { useQuery } from "@tanstack/react-query";
import { DownloadIcon, LoaderIcon, PackageIcon } from "lucide-react";
import { useCallback, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardAction,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { useConversationFiles } from "@/components/workspace/chats/conversation-files";
import { filesBlocked } from "@/core/agent-instances/presentation";
import {
  ArtifactRequestError,
  downloadArtifactArchive,
  getArtifactArchiveManifest,
  MAX_ARTIFACT_ARCHIVE_FILES,
} from "@/core/artifacts/api";
import { urlOfArtifact } from "@/core/artifacts/utils";
import { useCustomerAdministration } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { installSkill, SkillRequestError } from "@/core/skills/api";
import { isStaticWebsiteOnly } from "@/core/static-mode";
import {
  getFileExtensionDisplayName,
  getFileIcon,
  getFileName,
} from "@/core/utils/files";
import { cn } from "@/lib/utils";

import { useArtifacts } from "./context";
import { SynthFileActions } from "./synth-file-actions";

export function ArtifactFileList({
  archiveDownloadsEnabled = true,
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
  className?: string;
  files: string[];
  runId?: string;
  skillInstallEnabled?: boolean;
  threadId: string;
}) {
  const { t } = useI18n();
  const conversation = useConversationFiles();
  const archiveAllowed =
    archiveDownloadsEnabled && !conversation.agent && !conversation.locked;
  // Nothing of a synth opens while its files are being changed or moved.
  const moving = !!conversation.detail && filesBlocked(conversation.detail);
  const { localSkillManagement: canInstallSkill } = useCustomerAdministration();
  const { openPreviewFrom } = useArtifacts();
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
          toast.error(t.settings.skills.installAdminRequired);
        } else {
          toast.error("Failed to install skill");
        }
      } finally {
        setInstallingFile(null);
      }
    },
    [threadId, installingFile, t],
  );

  const handleDownloadArchive = useCallback(async () => {
    if (!runId || downloadingArchive) return;

    setDownloadingArchive(true);
    let objectUrl: string | undefined;
    try {
      const { blob, filename } = await downloadArtifactArchive({
        threadId,
        runId,
      });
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
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      setDownloadingArchive(false);
    }
  }, [downloadingArchive, runId, t, threadId]);

  const canDownloadArchive =
    archiveAllowed &&
    archiveCount !== undefined &&
    archiveCount > 1 &&
    archiveCount <= MAX_ARTIFACT_ARCHIVE_FILES &&
    !staticWebsiteOnly;

  return (
    <div className={cn("flex w-full flex-col gap-4", className)}>
      {canDownloadArchive && (
        <div className="flex flex-col items-start gap-1">
          <Button
            variant="outline"
            disabled={downloadingArchive}
            onClick={handleDownloadArchive}
          >
            {downloadingArchive ? (
              <LoaderIcon className="size-4 animate-spin" />
            ) : (
              <DownloadIcon className="size-4" />
            )}
            {t.artifactArchive.downloadCurrent(archiveCount)}
          </Button>
          <p className="text-muted-foreground text-xs">
            {t.artifactArchive.currentVersionNotice}
          </p>
        </div>
      )}
      <ul className="flex w-full flex-col gap-4">
        {files.map((file) => (
          <Card
            key={file}
            className={cn(
              "@container relative p-3",
              !conversation.locked && "cursor-pointer",
            )}
            aria-disabled={conversation.locked || undefined}
            onClick={
              canOpenPreview
                ? (event) => {
                    const trigger =
                      event.currentTarget.querySelector<HTMLButtonElement>(
                        '[data-slot="artifact-preview-trigger"]',
                      );
                    if (trigger) openPreviewFrom(file, trigger);
                  }
                : undefined
            }
          >
            <CardHeader className="grid-cols-1 items-center gap-x-3 gap-y-1 pr-2 pl-1 @sm:grid-cols-[minmax(0,1fr)_auto]">
              <CardTitle className="relative min-w-0 pl-8 leading-tight [overflow-wrap:anywhere] break-words">
                <div className="min-w-0">
                  {conversation.agent && !conversation.locked && !moving ? (
                    <a
                      href={urlOfArtifact({ filepath: file, threadId })}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      {getFileName(file)}
                    </a>
                  ) : canOpenPreview ? (
                    <button
                      data-slot="artifact-preview-trigger"
                      type="button"
                      className="focus-visible:ring-ring/50 cursor-pointer rounded-sm text-left [overflow-wrap:anywhere] outline-none focus-visible:ring-[3px]"
                    >
                      {getFileName(file)}
                    </button>
                  ) : (
                    getFileName(file)
                  )}
                </div>
                <div className="absolute top-2 -left-0.5">
                  {getFileIcon(file, "size-6")}
                </div>
              </CardTitle>
              <CardDescription className="min-w-0 pl-8 text-xs">
                {getFileExtensionDisplayName(file)} file
              </CardDescription>
              <CardAction className="col-start-1 row-start-3 self-center justify-self-start @sm:col-start-2 @sm:row-start-1 @sm:justify-self-end">
                {!conversation.locked &&
                  skillInstallEnabled &&
                  file.endsWith(".skill") &&
                  canInstallSkill && (
                    <Button
                      variant="ghost"
                      disabled={installingFile === file || staticWebsiteOnly}
                      onClick={(e) => handleInstallSkill(e, file)}
                    >
                      {installingFile === file ? (
                        <LoaderIcon className="size-4 animate-spin" />
                      ) : (
                        <PackageIcon className="size-4" />
                      )}
                      {t.common.install}
                    </Button>
                  )}
                {!conversation.locked && !moving && (
                  <Button variant="ghost" asChild>
                    <a
                      href={urlOfArtifact({
                        filepath: file,
                        threadId: threadId,
                        download: true,
                      })}
                      target="_blank"
                      rel="noopener noreferrer"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <DownloadIcon className="size-4" />
                      {t.common.download}
                    </a>
                  </Button>
                )}
              </CardAction>
            </CardHeader>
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
        ))}
      </ul>
      {conversation.locked && conversation.sentence && (
        <p>{conversation.sentence}</p>
      )}
    </div>
  );
}

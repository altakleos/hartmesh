"use client";

import { useId } from "react";

import { StatusBlock } from "@/components/ui/status-block";
import { useRunArtifactDelivery } from "@/core/artifact-delivery";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

import { ArtifactFileList } from "../artifacts/artifact-file-list";

/**
 * The turn produced files and ended without presenting any of them.
 *
 * Rendered under the run's own last assistant bubble, beside the workspace
 * changes card, so the correction sits where the confident prose is rather
 * than in a toast that has already gone. The files themselves are offered
 * through the ordinary artifact list, so opening and downloading them works
 * exactly as it would have if the assistant had presented them.
 *
 * The verdict comes from the stream while the page that heard it is open, and
 * from the run's durable receipt afterwards, so the correction is still here
 * tomorrow — which is the whole claim the notice makes, and the one a reload
 * used to break.
 */
export function UndeliveredFilesNotice({
  className,
  disabled,
  runId,
  threadId,
}: {
  className?: string;
  disabled?: boolean;
  runId?: string;
  threadId: string;
}) {
  const { t } = useI18n();
  const titleId = useId();
  const failure = useRunArtifactDelivery(threadId, runId, {
    // While the turn is still streaming there is no terminal verdict to read,
    // and the live frame is what will deliver it.
    enabled: !disabled,
  });

  if (!failure) {
    return null;
  }

  const shown = failure.undeliveredPaths.length;
  const truncated = failure.undeliveredCount > shown;

  return (
    <div
      aria-labelledby={titleId}
      className={cn("mt-3 flex flex-col gap-2", className)}
      data-testid="undelivered-files-notice"
      role="group"
    >
      <StatusBlock
        kind="incomplete"
        title={
          <span id={titleId}>
            {failure.verificationIncomplete
              ? t.artifactDelivery.verificationTitle
              : t.artifactDelivery.title(failure.undeliveredCount)}
          </span>
        }
      >
        <p>
          {failure.verificationIncomplete
            ? t.artifactDelivery.verificationDescription
            : t.artifactDelivery.description(failure.undeliveredCount)}
          {truncated
            ? ` ${t.artifactDelivery.shownOfTotal(shown, failure.undeliveredCount)}`
            : ""}
        </p>
      </StatusBlock>
      {/*
        No archive button: the run archive is assembled from the delivery
        receipt's own `present_files` list, and a run that reached this card
        presented nothing, so the route would refuse it. These are the files
        that call should have named.
      */}
      {!failure.verificationIncomplete && (
        <ArtifactFileList
          archiveDownloadsEnabled={false}
          bulkDownloadEnabled={false}
          className="px-3 pb-3"
          files={failure.undeliveredPaths}
          skillInstallEnabled={false}
          threadId={threadId}
        />
      )}
    </div>
  );
}

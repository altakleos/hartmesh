"use client";

import { CheckIcon, DownloadIcon, EllipsisIcon, UsersIcon } from "lucide-react";
import Link from "next/link";
import { useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import type { ConversationPublication } from "@/core/artifacts/conversation-sharing";
import { useArtifactFileReceipts } from "@/core/artifacts/file-receipts";
import { urlOfArtifact } from "@/core/artifacts/utils";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useStorageCopy } from "@/core/file-areas/storage-copy";
import { canKeepInMyFiles, useSaveToMyFiles } from "@/core/files";
import { useI18n } from "@/core/i18n/hooks";
import {
  canPublishToShared,
  useConversationShareRemoval,
  useShareWithEveryone,
} from "@/core/shared";
import { getFileName } from "@/core/utils/files";
import { cn } from "@/lib/utils";

export function ReturnedFileActions({
  children,
  controlsFirst = false,
  path,
  threadId,
  isMock,
  canFile,
  folders,
  menu,
}: {
  children: ReactNode;
  controlsFirst?: boolean;
  path: string;
  threadId: string;
  isMock?: boolean;
  canFile: boolean;
  folders: { personal?: string; shared?: string };
  menu: (close: () => void) => ReactNode;
}) {
  const { t } = useI18n();
  const copy = t.returnedFile;
  const lifetime = useFileActionLifetime();
  const storageCopy = useStorageCopy("shared");
  const myFiles = useSaveToMyFiles(threadId, "inline");
  const everyone = useShareWithEveryone(threadId, "inline");
  const remove = useConversationShareRemoval();
  const receipt = useArtifactFileReceipts(threadId)[path];
  const publication = receipt?.publication;
  const [menuOpen, setMenuOpen] = useState(false);
  const [savedPath, setSavedPath] = useState<string>();
  const [sharedHere, setSharedHere] = useState<ConversationPublication>();
  const operation = useRef<{ selection: string; id: string }>(null);
  const canStop = remove.canRemove(publication);
  const canUndo =
    remove.canUndoInline &&
    sharedHere?.revision &&
    remove.canRemove(sharedHere);
  const canKeep = !isMock && canKeepInMyFiles(path);
  const canShare = !isMock && canPublishToShared(path);

  const finishSharing = async (
    publication: ConversationPublication | undefined,
  ) => {
    if (!remove.canRemove(publication) || !publication?.publication_id) return;
    const selection = `${publication.publication_id}:${publication.revision ?? ""}`;
    if (operation.current?.selection !== selection) {
      operation.current = {
        selection,
        id: crypto.randomUUID().replaceAll("-", ""),
      };
    }
    try {
      await remove.mutateAsync(publication, operation.current.id);
      if (lifetime.active) setSharedHere(undefined);
    } catch (error) {
      if (lifetime.active)
        lifetime.toasts.add(
          toast.error(storageCopy.message(error, t.shared.removeFailed)),
        );
    }
  };

  const save = async () => {
    const [kept] = await myFiles.save([path], folders.personal);
    if (lifetime.active && kept) setSavedPath(kept.path);
  };

  const share = async () => {
    setMenuOpen(false);
    const [published] = await everyone.share([path], folders.shared);
    if (lifetime.active && published) setSharedHere(published);
  };

  const showsSharedNotice =
    sharedHere !== undefined &&
    sharedHere.path === receipt?.published &&
    sharedHere.publication_id === publication?.publication_id;
  const showsSavedNotice =
    savedPath !== undefined && savedPath === receipt?.kept;
  const content = (
    <>
      {(showsSharedNotice || showsSavedNotice) && (
        <div className="grid shrink-0 gap-2 px-4 pt-4">
          {showsSharedNotice && (
            <div className="bg-ok-bg flex items-start gap-3 rounded-[var(--card-radius)] p-3 text-sm">
              <CheckIcon
                className="text-ok mt-1 size-4 shrink-0"
                aria-hidden="true"
              />
              <div>
                <p role="status">
                  <strong>{copy.shared}</strong> {copy.sharedDetail}
                </p>
                {canUndo && (
                  <Button
                    className="mt-2"
                    variant="outline"
                    disabled={remove.isPending}
                    onClick={() => void finishSharing(sharedHere)}
                  >
                    {t.shared.undo}
                  </Button>
                )}
              </div>
            </div>
          )}
          {showsSavedNotice && (
            <div className="bg-ok-bg flex items-start gap-3 rounded-[var(--card-radius)] p-3 text-sm">
              <CheckIcon
                className="text-ok mt-1 size-4 shrink-0"
                aria-hidden="true"
              />
              <div>
                <p role="status">
                  <strong>{copy.savedNotice}</strong>
                </p>
                <Button className="mt-2" variant="outline" asChild>
                  <Link href="/workspace/files">{t.files.openMyFiles}</Link>
                </Button>
              </div>
            </div>
          )}
        </div>
      )}
      {children}
    </>
  );
  return (
    <>
      {!controlsFirst && content}
      <footer
        data-testid="returned-file-actions"
        className={cn(
          "flex shrink-0 items-stretch gap-1 border-t p-2 pb-[max(0.5rem,env(safe-area-inset-bottom))] sm:gap-2 sm:p-3",
          controlsFirst && "order-last",
        )}
      >
        <Button variant="outline" className="grow px-2" asChild>
          <a
            download
            href={urlOfArtifact({
              filepath: path,
              threadId,
              download: true,
              isMock,
            })}
          >
            <DownloadIcon className="max-[359px]:hidden" />
            {t.common.download}
          </a>
        </Button>
        {canKeep && (
          <Button
            variant="outline"
            className="grow px-2"
            disabled={
              !!receipt?.kept ||
              myFiles.isPending ||
              !myFiles.available ||
              !canFile
            }
            onClick={() => void save()}
            title={myFiles.available ? undefined : myFiles.unavailableTooltip}
          >
            {receipt?.kept ? copy.saved : t.files.saveToMyFiles}
          </Button>
        )}
        <Dialog open={menuOpen} onOpenChange={setMenuOpen}>
          <DialogTrigger asChild>
            <Button
              variant="outline"
              aria-label={copy.more}
              className="gap-1 px-2"
            >
              <EllipsisIcon className="max-[479px]:hidden" />
              {t.common.more}
            </Button>
          </DialogTrigger>
          <DialogContent className="gap-2" aria-describedby={undefined}>
            <DialogHeader>
              <DialogTitle className="[overflow-wrap:anywhere]">
                {getFileName(path)}
              </DialogTitle>
            </DialogHeader>
            {canShare && (
              <Button
                variant="ghost"
                className="h-auto w-full justify-start p-2 text-left whitespace-normal"
                disabled={
                  canStop
                    ? remove.isPending
                    : everyone.isPending || !everyone.available || !canFile
                }
                onClick={() => {
                  if (canStop) {
                    setMenuOpen(false);
                    void finishSharing(publication);
                  } else {
                    void share();
                  }
                }}
              >
                <UsersIcon aria-hidden="true" />
                <span>
                  <span className="block">
                    {canStop ? copy.stopSharing : t.shared.shareWithEveryone}
                  </span>
                  {!canStop && (
                    <span className="text-muted-foreground block text-xs">
                      {remove.canUndoInline
                        ? copy.shareDetail
                        : copy.shareDetailWithoutUndo}
                    </span>
                  )}
                </span>
              </Button>
            )}
            {menu(() => setMenuOpen(false))}
          </DialogContent>
        </Dialog>
      </footer>
      {controlsFirst && content}
    </>
  );
}

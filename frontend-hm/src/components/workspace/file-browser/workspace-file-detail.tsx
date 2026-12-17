"use client";

import { useQuery } from "@tanstack/react-query";
import {
  DownloadIcon,
  EllipsisIcon,
  LockKeyholeIcon,
  UsersIcon,
  XIcon,
} from "lucide-react";
import Link from "next/link";
import {
  lazy,
  Suspense,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { ArtifactFilePreview } from "@/components/workspace/artifacts/artifact-file-preview";
import { NativeDownloadLink } from "@/components/workspace/artifacts/native-download-link";
import { fetch } from "@/core/api/fetcher";
import { useAuth } from "@/core/auth/AuthProvider";
import { writeTextToClipboard } from "@/core/clipboard";
import { type BrowserRow } from "@/core/file-areas/browser";
import type { StorageRefusal } from "@/core/file-areas/storage-state";
import { urlOfMyFile } from "@/core/files";
import { useI18n } from "@/core/i18n/hooks";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";
import { urlOfSharedFile } from "@/core/shared";
import { cn } from "@/lib/utils";

import {
  displayFileDay,
  displayFileSize,
  fileKind,
  type FilesPlace,
} from "./workspace-files-list";

const MAX_SOURCE_BYTES = 1024 * 1024;
const PdfPreview = lazy(() => import("./workspace-pdf-preview"));

async function readSource(url: string, signal: AbortSignal, full: boolean) {
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error("File preview unavailable");
  const reader = response.body?.getReader();
  if (!reader) return { source: "", partial: false };
  const decoder = new TextDecoder();
  let result = "";
  let remaining = full ? Infinity : MAX_SOURCE_BYTES;
  try {
    while (remaining >= 0) {
      const { done, value } = await reader.read();
      if (done) break;
      result += decoder.decode(value.subarray(0, remaining), { stream: true });
      remaining -= value.byteLength;
    }
    return {
      source: result + (remaining < 0 ? "" : decoder.decode()),
      partial: remaining < 0,
    };
  } finally {
    await reader.cancel().catch(() => undefined);
  }
}

export function WorkspaceFileDetail({
  file,
  place,
  previewHref,
  contentURL,
  downloadControl,
  audience,
  onClose,
  onGlobalFailure,
  actions,
  confirmation,
  onActionsDismiss,
  onActionsCloseAutoFocus,
  moreButton,
  notice,
  priorityNotice,
  previewVersion,
  working,
  allowKindActions = true,
  secondaryHeading = false,
}: {
  file: BrowserRow;
  place: Exclude<FilesPlace, "synths">;
  previewHref: string;
  audience?: ReactNode;
  contentURL?: string;
  downloadControl?: ReactNode;
  onClose: () => void;
  onGlobalFailure: (refusal: StorageRefusal) => void;
  actions?: (close: () => void) => ReactNode;
  confirmation?: {
    title: string;
    description: string;
    emphasizedDescription?: boolean;
    body: (close: () => void) => ReactNode;
  };
  onActionsDismiss?: () => void;
  onActionsCloseAutoFocus?: (event: Event) => void;
  moreButton?: React.RefObject<HTMLButtonElement | null>;
  notice?: ReactNode;
  priorityNotice?: ReactNode;
  previewVersion?: string;
  working?: boolean;
  allowKindActions?: boolean;
  secondaryHeading?: boolean;
}) {
  const { t, locale } = useI18n();
  const copy = workspaceFilesTranslations(locale);
  const words = t.returnedFile;
  const { user } = useAuth();
  const heading = useRef<HTMLHeadingElement>(null);
  const Heading = secondaryHeading ? "h2" : "h1";
  const defaultActionsTrigger = useRef<HTMLButtonElement>(null);
  const actionsTrigger = moreButton ?? defaultActionsTrigger;
  const [menu, setMenu] = useState(false);
  const [source, setSource] = useState(false);
  const personal = place === "personal";
  const kind = fileKind(file.name);
  const activeSource = /\.(?:html?|xhtml|shtml|svgz?|xml)$/i.test(file.name);
  const markdown = /\.(?:md|markdown)$/i.test(file.name);
  const canReadSource = activeSource || kind === "text" || kind === "csv";
  const canShowMedia =
    !activeSource &&
    (kind === "picture" ||
      kind === "pdf" ||
      kind === "audio" ||
      kind === "video");
  const fileURL = personal ? urlOfMyFile : urlOfSharedFile;
  const url =
    contentURL ??
    fileURL(file.path) + (previewVersion ? `?preview=${previewVersion}` : "");
  const [full, setFull] = useState(false);
  const [mediaFailure, setMediaFailure] = useState<string>();
  const failMedia = () => setMediaFailure(url);
  const text = useQuery({
    queryKey: [
      "workspace-file-preview",
      user?.id,
      user?.system_role,
      contentURL ?? place,
      file.path,
      file.modified,
      file.size,
      previewVersion,
      full,
    ],
    queryFn: ({ signal }) => readSource(url, signal, full),
    enabled: canReadSource && !!user,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  });
  const retryPreview = (
    <div role="alert" className="bg-bad-bg space-y-2 rounded-lg p-4">
      <p>{t.artifactPreview.previewFailed}</p>
      <Button
        variant="outline"
        onClick={() => {
          if (canReadSource) void text.refetch();
          else setMediaFailure(undefined);
        }}
      >
        {copy.tryAgain}
      </Button>
    </div>
  );
  const changed = new Date(file.modified * 1000);
  const day = Number.isFinite(changed.getTime())
    ? displayFileDay(changed, locale, copy)
    : null;
  const facts = [
    copy.kinds[kind],
    displayFileSize(file.size, locale, copy.smallSize),
    personal && day
      ? copy.changed(
          day,
          new Intl.DateTimeFormat(locale, {
            hour: "numeric",
            minute: "2-digit",
          }).format(changed),
        )
      : null,
  ]
    .filter(Boolean)
    .join(" · ");
  const Audience = personal ? LockKeyholeIcon : UsersIcon;
  const hasKindActions = allowKindActions && (canReadSource || canShowMedia);
  const hasMore = hasKindActions || !!actions;

  useLayoutEffect(() => {
    heading.current?.focus({ preventScroll: true });
    if (contentURL && window.innerWidth >= 1024)
      heading.current
        ?.closest("section")
        ?.scrollIntoView?.({ block: "nearest" });
  }, [file.path, contentURL, previewVersion]);

  function closeMenu() {
    setMenu(false);
    onActionsDismiss?.();
  }

  const [unavailable, instruction] =
    kind === "word"
      ? [words.unshowableDocument, words.downloadDocument]
      : kind === "excel"
        ? [words.unshowableSpreadsheet, words.downloadSpreadsheet]
        : kind === "slides"
          ? [words.unshowableSlides, words.downloadSlides]
          : [
              words.unshowableFile,
              contentURL ? t.synths.library.device : words.downloadFile,
            ];

  const dialogDescription = (
    <DialogDescription
      className={
        confirmation?.emphasizedDescription
          ? "text-foreground text-base font-semibold wrap-anywhere"
          : confirmation
            ? "wrap-anywhere"
            : "sr-only"
      }
    >
      {confirmation?.description ?? t.common.more}
    </DialogDescription>
  );

  return (
    <section
      className="lg:bg-background flex min-h-0 min-w-0 flex-1 flex-col"
      aria-labelledby="workspace-file-name"
    >
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto overscroll-contain px-4 py-4 sm:px-6">
        <div className="flex min-w-0 justify-between gap-3">
          <Heading
            id="workspace-file-name"
            data-workspace-file-heading
            ref={heading}
            tabIndex={-1}
            className="min-w-0 text-lg font-semibold wrap-anywhere lg:text-xl"
          >
            {file.name}
          </Heading>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={copy.closeFile}
            onClick={onClose}
            className="hidden shrink-0 lg:inline-flex"
          >
            <XIcon aria-hidden />
          </Button>
        </div>
        <p className="text-muted-foreground text-sm wrap-anywhere">{facts}</p>
        {priorityNotice}
        {audience !== null && (
          <p className="text-muted-foreground flex items-start gap-2 text-sm">
            <Audience className="mt-0.5 size-4 shrink-0" aria-hidden />
            <span className="min-w-0 wrap-anywhere">
              {audience ??
                (personal
                  ? copy.personalFileAudience
                  : copy.sharedFileAudience)}
            </span>
          </p>
        )}
        {notice}
        <div aria-label={words.contents} role="region" className="min-w-0">
          {canReadSource && text.data?.partial && (
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <p>
                {t.artifactPreview.limited(
                  displayFileSize(MAX_SOURCE_BYTES, locale, copy.smallSize),
                  file.size > MAX_SOURCE_BYTES
                    ? displayFileSize(file.size, locale, copy.smallSize)
                    : undefined,
                )}
              </p>
              <Button variant="outline" onClick={() => setFull(true)}>
                {t.artifactPreview.loadFullFile}
              </Button>
            </div>
          )}
          {canReadSource ? (
            text.isPending ? (
              <p role="status">
                {full ? t.artifactPreview.loadingFullFile : t.common.loading}
              </p>
            ) : text.isError ? (
              retryPreview
            ) : markdown && !source ? (
              <ArtifactFilePreview
                content={text.data.source}
                lowerHeadings
                language="markdown"
                scrollKey={file.path}
                inPanel
              />
            ) : (
              <pre className="bg-surface min-w-0 rounded-xl border p-4 font-mono text-sm break-words whitespace-pre-wrap">
                {text.data.source}
              </pre>
            )
          ) : mediaFailure === url ? (
            retryPreview
          ) : kind === "picture" ? (
            <img
              onError={failMedia}
              src={url}
              alt={file.name}
              className="block max-w-full rounded-xl border"
            />
          ) : kind === "pdf" ? (
            <Suspense fallback={<p role="status">{t.common.loading}</p>}>
              <PdfPreview key={url} url={url} onFailure={failMedia} />
            </Suspense>
          ) : kind === "audio" ? (
            <audio
              onError={failMedia}
              src={url}
              controls
              preload="metadata"
              className="w-full"
              aria-label={file.name}
            />
          ) : kind === "video" ? (
            <video
              onError={failMedia}
              src={url}
              controls
              preload="metadata"
              className="max-w-full rounded-xl"
              aria-label={file.name}
            />
          ) : (
            <div className="border-control space-y-2 rounded-xl border border-dashed p-4">
              <p className="font-semibold">{unavailable}</p>
              <p>{instruction}</p>
            </div>
          )}
        </div>
      </div>
      <div className="bg-background flex shrink-0 justify-end gap-2 border-t px-4 py-2 max-md:*:flex-1 sm:px-6">
        {downloadControl ?? (
          <Button asChild>
            <NativeDownloadLink
              area={personal ? "files" : "shared"}
              onGlobalFailure={onGlobalFailure}
              href={fileURL(file.path, { download: true })}
              download={file.name}
            >
              <DownloadIcon aria-hidden />
              {t.files.download}
            </NativeDownloadLink>
          </Button>
        )}
        {hasMore && (
          <Dialog
            open={menu}
            onOpenChange={(open) => {
              if (working) return;
              if (open) setMenu(true);
              else closeMenu();
            }}
            standaloneHistory
          >
            <DialogTrigger asChild>
              <Button
                data-file-more
                ref={actionsTrigger}
                variant="outline"
                type="button"
              >
                <EllipsisIcon aria-hidden />
                {t.common.more}
              </Button>
            </DialogTrigger>
            <DialogContent
              className={cn(
                "max-h-[calc(100dvh-1.5rem)] grid-cols-[minmax(0,1fr)] overflow-y-auto max-md:[--control-target-size:44px]",
                place === "shared" &&
                  confirmation?.emphasizedDescription &&
                  "md:max-w-[32.5rem]",
              )}
              onCloseAutoFocus={(event) => {
                onActionsCloseAutoFocus?.(event);
                if (
                  !event.defaultPrevented &&
                  !actionsTrigger.current?.isConnected &&
                  heading.current?.isConnected
                ) {
                  event.preventDefault();
                  heading.current.focus({ preventScroll: true });
                }
              }}
            >
              <DialogHeader
                className={
                  confirmation?.emphasizedDescription ? "border-b" : undefined
                }
              >
                <DialogTitle className="wrap-anywhere">
                  {confirmation?.title ?? file.name}
                </DialogTitle>
                {!confirmation?.emphasizedDescription && dialogDescription}
              </DialogHeader>
              {confirmation?.emphasizedDescription && dialogDescription}
              {confirmation ? (
                confirmation.body(closeMenu)
              ) : (
                <div
                  className={
                    contentURL
                      ? "grid min-w-0 gap-2 [&>button]:h-auto [&>button]:justify-start [&>button]:text-left [&>button]:whitespace-normal"
                      : "space-y-2"
                  }
                >
                  {hasKindActions && canReadSource && (
                    <Button
                      variant="outline"
                      className="w-full justify-start"
                      disabled={text.data === undefined || working}
                      onClick={() => {
                        if (text.data !== undefined)
                          void writeTextToClipboard(text.data.source);
                        closeMenu();
                      }}
                    >
                      {words.copyText}
                    </Button>
                  )}
                  {hasKindActions && markdown && (
                    <Button
                      variant="outline"
                      className="w-full justify-start"
                      disabled={working}
                      onClick={() => {
                        setSource(!source);
                        closeMenu();
                      }}
                    >
                      {source ? words.preview : t.artifactPreview.viewSource}
                    </Button>
                  )}
                  {hasKindActions && !activeSource && (
                    <Button
                      variant="outline"
                      className="w-full justify-start"
                      asChild
                    >
                      <Link
                        href={previewHref}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        {t.common.openInNewWindow}
                      </Link>
                    </Button>
                  )}
                  {actions?.(closeMenu)}
                </div>
              )}
            </DialogContent>
          </Dialog>
        )}
      </div>
    </section>
  );
}

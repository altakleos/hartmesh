"use client";

import { DownloadIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  prepareHtmlPreviewBase,
  wrapHtmlSectionPreview,
} from "@/core/artifacts/html-base";
import {
  appendHtmlPreviewScrollRestoration,
  createHtmlPreviewScrollKey,
  HTML_PREVIEW_SCROLL_MESSAGE_SOURCE,
} from "@/core/artifacts/preview";
import { rehypeArtifactSourceRanges } from "@/core/artifacts/selection-dom";
import { urlOfArtifact } from "@/core/artifacts/utils";
import { extractCitationSources } from "@/core/citations/sources";
import { useI18n } from "@/core/i18n/hooks";
import {
  SafeStreamdown,
  toStreamdownComponents,
} from "@/core/streamdown/components";
import { MessageHeading } from "@/core/streamdown/message-heading";
import { getFileExtensionDisplayName, getFileName } from "@/core/utils/files";
import { cn } from "@/lib/utils";

import { ArtifactLink } from "../citations/artifact-link";
import { CitationSourcesPanel } from "../citations/citation-sources-panel";

import { artifactMarkdownPlugins } from "./markdown-preview-plugins";

export function ArtifactPreviewError({
  filepath,
  threadId,
  isMock,
  message,
  downloadLabel,
  retry,
}: {
  filepath: string;
  threadId: string;
  isMock?: boolean;
  message: string;
  downloadLabel: string;
  retry?: { label: string; onClick: () => void };
}) {
  return (
    <div
      role="group"
      aria-label={message}
      className="flex size-full items-center justify-center p-6"
    >
      <div className="flex max-w-sm flex-col items-center gap-4 text-center">
        <p className="text-muted-foreground text-sm">{message}</p>
        {retry && (
          <Button onClick={retry.onClick} variant="outline">
            {retry.label}
          </Button>
        )}
        <Button asChild>
          <a
            href={urlOfArtifact({
              filepath,
              threadId,
              download: true,
              isMock,
            })}
            target="_blank"
            rel="noopener noreferrer"
          >
            <DownloadIcon className="size-4" />
            {downloadLabel}
          </a>
        </Button>
      </div>
    </div>
  );
}

export function formatArtifactBytes(bytes: number | undefined) {
  if (bytes === undefined) return undefined;
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

export function ArtifactDownloadFallback({
  filepath,
  threadId,
  isMock,
}: {
  filepath: string;
  threadId: string;
  isMock?: boolean;
}) {
  const { t } = useI18n();
  const copy = t.returnedFile;
  const fileType = getFileExtensionDisplayName(filepath);
  const [title, detail] =
    fileType === "Excel"
      ? [copy.unshowableSpreadsheet, copy.downloadSpreadsheet]
      : fileType === "Word"
        ? [copy.unshowableDocument, copy.downloadDocument]
        : fileType === "PowerPoint"
          ? [copy.unshowableSlides, copy.downloadSlides]
          : [copy.unshowableFile, copy.downloadFile];

  return (
    <div className="border-control mx-4 my-4 grid justify-items-start gap-3 rounded-[var(--card-radius)] border border-dashed p-5">
      <p className="font-semibold">{title}</p>
      <p>{detail}</p>
      <Button asChild>
        <a
          download
          href={urlOfArtifact({ filepath, threadId, download: true, isMock })}
        >
          <DownloadIcon />
          {t.common.download}
        </a>
      </Button>
    </div>
  );
}

export function ArtifactFilePreview({
  svgImageUrl,
  inPanel = false,
  lowerHeadings = false,
  inConversation = false,
  content,
  language,
  scrollKey,
  url,
  onTextSelection,
}: {
  content: string;
  svgImageUrl?: string;
  inPanel?: boolean;
  lowerHeadings?: boolean;
  inConversation?: boolean;
  language: string;
  scrollKey: string;
  url?: string;
  onTextSelection?: (container: HTMLElement) => void;
}) {
  const selectionPlugins = useMemo(
    () =>
      [
        ...(artifactMarkdownPlugins.rehypePlugins ?? []),
        [rehypeArtifactSourceRanges, { source: content }],
      ] as typeof artifactMarkdownPlugins.rehypePlugins,
    [content],
  );
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const scrollPositionRef = useRef({ x: 0, y: 0 });
  const scrollMessageKey = useMemo(
    () => createHtmlPreviewScrollKey(scrollKey),
    [scrollKey],
  );
  const [htmlPreview, setHtmlPreview] = useState<{
    url: string;
    localFragments: boolean;
  }>();
  const citationSources = useMemo(
    () =>
      language === "markdown" ? extractCitationSources(content ?? "") : [],
    [content, language],
  );

  useEffect(() => {
    scrollPositionRef.current = { x: 0, y: 0 };
  }, [scrollMessageKey]);

  useEffect(() => {
    if (language !== "html") {
      return;
    }

    const handleMessage = (event: MessageEvent) => {
      const outer = iframeRef.current?.contentWindow;
      if (!outer || (htmlPreview?.localFragments && !outer.length)) return;
      const report = htmlPreview?.localFragments ? outer[0] : outer;
      if (!report || event.source !== report) {
        return;
      }
      if (!isArtifactScrollMessage(event.data, scrollMessageKey)) {
        return;
      }

      if (event.data.type === "save") {
        const x = scrollCoordinate(event.data.x);
        const y = scrollCoordinate(event.data.y);
        if (x !== undefined && y !== undefined) {
          scrollPositionRef.current = { x, y };
        }
        return;
      }

      report.postMessage(
        {
          source: HTML_PREVIEW_SCROLL_MESSAGE_SOURCE,
          key: scrollMessageKey,
          type: "restore",
          ...scrollPositionRef.current,
        },
        "*",
      );
    };

    window.addEventListener("message", handleMessage);
    return () => {
      window.removeEventListener("message", handleMessage);
    };
  }, [language, scrollMessageKey, htmlPreview?.localFragments]);

  useEffect(() => {
    if (language !== "html") {
      setHtmlPreview(undefined);
      return;
    }

    const preview = prepareHtmlPreviewBase(content ?? "", url);
    const previewContent = appendHtmlPreviewScrollRestoration(
      preview.content,
      scrollKey,
      preview.localFragments,
    );
    const source = preview.localFragments
      ? wrapHtmlSectionPreview(previewContent, getFileName(scrollKey))
      : previewContent;
    const blob = new Blob([source], {
      type: "text/html;charset=utf-8",
    });
    const objectUrl = URL.createObjectURL(blob);
    setHtmlPreview({ url: objectUrl, localFragments: preview.localFragments });

    return () => {
      URL.revokeObjectURL(objectUrl);
    };
  }, [content, language, scrollKey, url]);

  if (language === "svg" && svgImageUrl) {
    // The image decoding context keeps SVG script and navigation inactive.
    return (
      <img
        alt={scrollKey}
        className="size-full object-contain"
        src={svgImageUrl}
      />
    );
  }
  if (language === "markdown") {
    return (
      <div
        className={cn(
          "size-full overflow-auto px-4 py-3",
          lowerHeadings &&
            "[&_[data-streamdown=table-wrapper]_button]:min-h-[var(--control-target-size)] [&_[data-streamdown=table-wrapper]_button]:min-w-[var(--control-target-size)]",
        )}
        onMouseUp={(event) => onTextSelection?.(event.currentTarget)}
        onKeyUp={(event) => onTextSelection?.(event.currentTarget)}
        onTouchEnd={(event) => onTextSelection?.(event.currentTarget)}
        data-testid="artifact-markdown-preview"
      >
        <SafeStreamdown
          className={
            inPanel
              ? "bg-surface min-w-0 rounded-[var(--card-radius)] border p-4"
              : "min-w-0"
          }
          {...artifactMarkdownPlugins}
          mode={onTextSelection ? "static" : undefined}
          rehypePlugins={
            onTextSelection
              ? selectionPlugins
              : artifactMarkdownPlugins.rehypePlugins
          }
          components={toStreamdownComponents({
            a: ArtifactLink,
            ...(lowerHeadings && {
              h1: "h2",
              h2: "h3",
              h3: "h4",
              h4: "h5",
              h5: "h6",
            }),
            ...(inConversation ? { h1: MessageHeading } : {}),
          })}
        >
          {content ?? ""}
        </SafeStreamdown>
        <CitationSourcesPanel sources={citationSources} className="mb-4" />
      </div>
    );
  }
  if (language === "html") {
    return (
      <iframe
        ref={iframeRef}
        className="size-full"
        title="Artifact preview"
        // allow-scripts is needed for the scroll-restoration injected
        // script (appendHtmlPreviewScrollRestoration) which communicates
        // via postMessage. allow-same-origin is deliberately omitted: the
        // opaque origin prevents access to parent.document and cookies,
        // and postMessage(..., "*") works fine from it.
        sandbox="allow-scripts allow-forms"
        src={htmlPreview?.url}
      />
    );
  }
  return null;
}

function isArtifactScrollMessage(
  data: unknown,
  key: string,
): data is {
  type: "save" | "restore-request";
  x?: unknown;
  y?: unknown;
} {
  return (
    typeof data === "object" &&
    data !== null &&
    "source" in data &&
    data.source === HTML_PREVIEW_SCROLL_MESSAGE_SOURCE &&
    "key" in data &&
    data.key === key &&
    "type" in data &&
    (data.type === "save" || data.type === "restore-request")
  );
}

function scrollCoordinate(value: unknown) {
  return typeof value === "number" && Number.isFinite(value)
    ? value
    : undefined;
}

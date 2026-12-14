"use client";

import { ChevronLeftIcon, ChevronRightIcon } from "lucide-react";
import {
  AnnotationMode,
  getDocument,
  GlobalWorkerOptions,
  type PDFDocumentLoadingTask,
  type PDFDocumentProxy,
  type RenderTask,
} from "pdfjs-dist/legacy/build/pdf.mjs";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { fetch } from "@/core/api/fetcher";
import { useI18n } from "@/core/i18n/hooks";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";

const MAX_PDF_BYTES = 32 * 1024 * 1024;
const MAX_CANVAS_EDGE = 2048;

async function readPdf(url: string, signal: AbortSignal) {
  const response = await fetch(url, { signal });
  const reader = response.body?.getReader();
  if (!reader) throw new Error("PDF preview unavailable");
  try {
    if (
      !response.ok ||
      Number(response.headers.get("content-length")) > MAX_PDF_BYTES
    )
      throw new Error("PDF preview unavailable");
    const chunks: Uint8Array[] = [];
    let size = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > MAX_PDF_BYTES)
        throw new Error("PDF exceeds the preview limit");
      chunks.push(value);
    }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, offset);
      offset += chunk.length;
    }
    return bytes;
  } finally {
    await reader.cancel().catch(() => undefined);
  }
}

export default function WorkspacePdfPreview({ url }: { url: string }) {
  const { t, locale } = useI18n();
  const copy = workspaceFilesTranslations(locale);
  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null);
  const [page, setPage] = useState(1);
  const [paintedPage, setPaintedPage] = useState(0);
  const [failed, setFailed] = useState(false);
  const [accessibleText, setAccessibleText] = useState("");
  const preview = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    let loading: PDFDocumentLoadingTask | undefined;
    async function load() {
      try {
        const data = await readPdf(url, controller.signal);
        if (controller.signal.aborted) return;
        GlobalWorkerOptions.workerSrc = new URL(
          "pdfjs-dist/legacy/build/pdf.worker.min.mjs",
          import.meta.url,
        ).toString();
        // Draw only the page content. Never mount a form, annotation or document action.
        loading = getDocument({
          data,
          enableXfa: false,
          useWasm: false,
          maxImageSize: MAX_CANVAS_EDGE ** 2,
          canvasMaxAreaInBytes: MAX_CANVAS_EDGE ** 2 * 4,
        });
        const opened = await loading.promise;
        if (!controller.signal.aborted) setPdf(opened);
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      }
    }
    void load();
    return () => {
      controller.abort();
      void loading?.destroy().catch(() => undefined);
    };
  }, [url]);

  useEffect(() => {
    if (!pdf || !preview.current) return;
    const surface = preview.current;
    let active = true;
    let render: RenderTask | undefined;
    async function draw(document: PDFDocumentProxy) {
      try {
        const sheet = await document.getPage(page);
        if (!active) return;
        const original = sheet.getViewport({ scale: 1 });
        const edge = Math.max(original.width, original.height);
        const viewport = sheet.getViewport({
          scale: Math.min(2, MAX_CANVAS_EDGE / edge),
        });
        const canvas = window.document.createElement("canvas");
        canvas.width = Math.ceil(viewport.width);
        canvas.height = Math.ceil(viewport.height);
        canvas.className = "mx-auto block h-auto max-w-full bg-white";
        canvas.setAttribute("aria-hidden", "true");
        render = sheet.render({
          canvas,
          viewport,
          annotationMode: AnnotationMode.DISABLE,
        });
        await render.promise;
        if (!active) return;
        surface.replaceChildren(canvas);
        setPaintedPage(page);
        const text = await sheet.getTextContent().catch(() => null);
        if (active && text)
          setAccessibleText(
            text.items
              .flatMap((item) => ("str" in item ? [item.str] : []))
              .join(" "),
          );
      } catch {
        if (active) setFailed(true);
      }
    }
    void draw(pdf);
    return () => {
      active = false;
      render?.cancel();
    };
  }, [pdf, page]);

  if (failed) {
    return (
      <div className="border-control rounded-xl border border-dashed p-4">
        <p className="font-semibold">{t.returnedFile.unshowableFile}</p>
        <p>{t.returnedFile.downloadFile}</p>
      </div>
    );
  }

  const pageLabel = pdf ? copy.pdfPage(page, pdf.numPages) : null;
  return (
    <div className="bg-surface overflow-hidden rounded-xl border">
      {paintedPage !== page && (
        <p className="p-4" role="status">
          {t.common.loading}
        </p>
      )}
      <div ref={preview} hidden={paintedPage !== page} />
      {paintedPage === page && accessibleText && (
        <p className="sr-only">{accessibleText}</p>
      )}
      {pdf && pdf.numPages > 1 && (
        <div className="flex flex-wrap items-center justify-center gap-2 border-t px-2 py-1 text-sm">
          <Button
            size="icon"
            variant="ghost"
            aria-label={copy.previousPdfPage}
            disabled={page === 1}
            onClick={() => {
              setAccessibleText("");
              setPage(page - 1);
            }}
          >
            <ChevronLeftIcon aria-hidden />
          </Button>
          <span aria-live="polite">{pageLabel}</span>
          <Button
            size="icon"
            variant="ghost"
            aria-label={copy.nextPdfPage}
            disabled={page === pdf.numPages}
            onClick={() => {
              setAccessibleText("");
              setPage(page + 1);
            }}
          >
            <ChevronRightIcon aria-hidden />
          </Button>
        </div>
      )}
    </div>
  );
}

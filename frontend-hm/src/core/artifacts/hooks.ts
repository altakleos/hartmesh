import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useThread } from "@/components/workspace/messages/context";
import { isArtifactViewPath } from "@/core/artifact-views/contract";

import {
  loadArtifactContent,
  loadArtifactContentFromToolCall,
  type ArtifactPresentationRequest,
} from "./loader";

export function useArtifactContent({
  filepath,
  threadId,
  enabled,
  presentation,
  viewerId,
}: {
  filepath: string;
  threadId: string;
  enabled?: boolean;
  presentation?: ArtifactPresentationRequest;
  viewerId?: string;
}) {
  const isWriteFile = useMemo(() => {
    return filepath.startsWith("write-file:");
  }, [filepath]);
  const { thread, isMock } = useThread();
  const [fullContentSelection, setFullContentSelection] = useState<{
    filepath: string;
    threadId: string;
  } | null>(null);
  const fullContentRequested =
    fullContentSelection?.filepath === filepath &&
    fullContentSelection.threadId === threadId;
  const [sourcePreviewSelection, setSourcePreviewSelection] = useState<{
    filepath: string;
    threadId: string;
  } | null>(null);
  const sourcePreviewRequested =
    sourcePreviewSelection?.filepath === filepath &&
    sourcePreviewSelection.threadId === threadId;
  const content = useMemo(() => {
    if (isWriteFile) {
      return loadArtifactContentFromToolCall({ url: filepath, thread });
    }
    return null;
  }, [filepath, isWriteFile, thread]);

  const queryKey = useMemo(
    () => [
      "artifact",
      filepath,
      threadId,
      isMock,
      fullContentRequested,
      ...(presentation && !fullContentRequested
        ? ["installed-preview", presentation, viewerId, sourcePreviewRequested]
        : []),
    ],
    [
      filepath,
      threadId,
      isMock,
      fullContentRequested,
      presentation,
      sourcePreviewRequested,
      viewerId,
    ],
  );
  const { data, isLoading, error, refetch } = useQuery({
    queryKey,
    queryFn: ({ signal }) => {
      return loadArtifactContent({
        filepath,
        threadId,
        isMock,
        signal,
        full: fullContentRequested,
        ...(presentation
          ? {
              presentation: sourcePreviewRequested
                ? { ...presentation, marker: undefined }
                : presentation,
            }
          : {}),
      });
    },
    enabled,
    ...(presentation ? { retry: false } : {}),
    gcTime: isArtifactViewPath(filepath) || presentation ? 0 : undefined,
    staleTime: 0,
    refetchOnWindowFocus: true,
  });

  // Refetch once when the run settles so edits made during the run are
  // visible without a manual reload.
  const wasLoadingRef = useRef(thread.isLoading);
  useEffect(() => {
    const wasLoading = wasLoadingRef.current;
    wasLoadingRef.current = thread.isLoading;
    if (wasLoading && !thread.isLoading && enabled && !isWriteFile) {
      void refetch().catch(() => undefined);
    }
  }, [enabled, isWriteFile, refetch, thread.isLoading]);

  const loadFullContent = useCallback(() => {
    setFullContentSelection({ filepath, threadId });
  }, [filepath, threadId]);
  const loadSourcePreview = useCallback(() => {
    setSourcePreviewSelection({ filepath, threadId });
  }, [filepath, threadId]);

  return {
    queryKey,
    content: isWriteFile ? content : data?.content,
    url: isWriteFile ? undefined : data?.url,
    sha256: isWriteFile ? undefined : data?.sha256,
    projected: isWriteFile ? false : (data?.projected ?? false),
    truncated: isWriteFile ? false : (data?.truncated ?? false),
    previewBytes: isWriteFile ? undefined : data?.previewBytes,
    totalBytes: isWriteFile ? undefined : data?.totalBytes,
    fullContentRequested,
    loadFullContent,
    loadSourcePreview,
    retryPreview: refetch,
    isLoading,
    error,
  };
}

/**
 * Artifact content for the standalone viewer route.
 *
 * Deliberately separate from ``useArtifactContent``: that hook reads the live
 * thread stream through ``useThread`` so it can refetch when a run settles,
 * and the viewer window has no thread context to read. The query key matches
 * so both share the cache when they happen to run in the same document.
 */
export function useStandaloneArtifactContent({
  filepath,
  threadId,
  isMock = false,
}: {
  filepath: string;
  threadId: string;
  isMock?: boolean;
}) {
  const [fullContentSelection, setFullContentSelection] = useState<{
    filepath: string;
    threadId: string;
  } | null>(null);
  const fullContentRequested =
    fullContentSelection?.filepath === filepath &&
    fullContentSelection.threadId === threadId;

  const { data, isLoading, error } = useQuery({
    queryKey: ["artifact", filepath, threadId, isMock, fullContentRequested],
    queryFn: ({ signal }) =>
      loadArtifactContent({
        filepath,
        threadId,
        isMock,
        signal,
        full: fullContentRequested,
      }),
    gcTime: isArtifactViewPath(filepath) ? 0 : undefined,
    staleTime: 0,
    refetchOnWindowFocus: true,
  });

  const loadFullContent = useCallback(() => {
    setFullContentSelection({ filepath, threadId });
  }, [filepath, threadId]);

  return {
    content: data?.content,
    url: data?.url,
    svgImageUrl: data?.svgImageUrl,
    truncated: data?.truncated ?? false,
    previewBytes: data?.previewBytes,
    totalBytes: data?.totalBytes,
    fullContentRequested,
    loadFullContent,
    isLoading,
    error,
  };
}

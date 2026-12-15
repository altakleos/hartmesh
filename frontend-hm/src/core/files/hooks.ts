import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useCallback } from "react";
import { toast } from "sonner";

import {
  clearArtifactFileReceipt,
  recordArtifactFileReceipt,
} from "../artifacts/file-receipts";
import { useAuth } from "../auth/AuthProvider";
import { useStorage } from "../features";
import { useFileActionLifetime } from "../file-areas/file-action-lifetime";
import { useStorageCopy } from "../file-areas/storage-copy";
import {
  readWorkspaceFolder,
  retryWorkspaceFolder,
  type WorkspaceList,
} from "../file-areas/workspace-folder";
import { useI18n } from "../i18n/hooks";

import {
  deleteMyFile,
  keepInMyFiles,
  listMyFiles,
  MyFilesRequestError,
  selectPersonalFile,
  type KeepInMyFilesRequest,
  type MyFileInfo,
} from "./api";

export const MY_FILES_QUERY_KEY = ["files", "mine"] as const;

export function useMyFiles(folder?: string) {
  const { user } = useAuth();
  return useQuery({
    queryKey: [
      ...MY_FILES_QUERY_KEY,
      user?.id,
      user?.system_role,
      user?.permissions,
      ...(folder === undefined ? [] : ["folder", folder]),
    ],
    queryFn: ({ signal }): Promise<WorkspaceList<MyFileInfo>> =>
      folder === undefined
        ? listMyFiles(signal)
        : readWorkspaceFolder<MyFileInfo>("personal", folder, signal),
    ...(folder !== undefined && { retry: retryWorkspaceFolder }),
    gcTime: 0,
    staleTime: 0,
    refetchOnWindowFocus: true,
  });
}

export function usePersonalFileSelection(path: string | undefined) {
  const { user } = useAuth();
  return useQuery({
    queryKey: [
      ...MY_FILES_QUERY_KEY,
      user?.id,
      user?.system_role,
      user?.permissions,
      "selection",
      path,
    ],
    queryFn: ({ signal }) => selectPersonalFile(path!, signal),
    enabled: !!user && path !== undefined,
    retry: false,
    gcTime: 0,
    staleTime: 0,
    refetchOnWindowFocus: true,
  });
}

export function useDeleteMyFile() {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  return useMutation({
    mutationFn: async ({
      path,
      revision,
      signal,
    }: {
      path: string;
      revision: string;
      signal: AbortSignal;
    }) => {
      try {
        await deleteMyFile(path, revision, signal);
      } catch (error) {
        if (!(error instanceof MyFilesRequestError && error.status === 404))
          throw error;
      }
    },
    onSuccess: (_result, { path, signal }) => {
      if (signal.aborted) return;
      clearArtifactFileReceipt(queryClient, user?.id, "kept", path);
      void queryClient.invalidateQueries({ queryKey: MY_FILES_QUERY_KEY });
      void queryClient.invalidateQueries({ queryKey: ["file-browser"] });
    },
  });
}

export function useKeepInMyFiles(threadId: string) {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  return useMutation({
    mutationFn: (request: KeepInMyFilesRequest) =>
      keepInMyFiles(threadId, request),
    onSuccess: (file, request) => {
      recordArtifactFileReceipt(queryClient, user?.id, threadId, request.path, {
        kept: file.path,
      });
      void queryClient.invalidateQueries({ queryKey: MY_FILES_QUERY_KEY });
      void queryClient.invalidateQueries({ queryKey: ["file-browser"] });
    },
  });
}

/**
 * *Save to my files*, for a card or a panel action: keeps each path, then
 * says what happened where the person is looking. A failure part-way leaves
 * what was already kept in place — the Files page shows it — and names the
 * failure rather than reporting a success it did not have.
 */
export function useSaveToMyFiles(
  threadId: string,
  successPlacement: "toast" | "inline" = "toast",
) {
  const { t } = useI18n();
  const router = useRouter();
  const keep = useKeepInMyFiles(threadId);
  const lifetime = useFileActionLifetime();
  const copy = useStorageCopy("files");
  const storage = useStorage();
  const available =
    storage.state === "off" ||
    (storage.state !== "unavailable" && storage.own === "ready");
  const save = useCallback(
    async (paths: readonly string[], folder?: string) => {
      if (!available) return [];
      const kept: MyFileInfo[] = [];
      let failed = 0;
      let lastFailure: unknown = null;
      // Every path gets its try: a render a rebuild deleted must not stop
      // the ones that exist from being kept.
      for (const path of paths) {
        if (!lifetime.active) break;
        try {
          kept.push(await keep.mutateAsync({ path, folder }));
        } catch (error) {
          if (!lifetime.active) break;
          // The Gateway's reason names paths and rules in system words; the
          // person gets what happened and what to do, the console the rest.
          console.error("Save to My files failed:", path, error);
          lastFailure = error;
          failed += 1;
        }
      }
      if (!lifetime.active) return kept;
      if (failed > 0) {
        lifetime.toasts.add(
          copy.error(
            lastFailure,
            t.files.saveFailed,
            kept.length > 0
              ? t.files.savedSome(kept.length, paths.length)
              : undefined,
          ),
        );
        return kept;
      }
      if (kept.length === 0 || successPlacement === "inline") {
        return kept;
      }
      // Where it went is part of what happened: a report's downloads are
      // filed under their own folder, and a person who is not told goes
      // looking at the root.
      lifetime.toasts.add(
        toast.success(
          kept.length === 1
            ? folder
              ? t.files.savedToFolder(kept[0]!.name, folder)
              : t.files.saved(kept[0]!.name)
            : folder
              ? t.files.savedManyToFolder(kept.length, folder)
              : t.files.savedMany(kept.length),
          {
            duration: Infinity,
            action: {
              label: t.files.openMyFiles,
              onClick: () => {
                if (lifetime.active) router.push("/workspace/files");
              },
            },
          },
        ),
      );
      return kept;
    },
    [available, copy, keep, lifetime, router, successPlacement, t.files],
  );
  return {
    save,
    isPending: keep.isPending,
    available,
    unavailableTooltip: t.chat.filesUnavailable,
  };
}

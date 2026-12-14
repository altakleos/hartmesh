"use client";

import { ChevronLeftIcon, TriangleAlertIcon, UsersIcon } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  useCallback,
  useEffect,
  useMemo,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { takeWorkspaceDialogDepth } from "@/components/ui/dialog-history";
import { StatusBlock } from "@/components/ui/status-block";
import { FilesStateNotice } from "@/components/workspace/chats/files-state-notice";
import { useBrowserCopy } from "@/components/workspace/file-browser/copy";
import { WorkspaceFileDetail } from "@/components/workspace/file-browser/workspace-file-detail";
import {
  displayFileDay,
  FilesTabs,
  WorkspaceFilesList,
  workspaceFileHref,
  type FilesPlace,
} from "@/components/workspace/file-browser/workspace-files-list";
import { WorkspaceSynthFiles } from "@/components/workspace/file-browser/workspace-synth-files";
import { ConversationGroup } from "@/components/workspace/shared-conversations/group";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  installedFileCollection,
  isFileFilingReady,
} from "@/core/extensions/filing";
import { useFrontendExtensions } from "@/core/extensions/hooks";
import { useDocumentTitle, useStorage } from "@/core/features";
import { STORAGE_REASONS, type StorageReason } from "@/core/features/api";
import {
  browserFolder,
  type BrowserRow,
  browserHref,
  parentFolder,
} from "@/core/file-areas/browser";
import { useRetireBrowserHistory } from "@/core/file-areas/browser-history";
import { useBrowserProtocol } from "@/core/file-areas/browser-protocol";
import { useStorageCopy } from "@/core/file-areas/storage-copy";
import {
  fileAreaNotice,
  readStorageRefusal,
  type StorageRefusal,
} from "@/core/file-areas/storage-state";
import { FolderRouteMissing } from "@/core/file-areas/workspace-folder";
import { MY_FILES_VIRTUAL_PREFIX, useMyFiles } from "@/core/files";
import { useI18n } from "@/core/i18n/hooks";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";
import {
  useRemoveSharedFile,
  usePublishToShared,
  useSharedFiles,
  type SharedFileInfo,
  selectSharedFile,
  type PublicationSelection,
} from "@/core/shared";
import { useSharing, useSnapshotList } from "@/core/shared-conversations/hooks";
import { ordinarySharedRows } from "@/core/shared-conversations/protocol";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import { cn } from "@/lib/utils";

type FileArea = Exclude<FilesPlace, "synths">;
interface FileLocation {
  place: FileArea;
  folder: string;
  filePath: string | null;
  hasFile: boolean;
  openFile: (path: string, scroll: number, count: number) => void;
  closeFile: () => void;
}
interface FileAreaProps {
  location: FileLocation;
  directFolder: boolean;
  refreshProtocol: () => unknown;
  storage: StorageObservation;
  onGlobalFailure: (refusal: StorageRefusal) => void;
}
const EMPTY_FILES: readonly never[] = [];
type StorageObservation = ReturnType<typeof useStorage>;

function useDeploymentRefusal(
  error: unknown,
  report: (refusal: StorageRefusal) => void,
) {
  useEffect(() => {
    const refusal = readStorageRefusal(error);
    if (
      refusal?.code === "storage-unavailable" &&
      STORAGE_REASONS.includes(refusal.reason as StorageReason)
    )
      report(refusal);
  }, [error, report]);
}

// Keep the search input mounted across a change of listing only after a fresh
// read admitted this location. A refusal retires the previous admission.
function useFolderAdmission(
  hasData: boolean,
  error: unknown,
  refreshProtocol: () => unknown,
) {
  const [admitted, setAdmitted] = useState(false);
  useEffect(() => {
    if (error) {
      setAdmitted(false);
      if (error instanceof FolderRouteMissing) void refreshProtocol();
    } else if (hasData) setAdmitted(true);
  }, [hasData, error, refreshProtocol]);
  return admitted;
}

function readDenied(error: unknown) {
  return (
    !!error &&
    typeof error === "object" &&
    "status" in error &&
    (error.status === 401 || error.status === 403)
  );
}

function useBusyRetry(error: unknown, refetch: () => unknown) {
  useEffect(() => {
    if (readStorageRefusal(error)?.code !== "storage-busy") return;
    const timer = setInterval(() => {
      void refetch();
    }, 5_000);
    return () => clearInterval(timer);
  }, [error, refetch]);
}

function useStorageRecovery(
  error: unknown,
  storage: StorageObservation,
  area: "files" | "shared",
  refetch: () => unknown,
) {
  const revision = useRef(storage.dataUpdatedAt);
  const retried = useRef(false);
  useEffect(() => {
    if (!error) retried.current = false;
    if (revision.current === storage.dataUpdatedAt) return;
    revision.current = storage.dataUpdatedAt;
    if (
      !retried.current &&
      readStorageRefusal(error)?.code === "storage-unavailable" &&
      storage.known &&
      storage.state !== "unavailable" &&
      (area === "shared" || storage.state === "off" || storage.own === "ready")
    ) {
      retried.current = true;
      void refetch();
    }
  }, [
    error,
    storage.known,
    storage.state,
    storage.own,
    storage.dataUpdatedAt,
    area,
    refetch,
  ]);
}

function FilesColumns({
  place,
  hasFile,
  list,
  file,
}: {
  place: FilesPlace;
  hasFile: boolean;
  list: ReactNode;
  file?: ReactNode;
}) {
  return (
    <div className="flex min-h-0 w-full flex-1">
      <div
        className={cn(
          "mx-auto flex min-h-0 min-w-0 flex-1 flex-col",
          hasFile
            ? "hidden lg:flex lg:w-[400px] lg:flex-none lg:border-r"
            : "max-w-[672px]",
        )}
      >
        <FilesTabs place={place} />
        <div
          id="files-place"
          role="tabpanel"
          aria-labelledby={`files-tab-${place}`}
          className="flex min-h-0 flex-1 flex-col"
        >
          {list}
        </div>
      </div>
      {hasFile && file}
    </div>
  );
}

function FileGone({ place, close }: { place: FileArea; close: () => void }) {
  const { locale } = useI18n();
  const copy = workspaceFilesTranslations(locale);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus({ preventScroll: true }), []);
  return (
    <div className="min-w-0 flex-1 space-y-3 p-4 sm:p-6">
      <h1 ref={heading} tabIndex={-1} className="font-semibold outline-none">
        {copy.fileGone}
      </h1>
      <Button variant="outline" onClick={close}>
        {place === "personal" ? copy.personal : copy.company}
      </Button>
    </div>
  );
}

function FileLoading() {
  const { t } = useI18n();
  return (
    <>
      <h1 className="sr-only">{t.files.pageTitle}</h1>
      <p role="status" className="p-4">
        {t.common.loading}
      </p>
    </>
  );
}

export default function FilesPage() {
  const { t, locale } = useI18n();
  const copy = workspaceFilesTranslations(locale);
  const searchParams = useSearchParams();
  const router = useRouter();
  const discovered = useStorage();
  const { user } = useAuth();
  const identity = `${user?.id ?? ""}:${user?.system_role ?? ""}`;
  const latest = useRef({ discovered, identity });
  latest.current = { discovered, identity };
  const [failure, setFailure] = useState<{
    refusal: StorageRefusal;
    observedAt: number;
    identity: string;
  } | null>(null);
  const reportFailure = useCallback((refusal: StorageRefusal) => {
    const { discovered, identity } = latest.current;
    if (!STORAGE_REASONS.includes(refusal.reason as StorageReason)) return;
    setFailure({
      refusal,
      observedAt: discovered.dataUpdatedAt ?? 0,
      identity,
    });
    void discovered.refetch?.();
  }, []);
  const storage: StorageObservation =
    failure?.identity === identity &&
    (discovered.dataUpdatedAt ?? 0) <= failure.observedAt
      ? {
          ...discovered,
          state: "unavailable",
          reason: failure.refusal.reason as StorageReason,
        }
      : discovered;
  const browserProtocol = useBrowserProtocol();
  const selected = searchParams?.get("tab");
  const place =
    selected === "shared"
      ? "shared"
      : selected === "synths"
        ? "synths"
        : "personal";
  const fileArea = place === "shared" ? "shared" : "personal";
  const file = searchParams?.get("file") ?? null;
  const filePath = file ? browserFolder(file) : null;
  const hasFile = file !== null && place !== "synths";
  const folder = browserFolder(
    searchParams?.get("folder") ?? (filePath ? parentFolder(filePath) : null),
  );
  const denied = !user || !hasCeiling(user.permissions, "threads:read");
  useRetireBrowserHistory("personal", denied);
  useRetireBrowserHistory("shared", denied);
  useDocumentTitle(t.files.pageTitle, t.pages.appName);
  const root = place === "shared" ? copy.company : copy.personal;
  const folderName = folder ? (folder.split("/").at(-1) ?? root) : root;
  const parent = folder ? parentFolder(folder) : "";
  const parentName = parent ? (parent.split("/").at(-1) ?? root) : root;
  const openFile = (path: string, scroll: number, count: number) => {
    const containingFolder = parentFolder(path);
    const href = workspaceFileHref(fileArea, containingFolder, path);
    const state = {
      fileBrowserEntry: history.state?.fileBrowserEntry,
      workspaceFilePane: !hasFile || history.state?.workspaceFilePane === true,
      workspaceFileScroll: scroll,
      workspaceFileCount: count,
      workspaceFileEnteredFromFolder: containingFolder === folder,
    };
    if (hasFile) history.replaceState(state, "", href);
    else history.pushState(state, "", href);
  };
  const closeFile = () => {
    const openedFromList = history.state?.workspaceFilePane === true;
    const dialogDepth = takeWorkspaceDialogDepth();
    if (openedFromList) {
      history.go(-1 - dialogDepth);
      return;
    }
    const toFolder = () =>
      router.replace(browserHref(fileArea, folder ?? ""), { scroll: false });
    if (dialogDepth) {
      window.addEventListener("popstate", toFolder, { once: true });
      history.go(-dialogDepth);
    } else {
      toFolder();
    }
  };
  const location: FileLocation = {
    place: fileArea,
    folder: folder ?? "",
    filePath,
    hasFile,
    openFile,
    closeFile,
  };
  const hasBackLink = hasFile || Boolean(folder);
  const loadingFolder = Boolean(folder) && !hasFile && !browserProtocol.settled;
  const backStyle =
    "control-target inline-flex min-w-0 items-center gap-1 px-2 text-sm font-semibold wrap-anywhere";
  return (
    <WorkspaceContainer className="h-full min-h-0 max-md:[--control-target-size:44px]">
      <WorkspaceHeader
        titleAsHeading
        backLink={
          hasBackLink ? (
            <>
              {hasFile && (
                <Link
                  href={browserHref(
                    fileArea,
                    filePath ? parentFolder(filePath) : location.folder,
                  )}
                  aria-label={copy.backTo(folderName)}
                  className={cn(backStyle, "lg:hidden")}
                  onClick={(event) => {
                    event.preventDefault();
                    if (
                      history.state?.workspaceFileEnteredFromFolder === false
                    ) {
                      router.replace(
                        browserHref(fileArea, parentFolder(filePath ?? "")),
                        {
                          scroll: false,
                        },
                      );
                    } else {
                      closeFile();
                    }
                  }}
                >
                  <ChevronLeftIcon className="size-4 shrink-0" aria-hidden />
                  <span>{folderName}</span>
                </Link>
              )}
              {folder ? (
                <Link
                  href={browserHref(fileArea, parent)}
                  aria-label={copy.backTo(parentName)}
                  className={cn(backStyle, hasFile && "hidden lg:inline-flex")}
                >
                  <ChevronLeftIcon className="size-4 shrink-0" aria-hidden />
                  <span>{parentName}</span>
                </Link>
              ) : (
                <span className="hidden font-semibold lg:block">
                  {t.files.pageTitle}
                </span>
              )}
            </>
          ) : undefined
        }
      />
      <WorkspaceBody>
        {hasBackLink && (denied || place === "synths" || loadingFolder) && (
          <h1 className="sr-only">
            {denied || place === "synths" ? t.files.pageTitle : folderName}
          </h1>
        )}
        {denied && place !== "synths" ? (
          <FilesColumns
            place={place}
            hasFile={false}
            list={
              <p role="alert" className="p-4">
                {t.files.loadFailed}
              </p>
            }
          />
        ) : place === "synths" ? (
          <FilesColumns
            place={place}
            hasFile={false}
            list={<WorkspaceSynthFiles />}
          />
        ) : folder === null || !browserProtocol.settled ? (
          <FilesColumns
            place={place}
            hasFile={hasFile}
            list={
              <WorkspaceFilesList
                place={place}
                folder=""
                scope={identity}
                files={EMPTY_FILES}
                filePath={filePath}
                limit={null}
                loading={folder !== null}
                missing={folder === null}
                retry={browserProtocol.refresh}
                openFile={openFile}
              />
            }
            file={
              folder === null ? (
                <FileGone place={place} close={closeFile} />
              ) : (
                <FileLoading />
              )
            }
          />
        ) : place === "shared" ? (
          <SharedFiles
            key={identity + JSON.stringify(user?.permissions) + place + folder}
            directFolder={browserProtocol.supports("shared", "folder")}
            refreshProtocol={browserProtocol.refresh}
            location={location}
            storage={storage}
            onGlobalFailure={reportFailure}
          />
        ) : (
          <MyFiles
            key={identity + JSON.stringify(user?.permissions) + place + folder}
            directFolder={browserProtocol.supports("personal", "folder")}
            refreshProtocol={browserProtocol.refresh}
            location={location}
            storage={storage}
            onGlobalFailure={reportFailure}
          />
        )}
      </WorkspaceBody>
    </WorkspaceContainer>
  );
}

function MyFiles({
  location,
  directFolder,
  refreshProtocol,
  storage,
  onGlobalFailure,
}: FileAreaProps) {
  const { folder, filePath, hasFile, openFile, closeFile } = location;
  const pluginQuery = useFrontendExtensions();
  const { t, locale } = useI18n();
  const copy = workspaceFilesTranslations(locale);
  const { user } = useAuth();
  const [searching, setSearching] = useState(false);
  const { data, error, isPending, refetch } = useMyFiles(
    directFolder && !searching ? folder : undefined,
  );
  const admitted = useFolderAdmission(!!data, error, refreshProtocol);
  useDeploymentRefusal(error, onGlobalFailure);
  useRetireBrowserHistory("personal", readDenied(error));
  useBusyRetry(error, refetch);
  useStorageRecovery(error, storage, "files", refetch);
  const publish = usePublishToShared();
  const remove = useRemoveSharedFile();
  const storageCopy = useStorageCopy("shared");
  const selection = useSpaceActionSignal(filePath ?? "");
  const sharing = useRef(false);
  const [shareFailure, setShareFailure] = useState<{
    path: string;
    text: string;
    retry: boolean;
  } | null>(null);
  const [receipt, setReceipt] = useState<{
    path: string;
    copy: SharedFileInfo | null;
    operationId: string;
    state: "shared" | "undone" | "already";
  } | null>(null);
  const undoButton = useRef<HTMLButtonElement>(null);
  const focusUndoAfterShare = useRef(false);
  const currentReceipt = receipt?.path === filePath ? receipt : null;

  const loadedFiles = data?.files ?? EMPTY_FILES;
  const rows = useMemo<BrowserRow[]>(
    () => [
      ...(data?.directories ?? []),
      ...loadedFiles.map((file) => ({ ...file, kind: "file" as const })),
    ],
    [data?.directories, loadedFiles],
  );
  const browserWords = useBrowserCopy();
  const notice = fileAreaNotice(storage, error, "files");
  const listFailure = readDenied(error)
    ? browserWords.denied
    : error
      ? copy.personalFailed
      : folder && data?.truncated && rows.length === 0
        ? browserWords.folderScanLimit
        : undefined;
  const file =
    !error && !notice
      ? rows.find(
          (row) =>
            row.kind === "file" &&
            row.path === filePath &&
            row.accessible !== false,
        )
      : undefined;
  const loading = isPending || (!data && directFolder && admitted);
  const activeFailure = shareFailure?.path === filePath ? shareFailure : null;
  const canShare =
    !!user &&
    hasCeiling(user.permissions, "threads:write") &&
    isFileFilingReady(pluginQuery);

  async function shareFile(path: string, close: () => void) {
    if (sharing.current || !canShare) return;
    const signal = selection();
    sharing.current = true;
    setShareFailure(null);
    const virtual = MY_FILES_VIRTUAL_PREFIX + "/" + path;
    try {
      const result = await publish.mutateAsync({
        path: virtual,
        folder: installedFileCollection(pluginQuery.data ?? [], {
          filepath: virtual,
          destination: "shared",
          presented: [],
        }),
      });
      if (signal.aborted) return;
      setReceipt({
        path,
        copy: result.file,
        operationId: crypto.randomUUID().replaceAll("-", ""),
        state: result.alreadyShared ? "already" : "shared",
      });
      focusUndoAfterShare.current = !result.alreadyShared;
      close();
    } catch (failure) {
      if (signal.aborted) return;
      const full = readStorageRefusal(failure)?.code === "files-full";
      setShareFailure({
        path,
        text: full
          ? storageCopy.message(failure, copy.shareFailed)
          : copy.shareFailed,
        retry: !full,
      });
    } finally {
      sharing.current = false;
    }
  }

  async function undoShare() {
    const published = currentReceipt?.copy;
    if (
      !currentReceipt ||
      !remove.enabled ||
      !published?.can_remove ||
      !published.revision ||
      !published.publication_id ||
      remove.isPending
    )
      return;
    const signal = selection();
    try {
      await remove.mutateAsync({
        selection: {
          path: published.path,
          name: published.name,
          can_remove: true,
          revision: published.revision,
          publication_id: published.publication_id,
        },
        operationId: currentReceipt.operationId,
      });
      if (!signal.aborted) setReceipt({ ...currentReceipt, state: "undone" });
    } catch (failure) {
      if (!signal.aborted)
        toast.error(storageCopy.message(failure, t.shared.removeFailed));
    }
  }

  function shareActions(close: () => void) {
    if (!file) return null;
    return (
      <div className="space-y-2">
        <Button
          variant="outline"
          className="h-auto w-full justify-start py-2 text-left whitespace-normal"
          disabled={publish.isPending || !!activeFailure}
          onClick={() => void shareFile(file.path, close)}
        >
          <UsersIcon aria-hidden />
          <span className="min-w-0 wrap-anywhere">
            {t.shared.shareWithEveryone}
            <span className="text-muted-foreground mt-1 block text-sm font-normal">
              {copy.shareDetail}
            </span>
          </span>
        </Button>
        {activeFailure && (
          <div
            className="bg-bad-bg text-bad flex min-w-0 items-start gap-2 rounded-lg p-3 text-sm"
            role="alert"
          >
            <TriangleAlertIcon className="mt-0.5 size-4 shrink-0" aria-hidden />
            <p className="min-w-0 wrap-anywhere">{activeFailure.text}</p>
            {activeFailure.retry && (
              <Button
                variant="outline"
                disabled={publish.isPending}
                onClick={() => void shareFile(file.path, close)}
              >
                {copy.tryAgain}
              </Button>
            )}
          </div>
        )}
      </div>
    );
  }
  const canUndo =
    remove.enabled &&
    currentReceipt?.copy?.can_remove &&
    currentReceipt.copy.publication_id &&
    currentReceipt.copy.revision;
  const inlineNotice =
    currentReceipt &&
    (currentReceipt.state === "shared" ? (
      <StatusBlock
        kind="kept"
        role="status"
        title={t.returnedFile.shared}
        action={
          canUndo ? (
            <Button
              ref={undoButton}
              variant="outline"
              disabled={remove.isPending}
              onClick={() => void undoShare()}
            >
              {t.shared.undo}
            </Button>
          ) : undefined
        }
      >
        <p>{t.returnedFile.sharedDetail}</p>
      </StatusBlock>
    ) : (
      <p role="status" className="bg-ok-bg text-ok rounded-xl p-3 text-sm">
        {currentReceipt.state === "undone"
          ? copy.undone
          : t.shared.alreadyShared(file?.name ?? "")}
      </p>
    ));
  const scope = JSON.stringify([
    user?.id,
    user?.system_role,
    user?.permissions,
    "personal",
  ]);
  return (
    <FilesColumns
      place="personal"
      hasFile={hasFile}
      list={
        <WorkspaceFilesList
          place="personal"
          folder={folder}
          folderIsPageHeading={!!folder && !hasFile}
          scope={scope}
          files={rows}
          filePath={filePath}
          limit={data?.truncated ? data.count : null}
          loading={loading}
          missing={
            !!data &&
            (directFolder
              ? !!data.folderMissing
              : !!folder &&
                !data.truncated &&
                !rows.some((row) => row.path.startsWith(folder + "/")))
          }
          failure={listFailure}
          notice={notice && <FilesStateNotice refusal={notice} />}
          searchMode={directFolder ? searching : undefined}
          setSearchMode={directFolder ? setSearching : undefined}
          retry={() => void refetch()}
          openFile={openFile}
        />
      }
      file={
        file ? (
          <WorkspaceFileDetail
            key={file.path}
            file={file}
            place="personal"
            onClose={closeFile}
            previewHref={workspaceFileHref("personal", folder, file.path)}
            onGlobalFailure={onGlobalFailure}
            notice={inlineNotice}
            onActionsCloseAutoFocus={(event) => {
              if (!focusUndoAfterShare.current) return;
              focusUndoAfterShare.current = false;
              if (undoButton.current) {
                event.preventDefault();
                undoButton.current.focus({ preventScroll: true });
              }
            }}
            actions={canShare ? shareActions : undefined}
            working={publish.isPending}
          />
        ) : loading ? (
          <FileLoading />
        ) : (
          <FileGone place="personal" close={closeFile} />
        )
      }
    />
  );
}

function SharedFiles({
  location,
  directFolder,
  refreshProtocol,
  storage,
  onGlobalFailure,
}: FileAreaProps) {
  const { folder, filePath, hasFile, openFile, closeFile } = location;
  const { t, locale } = useI18n();
  const copy = workspaceFilesTranslations(locale);
  const { user } = useAuth();
  const [searching, setSearching] = useState(false);
  const { data, error, isPending, refetch } = useSharedFiles(
    directFolder && !searching ? folder : undefined,
  );
  const admitted = useFolderAdmission(!!data, error, refreshProtocol);
  useDeploymentRefusal(error, onGlobalFailure);
  useRetireBrowserHistory("shared", readDenied(error));
  useBusyRetry(error, refetch);
  useStorageRecovery(error, storage, "shared", refetch);
  const removeFile = useRemoveSharedFile();
  const [pendingRemove, setPendingRemove] = useState<
    | (PublicationSelection & { operationId: string; file: SharedFileInfo })
    | null
  >(null);
  const captureSelection = useSpaceActionSignal(filePath ?? "");
  const cancel = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [focusAfterRemove, setFocusAfterRemove] = useState<
    string | undefined
  >();
  useLayoutEffect(() => {
    if (pendingRemove) cancel.current?.focus({ preventScroll: true });
  }, [pendingRemove]);
  const eligible = (file: SharedFileInfo) =>
    removeFile.enabled &&
    file.can_remove &&
    ((typeof file.publication_id === "string" &&
      file.publication_id.length > 0) ||
      (file.publication_id === null && user?.system_role === "admin"));
  const pick = async (file: SharedFileInfo) => {
    if (!eligible(file)) return;
    const signal = captureSelection();
    try {
      const selection = await selectSharedFile(file.path, signal);
      if (signal.aborted) return;
      if (
        selection.path !== file.path ||
        !selection.can_remove ||
        !selection.revision ||
        selection.publication_id !== file.publication_id
      ) {
        toast.error(copy.removeFailed(file.name));
        void refetch();
        return;
      }
      setPendingRemove({
        ...selection,
        operationId: crypto.randomUUID().replaceAll("-", ""),
        file,
      });
    } catch (failure) {
      if (!signal.aborted) {
        removeFile.refused(failure);
        toast.error(copy.removeFailed(file.name));
      }
    }
  };
  const sharing = useSharing();
  const canReadSnapshots =
    sharing.can("read") && !!data && !error && storage.state !== "unavailable";
  const snapshots = useSnapshotList(canReadSnapshots, sharing.scope);
  const fold = canReadSnapshots && !snapshots.isError && !!snapshots.data;
  const loadedFiles = useMemo(
    () => ordinarySharedRows(data?.files ?? EMPTY_FILES, fold),
    [data?.files, fold],
  );
  const rows = useMemo<(BrowserRow & Partial<SharedFileInfo>)[]>(
    () => [
      ...(data?.directories ?? []),
      ...loadedFiles.map((file) => ({ ...file, kind: "file" as const })),
    ],
    [data?.directories, loadedFiles],
  );
  const browserWords = useBrowserCopy();
  const notice = fileAreaNotice(storage, error, "shared");
  const listFailure = readDenied(error)
    ? browserWords.denied
    : error
      ? copy.sharedFailed
      : folder && data?.truncated && rows.length === 0
        ? browserWords.folderScanLimit
        : undefined;
  const loading = isPending || (!data && directFolder && admitted);
  const file =
    !notice && !error
      ? (loadedFiles.find((row) => row.path === filePath) ??
        (pendingRemove?.path === filePath ? pendingRemove.file : undefined))
      : undefined;
  const publisherByPath = new Map(
    loadedFiles.map((row) => [row.path, row] as const),
  );
  const publisher = (path: string) => {
    const source = publisherByPath.get(path);
    if (!source) return undefined;
    if (
      source.published_by_id === user?.id ||
      (source.published_by_id === undefined &&
        source.published_by === user?.email)
    )
      return "";
    return source.published_by;
  };
  const fileOwner = file ? (publisher(file.path) ?? null) : null;
  const when = file?.published_at ? new Date(file.published_at) : null;
  const day =
    when && Number.isFinite(when.getTime())
      ? displayFileDay(when, locale, copy)
      : null;
  const audience = [
    copy.sharedFileAudience,
    fileOwner === null
      ? copy.sharedByNobody
      : day
        ? copy.sharedByWhen(
            fileOwner === "" ? t.people.youInline : fileOwner,
            day,
          )
        : null,
  ]
    .filter(Boolean)
    .join(" ");
  const scope = JSON.stringify([
    user?.id,
    user?.system_role,
    user?.permissions,
    "shared",
  ]);
  async function confirmRemove(close: () => void) {
    if (!pendingRemove || !removeFile.enabled || removeFile.isPending) return;
    const controls = Array.from(
      list.current?.querySelectorAll<HTMLAnchorElement>(
        "[data-file-control]",
      ) ?? [],
    );
    const index = controls.findIndex(
      (control) => control.dataset.fileControl === pendingRemove.path,
    );
    const next =
      index >= 0 ? (controls[index + 1] ?? controls[index - 1]) : undefined;
    const signal = captureSelection();
    try {
      await removeFile.mutateAsync({
        selection: pendingRemove,
        operationId: pendingRemove.operationId,
      });
      if (signal.aborted) return;
      setFocusAfterRemove(next?.dataset.fileControl ?? "");
      toast.success(t.shared.removed(pendingRemove.name));
      closeFile();
    } catch {
      if (signal.aborted) return;
      close();
      toast.error(copy.removeFailed(pendingRemove.name));
    }
  }
  const confirmation = pendingRemove
    ? {
        title: copy.removeTitle,
        description: pendingRemove.name,
        body: (close: () => void) => (
          <div className="space-y-3">
            <p>
              {day && fileOwner !== null && (
                <>
                  {fileOwner === ""
                    ? copy.youSharedOn(day)
                    : copy.sharedByWhen(fileOwner, day)}{" "}
                </>
              )}
              {copy.removeImpact}
            </p>
            <p>
              {fileOwner === "" ? copy.ownCopyStays : copy.noOwnCopiesChange}
            </p>
            <div className="flex flex-wrap justify-end gap-2">
              <Button
                ref={cancel}
                className="max-md:flex-1"
                variant="outline"
                onClick={close}
                disabled={removeFile.isPending}
              >
                {t.common.cancel}
              </Button>
              <Button
                className="max-md:flex-1"
                variant="destructive"
                disabled={removeFile.isPending || !removeFile.enabled}
                onClick={() => void confirmRemove(close)}
              >
                {removeFile.isPending ? t.shared.removing : t.shared.remove}
              </Button>
            </div>
          </div>
        ),
      }
    : undefined;
  return (
    <FilesColumns
      place="shared"
      hasFile={hasFile}
      list={
        <div ref={list} className="flex min-h-0 flex-1 flex-col">
          <WorkspaceFilesList
            place="shared"
            folder={folder}
            folderIsPageHeading={!!folder && !hasFile}
            scope={scope}
            files={rows}
            filePath={filePath}
            limit={data?.truncated ? data.count : null}
            loading={loading}
            missing={
              !!data &&
              (directFolder
                ? !!data.folderMissing
                : !!folder &&
                  !data.truncated &&
                  !rows.some((row) => row.path.startsWith(folder + "/")))
            }
            failure={listFailure}
            notice={
              notice && <FilesStateNotice refusal={notice} area="shared" />
            }
            searchMode={directFolder ? searching : undefined}
            setSearchMode={directFolder ? setSearching : undefined}
            retry={() => void refetch()}
            openFile={openFile}
            focusAfterRemove={focusAfterRemove}
            onRemovalFocus={() => setFocusAfterRemove(undefined)}
            related={(query) =>
              canReadSnapshots &&
              (!folder || query.trim() !== "") && (
                <ConversationGroup listing={snapshots} filter={query} />
              )
            }
            publisher={publisher}
          />
        </div>
      }
      file={
        file ? (
          <WorkspaceFileDetail
            key={file.path}
            file={{ ...file, kind: "file" }}
            place="shared"
            onClose={closeFile}
            previewHref={workspaceFileHref("shared", folder, file.path)}
            onGlobalFailure={onGlobalFailure}
            audience={audience}
            allowKindActions={eligible(file) || fileOwner === ""}
            working={removeFile.isPending}
            onActionsDismiss={() => setPendingRemove(null)}
            confirmation={confirmation}
            actions={
              eligible(file)
                ? () => (
                    <Button
                      variant="outline"
                      className="h-auto w-full flex-col items-start py-2 text-left whitespace-normal"
                      onClick={() => void pick(file)}
                    >
                      {copy.remove}
                      {fileOwner === "" && day && (
                        <span className="text-muted-foreground text-sm font-normal">
                          {copy.youSharedOn(day)}
                        </span>
                      )}
                    </Button>
                  )
                : undefined
            }
          />
        ) : loading ? (
          <FileLoading />
        ) : (
          <FileGone place="shared" close={closeFile} />
        )
      }
    />
  );
}

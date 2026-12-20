"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ChevronLeftIcon } from "lucide-react";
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
import { DialogFooter } from "@/components/ui/dialog";
import { takeWorkspaceDialogDepth } from "@/components/ui/dialog-history";
import { StatusBlock } from "@/components/ui/status-block";
import { FilesStateNotice } from "@/components/workspace/chats/files-state-notice";
import { useBrowserCopy } from "@/components/workspace/file-browser/copy";
import { WorkspaceFileDetail } from "@/components/workspace/file-browser/workspace-file-detail";
import {
  displayFileDay,
  FilesTabs,
  FileRowsLoading,
  WorkspaceFilesList,
  workspaceFileHref,
  type FilesPlace,
} from "@/components/workspace/file-browser/workspace-files-list";
import { WorkspacePersonalFileDetail } from "@/components/workspace/file-browser/workspace-personal-file-detail";
import { WorkspaceSynthFiles } from "@/components/workspace/file-browser/workspace-synth-files";
import {
  usePersonName,
  usePersonNames,
} from "@/components/workspace/person-name";
import {
  SharedConversationsShortcut,
  SharedConversationRows,
} from "@/components/workspace/shared-conversations/group";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { useAuth } from "@/core/auth/AuthProvider";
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
import {
  fileAreaNotice,
  readStorageRefusal,
  type StorageRefusal,
} from "@/core/file-areas/storage-state";
import { FolderRouteMissing } from "@/core/file-areas/workspace-folder";
import {
  MY_FILES_QUERY_KEY,
  MyFilesRequestError,
  useMyFiles,
  usePersonalFileSelection,
} from "@/core/files";
import { useI18n } from "@/core/i18n/hooks";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";
import {
  removeSharedFile,
  SHARED_FILES_QUERY_KEY,
  useRemoveSharedFile,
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
    <div className="lg:bg-background min-w-0 flex-1 space-y-3 p-4 sm:p-6">
      <h1 ref={heading} tabIndex={-1} className="font-semibold outline-none">
        {copy.fileGone}
      </h1>
      <Button variant="outline" onClick={close}>
        {place === "personal" ? copy.personal : copy.company}
      </Button>
    </div>
  );
}

function FileStateHeading() {
  const { t } = useI18n();
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus({ preventScroll: true });
  }, []);
  return (
    <h1 ref={heading} tabIndex={-1} className="sr-only">
      {t.files.pageTitle}
    </h1>
  );
}

function FileLoading() {
  const { t } = useI18n();
  return (
    <>
      <h1 className="sr-only">{t.files.pageTitle}</h1>
      <div className="lg:bg-background min-h-0 flex-1 overflow-hidden p-4">
        <FileRowsLoading />
      </div>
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
                place === "personal" ? (
                  <div className="min-w-0 flex-1 space-y-3 p-4">
                    <FileStateHeading />
                    <p role="alert">{copy.factsFailed}</p>
                    <Button variant="outline" onClick={closeFile}>
                      {copy.personal}
                    </Button>
                  </div>
                ) : (
                  <FileGone place={place} close={closeFile} />
                )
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
  const list = useRef<HTMLDivElement>(null);
  const [deleted, setDeleted] = useState<string | null>(null);
  const [focusAfterDelete, setFocusAfterDelete] = useState<string>();
  const { data, error, isPending, refetch } = useMyFiles(
    directFolder && !searching ? folder : undefined,
  );
  const admitted = useFolderAdmission(!!data, error, refreshProtocol);
  useDeploymentRefusal(error, onGlobalFailure);
  const denied = readDenied(error);
  useRetireBrowserHistory("personal", denied);
  useBusyRetry(error, refetch);
  useStorageRecovery(error, storage, "files", refetch);
  const loadedFiles = data?.files ?? EMPTY_FILES;
  useEffect(() => {
    if (deleted && data && !loadedFiles.some((file) => file.path === deleted))
      setDeleted(null);
  }, [data, deleted, loadedFiles]);

  function onDeleted(file: BrowserRow) {
    const controls = Array.from(
      list.current?.querySelectorAll<HTMLAnchorElement>(
        "[data-file-control]",
      ) ?? [],
    );
    const index = controls.findIndex(
      (control) => control.dataset.fileControl === file.path,
    );
    const next =
      index >= 0 ? (controls[index + 1] ?? controls[index - 1]) : undefined;
    setDeleted(file.path);
    setFocusAfterDelete(next?.dataset.fileControl ?? "");
    toast.success(t.files.deleted(file.name));
    closeFile();
  }
  const rows = useMemo<BrowserRow[]>(
    () => [
      ...(data?.directories ?? []),
      ...loadedFiles.map((file) => ({ ...file, kind: "file" as const })),
    ],
    [data?.directories, loadedFiles],
  );
  const browserWords = useBrowserCopy();
  const notice = fileAreaNotice(storage, error, "files");
  const listFailure = denied
    ? browserWords.denied
    : error
      ? copy.personalFailed
      : folder && data?.truncated && rows.length === 0
        ? browserWords.folderScanLimit
        : undefined;
  const protocol = useBrowserProtocol();
  const blocked = !!notice || denied;
  const listed = rows.find(
    (row) => row.kind === "file" && row.path === filePath,
  );
  // List failures cannot retire an independently authorized selection.
  // Explicit refusals and changes of identity, folder or path still do.
  const retained = useRef<BrowserRow | undefined>(undefined);
  const previous =
    retained.current?.path === filePath ? retained.current : undefined;
  const selectable =
    (admitted || !!data || !!previous) &&
    !!filePath &&
    !blocked &&
    listed?.accessible !== false &&
    protocol.supports("personal", "select");
  const selection = usePersonalFileSelection(selectable ? filePath : undefined);
  const selectionNotice = readStorageRefusal(selection.error);
  useBusyRetry(selection.error, selection.refetch);
  useStorageRecovery(selection.error, storage, "files", selection.refetch);
  const restriction = notice ?? selectionNotice;
  function retryList() {
    if (restriction) void refreshProtocol();
    if (selectionNotice) void selection.refetch();
    void refetch();
  }
  const deniedSelection = readDenied(selection.error);
  const gone =
    selection.error instanceof MyFilesRequestError &&
    selection.error.status === 404 &&
    [
      "Resource or file is unavailable",
      "File or folder is unavailable",
    ].includes(selection.error.message);
  const file =
    blocked ||
    selectionNotice ||
    deniedSelection ||
    gone ||
    listed?.accessible === false
      ? undefined
      : (listed ?? selection.data ?? previous);
  useEffect(() => {
    retained.current = file;
  }, [file]);
  const updateFailed = !!error && !blocked && !!file;
  const updateNotice = updateFailed && (
    <StatusBlock
      kind="failed"
      role="alert"
      title={copy.updateFailed}
      action={
        <Button variant="outline" onClick={() => void refetch()}>
          {copy.tryAgain}
        </Button>
      }
    />
  );
  const loading = isPending || (!data && directFolder && admitted);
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
        <div ref={list} className="flex min-h-0 flex-1 flex-col">
          {data && updateNotice}
          <WorkspaceFilesList
            key={denied ? "denied" : "active"}
            denied={denied}
            place="personal"
            folder={folder}
            folderIsPageHeading={!!folder && !hasFile}
            scope={scope}
            files={deleted ? rows.filter((row) => row.path !== deleted) : rows}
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
            failure={
              updateFailed
                ? data
                  ? undefined
                  : copy.updateFailed
                : listFailure
            }
            notice={notice && <FilesStateNotice refusal={notice} />}
            searchMode={directFolder ? searching : undefined}
            setSearchMode={directFolder ? setSearching : undefined}
            retry={retryList}
            openFile={openFile}
            focusAfterRemove={focusAfterDelete}
            onRemovalFocus={() => setFocusAfterDelete(undefined)}
          />
        </div>
      }
      file={
        restriction ? (
          <>
            <FileStateHeading />
            <div
              className={cn(
                "min-w-0 flex-1 space-y-3 overflow-y-auto p-4",
                notice && "lg:hidden",
              )}
            >
              <FilesStateNotice refusal={restriction} />
              <Button variant="outline" onClick={retryList}>
                {copy.tryAgain}
              </Button>
            </div>
          </>
        ) : gone ? (
          <FileGone place="personal" close={closeFile} />
        ) : file ? (
          <WorkspacePersonalFileDetail
            key={file.path}
            file={file}
            selection={selection}
            updateNotice={
              updateFailed && <div className="lg:hidden">{updateNotice}</div>
            }
            folder={folder}
            close={closeFile}
            onDeleted={onDeleted}
            onGlobalFailure={onGlobalFailure}
            pluginQuery={pluginQuery}
          />
        ) : !blocked && (selectable ? selection.isPending : loading) ? (
          <FileLoading />
        ) : (
          <div className="min-w-0 flex-1 p-4">
            <FileStateHeading />
            <StatusBlock
              kind="failed"
              role="alert"
              title={
                deniedSelection || denied
                  ? browserWords.denied
                  : copy.factsFailed
              }
              action={
                <Button
                  variant="outline"
                  onClick={() =>
                    void (selectable ? selection.refetch() : refetch())
                  }
                >
                  {copy.tryAgain}
                </Button>
              }
            />
          </div>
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
  const client = useQueryClient();
  const protocol = useBrowserProtocol();
  const ordinaryRemove =
    protocol.ordinary &&
    protocol.supports("shared", "remove") &&
    !!user &&
    hasCeiling(user.permissions, "threads:delete");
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
  const [ordinaryPending, setOrdinaryPending] = useState(false);
  const removing = ordinaryPending || removeFile.isPending;
  const canRemove = ordinaryRemove || removeFile.enabled;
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
    canRemove &&
    file.can_remove &&
    (file.published_by_id !== null || user?.system_role === "admin") &&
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
  // The direct folder response describes immediate children only. Hide a
  // directory only when the complete flat list proves every descendant
  // belongs to a conversation. An incomplete or failed read proves nothing.
  const verifyFolders =
    fold &&
    !!data?.directories?.length &&
    !!snapshots.data?.conversations.length;
  const inventory = useSharedFiles(undefined, verifyFolders);
  const complete =
    verifyFolders && inventory.isSuccess && inventory.data.truncated === false
      ? inventory.data.files
      : undefined;
  const loadedFiles = useMemo(
    () => ordinarySharedRows(data?.files ?? EMPTY_FILES, fold),
    [data?.files, fold],
  );
  const rows = useMemo<(BrowserRow & Partial<SharedFileInfo>)[]>(
    () => [
      ...(data?.directories ?? []).filter((directory) => {
        if (!complete) return true;
        let marked = false;
        for (const entry of complete) {
          if (!entry.path.startsWith(directory.path + "/")) continue;
          if (!entry.snapshot_publication_id) return true;
          marked = true;
        }
        return !marked;
      }),
      ...loadedFiles.map((file) => ({ ...file, kind: "file" as const })),
    ],
    [data?.directories, loadedFiles, complete],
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
  const recordedName = usePersonName(file?.published_by_id ?? "", true);
  const sentenceName = usePersonName(file?.published_by_id ?? "", "sentence");
  const publisher = (path: string) => {
    const row = publisherByPath.get(path);
    if (!row || row.published_by_id !== undefined) return undefined;
    if (row.published_by && row.published_by === user?.email)
      return t.people.youInline;
    return row.published_by ? t.people.unknown : undefined;
  };
  const fileOwner = file?.published_by_id
    ? (recordedName ?? "…")
    : file
      ? publisher(file.path)
      : undefined;
  const ownFile =
    !!file &&
    !!user &&
    (file.published_by_id === user.id ||
      (file.published_by_id === undefined && file.published_by === user.email));
  const when = file?.published_at ? new Date(file.published_at) : null;
  const day =
    when && Number.isFinite(when.getTime())
      ? displayFileDay(when, locale, copy)
      : null;
  const audience = [
    copy.sharedFileAudience,
    fileOwner === undefined
      ? copy.sharedByNobody
      : day
        ? copy.sharedByWhen(fileOwner, day)
        : copy.sharedBy(fileOwner),
  ]
    .filter(Boolean)
    .join(" ");
  const questionDay = pendingRemove?.published_at
    ? displayFileDay(new Date(pendingRemove.published_at), locale, copy)
    : day;
  const scope = JSON.stringify([
    user?.id,
    user?.system_role,
    user?.permissions,
    "shared",
  ]);
  async function confirmRemove(close: () => void) {
    if (!pendingRemove || !canRemove || removing) return;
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
      if (ordinaryRemove) {
        setOrdinaryPending(true);
        await removeSharedFile(
          pendingRemove.path,
          pendingRemove.publication_id,
          signal,
        );
        void client.invalidateQueries({ queryKey: SHARED_FILES_QUERY_KEY });
        void client.invalidateQueries({ queryKey: MY_FILES_QUERY_KEY });
        void client.invalidateQueries({ queryKey: ["file-browser"] });
      } else {
        await removeFile.mutateAsync({
          selection: pendingRemove,
          operationId: pendingRemove.operationId,
        });
      }
      if (signal.aborted) return;
      setFocusAfterRemove(next?.dataset.fileControl ?? "");
      toast.success(t.shared.removed(pendingRemove.name));
      closeFile();
    } catch {
      if (signal.aborted) return;
      close();
      toast.error(copy.removeFailed(pendingRemove.name));
    } finally {
      if (!signal.aborted) setOrdinaryPending(false);
    }
  }

  const conversations = snapshots.isError
    ? []
    : (snapshots.data?.conversations ?? []);
  const conversationPublishers = usePersonNames(
    conversations.flatMap((row) =>
      row.publisher_id ? [row.publisher_id] : [],
    ),
    true,
  );
  const relatedConversations: React.ComponentProps<
    typeof WorkspaceFilesList
  >["related"] = (filter) => {
    if (!folder && snapshots.isError) {
      return {
        content: (
          <StatusBlock
            kind="failed"
            role="alert"
            className="mb-3"
            title={copy.sharedConversationListFailed}
            action={
              <Button
                variant="outline"
                onClick={() => void snapshots.refetch()}
              >
                {copy.tryAgain}
              </Button>
            }
          />
        ),
        ...(rows.length === 0 && { hasMatches: true }),
      };
    }

    const query = filter.trim().toLocaleLowerCase(locale);
    if (query) {
      const found = conversations.filter((row) =>
        row.title.toLocaleLowerCase(locale).includes(query),
      );
      return found.length
        ? {
            hasMatches: true,
            content: (
              <section className="mb-4 space-y-2">
                <h2 className="font-semibold">{copy.sharedConversations}</h2>
                <SharedConversationRows
                  rows={found}
                  publisherNames={conversationPublishers}
                />
              </section>
            ),
          }
        : undefined;
    }
    if (!folder && snapshots.data && !conversations.length && !rows.length) {
      return {
        content: null,
        hideTools: true,
        empty: (
          <div className="space-y-2 pt-4">
            <p className="font-semibold">{copy.sharedEmpty}</p>
            <p>{copy.sharedEmptyHint}</p>
          </div>
        ),
      };
    }
    if (!conversations.length || folder) return undefined;
    return {
      content: (
        <SharedConversationsShortcut
          count={snapshots.data?.truncated ? undefined : conversations.length}
        />
      ),
      empty: (
        <p className="text-muted-foreground border-t py-3 text-sm">
          {copy.noSharedFiles}
        </p>
      ),
    };
  };

  const confirmation = pendingRemove
    ? {
        title: copy.removeTitle,
        description: pendingRemove.name,
        emphasizedDescription: true,
        body: (close: () => void) => (
          <>
            <div className="space-y-3 text-[15px] leading-6 wrap-anywhere">
              <p>
                {questionDay && fileOwner && (
                  <>
                    {ownFile
                      ? copy.youSharedOn(questionDay)
                      : copy.sharedByOn(
                          file?.published_by_id
                            ? (sentenceName ?? fileOwner)
                            : fileOwner,
                          questionDay,
                        )}{" "}
                  </>
                )}
                {copy.removeImpact}
              </p>
              <p>{ownFile ? copy.ownCopyStays : copy.noOwnCopiesChange}</p>
            </div>
            <DialogFooter className="-mx-[var(--dialog-padding)] border-t px-[var(--dialog-padding)] max-md:flex-nowrap max-md:*:flex-1">
              <Button
                ref={cancel}
                variant="outline"
                onClick={close}
                disabled={removing}
              >
                {t.common.cancel}
              </Button>
              <Button
                variant="outline"
                className="border-bad text-bad hover:text-bad"
                disabled={removing || !canRemove}
                onClick={() => void confirmRemove(close)}
              >
                {removing ? t.shared.removing : t.shared.remove}
              </Button>
            </DialogFooter>
          </>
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
            loading={
              loading ||
              (canReadSnapshots &&
                snapshots.isPending &&
                (rows.length === 0 || !!data?.directories?.length)) ||
              (verifyFolders && inventory.isPending)
            }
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
            related={canReadSnapshots ? relatedConversations : undefined}
            relatedPending={canReadSnapshots && snapshots.isPending}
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
            allowKindActions={eligible(file) || ownFile}
            working={removing}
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
                      {ownFile && day && (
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

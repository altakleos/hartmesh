"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Plus,
  Upload,
  FolderPlus,
  Pencil,
  FolderInput,
  Trash2,
  MessageSquare,
  FilePenLine,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogTrigger,
  DialogContent,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { closeWorkspaceDialogThen } from "@/components/ui/dialog-history";
import { Input } from "@/components/ui/input";
import { useBrowserCopy } from "@/components/workspace/file-browser/copy";
import { BrowserLocations } from "@/components/workspace/file-browser/locations";
import { WorkspaceFileDetail } from "@/components/workspace/file-browser/workspace-file-detail";
import {
  WorkspaceFilesList,
  displayFileDay,
  fileKind,
} from "@/components/workspace/file-browser/workspace-files-list";
import { usePersonName } from "@/components/workspace/person-name";
import {
  changeAgentFile,
  type AgentFileAction,
} from "@/core/agent-instances/agent-files";
import * as api from "@/core/agent-instances/api";
import { downloadAgentURL } from "@/core/agent-instances/file-reads";
import {
  fileOutcome,
  unansweredWrite,
} from "@/core/agent-instances/file-status";
import { useHomeFileTransfers } from "@/core/agent-instances/home-transfers";
import { agentBlock, hasCeiling } from "@/core/agent-instances/presentation";
import {
  pausedRefusal,
  type RefusalReader,
} from "@/core/agent-instances/refusals";
import {
  changesOf,
  copyFromLibrary,
  removeMineFromLibrary,
  RepeatableOperation,
  type LibraryFile,
} from "@/core/agent-instances/synth-files";
import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances } from "@/core/features";
import { browserFolder, browserHref } from "@/core/file-areas/browser";
import { useRetireBrowserHistory } from "@/core/file-areas/browser-history";
import {
  useBrowserProtocol,
  readAgentFolder,
  agentBrowserURL,
} from "@/core/file-areas/browser-protocol";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useI18n } from "@/core/i18n/hooks";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";
import { StorageRequestError } from "@/core/spaces/api";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import { AgentTransferRow } from "./agent-file-transfer";
import { AgentAvailabilityNotice } from "./agent-header";
import { AgentTextEditor } from "./agent-text-editor";
import { useSynthConversations } from "./conversations-tab";
import { CopyToMyFilesButton } from "./copy-to-my-files";
import {
  FileOperationNotice,
  PendingFileChange,
} from "./file-operation-notice";
import {
  FileRecoveryNotice,
  useFileRecovery,
  WaitingForChange,
} from "./file-recovery-notice";
import { AgentFileRefusal } from "./file-refusal";
import { enterFileView, coverWorkspace } from "./file-view";

const isBusy = (error: unknown) =>
  error instanceof StorageRequestError && error.reason === "storage-busy";
const lostAccess = (error: unknown) =>
  error instanceof StorageRequestError &&
  (error.status === 403 || error.status === 404);
const validName = (name: string) =>
  !!name.trim() && name !== "." && name !== ".." && !/[\\/\p{Cc}]/u.test(name);

type Change = { file: LibraryFile; action: "rename" | "move" | "remove" };

/** Everyone with access reads the library; its owner changes it. */
export function LibraryFiles({
  instance,
  reader,
  initialFolder,
  changed,
}: {
  instance: SynthDetail;
  reader: RefusalReader;
  initialFolder?: string;
  changed?: () => void;
}) {
  const { user } = useAuth();

  const words = useBrowserCopy();
  const protocol = useBrowserProtocol();
  const { t } = useI18n();
  const copy = t.agentInstances.files;
  const feature = useAgentInstances();
  const client = useQueryClient();
  const owner = isOwner(instance);
  const qualified =
    protocol.supports("agent", "folder") &&
    protocol.supports("agent", "content");
  const path = browserFolder(initialFolder ?? "");
  const input = useRef<HTMLInputElement>(null);
  const inputId = useId();
  const [drag, setDrag] = useState(false);
  const key = [
    "file-browser",
    user?.id,
    user?.system_role,
    user?.permissions,
    instance.id,
    instance.generation,
    instance.access,
  ];
  const files = useQuery({
    queryKey: [...key, "files", path],
    queryFn: ({ signal }) => {
      const deadline = AbortSignal.any([signal, AbortSignal.timeout(20_000)]);
      return awaitAbortable(
        readAgentFolder(instance.id, path ?? "", deadline),
        deadline,
      );
    },
    enabled: qualified && path !== null,
    retry: false,
    staleTime: 0,
    refetchInterval: (query) => (isBusy(query.state.error) ? 3000 : false),
  });
  useRetireBrowserHistory("agent:" + instance.id, lostAccess(files.error));
  const block = agentBlock(instance, feature);
  const paused = instance.status !== "active";
  const ceiling = hasCeiling(user?.permissions, "agents:write");
  const writable = owner && ceiling && !paused && !block;
  const recovery = useFileRecovery(instance.id);
  const changes = changesOf(recovery.operations, {
    place: "library",
    owner,
    moving: isBusy(files.error),
  });
  function refresh() {
    void client.invalidateQueries({ queryKey: key });
    void recovery.refetch();
    changed?.();
  }
  const transfers = useHomeFileTransfers({
    instance,
    accessDenied: lostAccess(files.error),
    folder: path ?? "",
    enabled: writable,
  });
  const library = t.synths.library;
  const { locale } = useI18n();
  const ownerName = usePersonName(instance.owner_id ?? "") ?? "…";
  const positioned = useRef(false);
  useEffect(() => {
    if (
      positioned.current ||
      !files.data ||
      new URLSearchParams(location.search).has("file")
    )
      return;
    positioned.current = true;
    const list = document.querySelector("[data-file-list-scroll]");
    const rows = list?.querySelectorAll(
      "[data-file-control]:not([data-folder])",
    );
    const last = rows?.[Math.min(rows.length, 3) - 1];
    if (
      ((last ?? list)?.getBoundingClientRect().bottom ?? 0) > window.innerHeight
    ) {
      document
        .querySelector<HTMLElement>('[role="tablist"]')
        ?.scrollIntoView?.({ block: "start" });
      last?.scrollIntoView?.({ block: "nearest" });
    }
  }, [files.data]);
  const [adding, setAdding] = useState(false);
  const [selected, select] = useState<string | null>(() =>
    new URLSearchParams(location.search).get("file"),
  );
  const [afterRemoval, focusRow] = useState<string>();
  const [folderMenu, showFolderMenu] = useState<LibraryFile>();
  useEffect(() => {
    function restore() {
      select(new URLSearchParams(location.search).get("file"));
    }
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, []);
  function showFile(next: string | null, replace = false) {
    const u = new URL(location.href);
    if (next) u.searchParams.set("file", next);
    else u.searchParams.delete("file");
    if (enterFileView(u, "file", !!next, replace)) select(next);
  }
  const [editor, setEditor] = useState<LibraryFile>();
  const detail = useRef<HTMLDivElement>(null);
  const returnToMenu = useRef<string | null>(null);
  // The newly saved copy appears only after the directory refresh completes.
  useEffect(() => {
    if (editor || !selected || returnToMenu.current !== selected) return;
    const button =
      detail.current?.querySelector<HTMLButtonElement>("[data-file-more]");
    if (!button) return;
    const frame = requestAnimationFrame(() => {
      if (!button.isConnected) return;
      button.focus({ preventScroll: true });
      returnToMenu.current = null;
    });
    return () => cancelAnimationFrame(frame);
  }, [editor, selected, files.data]);
  const [checks, setChecks] = useState<{ id: string; file: string }[]>([]);
  const [uncertain, setUncertain] = useState<string>();
  function observe(id: string, file: string) {
    setChecks((previous) => [
      ...previous.filter((item) => item.id !== id),
      { id, file },
    ]);
  }
  const [creating, setCreating] = useState(false);
  const [change, setChange] = useState<Change>();
  const [copying, setCopying] = useState<LibraryFile>();
  const [name, setName] = useState("");
  const [error, setError] = useState<unknown>();
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const request = useRef<AgentFileAction | undefined>(undefined);
  const mine = useRef(new RepeatableOperation());
  const captureSignal = useSpaceActionSignal(
    JSON.stringify([instance.id, instance.access, lostAccess(files.error)]),
  );
  const [downloading, setDownloading] = useState<string>();
  const [downloadError, setDownloadError] = useState<{
    path: string;
    error: unknown;
  }>();
  useEffect(() => {
    request.current = undefined;
  }, [name]);

  function close() {
    setCreating(false);
    setChange(undefined);
  }
  async function perform(
    label: string,
    work: (signal: AbortSignal) => Promise<unknown>,
    operation: () => string | undefined,
  ) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(undefined);
    const signal = captureSignal();
    try {
      await awaitAbortable(work(signal), signal);
      signal.throwIfAborted();
      request.current = undefined;
      mine.current.settle();
      if (change) {
        const paths = Array.from(
          document.querySelectorAll<HTMLElement>("[data-file-control]"),
          (el) => el.dataset.fileControl,
        );
        const index = paths.indexOf(change.file.path);
        focusRow(paths[index + 1] ?? paths[index - 1] ?? "");
        closeWorkspaceDialogThen(close, () => showFile(null, true));
      } else {
        close();
      }
      refresh();
    } catch (failure) {
      if (signal.aborted) return;
      const id = operation();
      if (id && unansweredWrite(failure)) {
        observe(id, label);
        request.current = undefined;
        close();
      } else if (fileOutcome(failure) === "unconfirmed") {
        setUncertain(label);
        request.current = undefined;
        close();
      } else {
        setError(failure);
        if (failure instanceof api.InstanceApiError)
          request.current = undefined;
        mine.current.settle(failure);
      }
    } finally {
      if (!signal.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }
  function submit(action: AgentFileAction) {
    request.current ??= action;
    const captured = request.current;
    return perform(
      captured.path,
      (signal) => changeAgentFile(instance.id, captured, { signal }),
      () => captured.operation_id,
    );
  }
  function makeFolder() {
    if (!validName(name)) {
      setError(new api.InstanceApiError(400, "Invalid name", "invalid-name"));
      return;
    }
    void submit({
      operation_id: api.operationID(),
      action: "mkdir",
      path: `${path ? `${path}/` : ""}${name}`,
    });
  }
  function applyChange() {
    if (!change) return;
    const { file, action } = change;
    if (action === "remove") {
      if (owner)
        void submit({
          operation_id: api.operationID(),
          action: "remove",
          path: file.path,
        });
      else {
        const id = mine.current.id(file.path);
        void perform(
          file.path,
          (signal) => removeMineFromLibrary(instance.id, file.path, id, signal),
          () => id,
        );
      }
      return;
    }
    const folder = file.path.slice(0, file.path.length - file.name.length);
    const target =
      action === "rename"
        ? `${folder}${name}`
        : `${name ? `${name.replace(/\/+$/, "")}/` : ""}${file.name}`;
    if (
      (action === "rename" && !validName(name)) ||
      browserFolder(target) === null
    ) {
      setError(new api.InstanceApiError(400, "Invalid name", "invalid-name"));
      return;
    }
    void submit({
      operation_id: api.operationID(),
      action: "rename",
      path: file.path,
      destination: target,
    });
  }
  async function download(file: Pick<LibraryFile, "path" | "name">) {
    if (downloading) return;
    const signalOwner = captureSignal();
    const signal = AbortSignal.any([signalOwner, AbortSignal.timeout(20_000)]);
    setDownloading(file.path);
    setDownloadError(undefined);
    try {
      const blob = await downloadAgentURL(
        agentBrowserURL(instance.id, "content", file.path, true),
        signal,
      );
      signal.throwIfAborted();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = file.name;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (failure) {
      if (!signalOwner.aborted)
        setDownloadError({ path: file.path, error: failure });
    } finally {
      if (!signalOwner.aborted) setDownloading(undefined);
    }
  }

  const locations = <BrowserLocations area="agent" instance={instance.id} />;
  const notices = (
    <>
      <FileRecoveryNotice
        instance={instance}
        operations={changes}
        changed={refresh}
      />
      {checks.map(({ id, file }) => (
        <PendingFileChange
          key={id}
          instance={instance.id}
          operation={id}
          file={file}
          changed={refresh}
          dismiss={() =>
            setChecks((previous) => previous.filter((item) => item.id !== id))
          }
        />
      ))}
      {uncertain && (
        <FileOperationNotice
          state="unconfirmed"
          file={uncertain}
          check={() => undefined}
        />
      )}
      {editor && (
        <AgentTextEditor
          key={editor.path}
          instance={instance}
          reader={reader}
          file={editor}
          editable={writable}
          existing={files.data?.files.map((row) => row.path) ?? []}
          showCopy={(path) => {
            returnToMenu.current = path;
            showFile(path, true);
          }}
          close={() => {
            returnToMenu.current ??= editor.path;
            setEditor(undefined);
          }}
          changed={refresh}
          observe={observe}
        />
      )}
    </>
  );
  const transferRows = (rows: typeof transfers.rows, disabled: boolean) =>
    rows.map((row) => (
      <AgentTransferRow
        key={row.id}
        reader={reader}
        row={row}
        retry={() => transfers.retry(row.id)}
        remove={() => transfers.remove(row.id)}
        disabled={disabled}
      />
    ));
  const preserved = (content: React.ReactNode) => (
    <section className="space-y-4">
      {notices}
      {transferRows(
        transfers.rows.filter((row) => row.check),
        true,
      )}
      {content}
      {locations}
    </section>
  );
  if (!protocol.settled)
    return (
      <>
        <p role="status">{t.common.loading}</p>
        {locations}
      </>
    );
  if (!qualified || protocol.failed)
    return (
      <>
        <p role="alert">{library.failed(instance.name)}</p>
        {locations}
      </>
    );
  if (path === null || (lostAccess(files.error) && path !== ""))
    return preserved(
      <>
        <p role="alert">{words.missing}</p>
        <Link href={browserHref("agent", "", { instance: instance.id })}>
          {instance.name}
        </Link>
      </>,
    );
  if (block?.busy || isBusy(files.error))
    return preserved(
      <>
        <p role="status">{t.agentInstances.filesBusy(instance.name)}</p>
        {!changes.length && <WaitingForChange reader={reader} />}
      </>,
    );
  if (files.isError)
    return preserved(
      <>
        <p role="alert">{library.failed(instance.name)}</p>
        <Button type="button" variant="outline" onClick={refresh}>
          {workspaceFilesTranslations(locale).tryAgain}
        </Button>
      </>,
    );
  if (files.isPending)
    return preserved(<p role="status">{t.agentInstances.loading}</p>);

  const rows = files.data.files.filter((file) => !file.name.startsWith("."));
  const rowTransfers = transfers.rows.filter((row) => row.folder === path);
  const savedAt = new Map(
    rowTransfers.flatMap((transfer) =>
      transfer.status === "saved" && transfer.result
        ? [[transfer.result.path, transfer.file.name] as const]
        : [],
    ),
  );
  const fileOf = (row: { path: string }) =>
    rows.find((file) => file.path === row.path);
  const mayRemove = (file: LibraryFile) =>
    ceiling &&
    !paused &&
    (owner
      ? !block
      : file.kind === "file" && !!user && file.saved_by === user.id);

  const opened = rows.find(
    (row) => row.kind === "file" && row.accessible && row.path === selected,
  );
  function menu(file: LibraryFile, done: () => void) {
    return (
      <>
        {file.kind === "file" && (
          <>
            <Button
              variant="outline"
              disabled={
                paused ||
                !ceiling ||
                !hasCeiling(user?.permissions, "threads:write")
              }
              onClick={() => {
                closeWorkspaceDialogThen(done, () => setCopying(file));
              }}
            >
              <MessageSquare aria-hidden />
              {t.synths.library.copyToConversation}
            </Button>
            <CopyToMyFilesButton
              onCopied={done}
              source={{
                kind: "synth_library",
                instance_id: instance.id,
                path: file.path,
              }}
            />
          </>
        )}
        {writable &&
          file.kind === "file" &&
          protocol.supports("agent", "text") &&
          ["text", "csv"].includes(fileKind(file.name)) && (
            <Button
              variant="outline"
              onClick={() => {
                closeWorkspaceDialogThen(done, () => {
                  returnToMenu.current = null;
                  setEditor(file);
                });
              }}
            >
              <Pencil aria-hidden />
              {library.edit}
            </Button>
          )}
        {writable && (
          <>
            <Button
              variant="outline"
              onClick={() => {
                setName(file.name);
                closeWorkspaceDialogThen(done, () => {
                  setError(undefined);
                  setChange({ file, action: "rename" });
                });
              }}
            >
              <FilePenLine aria-hidden />
              {library.rename}
            </Button>
            <Button
              variant="outline"
              onClick={() => {
                setName("");
                closeWorkspaceDialogThen(done, () => {
                  setError(undefined);
                  setChange({ file, action: "move" });
                });
              }}
            >
              <FolderInput aria-hidden />
              {library.move}
            </Button>
          </>
        )}
        {(owner ? ceiling : file.saved_by === user?.id && ceiling) &&
          (owner || file.kind === "file") && (
            <Button
              variant="outline"
              className="text-destructive mt-2 border-t"
              disabled={!mayRemove(file)}
              onClick={() => {
                closeWorkspaceDialogThen(done, () => {
                  setError(undefined);
                  setChange({ file, action: "remove" });
                });
              }}
            >
              <Trash2 aria-hidden />
              {library.remove}
            </Button>
          )}
      </>
    );
  }
  return (
    <section
      className="space-y-4"
      onDragOver={(event) => {
        if (writable && event.dataTransfer.types.includes("Files")) {
          setDrag(true);
          event.preventDefault();
          event.dataTransfer.dropEffect = "copy";
        }
      }}
      onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null))
          setDrag(false);
      }}
      onDrop={(event) => {
        setDrag(false);
        if (!event.dataTransfer.types.includes("Files")) return;
        event.preventDefault();
        if (writable) transfers.add(Array.from(event.dataTransfer.files));
      }}
    >
      {notices}
      <div
        className={
          opened ? "grid min-w-0 lg:grid-cols-[400px_minmax(0,1fr)]" : ""
        }
      >
        <div className={opened ? "hidden min-w-0 lg:block" : "min-w-0"}>
          <p className="text-muted-foreground text-sm wrap-anywhere">
            {instance.sharing !== "shared"
              ? library.privateNote
              : owner
                ? library.note(instance.name)
                : library.readerNote(instance.name, ownerName)}
          </p>
          {instance.working && <p>{copy.listLive(instance.name)}</p>}
          {paused ? (
            <p>{pausedRefusal(t, reader)}</p>
          ) : block ? (
            <AgentAvailabilityNotice instance={instance} block={block} />
          ) : (
            writable && (
              <>
                {drag && (
                  <p role="status">{words.drop(instance.name + "/" + path)}</p>
                )}
                <input
                  ref={input}
                  id={inputId}
                  hidden
                  type="file"
                  multiple
                  aria-label={copy.choose}
                  onChange={(event) => {
                    transfers.add(Array.from(event.target.files ?? []));
                    event.target.value = "";
                  }}
                />
              </>
            )
          )}
          {transferRows(
            rowTransfers.filter(
              (row) =>
                row.status !== "saved" ||
                !rows.some((file) => file.path === row.result?.path),
            ),
            !writable,
          )}

          <div className="min-w-0">
            <WorkspaceFilesList
              place="personal"
              folder={path}
              scope={JSON.stringify(key)}
              files={rows}
              filePath={opened?.path ?? null}
              limit={files.data.truncated ? files.data.files.length : null}
              loading={false}
              missing={false}
              retry={refresh}
              openFile={(next) => showFile(next)}
              focusAfterRemove={afterRemoval}
              onRemovalFocus={() => focusRow(undefined)}
              library={{
                id: instance.id,
                title: library.switch,
                add: writable && !paused && !block && (
                  <Dialog open={adding} onOpenChange={setAdding}>
                    <DialogTrigger asChild>
                      <Button variant="outline" className="px-2">
                        <Plus aria-hidden />
                        {library.add}
                      </Button>
                    </DialogTrigger>
                    <DialogContent aria-describedby={undefined}>
                      <DialogTitle>{library.addTitle}</DialogTitle>
                      <Button
                        variant="ghost"
                        className="h-auto justify-start text-left whitespace-normal"
                        onClick={() => {
                          input.current?.click();
                          setAdding(false);
                        }}
                      >
                        <Upload aria-hidden />
                        <span>
                          {library.upload}
                          <span className="text-muted-foreground block text-sm">
                            {library.uploadHint}
                          </span>
                        </span>
                      </Button>
                      <Button
                        variant="ghost"
                        className="justify-start"
                        onClick={() => {
                          setAdding(false);
                          request.current = undefined;
                          setName("");
                          setError(undefined);
                          setCreating(true);
                        }}
                      >
                        <FolderPlus aria-hidden />
                        {copy.newFolder}
                      </Button>
                      {instance.sharing === "shared" && (
                        <p className="text-muted-foreground text-sm wrap-anywhere">
                          {library.folderHint(instance.name)}
                        </p>
                      )}
                    </DialogContent>
                  </Dialog>
                ),
                empty: (
                  <>
                    <p className="font-semibold">{library.empty}</p>
                    <p>
                      {owner
                        ? library.addHint(instance.name)
                        : library.readerEmpty(ownerName)}
                    </p>
                  </>
                ),
                describe: (row, day) => {
                  const file = fileOf(row);
                  const original = savedAt.get(row.path);
                  return (
                    file && (
                      <>
                        <LibraryOrigin
                          file={file}
                          name={instance.name}
                          day={day}
                        />
                        {original && (
                          <span role="status">
                            {original === file.name
                              ? copy.saved(instance.name)
                              : copy.savedAs(file.name)}
                          </span>
                        )}
                      </>
                    )
                  );
                },
                folderActions: (row) =>
                  writable && (
                    <Button
                      variant="ghost"
                      onClick={() => showFolderMenu(fileOf(row))}
                    >
                      {t.common.more}
                    </Button>
                  ),
              }}
            />
          </div>
        </div>
        {opened && (
          <div
            ref={(node) => {
              detail.current = node;
              const release = coverWorkspace(node);
              return () => {
                release?.();
                detail.current = null;
              };
            }}
            className="bg-background flex min-w-0 flex-col max-lg:fixed max-lg:inset-0 max-lg:z-40 lg:sticky lg:top-0 lg:h-[calc(100dvh-10rem)] lg:border-l"
          >
            <Button
              variant="ghost"
              className="justify-start lg:hidden"
              onClick={() => showFile(null)}
            >
              ‹ {instance.name}
            </Button>
            <WorkspaceFileDetail
              key={opened.path}
              place="shared"
              file={opened}
              contentURL={agentBrowserURL(instance.id, "content", opened.path)}
              previewHref={agentBrowserURL(instance.id, "content", opened.path)}
              onClose={() => showFile(null)}
              onGlobalFailure={refresh}
              audience={
                instance.sharing === "shared" ? (
                  <LibraryOrigin name={instance.name} file={opened} detail />
                ) : (
                  library.privateNote
                )
              }
              notice={
                downloadError?.path === opened.path && (
                  <p role="alert">
                    {lostAccess(downloadError.error)
                      ? words.downloadDenied(opened.name)
                      : words.downloadFailed(opened.name)}
                  </p>
                )
              }
              downloadControl={
                <Button
                  disabled={!!downloading}
                  onClick={() => void download(opened)}
                >
                  {t.common.download}
                </Button>
              }
              actions={(done) => menu(opened, done)}
            />
          </div>
        )}
      </div>
      <Dialog
        open={!!folderMenu}
        onOpenChange={(open) => {
          if (!open) showFolderMenu(undefined);
        }}
      >
        <DialogContent aria-describedby={undefined}>
          <DialogTitle>{folderMenu?.name}</DialogTitle>
          {folderMenu && menu(folderMenu, () => showFolderMenu(undefined))}
        </DialogContent>
      </Dialog>
      {copying && (
        <CopyToConversation
          instance={instance}
          reader={reader}
          file={copying}
          close={() => setCopying(undefined)}
        />
      )}
      <Dialog
        open={creating || !!change}
        onOpenChange={(open) => {
          if (!open && !busy) close();
        }}
      >
        <DialogContent showCloseButton={!busy} aria-describedby={undefined}>
          <DialogTitle>
            {creating
              ? copy.newFolder
              : change?.action === "rename"
                ? t.common.rename
                : change?.action === "move"
                  ? copy.move
                  : library.deleteTitle}
          </DialogTitle>
          {change?.action === "remove" ? (
            <>
              <p className="font-semibold wrap-anywhere">{change.file.name}</p>
              <p>
                {instance.sharing === "shared"
                  ? library.deleteLibrary(instance.name)
                  : library.deletePrivate}
              </p>
            </>
          ) : (
            <>
              <label htmlFor={`${inputId}-name`}>
                {creating
                  ? copy.folderName
                  : change?.action === "move"
                    ? copy.moveTo
                    : copy.newName}
              </label>
              <Input
                id={`${inputId}-name`}
                value={name}
                disabled={busy}
                onChange={(event) => setName(event.target.value)}
              />
            </>
          )}
          {!!error && (
            <AgentFileRefusal
              reader={reader}
              error={error}
              file={change?.file.name}
              action
            />
          )}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={close}
            >
              {t.common.cancel}
            </Button>
            <Button
              type="button"
              variant={change?.action === "remove" ? "destructive" : "default"}
              disabled={
                busy ||
                (!name.trim() && (creating || change?.action === "rename"))
              }
              onClick={() => (creating ? makeFolder() : applyChange())}
            >
              {creating
                ? t.common.create
                : change?.action === "remove"
                  ? t.common.delete
                  : t.common.save}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  );
}

function LibraryOrigin({
  file,
  name,
  day,
  detail,
}: {
  file: LibraryFile;
  name: string;
  day?: string;
  detail?: boolean;
}) {
  const { t, locale } = useI18n();
  const person = usePersonName(file.saved_by ?? "", true) ?? "…";
  const copy = t.synths.library;
  const date =
    day ??
    displayFileDay(
      new Date(file.modified * 1000),
      locale,
      workspaceFilesTranslations(locale),
    );
  if (detail)
    return (
      <>
        {file.saved_by
          ? copy.audience(name, person, date)
          : copy.madeAudience(name, date)}
      </>
    );
  return (
    <>
      {file.saved_by ? copy.by(person) : copy.made(name)} · {date}
    </>
  );
}
function CopyToConversation({
  instance,
  reader,
  file,
  close,
}: {
  instance: SynthDetail;
  reader: RefusalReader;
  file: LibraryFile;
  close: () => void;
}) {
  const { t } = useI18n();
  const lifetime = useFileActionLifetime();
  const capture = useSpaceActionSignal(file.path);
  const list = useSynthConversations(instance);
  const rows = list.isError
    ? []
    : (list.data?.pages.flatMap((page) => page.conversations) ?? []);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [error, setError] = useState<unknown>();
  const operation = useRef(new RepeatableOperation());
  async function copy(thread: string) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(undefined);
    const signal = capture();
    try {
      const saved = await awaitAbortable(
        copyFromLibrary(
          instance.id,
          thread,
          file.path,
          operation.current.id(`${thread}:${file.path}`),
          signal,
        ),
        signal,
      );
      signal.throwIfAborted();
      operation.current.settle();
      lifetime.toasts.add(
        toast.success(t.agentInstances.files.savedAs(saved.filename)),
      );
      close();
    } catch (failure) {
      if (signal.aborted) return;
      operation.current.settle(failure);
      setError(failure);
    } finally {
      if (!signal.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) close();
      }}
    >
      <DialogContent
        className="max-h-[85dvh] overflow-y-auto"
        aria-describedby={undefined}
      >
        <DialogTitle>{t.synths.library.copyToConversation}</DialogTitle>
        {list.isPending ? (
          <p role="status">{t.agentInstances.loading}</p>
        ) : list.isError ? (
          <p role="alert">{t.agentInstances.conversations.loadFailed}</p>
        ) : !rows.length ? (
          <p>{t.synths.conversations.empty(instance.name)}</p>
        ) : (
          <ul className="space-y-1">
            {rows.map((row) => (
              <li key={row.thread_id}>
                <Button
                  type="button"
                  variant="outline"
                  className="w-full justify-start"
                  disabled={busy}
                  onClick={() => void copy(row.thread_id)}
                >
                  {row.title?.trim()
                    ? row.title
                    : t.agentInstances.conversations.untitled}
                </Button>
              </li>
            ))}
          </ul>
        )}
        {list.hasNextPage && (
          <Button
            type="button"
            variant="outline"
            disabled={list.isFetchingNextPage}
            onClick={() => void list.fetchNextPage()}
          >
            {t.agentInstances.more}
          </Button>
        )}
        {!!error && (
          <AgentFileRefusal
            reader={reader}
            error={error}
            file={file.name}
            action
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

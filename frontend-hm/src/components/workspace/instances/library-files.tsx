"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { BrowserView } from "@/components/workspace/file-browser/browser-view";
import { useBrowserCopy } from "@/components/workspace/file-browser/copy";
import { BrowserLocations } from "@/components/workspace/file-browser/locations";
import { usePersonName } from "@/components/workspace/person-name";
import {
  changeAgentFile,
  type AgentFileAction,
} from "@/core/agent-instances/agent-files";
import * as api from "@/core/agent-instances/api";
import { dateText } from "@/core/agent-instances/dates";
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
  const router = useRouter();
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
  const [editor, setEditor] = useState<LibraryFile>();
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
      close();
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
          close={() => setEditor(undefined)}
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
        <p role="alert">{copy.listFailed(instance.name)}</p>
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
        <p role="alert">{copy.listFailed(instance.name)}</p>
        <Button type="button" variant="outline" onClick={refresh}>
          {t.agentInstances.refresh}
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
      <BrowserView
        area="agent"
        title={instance.name}
        audience={
          instance.sharing === "shared"
            ? t.synths.library.note(instance.name)
            : ""
        }
        empty={t.synths.library.empty}
        tools={
          <>
            {owner && instance.sharing === "shared" && (
              <p className="text-muted-foreground text-sm">
                {t.synths.library.ownerNote}
              </p>
            )}
            <Button
              type="button"
              variant="outline"
              disabled={files.isFetching}
              onClick={refresh}
            >
              {t.agentInstances.refresh}
            </Button>
            {instance.working && <p>{copy.listLive(instance.name)}</p>}
            {paused ? (
              <p>{pausedRefusal(t, reader)}</p>
            ) : block ? (
              <AgentAvailabilityNotice instance={instance} block={block} />
            ) : writable ? (
              <div className="space-y-3">
                <p className="text-sm [overflow-wrap:anywhere]">
                  {words.drop([instance.name, path].filter(Boolean).join("/"))}
                </p>
                <div className="flex gap-2">
                  <Button type="button" onClick={() => input.current?.click()}>
                    {words.upload}
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => {
                      request.current = undefined;
                      setName("");
                      setError(undefined);
                      setCreating(true);
                    }}
                  >
                    {copy.newFolder}
                  </Button>
                </div>
                {drag && (
                  <p role="status">{words.drop(instance.name + "/" + path)}</p>
                )}
                <input
                  ref={input}
                  id={inputId}
                  className="sr-only"
                  type="file"
                  multiple
                  aria-label={copy.choose}
                  onChange={(event) => {
                    transfers.add(Array.from(event.target.files ?? []));
                    event.target.value = "";
                  }}
                />
              </div>
            ) : null}
            {transferRows(
              rowTransfers.filter(
                (row) =>
                  row.status !== "saved" ||
                  !rows.some((file) => file.path === row.result?.path),
              ),
              !writable,
            )}
          </>
        }
        folder={path}
        instance={instance.id}
        scope={JSON.stringify(key)}
        rows={rows}
        truncated={files.data.truncated}
        navigate={(next) =>
          router.push(browserHref("agent", next, { instance: instance.id }), {
            scroll: false,
          })
        }
        hrefFor={(row) =>
          row.kind === "file" && !protocol.supports("agent", "text")
            ? agentBrowserURL(instance.id, "content", row.path)
            : ""
        }
        open={(row) => {
          const file = fileOf(row);
          if (file?.accessible) setEditor(file);
        }}
        rowStatus={(file) => {
          const original = savedAt.get(file.path);
          return original ? (
            <p role="status">
              {original === file.name
                ? copy.saved(instance.name)
                : copy.savedAs(file.name)}
            </p>
          ) : null;
        }}
        describe={(row) => {
          const file = fileOf(row);
          return file?.kind === "file" ? (
            <LibraryOrigin file={file} name={instance.name} />
          ) : null;
        }}
        actions={(row) => {
          const file = fileOf(row);
          if (!file) return null;
          return (
            <>
              {file.kind === "file" && (
                <>
                  <Button
                    variant="outline"
                    disabled={!!downloading}
                    onClick={() => void download(file)}
                  >
                    {t.common.download}
                  </Button>
                  <Button
                    variant="outline"
                    disabled={
                      paused ||
                      !ceiling ||
                      !hasCeiling(user?.permissions, "threads:write")
                    }
                    onClick={() => setCopying(file)}
                  >
                    {t.synths.library.copyToConversation}
                  </Button>
                  <CopyToMyFilesButton
                    source={{
                      kind: "synth_library",
                      instance_id: instance.id,
                      path: file.path,
                    }}
                  />
                </>
              )}
              {writable && (
                <>
                  <Button
                    variant="outline"
                    onClick={() => {
                      setName(file.name);
                      setError(undefined);
                      setChange({ file, action: "rename" });
                    }}
                  >
                    {t.common.rename}
                  </Button>
                  <Button
                    variant="outline"
                    onClick={() => {
                      setName("");
                      setError(undefined);
                      setChange({ file, action: "move" });
                    }}
                  >
                    {copy.move}
                  </Button>
                </>
              )}
              {(owner ? ceiling : file.saved_by === user?.id && ceiling) &&
                (owner || file.kind === "file") && (
                  <Button
                    variant="outline"
                    disabled={!mayRemove(file)}
                    onClick={() => {
                      setError(undefined);
                      setChange({ file, action: "remove" });
                    }}
                  >
                    {t.common.delete}
                  </Button>
                )}
              {downloadError?.path === file.path && (
                <p role="alert">
                  {lostAccess(downloadError.error)
                    ? words.downloadDenied(file.name)
                    : words.downloadFailed(file.name)}
                </p>
              )}
            </>
          );
        }}
      />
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
                  : t.common.delete}
          </DialogTitle>
          {change?.action === "remove" ? (
            <p>{copy.deleteConfirm(change.file.name)}</p>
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

/** Who put a file there, and when; the synth where nobody did. */
function LibraryOrigin({ file, name }: { file: LibraryFile; name: string }) {
  const { t, locale } = useI18n();
  const copy = t.synths.library;
  const person = usePersonName(file.saved_by ?? "", true) ?? "…";
  if (!file.saved_by)
    return (
      <span>
        {copy.madeBy(
          name,
          dateText(new Date(file.modified * 1000).toISOString(), locale),
        )}
      </span>
    );
  const date = dateText(file.saved_at ?? null, locale);
  return (
    <span>
      {file.source_kind === "conversation"
        ? copy.savedFromConversation(person, date)
        : file.source_kind === "assignment"
          ? copy.savedFromAssignment(person, date)
          : file.source_kind === "before-upgrade"
            ? copy.savedFromBeforeUpgrade(person, date)
            : copy.addedBy(person, date)}
    </span>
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

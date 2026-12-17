"use client";

import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { closeWorkspaceDialogThen } from "@/components/ui/dialog-history";
import { formatArtifactBytes } from "@/components/workspace/artifacts/artifact-file-preview";
import { WorkspaceFileDetail } from "@/components/workspace/file-browser/workspace-file-detail";
import {
  fileKind,
  displayFileDay,
} from "@/components/workspace/file-browser/workspace-files-list";
import { InstanceApiError } from "@/core/agent-instances/api";
import { dateTimeText } from "@/core/agent-instances/dates";
import { hasCeiling } from "@/core/agent-instances/presentation";
import {
  pausedRefusal,
  type RefusalReader,
} from "@/core/agent-instances/refusals";
import {
  areaContentURL,
  changesOf,
  listArea,
  removeFromArea,
  RepeatableOperation,
  type FileArea,
} from "@/core/agent-instances/synth-files";
import type { SynthView } from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";
import type { SpaceFile } from "@/core/spaces/api";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import { getFileIcon } from "@/core/utils/files";

import { CopyToMyFilesButton } from "./copy-to-my-files";
import {
  FileRecoveryNotice,
  useFileRecovery,
  WaitingForChange,
} from "./file-recovery-notice";
import { AgentFileRefusal } from "./file-refusal";
import { enterFileView, coverWorkspace } from "./file-view";
import { SaveToLibraryButton } from "./save-to-library";

type Synth = Pick<SynthView, "id" | "name" | "status" | "sharing" | "access">;

function areaKey(area: FileArea) {
  return area.kind === "conversation"
    ? area.thread
    : area.kind === "assignment"
      ? area.work
      : "before-upgrade";
}

/** The files of one conversation, one assignment, or from before the upgrade. */
export function AreaFiles({
  synth,
  area,
  reader,
  empty,
  startingFolder = "",
  changed,
}: {
  synth: Synth;
  area: FileArea;
  reader: RefusalReader;
  empty: string;
  startingFolder?: string;
  changed?: () => void;
}) {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const [selected, setSelected] = useState<string | null>(() =>
    new URLSearchParams(location.search).get("file"),
  );
  useEffect(() => {
    if (area.kind !== "conversation") return;
    const restore = () => {
      const params = new URLSearchParams(location.search);
      setSelected(params.get("file"));
      setFolder(params.get("folder") ?? "");
    };
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, [area.kind]);
  const [folder, setFolder] = useState(() =>
    area.kind === "conversation"
      ? (new URLSearchParams(location.search).get("folder") ?? startingFolder)
      : startingFolder,
  );
  function navigateFolder(next: string) {
    if (area.kind === "conversation") {
      const url = new URL(location.href);
      url.searchParams.delete("file");
      if (next) url.searchParams.set("folder", next);
      else url.searchParams.delete("folder");
      history.pushState({}, "", url);
      setSelected(null);
    }
    setFolder(next);
  }
  const key = [
    "synth-files",
    user?.id,
    user?.system_role,
    user?.permissions,
    synth.id,
    synth.access,
    area.kind,
    areaKey(area),
  ];
  const listing = useQuery({
    queryKey: [...key, folder],
    queryFn: ({ signal }) => listArea(area, folder, signal),
    enabled: !!user,
    retry: false,
    staleTime: 0,
    refetchInterval: (query) =>
      query.state.error instanceof InstanceApiError &&
      query.state.error.reason === "storage-busy"
        ? 5000
        : false,
  });
  const recovery = useFileRecovery(synth.id);
  const changes = changesOf(
    recovery.operations,
    area.kind === "conversation"
      ? { place: "conversation", thread: area.thread }
      : area.kind === "assignment"
        ? { place: "assignment", work: area.work }
        : { place: "before-upgrade" },
  );
  const paused = synth.status !== "active";
  const writable = !paused && hasCeiling(user?.permissions, "agents:write");
  function refresh() {
    void client.invalidateQueries({ queryKey: key });
    void recovery.refetch();
    changed?.();
  }
  const failure =
    listing.error instanceof InstanceApiError ? listing.error : null;
  const busy = failure?.reason === "storage-busy";
  const rootRows = (listing.isError ? [] : (listing.data?.files ?? [])).filter(
    (file) => area.kind === "before-upgrade" || !file.name.startsWith("."),
  );
  const isChat = area.kind === "conversation";
  // Only the opened conversation reads the two folders it advertises.
  const groups =
    isChat && !folder
      ? rootRows.filter(
          (row) =>
            row.kind === "directory" &&
            row.accessible &&
            ["outputs", "uploads"].includes(row.path),
        )
      : [];
  const grouped = useQueries({
    queries: groups.map((group) => ({
      queryKey: [...key, group.path],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        listArea(area, group.path, signal),
      retry: false,
    })),
  });
  const files = rootRows.flatMap((row) => {
    const group = grouped[groups.indexOf(row)];
    if (!group?.data || group.isError) return [row];
    return [
      row,
      ...group.data.files.filter(
        (item) =>
          item.path.startsWith(row.path + "/") && !item.name.startsWith("."),
      ),
    ];
  });
  const opened = isChat
    ? files.find(
        (file) =>
          file.path === selected && file.accessible && file.kind === "file",
      )
    : undefined;
  const words = t.synths.library;
  function view(file: string | null) {
    const url = new URL(location.href);
    if (file) {
      url.searchParams.set("file", file);
    } else {
      url.searchParams.delete("file");
    }
    if (enterFileView(url, "file", !!file)) setSelected(file);
  }
  return (
    <section className="space-y-3">
      <FileRecoveryNotice
        instance={synth}
        operations={changes}
        changed={refresh}
      />
      {paused && <p>{pausedRefusal(t, reader)}</p>}
      {folder && (
        <nav className="flex flex-wrap items-center gap-2 text-sm">
          <button
            type="button"
            className="control-target underline"
            onClick={() =>
              navigateFolder(
                folder.slice(0, Math.max(0, folder.lastIndexOf("/"))),
              )
            }
          >
            {t.storageSpaces.back}
          </button>
          <span className="break-all">
            {isChat
              ? folder
                  .replace(/^outputs(?=\/|$)/, () => words.made(synth.name))
                  .replace(/^uploads(?=\/|$)/, () => words.people)
              : folder}
          </span>
        </nav>
      )}
      {listing.isPending ? (
        <p role="status">{t.agentInstances.loading}</p>
      ) : busy ? (
        <>
          <p role="status">{t.agentInstances.filesBusy(synth.name)}</p>
          {!changes.length && <WaitingForChange reader={reader} />}
        </>
      ) : failure?.reason === "not-found" && !folder ? (
        <p>{empty}</p>
      ) : listing.isError ? (
        <div role="alert" className="space-y-2">
          <AgentFileRefusal reader={reader} error={listing.error} action />
          <Button type="button" variant="outline" onClick={refresh}>
            {area.kind !== "assignment"
              ? workspaceFilesTranslations(locale).tryAgain
              : t.agentInstances.refresh}
          </Button>
        </div>
      ) : !files.length ? (
        <p>{empty}</p>
      ) : area.kind === "conversation" ? (
        <div
          className={opened ? "grid lg:grid-cols-[400px_minmax(0,1fr)]" : ""}
        >
          <ul
            className={opened ? "hidden min-w-0 divide-y lg:block" : "divide-y"}
          >
            {files.map((file) => {
              const group = grouped[groups.indexOf(file)];
              const directory = file.kind === "directory";
              const label =
                directory && file.name === "outputs"
                  ? words.made(synth.name)
                  : directory && file.name === "uploads"
                    ? words.people
                    : file.name;
              const copy = workspaceFilesTranslations(locale);
              return (
                <li key={file.path}>
                  <button
                    type="button"
                    data-chat-file={file.path}
                    disabled={!file.accessible}
                    aria-current={opened === file ? "true" : undefined}
                    aria-label={label}
                    className="control-target aria-current:bg-accent flex w-full items-center gap-3 px-2 py-2.5 text-left font-semibold wrap-anywhere"
                    onClick={() =>
                      directory ? navigateFolder(file.path) : view(file.path)
                    }
                  >
                    {!directory && (
                      <span
                        data-theme-part="tile"
                        aria-hidden
                        className="bg-accent text-primary flex size-9 shrink-0 items-center justify-center rounded-lg"
                      >
                        {getFileIcon(file.name, "size-4")}
                      </span>
                    )}
                    <span className="min-w-0">
                      {label}
                      {!directory && (
                        <span className="text-muted-foreground block text-sm font-normal">
                          {copy.kinds[fileKind(file.name)]} ·{" "}
                          {displayFileDay(
                            new Date(file.modified * 1000),
                            locale,
                            copy,
                          )}
                        </span>
                      )}
                    </span>
                  </button>
                  {group?.isPending && <p role="status">{t.common.loading}</p>}
                  {group?.isError && (
                    <AgentFileRefusal
                      reader={reader}
                      error={group.error}
                      action
                    />
                  )}
                  {group?.isSuccess && !group.data.files.length && (
                    <p>{words.nothing}</p>
                  )}
                  {group?.data?.truncated && <p>{t.storageSpaces.truncated}</p>}
                </li>
              );
            })}
          </ul>
          {opened && (
            <div
              ref={coverWorkspace}
              className="bg-background flex min-w-0 flex-col max-lg:fixed max-lg:inset-0 max-lg:z-40 lg:sticky lg:top-0 lg:h-[calc(100dvh-10rem)] lg:border-l"
            >
              <Button
                variant="ghost"
                className="justify-start lg:hidden"
                onClick={() => view(null)}
              >
                ‹ {t.synths.library.myConversations}
              </Button>
              <AreaRow
                key={opened.path}
                synth={synth}
                area={area}
                reader={reader}
                file={opened}
                writable={writable}
                removable={
                  writable && hasCeiling(user?.permissions, "threads:write")
                }
                open={() => {
                  view(null);
                  requestAnimationFrame(() =>
                    Array.from(
                      document.querySelectorAll<HTMLElement>(
                        "[data-chat-file]",
                      ),
                    )
                      .find((row) => row.dataset.chatFile === opened.path)
                      ?.focus(),
                  );
                }}
                changed={() => {
                  const at = files.indexOf(opened);
                  view(null);
                  refresh();
                  requestAnimationFrame(() => {
                    const targets =
                      document.querySelectorAll<HTMLElement>(
                        "[data-chat-file]",
                      );
                    (
                      targets[at + 1] ??
                      targets[at - 1] ??
                      document.querySelector<HTMLElement>(
                        "[aria-selected=true]",
                      )
                    )?.focus();
                  });
                }}
                detail=""
              />
            </div>
          )}
        </div>
      ) : (
        <ul className="space-y-2">
          {files.map((file) => (
            <AreaRow
              key={file.path}
              synth={synth}
              area={area}
              reader={reader}
              file={file}
              writable={writable}
              removable={writable}
              open={() => setFolder(file.path)}
              changed={refresh}
              detail={`${file.kind === "file" ? `${formatArtifactBytes(file.size)} · ` : ""}${dateTimeText(new Date(file.modified * 1000).toISOString(), locale)}`}
            />
          ))}
        </ul>
      )}
      {listing.data?.truncated && !listing.isError && (
        <p>{t.storageSpaces.truncated}</p>
      )}
      {area.kind === "assignment" && (
        <Button
          type="button"
          variant="outline"
          disabled={listing.isFetching}
          onClick={refresh}
        >
          {t.agentInstances.refresh}
        </Button>
      )}
    </section>
  );
}

function AreaRow({
  synth,
  area,
  reader,
  file,
  writable,
  removable,
  open,
  changed,
  detail,
}: {
  synth: Synth;
  area: FileArea;
  reader: RefusalReader;
  file: SpaceFile;
  writable: boolean;
  removable: boolean;
  open: () => void;
  changed: () => void;
  detail: string;
}) {
  const { t } = useI18n();
  const copy = t.synths.files;
  const capture = useSpaceActionSignal(`${areaKey(area)}:${file.path}`);
  const [removing, setRemoving] = useState(false);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [error, setError] = useState<unknown>();
  const operation = useRef(new RepeatableOperation());
  const directory = file.kind === "directory";
  // A folder is saved and deleted whole only where earlier files are kept.
  const whole = area.kind === "before-upgrade";
  async function act(work: (signal: AbortSignal) => Promise<unknown>) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(undefined);
    const signal = capture();
    try {
      await awaitAbortable(work(signal), signal);
      signal.throwIfAborted();
      operation.current.settle();
      closeWorkspaceDialogThen(() => setRemoving(false), changed);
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
  const question = (
    <Dialog
      open={removing}
      onOpenChange={(value) => {
        if (!value && !busy) setRemoving(false);
      }}
    >
      <DialogContent showCloseButton={!busy}>
        <DialogTitle>
          {area.kind === "conversation"
            ? t.synths.library.deleteTitle
            : copy.deleteTitle(file.name)}
        </DialogTitle>
        <DialogDescription>
          {area.kind === "conversation" ? (
            <>
              {file.name} · {t.synths.library.deleteConversation}
            </>
          ) : whole ? (
            copy.beforeUpgradeDeleteBody
          ) : (
            copy.deleteBody
          )}
        </DialogDescription>
        {!!error && (
          <AgentFileRefusal
            reader={reader}
            error={error}
            file={file.name}
            action
          />
        )}
        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            disabled={busy}
            onClick={() => setRemoving(false)}
          >
            {t.common.cancel}
          </Button>
          <Button
            type="button"
            variant="destructive"
            disabled={busy}
            onClick={() =>
              void act((signal) =>
                area.kind === "assignment"
                  ? Promise.resolve()
                  : removeFromArea(
                      area,
                      file.path,
                      operation.current.id(file.path),
                      signal,
                    ),
              )
            }
          >
            {t.common.delete}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
  if (area.kind === "conversation") {
    const url = areaContentURL(area, file.path);
    return (
      <>
        <WorkspaceFileDetail
          place="shared"
          file={file}
          contentURL={url}
          previewHref={url}
          audience={t.synths.library.conversationFile}
          onClose={open}
          onGlobalFailure={changed}
          downloadControl={
            <Button asChild>
              <a
                href={areaContentURL(area, file.path, true)}
                download={file.name}
              >
                {t.common.download}
              </a>
            </Button>
          }
          actions={(done) => (
            <>
              <SaveToLibraryButton
                area={area}
                path={file.path}
                file={file.name}
                sharing={synth.sharing}
                reader={reader}
                disabled={!writable}
                inFileMenu
                saved={done}
              />
              <CopyToMyFilesButton
                onCopied={done}
                source={{
                  instance_id: area.instance,
                  kind: "synth_working_file",
                  thread_id: area.thread,
                  path: file.path,
                }}
              />
              <Button
                variant="outline"
                className="text-destructive mt-2"
                disabled={!removable || busy}
                onClick={() => {
                  closeWorkspaceDialogThen(done, () => {
                    setError(undefined);
                    setRemoving(true);
                  });
                }}
              >
                {t.synths.library.remove}
              </Button>
            </>
          )}
        />
        {question}
      </>
    );
  }
  return (
    <li data-theme-part="card" className="space-y-2 rounded border p-3">
      <p className="font-medium break-words">
        {directory ? (
          <button type="button" className="underline" onClick={open}>
            {file.name}/
          </button>
        ) : (
          <a
            className="underline"
            href={areaContentURL(area, file.path)}
            target="_blank"
            rel="noopener noreferrer"
          >
            {file.name}
          </a>
        )}
      </p>
      <p className="text-muted-foreground text-sm">{detail}</p>
      <div className="flex flex-wrap gap-2">
        {!directory && (
          <Button asChild variant="outline">
            <a
              href={areaContentURL(area, file.path, true)}
              download={file.name}
            >
              {t.common.download}
            </a>
          </Button>
        )}
        {(!directory || whole) && (
          <SaveToLibraryButton
            area={area}
            path={file.path}
            file={file.name}
            sharing={synth.sharing}
            reader={reader}
            disabled={!writable}
          />
        )}
        {!directory && area.kind !== "before-upgrade" && (
          <CopyToMyFilesButton
            source={{
              instance_id: area.instance,
              path: file.path,
              kind: "synth_assignment",
              work_id: area.work,
            }}
          />
        )}
        {area.kind !== "assignment" && (!directory || whole) && (
          <Button
            type="button"
            variant="outline"
            disabled={!removable || busy}
            onClick={() => {
              setError(undefined);
              setRemoving(true);
            }}
          >
            {t.common.delete}
          </Button>
        )}
      </div>
      {!!error && !removing && (
        <AgentFileRefusal
          reader={reader}
          error={error}
          file={file.name}
          action
        />
      )}
      {question}
    </li>
  );
}

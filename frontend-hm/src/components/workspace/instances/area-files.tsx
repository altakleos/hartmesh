"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { formatArtifactBytes } from "@/components/workspace/artifacts/artifact-file-preview";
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
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { keepInMyFiles } from "@/core/files/api";
import { useI18n } from "@/core/i18n/hooks";
import type { SpaceFile } from "@/core/spaces/api";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import {
  FileRecoveryNotice,
  useFileRecovery,
  WaitingForChange,
} from "./file-recovery-notice";
import { AgentFileRefusal } from "./file-refusal";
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
  const [folder, setFolder] = useState(startingFolder);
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
  const files = (listing.isError ? [] : (listing.data?.files ?? [])).filter(
    (file) => !file.name.startsWith("."),
  );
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
            className="underline"
            onClick={() =>
              setFolder(folder.slice(0, Math.max(0, folder.lastIndexOf("/"))))
            }
          >
            {t.storageSpaces.back}
          </button>
          <span className="break-all">{folder}</span>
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
            {t.agentInstances.refresh}
          </Button>
        </div>
      ) : !files.length ? (
        <p>{empty}</p>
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
      <Button
        type="button"
        variant="outline"
        disabled={listing.isFetching}
        onClick={refresh}
      >
        {t.agentInstances.refresh}
      </Button>
    </section>
  );
}

function AreaRow({
  synth,
  area,
  reader,
  file,
  writable,
  open,
  changed,
  detail,
}: {
  synth: Synth;
  area: FileArea;
  reader: RefusalReader;
  file: SpaceFile;
  writable: boolean;
  open: () => void;
  changed: () => void;
  detail: string;
}) {
  const { t } = useI18n();
  const copy = t.synths.files;
  const lifetime = useFileActionLifetime();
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
      setRemoving(false);
      changed();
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
    <li className="space-y-2 rounded border p-3">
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
        {!directory && area.kind === "conversation" && (
          <Button
            type="button"
            variant="outline"
            disabled={busy}
            onClick={() =>
              void act(async () => {
                const kept = await keepInMyFiles(area.thread, {
                  path: `/mnt/spaces/home/conversations/${area.thread}/${file.path}`,
                });
                lifetime.toasts.add(toast.success(t.files.saved(kept.name)));
              })
            }
          >
            {copy.copyToMyFiles}
          </Button>
        )}
        {area.kind !== "assignment" && (!directory || whole) && (
          <Button
            type="button"
            variant="outline"
            disabled={!writable || busy}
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
      <Dialog
        open={removing}
        onOpenChange={(value) => {
          if (!value && !busy) setRemoving(false);
        }}
      >
        <DialogContent showCloseButton={!busy}>
          <DialogTitle>{copy.deleteTitle(file.name)}</DialogTitle>
          <DialogDescription>
            {whole ? copy.beforeUpgradeDeleteBody : copy.deleteBody}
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
    </li>
  );
}

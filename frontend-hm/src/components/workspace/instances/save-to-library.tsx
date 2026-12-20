"use client";

import { useQueryClient } from "@tanstack/react-query";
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
import { closeWorkspaceDialogThen } from "@/components/ui/dialog-history";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import {
  RepeatableOperation,
  saveToLibrary,
  type FileArea,
} from "@/core/agent-instances/synth-files";
import type { Sharing } from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useI18n } from "@/core/i18n/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import { AgentFileRefusal } from "./file-refusal";

/** On a shared synth it asks first, because everyone it is shared with opens the copy. */
export function SaveToLibraryButton({
  area,
  path,
  file,
  sharing,
  reader,
  disabled = false,
  saved,
  inFileMenu = false,
}: {
  area: FileArea;
  path: string;
  file: string;
  sharing: Sharing;
  reader: RefusalReader;
  disabled?: boolean;
  saved?: () => void;
  inFileMenu?: boolean;
}) {
  const { t } = useI18n();
  const copy = t.synths.files;
  const client = useQueryClient();
  const lifetime = useFileActionLifetime();
  const capture = useSpaceActionSignal(`${area.instance}:${path}`);
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [error, setError] = useState<unknown>();
  const operation = useRef(new RepeatableOperation());
  async function save() {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(undefined);
    const signal = capture();
    try {
      const result = await awaitAbortable(
        saveToLibrary(area, path, operation.current.id(path), signal),
        signal,
      );
      signal.throwIfAborted();
      operation.current.settle();
      lifetime.toasts.add(toast.success(copy.saved(result.library_path)));
      void client.invalidateQueries({ queryKey: ["file-browser"] });
      if (asking && inFileMenu && saved) {
        closeWorkspaceDialogThen(() => setAsking(false), saved);
      } else {
        setAsking(false);
        saved?.();
      }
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
  const refusal = !!error && (
    <AgentFileRefusal
      reader={reader}
      error={error}
      file={file}
      action
      unavailableMessage={copy.libraryUnavailable(file)}
    />
  );
  return (
    <>
      <Button
        type="button"
        variant="outline"
        disabled={disabled || busy}
        onClick={() => {
          setError(undefined);
          if (sharing === "shared") setAsking(true);
          else void save();
        }}
      >
        {inFileMenu ? t.synths.library.saveLibrary : copy.saveToLibrary}
      </Button>
      {!asking && refusal}
      <Dialog
        open={asking}
        onOpenChange={(open) => {
          if (!open && !busy) setAsking(false);
        }}
      >
        <DialogContent showCloseButton={!busy}>
          <DialogTitle>{copy.saveTitle(file, reader.name)}</DialogTitle>
          <DialogDescription>{copy.saveBody(reader.name)}</DialogDescription>
          {refusal}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={() => setAsking(false)}
            >
              {t.common.cancel}
            </Button>
            <Button type="button" disabled={busy} onClick={() => void save()}>
              {copy.saveToLibrary}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

"use client";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  closeWorkspaceDialogThen,
  useDialogOpen,
} from "@/components/ui/dialog-history";
import { Textarea } from "@/components/ui/textarea";
import { putAgentFile } from "@/core/agent-instances/agent-files";
import * as api from "@/core/agent-instances/api";
import { retryFileRead } from "@/core/agent-instances/file-reads";
import {
  fileOutcome,
  unansweredWrite,
} from "@/core/agent-instances/file-status";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import { awaitAbortable } from "@/core/api/abort";
import { readBrowserText } from "@/core/file-areas/browser-protocol";
import { useI18n } from "@/core/i18n/hooks";
import { StorageRequestError, type SpaceFile } from "@/core/spaces/api";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import { PendingFileChange } from "./file-operation-notice";
import { AgentFileRefusal } from "./file-refusal";

// Recreate the editor entry when Back needs confirmation without remounting the field.
function EditorEntry({ back }: { back: () => void }) {
  useDialogOpen({
    open: true,
    onOpenChange: (open) => {
      if (!open) back();
    },
  });
  return null;
}

export function AgentTextEditor({
  instance,
  reader: person,
  file,
  editable,
  close,
  changed,
  observe,
  existing,
  showCopy,
}: {
  instance: { id: string };
  reader: RefusalReader;
  file: SpaceFile;
  editable: boolean;
  close: () => void;
  changed: () => void;
  existing: readonly string[];
  showCopy: (path: string) => void;
  observe: (id: string, path: string) => void;
}) {
  const { t } = useI18n();
  const copy = t.storageSpaces;
  const words = t.synths.library;
  const [entry, rearm] = useState(0);
  const [leaving, ask] = useState(false);
  const [conflict, setConflict] = useState(false);
  const field = useRef<HTMLTextAreaElement>(null);
  function finish() {
    if (checking) observe(checking, file.path);
    close();
  }
  const id = useId();
  const captureSignal = useSpaceActionSignal();
  const [text, setText] = useState("");
  const [revision, setRevision] = useState<string>();
  const [error, setError] = useState<unknown>();
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState<string>();
  const busyRef = useRef(false);
  const pending = useRef<
    | {
        operation: string;
        text: string;
        revision?: string;
        path: string;
      }
    | undefined
  >(undefined);
  const reader = useRef<AbortController | undefined>(undefined);
  const dirty = useRef(false);
  const [reading, setReading] = useState(false);
  const load = useCallback(
    async (keepDraft: boolean) => {
      reader.current?.abort();
      const controller = new AbortController();
      reader.current = controller;
      const owner = AbortSignal.any([controller.signal, captureSignal()]);
      const signal = AbortSignal.any([owner, AbortSignal.timeout(20_000)]);
      setReading(true);
      setError(undefined);
      pending.current = undefined;
      try {
        const value = await retryFileRead(
          () => readBrowserText(instance.id, file.path, signal),
          signal,
        );
        if (owner.aborted) return;
        if (!keepDraft || !dirty.current) {
          setText(value.text);
          dirty.current = false;
        }
        setRevision(value.sha256);
      } catch (failure) {
        if (!owner.aborted) setError(failure);
      } finally {
        if (!owner.aborted) setReading(false);
      }
    },
    [instance.id, file.path, captureSignal],
  );
  useEffect(() => {
    void load(false);
    return () => reader.current?.abort();
  }, [load]);
  function nextCopy() {
    const dot = file.name.lastIndexOf(".");
    const head =
      dot > 0 ? file.path.slice(0, dot - file.name.length) : file.path;
    const suffix = dot > 0 ? file.name.slice(dot) : "";
    const paths = new Set(existing);
    for (let n = 1; ; n++) {
      const path = head + (n === 1 ? " (Copy)" : " (Copy " + n + ")") + suffix;
      if (!paths.has(path)) return path;
    }
  }
  async function save(asCopy = false) {
    if (!editable || !revision || reading || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(undefined);
    const signal = captureSignal();
    pending.current ??= {
      operation: api.operationID(),
      text,
      path: asCopy ? nextCopy() : file.path,
      revision: asCopy ? undefined : revision,
    };
    const captured = pending.current;
    try {
      const result = await awaitAbortable(
        putAgentFile(
          instance.id,
          captured.path,
          new Blob([captured.text], { type: "text/plain;charset=utf-8" }),
          captured.operation,
          captured.revision
            ? { signal, expectedSha256: captured.revision }
            : { signal },
        ),
        signal,
      );
      signal.throwIfAborted();
      setRevision(result.sha256);
      pending.current = undefined;
      changed();
      if (asCopy) {
        closeWorkspaceDialogThen(close, () => showCopy(result.path));
        toast.success(
          words.savedCopy(result.path.split("/").at(-1)!, file.name),
        );
      } else {
        toast.success(words.saved(file.name));
        close();
      }
    } catch (failure) {
      if (!signal.aborted) {
        if (unansweredWrite(failure)) {
          setChecking(captured.operation);
          return;
        }
        if (
          failure instanceof api.InstanceApiError &&
          failure.reason === "file-changed"
        ) {
          setConflict(true);
          pending.current = undefined;
          return;
        }
        setError(failure);
        if (
          failure instanceof api.InstanceApiError &&
          (failure.reason !== "file-write-failed" || fileOutcome(failure))
        )
          pending.current = undefined;
      }
    } finally {
      if (!signal.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }
  function dismiss() {
    if (dirty.current && !checking) ask(true);
    else finish();
  }
  return (
    <>
      <EditorEntry
        key={entry}
        back={() => {
          if (busy || (dirty.current && !checking)) rearm((value) => value + 1);
          if (!busy) dismiss();
        }}
      />
      <Dialog
        historyEntry={false}
        open
        onOpenChange={(open) => {
          if (!open && !busy) dismiss();
        }}
      >
        <DialogContent
          className="library-editor flex w-full flex-col md:max-w-none"
          showCloseButton={false}
          onOpenAutoFocus={(e) => {
            if (field.current) {
              e.preventDefault();
              field.current.focus();
            }
          }}
        >
          <DialogTitle className="max-h-[22dvh] shrink-0 overflow-y-auto wrap-anywhere">
            {file.name}
          </DialogTitle>
          <DialogDescription>{words.editing}</DialogDescription>
          {revision !== undefined ? (
            <>
              {conflict && (
                <div
                  role="alert"
                  className="bg-warn-bg max-h-[32dvh] shrink-0 space-y-2 overflow-y-auto rounded-lg p-3"
                >
                  <p>{words.conflict}</p>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      variant="outline"
                      disabled={busy || !editable || !!checking}
                      onClick={() => void save(true)}
                    >
                      {words.saveCopy}
                    </Button>
                    <Button disabled={busy} variant="outline" onClick={finish}>
                      {words.discard}
                    </Button>
                  </div>
                </div>
              )}
              <label className="sr-only wrap-anywhere" htmlFor={id}>
                {words.text(file.name)}
              </label>
              <Textarea
                id={id}
                ref={field}
                autoFocus
                className="min-h-12 min-w-0 flex-1 resize-none text-base"
                value={text}
                readOnly={!editable}
                disabled={busy || reading || !!checking}
                onChange={(event) => {
                  dirty.current = true;
                  pending.current = undefined;
                  setText(event.target.value);
                }}
              />
            </>
          ) : (
            !error && <p role="status">{t.common.loading}</p>
          )}

          {checking && (
            <PendingFileChange
              instance={instance.id}
              operation={checking}
              file={file.name}
              changed={() => {
                changed();
                close();
              }}
              cleanFailure={() => {
                pending.current = undefined;
                setChecking(undefined);
                setError(
                  new api.InstanceApiError(
                    503,
                    "Write refused",
                    "file-write-failed",
                    undefined,
                    { file_outcome: "nothing-changed" },
                  ),
                );
              }}
            />
          )}
          {error instanceof StorageRequestError && error.status === 415 ? (
            <p role="status">{copy.noEditor}</p>
          ) : (
            !!error && (
              <AgentFileRefusal
                reader={person}
                error={error}
                file={file.name}
                action
              />
            )
          )}
          <DialogFooter className="flex-row [&>button]:flex-1 md:[&>button]:max-w-36">
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={dismiss}
            >
              {t.common.cancel}
            </Button>
            {editable && !checking && fileOutcome(error) !== "unconfirmed" && (
              <Button
                type="button"
                disabled={busy || reading || conflict || revision === undefined}
                onClick={() => void save()}
              >
                {t.common.save}
              </Button>
            )}
          </DialogFooter>
          <Dialog open={leaving} onOpenChange={ask}>
            <DialogContent>
              <DialogTitle>{words.leave}</DialogTitle>
              <DialogDescription>{words.unsaved}</DialogDescription>
              <DialogFooter>
                <Button onClick={() => ask(false)}>{words.keep}</Button>
                <Button
                  variant="outline"
                  onClick={() =>
                    closeWorkspaceDialogThen(() => ask(false), finish)
                  }
                >
                  {words.discard}
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
        </DialogContent>
      </Dialog>
    </>
  );
}

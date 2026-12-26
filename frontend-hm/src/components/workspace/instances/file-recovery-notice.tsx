"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import {
  acceptFileChange,
  getFileRecovery,
  type PendingFileOperation,
} from "@/core/agent-instances/synth-files";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

const MINUTE = 60_000;
/** A long label takes a second line instead of leaving a narrow window. */
const WRAPS = "h-auto min-h-9 max-w-full whitespace-normal";

/** The unfinished file changes of a synth that the reader may accept. */
export function useFileRecovery(instance: string, enabled = true) {
  const { user } = useAuth();
  const query = useQuery({
    queryKey: [
      "agent-instances",
      user?.id,
      user?.system_role,
      user?.permissions,
      instance,
      "file-recovery",
    ],
    queryFn: ({ signal }) => getFileRecovery(instance, signal),
    enabled: enabled && !!user,
    retry: false,
    staleTime: 0,
    refetchInterval: MINUTE,
  });
  return {
    operations: query.isError ? [] : (query.data?.operations ?? []),
    isSuccess: query.isSuccess,
    refetch: query.refetch,
  };
}

/** Shown after a minute to a person whose work waits for a change they are not shown. */
export function WaitingForChange({ reader }: { reader: RefusalReader }) {
  const { t } = useI18n();
  const [waited, setWaited] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setWaited(true), MINUTE);
    return () => clearTimeout(timer);
  }, []);
  const copy = t.agentInstances.files.recovery;
  return waited ? (
    <p role="status">
      {reader.isOwner
        ? copy.readerOwner(reader.name)
        : reader.owner === null
          ? copy.readerOwnerless(reader.name)
          : copy.reader(reader.name, reader.owner)}
    </p>
  ) : null;
}

function describe(
  operation: PendingFileOperation,
  copy: ReturnType<typeof useI18n>["t"]["agentInstances"]["files"]["recovery"],
): string {
  const path = operation.path;
  if (operation.place === "other-task") return copy.otherTask;
  if (path === null || operation.place === "other-conversation")
    return copy.otherConversation;
  switch (operation.action) {
    case "mkdir":
      return copy.folder(path);
    case "remove":
      return copy.remove(path);
    case "copy":
      return copy.copy(path);
    default:
      return copy.save(path);
  }
}

export function FileRecoveryNotice({
  instance,
  operations,
  changed,
}: {
  instance: { id: string; name: string };
  operations: readonly PendingFileOperation[];
  changed: () => void;
}) {
  const { t } = useI18n();
  const copy = t.agentInstances.files.recovery;
  const client = useQueryClient();
  const capture = useSpaceActionSignal(instance.id);
  const [selection, setSelection] = useState<PendingFileOperation>();
  const [acknowledged, setAcknowledged] = useState(false);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [outcome, setOutcome] = useState<"accepted" | "unknown">();
  const selected = operations.find(
    (operation) => operation.operation_id === selection?.operation_id,
  );
  async function accept(operation: PendingFileOperation) {
    if (busyRef.current || !acknowledged) return;
    busyRef.current = true;
    setBusy(true);
    setOutcome(undefined);
    const owner = capture();
    const signal = AbortSignal.any([owner, AbortSignal.timeout(30_000)]);
    try {
      await awaitAbortable(
        acceptFileChange(instance.id, operation, signal),
        signal,
      );
      if (!owner.aborted) setOutcome("accepted");
    } catch {
      if (!owner.aborted) setOutcome("unknown");
    } finally {
      if (!owner.aborted) {
        busyRef.current = false;
        setBusy(false);
        setSelection(undefined);
        setAcknowledged(false);
        void client.invalidateQueries({ queryKey: ["agent-instances"] });
        changed();
      }
    }
  }
  if (!operations.length && !outcome) return null;
  return (
    <>
      {operations.length > 0 && (
        <section className="space-y-2 rounded-md border p-3">
          <p>{copy.pending(instance.name)}</p>
          {operations.map((operation) => (
            <div key={operation.operation_id} className="space-y-1">
              <p className="[overflow-wrap:anywhere]">
                {describe(operation, copy)}
              </p>
              <Button
                type="button"
                variant="outline"
                className={WRAPS}
                disabled={busy}
                onClick={() => {
                  setSelection(operation);
                  setAcknowledged(false);
                }}
              >
                {copy.accept}
              </Button>
            </div>
          ))}
        </section>
      )}
      {outcome && (
        <p role="status">
          {outcome === "accepted" ? copy.settled : copy.unknown}
        </p>
      )}
      <Dialog
        open={!!selected}
        onOpenChange={(open) => {
          if (!open && !busy) setSelection(undefined);
        }}
      >
        {selected && (
          // In a low window a header and buttons that stay would cover the rest.
          <DialogContent
            showCloseButton={!busy}
            className="[@media(height<500px)]:*:static!"
          >
            <DialogTitle>{copy.accept}</DialogTitle>
            <DialogDescription>
              {copy.confirm(instance.name, selected.place === "other-task")}
            </DialogDescription>
            <p className="[overflow-wrap:anywhere]">
              {describe(selected, copy)}
            </p>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={acknowledged}
                onChange={(event) => setAcknowledged(event.target.checked)}
              />
              {copy.acknowledge}
            </label>
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                disabled={busy}
                onClick={() => setSelection(undefined)}
              >
                {t.common.cancel}
              </Button>
              <Button
                type="button"
                className={WRAPS}
                disabled={!acknowledged || busy}
                onClick={() => void accept(selected)}
              >
                {copy.accept}
              </Button>
            </DialogFooter>
          </DialogContent>
        )}
      </Dialog>
    </>
  );
}

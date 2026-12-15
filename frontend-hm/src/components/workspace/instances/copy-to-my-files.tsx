"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useStorage } from "@/core/features";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useStorageCopy } from "@/core/file-areas/storage-copy";
import { copySynthFileToMyFiles, type SynthFileSource } from "@/core/files/api";
import { MY_FILES_QUERY_KEY } from "@/core/files/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

/** The person's own copy of a file they can open; it works while the synth is paused. */
export function CopyToMyFilesButton({
  source,
  onCopied,
}: {
  source: SynthFileSource;
  onCopied?: () => void;
}) {
  const { user } = useAuth();
  const storage = useStorage();
  const client = useQueryClient();
  const lifetime = useFileActionLifetime();
  const words = useStorageCopy("files");
  const t = words.t;
  const capture = useSpaceActionSignal(JSON.stringify(source));
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const available =
    storage.state === "off" ||
    (storage.state !== "unavailable" && storage.own === "ready");
  async function copy() {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    const signal = capture();
    try {
      const kept = await awaitAbortable(
        copySynthFileToMyFiles(source, signal),
        signal,
      );
      signal.throwIfAborted();
      lifetime.toasts.add(
        toast.success(
          onCopied
            ? t.synths.library.copied(kept.name)
            : t.files.saved(kept.name),
        ),
      );
      onCopied?.();
      void client.invalidateQueries({ queryKey: MY_FILES_QUERY_KEY });
    } catch (failure) {
      if (!signal.aborted)
        lifetime.toasts.add(words.error(failure, t.files.saveFailed));
    } finally {
      if (!signal.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }
  return (
    <Button
      type="button"
      variant="outline"
      disabled={
        busy || !available || !hasCeiling(user?.permissions, "threads:write")
      }
      onClick={() => void copy()}
    >
      {t.synths.files.copyToMyFiles}
    </Button>
  );
}

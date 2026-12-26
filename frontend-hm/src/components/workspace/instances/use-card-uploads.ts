"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { noteGivenFile } from "@/core/agent-instances/card";
import { useAgentFileTransfers } from "@/core/agent-instances/file-transfers";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { waitBeforeLeaving } from "@/core/threads/kept-draft";

// Apart from the card: the page holds the uploads, and loads the card only for
// a synth's conversation.

/** Where the card keeps what it has seen of the library's folders. */
export const listingsKey = (user: string | undefined, synth: string) =>
  ["agent-instances", user, synth, "card-file"] as const;

/**
 * The files chosen on the card on their way into the library. Held by the page:
 * the card moves when the first message is sent, or goes with its tab, and an
 * upload must not end there. Nor by a sign-in, which waits until it is noted.
 */
export function useCardUploads(synth: SynthDetail | null, refresh: () => void) {
  const id = synth?.id ?? "";
  const client = useQueryClient();
  const { user } = useAuth();
  const transfers = useAgentFileTransfers({
    instanceId: id,
    folder: "",
    scope: `${id}:card`,
    enabled: synth?.status === "active",
    changed: () => undefined,
  });
  const rowsFor = useRef(new Map<string, number>());
  const noting = useRef(new Set<string>());
  const [failed, setFailed] = useState(false);
  const [arrived, setArrived] = useState<string[]>([]);
  const unnoted = useRef(false);
  const latest = useRef(refresh);
  latest.current = refresh;
  const { rows, remove } = transfers;
  useEffect(() => {
    for (const row of rows) {
      const number = rowsFor.current.get(row.id);
      const path = row.result?.path;
      if (number === undefined || !path || noting.current.has(row.id)) continue;
      noting.current.add(row.id);
      setFailed(false);
      void noteGivenFile(id, number, path)
        .then(
          () => {
            // Under a name that was looked for before, the old answer says gone.
            void client.invalidateQueries({
              queryKey: listingsKey(user?.id, id),
            });
            setArrived((all) => [
              ...all,
              path.split("/").at(-1) ?? row.file.name,
            ]);
            latest.current();
          },
          () => {
            unnoted.current = true;
            setFailed(true);
          },
        )
        .finally(() => remove(row.id));
    }
  }, [rows, remove, id, client, user?.id]);

  /** Every file that would be lost with the page: it is there once it is noted. */
  const underWay = rows
    .filter(({ status }) => status !== "failed")
    .map(({ file, percentage }) => ({ name: file.name, percentage }));
  const busy = underWay.length > 0;
  const refused = rows.filter(({ status }) => status === "failed");
  const now = useRef({ busy, refused });
  now.current = { busy, refused };
  const waiting = useRef<(() => void)[]>([]);
  useEffect(() => {
    if (!busy) for (const go of waiting.current.splice(0)) go();
  }, [busy]);
  useEffect(() => {
    const held = waiting.current;
    const remove = waitBeforeLeaving(async () => {
      if (!now.current.busy) return true;
      const before = new Set(now.current.refused.map((row) => row.id));
      unnoted.current = false;
      await new Promise<void>((go) => held.push(go));
      return (
        !unnoted.current &&
        now.current.refused.every((row) => before.has(row.id))
      );
    });
    return () => {
      remove();
      for (const go of held.splice(0)) go();
    };
  }, []);
  return {
    failed,
    underWay,
    refused,
    /** The names under which files were noted since this page was opened. */
    arrived,
    /** What the card shows of them: one that is saved is told by its own line. */
    rows: (number: number) =>
      rows.filter(
        (row) =>
          row.status !== "saved" && rowsFor.current.get(row.id) === number,
      ),
    add: (number: number, file: File) => {
      for (const row of transfers.add([file])) rowsFor.current.set(row, number);
    },
    retry: transfers.retry,
    remove,
  };
}

export type CardUploads = ReturnType<typeof useCardUploads>;

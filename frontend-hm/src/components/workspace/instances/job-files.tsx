"use client";

import { useQueries } from "@tanstack/react-query";
import { FileText } from "lucide-react";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { changeAgentFile } from "@/core/agent-instances/agent-files";
import { operationID } from "@/core/agent-instances/api";
import { forgetGivenFile } from "@/core/agent-instances/card";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import type { SynthDetail, SynthNeed } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { readAgentFolder } from "@/core/file-areas/browser-reads";
import { useI18n } from "@/core/i18n/hooks";

import { AgentTransferRow } from "./agent-file-transfer";
import { AgentFileRefusal } from "./file-refusal";
import { CONTROL, ROW, WORDS } from "./job-services";
import { useKeptFocus } from "./kept-focus";
import { listingsKey, type CardUploads } from "./use-card-uploads";
import { useSynthStartCopy } from "./use-synth-start-copy";

/** The card of what a job needs, in the first conversation and in the settings. */
export function CardFrame({
  place,
  done,
  heading: Heading,
  children,
}: {
  /** Where this card stands, to give it back the focus it had there. */
  place: string;
  done: boolean;
  heading: "h2" | "h3";
  children: React.ReactNode;
}) {
  const copy = useSynthStartCopy().card;
  const title = done ? copy.has : copy.needs;
  const part = useRef<HTMLElement>(null);
  const onFocus = useKeptFocus(place, part);
  return (
    <section
      ref={part}
      onFocus={onFocus}
      aria-label={title}
      data-theme-part="card"
      className="bg-card w-full rounded-[var(--card-radius)] border p-3 text-sm"
    >
      <Heading className="font-bold">{title}</Heading>
      {children}
    </section>
  );
}

/** One item of the card's list for each file, with its control inside. */
export function FileRow({
  ref,
  title,
  status,
  children,
}: {
  ref: React.Ref<HTMLLIElement>;
  title: string;
  status: string;
  children: React.ReactNode;
}) {
  return (
    <li ref={ref} tabIndex={-1} className={ROW}>
      <span
        aria-hidden="true"
        className="bg-muted text-muted-foreground self-start rounded-md p-2"
      >
        <FileText className="size-4" />
      </span>
      <div className={WORDS}>
        <p className="font-medium">{title}</p>
        <p className="text-muted-foreground" role="status">
          {status}
        </p>
      </div>
      {children}
    </li>
  );
}

export { useCardUploads } from "./use-card-uploads";
export type { CardUploads };

type FileNeed = Extract<SynthNeed, { file: unknown }>;

/** Whether a file noted for the library is still there; undefined until it was looked for. */
export function useKeptFiles(
  synth: string,
  files: readonly FileNeed[],
  given: Record<string, string>,
) {
  // Somebody may have removed a noted file under "Files" since: look for it.
  const { user } = useAuth();
  const kept = files.map((need, number) =>
    need.for === "library" ? given[number] : undefined,
  );
  const listings = useQueries({
    queries: kept.map((name) => ({
      queryKey: [...listingsKey(user?.id, synth), name],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        readAgentFolder(synth, name!.split("/").slice(0, -1).join("/"), signal),
      enabled: !!name,
      retry: false,
      staleTime: 0,
    })),
  });
  return (number: number) => {
    const listing = listings[number]!;
    if (listing.data)
      return (
        listing.data.truncated ||
        listing.data.files.some((file) => file.path === kept[number])
      );
    // A folder that is gone took the file with it, and one that can't be read
    // shows nothing: the row asks again.
    return listing.isError ? false : undefined;
  };
}

/** The control of a file the synth keeps: adding one, and taking it out again. */
export function LibraryFile({
  synth,
  reader,
  uploads,
  number,
  title,
  name,
  missing,
  save,
  settle,
}: {
  synth: SynthDetail;
  reader: RefusalReader;
  uploads: CardUploads;
  number: number;
  title: string;
  name: string | undefined;
  missing: boolean;
  save: (change: Promise<unknown>) => void;
  settle: () => void;
}) {
  const copy = useSynthStartCopy().card;
  const { t } = useI18n();
  const input = useRef<HTMLInputElement>(null);
  const [asking, setAsking] = useState(false);
  const removed = useRef(false);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<unknown>();
  const rows = uploads.rows(number);

  async function remove() {
    if (!name) return;
    setBusy(true);
    setRefused(undefined);
    try {
      await changeAgentFile(synth.id, {
        operation_id: operationID(),
        action: "remove",
        path: name,
      });
      removed.current = true;
      setAsking(false);
      save(forgetGivenFile(synth.id, number));
    } catch (error) {
      setRefused(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <input
        ref={input}
        type="file"
        hidden
        aria-label={title}
        onChange={(event) => {
          const chosen = event.target.files?.[0];
          if (chosen) {
            uploads.add(number, chosen);
            settle();
          }
          event.target.value = "";
        }}
      />
      {missing ? (
        <Button
          type="button"
          variant="outline"
          className={CONTROL}
          aria-label={`${copy.add}: ${title}`}
          disabled={
            synth.status !== "active" ||
            rows.some((row) => row.status === "uploading")
          }
          onClick={() => input.current?.click()}
        >
          {copy.add}
        </Button>
      ) : (
        <Button
          type="button"
          variant="outline"
          className={CONTROL}
          aria-label={`${copy.remove}: ${title}`}
          disabled={synth.status !== "active"}
          onClick={() => setAsking(true)}
        >
          {copy.remove}
        </Button>
      )}
      {rows.length > 0 && (
        <div className="col-span-full">
          {rows.map((row) => (
            <AgentTransferRow
              key={row.id}
              reader={reader}
              row={row}
              retry={() => uploads.retry(row.id)}
              remove={() => uploads.remove(row.id)}
            />
          ))}
        </div>
      )}
      <Dialog
        open={asking}
        onOpenChange={(open) => {
          if (!open && !busy) setAsking(false);
        }}
      >
        <DialogContent
          showCloseButton={!busy}
          aria-describedby={undefined}
          onCloseAutoFocus={(event) => {
            if (!removed.current) return;
            removed.current = false;
            event.preventDefault();
            settle();
          }}
        >
          <DialogTitle>{t.synths.library.deleteTitle}</DialogTitle>
          <p className="font-semibold wrap-anywhere">{name}</p>
          <p>
            {synth.sharing === "shared"
              ? t.synths.library.deleteLibrary(synth.name)
              : t.synths.library.deletePrivate}
          </p>
          {!!refused && (
            <AgentFileRefusal
              reader={reader}
              error={refused}
              file={name}
              action
            />
          )}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={() => setAsking(false)}
            >
              {t.common.cancel}
            </Button>
            <Button
              type="button"
              variant="destructive"
              disabled={busy}
              onClick={() => void remove()}
            >
              {t.synths.library.remove}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

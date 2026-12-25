"use client";

import { useQueries, useQueryClient } from "@tanstack/react-query";
import { FileText } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { usePromptInputController } from "@/components/ai-elements/prompt-input";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { changeAgentFile } from "@/core/agent-instances/agent-files";
import { operationID } from "@/core/agent-instances/api";
import {
  forgetGivenFile,
  hideCard,
  keepFirstConversation,
  noteGivenFile,
} from "@/core/agent-instances/card";
import { useAgentFileTransfers } from "@/core/agent-instances/file-transfers";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { readAgentFolder } from "@/core/file-areas/browser-reads";
import { useI18n } from "@/core/i18n/hooks";

import { AgentTransferRow } from "./agent-file-transfer";
import { AgentFileRefusal } from "./file-refusal";
import {
  CONTROL,
  ROW,
  ServiceReturn,
  ServiceRows,
  useServiceNeeds,
  WORDS,
} from "./job-services";
import { useKeptFocus } from "./kept-focus";
import { useSynthStartCopy } from "./use-synth-start-copy";

/** The names of the files the person has sent in this conversation. */
function sentFiles(messages: readonly SentMessage[]) {
  return new Set(
    messages.flatMap((message) => {
      const files = message.additional_kwargs?.files;
      return message.type === "human" && Array.isArray(files)
        ? files.map((file) => (file as { filename?: string }).filename)
        : [];
    }),
  );
}

type SentMessage = {
  type: string;
  additional_kwargs?: Record<string, unknown>;
};

/** Where the card keeps what it has seen of the library's folders. */
const listingsKey = (user: string | undefined, synth: string) =>
  ["agent-instances", user, synth, "card-file"] as const;

/**
 * The files chosen on the card on their way into the library. Held by the page:
 * the card moves when the first message is sent, and an upload must not end there.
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
      void noteGivenFile(id, number, path).then(
        () => {
          // Under a name that was looked for before, the old answer says gone.
          void client.invalidateQueries({
            queryKey: listingsKey(user?.id, id),
          });
          latest.current();
        },
        () => setFailed(true),
      );
      remove(row.id);
    }
  }, [rows, remove, id, client, user?.id]);
  return {
    failed,
    rows: (number: number) =>
      rows.filter((row) => rowsFor.current.get(row.id) === number),
    add: (number: number, file: File) => {
      for (const row of transfers.add([file])) rowsFor.current.set(row, number);
    },
    retry: transfers.retry,
    remove,
  };
}

type CardUploads = ReturnType<typeof useCardUploads>;

interface JobCardProps {
  uploads: CardUploads;
  synth: SynthDetail;
  reader: RefusalReader;
  threadId: string;
  messages: readonly SentMessage[];
  /** Attached from "My files" or a conversation: saved already, so no upload. */
  saved: readonly { path?: string; filename: string }[];
  /** Whether a file can be attached to a message here now. */
  canAttach: boolean;
  refresh: () => void;
  /** Holds the conversation in which something was still missing on this visit. */
  missingIn: React.RefObject<string | null>;
  /** Where the focus goes when the card is put away. */
  hidden: () => void;
}

/** What the job of a synth still needs, in its owner's first conversation. */
export function JobCard(props: JobCardProps) {
  const { synth, threadId, refresh } = props;
  const job = synth.job;
  const owner = isOwner(synth);
  const unclaimed =
    owner && job?.conversation === null && synth.status === "active";
  const latest = useRef(refresh);
  latest.current = refresh;
  useEffect(() => {
    if (!unclaimed) return;
    // Refused where the conversation is somebody else's: then nothing changes.
    void keepFirstConversation(synth.id, threadId).then(
      () => latest.current(),
      () => undefined,
    );
  }, [unclaimed, synth.id, threadId]);

  const [hidden, setHidden] = useState(false);
  if (
    !owner ||
    !job ||
    job.hidden ||
    hidden ||
    (job.conversation !== null && job.conversation !== threadId)
  )
    return null;
  return <Card {...props} job={job} hide={() => setHidden(true)} />;
}

function KeptFocus({
  place,
  ...section
}: { place: string } & React.ComponentProps<"section">) {
  const part = useRef<HTMLElement>(null);
  const onFocus = useKeptFocus(place, part);
  return <section ref={part} onFocus={onFocus} {...section} />;
}

function Card({
  synth,
  job,
  reader,
  threadId,
  messages,
  saved,
  canAttach,
  refresh,
  missingIn,
  uploads,
  hidden: left,
  hide,
}: JobCardProps & {
  job: NonNullable<SynthDetail["job"]>;
  hide: () => void;
}) {
  const words = useSynthStartCopy();
  const copy = words.card;
  const { locale } = useI18n();
  const language = locale === "zh-CN" ? "zh" : "en";
  const { attachments, personAttached } = usePromptInputController();
  // Both are in the message, however the file came.
  const inMessage = [...attachments.files, ...saved];
  const files = job.needs.flatMap((need) => ("file" in need ? [need] : []));
  // Read also while the card is not there: they decide whether it is.
  const services = useServiceNeeds(
    synth,
    job.needs.flatMap((need) => ("service" in need ? [need] : [])),
  );
  // Somebody may have removed a noted file under "Files" since: look for it.
  const { user } = useAuth();
  const kept = files.map((need, number) =>
    need.for === "library" ? job.given[number] : undefined,
  );
  const listings = useQueries({
    queries: kept.map((name) => ({
      queryKey: [...listingsKey(user?.id, synth.id), name],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        readAgentFolder(
          synth.id,
          name!.split("/").slice(0, -1).join("/"),
          signal,
        ),
      enabled: !!name,
      retry: false,
      staleTime: 0,
    })),
  });
  const there = (number: number) => {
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
  const [failed, setFailed] = useState(false);
  const latest = useRef(refresh);
  latest.current = refresh;
  const save = (change: Promise<unknown>) => {
    setFailed(false);
    void change.then(refresh, () => setFailed(true));
  };

  const sent = sentFiles(messages);
  const states = files.map((need, number) => {
    const name = job.given[number];
    if (!name) return { at: "missing" as const };
    if (need.for === "library")
      return there(number) === false
        ? { at: "missing" as const }
        : { at: "kept" as const, name, known: there(number) === true };
    if (sent.has(name)) return { at: "sent" as const, name };
    return inMessage.some((part) => part.filename === name)
      ? { at: "attached" as const, name }
      : { at: "missing" as const };
  });
  // A time has no row yet, so nothing says that all is there.
  // A file attached to the message is for the row whose button was used, else for
  // the only row that is open.
  const open = states.flatMap((state, number) =>
    files[number]!.for === "message" && state.at === "missing" ? [number] : [],
  );
  const openRows = useRef(open);
  openRows.current = open;
  const rows = useRef<(HTMLLIElement | null)[]>([]);
  // The pressed button goes with the answer, so the focus moves to its row.
  const settle = (number: number) => rows.current[number]?.focus();
  const waiting = useRef<number | null>(null);
  // It ends with the window that was opened: what is pasted or dropped later, or
  // chosen after a cancelled window, is not the file that was asked for.
  useEffect(() => {
    const over = () => {
      waiting.current = null;
    };
    const cancelled = ({ target }: Event) => {
      if (target instanceof HTMLInputElement && target.type === "file") over();
    };
    document.addEventListener("cancel", cancelled, true);
    document.addEventListener("paste", over, true);
    document.addEventListener("drop", over, true);
    return () => {
      document.removeEventListener("cancel", cancelled, true);
      document.removeEventListener("paste", over, true);
      document.removeEventListener("drop", over, true);
    };
  }, []);
  // Only what the person attaches now is noted: never what a returning page,
  // a refused message or anything else puts back into the message.
  useEffect(
    () =>
      personAttached.subscribe(([filename]) => {
        // A choice ends the press, also one of which every file was refused.
        const asked = waiting.current;
        waiting.current = null;
        if (!filename) return;
        const number =
          asked ??
          (openRows.current.length === 1 ? openRows.current[0] : undefined);
        if (number === undefined) return;
        if (asked !== null) rows.current[asked]?.focus();
        setFailed(false);
        // The file is this conversation's, so the card is claimed for it first: a
        // claim that takes over from a deleted one drops what was attached before.
        const note = () => noteGivenFile(synth.id, number, filename);
        void (
          job.conversation === threadId
            ? note()
            : keepFirstConversation(synth.id, threadId).then(note)
        ).then(
          () => latest.current(),
          () => setFailed(true),
        );
      }),
    [personAttached, synth.id, threadId, job.conversation],
  );

  // Until a noted file or a service was looked for, nothing is concluded from it.
  const looking =
    services.state === "looking" ||
    states.some((state) => state.at === "kept" && !state.known);
  const done =
    !looking &&
    services.state !== "missing" &&
    !job.needs.some((need) => "time" in need) &&
    states.every((state) => state.at !== "missing");
  if (looking && missingIn.current !== threadId) return null;
  // Somebody back from a sign-in finds the card, also when nothing is missing now.
  if (!done || services.returned) missingIn.current = threadId;
  const empty = !files.length && services.state === "none";
  if (empty || (done && missingIn.current !== threadId)) return null;

  return (
    <KeptFocus
      place={synth.id}
      aria-label={done ? copy.has : copy.needs}
      data-theme-part="card"
      className="bg-card w-full rounded-[var(--card-radius)] border p-3 text-sm"
    >
      <h3 className="font-bold">{done ? copy.has : copy.needs}</h3>
      <ul className="@container divide-y">
        {files.map((need, number) => {
          const state = states[number]!;
          const title = need.file[language];
          return (
            <li
              key={number}
              ref={(element) => {
                rows.current[number] = element;
              }}
              tabIndex={-1}
              className={ROW}
            >
              <span
                aria-hidden="true"
                className="bg-muted text-muted-foreground self-start rounded-md p-2"
              >
                <FileText className="size-4" />
              </span>
              <div className={WORDS}>
                <p className="font-medium">{title}</p>
                <p className="text-muted-foreground" role="status">
                  {state.at === "attached"
                    ? copy.attached(state.name)
                    : state.at === "sent"
                      ? copy.sent(state.name)
                      : state.at === "kept"
                        ? copy.kept(state.name)
                        : need.for === "library"
                          ? copy.keeps
                          : copy.message(synth.name)}
                </p>
              </div>
              {need.for === "message" ? (
                state.at === "missing" && (
                  <Button
                    type="button"
                    variant="outline"
                    className={CONTROL}
                    aria-label={`${copy.add}: ${title}`}
                    disabled={!canAttach}
                    onClick={() => {
                      waiting.current = number;
                      attachments.openFileDialog();
                    }}
                  >
                    {copy.add}
                  </Button>
                )
              ) : (
                <LibraryFile
                  synth={synth}
                  reader={reader}
                  uploads={uploads}
                  number={number}
                  title={title}
                  name={job.given[number]}
                  missing={state.at === "missing"}
                  save={save}
                  settle={() => settle(number)}
                />
              )}
            </li>
          );
        })}
        <ServiceRows services={services} />
      </ul>
      <ServiceReturn services={services} />
      {(failed || uploads.failed) && (
        <p role="alert" className="text-destructive mb-2">
          {copy.failed}
        </p>
      )}
      <Button
        type="button"
        variant="link"
        className="px-0 underline"
        // Gone once it is saved: a card that only seemed gone would come back.
        onClick={() =>
          save(
            hideCard(synth.id).then(() => {
              hide();
              left();
            }),
          )
        }
      >
        {copy.hide}
      </Button>
    </KeptFocus>
  );
}

/** The control of a file the synth keeps: adding one, and taking it out again. */
function LibraryFile({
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

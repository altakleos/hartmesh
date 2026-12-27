"use client";

import { useEffect, useRef, useState } from "react";

import { usePromptInputController } from "@/components/ai-elements/prompt-input";
import { Button } from "@/components/ui/button";
import {
  hideCard,
  keepFirstConversation,
  noteGivenFile,
} from "@/core/agent-instances/card";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import { useI18n } from "@/core/i18n/hooks";
import { useHasRepeating } from "@/core/synth-tasks/hooks";
import { waitBeforeLeaving } from "@/core/threads/kept-draft";

import {
  CardFrame,
  FileRow,
  LibraryFile,
  useKeptFiles,
  type CardUploads,
} from "./job-files";
import {
  CONTROL,
  ServiceReturn,
  ServiceRows,
  useServiceNeeds,
} from "./job-services";
import { TimeRow } from "./job-time";
import { useSynthStartCopy } from "./use-synth-start-copy";

/** The names of the files the person has sent in this conversation, in order. */
function sentFiles(messages: readonly SentMessage[]) {
  return messages.flatMap((message) => {
    const files = message.additional_kwargs?.files;
    return message.type === "human" && Array.isArray(files)
      ? files.map((file) => (file as { filename?: string }).filename)
      : [];
  });
}

/** The attachments that are still there of what was chosen. */
function partsOf<Part extends { file?: File | Blob }>(
  { files }: Chosen,
  parts: readonly Part[],
) {
  return files.flatMap((file) => parts.filter((part) => part.file === file));
}

/** Files chosen for a row, until one of them is noted. */
type Chosen = {
  number: number;
  files: File[];
  /** Set when they left with a queued input: how many files had been sent. */
  queuedAfter?: number;
};

type SentMessage = {
  type: string;
  additional_kwargs?: Record<string, unknown>;
};

interface JobCardProps {
  uploads: CardUploads;
  synth: SynthDetail;
  reader: RefusalReader;
  threadId: string;
  messages: readonly SentMessage[];
  /** Attached from "My files" or a conversation: saved already, so no upload. */
  saved: readonly { path?: string; filename: string }[];
  /** The attachments of the message that are not saved in the conversation. */
  unsaved: readonly string[];
  /** Those of them that wait for an answer to end. */
  held: readonly string[];
  /** Whether any of them is still on its way. */
  uploading: boolean;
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

function Card({
  synth,
  job,
  reader,
  threadId,
  messages,
  saved,
  unsaved,
  held,
  uploading,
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
  // Both are in the message, however the file came: an attachment once it is
  // saved, or while it is held back.
  const inMessage = [
    ...attachments.files.filter(
      (part) => !unsaved.includes(part.id) || held.includes(part.id),
    ),
    ...saved,
  ];
  const [chosen, setChosen] = useState<Chosen[]>([]);
  // A held file is shown for its row, and is not noted yet.
  const waitingName = (number: number) =>
    chosen
      .filter((entry) => entry.number === number)
      .flatMap((entry) => partsOf(entry, attachments.files))
      .find((part) => held.includes(part.id))?.filename;
  const files = job.needs.flatMap((need) => ("file" in need ? [need] : []));
  // Read also while the card is not there: they decide whether it is.
  const services = useServiceNeeds(
    synth,
    job.needs.flatMap((need) => ("service" in need ? [need] : [])),
  );
  const there = useKeptFiles(synth.id, files, job.given);
  const [failed, setFailed] = useState(false);
  const latest = useRef(refresh);
  latest.current = refresh;
  const save = (change: Promise<unknown>) => {
    setFailed(false);
    void change.then(refresh, () => setFailed(true));
  };

  const sent = sentFiles(messages);
  const states = files.map((need, number) => {
    const name = waitingName(number) ?? job.given[number];
    if (!name) return { at: "missing" as const };
    if (need.for === "library")
      return there(number) === false
        ? { at: "missing" as const }
        : { at: "kept" as const, name, known: there(number) === true };
    if (sent.includes(name)) return { at: "sent" as const, name };
    return inMessage.some((part) => part.filename === name)
      ? { at: "attached" as const, name }
      : { at: "missing" as const };
  });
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
  // How many notes are under way, and whether one was lost.
  const saving = useRef(0);
  const lost = useRef(false);
  const [, ended] = useState(0);
  const note = (number: number, filename: string) => {
    setFailed(false);
    saving.current += 1;
    // The file is this conversation's, so the card is claimed for it first: a
    // claim that takes over from a deleted one drops what was attached before.
    const save = () => noteGivenFile(synth.id, number, filename);
    void (
      job.conversation === threadId
        ? save()
        : keepFirstConversation(synth.id, threadId).then(save)
    )
      .then(
        () => latest.current(),
        () => {
          lost.current = true;
          setFailed(true);
        },
      )
      .finally(() => {
        saving.current -= 1;
        ended((count) => count + 1);
      });
  };
  const noteNow = useRef(note);
  noteNow.current = note;
  const sentCount = useRef(sent.length);
  sentCount.current = sent.length;
  // Only what the person attaches now is noted: never what a returning page,
  // a refused message or anything else puts back into the message.
  useEffect(
    () =>
      personAttached.subscribe((told) => {
        if ("queued" in told) {
          const queuedAfter = sentCount.current;
          return setChosen((all) =>
            all.map((entry) =>
              entry.files.some((file) => told.queued.includes(file))
                ? { ...entry, queuedAfter }
                : entry,
            ),
          );
        }
        // A choice ends the press, also one of which every file was refused.
        const asked = waiting.current;
        waiting.current = null;
        if ("files" in told && !told.files.length) return;
        const number =
          asked ??
          (openRows.current.length === 1 ? openRows.current[0] : undefined);
        if (number === undefined) return;
        if (asked !== null) rows.current[asked]?.focus();
        if ("saved" in told) return noteNow.current(number, told.saved);
        setChosen((all) => [...all, { number, files: told.files }]);
      }),
    [personAttached],
  );
  // The card follows the attachment, never the choice: a chosen file is noted
  // once it is saved in the conversation, the first of several that got there,
  // when none is on its way. One that leaves the message unsaved is forgotten,
  // unless it left with a queued input. That one can only be known again by its
  // name: the sent message carries a name and a path the server gave it, and
  // nothing of the attachment it came from.
  useEffect(() => {
    if (!chosen.length || uploading) return;
    const over = new Set<Chosen>();
    const noted = new Set<number>();
    const sentNow = sentFiles(messages);
    for (const entry of chosen) {
      const parts = partsOf(entry, attachments.files);
      let name = parts.find((part) => !unsaved.includes(part.id))?.filename;
      if (!parts.length) {
        if (entry.queuedAfter === undefined) over.add(entry);
        else {
          const later = sentNow.slice(entry.queuedAfter);
          name = entry.files.find((file) => later.includes(file.name))?.name;
        }
      }
      if (!name || noted.has(entry.number)) continue;
      noted.add(entry.number);
      noteNow.current(entry.number, name);
    }
    if (over.size || noted.size)
      setChosen((all) =>
        all.filter((entry) => !over.has(entry) && !noted.has(entry.number)),
      );
  }, [chosen, uploading, attachments.files, unsaved, messages]);
  // A sign-in waits for a file on its way and for every note, as for a file
  // given to the library: the page that is left forgets the row it was for.
  const busy = useRef(false);
  const underWay = () =>
    saving.current > 0 ||
    (uploading &&
      chosen.some((entry) => partsOf(entry, attachments.files).length > 0));
  const waiters = useRef<(() => void)[]>([]);
  // After the noting above: a note it has just begun is counted here.
  useEffect(() => {
    busy.current = underWay();
    if (!busy.current) for (const go of waiters.current.splice(0)) go();
  });
  useEffect(() => {
    const held = waiters.current;
    const remove = waitBeforeLeaving(async () => {
      if (!busy.current) return true;
      lost.current = false;
      await new Promise<void>((go) => held.push(go));
      return !lost.current;
    });
    return () => {
      remove();
      for (const go of held.splice(0)) go();
    };
  }, []);

  // As long as no synth can be given a time, it stays missing until the card is
  // put away.
  const times = job.needs.flatMap((need) => ("time" in need ? [need] : []));
  const repeating = useHasRepeating(synth.id, times.length > 0);
  // Until a noted file or a service was looked for, nothing is concluded from it.
  const looking =
    services.state === "looking" ||
    (times.length > 0 && repeating === undefined) ||
    states.some((state) => state.at === "kept" && !state.known);
  const allElse =
    !looking &&
    services.state !== "missing" &&
    states.every((state) => state.at !== "missing");
  const done = allElse && (!times.length || repeating === true);
  // Nor from tasks that could not be read, when nothing else is missing.
  const unsure = allElse && repeating === "unknown" && !services.returned;
  if ((looking || unsure) && missingIn.current !== threadId) return null;
  // Somebody back from a sign-in finds the card, also when nothing is missing now.
  if (!done || services.returned) missingIn.current = threadId;
  const empty = !files.length && !times.length && services.state === "none";
  if (empty || (done && missingIn.current !== threadId)) return null;

  return (
    <CardFrame place={synth.id} done={done} heading="h3">
      <ul className="@container divide-y">
        {files.map((need, number) => {
          const state = states[number]!;
          const title = need.file[language];
          return (
            <FileRow
              key={number}
              ref={(element) => {
                rows.current[number] = element;
              }}
              title={title}
              status={
                state.at === "attached"
                  ? copy.attached(state.name)
                  : state.at === "sent"
                    ? copy.sent(state.name)
                    : state.at === "kept"
                      ? copy.kept(state.name)
                      : need.for === "library"
                        ? copy.keeps
                        : copy.message(synth.name)
              }
            >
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
            </FileRow>
          );
        })}
        {/* The question of a sign-in covers the card: it says a lost note, too. */}
        <ServiceRows
          services={services}
          uploads={{ ...uploads, failed: uploads.failed || failed }}
          reader={reader}
        />
        {times.map((need) => (
          <TimeRow
            key={need.time}
            words={need.time}
            synth={synth.id}
            repeating={repeating}
            services={services.rows.map(({ row }) => row.name)}
          />
        ))}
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
    </CardFrame>
  );
}

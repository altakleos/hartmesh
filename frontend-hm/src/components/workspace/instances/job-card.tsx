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

interface JobCardProps {
  uploads: CardUploads;
  synth: SynthDetail;
  reader: RefusalReader;
  threadId: string;
  messages: readonly SentMessage[];
  /** Attached from "My files" or a conversation: saved already, so no upload. */
  saved: readonly { path?: string; filename: string }[];
  /** The attachments of the message that it has not taken. */
  untaken: readonly string[];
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
  untaken,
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
  // Both are in the message, however the file came: an attachment once it is taken.
  const inMessage = [
    ...attachments.files.filter((part) => !untaken.includes(part.id)),
    ...saved,
  ];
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
  const noting = useRef<Promise<unknown>>(Promise.resolve());
  const note = (number: number, filename: string) => {
    setFailed(false);
    // The file is this conversation's, so the card is claimed for it first: a
    // claim that takes over from a deleted one drops what was attached before.
    const save = () => noteGivenFile(synth.id, number, filename);
    noting.current = (
      job.conversation === threadId
        ? save()
        : keepFirstConversation(synth.id, threadId).then(save)
    ).then(
      () => latest.current(),
      () => setFailed(true),
    );
  };
  const noteNow = useRef(note);
  noteNow.current = note;
  /** Files chosen for a row that the message has not taken yet. */
  const [chosen, setChosen] = useState<{ number: number; files: File[] }[]>([]);
  // Only what the person attaches now is noted: never what a returning page,
  // a refused message or anything else puts back into the message.
  useEffect(
    () =>
      personAttached.subscribe((told) => {
        // A choice ends the press, also one of which every file was refused.
        const asked = waiting.current;
        waiting.current = null;
        const [first] = told;
        if (first === undefined) return;
        const number =
          asked ??
          (openRows.current.length === 1 ? openRows.current[0] : undefined);
        if (number === undefined) return;
        if (asked !== null) rows.current[asked]?.focus();
        if (typeof first === "string") return noteNow.current(number, first);
        const files = told.filter((file) => typeof file !== "string");
        setChosen((all) => [...all, { number, files }]);
      }),
    [personAttached],
  );
  // The card follows the attachment, never the choice: a chosen file is noted
  // once the message box has taken it (saved, or held back until an answer
  // ends). Of several, the first one taken, when none is on its way. A refused
  // one stays until it is taken after all or leaves the message.
  useEffect(() => {
    if (!chosen.length || uploading) return;
    const noted = new Set<number>();
    const left = chosen.filter(({ number, files }) => {
      const parts = files.flatMap((file) =>
        attachments.files.filter((part) => part.file === file),
      );
      const taken = parts.find((part) => !untaken.includes(part.id));
      if (!taken?.filename) return parts.length > 0;
      if (!noted.has(number)) noteNow.current(number, taken.filename);
      noted.add(number);
      return false;
    });
    if (left.length !== chosen.length)
      setChosen(left.filter(({ number }) => !noted.has(number)));
  }, [chosen, uploading, attachments.files, untaken]);
  // A sign-in waits for a file on its way, as for one given to the library: the
  // page that is left forgets which row it was chosen for.
  const underWay = useRef(false);
  underWay.current = uploading && chosen.length > 0;
  const held = useRef<(() => void)[]>([]);
  useEffect(() => {
    if (!underWay.current) for (const go of held.current.splice(0)) go();
  });
  useEffect(() => {
    const waiters = held.current;
    const remove = waitBeforeLeaving(async () => {
      if (underWay.current) await new Promise<void>((go) => waiters.push(go));
      await noting.current;
      return true;
    });
    return () => {
      remove();
      for (const go of waiters.splice(0)) go();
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
        <ServiceRows services={services} uploads={uploads} reader={reader} />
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

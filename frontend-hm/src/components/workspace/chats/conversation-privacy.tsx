"use client";

import { useEffect, useRef, useState } from "react";

import { useSynthSharing } from "@/components/workspace/instances/people-section";
import type {
  ConversationKind,
  Participant,
  SynthView,
} from "@/core/agent-instances/synths";
import { hearersOf, whoMayHear } from "@/core/agent-instances/who-may-hear";
import { useAuth } from "@/core/auth/AuthProvider";
import { useSynthStart } from "@/core/features/synth-start";
import { useI18n } from "@/core/i18n/hooks";
import type { Translations } from "@/core/i18n/locales/types";
import { firstName } from "@/core/people/first-name";
import { usePeople } from "@/core/people/hooks";

/** The line under the message box: who else may hear what is said here. */
export function ConversationPrivacy({
  synth,
  kind,
  here,
  readAgain,
}: {
  synth: SynthView;
  kind: ConversationKind | null;
  /** Who is in the conversation; without it nobody is named. */
  here?: Participant[];
  /** Another value reads again whom the synth is shared with, and their accounts. */
  readAgain?: string;
}) {
  const { t } = useI18n();
  const start = useSynthStart();
  if (kind === "assignment") return null;
  // Keep the notice above the composer background in print and forced colors.
  return (
    <p className="text-muted-foreground relative z-10 mt-2 text-center text-xs wrap-anywhere">
      {synth.sharing === "private" ? (
        t.synths.privateNotice(synth.name)
      ) : synth.memory_enabled === false ? (
        t.synths.conversation.privacyMemoryOff(synth.name)
      ) : start && kind && here ? (
        <Hearers synth={synth} here={here} readAgain={readAgain} />
      ) : (
        t.synths.conversation.privacy(synth.name)
      )}
    </p>
  );
}

function Hearers({
  synth,
  here,
  readAgain,
}: {
  synth: SynthView;
  here: Participant[];
  readAgain?: string;
}) {
  const { user } = useAuth();
  const copy = useI18n().t.synths.conversation;
  const { query } = useSynthSharing(synth);
  const { refetch } = query;
  const asked = useRef(readAgain);
  useEffect(() => {
    if (asked.current === readAgain) return;
    asked.current = readAgain;
    void refetch();
  }, [readAgain, refetch]);
  const sharing = query.data;
  const where = {
    reader: user?.id ?? "",
    owner: sharing?.owner_id ?? null,
    people: sharing?.people.map((person) => person.user_id) ?? [],
    here: here.map((person) => person.user_id),
  };
  const directory = usePeople(hearersOf(where), { anew: readAgain ?? "" });
  const accounts = [...directory.values()];
  const failed =
    query.isError ||
    accounts.some((found) => found.status === "error" || found.failed);
  const reading =
    query.isFetching ||
    accounts.some((found) => found.status === "loading" || found.reading);
  const sentence =
    sharing && user && !failed && !reading
      ? sentenceOf(whoMayHear({ ...where, directory }), synth.name, copy)
      : null;
  // What an earlier visit kept may leave somebody out. Once this one has read
  // it, its sentence stays until the next answer, or the message box would jump.
  const [last, setLast] = useState<string | null>(null);
  if (sentence !== null && sentence !== last) setLast(sentence);
  return sentence ?? (failed ? null : last) ?? copy.privacy(synth.name);
}

function sentenceOf(
  hearers: ReturnType<typeof whoMayHear>,
  name: string,
  copy: Translations["synths"]["conversation"],
) {
  switch (hearers?.kind) {
    case "nobody":
      return copy.hearLater(name);
    case "all":
      return copy.hearAll(name);
    case "many":
      return copy.hearMany(hearers.count, name);
    case "named": {
      const [person, ...others] = hearers.names;
      return others.length === 0
        ? copy.hearOne(person!, name, firstName(person!))
        : copy.hearSome(hearers.names, name);
    }
    default:
      return null;
  }
}

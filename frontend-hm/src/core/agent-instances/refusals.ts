import type { VisibleWorkSource } from "@/core/agent-instances/api";
import type { Translations } from "@/core/i18n/locales/types";
import { sentenceSubject } from "@/core/i18n/sentence-subject";

export interface RefusalReader {
  name: string;
  /** Whether the person reading owns the synth. */
  isOwner: boolean;
  /** The owner's display name, or null while the synth has no owner. */
  owner: string | null;
  ownerSubject?: string;
}

export interface RefusalDetails {
  person?: string;
  file?: string;
  extra?: Record<string, unknown>;
}

/**
 * The name of a file that may not be given, from what this reader is shown of the
 * sources: only where one alone can be it, for the server names none. A file of
 * the library is never refused.
 */
export function refusedFile(
  sources: readonly VisibleWorkSource[] | undefined,
  homeId: string | null | undefined,
): string {
  const [one, ...others] = (sources ?? []).filter(
    (source) =>
      source.kind !== "space_file" ||
      source.space_id !== homeId ||
      !source.path.startsWith("library/"),
  );
  return one?.kind === "space_file" && !others.length
    ? (one.path.split("/").at(-1) ?? "")
    : "";
}

function count(extra: Record<string, unknown> | undefined, key: string) {
  const value = extra?.[key];
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
    ? value
    : 0;
}

/** Each form names only what its reader can do. */
export function filesFull(t: Translations, reader: RefusalReader): string {
  const copy = t.synths.refusals["files-full"];
  return reader.isOwner
    ? copy.owner(reader.name)
    : reader.owner === null
      ? copy.participantOwnerless(reader.name)
      : copy.participant(reader.name, reader.owner);
}

/** The page's notice of a paused synth. */
export function pausedNotice(t: Translations, reader: RefusalReader): string {
  const copy = t.synths.page;
  return reader.isOwner
    ? copy.pausedNotice(reader.name)
    : reader.owner === null
      ? copy.pausedNoticeOtherOwnerless(reader.name)
      : copy.pausedNoticeOther(reader.name, reader.owner);
}

/** Why nothing can be changed while a synth is paused. */
export function pausedRefusal(t: Translations, reader: RefusalReader): string {
  const copy = t.synths.refusals;
  return reader.isOwner
    ? t.synths.page.pausedNotice(reader.name)
    : reader.owner === null
      ? copy["synth-pausedOwnerless"](reader.name)
      : copy["synth-paused"](reader.name, reader.owner);
}

/** The sentence for a refusal code, or null for a code this table does not hold. */
export function synthRefusal(
  t: Translations,
  reason: string | undefined,
  reader: RefusalReader,
  {
    person = sentenceSubject(null, t.people.unknown),
    file = "",
    extra,
  }: RefusalDetails = {},
): string | null {
  const copy = t.synths.refusals;
  const { name, owner, isOwner } = reader;
  switch (reason) {
    case "unavailable":
    case "not-administrator":
    case "synth-private":
    case "not-your-message":
    case "not-participant":
    case "telegram-conversation":
    case "assignment-conversation":
    case "not-alone":
    case "not-yours":
    case "not-between-agents":
    case "not-available":
    case "piece-working":
    case "piece-waits":
    case "task-withdrawn":
      return copy[reason];
    case "newer-piece": {
      const stands = copy["newer-piece"];
      const because = extra?.because;
      return typeof because === "string" && Object.hasOwn(stands, because)
        ? stands[because as keyof typeof stands]
        : stands.made;
    }
    case "synth-none-free":
      return copy[reason](null);
    case "agents-none":
      return t.sidebar.synthsOff;
    case "not-owner":
      return owner === null
        ? copy.ownerless(name)
        : copy["not-owner"](name, owner);
    case "ownerless":
      return copy.ownerless(name);
    case "person-unavailable":
    case "already-participant":
      return copy[reason](person);
    case "no-access": {
      const form = copy["no-access"];
      return isOwner
        ? form.owner(person, name)
        : owner === null
          ? form.participantOwnerless(person, name)
          : form.participant(person, name, owner);
    }
    case "is-owner":
    case "same-owner":
      return copy[reason](person, name);
    case "lifecycle-pending":
      return copy["lifecycle-pending"].owner(name);
    case "synth-owner-limit":
      return copy["synth-owner-limit"].person(person, count(extra, "per_user"));
    case "synth-paused":
      return pausedRefusal(t, reader);
    case "agent-not-active":
      return isOwner
        ? t.synths.page.pausedNotice(name)
        : owner === null
          ? copy["agent-not-activeOwnerless"](name)
          : copy["agent-not-active"](name, owner);
    case "not-in-folder":
      return copy["not-in-folder"](file);
    case "files-full":
      return filesFull(t, reader);
    case "storage-busy":
      return t.agentInstances.filesBusy(name);
    case "source-not-shared":
      return copy["source-not-shared"](name, file);
    default:
      return null;
  }
}

/** Why a synth cannot be created: one sentence per paragraph, in reading order. */
export function creationRefusal(
  t: Translations,
  reason: string | undefined,
  extra: Record<string, unknown>,
  provider: string | null,
): string[] | null {
  const copy = t.synths.refusals;
  if (reason === "synth-limit") {
    const allowed = count(extra, "allowed");
    const inUse = count(extra, "in_use");
    if (inUse > allowed) return [t.synths.company.over(inUse, allowed)];
    return [
      count(extra, "mine") >= 1
        ? copy["synth-limit"].owner(allowed)
        : copy["synth-limit"].notOwner(allowed),
      ...(extra.administrator === true && provider
        ? [copy["synth-limit"].administrator(provider)]
        : []),
    ];
  }
  if (reason === "synth-owner-limit")
    return [
      copy["synth-owner-limit"].self(
        count(extra, "mine"),
        count(extra, "per_user"),
      ),
    ];
  if (reason === "synth-none-free") return [copy["synth-none-free"](provider)];
  if (reason === "agents-none") return [t.sidebar.synthsOff];
  return null;
}

import type { PersonState } from "@/core/people/hooks";

export type Hearers =
  | { kind: "nobody" }
  | { kind: "all" }
  | { kind: "named"; names: string[] }
  | { kind: "many"; count: number };

const MOST_NAMES = 3;

/**
 * Who can use a shared synth without being in this conversation, as this
 * reader is told it. Null while one of them could not be read: nobody is told
 * a list that leaves somebody out.
 */
export function whoMayHear({
  reader,
  owner,
  people,
  here,
  directory,
}: {
  reader: string;
  owner: string | null;
  /** Whom it is shared with. */
  people: readonly string[];
  /** Who is in the conversation. */
  here: readonly string[];
  directory: ReadonlyMap<string, PersonState>;
}): Hearers | null {
  if (owner === reader && people.length === 0) return { kind: "nobody" };
  const elsewhere = hearersOf({ reader, owner, people, here }).map((id) =>
    directory.get(id),
  );
  if (elsewhere.some((found) => found?.status !== "ready")) return null;
  const names = elsewhere.flatMap((found) => {
    const person = found!.person;
    if (!person?.active) return [];
    const name = person.name?.trim();
    return name?.length ? name : person.email;
  });
  if (names.length === 0) return { kind: "all" };
  return names.length <= MOST_NAMES
    ? { kind: "named", names }
    : { kind: "many", count: names.length };
}

/** The accounts whose names the line needs. */
export function hearersOf({
  reader,
  owner,
  people,
  here,
}: {
  reader: string;
  owner: string | null;
  people: readonly string[];
  here: readonly string[];
}): string[] {
  const all = new Set([...(owner ? [owner] : []), ...people]);
  return [...all].filter((id) => id !== reader && !here.includes(id));
}

/** What a new chat offers: which rows are shown, and what they are called. */

export type Words = { en: string; zh: string };

export type FirstPageRow = {
  key: string;
  id: string;
  does: "ask" | "attach" | "speak" | "write" | "chat_app";
  icon?: string;
  title?: Words;
  text?: Words;
  question?: Words;
  help?: Words;
  message?: Words;
};

export type ChatApp = { id: string; name: string };

const SHOWN = 3;

export function wordsIn(locale: string, words: Words | undefined) {
  return words?.[locale.startsWith("zh") ? "zh" : "en"] ?? "";
}

/** The first rows, in the list's order, that this browser and person can use. */
export function chooseRows(
  rows: readonly FirstPageRow[],
  can: { speak: boolean; chatApps: readonly ChatApp[] },
): FirstPageRow[] {
  return rows
    .filter(
      (row) =>
        (row.does !== "speak" || can.speak) &&
        (row.does !== "chat_app" || can.chatApps.length > 0),
    )
    .slice(0, SHOWN);
}

/** The date where the person is. */
export function localDay(now = new Date()): string {
  const two = (value: number) => String(value).padStart(2, "0");
  return `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
}

export function millisecondsToTomorrow(now = new Date()): number {
  const next = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  return next.getTime() - now.getTime();
}

/** A synth somebody shares with this person, who has not written to it. */
export type SynthRow = {
  key: string;
  id: string;
  name: string;
  owner: string;
};

/** The administrators' row, with what is done; null where it isn't known. */
export type CompanyRow = {
  key: string;
  services: string[] | null;
  people: number | null;
  apps: string[] | null;
};

export type FirstPage = {
  rows: FirstPageRow[];
  synths: SynthRow[];
  company: CompanyRow | null;
};

/**
 * The part of a name to greet by. A given name stands first in a name
 * written as several Latin words, unless a comma shows that the family name
 * leads; any other name is not split.
 */
export function helloName(name: string | null | undefined): string | null {
  const whole = name?.trim();
  if (!whole) return null;
  const words = whole.split(/\s+/);
  return words.length > 1 && /^[\p{Script=Latin}\p{M}'’.\- \s]+$/u.test(whole)
    ? words[0]!
    : whole;
}

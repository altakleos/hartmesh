/**
 * What is in the message box, kept in the browser's database while a person is
 * away signing in at a service. The session's storage keeps the text of a
 * draft, but no files, and nothing at all once the tab is closed.
 *
 * One record for each time a tab leaves. The tab that left takes its own back.
 * A tab that did not leave for this box, such as one opened after the first was
 * closed, gets a copy and takes nothing away.
 *
 * A record goes when it is taken, when what it holds is sent, when the sign-in
 * can no longer come back, and on every way out of the account. One way keeps
 * it: a page that loads and finds no session, as after a sign-in at a service
 * that outlasted the session. The same account then finds it within the time,
 * and any other account that signs in drops it.
 *
 * The database is made only when something is kept. Until then it is not even
 * opened: no page waits on it, and no browser holds one. A browser that kept
 * something once is still looked through where nothing is kept any more.
 */

import { forgetKeptSynths } from "@/core/agent-instances/kept-synth";
import type { FileInMessage } from "@/core/messages/utils";
import type { SavedAttachment } from "@/core/threads/conversation-file-import";

const DATABASE = "deerflow:kept-draft";
const STORE = "drafts";
/** In the session's storage: the record a tab left, and those it was copied. */
const MARK = "deerflow:kept-draft:";
/** In the local storage once anything was kept here. */
const USED = DATABASE;

/** As long as the server accepts the return of a sign-in. */
const KEPT_FOR_MS = 15 * 60 * 1000;
/** A database that does not answer must not hold the sign-in back for good. */
const WAIT_MS = 5000;
/** Nor a way out of the account, for long. */
const LEAVING_MS = 1000;

export type Draft = {
  text: string;
  skillName: string | null;
  files: File[];
  /** Chosen from "Files": saved already, so only named here. */
  chips: { file: SavedAttachment; sourceTitle: string }[];
  /** The synth whose conversation holds ``saved``; null outside one. */
  agent: string | null;
  saved: FileInMessage[];
};

type KeptRecord = Omit<Draft, "files"> & {
  id: string;
  box: string;
  owner: string;
  until: number;
  files: {
    name: string;
    type: string;
    lastModified: number;
    bytes: ArrayBuffer;
  }[];
};

/** Without the note, the browser is asked what it has; asking makes nothing. */
async function used() {
  try {
    if (window.localStorage.getItem(USED) !== null) return true;
    const made = await window.indexedDB.databases();
    return made.some(({ name }) => name === DATABASE);
  } catch {
    return false;
  }
}

function open() {
  return new Promise<IDBDatabase>((resolve, reject) => {
    const request = window.indexedDB.open(DATABASE, 1);
    request.onupgradeneeded = () =>
      request.result.createObjectStore(STORE, { keyPath: "id" });
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("Not opened"));
    request.onblocked = () => reject(new Error("Not opened"));
  });
}

/** One transaction; what ``work`` returns is read once it is complete. */
async function change<T>(work: (store: IDBObjectStore) => () => T) {
  const database = await open();
  try {
    return await new Promise<T>((resolve, reject) => {
      const transaction = database.transaction(STORE, "readwrite");
      const result = work(transaction.objectStore(STORE));
      transaction.oncomplete = () => resolve(result());
      transaction.onabort = transaction.onerror = () =>
        reject(transaction.error ?? new Error("Not kept"));
    });
  } finally {
    database.close();
  }
}

/** Drops the records ``goes`` names; where nothing can be read, nothing is kept. */
async function dropWhere(goes: (record: KeptRecord) => boolean) {
  if (!(await used())) return;
  try {
    await change((store) => {
      const request = store.getAll();
      request.onsuccess = () => {
        for (const record of request.result as KeptRecord[])
          if (goes(record)) store.delete(record.id);
      };
      return () => undefined;
    });
  } catch {
    // Nothing can have been kept where the database can't be used.
  }
}

/** ``late`` where ``work`` takes longer than the database is given. */
async function within<T>(work: Promise<T>, late: T, wait = WAIT_MS) {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      work,
      new Promise<T>((resolve) => {
        timer = setTimeout(() => resolve(late), wait);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

type Marks = {
  left?: string;
  /** Where the record left has files: whose, and until when. */
  files?: { owner: string; until: number };
  copied: string[];
};

function marks(box: string): Marks {
  try {
    const kept = JSON.parse(
      window.sessionStorage.getItem(MARK + box) ?? "",
    ) as Partial<Marks>;
    return {
      left: typeof kept.left === "string" ? kept.left : undefined,
      files:
        typeof kept.files?.owner === "string" &&
        typeof kept.files.until === "number"
          ? kept.files
          : undefined,
      copied: Array.isArray(kept.copied) ? kept.copied : [],
    };
  } catch {
    return { copied: [] };
  }
}

function mark(box: string, value: Marks) {
  try {
    window.sessionStorage.setItem(MARK + box, JSON.stringify(value));
  } catch {
    // The tab then gets a copy like any other.
  }
}

async function put(owner: string, box: string, draft: Draft) {
  // Noted first: what is kept without the note would never be dropped. Throws
  // where it can't be noted, and then nothing is kept.
  window.localStorage.setItem(USED, "1");
  const { files: chosen, ...rest } = draft;
  // Read first: a transaction closes itself while anything else is awaited.
  const read = await Promise.allSettled(
    chosen.map(async (file) => ({
      name: file.name,
      type: file.type,
      lastModified: file.lastModified,
      bytes: await file.arrayBuffer(),
    })),
  );
  const files = read.flatMap((one) =>
    one.status === "fulfilled" ? [one.value] : [],
  );
  const id = crypto.randomUUID();
  const record: KeptRecord = {
    ...rest,
    id,
    box,
    owner,
    until: Date.now() + KEPT_FOR_MS,
    files,
  };
  const before = marks(box);
  await change((store) => {
    if (before.left) store.delete(before.left);
    store.put(record);
    return () => undefined;
  });
  mark(box, {
    copied: before.copied,
    left: id,
    ...((chosen.length > 0 ||
      draft.chips.length > 0 ||
      draft.saved.length > 0) && {
      files: { owner, until: record.until },
    }),
  });
  return files.length === chosen.length;
}

/**
 * False where the browser can't keep all of it: full, a private window, a file
 * it can't read, or a database that does not answer in time.
 */
export async function keepDraft(owner: string, box: string, draft: Draft) {
  if (
    !draft.text &&
    !draft.skillName &&
    !draft.files.length &&
    !draft.chips.length &&
    !draft.saved.length
  ) {
    await forgetKeptDraft(box);
    return true;
  }
  return within(put(owner, box, draft), false).catch(() => false);
}

/**
 * The draft of this box for this tab, once. Left alone while not ``usable``.
 * "over" where this tab left files that were kept for too short, until
 * ``dismissKeptOver``: a box built anew, as when a phone is turned, says it too.
 */
export async function takeKeptDraft(
  owner: string,
  box: string,
  usable: (agent: string | null) => boolean,
): Promise<Draft | "over" | null> {
  if (!(await used())) return null;
  const { left, files, copied } = marks(box);
  const without = () =>
    files?.owner === owner && files.until <= Date.now() ? "over" : null;
  try {
    const found = await change((store) => {
      let taken: KeptRecord | undefined;
      const request = store.getAll();
      request.onsuccess = () => {
        const here: KeptRecord[] = [];
        for (const record of request.result as KeptRecord[]) {
          if (record.owner !== owner || record.until <= Date.now())
            store.delete(record.id);
          else if (record.box === box) here.push(record);
        }
        const one = left
          ? here.find((record) => record.id === left)
          : here
              .filter((record) => !copied.includes(record.id))
              .sort((a, b) => b.until - a.until)[0];
        if (!one || !usable(one.agent)) return;
        taken = one;
        if (left) store.delete(one.id);
      };
      return () => taken;
    });
    if (!found) return without();
    mark(box, left ? { copied } : { copied: [...copied, found.id] });
    return {
      text: found.text,
      skillName: found.skillName,
      chips: found.chips,
      agent: found.agent,
      saved: found.saved,
      files: found.files.map(
        ({ name, type, lastModified, bytes }) =>
          new File([bytes], name, { type, lastModified }),
      ),
    };
  } catch {
    return without();
  }
}

/** The person knows that what this tab left for this box is gone. */
export function dismissKeptOver(box: string) {
  const { files, copied } = marks(box);
  if (files && files.until <= Date.now()) mark(box, { copied });
}

/** What this tab left or was copied for this box has been sent. */
export async function forgetKeptDraft(box: string) {
  const { left, copied } = marks(box);
  if (!left && !copied.length) return;
  mark(box, { copied: [] });
  await dropWhere((record) => record.id === left || copied.includes(record.id));
}

/**
 * A way out of the account. Settles within the time the database is given, so
 * that it can be awaited before the page is left.
 */
export function forgetKeptDrafts() {
  forgetKeptSynths();
  return within(
    dropWhere(() => true),
    undefined,
    LEAVING_MS,
  );
}

/** What has run out, and, where the account is known, what is another's. */
export function sweepKeptDrafts(owner?: string) {
  return dropWhere(
    (record) =>
      record.until <= Date.now() || (!!owner && record.owner !== owner),
  );
}

const keepers = new Set<() => Promise<boolean>>();
const waits = new Set<() => Promise<boolean>>();

/** ``keep`` runs before the page is left for a sign-in. Returns its removal. */
export function beforeLeaving(keep: () => Promise<boolean>) {
  keepers.add(keep);
  return () => void keepers.delete(keep);
}

/**
 * ``wait`` ends when what is under way has ended, false where it went wrong.
 * It comes before anything is kept: until then a message can still change.
 */
export function waitBeforeLeaving(wait: () => Promise<boolean>) {
  waits.add(wait);
  return () => void waits.delete(wait);
}

/** False where the person stays: told that something can't be kept, or was refused. */
export async function leaving() {
  const ended = await Promise.all([...waits].map((wait) => wait()));
  if (!ended.every(Boolean)) return false;
  const answers = await Promise.all([...keepers].map((keep) => keep()));
  return answers.every(Boolean);
}

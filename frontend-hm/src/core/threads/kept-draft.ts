/**
 * What is in the message box, kept in the browser's database while a person is
 * away signing in at a service. The session's storage keeps the text of a
 * draft, but no files, and nothing at all once the tab is closed.
 *
 * A kept draft is handed back once, to the person who left it, and is dropped
 * when the sign-in can no longer come back.
 */

const DATABASE = "deerflow:kept-draft";
const STORE = "drafts";

/** As long as the server accepts the return of a sign-in. */
const KEPT_FOR_MS = 15 * 60 * 1000;

export type Draft = {
  text: string;
  skillName: string | null;
  files: File[];
};

type KeptRecord = {
  key: string;
  owner: string;
  until: number;
  text: string;
  skillName: string | null;
  files: {
    name: string;
    type: string;
    lastModified: number;
    bytes: ArrayBuffer;
  }[];
};

function open() {
  return new Promise<IDBDatabase>((resolve, reject) => {
    const request = window.indexedDB.open(DATABASE, 1);
    request.onupgradeneeded = () =>
      request.result.createObjectStore(STORE, { keyPath: "key" });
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

/** False where the browser can't keep it: full, or a private window. */
export async function keepDraft(owner: string, key: string, draft: Draft) {
  try {
    if (!draft.text && !draft.skillName && !draft.files.length) {
      await forgetKeptDraft(key);
      return true;
    }
    // Read first: a transaction closes itself while anything else is awaited.
    const files = await Promise.all(
      draft.files.map(async (file) => ({
        name: file.name,
        type: file.type,
        lastModified: file.lastModified,
        bytes: await file.arrayBuffer(),
      })),
    );
    const record: KeptRecord = {
      key,
      owner,
      until: Date.now() + KEPT_FOR_MS,
      text: draft.text,
      skillName: draft.skillName,
      files,
    };
    await change((store) => {
      store.put(record);
      return () => undefined;
    });
    return true;
  } catch {
    return false;
  }
}

/** The draft of this box, once. Drops what has run out or is another person's. */
export async function takeKeptDraft(
  owner: string,
  key: string,
): Promise<Draft | null> {
  try {
    const found = await change((store) => {
      let mine: KeptRecord | undefined;
      const request = store.getAll();
      request.onsuccess = () => {
        for (const record of request.result as KeptRecord[]) {
          const stale = record.owner !== owner || record.until <= Date.now();
          if (!stale && record.key === key) mine = record;
          if (stale || record.key === key) store.delete(record.key);
        }
      };
      return () => mine;
    });
    if (!found) return null;
    return {
      text: found.text,
      skillName: found.skillName,
      files: found.files.map(
        ({ name, type, lastModified, bytes }) =>
          new File([bytes], name, { type, lastModified }),
      ),
    };
  } catch {
    return null;
  }
}

async function drop(work: (store: IDBObjectStore) => void) {
  try {
    await change((store) => {
      work(store);
      return () => undefined;
    });
  } catch {
    // Nothing can have been kept where the database can't be used.
  }
}

export function forgetKeptDraft(key: string) {
  return drop((store) => store.delete(key));
}

export function forgetKeptDrafts() {
  return drop((store) => store.clear());
}

const keepers = new Set<() => Promise<unknown>>();

/** ``keep`` runs before the page is left for a sign-in. Returns its removal. */
export function beforeLeaving(keep: () => Promise<unknown>) {
  keepers.add(keep);
  return () => void keepers.delete(keep);
}

export async function leaving() {
  await Promise.allSettled([...keepers].map((keep) => keep()));
}

import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";

import * as store from "@/core/threads/kept-draft";

const draft: store.Draft = {
  text: "Chase the invoices",
  skillName: null,
  files: [],
  chips: [],
  agent: null,
  saved: [],
};
/** A database that never answers. */
const open = rs.fn(() => ({}) as IDBOpenDBRequest);
let made: IDBDatabaseInfo[] = [];

beforeEach(() => {
  rs.useFakeTimers();
  localStorage.clear();
  sessionStorage.clear();
  Object.defineProperty(window, "indexedDB", {
    configurable: true,
    value: { open, databases: () => Promise.resolve(made) },
  });
});
afterEach(() => {
  rs.useRealTimers();
  rs.restoreAllMocks();
  open.mockClear();
  made = [];
});

test("a database whose note is lost is still looked through", async () => {
  made = [{ name: "deerflow:kept-draft", version: 1 }];
  void store.sweepKeptDrafts();
  await rs.advanceTimersByTimeAsync(0);
  expect(open).toHaveBeenCalledTimes(1);
});

test("where nothing was ever kept, the database is left alone and nothing waits", async () => {
  await store.sweepKeptDrafts();
  await store.sweepKeptDrafts("owner");
  await store.forgetKeptDraft("box");
  await store.forgetKeptDrafts();
  expect(await store.takeKeptDraft("owner", "box", () => true)).toBeNull();
  expect(await store.keepDraft("owner", "box", { ...draft, text: "" })).toBe(
    true,
  );
  expect(open).not.toHaveBeenCalled();
});

test("once something was kept, what has run out is looked for", async () => {
  void store.keepDraft("owner", "box", draft);
  await rs.advanceTimersByTimeAsync(0);
  open.mockClear();
  void store.sweepKeptDrafts();
  await rs.advanceTimersByTimeAsync(0);
  expect(open).toHaveBeenCalledTimes(1);
});

test("a way out of the account waits a second at most", async () => {
  void store.keepDraft("owner", "box", draft);
  let left = false;
  void store.forgetKeptDrafts().then(() => (left = true));
  await rs.advanceTimersByTimeAsync(1000);
  expect(left).toBe(true);
});

test("nothing is kept where it could not be noted that something is", async () => {
  rs.spyOn(window.localStorage, "setItem").mockImplementation(() => {
    throw new DOMException("full", "QuotaExceededError");
  });
  expect(await store.keepDraft("owner", "box", draft)).toBe(false);
  expect(open).not.toHaveBeenCalled();
});

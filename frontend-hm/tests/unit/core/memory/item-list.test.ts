import { expect, test } from "@rstest/core";

import { MemoryItemList } from "@/core/memory/item-list";
import type {
  MemoryItem,
  MemoryList,
  MemoryListQuery,
} from "@/core/memory/types";

import { inventedItems } from "../../../fixtures/memory-stand-in";

const page = (
  items: MemoryItem[],
  more: Partial<MemoryList> = {},
): MemoryList => ({
  items,
  found: items.length,
  total: items.length,
  limit: 5000,
  full: [],
  next: null,
  ...more,
});

/** A list whose reads are answered by hand, one at a time. */
function setup() {
  const reads: {
    query: MemoryListQuery;
    answer: (list: MemoryList) => Promise<void>;
    fail: (error: Error) => Promise<void>;
  }[] = [];
  const totals: number[] = [];
  const settle = () => new Promise<void>((resolve) => setTimeout(resolve, 0));
  const list = new MemoryItemList(
    (query) =>
      new Promise((resolve, reject) => {
        reads.push({
          query,
          answer: (value) => {
            resolve(value);
            return settle();
          },
          fail: (error: Error) => {
            reject(error);
            return settle();
          },
        });
      }),
    (total) => totals.push(total),
  );
  return { list, reads, totals, state: () => list.getSnapshot() };
}

const items = inventedItems(250);
const contents = (list: MemoryItem[]) => list.map((item) => item.content);

async function loaded() {
  const context = setup();
  context.list.start();
  await context.reads[0]!.answer(
    page(items.slice(0, 100), { found: 250, total: 250, next: "n1" }),
  );
  return context;
}

test("reads one page of 100 and then the next one, merged by agent and id", async () => {
  const { list, reads, state } = await loaded();
  expect(reads[0]!.query).toEqual({ search: "", limit: 100 });
  list.more();
  list.more();
  expect(reads).toHaveLength(2);
  expect(reads[1]!.query).toEqual({ search: "", before: "n1", limit: 100 });
  // The same id in another agent's memory is another item.
  const other = { ...items[99]!, agent_name: "offers" };
  await reads[1]!.answer(
    page([items[99]!, other, ...items.slice(100, 110)], {
      found: 250,
      total: 250,
      next: null,
    }),
  );
  expect(state().items).toHaveLength(111);
  expect(state().next).toBeNull();
});

test("one read is open at a time, and an answer for an older search is dropped", async () => {
  const { list, reads, state } = await loaded();
  const shown = state().items;
  list.search("ab");
  list.search("abc");
  list.search("abcd");
  expect(reads).toHaveLength(2);
  // The old list stands while the new one is read.
  expect(state().items).toBe(shown);
  await reads[1]!.answer(page([items[1]!]));
  expect(state().items).toBe(shown);
  expect(reads).toHaveLength(3);
  expect(reads[2]!.query.search).toBe("abcd");
  await reads[2]!.answer(page([items[2]!], { total: 250 }));
  expect(contents(state().items)).toEqual([items[2]!.content]);
  expect(state()).toMatchObject({ search: "abcd", found: 1, total: 250 });
});

test("typing back to the shown search drops the read that is open", async () => {
  const { list, reads, state } = await loaded();
  list.search("ab");
  list.search("");
  await reads[1]!.answer(page([]));
  expect(state().items).toHaveLength(100);
  expect(reads).toHaveLength(2);
});

test("a further page of a search that was typed over is dropped", async () => {
  const { list, reads, state } = await loaded();
  list.more();
  list.search("note 7");
  await reads[1]!.answer(page(items.slice(100, 200)));
  expect(state().items).toHaveLength(100);
  expect(reads[2]!.query).toEqual({ search: "note 7", limit: 100 });
});

test("an added item stands on top, also after the next first page", async () => {
  const { list, reads, state, totals } = await loaded();
  const added = { ...items[0]!, id: "added", content: "Added here" };
  list.added(added);
  expect(state().items[0]).toBe(added);
  expect(state().total).toBe(251);
  expect(totals.at(-1)).toBe(251);
  // The numbers are asked for again, not the memory.
  expect(reads[1]!.query).toEqual({ search: "", limit: 1 });
  await reads[1]!.answer(page([items[0]!], { found: 251, total: 251 }));
  expect(state().items).toHaveLength(101);
  list.search("note");
  await reads[2]!.answer(page([items[0]!]));
  list.search("");
  await reads[3]!.answer(page([items[0]!, added], { total: 251 }));
  expect(state().items[0]).toEqual(added);
});

test("an add to a full memory reads the list again, for what it pushed out", async () => {
  const { list, reads, state } = setup();
  list.start();
  await reads[0]!.answer(
    page(items.slice(0, 3), {
      total: 3,
      full: [{ agent_name: null, only_by_hand: false }],
    }),
  );
  const added = { ...items[9]!, id: "added" };
  list.added(added);
  // The first page again, which the count alone could not stand for.
  expect(reads[1]!.query).toEqual({ search: "", limit: 100 });
  await reads[1]!.answer(page([added, items[0]!, items[1]!], { total: 3 }));
  expect(state().items.map((item) => item.id)).toEqual([
    "added",
    items[0]!.id,
    items[1]!.id,
  ]);
  expect(state().total).toBe(3);
});

test("a changed item takes the new id, and one that became another goes", async () => {
  const { list, state } = await loaded();
  list.changed(items[3]!, { ...items[3]!, id: "renamed", content: "New text" });
  expect(state().items[3]!.id).toBe("renamed");
  expect(state().total).toBe(250);
  // Item 5 is corrected to item 8's text: one item is left of the two.
  list.changed(items[5]!, items[8]!);
  expect(state().items).toHaveLength(99);
  expect(state().items.filter((item) => item.id === items[8]!.id)).toHaveLength(
    1,
  );
  expect(state().items[5]!.id).toBe(items[8]!.id);
  expect(state().total).toBe(249);
});

test("an answer asked before a change here cannot bring a removed item back", async () => {
  const { list, reads, state } = await loaded();
  list.more();
  list.removed(items[0]!);
  await reads[1]!.answer(
    page([items[0]!, items[100]!], { total: 250, next: null }),
  );
  expect(state().items).toHaveLength(99);
  expect(state().total).toBe(249);
  // The further page is asked again; it brings the numbers too.
  expect(reads[2]!.query.before).toBe("n1");
  await reads[2]!.answer(page([items[100]!], { total: 249, next: null }));
  expect(state().items).toHaveLength(100);
  expect(reads).toHaveLength(3);
});

test("removing the last item that was drawn reads the next page", async () => {
  const context = setup();
  context.list.start();
  await context.reads[0]!.answer(
    page([items[0]!], { total: 2, found: 2, next: "n" }),
  );
  context.list.removed(items[0]!);
  expect(context.reads[1]!.query.before).toBe("n");
});

test("forgetting everything empties the list at once", async () => {
  const { list, reads, state, totals } = await loaded();
  list.cleared();
  expect(state()).toMatchObject({ items: [], total: 0, next: null });
  expect(totals.at(-1)).toBe(0);
  expect(reads[1]!.query).toEqual({ search: "", limit: 100 });
});

test("a failed search keeps the list, and Try again reads it", async () => {
  const { list, reads, state } = await loaded();
  list.search("x");
  await reads[1]!.fail(new Error("503"));
  expect(state().items).toHaveLength(100);
  expect(state().failed?.kind).toBe("first");
  expect(reads).toHaveLength(2);
  list.retry();
  expect(reads[2]!.query.search).toBe("x");
  await reads[2]!.answer(page([]));
  expect(state()).toMatchObject({ failed: null, search: "x", items: [] });
});

test("a failed count after a change is left alone", async () => {
  const { list, reads, state } = await loaded();
  list.removed(items[0]!);
  await reads[1]!.fail(new Error("503"));
  expect(state().failed).toBeNull();
  expect(state().total).toBe(249);
  expect(reads).toHaveLength(2);
});

test("nothing that was open is applied after the list is disposed", async () => {
  const { list, reads, state } = setup();
  list.start();
  list.dispose();
  list.start();
  expect(reads).toHaveLength(2);
  await reads[0]!.answer(page([items[1]!]));
  expect(state().loaded).toBe(false);
  await reads[1]!.answer(page([items[2]!]));
  expect(state().items).toEqual([items[2]]);
});

test("the summaries come with the first page and stay during a search", async () => {
  const { list, reads, state } = setup();
  list.start();
  await reads[0]!.answer(page([items[0]!], { summary: ["In a few words."] }));
  list.search("x");
  await reads[1]!.answer(page([]));
  expect(state().summary).toEqual(["In a few words."]);
});

test("an added item is not put back once the server has another text for it", async () => {
  const { list, reads, state } = await loaded();
  const added = { ...items[0]!, id: "added", content: "Added here" };
  list.added(added);
  await reads[1]!.answer(page([added], { found: 251, total: 251 }));
  list.search("note");
  await reads[2]!.answer(page([items[0]!]));
  list.search("");
  const rewritten = { ...added, content: "Rewritten in another tab" };
  await reads[3]!.answer(page([rewritten, items[0]!]));
  expect(contents(state().items)).toEqual([
    "Rewritten in another tab",
    items[0]!.content,
  ]);
});

test("an added item moves to the top once, not on every later first page", async () => {
  const { list, reads, state } = await loaded();
  const added = { ...items[0]!, id: "added", content: "Added here" };
  list.added(added);
  await reads[1]!.answer(page([added], { found: 251, total: 251 }));
  const server = [items[0]!, added];
  for (const [first, order] of [
    [2, ["Added here", items[0]!.content]],
    [4, [items[0]!.content, "Added here"]],
  ] as const) {
    list.search("note");
    await reads[first]!.answer(page([items[0]!]));
    list.search("");
    await reads[first + 1]!.answer(page(server));
    expect(contents(state().items)).toEqual(order);
  }
});

test("an added item that was removed elsewhere does not come back", async () => {
  const { list, reads, state } = await loaded();
  list.added({ ...items[0]!, id: "added", content: "Added here" });
  await reads[1]!.answer(page([items[0]!], { found: 251, total: 251 }));
  list.search("note");
  await reads[2]!.answer(page([items[0]!]));
  list.search("");
  await reads[3]!.answer(page(items.slice(0, 2)));
  expect(state().items).toHaveLength(2);
});

test("an add during a search reads the first page and no count beside it", async () => {
  const { list, reads, state } = await loaded();
  list.search("note");
  await reads[1]!.answer(page([items[0]!]));
  const added = { ...items[0]!, id: "added", content: "Added here" };
  list.added(added);
  list.search("");
  expect(reads).toHaveLength(3);
  expect(reads[2]!.query).toEqual({ search: "", limit: 100 });
  await reads[2]!.answer(page([items[0]!, added], { total: 251 }));
  expect(reads).toHaveLength(3);
  expect(state().items[0]).toEqual(added);
});

test("coming back to the window reads the first page and keeps the further ones", async () => {
  const { list, reads, state } = await loaded();
  list.more();
  await reads[1]!.answer(
    page(items.slice(100, 200), { found: 250, total: 250, next: "n2" }),
  );
  list.refocus();
  expect(reads[2]!.query).toEqual({ search: "", limit: 100 });
  const rewritten = { ...items[1]!, content: "Rewritten in another tab" };
  // Item 0 was removed elsewhere, so the page reaches one item further.
  await reads[2]!.answer(
    page([rewritten, ...items.slice(2, 101)], {
      found: 249,
      total: 249,
      next: "n1b",
    }),
  );
  expect(state().items).toHaveLength(199);
  expect(state().items[0]).toBe(rewritten);
  expect(state().total).toBe(249);
  expect(state().next).toBe("n2");
});

test("a failed read on coming back keeps the list and says nothing", async () => {
  const { list, reads, state } = await loaded();
  list.refocus();
  await reads[1]!.fail(new Error("offline"));
  expect(state().items).toHaveLength(100);
  expect(state().failed).toBeNull();
});

test("no dropped or failed read is followed by another of its own accord", async () => {
  const causes = {
    search: (list: MemoryItemList) => list.search("other"),
    more: (list: MemoryItemList) => list.more(),
    added: (list: MemoryItemList) => list.added({ ...items[5]!, id: "new" }),
    emptied: (list: MemoryItemList) => list.removed(items[0]!),
    refocus: (list: MemoryItemList) => list.refocus(),
    reload: (list: MemoryItemList) => list.reload(),
  };
  const meanwhile = {
    answered: () => undefined,
    failed: () => "fail",
    changed: (list: MemoryItemList) => list.added({ ...items[6]!, id: "late" }),
    typedOver: (list: MemoryItemList) => list.search("third"),
  };
  const settle = async () => {
    for (let turn = 0; turn < 40; turn++) await Promise.resolve();
  };
  const loops: string[] = [];
  for (const [cause, trigger] of Object.entries(causes))
    for (const [outcome, during] of Object.entries(meanwhile))
      for (const searchFailed of [false, true]) {
        let count = 0;
        let fail = false;
        let interfere: (() => unknown) | null = null;
        const list = new MemoryItemList(async () => {
          // A loop stops here instead of holding the test.
          if (++count > 40) return new Promise<MemoryList>(() => undefined);
          await Promise.resolve();
          const run = interfere;
          interfere = null;
          if (run?.() === "fail" || fail) throw new Error("unreadable");
          return page(items.slice(0, 1), { next: "n1" });
        });
        list.start();
        await settle();
        if (searchFailed) {
          fail = true;
          list.search("unread");
          await settle();
          fail = false;
        }
        const before = count;
        interfere = () => during(list);
        trigger(list);
        await settle();
        if (count - before > 4 || list.getSnapshot().reading)
          loops.push(`${cause}, ${outcome}, failed search: ${searchFailed}`);
      }
  expect(loops).toEqual([]);
});

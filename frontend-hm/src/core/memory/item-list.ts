import { itemKey, MEMORY_PAGE_SIZE } from "./items";
import type { MemoryItem, MemoryList, MemoryListQuery } from "./types";

/**
 * `first`: the page of a new search. `reload`: the whole memory changed.
 * `refocus`: the person came back, and it may have changed elsewhere.
 */
type ReadKind = "first" | "reload" | "more" | "refocus" | "counts";

export type ItemListState = {
  items: MemoryItem[];
  found: number;
  total: number;
  full: MemoryList["full"];
  next: string | null;
  summary: string[];
  /** The search that `items` answer. */
  search: string;
  loaded: boolean;
  reading: boolean;
  failed: { kind: "first" | "reload" | "more"; error: unknown } | null;
  /** The last answer worth telling a screen reader about. */
  notice: { kind: "search" | "more"; number: number } | null;
};

const EMPTY: ItemListState = {
  items: [],
  found: 0,
  total: 0,
  full: [],
  next: null,
  summary: [],
  search: "",
  loaded: false,
  reading: false,
  failed: null,
  notice: null,
};

/**
 * One memory read a page at a time. Only one read is ever open. An answer for a
 * search that was typed over, or asked before a change here, is dropped and
 * asked again; the list that is shown stays until the new one arrives.
 */
export class MemoryItemList {
  private state = EMPTY;
  private listeners = new Set<() => void>();
  private wanted = "";
  private need = {
    first: false,
    reload: false,
    more: false,
    refocus: false,
    counts: false,
  };
  private changes = 0;
  private notices = 0;
  private running = false;
  private generation = 0;
  /** The item added here last, which stands on top of the next first page. */
  private pinned: MemoryItem | null = null;

  constructor(
    private read: (query: MemoryListQuery) => Promise<MemoryList>,
    private onTotal?: (total: number) => void,
  ) {}

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getSnapshot = () => this.state;

  private set(change: Partial<ItemListState>) {
    this.state = { ...this.state, ...change };
    for (const listener of this.listeners) listener();
  }

  start() {
    this.need.first = true;
    void this.run();
  }

  /** Nothing that is still open is applied any more. */
  dispose() {
    this.generation += 1;
    this.running = false;
  }

  search(text: string) {
    if (text === this.wanted) return;
    this.wanted = text;
    this.need.first = !this.state.loaded || text !== this.state.search;
    this.need.more = false;
    this.set({ failed: null });
    void this.run();
  }

  more() {
    if (!this.state.next || this.wanted !== this.state.search) return;
    this.need.more = true;
    this.set({ failed: null });
    void this.run();
  }

  retry() {
    const kind = this.state.failed?.kind;
    if (!kind) return;
    if (kind === "more") this.more();
    else {
      this.need[kind] = true;
      this.set({ failed: null });
      void this.run();
    }
  }

  /** Reads the first page again, without saying so; further pages stay. */
  refocus() {
    if (!this.state.loaded) return;
    this.need.refocus = true;
    void this.run();
  }

  /** The memory was replaced on the server. */
  reload() {
    this.changes += 1;
    this.pinned = null;
    this.need.reload = true;
    this.need.more = false;
    this.set({ failed: null });
    void this.run();
  }

  /** Everything was forgotten: empty at once, then read again. */
  cleared() {
    this.set({
      items: [],
      found: 0,
      total: 0,
      full: [],
      next: null,
      summary: [],
    });
    this.onTotal?.(0);
    this.reload();
  }

  added(item: MemoryItem) {
    const key = itemKey(item);
    const known = this.state.items.some((other) => itemKey(other) === key);
    const step = known ? 0 : 1;
    this.pinned = item;
    // A search ends with an add, so its first page is read in place of a count.
    if (this.wanted || this.state.search) {
      this.wanted = "";
      this.need.first = true;
      this.need.more = false;
    }
    // A full memory drops an item to take this one, and no answer names it:
    // then the list is read again, not only counted.
    if (this.state.full.some((memory) => memory.agent_name === item.agent_name))
      this.need.reload = true;
    this.edit(
      [item, ...this.state.items.filter((other) => itemKey(other) !== key)],
      step,
      step,
    );
  }

  changed(before: MemoryItem, item: MemoryItem) {
    const old = itemKey(before);
    const key = itemKey(item);
    // The new text was another item's: the two are one now.
    const merged =
      old !== key && this.state.items.some((other) => itemKey(other) === key);
    if (this.pinned && itemKey(this.pinned) === old) this.pinned = item;
    this.edit(
      this.state.items.flatMap((other) =>
        itemKey(other) === old ? [item] : itemKey(other) === key ? [] : [other],
      ),
      merged ? -1 : 0,
      merged ? -1 : 0,
    );
  }

  removed(item: MemoryItem) {
    const key = itemKey(item);
    if (this.pinned && itemKey(this.pinned) === key) this.pinned = null;
    this.edit(
      this.state.items.filter((other) => itemKey(other) !== key),
      -1,
      -1,
    );
  }

  private edit(items: MemoryItem[], total: number, found: number) {
    this.changes += 1;
    this.need.counts = true;
    this.set({
      items,
      total: Math.max(0, this.state.total + total),
      found: Math.max(0, this.state.found + found),
    });
    this.onTotal?.(this.state.total);
    if (!items.length && this.state.next) this.need.more = true;
    void this.run();
  }

  private pick(): { kind: ReadKind; query: MemoryListQuery } | null {
    const { need, state } = this;
    if (need.reload || need.first)
      return {
        kind: need.reload ? "reload" : "first",
        query: { search: this.wanted, limit: MEMORY_PAGE_SIZE },
      };
    if (need.more && state.next)
      return {
        kind: "more",
        query: {
          search: state.search,
          before: state.next,
          limit: MEMORY_PAGE_SIZE,
        },
      };
    if (need.refocus)
      return {
        kind: "refocus",
        query: { search: state.search, limit: MEMORY_PAGE_SIZE },
      };
    if (need.counts)
      return { kind: "counts", query: { search: state.search, limit: 1 } };
    return null;
  }

  private async run() {
    if (this.running) return;
    this.running = true;
    const generation = this.generation;
    for (let step = this.pick(); step; step = this.pick()) {
      const { kind, query } = step;
      const changes = this.changes;
      if (!this.state.reading) this.set({ reading: true });
      let answer: MemoryList | undefined;
      let error: unknown;
      try {
        answer = await this.read(query);
      } catch (failure) {
        error = failure;
      }
      if (generation !== this.generation) return;
      if (changes !== this.changes || query.search !== this.wanted) {
        // `first` and `reload` ask for what is wanted now, so they can be asked
        // again. The others belong to the shown search: once that is typed
        // over they are not needed, and asking again would not end.
        if (
          query.search !== this.wanted &&
          kind !== "first" &&
          kind !== "reload"
        )
          this.need[kind] = false;
        continue;
      }
      if (!answer) {
        this.need[kind] = false;
        if (kind === "reload") this.need.first = false;
        // What is shown stays; nobody asked for these reads.
        if (kind !== "counts" && kind !== "refocus")
          this.set({ failed: { kind, error } });
        continue;
      }
      this.apply(kind, query, answer);
    }
    this.running = false;
    this.set({ reading: false });
  }

  private apply(kind: ReadKind, query: MemoryListQuery, answer: MemoryList) {
    // Every answer brings the numbers, so no count is owed after it.
    this.need[kind] = this.need.counts = false;
    const numbers = {
      found: answer.found,
      total: answer.total,
      full: answer.full,
      failed: null,
    };
    const search = query.search ?? "";
    if (kind === "counts") this.set(numbers);
    else if (kind === "refocus") {
      const fresh = new Set(answer.items.map(itemKey));
      const last = answer.items.at(-1);
      const at = last
        ? this.state.items.findIndex((item) => itemKey(item) === itemKey(last))
        : -1;
      // What was drawn beyond the first page stays where it joins on to it.
      const rest = (
        answer.next && at >= 0 ? this.state.items.slice(at + 1) : []
      ).filter((item) => !fresh.has(itemKey(item)));
      this.set({
        ...numbers,
        items: [...answer.items, ...rest],
        next: rest.length ? this.state.next : answer.next,
        ...(!search && { summary: answer.summary ?? [] }),
      });
    } else if (kind === "more") {
      const shown = new Set(this.state.items.map(itemKey));
      const items = [
        ...this.state.items,
        ...answer.items.filter((item) => !shown.has(itemKey(item))),
      ];
      this.set({
        ...numbers,
        items,
        next: answer.next,
        notice: { kind: "more", number: ++this.notices },
      });
    } else {
      this.need.first = this.need.more = this.need.refocus = false;
      // Only while the page still has it as it was: it may have been rewritten
      // or removed elsewhere since.
      const pinned = this.pinned;
      const top =
        !search &&
        pinned &&
        answer.items.find(
          (item) =>
            itemKey(item) === itemKey(pinned) &&
            item.content === pinned.content,
        );
      if (!search) this.pinned = null;
      const searched = search !== this.state.search;
      this.set({
        ...numbers,
        items: top
          ? [
              top,
              ...answer.items.filter((item) => itemKey(item) !== itemKey(top)),
            ]
          : answer.items,
        next: answer.next,
        ...(!search && { summary: answer.summary ?? [] }),
        search,
        loaded: true,
        notice: searched
          ? { kind: "search", number: ++this.notices }
          : this.state.notice,
      });
    }
    this.onTotal?.(this.state.total);
  }
}

import type {
  MemoryItem,
  MemoryItemAnswer,
  MemoryList,
} from "../../src/core/memory/types";

/** The routes of the memory pages over a list of items, newest first. */
export function memoryStandIn(
  initial: MemoryItem[],
  options: { limit?: number; summary?: string[]; byHandOnly?: boolean } = {},
) {
  const limit = options.limit ?? 5000;
  let items = [...initial];
  let summary = options.summary;
  let made = 0;
  const folded = (text: string) =>
    text
      .normalize("NFKD")
      .replace(/\p{Mn}/gu, "")
      .toLowerCase()
      .trim();
  const same = (a: MemoryItem, id: string, agent: string | null) =>
    a.id === id && a.agent_name === agent;

  function list(query: URLSearchParams, person = true): MemoryList {
    const size = Number(query.get("limit") ?? 100);
    const search = folded(query.get("search") ?? "");
    const found = items.filter((item) => folded(item.content).includes(search));
    const before = query.get("before");
    const start = before
      ? found.findIndex((item) => `${item.agent_name}/${item.id}` === before) +
        1
      : 0;
    // A synth's items name no origin.
    const page = found
      .slice(start, start + size)
      .map(({ origin, ...item }) =>
        person ? { ...item, ...(origin && { origin }) } : item,
      );
    const agents = [...new Set(items.map((item) => item.agent_name))];
    return {
      items: page,
      found: found.length,
      total: items.length,
      limit,
      full: agents
        .filter(
          (agent) =>
            items.filter((item) => item.agent_name === agent).length >= limit,
        )
        .map((agent_name) => ({
          agent_name,
          only_by_hand: options.byHandOnly ?? false,
        })),
      next:
        start + size < found.length
          ? `${page.at(-1)!.agent_name}/${page.at(-1)!.id}`
          : null,
      ...(person && !before && summary && { summary }),
    };
  }

  function answer(item: MemoryItem | null): MemoryItemAnswer {
    return { item, total: items.length, revision: ++made };
  }

  return {
    list,
    items: () => items,
    /** `path` begins after the memory: "items", "facts" or "facts/{id}". */
    handle(
      method: string,
      path: string,
      query: URLSearchParams,
      body: Record<string, unknown> | null,
      person = true,
    ): { status: number; json: unknown } {
      const agent = query.get("agent_name");
      if (method === "GET" && path === "items")
        return { status: 200, json: list(query, person) };
      const id = decodeURIComponent(path.split("/")[1] ?? "");
      if (method === "DELETE" && !id) {
        items = [];
        summary = undefined;
        return { status: 200, json: { facts: [] } };
      }
      // One memory holds one item for a text: a person is refused, a synth
      // answers with the item that is there.
      const twin = items.find(
        (item) => item.agent_name === agent && item.content === body?.content,
      );
      const duplicate = {
        status: 409,
        json: { detail: "A fact with the same content already exists." },
      };
      if (method === "POST" && !id) {
        if (twin)
          return person ? duplicate : { status: 201, json: answer(twin) };
        const mine = items.filter((item) => item.agent_name === agent);
        if (mine.length >= limit) {
          // A synth drops its oldest to make room unless all of it was typed
          // in; a person's add is refused.
          const oldest = mine.at(-1);
          if (person || options.byHandOnly || !oldest)
            return {
              status: 409,
              json: {
                detail: { code: "memory_full", limit, message: "Full." },
              },
            };
          items = items.filter((item) => item !== oldest);
        }
        const now = new Date(Date.now() + made).toISOString();
        const item: MemoryItem = {
          id: `new-${++made}`,
          agent_name: agent,
          content: String(body?.content),
          category: String(body?.category),
          confidence: Number(body?.confidence ?? 0.7),
          createdAt: now,
          source: "manual",
          ...(person && { origin: { kind: "hand" as const, at: now } }),
        };
        items = [item, ...items];
        return { status: person ? 200 : 201, json: answer(item) };
      }
      const old = items.find((item) => same(item, id, agent));
      if (!old) return { status: 404, json: { detail: "Not found." } };
      if (method === "DELETE") {
        items = items.filter((item) => item !== old);
        return { status: 200, json: answer(null) };
      }
      if (twin && twin !== old) {
        if (person) return duplicate;
        items = items.filter((item) => item !== old);
        return { status: 200, json: answer(twin) };
      }
      const changed = { ...old, ...body } as MemoryItem;
      // A person's item keeps its place; a synth's new text is the newest.
      items = person
        ? items.map((item) => (item === old ? changed : item))
        : [changed, ...items.filter((item) => item !== old)];
      return { status: 200, json: answer(changed) };
    },
  };
}

/** `count` invented items, the newest first. */
export function inventedItems(
  count: number,
  text: (index: number) => string = (index) => `Handover note ${index}`,
): MemoryItem[] {
  return Array.from({ length: count }, (_, index) => {
    const at = new Date(
      Date.UTC(2026, 11, 3) - index * 3_600_000,
    ).toISOString();
    return {
      id: `fact-${index}`,
      agent_name: null,
      content: text(index),
      category: "context",
      confidence: 0.8,
      createdAt: at,
      source: "manual",
      origin: { kind: "hand", at },
    };
  });
}

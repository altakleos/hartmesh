import { afterEach, expect, rs, test } from "@rstest/core";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));

import { fetch } from "@/core/api/fetcher";
import {
  addMemoryItem,
  changeMemoryItem,
  listMemoryItems,
  MemoryRequestError,
  removeMemoryItem,
} from "@/core/memory/items";

afterEach(() => {
  rs.mocked(fetch).mockReset();
});

const answer = (status = 200, body: unknown = {}) =>
  rs
    .mocked(fetch)
    .mockImplementation(async () => Response.json(body, { status }));
const call = () => {
  const [url, init] = rs.mocked(fetch).mock.calls.at(-1)!;
  return [init?.method ?? "GET", (url as string).replace(/^.*\/api/, "/api")];
};

test("asks for 100, with the search and the cursor as they are", async () => {
  answer();
  await listMemoryItems({ search: "red % door", before: "a_b-c" });
  expect(call()).toEqual([
    "GET",
    "/api/memory/items?limit=100&search=red+%25+door&before=a_b-c",
  ]);
  await listMemoryItems({ limit: 1 });
  expect(call()).toEqual(["GET", "/api/memory/items?limit=1"]);
});

test("changes ask for the item and name a custom agent's memory", async () => {
  answer();
  const item = { id: "f/1", agent_name: "offers", content: "x" };
  await addMemoryItem({
    content: "x",
    category: "preference",
    confidence: 0.8,
  });
  expect(call()).toEqual(["POST", "/api/memory/facts?answer=item"]);
  await changeMemoryItem(item, { content: "y" });
  expect(call()).toEqual([
    "PATCH",
    "/api/memory/facts/f%2F1?answer=item&agent_name=offers",
  ]);
  await removeMemoryItem({ ...item, agent_name: null });
  expect(call()).toEqual(["DELETE", "/api/memory/facts/f%2F1?answer=item"]);
});

test("a full memory is told apart from the other refusals", async () => {
  answer(409, { detail: { code: "memory_full", limit: 100 } });
  const full = await addMemoryItem({
    content: "x",
    category: "preference",
    confidence: 0.8,
  }).catch((error: unknown) => error);
  expect(full).toBeInstanceOf(MemoryRequestError);
  expect(full).toMatchObject({ status: 409, code: "memory_full" });
  answer(503, { detail: "The memory could not be read. Try again later." });
  await expect(listMemoryItems({})).rejects.toMatchObject({ status: 503 });
});

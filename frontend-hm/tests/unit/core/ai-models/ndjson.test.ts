import { expect, it } from "@rstest/core";

import { readLines } from "@/core/ai-models/ndjson";

it("reads a model while the next result is outstanding, even across UTF-8 chunks", async () => {
  const pair = new TransformStream<Uint8Array>();
  const writer = pair.writable.getWriter();
  const reader = readLines(new Response(pair.readable));
  const bytes = new TextEncoder().encode(
    '{"id":"水"}\n{"id":2}\n{"results":[]}',
  );
  const first = reader.next();
  await writer.write(bytes.slice(0, 8));
  await writer.write(bytes.slice(8, 15));
  expect(await first).toEqual({ done: false, value: { id: "水" } });
  const second = reader.next();
  await writer.write(bytes.slice(15));
  expect((await second).value).toEqual({ id: 2 });
  await writer.close();
  expect((await reader.next()).value).toEqual({ results: [] });
  expect((await reader.next()).done).toBe(true);
});

it("stops at malformed data without echoing the bad line", async () => {
  const lines = readLines(new Response("invalid_data\n{}\n"));
  await expect(lines.next()).rejects.toThrow("Invalid response");
});

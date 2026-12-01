import { afterEach, expect, it, rs } from "@rstest/core";

import { listSynths } from "@/core/agent-instances/synths";
import {
  readTelegramInstances,
  InstanceReadPool,
} from "@/core/telegram-bots/instance-reads";
rs.mock("@/core/agent-instances/synths", () => ({
  listSynths: rs.fn(),
  SYNTH_PAGE: 100,
}));
afterEach(() => {
  rs.clearAllMocks();
});
it("reads every page of every synth the person has access to", async () => {
  const page = Array.from({ length: 100 }, (_, i) => ({ id: String(i) }));
  rs.mocked(listSynths)
    .mockResolvedValueOnce({ instances: page } as never)
    .mockResolvedValueOnce({ instances: [{ id: "last" }] } as never);
  const result = await readTelegramInstances(new AbortController().signal);
  expect(result).toHaveLength(101);
  expect(result.at(-1)?.id).toBe("last");
  expect(
    rs.mocked(listSynths).mock.calls.map((call) => call.slice(0, 2)),
  ).toEqual([
    [null, 0],
    [null, 100],
  ]);
});
it("retirement after a page prevents the next page and publishing partial data", async () => {
  const owner = new AbortController();
  rs.mocked(listSynths).mockImplementationOnce(async () => {
    owner.abort();
    return { instances: Array(100).fill({ id: "a" }) } as never;
  });
  await expect(readTelegramInstances(owner.signal)).rejects.toMatchObject({
    name: "AbortError",
  });
  expect(listSynths).toHaveBeenCalledTimes(1);
});
it("bounds reads and removes retired queued requests before admission", async () => {
  const pool = new InstanceReadPool(2);
  const owner = new AbortController();
  const next = new AbortController();
  const releases: (() => void)[] = [];
  let active = 0;
  let peak = 0;
  const entered: number[] = [];
  const read = (id: number, signal: AbortSignal) =>
    pool.read(signal, async () => {
      entered.push(id);
      active++;
      peak = Math.max(peak, active);
      await new Promise<void>((resolve) => releases.push(resolve));
      active--;
      return id;
    });
  const first = read(1, owner.signal);
  const second = read(2, owner.signal);
  const canceled = read(3, next.signal);
  const canceledResult = canceled.catch((error: unknown) => error);
  const fourth = read(4, owner.signal);
  await Promise.resolve();
  expect(entered).toEqual([1, 2]);
  next.abort();
  expect(await canceledResult).toMatchObject({ name: "AbortError" });
  releases.shift()!();
  await first;
  await Promise.resolve();
  expect(entered).toEqual([1, 2, 4]);
  expect(peak).toBe(2);
  releases.splice(0).forEach((release) => release());
  await Promise.all([second, fourth]);
});

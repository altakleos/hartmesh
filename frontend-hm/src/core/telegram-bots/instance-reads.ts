import {
  listSynths,
  SYNTH_PAGE,
  type SynthView,
} from "@/core/agent-instances/synths";

/** Complete discovery, never a partial page presented as current access. */
export async function readTelegramInstances(
  owner: AbortSignal,
): Promise<SynthView[]> {
  const signal = AbortSignal.any([owner, AbortSignal.timeout(20_000)]);
  const entries = new Map<string, SynthView>();
  for (let offset = 0; ; offset += SYNTH_PAGE) {
    signal.throwIfAborted();
    const page = await listSynths(null, offset, signal);
    signal.throwIfAborted();
    if (!Array.isArray(page.instances) || page.instances.length > SYNTH_PAGE)
      throw new Error("Invalid agent discovery page");
    const previous = entries.size;
    for (const instance of page.instances) entries.set(instance.id, instance);
    if (page.instances.length < SYNTH_PAGE) return [...entries.values()];
    if (entries.size === previous)
      throw new Error("Repeated agent discovery page");
  }
}

/** Per-query-client read bound. Retirement removes queued work before it can use a new account's cookie. */
export class InstanceReadPool {
  private active = 0;
  private queue: (() => void)[] = [];
  constructor(private readonly limit = 4) {}
  read<T>(signal: AbortSignal, task: () => Promise<T>): Promise<T> {
    return new Promise<T>((resolve, reject) => {
      const abort = () => {
        this.queue = this.queue.filter((entry) => entry !== run);
        reject(new DOMException("Read retired", "AbortError"));
      };
      const run = () => {
        signal.removeEventListener("abort", abort);
        if (signal.aborted) {
          abort();
          return;
        }
        this.active++;
        void (async () => {
          try {
            signal.throwIfAborted();
            const value = await task();
            signal.throwIfAborted();
            resolve(value);
          } catch (error) {
            reject(
              error instanceof Error
                ? error
                : new Error("Instance read failed"),
            );
          } finally {
            this.active--;
            this.drain();
          }
        })();
      };
      if (signal.aborted) {
        abort();
        return;
      }
      signal.addEventListener("abort", abort, { once: true });
      this.queue.push(run);
      this.drain();
    });
  }
  private drain() {
    while (this.active < this.limit && this.queue.length) this.queue.shift()!();
  }
}

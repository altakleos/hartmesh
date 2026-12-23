import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

/** What works again since the reader's own account was turned on again. */
export interface ReturnedWork {
  id: string;
  schedules: number;
  /** Chat apps, each by its id. */
  apps: string[];
  connections: number;
}

const count = (value: unknown) =>
  typeof value === "number" && value > 0 ? Math.floor(value) : 0;

async function call(init: RequestInit): Promise<ReturnedWork | null> {
  const response = await fetch(
    `${getBackendBaseURL()}/api/v1/auth/returned-work`,
    { cache: "no-store", ...init },
  );
  if (!response.ok) throw new Error(`Returned work: ${response.status}`);
  const { returned } = (await response.json()) as {
    returned?: Record<keyof ReturnedWork, unknown> | null;
  };
  if (typeof returned?.id !== "string") return null;
  return {
    id: returned.id,
    schedules: count(returned.schedules),
    apps: Array.isArray(returned.apps)
      ? returned.apps.filter((app) => typeof app === "string")
      : [],
    connections: count(returned.connections),
  };
}

export const readReturnedWork = (signal: AbortSignal) => call({ signal });

/**
 * Tells the Gateway that it was read. A newer one can come back. If nobody
 * answers, it is said again after the next load, so nothing is reported.
 */
export async function confirmReturnedWork(id: string) {
  for (const pause of [0, 1_500, 3_500]) {
    if (pause) await new Promise((resolve) => setTimeout(resolve, pause));
    try {
      return await call({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      });
    } catch {
      // The next one, or none.
    }
  }
  return null;
}

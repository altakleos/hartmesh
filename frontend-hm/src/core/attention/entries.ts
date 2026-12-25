import {
  useInfiniteQuery,
  type InfiniteData,
  type QueryClient,
} from "@tanstack/react-query";

import { request } from "@/core/agent-instances/api";
import { useAuth } from "@/core/auth/AuthProvider";
import { getBackendBaseURL } from "@/core/config";

import type { InboxView, InputRequest } from "./api";
import { mayRead } from "./hooks";
import { readAccessible } from "./read";

export type AttentionQuestion = Omit<InputRequest, "sources">;
export interface QuestionEntry {
  kind: "request";
  key: string;
  at: string;
  /** The task whose work asks it, if one does. */
  task_id: string | null;
  request: AttentionQuestion;
  /** Somebody else answered and nothing began, so it waits for whoever has the task in hand. */
  to_resume?: true;
  answered_by?: string;
}
/** What a task of a synth came to. It waits until whoever has it in hand opened it. */
export interface TaskEntry {
  /** It was stopped by somebody else. */
  kind: "result" | "unfinished" | "stopped";
  /** Another one for each result and each attempt. */
  key: string;
  at: string;
  /** Work without a set time has no id, and all of its words for a name. */
  task: { id: string | null; name: string };
  synth: { id: string; name: string };
  time_id: string | null;
  /** Who stopped it; null for nobody known. */
  by?: string | null;
  /** None when the time came and no work began. */
  work_id: string | null;
  state: string;
  detail: Record<string, unknown> | null;
  result: string | null;
  waits: boolean;
}
export type AttentionEntry = QuestionEntry | TaskEntry;
export interface AttentionPage {
  entries: AttentionEntry[];
  counts: { pending: number; answered: number };
  next_cursor: string | null;
}
type Pages = InfiniteData<AttentionPage | null>;

const ENTRIES = "entries";

/** Questions, results and failed times in one order. Under the key of the released list, so that every act refreshes both. */
export function useAttentionEntries(view: InboxView, enabled = true) {
  const { user } = useAuth();
  return useInfiniteQuery({
    queryKey: [
      "attention",
      user?.id,
      user?.system_role,
      user?.permissions,
      ENTRIES,
      view,
    ],
    queryFn: ({ pageParam, signal }) => {
      const query = new URLSearchParams({ view, limit: "50" });
      if (pageParam) query.set("cursor", pageParam);
      return readAccessible(
        request<AttentionPage>(
          `${getBackendBaseURL()}/api/attention?${query}`,
          {
            signal,
          },
        ),
      );
    },
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last?.next_cursor,
    enabled: enabled && mayRead(user),
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchInterval: 30000,
    refetchIntervalInBackground: false,
  });
}

/** Ends the waiting of an entry on the screen before the server confirms it. */
export async function stopWaiting(client: QueryClient, key: string) {
  const read = { queryKey: ["attention"] };
  // A read already under way would bring the old number back.
  await client.cancelQueries({
    ...read,
    predicate: (query) => query.state.data !== undefined,
  });
  const lists = client
    .getQueriesData<Pages>(read)
    .filter(([name, data]) => name[4] === ENTRIES && !!data);
  const waiting = (entry: AttentionEntry) =>
    entry.kind !== "request" && entry.key === key && entry.waits;
  const counted = lists.some(([, data]) =>
    data!.pages.some((page) => page?.entries.some(waiting)),
  );
  if (!counted) return;
  for (const [name, data] of lists)
    client.setQueryData<Pages>(name, {
      ...data!,
      pages: data!.pages.map(
        (page) =>
          page && {
            ...page,
            counts: { ...page.counts, pending: page.counts.pending - 1 },
            entries: page.entries.flatMap((entry) =>
              !waiting(entry)
                ? [entry]
                : name[5] === "pending"
                  ? []
                  : [{ ...entry, waits: false } as TaskEntry],
            ),
          },
      ),
    });
}

/** Work without a set time is a task of its own. */
function taskOf(entry: AttentionEntry) {
  return entry.kind === "request"
    ? (entry.task_id ?? entry.request.work_id)
    : (entry.task.id ?? entry.work_id);
}

/** Whether both stand for the same task: a newer result, or the question it asks now. */
function follows(entry: AttentionEntry, before: TaskEntry) {
  return taskOf(entry) === taskOf(before);
}

/** Puts back what was opened from this list, each at its place, unless something newer of its task took it. */
export function withOpened(
  entries: readonly AttentionEntry[],
  opened: readonly TaskEntry[],
) {
  const rows = [...entries];
  for (const entry of opened) {
    if (entries.some((row) => follows(row, entry))) continue;
    const place = rows.findIndex(
      (row) => Date.parse(row.at) <= Date.parse(entry.at),
    );
    rows.splice(place < 0 ? rows.length : place, 0, entry);
  }
  return rows;
}

/** The opened ones with this one, the only one of its task. */
export function addOpened(opened: readonly TaskEntry[], entry: TaskEntry) {
  return opened.some((row) => row.key === entry.key)
    ? opened
    : [...opened.filter((row) => !follows(row, entry)), entry];
}

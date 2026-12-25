import type { Mock } from "@rstest/core";

import type { WorkRecord } from "@/core/agent-instances/api";
import type { SynthView } from "@/core/agent-instances/synths";
import type { InputRequest, InputResponse } from "@/core/attention/api";
import type { Person } from "@/core/people/api";
import type {
  ScheduledTask,
  ScheduledTaskRun,
} from "@/core/scheduled-tasks/types";
import type {
  OthersTask,
  SynthTask,
  SynthTaskDetail,
  TaskTime,
} from "@/core/synth-tasks/api";

import { synthView } from "../../fixtures/synth";

export const NOVA = "a".repeat(32);
export const VEGA = "b".repeat(32);
export const RIGEL = "c".repeat(32);
export const nova = synthView({ id: NOVA, name: "Nova", owner_id: "toni" });
export const vega = synthView({
  id: VEGA,
  name: "Vega",
  owner_id: "casey",
  access: "shared",
});
export const rigel = synthView({
  id: RIGEL,
  name: "Rigel",
  owner_id: "toni",
  sharing: "private",
});

type Answer = Response | Error | Promise<Response>;
export const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status });

/** What the task form reads, and what it sent. */
export const server = {
  synths: [] as SynthView[],
  connections: {} as Record<string, unknown[]>,
  policy: undefined as unknown,
  own: [] as ScheduledTask[],
  /** How often those ran, the last first. */
  runs: [] as ScheduledTaskRun[],
  timed: null as SynthTaskDetail | null,
  /** Its times before, the last first. */
  earlier: [] as TaskTime[],
  tasks: [] as SynthTask[],
  work: null as WorkRecord | null,
  /** More without a time, the newest first. */
  works: [] as WorkRecord[],
  /** What the synth's owner hears of other people's closed tasks. */
  others: [] as OthersTask[],
  /** How many of them are on a page. */
  othersLimit: 50,
  /** What happened to the work, the last first. */
  events: [] as unknown[],
  /** What it asks, and what was answered. */
  question: null as InputRequest | null,
  replies: [] as InputResponse[],
  /** How many synths the person has, and how many tasks they may have. */
  mine: 0,
  limit: undefined as number | undefined,
  answers: [] as Answer[],
  /** Whom the synths are shared with. */
  people: [] as Person[],
  sent: [] as { path: string; body: Record<string, unknown> }[],
};

export function serve(fetch: Mock) {
  Object.assign(server, {
    synths: [nova, vega, rigel],
    connections: {},
    policy: { review_required: true },
    own: [],
    runs: [],
    timed: null,
    earlier: [],
    tasks: [],
    work: null,
    works: [],
    others: [],
    othersLimit: 50,
    events: [],
    question: null,
    replies: [],
    mine: 0,
    limit: undefined,
    answers: [],
    people: [],
    sent: [],
  });
  fetch.mockImplementation(async (url: string, init?: RequestInit) => {
    const { pathname } = new URL(url, "http://web.example.com");
    if (pathname.endsWith("/preview-cron"))
      return json({ occurrences: [{ run_at: "2035-01-01T15:00:00Z" }] });
    if (init?.method && init.method !== "GET") {
      server.sent.push({
        path: pathname,
        body: JSON.parse(init.body as string) as Record<string, unknown>,
      });
      const answer = server.answers.shift();
      if (answer instanceof Error) throw answer;
      if (!answer && pathname.endsWith("/open-to-everyone")) {
        const { open } = server.sent.at(-1)!.body as { open: boolean };
        if (server.timed)
          server.timed = { ...server.timed, open_to_everyone: open };
        if (server.work)
          server.work = { ...server.work, open_to_everyone: open };
      }
      return answer ?? json({ id: "task-1", instance_id: NOVA }, 201);
    }
    if (pathname === "/api/features")
      return json({
        agents_api: { enabled: true },
        agent_instances: {
          enabled: true,
          execution: "ready",
          reason: null,
          synths: { allowed: 8, in_use: 0, per_user: 3, mine: server.mine },
        },
        scheduled_tasks: { max_active_tasks_per_user: server.limit },
        synth_tasks: true,
      });
    if (pathname === "/api/agent-instances")
      return json({ instances: server.synths });
    if (pathname === "/api/scheduled-tasks") return json(server.own);
    if (/^\/api\/scheduled-tasks\/[^/]+\/runs$/.test(pathname))
      return json(server.runs);
    if (pathname === "/api/tasks/scheduled")
      return json({
        tasks: [
          ...server.own.map((task) => ({
            ...task,
            synth: null,
            shared: false,
          })),
          ...server.tasks,
        ],
      });
    if (pathname.endsWith("/others-tasks")) {
      const from = Number(
        new URL(url, "http://web.example.com").searchParams.get("cursor") ?? 0,
      );
      const to = from + server.othersLimit;
      return json({
        // Of a page, what was stopped is left out after it was read.
        tasks: server.others
          .slice(from, to)
          .filter(({ id }) => id !== "stopped"),
        next_cursor: to < server.others.length ? String(to) : null,
      });
    }
    if (pathname.endsWith("/history"))
      return json({ events: server.events, has_more: false });
    if (pathname.endsWith("/lifecycle")) return json({ operations: [] });
    if (pathname === "/api/human-input")
      return json({ requests: [], counts: {}, has_more: false });
    if (pathname.startsWith("/api/human-input/"))
      return json(
        pathname.endsWith("/responses")
          ? { responses: server.replies, has_more: false }
          : server.question,
      );
    if (/^\/api\/synth-tasks\/[^/]+\/earlier$/.test(pathname)) {
      const query = new URL(url, "http://web.example.com").searchParams;
      const only = query.get("time");
      if (only)
        return json({
          times: server.earlier.filter(({ id }) => id === only),
          next_cursor: null,
        });
      const start = Number(query.get("cursor") ?? 0);
      const end = start + 20;
      return json({
        times: server.earlier.slice(start, end),
        next_cursor: end < server.earlier.length ? String(end) : null,
      });
    }
    if (pathname.startsWith("/api/synth-tasks/"))
      return server.timed ? json(server.timed) : json({ detail: "x" }, 404);
    if (/\/work\/\w+$/.test(pathname)) {
      const work =
        server.works.find(({ id }) => pathname.endsWith(id)) ?? server.work;
      return work ? json(work) : json({ detail: "x" }, 404);
    }
    if (pathname.endsWith("/work"))
      return json({ work: server.work ? [server.work] : [] });
    if (pathname.endsWith("/tasks")) {
      const query = new URL(url, "http://web.example.com").searchParams;
      const ended = query.get("state") === "finished";
      const all = [...(server.work ? [server.work] : []), ...server.works];
      const work = all.filter(
        ({ status }) => ["completed", "cancelled"].includes(status) === ended,
      );
      const from = Number(query.get("cursor") ?? 0);
      const to = from + Number(query.get("limit"));
      return json({
        work: work.slice(from, to),
        total: work.length,
        next_cursor: to < work.length ? String(to) : null,
        ...(from ? {} : { tasks: server.tasks }),
      });
    }
    const [, id, part] =
      /^\/api\/agent-instances\/(\w+)(?:\/(\w+))?$/.exec(pathname) ?? [];
    if (id && !part) {
      const found = server.synths.find((synth) => synth.id === id);
      return found ? json(found) : json({ detail: "x" }, 404);
    }
    if (part === "connections")
      return json({ connections: server.connections[id!] ?? [] });
    if (part === "definition")
      return json({ settings: { work_policy: server.policy } });
    if (part === "sharing")
      return json({
        owner_id: "toni",
        people: server.people.map(({ id }) => ({ user_id: id })),
      });
    if (pathname === "/api/v1/auth/users")
      return json({ users: server.people });
    throw new Error(`Unexpected ${pathname}`);
  });
  sessionStorage.clear();
}

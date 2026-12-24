import type { Mock } from "@rstest/core";

import type { WorkRecord } from "@/core/agent-instances/api";
import type { SynthView } from "@/core/agent-instances/synths";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";
import type { SynthTaskDetail } from "@/core/synth-tasks/api";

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
  timed: null as SynthTaskDetail | null,
  work: null as WorkRecord | null,
  answers: [] as Answer[],
  sent: [] as { path: string; body: Record<string, unknown> }[],
};

export function serve(fetch: Mock) {
  Object.assign(server, {
    synths: [nova, vega, rigel],
    connections: {},
    policy: { review_required: true },
    own: [],
    timed: null,
    work: null,
    answers: [],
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
      return answer ?? json({ id: "task-1", instance_id: NOVA }, 201);
    }
    if (pathname === "/api/features")
      return json({
        agents_api: { enabled: true },
        agent_instances: {
          enabled: true,
          execution: "ready",
          reason: null,
          synths: { allowed: 8, in_use: 0, per_user: 3, mine: 0 },
        },
        synth_tasks: true,
      });
    if (pathname === "/api/agent-instances")
      return json({ instances: server.synths });
    if (pathname === "/api/scheduled-tasks") return json(server.own);
    if (pathname.startsWith("/api/synth-tasks/"))
      return server.timed ? json(server.timed) : json({ detail: "x" }, 404);
    if (/\/work\/\w+$/.test(pathname))
      return server.work ? json(server.work) : json({ detail: "x" }, 404);
    if (pathname.endsWith("/work"))
      return json({ work: server.work ? [server.work] : [] });
    if (pathname.endsWith("/tasks")) return json({ tasks: [] });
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
    throw new Error(`Unexpected ${pathname}`);
  });
  sessionStorage.clear();
}

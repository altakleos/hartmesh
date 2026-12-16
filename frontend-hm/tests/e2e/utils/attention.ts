import type { Page } from "@playwright/test";

import { workRecord } from "../../fixtures/agent-work";
import { inputRequest } from "../../fixtures/attention";
import { synthDetail } from "../../fixtures/synth";

import { mockLangGraphAPI } from "./mock-api";

export async function prepareAttention(page: Page, count = 4) {
  mockLangGraphAPI(page);
  const rows = Array.from({ length: count }, (_, i) =>
    inputRequest({
      id: (1000 + i).toString(16).padStart(32, "0"),
      work_id: (3000 + i).toString(16).padStart(32, "0"),
      question: "Which dock for shipment " + (i + 1) + "?",
      work_objective: "Check shipment " + (i + 1),
      instance_name: "Freight clerk",
      updated_at: new Date(Date.UTC(2026, 10, 3, 12, -i)).toISOString(),
    }),
  );
  const state = {
    rows,
    error: 0,
    listError: false,
    shared: false,
    paused: false,
    hold: Promise.resolve(),
    reads: [] as string[],
    replies: [] as Record<string, unknown>[],
    listCalls: 0,
  };
  await page.route("**/api/features", (r) =>
    r.fulfill({
      json: {
        agents_api: { enabled: true },
        agent_instances: {
          enabled: true,
          execution: state.paused ? "unavailable" : "ready",
          reason: state.paused ? "operator-hold" : null,
          synths: { allowed: 8, in_use: 1, per_user: 3, mine: 1 },
        },
        storage_spaces: { enabled: true },
      },
    }),
  );
  await page.route("**/api/agent-instances**", (r) => {
    const path = new URL(r.request().url()).pathname;
    const row = rows.find((row) => path.endsWith("/" + row.work_id));
    if (row)
      return r.fulfill({
        json: {
          ...workRecord(),
          id: row.work_id,
          instance_id: row.instance_id,
          creator_id: "default",
          objective: row.work_objective,
          status: row.state === "closed" ? "open" : "blocked",
          human_input_request_id: row.state === "closed" ? null : row.id,
          blocker:
            row.state === "closed"
              ? null
              : {
                  id: row.basis_id,
                  revision: 1,
                  kind: row.purpose,
                  question: row.question,
                },
          attempt: null,
        },
      });
    if (path.endsWith("/work"))
      return r.fulfill({ json: { work: [], total: 0, next_cursor: null } });
    if (path.endsWith("/definition"))
      return r.fulfill({
        json: {
          revision: "revision",
          brief: "Track parcels.",
          settings: { work_policy: { review_required: true } },
        },
      });
    if (path.endsWith("/lifecycle"))
      return r.fulfill({ json: { operations: [] } });
    if (path.endsWith("/history")) return r.fulfill({ json: { events: [] } });
    if (path.endsWith("/files"))
      return r.fulfill({ json: { files: [], truncated: false } });
    const match = rows.find((row) => path.endsWith("/" + row.instance_id));
    if (match)
      return r.fulfill({
        json: synthDetail({
          id: match.instance_id,
          name: match.instance_name,
          owner_id: state.shared ? "other" : "default",
          access: state.shared ? "shared" : "owner",
          home_id: "3".repeat(32),
        }),
      });
    return r.fulfill({ status: 404, json: {} });
  });
  await page.route("**/api/human-input**", async (r) => {
    const url = new URL(r.request().url());
    const p = url.searchParams;
    const work = p.get("work_id");
    const [, id, act] = url.pathname.split("/human-input")[1]!.split("/");
    if ((id || work) && state.error)
      return r.fulfill({ status: state.error, json: {} });
    if (id) {
      const row = rows.find((row) => row.id === id);
      if (!row) return r.fulfill({ status: 404, json: {} });
      if (act === "read") {
        state.reads.push(id);
        return r.fulfill({ json: {} });
      }
      if (act === "responses") {
        if (r.request().method() === "POST") {
          const body = r.request().postDataJSON() as Record<string, unknown>;
          state.replies.push({
            ...body,
            id: "e".repeat(32),
            actor_id: "default",
            request_revision: 1,
            sources: body.sources ?? [],
            created_at: row.updated_at,
          });
          row.state = "answered";
          row.revision++;
          return r.fulfill({
            json: {
              ...row,
              receipt: {
                operation_id: body.operation_id,
                response_id: "e".repeat(32),
                actor_id: "default",
              },
            },
          });
        }
        return r.fulfill({
          json: { responses: state.replies, has_more: false },
        });
      }
      return r.fulfill({ json: row });
    }
    state.listCalls++;
    await state.hold;
    if (state.listError) return r.fulfill({ status: 500, json: {} });
    const view = p.get("view"),
      start = Number(p.get("offset"));
    const all = rows.filter(
      (row) =>
        (!work || work === row.work_id) &&
        (view === "all" || (!state.shared && view === row.state)),
    );
    return r.fulfill({
      json: {
        requests: all.slice(start, start + 50),
        counts: {
          pending: state.shared
            ? 0
            : rows.filter((x) => x.state === "pending").length,
          answered: rows.filter((x) => x.state === "answered").length,
        },
        has_more: all.length > start + 50,
      },
    });
  });
  return state;
}

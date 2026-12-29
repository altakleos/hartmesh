/** Real browser UI over bounded HTTP fixtures; SQL/native authority stays in CI. */
import { expect, type Page } from "@playwright/test";

import type {
  LifecycleChange,
  WorkRecord,
  WorkCapacity,
} from "../../../src/core/agent-instances/api";
import type {
  PendingFileOperation,
  LibraryFile,
} from "../../../src/core/agent-instances/synth-files";
import type {
  Participants,
  Sharing,
  SynthDetail,
  UnfinishedSynth,
} from "../../../src/core/agent-instances/synths";
import type { FeaturesResponse } from "../../../src/core/features/api";
import { MOCK_THREAD_ID, mockLangGraphAPI } from "../../e2e/utils/mock-api";
import { memoryStandIn } from "../../fixtures/memory-stand-in";
import { synthDetail } from "../../fixtures/synth";

export { MOCK_THREAD_ID };
export const AGENT_ID = "a".repeat(32);
export const HOME_ID = "b".repeat(32);
export const WORK_ID = "c".repeat(32);
export const NOW = "2026-10-16T08:00:00Z";
export const COLLEAGUE = {
  id: "colleague",
  name: "Alex Rivera",
  email: "alex@example.test",
  active: true,
};
const NO_SUMMARY = { summary: "", updatedAt: "" };
/** What a person it is shared with receives in place of the owner's view. */
export const SHARED: Partial<SynthDetail> = {
  access: "shared",
  owner_id: COLLEAGUE.id,
};
export function agent(overrides: Partial<SynthDetail> = {}): SynthDetail {
  return synthDetail({
    id: AGENT_ID,
    name: "Researcher",
    owner_id: "default",
    creator_id: "default",
    owner_set_by: "default",
    definition_revision: "d".repeat(64),
    generation: 1,
    home_id: HOME_ID,
    home_generation: 1,
    shared_count: 0,
    activity: { assignments: [], last_active_at: null, open_conversations: 1 },
    ...overrides,
  });
}
export function assignment(overrides: Partial<WorkRecord> = {}): WorkRecord {
  return {
    id: WORK_ID,
    instance_id: AGENT_ID,
    creator_id: "default",
    definition_revision: "d".repeat(64),
    objective: "Review the guide",
    success_criteria: "List verified gaps",
    priority: "normal",
    review_required: true,
    assignment_revision: 1,
    revision: 1,
    status: "open",
    progress: "",
    next_action: "",
    sources: [],
    review_state: "none",
    outcome: null,
    review: null,
    blocker: null,
    attempt: null,
    execution_available: true,
    availability: "explicit_activation",
    needs_mandate_reconciliation: false,
    current_contents: "not_checked",
    created_at: NOW,
    updated_at: NOW,
    ...overrides,
  };
}
export function features(): FeaturesResponse {
  return {
    agents_api: { enabled: true },
    agent_instances: {
      enabled: true,
      execution: "ready",
      reason: null,
      synths: { allowed: 8, in_use: 1, per_user: 3, mine: 1 },
    },
    file_browser: {
      versions: [1],
      storage_mode: "spaces",
      operations: {
        personal: ["select"],
        shared: ["select"],
        agent: ["select", "folder", "content", "text"],
      },
    },
    storage_spaces: {
      enabled: true,
      state: "ready",
      own: "ready",
      user_spaces: true,
    },
    people_search: "prefix",
    browser_control: { enabled: true },
    ui: { technical_screens: true },
    branding: {
      provider: {
        display_name: "Example Provider",
        support_url: "https://support.example.test/help",
      },
    },
  };
}
/** The rows directly inside a folder; a folder's rows come from its files' paths. */
function rowsOf(files: LibraryFile[], folder: string): LibraryFile[] {
  const prefix = folder ? `${folder}/` : "";
  const rows = new Map<string, LibraryFile>();
  for (const file of files) {
    if (!file.path.startsWith(prefix)) continue;
    const [name = "", ...rest] = file.path.slice(prefix.length).split("/");
    const path = prefix + name;
    rows.set(
      path,
      rest.length
        ? {
            name,
            path,
            kind: "directory",
            size: 0,
            modified: 1,
            accessible: true,
          }
        : file,
    );
  }
  return [...rows.values()];
}
export function storedFile(
  path: string,
  overrides: Partial<LibraryFile> = {},
): LibraryFile {
  return {
    name: path.split("/").at(-1)!,
    path,
    kind: "file",
    size: 5,
    modified: 1730000000,
    accessible: true,
    ...overrides,
  };
}
export async function setupAgents(
  page: Page,
  options: {
    instance?: SynthDetail;
    extraSynths?: SynthDetail[];
    messages?: unknown[];
    empty?: boolean;
    role?: "admin" | "user";
  } = {},
) {
  page.setDefaultTimeout(10000);
  const state = {
    instance: options.instance ?? agent(),
    feature: features(),
    user: {
      id: "default",
      email: "owner@example.test",
      system_role: options.role ?? "admin",
      needs_setup: false,
    },
    visible: !options.empty,
    withdrawn: false,
    unfinished: [] as UnfinishedSynth[],
    people: [] as string[],
    participants: {
      kind: "conversation",
      requester_id: "default",
      participants: [{ user_id: "default", added_by: null, added_at: NOW }],
    } as Participants,
    brief: "Research carefully and explain evidence.",
    work: [] as WorkRecord[],
    capacity: undefined as WorkCapacity | undefined,
    history: [] as object[],
    lifecycle: [] as LifecycleChange[],
    creations: [] as Record<string, unknown>[],
    writes: [] as { path: string; method: string; operation: string | null }[],
    /** Files of the library, of the conversation and of the assignment. */
    files: [] as LibraryFile[],
    conversationFiles: [] as LibraryFile[],
    workFiles: [] as LibraryFile[],
    recovery: [] as PendingFileOperation[],
    saved: [] as { path: string }[],
    uploadRefusal: null as
      | null
      | "files-full"
      | "file-too-large"
      | "file-write-failed",
    uploadGate: null as Promise<void> | null,
    pending: false,
    idleConflict: false,
    runs: 0,
    executionStarts: [] as { method: string; path: string }[],
    commands: [] as Record<string, unknown>[],
    humanInputs: [] as object[],
  };
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (
      request.method() === "POST" &&
      /\/(?:runs(?:\/stream)?|run|activate|resume|start|prepare|prewarm|attachments)$/.test(
        path,
      )
    ) {
      state.executionStarts.push({ method: request.method(), path });
    }
  });
  const binding = () => ({
    id: state.instance.id,
    name: state.instance.name,
    status: state.instance.status,
    requester_id: state.participants.requester_id,
  });
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Guide discussion",
        agent_instance: binding(),
        messages: options.messages ?? [],
      },
    ],
  });
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({ json: state.user }),
  );
  await page.route("**/api/v1/auth/users**", (route) =>
    route.fulfill({
      json: {
        users: [
          COLLEAGUE,
          {
            id: "default",
            email: "owner@example.test",
            name: "Morgan Lee",
            active: true,
          },
        ],
      },
    }),
  );
  await page.route("**/api/features", (route) =>
    route.fulfill({ json: state.feature }),
  );
  function threadRow() {
    return {
      thread_id: MOCK_THREAD_ID,
      metadata: {},
      status: "idle",
      created_at: NOW,
      updated_at: NOW,
      values: { title: "Guide discussion" },
      agent_instance: binding(),
    };
  }
  await page.route(`**/api/langgraph/threads/${MOCK_THREAD_ID}`, (route) =>
    route.request().method() === "GET"
      ? route.fulfill({ json: threadRow() })
      : route.fallback(),
  );
  await page.route("**/api/langgraph/threads/search", (route) =>
    route.fulfill({ json: state.withdrawn ? [] : [threadRow()] }),
  );
  await page.route("**/api/agents**", (route) =>
    route.fulfill({ json: { agents: [] } }),
  );
  await page.route(/\/api\/human-input(?:[/?]|$)/, (route) => {
    const path = new URL(route.request().url()).pathname;
    if (/\/(responses|history)$/.test(path))
      return route.fulfill({
        json: { responses: [], events: [], has_more: false },
      });
    if (state.humanInputs.length && path.endsWith("/" + "e".repeat(32)))
      return route.fulfill({ json: state.humanInputs[0] });
    return route.fulfill({
      json: {
        requests: state.withdrawn ? [] : state.humanInputs,
        counts: {
          pending: state.withdrawn ? 0 : state.humanInputs.length,
          answered: 0,
        },
        has_more: false,
      },
    });
  });
  await page.route("**/api/spaces**", (route) =>
    route.fulfill({ json: { spaces: [] } }),
  );
  await page.route("**/api/file-browser/v1/agents/**", (route) => {
    const url = new URL(route.request().url());
    const path = url.searchParams.get("path") ?? "";
    if (url.pathname.endsWith("/folder"))
      return route.fulfill({
        json: { files: rowsOf(state.files, path), truncated: false },
      });
    if (url.pathname.endsWith("/text"))
      return route.fulfill({
        json: {
          text: "Fixture contents",
          sha256: "f".repeat(64),
          concurrency: "exclusive-host-window",
        },
      });
    return route.fulfill({
      body: "Fixture contents",
      contentType: "text/plain",
    });
  });
  await page.route("**/api/agent-instances**", async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      path = url.pathname,
      post = request.method() === "POST",
      place = url.searchParams.get("path") ?? "";
    const base = `/api/agent-instances/${state.instance.id}`;
    if (path.endsWith("/notices"))
      return route.fulfill({ json: { new_for_me: 0, ownerless: null } });
    if (path.endsWith("/notices/seen")) return route.fulfill({ status: 204 });
    if (path === `${base}/files/recovery`) {
      if (!post) return route.fulfill({ json: { operations: state.recovery } });
      state.recovery = [];
      return route.fulfill({
        json: { complete: true, resolution: "accepted" },
      });
    }
    if (path === `${base}/sharing`)
      return route.fulfill({
        json: {
          owner_id: state.instance.owner_id,
          people: state.people.map((user_id) => ({ user_id })),
        },
      });
    const extraSharing = options.extraSynths?.find(
      (synth) => path === `/api/agent-instances/${synth.id}/sharing`,
    );
    if (extraSharing)
      return route.fulfill({
        json: { owner_id: extraSharing.owner_id, people: [] },
      });
    if (path === "/api/agent-instances/sharing" && post) {
      const body = request.postDataJSON() as {
        instance_ids: string[];
        add: string[];
        remove: string[];
      };
      state.people = [
        ...state.people.filter((id) => !body.remove.includes(id)),
        ...body.add,
      ];
      state.instance = { ...state.instance, shared_count: state.people.length };
      return route.fulfill({
        json: {
          results: body.instance_ids.map((instance_id) => ({
            instance_id,
            outcome: "done",
            people: [
              ...body.add.map((user_id) => ({ user_id, change: "add" })),
              ...body.remove.map((user_id) => ({ user_id, change: "remove" })),
            ].map((change) => ({ ...change, outcome: "done" })),
          })),
        },
      });
    }
    if (path.startsWith(`${base}/sharing/`)) {
      state.people = state.people.filter((id) => !path.endsWith(`/${id}`));
      return route.fulfill({ json: { outcome: "done" } });
    }
    if (path.endsWith("/participants"))
      return state.withdrawn
        ? route.fulfill({ status: 404, json: { reason: "unavailable" } })
        : route.fulfill({ json: state.participants });
    if (path.endsWith("/save-to-library")) {
      const body = request.postDataJSON() as { path: string };
      state.saved.push({ path: body.path });
      const name = body.path.split("/").at(-1)!;
      state.files.push(
        storedFile(name, {
          saved_by: state.user.id,
          saved_at: NOW,
          source_kind: "conversation",
        }),
      );
      return route.fulfill({
        json: { library_path: name, saved_by: state.user.id, saved_at: NOW },
      });
    }
    if (!post && path.endsWith(`/conversations/${MOCK_THREAD_ID}/files`))
      return route.fulfill({
        json: {
          files: rowsOf(state.conversationFiles, place),
          truncated: false,
        },
      });
    if (!post && /\/work\/[^/]+\/files$/.test(path))
      return route.fulfill({
        json: { files: rowsOf(state.workFiles, place), truncated: false },
      });
    if (!post && path.endsWith("/files/content"))
      return route.fulfill({
        body: "Fixture contents",
        contentType: "text/plain",
      });
    if (
      /\/(files|content|home\/operations|files\/operations)$/.test(path) &&
      request.method() !== "GET"
    ) {
      state.writes.push({
        path,
        method: request.method(),
        operation: url.searchParams.get("operation_id"),
      });
      if (state.uploadGate) await state.uploadGate;
      if (state.uploadRefusal)
        return route.fulfill({
          status: {
            "files-full": 507,
            "file-too-large": 413,
            "file-write-failed": 503,
          }[state.uploadRefusal],
          json: { reason: state.uploadRefusal, detail: "PRIVATE DIAGNOSTIC" },
        });
      const inConversation = path.includes("/conversations/");
      const filePath = inConversation ? "uploads/note.txt" : place;
      (inConversation ? state.conversationFiles : state.files).push(
        storedFile(filePath),
      );
      return route.fulfill({
        json: {
          path: filePath,
          sandbox_path: `/mnt/spaces/home/conversations/${MOCK_THREAD_ID}/${filePath}`,
          size: 5,
          sha256: "f".repeat(64),
          deduplicated: false,
        },
      });
    }
    if (path.endsWith("/roles"))
      return route.fulfill({
        json: {
          roles: [
            {
              id: "research",
              name: "Research",
              description: "Explore questions and explain findings",
              soul: "Research carefully and explain evidence.",
              skills: [],
              work_policy: null,
            },
          ],
        },
      });
    if (path.endsWith("/lifecycle")) {
      if (!post)
        return route.fulfill({
          json: {
            operations: state.pending
              ? state.lifecycle.map((body) => ({
                  ...body,
                  complete: false,
                  retry: body,
                }))
              : [],
          },
        });
      const body = request.postDataJSON() as LifecycleChange;
      state.lifecycle.push(body);
      const running = state.instance.activity.assignments;
      if (state.idleConflict && body.only_if_idle && running.length > 0)
        return route.fulfill({
          status: 409,
          json: {
            reason: "work-in-flight",
            run_ids: running.map((run) => run.work_id),
          },
        });
      if (body.action === "adopt" && body.brief !== undefined)
        state.brief = body.brief;
      const status =
        body.action === "suspend"
          ? "suspended"
          : body.action === "delete"
            ? "deleted"
            : body.action === "restore"
              ? "active"
              : state.instance.status;
      state.instance = {
        ...state.instance,
        status,
        generation: state.instance.generation + 1,
      };
      if (status === "deleted") {
        state.visible = false;
        Object.assign(state.feature.agent_instances!.synths!, {
          mine: 0,
          in_use: 0,
        });
      }
      return route.fulfill({
        status: state.pending ? 202 : 200,
        json: {
          instance: state.instance,
          complete: !state.pending,
          operation_id: body.operation_id,
          space_released: !state.pending,
        },
      });
    }
    if (path.endsWith("/conversations"))
      return route.fulfill({
        json: post
          ? { thread_id: MOCK_THREAD_ID }
          : {
              conversations: [
                {
                  thread_id: MOCK_THREAD_ID,
                  title: "Guide discussion",
                  requester_id: "default",
                  updated_at: NOW,
                  running: false,
                  participant_count: state.participants.participants.length,
                  participant_ids: state.participants.participants.map(
                    (person) => person.user_id,
                  ),
                },
              ],
            },
      });
    if (path.endsWith("/definition"))
      return route.fulfill({
        json: {
          revision: state.instance.definition_revision,
          brief: state.brief,
          settings: { work_policy: { review_required: true } },
        },
      });
    if (path.endsWith("/history"))
      return route.fulfill({ json: { events: state.history } });
    if (path.endsWith("/work"))
      return route.fulfill({
        json: {
          work: state.work,
          execution_available: true,
          availability: "explicit_activation",
          work_capacity: state.capacity,
        },
      });
    if (path.includes("/work/")) {
      const record = state.work.find((w) => path.includes(w.id));
      if (post && path.endsWith("/commands") && record) {
        const body = request.postDataJSON() as {
          action: string;
          expected_revision: number;
          expected_assignment_revision: number;
          operation_id: string;
        };
        state.commands.push(body);
        if (body.action === "stop" && record.attempt)
          record.attempt = { ...record.attempt, status: "cancelled" };
        if (body.action === "reconcile_mandate")
          record.needs_mandate_reconciliation = false;
        if (body.action === "cancel") {
          record.status = "cancelled";
          record.assignment_revision++;
        }
        record.revision++;
        state.history.unshift({
          id: `event-${state.history.length}`,
          actor_id: "default",
          actor_kind: "human",
          action: body.action,
          revision: record.revision,
          assignment_revision: record.assignment_revision,
          created_at: NOW,
          record: { ...record },
          note: null,
        });
      }
      if (post && path.endsWith("/activate")) state.runs++;
      return route.fulfill({ json: record });
    }
    if (path.endsWith("/memory/items"))
      return route.fulfill({
        json: memoryStandIn([]).list(
          new URL(request.url()).searchParams,
          false,
        ),
      });
    if (path.endsWith("/memory"))
      return route.fulfill({
        json: {
          version: "1.0",
          lastUpdated: NOW,
          user: {
            workContext: NO_SUMMARY,
            personalContext: NO_SUMMARY,
            topOfMind: NO_SUMMARY,
          },
          history: {
            recentMonths: NO_SUMMARY,
            earlierContext: NO_SUMMARY,
            longTermBackground: NO_SUMMARY,
          },
          facts: [],
        },
      });
    if (path === base)
      return state.withdrawn
        ? route.fulfill({ status: 404, json: { reason: "unavailable" } })
        : route.fulfill({ json: state.instance });
    if (post && path.endsWith("/agent-instances")) {
      const body = request.postDataJSON() as {
        name: string;
        sharing: Sharing;
        brief: string;
      };
      state.creations.push(body);
      state.brief = body.brief;
      state.instance = {
        ...state.instance,
        name: body.name,
        sharing: body.sharing,
        owner_id: "default",
        access: "owner",
      };
      state.visible = true;
      state.unfinished = [];
      return route.fulfill({ status: 201, json: state.instance });
    }
    const filter = url.searchParams.get("filter");
    const listed =
      state.visible &&
      !state.withdrawn &&
      (filter === null ||
        (filter === "mine") === (state.instance.access === "owner"));
    return route.fulfill({
      json: {
        instances: [
          ...(listed ? [state.instance] : []),
          ...(options.extraSynths ?? []).filter(
            (synth) =>
              filter === null ||
              (filter === "mine") === (synth.access === "owner"),
          ),
        ],
        synths: state.feature.agent_instances!.synths,
        unfinished: state.unfinished,
        loaded_at: NOW,
      },
    });
  });
  return state;
}
export async function detail(page: Page, tab: string) {
  await page.goto(`/workspace/instances?instance=${AGENT_ID}&tab=${tab}`);
  await expect(
    page
      .locator("header")
      .getByRole("heading", { level: 1, name: "Researcher", exact: true }),
  ).toBeVisible();
}

/** Refresh the real AuthProvider after SSR starts with the auth-disabled fixture. */
export async function refreshAccount(page: Page) {
  const read = page.waitForResponse((response) =>
    response.url().endsWith("/api/v1/auth/me"),
  );
  await page.evaluate(() =>
    document.dispatchEvent(new Event("visibilitychange")),
  );
  await read;
}

### Gateway API (`app/gateway/`)

Use `close-sandbox` in operator examples. Both close verbs must use the same
containment and operator lock. Keep the verb supplied by the caller in the
JSON response, including a refusal before the service opens.

Keep conversation order in SQL and recheck each reader before showing a row.
See [paging and read positions](../../../docs/CONVERSATION_PAGES.md).

Keep team questions, responses and tasks internal. Use the account lock for every operation and
require a recorded activity period. [Storage and recovery](../../docs/TEAM_POLICY.md#internal-team-questions)
describe the controlled host contract, limits and deletion behavior.

Task discovery uses the creation link stamped by the host. A run in a
conversation is insufficient. Keep instruction edit time independent of
the time used for memory. Directory queries must retain the ordinary cap.

`work_execution.activate_work_run` forwards optional caller admission through
resident exact-replay probes too. An existing runless promise may still launch;
its original consent must pass the final borrowed Work transaction.

For synth website answers check the original checkpoint and attachment before
capacity, again through admission, and in the worker. Only a fresh submission
holds authority to apply. Explicit regeneration checks a matching relay receipt.
Never map a missing receipt or uncertain application to confirmed expiry.
On authorized synth message pages, `network_outcome` is a read-only field on
the history row. Use the original checkpoint and proved closure for an open
card. A saved choice needs its own terminal reason or the exact retirement
receipt for an interrupted Allow. A history read never retires a choice.

[Storage and CLI](../../../docs/STORAGE_SPACES.md), [snapshot reads](../../../docs/STORAGE_SPACES.md#workspace-files).
Startup and periodic storage maintenance may repair a bound Home directory
under lifecycle exclusion. After settlement, each pass carries on Homes' moves of
earlier files (`earlier_files.py`). Keep operator inspection read-only. Resident
confirmation and idle accounting are covered in [the registry guide](../../docs/RESIDENT_REGISTRY.md).
Compose startup uses stdlib-only `app.storage_init`; keep its 600s process-group
owner canonical. Inventory fallback loads only after confirmed containment;
memory diagnostics never change the child document or exit semantics.
Human lookup prepares sign-on policy off-loop before account SQL, including borrowed reads.
Run admission drains synchronous live-config/context construction off-loop; async collaborators keep their loop.
CLI `settle` edits file-op rows; other verbs use domain APIs. No slot release.
Storage-init census skips ENOENT/ESRCH only after the PID directory disappears;
unreadable facts for a visible PID still refuse.

One owner for retries; retain uncertainty.
Output-view qualification: [contract](../../docs/RUN_OUTPUT_INVENTORY.md).

Managed chats check first-conversation capacity before checkpoint seeding/run
admission (HTTP 507). Reuse idempotency keys first; after capacity refusal recheck
peer admissions, payload and owner. Instance storage policy and worker
revalidation remain mandatory.

Initial Work `admit` holds the exact Home lock; release before SQL/launch.
Recheck restoration, closure and recycle after waiting.
Knowledge auth: [contract](../../docs/KNOWLEDGE.md).

Reject external `sandbox`, `thread_data`, `viewed_images`, `goal_outcome`. Non-null goals: valid text, int counters/limits >=0, no Overwrite; keep sparse data.

[Viewer fence](../../../docs/full-stack-plugins.md).

Studio keeps sanitized creation metadata.

HTTP and run metadata creation share `goal_thread_lock`. Lock in detached
`_ensure_thread_metadata`; preserve await-free attachment and cancel/drain
ownership. Its 5s budget covers admission and I/O: a failure or timeout fails the
run before the agent is built. Tests: `test_thread_create_run_metadata_race.py`.

`unowned_chats.may_use` decides who may use a conversation; never `check_access`.
Without an owner it is only its author's, proved by `account_data.chats.whose`, as for
account deletion. Operator: `ownerless_chats`. Tests: `test_*ownerless*.py`.

Capability Center `business`: validate bundled credentials, create MCP connection.
MCP API allows only its isolated launcher and credential env keys; reject arbitrary
commands and manifest-policy bypasses. No credentials in tool schemas; retain
admin checks, masked atomic edits and MCP cache reloads.

Memory shutdown (`_shutdown_runs_and_memory`): drain runs before flush/close. A malformed config edit must not abort teardown, host `close()`
must be quick or internally bounded, and all hooks fit within pod grace: [details](../../docs/gateway-guidance-details.md#memory-and-extension-shutdown).
Keep `vectors.background` in the runtime exit stack after the file move.
It owns its database connection and interrupts pending embedding calls on exit.

Routers with persistent writes drain through
`app.gateway.persistent_writes.run_drained_write`.

`lifespan` first holds `hold_sandbox_shutdown_ownership()`. After
`langgraph_runtime` drains runs and extensions, close MCP (bounded, isolated),
then drain `shutdown_sandbox_provider()` off-loop in `finally`, even on
cancel. Never allocate for cleanup; log failures, stay retryable.

Retention holds durable thread admission and the checkpoint lock before
checkpoint reads. Inspect root head/parent and leaf writes only; protect selectors,
require equal channel versions and invalidate caches before deletion. No scans,
stats or blob GC; failures stay non-fatal.

Opt-in conversation access and run-bound attachment tools (`conversation_access.py`,
`conversation_reader.py`, `conversation_file_tools.py`): [details](../../docs/gateway-guidance-details.md#conversation-access).

Health, readiness and API-docs exposure: [details](../../docs/gateway-guidance-details.md#health-and-readiness).

`build_run_config()` resolves the default LangGraph super-step budget from the
hot-reloaded top-level `recursion_limit` setting. A valid request-level value
takes precedence; invalid values fall back to that default, and
`max_recursion_limit` caps both sources.

Durable MCP notification trust and retry rules: [run admission](../../docs/run-admission.md).

CORS, cookies, PATs, local persistence and seat-release credentials: [details](../../docs/gateway-guidance-details.md#browser-transport-and-credentials).

Channel proof: [input](../../docs/channel-execution.md) and
[output](../../docs/RUN_OUTPUT_EVIDENCE.md); status alone is insufficient.
Correlated instance runs retain host `AgentExecution` and normal resident admission.
Their v1 receipt's custom-agent slot stays null; the durable conversation binding
owns instance identity. Strict reads refresh the current read rule and exact owner,
binding/incarnation after source I/O, including acknowledged misses. Ordinary
Memory reads need startup's exact-store proof; SQL authority never downgrades to it.

Local credentials use conditional/atomic repository writes, never whole-user updates; see `deerflow/persistence/user/AGENTS.md`.

Thread→project membership and the standalone LangGraph Studio principal:
[details](../../docs/gateway-guidance-details.md#thread-project-membership).

**Routers**:

| Router | Endpoints |
|--------|-----------|
| **Managed Models** (`/api/managed-models`) | Admin-only GET/PUT with revisions; streaming POST `/test` (DeepSeek thinking off). Clients/storage off-loop; YAML names reserved; keys private. |
| **Models** (`/api/models`) | `GET /` lists choices and `GET /{name}` shows one. Both return the selection name in `model` outside admin sessions. Project failure diagnostics when serving a run or replaying its events, preserving the original journal. |
| **Model administration** (`/api/ai-models`) | Interactive administrators only. GET the overview or `/summary`, POST `/notices/check` with an opaque ID. GET and POST `/web-search` use `app.state.search_service`. Send keys only in the body of add and replace. GET `/web-search/pictures/{slug}` checks the pack snapshot. The `ai_models_attention` flag in `/api/features` uses memory alone and is omitted outside these sessions. |
| **Instances** (`/api/agent-instances`) | [Access, sharing and connection switches](../../../docs/AGENT_EXECUTION.md). |
| **Features** (`/api/features`) | `GET /` - UI capabilities: hot-reloaded agents, guarded browser, startup MCP tasks, separate batch repository/worker states so history stays readable without a worker, `conversation_references` (`read_conversation` configured, per-run reference cap), knowledge scope selection, `scheduled_tasks`, and `thread_activity` |
| **First page** (`/api/first-page`) | New-chat rows; gated by `FIRST_PAGE_READY`. Session, `X-Expected-User-Id`. `services` notes a row used as the main assistant's message is admitted, a shared synth's in that transaction. Also `synths`; `company` for administrators. |
| **Thread Activity** (`/api/thread-activity`) | `GET /?cursor=` - per-user feed over `runs.change_seq`: no cursor seeds; lists threads of the caller's server-originated runs, passes interactive rows; `read_version`. `POST /api/threads/{id}/read` and search `unread` use `thread_read_markers`. SQL only |
| **Knowledge** (`/api/knowledge`) | Authenticated, capability-driven read-only retrieval catalog and per-assistant `/capabilities`; provider adapters own resource authorization and mapping. Unsupported filters fail admission/execution without widening scope; management stays outside core |
| **Console** (`/api/console`) | Read-only per user; cost and currency are never a colleague's. `GET /stats`, `/runs`, `/usage`; [rules and usage accounting](../../docs/gateway-routes-guidance-details.md#console). |
| **MCP** (`/api/mcp`) | GET /config - raw/masked; PUT /config - bulk; PATCH /config - toggle; POST /config/servers - add; PUT /config/server - replace; DELETE /config/servers/{server_name:path} - bodyless. POST /cache/reset. Validate expanded, save raw; reload/reset; invalid -> 400. |
| **MCP Tasks** (`/api/threads/{id}/mcp-tasks`) | `GET /` - current user's durable tasks for one owned thread; `GET /{task_id}` - bounded result/input/status-error/cancellation-error detail, including cancellation attempt count, without remote task IDs or driver configuration |
| **Skills** (`/api/skills`) | `GET /` - list; `GET /{name}` - inspect; `PUT /{name}` - toggle; `POST /install` - install a thread-local .skill archive; `POST /install/upload` - admin-only multipart, authorized before parsing and capped at a 100 MiB file plus 1 MiB framing; `POST /reload` - refresh, then publish the shared skills reset marker |
| **Subagents** (`/api/subagents`) | Admin managed-worker CRUD and listing. |
| **Integrations** (`/api/integrations`) | `GET /lark/status`; admin-only `POST /lark/install`; `/lark/config/*` and `/lark/auth/*`, carrying a server-issued per-user generation (stale completions 409). [Details](../../docs/gateway-routes-guidance-details.md#integrations). |
| **Memory** (`/api/memory`) | `GET /` - memory data; `POST /reload` - force reload; `GET /config` - config; `GET /status` - config + data; `GET /items[/{id}]` and `?answer=item` on fact changes - a page or one fact at a time (also under a synth's `/memory`). Whole answers are written off the loop |
| **Uploads** (`/api/threads/{id}/uploads`) | `POST /` - upload/convert PDF/PPTX/XLS(X)/DOCX (not .doc/.ppt); upload/shelf names share `normalize_filename` before staging; non-mounted sync lease ends when its last holder exits; `GET /list`; `DELETE /{filename}` - regular files, symlinks 404, keeps converted `.md` (#5672) |
| **Threads** (`/api/threads/{id}`) | `DELETE /` ([deletion rules](../../docs/run-manager-guidance-details.md#thread-operations-and-checkpoint-writes)); `POST /branches`; `GET/PUT/DELETE /goal`; `POST /compact` (409 unless idle). [Branching, seeded history, goal and compaction rules](../../docs/gateway-routes-guidance-details.md#threads). |
| **Artifacts** (`/api/threads/{id}/artifacts`) | GET streams byte ranges; HTML/XML/XSL/`+xml` and `?download=true` force attachments. PUT replaces on matching SHA-256; paths go through `resolve_outputs_confined_path`. [Details](../../docs/gateway-routes-guidance-details.md#artifacts). |
| **Suggestions** (`/api/suggestions`) | `GET /config`; `POST /threads/{id}/suggestions`. [Details](../../docs/gateway-routes-guidance-details.md#suggestions). |
| **Input Polish** (`/api/input-polish`) | `POST /` - rewrite a composer draft; leaves runs, messages and thread state unchanged. [Details](../../docs/gateway-routes-guidance-details.md#input-polish). |
| **Own Words** (`/api/agent-instances/instructions`) | `POST /` - instructions from the creator's words. Behind `synth_start`; put such a route under `once_open.OnceOpen`. Stores nothing and never logs the words. [Details](../../docs/gateway-routes-guidance-details.md#own-words). |
| **Thread Runs** (`/api/threads/{id}/runs`) | Create, stream, wait, regenerate and edit-regenerate prepare, history, cancel, join, events, workspace changes, archives, messages and token usage. [Every route and its rules](../../docs/gateway-routes-guidance-details.md#thread-runs). |
| **Feedback** (`/api/threads/{id}/runs/{rid}/feedback`) | `PUT /` - upsert feedback; `DELETE /` - delete user feedback; `POST /` - create feedback (409 if the user already rated this run; use `PUT` to change it); `GET /` - list feedback; `GET /stats` - aggregate stats; `DELETE /{fid}` - delete specific |
| **Runs** (`/api/runs`) | `POST /stream`, `/wait` - stateless runs requiring `runs:create`; optional body `thread_id` is owner-checked. Scheduled-task create/update/resume/trigger also require `threads:write` plus `runs:create`. `GET /{rid}/messages`, `/feedback` - run messages/feedback |
| **GitHub Webhooks** (`/api/webhooks/github`) | `POST /` - receive GitHub App / repo webhook deliveries. Verifies `X-Hub-Signature-256` against `GITHUB_WEBHOOK_SECRET`; exempt from auth + CSRF because authenticity is enforced by HMAC. The route is fail-closed: mounted only when `GITHUB_WEBHOOK_SECRET` is set, or when explicit dev opt-in `DEER_FLOW_ALLOW_UNVERIFIED_GITHUB_WEBHOOKS=1` is set. Events and failures: [details](../../docs/gateway-guidance-details.md#github-webhook-deliveries). |
| **GitHub Event-Driven Agents** | Custom agents can declare a `github:` block in their `config.yaml` to bind to repos and event triggers. Webhook fan-out publishes one `InboundMessage` per matching binding to the channel bus; `GitHubChannel` routes those messages through `ChannelManager`. The response `dispatch` summarizes matched/fired/skipped agents. |

Edit replay and messages-input clarification may replace knowledge scope with a
validated client snapshot. Regenerate, null-input and `Command` resumes recover
scope from the genuine source user turn, skip hidden server context, and ignore
client scope. Treat `input.messages: null` as empty to allow promptless
conversation-reference runs.

Thread IDs follow `deerflow.utils.thread_id` (`^[A-Za-z0-9_-]{1,64}$`) at every
state-producing boundary; legacy IDs and the message-feed `deerflow_seq` stamp:
[details](../../docs/gateway-guidance-details.md#thread-identifiers). Workspace change
review: [workspace changes](../../packages/harness/deerflow/workspace_changes/AGENTS.md).

**Run delivery receipts**: the worker persists a run-scoped `run.delivery` receipt before the terminal status;
multi-worker deployments require `run_events.backend: db`: [details](../../docs/gateway-guidance-details.md#run-delivery-receipts).

**RunManager / RunStore contract** (the guide to read before changing runs, streams or stores):

- Run requests are validated before a run is created; unsupported values get 422 and undeclared SDK options are forbidden, but a placeholder must still accept the stock SDK's own default. [Request validation](../../docs/run-manager-guidance-details.md#request-validation).
- `RunManager.get()` is async; direct callers must `await` it. The history batch helpers default to `user_id=AUTO` and fail closed. [Run records](../../docs/run-manager-guidance-details.md#run-records-and-history-reads).
- `RunManager.cancel()` preserves the `CancelOutcome` enum; an accepted cancel cannot be overwritten by a later success. [Cancellation](../../docs/run-manager-guidance-details.md#cancellation-and-replacement).
- An owner that cannot confirm its lease is fenced from further writes; recovery claims stale rows with `RunStore.claim_for_takeover()`, not `update_status()`. [Leases](../../docs/run-manager-guidance-details.md#ownership-leases-and-takeover).
- New operation kinds go through `RunStore.create_thread_operation_atomic()` and `RunManager.reserve_thread_operation()`, never another lock or metadata marker; Gateway checkpoint mutations outside run execution use `services.reserve_checkpoint_write()`. [Thread operations](../../docs/run-manager-guidance-details.md#thread-operations-and-checkpoint-writes).
- Thread DELETE keeps the owner row if checkpoints can't be deleted; a checkpoint's agent binding comes from the source checkpoint, never request metadata.
- Only a confirmed disconnect or cancellation applies `on_disconnect`; keep the harness independent of Gateway. [Stream bridge and recovery](../../docs/run-manager-guidance-details.md#stream-bridge-and-recovery).
- Never pass a raw `Idempotency-Key` to `RunManager`'s process-wide index; reuse requires matching input, assistant and conversation references. [Idempotency keys](../../docs/run-manager-guidance-details.md#idempotency-keys).
- Run details, cancellation and stream routes recheck the scoped owner on cache hits too; both waits recheck synth access around reads. [Access](../../docs/run-manager-guidance-details.md#stream-and-wait-access).
- Gateway validates that a requested checkpoint belongs to the request thread. [Checkpoint forks](../../docs/run-manager-guidance-details.md#checkpoint-forks).
- Goal evaluation and its hidden continuations: [Goal continuations](../../docs/run-manager-guidance-details.md#goal-continuations).
- Run event stream changes keep producer code, constants, catalog, JSON contract, `RUN_EVENT_STREAM.md` and its test in sync. [Run event stream](../../docs/run-manager-guidance-details.md#run-event-stream).

Scheduled-task PATCH: omitted `assistant_id` preserves the pin; explicit null resets to `lead_agent`.

Two origin keys; never read one for the other. `deerflow_scheduled_origin` marks the scheduled prompt message (`scheduled_goal_notes_contract.json`); `deerflow_origin` says who started a run/created a thread (`thread_origin_contract.json`), set only via `request.state.run_origin` or internal `body.metadata`.

**Thread lifecycle**: Before changing branching, regeneration, edit replay, or
archive/search behavior, read [Thread lifecycle invariants](../../docs/THREAD_LIFECYCLE.md).
It owns lineage and settled-checkpoint rules, legacy fallback boundaries, archive
filtering before pagination, owner isolation, and activity-time preservation.

MCP create/replace/state writes require unique installation IDs. DELETE validates
schema but permits residual legacy ID collisions. Explicit selections exclude
ambiguous IDs until repaired.

Capability skill discovery (`/api/capabilities/installations/skills`) reuses
`routers/skills.py::_filter_visible_skills` after its off-thread storage read.
It must preserve the ordinary skill listing's caller visibility and provider
failure policy rather than exposing the unfiltered user-scoped catalog.

Cap edit reads at `MAX_EDITABLE_ARTIFACT_BYTES + 1` despite stale `lstat`.

### Route and skill authorization

`model:use` sharing, `resolve_route_permissions()` and skill-listing authorization:
[details](../../docs/gateway-guidance-details.md#route-and-skill-listing-authorization).

[Telegram](../telegram_bots/AGENTS.md).

Batch workers pin `app.state.extensions`; never persist snapshots.

Personal MCP is owner-only; platform MCP shared.

### Web model provider presets

Managed model routes expose provider metadata; routing stays server-owned. Align validation, probing, storage, keys, and revisions.

Native batch followups accept ordinary session/auth-disabled chat only. Preserve
host role/OAuth/token/route ceilings, owner checks and incarnation/fence checks.
Reject Work, instance, captured, channel and scheduled sources; recheck instance
binding at ordinary Run admission. `durable_batch_followup` is host-only and
propagates through AgentRuns binding/plugin scoping to deny management in descendants.
Team artifact handoffs currently refuse managed Spaces and instance Homes before
provider resolution or any file effect (`extension_file_scope.py`). Never use a
legacy shadow root when a qualified storage adapter is unavailable.
Trials require explicit manual dispatch on `/workspace/scheduled-tasks`; chat tool prose never authorizes execution.

Search (`/api/search`, message `around`) qualifies the current read rule after
history/provider I/O. Rank title candidates within the store scope, then recheck
returned hits and the pagination boundary. Expose only the IM provider label
from channel metadata. Features and search use the same ready-provider and
`runs:read` predicate (absent `ready` supports older providers). Search providers consume only
the owner-scoped visible corpus. Public conversation shares and approval runtime
remain unregistered. Project memory requires explicit enablement; its legacy SQL
API runs through `hm.projects` storage admission and the installed repository. A from-chat Goal refreshes Manage
before model disclosure and after synthesis, before its checkpoint CAS.

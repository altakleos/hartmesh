# AGENTS.md

Use `config/identity_pack.py` before UI validation. Provider data is admin-only.

Check saved search errors for failure status and no retry guidance.

## Project Overview

For permissions start with [deerflow.access](packages/harness/deerflow/access/AGENTS.md).
Keep authentication, lock order, transaction and response on refusal.

LangGraph agents use sandbox execution, persistent memory, delegation and extensible tools in isolated threads.
[Instance runtime and Work](packages/harness/deerflow/agent_instances/AGENTS.md).
Only the sender can answer a service in a shared chat.
[Service roles and ports](../AGENTS.md#service-topology).

**Runtime**:
- In `make dev`, Docker dev and production, Gateway runs `RunManager` + `run_agent()` + `StreamBridge` (`packages/harness/deerflow/runtime/`). Nginx rewrites `/api/langgraph/*` to Gateway's `/api/*` routers.
- Managed resident startup, admission and shutdown: [registry rules](docs/RESIDENT_REGISTRY.md).
- `models/response_view.py` hides routing before replay for everyone. Stored replies and usage show recorded choices outside admin sessions.
- Multi-mode `messages-tuple` batches `write_file` and `str_replace` arguments with bounded size. Other frames flush batches. Full `values` snapshots are optional. Single-mode sends each chunk.
- Keep `stream_subgraphs` SSE namespaces (`values|<ns>`) to avoid overwriting SDK threads (#4399). Delegates inherit the parent checkpoint namespace. File batching, subagent event storage and failure detection consume root frames only. Web uses root `task_*` without subgraph streaming.
- Subagent IDs: provider `tool_call_id` correlates `ToolMessage`, `task_*` SSE/persisted events, frontend cards and `ExtensionData.scope_id` (`SubagentResult.external_task_id`). Unique server `execution_id` owns `SubagentResult.task_id`, registry, polling, cancellation, timeout and cleanup. Provider IDs can collide across parent runs: scheduler closures retain their own result, never recover ownership through the mutable registry. Attribute terminal usage from the current run's `ToolMessage.additional_kwargs` and message state, never a global provider-ID cache.
- Scheduled runs read live config in `launch_scheduled_thread_run`. `scheduler.recursion_limit` (also assignments') defaults to 1000, capped by `max_recursion_limit`. IM enqueue checks recipients before locking preferences. At send, malformed preferences block delivery without consuming an attempt.
- Run-history `status` filters are occurrence states, not task states. `ScheduledTaskRunStatus` in `persistence/scheduled_tasks/model.py` is the shared API/repository vocabulary and must match the active and terminal occurrence-status sets. Keep owner lookup before reading history, and apply SQL task/status predicates before pagination; omitted status preserves the existing response.
- The background scheduler is single-instance by default. `scheduler.multi_instance=true` enables lease-aware recovery across Gateways; startup rejects it without shared Postgres, `run_ownership.heartbeat_enabled=true` and `run_events.backend=db`. Peers preserve live runs, requeue expired launch claims, atomically take over expired run leases and fence stale launch writes by lease owner; `max_concurrent_runs` is a shared global cap for `launching`/`running` rows.
- The multi-process startup gate also fires on `deployment.multi_instance: true`; contract in `docs/CONFIGURATION.md`.
- Long-running MCP work uses a separate durable task runtime (`McpTaskService` + `mcp_tasks`, lease-based recovery) rather than keeping remote task IDs or status polling inside the Agent loop; only submit remains Agent-visible, the database is the source of truth, and `ThreadState` receives only a bounded current-thread projection. Full contract — including notification retries, dead-lettering, and the cancel endpoint's worker-stopped 503 (leases, cancellation fencing, delivery idempotency, management-tool exposure): [packages/harness/deerflow/mcp/AGENTS.md](packages/harness/deerflow/mcp/AGENTS.md).
- Scheduled-task dispatch: `uq_scheduled_task_run_active` permits one `queued`/`launching`/`running` occurrence per task. Queues survive restarts; only lease-fenced `launching` calls Gateway; `running` references the durable run. Stable admission keys reuse it after recovery. Each `context_mode` kind has a `Worker` (`app/scheduler/workers.py`); only `RunWorker` is wired, not `SynthWorker`. `Wait` requeues; `hold` skips; other errors fail. Queries take `kinds`; not `agent_work` by default. Claims exclude waiting rows and count+UPDATE `max_concurrent_runs`/per-owner caps under the Postgres advisory lock or SQLite `BEGIN IMMEDIATE`. Coalesce triggers; preserve same-thread FIFO. Admission, PATCH/resume, pause/delete lock parent before occurrence, freezing active definitions. Pause/delete atomically cancel queued work and reject launching/running; PATCH/resume reject all active states. Only queued conflicts offer pause cancellation. Manual triggers run/queue while paused; trial retries reuse the admitted `scheduled_for`.
- Scheduled-task lifecycle, recovery and queue timeout: [persistence guide](packages/harness/deerflow/persistence/AGENTS.md#scheduled-task-lifecycle).
- `POST /api/scheduled-tasks/preview-cron` requires authenticated `threads:read`. Capture the optional aware reference once. Run bounded previews with the shared DST-aware scheduler calculator in `asyncio.to_thread`. Return UTC and offset-bearing local times without opening stores, reserving or dispatching runs.
- Gateway edits `extensions_config.json`. Compose mounts it writable and `config.yaml` read-only. Helm seeds a writable home-volume copy. Hold `extensions_config_write_lock` and the sidecar `extensions_config_file_lock` across read-modify-write. `atomic_write_extensions_config` replaces a temp file. Only mount-point `EBUSY` allows an in-place overwrite that can truncate on crash. Warn once per target and propagate other errors. `get_extensions_config()` checks file signatures. See [config caching](packages/harness/deerflow/config/AGENTS.md) and the Compose, Helm and atomic-write tests under `tests/`.
- [MCP guide](packages/harness/deerflow/mcp/AGENTS.md): cache reset scope, discovery fencing, endpoint rules, "Remote listings, calls and answers". Read `DEER_FLOW_TENANT_WRITTEN_ENDPOINTS` and `DEER_FLOW_PRIVATE_ENDPOINTS` only through `deerflow.community.endpoint_policy`.

**Layout:** [Repository map](../AGENTS.md#repository-map). Tests: `tests/`;
docs: `docs/`; benchmarks: `scripts/benchmark/`. Read module-local `AGENTS.md`
for implementation boundaries.

Customer management: [admission rules](docs/CONFIGURATION.md#customer-administration).

## Important Development Guidelines

Redis login counters use bounded WATCH/MULTI, committing TTLs atomically and
failing closed. Gateway batches inject `batch_owner_allowed`; cancelled claimed
items stay unconfirmed without worker stop evidence.
Batch principal refresh reads canonical account refusal off-loop. Pending setup
confines sessions; admitted automation keeps running. Built-in promotion retains
the saved role ceiling; demotions and ambiguous custom-role changes refuse.
OAuth provider and subject must still match after capacity waits; missing users
retain only the original unbound internal-channel shape.

The Gateway checks the conversation binding on every batch submission. Before
the ordinary worker starts, it checks for unfinished agent-bound batches, even
when that worker is disabled. Keep both SQL operations and the overall startup
sweep bounded. Timed-out database calls retain ownership of their cancellation
cleanup. The panel receives only a read-only flag for a scoped batch.

### Documentation Update Policy
Every code change must keep docs accurate and current: update `README.md` for
user-facing behavior and the relevant `AGENTS.md` for development changes.
`CLAUDE.md` imports `AGENTS.md`; do not edit the shim.

Image result URL policy: [image search guide](packages/harness/deerflow/community/image_search/AGENTS.md).

### Backend Benchmarks

Benchmarks use reproducible standalone scripts and production functions. Read child
history identities and counts in one read-only SQLite snapshot.

Dataset, credential, result and determinism rules, and each benchmark's commands:
[benchmark guide](scripts/benchmark/README.md).

## Commands

Root orchestration and extension commands live in the
[root guide](../AGENTS.md#commands-root-vs-module); run them from the repo root.
`make detect-thread-boundaries` inventories backend executor, thread and event-loop
boundaries.

**Backend directory** (for backend development only):
```bash
make install            # Install backend dependencies
make dev                # Gateway API, reload (port 8001)
make gateway            # Gateway API only (port 8001)
make test               # four offline workers; excludes bundled examples
make test-bundled-extensions # optional example behavior, separate CI gate
make test-live          # live tests (real APIs)
make test-blocking-io   # all strict tests; CI: six shards, three per runner
make test-shard SPLITS=4 GROUP=2  # CI: 24 splits, 4 workers
# PR and queue runs skip a SQLite case with a PostgreSQL twin; main runs it after
# the merge (tests/support/database_twins.py, tests/sqlite_stays.txt).
make test-shard-durations  # refresh baseline
make lint               # ruff lint
make format             # ruff format
make migrate-rev MSG="..."  # Autogenerate a new alembic revision (see Schema Migrations section)
```

The backend `make dev` target pre-creates and excludes `DEER_FLOW_HOME`
(default: `backend/.deer-flow`) and `backend/sandbox` from Uvicorn's reload
watcher. Do not replace it with a bare `uvicorn --reload`: agent tasks write
Python and other runtime files below `DEER_FLOW_HOME`, which would otherwise
restart the Gateway during an active run.

Configuration checks and operator migration scripts reuse the installed backend
environment with `uv run --no-sync --project backend` from the repository root.
`--project` preserves the caller's working directory and relative runtime/config
selectors; `--no-sync` retains installed extras such as PostgreSQL drivers.

Follow the nearest subsystem guide, including [agent instances](packages/harness/deerflow/agent_instances/AGENTS.md).

## Architecture

`app.embedding_service` is an independent process. Keep model imports behind the memory and file checks. Disable request logs and never log inputs, outputs or runtime exceptions.

Read-only knowledge: [contract](docs/KNOWLEDGE.md) covers independent retrieval
tools, scope intersection and extension-owned providers.
HTTPX clients for several community providers, including RAGFlow, LightRAG,
You.com, GroundRoute, Webz, Crawl4AI, Browserless, InfoQuest, Jsonify, SearXNG
and Jina, use `asyncio.to_thread` for synchronous TLS setup; requests and cleanup
stay on-loop, and Browserless and Jsonify own construction as a task so
cancellation during setup still closes the client it builds.

### Harness / App Split

The backend is split into two layers with a strict dependency direction:

- **Harness** (`packages/harness/deerflow/`): Publishable agent framework package (`deerflow-harness`). Import prefix: `deerflow.*`. Contains agent orchestration, tools, sandbox, models, MCP, skills, config — everything needed to build and run agents.
- **App** (`app/`): Unpublished application code. Import prefix: `app.*`. Contains the FastAPI Gateway API and IM channel integrations (Feishu, Slack, Telegram, DingTalk). Feishu option clarifications can render as interactive button cards behind `channels.feishu.card_interaction_enabled` (default off); see `app/channels/AGENTS.md`.

Channel credential staging (`app/channels/credential_staging.py`) is swept on worker-thread state loads, including SQL legacy import. Only owned regular files older than 24h are removed; leave anonymous temporary files alone and keep WeChat constructors IO-free.

**Dependency rule**: App imports deerflow, but deerflow never imports app. This boundary is enforced by `tests/test_harness_boundary.py` which runs in CI.

**Import conventions**:
```python
# Harness internal
from deerflow.agents import make_lead_agent
from deerflow.models import create_chat_model

# App internal
from app.gateway.app import app
from app.channels.service import start_channel_service

# App → Harness (allowed)
from deerflow.config import get_app_config

# Harness → App (FORBIDDEN — enforced by test_harness_boundary.py)
# from app.gateway.routers.uploads import ...  # ← will fail CI
```

Package-root import hygiene (lazy `deerflow.agents` / `deerflow.subagents` roots) and
`ThreadMetaStore.search()` JSON-filter parity: [details](docs/backend-guidance-details.md#package-import-hygiene).

### Gateway Run-Context Trust Boundary

Gate server-owned run context on both client feeds (`body.context` and
`body.config`): `merge_run_context_overrides` admits it only for `internal=True`,
while `strip_internal_context_keys` scrubs both destinations. A validated
`context.locale` (`en-US` / `zh-CN`) is a runtime-only language preference for
replies and memory writes; it never persists into checkpoint `configurable`,
and an explicit invalid/null top-level value clears a legacy preference. Treat
`disable_clarification` like `non_interactive`. Before run/state writes,
`_normalize_input_messages` rejects canonical external system/developer roles;
only `AUTH_SOURCE_INTERNAL` run input may retain them.
`_normalize_external_todos` rejects invalid caller todos with HTTP 400: entries
must be objects with string content and a known status (default `pending`). Todo
and token-usage readers normalize malformed stored/direct-integration values so
model calls remain usable.

`contracts/ui_locales.v1.json` pins the UI/Gateway locale allowlists in tests;
DeerMem's portable map stays separate. Scheduled/MCP notification runs omit
locale; persisted owner locale is used for scheduled IM notices only.

`start_run` assigns IDs to ID-less messages before recording input or invoking
the graph; keyed retries keep those IDs stable, while the pre-stamp input
remains the idempotency identity. The record and checkpoint share IDs so
frontend reconnect can deduplicate the user's message.

It also stamps every human message, hidden ones too, with `accepted_at`
(`app/gateway/message_times.py`), whatever a caller sent. Regenerate and resend
keep the stored message's time (`null` if it has none), from the read that
admission makes anyway; an edit is new. Queued and steered input count from
when they were sent, chat-app messages from intake: the internal-only
`X-DeerFlow-Accepted-At` header names that. A channel takes that time
(`_make_inbound(taken_in=…)`) before any download, lookup or queue. A Telegram
press counts from the press; "Try again" keeps it. What the host adds beside a
run's input, and a client's state write, carry no key.

Human messages of a run's input, and the run's context, also carry `sender_kind`
(`app/gateway/sender_kinds.py`): `person`, `host`, `stranger` (GitHub) or
`unknown`. Read anything but `person` as not a person's own words; a missing key
is a host note or a message from before the stamp. Forwarded Telegram text is
`person`, like pasted text. A repeat, a message given with a stored id and an edit
that changes no word keep the stored value or its absence, a stranger's also
through resume; a state write does too. Changed text under a stored id is
`unknown`, a stranger's stays `stranger`. An input that brings no new genuine
message runs for the sender of the last one after the merge. The key is
server-owned in message metadata and context.

## Development Workflow

### Test-Driven Development (TDD) — MANDATORY

**Every new feature or bug fix MUST be accompanied by unit tests. No exceptions.**

- Write tests in `backend/tests/` following the existing naming convention `test_<feature>.py`
- Follow [focused verification](../CONTRIBUTING.md#testing) before publishing.
- Tests must pass before a feature is considered complete
- For lightweight config/utility modules, prefer pure unit tests with no external dependencies
- If a module causes circular import issues in tests, add a `sys.modules` mock in `tests/conftest.py` (see existing example for `deerflow.subagents.executor`)

```bash
# Focused regression
PYTHONPATH=. uv run --no-sync pytest tests/test_<feature>.py -q
```

Keep live tests opt-in via `DEER_FLOW_RUN_LIVE_TESTS=1`; guard POSIX-only
markers with `os.name` for Windows collection.

Jina logging tests use dummy keys; the Jina redirect regression runs offline via `httpx.MockTransport` and keeps POST across temporary redirects; InfoQuest connect/read timeout is 30s, separate from crawl timeouts (`tests/test_jina_client.py`, `tests/test_infoquest_http_timeout.py`).

### Running the Full Application

Run `make dev` from the repo root to start all services at `http://localhost:2026`.

**All startup modes:**

| | **Local Foreground** | **Local Daemon** | **Docker Dev** | **Docker Prod** |
|---|---|---|---|---|
| **Dev** | `./scripts/serve.sh --dev`<br/>`make dev` | `./scripts/serve.sh --dev --daemon`<br/>`make dev-daemon` | `./scripts/docker.sh start`<br/>`make docker-start` | — |
| **Prod** | `./scripts/serve.sh --prod`<br/>`make start` | `./scripts/serve.sh --prod --daemon`<br/>`make start-daemon` | — | `./scripts/deploy.sh`<br/>`make up` |

| Action | Local | Docker Dev | Docker Prod |
|---|---|---|---|
| **Stop** | `./scripts/serve.sh --stop`<br/>`make stop` | `./scripts/docker.sh stop`<br/>`make docker-stop` | `./scripts/deploy.sh down`<br/>`make down` |
| **Restart** | `./scripts/serve.sh --restart [flags]` | `./scripts/docker.sh restart` | — |

Per-service commands and the frontend's backend URL variables:
[details](docs/backend-guidance-details.md#running-backend-services-separately).

## Key Features

Recheck hits against the current transcript. [Search provider](extensions/sources/hartmesh-message-search/README.md).

### Web Search Recency

Optional `web_search` `time_range=day|week|month|year` mappings:
DDG → `d|w|m|y`; Brave → `pd|pw|pm|py`; Tavily/SearXNG → unchanged;
Sofya → unchanged in `freshness`; Serper → `qdr:d|w|m|y` in `tbs`.
Omission preserves request shape; Serper null also omits `tbs`. Image search is unchanged.
DDGS 9.14.1 recency uses only enabled Brave/DuckDuckGo/Yahoo engines honoring
`timelimit`: `auto`/`all` selects this set; drop incompatible engines and fall back
to this set if empty. Re-check on DDGS upgrades.

### Tavily Fetch

Title fallback: result URL, then request URL.

### File Upload

Outlines use ATX syntax (1–6 hashes, space/tab separator, ≤3 leading spaces), strip closing hashes and skip fenced code; closing markers use a linear suffix scan — never unanchored whitespace regex on unbounded headings.
- Endpoint: `POST /api/threads/{thread_id}/uploads`; PDF/PPTX/XLS(X)/DOCX via `markitdown`, one conversion worker per request; directories rejected, keeping uploads all-or-nothing; duplicate filenames in one request get `_N` suffixes.
- Legacy files live in `users/{user_id}/threads/{thread_id}/user-data/uploads`; IM passes `user_id`, HTTP/embedded resolves `get_effective_user_id()`; per-thread `upload-companions/` holds source mtime/ctime.
- Gateway HTTP uploads stage `.upload-*.part` files hidden from upload listings, agent context, and sandbox listings/searches; publication is atomic after size validation. Startup sweep keeps lone `.part` files under 24h (possibly in flight on another replica); `st_nlink > 1` means a published alias, removed at any age so the multi-link check can still replace the file.
- Managed chats use operation-scoped `ChatStoragePaths` after fresh owning-loop role/grant/root admission; paths hold no authority. NoUser is text-only with no legacy directories or personal/Shared/ACP binds. Instance Home authority stays separate. See [Space adapters](packages/harness/deerflow/spaces/AGENTS.md) and [HTTP file lifecycle](app/gateway/routers/AGENTS.md).
- File effects use ContextVar-preserving `run_file_io` and drain cancellation. Non-mounted uploads use `acquire_async` plus offloaded read/sync; mounted uploads skip acquire/sync. AIO remote/provisioner requires accurate `sandbox.thread_data_mounts: true`, otherwise detection remains automatic. Host bridge waits cannot block its owning loop or the bounded file-I/O pool; shutdown drains runs/provider/host before storage/SQL.
- `UploadsMiddleware` caps titles at 200 characters and previews at 2000 including markers. Titles use `original_user_content`; attachment-only titles use a sanitized bounded filename or count.

See [docs/FILE_UPLOAD.md](docs/FILE_UPLOAD.md) for details.

### Plan Mode

`config.configurable.is_plan_mode=True` enables TodoList `write_todos` for
multi-step tasks: one `in_progress` task, real-time updates. See
[usage](docs/plan_mode_usage.md).

### Run Interaction Policy

Interaction-sensitive changes must follow [policy](docs/RUN_INTERACTION_POLICY.md).

### Context Summarization

Automatic conversation summarization when approaching token limits, configured
under the `summarization` key in `config.yaml` (triggers: tokens, messages, or
fraction of max input); recent messages are kept while older ones are summarized.
- Manual compaction uses `POST /api/threads/{id}/compact`, reuses the same `DeerFlowSummarizationMiddleware`, writes a new checkpoint with updated `messages`/`summary_text`, and bumps only those channel versions. The route uses the shared `reserve_checkpoint_write()` boundary (also used by manual state updates); its short-lived `checkpoint_write` operation shares the durable active-thread uniqueness constraint with run admission, preventing worker-local and cross-worker checkpoint-write races.
- Cache only first-candidate no-ops; never suppress primary retries with fallback results. See [reuse and telemetry](docs/summarization.md#reuse-and-telemetry) for cache and counter contracts.

See [docs/summarization.md](docs/summarization.md) for details.

### Vision Support

For models with `supports_vision: true`: `ViewImageMiddleware` processes images and adds `view_image_tool`. Images reach the model as base64 in a hidden message carrying a reserved ID prefix plus a server-owned metadata marker (Gateway strips the marker from untrusted input; the middleware requires both to recognize its own message). The injection happens inside `wrap_model_call`, so payloads never enter graph state — checkpoints keep only lightweight `viewed_images` metadata, and client-chosen IDs survive; the middleware also sweeps its own message out of every request before rebuilding it, so a payload stranded in an older checkpoint by an interrupted run stops being resent.

## Code Style

- Uses `ruff` for linting and formatting
- Line length: 240 characters
- Python 3.12+ with type hints
- Double quotes, space indentation

## Documentation

Detailed backend documentation lives in `docs/`; [details](docs/backend-guidance-details.md#documentation)
lists the main guides.

Installed Office presentations live in `extensions/sources/hartmesh-office-preview`.
Projectors stream OOXML into passive views. Shared formulas translate A1 references per sheet and retain cached results.
Historical report compatibility is installed from `extensions/sources/hartmesh-legacy-report`;
the generic host owns authorization, limits, source SHA and drained I/O.

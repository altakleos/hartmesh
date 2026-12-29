# Gateway guidance details

Detail moved out of `app/gateway/AGENTS.md` and `app/gateway/routers/AGENTS.md` so the Gateway guidance chains stay within the budgets in `scripts/check_agent_guidance.py`. These rules still apply; those guides link each section.

## Conversation access

`conversation_access.py` grants the opt-in read-only tool only for explicit
`conversation_references` with effective `runs:read`; never infer grants from
messages or checkpoints. Pass the callback through `RunContext`, not serialized
config, and let the worker inject and clear it. `conversation_reader.py` shares
HTTP transcript visibility/pagination without a Request; callers own authorization.
Exclude non-text/internal content. `RunCreateRequest` lifts SDK-compatible
`context.conversation_references` into its top-level field before validation,
then removes it from context; supplying both is 422. This shares bounds/error
locations and keeps `merge_run_context_overrides` clear. Admission and
`/api/features` use `conversation_references_enabled()` as the sole configured
predicate.

An interactive personal lead can also receive file discovery and import for its
explicit references. Bind the live session account, source and destination
incarnations, and run lifetime in `conversation_file_tools.py`. Discovery reads
terminal delivery receipts, checks export authority, and returns a bounded page
with a cursor that can resume within one answer. Import uses the existing
attachment writer and repeats authorization and presentation checks before
publishing. Keep `imported_files` server-owned on external messages and state
updates. Custom, employee, helper and background runs retain their existing tools.

## Health and readiness

FastAPI listens on 8001. `GET /health` is liveness; `GET /health/ready` concurrently
probes startup snapshots of ORM, checkpointer/Store and stream bridge
(`StreamBridge.ping()`) under one deadline and per-kind gates. Unreachable or
unresolved gating backends return 503; `memory` reports `not_configured`;
provisioner `/health` is report-only. See `health.py`. `GATEWAY_ENABLE_DOCS=false`
disables `/docs`, `/redoc` and `/openapi.json`.

## Browser transport and credentials

Seat release deletes personal service connections and all pending sign-ins for the account under the existing person lock. Open each cancellable credential through the borrowed account writer. Send provider cancellations only after commit and count confirmations in the operator result.

CORS defaults to same-origin behind nginx on 2026. Split-origin and port-forwarded
browser clients must set exact `GATEWAY_CORS_ORIGINS`, shared by `CORSMiddleware`
and `CSRFMiddleware`. Expose `Content-Location` through `CORS_EXPOSED_HEADERS`
(`csrf_middleware.py`): run-creating routes put the run ID there, and the LangGraph
SDK uses only that header for run metadata. Without exposure, JS cannot read it,
breaking `useStream.onCreated` and thread-gated actions.

Browser sessions belong to `app.gateway.auth.session_cookie`. Login's `remember_me`
flag never stores passwords. `SessionCookiePolicy` persists `HttpOnly access_token`
only for HTTPS/trusted-forwarded HTTPS, direct-host localhost HTTP, or explicit
operator opt-in; public HTTP otherwise uses session cookies. Session creators set
final `max_age` on `request.state`; CSRF mirrors it across login, password changes
and OIDC callbacks. A small `HttpOnly` preference cookie preserves the choice.
Logout clears auth cookies and suppresses CSRF re-issue.

OIDC redirects retain existing endpoint query bytes (RFC 6749 section 3.1).
Malformed IdP bodies raise `OIDCError` (502/`sso_failed`).
`tests/test_oidc_auth.py` pins query, state-cookie, nonce and PKCE agreement.

Personal Access Tokens (`app.gateway.auth.pat`, `Authorization: Bearer dfp_...`) run as their owning user: an invalid Bearer is a hard 401 with no cookie fallback, which keeps `CSRFMiddleware`'s Bearer skip safe (origin checks still run). Scopes narrow within the allowlisted threads/runs/projects routes (including `POST /api/threads/{id}/move`); every other authenticated route 403s PAT callers (admin included). PAT management and `/change-password` require session auth; only SHA-256 digests are stored (`0017`).

## Thread project membership

Thread→project membership is written by thread creation (`POST /api/threads` with
a validated `project_id`), branch creation (the new row inherits the source
thread's project; an archived/deleted project degrades the branch to unassigned
instead of failing), and explicit moves (`POST /api/threads/{id}/move`); run
admission never modifies membership; it only pins the resolved project context
read-only into the run context. The server-reserved `deerflow_project_id`
metadata key is a read-only exposure of the `threads_meta.project_id` column and
is stripped from client writes.

## Localhost persistence

Localhost persistence deliberately reads the direct request `Host` and ignores `Forwarded` / `X-Forwarded-Host`. Scheme and auth-origin reconstruction still consume forwarding headers. The bundled nginx sets `X-Forwarded-Proto`, but preserves an upstream HTTPS value and does not overwrite every forwarded header, so the outer trusted proxy must replace or strip client-supplied forwarding headers before traffic reaches DeerFlow.

## Standalone LangGraph Studio

Standalone local LangGraph Studio is recognized only through the upstream
`Auth.types.StudioUser` principal type, never by its reusable identity string.
The type is resolved once at import; an older SDK without it degrades to normal
owner scoping.
For that principal's assistant reads/searches, `langgraph_auth.add_owner_filter`
selects genuine server-registered assistants plus assistants owned by Studio;
all other resources remain owner-scoped. Assistant create/update handlers make
both `user_id` and `created_by=user` server-owned, because LangGraph gives
`created_by=system` privileged ownership semantics during run creation. The
custom application module in `langgraph_studio.py` is imported before the
locked in-memory runtime lifespan. At that pre-runtime boundary it derives
genuine system assistant IDs from the CLI-provided graph registry, removes
their persisted active/version rows so graph registration recreates them, and
demotes every other legacy `created_by=system` marker in both active assistants
and version history. This must happen before runtime 0.30.0 loads and purges
system-marked rows; a user application lifespan is too late. LangGraph executes
this file-backed custom app without first registering its module in
`sys.modules`; keep its annotations eager so dataclass processing remains
compatible with that loader, and preserve the direct file-loader regression
test. An empty graph registry or absent persistence file is a no-op, while
persistence parse/write errors fail startup closed. The harness requires
in-memory runtime 0.30.0 or newer, and a persisted store containing no
expected registered assistant row emits a drift warning so changes to
LangGraph's internal persistence contract are observable. With current
create/update writes and all legacy versions sanitized, ordinary
owner-scoped assistant version selection remains enabled.

## Thread identifiers

Thread identifiers use the shared `deerflow.utils.thread_id` contract
`^[A-Za-z0-9_-]{1,64}$`. Caller-provided opaque IDs remain supported; UUIDs
are generated only for `None`, while explicit empty strings fail validation.
Gateway creation and state-producing request boundaries, embedded-client
entry points, filesystem/upload/event-store consumers, scheduled launches,
and the standalone Provisioner enforce the same contract before persistence
or workspace initialization. Route-addressable legacy IDs remain accepted by
pure reads and cleanup/control endpoints; deleting one best-effort removes
metadata and checkpoints but skips local filesystem cleanup, so the raw value
is never interpolated into a host path. New runs, workspace/sandbox
operations, and other state-producing mutations remain blocked.

## Message feed seq

**Message feed seq** (#4666): streaming `values` frames, `GET
/threads/{id}/state`, and `POST /threads/{id}/history` stamp serialized
messages with `additional_kwargs.deerflow_seq` so clients can place
checkpoint-kept messages against the paged feed; the REST reads resolve the
store via `threads.py::_optional_run_event_store` (a feed-less deployment
still reads threads), and `services.py::normalize_input` strips the
server-owned key from client input (#4380). Mechanism and identity rule:
`packages/harness/deerflow/runtime/AGENTS.md`.

## GitHub webhook deliveries

Recognized events include `ping`, `issues`, `issue_comment`, `pull_request`, `pull_request_review`, and `pull_request_review_comment`; unknown events return 200 with `handled=false`. Fan-out runtime failures return 503, keeping the delivery recorded as failed for manual/API/scripted redelivery (GitHub does not automatically retry any failed delivery, 5xx included); permanent/non-retryable conditions such as `channels.github.enabled: false`, unknown events, malformed payloads, or unavailable channel service return 200 with a skipped/handled response.

## Route and skill-listing authorization

`authz.authorize_model_use` shares the `model:use` decision between model details
and follow-up suggestions, including the factory's first configured model when
the caller omits `model_name`. Suggestions check admission before their
best-effort LLM error handler: explicit denies return 403 without invoking the
model, while provider failures honor `authorization.fail_closed`.

`authz.py::resolve_route_permissions()` is shared by HTTP, decorator-only auth, and Live Browser WebSocket admission. It evaluates full `resource:action` targets; provider errors follow `authorization.fail_closed`, while disabled authorization preserves legacy permissions. Trusted transactional callers may pass a provider captured with `prepared_config` before acquiring their writer; this avoids cold provider construction under SQL locks. They must still recheck current principal and configuration at the final authority boundary. Owner/admin checks stay separate. Live requires `threads:write` with `is_internal=False` after login/Origin checks; denial closes 4403 and setup errors close 4501. Admission is connection-scoped. On disconnect, Live drains owned `stop_screencast()` cleanup before releasing the session lease. Tests: `test_authorization_route_permissions.py`, `test_browser_readonly_security.py`, `test_auth.py`, `test_auth_middleware.py`.

Skill listing authorization mirrors the models pattern: `routers/skills.py` routes resolve `(provider, principal)` through `authz.py::resolve_skill_authorization()` — a thin sibling of `resolve_model_authorization`, both delegating to the shared `_resolve_route_scoped_authorization` core — and the shared `_filter_visible_skills` helper filters the user-scoped catalog (public + caller's custom skills) through `filter_resources(principal, "skill", ...)` by name. Three user-facing surfaces apply it: `GET /api/skills` (the frontend skill list / slash-command autocomplete), `GET /api/skills/custom`, and `GET /api/skills/{name}` — the detail endpoint returns the standard 404 for an invisible skill so it cannot become an existence oracle the filtered list closed (`get_model`'s 403 is an execution decision via `authorize("model", "use")`, which has no skills equivalent in this layer). Anonymous callers are unfiltered (mirroring `list_models`), and provider resolution/decision errors follow `authorization.fail_closed` (fail-closed → empty listing / 404, fail-open → full listing). Skill management endpoints (`install`/`upload`/`reload`/custom-skill CRUD) stay `require_admin_user`-gated, and runtime activation authorization is a separate layer. The built-in RBAC provider maps this to the per-role `skills` policy key. Tests: `tests/test_skills_listing_authorization.py`.

## Skill archives and skill history

Skill archive upload copies (`_copy_uploaded_skill_archive`) report the original
size-limit or read error when temporary cleanup or its warning log fails.
Successful copies still return the uploaded bytes unchanged. The upload route's
`finally` discards that archive through the same helper before closing the
multipart form. Form close is suppressed, so a close, cleanup, or warning
failure cannot turn a successful install into a 500, replace an install
error, or skip the discard. Coverage: `tests/test_skill_archive_upload_cleanup.py`.

Custom-skill edit, delete and rollback hold the owning root's process mutex and
`.custom.mutation.lock` sidecar across predecessor read, storage mutation and
history append. Peer Gateway processes sharing that root must use this same
critical section to preserve history ordering. Keep the sidecar distinct from
the nested projection lock, retain it across requests, and acquire/release both
off-loop inside the drained worker. Unrelated users retain independent locks;
external filesystem writers do not participate in this history guarantee.

## Work activation and stop dispatch

Work activation uses `start_run` with host-only attempt capability and stable run
idempotency. Require agents read/write, runs create, access and an existing
bound conversation; request bodies convey no authority.
The route delegates orchestration to `gateway.work_execution.activate_work`;
trusted in-process callers check their human owner's ceilings first and use the
same binding/replay admission. `activate_work_run` retains launch/cancellation
ownership and the shared `ACTIVATION_MESSAGE`.
Trusted callers can compose a borrowed-writer `admission` guard for fresh
reservations. The host checks it before writes and before commit; exact replay
retains the original promise. `activation_receipt` is read-only and does not
treat an unresolved runless reservation as completed run admission.
Manager edits/cancellation of unresolved Work additionally require runs cancel and
retry the persisted exact stop intent. Human-input replies never invoke activation.
`dispatch_work_stop` reports pending/requested/settled for the original attempt,
rechecking stop authority and captured thread/run guards after host reads. Only
authoritative Work settlement ends follow-up; no-run and host ACKs do not.
Trusted callers may supply `before_dispatch` to qualify caller custody with the
immutable original attempt after host reads. It cannot replace the target; final
request ceilings and host identity checks still follow it.

## Console usage of legacy rows

Console usage attributes legacy rows without a per-model usage map to
`model_name`, including their recorded `total_input_tokens`. Accumulate those
inputs with newer usage buckets for the same model; do not infer cache hits.
A counter that does not coerce to an integer contributes zero tokens instead
of aborting the request, and non-finite pricing leaves that model's cost
unreported; rows whose counters are all unusable still fall back to run-level
totals. Regression coverage lives in `tests/test_console_router.py`.

## Managed-model discovery and import

Managed-model `/discover` and `/import` require administrator access before
reading credentials or making outbound requests. Discovery is read-only and
bounded (20 seconds, 2 MiB, 2,000 IDs/20 pages); it never follows redirects
and requests identity encoding, rejecting compressed bodies before decoding.
Import probes each new profile, saves through the drained writer, and atomically
deduplicates retries without changing existing disabled profiles. Saved-key reuse
requires matching connection and revision, checked again under the write lock
after probing (409 on change); provider errors remain redacted. On a
tenant-written deployment save (unless switched off), test, discover and import
pass `_require_allowed_endpoint` for a custom address (422 `endpoint_not_public`).

## Agent-scoped memory routes

Agent-scoped memory routes take `agent_name` and validate it with
`AGENT_NAME_PATTERN`; the backend must also declare
`supports_agent_scoped_management` or the route answers 501. The two routes that
create the scope — `POST /memory/facts` and `POST /memory/import` — additionally
reject Windows reserved device names through `windows_incompatible_segment()`.
The scope is a host directory (`agents/{name}/facts`), so the character class
alone let the first write fail with `FileNotFoundError` and answer 500. Keep
reads and deletes permissive: a scope an older release stored under a reserved
name must stay exportable and clearable. Tests: `test_memory_router.py`.

## Memory and extension shutdown

Memory shutdown: resolve hot-reloaded config/backend off-loop in the best-effort
handler; malformed edits must not abort teardown. Drain runs, suspend detached
observations, look up instance memory, then flush/close, in one `await_drained`
(`_shutdown_runs_and_memory`); cancellation waits for owned workers. Neither
an overrun of the runs' grace nor a drain error holds the flush up; the runtime's
exit awaits the rest of that same drain, then closes storage. Host close has no timeout:
`close()` must be quick or internally bounded. Fit close, flush timeout and other
hooks within pod grace. Drain extension `stop_services()` across cancellation
before later resources unwind; each `stop()` has a 30s `asyncio.timeout`.

## Run delivery receipts

**Run delivery receipts**: the worker derives delivery requirements from the
run's workspace snapshots rather than a client request option (files
created/modified under `/mnt/user-data/outputs`, minus internal
process-feedback exclusions) and idempotently persists a run-scoped
`run.delivery` receipt before the terminal run status; missing or
unverifiable `present_files` coverage downgrades the run to error, while runs
without changed outputs keep ordinary chat behavior. Journal mechanics
(callback attribution, receipt idempotency and retries, orphan recovery):
`packages/harness/deerflow/runtime/AGENTS.md`. Multi-worker deployments
require `run_events.backend: db` for shared, ordered delivery events; the
startup gate rejects memory/JSONL event stores when `GATEWAY_WORKERS > 1`
or `deployment.multi_instance: true`.

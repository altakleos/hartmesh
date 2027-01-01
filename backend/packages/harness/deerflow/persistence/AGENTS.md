# Persistence lifecycle

Store [sign-in and account evidence](../../../../docs/account-continuity.md)
with credentials on the same locked row. Replace it on installation,
preserve only matching evidence on renewal or rewrap, and omit it from exports.

Count `enabled` and `running` tasks across origins. Lock the owner before the
task for creation and reactivation. Host restoration bypasses the limit.

Ordinary thread storage cutover is offline. Startup checks raw mixed-case
leaves and qualifies fresh volumes. Keep mounted buckets independent of their
parent's qualification. Preflight all selected renames, database ownership and
live run leases before moving any files. The operator confirms that sandbox
leases are drained and all writers have stopped. Managed conversation roots
follow their own storage contract. See the [upgrade guide](../../../../docs/THREAD_STORAGE_UPGRADE.md).

`readers.reader_session` owns a read session: the body stays cancellable and
`finally` drains close across repeated cancellation before returning its owner.
Use it for owned eligibility/account/connection/instance reads. Borrowed
transactions and writers keep their existing lifetimes; never close a borrowed
session through this helper. Actual held-close tests cover SQLite/PostgreSQL.

`init_engine`/`init_engine_from_config` preserve normal bootstrap by default.
Operator callers may use `existing_only=True` to prohibit directory/database/
schema creation, bootstrap and migration stamping. `read_only=True` also implies
existing-only; SQLite uses an existing-file URI without immutable mode so live
WAL data remains visible, and PostgreSQL pins read-only behavior on every
connection while preserving configured search_path. Keep foreign keys and busy
timeouts; these modes must not change journal settings. Dispose a partially
initialized engine on failure or cancellation. A multi-query status snapshot
still needs a real SQLite transaction or PostgreSQL REPEATABLE READ READ ONLY.

`memory_clearings.py` keeps when a person's memory was cleared and how its name is
numbered, and the names of private instances deleted with an account. A custom agent's
row must exist before anything is written under its name (`names(write=True)`), or
clearing everything would miss it; a read leaves no row;
a custom agent's deletion takes its items along (`renews`, `forget_agent`);
`agent_instances/memory_marks.py` how far a synth learned a conversation. Their
times only go up, decided in the upsert. A
column that is compared as a time uses `clock.UtcDateTime`.

`memory_items.py` keeps the items of memories, one row each, for people, synths and
what a person has with a synth. Name a memory
with `of_bot`, `of_person` or `of_person_with`, call `lock` before a write, and never
write a row another way: the revisions decide who is refused. The module gives the
order of locks. A write that names people holds their accounts (`hold_accounts`) before the
synth, and a deleted account's name is left out; removing an account takes it out of what
is stored (`take_out_person`). `count_use` changes no revision and takes no memory's lock; hand it
to `memory_uses.NOTES`, which writes behind the reader and may lose a note.
`memory_learned.py` stores what a learning step read, in one change through these functions.
An item's `words` are as private as its text and change with it: every write of a text goes
through `_with_words`, which cuts a few ordinary texts and empties the rest. A change of many
steps, as learning is, cuts no more than one: its `Held` has the `cuts` that are left. A reader that finds
items without the words of its `relevance.cutter()` cuts them for itself and calls
`memory_words.store_behind`; never store them in the path of a run's start.

`memory_item_vectors` holds private data derived from the current text. Lock the
item before writing its vector and check that its text still matches. A text
change removes the vector in the same transaction. An item deletion cascades.
Keep vectors out of logs, responses and downloads. The memory records the model
and revision of its last completed pass in `vectors_of` and `vectors_at`.
`memory_items.on_save` signals the Gateway worker after commit without handing
it any data. Only the worker updates the progress of a pass. A clear or import
resets progress in the transaction that changes the items.

`agents/memory/database_storage.py` puts people's memories in those rows behind
DeerMem's storage port. What it does with items as a synth's storage does is once in
`item_storage.py`. `reach.py` binds it for a reader (`read_by`): the person on a page sees
all of an item and types what they add, a run does not. A run is also bound to what
`reach.readable` lets it read; the storage refuses any other memory. Read several memories of a
person with `memory_items.read_all`, one statement. `kept_in_database` answers "files" until `PEOPLE_MOVED` is set,
so nothing builds it yet. Its code runs on threads: `database_pool.py` has engines and
threads of its own, refuses a call on an event loop and limits each (its docstring says
to what). It raises `MemoryUnavailable`, never with a database's words: those can quote
a row. Store only through `PeoplesMemories.write`, which refuses a deleted account and
holds any other; `empty` holds it and only takes away. A use is noted without. A clearing or import sets its time in its own transaction, so
`clear_recorded` and `import_recorded` record nothing for it (`records_clearings`).

A NUL never reaches the `runs` table. PostgreSQL refuses one in text, and keeps one
in JSON but then refuses each query that reads a field of it. Either left a run
unended and its conversation busy. Use `SpokenText` for a new text column that is
written with the end of a run, and `_safe_json` for JSON.
Without run leases, `RunManager` itself keeps trying to end each run it had to
fence (`_end_unended_runs`), with plain words of its own.

RunRepository's private `_borrowed_inflight` requires the caller's active
same-engine transaction, reads every pending/running row under a strict bound,
and never checks out or commits another session. Future creation times cannot
hide a foreign lease. The public RunStore remains unchanged.

`postgres_url.normalize_asyncpg_url` maps libpq `sslmode` to asyncpg `ssl`,
preserving modes and credentials. Reject conflicting/repeated SSL options and
unsupported `channel_binding`; never silently drop authentication requirements.
`DatabaseConfig.app_sqlalchemy_url` and test fixtures share it; synchronous
psycopg/checkpointer DSNs retain their libpq options.

Postgres bootstrap owns its session-scoped advisory lock until `pg_advisory_unlock` completes. Drain that unlock across host cancellation before leaving the SQLAlchemy connection context; repeated cancellation must not return a pooled session while it still holds the bootstrap mutex. Ordinary database errors remain best-effort and are logged.

Acquire that lock by polling `pg_try_advisory_lock`, never with a blocking `pg_advisory_lock`: the app engine's asyncpg `command_timeout` bounds every statement, so a blocking acquire fails a second instance's startup whenever a peer's migration outlasts it.

`init_engine` auto-creates a Postgres database only on SQLSTATE `3D000`. Missing relations, columns and roles also "do not exist"; a `CREATE DATABASE` retry would mask them.

When `database.postgres_schema` is configured, both async ORM connections and the synchronous SQLAlchemy connections used by DB-backed custom agents and managed subagents must use the same `search_path`; preserve this invariant when adding another persistence entry point.

Every JSON column write goes through `dumps_json_safe` (`json_compat.py`): non-finite floats normalize to `None` because PostgreSQL jsonb rejects the bare `NaN`/`Infinity` token (SQLite would silently accept it). The shared async engine, sync agent-storage engine, and sync skill-mutation engine wire it on both SQLite and PostgreSQL; keep new JSON-writing persistence entry points on it too.

SQLite starts take turns on `<database>.schema-lock` (`_sqlite_file_lock`), for the schema step only; schema work outside it can stamp a second revision row. No lock file in memory; never delete it. `tests/test_sqlite_first_start.py`.

Alembic stamp/upgrade workers started inside `bootstrap_schema()` remain owned by the bootstrap critical section until the worker finishes. Drain those `asyncio.to_thread()` calls across host cancellation before releasing the in-process SQLite bootstrap lock or PostgreSQL advisory lock; otherwise another bootstrap can overlap a still-running migration worker.

Scheduler timeouts and completion callbacks use `complete_run(..., only_if_active=True)` under the parent-first lock: the first terminal outcome and parent accounting persist across late callbacks. Do not rely on process-local timeout memory for this fence.

`list_inflight_by_metadata` is an operator-tool observation only; it owns no run.

`RunRepository.get` resolves AUTO/raw owner at entry, then owns the complete SQL
query, mapping and session exit through cancellation. Do not release the caller's
scope while a native cursor is active. Terminal retries start only after that
read settles; logical attempt deadlines do not shorten required cleanup. Preserve
explicit None, raw owner filtering and ordinary results/errors. Driver tests
prove independent UPDATE/COMMIT/readback and cursor closure: DELETE can retain a
read lock after cancellation; production WAL's successful writer is a distinct
control, not evidence of the same lock failure.

`create_thread_operation_atomic` fails closed on a run's ownership: an omitted or
`None` owner is the request user, and without one it raises. A non-run reservation
keeps upstream's (#7619) explicit-`None` ownerless row, which legacy ownerless
history seeding needs (`tests/test_run_admission_owner_fail_closed.py`).

On SQLite, `BEGIN IMMEDIATE` takes the database-wide write lock, so every unrelated writer (run status, thread metadata, the scheduler) waits for the transaction and fails with `database is locked` after `busy_timeout` (30s). Do slow work such as document conversion before opening a locked transaction; lock only to revalidate and publish, as `ProjectDocumentRepository.publish_under_live_lock` does. `tests/test_project_document_tools.py::TestConversionSerialization` pins this.
Async engines on SQLite need `SQLITE_CONNECT_ARGS`: a cut-off write otherwise
keeps the write lock until Python collects its cursor.

## Batch lease recovery

Batch lease recovery includes paused parents only when they have expired active
items. Reconcile through the existing owner/expiry fence, then skip promotion and
claiming while paused. Preserve explicit retry/resume and terminal projection;
`tests/test_paused_batch_lease_recovery.py` covers HTTP, restart and export, and
`test_batch_lease_lifecycle.py` covers a concurrent renewal.

The ordinary worker claims only object specs without a `scope` key. Filter in
SQL before follow-up limits, lease recovery and dependency updates. A present
JSON null or an unrecognised spec is read-only. Startup pages candidate IDs
and checks the full versioned scope and current promise under a writer lock.
It cancels unfinished items and expires the continuation fence atomically.
Account offboarding and conversation deletion retain their explicit teardown
authority. See `tests/test_batch_scope_repository.py`.

## Unique-key upserts

A repository method that creates or updates a row by a unique key must survive two first writers: both can miss the SELECT, and the later INSERT raises `IntegrityError`, a 500 for the caller. Use a dialect `on_conflict_do_update` when every key column is non-null, or retry the select-then-write after rolling back the session, as `ChannelConnectionRepository.upsert_connection` / `set_thread_id` and `FeedbackRepository.upsert` do. Feedback keeps the retry because `user_id` is nullable and a NULL key never conflicts, so ON CONFLICT would stop updating the NULL-user row.

## JSON integer filters

Stored JSON integers are not bounded by the signed-64-bit filter input contract.
SQLite predicates must check the extracted SQL value's `typeof`, not only JSON
`json_type`, to exclude oversized integers decoded as REAL. PostgreSQL predicates
compare integer text (including `-0` for zero) without casting arbitrary stored
numbers to BIGINT or NUMERIC. Preserve integer/float/boolean/string distinctions.
`tests/test_json_integer_matching.py` exercises both dialects; PostgreSQL opts in
with `DEERFLOW_TEST_POSTGRES_URL` and uses connection-local temporary tables.
## Where a conversation begins

`thread_meta/beginning.py`: a conversation is at least as old as anything it holds.
`conversation_began` answers it (`began_at`, else `created_at`; no row: 1970, old).
`began_as` is `branch`, `side_chat`, `launch` or empty. A new way to put earlier text
into a conversation records it in the same transaction, or before the text is given:

- branch: the source's; continued from a shared copy: `branch`, the source's while the
  copy is shared, else 1970;
- side chat (`deerflow_sidecar`): the parent's if the person may use it, else 1970,
  with nothing in the answer telling which. Taken again at every run, because each
  question carries the parent's words;
- `read_conversation` and the attachment tools: the earlier of the two
  (`take_beginning_of`); unwritten, nothing is given. A file of another
  conversation copied into a chat, a synth Home or an assignment: the same, without a
  row 1970, before the copy;
- a scheduled launch: the oldest of the texts it carries (prompt, goal, stop rule,
  "done when", standing notes), each since its `scheduled_tasks` moment: from when it
  counts, not a time of change, and no answer shows it. A text written in a
  conversation (`written_in=`) takes that conversation's beginning (notes: the
  oldest), one written in a task's form the time of writing; unchanged saves keep it.
  Empty or the task's `created_at`: it came with the task, so it is no newer than the
  task or the conversation in `origin_thread_id`. A new conversation is a `launch`
  there; an existing chat moves back to it;
- the schedule tool passes private instruction evidence separately on create
  and update. Under the task lock, keep sources and uncertainty with each
  unchanged instruction field and replace them for rewritten words. A task
  created on the page can receive these edits from its run chat. Its origin
  stays null. An authorized task copy keeps the matching prompt's evidence.
  Return sources privately through the tool delivery observer when a chat sees
  the instructions. A scheduled synth activation uses the internal delivery
  attached to the freshly admitted attempt. Keep evidence out of task views,
  model inputs and public launch parameters.
- words that reach somewhere else keep their age: a chat that is shown a task's texts
  takes it; a new task or assignment naming its source (`words_from`: a copy, a
  synth's suggestion) keeps it for texts that are the source's, compared by the
  host, trimmed (named `unaltered` and not shown to be: 1970); unaltered words
  that a web chat proposed take that chat's (`thread_id`, if the person reads it),
  as does an assignment confirmed in a chat app (`words_began`);
- a synth's assignment: when it was made; a timed one, its prompt and "done when"
  as above; one handed on (`derive`): `branch`, where the source conversation
  began, kept in `agent_work.began_at` in that transaction;
- a row written for a conversation that was there before it: `EARLIER` (1970). Every
  `create` of a row must say which it is.

`take_beginning` never moves a beginning forward and writes only a change. An ordinary run writes nothing.
No route, metadata or client sets or reads these columns.

## Scheduled-task lifecycle

Web notices accumulate under the task lock. Acknowledgment matches the owner,
task and exact notice ID. List status uses settled scheduled run history and the
sequence of failures without a run row. Old history creates no unread notices.

Launch failures and overlap requeues need the claim's lease owner and
`attempt_count`. Reclaims can change the count and keep the owner.

A `service_asks:` stop fails even a goal run. Retain its verdict.

Scheduled-task lifecycle rules live in one place each. `ScheduledTaskRepository.update` is the single reactivation choke point: any `status -> enabled` from a non-enabled row re-checks `end_condition_reached` after applying the same request's renewal fields and raises `ScheduledTaskLimitsExhausted` (HTTP/tool `limits_exhausted`). The same method moves `unmet_streak_after_seq` when `goal_objective`, `prompt` or `stop_condition` actually changes (`append_standing_note` too; Resume never), and `_unmet_streak` skips both rows at/below that boundary and goal-check failures (`finalization.CHECK_FAILURE_CODES`). A host pause marker (`is_host_pause_marker`) survives a manual trial on a paused task. A trial launched before a `once` task's run time is not that run: the parent keeps its status and `next_run_at` instead of the once outcome (`projection.once_run_still_scheduled`, applied at launch, in `finalize_occurrence` and in the launch repair). A manual `interval`/`cron` trial never advances `next_run_at`, even when it is already overdue (`scheduler.schedules.should_advance_schedule_cursor`, shared by the launch, finalization and launch-repair paths). The single-active-occurrence slot blocks the due scheduled run while the trial is active; after the trial finishes, the overdue occurrence remains claimable once, and its catch-up dispatch advances the cursor from the dispatch time. `tests/test_scheduler_manual_once_trial.py` pins both early trials and missed-slot catch-up for interval and cron tasks. `update_after_launch` clears the parent's dispatch lease only for a write with no occurrence row: an occurrence's launch write never owns it, so a lease there is a newer due-task claim. A task is finished (`completed` by `max_runs`/`end_at`) only by `finalize_occurrence` or `finish_task_at_end_condition` (both in `scheduled_task_runs/finalization.py`), which report `task_stopped`/`task_paused`/`task_finished` to the finalization observer on a live -> paused/finished transition only, inside the caller's transaction; `test_no_inline_end_condition_completion` fails on any other `status = "completed"` in the two repositories. `finalize_occurrence` also takes the durable run's `stop_reason`: a non-goal `success` run that carries one ends `failed` with words from `finalization.STOPPED_EARLY_ERRORS`. The completion hook, `reconcile_terminal_runs` and `_finalize_recovered` all pass it, so one run row gets one outcome. The scheduler's observer (`ScheduledTaskService._on_finalization`) is always installed and writes `scheduled_task_events` rows for the originating chat in that transaction; its lookups fall back on bad stored data and only database errors propagate, because it runs inside batch recovery. Pausing a terminal task returns `"finished"`. `stop_condition` has its own column; only `ScheduledTaskService` composes it into the launched message (`scheduler/stop_rule.launch_prompt`), so never write it into `prompt`. REST and capability validation share `app/gateway/scheduled_task_validation.py`, and every error raised there, in `routers/scheduled_tasks.py` and in `scheduled_task_access.py` uses `scheduler_error(status, code, message, **params)` with a code listed in `contracts/scheduled_task_errors_contract.json` (request models declare types only, so value rules never become FastAPI list details).

The per-owner run cap `scheduler.max_concurrent_runs_per_user` is effective `min(per_user, max_concurrent_runs)` (0 = off) and is checked in `claim_queued_run` right after the global count, under the same budget lock. `list_queued_runs` ranks same-thread FIFO heads per owner (`ROW_NUMBER() OVER (PARTITION BY owner)`) and orders the batch by that rank, so the drain is owner-fair even with the cap off; owners at their cap drop out before the batch limit, and orphan rows (task deleted while queued) are never held back by the cap. Scheduled-task repository boundaries coerce serialized timestamps before SQL `DateTime` binding.

Recovery locks task/run pairs by task/run ID; restore `run_id`/`started_at`/errors before releasing claims. Bind takeover grants to candidate incarnation/revision; log unconfirmed publication without reauthorizing. Launch/failure/timeout writes lock parent first; queue timeout fails the occurrence and advances scheduled work. `stored_next_run_at` never raises (non-object specs included) and pauses the task; `run_once` isolates per-task failures.

Recover missed completion hooks from terminal runs only. Single nodes poll and clusters use leases. For running occurrences, pass durable status, error, stop reason and verdict to `finalize_occurrence`. On Goal success or unmet, `model_stream_interrupted` forces unmet even with stale or missing verdicts. Preserve settled outcomes. Omit interrupted replies from history summaries.

Expired-launch scans select candidates, not ownership. After taking the parent
and occurrence locks, recheck launch status and lease expiry before recovery.
A busy launch may have requeued and a manual trigger reclaimed the same row
while recovery waited; the new claim can have the same process owner. Preserve
its full row and execution-budget slot. A lease equal to scan time is still live;
missing or strictly older leases remain recoverable.

## MCP task notifications

`mcp_tasks/sql.py::claim_notification_work` never returns a row without a dispatch event. A pending snapshot whose condition resolved before delivery (tracking recovered, or an answered `input_required` prompt returned the task to `working`) is consumed at claim time: `notified_version` advances, the content fingerprint clears so an identical later event is recorded again, stale error/attempt/dispatch state clears, status returns to `none`, and the claim lease is released instead of launching an empty event. A legacy row left without a dispatch event is consumed only when nothing newer exists; a newer recorded event is rebuilt and claimed instead. Consumption is a conditional UPDATE fenced on the event version, notification phase and dispatch version the claim read, and on SQLite the claim itself is a conditional UPDATE fenced on those columns, the observed next attempt time and an absent or expired notification lease, so a concurrent newer event, a peer claim or a release/defer moving the next attempt (SQLite has no row locks) is never acknowledged, overwritten, returned twice or delivered ahead of its backoff. Coverage: `tests/test_mcp_task_repository.py` (resolved snapshot, legacy retry, expired-claim reclaim, identical-event recurrence, interleaved newer completion, two concurrent claims, a deferred backoff, legacy launching/dispatched with and without a newer completion).

## MCP control leases

`McpTaskRepository` retains upstream poll claims' eligibility-fenced UPDATE after candidate selection, so an interleaved cancellation or competing claim is not overwritten. Cancel claims reserve the SQLite writer before SELECT; `FOR UPDATE SKIP LOCKED` alone does not serialize SQLite readers. Renewal is one owner/token/phase/expiry-fenced UPDATE and changes only lease expiry, explicitly preserving the ORM `updated_at` column. A stale generation, expired lease, terminal task or changed cancellation phase cannot renew. Keep local draining-row exclusions before LIMIT. See [control-call leases](../../../../docs/mcp-control-leases.md).

## Run terminal authority and lease expiry

Run/thread creation returns committing identity snapshots; Runs mint epochs.
Takeover/peer replacement/delete revoke; same-owner finalizers remain open.
Lock order: local Thread → optional Change Clock → optional Extension fence →
SQL Thread → RunRow (held through Event commit); never acquire Clock afterward.
The INSERT trigger takes the shared cutover lock last; offline activation takes
only its exclusive counterpart. Off-mode triggers take only the shared gate and
recheck policy, aborting on activation; retained-snapshot isolation fails closed.
Strict startup cannot downgrade durable policy.
[Offline cutover](../../../../../README.md#configuration).

`RunRepository.update_status(..., owner_worker_id=...)` and
`finalize_if_not_cancelled(..., owner_worker_id=...)` require that owner and a
live lease. Increment the change clock before taking the run row lock to retain
the existing clock/row lock order. PostgreSQL checks `clock_timestamp()` after
`SELECT FOR UPDATE`, rather than transaction-start `now()`; SQLite evaluates its
database clock in the conditional UPDATE after acquiring its writer lock.
`renew_lease` and legacy `update_lease` also reject expired existing leases and
already-expired target leases. `allow_interrupted=True` additionally permits
interrupted rows for the owning Worker's unfinished rollback; Manager requires
its own interrupted ACK and a rollback barrier before requesting it. Success/error
remain ineligible, and owner/live-lease conditions are identical. Atomic admission
returns immutable outcome snapshots of its committed claimed rows; a subsequent
interrupted -> error write must not mutate an earlier ACK (including in Memory).
Success returns only after transaction commit.
`update_run_completion(require_terminal=True, owner_worker_id=...)` requires the
exact terminal status/owner atomically and leaves outcome fields unchanged;
it cannot transition an active row. Metadata may arrive after the terminal lease
expires: it authorizes no execution or outcome transition, and Manager already
requires its own matching ACK. The owner/status predicate protects against a
changed row, but cannot distinguish deletion/recreation with the same run ID,
owner and outcome without a persistent generation. Third-party heartbeat stores
must implement these keyword contracts and atomic predicates, returning explicit
commit results; accepting `**kwargs` alone does not establish that guarantee.
For strict completion, explicitly declare both `require_terminal` and
`owner_worker_id`, or set `supports_terminal_completion_kwargs=True` on the class
defining `update_run_completion`. A flag-only child cannot opt in an inherited
method, and an override must declare its own opt-in. Manager skips unsupported
completion calls with a diagnostic before invoking the Store.
Unsupported owned calls fail closed; single-worker legacy calls remain supported.
These are scoped guards, not a generation
protocol covering every mutation. Contract/lock-wait tests live in
`tests/test_terminal_store_contract.py` (Postgres uses `TEST_POSTGRES_URI`).

## Extension execution fences

Migration 0047 owns `extension_execution_leases`. Public `ExecutionFence` carries
namespace/resource/holder/epoch, not authority: Gateway binds it to the current
plugin and user. SQL run admission and fenced cancellation take the run change
clock first, then lock the lease row and check the database clock after lock wait,
retaining that lock through commit. Unsupported stores fail closed. Fenced cancel
persists a request for the existing run owner; never fall back to local cancellation
when the extension generation is stale. Extension-owned state/quota/control logic
stays in its package. Tests: `test_extension_execution_fence.py` (PostgreSQL via
`DEERFLOW_TEST_WORKFLOW_POSTGRES`).

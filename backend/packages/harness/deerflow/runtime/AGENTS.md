### Checkpoint History Cache

Keep result origins at the checkpoint root, outside graph channels and
metadata. Only bind observations from the running server. Carry the selected
turn's evidence across branch creation, rollback and state updates. Rebuild
the active set from retained messages and summaries. Treat missing coverage
as uncertain. Never retry a tool because recording failed.

`instruction_history.py` tracks effective service instructions independently
of operational results. Use filtered model bindings, delivered searches and
forwarded helper reports only. Recheck retained fingerprints against current
[reviews](../../../../docs/TOOL_REVIEWS.md) without changing permission.
Keep producer coverage explicit across saved files, summaries and task
fields. Missing proof leaves an instruction gap independent of read gaps.

Lock registry/LRU/stats/lifecycle without awaits, saver I/O or copy callbacks.
Deep-copy writes/seeds on caller-thread ingest/read (async too): O(payload)
CPU/allocation per entry, O(N²) across N growing seeds. LRU bounds entries, not
bytes/scan cost; profile before offload. Isolation:
`tests/test_checkpoint_cache_payload_isolation.py`.

Redis read/write records require tuple/list triples and string task/channel IDs;
skip bad ingests, rebuild bad reads. Bind sync/async target/ancestor hits to the
requested channel; seeds/values stay opaque. Warnings are best-effort: handler
errors preserve cache fallbacks and valid neighbors, including Redis outages/purge.
Escape literal stems for SCAN; recheck byte/string keys before UNLINK. Preserve
namespace/thread bounds, cursor iteration and outage/TTL fallback.

`OwnedCheckpointSaver` finishes a SQLite write before a cancellation goes on: cut
off, it would hold the database's write lock until the next checkpoint
(`tests/test_checkpointer_cancelled_write.py`). Write through the facade. Code on
the source saver's `conn` holds `saver.lock`, which rolls back on an error.

### Run Admission

Goal operation observation preserves producer artifacts when normalizing checkpoint results; page titles never establish failure.

Interactive Queue/Steer inputs belong to the existing RunStore row. Accept only
owner-bound input; acknowledge Steer after a durable graph receipt. Queue dispatch
uses ordinary AgentRuns admission after the old worker finalizes. A child can
report success before its terminal write or while it still holds the thread.
Wait for that child and check the final outcome before claiming the next item.
Never retry a busy-thread conflict automatically. Steer releases
a native `task()` wait without marking the child completed; the same executor
owns cooperative pause, timeout and cancellation. A steer withdrawn before
delivery resumes the children it paused, except those a delivered steer still
holds. Only direct-user input exposes
current-work control. Replan after provider and token guards, before
recording planned actions, and charge completed children first. The next hook
runs the check (`steer_replan_slot.py`): a hook of its own would use up
`recursion_limit`. Recheck outside extensions
before dispatch. Discarded replies retain their billed tokens and release only
their own live delegation reservations. Preserve explicit questions and approval
cards for the person to answer.
A task finishing after Steer charges usage to its dispatch `AIMessage` when its
receipt is delivered (newest `AIMessage` if compacted); budgets read only those.
On restart retain unapplied text for explicit retry; never replay side effects
automatically. Regressions: `test_run_inputs.py`, `test_run_input_graph.py`.
Direct interactive synth web turns accept only their requester's Queue. Open
the capability from trusted Gateway admission. Keep Steer and its middleware
outside these turns. Autonomous, scheduled, webhook and output-captured work
remain ineligible. File delivery commits the resolved child input with its
parent receipt under the live child's ownership before graph entry. A terminal
unpublished child permits an explicit retry with the same private bytes.

Before each queue dispatch, and again once the child Run holds the thread, an
unanswered question (or an unreadable checkpoint) pauses the queue. Close that
unstarted Run with `RunManager.close_unstarted` and retire its key through
`defer_unstarted_input`, before anything reads the message as a reply.

Queue dispatch skips only `InputCancelled` raised by the store's atomic claim
before Run admission. Do not infer cancellation from a stale read or exception
text; other admission errors and uncertain outcomes still stop dispatch for
explicit reconciliation. Child Run wait failures still stop the queue.

Run admission and assembly publication serialize per thread across Store I/O.
Keep registry locks short; heartbeat snapshots must not queue on an
admission gate. Preserve same-thread publication visibility, including reads of
preallocated run IDs. Details: [admission isolation](../../../../docs/runtime-guidance-details.md#deferred-terminal-commits-and-lease-ownership).

Past the admission hook, `_checked_before_run` calls `key_states.before_run`
(Gateway only) for overdue model key probes. It awaits one, shielded so Stop
never cancels a shared probe, only if the requested row and its unfiltered
stand-ins are all blocked, then re-merges `ctx.app_config` with
`apply_company_keys` (instance copies keep their skills). Never call `.result()` on
a probe future from the loop. Tests: `test_model_key_checks.py`, `test_model_key_check_runs.py`
(the waiting tests delay the probe's reply, so a run that skipped the await fails them).

### Stream Bridge Heartbeats

Strict channel proof reads opt into `RunManager`'s `require_store=True` plus
`raise_on_store_error=True`. Require configured authority before cache; cached
positives are not store-health probes. Map observed strict rows before cache
precedence, including page duplicates; malformed kwargs cannot become legacy
absence. Preserve ordinary and raise-only lifecycle semantics. Gateway protocol:
[contract](../../../../docs/channel-execution.md).

Optional SQL output seals use immutable generic receipts, exact status+receipt
confirmation and always-stored deep-frozen snapshots. Cached success is not proof;
new admissions discard caller evidence. Preserve ordinary/Memory defaults.
Opt-in capture owns the host graph UUID, canonical completed model callback,
actual input identity and committed event sequence before sealing status. Only
the direct `model` node of that graph is initially qualified; nested/auxiliary
callbacks, history IDs and multiple epochs never supply replacement text.
Capture journal quiescence stops producers, drains admitted SQL/progress and
freezes summaries before CAS. Source uncertainty fences locally and skips
status-only writes, goal clearing and completion hooks. Keep ordinary defaults.
Host-only startup decisions share `start_lock`; preserve frozen prestart outcomes
through the worker. Reclaim seals failed under the actual lease CAS; cancellation
requests and task absence do not prove cleanup. Resolve reuse before captured
replacement refusal. Unseen admission cleanup uses per-call registration evidence,
never a shared retry flag. Host-only `runs/capture_io.py` owns fresh finite leaves,
native iterators and cleanup; retirement grants no terminal proof. Preserve the
one Gateway deadline and exact original-record association. See
[output evidence](../../../../docs/RUN_OUTPUT_EVIDENCE.md).

Capture intent2 adds [terminal inventory](../../../../docs/RUN_OUTPUT_INVENTORY.md)
while receipts stay1. Seal status and both proofs in one CAS; no half-pair or
terminal retrofit. The actual assembly profile is independent of observer hashes.
Collect raw current presentation fragments and positive same-walk root facts;
historical state and provider tags supply no current handover. Cleanup invalidates
prior scans. Late cancellation uses the original-record host continuation and
exact completed action; a DTO cannot attest cleanup. Strict reads audit both
sources, reread both proofs/scope/status and refresh authority before ack.
Explicit document2 uses the trailing host `RunContext.qualify_output_view`
callback; the old storage-scope ABI and document1 bytes stay unchanged. Its
typed support object is not evidence: a run-bound lease freshly confirms the
original paths/owner/routing before publication and retires before scope exit.
Qualified no-view routing replaces no scan facts and never suppresses carriers
or grants file access. Model-only qualification must not acquire a sandbox;
Ordinary host `AgentExecution` uses admitted before/final Home scans instead of
the ordinary routing qualifier. Work and untyped execution claims refuse inventory
before preparation. A failed Home scan stays incomplete; it cannot mint no-view
or empty evidence. Non-captured instance execution keeps its existing behavior.

SQL terminal writes use `runs/terminal.py` and `RunRepository.finalize_owned`.
Read committed state before recovery; CAS the original change sequence, owner,
source status, cancellation action and current lease. Never recreate missing rows
or log raw persistence exceptions. A local error/fence is not durable confirmation.
Recovery preserves the executed outcome; it never mutates checkpoints. Keep staged
finalization leased and included in shutdown drainage until confirmation.
Register the complete SQL recovery attempt before I/O and retain it through ACK
publication. Late responses after fencing cannot restore status or terminal proof.
Live SQL workers own terminal settlement after cancellation; callers retain the
active durable fence through checkpoint and receipt drainage. Exhausted persistence
recovery may publish `run_state_unconfirmed` before END while the last lease remains
valid. Generic ownership loss or a durable fence rejection must not publish that
failure narrative onto a peer-owned stream. Recovery bounds,
operator restart and store capability rules: [terminal recovery](../../../../docs/TERMINAL_WRITE_RECOVERY.md).

MemoryRunStore's private recovery snapshot mirrors the complete borrowed SQL
inflight snapshot. Unsupported stores refuse recovery; the ordinary public
inflight API and lease-takeover semantics remain unchanged.

Observed Redis streams removed during replay yield `StreamGap` with empty bounds; initially empty streams still wait. After this gap, `/wait` refreshes store-only status and completes only for a terminal run with no retained stream.

Fenced Redis cleanup writes `<stream-key>:retired` with value `1` and a TTL of
two heartbeat intervals rounded up, at least 120 seconds, even when stream TTL
is disabled. Check it atomically with absence of stream and both producer keys.
The next generation's first append clears the marker. Keep the fake and real
Redis scripts aligned. Only successful runs guarantee metadata publication
before status, so peers can recognize those missing streams from older writers.

Memory stream cleanup retires the captured stream generation, clears its retained
payloads and wakes its Condition. Established readers emit one empty-bound
`StreamGap` and stop if replay is unfinished, including on bridge close. Fully
consumed terminal streams keep END, using the retired generation's tail offset;
readers never attach to a recreated stream. An unpublished stream without explicit
cleanup still heartbeats.
New readers that capture a generation but acquire its Condition only after
retirement always receive a gap, including cursor-less terminal reattachments.

Memory/Redis bridges keep startup-only `stream_bridge.heartbeat_interval_seconds`; explicit `subscribe(..., heartbeat_interval=...)` overrides it. Provider contexts drain owned cache/bridge/checkpointer/Store teardown across cancellation. `close_agent_stream()` shields close to completion: preserve counts, defer host cancellation, balance repeats, keep active errors, log attached close failures at callers, map close cancellation to failure, never time out.

Reconnect cursor parsing requires ASCII digits and must treat integer-conversion failures as malformed input. Redis cursors additionally require unsigned 64-bit components; use the same parser before sending a cursor to `XREAD` and when detecting replay gaps. Preserve malformed-cursor policy: memory replays retained events, Redis tails active streams and replays ended streams through `end`. `tests/test_stream_bridge.py` directly tests both parsers offline, including oversized sequences, Redis component overflow, non-ASCII digits, and valid uint64 boundaries; integration tests also exercise malformed cursors against real Redis.

### Redis Stream END Publication

Keep the producer-token check first, then END detection, then `XADD` in one Lua
script. Ordinary event publication checks only the stream tail (`XREVRANGE ...
COUNT 1`), so token streaming remains O(1) as retained history grows. END
publication checks the tail first. With `legacy_end_scan_enabled` (default true),
a non-END tail triggers a full retained-window scan even on first END; its
payload-byte cost blocks Redis. Disable only after old writers stop and legacy
buffers expire or are removed; restart all Gateways together. Disabled mode is
tail-only and cannot deduplicate an old mid-stream END. Do not add an unbounded boolean state key for
this fast path; cleanup, expiry, and a new producer generation would then need a
separate lifecycle contract. An unowned recovery END for a missing stream is a
successful no-op; a live owner's write retains its existing missing-buffer
`XADD` behavior. Test fakes must mirror the scan switch and both tail fast paths. Coverage: `tests/test_stream_bridge.py`.

### Withheld custom events

The worker never publishes DeerFlow's `llm_model_fallback` custom event, root or
subgraph, to the stream bridge (and so to replay), and never stores it
(`worker._WITHHELD_CUSTOM_EVENTS`, checked in the single-mode loop and in
`_publish_stream_item`). It names entries, which may be one model's other keys.
`llm_retry` and the final message are untouched. Tests:
`tests/test_worker_withholds_model_fallback.py`.

### Memory Stream Replay

After cleanup a valid cursor receives one empty-bounds gap without allocating a stream.
Each bridge's `is_replay_cursor` uses its own parser. Gateway uses that same
definition to select terminal gap frames on reconnect.

Memory publication snapshots the payload before allocating an event ID. Each
subscriber receives its own deep copy outside the stream Condition, so producer
reuse and reader edits cannot rewrite retained frames. Heartbeat/END sentinels
keep identity. `tests/test_memory_stream_payload_isolation.py` covers nested
payloads and Worker-to-Gateway SSE/reconnect metadata, including subgraphs.

Memory keeps the exact last evicted event ID as bounded per-run metadata. A
reconnect from that known predecessor replays all retained successors and END,
matching a live subscriber at the same position. Older or unverifiable evicted
cursors still emit `StreamGap`; Redis replay policy is unchanged. Coverage in
`tests/test_memory_stream_reconnect_boundary.py` includes the Gateway SSE consumer
with real ASGI requests and LangGraph SDK decoding.

### Checkpoint Channel Modes (`full` / `delta`)

The worker pins the last graph invocation's root checkpoint on the local run
record for the creating `/wait`. Follow Goal cleanup and interrupted title
writes only for that invocation. An interrupted edit can pin its replacement
only after restoring pending writes. Require the final terminal ACK on delivery.

Keep mode and delta snapshot cadence process-frozen; only the accessor graph
cache cap is hot-reloadable. Full-mode readers reject delta checkpoints.
Use `CheckpointStateAccessor` with the thread's effective schema for state reads
and mutations; preserve mode gates, parentage and pending writes. State replacement
uses `Overwrite`. Delta resume/rollback rewrites the current head rather than
forking; reject missing selected/head tuples and pending Sends before writing.
Null input and `Command(resume=...)` also reject pending nodes except `__start__` on both;
`CheckpointResumeRejected` skips pre-write rollback. Resume at head.
Project MCP tasks only into dict input; `None`/`Command` retain checkpointed tasks
without querying the repository or replacing the control input.

Before changing checkpoint modes, caches, replay lookup, state replacement or
rollback, read the [checkpoint contracts](../../../../docs/runtime-guidance-details.md#checkpoint-channel-modes-and-replay).

**Message sequence placement:** Keep backend and frontend message identity rules aligned. Tool results use their own message IDs, assigned on missing-ID callback results before persistence; provider call IDs may repeat. Restore pre-capture ID-less copies from the current lead-call result ID; reset it on a new canonical call, not a usage replay. Keep ID-less legacy rows independent. Details: `backend/docs/runtime-guidance-details.md`.

Post-tool artifact enrichment appends one same-ID revision for new bounded mapping
keys with a host `tool_artifact_enrichment` receipt (previous digest, added keys).
Normalize missing Command-result names before the raw snapshot. Preserve earlier
values, body, status and metadata. Only the standard
tool normalization and receipt stamps may be newly added outside the artifact. Require the current lead-call result,
keep original events and message counts, and deduplicate unchanged reconciliation.
Inventory accepts the earlier fragment only when the actual visible terminal
result confirms the enriched digest and exact identity; removal stays incomplete.
Tests: `test_run_post_tool_artifacts.py`, `test_output_inventory_collector.py`.

**Thread message cursors:** `list_messages` applies both exclusive bounds before `limit`, paging forward whenever `after_seq` is supplied.

**Journal capture**: Record only a prompt this run was given (`admitted_messages`),
never one the checkpoint kept; a resume or hidden turn records none. A pause
before the first lead call settles as success, so the worker reads the run's own
pinned checkpoint and records the prompt then. Image-only input stops batch scans
and later human-event capture despite an empty summary. AI summaries strip leading think sections
before the 2000-character cap, preserving events, literal answer tags, and
prior useful summaries. When an admitted run is interrupted after root assistant
text was published but before `on_llm_end`, the worker records the accumulated
visible text as an interrupted partial `llm.ai.response` feed event after the
agent stream closes. Completed responses win cancellation races by message ID;
hidden, subgraph, unpublished, and ID-less chunks are not recovered. Partial
events never enter authoritative checkpoint state. Tests: `test_run_journal*.py`
(callbacks, full/delta) and `test_run_worker_rollback.py` (interruption recovery).

**LLM callbacks:** Telemetry is observation-only and fail-soft. The first response
callback is canonical; only adjacent positive-usage replays may enrich staged
usage. Never retain provider-owned messages or mutate committed events. Preserve
caller, fallback, tool-call and summary bookkeeping across replay and closure.
Output capture inspects provider facts before the lead journal saves a guarded
reply. Keep the checkpoint ID and localized notice, exclude suppressed calls
from result reconciliation, and deduplicate recovered tokens under both IDs.
See `test_openai_response_guard.py` and `test_run_journal.py` for coverage.
See [telemetry and coalescing](../../../../docs/runtime-guidance-details.md#llm-callback-telemetry-and-coalescing).

**Skill history:** `record_skill_usage` saves lead-run snapshots on terminal
answers for paginated history. See `docs/skill-usage-ui.md`.

**Run delivery receipts:** `present_files` count as verified presentation. Finalize artifact evidence and terminal status before clearing an ordinary satisfied goal, under a checkpoint-write reservation. Delivery failure retains the goal without continuing. Only that clear writes `goal_outcome`; other goal writes remove it. Historical replay keeps the current goal and budget, and drops the old outcome. Scheduled exception below; details: `backend/docs/runtime-guidance-details.md`.

**Workspace change detection:** Truncated snapshots cannot prove absence. Mark skipped delivery verification in the receipt. Details: `backend/docs/runtime-guidance-details.md`.

Unmet goals stand down on run-level token/loop hard stops and retain the original stop reason; a step-limit stop (`recursion_capped`) stands down without an evaluator call. Hidden continuations must not re-enter that run's shared safety state. Operation-based no-progress counting: `backend/docs/runtime-guidance-details.md`.
Checkpointed current-turn assignment proposals stand down with `needs_user_input`
without evaluating or continuing. Use the same exact-call recognizer as proposal
middleware; stale, answered, malformed and pending-write results grant no wait.

**Deferred terminal commit:** Keep terminal commit authority on the owning
Worker's confirmed ACK; row reads never grant it. Renew leases through receipt,
rollback and finalization barriers; lost or expired authority fences writes.
Drain owned finalizers across cancellation. Post-terminal work runs in the
worker's `run-finalization-*` task (`RunRecord.finalization_task`), created in
the worker's own context so scoped context variables reset on exit. It holds the
worker's host authority for finalizing-run reservations. Only a fence cancels it,
never the worker awaiting it, and a fenced finalizer still closes the stream. Read the [terminal ownership contract](../../../../docs/runtime-guidance-details.md#deferred-terminal-commits-and-lease-ownership)
before changing terminal commits, renewal, rollback or shutdown.

Archive membership uses `runs/delivery.py::presented_paths`: tagged tool paths
(legacy `by_tool.present_files` fallback) plus explicit `presented_by_runtime`.
The broad `paths` field includes incidental artifacts and grants no presentation
authority. `runtime_presented_files` is server-owned at Gateway admission and
embedded worker startup; only the running middleware may populate it.

**Deferred-tool promotion event deduplication** (`runtime/journal.py`): one
`RunJournal` owns the lead graph's run-scoped atomic promotion claim. Parallel
`tool_search` Sends read the same pre-step state, so state diffing alone can
label the same schema as new more than once even though the `promoted` reducer
unions it once. Producers claim sorted candidate names before appending
`middleware:tool_promotion`; later overlapping decisions emit only their
unclaimed remainder. Ordinary task-tool subagents use an equivalent claim on
their per-execution parent-loop proxy, preserving separate events when two
different delegated agents promote the same tool. The active catalog is fixed
for one graph execution, so the claim needs no persisted catalog hash.

**Tool-progress phase events** (`agents/middlewares/tool_progress_middleware.py`):
effective ACTIVE → WARNED, WARNED/ACTIVE → BLOCKED, WARNED → ACTIVE recovery,
and later-invocation WARNED/BLOCKED → ACTIVE resets append
`middleware:tool_progress` through `RunJournal`. Recorder calls happen after
the middleware releases its state lock, matching LoopDetectionMiddleware, so a
slow recorder cannot stall tool-state updates. Cross-thread middleware
producers (currently slash-skill activation via `asyncio.to_thread`) schedule
journal mutation directly onto its owning event loop; they never mutate or
flush `RunJournal._buffer` from the worker thread. The task-tool subagent proxy
rejects a loop that differs from the journal owner, so its close fence always
drains the only scheduling hop. `flush()` yields to the loop once before
draining: since Python 3.13 an awaited executor future can complete without a
loop iteration, so a hop queued by a worker that already returned may still be
pending when flush starts.
The persisted projection accepts
only framework-defined error/action values and strict booleans (using null for
invalid values) from the producer-supplied tool stamp; tool content, args,
prompts, and derived hashes do not enter the event. Ordinary task-tool subagents use the narrow parent-loop
recorder proxy, never the journal itself; durable batch runs have no parent
journal and emit no such event. Recorder failures are fail-open.

**RunJournal write ownership** (`runtime/journal.py`): a batch handed to `store.put_batch()` is owned by a journal task until its outcome settles, so a cancelled `flush()`/`close()` caller detaches the waiter and re-raises `CancelledError` only after the owned write is drained — never abandon or replay the in-flight batch. A generic `put_batch` exception is an ambiguous outcome: it is quarantined, blocks every successor write, and makes `flush()`/`close()` report non-success instead of replaying the batch. Only `RunEventStoreNotCommittedError` means the store proved none of the batch committed and may be deliberately retried; stores must raise it instead of a bare exception for that case. Explicit `flush()` and `close(flush=True)` share one per-journal operation lock, so a successor batch can never overtake an unsettled predecessor, every waiter observes the same settlement, and a normal close detaches only after the whole buffer has settled. `close(flush=False)` is a separate abort path that never queues on that lock: it revokes write ownership before its first await and makes any in-flight flush report non-success rather than a late success. A cancelled event write or pending progress snapshot waits a bounded time to settle; `Task.cancelled()`/a clean return does not prove an uncooperative backend's I/O actually stopped, so this is a bound on waiting, not a termination guarantee. A task that outlives that bound stays supervised until it settles, so its late result is retrieved and logged rather than dropped while lease-loss finalization continues. Background-write and progress-reporter warnings log the exception type and message, whose text is backend-controlled and may echo driver-level parameters, so log consumers must not treat it as payload-free.

**JSONL record boundaries** (`runtime/events/store/jsonl.py`): thread reads,
run reads, and sequence recovery split on physical newlines. Do not use
`str.splitlines()`: U+0085/U+2028/U+2029 inside valid JSON strings must remain
part of the record. Preserve existing UTF-8 files and the writer format.
`JsonlRunEventStore` uses the ordinary thread storage name for its directory. Records and cursor keys keep the logical conversation ID.
`tests/test_jsonl_event_store_unicode.py` covers Unicode values, reopening,
idempotent writes, LF/CRLF, blank lines, and malformed records.
Reads and deletes treat a run ID writes reject as an unknown run (routes pass
URL IDs through); writes still raise.

**JSONL sequence watermark:** before deleting a non-empty run, save the thread's
allocation floor with atomic replacement of `runs/.seq-watermark`, off-loop under
the existing mutation fence. Recovery takes the maximum of that floor and surviving
run files, including legacy directories without a watermark. Copy the deleted run's
permission bits onto the temporary watermark before publication, preserving both
shared-read and restrictive modes. Failed permission setup or publication must leave
the run intact; unreadable/corrupt watermarks fail closed. Complete
thread deletion removes the watermark only after deleting all run files, including
when no events remain. This does not add multi-process JSONL support. Coverage:
`tests/test_jsonl_event_store_seq_watermark.py` and the mutation cancellation suite.

**Targeted run-event attribution** (`runtime/events/store/`):
`RunEventStore.find_latest_ai_message_run_ids()` has a complete-or-error
contract. Its default implementation walks `list_messages()` backward in
1000-row pages, preserves the first page's high-watermark through the exclusive
`before_seq` cursor, and raises when a full page has no safe progressing `seq`.
Memory and database stores use that bounded path; the JSONL store overrides it
with one complete thread-log read because each JSONL page would otherwise
rescan every run file. That JSONL snapshot task is named `jsonl-snapshot:{thread_id}` for
asyncio task dumps and retains the per-thread lock until its off-thread full-log
read settles even through caller cancellation. It deliberately has no drain
timeout: releasing ownership while the worker can still read files would let a
writer enter the supposedly stable snapshot. The default and JSONL paths share the public
`normalize_message_ids()` and `match_ai_message_run_id()` helpers from
`events/store/base.py`. Database owner filtering is inherited on every page.

**Run-event read identity**: `list_messages`, `list_events` and
`list_messages_by_run` accept `user_id` on every backend (DB filters;
memory/JSONL accept it for parity). `start_run` stamps rows with the raw trusted
owner, but `AUTO` resolves to the internal user's `make_safe_user_id` form, so
Gateway thread/run reads (including run-row lookups) must pass
`_run_scope_user_id()` explicitly.

**In-memory RunEvent snapshot ownership** (`runtime/events/store/memory.py`):
The thread- and run-keyed indexes deliberately share their internal event dicts,
but caller-owned `content` and `metadata` must be copied at admission, and
public put/read results must be detached snapshots. Otherwise mutating a write
receipt or a paged read silently rewrites later RunEvent replay and every shared
message projection. The cross-backend contract lives on `RunEventStore` in
`runtime/events/store/base.py`; regression coverage is
`tests/test_memory_run_event_snapshot_isolation.py`.

**Event-store mutation fence** (`runtime/events/store/`): every thread mutation —
`put`, `put_batch`, `put_if_absent`, `delete_by_thread`, `delete_by_run` — shares
one serialization domain: the per-thread `asyncio` lock, plus (on PostgreSQL) the
transaction-scoped advisory lock keyed by `thread_id` that
`DbRunEventStore._acquire_thread_mutation_fence()` takes before any read or write.
Deletion therefore cannot interleave with an admitted writer and re-create rows for
a deleted thread, and all backends accept the same owner-scoped delete signature
(`user_id` filters on the DB store; memory/JSONL accept it for parity). This is
serialization, not an incarnation fence: a mutation already admitted before a
deletion may still run afterwards, and preventing old-incarnation resurrection
needs a separate durable generation contract. `JsonlRunEventStore` keeps its own
equivalent guarantee through `_run_mutation`.
Callers may use a missing key as proof that no valid AI event exists only after
an ordinary return, never after an exception. A caller that crosses a run or
checkpoint-write admission boundary must repeat the complete audit after
admission; a pre-admission exact hit can be superseded by a later event just as
a pre-admission miss can become an exact hit.

**DB run-event sequence watermark:** Run deletion retains `run_event_thread_seq`.
Thread deletion removes it in the same mutation-fenced transaction only when no
events remain for the thread, including owner-scoped and zero-row deletions.
Check all owners and categories; surviving rows retain the allocation floor.
`tests/test_run_event_store.py` pins cleanup, recreation and cursor visibility.

**Changed-run discovery:** Use the durable `(change_seq, run_id)` cursor and repeat history audits after admission. Details: `backend/docs/runtime-guidance-details.md`.

**Memory run snapshots:** `MemoryRunStore.put` replaces existing rows like SQL.
On a thread change, remove prior index membership only after snapshot construction
succeeds; prune empty buckets and retain same-thread retry order. Indexed queries
and thread cleanup follow the current row's thread. Coverage:
`tests/test_memory_run_store_replacement_index.py` (native Manager + real SQLite).

**Terminal run cleanup:** Close streams, journals, and graph references even on cancellation. Details: `backend/docs/runtime-guidance-details.md`.

Clear both the terminal worker's journal and message-sequence stamper references;
the stamper's generation callback captures the journal. Diagnostic tracebacks may
retain finalizer frames, so config/callback removal alone is insufficient. Keep
the DEBUG checkpoint-inspection failure regression in `test_run_worker_rollback.py`.

**Local run ownership:** Keep only locally admitted records in `_runs`; peer reuse stays unregistered. Match each record to the durable human owner without a default bucket. Details: `backend/docs/runtime-guidance-details.md`.

`RunManager.find_idempotent_run()` reads an indexed key without admission,
validates thread/owner, and rechecks local identity after store I/O. Peer handles
stay unregistered; filesystem preflight stays outside the manager lock.
`lookup_idempotent_run()` instead drains a durable indexed read for an explicit
raw owner and returns a detached snapshot without changing live reuse/task state.
The strict thread-run key GET shares POST key normalization and rechecks human/thread
authority before its v1-acknowledged result; failed reads never acknowledge absence.

`RunManager.task_run_ids()` and `task_runs()` read synchronously on the owning
loop without I/O or locks. Count live tasks with metadata keys regardless of
staged status. Preserve order, falsey values and shallow copies.
Shutdown keeps the first durable cancel action and actor through worker
cleanup. Read winners within the shared deadline and leave staged completion
alone. The stopping worker arbitrates an undelivered shutdown interrupt with
late peer cancellation. Only the bound worker entering shutdown passes
`batch_shutdown=True` to tag its own winning interrupt. A local Stop can
arrive while shutdown is pending and must never inherit that tag.
See [run ownership](../../../../docs/runtime-guidance-details.md#local-run-ownership-and-task-observation).

**Checkpoint implementation map:** Module ownership and regression suites are in the [checkpoint reference](../../../../docs/runtime-guidance-details.md#checkpoint-implementation-map).

**Checkpoint benchmarks:** Paired full/delta cases and production-shaped runs are documented in `backend/docs/runtime-guidance-details.md`.

# Client capability context

Client capability hints are request-only. `redact_config_secrets` excludes
`client` from both `context` and `configurable` in saved configs and historical
run API responses, without mutating the input. The live run keeps its sanitized
client; later or server-started runs do not inherit it from thread history.

# Referenced conversation capability

`RunContext.conversation_reader` is a host-provided per-run callback. The worker
rejects caller-supplied `__conversation_reader` values in both context carriers,
installs only the host value, and releases it during terminal cleanup. The
callback is not checkpoint state and must never be recovered from an earlier
run or serialized into run kwargs.

## Scheduled run capabilities and goal outcomes

`RunContext.scheduler_capability` is another per-run host capability. The worker
installs it under `__scheduler_capability`, rejects caller copies in both context
carriers, and releases it during terminal cleanup. `scheduled_task_runtime` is a
separate private occurrence snapshot: its owner, task ID, occurrence ID, and goal
objective must match the admitted record before the worker may install a goal.
Run metadata and hidden conversation-reference messages are display data and
never confer either capability. An interactive grant manages the owner's tasks
created in its thread plus tasks that ran an occurrence there (re-checked per
call); a scheduled grant only stops its own occurrence's task. The Gateway
grants neither while its scheduler poller is stopped. The scheduled prompt's
`deerflow_scheduled_origin` message metadata is server-owned display data.

A scheduled goal is installed before the first turn, only in a fresh thread,
using the existing goal writer and default continuation budgets. Terminal
cleanup clears only that occurrence's goal instance, through the ordinary
goal lock and expected-checkpoint guard while its own durable run slot is still
active, before terminal status commits. A process-local scheduled cleanup barrier
defers local cancel persistence and refuses premature replacement admissions;
lease renewal continues through this barrier. This scheduled-only exception closes
the handoff race where a peer could inherit the occurrence's goal. No ORM writer
transaction spans a checkpointer write. Ordinary user goals retain terminal-first
completion and delivery cleanup.
Accepted cancellation during cleanup is applied again after the saver returns,
including rollback, before terminal persistence; later requests arbitrate through
the existing durable `cancel_action` compare-and-set.

Scheduled goal `created_at` is the admitted run's timestamp, canonicalized to UTC
with six microsecond digits. Recovery and ordinary-worker preflight match only an
exact owner/thread/timestamp/normalized-objective terminal scheduled run, using
`RunStore.list_by_thread_created_at` without bounded history pagination. Ambiguous
or unavailable identity fails closed; source metadata must remain server-stamped
at Gateway admission. `clear_recovered_scheduled_goal` uses the existing idle-thread
checkpoint-write reservation; a busy thread defers to the next worker's preflight.
Preflight source-resolution errors stop before graph execution with an explicit
recovery error and preserve the goal; do not copy idle recovery's catch-and-defer
behavior into an executing run. Cancellation continues to propagate unchanged.
Newer user goals and ownership/lease loss always win. Failed cleanup remains
recoverable through this durable instance tuple without new GoalState fields.

`RunRecord.goal_verdict` / nullable `runs.goal_verdict` preserve the final
evaluator outcome, including strict boolean `relied_on_assumption`. Persist it
in the same terminal-status update, including durable cancellation arbitration,
so recovery need not inspect mutable thread state. All non-interactive policies
allow disclosed, low-risk reversible assumptions only with achievement evidence;
their evaluator responses must explicitly provide the assumption boolean.

Use `starts_goal_turn` for both operation tracking and final reply checks.
Publish a Goal write's `values` frame from the materialized checkpoint, never from
the writer's raw channels; skip it when that read fails or ownership is lost.
A hidden continuation or image-only user turn needs its own durable visible
assistant reply. Reject tool results, unfinished calls and interruption notices
as completion evidence. On `model_stream_interrupted`, skip Goal evaluation
and automatic continuation. A Work run reports an error for settlement.

Goal evidence stays within 12,000 characters. Keep the selected recent work and
omission labels intact; use remaining space to restore shortened user input
rather than treating the 2,000-character request reservation as a hard cap.

Only a malformed verdict from an explicitly normal model completion may retry,
once, with the original evidence. Recheck cancellation, Goal identity and
checkpoint/messages first. Each complete evaluator invocation keeps its own usage
ID and observer call; one final decision updates Goal counters. Valid verdicts,
length/safety stops, and transport/configuration errors are not format retries.

Batch/job/task registration or a scheduled continuation is not Goal completion: require the requested result or artifact to exist or be delivered. This prevents asynchronous acceptance from being misread as delivery.

Goal evaluator usage crosses a JSON-safe sink into
`RunJournal.record_external_llm_usage_records` before response parsing or observer
notification can fail. Critic tokens/cache reads and distinct calls belong to
`middleware:goal_evaluator`; critic responses never enter visible history and
graph journal callbacks are withheld to prevent double counting. External
`count_call`/`usage_missing` flags default off for existing subagent consumers;
missing critic usage adds `missing_usage_calls` to the model bucket, making the
run's full cost unpriced instead of reporting a partial total as complete.
Accounting includes critic usage, while the graph token-budget middleware does
not gate standalone critic calls. A graph token limit is not a strict billing cap.

## JSONL mutation cancellation

`JsonlRunEventStore._run_mutation` acquires the per-thread lock before admitting
an operation, then drains the shielded operation through filesystem I/O, rollback,
and sequence/lock bookkeeping before releasing the lock or re-raising caller
cancellation. Repeated cancellation must not detach an active disk worker; a failed
mutation remains the cause of the propagated cancellation. There is deliberately
no drain timeout that would release ownership while a worker can still modify files.
A queued caller can cancel before admission, and unrelated threads remain independent.
Drain tasks are named `jsonl-mutation:{thread_id}` for asyncio task dumps. Multi-thread
`put_batch` drains its current group on cancellation and never starts later groups;
the admitted group keeps its records on success or completes rollback on failure.
This is a store-local guarantee, not a change to RunJournal cancellation policy or
JSONL's single-process deployment constraint. Regression coverage is in
`tests/test_jsonl_event_store_cancellation.py`.

### Explicit Work attempt settlement

The owning worker records its host attempt/run association before fallible admission
checks, then validates current assignment before native preparation. No await may be
inserted between durable run creation and task attachment. After ordinary finalization,
Work candidate promotion additionally requires durable matching terminal status,
confirmed command-scope cleanup, SDK closure and no pending/ambiguous session or
mutating-operation outcome. Unknowns remain unresolved. An idempotent recovered
terminal run is not proof of cleanup; qualified containment owns recovery.

## Completed-evidence provenance

SQL Run admissions return their incarnation/epoch from the committing transaction;
Manager binds that snapshot without a later identity lookup. `run_agent` installs
host authority in a private ContextVar, inherited by owned tasks and offloaded
callbacks, never metadata/configurable. Strict DB admission enforces one Run per
batch through all original write APIs. Terminal/delivery narrow the grant only
after existing final ACK/one-shot takeover checks. Post-terminal audit grants
name individual `audit.*` types and retain incarnation/retention fencing.
History seeds use a separate host grant from a committed `checkpoint_write`
reservation and captured ThreadMeta identity, permitting multiple synthetic turn
IDs but only the three message event types. SQL admission and the strict trigger
hold Thread fence → reservation row → ThreadMeta row through commit; validate
owner, incarnation, epoch, state, retention revision and DB-clock lease after
both row-lock waits. Missing legacy metadata is created under that reservation;
never recapture a replacement incarnation after reading a checkpoint.
Completion hooks remain legal after business terminal commit while the producer
is open. The Worker explicitly closes after Journal drain and Subagent buffer
completion; uncertain drains conservatively leave it open. Closure is explicit;
elapsed time or business terminal status alone grants no recovery publication authority.

Gateway admission and RunManager validate host-owned evidence origin against the shared `EVIDENCE_ORIGINS` in `runtime/runs/schemas.py`. Preserve the string values and reject client metadata as provenance; only trusted Python entry points set the admission argument.

Idempotent resume reuse preserves both the private request identity and the original evidence origin/agent across worker and store boundaries. A retry must not relabel existing evidence. Memory/SQLite parity is covered in `tests/test_completed_evidence_admission.py`.

Completed-evidence finalization obeys the journal write-ownership contract:
unknown or cancelled write outcomes cannot yield a receipt or be replayed. Only
proven-not-committed batches may be retried. Normal close stops new evidence
producers and drains already admitted cross-thread callbacks inside its operation
lock before flushing and detaching; do not reacquire that lock through `flush()`.

The Worker requires its own final terminal ACK for `run.terminal`; rollback's
intermediate ACK and matching row reads grant no authority. Keep hooks → Journal
freeze/drain → singleton confirmation → Receipt → Seal → barrier release → END.
Force close invalidates Receipt bounds. Preserve ownership checks, four-state
confirmation, and partial evidence on failure without changing business status
or SSE liveness. See [Run outcome protocol](../../../../docs/RUN_EVENT_STREAM.md#authoritative-run-outcome).
Recovery uses a non-replaceable one-shot target, writes the zero-delivery receipt
before `run.terminal`, and passes a Run-lifecycle guard into both singleton
writes. Stores evaluate that guard under the same store mutation fence as
event deletion; completed thread deletion wins over a stale recovery target.
DB recovery guards use `RunRepository.get_in_session` when both stores share
an engine, retaining that fence without a second pool checkout. Different engines
and overridden Run lookups retain their ordinary read path. Plain callable guards
remain supported; they must not acquire another connection from the writer's pool.
Memory guard/deletion locks are per-thread, so a slow guard cannot block another
thread. Coverage: `tests/test_recovery_terminal_pool.py` (PostgreSQL via
`TEST_POSTGRES_URI`).

A confirmed successful Goal finalizer may reserve its checkpoint write while
retaining its own finalizing barrier. Require the exact registered object, owning
task/worker, owner/thread and acknowledged current outcome; competing runs still
win. Captured runs additionally require matching receipt/inventory proofs. Legacy
non-finalizing paths use ordinary reservation. Never release the barrier early.

### Completed reservation recovery

Only ordinary thread operations whose body exited enter the manager's pending
release ledger. Retry their exact captured owner/UUID under the same-thread
admission gate; replay an existing idempotent result before cleanup. Captured
checkpoint writes keep their original release resource and never enter this
ledger. An uncertain admission is never a completed operation. Refresh the new
run's lease after admission and cleanup waits. Assembly evidence writes update
metadata only under a live owner lease; a full snapshot must not revive a peer's
reclaimed row. A resident census rereads an assembly-only discrepancy under the
same snapshot gate.

Hold `RunManager.starting(run_id)` from before the row can commit until the task is
attached. A census counts every run held at any moment of it as its own, also one that
ends before the comparison (`test_resident_inventory_starting_runs.py`).

HartMesh keeps the specialized `artifact_delivery_incomplete` stream verdict and
durable stop reason. A terminal delivery-receipt persistence failure emits the
ordinary `RunError` frame after terminal confirmation and before END.

Memory stream writers recheck the captured generation after acquiring its condition. Retired or ended generations cannot consume event IDs.

Checkpoint history pages preserve canonical ordering. Version history keys even in operator-specified Redis namespaces. Thread deletion purges previous-format entries from that namespace, or the corresponding legacy default namespace.

The worker accepts a step-limit completion only from its own terminal checkpoint. Normal file delivery, journal settlement and producer ownership checks still apply. A batched event may retry only when the store proves it did not commit.

Gateway SQL checkpoint creation and deletion share a storage transaction fence
through the configured saver, including the capture and cache wrappers. Recheck
admission after staging a seed and before commit. Purge the history cache after
deletion. These storage maintenance operations require Gateway lifecycle
authority. Captured graphs write through their supervised savers.

Closing a stream bridge stops new publications and subscriptions. Recheck
closure after an awaited cursor lookup. When a Redis bridge borrows its client,
it retires its producers and leaves that client's lifetime with its owner.
A Redis producer refuses writes once stopping begins; a cancelled release stays
retryable with its token. Drain owner-exit releases before giving up the client.

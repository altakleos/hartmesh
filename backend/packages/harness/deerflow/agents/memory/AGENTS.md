### Memory System

`locale.py::with_memory_locale` captures a supported run `context.locale` on
queued message copies only, after PII redaction, for normal/async/emergency
writes. Stamp every message so filtering and watermark slicing retain the
preference; strip inbound/stale `deerflow_ui_locale` metadata when no supported
run locale exists. Never change checkpoint messages or memory backend APIs.
Bundled DeerMem reads this optional metadata into its human data message,
keeping system text static and the portable backend free of host imports.
Language influences new prose, not JSON keys or bulk translation of stored facts.
`test_ui_language_preference.py` pins DeerMem's locale keys and display names
to the host allowlist without importing host code into the portable backend.

DeerMem `prompt_prepend`/`prompt_append` wrap the first system message from
`memory_update` after formatting, without touching its human data message or
cached templates. This is the live summary/fact extraction path; do not wire
extensions only to the legacy `FACT_EXTRACTION_PROMPT` alias. Settings belong
to the constructed backend and require backend recreation to change.

`DeerMem.with_storage(storage, synth=True, brief=...)` is a synth's memory, which
many people use (the host binds it; `agent_instances/AGENTS.md`). Its updater labels
each human turn `Person {"name": ...}:` from the message's `sender_id` and
`sender_name` (or `Person (name not recorded):`), and adds to the system message, after
`prompt_append`, the fixed texts in `core/prompt.py` on names and on the brief followed by
the escaped brief (none for an empty brief). It writes no summary, and `get_context`
gives a run none. Ordinary chats keep `User:` and their instructions.

This directory owns memory capture, storage, retrieval, prompt injection, and model-driven memory tools.

DeerMem retains short context-dependent replies for extraction. This may increase batch size and LLM use; do not restore regex-based acknowledgement filtering.

Honcho search rejects non-object, non-null `metadata` at the HTTP boundary:
apply the read policy to the whole result, with value-free diagnostics.

#### Main components

- `manager.py` defines the backend-neutral `MemoryManager` contract.
- `reach.py` is where every host caller gets a memory: `for_run_sync` (prompt, tools),
  `to_learn`/`to_learn_sync` (both hand-overs), `of_person` (routes, export, account
  removal), `of_instance` (a synth's owner). Say `write=True` if you change it. Only
  what concerns the backend itself (start, stop, cancelling) and the embedded client call
  `get_memory_manager`. A test replaces it as `deerflow.agents.memory.get_memory_manager`.
  `tests/test_one_way_to_a_memory.py` pins threads and statements of each way and fails
  for a caller that goes past it.
- `agents/middlewares/memory_middleware.py` queues filtered conversations for passive capture.
- `summarization_hook.py` connects memory work to the summarization lifecycle.
  Async compaction runs it in a worker thread: `add_nowait` is sync HTTP for mem0,
  Honcho and OpenViking, and instance memory validates its execution on the owner
  loop (`tests/blocking_io/test_summarization_memory_flush.py`).
- `tools.py` provides `memory_search`, `memory_get`, `memory_add`, `memory_update`, and `memory_delete`.
- `backends/deermem/` contains the default local backend.
- `backends/mem0/`, `backends/openviking/`, and `backends/honcho/` contain optional adapters.

`cancel_by_agent` cancels only pending debounce contexts in one user scope.
`user_id=None` selects only the legacy no-user root.
`agent_name=None` selects all agent buckets in that user scope.
It does not interrupt a context after `_process_queue` removes it from `_items`.
Broader cancellation must iterate known user scopes.

Focused updater tests live in `backend/tests/test_memory_updater.py`.
Backend-specific tests use `backend/tests/test_<backend>_memory_backend.py`.

#### Identity and isolation

Resolve users with `resolve_runtime_user_id(runtime)` in middleware and tools.
This keeps Gateway and standalone LangGraph runs in the same user scope.

Server-owned `langgraph_auth_user_id` takes precedence over ordinary client identity.
Lead-agent construction normalizes it with `make_safe_user_id`.
Memory, custom agents, user skills, skill policy, and prompt assembly reuse that identity.
Gateway removes client-supplied `langgraph_auth_user` and `langgraph_auth_user_id` before graph construction.

Gateway memory routes use `_resolve_memory_user_id(request)`.
Trusted IM requests can act for the connection owner.
Other requests use `get_effective_user_id()`.
Only `AuthMiddleware` can authorize the internal owner header.

No-auth mode uses `DEFAULT_USER_ID`, which is `"default"`.
An absolute `storage_path` opts out of the default per-user root.
`UserRepository.list_user_ids()` returns registered IDs in creation order for
administrative workflows such as `scripts/load_memory_sample.py --all-users`.
The bulk loader requires persistent database mode and backs up each user's memory by default.

DeerMem uses this layout:

```text
{base_dir}/users/{user_id}/memory.json
{base_dir}/users/{user_id}/agents/{agent_name}/facts/{sha256-prefix}/{fact-id}.md
```

`memory.json` stores only shared summaries, revision data, and timestamps.
It never stores facts or a fact index.
Each Markdown file stores one fact with YAML front matter.

Custom agent files share the per-user agent directory.
The legacy shared agent layout is read-only fallback data.

DeerMem maps a missing agent name to `__default__`.
That name is reserved and cannot identify a custom agent.
DeerMem canonicalizes public agent names to lowercase for local storage.
Remote backends may preserve the case-sensitive identity used when facts were
written.

Gateway management reads, reload, import/export, clear, and single-fact CRUD
accept an optional `agent_name`. A backend must opt in with
`supports_agent_scoped_management = True`; otherwise a scoped request returns
501 instead of silently operating on user-global or default-bucket data.
Omitting the parameter preserves the legacy default bucket for reads, reload,
import/export, and fact CRUD; omitting it from clear preserves the legacy
user-wide clear. Gateway validates the public agent-name grammar but preserves
the caller's spelling so case-sensitive remote identities remain reachable;
each backend owns any storage-specific canonicalization.
Scoped import replaces only the selected agent's facts. It always preserves the
user's shared `user` and `history` summaries, including when an older or
fact-only import payload supplies empty summary defaults.

#### Operating modes

`memory.mode: middleware` is the default passive mode.
`MemoryMiddleware` queues filtered user and final assistant messages.
It captures `user_id` when it enqueues work.
This identity survives the background timer boundary.

DeerMem debounces each `(thread_id, user_id, agent_name)` independently using
monotonic deadlines. Same-key coalescing preserves the first pending arrival;
`backend_config.max_wait_seconds` (default 300) caps debounce deferral even
under continuous updates. One timer wakes for the earliest deadline and one
consumer processes eligible items serially. Other conversations cannot reset
that deadline. Consumer backlog and LLM latency can still delay completion.
Early wakeups rearm with a 50 ms minimum; arrivals during extraction wait for
the finishing worker to rearm. Emergency snapshots are immediately eligible
and remain separate in arrival order, including within the same conversation
key: successive compactions can remove disjoint message partitions. Only normal
cumulative updates coalesce; neither kind replaces the other.
Emergency snapshots bypass `queue_max_depth`. Warn at 32 pending snapshots for
one `(thread_id, user_id, agent_name)` key and each doubling, without logging
message contents. Count only pending emergency items; drain, cancellation, and
clear reset the threshold naturally. Retention remains unbounded and process-local.
Regression coverage: `tests/test_memory_emergency_backlog.py`.
`flush`, `flush_nowait`, and `flush_sync` make all pending items eligible.
Only `flush_sync` waits: `flush` returns at once beside a busy worker.
Beside one, `add_nowait` and `flush_nowait` start no timer: it re-arms as it ends.
`flush_sync` returns `True` once the queue is idle, within its timeout, with no failed update
in any batch that ran during the wait.
Tests in `tests/test_memory_queue_deadlines.py` use a fake monotonic clock and
timer to exercise scheduling without timing-sensitive sleeps.
`tests/test_memory_emergency_snapshots.py` covers overlapping compactions through
the real memory hook, updater, and canonical storage, plus scoped cancellation
and drain behavior.

DeerMem and mem0 exclude assistant tool-call intent in every representation:
`tool_calls`, `invalid_tool_calls`, and provider-raw `tool_calls`/`function_call`.
An empty parsed call list does not make an attempted call a final response.
Keep both portable backend filters aligned without importing host helpers;
test the real queue/HTTP write boundary in `tests/test_memory_tool_call_intent.py`.

Memory enqueue redaction also covers `invalid_tool_calls` arguments/error text
and legacy `function_call` payloads. Keep sync, async and compaction admission
aligned; preserve original messages and detector policy.

`memory.mode: tool` registers the five memory tools.
The model chooses when to search or change facts.
Tool mode still uses `MemoryMiddleware` for passive writes on supported remote backends.

Middleware injection includes shared summaries and the selected agent's facts.
Tool-mode injection includes only shared summaries.
Tool mode leaves agent facts behind `memory_search` and `memory_get`.
`memory_get` matches an exact fact ID inside `MemoryManager.get_memory()` for
the runtime user and agent. Named-agent reads require
`supports_agent_scoped_management`; unsupported reads return JSON errors.
Missing and out-of-scope IDs share the same not-found response.
`memory.injection_enabled: false` disables the complete injected block.

Per-user lead-agent Custom Agents may set `memory_enabled: false` in their own
`config.yaml`. This is a complete per-agent opt-out: dynamic context remains
date-only, passive capture is not installed, automatic and manual compaction do
not flush summarized messages, tool mode exposes no memory tools or tool
guidance, and the global memory configuration remains unchanged for other
agents. On the next run after an existing agent opts out, Dynamic Context emits
`RemoveMessage` updates for its server-tagged frozen `__memory` entries while
retaining date reminders and real user messages. Omission defaults to the
existing enabled behavior.

#### DeerMem storage contract

`memory.backend_config.storage_class: markdown` opts into tolerant summary
reads; writes still use JSON. Only a JSON object in a closed `memory-json`
fence is accepted from Markdown. Decode the value before checking its closing
fence so embedded backticks and later fenced notes stay lossless. Parser and
storage regressions belong in `tests/test_memory_storage.py`; configure a data
root directory, not the existing manifest file. Legacy v1 reads still migrate
and advance the revision. Invalid UTF-8 bytes and unparseable summary text are
quarantined before rebuild. Summary read `OSError`s raise `MemoryStorageCorruption`
and preserve the file; `save()` returns false until access recovers. A failed
quarantine raises the same way (`tests/test_memory_unreadable_summary.py`).
Summary and canonical fact reads strip a leading UTF-8 BOM; writes use UTF-8.
Fact BOM regressions use public save/reload and preserve content and scope.

`FileMemoryStorage` owns canonical storage and the retrieval adapter.
Do not reach into its private adapter state from higher layers.

The repository supports fact CRUD, summary updates, migration, search, and index lifecycle operations.
Targeted writes change only the selected Markdown files.
Whole-document `load` and `save` remain compatibility operations.

`apply_changes()` returns `complete: false` with fact deltas.
It never labels a partial cache as a complete memory document.
Public callers reload only when their response contract requires a complete document.

Writes use a user lock, shared revision, fact revisions, and a recovery journal.
Point operations can rebase only when all original fact preconditions still hold.
Snapshot operations must reload and recompute after a manifest conflict.
Use the typed conflict classes instead of matching exception text.
Creating and editing a fact refuse the text of another one (`_manual_fact_content_key`);
the check reruns on every manifest conflict, so a content edit never rebases.

Replacement imports copy facts, validate supplied revisions as positive integers,
and use live revisions for existing IDs. Omitted revisions stay valid. Preserve
manifest, upsert, absence and delete preconditions.

The weak lock cache must not retain inactive user scopes.
Cache validation uses the manifest metadata, its persisted revision and the identity of the agent's
facts folder: deleting an agent removes that folder and moves no revision.
Unlocked `load()`/`reload()` compute that signature before reading the document.
Unlocked fact scans skip entries deleted after listing; present unreadable entries are corruption.
Out-of-band Markdown edits require `reload()`.
Ours, not DeerFlow's: a commit writing at most one fact and removing at most one (no summaries) keeps
the scope's cache entry (`_carry_cache_over_commit`),
only when the manifest signature and every fact file's signature prove it current under the lock.
POSIX atomic replacement must sync the parent directory.

DeerMem converts storage conflicts to the public `MemoryManager` error types.
The Gateway maps conflicts to HTTP 409.
The Gateway maps storage corruption to a stable HTTP 500 response.

#### Migration

A normal default-manager read migrates legacy facts into `__default__`.
It adopts an old `lead-agent` bucket only when no custom-agent config exists.
Unexpected files stop migration and remain on disk.

The v1-to-v2 migration is one-way during application operation.
Operators must stop DeerFlow and snapshot the storage root before migration.
Every destructive migration first writes a verified `{manifest_filename}.v1.bak` file.
Missing or mismatched backups abort migration without changing v1 data.
Delete legacy agent JSON only after safe summary adoption or equality checks.
Summary conflicts keep the source file and return an error.
Compare both summary operands after additive normalization; preserve extension
fields and keep fact migration validation strict. Replacement imports reject
invalid fact containers or unusable content before normalization or storage
access; recoverable metadata may default, but malformed facts never mean clear.

Run the proactive migration from `backend/`:

```bash
PYTHONPATH=. python scripts/migrate_memory_markdown.py --all-users --dry-run
```

Remove `--dry-run` to migrate.
Use repeated `--user-id` options for exact source identities.
Use `--storage-path` for a non-default DeerMem root.
The command is idempotent and continues after per-user failures.
It returns a nonzero status when any user fails.

The older isolation migration remains available:

```bash
PYTHONPATH=. python scripts/migrate_user_isolation.py --dry-run
```

It assigns legacy `memory.json`, `agents/`, `skills/`, and the global `USER.md`
to `--user-id` (default `default`); `threads/` go to their `threads_meta` owner.

#### Retrieval

`retrieval_adapter` owns indexing and retrieval.
DeerMem selects persistent SQLite FTS5 by default.
An empty value selects the substring fallback.
A malformed advanced MATCH query may retry as tokens. Raise SQLite index
failures to the caller so it can search the canonical facts for the same
user, agent and category. Log the strategy, counts or exception class only.
Parser and adapter exceptions can contain private search terms.

FTS5 scores all SQL-filtered matches before selecting composite `top_k`.
Do not pre-limit by BM25 alone. A streaming heap bounds retained Python
rows, not SQLite ranking work.

The SQLite index is rebuildable derived data below `retrieval_index_path`
(empty = `{storage_path}/.retrieval`; relative resolves against `storage_path`;
`paths.retrieval_index_directory` is the one resolver). Instances sharing
`storage_path` keep it instance-local: SQLite WAL is unsupported on network
filesystems, and the full rebuild and one-shot corruption recovery touch only
that local index. `deps._validate_memory_retrieval_index` warns when a declared
multi-instance deployment leaves it inside `storage_path`.
Chinese tokenization uses `jieba` only with the `memory-zh` extra.
Malformed facts are logged and skipped during rebuild.
A fatal rebuild failure keeps lazy retry active.

Storage sends adapter updates after it releases durable locks.
Adapter failures mark the scope dirty.
Search then uses canonical substring matching until rebuild succeeds.

Cross-process freshness: `rebuild_index` records each agent scope's
signature `(mtime_ns, size, revision, facts folder)` before reading that scope's complete
fact list (never a `list_facts` page); `search_facts` rebuilds a scope whose
live signature differs (a peer wrote the user's memory), and a manifest read
failure during that compare logs and serves the local index. A commit that produced
a new revision advances the recorded signatures of that user's scopes that were
in sync at the pre-commit revision read under the user lock, each keeping its own
folder part; a no-op commit advances nothing. Own writes therefore never rebuild while an interleaved peer
write still does. Promotion is generation-fenced: `rebuild_index` bumps a
per-scope (full rebuild: storage-wide) generation under `_cache_lock` when it
publishes or forgets rows, the dispatcher snapshots them before its first
adapter call, and a scope whose generation moved keeps the rebuild's own
signature for the next search to compare; an own delta that cannot be proved
compatible with the published snapshot forgets the mutated scope's signature
instead of merely skipping promotion. A rebuild's row replacement and its
publication run as one unit under `_retrieval_publish_lock` (fact reads stay
outside), so overlapping refreshes of a scope publish in install order.

Gateway startup schedules `DeerMem.warm_retrieval()` without delaying readiness.
The first search can rebuild its exact scope.
Shutdown waits one second for retrieval warm-up.
It reserves the full configured timeout for canonical memory flush.
The Gateway closes the derived SQLite connection after that flush.

#### Extraction safety

Extraction labels proposals with `scope`, `durability`, and `authority`.
Automatic writes accept only user-scoped, durable, descriptive facts.
Summary prose must be user-scoped and descriptive.
Missing labels reject that item without stopping unrelated updates.
Reject out-of-range `confidence` per item, including percentages. Warn with
the raw value and keep the original scale. On reads and imports, treat
`OverflowError` from large JSON integers (e.g. `10**400`) as unusable
confidence in `_coerce_source_confidence`, dedup merge,
`prompt._coerce_confidence`, `relevance._coerce_confidence`, and legacy import
normalization. Canonical loads still report invalid confidence as corruption.
Filter invalid facts before storage's `[0, 1]` validation can abort the batch,
keep its watermark unchanged, and repeat the paid call. Reject batches with
`factsToRemove` if any new fact is dropped because `replacementFactIndex`
refers to the original `newFacts` positions.

Contradiction removals include `id`, `scope`, `reason`, and optional `replacementFactIndex`.
Task-scoped and project-scoped removals fail closed.
A paired removal requires its replacement to pass every write gate.
Tool-mode CRUD does not use the extraction gate.

Custom prompt directories must include the same classification fields.
Old templates cause extraction writes to fail closed.
The rejection counter and high-rejection warning expose this condition.

#### Searching several memories in one call

`MemoryManager.search_memories` takes names (`PersonMemoryName`, `InstanceMemoryName`),
never a person and an agent apart: a missing agent name is the main chat's bucket and
must not reach a call that reads it as all of a person's. The contract for backends is in
`backends/README.md`. Its only caller is the host function in
`agent_instances/memory_search.py`, which checks every name; never call it from
elsewhere. Whoever calls that function still has to check the kind of sign-in and the
permissions, and to be on the host's event loop: see
[agent_instances/AGENTS.md](../../agent_instances/AGENTS.md). DeerMem reads the main
chat's bucket before the person's others, because that read moves in what is left under
`lead-agent`.
Tests: `tests/test_search_several_memories.py`.

#### Memories by name

`bind` and `remove` are optional and belong together (`takes_names`); names carry an
optional `number`, and `names.py::memory_text` turns one into a single text. The rules
are in `backends/README.md`. mem0 is the one bundled backend with the calls. `reach.py`
binds: a person's memory by `_named`, a persistent instance's through
`agent_instances/admitted_memory.py`, which runs the checks before each call, ends their
transaction and puts the sender before each person's text. Clearing an instance's memory is
`reach.clear_instance`, which raises the epoch and then removes every earlier name; a deletion
reads the names in its transaction and calls `reach.remove_names` after the commit. Unbound, it keys every agent by the account, never sets `agent_id`
and raises for a single agent's clearing. `tests/_named_memory_backend.py` is a
backend with both calls, which can store late; `tests/_mem0_standin.py` stands in for
the mem0 service and records in `rejected` what its documentation does not describe.
Tests: `tests/test_memory_names.py`, `tests/test_mem0_memories_by_name.py`,
`tests/test_synth_memory_names.py`.

#### Capacity and review

All automatic, manual, tool, and import paths use `deermem/core/eviction.py`.
`confidence` is the default capacity policy.
`hybrid-v1` is opt-in and uses confidence, confirmation freshness, and access heat.
Shadow mode records disagreement while enforcing confidence-only selection.

Extraction never increments confirmation counters or updates `lastConfirmedAt` from lexical/model hints; require fact-bound human evidence. Preserve existing/manual values. When `lastConfirmedAt` is absent, hybrid confirmation freshness and staleness review fall back to `createdAt`; repeated conversational mentions do not refresh either timestamp.
The extraction prompt keeps the legacy factsToReinforce field empty and assigns
no confidence floor to correction phrases. Context determines category,
confidence and the number of supported focus themes.
Search increments access heat only for facts it returns.
Prompt injection and `get_context()` do not increment access heat.

Usage, audit, and per-thread extraction watermark sidecars live below the
agent `.metadata/` directory.
They must not change canonical Markdown timestamps or revisions.
Write audits only after canonical persistence succeeds.
User delete and clear operations must remove matching sidecar data.
Updates feed after the furthest of the LRU and persisted watermark (best-effort IO).
A compaction skips the learned part too: `add_nowait(conversation=)` looks the
watermark up in the whole conversation, in its own order, because the kept part has
rescued earlier messages in front. Look it up at the hand-over, never in the worker: a
later save in another process may have moved it past messages it never saw. Not found,
or no order: learn everything. If the marked message goes, the mark moves back to the
last learned message that stays. Offer `conversation` only to a backend that names it
(`manager.takes_argument`). Reading the sidecar takes no lock: somebody may be waiting.
A save can end long after its hand-over: the queue and the compaction set
`storage.handed_over_at` around it, for a storage that orders its watermarks.
`tests/test_compaction_learns_once.py`.

What was cleared is not learned again (`clearings.py`). Both hand-overs, whatever the
backend, pass the state's messages through `messages_to_learn` first: older is what was
accepted up to the clearing, and a message without a time once there is one. A reply goes
with the human message before it; the host's own notes (hidden or named, without the
`accepted_at` key) open nothing. While a change is under way, or without an answer
from the database, nothing is handed over and no mark moves, so the next run brings it. Clear a
person's memory through `clear_recorded`, which records first; a new way to clear or to
hand over uses the same functions. Read the record on the loop: no pool thread waits for it.
`tests/test_cleared_memory_stays_cleared.py`.

Importing and deleting a custom agent clear only if that was done: they go through
`change_recorded`, whose provisional record refuses every save until it is known. An import counts
unless the backend says it stored nothing (by the type of the error or its `nothing_stored`; wrap what
follows the store in `after_storing`) or answers what the memory held before; an unknown end counts. A deletion takes the memory's lock once (`settle_writes`), then removes the folder; what a
save writes beside the memory asks as the save does (`learning_from`), or it makes the folder anew.
`tests/test_replaced_memory_learns_nothing_older.py`.

Staleness review reuses the regular updater call.
It can keep, remove, or extend eligible aged facts.
Protected categories and non-aged facts cannot become removal targets.
Apply the per-cycle removal cap after candidate validation.
Do not extend a fact proposed for removal, even when the cap keeps that fact.
Extension bounds must prevent date overflow.

Consolidation also reuses the regular updater call.
Source facts must exist and cannot overlap across groups.
Enforce the source-count and confidence limits at apply time.
Use the newest source creation time for the merged fact.
Use the earliest source review deadline for its next review.

#### Remote backends

Mem0 search applies the read policy to fact conversion; a full read raises.
Context injection also deduplicates inside that boundary; unhashable record IDs
raise a value-redacted `Mem0APIError` (`tests/test_mem0_context_record_ids.py`).
Invalid score/categories/metadata fields omit field values from `Mem0APIError`s.
Diagnostics carry only bounded opaque record IDs, otherwise `<unavailable>`;
missing/null defaults stay compatible and local programming errors propagate.

Mem0 normalizes JSON syntax, Unicode decoding, and parser recursion failures
to Mem0APIError.
It validates object response envelopes and lists of object records in the
HTTP client before returning recall data. Invalid structures raise Mem0APIError,
so the read policy applies to search and injection; full reads and export raise.
Validate every page; a malformed later page must not publish a partial listing.
Missing results and valid empty lists retain the existing empty-read behavior.
Decoding and structure errors identify the endpoint and list page without memory
contents; structure errors also identify the invalid container or record type.
Preserve decoding causes. Catch RecursionError only at JSON parsing; local
programming errors must still propagate.
Regressions use offline HTTP transports in `tests/test_mem0_response_policy.py`.

Strict reads use the backend-neutral `MemoryReadError`.
`failure_policy.read` covers what a run reads (`get_context`, `search`). mem0's and
Honcho's `get_memory` answers somebody who asks to see the memory and raises
`MemoryReadError` under either value, so a failed read is never an empty document.
The memory routes answer it with 503, the download lists the memory as left out,
and `memory_get` / `memory_add` report it with a fixed text. Honcho answers an
unknown workspace or peer with an empty representation, so every 404 is a failure.
Backends declare their policy through `read_failures_are_fatal_for_config()`.
`DynamicContextMiddleware` preserves that policy at its injection timeout.
Policy methods must use only in-memory config. The non-loading lookup returns
unknown for a cold backend; discovery/config reload runs inside the existing
timed injection worker. Per-call policy state cannot leak across runs, and
timeout handling never submits more executor work. Unknown policy fails closed.
The prompt loader retains `MemoryManagerError` + `fail_closed` compatibility
for third-party backends that have not adopted the typed error.
The base policy resolver also honors legacy `fail_closed` at the timeout boundary;
other settings remain permissive unless the backend overrides the resolver.

OpenViking uses the maintained `langchain-openviking` package.
Keep it in middleware mode.
One API key is bound to one configured DeerFlow owner.
Reject another owner before remote access.

DeerFlow owns capture timing, the recall query, and the transcript cursor.
The package owns transport, message conversion, batching, and Session commits.
One DeerFlow thread maps to one stable OpenViking Session.
Store bounded hash-only cursors below `{storage_path}/openviking/sessions/`.

Async OpenViking entry points must offload synchronous SDK and file operations.
Shutdown must drain active work before closing the recorder client.
Pass an empty `extra_headers` mapping to prevent configuration-added transport headers.
Do not add embedded OpenViking imports, root-key access, or trusted identity headers.

Honcho is a remote HTTP adapter for user-model memory.
It creates one workspace per resolved `user_id`.
A missing user fails closed to no memory.
Capture stable-ID messages incrementally using remote `deerflow_source_id`
metadata, scoped by session and including owner/role/text in the opaque identity.
Never deduplicate distinct source IDs by text. Consume every filtered lookup page
before appending a batch; failed/malformed lookups must not become blind replays.
Cap each lookup at 10 pages, aborting over-budget captures without partial results;
duplicate stored identities may span pages. Distinguish lookup/write warnings.
Bound batches to Honcho's 100-message limit. Keep lookup + append under the
process-local session lock; do not claim cross-process exactly-once delivery.
ID-less direct callers remain append-only; legacy records lack capture identities.
Pin cumulative graph turns, restart/compaction, failures and pagination through
the real HTTP client in `tests/test_honcho_incremental_capture.py`.
Its async methods offload synchronous HTTP work with `asyncio.to_thread`.
Honcho's `from_config` consumes the `should_keep_hidden_message` host hook.
Its write path drops hidden human messages unless that hook accepts them;
the host default keeps valid user clarification answers and rejects framework context.
Without a callable hook, standalone construction drops all hidden human messages.
If the hook raises an `Exception`, skip only that hidden message and continue the batch.
Log a generic warning without message metadata, content or exception text.
Keep this boundary around the hook; do not change HTTP write errors or catch `BaseException`.
Keep the filter inside `add` so sync, async and pre-compaction writes share it;
`tests/test_honcho_hidden_messages.py` checks the real HTTP payloads, middleware and host factory;
`tests/blocking_io/test_honcho_memory_backend.py` keeps the filter hook off the event loop.
The default read failure policy logs and returns no results.
`failure_policy.read: fail_closed` rethrows recall failures.
`get_memory` raises on a failed read under either value.

Honcho configuration rejects non-finite or non-positive timeouts.
It also rejects non-positive character budgets during construction.

#### Run identity and token counting

Each run hashes its effective hidden memory block.
The run records one `context:memory` event with `content_sha256`.
The full memory text stays in checkpoint state.

Only current `DynamicContextMiddleware` output can establish first-run memory identity.
Checkpoint reuse requires the block to exist before the run.
Gateway input handling removes forged dynamic-context markers.

`prompt.py::_count_tokens` controls the injection budget.
Oversized summaries use bounded prefix search, counting each assembled candidate
with its omission marker, separators and protected Facts block. Only counted
fits replace the facts-only fallback; BPE prefix counts need not be monotone,
so the search guarantees a fitting candidate rather than the longest prefix.
Default `tiktoken` mode loads and caches its encoding lazily.
A failed load uses character estimation for a 600-second cooldown.
Concurrent callers use character estimation while one load is active.
Set `memory.token_counting: char` to prevent network access.

#### Configuration

The schema lives in `deerflow/config/memory_config.py`.
Do not duplicate its complete field list here.

Keep these cross-component constraints in sync:

- The shutdown flush budget is between 1 and 300 seconds.
- The pod grace period must include retrieval wait, flush time, and shutdown margin.
- `retrieval_adapter` selects FTS5, a custom factory, or the empty fallback.
- Eviction weights must total `1.0`.
- `watermark_max_keys` caps the watermark LRU, each `watermarks.json` and each synth's
  stored places (latest hand-overs kept); `0` is unbounded.
- A watermark missing from both can re-extract one batch on the next turn.

#### Write-side near-duplicate fact gate (opt-in)

`fact_dedup_enabled` / `fact_dedup_similarity_threshold` implement the
write-side counterpart to relevance-aware retrieval (issue #5252): a proposed
NEW fact that paraphrases an existing same-category fact merges into it
(existing id/content/createdAt kept, confidence raised to the maximum, source
refreshed only when confidence increases) instead of being appended, and one `facts_merged_dedup` metric
increment records the merge. The similarity is deterministic and network-free
(bounded token-Jaccard via the updater-local tokenizer). Exact-content
duplicates keep going through the existing content-key check; targeted updates
by fact id are untouched.

Paired replacement proposals bypass near-dedup so their content remains
available to the post-capacity replacement check. Any ID proposed for normal
or stale removal is excluded from merge targets, even if a removal guard or
cap retains it. Scope, confidence, exact-content, and capacity gates still
apply; dedup never authorizes a removal or supplies a confirmation signal.
Latin words and CJK bigrams both participate in mixed-script similarity.
Whitespace-separated CJK runs retain adjacent-character ordering.
INFO logs identify the target and proposal index without memory content and
explicitly describe a proposed merge, not a completed persistence audit.

#### Relevance-aware retrieval (opt-in)

The deterministic lexical strategy behind issue #4495 lives in
`deermem/core/relevance.py` (token overlap + idf weights + confidence blend +
greedy MMR diversity). It never touches the persisted memory format and never
runs by default.

- `retrieval_relevance_enabled: true` opts in. `memory_search` then ranks every
  fact in scope (not only literal substring matches) and prompt injection ranks
  facts against the current query before the token-budget selection.
  This takes precedence over `retrieval_adapter`: search bypasses FTS5/custom
  retrieval, while adapter indexing and warm-up remain configured.
- Ranking reads at most 4096 characters and 128 tokens per query/fact. The
  no-jieba fallback emits both Latin words and CJK bigrams, including mixed text.
  With jieba, tokens without a letter or digit (punctuation) are dropped, as in
  the fallback, so they neither match nor use the 128-token budget.
  `DeerMem.warm()` initializes optional jieba before serving requests, even
  with character-based token counting. Invalid/missing confidence defaults to 0.
- Search stops MMR after `top_k` picks. Injection diversifies guaranteed and
  regular pools independently and lazily, stopping when each token budget is
  exhausted; it never truncates candidates before the guaranteed partition.
  MMR caches token sets and incrementally updates maximum similarity penalties.
- `retrieval_relevance_weight` blends lexical relevance with confidence;
  `retrieval_diversity_weight` demotes near-duplicate facts. Defaults preserve
  legacy ordering. Relevance is distinct-query-token IDF coverage; repeated
  content cannot replace missing terms or saturate a partial match.
  Prefix matching requires one complete token to prefix the other; a shared
  four-character bucket alone is not a match (Postman is not PostgreSQL).
- DeerMem injection builds IDF once from the selected user/agent fact scope,
  before guaranteed/regular partitioning, using the same bounded tokenizer as
  search. No IDF work runs without an active lexical query. Category-filtered
  search uses its filtered corpus; budgets and separate diversity pools can
  still produce different final selections. No IDF cache crosses calls/scopes.
- The current-turn query flows from `DynamicContextMiddleware` (bounded,
  user-message text) through the optional `query` keyword on
  `MemoryManager.get_context` / `aget_context`. Shared signature inspection
  omits `query` when it is `None` or the backend is old/uninspectable, preserving
  forwarding wrappers' absent-hint contract; backend errors never cause retries.
  Query extraction prefers preserved `original_user_content` before applying
  the character cap, so upload descriptions never displace the user's request.
  Attachment-only messages with an empty preserved request stay query-less.
- Ranking must be deterministic, network-free, and mutation-free: caller-owned
  fact dicts are read-only inputs.

Legacy fact normalization in DeerMem and `frontend/src/core/memory/import-memory.ts` uses neutral confidence `0.5` for missing or invalid values, clamps finite confidence to `[0, 1]`, trims content, and defaults blank or missing sources to `unknown`. Keep these compatibility defaults aligned.

DeerMem takes `FileMemoryStorage._writing` for every write, never the file lock alone: it asks
the host hook `may_write` under that lock, so nothing is written for a deleted account, and
`clear_all` takes the same lock. A new write path asks too (`test_account_goes_completely.py`).
A save asks `still_to_learn` instead, with the messages it learned from (`learning_from`): if the
memory was cleared of one, it stores nothing and learns the rest anew.

#### Extraction cost gate and model hints (opt-in)

`memory.prescreen` and `memory.signal_classification` are host slots wired into
DeerMem through one injected `judge` hook (`judge(context) -> verdict`; a plain
mapping in, so the vendored backend imports no host judging types, exactly like
`extraction_callback`). Both default to `off`, and `off` resolves no class path,
constructs nothing and validates no credentials, so an unconfigured deployment
behaves exactly as before. Each `mode` accepts the quoted spelling
(`mode: "off"`) and the unquoted one a hand-edit tends to type (`mode: off`, which
YAML parses as a boolean and both fields normalize back to `off`) — a rollback to
off must load rather than fail the reload and leave the previous judge running.

- The pre-screen is a **cost gate, never a safety boundary**. It gates no
  execution and no write; it only decides whether the extraction call is worth
  paying for. Every failure direction is extraction: error, timeout, unusable
  response, missing verdict, provider exception, or an over-limit batch extract
  as usual. A judge failure is logged and treated as "no opinion" — judging can
  never lose a memory, and it can never block one either.
- **`max_state_chars` is a character count of the judged text, per side, and
  nothing is truncated to fit.** The judged text is exactly
  `format_conversation_for_update`'s output (including its own head/tail
  retention for long single messages); over a side's limit that side falls back,
  and each side enforces its own limit. The shared client counts UTF-8 bytes
  (`wire_size`) but replaces no consumer's limit (shared-client design §2.4): a
  byte count would trip the fallback three times early on CJK text.
- **A judging-config edit is hot-reloaded onto the cached manager.** The manager
  singleton (and its judge) is built once, but `memory.prescreen` /
  `memory.signal_classification` are documented as hot-reloadable
  (config/AGENTS.md "Config Hot-Reload Boundary"). `get_memory_manager()` rebuilds
  and re-injects the judge through `MemoryManager.refresh_judge` when either
  slot's config changes, so `enforce` → `off` stops skipping extraction and
  sending conversation text to the provider, and `off` → `shadow` starts
  recording, without a restart. The invalidating signature covers the shared
  top-level `typesafe:` connection block and each enabled side's *resolved*
  connection identity (including the credential's fingerprint), so a judged side
  that inherits its endpoint, model, credential, or deadlines from that block
  picks up an edit there, and a rotated credential invalidates the judge, without
  a slot edit. A config that cannot build a judge is logged and leaves the
  previous judge in place, recorded so the rebuild is not retried on every call.
  Publication is serialized on the manager lock and **revalidates the config
  generation** before installing: a judge built just before a rollback
  (`enforce` → `off`) is dropped rather than landing after it, so queued batches
  cannot keep judging against a superseded mode.
- **The combined request's cache is consulted before eligibility narrows the
  question set, and it is keyed by the *full* logical question set** (signal
  classification design §2.2.3 / §2.2.6). A round in which only one side is still
  eligible — L3, L8, or an over-limit side — reuses the answers already bucketed
  for that digest instead of re-asking them, so `mode` and phase-A eligibility
  never change what a cache hit already answers.
- **A partially answered bucket is not a hit.** Entries hold a per-question
  answer mapping, and consumption is per question, never per side (S18): an
  answer missing or malformed in a response falls back for that question this
  round and is asked again on the next request with the same digest, while the
  other direction in the same response is cached and consumed as usual. Coverage
  is attributed per answer, not per round: a side's `cached` flag (and the model
  it reports) reflects the answers it actually consumed, so a verdict reused from
  the bucket stays a cache hit even when the round fetched the other side's
  questions — otherwise the shadow evaluation counts it as a second network
  sample and inflates the confidence-bound denominator. The bucket also keeps the
  served model **per answer**, so filling it with a newer model does not
  re-attribute an answer it already held: a later full cache hit still audits each
  verdict under the model that produced it, and a retry that validates no answer
  reports the cached answer's model rather than the empty response's.
- **An enabled side always leaves a record, including when it cannot judge.**
  The judge emits the `prescreen` / `signal_classification` payload with a
  `fallback_reason` for every round in which a side is enabled, so the
  pre-screening design §5 "local fallbacks" population (L3 / L4 / L5 / L7 / L8 or
  a failure fallback) is countable from the records. A round with no record at
  all now means no side was enabled (or the drain path forbade judging) — not
  "every enabled side was ineligible".
- **A failed request is `request_failed`, never `no_verdict`.** The two are
  separate populations: an unreachable endpoint (transport, non-200, unusable or
  unbounded body, deadline) must not read as "the provider answered with nothing
  usable". The adapters' `decide()` therefore *propagates* `TypeSafeError` instead of
  swallowing it, the coordinator records the reason and logs a warning, and the
  updater still extracts as usual. `no_verdict` is reserved for a question-level
  failure — the envelope arrived, this side's answer did not. Only a side that
  actually asked can report `request_failed`; an ineligible one keeps its own reason
  (L3 / L5 / L7 / L8) even when the round's request failed.
- **Only `enforce` + `skip` changes persistence:** it drops the extraction call
  and **advances the watermark**, consuming the batch as "nothing durable here",
  and emits a `prescreen` record with the digest. `shadow` records and extracts as
  usual; the watermark advance on extraction success is unchanged.
- Batches excluded from judging, in this order: no judge injected (L1),
  `bypass_watermark` (emergency flush), the shutdown drain (`judge=False`),
  non-empty **deterministic** `detect_signals` anywhere in the batch (L3 — the
  whole post-watermark feed is scanned for this veto, because a skip consumes all
  of it; the extraction hint keeps `detect_signals`' default 6-message window), and
  `staleness_review_enabled` / `consolidation_enabled` (L8 — a skip would also
  skip that batch's maintenance review). Note the shipped default
  `staleness_review_enabled: true` therefore makes the pre-screen inert until an
  operator turns it off; that is the intended conservative Phase 1 policy.
- Model and lexical signal hints never establish intent or authorize a confirmation. They only add a generic reminder to inspect full context; a hint may veto a pre-screen skip but cannot cause one. Weakening hints never drive deletion or demotion.
- **Online `hints` is a separate gate from the pre-screen evaluation below.** The
  signal-classification design §6 requires its own independently human-reviewed
  dataset, a pre-registered δ with per-stratum sample sizes for
  non-inferiority/superiority, and a `veto_recovered_facts` benefit reading.
  `eval_memory_prescreen.py` measures none of those and does not stand in for that
  dataset, so passing its gates approves `enforce` only; `hints` stays off or
  `shadow` until the §6 evidence exists.
- `mutations_accepted` is counted at the real apply sites (accepted new facts,
  accepted removals and accepted consolidations) and is the
  definition of "worth remembering": a batch whose only effect was a summary
  rewrite counts zero, so a skip that dropped it is not a missed memory. A new
  fact counts only if it survives capacity enforcement (and any consolidation
  that consumes it as a source); a near-duplicate merge counts only when it
  actually raised the target's confidence (a no-op restatement changes nothing)
  and the target survives (matched by id, or by identity for legacy id-less
  facts); a removal counts only for an id that actually existed. Extraction distinguishes transient thread uploads from durable user preferences by context, not by deleting sentences containing upload words. The counter is published
  only after persistence succeeds: a failed apply (rejected commit, storage
  error) omits it, so the evaluation censors that record as a missing sample
  rather than reading it as a lost memory.
- **`enforce` stays gated by the shadow evaluation, and the evaluation's gates
  read evidence, not counts alone.** `scripts/eval_memory_prescreen.py` needs
  ≥200 reviewed skips *that the review confirms were none worth remembering* (a
  reviewed skip found worth remembering fails gate 3), and recorded savings
  evidence — saved calls, their tokens, p50/p95 verdict latency, and the
  mandatory no-network baseline on the same records. Missing any of that is
  `INSUFFICIENT`, never a pass; the exit code is the verdict.
- Signal classification is not admission control and not a write path: it never
  participates in queue admission, never alters `ConversationContext.signals` or
  the union merge, and neither hook touches the journal or the Gateway API.

## Persistent instance scope

`agent_instances/memory.py` supplies the host SQL scope; DeerMem `with_storage`
rebuilds updater/queue/retrieval wiring through its portable port without local
file initialization. Facts and all summaries belong to an instance, never a
fake user or a renamed user bucket. Runtime tools, injection, capture and
compaction share typed admission and generation/epoch fencing; unsupported
backend scope is explicit. SQL search uses lexical/relevance ranking without
disk indexes. Keep the backend portable and legacy contracts unchanged. See
[instance memory](../../../../../../docs/AGENT_EXECUTION.md#instance-memory).

Memory imports reject duplicate fact IDs before capacity selection, irrespective
of input order or unchanged rows. Operational FTS startup errors preserve the
existing index; only SQLite corruption/NOTADB justifies replacement. Invalid
summary types preserve earlier summaries while consuming the extraction batch.
Project memory is an explicit legacy-project opt-in and never selects a managed
Space or employee memory audience through the human-memory hook. Binding a
portable storage port copies configuration and removes that ambient project hook
from its independent updater and queue. Human memory keeps its original hook.

DeerMem rebuilds its document index from the owner’s memory buckets and bounds its parsed-document cache. OpenViking refuses non-owner writes before applying the configured write-failure policy.

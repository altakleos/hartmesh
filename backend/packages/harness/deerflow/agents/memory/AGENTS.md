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

DeerMem `prompt_prepend`/`prompt_append` wrap the formatted `memory_update`
system message only. Leave cached templates and human data alone.
Recreate the backend for changes. The legacy `FACT_EXTRACTION_PROMPT` is unused.

`DeerMem.with_storage(storage, synth=True, brief=...)` labels people
by `sender_id` and `sender_name` when known. Only the synth's own database
port supplies `synth_learning_prompt`. Its system message wraps the chosen text
in the provider's additions and appends the escaped brief if present.
An explicit `prompts_dir` without a valid replacement keeps the old templates,
scope and skip rules. It writes no summary, and `get_context`
gives a run none. Ordinary chats keep `User:` and their instructions.

This directory owns memory capture, storage, retrieval, prompt injection, and model-driven memory tools.

DeerMem retains short context-dependent replies for extraction. This may increase batch size and LLM use; do not restore regex-based acknowledgement filtering.

Honcho search rejects non-object, non-null `metadata` at the HTTP boundary:
apply the read policy to the whole result, with value-free diagnostics.

#### Main components

- `manager.py` defines the backend-neutral `MemoryManager` contract.
- `reach.py` is where every host caller gets a memory: `for_run_sync` (prompt, tools),
  `to_learn`/`to_learn_sync` (both hand-overs), `of_person` (routes, export),
  `backend_of_people` (clearing, account removal), `of_instance` (a synth's owner). Say `write=True` if you change it. Only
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
`storage_path` sets the root for files, including the source for upgrades.
`UserRepository.list_user_ids()` returns registered IDs in creation order for
administrative workflows such as `scripts/load_memory_sample.py --all-users`.
The bulk loader requires persistent database mode and backs up each user's memory by default.

With SQLite or PostgreSQL and built-in adapters, `storage_hook` uses database
rows. Only Gateway startup calls `memory_files.move_at_start`, after schema
initialization and before serving. See [migration](../../../../../docs/memory-guidance-details.md#migration-commands).

File-backed DeerMem uses this layout:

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
DeerMem learns a hand-over without a reply (copied conversation, unanswered run,
compacted part) from a person's words: `sender_kind` is `person` or absent. After
the last reply of what is fed, host, stranger and unknown input, summary markers
and turns without text are left out. A feed with nothing left keeps the mark.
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

Personal database memories supply selected facts in both modes. A synth in tool
mode gets no initial facts. For files, middleware injects summaries and agent
facts while tool mode injects summaries alone.
`memory_get` matches an exact fact ID inside `MemoryManager.get_memory()` for
the runtime user and agent. Named-agent reads require
`supports_agent_scoped_management`; unsupported reads return JSON errors.
Missing and out-of-scope IDs share the same not-found response.
`memory.injection_enabled: false` disables the complete injected block.

In the usual mode a run that is given memory has `look_up_tool`, also named `memory_search`,
and no other memory tool. `usual_mode_tools` says for which settings and backends; subagents and
runs without a `RunLookups` have none, and an installation's own tool of that name wins.

- It takes a question and nothing else; what it searches is `reach.readable`'s to say.
- It goes through `MemoryManager.look_up`, which raises when a read fails, so that the model is
  told "nothing found" and "could not be read" apart. Under `fail_closed` the raised
  `MemoryReadError` passes `ToolErrorHandlingMiddleware` and ends the run, as at its start.
- A result is escaped text on one line, its date and, with several memories, whose it is: never an
  origin or an old text. The tool mode's `memory_search` and `memory_get` tell the same (`_told`) and
  the id, which its other tools take; a backend without `search_memories` gives its facts whole there. The limits are in `tools.py` and `lookups.py`;
  after the last search `still_offered` takes the tool out of the run's requests. The prompt stays.

What a run looks up stays in its process (`lookups.py`):

- One `RunLookups` per run: the worker and the embedded client make it and put it
  into the runtime context. It holds the question, the result
  and the model's thinking from the first lookup on. Never write any of them elsewhere.
- `take` returns the message that may be saved: a sealed eight-character argument, no
  thinking, and the call ids in `deerflow_lookups`. The journal and
  `MemoryLookupMiddleware` both call it and get the same message. `found` returns an
  empty result. `restore` gives the run's own requests the originals back.
- `live` empties the arguments in streamed pieces, and holds them until the name is whole.
- A model call's error is logged without its text, which can quote them.
- `without_lookups` takes the calls and results out of what later runs and summaries
  read. It decides on the saved mark only, so an old message reads the same each time.
- A tool is a lookup if it runs the host's function. An installation's own tool of the
  same name gets an empty mark. Only readers of older messages and streams infer
  lookups by name. They leave stored state intact.
- Run streams filter those old messages before publication and again on delivery.
  `RunLookups.for_stream` marks ordinary arguments checked by `live`. File batches
  keep that mark so replay can start mid-call. For older frames, `ReplayCalls`
  remembers identified ordinary calls for one subscription and withholds
  unrecognized fragments.
- A tool gets the question by its call id. A run continued by another process has none.
- Without a `RunLookups` (agents built with `create_deerflow_agent` and run by the
  caller) lookups are saved in full.

Per-user lead-agent Custom Agents may set `memory_enabled: false` in their own
`config.yaml`. This is a complete per-agent opt-out: dynamic context remains
date-only, passive capture is not installed, automatic and manual compaction do
not flush summarized messages, tool mode exposes no memory tools or tool
guidance, and the global memory configuration remains unchanged for other
agents. On the next run after an existing agent opts out, Dynamic Context emits
`RemoveMessage` updates for its server-tagged frozen `__memory` entries while
retaining date reminders and real user messages. Omission defaults to the
existing enabled behavior.

#### A page of a memory

Personal pages span agents. Preserve the agent in cursors and item addresses.
`pages.py` handles filtering and visibility. On correction keep up to five old
texts with origins, editor and time. Exclude them from recall and lookup.
`remove_item` drops texts and origins, retaining request and deletion times.
Chat messages and the memory in earlier checkpoints survive.
`shows_items` says that a manager's items already hold only what their reader may see.

#### Which memories a run reads

`reach.readable` sets the upper bound for [personal memories](../../../../../docs/memory-guidance-details.md#several-memories-of-one-person).
Recheck `WITH_PERSON` under admission on every copy and lookup. Never group these reads.
Before a reply can use private facts, set `replies_do_not_teach` and keep thinking
within that run. Preserve the flag through branching and compaction.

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

Run it ahead of time from `backend/` with `scripts/migrate_memory_markdown.py`
(needs `--all-users` or `--user-id`; try `--dry-run` first); the older isolation migration is
`scripts/migrate_user_isolation.py`: [commands and options](../../../../../docs/memory-guidance-details.md#migration-commands).

#### Retrieval

`retrieval_adapter` owns indexing and retrieval.
DeerMem selects persistent SQLite FTS5 by default.
An empty value selects the substring fallback.
A malformed advanced MATCH query may retry as tokens. Raise SQLite index
failures to the caller so it can search the canonical facts for the same
user, agent and category. Log the strategy, counts or exception class only.
Parser and adapter exceptions can contain private search terms.

Do not pre-limit FTS5 matches by BM25 alone before selecting composite `top_k`.
The SQLite index is rebuildable derived data: resolve its directory only with
`paths.retrieval_index_directory` and keep it instance-local, because SQLite WAL is
unsupported on network filesystems. Malformed facts are logged and skipped during
rebuild, and a fatal rebuild failure keeps lazy retry active:
[details](../../../../../docs/memory-guidance-details.md#retrieval-index-and-ranking).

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
The synth's own database accepts durable, descriptive user and project facts
under the new instructions. A pre-screen verdict still runs when due.
`synth_memory_always_extract` records the veto of a skip and excludes these
calls from savings estimates. Personal databases can keep temporary user facts
with an expiry. File storage requires durable descriptive user facts.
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

A storage with `keeps_items` (a synth's, and a person's in the database) learns through `core/learn.py` instead: at most
150 facts, those nearest to the conversation, 20 of them for review.
For indexed memories, rank against each formatted message. Keep each item's best
score and share 30 seconds across batches. Recheck the destination before each
batch. Keep old wording in the word search and all items in duplicate checks.
Facts and messages have numbers for one call; `read_answer` leaves out and counts what names a number that
was not shown, names a fact in two ways, is unknown, or holds a text the storage would
refuse. A refusal loses the whole answer and repeats the paid call, so whatever a storage
starts to refuse must be left out there too. Never guess, and never take an origin, a time or
a person from the answer: the host looks them up by the message's number.
What passes the installation's settings is a `Lesson`. `persistence/memory_learned.py` decides
what of it may be done while it holds the memory's row, by ids, times, equal texts and the
kind of an origin, never by what a text says. An entry on an item that has changed or gone
since it was shown counts only with a person's later message, and none on an item of a
memory that was cleared after the message or whose agent is being deleted. Its table of cases is `tests/test_learning_keeps_what_was_said.py`;
add a case there before you change a rule.

A person's memory in rows has no summary, and keeps passing matters for a while only:
[details](../../../../../docs/memory-guidance-details.md#items-kept-for-a-time).

Contradiction removals include `id`, `scope`, `reason`, and optional `replacementFactIndex`.
Reject task scope. Only synth work learning also accepts project removals.
A paired removal requires its replacement to pass every write gate.
Tool-mode CRUD does not use the extraction gate.

Custom prompt directories must include the same classification fields.
Old templates cause extraction writes to fail closed.
The rejection counter and high-rejection warning expose this condition.

#### Searching several memories in one call

DeerMem's optional `backend_config.embedding` describes a service.
Without it, use words alone. The Compose profile runs EmbeddingGemma 300M
under the Gemma terms in `deploy/compose/embeddings/`. Keep the model,
dimensions, question and item prefixes and input limit in configuration.
An external endpoint receives facts, questions and messages used for
learning. Change the model name when changing vector spaces.
In `core/embedding.py`, `client(settings)` returns None when absent. Start a call
with `questions` or `items`, then use `await call.wait()` on the loop or
`call.result()` on a thread. The deadline includes other work done meanwhile.
Keep inputs and replies out of logs. Compare vectors only for the same `model_id`.
After schema setup the Gateway starts `vectors.background` for enabled database
DeerMem. Send a synthetic question before indexing, outside query backoff.
Allow three vector readers. During recovery, keep at most two questions
beside the single probe. Give each its own deadline and ranking. Recheck
the service before sending a deferred question. Waiting uses no worker.
A save signals the worker after commit. No transaction spans
a service call. On PostgreSQL the session holding the advisory lock writes
the results. After a disconnect a new session must win the lock again.
The Gateway observes operator memory settings through `watch_memory_settings`.
Stop sending to the old destination before publishing a change. Join and
replace the worker outside the configuration lock.

`MemoryManager.search_memories` takes names, never a person and an agent apart: a missing
agent name is the main chat's bucket, not all of a person's. Contract: `backends/README.md`
(DeerMem, mem0; with names, the answer is refused if a memory was cleared or taken away
meanwhile). Only `agent_instances/memory_search.py`, which checks every name, calls
it; its callers' duties are in [agent_instances/AGENTS.md](../../agent_instances/AGENTS.md).
DeerMem reads the main chat's bucket first, as that read moves in what is left under
`lead-agent`.
Tests: `tests/test_search_several_memories.py`, `tests/test_mem0_search_several_memories.py`.

#### Memories by name

`bind` and `remove` are optional and belong together (`takes_names`); the rules are in
`backends/README.md`. With a database the host calls such a backend for a person only by
name, through `reach.py`:

- Bind for one use and keep neither the name nor what is bound: another process may clear.
- Whose name cannot be read has no memory now. Never fall back to the first name.
- One read says what may be learned and under which name; use both from the same read.
- Clear by `clear_recorded`: it gives the new name first, then removes every earlier one.
  Call `remove` only through `removals.py` or `reach.remove_names`, which wait 30 seconds.
- An instance's memory is `agent_instances/admitted_memory.py`: it runs the checks before
  each call, ends their transaction, binds to the present epoch and puts the sender before
  each person's text. Clear it by `reach.clear_instance`; a deletion reads the names in its
  transaction and calls `reach.remove_names` after the commit.
- For a deleted account nothing is handed over.

Details: [memory guidance](../../../../../docs/memory-guidance-details.md#memories-by-name).

#### Capacity and review

A memory in rows uses `DeerMemConfig.in_rows()`: 5000 facts unless `max_facts` is named,
and its own defaults for the guaranteed categories. Every write that adds makes room in its
transaction with `memory_items.make_room`: longest unused first, never `by_hand`, at most ten
more than were added. No eviction setting applies there. An import over the limit raises
`MemoryTooLarge`; its rows are planned on the caller's thread (`plan_import`) before the
memory's row is held. Routes that take a whole memory read their body with
`app/gateway/large_json.py`, off the loop.

In files, all automatic, manual, tool, and import paths use `deermem/core/eviction.py`,
and `max_facts` is capped at 500.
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
from the database, nothing is handed over and no mark moves; the next run brings what no compaction took. Clear a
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
and `memory_get` / `memory_add` report it with a fixed text. While a backend
cannot be built, `reach` gives a finished run nothing to hand over to,
`of_person` and `of_instance` raise `MemoryReadError` and every memory tool
answers with that text; errors of a built backend pass as they are. A failed
build is raised again, without a new attempt, for `manager._BUILD_RETRY_SECONDS`
(30, the pause between two attempts) while the settings stay the same; one that
could end a run (operating system, database or `MemoryManagerError`) is not
kept. Honcho answers an unknown workspace or peer with an empty representation,
so every 404 is a failure.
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

`fact_dedup_enabled` merges a proposed new fact that paraphrases an existing
same-category fact into it instead of appending it. Keep the similarity
deterministic and network-free. Replacement proposals bypass the gate, IDs proposed
for removal are never merge targets, and dedup never authorizes a removal or
supplies a confirmation signal. Log no memory content:
[details](../../../../../docs/memory-guidance-details.md#write-side-near-duplicate-fact-gate).

#### Relevance-aware retrieval (opt-in)

`retrieval_relevance_enabled: true` opts in to the lexical ranking in
`deermem/core/relevance.py`, for `memory_search` (which then bypasses
`retrieval_adapter` for search) and prompt injection. Ranking must stay
deterministic, network-free and mutation-free (caller-owned fact dicts are
read-only), never touches the stored memory format, and its defaults preserve
legacy ordering. The `query` keyword of `get_context` / `aget_context` is omitted
when it is `None` or the backend does not accept it, and a backend error never
causes a retry. Token and character bounds, MMR, IDF scope and query extraction:
[details](../../../../../docs/memory-guidance-details.md#relevance-aware-retrieval).

`rank_items` and `nearest_items` in the same module rank many items, handed over in
slices, over whole texts with accents folded. `rank_items`
keeps the scores and order of `rank_matching_facts`. The words of
`deermem/core/common_words.py` are always left out by `nearest_items`, and by
`rank_items` only on request (never in a search).
With an embedding service, `core/mixed.py` combines these word matches with
item vectors. Select the service and submit the question inside
`config.submitting_embedding()`. Leave it before any database work or wait
so the operator can change the service while a question is pending.
Read vectors in the same statement as the allowed items and
wait for the question only after the read has finished. A memory still
being indexed sends the whole search back to words. Keep vectors out of
conversation copies. Only the first ten mixed matches count as used when
given, in addition to guaranteed items and previous use.
For searches in rows (`DeerMem.search`, `search_memories`):
`storage.to_rank` gives all rows with their words, `storage.found` makes facts of the
few that were chosen. `search_memories` ranks memories in files with it too.
A stored `words` value counts only with the `cutter` that made it: raise `relevance._CUT`
when `stored_words` gives anything else for a text.
`deermem/core/nearness.py` scores packed vectors in batches. Give `nearest` and
`four_and_one` keys unique across all participating memories. Callers own
access checks and the fallback to words on invalid vectors.
`deermem/core/choose.py` chooses a run's items from a memory too large for the prompt, and
says when a conversation's copy of them is out of date. It stays pure
(no store, clock or setting) and `max_tokens` holds for the finished text. Order, shares and
the note: [details](../../../../../docs/memory-guidance-details.md#choosing-items-for-a-run).
`copies.py` looks at that copy at each start of a run. An unchanged one must write nothing
and stay byte for byte; one that cannot be looked at is taken out, never left:
[details](../../../../../docs/memory-guidance-details.md#a-conversations-copy-of-the-memory).

Legacy fact normalization in DeerMem and `frontend/src/core/memory/import-memory.ts` uses neutral confidence `0.5` for missing or invalid values, clamps finite confidence to `[0, 1]`, trims content, and defaults blank or missing sources to `unknown`. Keep these compatibility defaults aligned.

DeerMem takes `FileMemoryStorage._writing` for every write, never the file lock alone: it asks
the host hook `may_write` under that lock, so nothing is written for a deleted account, and
`clear_all` takes the same lock. A new write path asks too (`test_account_goes_completely.py`).
A save asks `still_to_learn` instead, with the messages it learned from (`learning_from`): if the
memory was cleared of one, it stores nothing and learns the rest anew.

#### Extraction cost gate and model hints (opt-in)

`memory.prescreen` and `memory.signal_classification` reach DeerMem through one
injected `judge` hook; keep host judging types out of the vendored backend. Both
default to `off`, which constructs nothing. Before changing either, read
[the full invariants](../../../../../docs/memory-guidance-details.md#extraction-cost-gate-and-model-hints). The rules:

- The pre-screen is a cost gate, never a safety boundary. Every failure extracts as
  usual, and nothing is truncated to fit `max_state_chars` (characters, per side).
- Only `enforce` + `skip` can advance the watermark without extraction.
  Synth work learning and an active project pool veto skips, as may a model hint
  (`signal_classification.mode: hints`).
- Never judged: no judge, emergency flush (`bypass_watermark`), shutdown drain.
  The pre-screen also stands aside for a deterministic signal anywhere in the batch
  and while staleness review (on by default) or consolidation is enabled.
- A config edit is hot-reloaded onto the cached manager; a config that cannot build a
  judge leaves the previous one in place.
- Cache answers per question under the full question set: a partial bucket is not a
  hit, and `cached` and the model are attributed per answer.
- Every round with an enabled side leaves a record, except the shutdown drain (no hook
  is passed) and a round whose judge hook raises. A failed request is
  `request_failed`, never `no_verdict`.
- Signal hints (model or lexical) never establish intent or authorize a confirmation,
  and never cause a skip, only veto one. Weakening hints never drive deletion or demotion. Signal
  classification is neither admission control nor a write path.
- `hints` needs its own reviewed evidence; passing the pre-screen evaluation
  (`scripts/eval_memory_prescreen.py`) approves `enforce` only.
- `mutations_accepted` counts only changes that survive at the apply sites, and is
  published only after persistence succeeds.

## Persistent instance scope

`agent_instances/memory.py` supplies the host SQL scope; DeerMem `with_storage`
rebuilds updater/queue/retrieval wiring through its portable port without local
file initialization. Facts belong to an instance, never a
fake user or a renamed user bucket; no summary is stored. Runtime tools, injection, capture and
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

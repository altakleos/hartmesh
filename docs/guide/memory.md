> Upstream reference: examples of upstream UI and optional features may differ
> from HartMesh. See [HartMesh product scope](../FRONTEND_ISOLATION.md#product-scope)
> and [this adoption record](../plans/2026-11-16-upstream-adoption.md) for supported
> surfaces, adaptations and deferred behavior.

# Long-Term Memory

## Managing your facts

Open **Settings > Memory** to see what DeerMem remembers from your main chat and
custom agents. The list identifies the agent for each fact. Search matches text
across the entire list. A chat you start, including a scheduled run on your behalf,
can draw on all these memories. A run triggered by an unknown sender or someone
else's message can use only its own memory.

- **Add a fact** writes to the main chat. Open a fact to see its source and earlier
  wording when available. Changing or deleting it affects the memory that holds it.
  A fact you enter or correct by hand is protected when the memory needs space.
  Up to five earlier versions record where each came from, who changed it
  and when. Learning checks them to avoid undoing your correction. Answers
  and searches use the current text. If a correction matches an existing
  fact, that fact takes over the history.
- **Delete** removes the fact, its origins and up to five earlier versions.
  The system keeps the times of the request and deletion so older messages
  cannot restore the fact. Your messages and the replies remain in the chat.
  Earlier checkpoints may still include the memory the model saw. The next
  turn refreshes an affected conversation's memory.
  A new message can teach the same fact again.
- **Forget everything** clears the main chat, custom agents and your separate
  memories with synths. It leaves project facts and a synth's shared memory alone.
  A correction or clearing cannot retract words already sent to a model or another person.
- An export or import covers one memory. A changed import replaces its facts.
  To collect them all, download your account data. The archive includes
  `memory.json`, `agents/<name>/memory.json` for agents with facts even when
  their definitions are gone, and `synth-memories/<id>/memory.json` for nonempty
  personal memories with synths.

Each database memory holds **5,000 lasting facts** by default. Personal chats
and custom agents can also remember up to 20 short-lived facts each, for up to
30 days. The oldest leaves first. Editing one by hand makes it lasting.
Expired facts disappear from reads. The next import or learning pass removes
the expired rows. A large memory still gets a limited space in the prompt.

## What a synth can use

The owner manages the synth's shared memory. A fact there can help answer anyone
who uses that synth. In `middleware` mode a synth can also draw on a separate
memory for you and that synth. This requires a conversation known to have been
yours alone from the start. Someone leaving a group does not make it eligible.
A branch with someone else's history and a task assignment are ineligible.

The Gateway checks access again on lookup. A read already sent to a memory
service may finish after someone joins. If a reply uses private facts, later
runs cannot read its thinking. The synth stops learning from assistant replies
in that conversation, including after branching or compaction. The text of an
answer can still reveal what the synth used. Review old messages before sharing.

The synth can use existing personal facts. Automatic learning does not yet
populate this separate memory. There is no separate editing or import page.

These personal facts stay out of the owner's shared memory page. They remain
yours if access ends, when the account download identifies the synth only by ID.
Deleting the account or synth removes them. File storage has no such separate memory.

## Upgrading to database storage

1. Stop **every Gateway** before making the change. Also stop clients that write
   memory. Back up the database and home volume together, including any separate
   `memory.backend_config.storage_path`. Avoid a rolling upgrade. Old processes
   would keep writing the files while new ones remove them.
2. Start the new Gateway before using a terminal or embedded client. With
   `database.backend: sqlite` or `postgres`, the Gateway transfers personal facts
   and learning progress before accepting requests. Summaries disappear. An
   import also ignores old summaries. Existing identical facts are skipped.
   A transaction commits before the source files are removed. Restarting can
   finish cleanup. A failure to run the transfer stops startup.
3. Check startup warnings and the Memory page for several accounts. A memory
   the Gateway cannot read starts empty. The log identifies the account and
   file. Its original files stay on disk and subsequent starts skip that
   memory. A broken common manifest can affect every agent of one person.
   Folders containing symbolic links may be skipped too. Preserve a separate
   copy before clearing a memory, which also removes leftover files.
4. To go back, stop all writers and restore **both backups** with the old
   application. Restoring the database alone cannot recover deleted files.

The move covers the installation's built-in DeerMem files even with learning
disabled or another service selected. It does not transfer those facts into
that service. The terminal and embedded client read the database but never move
files. A memory with no user ID stays in files. The account called `default`
does have an ID. The in-memory database setting and custom storage or retrieval
implementations keep their own behavior. Project memory has a separate lifecycle.

## Reading and clearing

For file-backed memories, DeerMem fits summaries and selected facts within
the prompt budget. An invalid summary update leaves that section unchanged.

Settings > Appearance > Language also supplies the preferred language for replies
and newly learned DeerMem facts on subsequent chat turns and
replays. Explicit user language requests take precedence. Existing memories are
not bulk translated, and other memory backends retain their own language policy.
Model-native reasoning text may still use another language.
Scheduled runs and MCP task notification runs do not inherit this preference;
their replies and memory updates continue to infer language from run messages.

Mem0 search and run context apply `failure_policy.read` to invalid record
scores, categories, and metadata. `fail_open` returns an empty result;
`fail_closed` reports a read error. A malformed later record never returns a
partial memory list.

With mem0 and Honcho, `failure_policy.read` covers only the recall a run does:
its injected context and its searches. Opening, exporting or downloading your
memory reports a failed read with either value: the memory routes answer 503,
Settings > Memory shows its load error, and a data download leaves the file out
and says so. The `memory_get` and `memory_add` tools report the failure to the
model, and the run continues. An empty memory is one the service returned empty.

Settings > Memory and a synth's Memory tab list the newest 100 facts, and "Show
more" reads the next ones. Their search covers the whole memory, not only what
is on screen. Both keep successful changes visible when an older read finishes
afterward, and a failed action leaves the list as it was.

Clearing a memory, whole or for one agent, also covers what earlier conversations
said: going on in an old chat, a restart, or a compaction does not bring it back,
with any backend that can clear. What is said afterwards is learned as usual, in old
chats too. Messages from before the upgrade carry no time and count as older once
their memory is cleared. While the record of clearings cannot be read, nothing is
learned; the log says "Nothing of this conversation is handed to memory", and a later
run of it learns what is still there, not what a compaction removed meanwhile. All
Gateway processes should share the same clock.

A chat is given the memory once and keeps that text. After a clearing, the next message in
an open chat replaces it, and what the model thought until then is no longer sent to it.
You can still read that thinking in your own chats. If the record of clearings cannot be
read, the chat goes on without the memory until it can. What the assistant already wrote
in its answers stays in the chat. Without a database an open chat keeps the text it has.

An import that changes a memory counts as clearing that memory. Deleting a
custom agent also clears its memory. Reusing the name starts a fresh memory.
With database storage, importing the main chat leaves custom agents' facts
intact. File storage also replaces the shared summaries. A refused change or
an unchanged import does not count as a clearing.

With mem0, clearing gives the memory a new name there and then removes what is under
the earlier ones, and also empties the copy of that memory which the default backend
still holds in rows or files. The memory is empty from the first step on. If mem0 refuses, or takes
longer than 30 seconds, clearing reports a failure although nothing of the memory is
shown or used any more; clear it again to remove what is left. The log names it
("The memory service may still hold what was to be removed"). Deleting a custom agent
removes its memory the same way, but its deletion stands if mem0 refuses: look in the
log. Each custom agent's memory can now be read and cleared by itself with mem0, and the
main chat uses all of them. What was stored in mem0 before stays with the main chat.

DeerMem debounces pending updates independently per conversation, user, and agent.
`memory.backend_config.debounce_seconds` sets the quiet period (default 30 seconds),
and `max_wait_seconds` caps debounce deferral from the first pending update
(default 300 seconds). Activity in another conversation cannot extend that wait.
Extraction remains serial, so backlog and LLM latency can still delay completion.
Emergency snapshots of messages removed by compaction remain separate in arrival
order, so later compactions cannot replace earlier pending snapshots.
A backlog warning identifies the conversation, user, and agent at 32 pending emergency
snapshots and each doubling. These snapshots remain admitted beyond `queue_max_depth`
and stay in memory until processing. Check extraction latency when warnings appear;
process exit can still lose pending work.

Optional memory pre-screening and signal classification support TypeSafe (Jev)
and OpenAI Decisions. With `combine: auto`, their different endpoint paths keep
requests separate even behind the same gateway URL, model, and credentials.
Compatible requests to the same endpoint can still share one call. See the
[decision provider guide](../../backend/docs/GUARDRAILS.md).

The opt-in [DeerMem scope-isolation benchmark](../../backend/scripts/benchmark/deermem_scope_isolation/README.md)
checks semantic safety across facts and summaries, and fact routing across users
and agents. Failed extraction attempts are retryable execution errors, not safety passes.

For DeerMem, `memory.backend_config.storage_class: markdown` opts into tolerant
summary reads while keeping JSON writes and the existing UI. A hand-edited
`memory.json` can contain its JSON object inside a fenced `memory-json` block;
embedded backticks and later fenced notes are supported. Invalid UTF-8 bytes and
unparseable summary text are moved to `memory.json.corrupt-<timestamp>` for recovery
before rebuilding. File-access and I/O read errors preserve the original file and
fail the storage operation. If quarantine fails, storage also fails without
rebuilding over the original; retry after the filesystem issue is resolved.
`storage_path` must point to the data root directory, not an existing JSON file.
Hand-edited DeerMem summaries and fact Markdown files may have a leading UTF-8
BOM; reads accept it, while writes remain BOM-free UTF-8.

Gateway shutdown drains memory updates before closing the backend, even when
shutdown is cancelled. Before that it ends the active runs and waits up to five
seconds for them, so that what a finishing run learned is saved too. What a run
that takes longer adds may be lost. Config reload failures are logged without
aborting runtime teardown. For Kubernetes, budget `terminationGracePeriodSeconds` for all shutdown
hooks, config/backend resolution, `memory.shutdown_flush_timeout_seconds`, and
backend close plus a safety margin. The flush timeout does not bound `close()`:
custom backends must make close quick or internally bounded, or shutdown can wait
until the process is forcibly terminated.

Most agents forget everything the moment a conversation ends. DeerFlow remembers.

DeerMem can optionally suppress near-duplicate extracted facts with
`memory.backend_config.fact_dedup_enabled: true` and
`fact_dedup_similarity_threshold` (default `0.7`, range `0.5`–`1.0`).
This local, deterministic word/CJK-bigram heuristic compares facts only within
the same user, agent, and category; it is not semantic equivalence detection.
It keeps the existing ID, text, and creation time, raises confidence to the
maximum, and refreshes the source only when confidence increases. Explicit
correction replacements and facts proposed for removal are protected from
near-duplicate merging. A merge does not count as user confirmation. The gate
is off by default and does not affect targeted fact updates.

DeerFlow also includes an optional `openviking` memory backend. It uses the
official `langchain-openviking` package to capture completed turns into stable
OpenViking Sessions and recall memory for prompt injection while leaving
DeerMem as the default. It runs in `memory.mode: middleware` with either
single-user binding (`owner_user_id` + `api_key_env`) or fail-closed
multi-user / multi-tenant isolation (`user_credentials` or
`credential_provider` with optional `tenant_id` and a bounded `client_pool`) in
OpenViking `api_key` mode, and does not inherit arbitrary HTTP headers from
`ovcli.conf`.
See [OpenViking memory backend](../../docs/OPENVIKING.md) for its configuration,
behavior, and current boundaries.

Across sessions, DeerFlow builds a persistent memory of your profile, preferences, and accumulated knowledge. The more you use it, the better it knows you — your writing style, your technical stack, your recurring workflows. Memory is stored locally and stays under your control.

DeerMem and mem0 capture user inputs and final assistant replies. Assistant
turns that request tools, including malformed or provider-raw calls, are
excluded from memory extraction even when they contain visible text.

DeerMem remains the default local backend. An opt-in `mem0` backend is also
available for the hosted mem0 Platform API or API-compatible self-hosted
servers. Its token-bearing `base_url` must use HTTPS by default; plaintext HTTP
requires an explicit local-development opt-in. See the
[mem0 backend guide](../../backend/packages/harness/deerflow/agents/memory/backends/mem0/README.md).

With mem0 a synth has a memory there too, one for everybody who works with it. mem0 gets
each conversation with the synth, with the name of the person before every message. What
it keeps is up to mem0, which does not receive the synth's instructions. The owner reads
and clears that memory in the synth's settings. Changing one entry and importing are not
available. What the default backend remembered for a synth is not copied to mem0. If mem0
does not delete what was cleared, the owner is told that clearing failed; the memory is
empty all the same, and clearing again asks for everything once more.

Malformed, undecodable, or excessively nested mem0 JSON responses, non-object
envelopes, and invalid result containers are failed reads. For search and run
context they follow the configured read failure policy: `fail_open` returns empty
recall data, while `fail_closed` raises a memory read error. A read of the whole
memory always reports the failure. An invalid later page does not return a
partial list.
Listing format errors identify the failing page.

An opt-in `honcho` backend is available for self-hosted or hosted Honcho (v3
API). It builds user-model memory — long-term preferences and a cross-session
working representation — on Honcho's server side, so the backend makes no LLM
calls locally. Each user gets an isolated workspace derived from `user_id`; a
missing user id fails closed instead of falling back to a shared workspace.
Framework-hidden user messages are excluded from Honcho writes; the host's
human-input filter preserves valid user clarification answers carried in hidden messages.
If that filter raises an exception, only the affected hidden message is skipped;
other messages in the batch can still be captured.
Fact CRUD and Settings-page fact editing are not available for this backend. See
the [Honcho backend guide](../../backend/packages/harness/deerflow/agents/memory/backends/honcho/README.md).

When you create or edit a fact, DeerMem compares its text with other facts for
the same user and agent. It trims surrounding whitespace, normalizes line
endings, and applies Unicode case folding. In a person's memory nothing is changed
on a match: the Gateway answers with status 409, and the memory tools return
`Duplicate fact`. Changing just the category or confidence involves no comparison.
Sending a fact the text it already has is compared too, and therefore fails while a
second fact has the same text. Saving in Settings always sends the text, changed or
not.

In a synth's memory there is one fact for a text. When its owner adds a text that is
there, the answer is the fact that has it, which now counts as typed by the owner;
the `memory_add` tool returns `Duplicate fact`. If an edit gives a fact the text
of a second one, only the second is left, and the answer no longer has the id of the first.

A synth's memory records the origin of a fact: the person, the time and the conversation,
or the account that typed or imported it. The
owner sees `manual` for facts that were typed or imported and `conversation` or
`assignment` for all others, never who or which conversation. A corrected fact keeps its
id and its last five texts, whoever corrects it. Of these, the texts that learning from
a synth's reply replaced go first, so its replies do not push out what a person
corrected. If automatic extraction merges several facts, the merged one has a new id and
keeps their earlier texts, the last five of them.
The owner sees these texts, and a download
holds them; the synth does not get them in a prompt, a search or a tool. Deleting a fact
erases them too. Facts the owner
typed or corrected are marked (`byHand`) in the owner's view and in a download, and
an import takes the mark over. Deleting an account takes its name and id out of the
facts of every synth; the texts stay.

To learn from a conversation with a synth, the model gets at most 150 of the synth's
facts: those nearest to the conversation, and up to 20 whose review is due. It names
facts and messages by numbers that hold for one call. The Gateway looks up who said a
new fact and when; the model cannot set this. If an answer names a fact it was not
shown, or one fact in two ways, or holds a text that cannot be stored (such as one over
64 KiB), that part is not stored, and the log counts it under
`Left out of the memory step's answer`. If storing one part fails, the log says so and the
other parts are stored. The Gateway adds its instructions on these numbers to your own `memory_update` prompt too. A synth learns no user or history summary.

What automatic extraction may change in a synth's memory depends on who said what, and when:

- To correct or take back a fact that somebody said, typed, corrected or imported takes a
  later message of a person. The synth's own replies, and messages without a time, do not
  change it.
- Unless somebody typed or corrected it on a page, such a fact can still change without a
  message. The review by age, which is on by default, can remove it, and so can making room
  for new facts. Optional merging can rewrite it together with others, but not where it
  rests on a reply.
- A text that was corrected returns only with a person's message from after the correction.
- After a fact is deleted, or a person has it forgotten, conversations that began before that
  add only what a person says in them afterwards. The same holds after the memory is cleared,
  except that a conversation started by a timed task goes on teaching from new messages. An
  assignment counts from when it was written, not from when its work starts.
- If a fact changes or goes while the model is answering, the answer still counts for it
  where a person said so later than that; the rest of what it says of that fact is left out.
- A branch teaches only what is said in it, not the messages it was made with.
- A synth learns nothing from comments on GitHub, nor from its replies to them. Messages
  from a chat app whose sender has linked no account are learned like replies of the synth, not as a person's word.

A memory in the database holds 5000 facts by default. A memory in files
holds 100. `memory.backend_config.max_facts` sets another number, from 10 to 10000, for
both; files hold 500 at most, whatever it says. Where `guaranteed_categories` and
`guaranteed_token_budget` are not set, a memory in the database gives `correction` and
`preference` 800 tokens, and one in files gives `correction` 500. A configuration copied
from an older example names the smaller numbers: take these lines out to get the new ones.

A full memory in the database makes room for each fact that is added. The fact that was not
used for the longest time goes, however certain it is. A fact counts as used when a search
returns it, when a conversation uses it as described below, or when somebody adds
the same text again. A fact that a person typed or corrected on
the page never goes, also after a conversation has corrected it. When only such facts are
left, nothing is added: the page answers 409 with the code `memory_full` and the limit, or
with `fact_id: null` where the whole memory was asked for, the tool returns an error, and
nothing is learned. What had to go can be learned again.

When you lower `max_facts`, a memory in the database that holds more is not cut at once.
Each save that adds facts drops as many as it adds and up to ten more, for good, until the
memory fits. An import of more facts than a memory in the database can hold is refused with
the code `memory_too_large` and the limit, and changes nothing; one in files keeps the best
of them. The Gateway's nginx configurations pass imports of up to 32 MB. If a proxy of your
own stands before them, it must do the same.

An open conversation follows its memory. When a fact it was given is
corrected, deleted or has run out, or the memory is cleared or imported, the next message
there brings the present text, whoever sends it. Facts learned since do not change an open
conversation; a new one gets them. When a memory is too large for the prompt, a conversation
is given the guaranteed categories, what fits the message, facts that name the people who
write there, and then what was used last. A fact of a guaranteed category,
such as a correction, counts as used when given to the conversation. With
word search, so do the matching facts it receives. When the database combines
meaning and words, only the first ten matches count toward usage if included.
The usage date changes at most once a day.

Automatic extraction skips exact duplicates at apply time.
Legacy memory files are normalized when read or imported, including recoverable fact metadata, so older local data remains usable as the schema evolves. Frontend and backend normalization use confidence `0.5` when missing or invalid, default blank sources to `unknown`, and trim fact content. A stored confidence that cannot become a finite float, such as an unbounded JSON integer in a hand-edited file, also falls back to `0.5` instead of failing a memory read, import, prompt build or relevance ranking.

In the default DeerMem `middleware` mode, automatic extraction now classifies every proposed fact by scope, durability, and authority before a deterministic write gate accepts it. Personal memory accepts descriptive facts. Database storage also accepts short-lived personal facts with an expiry date. Conversations assigned to a project can also retain durable, descriptive project facts in a separate [project pool](projects.md#project-memory). A synth can retain durable descriptive project facts in its own database across conversations and tasks. The [learning instructions](synth-memory-prompt.md) explain how providers can opt in when using custom templates. Optional near-duplicate filtering is off by default. When enabled, it may discard similar preferences of different people within one batch or when one preference is already stored. One-time action permissions stay in the conversation. File-backed summaries require both user scope and descriptive authority, contradiction removals are scope-gated, and a replacement-dependent removal is applied only when its replacement actually survives validation and storage. These classification labels are extraction-only metadata, add no extra LLM call, and are not written into the fact files. The explicit CRUD tools in `memory.mode: tool` remain a separate, model-directed path. Deployments that override the bundled DeerMem prompts via `memory.backend_config.prompts_dir` must add the new classification fields to their custom templates (the `memory_update` fact/summary/removal formats and the `consolidation` consolidated-fact schema): the write gate fails closed, so an un-migrated template stops every extraction-driven fact, summary, and removal write, surfacing only through the `rejected_by_scope_gate` metrics and the high-rejection-rate warning.

The following eviction policies apply only to file storage. The `fact_eviction_*` and `eviction_*` settings have no effect on a memory in the database, and the log says so once at the start if one of the first is set.

When a fact scope reaches `max_facts`, DeerMem still uses the historical confidence-only eviction order by default. Operators can opt in to `memory.backend_config.fact_eviction_policy: hybrid-v1`, which combines bounded confidence (65%), explicit-confirmation freshness (25%), and query-driven access heat (10%). Hybrid signal metadata is collected only while hybrid-v1 or shadow mode is enabled. Automatic confirmation from lexical reinforcement signals and model-selected fact IDs is disabled: a phrase elsewhere in a batch cannot establish that the user confirmed a particular fact. Existing confirmation metadata remains readable; extraction and injection never increment it. Custom prompts may retain factsToReinforce for compatibility, but that proposal alone cannot update confirmation counters or reset staleness. Access heat is stored in a separate decaying sidecar and increases only when `memory_search` actually returns the fact, so reads do not rewrite canonical Markdown or its `updatedAt`. Hybrid mode also reserves up to a bounded number of slots (10% of the cap, at most 10; unused slots return to normal competition) from the ranking tail (`max_facts - reserved_slots` and below) for `eviction_reserved_categories` (default `["correction"]`), so high-scoring winners already well inside the cap do not consume slots needed to rescue at-risk facts below it while protection stays bounded across repeated writes. Capacity deletion remains physical, but a bounded metadata-only audit records fact IDs, categories, policy scores, and reasons without copying fact content. `fact_eviction_shadow_enabled: true` evaluates hybrid-v1 alongside the default policy without changing actual retention. This feature adds no LLM invocation and can be rolled back by selecting `confidence`.

Capacity is enforced before an extraction batch's removals are applied, so a replacement must survive eviction for its removal to land. Seats that landed removals free are then refilled by the same policy: a correction at the cap replaces its target without also evicting an unrelated fact. A replacement whose correction was rejected because eviction pushed it out stays out while that correction's target is stored, so the rejected correction never stores the new fact beside the one it contradicts. The eviction audit still records that replacement. The target of a correction that lands is removed as a correction even when eviction had already pushed it out, so the audit does not list it as a capacity eviction. Shadow mode decides its own corrections the same way, so `wouldEvict` matches what hybrid-v1 would evict on its own.

When `eviction_reserved_categories` includes `correction`, corrections take priority within that tail reserve. Other configured categories use the remaining reserved slots in score order. The audit field `reservedCorrectionSlots` counts the correction facts selected by that reservation. Note that capacity reservation only protects facts during `max_facts` eviction: staleness review (`staleness_protected_categories`, default `["correction"]`) and prompt injection (`guaranteed_categories`, default `["correction"]`) remain independent knobs, so operators expecting end-to-end protection for additional categories (such as `preference`) should configure the same categories in all three settings.

When `lastConfirmedAt` is absent, hybrid confirmation freshness and staleness review use `createdAt`. Repeated mentions in conversation do not refresh either timestamp.

File-backed memory now separates global user context from agent facts. Each user has one `memory.json` containing only the project-independent `user` and `history` summaries; every fact is a canonical Markdown file below `agents/{agent_name}/facts/`. Existing lead-agent middleware, API, Settings, import/export, and embedded-client calls that omit `agent_name` resolve inside DeerMem to the reserved `__default__` bucket. That bucket is outside the valid custom-agent name grammar, so a real custom agent named `lead-agent` has a separate fact repository and deleting a custom agent cannot delete a memory-only directory without `config.yaml`. Public agent identifiers are case-insensitive and canonicalized to lowercase. Runtime/API readers still receive a compatibility `facts` array for the selected/default agent, so the frontend does not read agent facts from `memory.json`; structured Markdown `source` metadata is projected to the historical string field at the MemoryManager boundary. An unscoped Clear All first migrates facts from unread legacy per-agent JSON without adopting its soon-to-be-cleared summaries, then removes shared summaries and facts from every agent bucket while preserving agent configuration files, so a later read cannot resurrect skipped legacy facts; an explicitly agent-scoped clear removes only that agent's facts. On first normal read, old facts embedded in the user JSON are migrated automatically to `__default__`; facts written to the earlier implicit `lead-agent` bucket are also moved when that directory is not a real custom agent. Migration and normal writes notify the configured retrieval adapter only after durable storage locks are released. DeerMem uses a scope-aware SQLite FTS5/BM25 adapter by default, stores only rebuildable derived index data under `.retrieval/` (or under `memory.backend_config.retrieval_index_path` when set; a relative value resolves against `storage_path`), and rebuilds it in the background during Gateway startup or lazily on the first scoped search. A rebuild reads only the fact directories of the memory buckets, never files below a thread's directory, so a fact-shaped file in a sandbox workspace is not indexed. A corrupt derived index is recreated automatically. When several Gateway instances share one `storage_path`, point `retrieval_index_path` at instance-local disk: SQLite's WAL mode is unsupported on network filesystems, each instance re-syncs a user's index on its next search after a peer writes, and a declared multi-instance deployment (`deployment.multi_instance: true` / `DEER_FLOW_MULTI_INSTANCE=1`) that leaves the index under the memory root logs a warning at startup. The Helm chart mounts a Pod-local `emptyDir` for it. Set `memory.backend_config.retrieval_adapter` to an empty string to disable it and use the local substring fallback. Chinese tokenization is optional; install the backend `memory-zh` extra (`uv sync --extra memory-zh`) for jieba-assisted sub-phrase search. Journaled writes, a shared user lock, and optimistic user-memory revisions prevent silent lost updates.

A failed replacement in the derived FTS5 index leaves the previous entry in place. An unrelated index write cannot commit a partial replacement.

FTS5 search selects the highest combined BM25, time-decay, and confidence scores across all matching facts before applying the requested result count. Requesting fewer results preserves the same ranking.

Set `memory.backend_config.retrieval_relevance_enabled: true` to opt into deterministic relevance/confidence ranking and query-aware injection. This **bypasses `retrieval_adapter` for search**, including the default FTS5/BM25 and custom adapters; indexing remains configured. `retrieval_relevance_weight` controls the blend and `retrieval_diversity_weight` enables near-duplicate penalties (default 0). Scoring uses at most the first 4096 characters and 128 tokens per query/fact. Search diversifies only up to `top_k`; injection diversifies guaranteed and regular facts independently until their token budgets are reached. Leave the feature disabled to retain the existing retrieval and injection behavior.

Database storage uses no file index. Its ranking compares the full text of
facts with the query it receives, without the file ranker's scoring limits.
It ignores accents and favors coverage of the query words, then confidence.
The relevance setting adds the blend and diversity penalty. Lookup tools
separately limit how much text reaches the ranker and the model.

Lexical relevance measures IDF-weighted coverage of distinct query terms, so
repeated partial matches cannot tie a complete match merely by saturating the
score. Prefix matches require one complete token to prefix the other, not just
four shared characters. For uploads, query-aware injection uses the preserved
user request rather than the prepended file descriptions; attachment-only
messages retain query-less injection. Older custom memory backends can keep their existing `get_context`
signature: prompt injection and the inherited async wrapper pass `query` only
when that callable supports the keyword and the hint is not `None`.
Search and automatic injection use the same IDF weighting for the same
user/agent candidate scope. Category-filtered search and injection's separate
guaranteed/regular token budgets can still yield different final selections.

With database storage, a person's chat receives a selection of facts in both
`middleware` and `tool` mode. In `middleware` mode DeerMem learns after a turn.
In `tool` mode the model decides when to add, change or delete a fact. A synth
in tool mode looks facts up itself. File storage gives tool mode only the shared
summaries. Setting `memory.injection_enabled: false` removes the initial memory
block in both modes and the extra search tool in middleware mode.

In both modes `memory_search` uses the first 2,000 characters of the query.
Tool mode takes a result limit (default 10).

In `middleware` mode an agent can use `memory_search` to find facts that
were left out of the initial memory block or saved later. It searches only
the memories the run may read. A reply can search eight times. Each search
returns up to ten results within about 1,500 tokens. Tool policies apply.

In both modes, database-backed DeerMem can combine word matches with
matches by meaning. When both lists have results left, every fifth place
goes to a word match. A search by words alone needs a word in common,
even with `retrieval_relevance_enabled`. Try a different wording if
the first search misses a fact.

Middleware search requires memory and injection to be enabled and a backend
that can search multiple memories, such as `deermem` or `mem0`. Subagents
cannot use it. A read failure is reported to the model. With
`failure_policy.read: fail_closed`, it ends the run.

In both modes a result is the item's text, escaped, with its date and, where several memories are searched, whose it is. In `tool` mode it also has the id, because `memory_get`, `memory_update` and `memory_delete` take it. Backends other than `deermem` and `mem0` give their facts whole, as before.

In both modes, what the model asks and what `memory_search` and `memory_get` answer stay in the reply being written. The chat, its events and downloads show that the model looked, without the question or the result, and a later message starts without them, so the model looks again if it needs to. The person whose chat it is still sees the model's thinking, which can mention what was found. Tracing, if an operator turns it on, still records the requests sent to the model, and those contain the question and the result.

An individual Custom Agent can opt out of memory without changing the global setting. Add `memory_enabled: false` to that agent's `users/{user_id}/agents/{name}/config.yaml`. The agent still receives the current-date reminder, but DeerFlow does not inject recalled memory, queue passive or summarization-driven memory updates (including manual `/compact`), expose memory tools, or add memory-tool instructions for that agent. If an existing agent is switched off, its previously injected memory block is removed from checkpoint state before the next model call while its date reminder and conversation remain. Omitting the field (or setting it to `true`) preserves the existing global `memory` behavior.

`DeerFlowClient(agent_name=...)` manages memory in the same bucket the agent
uses in conversations. An unnamed client uses the default bucket. Named clients
raise `NotImplementedError` when the backend lacks agent-scoped management.
The Gateway returns HTTP 501 for the same request.

This also applies to the `noop` backend. On a named client, `get_memory()`,
`export_memory()`, `reload_memory()`, `get_memory_status()`, `clear_memory()`,
and `import_memory()` now raise `NotImplementedError`. These methods previously
returned empty memory data with that backend.

For file storage, single-fact repository operations are genuinely incremental: an upsert/delete reads, journals, writes, and re-indexes only the addressed fact files, and returns an explicit incomplete delta rather than a cache-dependent fake full document. Summary change sets merge the supplied `user`/`history` child keys over the persisted sections so a partial update cannot erase omitted siblings; full imports normalize both sections to the complete compatibility schema before applying replacement values. Imports reject malformed fact lists or blank/non-text content with HTTP 400 before changing stored memory; recoverable legacy metadata still receives defaults. An explicit empty fact list remains an intentional clear. Manager/API compatibility methods materialize a fresh full document only when their public response contract requires one. Fact-level point operations use separate expected user-memory and fact revisions and may explicitly rebase when every addressed fact precondition still holds. Snapshot-derived operations such as scoped clear, capped create, consolidation, and trimming never replay stale delete/trim sets: a manifest conflict reloads the complete document and recomputes the operation, with a bounded retry. Fact paths use the first two hexadecimal characters of `SHA-256(fact_id)` so generated `fact_*` IDs distribute across shards. The cache token combines the shared JSON's nanosecond mtime, size, and persisted revision; this prevents coarse-mtime same-size writes from returning stale data without scanning fact files. Direct out-of-band Markdown edits require an explicit reload. Storage-specific conflicts and corruption are translated at the MemoryManager boundary; the Gateway returns conflict as HTTP 409 and a stable, non-sensitive corruption error as HTTP 500. Full-document `save()` remains a compatibility API and computes a diff before writing; malformed or missing `facts` can no longer silently erase an agent's Markdown files. Legacy migration preserves non-empty `user`/`history` before deleting an agent `memory.json`; conflicting summaries keep the legacy file and fail loudly instead of choosing a winner.

DeerMem backup imports restore saved fact contents even after those facts have
been edited, using the current stored revisions to protect the restore. Older
backups may omit fact revisions. Backup revisions are validated before the
importer substitutes current revisions. Rejected imports preserve stored memory.
Backups with duplicate fact IDs are rejected before replacing the selected bucket.
The import endpoint requires an explicit `facts` array. Omitting it returns
HTTP 422, while `facts: []` explicitly clears the selected fact bucket.
A concurrent write during import still returns HTTP 409 so the caller can reload
and retry.

For people using the database, `migrate_memory_markdown.py` and
`load_memory_sample.py --target` refuse to operate on files. The Gateway
handles the move. To try the sample on a disposable account, sign in as
that user and send the contents of `backend/docs/memory-settings-sample.json`
as the JSON body of an authenticated `POST /api/memory/import` request.
This replaces the main chat's facts. Leave out `agent_name`.

**File storage only.** Older JSON facts move to the `__default__` Markdown
bucket on first read. To inspect or run that file conversion from `backend/`:

```bash
PYTHONPATH=. python scripts/migrate_memory_markdown.py --all-users --dry-run
PYTHONPATH=. python scripts/migrate_memory_markdown.py --all-users
# A custom DeerMem root or original non-directory-safe identity can be explicit:
PYTHONPATH=. python scripts/migrate_memory_markdown.py --storage-path /path/to/deerflow-home --user-id 'test@example.com'
```

The v1-to-v2 storage migration is one-way for a running application: pre-PR code does not read Markdown facts. Before upgrading a persistent deployment, stop DeerFlow and take a filesystem snapshot or full backup of the configured memory storage root. The migration also durably retains each destructive JSON source beside the original path as `{manifest_filename}.v1.bak` before writing v2 data; an existing mismatched backup or a backup-write failure stops migration without modifying the v1 source. This local backup preserves pre-migration data but is not a substitute for a full snapshot and does not contain facts created after the upgrade.

`--user-id` may be repeated. `--all-users` discovers the existing directory-safe buckets below the selected storage root; standalone integrations that passed raw IDs containing characters such as `@` should use the original value with `--user-id`. A failed user's migration is reported without hiding the rest of the audit, and the command exits non-zero when any user fails. The automatic first-read path remains enabled, so running this CLI is not required for startup.

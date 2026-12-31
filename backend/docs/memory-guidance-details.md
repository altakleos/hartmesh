# Memory guidance details

Detail moved out of `packages/harness/deerflow/agents/memory/AGENTS.md` so the memory guide stays within the budgets in `scripts/check_agent_guidance.py`. These rules still apply; the guide links each section.

## Migration commands

With SQLite or PostgreSQL and the built-in storage and retrieval adapters,
`agents/memory/memory_files.py::move_at_start` runs off the Gateway loop after
schema initialization. It transfers each person's readable facts and thread
marks in a transaction. A move marker prevents replay after a crash. A kept
marker prevents retrying unreadable files. Whole clearings also cover agents
without a row. Keep recovery files out of subsequent imports after a clear.
See [upgrade and rollback](../../docs/guide/memory.md#upgrading-to-database-storage).

The Markdown migration and `load_memory_sample.py --target` refuse database
memories. For file-backed installations run the conversion from `backend/`:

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

It assigns agents, skills, the global `USER.md` and legacy `memory.json` to
`--user-id` (default `default`). Threads go to their `threads_meta` owner.
Run it before the Gateway moves this person's memory. If the Gateway already
moved it, preserve the old file separately and use the Memory page to import it.
Import replaces the selected memory.

## Retrieval index and ranking

The SQLite FTS5 index described here applies to file storage. Database memories use stored words.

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

## Write-side near-duplicate fact gate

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

## Relevance-aware retrieval

The deterministic lexical strategy behind issue #4495 lives in
`deermem/core/relevance.py` (token overlap + idf weights + confidence blend +
greedy MMR diversity). It never touches the persisted memory format and never
runs by default.

- A memory in the database has no index. A search ranks its items by their words
  (`rank_items` over `ItemStorage.to_rank`), without those that have run out, and looks for the
  question as a piece of a text only if no word fits.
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

## Choosing items for a run

`deermem/core/choose.py` holds pure functions for memories of thousands of items.
`DeerMem.context_with_note` calls them for a storage that `keeps_items_of` the caller (a synth's,
and a person's in the database);
for a memory in files `get_context` still formats through `core/prompt.py`.

- `choose` gives a small memory completely. Of a larger one it takes, until
  `Room.max_tokens` is reached, the guaranteed categories (by hand, then those that
  name a writer, then by last use) and then the rest by `Share`: what fits the
  message, then by last use. What fits comes as an argument, the best first, so any
  ranking will do; `rank_by_words` is `rank_items` without common words. With
  `relevance_weight` set, the blend with certainty and the diversity penalty of
  relevance-aware retrieval order the shares, never the guaranteed categories.
- The guaranteed budget is divided evenly and lies within `max_tokens`: with a limit
  of about 800 tokens or less, full guaranteed categories leave no room for the item
  that answers the question. What one
  category or share leaves goes to the others. `Share.kept` is a share's own part
  before earlier shares fill up; a share with another `heading` gets its own block.
- A text longer than the remaining space is skipped. The search ends below 12 tokens or after
  50 counted items that did not fit: counting is the dear part, so each line is
  counted once, with its line end.
- Pass `writers` only where several people write, who wrote last at the end, and their
  `names`, with those of the old note, to `rank_by_words`. The last 30 count. Names are
  ranked apart from the message, so more writers never make an item fit it less: one
  item with only a name follows every third that fits the message, and with
  `relevance_weight` a name is worth 0.25. A name matches whole words (in Chinese a
  piece of the text). Parts such as "de" or "The" count only if nothing else is left
  of the name, and a common word only with a capital.
- Cutting texts into words is dear too, so rows keep them (`words`, `cutter`), and
  `to_choose` cuts one without them once for the whole start. `rank_items` ranks
  rows with their words for a search too (`search_items` with `relevance_weight`), so
  accents make no difference there.
- The diversity penalty compares the best 300 items of a share, and only with items
  that were given.
- With `old`, the note of the last copy, changed items come first, then the
  guaranteed ones, what names somebody who joined (in a quarter of the room at most),
  and what else the note lists. `with_merged` lets an item that went into another one
  count as that one, changed.
- `Choice.used` has the items that count as used: those that fit the message or are
  of a guaranteed category. One given only because there was room does not count, or
  it would look needed for ever.
- A `Note` holds memory, id and a short hash of each text, never a text. What a correction
  says was wrong (`Item.avoid`) has a hash of its own beside it, as the model reads it too.
  `out_of_date` compares these, so a category alone, certainty or newly learned item never
  replaces a copy. Leave items that have run out by now out of its `texts`. After a failed read keep the old note with `missing=True`, so that
  the next copy still knows what to keep.

## A conversation's copy of the memory

A conversation is given the memory once, as the hidden message `{id}__memory`. The note
of what is in it is `memory_copy` in the `additional_kwargs` of a date reminder: hashes,
ids, and who has written, never a text. It is server-owned, no adapter sends it, and an
answer about a synth's conversation leaves the whole reminder out.

At each start of a run `agents/memory/copies.py` compares the note with the memory:

| Memory | Looked at | A new copy when |
|---|---|---|
| a synth's, in rows | the noted items by id with the memory's epoch, in one statement without admission | a text differs, an item is gone or has run out, the epoch differs, somebody new writes, there is no note |
| a synth's, in a service that takes names | the epoch | it differs, or there is no note |
| a person's, in rows (`storage_hook`) | the noted items by id in all memories the run reads, and the record of clearings before them | a text differs, an item is gone or has run out, the run's own memory was cleared since, the last run read others and this one may not or the other way round, there is no note |
| a person's, anywhere else | the record of clearings | the memory was cleared since |

- In tool mode a person's rows are chosen and followed in the same way, beside the memory tools.
  A synth's conversation has no copy then.
- While the copy holds, no state is written and the prompt stays byte for byte the same,
  so the model's prompt cache goes on. What was learned since is never a reason.
- `to_choose` gives all items as one JSON value. SQLite's driver lets go of the interpreter
  at every row it hands over, so beside a thread that computes each row waits milliseconds,
  and twenty starts that each read thousands of rows wait seconds for each other. Keep a
  read of a whole memory at the start of a run to one row (`_AllAsJson`).
- A synth's memory of more than `LARGE` items is read before its admission, not in it
  (`InstanceMemory.read_then_admit`): whoever starts beside it would wait at the locks for
  the read. Up to there the read takes a few milliseconds, and a second transaction gains
  nothing. The admission after the read refuses whoever was excluded meanwhile, and if the
  epoch or the revision moved, it reads once more under the locks. Return nothing before
  it, and let every change of an item move `revision` (`_changed`).
- A new copy of a smaller one is read through `InstanceMemory.admit`; ranking and
  counting stay on the caller's thread. Items, epoch and note are of one transaction.
- If the new choice has the same texts, the old message stays and only the note changes.
  Otherwise the text replaces the old one under its message ID, and
  `without_thinking_after` takes the thinking out of every answer behind it.
- A look or read that fails, or takes longer than the start has, takes the copy out with
  the thinking behind it and notes `missing`: it may hold what was deleted. As soon
  as reading works again, a run puts the text before its own message, where it changes nothing earlier.
  Where a failed read ends a run, a failed look does too.
- A person's rows are read on the threads of `database_pool.py`. A clearing and the rows change in
  one transaction there, so nothing is left to settle.
- Anywhere else a clearing of a person's memory is recorded before the memory is empty. For two minutes
  after it, and while a change is under way, the note says nothing about clearings, so
  each run looks again.
- Without a database nothing is compared, and a copy stays as it was made.
- `note_given` counts what a run was given (`Choice.used`) as used, once a day, behind
  the run.
- A backend that stores single items overrides `context_with_note`; the default gives
  `get_context` and no note. Such a backend may answer a failed read with nothing. So an
  empty answer also counts as `missing` in a conversation that held a copy, and each run asks again
  until there is a text; after a real clearing that is once something is remembered.

## Extraction cost gate and model hints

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
  An active project pool can veto a skip. For a synth learning work facts in
  its own database, the verdict is always advisory. Preserve the top-level
  `synth_memory_always_extract` flag and verdict together in the log and callback.
  Only successful extraction consumes that batch, including after a cached skip.
  The evaluator separates these pre-screen records from all gate evidence in
  both modes. See [cost reporting](MEMORY_IMPROVEMENTS.md#extraction-cost-gate-opt-in-off-by-default).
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

## Several memories of one person

`reach.readable` gives what a run may read as a list with kinds. `own` is the memory the run
has, whether of the main chat, one custom agent or a synth. `others` are the rest of what the
person has with their main chat and custom agents. A run has `others` only if it answers the person
or the host (`run_origin.sender_of_run`, which also says what a run without a stamp is).
Anybody else means `own` alone, and a synth's run never has more. A subagent of `task` gets
its parent's sender; a batch item gets none and has `own`. What the host reports back into a
conversation counts as sent by whoever wrote there last, or as unknown if that is neither
the person nor the host. What a person has with a synth is in neither kind.

The list goes with the `MemoryReader` into the storage, which refuses every other memory
whatever a call names. The person comes from the runtime, never from an argument, an id or a
saved state. A run that a stranger's message started changes nothing, notes no use and
teaches nothing.

When a person's memories are items, the first run reads at once. Runs waiting on that
read can share the **next** one if they ask for the same items with the same rights,
time and need for earlier texts. The wait counts against the read's time limit.
The storage keeps no result for a later call. Runs take turns choosing from the
immutable items in a shared read to leave time for the event loop. Each ranks them
for its own message and writers, then makes and notes its own choice.

`memory_items.read_all` reads all of a person's memories in one statement and leaves out an
agent whose deletion is under way. Ids are unique in one memory only, so a run knows an item
of another memory as `<id>@<agent>` (`@__default__` for the main chat). A change is made in the
memory that has the item, under its lock. With `Held.among_all` a text counts as there if any of
the person's memories has it: it is not added twice, and an item corrected to it goes into the
other one. Every writer holds the main chat's row first, so two never wait for each other.
That row also has the time of the last deletion in any of them.

The start of a conversation chooses from `own` in one share and `others` in a second
(`choose.own_first`). Its note has `OTHERS_TOO` beside the names, so a run that may read only
its own takes a copy with more out, whoever's run made it. A further memory is no reason for
a new copy. Of the others only the items are compared: a cleared memory has none left.

A custom agent's items go in the transaction that records its deletion (`forget_agent`), which
also sets `one_cleared_at`, so that no earlier reply brings them into another memory. A deletion
that nobody ended is finished by the next reader after ten minutes, if the agent is gone; an
agent that is still there keeps its items. Whoever makes an agent calls `deletion_ended` first:
nothing of an earlier one of that name is the new one's. Of a deleted account nothing is read,
and no clearing makes a row for it again.

The learning step works later than the run. It is bound to `others` only if the run read
them: `reach` marks what it hands over (`OWN_MEMORY_ONLY_KEY`) if not. It reads all items in one statement and shows the
model where those of another memory are. A new item goes into `own`, unless the text is there;
a change goes to the memory that has the item. Whether a conversation is older than a
clearing is asked for the memory that a change is made in. Nobody else's message, and nothing
said before a branch was made, is handed over.

Tests: `tests/test_person_reads_all_memories.py`, `test_learning_over_all_memories.py` and
`test_choice_over_all_memories.py`.

## Items kept for a time

Only a person's own memories in rows (`memory_items.takes_short_lived`); a synth's takes none.

- The learning step stores what passes the write gate but for `durability: temporary` with
  an end (`expiresAt`): the model's `expected_valid_days`, 30 at most. A lasting item never
  becomes one that ends. One that ends becomes lasting when it is changed or typed on a
  page, or learned as lasting from what a person said. Review and merging pass it by.
- A memory holds 20 at most; the oldest goes. They count toward no other limit.
- One that has run out is in no read (`memory_items.where` and `all_of` leave it out) and
  its row goes with the next learning step or import (`drop_run_out`). Neither is a deletion.
- A download gives `expiresAt`, and an import keeps it, no later than 30 days ahead. A
  memory in files drops it.

No written summary: the step writes none into rows, no run reads one, and an import
drops those of the file.

A program without the Gateway brings the schema up to date before its first use of such a
memory (`engine.bring_schema_up_to_date`), once for each process, and moves nothing.

## Memories by name

mem0 is the one bundled backend with `bind` and `remove`. Without a database, as in the
embedded client, it is called unbound: it keys every agent by the account, never sets
`agent_id` and raises for a single agent's clearing.

With one, `persistence/memory_clearings.py` keeps a number for each memory of a person and
`names.py::memory_text` turns name and number into one text. The first name of the main
chat is the plain account id, so what was stored before stays there. The main chat writes
to its own memory and reads those of all custom agents too, as it always did.

Clearing, in order: the number goes up in the transaction that records the clearing; the
default backend's copy of that memory is emptied (`removals.empty_default_copy`), because
a change back would show it; everything under earlier names is removed. The last two run
side by side and both are tried. A crash after the first step leaves an empty memory, and
the next clearing asks for all earlier names again. A save that was on its way ends under
the earlier name, where nobody reads it. Whatever backend is configured, a clearing it carries out
raises the number, and so does deleting a custom agent, so that a change to mem0 later does
not bring anything back.

Deleting an agent does the same with its own names once the deletion is recorded; whatever
is left is in the log. If nobody can say whether the agent is gone, it counts as deleted
but nothing is removed. Deleting an account asks for every name, those in use too, at each
look, also at the last one, for which the process keeps the names: their rows are gone by
then. `remove` is a blocking call of unknown length: it has its own four threads, so a
service that hangs takes none from file work, and emptying the default copy is file work.

A persistent instance's memory has its epoch as the number. `reach.clear_instance` raises it
and then removes every earlier name; what the owner is told is the same as for a person. A
deletion of an instance, or of an account with its private ones, takes every name up to the
present one. Tests: `tests/test_synth_memory_names.py`.

`tests/_named_memory_backend.py` is a backend with both calls, which can store late;
`tests/_mem0_standin.py` stands in for the mem0 service and records in `rejected` what its
documentation does not describe. Tests: `tests/test_memory_names.py`,
`tests/test_mem0_memories_by_name.py`, `tests/test_person_memory_names.py`,
`tests/test_memory_removals.py`.

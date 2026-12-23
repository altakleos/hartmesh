> Upstream reference: examples of upstream UI and optional features may differ
> from HartMesh. See [HartMesh product scope](../FRONTEND_ISOLATION.md#product-scope)
> and [this adoption record](../plans/2026-11-16-upstream-adoption.md) for supported
> surfaces, adaptations and deferred behavior.

# Sub-Agents

## Optional checkpoint history

The Gateway can save checkpoint history for ordinary subagent executions. This
is disabled by default.

The default configuration already sets `database.backend` to `sqlite`.
Keep the `database:` settings unchanged. In `config.yaml`, set
`subagent_runtime.checkpoint_enabled` to `true`:

```yaml
subagent_runtime:
  checkpoint_enabled: true
```

Restart the Gateway for the change to take effect. Parent and child checkpoints are saved in the same SQLite database selected by the host. When the host uses the default `database:` configuration, this is `deerflow.db` under `database.sqlite_dir`.

This option currently supports SQLite; PostgreSQL and memory storage are not
supported. Both `full` and `delta` checkpoint channel modes are supported. Keep
the database on persistent storage to retain history across Gateway or
container restarts. This option is independent of `run_events.backend`, which
can remain `memory`.

The Gateway owns a second saver on the persistent subagent event loop. Subagents
using this checkpoint runtime share it, while the parent keeps its own saver and
both connect to the same checkpoint database. Each child execution gets a
distinct non-root namespace under its parent node. Child messages remain outside
the parent transcript and its root message stream.

The normal `task` delegation flow supplies the required parent graph context.
Calling the executor directly from a parent graph node can also save history
when it inherits that context and uses the installed checkpoint runtime.
This option covers direct delegation from the parent graph. If a subagent
dispatches another subagent, the nested execution runs with checkpoint history
disabled. Tool calls and results within a recorded subagent can still be
retained in its checkpoint history. Checkpoint history for items executed through `batch_task` is not included.

Child checkpoint metadata includes `deerflow_subagent_execution_id` and
`deerflow_subagent_name`, plus `deerflow_parent_run_id` and
`deerflow_subagent_tool_call_id` when those identities are available. Use the
server execution ID to distinguish attempts; provider tool-call IDs can repeat.
The inherited checkpoint parent map retains the parent checkpoint reference.
Readers can use these fields to attribute retained history without inferring
ownership from timestamps. Concurrent children do not have a single global
execution order.

This option stores historical evidence and adds checkpoint writes and storage
usage. It does not add a history UI or automatic subagent recovery. Standalone
embedded clients and direct factories retain their existing checkpoint-disabled
behavior unless they explicitly install the matching checkpoint resource
lifetime around a persistent parent graph.

Child checkpoint history is not automatically pruned by the existing checkpoint
retention policies. Each child execution has its own namespace, whose latest
checkpoint and ancestor chain are protected. Deleting the entire thread is
currently the only supported way to reclaim this history. Storage usage grows
with retained child executions.

The Gateway closes admission and drains child execution, stream cleanup and
checkpoint writes before closing the child saver. The parent saver remains open
through that drain.

### Inspect one thread's child history

To see how much history has accumulated for ordinary `task` delegations, run
the following command from the repository root. Supply the path to the
Gateway's SQLite checkpoint database and the thread ID.

```bash
uv run --no-sync --project backend python backend/scripts/subagent_history_inventory.py \
  --db /path/to/deerflow.db --thread-id YOUR_THREAD_ID
```

The command opens the database in read-only mode. For a database in WAL mode,
SQLite may create `-wal` and `-shm` sidecar files in the database directory.
If the directory is read-only, both sidecar files must already exist and be
readable. See the [SQLite WAL documentation](https://sqlite.org/wal.html#read_only_databases).

The JSON report lists each child namespace in the thread with the available
execution and parent run IDs.
A namespace with only writes or conflicting execution metadata still appears
with its counts and a null execution ID. Both counts measure logical rows at
the same instant, even if another delegation commits during the read.

`unknown / retained` means the database has no conclusive record that the
execution's checkpoint writer has finished. A completed or timed-out task can
therefore still have this status. The inventory leaves the history in place.

### Checkpoint resource ownership

All native subagents share one persistent event loop. The Gateway installs the
optional child saver inside the parent saver's lifetime. Capture that runtime
before dispatch and replace the inherited saver in a copied runnable config;
LangGraph's inherited reference takes precedence over a compile-time saver.
Identify strict-msgpack serializer clones by their underlying connection,
because a clone can share its original saver's connection and lock.

Extend the ambient checkpoint namespace with the server execution ID and retain
its parent map. Keep checkpoint coordinates out of the explicit child invocation
config, which can reset the namespace on newer LangGraph versions. Drain complete
child execution and cleanup before closing the saver or stopping its owner loop.
Delta schema normalization can copy middleware; audit both global authorization
and subagent tool restrictions on the final instances before creating the graph.

## Delegation behavior

Web chats accept direct model choices such as “ask MODEL to handle this”, “use MODEL for this turn”, and “from now on use MODEL”; Chinese equivalents are supported too. A child choice leaves the main model unchanged, a one-turn choice leaves defaults unchanged, and a conversation choice uses the existing browser-local thread override without changing account preferences. Choices resolve against available configurations and optional `models[].aliases`; ambiguous names or scopes show a selection card before execution, while delegation still requires enabled subagents (Ultra mode).

When a sub-agent ends with `return_direct=True` tools, including tools contributed by extension middleware, their outputs are returned in tool-call order. A failed tool marks the task as failed while preserving the batch outputs.

If a model stream ends before the sub-agent finishes requesting tools,
the tools in that reply do not run. A result marked `model_stream_interrupted`
is partial. Check earlier actions before repeating work. An interrupted
batch item gets no automatic retry and cannot release dependent items.

After its stream closes, a cancelled sub-agent keeps its execution slot until
sandbox cleanup and extension task-stop notifications finish under their existing
error and timeout policies. Repeated cancellation does not abandon this cleanup.
Task-stop reports an interrupted execution as aborted, preserving any completed,
failed or timed-out outcome already published before cancellation.

The worker saves sub-agent step history separately from the live stream. It
retries a batch only when the store confirms that no event was committed, such
as after a transient database error before commit or a successful JSONL rollback.
After three consecutive failed attempts, an uncertain write, or cancellation by
the store, the worker releases the buffer and stops saving sub-agent events for
that run. Live events and task results still reach the caller, but reloading
the run can show an incomplete history. The `subagent history incomplete` log
lists the unconfirmed and skipped event counts and a sample of affected task IDs.
Unconfirmed events may already be in the store.

Ordinary `task` calls accept `context_mode="isolated"` (default) or
`context_mode="snapshot"`. Isolated tasks receive their delegated prompt as
before. Snapshot tasks also receive the parent's retained conversation and
compaction summary, captured at dispatch as historical background. This helps
handoffs that depend on earlier requirements or failed approaches, at the cost
of additional input tokens. Retained text, tool-call descriptions/results, and
JSON-serializable media input blocks are carried over. Binary or otherwise
unserializable media blocks become an explicit omission notice; surrounding
conversation remains available. Parent system prompts, hidden framework
messages (such as injected memory and todo reminders), reasoning blocks, tool
execution metadata, and pending tool calls are excluded. Tool-call descriptions
require a retained matching result, including calls alongside the current task.
Valid hidden user clarification responses remain part of the conversation. The child
keeps its own role, model, tools, and skill restrictions. Parent tool records
cannot satisfy child execution checks. Parent and child histories evolve
independently afterward. The same skill-file isolation and workspace-sharing
rules apply in both modes.
Snapshot mode does not restore already-compacted messages or promise prompt
cache reuse. Durable `batch_task` items still require self-contained prompts.

Native document blocks are retained in snapshots. Their textual content, titles,
and context use the same reserved-tag and input-boundary neutralization as other
historical text; encoded media and URL sources are preserved without decoding.

For a manual, synthetic comparison of complete handoffs and snapshots, see the
[context snapshot evaluation](../../backend/scripts/benchmark/context_snapshot/README.md).

Custom Agents support an optional Unicode display name, including Chinese and
emoji. Open an agent's **Agent settings → Display name** to set it (up to 100
Unicode code points), or leave it blank to show the existing identifier. Control
characters and bidirectional formatting controls are rejected; ordinary multilingual
text and emoji are supported. Invisible-only names and invisible formatting
characters such as zero-width spaces are rejected. Invalid display names in
older or hand-edited storage fall back to the agent identifier when read;
a warning identifies the affected agent.
Re-bootstrapping preserves valid display names. The gallery,
chat header, and welcome page use this label; URLs and API calls continue to use
the stable English `name`. API callers can pass `display_name` to agent creation
or update requests; an omitted update preserves it and `null` clears it. The
same optional field is supported in the agent's `config.yaml`.

The new-Agent page confirms creation only after the latest `setup_agent` call
succeeds and the persisted Agent can be read back. A tool failure or an
unconfirmed write keeps the draft visible and restores **Save agent** so the
operation can be retried instead of reporting a false success. Read-back results
from a superseded Save attempt cannot change a newer attempt or its feedback.

Saving an unrelated Agent setting preserves its existing thinking and reasoning
defaults, including while the model catalog is loading, unavailable, or missing
the configured model. Explicit reasoning edits are saved independently; choosing
a different known model clears defaults that the new model cannot support.
Saving a model switch waits until the selected model is available; unrelated
edits remain saveable without the catalog. Incompatible saved reasoning values
are shown explicitly so they can be replaced with Inherit or a supported value.

In web chats, an Agent's thinking and effort settings take precedence over the
mode preset. A dispatch-only Agent can turn thinking off and still delegate in
Ultra. If you switch to a model that requires thinking, it runs with thinking
enabled. A model configured with `on_disable_request: reject` still rejects
an explicit API request to disable it. An effort you pick in one chat stays
with that chat when you change the effort in another. Choosing a mode or
model in the same chat resets its effort choice. So does switching to a
fallback when its model disappears from the catalog. Explicit API settings
take precedence over Agent defaults.

Custom Agents migrated to `agent_storage.backend: db` remain editable through
Agent settings and `update_agent` while the importer retains their old files
for rollback. See [Agent Storage](../../backend/docs/CONFIGURATION.md#agent-storage)
for the migration procedure.

Custom Agents can also be moved between DeerFlow users or deployments from the
Agents gallery. **Export Agent** downloads a versioned
`*.deerflow-agent.json` package containing the portable definition and
`SOUL.md`; **Import Agent** validates that package and lets the receiving user
choose a local name. Invalid packages show validation messages so you can correct
the package and retry. Imports never overwrite an existing agent. Packages carry
model, tool/MCP, skill, knowledge, sub-agent, reasoning, and memory-policy
settings, but deliberately exclude memory contents, conversations, credentials,
and operator-owned GitHub bindings.

Sub-agents are an optimization, not the default response to a complex request.

After Stop interrupts a delegated task before it returns a reply, the next user
turn marks that earlier task as cancelled in the agent's durable context so it
can retry. Existing replies are preserved. Older replies without status metadata
may still appear in progress; their outcome is not inferred from their text.
The durable delegation ledger distinguishes calls by run, provider tool-call
ID and the response that issued them, so a later user turn, or a later response
in the same run, can reuse an ID without replacing earlier work or escaping the
per-run delegation cap. A `task` call that needs approval keeps its ledger entry
across the pause: the approved call records its result there, and a rejected or
denied call is recorded as cancelled.

The lead agent can spawn sub-agents on the fly — each with its own scoped context, tools, and termination conditions — when delegation has clear net benefit from real parallel latency, specialist capability, or context isolation. It keeps interdependent scopes and overlapping side effects out of parallel dispatch; a bounded sequential chain can still run in one sub-agent when specialist or context-isolation benefit clearly wins. The lead uses the fewest useful sub-agents and re-evaluates later batches instead of fanning out solely because a task is large or multi-step. Sub-agents report back structured results, and the lead agent verifies and synthesizes them into a coherent output. Deterministic tool receipts cover both direct tool messages and state-updating `Command` results such as delegated `task` responses; when the receipt ledger reaches its context budget, it retains the newest actions and their original receipt IDs. Operators can disable this provenance layer with `verification.receipts_enabled: false`. Their configured skills are resolved from the same user-scoped catalog as the lead agent, so user-owned custom skills remain available without exposing another user's version. An unset sub-agent `skills` list inherits the lead agent's `available_skills`, an empty list (`[]`) disables skills for that sub-agent, and an explicit non-empty list applies independently of the lead agent's skill list while still enforcing the caller's skill authorization. Their allowed skill files are available to their tools, including shell commands where enabled.

A `task` sub-agent can reuse the lead's sandbox when their effective skill
views match. A restricted sub-agent that needs its own skill view initializes
it on its first sandbox tool call. This requires a provider that can isolate
skill files and share the thread's workspace, uploads, and outputs across
sandboxes. In ordinary conversations, Local with host Bash disabled and AIO
with shared thread mounts support separate views. Managed Work and Storage
Spaces keep the workspace and skill projection admitted for the execution.

E2B can install a restricted skill view, but it copies thread data. A live
`task` can reuse its lead's sandbox when both use the default shared catalog
and the lead's explicit `skills` list produces the same effective view as the
child's. An unrestricted lead provides no verified restricted view for reuse.
BoxLite, Tenki and OpenSandbox also copy thread data and do not implement
restricted skill filesystem projections. A task requiring a separate view
reports a sandbox tool error on these providers.

Embedded hosts that inject request-scoped `skill_storage` into
`assemble_lead_agent()` need a provider with shared thread storage for restricted
sub-agents, even with matching explicit lists. A provider with shared thread
storage is also required for agents with different skill views and for durable
`batch_task` workers with restricted views.

Their internal AI and tool messages stay scoped to the delegated graph instead of entering the parent chat stream. Reloaded thread history enforces the same boundary: callback-captured sub-agent AI responses remain available in run-event diagnostics but are excluded from the parent transcript, while the parent `task` result remains attached to its subtask card. Long-running sub-agents compact older history when summarization is enabled and re-inject the summary as guarded, hidden durable context before continuing, so recent assistant/tool activity remains grounded in the task. Their system instructions, including the role and report contract, survive compaction; if only those instructions and the current request would be summarized, compaction is skipped. Provider/model request failures are reported as failed sub-agent tasks rather than successful results, so the lead agent and Web UI can react to them correctly. Concurrent parent runs also receive independent server-side sub-agent execution IDs, so a provider that reuses a tool-call ID cannot make one run poll, cancel, or clean up another run's background task. Collapsed sub-agent cards show the effective model and, when the provider returns usage metadata, a cumulative token total that updates after each completed sub-agent LLM call and persists after a reload. When token usage tracking is enabled, completed sub-agent usage is attributed back to the dispatching step from that run's terminal tool-message metadata rather than a process-global provider-ID cache.

When expanded sub-agent cards load persisted steps, delayed history responses
fill missing timeline entries without replacing complete steps already received
from the live stream with truncated previews.

Sub-agent cards keep unrecognized structured task statuses in progress. Accompanying
result text does not turn an unknown status into success or failure.

With token tracking enabled, the parent run's `llm_call_count` includes each
completed model call by a `task` sub-agent, even when the provider omits token
usage. If usage is still missing when the task ends, the parent increments
`missing_usage_calls` for that model and the run's cost stays unknown.
An explicit zero counts as a call without marking usage as missing.

The parent retains completed calls even if the sub-agent is cancelled or
times out before its next progress update. The parent counts each call and
its tokens once, even if the final report repeats a progress snapshot.

For `tests_passed:go test ./...`, packages marked `[no test files]` or `[no tests to run]` do not veto a passing summary from another package. Runs with only zero-test package summaries remain `UNVERIFIED`; failures still take precedence. Under `-v`, a record whose per-case lines are all `--- SKIP` also remains `UNVERIFIED`: Go exits 0 and prints the same `ok` banner, so nothing ran to pass. Non-verbose output cannot separate an all-skipped package from a passing one and stays trusted as recorded. This checks recorded execution evidence, not claim correctness.

For `tests_passed:cargo test`, a complete passing target summary can coexist with
empty unit, integration or documentation targets. Complete zero-pass successful
summaries do not veto that sibling evidence. All-empty or all-ignored runs and
bare `test result: ok` banners remain `UNVERIFIED`; incomplete zero-test summaries
are kept as vetoes, and failures still take precedence.

For `tests_passed:python -m unittest`, a complete `Ran N tests in ...s` / `OK`
summary must include at least one ordinary passing test. Skips and expected
failures do not count as passes. Successful runs with all-skipped,
all-expected-failure, empty or incomplete summaries remain `UNVERIFIED`;
nonzero exits, failures and unexpected successes still take precedence.

For `tests_passed:node --test`, complete TAP or spec counter summaries must
contain an actual pass and no failed or cancelled tests. Individual TAP `ok`
points do not prove the run passed. Empty, all-skipped, all-todo, incomplete or
inconsistent summaries remain `UNVERIFIED`; execution and shell-provenance
checks still apply. Summary detection uses the complete recorded tool output
before retaining a bounded diagnostic tail, so later TODO stacks or warnings
do not erase the test evidence. Complete, consistent Node counters take
precedence over incidental log text such as `12 passed` or `2 errors`;
independently shaped summaries from other runners still contribute evidence.
Pytest sibling summaries retain warning counts and the optional human-readable
duration suffix printed for runs lasting at least a minute, such as `(0:01:05)`.

`tests_passed` evidence pairs each command with its own result, even when a
provider reuses a tool-call id in a later response. Each run stays a separate
entry in execution order, so a later failing run is decisive and an earlier
run's output is never credited to another command.

When the sandbox supplies a numeric process exit code, `tests_passed` evidence
uses it before interpreting output such as `Exit Code: 7`. A passing process
that prints this text therefore retains its successful execution status. Older
checkpoints and providers that return plain strings keep the existing trailing
exit-marker fallback. A zero exit code still requires a passing test summary;
failed summaries are rejected, and missing or zero-test summaries remain
`UNVERIFIED`.

For Maven and Gradle test acceptance, a `BUILD SUCCESS` / `BUILD SUCCESSFUL`
banner alone remains `UNVERIFIED`: builds can succeed without running tests.
Complete `Tests run: N, Failures: F, Errors: E, Skipped: S` or `N tests completed`
summaries establish a hold only when at least one test ran without a reported
failure. Zero-test or all-skipped modules do not supply positive evidence;
failures in any module take precedence over passing counts.

For file acceptance criteria, an empty regular file in the shared workspace can satisfy `file:<path> exists` and `file_written:<path>`, including on remote sandboxes. It fails `file:<path> non-empty` with a deterministic empty-file result. On the local sandbox, every file criterion that reaches path resolution authorizes `sandbox:execute` before resolving the path or probing metadata; a revoked permission returns `UNVERIFIED` without revealing whether the file exists or how large it is. The `task` and `batch_task` entry points make this admission decision on the event loop that owns the run, so authorization providers that must be constructed on a running loop keep working; the offloaded checklist carries the decision instead of reconstructing the provider in its worker.

To require CSV header columns, set a `task` or `batch_task` item's criterion to
`file:../outputs/report.csv csv-columns:["id","name"]`. The JSON array must contain
unique, nonempty, UTF-8-encodable column names. Names match exactly (case and
whitespace included), in any order; extra columns are allowed. Checks read only a bounded prefix and parse
the first comma-separated logical record, supporting double-quoted fields, doubled
quotes, embedded newlines, and an optional UTF-8 BOM. Data rows are not validated.
Empty files, missing required columns, malformed or invalid UTF-8 headers, and
empty or duplicate header names return `does not hold`. Headers over **50,000 bytes**, incomplete reads,
invalid criteria, unavailable workspace access, or exhausted read budgets return
`UNVERIFIED`. A large file can satisfy the check when its complete header fits the
budget. A definite syntax error within that header remains a checked negative
regardless of later data rows; truncated quoting remains `UNVERIFIED`.
Reads use the same authorized, scoped transport as JSON checks below:
50,001 bytes maximum; remote reads have a 5-second command timeout (10 seconds for
the provider call). Local reads and parsing share a cooperative 5-second deadline;
remote parsing has its own 5-second deadline starting after the read returns.
These checks do not interrupt an in-progress filesystem or parser call. Concurrent
writes are not an atomic snapshot. This does not validate data types, row counts,
or business meaning.

To request JSON syntax validation, explicitly set a `task` or `batch_task` item's
`acceptance_criteria` to `["file:../outputs/report.json json-valid"]`. Checks cover only
complete UTF-8 JSON files within the shared workspace, up to **50,000 bytes**.
Valid syntax returns `holds`; empty files, syntax errors, non-UTF-8 content, or
`NaN`/`Infinity` return `does not hold`. Oversize files, incomplete reads, out-of-scope
paths, or parser resource limits return `UNVERIFIED`.
Reads are capped at 50,001 bytes to detect oversize content. Remote results are checked
for a completion marker, the read exit code, and the probed size. Remote providers lacking
the required probe tools leave the result unverified rather than falling back to full-content
reads. Concurrent writes of the same size do not yield an atomic snapshot.
Ordinary asynchronous tasks and batches authorize sandbox access once per checklist,
including when a remote sandbox is already attached. Denial prevents file probes.
An ordinary task reports the file as `UNVERIFIED`. A batch denied before acquiring
a sandbox records no acceptance verdict. Direct synchronous local checks also
recheck permission before opening the file.
Remote probes report missing files only with a searchable ancestor and in-scope canonical path;
inaccessible directories remain `UNVERIFIED`. UTF-8 BOMs are rejected. Top-level scalars,
duplicate keys, and syntactically valid large numbers can pass, without validating schemas,
fields, or business semantics. Files ending in `.json` are not
checked automatically. This criterion standardizes verdicts, path boundaries, and read limits
instead of requiring ad hoc bash/Python checks, and makes insufficient evidence explicit.
Execution completion status and automatic retry policy are unchanged.

To require specific fields, use
`file:../outputs/grading.json json-keys:["summary","expectations"]` with
`task` or `batch_task`. Names must match top-level keys exactly, including
case and whitespace. A dot is part of the name. Extra keys and any values,
including `null`, are allowed. Missing keys and non-object roots return
`does not hold`. Supply a nonempty JSON array of unique, nonempty strings
that can be encoded as UTF-8. An invalid list returns `UNVERIFIED`.
Names containing control tags or input boundaries use JSON escapes in
the stored list so they still match literally. Keep the criterion within
500 characters after escaping. A longer file criterion or a path changed
by control-tag filtering stays unverified. The parser reserves whitespace
followed by `json-keys:`, `csv-columns:` or `markdown-headings:` inside file
criteria, so avoid these sequences in filenames. JSON key and Markdown
heading lists can span lines. Keep the CSV column list on one line.

Use `file:../outputs/report.md markdown-headings:["Executive Summary","Risks"]`
with `task` or `batch_task` to require Markdown headings. Supply a nonempty JSON
array of unique, nonempty strings. The check recognizes ATX headings with
one to six `#` markers, up to three leading spaces, and a space or tab after
the markers. It trims surrounding spaces, tabs and optional closing markers.
Names match exactly, including case, internal whitespace and literal inline
Markdown. Headings can appear at any level and in any order. The check skips
opening YAML frontmatter, fenced code blocks (including fences in lists)
and HTML blocks such as comments. It ignores Setext headings and section bodies.

The file must be valid UTF-8, may include a BOM, and must be read completely
within 50,000 bytes. Missing files, invalid UTF-8 or missing headings return
`does not hold`. Invalid lists, out-of-scope paths, oversized files, incomplete
reads and Markdown nesting limits leave headings `UNVERIFIED`. The verdict
leaves execution status and retry policy unchanged.

Each batch records which literal lists it supports at submission. Older
batches may have lost the original spelling. A JSON key or Markdown heading
requirement stays unverified if the batch predates support for that check.
Other checks still run.

Content-less sub-agent final messages report `No response generated` instead of the literal text `None`. A content-less provider-error fallback reports its structured error detail when available.

An ordinary `task` also receives a defensive snapshot of the dispatching run's current uploads. This lets eligible sub-agents use `list_uploaded_files` to find earlier-turn files without returning same-turn attachments as historical. Delayed or recovered `batch_task` workers leave this tool disabled because they have no valid turn-local upload boundary.

Embedded Python uploads use the same captured content for the saved document and its Markdown conversion, even if the caller's source changes during upload. Converted Markdown receives a free filename with a numeric suffix on collision, preserving user-authored Markdown and companions from earlier uploads. The upload response reports the actual companion filename.

历史上传发现支持稳定续页：`list_uploaded_files` 默认每页 20 项、最多 100 项，
将返回的 `next_cursor` 作为下一次调用的 `cursor`，保留相同过滤条件，直到末页不再
返回游标。目录元数据或调用上下文变化时会明确要求重新枚举；详情见
[文件上传文档](../../backend/docs/FILE_UPLOAD.md)。

Native subagent hard timeouts publish `TIMED_OUT` at the execution deadline while cleanup continues under supervision. Durable batch workers wait up to 60 seconds for cleanup before recording the published outcome and applying the configured retry policy. Unfinished executions retain capacity and sandbox leases until teardown finishes; keep work idempotent because retries may overlap late cleanup.

Durable `batch_task` workers use one app-owned plugin snapshot for tool assembly and execution. Recovered tasks adopt the new worker's plugin snapshot after a Gateway restart; plugin objects are never stored in durable task records.

Batch items can declare `depends_on` using other keys in the same batch. Ready
items run without waiting for unrelated work; waiting items consume no execution
slot. For a user-requested summary or delivery after background work, the optional
`continuation` argument registers one lead-Agent follow-up. The existing Goal
keeps ownership when active. See [batch dependencies and follow-up](../../backend/docs/BATCH_CONTINUATION.md)
for authorization, cancellation, recovery and result semantics.

After an ordinary source run failure, including at the step limit, accepted
batch items continue. The Gateway suppresses pending or dispatching automatic
follow-ups and stops any run those follow-ups already launched.

On source run interruption, user rollback, a token or loop hard stop, or an
interrupted tool stream, the Gateway cancels batches with a pending or
dispatching automatic follow-up. Each
cancellation is attempted independently. Use the batch panel to stop batches
submitted without a follow-up.

Ordinary `task` delegation and explicit durable `batch_task` execution share the startup-scoped `subagent_runtime` process capacity. Batch mode keeps large independent item sets in SQL with separate total, live, and running limits, restart recovery, bounded results, and a thread-scoped Web UI panel. The panel pages through bounded previews on demand and opens a selected item’s stored report and captured evidence for review. Citations open the matching saved excerpt without contacting the provider, and an open result refreshes until the item finishes and when the item list observes a later retry. Closed result dialogs do not fetch full details. Bulk stored results remain available through the owner-scoped JSONL export, while internal execution and authorization context never enters owner-facing responses. If the batch worker is later stopped or disabled, threads with persisted batches retain read-only item inspection and JSONL export; execution controls remain disabled until the worker is running again. See `config.example.yaml` and [the implementation contract](../../docs/plans/2026-08-24-subagent-batch-capacity-implementation.md) for limits and recovery semantics.

When the items of a batch differ only by a number, such as chunk files `chunk-1.csv` to `chunk-M.csv`, the lead passes `item_template` instead of `items`: one `prompt`, an optional `key` (default `item-{n}`) and optional `acceptance_criteria`, each with `{n}` where the item number goes, plus `count` and an optional `first` (default 1). `batch_task` builds the items in code before submission, so the tool call has the same size for any count and the model does not write out a long list, which its output limit would cut short. The built items are submitted, stored and shown exactly like listed ones. Before any item is built, `count` is checked against `max_items_per_batch`; the item with the highest number is built first, and `count` times its size (key, prompt and criteria) must stay within 10,000,000 characters, about 100 characters per item at the 100,000-item ceiling. Longer shared instructions go in a file the prompt names, or the work is split into several batches. `first` is at most 1,000,000,000, and the template's criteria have the same 20 × 500 character bound as `task`, checked again after `{n}` is replaced. The build runs off the event loop. Only the literal `{n}` is replaced, template items carry no `depends_on`, and a call gives either `items` or `item_template` (an empty `items` list counts as absent).

Each model response can create a batch even when the provider reuses a tool-call
ID. A new batch's submission receipt counts its items as pending.
Replaying the same call with the same request returns the stored batch ID
and status. Replaying it with different work returns a submission conflict.

Before upgrading, pause new submissions, let in-flight submissions finish, and
check any missing receipts in the thread's batch list. Switch all Gateway or SDK
processes submitting to the same database to the new version before resuming
submissions. Existing batches remain available by their
original IDs. A call that matches an older batch's tool-call ID on the same
thread may return a conflict because the old record cannot identify the model
response that submitted it. Check the existing batch before retrying. To submit
new work when an old ID keeps conflicting, start a new thread.

Queued requests finish removing their queue entry and returning any transferred
slot before cancellation propagates. The cleanup waits for the capacity lock
without its own deadline. Cancellation during timeout cleanup takes precedence
over the queue timeout.

While durable batch tools are available, a later owner turn can explicitly inspect selected results with `read_batch_result(batch_id, position=0, offset=0, max_chars=4000)`. The reader is restricted to the current user and thread, including in explicitly bound SDK graphs. It returns one window of a JSON document containing the stored report, execution/error state and separate acceptance criteria/verdict, without starting or waiting for work. Concatenate `content` windows before parsing: pass `next_offset` and the returned `revision` as `expected_revision` until `next_offset` is null. A changed item returns `restart_required`; discard prior windows and start at zero. Use `next_position` for a selected next item within `batch_status.total_items`. The maximum window is 8,192 characters; metadata shares the window budget, and JSON response framing adds overhead. `result_truncated` means storage already capped the report; continuation cannot recover discarded content. A succeeded item is not an accepted task, and unchecked criteria remain UNVERIFIED. No automatic result ingestion, waiting loop or UI change is added.

The complete escaped response also fits within 10,000 characters and the bound host's positive `tool_output` externalization/fallback limits, so normal budgeting preserves continuation JSON. Smaller limits can shorten a window; `budget_too_small` means the operator must raise the budget instead of retrying a zero-length page. Limits too small even for that error envelope cannot provide a usable structured response. Explicit SDK graphs with a custom output-budget middleware should supply the same `AppConfig` through `SubagentRuntime`; default graphs use default reader limits.

Offline acceptance: `cd backend && PYTHONPATH=. uv run --locked pytest tests/test_batch_result_reader.py -k 'real_submission_worker or sdk_factory_graph' -q`. This exercises real submission, deterministic worker completion, database reopen and registered graph consumption; external model execution is replaced by a fake model/executor.

Durable knowledge-research results also export nullable `result_artifact.knowledge_sources` snapshots. Each retained source pairs a citation ID in the stored report with the exact excerpt captured by `knowledge_search` or a delegated `task`, plus its RAGFlow dataset/document/chunk locator and pages. The existing authenticated `GET /api/threads/{thread_id}/subagent-batches/{batch_id}/results.jsonl` remains the entry point: find a report's `#knowledge-<id>` link in that row's `sources` by `id` to inspect the evidence after a Gateway restart or provider change. Compact item queries do not include these snapshots; clickable citations are available in the selected result dialog, not batch previews.

Browser review keeps at most 100 sources, with 16,000 characters per excerpt and bounded identifiers/names. Sources excluded by these read limits increase the displayed omission count; the persisted snapshot and JSONL export retain their original contents.

Snapshots preserve whole excerpts, not freshly fetched provider content. They inherit the 100-source/1,000,000-text-character forwarding limits; the serialized snapshot has a separate character budget equal to `subagent_batches.max_result_chars`, in addition to the report's existing budget. `knowledge_sources.omitted_count` reports referenced records omitted by forwarding, snapshot projection checks or snapshot budgeting; malformed or unsupported producer artifacts filtered before candidate selection are not counted. Report truncation limits selection to complete citations in the stored text. Old/plain results have no snapshot (`null`); no historical evidence is reconstructed. Gateway startup adds a nullable JSON column through migration `0033_batch_result_artifact`. Back up the database before migrating; downgrading drops evidence snapshots while preserving report text. Failed attempts with an interrupted model stream and deadline-retired checks with a captured interrupted report can retain cited evidence. A worker can save the captured report while stream cleanup continues during shutdown, subject to its existing ownership checks. Explicit cancellation and stale attempts cannot publish new evidence. Explicit retries clear previous snapshots.

Explicitly enabled nested `task` delegation propagates omitted opaque source IDs in its captured artifact. Each outer report filters and deduplicates those IDs, and independently captured evidence can restore an omitted source. The durable snapshot publishes only the final count. Legacy task artifacts without omission IDs cannot reconstruct earlier forwarding losses; unknown prose citations are not treated as captured evidence.

If an item's final lease expires after exhausting the retry budget, the item remains `failed` so partial results stay visible. Once all items are terminal, the batch normally ends as `failed` when none succeeded or `completed` when at least one succeeded.

In the conversation menu, open **Subagent batches** and choose **View items**.
**Ended** means the batch has stopped running. Check each item for
**Interrupted** before relying on its result. In this example one receipt
matched before the interruption. The remaining checks still need review.

![An ended batch with an interrupted item and its partial receipt check](assets/interruptions/batch.png)

During orderly shutdown, a batch worker returns items it has not started
without spending an attempt. Once execution may have started, the normal
lease recovery and retry limits apply.

Paused batches also reconcile expired attempts after a worker exits. Retryable items remain queued without starting new work until you explicitly resume the batch; exhausted attempts become failed and can be retried individually.

### When the model is unavailable

This applies to ordinary durable batches, not to jobs in a synth conversation.

An outage or a rate limit does not use up an item's attempt if it comes before
the item could have run a tool. The item returns to `pending` and waits 30
seconds. Each further failure in a row doubles the wait, up to 30 minutes, and
the wait survives a restart. Other ready items can start meanwhile. When its
wait ends, the item needs a free place in `max_live_items` like any other. After
12 waits, the next such failure ends the item as `failed`.

If a tool could already have run, the item fails at once, even with attempts
left, because another attempt could repeat what the tool did. Check its earlier
actions before you retry it.

Three outages in a row pause the batch. A rate limit neither adds to that count
nor resets it. Any other result does reset it, including a used-up quota or a
refused key. Items already running can finish, but nothing new starts, and a
requested follow-up waits too. The batch reports
`pause_reason_code: "provider_unavailable"` and a `pause_reason`, and stays
paused after the model recovers or the Gateway restarts.

Once the model works again, choose **Resume** in the batch panel, or call
`POST /api/threads/{thread_id}/subagent-batches/{batch_id}/resume`. Items that
are still waiting finish their wait first. Failed items stay failed until you
retry them.

### Retrying a batch item

For a failed, interrupted item in an ordinary batch, check the partial result
and any earlier actions first. When the worker is running, the owner can
choose **Review retry** and check the item name. **Cancel** leaves it alone.
**Retry** starts that item over and may repeat earlier actions. Interruption
never starts another attempt automatically. While the worker is stopped, the
retry button stays visible but disabled, with the reason below it.

If another tab already retried the item, the panel refreshes its result.
Review it again before deciding whether to retry.

For API clients, the owner's item list and detail include a `retry_token`
for each failed item in an ordinary batch that has not been cancelled. Send
that value in the JSON body of `POST …/items/{item_id}/retry`. Set
`confirm_interruption` to `true` only after the owner confirms that earlier
actions may run again. An outdated token or missing confirmation for an
interrupted failure returns HTTP 409, even when the new attempt also
failed. Fetch the latest result before asking the owner again. Older
clients can still send an empty request body for other failures. Those
requests act on the current failure, which may differ from the one shown.

Retrying a failed prerequisite leaves blocked dependents failed. Retry each
one you still want to run in dependency order. When a failed prerequisite
blocks work in a paused batch, the batch stays paused even if every item
is now terminal. Resume to run any retries or allow a requested follow-up.

### Direct integrations

Direct `create_deerflow_agent(...)` integrations can own the same boundary explicitly instead of relying on Gateway startup. Construct one `SubagentRuntime` and share it across every graph in that application; its `max_running`, ordinary per-run total, bound `task` tool, and optional durable-batch tools then use the same caller-owned snapshot and execution controller. A runtime with a batch repository owns a worker and must be started before graph construction and stopped during application shutdown:

```python
from deerflow.agents import RuntimeFeatures, create_deerflow_agent
from deerflow.subagents import SubagentRuntime

runtime = SubagentRuntime.from_app_config(app_config, batch_repository=batch_repository)
async with runtime:
    graph = create_deerflow_agent(
        model,
        features=RuntimeFeatures(subagent=True),
        subagent_runtime=runtime,
    )
    # Serve or invoke graph while the durable worker is running.
```

`SubagentRuntime.stop()` waits for its owned batch service to finish before propagating caller cancellation, including repeated cancellation. This drain has no timeout; repository operations and child cleanup must terminate. If service shutdown also fails or is cancelled, the first caller cancellation is preserved with the service failure as its cause.

Gateway run finalization also retains ownership through caller cancellation: it finishes terminal persistence, stream completion, and resource cleanup before propagating the interruption. Backend I/O must terminate or enforce its own timeout. Gateway shutdown includes workers still finalizing after their terminal status commits; an expired shutdown drain budget is logged and does not cancel their outstanding writes.

Cancelled, replaced, failed or hard-stopped executions stop their owned bash processes before releasing the sandbox lease on AIO and POSIX LocalSandbox, including ordinary `nohup` children. On AIO, cleanup first interrupts the cancelled command's process groups the way Ctrl-C does, so the shell skips the rest of a `;`, newline, loop, pipeline or subshell command; the persistent shell keeps its working directory and exports. If the running program ignores or handles that interrupt, the shell runs the next statement once cleanup has stopped the program. Background services from successful earlier turns remain running. Cleanup tracks inherited execution markers and process groups; it is not a security boundary against scripts deliberately escaping that ownership. Windows LocalSandbox and third-party providers retain their existing behavior.

Terminal cleanup releases the run journal and its message-sequence callback even when diagnostic logs retain a checkpoint-inspection traceback.

The factory still does not load YAML or create SQL infrastructure: the caller supplies the config snapshot, repository, and lifecycle. Because it accepts a caller-owned `system_prompt`, direct integrations also own any model-visible wording about those limits; the default middleware enforces the runtime limits regardless. The factory does not mount the Gateway owner-scoped HTTP routes or Web UI, so direct applications must expose their own result API/UI if they need those surfaces. For ordinary delegation only, `SubagentRuntime(...)` needs no asynchronous startup.

Administrators can add, edit, disable, and delete reusable worker definitions from **Settings → Subagents**. Built-in and `config.yaml` definitions remain visible there as read-only entries. The default Lead Agent can use every enabled runtime sub-agent; each page-created Custom Agent can instead allow all, none, or a selected set. That selection is enforced both in the model-visible directory and by the server-side `task` tool. Managed definitions are deployment-wide in this version and follow `agent_storage.backend`: atomic files for a local deployment or the shared application database for multiple instances.

When Gateway workers share file storage, concurrent managed-subagent creates for the same name preserve the winning definition and return one HTTP 201 and one HTTP 409. File-backed managed-subagent creation requires a filesystem supporting hard links; see [Agent Storage](../../backend/docs/CONFIGURATION.md#agent-storage).

Native workers support per-subagent `thinking_enabled` and `reasoning_effort` through YAML configuration and the managed-subagent API. Unconfigured workers keep the existing thinking-off request; the selected model's required-thinking policy, supported effort values and aliases still apply. These settings do not inherit the lead agent's thinking preferences.

For example, independent read-only research can run concurrently when the wall-clock savings outweigh duplicated discovery and synthesis cost, while a repository refactor with shared files and sequential test feedback remains with the lead agent. When `max_concurrent_subagents` is `1`, parallel and multi-batch routing guidance is disabled; delegation remains available only for material specialist or context-isolation benefit.

### Upgrading batch workers

Use a maintenance window when introducing confirmation for interrupted
retries, even if the database already has `0067_batch_item_retry_generation`
or a later revision. The confirmation change requires no new migration.
A previous Gateway can accept an interrupted retry without checking the
failure token or asking for confirmation. Do not run mixed writer versions.

The same procedure applies when crossing migration 0067. An older worker
can release a paused follow-up when a sibling finishes.

It also applies when crossing migration 0079, which stores how long an item
waits after a provider outage. An older worker ignores that wait, starts the
item early and uses up its attempts.

1. Stop submissions and control requests, including retries. Drain active
   work and stop every Gateway and SDK writer using the database. Verify
   that no old workers remain, including workers polling for follow-ups.
2. Back up the database. Start one upgraded Gateway and verify the database
   revision. Check that paused batches remain paused. With a test batch,
   verify that a retry without confirmation on an interrupted failure returns
   HTTP 409 and leaves the item unchanged.
3. Start the remaining writers on the same version before restoring traffic.
   The default Helm rolling update allows overlap, so drain the old replicas
   separately before starting the upgrade.

For rollback, drain all writers again. Keep retries disabled while running
a version that cannot enforce confirmation for existing interrupted failures.
Review partial results and earlier actions with the owner before allowing
any further attempts.

Migration 0079 refuses rollback while an item is waiting after a provider
outage, while an unfinished item still has provider retries recorded, or
while an outage keeps a batch paused. Resume or cancel those batches, let
their items finish and drain all writers before you try again. The rollback
discards the retry counts of finished items. Going back past 0067 passes
through this check too.

Returning to `0066_brief_changed_at`
removes retry counters and keeps dependency links. Migration 0067 refuses
rollback if a paused batch has a failed item with an unmet prerequisite.
An older Gateway could leave the batch queued forever on resume. Keep the
current version until the owner chooses to resume or cancel. Let any requested
work finish and drain all writers again before retrying the downgrade.

On SQLite with foreign keys enabled, the older downgrade from 0066 to
0065 can delete synth connection grants when it rebuilds the instance
table. To return to 0065, restore a verified backup from that version.

## Tool restrictions

Subagent `tools` allowlists and `disallowed_tools` denylists apply to middleware-declared tools as well as inherited tools, even when global authorization is disabled. Denylists take precedence; an empty allowlist excludes all middleware declarations.

Framework-generated discovery helpers (`tool_search` and `describe_skill`) are
an exception to these name-level allowlists and denylists. Adding either name to
`disallowed_tools` does not remove the generated helper. Each helper's catalog
remains limited to admitted tools or skills.

Before creating the agent graph, a final check verifies the explicit tool list
and middleware declarations against the subagent's name policy. A tool added
after the earlier filtering passes stops the build if it violates that policy.
The error identifies whether the tool is listed in `disallowed_tools` or missing
from the `tools` allowlist, so the corresponding configuration can be corrected.
Discovery exemptions apply only to the actual framework-generated helper
instances; an ordinary tool with the same name still follows the name policy.

Middleware tool declarations follow LangChain's `Sequence` contract, including lists and tuples. Restricted subagents reject non-sequence containers such as sets and generators before consuming them; the default `disallowed_tools=["task"]` also counts as a restriction. Global authorization retains its existing list/tuple declaration requirement. Extensions remain trusted operator code; tool configuration is not an isolation boundary for extension code.

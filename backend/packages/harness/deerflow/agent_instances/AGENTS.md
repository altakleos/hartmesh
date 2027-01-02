# Persistent agent instances

A synth has one owner, or none (`owner_id` NULL with `previous_owner_id`,
`ownerless_since` and `ownerless_reason`), and is `private` or `shared`. A person
has access when they own it or hold one row in `agent_instance_grants`; the owner
holds no row and there is no level. `agent_access.py` alone reads those rows:
`access` (`owner`, `shared` or None), `owner` (who may change it), `people`,
`has_access` and `file_rights` for SQL, `everyone`. Unknown synths and synths the
person has no access to answer alike. `AgentConversations` (`clause`, `allowed`,
`still_allowed`, `locked_permission`) decides who reads a conversation: a person with access who is
in it (`agent_conversation_participants`, not left), or whoever reads the assignment
when its kind is `assignment`. A stream of such a thread asks again before every
frame, with `still_allowed`: the same rule, the account and whether it ended the
reader's session in one statement, so keep it one (`tests/test_stream_frame_check.py`). `task_access.py` alone decides who reads a task; ask
it, never only `agent_access`, and list new readers in `tests/support/task_ways.txt`
(`test_nobody_reads_anothers_task.py` asks every route). `others_tasks.py` tells the
synth's owner only whose tasks they cannot read and how each stands, and stops the
attempt whose key was shown. A reserved attempt needs
only the synth: it goes on when its person no longer reads the task. Callers keep their own refusals, locks and transactions.
A Home is in company custody and holds one grant, the resident's (19). `area` is
the host acting on it for one person with the rights their access gives
(`home_rights`); what is stored keeps the person, and a lifecycle fence stays
`human`/`lifecycle`. Sharing writes no Space grant. Other Spaces keep theirs.

An action that is the owner's alone decides in its own transaction with
`AgentInstances.owned`: the synth's row locked, then `AgentDenied` without access,
`Ownerless`, `NotOwner`. `ownership.py` hands over and `sharing.py` adds and removes
people: rows only, no generation, no sandbox. Both read `sharing` under that lock
after the owner check. They take `hold_people` (the PostgreSQL `agent-personal:` keys
of each person who gains a synth, in id order; the giver's too) before any row, then
re-read that the person's account is on. `brief.py` builds a revision from the
brief and settings sent; a revision's `owner_id` is who wrote it and gives nothing.
Keep `brief_changed_at` on the synth. A transaction changing its brief revision
must set that time or clear it. Creation, retries and same-revision saves leave
it alone. Only the owner's web assignment detail projects it.
The Gateway's `agent_sharing.stop_work_of` cancels a removed person's work after the commit.

`jobs.py` keeps the job a synth was made from (`agent_instance_jobs`), written only
while `synth_start` is open. Take its texts from the server's list, never from a
request; one that no longer has the sent `digest` is `job-changed`. Compare a repeated
creation by its stored request before that. Only the owner reads what it needs and
says first: add no field of the row to an answer without asking who reads it.
Everybody with access sees title and text, in Telegram. A change to another owner and
a released seat call `leave_owner`; turning an account off and on does not. Every
deletion of a synth calls `forget`. A shared copy of a private synth takes the needs
without a time, skills and work policy; store, log and answer nothing that says it is one.
`own_words.py` has a model write a new synth's name, instructions and needs from its
creator's words. The answer's `kind` decides, never its text; the words go as data. A
fault in the form is tried once more and quotes nothing (`test_synth_own_words.py`).
What the owner saves on the first conversation's card goes through the
`/{instance_id}/job/...` routes, under `require_owner`; closed, they answer 404.

Company grants and registry bindings share the locked extensions-config write.
Edits, disablement and owner changes preserve the grant. Recreation requires a
new one. Catalog selections are independent, and embedded clients omit bindings.
Only owners change company grants. Under the synth row lock, `owner_gate.py`
returns `not-owner`, `ownerless` or `unavailable`. Other readers see switched-on
names and hosts. Only an administrator who owns the synth sees its account labels.
Resolve the live file or stored definition and binding before and after the sending receipt.

Synths exclude personal MCP files (`include_mcp=False`). Only foreground
replies use the sender’s grants. Recheck membership, grant, service and account
at dispatch. Shared synths apply the shared tool limit. On denied human admission,
report `account-off` only for the sender’s own issued tool and confirmed account state.

Idle-only withdrawal shares the resident Home admission lock from the idle
check through the committed generation change. Release it before physical
containment or consumer notifications. Pending adoption and abandonment use
that exact intent under current grants.

Company connection authority belongs to the host-admitted employee execution.
Use a current human web session, a qualified Telegram turn, an authenticated
queued human input, an admitted Work attempt, or an installed, listed package.
Keep unattended batch continuation gated by its own admission. A helper receives
a restricted execution sharing its parent’s sandbox, with no connection origin.
Before graph assembly, check the final helper tools and middleware declarations.

On package turns the Gateway stamps fresh visible human IDs and records them with
the run, requester and package. A package can submit text only to its own employee
run. Queued delivery uses the stored author. Compare each connection call against
its committed journal receipt on the owner loop before allowing the send.

For a conversation file import, keep the redacted source and original requested name
in the native put intent. Choose the actual upload name before persisting that
intent, under exclusive writer ownership. A competing resident cannot redirect
the write. Ordinary attachments retain their original request and naming rules.

Definitions remain in `persistence/agents`; adopted documents, resident
identities and delegated access live in `persistence/agent_instances`. Never
substitute a resident principal for human `user_id`, create login users, or
inherit private creator memory/credentials as ambient agent context.

`InstanceDirectory` rechecks active nonhuman identities. Existence does not
authenticate caller-selected IDs. A synth whose owner's account is off or released
does not resolve; one without an owner, or whose owner's account is on but cannot
sign in yet, does. Creator login decides nothing. Only the exact host-owned
provisioning ContextVar validates a pending grant target; reset it on every exit.
Ordinary lookup rejects pending/suspended/deleted identities.

Creation drains enrollment, atomic home binding, the resident's Home grant
and activation across cancellation. Creation UUIDs bind creator plus exact
request. Pending retries retain home/revision identity; ready retries never
restore revoked grants or recreate backing. Use Storage Spaces' provisioning
transaction and membership API, never direct grant inserts or directory creation.
Unknown outcomes retain inspectable intent.

Anybody creates a synth. The first transaction serializes allocation →
`agent-count:synth` → the creator's `agent-personal:` key on PostgreSQL (the SQLite
writer otherwise), re-reads the creator, then answers an exact retry (same name,
`sharing`, brief) or checks `synth-limit`, `synth-owner-limit` and `synth-none-free`.
Bundle allowance lookup and human validation borrow the owning session. Exact
retries bypass counts, never the creator's account. `sharing` is written here and
by the migration only. The brief is stored as sent (`brief.first_revision`); no
custom agent is read or written. Re-read the creator before binding and in
`_finish`, which takes their key first. Generic `space_owner` is metadata only;
the caller must admit current Space ADMIN before an ownership refusal.
Capacity reads use the Gateway config wrapper's 503.

New reply/Work admission checks current grants → execution → storage, repeating
the decision immediately before durable admission and after capacity reservation.
Exact Work retries validate their recorded intent without another readiness
decision. Preserve uncertain committed launch promises. Lifecycle delete/abandon
alone admit `space-unverified`.

`ownership.py` alone changes who owns a synth when an account goes off, comes on or
is released, and `company.py` for an administrator; both decide by `sharing` on the
locked row, never by its sharing rows. Locks: allocation → accounts → role → identity
→ `hold_people` keys by user id → Spaces by id → threads → account rows → synths
by id (`persistence/user/AGENTS.md`). No parent-locked reclamation callback may acquire allocation. Account commands lock no thread and delete no conversation of a synth they
keep. Creation's last transaction takes the creator's key before the Home, and so
does the host's deletion of a synth that has an owner (`host_operations.host_delete`),
which then re-reads the owner under the row lock. The operator's `assign-owner`
composes `hold_people`, `lock_synth`, `set_owner` and `keep_access` with no limit. An
operation is abandoned without a fence test; run preparation keeps one sandbox.
Release deletes only a provisioning row with no Home; unexpected referenced history
rolls back, and bound synths and their Spaces become deleted together.
`test_synth_ownership_races.py` proves both orders on PostgreSQL.

SQLite reserves its writer before instance reads; PostgreSQL locks the parent.
Resource locks precede instance locks during home binding/activation. Confirm
initial grants in the shared transaction before active publication. Host grant
admission also fences delayed initializers under resource-then-instance locks:
a ready peer must not cause a stale creator to restore later revoked grants.
This additional condition never replaces mandatory storage checks. Generation
checks fence rename. SQL filters current grants before pagination. Provider
route permissions are additional ceilings; optional authorization settings
never bypass mandatory instance/storage checks.

Hash exact captured config/SOUL/lookup namespace, without adding future defaults
to old revisions. Validate stored revision bytes on reads and retries. Business
configuration does not grant ADMIN, credentials, plugin trust or wider mounts.
Append migrations after `0034`; preserve published fixtures and register models
in `persistence/models/__init__.py`. No creator/user deletion cascade may erase
company identity or homes.

Discovery projections live in `app.gateway.agent_discovery`: bindings come from
one durable batch read; metadata grants no identity. Reuse conversation authority
before pagination. Running details
and Home state require access; quota bytes never leave the detail projection.
The administrator's answers show shared synths only and never a private one.
`abandon_creation` locks Home before instance, retains bound deletion evidence and
never resolves humans or performs file effects under that lock. Gateway maintenance
expires 24-hour intents before release, including when no adapter is available;
per-row failure cannot prevent other cleanup. Keep it in the owned maintenance task.
Host deletion takes a synth without an owner, or a private one whose owner's account
is off or released, and repeats that check inside Home→instance locks, including
after dry-run. Atomically tombstone both rows while
retaining the binding, slot accounting and pending intents; Gateway owns release.

`test_agent_instances.py` covers both SQL backends and actual storage APIs with
injected directories/backings; these fixtures never qualify native quotas. The
mandatory Storage Spaces Linux Docker tier owns native filesystem proof.
`AgentConversations` owns durable bindings, retry keys and deleted-chat tombstones.
Never infer binding from JSON metadata or requester ownership. SQL audience filters
precede pagination. Everyone in a conversation reads all of it; there is no protected
context.
`agent_conversations.begun_alone` is written once, when a conversation is made: true
for a start by one person with nothing of anybody else's in it, and for a branch of
such a one that only they were ever in. A new way to make a conversation passes
`starts_empty` only if nothing is copied in; empty (older rows) counts as not alone.
True covers the beginning only: whoever relies on it also checks, at that moment,
that nobody else was ever a participant and that every run is that person's.
`conversation_people.py` adds, leaves and ends one, locking thread then synth;
`requester_id`, `runs.user_id` and `threads_meta.user_id` never admit a reader.
Anyone in a conversation stops a reply in it. Only a message's sender changes or
repeats it, at run admission too. See [conversations](../../../../docs/SYNTH_CONVERSATIONS.md).
Worker bookkeeping locks thread then instance, matching repository mutations.
A branch being made takes nobody and no file (`areas.being_made`, `branching`).

The [controlled multi-reader experiment](../../../../docs/conversation-consent.md)
has separate test-only metadata and no Gateway entry. Keep the shared single
addition checks and initializer in `conversation_people`. Require a complete
versioned source under the same exclusion as admission and account erasure
in the controlled host. Never use reader positions to establish authorship.
Reserve the operation ID before drafting or editing. Check versioned route
permissions, locked conversation permission and persisted identity status
under the same transaction on submission and each contributing decision.

`AgentExecution` is host-only and carries human requester separately from resident,
adopted revision, Home and thread incarnation. Reject client copies and never persist
the object. Inspection projections cannot execute. Validate on the original host
loop before model/tool calls, including isolated child loops and worker threads.

`chat_tools.show_web_page` emits one of twelve page keys in a `web_page` artifact,
never an address or reader authority. Agent-only pages require host `AgentExecution`;
custom-agent chats cannot offer memory. Clients resolve links and recheck access.
The page tool returns a plain `ToolMessage` so the conversation continues.
`propose_assignment` is an artifact-only primitive: bounded strict draft fields,
aware optional due date and the newest visible human message's card marks. A
supported card ends the turn with one issuing-message-scoped ToolMessage; missing support or
Just answer returns model guidance and continues. It creates no Work/thread/run,
performs no service call and grants no authority. Every normal instance chat
offers it. `files` names paths under the run's `workspace_path`, copied on
confirmation. The adapter decides
card support from current access for each actual message.
`chat_tools(execution)` registers `show_web_page` for normal instance conversations in lead
assembly, before tool authorization; Work attempts and subagents do not receive it.

Instance lead and helper builders record external middleware positions before
authorization and schema copies. They remove those declarations for this build,
verify the same positions after checkpoint normalization and give the outer
authority middleware the final host tool names for sync and async dispatch.
Read-only assembly retains configured node names, hooks and state schemas through
a host-owned copy. Keep personal graphs and shared extension instances independent.

Sandbox refusal types in `contract.py` use the existing `Refusal` HTTP envelope.
All eight `ResidentUnavailable` subclasses default to 409, including sandbox
`files-full`, distinct from the personal-chat 507. `require_free_room` raises it at
the admission of every new reply and assignment, warm sandbox or not, and again
before creating or reusing a container after waiting. Recorded retries skip it. Preserve cause metadata and
stable fallback sentences. `RESIDENT_INTERRUPTED` names a frame, never an exception.

Managed Gateway startup installs `residents.py`; preparation/worker hooks use the owning loop;
provider-locked slots include exact preparation claims through uncertain outcomes.
Use the provider's startup `max_runs_per_synth_sandbox` for admission and
worker checks. Preserve independent Work limits and count launch promises
once. `in_flight` still tracks every reply for lifecycle and recovery. Only
`ResidentEntry.users` and outstanding reservations count toward sandbox use.
Ordinary replies bind an admitted output folder and host skill capture before
assembly. `FirstTool` shares that capture and one pending acquisition across
the graphs and threads of the run. A failed attempt may be retried. Keep
network decisions, Work and jobs on the early reservation path. A saved id
never authorizes access to a client or its proxy without a current binding.
Claim on the owning loop under the Home lock. A wait for a use and the subsequent
provider wait share one monotonic deadline and release the Home lock. Allow Stop
while reacquiring the lock and recheck the deadline after validation. Keep the
claim until client cleanup or failed acquisition has drained. Never retire an
undersized resident over a peer or outstanding promise.
Restoration retains each durable attachment; incomplete snapshots never open admission.
Private `bootstrap.py` retains startup tasks through timeout/cancellation,
checks exact census evidence before atomic callback/readiness publication, and seals
before draining workers, initialization and registry effects. See the registry guide.
Expiry/cancellation never implies containment. Timed-out eviction stays owned
through drainage. Restore durable claims and coordinate admission before installation;
see [registry rules](../../../../docs/RESIDENT_REGISTRY.md).

`app.gateway.resident_runtime` owns the registry and complete native collector.
Resident capacity deduplicates retained SQL and v5 journal claims only by exact
attachment/CID/daemon/incarnation/full resource scope. An unknown CID stays charged.
The collector freshly qualifies each original resident graph before explaining its
paired resources, preserving partial cleanup and rejecting changed/foreign graphs.
Capture that exact set and resident revision in the memory-only publication proof.
Work activation's refusing preflight authorizes an exact replay without writing
a new attempt; physical capacity stays outside SQL, with pure exact binding
before commit. Retain live launch tasks through cancellation and never expire
their promises. Confirmed rollback may cancel; uncertain commit retains charge.
Serialize runless replay recovery under the Home lock, releasing before launch.
An unresolved runless replay still checks optional borrowed caller admission;
bound or retired receipts remain readable without fresh admission.
Drain sealed admissions before RunManager shutdown snapshots workers. Periodic
orphan callbacks request an exact deferred recycle; maintenance owns closure.
Re-read CID-less snapshots under the Home lock and deadline; only exact active
completion plus fresh graph proof qualifies. A preparation marker or empty census
never proves completion or absence.
Startup recovery freezes the original record set and rotates at most four records
per pass before the final census. Require exactly one supported writable Home
mount, current Home ownership, unchanged missing/fenced SQL facts, and no local
holders or borrowed complete durable inflight matches. One absolute deadline
belongs to the owned initializer; only a new explicit retry gets a new budget.
Completion drops only the exact attachment claim after durable original removal.
A running sandbox whose resume refuses with `ResidentSettingsChanged` is contained
unless busy (every release's proxy pin changes its policy digest), recorded as
`container-absent` like the run path so earlier releases read it after a rollback.
So is one whose closing was recorded during the pass, keeping its recorded reason.
Any other refusal stays pending and logs its innermost cause on each pass.

Opt-in Work readiness/host-settlement seams require exact Home/actor/host facts.
Reload attempts after Work locking; preserve terminal outcomes and candidates.
Commit before journal output. Readiness checks current generation; settlement
accepts historical containment. Caller-owned live-run snapshots require coordination.

`runtime.prepare_environment` consumes exact admitted native attachments and the
existing AIO SDK. Address immutable Docker IDs, not container IPs. Drain preparation
and closure across cancellation; unknown outcomes retain native intents. SDK closure,
leases and ordinary completion never fence or replace physical writers. Each run
keeps its captured attachment through cancellation and completion. After an
uncertain SDK outcome, model and tool admission require verified liveness of
that exact attachment. If work stops after a submitted command lost its receipt,
the run reports `workspace-outcome-unverified` even after a confirmed closure.
Other fenced runs report the recorded closure reason. Only the registry
reaper or a holder of the current attachment may deliver its queued recycle.
Each run gets its own `InstanceSandboxProvider`, and the sandbox middleware binds
a lease on every agent turn, so `close()` discards that provider's lease manager. Children
inherit the full Home mount; tool filtering is not a narrower filesystem boundary.
An operator stop records an interrupt against live runs under the Home lock
before closing any container. Confirm an empty attachment set under that lock.
Check the exact run's order and installation hold in each Home transaction
before intent, preparation and start, and again before client setup commands.
Check the run identity on the next step and
honor the winning order at terminal commit, including an output inventory.
Keep the uncertain command outcome ahead of an operator interruption.
An external operator closure needs exact historical fenced SQL plus canonical host
containment before replacement. Recheck its actor, incarnation, host, CID and full
mount scope in the borrowed parent transaction; uncertainty retains its charge.
Qualification requires the inventory and probe image. Cache the adapter only after
successful qualification; reuse still proves current host/owner/evidence. Residents
use restricted topology without host ports, with exact RO configured mounts and
per-plan Shared projections. Fresh Company role/binding/root qualification precedes
prepare and resume; opaque revisions refuse reuse after directory replacement.
A sandbox holds no `/mnt/user-data/{workspace,uploads,outputs}` link: two runs
may use one container, and a link leads both to one place. `run_paths.py`
translates those names on every call from the run's `AgentExecution.thread_paths`,
never from `thread_data` in state. Any code that sends a path or a command to an
agent's sandbox client translates it the same way; the sandbox tools, `view_image`
and its middleware, presentation, oversized tool output and the acceptance probes
do. Stored names keep their form. Nothing inside a file is translated and output
is not translated back, so an untranslated path fails instead of reaching a
shared folder. The nonroot SDK creates the run's folders and confirms its cwd by
real path. Reject layout failures before publishing a provider. Instance bash
does not execute a command when changing to the run's folder fails.
Output presentation reads only metadata through confined output descriptors on
the admitted Home backing, with current resident READ and captured generation.
It requires the exact prepared execution; container paths are never host paths.
References remain mutable and confer no human retrieval permission.
`presentation.capture_instance_outputs` observes the admitted Home's output root
with the shared confined scanner and no text cache. Revalidate execution after
scanning; drain cancellation before releasing the Home admission. Missing or
unavailable roots cannot prove an empty inventory. This evidence grants no export.

A person reaches a synth's files only through a place of `areas.py`: the library,
one conversation's folder, one assignment's folder, or the owner's `before-upgrade`.
Each route checks that place's rule inside the storage transaction that reads or
writes, acts as `agent_access.area`, follows no link and is confined to the place;
`SpaceRegistry` answers a Home to every person as an unknown Space. Library records
are written by `library.confirmed` in the transaction that confirms the file change.

`upgrade_move.py` moves every top-level entry of a Home that an earlier release
filled (all but `.agent-skill-packages`) into `before-upgrade/`, recorded first in
`control/synth-upgrade-move.json` (`spaces/upgrade_record.py`), then by receipted,
no-replace host renames with a fresh operation each, so a rerun after any stop
ends the same. It runs only while no attachment of the Home is unfenced and nothing
else is pending; a record that cannot be read waits and is never taken for absent.
Until the record says complete, `require_moved` refuses runs and every person's
file route with `storage-busy`, except the two recovery routes; a change pending
from before is the owner's alone (place `before-upgrade`). New slots are bound with
a complete record. `earlier_files.py` resolves what was stored before: old presented
`outputs` paths only for a path a `run.delivery` event of that thread records, and
stored Work sources through `landed`, except `library/` and `assignments/`. Stored
paths are never rewritten.

A run works in its own folder (`AgentExecution.thread_paths`: `conversations/<thread>`,
or `assignments/<work>` for an attempt, plus `library_path`); it presents and stores
real paths there or in the library only. `library_save.save` is the one host save
behind the button, the `save_to_library` tool and the owner's earlier-files save.
`conversation_folders.py` removes a deleted conversation's folder, by binding only.
Its maintenance pass pages `conversations/` by name (`SpaceFiles.directory_names`),
a bounded number of pages per pass, and goes on after the last name read in the next
pass (`ExecutionStatus.folder_resume`), so a Home with thousands of folders is covered.

`agent_files.py` owns direct host Home mutations through existing `SpaceFiles`:
resident actor, human provenance, bounded bytes and immutable operation receipts.
Read file outcomes only for the current Home generation and original requester.
Unknown outcomes retain uncertainty through the web and Telegram refusals.
Borrow current human/conversation admission before receipts and inside each mutation;
`context_admission_in_session` shares the admitted Home transaction, never a checkout.
No sandbox acquisition or containment is needed. Upload context stats regular,
no-follow Home uploads only under the exact prepared execution. Drain file/metadata
workers before scope cleanup; never inspect requester paths or upload contents.

Public skill scope is read-only and excludes private/legacy/integration storage,
including late activation and primed caches. Capture bounded public bytes and record
their revision separately from activation. Lock packages during publication
with `.copy-pending` and `.copy-previous` for staging and rollback.
Unlock before readback, bound retries and compare bytes on the host. Home copies are mutable
data, not authority or immutable execution evidence. Instance DeerMem facts are rows
of `persistence/memory_items.py`, reached through the portable storage port under current
access to the synth; no summary is stored, whoever sends one. Never substitute user IDs or disk indexes. A synth has one
memory, used in every run whoever sends it, and read or changed only by its owner
(`owner_gate.py`; the memory routes answer `not-owner`, and `ownerless` on a synth
without an owner). `InstanceMemory.manager` binds a run's manager as a synth's
(`with_storage(storage, synth=True, brief=...)`): the run is given no summary of anyone
(`get_context`), the step that writes the memory labels each turn with its sender,
writes no summary and is told the brief of the revision the run was admitted with;
the owner's routes bind no brief. Only a run bound to the synth's own rows can
select work learning through `SqlMemoryStorage.synth_learning_prompt`.
The separate binding with a person never opts in. A fact's source reaches the owner only as
`conversation`, `assignment` or `manual`, never a thread id. The host alone sets where a
fact comes from, its old texts and since when it is held (`persistence/memory_item_fields.py`);
`apply_changes` drops them from what it is given; the learning step passes them apart
(`learned`, `reviewed`), read from the stamps on the messages. `for_run` and `for_owner` there list the
fields each may see: a new field is hidden until it is in a list. Change one fact with
`add_item`, `change_item` or `remove_item`, which read no other. The stamp
(`sender_id`, `sender_name`) is the only source of who sent a message; `middleware.py`
gives it to the model as data in the call's own copy, which keeps the person's text as
its original so that neither the checkpoint nor the journal holds the line
(`tests/test_synth_sender_names.py`). `hidden_context.py` leaves the memory and the
reminders out of every read of a synth's thread, streams included; it knows them by the
host's flag alone, never by an id, which the sender chooses. The same walk takes out the
model's thinking (`thinking_view.py`, the rule of `utils/thinking.py`), for every reader,
the owner and extensions included, a subagent's with its result; stored checkpoints and
events keep it. A synth's run cleans each live piece before it is published; what chat
apps showed stays the start of `answer_text`, which the receipt covers, or is taken back
(`preview.withdrawn`). A subagent's report is cleaned where it is made, and older batch
rows when read. A stored answer is not replaced by
a client writing its id. A new way of reading a synth's thread goes through
`without_hidden_context`.
`clear_all` raises the epoch, records `cleared_at` and removes the facts in one
transaction. `bind` reads epoch and time together, and a run's
hand-overs leave out what is older (`agents/memory/clearings.py`).
An import that changes something records the time in the transaction that raises the epoch;
only an import says which facts were typed (`byHand`) and brings old texts, without an origin.
Uses are handed to `persistence/memory_uses.py`, without another admission.
What `admit` runs is on the host's loop: rows become facts on the caller's thread
(`memory_items.items_of`), and a large change goes in parts of `_AT_ONCE`, in one transaction.
For the synth alone, `read_then_admit` checks epoch and revision after a large read.
Read a person's facts with the synth inside admission. `person_memory.may_use` checks
the original requester, current and past participants, and prior runs on each use.
Resource→thread→instance locks admit snapshots/commits; release before extraction.
Capture epoch when queued and retain it across retries. Clear/import retire old
epochs atomically; lifecycle generations and conversation tombstones reject stale
writes. Disabled/unsupported scopes have no memory fallback. Queues stay
owned through completion and shared-budget shutdown; do not prune live run queues.
Scheduling and a separate storage ACL engine stay outside this module.
The extraction watermark is a row per synth and conversation (`persistence/agent_instances/memory_marks.py`),
read and written only by a run's admission of that conversation; the later
hand-over (`handed_over_at`) wins, clearing leaves it, a synth keeps the latest
`watermark_max_keys` (`tests/test_synth_learns_once.py`).

A synchronous call on a bound memory holds its thread while the host's loop admits it.
For that the loop can need a file-pool thread (`run_file_io`) and one of the default
pool (a host name, for a new database connection; not under uvloop). The owner's routes
therefore call through `memory.run_memory_call`, whose threads do no other work. `_bridge`,
`validate_sync`, `owner_now_sync`, `_observed_metadata` and the connection tool's `invoke`
refuse file-pool threads (`file_io.refuse_file_worker`); do not catch that error as a
refusal. `InstanceMemory.admit` holds the checks before each use of a bound memory; do not
write a second copy. Under a backend that takes names, `admitted_memory.py` admits each call,
ends that transaction and only then calls the service, bound to the present epoch; the
owner's routes make that second step on the default pool (`reach.ask_instance`), so a slow
service holds none of those threads. A deletion reads every name before the memory's row goes
and has them removed after the commit, for at most 30 seconds
(`tests/test_synth_memory_names.py`). `_admitted` passes its session to every lookup of a person
(`tests/test_instance_memory_waits.py`).

A synth's `memory_search` rechecks access on each call. In middleware mode,
only a conversation private to one person from the beginning may also search
that person's facts with this synth. Assignments use only the synth's facts.
Save the lookup marker without the query, hits or thinking. The reply itself
can quote a fact. [Lookup rules](../agents/memory/AGENTS.md).

What a person and a synth have between them alone (`person_memory.py`) is the person's:
nobody else reads it, whatever happens to the synth's owner or their access. A run binds it by
`reach.with_synth_in_run`; `may_use` is asked in `_admitted`, with the conversation held, at
every use. The person's way is `reach.with_synth`/`clear_with_synth`, which ask no access.
Nothing learns into it yet (`tests/test_person_memory_with_synth.py`).

`memory_search.search_memories` searches a person's own memories, what they have with a synth
and those of synths they own in one call, under DeerMem and mem0, for the first `QUESTION_CHARS` of a question. Nothing calls it yet. A caller must itself ask for what
the owner's memory route asks for (`agents:read`, `memory:read`, no personal access
token), pass the signed-in person as `actor`, and call on the host's event loop (from a
run's or subagent's loop through `on_owner_loop`). Every refusal is one
`MemorySearchRefused` for the whole call and never tells which memory; anything else
raised is a failure. A refusal goes before a failure, and the host's admission, which
locks the synth's row, comes last. It has threads of its own, for the reason above.

Its checks go through `await_drained`, because one cut off by a cancellation can lose a
SQLite pool connection for good. `memory.instance_memory_backend` says for it and for
the owner's routes whether settings and backend give a synth a memory; runs ask
`execution_memory_enabled`, which shares the test of the settings.

`change(host_admission=...)` adds a trusted borrowed-session condition under the
Home→instance locks during withdrawal and finalization; it never replaces current
human or owner checks.

Lifecycle actions are `suspend`, `restore`, `delete`, `adopt` and `grant`. Lifecycle uses the host-only callback inside qualified attachment retirement:
resource→attachment→instance, capture exact intent/IDs and withdraw generation
before effects. Pending never proves containment. Empty/completed retries never
retire replacements; finalization proves captured IDs fenced under current
ownership before reconciling Home generation. Delete commits both tombstones and
the false-retention event atomically; Gateway then makes one guarded host release.
Deleted agents cannot restore; only the owner's own recorded operation is answered
again. Preserve current rights on other restores.
The current owner resolves exact intents with original
actor plus resolver attribution. Fresh adoption
requires current ownership; retry uses the committed immutable snapshot. Rename
must reject pending lifecycle intents. Explicit company targets copy approved
business data, then use existing resource/memory transfer; no private inheritance.

The owner may abandon only after captured and current attachments are fenced.
Keep original attribution and suspended status. `grant` writes or removes one row:
its `permissions` is nonzero to share, zero to remove, and no Home grant follows.
Borrow human reads; never nest pool checkouts.
`only_if_idle` checks actual registry run IDs first in withdrawal, never stored
identity or broad reservations. Generic Space grants cannot bypass live ownership.
Existing-chat legacy actions need a positive unbound lookup.

The authority middleware adds the current synth display name only as
sanitized transient human-role data; never interpolate editable identity into
system text or persist this projection in checkpoints. Scope disclosures do not
include principal IDs, grants, credentials or host paths.
The newest visible human message may supply `person_timezone`: a valid IANA zone
adds a transient local date, weekday and UTC offset at each model call. Hidden
messages and older preferences do not override it. Async projection runs off-loop
because a cold timezone lookup reads files.

`agents/runtime_scope.py` builds an immutable per-assembly description after tool
filtering. Instance file facts require the exact host `AgentExecution` and its
matching prepared `InstanceSandboxProvider`. Inspection/unprepared assemblies
say unavailable, never advertise requester files. Ordinary conversations retain
their own layout. Lead and child prompts share runtime layout, actual actions and
memory scope; never persist this projection or accept it from a client. The
bounded operational-facts disclosure exception excludes prompts, SOUL, credentials,
authority objects, internal host details and membership lists.

`AgentDenied` and `AgentConflict` accept an optional keyword-only `reason` without
changing positional arguments or sentences. Coded conflicts expose it at HTTP 409;
denials retain the private 404 envelope. Work context selects the newest
changes-requested/accept/cancel/reopen event by revision: only changes-requested
retains the attributed note, through later edits. This context grants no authority.

`AgentWork` owns obligations and human commands; `WorkExecution` owns host attempts. Current access
filters before pagination and admits delegation and activation; everything else is the
owner's (`NotOwner`, `Ownerless`), and HTTP read/write ceilings remain independent. Never add status,
outcome, attempt or activation writes to the human command DTO. `work_policy`
is human-managed and becomes effective only through existing definition adoption;
its `enabled` is not read and a brief without one has its defaults.
Model self-update cannot change it or synthesize defaults into old snapshots.

`timed_tasks.SYNTH_TASKS_READY` opens tasks of synths; `test_synth_tasks_closed.py`
compares whole answers of a Gateway where it is false. The Gateway gives
the scheduler `SynthWorker` at its start only while it is true. Open, a person's
`success_criteria` may be `""` (`FinishLine`; never null): no reader shows a heading
for it, and the synth's Work context leaves it out. `derive` still demands one, and so
does a new Telegram draft. `ownership.py` changes a synth's tasks in its own transaction
(`timed_tasks.pass_on`): each is off until the new owner resumes it. That, a deletion
and the account archive never ask the switch. Acts are
`timed_acts.TimedTasks`: rights before the kept answer, which names no person; limit lock,
Spaces, synth, task, times, Work, in that order. Only the owner goes on with a task's Work,
and only with its newest (`timed_tasks.require_newest`); of a repeating task `changes_requested`
is also allowed on a result nobody reviews. The date of a one-time task resumes work that waits
for Resume, and Resume uses up that date (`use_up_date`, in `reserve`). `timed_task_views` reads their state
from the newest Work, as `holds_back` does, in a fixed number of queries; `next_blocked` is
why the next time would start nothing (`synth_worker.with_rights` adds the owner's rights). `attention.Attention`
merges questions with results and failed times, which wait until the owner opens their `key`.
`task_name` alone names a task from its words. `POST …/work/start` (`make_and_start`) derives its
start from the Work, so a repeat finds both; once the Work exists, a refusal is in the answer.
`app/gateway/answer_starts.py` starts what somebody else than the holder answered, as the holder's;
at a Gateway start also what such an answer of the last hour was left without.
The assistant's tasks: an empty title names one after its words, `done_when` is no goal; both
stand in `ScheduledTaskDetailsRow`, and a task without a row has a name of its own. An `operation_id` makes one task (`create_once`).

`AgentConversations.assignment` finds or starts an assignment's one conversation
(kind `assignment`, no participant); `activate_work` runs every attempt there after
`require_startable`. `refuse_typing` guards it at the thread gate and in `start_run`.
`work_files.py` copies a conversation's files into `assignments/<id>/`; ids derive
from the request, so a repeat copies nothing.

`stop` requires the owner, or access by the named attempt's requester,
plus `runs:cancel`, including receipt replay. Only starting/running attempts
accept new stops. Both HTTP and human-input plugin callers pass the validated
attempt id to cancellation dispatch; never cancel a newer attempt on replay.
Stopping preserves the assignment. Confirmed nonsuccess becomes cancelled;
uncertain cleanup stays uncertain and success may win.
`attempt_for_stop` is a drained read of one original Work attempt under current
ownership or its requester's access. Missing evidence never means settled.

Runtime network rules live in `runtime.py`; sandbox middleware calls its three
helpers. Work/unattended/subagent calls deny and mark their own tool result;
only the owner, in an interactive conversation, receives an agent card, with temporary access.
The instance provider delegates network mode, TTL, event claims, pending denials
and decisions to its baseline. Event and decision operations accept only its
prepared sandbox ID; another sandbox or absent baseline yields no authority.
Inherited async wrappers retain off-loop I/O and cancellation drainage.
Work's server-owned autonomous mode follows caller-key scrubbing, and its prompt
adds the question rule only with `report_work`, outside delegated scopes.

Mutations reserve the SQLite writer or lock sorted source resources → instance
→ Work. Capture persisted decision sources before locking and compare them again
under the parent/Work locks. Idempotency binds instance/actor-kind/actor/Work/exact
request and rechecks current authority before returning a redacted receipt.
Sources are bounded Space locators, given only under `library/`, the folder of an
assignment the giver reads or `shared/` in the linked company Space (`source-not-shared`); what an
assignment holds already is not tested again and stops nothing.
Every current/history/retry projection rechecks source READ. No file-version claim. Plain-text human input is an explicit
shared disclosure, never a canonical decision by implication.

Assignment changes supersede blockers; typed blocker/outcome/review payloads bind
exact assignment revisions. Outcome acceptance requires a matching reconciled
attempt and exact evidence-set revision, with explicit statement-only review.
Current contents remain unchecked. Changes requested/Reopen clear current bindings
and retain event history. Historical projections do not graft on a newer attempt.
The additive0038 migration registers Work/attempt/event tables. Explicit activation reserves attempts
before existing run admission. See `docs/AGENT_WORK.md`.

`HumanInput` qualifies only Work as its source. One live request per Work matches
its single blocker/outcome. Manual creation atomically adds an attributed blocker;
responses append against request/assignment revisions, while decisions fence the
row and exact response set. All canonical Work commands synchronize closure inside
their transaction, including legacy endpoints. Linked blockers reject legacy input.
Decision locks include original and response-attached sources before instance/Work.
Read state is separate. A question goes to whoever owns the synth when it is read:
nothing writes its stored recipient, and `HumanInputRequestRow.recipient_id` derives
the owner for the Telegram cards. Routes return `HumanInput.public`. History remains inspectable. No request path invokes run or filesystem effects.
`AgentWork.list_page` and `HumanInput.list_page` use scoped creation-time/id
cursors with a fixed aware horizon and current authority on every page. Request
views filter before page counting and scan hidden batches through exhaustion.
Existing list routes retain their contracts; cursors never grant access.
Every list projects its rows with `_project_all`, and `_project` is the same for one:
a fact that a row needs is read there for all rows in one statement, never per row.
`tests/test_work_list_reads.py` pins the number of statements.
`AgentWork.delegate`/`command`, `HumanInput.respond` and `HumanInput.command` accept an optional trusted
`admission(session)` condition. It borrows the domain writer after exact receipt
lookup and source/parent locking, then repeats after projection before commit.
It adds caller custody checks without replacing human/grant/CAS authority.
Exact receipt replay is read-only and bypasses fresh-effect admission. Callbacks
must not open a nested session or acquire resources ahead of the locked parent.
See `docs/HUMAN_INPUT_REQUESTS.md`; additive0039 owns the four new tables.

Work attempts bind the exact host run before native dispatch. Current access,
mandate and assignment checks apply before every
model/tool call; row-only progress does not retire the attempt.
`read_work_context` pages replies; `report_work`
is host-capability bound, with nonhuman attribution and exact idempotent intent.
Factual assessment/revision acknowledges every response. Derived Work is bounded
by adopted policy and awaits separate activation. No human authority is model-writable.

Candidate promotion follows durable terminal success and confirmed owned command
cleanup, SDK closure and no unresolved transport/session evidence. Refresh locked
Work rows after pre-lock snapshots. A `model_stream_interrupted` stop retains
the candidate as attempt evidence and blocks its promotion, even with a
successful run status. SDK close or a lease alone does not prove native
containment. Late/reused terminal observations remain uncertain. Qualified recovery
requires current ownership, exact completed lifecycle scope and captured IDs fenced;
it preserves effects/candidates without success. Additive0040 owns candidate/settled
columns and request/event attribution; never rewrite0038/0039.

Instance AIO clients use the baseline provider's validated `max_bash_sessions`,
matching the native container's Bash capacity; preserve distinct persistent-shell
headroom and scoped command cancellation.

`AgentWork.list_state` checks current access before reading a cursor. Add
state-only facts after projection, keeping offset and service scans unchanged.
`AgentWork.count_active` owns a drained SQL read of durable unresolved attempts,
with current access in the aggregate itself. It has no page cap and does not
use process-local resident capacity as a count of assignments.

`WorkExecution.reserve` accepts a prepared borrowed-writer `admission` for fresh
reservations, checked before writes and before commit under existing lock order.
Exact replay keeps its original retained promise and bypasses fresh-effect guards.
`activation_receipt` qualifies the exact actor/body/attempt without launching;
an unresolved runless reservation needs original helper recovery, not a done
journal. A cancelled caller may observe receipts but cannot initiate that recovery.

When the authorized tool set includes `propose_assignment`, assembly includes
`AssignmentProposalMiddleware` before Clarification. It isolates one supported
proposal from sibling effects and conditionally ends the real agent loop before
another model call. A bare Command END does not override create_agent's outgoing
tool edge. Fallback and Just answer keep normal model continuation. Artifact and
exact current-turn issuer/call/draft proof gate termination; old cards do not.

An admitted conversation job carries its item runner only in the lead run's
execution environment. Before the first model call, the lead claims and stores
items against its exact run and uses the normal isolated helper and Home
acceptance checker. A persisted final-turn decision follows terminal items.
Retry an interrupted helper's failed evidence write at most once under the same
run and lease. An unsettled interruption must reach the lead run's stop reason
on error so recovery cannot repeat the helper. Cancellation and loss of ownership
still take precedence.
Pass the bounded deadline summary to the lead per model call. Only trusted
counts and item positions enter the summary, and it stays out of checkpoints.
The helper shares the lead’s sandbox and attachment under its own restricted authority.

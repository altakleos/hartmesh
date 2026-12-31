# Telegram bot lifecycle

The parts of `app/telegram_bots/` that run a bot rather than a chat: recovery, conversation
preparation, polling, the supervisor, binding, tokens and health, a bot's profile, and strangers. The module guide is
[`app/telegram_bots/AGENTS.md`](../app/telegram_bots/AGENTS.md).

Where this guide says Use or Inspect, read access to the agent; where it says Manage,
read its owner. A policy belongs to every agent.

## Recovery

`recovery.py` is the Supervisor-owned bounded scheduler over the publication
coordinator and the outbox sender. Periodic passes observe marked publications only; no
empty/404/absent-task fact authorizes dispatch. `recovery_page` keysets heads,
fetches every global-turn member with a sentinel and holds malformed, mixed,
oversized, legacy or unsupported groups. Limits bound returned groups/origins,
decoded-payload counts and retained operations, not bytes, SQL scan time or RAM.

Actual negative-copy startup takes one retained page before held/create/send
release. `recovery_authority.py` issues an opaque one-shot epoch for that fixed
cohort. Tickets are host capabilities, never UUID/boolean/JSON authority. They
bind original adapter/token/endpoint/current phase/deadline. Retire all tickets
synchronously before release; unseen/unarmed tail stays held. The distinct fixed
guard prepares current account/target outside SQL with no named private or
execution ceilings, then borrows the existing same-engine custody guard with a
last synchronous ticket check. `publication_recovery` is reserved bookkeeping;
exclude it from business input hashes but compare and validate the complete
stored fact. Atomic `plan_restart_before_dispatch` writes that fact, strict fixed
basis3 primary and all route seals together, preserving null run/assistant IDs.
Marker and closure winners serialize; uncertainty never resubmits a model.
Only the exact closed fact/primary receipt confirms a lost writer result.
Prepare fresh zero-ceiling read admission for that confirmation; recheck SQL
custody after decoding, then the borrowed human account and literal original
read fence. The service compares the actual closure's startup ID with its failed
attempt. That correlation is evidence, never a renewed write ticket. A retired
epoch must refuse each startup leaf before a metadata backend is called.
Known model declarations and malformed bases cannot gain fixed privilege.

Periodic recovery leaves an active publication to its foreground turn, including
the final edit of a visible preview. It rechecks foreground ownership before
committing a recovered reply.

Service slots include native/codec/response cleanup. An absolute pass deadline
shortens coordinator control before its child is queued. Logical expiry admits
no fresh work; a previously authorized COMMIT can settle late. The startup page
and native cleanup can outlast that deadline. Final stop drains the service
before coordinator/client teardown, retaining dependencies on failure.

## Conversation preparation

Conversation preparation reserves `route_basis.thread_preparation` on an actual
admitted, routed, unsealed input before HTTP. Public routing cannot supply this
server bookkeeping; business replay/group comparisons omit it and snapshots
retain it. Save one purpose, endpoint fingerprint, creation UUID and expected
mapping. The mapping and selected-thread outcome commit together under current
owner/account/link/connection/target/generation authority. Existing conversation
row IDs rotate on every replacement, including the generic connection writer,
so a frozen timestamp cannot hide an A-to-B-to-A mapping change. Expected absence
uses atomic insertion; it makes no claim about arbitrary absent-present-absent
history under unchanged authority.

For persistent targets the host creates the conversation through
`AgentConversations.create` as the bound person, retaining the reserved creation
UUID through cancellation and retry. Only channel provenance is written into its
metadata. Reuse requires the authoritative instance binding as well as a fresh
owner-scoped Gateway read; an unrelated stored conversation is replaced.

## Polling

`polling.py` owns retained suffixes and startup-held batches. A poll failure ends
in a retry while the database is down, a refusal with a reply, or a counted death;
it never just stops. An update still failing after `ADMISSION_GIVE_UP_SECONDS` is
let go through `refuse_update`: a brief fault clears within that minute, and no
list of errors could tell the two apart. `handle_update` raises the handler's
error so that clock sees it, and a plain False is an ordinary retry. Keep
`except Exception` at the death guards: a database going down raises raw driver
errors no list names. An uncertain `authority.target` never writes a health.
Serialize every
getUpdates operation, including probes, drops and shutdown confirmation. A
current-token 409 commits `record_conflict` before counters/callbacks/admission;
failed persistence owns that retry before another poll. Successful old-token
results also retire. Pass the complete absolute conflict transition through the
health callback; a timer alone cannot declare conflict. Held release transfers
ownership without waiting for database recovery.
The poller's complete current-link SQL guard uses `await_drained`: cancellation
must finish its cursor and transaction before retirement proceeds. A canceled
SQLite SELECT can retain a lock even after connection invalidation. Recheck
current poll/token identity after the owned guard; stale work still cannot send
or admit input. This guarantee covers that guard, not every driver operation.
Starting pending admission consumes its observed wake. A fresh wake arriving
during awaited admission remains available to interrupt the following wait;
a serviced held-release signal must not skip that failed suffix's backoff.
`defer_start_retry` transfers the first startup rate-limit observation before
any awaited status guard. Rate waits retain that absolute deadline across guards
and queued sleeper startup; ordinary timed waits retain their entry deadline.
Wake/cancel still joins both timer and wake children. Restore requests one discard
intent with
`require_drop_pending`; `complete_pending_drop` only joins that intent and cannot
schedule another negative-offset discard. Await completion outside the lifecycle
lock needed by health callbacks.

## The supervisor

`supervisor.py` owns the one Gateway-loop runtime. Await `check` before serving,
retain `start` as a task, and use the shared health barrier and ten-start permit
for scan/add/retry/replacement paths. A permit covers construction and the first
SDK start attempt; cancelled constructors keep their result owned until loop-side
cleanup. Captured channel and poll identities fence callbacks even when a retry
uses the same token revision. Preserve death history across poll recreation.
Freeze initial membership/conflict facts before routes are admitted; finalize
actual startup pollers only after every first attempt. One coordinator times its
sticky decision from the first actual poll dispatch. Health readiness and send
admission are separate. Defer notices before claiming metadata and gate control
acknowledgements, profile/takeover mutations and raw delivery. The mandatory
`TransportServices.send_allowed()` must return exactly True after the adapter's
last awaited authority/SQL guard. Retired startup buffers cannot retain Updates
after the decision; live failed admission suffixes remain owned and ordered.
`begin_shutdown` drains producers/pollers/workers while retaining the listener.
Owned sender, link and settings readers close their real SQL session through
`sql_readers.reader_session`. Their bodies remain cancellable; rollback and
connection return drain before cancellation leaves the reader, including repeated
cancellation during close. Borrowed sessions and transaction owners stay separate.
The Gateway drains existing channels before `stop` confirms safe offsets,
unsubscribes and closes clients. The Gateway owns the single five-second stop
grace. Only its expiration calls `drain_after_stop_timeout`: retire future latch
retries, wake/drain backoff, then join the active SQL attempt and the same owned
client cleanup before database teardown. Ordinary cancelled stop waiters retain
retry intent. A late successful commit remains durable; an unpersisted latch
gets one fixed diagnostic and keeps local refusal. Already-started work may
outlast grace; no new SQL retry survives the database owner.
Do not install future-stage no-op schedulers or trust manager text as a model
source.

## Instance conversations and policy

Instance conversation preparation uses the existing `AgentConversations` service
as the binding's human owner. Preserve the saved creation identity and drain its
writer before cancellation returns. Check current Use, execution readiness,
sandbox restart eligibility and free file space in order. Both the authoritative
Gateway projection and in-process binding must match the target before mapping.
Instance publication captures the original `AgentConversations` service, exact
thread binding and owning engine. Repeat those checks before enqueue and POST.
Plain messages, attachments and ordinary card answers can proceed when all
sandbox places or uses are taken. A tool that needs a sandbox requests it
during the reply. A network decision needs the original sandbox before the run.
Telegram checks a saved choice for expiry before checking capacity, and
the Gateway reserves the use at admission. Work retains its separate admission.
Retained Telegram content
reads still require an active target, current Use and conversation audience,
but do not require execution readiness or a workspace. Paused/retired targets
retain only fixed status delivery; generic web Inspect reads are broader. The borrowed writer rechecks the
joined link, binding, owner, Use/Inspect provenance and policy/discard snapshot.
The HTTP binding projection must agree; metadata is never an instance identity.
The run is checked before every effect and after every wait. One check lends one
session to all its queries and asks each fact once. It gives its connection back
before it waits for the configuration, the machine, a rights provider or a file.
The joined snapshot stays the last query; rights, connection and the read rule come
before it. After the machine admission everything is asked again. Nothing of a check
is kept for the next one.
A query that joins `agent_access.people()` to a link's row does so with
`link_access.access_of`, which also names the captured link's synth and owner;
PostgreSQL would read every owner and grant otherwise. Its caller must refuse a row
that no longer has that synth and owner.
The channel scope carries the instance ID separately from custom-agent names and
adds the owner's stored time zone to human-message context. Browser setup checks
current access, the policy and execution readiness before token inspection;
the atomic writer locks instance/grants before owner links and checks policy.
Final human/service authority is reread after all capacity reads. Same-bot token
repair needs current Use but remains available during policy/execution holds or
archival; swapping to a different bot uses new-setup admission.
Setup keeps suspended instances connectable without reserving a workspace.

`policy.py` stores every synth's Telegram setting in the existing policy table. Its
reads and upserts drain admitted SQL through cancellation. Browser policy routes
require a session and route ceilings. Everyone with access reads the value, its owner
also the counts; only the owner changes it (`not-owner`, or `ownerless` when the
synth has none, which keeps the stored value). The upsert borrows its writer for a fresh human and
locked instance/grant admission on the authority's exact engine; no second
session or provider call belongs in that writer. Counts intersect the people with
access with connected links. List restrictions include only instances the caller has
access to, including those without bots.

Delivery checks current instance policy at claim, each part and raw transport.
Off skips pending delivery; protected strengthens saved parts before sending.
Instance raw-send fences preflight the live host authority, then read link,
instance, access, policy and discard intent in one final SQL snapshot;
no separate grant/policy refresh can publish an earlier protection decision.
Lifecycle notices retain exact destination/revision and optional expected policy
through SDK limiter waits. Live instance previews additionally need current Use;
protected policies admit no draft, including voice preparation. Optional fixed
lifecycle notices can still explain disabled access, with protection preserved.
Policy-off reconciliation stops polling after its one bounded notice and ends
pending work without consuming callbacks. Restoration drops buffered updates;
policy notice values and transition events prevent repeated announcements.
The policy writer records a unique `notices.policy_discard` intent on every
instance link in the same transaction as off. It locks links in ID order before
the policy row; discard acknowledgement uses link → policy and never takes an
instance/grant lock afterward. Restoration and startup retain that intent through
constructor/SQL failures, end pending work without consuming callbacks, and
confirm the negative-offset result with its positive successor before clearing
only the captured intent. The poll owner retains fetched/confirmed state through
SQL acknowledgement retries; a new intent retires an older poll before admission.

## Binding, codes, tokens and health

Binding saves account ownership, channel identity, generation, event, sanitized
Start identity and ordered welcome/privacy delivery in one unit. Start accepts
only update/message/chat IDs and an optional topic ID. Welcome input parts are
`{source_ref: {key, values}, silent?: bool}`: a target-specific hello first,
optional shared-reader text, then `hello.privacy`, always silent. The repository
allocates durable part identities and stores source references, never raw codes
or updates. Replay consults that saved Start before consumed-code/state checks;
an old binding generation cannot reconnect. Inbox identities include the chat:
`(link_id, message_id, chat_id)` from additive revision 0043. Every inbox lookup
must carry the captured chat; never delete older receipts to admit another
account's same message ID.

`work_event_cursors.py` provides a dormant binding/restoration hook and startup
initializer. Install the hook before routes admit new bindings. It borrows the
binding writer, replaces only that link's cursor set from one SQL Work snapshot,
and stamps the generation in the same transaction. A restored held binding gets
a new baseline before release returns. Startup seeds only null/mismatched bound
instance generations, including blocked links; matching markers keep every
cursor and preserve absent cursors for Work created while down. Initialization
locks each link and drains through cancellation. Neither path renders content,
sends messages or calls a provider. Supervisor installation remains outstanding.

`work_event_reader.py` supplies bounded, per-pair catch-up after that baseline.
It requires an explicit SQL-only recipient projector borrowing the same writer;
no default projector may consume history. Each link lock fences the generation
through projection, outbox insertion and cursor commit. Event pages follow exact
revision order through the captured Work revision. Missing history rolls back
the entire pair. An absent cursor in an initialized generation starts at zero.
Round-robin link and Work bookmarks advance after failure too; other due pairs
can proceed, even with a batch of one. Bookmarks affect fairness only; persisted
cursors and delivery dedupe own restart and concurrent-reader correctness.
Cancellation drains admitted projection/commit. This primitive sends nothing
and does not consult transport health or the copy guard. `WorkEventIntents.project`
supplies the recipient projection; its source rules live in
[Work delivery](TELEGRAM_WORK.md). Content materializers and supervisor
installation remain outstanding. Reader test fixture projectors qualify
transaction ownership separately from the recipient service tests.

Codes store hashes with captured link/conflict epoch/token revision. Every
current-token conflict commits a monotonic epoch and invalidates waiting codes;
stale tokens cannot change it. Exhausted epochs fail closed. Generic `update`
cannot write binding authority, revisions, origin or health; use their dedicated
transactions. Cleanup invalidates delivery claim IDs and old-generation file/
topic metadata. Disconnect-all is idempotent and mints no new authority.

Token wrapping uses `ProviderKeyCipher` with the Telegram label and bot-bound
variable; its default label preserves existing provider-key bytes. Rewrap uses
`store_token(action="rewrap", expected_revision=..., expected_encrypted_token=...)`
and changes neither logical revision nor valid codes. A logical replacement
retires codes/transport claims while retaining saved same-binding deliveries.
Only a positive plaintext comparison with its captured revision may clear the
pause: `validated_bot.token_changed=True` requires `expected_token_revision`.
Ciphertext inequality proves nothing. Token-replacement receipts contain stable
IDs/digests and owed postcommit actions, never a token or connect code. Read an
exact owner-scoped receipt before old-link lookup or remote validation.

Health cause publication holds a per-link lock before SQL and through commit/
session cleanup. Install process-local causes only after success; token repair
uses that same order. `set_health(..., transition=...)` accepts complete absolute
conflict timestamps and an optional hostname atomically. The poller supplies its
full window on first active entry. Omitting transition metadata preserves the
window; explicit null clears the hostname. Ending conflict preserves the action
pause. `conflict`, `token_rejected`, `stopped` and a conflict's end each write a
link event.

## The profile

Instance reconciliation requires the installed `AgentInstances` and matching
database before interpreting lifecycle facts. Only an actual `deleted` row removes
links, including colleagues' links after the owner's account has been released.
Service absence or failure never implies deletion. A paused synth keeps polling
and can deliver files already presented to a current participant. When reply
text precedes those files, the text stays in the conversation and Telegram
delivers the files. Withdrawn access keeps polling under `agent_unavailable`.
Input rechecks these facts before dispatch. Fixed status notices contain no retained model content. `access.agent_off`
uses a durable one-hour claim; `agent.deleted` claims once before the last disposable
send, then removal records the captured public target/username in `agent_removed`.
The browser lists only its owner's unseen events; reads do not mark them seen.

Access settles first. `instance_lifecycle` asks what the person holds of the synth
(a deleted synth keeps its relations) before it reads deletion, so a person without
access is told `access.agent_off`, never `agent.deleted`, and their link is not
removed with the synth's name. `instance_identity` gives the name only with access
(`WITHHELD_NAME` otherwise), so no ingress value, profile push or notice names a synth
the person cannot read; `ProfileSync` and `RejectedNotices` send nothing for such a
link, a policy notice becomes the generic `access.agent_off` one, `protect_notice`
refuses a policy notice without access, and `removed_for_owner` leaves the name out.
The final send check orders access, deletion, then the account's ceiling, as the read does.
Before a stopped-bot notice leaves another bot, the final SQL snapshot checks
the recipient's current access to the stopped bot's synth.

`notices.profile_target` records the full public name after a successful
profile push. Reconciliation compares this, rather than Telegram's truncated name,
marks changed links owed, and schedules an owner profile pass. Existing pending
pushes keep their retry bounds. A rename during a push is observed on the next
pass; profile and language completion still share the owner writer.

`presentation.py` reads current Use before greeting/help/privacy values and
navigation. `roles.py` reads the actual adopted definition through Inspect and
matches its generated suffix to the current public role catalog; the definition's
private description and soul never become Telegram text. Role-bearing saved
greetings/help retain Inspect checks at delivery, including inside the SDK limiter.
The first and the privacy message say who reads the conversation and, on a shared
synth, what it remembers, in the form of the reader; both facts are read at delivery,
and neither follows how many people it is shared with. `page_permissions` supplies
fresh grants and route ceilings to the shared URL builder; web routes still own
actual authorization. Instance slash words never fall through to custom skills.
Public profiles use only the host name, with no role or owner label.
Profile version 6: instance bots have work/task/new/stop/settings/help. Status
and assign remain typed aliases. Ordinary bots have synths/new/stop/settings/help;
custom bots keep new/stop/help. Existing links receive owed menus at their next start.

`profile.py` owns a bot's public name, descriptions, menu and picture. `ProfileSync`
borrows each running client and owns no worker: the supervisor runs `push_owed` at
start and hourly, `add` pushes a new bot, and a saved language marks the person's
links owed in its settings writer, taking links in ID order right after settings.
One keyed lock serializes pushes per link, and each waiter rereads what is owed.
Synth profile fields recheck the live target after waiting in Telegram's rate limiter.
`finish_profile` compares the saved language in the owner writer, so a language
chosen during a push keeps the link owed. The name goes last because Telegram
rations it. A client replaced mid-push is no failure; its successor still owes the
push. After `profile.retry_hours` of failures a link waits for the next start,
because `_failing_since` is process memory, unless its owner acts. `avatar.py` is a
pure drawing function, always called off-loop; it loads the two pinned `fonts/`
files with `Layout.BASIC`, and initials are drawn only when every character has a
glyph and is left to right. Keep the Python and web colour rule in step.

## Strangers

`strangers.py` keeps bounded unexpired reply charges. The supervisor owns one
ledger through adapter/token replacement and bot removal/re-add, and neither
replenishes the 24-hour pair, per-bot hourly or global per-sender bad-code
allowance. Overflow suppresses a notice instead of evicting a live charge; all
state resets on process restart.

Unavailable instance bots answer incoming messages, including fixed commands, with
the current status notice. Pasted-token removal and stopping an existing turn still
work. Status notices recheck lifecycle alongside protection inside the SDK limiter;
a resumed target cannot receive an obsolete pause, retirement or access notice.
Automatic rename pushes target only changed links and retain bounded retries.

Instance terminal outcomes preserve the instance identity in observation and
persisted outcome validation. Only correlated error-status host stop reasons
select capacity retries (`busy`, `starting-elsewhere`, `run-limit`); restart,
file maintenance, startup failure and full files require a new person action.
Instance-specific capacity notices use the current name. Full-files wording reflects
Manage and its Files link also requires Inspect and a configured public URL.
Ordinary/custom chat classifications are unchanged.

Before publication, `ChatTurns` keeps the original input on refusal. Only a
network decision can encounter `run-limit` here. It repeats admission at the
configured interval until the deadline. Cancel targets the original request while no publication
exists. Stop ends that input before any dispatch. A new run is never inferred
from a manager sentence. Restart and storage maintenance require manual retry.
Execution-unavailable diagnostics recheck Use before reading storage state and
use public support reference words. Existing agents are not gated by quota counts.
Each preparation attempt rechecks instance lifecycle before storage admission.
Known lost Use, pause or retirement closes the original unpublished input through
an owned custody writer, then uses the supervisor's existing throttled status notice.
The metadata-only closure guard permits `agent_unavailable`; creation guards still
require `ok`. Complete grouped input or callback ownership must prove no publication
or primary outcome exists. An uncertain reservation is retained for reconciliation.
Waiting followups close in order, including after reconciliation holds the link;
restoring access never dispatches these closed inputs. Whole writers drain through
repeated cancellation and recheck the original lifetime before commit.
The same writer retires the exact followup/capacity notices and clears their claims,
so an SDK limiter wait cannot deliver an obsolete queue promise after restoration.
An acknowledged creating refusal is rechecked through the same conversation's
execution authority and resource checks. For a network decision, recover the
actual answer from the publication's saved input and recheck expiry before
capacity. Other messages waiting for a busy thread still skip sandbox capacity
checks. The closed saved outcome retains the original
publication and instance binding; no manager sentence is classified. Structured
run interruption frames remain separate work.

Instance sandbox startup uses the original run's `synth_start` events and
accepts older `turn_progress` frames. It shows the starting line immediately and the longer line after 30
seconds still in that phase. Current Use supplies the name; frame wording never
enters presentation. The observer owns and drains both the timer and stream,
including repeated cancellation. These lines are advisory, not completion proof.

### Structured instance errors

Unclassified instance errors read bounded structured error evidence from the
original scoped facade, in live observation and recovery. Only validated host
codes select interruption wording; native text never does. Closed saved error
facts remain bound to the original instance, publication and run and never become
live capabilities. Recovery Files links require current Inspect at the final SDK
boundary; full-files deletion wording additionally requires Manage. Public
provider names come only from the validated public product identity, read off the
event loop. An owner-only network refusal has no hostname in the host frame, so
the fixed reply uses its form without a hostname.

Repeated startup guidance retains the `start.ws_failed` source key. Under the
link writer, its planner reuses an existing primary's frozen boolean hint or
checks the two nearest durable primary/reset plans in the same binding and topic.
Only a validated prior startup-failure primary in the same conversation qualifies.
Other outcomes, terminal prepublication input plans, missing history and tied
timestamps conservatively reset it. Auxiliary notices and transport retries do
not count; caller-supplied hints never establish the count.

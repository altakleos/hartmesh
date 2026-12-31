# Assignment records

An assignment (Work in the code and the routes) is a durable commitment of a synth.
A person with access gives it an objective and assessable success criteria; the
record and its history persist independently of people's conversations. Domain procedures belong in
adopted instructions, skills and trusted extensions, not Work schemas.

## Reading an assignment

The web interface opens a single assignment alongside the list at widths of
1024 pixels and above. On smaller screens use **Assignments** to return to
the same row. The list uses the summaries from the list endpoint. Opening a
row reads its current details, including questions, result files and actions.

The single-assignment GET includes `brief_changed_at` for the owner only.
This UTC timestamp is null until the synth adopts a different revision after
the upgrade. Confirming the assignment does not change that time. An active
attempt also carries `started_at`, initially the reservation time and then the
current running attempt's admission time when available.

## Starting work

Saving an assignment, providing input, recording a decision or changing a due
target does not execute the agent. **Work on this** and **Resume** explicitly
start an attempt through the existing conversation runtime. The
[Attention inbox](HUMAN_INPUT_REQUESTS.md) supports human and agent requests,
attributed human responses and separate factual assessment during execution.
Ordinary conversations remain available independently of Work.

## Use

Assignments are available for every synth; there is no switch, and
`work_policy.enabled` of a stored definition is not read. Delegation
uses the adopted priority and review defaults. The owner may change priority,
review and due targets; an adopted required-review policy cannot be waived.
Dates express expectations and do not schedule execution.

Everyone with access to the synth sees every assignment with its notes, history,
questions, answers, results and files, gives assignments, and starts and resumes
work. The owner alone edits, withdraws, reopens, requests changes, decides,
accepts and reconciles, and answers questions: anyone else with access gets
`not-owner` (403), and while nobody owns the synth, `ownerless` (409). An attempt is
stopped by the person who started it or by the owner.
Provider `agents:read` is also required, and mutations require `agents:write`.
PATs and client-selected actor identities are unsupported. Work visibility does
not require Space READ; referenced files have their own current access checks.

Optional `work_policy` fields are `default_priority`
(`normal`), `review_required` (true), `responsibilities` (up to 32 unique key/label
pairs), `allow_derived` (false) and `max_derived_per_activation` (1–20, default3).
During an admitted attempt, the agent may suggest follow-up Work or register
bounded derived Work when allowed. Derived Work uses the adopted defaults and
requires its own explicit human activation. Human definition APIs accept these fields; model self-update
cannot alter them. Old adopted snapshots retain their exact bytes and hashes.

## States and accountability

Open means a commitment remains. Blocked means input or a decision is needed.
Submitted means **Ready for review**. Completed means either a human accepted
the exact outcome or, where review was not required, **{name} reported
complete**. Cancelled means the owner withdrew the commitment. A run ending does
not prove an outcome is complete.

New records start Open. The owner can create a linked human-input request, atomically blocking open
Work. An admitted agent can also request information or a decision. Human
commands cannot invent a completion report; only the exact current attempt may
report a completion candidate. Submitted assignments
require **Request changes** before editing; Completed/Cancelled assignments
require **Reopen assignment**. Both clear current outcome/review bindings and preserve
history. Assignment changes retire the old blocker and advance the assignment
revision. Progress/input changes advance the row revision without silently
changing the commitment.

Factual input is attributed history; it does not approve a decision or resolve a
blocker. The owner's binding decision targets the exact question/revision and
requires current access to its source basis; a source on a person's own Space,
which only an older record can name, holds nothing up. Neither action starts
execution or waives review. Changed instructions require the owner to confirm open
Work before any future execution.

Acceptance binds the current assignment, outcome and evidence-set revision to
the authenticated human. This stage supports only explicit acceptance of the
**recorded outcome statement**, acknowledging unchecked or unavailable file
contents. Client-supplied digests are not accepted as proof of file review.
Historical acceptance is distinct from the current mutable file; **Current
contents not checked** is always shown until a qualified observation exists.

## Sources, limits and API

References are bounded `{kind: "space_file", space_id, path}` locators. A reference
given now, by a person or by the synth's own report, names a file of the synth's
`library/`, of the folder of one of its assignments (`assignments/<id>/…`), or of a
company Space everyone with access reads; anything else, a conversation's folder
included, is refused with `source-not-shared`. An edit keeps the references an
assignment already holds without testing them again, and stored references stop no
start: what is unavailable is shown so, and the work goes on without it.
Paths are canonical relative paths, at most 1024 characters; no existence
certification or content retrieval is implied.

`POST /` also takes `conversation_files: {thread_id, paths}` (1–16 paths relative to
that conversation's folder, which the caller must read). Each file is copied to
`assignments/<id>/<name>` by one host file operation before the record is written,
and becomes one of its references. The same request repeated copies nothing twice.
It answers `storage-busy` while the synth's earlier files are being moved. Current access is rechecked on records, history and exact retries;
unavailable references become opaque placeholders. Spaces owns viewing,
exporting and all filesystem guarantees.

Endpoints below are under `/api/agent-instances/{instance_id}/work`:

| Method/path | Operation |
| --- | --- |
| `GET /` | Records filtered by current access, `limit` 1–100 (default 50), bounded `offset` when no state is requested |
| `POST /` | Delegate objective/criteria with UUID-hex `operation_id` |
| `GET /{work_id}` | Current record, attempt and explicit-activation availability |
| `GET /{work_id}/history` | Newest-first attributed events, same pagination |
| `POST /{work_id}/commands` | Typed human command with expected row/assignment revisions |
| `POST /{work_id}/activate` | Explicit activation with exact operation and row/assignment revisions; the answer names the assignment's conversation as `thread_id` |

For the list only, pass `state=unfinished` for creation order or
`state=finished` for completion order, newest first with descending ID
as the tie breaker. Pass the returned `next_cursor` as `cursor` until it is
null. Restart at the first page if the gateway restarts. A position belongs
to one person, synth and state. Every page checks current access.
Finished pages include `total`. Withdrawal stays unfinished until the
attempt closes. Its displayed date remains the time of withdrawal.

State pages include the open question’s purpose and timestamps, the last
applicable human action, the withdrawal time and attempt start information
where recorded. The Tasks tab reads all unfinished pages and the first
five finished records together every five seconds, keeping older pages open.
Without a state the list keeps its offset pagination and original fields.

Command actions: `edit`, `cancel`, `reopen`, `changes_requested`,
`stop`, `reconcile_mandate`, `reconcile_attempt`, `input`, `decide`, `accept`. Every command rejects fields
belonging to other actions. Reopen/changes/reconciliation require a note.
Input/decision require exact blocker identity and revision; acceptance requires
exact outcome/evidence revision, `basis: "outcome_statement"` and
`acknowledge_unchecked_sources: true`.

Objective, criteria, progress, question, outcome statement and notes are bounded
to4096 characters; each source array has at most16 references. Due timestamps
must include a timezone. Rows and assignments use positive31-bit revisions.
Operation identities bind the exact actor, Work and request. Retry the same body
and identity after an uncertain response. Changed requests conflict; revoked
access is not restored by a receipt. The UI retains uncertain requests and
requires explicit reference replacement when unavailable references would be
removed. Concurrency conflicts require reviewing the current record.

Conflicts with a stable reason return HTTP 409 with `reason` beside `detail`.
Uncoded conflicts keep their existing `detail` body; access denials are 404 with
`unavailable`. Clients should use the code rather than parse the sentence.
Activation codes are `conversation-changed`, `space-changed`, `sources-changed`,
`agent-not-active`, `execution-stale`, `brief-changed`,
`lifecycle-pending`, `awaiting-review`, `work-closed`, `conversation-mismatch`,
`operation-mismatch`, `work-changed`, `attempt-running`, `attempt-unsettled` and
`revision-exhausted`. Delegation and shared admission also use `not-visible`,
`not-owner`, `ownerless`, `source-unavailable`, `source-not-shared`,
`responsibility-unknown` and `review-required`.
Decisions and acceptance refused during an unresolved attempt carry
`attempt-unresolved`; this does not authorize an automatic retry or new run.

## Persistence and compatibility

Migration `0038_agent_work` follows published `0037_agent_lifecycle` and adds
`agent_work`, `agent_work_attempts` and `agent_work_events`. It validates existing
schema shapes, including the partial unique index allowing at most one
unresolved attempt per Work. Explicit activation reserves an attempt before run
admission. Host reconciliation requires the exact run and confirmed owned cleanup
before declaring that attempt terminal.
Work history has no user/chat cascade; downgrades refuse to erase used tables.
No existing rows, consumer files or adopted definition hashes are rewritten.

Human-input migration `0039_human_input` adds requests, responses, receipts and
read state after0038. Canonical Work transitions synchronize linked requests in
the same transaction; their decision/review commands require exact request and
response-set acknowledgement. See [Attention](HUMAN_INPUT_REQUESTS.md).

Migration `0041_storage_host_replacements` follows `0040_work_execution` and
adds nullable `contained_reason`, `workspace_ready_at` and `attachment_id` to
`agent_work_attempts`, and permits `host` as an actor in `agent_work_events`.
The host writes those existing columns when preparation confirms the workspace
and when containment settles an interrupted attempt. This integration adds no
database schema or configuration-version change.

## Explicit execution and supervision

Activation adds the current `runs:create` ceiling to access and
`agents:read`/`agents:write`. The server checks the adopted mandate and the exact
assignment before dispatch.

Each assignment has one conversation, of kind `assignment`. Its first activation
starts it and every later attempt runs in it; its creation id is derived from the
assignment's id, so a retry and two people who start at once find the same one. It
has no participant: everyone with access reads it, search finds it, no list of
conversations shows it, and nobody types, renames, branches or deletes there
(`assignment-conversation`, 409). A run in it is cancelled by its requester or the
owner. Each attempt in the work answers carries `conversation_readable`, whether the
caller reads the conversation it ran in: an attempt from before assignments had
their own ran in some person's. The attempt's `thread_id` comes only with a
readable conversation and is `null` otherwise.

The latest request-for-changes note, its author and timestamp are included in
`changes_requested` in every later attempt's Work context, including after an
assignment edit. Acceptance, cancellation or reopening clears that context entry.
The note remains attributed human input and never starts work by itself.

An attempt records its actual conversation/run identity. Starting, Running,
Stop pending and Outcome uncertain all prohibit a replacement attempt. Retry the
same activation operation and body after an unknown acknowledgement. Recovering
its receipt never creates a second worker for an existing run. When the host
confirms the original workspace is gone and no run remains in flight, it settles
an orphaned attempt as failed, preserving its candidate and next action without
promoting an outcome. One host-attributed `attempt_contained` event records the
exact attachment, attempt and reason. A new explicit activation is then possible.
Unconfirmed containment stays unresolved; terminal run status alone is insufficient.

The attempt projection includes `workspace` (`starting`, `ready`, or null after
settlement) and `contained` (null or `{reason, at}`). Recorded host reasons are
`idle`, `start-failed`, `outcome-uncertain`, `container-absent`, `run-orphaned`,
`operator`, `host-replaced`, `lifecycle`, and `storage-recovery`; host settlement
can also record `run-never-started`. History exposes the recorded reason and attachment ID.
The Work list's `work_capacity` counts all in-flight attempts, including launch
reservations, against `max(1, sandbox.replicas - 1)`. Its `running` details are
filtered by access. Each synth sandbox admits up to
`sandbox.max_runs_per_synth_sandbox` runs (default 2). An ordinary chat still
has a sandbox slot while a Work attempt holds the other slot in the bundle.

**Stop** ends the current attempt and leaves the assignment open. It requires
the owner, or access for the exact attempt requester, with
`agents:read`/`agents:write` and `runs:cancel`. The command names the exact
`attempt_id` with current row and assignment revisions. The attempt first becomes
`stopping`, then `cancelled` on a confirmed nonsuccessful run end; a run already
finishing successfully can still succeed. Its workspace stays available;
Resume is a new explicit activation. `no-running-attempt` refuses a stale Stop.
Cancellation follow-up reads the original attempt, including a run bound later;
it never substitutes a successor. A missing run or cancellation acknowledgment
does not establish settlement. Current stop grants and route ceilings still apply.

Changes of the instructions close the workspace and end work in flight. Sharing closes nothing:
removing a person ends only the work that person started.
`only_if_idle` instead refuses a busy change with `work-in-flight` and its run IDs.

An attempt runs in `autonomous` interaction mode: it never offers
`ask_clarification` or a network-approval card. To ask a person, the agent calls
`report_work` with `action: request_input`; this blocks Work and sends the question
to the owner’s Attention inbox. A prose question alone leaves Work
open. A blocked site remains blocked and is recorded in the conversation.

Progress changes the row revision without changing the assignment. A completion
report remains a **candidate** until the matching run succeeds, owned operations
settle and current assignment/access checks pass. Only then does it become Ready
for review, or {name} reported complete where review is not required.
Required review creates the canonical human-input request. A finished run without
a candidate leaves Work open. Earlier reports remain in attributed history.

Replies may arrive while a run is active. Information assessment names the exact
question revision and every current response; new replies reject stale assessment.
The agent can replace an inadequate factual question while retaining a
blocker. It cannot impersonate a human decision or accept its own outcome.

Editing or cancelling active Work also requires `runs:cancel`, records the exact
stop intent and fences stale reports. Cancellation metadata is not physical
containment. For an unresolved attempt, the owner first
completes the existing lifecycle containment operation. **Reconcile contained
attempt** submits that exact operation and attempt, expected revisions and a note;
the server verifies the captured native environments are fenced. Recovery preserves
reported effects and marks the attempt failed, never successful. Inspect effects,
restore/revalidate the mandate as needed, then explicitly Resume. The command API
uses `attempt_id` and `containment_operation_id` for this same operation.

The Work page shows responsibilities and page-scoped current Work, needs attention
and recent outcomes, with separate attempt status and last activity. Follow-up
suggestions can prefill a delegation form but need human submission.
No calendar, event or reply automatically activates Work.

Additive migration `0040_work_execution` adds nullable candidate/settlement columns
to attempts and human/nonhuman attribution to request creation and events. Existing
request/event rows default to human attribution. Used execution or agent
attribution blocks downgrade. Existing definition hashes and consumer file formats
remain unchanged.

# Stored conversation jobs

Use `deerflow.access.conversations.owned_by` for owner checks on the batch
row and in SQL before paging, including each export page. The router checks
`batches.in_thread` after admission. For a managed job, keep
`batches.thread_binding`, `matching_grant` and `may_replay` at the existing
transaction boundaries. Check live accounts and leases separately.

An entry without a scope uses the ordinary batch worker. For a recognized agent
scope, the worker observes the source run and leases admission of a new run.
The admitted run owns helper claims, results and the single final turn. Keep the
typed private execution projection separate from owner-visible controls and
counts. Unknown scopes receive no worker or operator writes.

Record `_markdown_headings_format` independently from `_json_keys_format`
when the batch writer normalizes the original heading list. Older batches
can carry the JSON marker alongside clipped or rewritten heading criteria.

Submission locks the physical conversation before checking for an open job.
Admission locks the batch before its execution fence. The run insert and the
stored continuation run ID commit in the same transaction. Both the captured
session principal and thread incarnation must still match. The full Gateway
run store rotates each open job's private thread generation on an intervening
admission, across owners. Checkpoint reads use that generation so even a
completed and deleted competing operation invalidates an earlier decision. Cross-store writers
use PostgreSQL row locks or SQLite's immediate write transaction.

Use the last expired run lease to bound a replacement, falling back to the run
update time only where leases were disabled. Replacement requires unfinished
items, leaves terminal results intact and reuses the original item deadline.
With durable cancellation, a shutdown replacement requires the first action
`interrupt`, its timestamp and `gateway` actor, and an unrevoked run ending
`interrupted` with `gateway_stopped`. An anonymous interrupt can win after
shutdown's initial read. Never infer a gateway actor from a missing requester,
operator ID or stop reason alone. Preserve legacy shutdown recovery for rows
without any cancellation fields.
Final model execution is claimed once in durable state. Monitor the admitted
run after its items end. Confirm completion from its latest persisted lead
reply, using the transcript visibility rules, before recording an outcome. Readers can reopen the
existing status columns across versions. Derive the deadline count and the
final lead's item positions from cancelled checks without a cancellation
request and with `time_limit` or `model_stream_interrupted`. At the deadline,
store an already observed interruption and any published partial report
under the original run and item
lease in the transaction that retires unfinished checks. Cleanup can expose a
new interruption or more evidence for a known one. Update only retired items
in the cutoff receipt, and preserve earlier evidence. Recheck the admitted run
and deadline record before adding evidence. Keep the receipt through Gateway
shutdown if it overlaps the cutoff commit or helper cleanup. Save the verified item IDs in private carry state atomically with retirement.
Retry a failed cutoff once with the same run, lease owner and timestamp so
a lost commit acknowledgement recovers only that receipt. A failed evidence
write can retry once under that receipt. Stop on ownership loss or cancellation
by a person. Web run cancellation records the role with the first accepted
action on the run row. Panel cancellation checks that durable decision
under the existing batch-before-run lock. Keep actor IDs out of the projection.

Run `tests/test_bound_batch_lifecycle.py` on SQLite and PostgreSQL for changes
to admission, cancellation, recovery or item ownership. Ordinary and previous
reader controls are in `tests/test_batch_scope_repository.py`.

For ordinary and bound items, `model_stream_interrupted` prevents automatic
retry and fails dependents, even when a partial result was saved. Preserve a
failed interrupted item's bounded report, preview, truncation flag and cited
evidence together under its original lease. Its status and error remain failures.
An interrupted lead run cannot confirm the final reply or start a replacement during recovery.
A renewal exception stops work. Only an interrupted result may still settle
under the original lease, with the repository rechecking ownership and cancellation.
Preserve the entire terminal payload on a repeated write. For returned failures
the bound attempt limit determines whether to wait for stream cleanup.
A failed poll or gateway shutdown can release even the last attempt. Stop
normal work, then let the owner observe the remaining cleanup grace. Save an
interrupted helper's bounded evidence before the deadline under its live run and
item leases as its cleanup settles. Recheck those snapshots when the group drains
to retain newly published evidence, skipping identical writes. Reconciliation
retains that evidence when cancelling unfinished items and refuses replacement
if the item evidence committed before the run's stop reason. Only cutoff
cancellations count toward the deadline. The worker
carries an unsettled interruption into the owned terminal write even if the
evidence write fails. Explicit cancellation and loss of ownership still take
precedence.

A submission's durable call identity and request digest distinguish a replay
from changed work. Reauthorize a managed replay against its original owner,
thread, incarnation and execution grant. Ordinary workers account for tokens on
each item attempt at its recorded model and time. Managed conversation helpers
already report usage through the owning run journal.

Ordinary manual retries compare the failed item's private `retry_generation`
and advance it with the reset. Never infer identity from attempts or timestamps.
Owner item reads expose a failure-specific `retry_token` for the browser.
Check the token before changing dependencies. An interrupted failure also
requires explicit confirmation. Keep retry tokens out of exports and tools.
Only a winning reset may invalidate an unadmitted continuation. Recheck the
parent under the write lock and preserve any pause. Fail waiting descendants
before committing a final failure or resetting a legacy failed prerequisite.
Nest the recursive query inside the UPDATE so SQLite opens a transaction
even when propagation is the first write. Cancellation rolls it back too.
The caller refreshes the batch after dependency propagation. Preserve a
pause while a failed item has an unmet prerequisite, even if an independent
item finishes last. Resume must settle a fully terminal batch before a
follow-up can start. Bound jobs must supply the verified parent predicate.

A durable source hard stop retires ordinary pending or dispatching follow-up batches in the owned terminal transaction, even when the public run reason records a delivery error. Recheck prior writers’ source stops during claims and prelaunch lease renewal. A transaction that waits for several batches locks them in ID order. The source's terminal write waits. A claim skips a locked batch, and excludes stopped work from its selection and its writes until a later pass retires it. Keep ordinary source errors and batches without follow-ups independent.

A SQLite statement cancelled inside a transaction can keep the write lock while
its error is held, so cleanup cannot save. Mark a write that settles or changes
an existing batch with `finish_before_cancelling`. Mark claims with
`undo_before_cancelling` and call `refuse_cancelled_commit` before they commit,
so that work which never started loses no attempt. `job_writer` makes that call
for job writes. `create_batch`, `cancel_unavailable_bound_batch` and
`mark_item_running` are not marked.

Ordinary workers finalize provider failures under the existing item lease.
Refund only a confirmed pre-tool failure without a stream interruption. Leave
the item pending until its delay expires and a live slot opens. Charge and
fail a possible tool dispatch even if attempts remain. Commit token usage,
dependency failures and the parent outage streak together. Refresh the parent
after the fenced write on SQLite. Three outages pause new claims and follow-ups
until resume. Rate limits leave the streak unchanged. Resume clears the pause
and streak but preserves each item's wait and budget. Keep provider markers
private and expose only the fixed pause reason.

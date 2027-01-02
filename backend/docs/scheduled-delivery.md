# A controlled call at the end of a scheduled run

The internal host can associate one [catalogue action](action-review.md)
with a running occurrence. The application does not install this host.
The extension API has no transaction for schedule admission and the final
handoff together.

## Installation

Stop all writers and take a consistent backup. Check the installation and
database identity, including the current action revision, against independent
records. Use one SQL primary with the scheduled tables, service connections
and an explicitly provisioned [action store](action-store.md). Call
`FinalSteps.provision(store)` once, offline. This registers existing tasks
and creates three private tables for task generations, links and dates.
Never provision over missing or damaged state.

All participants must use the same version, clock and primary. Supply
`FinalSteps(store).sessions(engine)` to the scheduler, task repositories
and assignment services. Use the normal locked editing paths. Other writers,
bulk SQL edits and mixed versions cannot maintain these associations.
Keep decisions, identifiers, exact dates and service data off shared surfaces.

## Life of a call

1. After real launch accounting, the owner takes the task, occurrence, run
   and authenticated requester from that launch and obtains `origin`. Use
   its work binding on the controlled caller. A thread alone cannot name a run.
   Hold the usual live admissions. Supply only trusted permission and
   provenance evidence. A personal task allowance requires explicit authority
   and applies to this unchanged task, connection period and tool. The host
   provides current restrictions at every check. A company action always asks.
2. Use `installed_review` to take the wait duration from the provider. Issue and create
   the action while the launch is still live. Its preparation and link commit
   together. Keep the key within that host. A fresh process opens the same
   store, calls `latest(task, host)` to recover the launch, binds that work
   to the caller and calls the review's `pending()` for the key.
   Recover earlier dated history with `origin` from the retained occurrence
   and run. The task incarnation and requester must still match. A historical
   link cannot grant another execution.
   The review supplies the current question and deadline. Only its original
   requester can view or decide. A response continues the stored call.
3. Let the existing completion path record any actual processing verdict.
   For a neutral ordinary run call `drained(runs, origin, now=...)` once after the owner observes
   physical completion. A task timeout still needs its independent fenced
   retirement confirmation. Use normal assignment settlement for synth work.
4. A poll inspects at most the requested batch plus 32 candidates and rotates
   past blocked rows. It advances a retained recurring date covered by the
   decision, keeping one date per task and instant. It omits intervals already
   lost to downtime. An overdue date before a trial stays due. Use `skips`
   with the last returned instant as the next cursor, up to 100 dates per page.
   Every date in that list was withheld by the linked call. A one-time edit
   follows the existing rule for its task kind.
5. Use `outcome` for the delivery result, independently of the processing
   result. With `detail=True` it also returns which answer was missing on
   expiry and the time the hold ended. An unknown or acknowledged submission
   has no confirmed completion. Only a qualified status check can resolve
   that uncertainty without reopening the hold. After restart use the
   review's `status_saved()` for this check. It needs no saved key.
   Never replay it. Fresh preparations compare prior effects. Call `retire`
   with the original trusted association on loss of authority, deletion,
   cancellation or a new sign-in, before forgetting the actor's history.
   It preserves evidence of work that already left. Use `reap` to reclaim
   expired payloads even without polling. Polling needs no sweep to observe
   expiry. Deleting the task removes its links and dates. Reconcile the action
   separately with the original trusted association.

## Recovery

While a durable worker is running, preparation and submission require a
live lease and no cancellation request. Delivery uses the scheduler's
rules for stops, including service questions and goal verdicts. A committed
failure blocks submission immediately. `drained` preserves that outcome
even before the next poll. A call that already left can still record its
receipt.

After the worker confirms cancellation, call `retire` with the original
association. This closes the wait and preserves uncertainty for a call
that may have left. A cancellation request alone or a lapse in the
worker's lease leaves the decision pending until reconciliation.

After normal drain, a linked decision can outlive the execution lease.
After takeover, the old worker cannot send. Use `latest` and `pending` to continue the existing
decision with the original requester. If takeover committed before the
occurrence could settle, the next recovery pass preserves the previous
processing result for a linked call with no independent verdict.

Use a fresh task ID for every new task. The controlled host refuses an ID
with retained occurrences because their conversations could gain access
to the new task. If all occurrences were removed with the task, cleanup
still distinguishes its actions from a later task using the same ID.
The old action's uncertain effects remain available for repeat checks.

Stop the affected writers on a missing or inconsistent association. Check
the task incarnation, original launch, account and action store against the
same backup and the receiver's independent records. Restore a consistent set
only after reconciling later changes. Preserve uncertainty and keep a damaged
task out of service if evidence is incomplete. Never fabricate a replacement
link or release an unconfirmed execution hold.

For an offline rollback, drain execution and finish or cancel decisions,
reconcile possible effects, poll retained dates, then reclaim closed payloads.
Back up the private history. `downgrade()` refuses outstanding work and removes
the three additional tables, including dated history and grant generations.
It keeps the ordinary scheduler and action data. After a later upgrade obtain
new allowances. An old database copy cannot by itself establish the latest
permissions or prove that nothing was sent.

## Ordered sends

For a recurring launch the host can choose one [ordered selection](send-groups.md)
as the final step. The same launch cannot install both kinds of delivery.
This also applies to a manual launch and to a timed assignment. The caller
keeps its original admissions. Obtain `origin` as above, then use
`installed_groups(origin, host, adapter, certify)` with the controlled
receiver. The provider sets the wait for new decisions. Existing deadlines
remain absolute. The host supplies the customer's schedule, inspection
rights and task allowances.

Issue once and keep the opaque intent and original instructions in the
launch record. If creation succeeds but the response is lost, submit the same
intent with identical arguments.
Only a running launch can create the selection. All rows and the sealed
association commit together, before the worker drains. A failed preparation
cannot send anything. An issued intent that never reached preparation can
expire as usual. Never recreate the work from a model response.

After a restart obtain `latest` and bind the caller to that work. Use
`pending()` and `view(key)` to read the selection. Only the original
requester can review it. A local search does not filter the current question,
the pending row's exact preview or the ordered list of remaining sends.
An expired proposal drops out of the available set. Read the updated version
before selecting again. Later questions apply to the current row alone.
Use the normal group methods for each answer, handoff, stop or qualified
status check. A new sign-in cannot take over. Retire withdrawn work before
forgetting its owner. Pausing dates leaves the current decision alone.

The action writer precedes the task, occurrence and producer locks. The
receiver runs outside the transaction. A committed reservation, an answer
and a successful intermediate send all keep the same exclusion. A stop
cannot retract a departure. Recover the outstanding exchange first, using
its lease and the receiver's evidence. An unresolved submission stops all
later rows. A qualified receipt may update the individual result after
another launch without moving the original end time.
To recover a historical receipt, bind the original occurrence and work,
then call `status_saved(source)` with the opaque instruction ID. The host
rechecks access and resolves the member from durable history.

Polls consult committed history under the task lock. Before selection,
the last eligible proposal determines expiry. After selection an unsent
row can end the group only once earlier rows have succeeded and its own
deadline has passed. An unanswered question uses its individual cutoff.
The scheduler preserves the phase at the retained date. For group dates
the private skip link binds the occurrence and reason with the installation
seal. `skips(..., detail=True)` distinguishes waiting from continuing.
The single-call link keeps its old format. The scheduler never fills gaps
from an edited schedule.

Terminal evidence is recorded with settlement or recovered from the same
history on expiry. Use `outcome(..., detail=True)` for the stop reason,
ordered results and effective end. The encrypted result list retains opaque
source IDs for inspection checks, per-row outcomes and missed decisions.
It contains no drafts. Reaping checks at most the existing 1,024 action
slots, up to 100 per selection. A pending link protects final evidence
from unrelated cleanup. Stop the affected writers if the association or
its evidence is missing. A broken link cannot grant a new launch.
Forgetting the work binding also erases its archived individual results.
The scheduler retains the exclusion boundary and dates. An outstanding
departure keeps its original lease cutoff and anonymous repeat evidence.

No schema change is required. Stop all controlled writers before upgrading.
Existing single calls and ordinary selections keep their contracts. Never
mix versions. Before reverting, finish or cancel all scheduled selections,
reconcile uncertain effects and retained dates, then reap the closed rows.
Wait for unused intents to expire. Back up the remaining private history
and use the offline downgrade procedure above. Never restore an old action
store or schedule alone.

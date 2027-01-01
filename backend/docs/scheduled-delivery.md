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

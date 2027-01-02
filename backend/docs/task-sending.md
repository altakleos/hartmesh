# Sending from a task

This is an opt-in host contract for offline [protected actions](action-review.md).
The extension API cannot join the permission read to the final handoff.
Keep that check in the harness. There is no scheduler, deployment, live
caller or public settings route attached to this contract.

## Host records

Use a single [tool permission source](tool-trust.md) and pass a
`TaskSending` adapter to its `Choices` as `tasks`. Use the same choices for
input checks. Keep independent restrictions in the existing policy, limits,
authorization and reasons. Never include an old ordinary task grant among
those reasons. Only the host can supply the callbacks below. They read local
records using the supplied action transaction and authenticated authority.
Order every change with admissions and handoffs on the same primary, including
access changes, listing publication and edits made from other workers. Do
no external work while holding the transaction.

* `launch(db, auth)` must read the immutable original work record. Bind the
  owning scope, actor, work and unique launch revision to the initial task.
  Only a verified independent action can return a launch without a task.
  Missing history stops use. Never reconstruct a launch from today's task.
* `current(db, auth, task_id)` returns the current task in the same scope.
  Use stable team and task IDs, issue a fresh ID for a copy and never recycle
  IDs. Keep the task owner separate from the stable owning scope. Assign new
  revisions on every saved instruction, owner or schedule change, even on
  reversion. Record the schedule's time zone, when it ends and how many
  runs it permits. Pausing within the same limits
  suspends access through host authorization without changing the revision.
  Supply the same current record through `task_identity()` for task-specific
  outside allowances. A mismatch stops the submission.
* `management(db, auth, person, task)` returns a private `Control` with
  current, scoped evidence for both rights. Derive the person from the
  authenticated host session. Use fresh, never reused revisions for rights,
  policy and settings, including changes that restore old values. A name
  conveys no authority.
* `sender(db, auth, period)` and `describe(db, auth, identity, operation)`
  return authorized display text as a `Description` bound to the requested
  identity. Use verified account and operation records, including the
  exact tool and rule. Return no description if the person could confuse
  operations across eligible tools on the connection. Distinct strings
  alone cannot establish that distinction.
  Do not generate descriptions from selectors, user text or addresses.

## Private review

Call `inspect(store, host, task_id)` under management authority. Present
the affected names, account, available operations and selected operation,
current setting, saved choice, any limits, notice and options. Present
`saved_operation`, `active` and `reason` for the pair separately from the
candidate tool's options and block. A save replaces the entire choice,
even when the previous operation belongs to another tool. Keep tokens,
keys and all private evidence out of logs, shared history and prompts.
Call `save(store, host, task_id, token, mode, operation)` with the reviewed
token. Pass the selected operation key only for `automatic`. Read back
after a lost response. A stale review cannot replace a later choice.

Following uses current independent permission. Asking applies to every
send on this pair, including after reconnection. Automatic adds ordinary
permission for the chosen operation only while its task, verified account
period and tool still match. A different operation still uses independent
permissions. Each submission checks the transformed operation, access,
remaining risks and any exact approval again. A choice cannot approve
outside input, repair missing history or retry a call. Replacing a choice
ends retry authority for an uncertain send even if the new setting later
matches the original. If a send cannot
be reviewed exactly, use the service directly.

## Storage and rollback

Keep one sealed setting per pair inside the encrypted [action store](action-store.md).
A new pair follows the connection. An explicit return to following keeps
a fresh revision to reject old saves. Retain no prior choices, names or
task text. The same 8 MiB document holds at most 1,024 connection scopes
with up to 1,024 task settings each. Review at most 256 variants per tool
and 256 candidate sends across the connection.
Keep the latest uninterrupted tool identity intervals with its listing.
A failed save changes nothing. A missing source cannot serve a connection
with saved settings.

Settings outlive individual runs and their deletion. Apply the host's
retention and deletion rules to the encrypted records and backups. Remove
a retired pair only with the affected work permanently fenced and its
identities retired. Preserve uncertain receipts. Update all controlled
workers together and prepare old work afresh only after reconciliation.
Older readers reject the extended history. For rollback keep admission
disabled, reconcile departures and restore matching software, records
and current authority together. Never strip the added fields to downgrade.
Ordinary installations require no migration or configuration change.

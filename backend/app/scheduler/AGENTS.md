# Scheduled execution retirement

Timeout completion is an atomic active-to-failed transition with a non-expiring
`__execution_retirement_pending__` marker in the existing occurrence lease owner.
It records the first terminal history while continuing to hold execution capacity.
No database migration is needed. Never clear this marker based on elapsed grace,
a terminal runtime status, lease expiry, a missing record, or scheduler restart.

All admission, mutation, same-thread ordering and global SQL-budget checks must
include marked terminal rows. Queue claims retain the PostgreSQL advisory lock /
SQLite BEGIN IMMEDIATE boundary. A fenced occurrence-ID + run-ID confirmation
clears only the marker, preserving terminal history and parent projections.

The Gateway resolves actual owner-local worker tasks with store errors propagated.
Only task.done() / the actual worker's done callback confirms drain; completion
callbacks run before cleanup. Cache positive evidence through database failures
and runtime record eviction. Bound observation, Stop and confirmation calls;
track helper tasks and cancel/drain them on shutdown. Stop retries are four per
service object (initial attempt, then 5/15/30 seconds), not a cluster-global count.
Rotate bounded pages of pending holds so unknown owners cannot starve others.

An unconfirmable hold survives every startup. Operators may release its exact
marker only after verifying the old worker and sandbox have terminated, using the
fenced repository confirmation method; service-count configuration alone is no
proof. Do not add an HTTP route that accepts an unverified retirement assertion.

Tests use real SQLite/PostgreSQL repositories and actual asyncio tasks; cover
first-terminal races, cross-instance capacity, thread ordering, bounded retries,
unknown evidence, record eviction, confirmation failures and shutdown. See
backend/tests/test_scheduled_run_time_bound.py and test_scheduled_task_postgres.py.

A `success` run that carries a stop reason (a guard's, or the sandbox refusal's
`sandbox_capacity_exceeded`) did not do its task. `handle_run_completion` only
passes that reason on: `finalize_occurrence` decides, so recovery reads the run
the same way ([lifecycle](../../packages/harness/deerflow/persistence/AGENTS.md#scheduled-task-lifecycle)).
See test_scheduled_capacity_admission.py.

Ordinary runs can deliver an interruption notice with status `success`. After
the pending-input and unmet-goal checks, map `model_stream_interrupted` to
`run_failed` with no result summary. Keep the stored run status intact.
Scheduled Goal occurrences use `finalize_occurrence` to interpret the run's
verdict and stop reason. A durable `model_stream_interrupted` makes a
successful or preclassified unmet Goal occurrence `unmet` with that reason,
even if a prior verdict said it was satisfied. Skip summary lookup for an
interrupted reply even when the notice also reports a pause or finish.
At delivery time, use the durable run's stop reason to omit summaries from
older queued notices that have no interruption reason on the notice itself.

A delayed launch carries the occurrence ID, lease owner and attempt generation
through Gateway admission. Validate them in the transaction that creates the
run. Serialize on the occurrence before the run change clock. Expired queued
heads yield to eligible work. Running occurrences and pending execution
retirement retain the physical conversation until settled.

Managed Telegram failure notices observe the same web-notice transitions under
the scheduled task's writer lock. Stage the first eligible notice in the same
transaction. A successful scheduled run opens a new notification period without
clearing the web notice. User dismissal acknowledges the exact web-notice
version and reopens the period.
Stage the scheduled due time as UTC and format it at delivery using the
recipient's time zone and language. Older queued notices can omit the time.
The Telegram sender rechecks the task owner and ordinary-chat binding alongside
preferences and transport checks.

## Instructions from a conversation

Only the authenticated schedule tool's creation path supplies a private
contribution. Store it atomically beside the instructions, omit it from task
views and keep it out of launch arguments. The launch context binds one
owner, task, occurrence and composed prompt. The run worker attaches it to
the scheduled human message before model work, even when a reference follows.
Missing or edited evidence leaves a gap. Preserve known reads while any
original instruction remains. Deleting the schedule deletes its private field.

## Controlled final actions

Only a host using [FinalSteps](../../docs/scheduled-delivery.md) installs the
extra session hooks. Use its session factory for every participant, including
edits and synth activation. Keep the action writer ahead of the task lock.
Pollers read committed history without taking the writer. Never infer physical
retirement from delivery state. A private skip cannot create a conversation.

The controlled host can use `installed_groups` for a final ordered delivery.
Keep the linked occurrence exclusive until the entire selection ends. Only
the original requester may inspect, select or answer it. Service replies
settle individual rows. Reconcile the group before reclaiming its evidence.
Neither a row outcome nor a skip supplies a task verdict.

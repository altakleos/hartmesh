# Gateway thread lifecycle invariants

Read this guide before changing thread branching, regeneration, edit replay, or
archive/search metadata behavior. It supplements the Gateway module guide.

A successful `POST /api/threads` makes the thread state readable. If the
metadata row was saved but its first checkpoint write failed, retrying with
the same thread ID seeds the missing checkpoint from the stored metadata.
An existing head is preserved. If another writer owns the thread while a
seed is still needed, the endpoint returns 409 and the caller can retry.
SQLite and PostgreSQL stage the seed in a transaction and recheck the writer
lease and thread incarnation before commit. A stale creator rolls back and
returns 409. Checkpoint deletion and seed publication are serialized, so a
successful delete also removes any seed that committed first. Recreating the
same thread ID starts with the new thread's metadata.

**Branch/regenerate checkpoint invariant**: `app/gateway/checkpoint_lineage.py`
walks `parent_config` rather than globally ordered checkpoint history so replay
anchors stay on the selected lineage after regenerations create sibling branches.
New conversation branches persist the pre-user replay anchor before their visible
head through the state mutation graph, which preserves materialized state in both
full and delta checkpoint modes. Chronological compatibility lookup is available
only when the checkpoint head has no recorded parent link. An explicit lineage
that contains a cycle, a cross-scope pointer or an invalid link fails closed.
Existing single-checkpoint branches are never repaired by copying a raw
checkpoint because delta state is not self-contained in one tuple.
Both lookups additionally require the replay base to be a **settled** checkpoint
(`has_pending_tasks` — no scheduled `next` tasks). A checkpoint with pending tasks
is a mid-run snapshot: resuming from it replays the writes of the node that was
about to run. Message ids alone cannot exclude those, because middleware may
rewrite a message's id inside the run that produced it — `DynamicContextMiddleware`
moves the first user turn to `{id}__user` and gives `{id}` to the injected
reminder, so every checkpoint written before it holds the same prompt under an
unmatched id. Selecting one of those re-added the original prompt *after* the
edited one, and the model answered the question the edit was replacing (#4531).
`next` is not derivable on the degraded raw-checkpoint read path, which reports no
tasks; absence of evidence stays permissive there rather than failing closed.
Edit replay resolves its base through the same lineage-first path as regenerate;
it must pass `head_checkpoint` or it silently degrades to the chronological scan
that cannot tell sibling branches apart. Branch, regenerate and edit replay
follow parent pointers only within the authorized thread and checkpoint namespace.
The linked lookup has a 30-second deadline and returns HTTP 504 on expiry.
A checkpoint store timeout before that deadline follows the storage error path.
An unlinked legacy head uses the bounded chronological lookup. When a linked
root already contains only the first human message, a branch can copy its
selected turn without a pre-user checkpoint. Regeneration still requires one.

Regenerate preserves inline images, document blocks and the original caption
order. Edit and rerun replaces the captions at the first prompt position.
An unchanged draft is rejected with HTTP 409. The editor compares only the
editable prompt, excluding document bodies and generated image links.
Use the saved original text to distinguish an injected upload preamble
from literal text. Rebuild upload context under current access checks.
Frame each caption and plaintext document in the model request and restore
the originals in the journal without modifying the checkpoint.

A branch reserves the child thread and creates its ownership record before
writing its replay base and head. The gateway checks the child reservation
before each write, including each step of rollback. If a peer takes over,
the old request drains the write already in progress and returns HTTP 409
when it detects the loss. If a checkpoint write fails while the gateway still
holds the reservation, it removes the child checkpoints before removing the
ownership row. If cleanup stops early, the owner can delete the incomplete
branch through the regular thread deletion endpoint.

### Stopping a reply

Both `POST /api/threads/{thread_id}/runs/{run_id}/cancel` and the existing run's
`POST /stream` accept `action=interrupt` or `action=rollback`. The first accepted
action wins. An interrupt keeps the checkpoint. A rollback asks the executing
worker to restore the checkpoint from before the run. External actions and files
can still reflect work already performed. Check the resulting thread state
before starting work that depends on a rollback.

A member with stop permission may interrupt another person's reply in a shared
conversation. Only the sender may roll back their message. Assignment replies
also require the starter or assignment owner to stop them. Both routes check
current access and bind the request to the selected run. Retries retain the
original actor.

An interrupt retry on an interrupted run is harmless. A rollback after an
interrupt returns 409, including when an older row has no recorded rollback.
With heartbeat enabled, a rollback retry during finalization requires a live
executor lease. An expired lease can lead to recovery as an error, which cannot
restore a checkpoint.

A failed database write is retried. If it still fails, the worker running the
reply stops it anyway for an interrupt. It refuses a rollback with 409, as does
any worker that cannot confirm a request for a reply running elsewhere. The
caller then checks the run and thread before retrying.

A 202 response acknowledges a request. With `wait=true`, the cancel route can
return 204 once it observes completion. The stream route can send the remaining
events. A peer that cannot observe the worker's stream returns an empty 202
even when asked to wait.

### Replay sources

Regenerate and edit preparation count the latest 200 visible journal messages in
the caller’s thread scope. Superseded sources and failed edits stay hidden, so a
long failed edit cannot displace the restored answer. A visible assistant event
takes precedence over a human message’s earlier run stamp, including after a
resume. A hidden answer or stamp cannot be replaced by guessing from text.
An interrupted stream without a checkpointed answer still requires a visible,
interrupted run in this thread.

The web composer sends a selected skill as a leading `/skill-name` command.
Editing the text of the latest completed turn keeps that command visible and
lets the sender remove or change it. The new run resolves the command using
the current user’s skills, the agent’s allowlist and the current activation
grant. The replacement inherits uploaded files and quoted-message context.
An inline `@name` is ordinary text in this editor. A source message’s API
`skill_references` can be independent of its text, so edit preparation drops
those selections even when the edited text contains the same name.

Only a lookup scoped to one user can recover a legacy turn by text alone. The
newest visible run must have succeeded and its stored summary must match the
answer in full up to the journal’s 2,000-character cap. Both historical raw
summaries and current summaries without leading reasoning are supported.
A second matching success makes the source ambiguous. The lookup checks up to
ten visible runs in a page of at most 50 records.

Edit preparation requires changed text and a completed answer from a successful
run. An open input card blocks editing even if an older worker appended text
after the card. A confirmed reply starts another run. Editing cannot replace
a turn split across visible runs because it would leave the original
question or card in the feed. If more visible messages precede the lookup
window, check back to the earliest recorded position of any message being
replaced. A resumed run can record the same prompt again after an earlier
answer. A visible copy in another run blocks editing, even if the resumed
run stamped its own copy.

Regenerate can still replay the reply’s own answer. A reply’s stamp must
agree with its recorded input. A missing reply entry alone does not block
regeneration. Check the earlier journal for conflicts. Without a visible
journal event for that answer, including after
an interruption, it requires the reply’s own distinct run stamp.

The product client also drops saved conversation references when submitting
a prepared edit or regeneration. Other settings, such as model choice, stay
in effect.

A synth rechecks the replay source and sender at run admission. A retry with
the original idempotency key can still recover its existing run.

Both prepare routes omit the previous send’s conversation references. A new
request must attach its own references to read other conversations.

### Chat archive

`POST /api/threads/search` accepts an optional strict boolean `archived`: omitted
or null preserves the unfiltered API, true selects only JSON boolean
`metadata.deerflow_archived=true`, and false includes missing/null/non-true legacy
flags. Both SQL and Memory thread stores filter before limit/offset and retain
owner isolation. PATCH validates archive flags as booleans; pin/archive-only
boolean metadata writes use `touch=False` to preserve activity ordering. Archive
never changes runtime status, checkpoints, files, schedules, or read permissions.

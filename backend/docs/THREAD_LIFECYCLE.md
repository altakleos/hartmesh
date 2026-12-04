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

A branch reserves the child thread and creates its ownership record before
writing its replay base and head. The gateway checks the child reservation
before each write, including each step of rollback. If a peer takes over,
the old request drains the write already in progress and returns HTTP 409
when it detects the loss. If a checkpoint write fails while the gateway still
holds the reservation, it removes the child checkpoints before removing the
ownership row. If cleanup stops early, the owner can delete the incomplete
branch through the regular thread deletion endpoint.

### Chat archive

`POST /api/threads/search` accepts an optional strict boolean `archived`: omitted
or null preserves the unfiltered API, true selects only JSON boolean
`metadata.deerflow_archived=true`, and false includes missing/null/non-true legacy
flags. Both SQL and Memory thread stores filter before limit/offset and retain
owner isolation. PATCH validates archive flags as booleans; pin/archive-only
boolean metadata writes use `touch=False` to preserve activity ordering. Archive
never changes runtime status, checkpoints, files, schedules, or read permissions.

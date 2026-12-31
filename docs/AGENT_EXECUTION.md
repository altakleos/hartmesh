# Synths

A synth has one owner, or none
while nobody has taken it over, and is private to its owner or shared with people.
Everyone it is shared with has the same access: they chat with it, see its work, use
its files and delegate to it. Only the owner changes, shares, pauses or deletes it. API identifiers
such as `home`, `home_id`, `/home/` and `/mnt/spaces/home` retain their names; in this
document they refer to the agent’s Space and files.

A definition is reusable configuration. A persistent instance has a separate
non-login identity, an owner, an adopted
definition revision and a Storage Space. Two instances using one
definition retain different principals and Spaces.

Management requires `agents_api.enabled: true`, a durable database, and enabled
Storage Spaces with qualified provider inventory. Existing default/custom chats
retain their behavior. Creation needs no conversation or running sandbox.

When a message supplies a valid time zone, the agent's model receives the person's
current local date, weekday and UTC offset without storing that context in the conversation.

## Management API

Managed-storage availability is separate from agent identity. `/api/features`
reports `agent_instances.execution` as `ready` or `unavailable` with a bounded
reason; `/health` maps this to state words `ready`, `none`, `held` or `unavailable`
(and `off` with storage disabled). Current reasons include `storage-unavailable`,
`agents-none`, `space-unverified`, `space-not-assigned`, `operator-hold` and
`host-replaced`. Synth allowances expose `allowed` and `in_use` counts. An execution admission refusal carries
HTTP 409 with a public `detail`, `reason: execution-unavailable` and a separate
`execution_reason`. Feature file routes instead use a structured `detail` with
`code`, `reason` and a public message. The Compose renderer defaults to ten synths overall and up to five owned by a person. Either allowance can be zero while personal and company storage stay enabled.

Startup logs report storage and agent execution readiness separately. A prepared
storage pool can coexist with `agents: unavailable (storage-unavailable)` while
resident initialization is incomplete. Failed initialization reports bounded
error types and source locations plus qualification state; exception values,
tenant contents and source text are omitted.
Resident graph qualification excludes only Docker's observational `ExecIDs` and
`State.Health` fields from snapshot equality. Identity, process state, restart
count, complete configuration, mounts and network facts still have to match;
the paired graph is checked against the fresh primary inspection. A mismatch
logs only known top-level field names, with unknown names shown as `other`.
Mount list order is normalized using each complete record; all record fields
and duplicate multiplicity remain part of the comparison.
Workspace liveness accepts absence only with return code 1, empty or `[]` output
and an exact known error naming the original container ID, including Docker 29's
lowercase form. Confirmed loss enters original-resource containment; an outage
or ambiguous reply retains the charge and prevents replacement.
Routine reconciliation keeps the last confirmed readiness while healthy checks
are in flight. Initial qualification remains unavailable; pending findings,
failures, cancellation, accounting invalidation and shutdown clear readiness.
Refresh publication checks its captured revision and exact runtime bindings,
so a stale success cannot restore readiness or reopen provider admission.
Refusal logs distinguish unavailable storage, a missing runtime, pending
bootstrap and an unqualified workspace. Invalidation logs name fixed reasons,
and run-inventory logs count mismatches using fixed field labels. Attachment
diagnostics use booleans for captured state and preparation; none records
tenant identifiers, metadata keys or values, or file contents.
Reconciliation rechecks a captured attachment's actor, host, mount scope, identity
and phase under the Space lock before acting on it. An exactly fenced snapshot
permits one whole-pass rescan only after its retained charge, association,
preparation and uncertain-containment state are cleared. The new pass must
qualify the replacement through the normal resume path under the original
deadline. A filtered scan, a second change or uncertain identity remains pending;
inspection failures retain captured charges. A failed scan before claims are
processed closes accounting for restoration. Observation performs no cleanup.
When another process records a workspace's closing during a pass, the pass finishes
that containment under the Home lock with its own absence proof. A closing it cannot
prove, or one whose synth still has a run, stays pending and holds every synth.

Saving, pausing or deleting a synth closes its workspace in the Gateway itself.
`SpaceAttachments.closing` lists each such closing while it runs. A pass skips a
listed workspace: its place stays counted, and the pass grants no readiness
unless the container was proved gone before it publishes. When the closing ends,
the next pass follows at once; if it ended without proof, every synth is held
from that moment.
The existing maintenance loop also wakes after expired-run recovery. A consumed
failed initializer starts one fresh owned pass in that invocation; an unfinished
initializer remains owned. Successful completion wakes that same loop to consume
the result after its maintenance owner drains; failed tasks retain the normal
retry interval. Stop and wake waiters drain with the same loop. This
changes scheduling only: peer lease takeover and current native proof still
precede recovery. When startup qualification finishes later, actual execution
readiness reports its confirmed containment counts once.

Creation, conversations, replies, activations and lifecycle changes check current
execution readiness. Creation refuses `synth-limit` when the company has as many
synths as `HARTMESH_SYNTHS` allows (`{allowed, in_use, mine, administrator}`,
`allowed` being the key's value also above it), `synth-owner-limit` when the
creator owns `HARTMESH_SYNTHS_PER_USER` (`{per_user, mine, user_id}`, administrators
included), and `synth-none-free` when no prepared slot is free (`{allowed, in_use}`).
Every synth that is not deleted counts, unfinished, paused and ownerless ones
included; an ownerless synth counts toward nobody. Every synth takes a `synth`
slot. The list returns the counts as `synths` (`{allowed, in_use, per_user, mine}`)
and `loaded_at`, the server's time before the list was read, which
`POST /notices/seen` takes back. Exact creation retries preserve admitted identities.


`POST /api/agent-instances` requires provider permissions `agents:read` and
`agents:write`. Anybody may call it. Send a UUID-hex `creation_id`, a display
`name`, `sharing` (`private` or `shared`, required, never changed afterwards), a
`brief` (its instructions) of at most 65536 characters and optional `settings` (the fields of
`AgentConfig` an owner chooses). The requester becomes the owner. The same
`creation_id` with the same name, `sharing` and `brief` answers as the first
request; with another one it gets 409. It may also carry a `job` (`id` and `digest` from
the list; `job-changed` when the job is another one now) or the `needs` of a
description in one's own words, or, for a shared synth alone, `copy_of`, the private synth
whose instructions it takes over.

The host stores the instructions exactly as sent and every setting not sent at its
default, under the configuration name `synth-<creation id>`, as a SHA-256
revision. Nothing reads or writes a person's custom agents. Requests
cannot provide an owner, principal, revision, filesystem path or configuration snapshot.
The revision does not freeze remote models or future host behavior. Execution
must still honor current model/tool/resource/provider policy.

The server generates the instance ID and `agent:<id>` principal. Its stable
Space is provisioned through Storage Spaces in company custody. The resident receives
explicit READ/WRITE/EXPORT, without ADMIN, and holds the only grant on it: people
reach the files through their access to the agent. Company custody confers no ambient
audience or creator-private credentials.

`GET /api/agent-instances` filters by current access in SQL before pagination;
`filter=mine` and `filter=shared` narrow it to the agents the person owns or has
access to without owning.
`GET /api/agent-instances/{id}` and `/definition` answer anyone with access. To
anyone else the agent is unknown: the answer is the 404 of an identifier that does
not exist. `PATCH /api/agent-instances/{id}`
renames with the current `generation`, for the owner with provider `agents:write`.
Rename retains principal, owner, revision and Space identity. Provider route
ceilings supplement mandatory grants. PAT instance/storage scopes are unsupported.

## Interrupted creation

Creation records a durable `provisioning` intent, atomically binds one qualified
Space, and installs the resident's grant through the existing storage membership API. It
publishes `active` only after confirming those facts. Pending principals are
unavailable to ordinary storage callers; only the exact trusted provisioning
scope can validate a pending grant target.

Retry the exact request with the same `creation_id` after interruption. The
original identity, Space and revision survive even if the source definition was
changed or removed. A different request returns 409. Lack of capacity leaves an
inspectable pending intent; it never substitutes an ordinary folder. Ready
retries do not recreate Spaces, restore revoked grants or reactivate suspended
identities. Cancellation drains owned persistent work before returning.

An agent whose owner's account is turned off or released does not run. One without
an owner does, for the people it is shared with. The agent’s Files tab reads its
Space through the agent's own file routes.

## Conversations and execution

`POST /api/agent-instances/{id}/conversations` requires `agents:read`,
`threads:write`, and current access. Send only a UUID-hex `creation_id`; the server
mints the conversation ID. Exact retries return that chat, and deleted-chat
retries cannot recreate it or adopt old checkpoint data. Each conversation
keeps its human requester for attribution; a separate durable binding selects
the instance and adopted definition.

A conversation is read by the people in it who still have access to the agent, and
an assignment's conversation by everyone with access; the owner reads no other
conversation. The same people may rename or delete it under the relevant provider
ceiling. A person can stop their own run; stopping another requester or replacing
active work is the owner's. Current access controls lists before pagination, history, streams, exports and
run evidence. Revocation stops subsequent SSE frames. JSON metadata cannot bind
an ordinary chat or change an instance identity.

Instance execution currently requires the qualified Linux Docker AIO storage
adapter. Admission probes a fresh nonce through the daemon instead of requiring
the Gateway and Docker to share a mount namespace: a Gateway container may
qualify through its mounted local socket. Workspaces use the provider's restricted
network controller and exact read-only configured mounts; other transports refuse execution. The existing lead graph,
run worker, journals and checkpoint accessors remain in use. The environment
mounts instance Space at `/mnt/spaces/home` and the freshly qualified Company
`shared/` directory read-only at `/mnt/user-data/shared`. The environment holds
no `/mnt/user-data/workspace`, `uploads` or `outputs` link. A run's own folder
is its conversation's, `/mnt/spaces/home/conversations/<thread>` with `uploads/`
and `outputs/` (an assignment's attempt: `/mnt/spaces/home/assignments/<work>`),
beside the library at `/mnt/spaces/home/library`, which it writes only through
`save_to_library`; it presents and stores real paths of these two places only.
The host translates a
leading one of these names to the run's own folders on every call, in command
text and in the paths of the file tools, `view_image`, `present_files` and the
`present` argument; it does the same for an oversized result it saves and for the
checks of a helper's result files. The folders come from the run's execution,
never from saved thread state, and every command first changes to the run's
folder and does not run when that fails. Nothing is translated inside a file, and
output is not translated back: a script with a fixed `/mnt/user-data` path fails
with "No such file or directory", so a script names `/mnt/spaces/home` paths or
relative ones. SDK requests address the exact
registered container through Docker control, without a reusable container-IP
endpoint. Neither the resident nor its relay publishes a host port. Shared binding
and directory revisions must still match before reuse. Company reclamation remains
unsupported; a configured Shared bind is not an ordinary attachment mount edge.
A new chat or completed run reuses the admitted attachment. Lease
expiry, SDK closure and chat deletion do not retire a physical writer or Space.

A synth sandbox takes one of `sandbox.replicas` slots. Up to
`sandbox.max_runs_per_synth_sandbox` runs share it (default 2).
Work attempts are globally limited to `max(1, replicas - 1)`, including launch
reservations. Admission reports `busy`, `run-limit`, `work-limit`,
`restarting` or `starting-elsewhere` when those boundaries refuse work.
The host contains orphaned workspaces at startup, after 1800 idle seconds,
after a failed start or an uncertain end, with recorded attribution. A running
sandbox with no run survives a Gateway restart if its settings still qualify
and its shell pool meets the current [capacity requirement](../backend/docs/CONFIGURATION.md#aio-shell-session-capacity).
Closing a workspace under a
run stops it by its next model call with `ResidentInterrupted` and the recorded
reason. A busy Space refuses a new message with `storage-busy` and `cause`;
starting or closing workspaces retain their charge until confirmed containment.
Graceful Gateway shutdown records `gateway_stopped` on interrupted runs. This
managed resident lifecycle assumes one Gateway worker.

Ordinary wiki, repository and database edits persist in Space without an artifact
manifest or automatic delivery requirement. Explicit output presentation uses
Space's `outputs/` and the existing Space download path. Checkpoint branches keep
the same instance and Space, instead of copying requester directories. Children
inherit that native filesystem authority; a smaller tool list does not narrow
it, and the child prompt states this scope.

The requester supplies attribution and current provider ceilings. My Files,
private memory and private or legacy skills stay outside the synth. Instance
definitions may reference currently enabled public skills. With
`agent_connections.enabled` on, the owner of a synth can switch an eligible company
HTTP/SSE connection on or off for it through `PUT` or `DELETE` on
`/api/agent-instances/{id}/connections/{selector}`; anyone else with access gets
`not-owner`, and a synth without an owner `ownerless`. Obtain the opaque selector
from the same instance’s `GET /connections` response. Anyone else with access sees
`name`, `service_name`, `picture`, and `glyph` for each company connection
switched on. The owner also sees its `host`.
`service_name` holds the catalogue display name, or `null` for a connection
added by address. Switching a connection
off preserves its grant; deleting and recreating the connection requires a fresh
grant. A switch stays on when the owner changes.

Every person with access can list their own connections through
`GET /api/agent-instances/{id}/my-connections`. A `PUT` or `DELETE` to
`/api/agent-instances/{id}/my-connections/{service_id}` changes one of their
switches. These controls work on an ownerless synth. A reply can use the
sender’s enabled connections. Shared synths apply each service’s shared tool
list when it has one. Helpers, assignments, packages and batch follow-ups have
no personal tools. Disconnecting, removing access to the synth or disabling an
account clears its affected switches.

Composer uploads use the direct agent file routes below.
Public package bytes are captured with bounded readers, copied and verified in
a content-addressed Space cache; they count against Space quotas. Run evidence
records the admitted package revision separately from the current host skill
catalog. The native cache remains writable data; its hash/path does not attest
that later execution bytes are immutable or grant additional authority.

Requester-directory editors, ZIP artifact archives, browser sessions, legacy
Shared publishing and scheduling return unsupported for bound chats. Use the
agent’s Files tab for file edits and downloads. Legacy chat features
keep their existing behavior. Turning managed storage off makes persisted
bindings unavailable instead of restoring creator-owner access.

## Direct agent file writes

The following APIs write through the host's existing Space filesystem. They
require qualified execution, but do not start, stop or wait for a workspace;
ordinary filesystem concurrency applies while the agent is running.

| Endpoint | Current authority | Body and result |
| --- | --- | --- |
| `POST /api/agent-instances/{id}/conversations/{thread}/files?operation_id=…` | This conversation, plus `threads:write` and `agents:read` ceilings | Multipart field `file`; returns 201 with `path`, `size`, `sha256`, `deduplicated` and `sandbox_path`. |
| `PUT /api/agent-instances/{id}/home/content?path=…&operation_id=…` | The owner, plus `agents:read/write` ceilings | Raw bytes; returns `path`, `size`, `sha256` and `deduplicated`. Add `expected_sha256` to edit the exact loaded revision. |
| `POST /api/agent-instances/{id}/home/files` | The owner, plus `agents:read/write` ceilings | JSON `operation_id`, `action` (`mkdir`, `rename`, `remove`), `path`, and `destination` only for rename; returns `complete` and `path`. |

Use a fresh 32-character lowercase UUID-hex operation ID per request. Exact
retries return the recorded result only after checking current access; changing
the request under that ID refuses. Uploads are limited to 64 MiB per file and
stream through bounded temporary spools. File contents never enter an SQL row.
The agent is the file-operation actor; `on_behalf_of` records the human requester.
Current human and conversation authority is rechecked under the mutation lock.

Conversation uploads land in Space's `uploads/`, creating it before the first run
when necessary. The returned sandbox path begins `/mnt/user-data/uploads/`.
An existing file with identical size and SHA-256 is reused; different content
uses the next free name, from `name (2).ext` through `name (99).ext`. Occupied
names are never overwritten. Names that cannot fit a suffix return a collision.
Edits require a matching SHA-256. Mutations refuse symlinked parents, protected
`.agent-skill-packages` paths, and inactive agents. Removal never recursively
deletes a directory. Before a write, quota checks require the body plus 1 MiB of
available bytes and at least two free inodes.

Failures use the existing refusal envelope, including `file-too-large` (413),
`files-full` (507), `file-changed`, `name-collision`, `reserved-path`,
`directory-not-empty` and `agent-not-active` (409), `invalid-name` (400),
`not-found` (404), and `file-write-failed` (503). Pending lifecycle or file work
uses `storage-busy` with its cause. Permission failures retain their access-denied
response. Cancellation drains all owned file workers before closing descriptors.
Upload context reads only confined, current regular-file metadata; it never
opens file content, follows upload links or reads requester directories.

These APIs add no database migration, native evidence format or configuration
version. The Files tab and conversation composer use these routes; the next
message carries saved references in `additional_kwargs.files`, using the returned
`sandbox_path`, filename and size. Anyone with access may browse, open and download
files; only the owner changes them in the Files tab.

## Delivery stages and schema

Identity, creation, revisions, homes, rename, durable conversations, runtime,
instance memory and lifecycle/product controls are implemented. No separate
file manager, storage ACL engine or background scheduler is introduced.

Migration `0034_agent_instances` adds `agent_definition_revisions`,
`agent_instances`, and `agent_instance_grants` after release 43's `0033` head.
Existing application tables and configuration format are unchanged. Fresh
bootstrap and normal upgrades register the new tables. Downgrade refuses to
erase used identity/grant/revision facts; published ancestry stays immutable.

Migration `0035_agent_conversations` adds one binding table with the instance
reference, original requester and retry identity. It retains deleted-chat
tombstones and has no user/thread deletion cascade. Existing application tables
and configuration format are unchanged. Downgrade refuses to erase used bindings.

Migration `0041_storage_host_replacements` follows `0040_work_execution`. It
adds the host-replacement table, nullable user seat-release marker, four storage
attachment fence-attribution columns and three Work-attempt containment/workspace
columns, and permits `host` as a Work-event actor. It ships with configuration
version 54. Normal bootstrap upgrades
SQLite/PostgreSQL; rollback to release 45 restores the pre-upgrade snapshot.

The Gateway now writes those existing host-attribution and Work-workspace fields
through coordinated restoration, exact preparation transfer and settlement.
Capacity publication requires a complete native census and drained producers;
workspace qualification remains a separate, retried execution condition. Work
launches retain exact reservations through commit and worker attachment, including
caller cancellation. The operator's `agents-hold` file refuses new agent execution
and closes current local workspaces through maintenance, without taking over a
live foreign lease.

This integration adds no database migration or configuration-version change.
Private native evidence adds explicit schema-3 zero-slot create and schema-4
zero-slot teardown records for managed chats without User storage. Existing
schema-1 creates and schema-2 teardowns keep their validation rules. Compose
agent counts now apply when explicitly set. Strict recovery uses retained original
container, network and backing identities, even when an attachment row is absent
or fenced. Live leases and unfinished create operations remain protected. An
unexplained primary, or a secondary attributed to a primary or a retained record,
keeps admission closed until its identity is resolved. A relay or network with
neither must pass `require_no_writer`. The census before a Gateway first admits
anyone then removes it, unless a pending record or a workspace claim still names
it. That removal reads no lease, so it rests on one Gateway per Docker daemon.

## Instance memory

Default DeerMem instances keep their facts in the application database under
stable instance identity, one row for each fact (`memory_items`), and no summary.
A change writes the rows of the facts that differ and the memory's own. They
start empty, including company instances. Personal chats and custom agents
also use database rows by default. General wiki and knowledge files still
belong to Space and keep their ordinary Storage Spaces behavior. SQL platform
memory checks Space audience/lifecycle through READ admission; it does not claim
an exclusive filesystem-edit window over a live native attachment.

Current access admits memory for execution, without a Space grant. Losing access
stops further model/tool dispatch. Definition `memory_enabled: false` and global memory
disabling prevent execution reads and capture. Manual reading and editing is the
owner's, under provider memory/agent ceilings.
Facts in the shared memory can inform replies to anyone with access.

In middleware mode a synth can separately use a person's facts with that
synth in a conversation known to have always been theirs alone. This excludes
assignments and histories involving another person. The check runs again
for lookups. The shared memory page does not expose these personal facts.
See [private use and sharing](guide/memory.md#what-a-synth-can-use).

Memory execution also requires compatible conversation and writable Space readers.
References and branches check destination readers against source readers.

Facts use DeerMem's existing extraction, safety filters and lexical/relevance
ranking. When a fact was last used stands in its row, and decides what goes when the
memory is full. A run that is given a fact which fits its message, or is of a guaranteed
category, counts as a use once a day; a search that finds it counts too. A use is noted behind the reader, who does not wait; a note can be
lost. Each run first compares the copy of the memory in its conversation with the facts
and makes it anew once one of them has changed or gone. The ids of
facts dropped at the limit stay with the memory's row. Instance data/retrieval uses no private file/index fallback. Normal
host singleton initialization for legacy memory remains unchanged. Instance search currently uses
bounded lexical ranking. Named services such as mem0 can provide instance
memory too. Unsupported adapters disable execution memory and return 501
for management operations.

`GET /api/agent-instances/{id}/memory` and `/memory/export` return the admitted
document. `/memory/facts` supports POST and PATCH/DELETE by fact ID. DELETE
`/memory` clears the facts, and no conversation brings back what was
said until then. POST `/memory/import`
accepts an explicit `document` replacement; if it changes the memory, what was
said before it is not learned afterwards. Only the owner calls these routes:
a person with access who is not the owner gets `not-owner`, a synth without an
owner answers `ownerless`, and anyone else gets `unavailable`. Read needs
`agents:read` and `memory:read`; mutation needs `agents:write`, `memory:read`
and `memory:write` in addition. A fact's `source` in an answer or an export is
`conversation`, `assignment` or `manual`, never a thread id. Imports normalize
and cap facts and bring no summaries and no thread ids. Every run of the synth
uses the one memory, whoever sends, without any summary; the step that writes it
is given the synth's instructions and labels each turn with its sender's name.

The upgrade to `0105_synth_memories_in_rows` moves the facts of every synth into
rows and removes the summaries for good. A document or a fact that cannot be read
is left out; the log names the synth and no text. Stop every older Gateway first:
one that still runs can no longer read or store a synth's memory, and leaves its
facts in the database when it deletes the synth or its owner's account. A downgrade
is refused while any synth has a fact.

Clear/import advance a SQL epoch in the same commit. Queued jobs retain their
original epoch across reload/CAS retries; generation, current grants, Space and
conversation incarnation are rechecked before commit. Extraction holds no SQL
locks during model calls. Shutdown drains the bounded queues while the original
host loop is live and retires scopes that exceed its shared flush budget.
An import is limited to 4 MiB, a fact's text to 64 KiB and its other details to
another 64 KiB; an export can be larger than an import may be.

Migration `0036_agent_instance_memory` adds `agent_instance_memory` for the
instance document/epoch and `agent_protected_contexts` for durable Inspect-required
conversation provenance after `0035`. No user-deletion cascade applies. Downgrade
refuses used memory or provenance; configuration format is unchanged.
`0059_synths` drops `agent_protected_contexts`.

## Lifecycle and product controls

**Synths** (`/workspace/synths`) lists the synths a person owns or uses. Each
synth has Conversations, Files, Assignments and Settings. Everyone with access can
change their personal connection switches in Settings. The owner also manages
the instructions, sharing, company connections, memory and Telegram policy.

The existing chat page uses the canonical thread row’s `agent_instance` binding. A failed or unknown binding keeps legacy actions and file
requests unavailable. Bound conversations do not prewarm a sandbox or expose
legacy browser, archive, sidecar or scheduling actions. Attachments use the agent
file routes. Files open only after current access is verified. Generic Spaces
browsing and authorized copies retain current source/destination access checks;
execution mounts no ambient requester or Project directory.

`GET /api/v1/auth/users` supplies named human pickers. Instance detail includes
`activity`, `home` and `execution`; the list adds `unfinished` with
`include_provisioning=true`. `DELETE /api/agent-instances/{id}` abandons an
unfinished creation and requires its captured `creation_id`. The conversations
list is `GET /api/agent-instances/{id}/conversations`. `GET /api/agent-instances/roles`
reads role starting points from the live tenant `roles.json`, the product pack or
`ui.roles`, as `roles` in English and as `jobs` in both languages with a `digest`; changing
one never changes instructions a synth already has.

`POST /api/agent-instances/{id}/lifecycle` accepts captured `generation`, UUID-hex
`operation_id`, and `action`: `suspend`, `delete`, `restore` or `adopt`.
`adopt` takes `brief` (text) and `settings`, and no other action does. The host builds
the configuration: it keeps the configuration name the agent has, a setting that is
not sent keeps its value, and no custom agent is read or written. `GET /{id}/definition`
returns `revision`, `brief` and `settings`. Only the fields of
`agent_instances/brief.py` are settings; any other is a 422.
The Files tab, artifacts, presented files, memory and these actions act on the files
as the host under the person's current access, checked again inside each storage
transaction. Access gives READ/EXPORT; the owner also has WRITE/ADMIN. Generic Space
routes answer as if an agent's Space did not exist.

The actions are the owner's, alongside provider `agents:read`/`agents:write` ceilings.
A person with access who is not the owner gets 403 `not-owner`; while there is no owner
the answer is 409 `ownerless`. Both come after the 404 of an agent the person may not
see. Another operation in progress is 409 `lifecycle-pending` with its `operation_id`.

`POST /api/agent-instances/{id}/owner` with `operation_id` and `owner_id` hands a shared
agent to another person at once. The giver stays one of the people it is shared with.
The receiver's account must be on and have room under the per-person limit
(`synth-owner-limit`). It moves no generation and stops no work, and the same request
sent again by the giver answers the first result. Refused: `synth-private`,
`person-unavailable`, `is-owner`.

### Sharing

`GET /api/agent-instances/{id}/sharing` lists, to everyone with access, the owner and the
people. The owner adds and removes one person with `PUT` and `DELETE
/{id}/sharing/{user_id}`, or several on up to 100 agents with `POST
/api/agent-instances/sharing` (`instance_ids`, `add`, `remove`), which answers each agent
in request order; a refusal on one undoes nothing on another. Only a shared agent has
people; on a private one its owner gets `synth-private`. A change is one transaction that
moves no generation, writes no Space grant and restarts nothing. After it commits, the
removed person's replies, large jobs and assignment attempts on that agent are cancelled;
a run that escapes is refused at its next model or tool call. Their conversations come
back if they are added again. The view's `shared_count` counts the people; `sharing`
alone tells a private agent from a shared one.

Optional `only_if_idle: true` checks the owning registry's actual run IDs inside
withdrawal before changing state. Busy requests return HTTP409 `work-in-flight`
with `run_ids`. The flag is not stored, so the same operation may be retried
without it. File activity and capacity reservations are not this run snapshot.

Suspension preserves principal, Space bytes, the people it is shared with
and independently owned Projects. Qualified Storage Spaces retirement records the
exact attachment scope and inactive agent generation atomically before physical
effects. HTTP202 means containment remains pending, never that the writer stopped.
GET `/lifecycle` supplies current operation status and captured retry requests.
Retries reuse the same identity/scope; completed retries cannot stop replacement
writers. Renaming cannot strand a pending intent. Owned mutations drain cancellation.

Delete commits the agent and Space tombstones together, advancing the Space
generation and recording `retained_backups: false` with cause `agent-deleted`.
The route then makes one guarded host release attempt. HTTP200 includes
`space_released`, false for incomplete or unverified cleanup; HTTP202 and abandoned
operations omit it. Maintenance retries bindings that remain. Uncertain release
proof is retained until physical reclamation can be confirmed.

Deleted agents cannot be restored. Restore requires a retained active, qualified Space, current resident read/write
grants and a valid adopted definition, and only the owner asks for it. Conflicting or
unresolved native views prevent restoration. It restores no access that ended and
does not reconstruct deleted Space backing. Use qualified Space recovery separately
when storage itself needs recovery. Generations reject older runs and memory jobs.
The current owner may resolve the exact committed pending
request another person made; original actor remains recorded and `resolved_by`
identifies the resolver. A pending adoption keeps the revision it recorded, whoever
resumes it.
`POST /api/agent-instances/{id}/lifecycle/abandon` takes the pending operation ID
and current instance generation. The owner may abandon obsolete
intents only after their exact captured attachment scope is fenced. It records
`phase=abandoned` and the resolver, retains the request/actor and suspended status,
and performs no provider effects. Use restore afterward.
Abandoned retries are terminal and cannot replay old grants or stop replacements.

No route copies a synth. A new synth's Space and memory start empty.

Migration `0037_agent_lifecycle` adds `agent_lifecycle_operations` after0036, with
exact request/Space/attachment identity, original actor, prior status, generation,
phase and resolver. Existing tables/configuration format are unchanged. Downgrade
refuses used intents. Historical migrations/ancestry fixtures remain immutable.

## Network decisions

`direct_fetch` records the requester’s admitted web-fetch capability. Sandbox
egress uses the standing provider allowlist. A network card is available only
in an interactive conversation of the current owner, never during a
Work attempt or for anyone else. It offers Keep blocked or a temporary
allowance, which applies to that agent’s workspace across conversations and
assignments. Current authority is checked again on the response.

Every network request artifact carries `human_input.details` with `host`, `port`
and `ttl_seconds`, including ordinary chats. Agent tool messages record denied
connections in `sandbox_network_denied: {host, port}`. UI cards render from the
request on any tool message. Work runs in autonomous mode and asks its owner
through `report_work`/`request_input` instead of a conversational card.

## Operator tool

Run `python -m app.gateway.agent_instances` through the privilege-dropping `ai`
function in the [Compose runbook](../deploy/compose/README.md#commands). Its
verbs include `list`, `status`, `close-workspace`, `verify`, `export`,
`assign-owner`, `delete`, `adopt-host` and `settle`. Each invocation emits one JSON document;
exit 0 means complete, 1 refusal/failure, and 2 incomplete or unconfirmed effects.

`assign-owner` gives a synth without an owner an owner, without checking the
per-person limit. `delete`
removes only a synth without an owner, or a private one whose owner's account is
turned off. It holds that owner's key before the Home's row and rechecks this
before committing
both tombstones. It does not free the slot: the running Gateway’s host release
removes files/backups and returns it to the matching kind. `settle` reconciles
one interrupted file operation/publication; `--discard` records a host decision
without replaying filesystem effects. See the runbook for exact flags, eligibility,
uncertain outcomes and host replacement requirements.

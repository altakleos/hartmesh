# Storage Spaces

Queued web attachment bytes live in the admitted Space's private control directory.
The Gateway indexes each capture by its source run and backing incarnation.
Startup and periodic cleanup check that run. A cancelled or published receipt
releases the private bytes immediately, while an unowned capture has a grace period. A synth upload reserves its chosen
name in the Home operation row before publication so settlement checks the exact
file even after a same-name collision. A multi-file retry reuses each completed
file write. Recheck the full list of digests, names and inode revisions under the
destination's writer fence before committing the delivery receipt. Cleanup
removes private captures and preserves the files already saved. Managed upload
deletion takes the conversation gate. Legacy uploads and project attachments share
the directory lock through settlement. Imports, receipts and deletion take it
exclusively on hosts that support queued files.

`ChatStorageHost` accepts an optional private `ProviderAdmission` capability.
It contains only lifecycle state and exact provider identity, with no resident,
storage or business policy. Constructor capture is separate from exact singleton
binding. The host alone publishes readiness after complete restoration, under
the provider metadata lock together with its accounting callbacks. Close/seal
and wake waiters under that lock before draining workers; preserve cleanup and
qualification while closed. Absent capability preserves existing behavior;
managed Gateway startup binds the exact capability and coordinates restoration.

Private `native_create_evidence.py` owns durable managed-create evidence.
The operator atomically publishes `.native-creates` as 1000:1000/0700 outside
`.probe` and reclaimable roots; never repair a published conflict or erase stages.
Retain exact pool/directory/stage FDs and validate the named published record after
fsync. Strict bounded 0600 single-link versioned records correlate immutable
attempt/daemon/name/owner/thread/slots, never permission. The mixed scanner validates
v1 creates and private v2 `native_teardown_evidence.py` records under one bound.
Explicit v3 `mountless-create` and v4 `mountless-teardown` variants require zero
Space slots; they journal managed NoUser submissions without a fabricated slot.
Older nonempty-slot formats retain their exact rules; unknown formats refuse.
Private v5 `native_resident_evidence.py` retains actorless prepared/retiring graphs,
complete original roots, configured RO mounts and network identities. Shared
networks are observed, never owned or removed. Creation ACK pruning excludes them.
`resident_revision` and a separate typed index fence accounting restoration;
exact SQL correlation alone deduplicates a resident capacity charge.
Create-only ACK pruning never removes teardown. Exact primary correlation is unique;
publication retries reprove durability, and failed terminal fsync retains the record
and FD in memory. Ordinary mutations require the same daemon; never infer a target from slot order.
Pending survives restart; unknown/malformed/staging evidence fails closed and is
never evicted. `ready`/`creation_ready` and `teardown_revision` are memory-only;
IO methods belong off-loop. Teardown publication/completion closes the bridge's
revision gate until all typed indexes match the complete mixed snapshot. Restore
never drops retained accounting to manufacture readiness.
The already-installed canonical cleanup path can restore accounting while its
owner closes, retaining current owner/daemon proof and closed creation readiness.
This permission grants no resource effect or new runtime installation.

Gateway census includes immutable resident primaries and actual paired resources.
Unknown graphs close admission; census removes only a proved leftover.
`DockerStorageAdapter._cleanup_resident` remains best effort and its normal return
never certifies graph absence. Private `resident_recovery.py` grants explicit
host recovery only from an original v5 graph and a trusted borrowed-session
eligibility callback. Hold Home, provider batch and sorted original/RO parents;
commit eligibility before fresh absence and terminal fsync in a second validation-only
parent transaction. Pending create/handoff identity or writable-slot conflicts
refuse effects and completion. Recovery alone bridges each effect and terminal
completion back to owning-loop eligibility using the suspended parent's borrowed
session. The callback owns its deadline and drains fully, without another checkout
or a worker Future timeout. Normal fenced retries remain observation-only.
Private `resident_restoration.py` provides a distinct Gateway absence-only scope
for acknowledged host replacements and stable roots on a changed device. It
retains original v5 identities, independently checks original Shared revisions,
and pins current devices/projections for the operation. Recheck the exact mapping,
borrowed live-run snapshot, pending creates and original ID/name absence under
Home, provider batch and sorted parents. Never grant foreign resource effects or
install this scope globally. A private exact completion permit seals only after
terminal journal fsync and absence; consume it for memory accounting even if the
deadline expires or the owner starts closing. Drain workers before expiring the
batch, and clear the exact registry claim after confirmed index completion.
Generic release uses the existing
host-release proof and a native slot reservation before SQL locks; foreign native
holders keep their backing and evidence. Released User policy stays in Gateway.
PoolRuntimeOwner retains the exact published namespace even through failed first
load and constructs the helper against that inode. Qualification installs the
AIO bridge and restored memory accounting before reconciliation/publication.
The bridge records before every managed native submission and inspects exact actual
daemon/ID/name/labels/slots before ACK. It retains verified identity before ACK or
worker return, quarantines unknown returned results and counts identity-less pending.
Partial publication restores accounting or disables admission. Keep this exact
helper through retry/drain; close after workers, provider and SQL disposal.
Do not activate reclamation using an empty inventory alone.

Private `runtime_owner.py` qualifies one participating native runtime per managed
pool before baseline provider lookup/construction. The operator creates its
stable empty 1000:1000/0600 file outside `.probe`; the Gateway never repairs or
replaces it. Retain the exact provider/host binding and inode through qualification
retry. Lifecycle-owned Docker runners inherit a duplicate FD; close only, never
`LOCK_UN`. Mark closing before producers/drains, then close after all workers,
provider shutdown and SQL disposal. `accepts`/publication checks are memory-only
under metadata locks; fresh physical proof runs off-loop before native effects.
Constructor reconciliation stays inert until binding. Unknown post-create
outcomes retain exact container identity in quarantine; never free capacity from
lost proof. A newly prepared NoUser chat may run mountless without qualification,
using provider-specific names and only its own fresh mountless client incarnation;
it cannot adopt, replace or remove foreign/native/unknown containers. This lock
does not qualify container absence or replace strict inventory/holder fencing.
Gateway transient ownership failures retry; generic unsupported hosts do not.

Ordinary chat routing uses private `chat_paths.py`, `chat_bridge.py` and
`chat_snapshots.py` adapters. `ChatStoragePaths` carries trusted role/root facts
and exact mount projections, never a cached grant. The Gateway owns async
qualification, closes SQL before filesystem verification and rechecks current
identity/roles/grants/bindings afterwards. No qualified User means no data/ACP
mount or legacy data-directory fallback. Company unavailability omits Shared
alone. Policy views and acquisition locks are operational state outside Spaces.
Host effects refresh admission and use pinned confined descriptors; ordinary
chat containers need no attachment row or per-chat probe. Do not infer permission
from a path projection, container name or cached client. Unsupported storage
credentials remain denied by the facade even when their active human identity
can run a text chat.

Fixed image mounts share `FIXED_VOLUME_MOUNT_OPTIONS`, including `nodiscard`.
Operator-only `loop_reservation` pins and rechecks image/root/UUID/loop geometry
before setting that loop's `discard_max_bytes=0`; this also blocks loop zeroout
from punching its backing file. Host writers inherit both descriptors and the
pool lock. Both creators, startup existing mounts and explicit repair install it.
Catalog admission freshly requires zero; unsupported controls fail closed.
Operators must exclude them from FITRIM; Compose fstab entries use
`X-fstrim.notrim`. Keep full physical-allocation and FIEMAP qualification intact:
only root's `prepare` and `verify --repair` refill a hole, never qualification or
the Gateway. Native CI proves actual trim of an unprotected disposable image,
retained allocation of an excluded one and restoring a trimmed one. Frequent
callers use `bound_volume_errors`: `refresh_bound_volumes` locks every Space row.

`provision.py` owns operator preparation and whole-plan byte/inode arithmetic.
The legacy script imports its unchanged entry point. Typed schema-2 inventories
carry user/synth/company kinds; schema-1 slots remain untyped. Every agent slot is
one `synth` slot, sized by `HARTMESH_SYNTH_STORAGE_GIB` and counted by `HARTMESH_SYNTHS`.
An inventory written before that may still carry `assistant` or `employee`: the
loader keeps the recorded kind, and every comparison goes through
`backings.canonical_kind` / `slot_serves`, so such a slot counts and binds as a
synth slot until `storage-init prepare` relabels it (one atomic republication,
before the fit check). Never compare `spec.kind` to an agent kind directly.
Preparation never runs in a request. The Compose CLI validates confined paths,
holds one pool lock and publishes each completed slot atomically. Retained plus
missing slots must stay within `MAX_SPACES`; lowering counts never erases slots.
Typed mounted parents are root:1000 0770; unmounted mount points remain 0750.
Gateway group access permits host root renewal; sandbox binds never include the
parent. `storage_init` retains qualified image/root descriptors through repairs.
Startup `mount-all` repairs only parent permissions after allocation, three-way
UUID and writable loop-mount proof; it never recreates data/control. Full layout
repair remains in preparation and explicit repair. This corrects the design's
mounted root:root 0755 prerequisite; ordinary older file views remain admissible.

Typed `provisioning` keeps inventory order, skips unavailable/nonempty slots and
creates `LAYOUT` only after binding uniqueness flushes. Drain layout workers
before releasing allocation SQL ownership; `assign` drains the entire role-link
transaction. Bound/unclaimed sets retain uncertainty. Same-UUID growth requires
unchanged data/control inodes and nondecreasing bounds, recorded under resource
parent locks from the startup-pinned inventory. Prove bound volumes before taking
the short SQL publication lock, so stalled startup verification never retains
SQLite's application writer. Startup ownership and availability
are documented in [the guide](../../../../../docs/STORAGE_SPACES.md).

Private per-slot identity claims fence every bound/unclaimed/verified cache
publication. Snapshot claims before awaited metadata or filesystem proof, compare
by object identity, and retain free tombstones to prevent ABA. Allocation owns
an allocating claim from binding flush through caller commit or rollback; readers
cannot clear or promote it. Refresh publishes only after confirmed SQL commit.
These caches never replace current resource, grant, root or marker admission.

`host_release.py` owns actorless reclamation of already-deleted native resources,
only with the latest delete event's exact JSON false retention flag and fenced
attachments. Domain eligibility/containment is supplied by trusted callers,
never imported. Lock-only `host_locked(..., _before_lock=...)` prerequisites borrow
the transaction after SQLite writer reservation and before sorted Space locks.
Fresh admission and final domain publication callbacks borrow that same session;
external provider reservations must outlive workers and commit. No extra checkout,
commit, provider work or allocation lock belongs in the prerequisite hook.
Trusted callers may set `retain_unverified=True` to refuse effect-free forgetting
before operation discard, binding deletion or domain publication. The generic
default remains unchanged. `before_publication()` runs outside SQL after the
filesystem-complete checkpoint, including retries, before final writer/parent
admission. A failed hook preserves checkpoint and binding. Domain eligibility and
native provider semantics stay in the caller.

Immutable intent and versioned progress use the existing operation table with
private nonhuman writer label `host:space-release`; never resolve it as a principal
or grant it authority. Keep the durable retry record.
Only dedicated release interprets these records; ordinary settlement excludes
them. `release_filesystem.py` pins qualified descriptors, refuses an unwritable
parent before intent, and keeps its named private journal tied to the owned inode.
Bootstrap holds the resource parent until filesystem ownership exists, can purge
full data/control after intent, and preserves the marker/existing workflow lock.
Exchanges keep public roots present; exact opened root FDs govern purge. Commit
filesystem completion while retaining the binding before removing the journal.
Final rollback resumes that checkpoint even after partial journal unlink. All
path effects precede binding/domain publication commit; postcommit caches use CAS.
Capacity's read-only prefix check excludes unresolved sibling journals. Domain
scheduling arrives after provider containment qualification.

`caller_release.py` shares that physical engine with fresh deleted-native/stored
ADMIN admission and its own caller/generation/operation receipt. Keep false replies
durable; never rewrite retention events. Recognizable damaged or competing release
ledgers block discard. Confirm commit before logs/cache changes. Completed claim
repair requires canonical ledger metadata, checkpoint proof, no new SQL owner and
the exact original cache token. Caller workflow ownership begins after its lock.

`binding_verified` projects facts after closing its SQL session; it grants no
admission. Assignable-slot snapshots exclude bound/unclaimed/unverified slots,
independently of account-seat occupancy. `user_spaces` gates `create` only;
the Gateway also refuses generic grant changes when it is false. User/Company
application links refuse destructive generic lifecycle/recovery POSTs, using
metadata-only current ADMIN/generation admission before the central refusal.
GET recovery and unowned generic lifecycle stay available. Host assignment
remains ungated. Availability uses one shared allowance formula.
Host-only provisioning admission runs before slot selection/layout, borrowing the
allocation transaction. It never bypasses custody or principal validation. The
Gateway serializes role assignment with seat release; business rules stay in app.

`incarnations.py` layers an immutable backing-handle expectation over physical
catalog facts. Bound consumers prove the private `.space-binding` marker through
pinned control descriptors before file/attachment use; raw refresh must retain
the expectation. The marker grants no authority. Allocation publishes it after
binding uniqueness flush and retains uncertainty on rollback. Startup-only
`incarnation_backfill.py` can add an absent marker to any existing verified binding
(including archived/deleted/mediated), under exact parent/binding/root ownership.
It preserves data/receipts, never overwrites conflict or adopts unbound roots.
Runtime admission/readiness never repairs absence. Gateway owns and drains the
one startup task after initial mount verification, separately from recurring
metadata verification.
Allocation owns SQLite's writer or a schema-scoped PostgreSQL transaction advisory
lock before current principal validation and slot selection, through caller commit
or rollback. Acquire allocation ownership before application admission locks;
never acquire it while retaining those locks in a release. Feature first-use links
recheck within that transaction before marker effects; existing links return only
after rollback and fresh grant admission. Losing requests leave unused slots empty.

`spaces/` owns generic resource identity and mandatory access, independent of
chats, agent definitions and feature installation. `storage/` remains the
separate content-addressed blob store. Product workflows do not belong here.

The registry is **host-only**. Bind its actor from authenticated host context
or a trusted nonhuman adapter; never deserialize an actor from a browser request
or impersonate an owner through `user_id`. `current_human_principal()` refuses
missing context, and `HostPrincipalResolver` rechecks active identities. Human
and nonhuman keys include their kind. A directory lookup validates existence;
it does not authenticate whoever supplied an ID.

Persisted facts live in `persistence/spaces/`: stable UUID resource/backing
handles, personal/company custody, mode, optional opaque controller binding,
generation, explicit grants and typed authority events. A company resource has
no creator/member foreign key and receives no ambient company-readable grant.
Personal custody may be provisioned only for the acting principal. Company
provisioning requires a trusted host capability, independent of admin labels.

READ, EXPORT, WRITE, OPERATE and ADMIN are explicit. Native WRITE requires READ
because a normal writable filesystem view can read existing bytes. Granting
new READ/EXPORT requires acknowledgement of existing data. ADMIN changes
resource facts; it does not grant native writes. Mediated resources require a
binding and never accept WRITE. A binding is opaque data, not evidence that a
controller is installed, compatible or authorized to mutate files.

`facade.py` binds the neutral extension API to current host actors. Its methods
take stable IDs/relative paths and never accept a caller-selected actor. Captured
handles cannot cross account context; every operation rechecks active identities
and current grants. Mediated primitives use OPERATE plus the installed controller
binding/settings in both intent and publication admissions. Provider capabilities
are explicit; absent storage/identity never returns an empty successful result.
Host credential admission is inherited by asynchronous work. PATs have no resource
scope: middleware denies facade actor projection and the Gateway omits their run
provider. Setting a typed actor cannot override a denied credential context.

Every metadata mutation reserves SQLite's writer before reading or locks the
Postgres parent row before grants. Revalidate actor/positive grant target inside
that boundary, validate persisted facts before using authority, compare the
expected generation, and commit the new generation with its event atomically.
Retired members remain revocable; retired administrators cannot satisfy the
last-active-administrator guard. No optional authorization setting bypasses
these checks. Unknown or malformed persisted facts fail closed.
Host-only grant admission callbacks add domain preconditions under the same
resource lock; they never bypass mandatory grants or reach browser/plugin input.
Consumers acquire their own SQL parent after the resource parent. A callback
rejection rolls back the grant, event and generation together.
A `HostActor` carries the host's own rule for one Space. Admission asks that rule,
in its transaction, where it would read the subject's grant; every other check and
the recorded subject stay. Only trusted host code may make one.

`SpaceFiles` binds a qualified empty inventory slot atomically to resource
creation. Slot/UUID uniqueness prevents duplicate allocation; used bindings
are never recycled. Root inodes persist across Gateway restarts. `admitted()`
locks all scoped parents in sorted order and rechecks authority before I/O.
File intents commit before filesystem work; uncertain file/feature-workflow
outcomes block WRITE/OPERATE/ADMIN, while other pending actions block all access.
Busy refusals carry workflow/lifecycle cause. Completed IDs bind exact actor,
generation and request. Drain the entire owned mutation before cancellation.
`put_unique` deduplicates after rechecking the named inode or takes a free numbered
name, including when the occupied file cannot be read. Direct workers record the
publishing syscall before flushing. Native writes record pre-effect refusals under
writer ownership even after a grant is revoked. Mediated writes retain the intent
for their controller if its admission lapses. Native mkdir pins its private stage
before publication. Recovery rechecks its inode generation and flushes the
same directory and parent. Older readers settle from the visible name. Mutation
parents reject symlinks. Trusted controller admission borrows
the mutation transaction before its intent and effect. Human-attributed requests
retain the canonical six fields; callers drain spool and metadata workers too.
`export_file` may borrow a trusted controller admission before and after its
bounded native read, under the admitted Space writer. Mandatory human READ/EXPORT
grants still apply; a rejected post-read check drops the result before return.
Only exact ADMIN may catch `_volume`'s `BackingUnavailable`, skipping that
resource's workflow probe and pending-operation gate. Principal/grant/generation
and attachment guards remain mandatory; combined file rights and workflow lock
contention still refuse. Recovery retains its own volume proof before filesystem
mutation; accepting state may quiesce before refusing. Publish growth bounds only
after `verify_bound` succeeds, so the narrow
metadata fallback cannot commit unverified inventory geometry.
Cross-space copy needs source READ/EXPORT, destination WRITE, and source ADMIN
plus explicit acknowledgement when destination readers broaden the audience.

Host edits and multiple native attachments share ordinary filesystem semantics.
Invalid attachment phases always refuse; pending/fence_pending refuse ADMIN only.
Lifecycle effects and accepted state explicitly require every attachment fenced
under the final parent lock, including adapter loss. The host-only
attachment service reserves durable intents, commits exact container identity
before activation, and fences by confirmed removal on one qualified Linux Docker
host. Missing/foreign identity, unknown containment and adapter loss stay pending;
leases never prove retirement. Local endpoint checks retain root socket/alias
identity; a UID-1000 nonce-file probe proves pool and bound-view path coherence.
Private probe directories serialize cleanup through pinned descriptors; only the
controlled first runtime qualification clears the pool. Qualified adapter reuse
retains host/owner/evidence checks without another pool probe. Per-plan
`readonly_roots.py` projections bind qualified slots, backing/root revisions and
confined directories; the Gateway supplies role policy. They are configured RO
roots, never ordinary mount edges or grants. Company remains unreclaimable.
Resident preparation and reuse check exact mounts/network; joint
views require audience admission. An owned record (same CID, daemon, incarnation,
roots) admitted under other RO mounts or network settings raises `ResidentSettingsChanged`.
The same refusal applies to a qualified primary with insufficient `MAX_SHELL_SESSIONS`.
Missing or ambiguous shell evidence blocks reuse without authorizing replacement.
If an original member is proved absent and all survivors qualify, activation raises
`ResidentGraphIncomplete`. Startup checks for that same condition before the full
census. The Gateway can close an idle original through host containment after
checking its Home, current owner and durable work. Unqualified endpoints or identities
keep the claim pending. Bounded incomplete-graph containment inherits its deadline and
refuses overlapping pending creates or handoffs before effects. No chat or task lifecycle owns it.

Native recovery quiesces all mounts, records backup identity before I/O and
validates archived trees before publication. Restore keeps root identity/current
grants and advances generation. Retain displaced bytes until SQL completion;
separately recorded cleanup failures consume quota. Archive is readable; delete
keeps tombstones/bindings/retention data. Owner-accepted uncertain state is failed,
not replayed or claimed complete. Mediated recovery requires its controller.

`filesystem.py` uses Linux openat2 BENEATH/NO_MAGICLINKS/NO_XDEV and owned
descriptors; ordinary dotfiles/internal relative links remain data. Private
same-filesystem staging is outside the view. Browser hashes require an admitted
edit window; this primitive grants no writer exclusion. `backings.py` verifies
operator-prepared fixed ext4 images/mounts and platform reserve, rejects directory
fallback and the ext4 casefold feature, and compares opened root incarnations.
Managed conversations retain the logical thread ID as the directory name. Native disk-limit qualification
is a separate no-skip CI tier; unsupported hosts never self-attest readiness.

Gateway actors come from authenticated request identity or an actually
attributed trusted internal owner. PAT storage scopes remain unsupported;
auth-disabled development uses its explicit adapter, never absent context.
Generic mediated writes fail. HTTP ranges/MIME use owned confined descriptors
opened under current admission. Release SQL before streaming the owned inode;
slow clients must not reserve SQLite's global application writer. Open only
once and drain reads before close. Active content downloads; reads never cache.

Tests: `tests/test_storage_spaces_*.py`, migrations `0030`–`0032` and the
separate mandatory native-volume Docker tier. Append new Alembic revisions;
never change shipped ancestry or erase used custody/grant/event tables.

Host cross-session workflows commit intents before domain effects and hold private
filesystem locks outside SQL while the feature repository commits. Every core
ADMIN/OPERATE admission probes those locks. Read workflows wait up to five seconds
for shared locks outside SQL, then revalidate grants, generations, backings and
controller admission; writing workflows use immediate exclusive locks.
Direct writes retain exclusive locks across intent/effect/commit; reuse only a
compatible owned writable scope. Never settle a live callback.
Drain cancellation, preserve unknown results, and distinguish confirmed pre-effect
rejections. Bounded exact-ID receipts live in private control, never data mounts.
Default first-party contributions/compatibility/context adapters are under
`features/` and Gateway `storage_features.py`; see the [feature contract](../../../../../docs/STORAGE_SPACES.md#default-first-party-features).
Migration `0033` persists their opaque unique relationships; no legacy adoption.
Bundled features use `hm.user-space/human:<id>` for My Files/Projects and
`hm.company-space/company` for Shared; never `ensure`. Missing roles return 503.
Namespaces stay in data; stages stay private.
`host_locked` sorts parents without principal/grant/operation admission. Actorless
company provisioning writes no human grant/event; ordinary creation still resolves
a typed principal. `host_grant` resolves a human, validates nonzero
mode-specific permissions, requires every attachment fenced and awaits its
callback under the same transaction, including no-op grants.
Host-written workflows require active native destinations and still reject
pending destination intents, despite admitting the human with READ/EXPORT.
Only the exact own reconciliation intent is exempt. The flag is host-only;
bundled Shared uses it without a mediated controller/public recover action.
`admit_in_session` borrows an active host writer without starting/committing or
closing SQL and retains the ordinary resource, generation and operation guards.
Host principal adapters explicitly support the borrowed session: human lookup
loads current account eligibility in it, and the instance directory checks its
current owner there. Never silently drop identity checks or perform another pool
checkout while the owning writer is held. Source-only User role verification
can require READ/EXPORT; ordinary chat projection keeps READ/WRITE.
`settle_publication(intent, session=...)` requires an owned workflow, exact pending
intent snapshot, verified company receipt and fenced attachments. Borrowed
publication repositories flush without committing/closing the caller; completion
and receipt cleanup belong to the caller after confirmed commit. Feature effects follow receipt creation: confirmed absence means failure, damaged evidence stays pending.
Native Shared publish seeds the first receipt with the top-level fact
`publication_order: fact-before-name`. It saves the open staged file's identity
and the complete publication fact before the first exclusive link, then replaces
the fact before each collision retry. The publication ID stays fixed across
attempts. Keep and other workflows begin with their existing empty facts. Shared matches inode/content in its selected folder and uses the exact journal, record and path for removal. Read-only admissions leave recovery to writers. Drain workers
before cancellation releases the host transaction. `maintenance.py` owns actorless
settlement: qualify outside SQL, retain nonblocking locks before `host_locked`,
compare exact intent/binding snapshots and require fenced attachments. Pin roots
and receipts. An inaccessible direct target settles as `host-unconfirmed`.
Invalid intent, changing bytes and host faults stay pending. Domain callbacks register
after storage starts. Historical intent generation can differ from current grants.
Cleanup follows confirmed commit; unknown pending intents preserve generic stages.
Startup/60-second repair counts committed assignments/grants and drains owned tasks.

Consumer readiness: [the handoff](../../../../../docs/STORAGE_SPACES_CONSUMER.md)
maps the public API to functional SQL and mandatory native evidence. The native
tier rejects every skip and includes real AIO two-chat persistence and full
private-control reclamation (bytes, inodes and held file descriptors);
directory fixtures never qualify quotas. `resume` rechecks exact mounts, current
generations, audience and immutable container identity without prepare/start.

`resident_containment.py` installs the qualified adapter's private batch scope
before sorted SQL parents. Detached ADMIN capture uses metadata-only `get`;
authoritative admission/callback remain under the owning transaction. Include
RO backing parents and recheck immutable mappings, roots and complete mount scope.
Keep original retiring evidence through confirmed fenced commit, then freshly
prove every owned original ID/name absent before journal fsync/index removal.
Already-fenced no-record retries only observe primary absence plus complete
resident/paired census, journal/handoff uncertainty and unchanged historical SQL;
they reconstruct no erased graph and issue no effects. Unfinished retiring
records block ADMIN backing mutation and native release. Offload full runtime,
journal and root proofs; drain workers before expiring the batch. Never reacquire
a caller-owned Home lock. Missing/unreturned preparations still refuse.

`operator_containment.py` reuses original graph/root proofs under sorted SQL
parents, with an explicit `DockerStorageAdapter.for_operator`. It never owns a
Gateway runtime, installs callbacks, writes native evidence or releases capacity.
`NativeEvidenceReader` cannot prune ACKs or publish. Only status/verify request a
pool probe; preserve other probe entries. Operator adapters reject execution and
label-based fencing/cleanup. Retain v5 evidence after SQL fencing. The live
Gateway may retire a prepared record only after confirmed fenced SQL, its canonical
batch and fresh root/whole-graph absence proof, then perform normal finalization.
Finished no-record retries recheck journal uncertainty after the final census; a
command whose record the Gateway removed meanwhile confirms by the same proof.
Targeted settlement needs both IDs. Only scheduled settlement observes abandoned
direct writes under writer exclusion. Before closing, recheck the same pending
operation, Home generation, idle resident and attachment incarnation under the
containment fence. `snapshots.backup(target=...)` keeps
exclusive private creation and archive guards, fsyncing the actual destination.
An optional destination directory FD pins archive creation, digest and cleanup.
Source traversal opens each root-relative inode without symlink following, pins
regular content, preserves symlink text/hardlinks and rejects queued replacements.
`contain_host` also accepts a trusted borrowed admission condition before pending
or effects; rollback preserves effect-free refusals. Host settlement stamps actual
UTC completion in existing result JSON; targeted operator discard records its
actual Docker host and never replays or removes receipts/stages.

`retire` accepts a host-only admission callback after locking scoped attachments
inside its first ADMIN transaction, before pending/effects. Domain conditions add
to mandatory resource checks. A rejected callback rolls back and propagates its
effect-free failure; uncertain provider/commit outcomes remain pending. Never pass
callbacks from HTTP/plugin data or convert an empty captured scope to all-current.

`retire` requires a human reason (`lifecycle`/`storage-recovery`); `contain_host`
accepts only `HOST_FENCE_REASONS` without a principal, event or generation change.
Capture/recheck the complete mount scope under sorted Space locks before attachment
locks. Preserve first attribution with `fence_pending`; timestamp only confirmed
closure. Drain removal/cleanup through commit. Unknown prepare identity remains
pending even after removing discovered containers or an empty census. Only a
recorded host replacement permits cross-host containment. The optional adapter
cleanup callback is unwired until topology integration. Postcommit `on_contained`
runs outside SQL and the retirement guard, including exact fenced retries; hook
failure cannot reopen closure. Fully empty legacy fenced metadata stays unchanged;
partial attribution refuses. `uncontained` holds valid host retry inputs, distinct
from durable first attribution. Read-only liveness proves the current daemon before
and after inspection; malformed Running is unknown, and stopped still needs removal.
Absence requires code 1, empty/`[]` output and an exact CID-bound error, including
Docker 29's lowercase object template. Ambiguity retains the original charge.

`inspect_preparation` and bounded `retained_claims` read exact durable mount facts only.
Validate closure facts; failed or mismatched reads never imply absence. Resolve
no current grants or physical effects. Callers independently prove drained,
qualified containment before releasing preparation claims.

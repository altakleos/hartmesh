# AIO Sandbox

`owner_admission.py` shares only the provider metadata lock. Distinct live borrows
retain growing actual slot sets; prewarm holds a separate reference through actual
Future completion, with callbacks registered outside that lock. Reserve owner AND
target slot before native retirement's first await; pending evidence matches owner
OR slot. Cache, warm, discovery, orphan and final publication retain/recheck admission.
No provider lock encloses Docker/journal/store IO or the global lease holder gate.
Positively unrelated starts and provider-owned mountless clients remain usable.
`NativeRetirementBusy` refuses reservation before publication or physical effects.
Gateway reclamation may wait up to five seconds and retry only scope entry;
unknown failures and errors after entry must never replay containment.

`native_retirement.py` retains reservation through caller work and drained final
proof; expired scopes refuse. Strict all-prefix/all-state inventory is correlation,
not cleanup authority, bar a proved leftover. Reuse canonical holder/local/store/heartbeat teardown.
Qualified open sets use full-ID stop/removal and positive CID+name absence, including
retries after lost proof. If auto-removal finishes between post-stop inventory
reads, require fresh CID AND name absence with current host proof and the same
deadline; send no additional destructive command from an ambiguous inventory.
If auto-removal wins after stopped inventory, a failed `rm` still requires that
same fresh absence proof; the command's error alone never settles teardown.
Docker may still be removing then. Inside `removal_wait` only (idle pass, retirement,
`stop_for_user`), the first stop waits up to `_OPEN_REMOVAL_SECONDS`; retries read
once and shutdown ends it. Never open it where a person waits: eviction, acquisition,
release, conversation deletion, shutdown. `removing` is not absence: keep the charge.
Restricted sets use `native_resource_set.py` to inspect original primary, relay
and networks, labels and exact membership. Persist the complete set before any
effect; survivor recovery never derives identities from current names or policy.
Resident census equality excludes only `ExecIDs` and `State.Health`. Compare all
other inspection facts and qualify the paired graph against the fresh primary.
Normalize mount list order using full records; retain all fields and duplicates.
Mismatch logs expose only known top-level field names, never unknown names/values.
Absence replies require return code 1, empty output and an exact known template
bound to the inspected reference, including Docker 29's lowercase object error.
Unexpected replies log bounded structural facts, never names or payload contents.
`native_teardown_execution.py` binds cleanup to the exact live canonical holder,
provider reservation, lease, runtime and optional owner/target reservation.
Observed lease loss and scope exit invalidate copied capabilities. Reserve before
closing a client or untracking it. One `docker stop` ends primary and relay
together and one `docker network rm` takes internal and egress, by full ID, with
fresh proof of the whole set before each command; a resident's set goes the same
way. The relay may go first: the primary's only network is internal, so without
the relay it reaches nothing. In that proof one daemon and ownership check serves
two neighbouring reads; each check spawns two Docker commands somebody waits for.
Journal-only survivors remain discoverable across restart; all original IDs AND
names must be absent before journal fsync, index removal, tracking and port release. Completed handoffs
repeat absence-only proof without publication or effects. Unknown tracking,
held/foreign owners and untransferred results stay
reserved. Process-local slot/containment facts never serialize. Host eligibility
belongs outside this generic provider and no provider callback runs under SQL.

External capacity callbacks are synchronous memory-only slot reads/changes under
the metadata lock. Physical eviction runs outside it, after warm-chat eviction
and fresh admission checks. Drain async effects across cancellation; prewarm
never evicts externally. See [registry rules](../../../../../docs/RESIDENT_REGISTRY.md).

Optional `ChatStorageHost.admission` is a private, generic exact-provider
lifecycle capability. Capture it before constructor reconciliation/threads;
explicitly bind cached providers with `_bind_runtime_admission`. Absence leaves
existing admission unchanged. The host installs complete accounting callbacks
and opens the capability in one `external_changed` critical section; opening
it does not certify qualification or restoration. Close/seal through
`_close_runtime_admission` to serialize publication and wake capacity waiters.
Check before starting/reserved shortcuts, speculative submission and every
cache/warm/discovered/new-client publication. Deferred orphan adoption retains
its actual identity. Closed admission must still permit qualification and cleanup:
the private `_get_for_cleanup` hook is for lease command-scope release only,
with no activity refresh or acquisition. Drain already submitted physical work
before opening; preserve starting, warm, active and native evidence accounting.
Lease binding and existing-holder return also check the capability; those checks
are memory-only and never acquire the provider metadata lock under the holder lock.
Regressions: `test_provider_lifecycle_admission.py`.

Ordinary orphan adoption checks publication eligibility before claiming ownership
and again under the provider lock before parking. While admission is closed, keep
the unowned observation available to bootstrap accounting. A lease whose checks
change in flight must expire naturally if untracked, since a concurrent local
acquisition can share the same owner identity.

Gateway bootstrap accounting uses an opaque permit pinned to the exact
provider, admission transition revision, pool owner and native bridge. It is
valid only while that lifecycle stays closed and the native binding remains
qualified. Open/close cannot revive a permit. Parking retains the original
`SandboxInfo` in the existing warm pool, keeps ownership/grace, retirement and
native evidence checks, and constructs no client. Its memory-only accounting
marker prevents warm SDK reuse; ordinary discovery must qualify endpoint/policy.
Later registration cannot replace that charge with a different immutable CID.
Ending a permit never drops retained charges or opens admission.
`LocalContainerBackend._bootstrap_primary_inventory` is bounded and read-only,
includes all states/prefixes of labelled primaries, and checks exact actual IDs,
owner, slots, duplicate names/SIDs, resource facts and the native bridge before
returning. Explicit NoUser facts permit zero slots only with the exact production
operational mount projection; trusted integration config/locks/data modes remain
exact. Missing and foreign attribution refuse completeness;
never fabricate `mountless_provider=self` for an old container. These seams
do not certify a complete platform budget alone. Gateway additionally correlates
all-state resident and paired inventories with full retained SQL mounts. A secondary
attributed to a primary or record but unexplained by it, or a preparation without an
original CID, keeps admission closed. A failed start, a crash or a hard reboot leaves
a secondary with neither. It must pass `NativeResourceSet.require_no_writer`: a host
mount, storage labels, a relay outside `storage_confined` or a foreign running member
still closes admission. `remove_leftovers` then removes it by immutable ID unless a
pending record or a claim names it, and a failed removal refuses nobody. The census
does this rather than a start, because a start cannot reach a set whose id changed,
like a NoUser chat's after a restart. It is the one destructive scope the census has,
and only runs before admission first opens: `take_slot` is a resident's last admission
check, so a later census cannot prove residents drained.
Tests: `test_bootstrap_sandbox_accounting.py`, `test_bootstrap_primary_inventory.py`.

Full acquire/acquire_async operations register producers before their first await
or shortcut. Bootstrap stops the existing reaper and drains actual acquisitions,
prewarm Futures, owner references, starting and teardown work before restoration.
Cancellation of operational projection/thread-lock offloads drains their worker;
capture a late file descriptor inside that worker so finalization still closes it.
Normal prewarm restarts only after complete capacity publication.

Private `resident_preparation.py` uses committed attachment tokens and the exact
pool-owner runner; never invent chat/human labels or use the chat journal for it.
Expire capabilities after drained workers, consume once, and retain every bound
slot through CID commit. Residents stay stopped/unpublished; chat defaults remain.
Before CID return, capture and publish a complete v5 actorless original graph.
`native_resident_index.py` restores its separate revision/accounting. Prepared
records permit unrelated chat creation and RO Company sharing. Activation/reuse
require exact prepared record, current plan/roots/policy and complete fresh graph,
under a retained opaque resident owner/slot reference. Use preparation's common
network-target normalization. Retiring/missing records grant no SDK authority.
`resident_containment.py` consumes original records only: qualify, publish retiring,
effect exact IDs, retain evidence through SQL commit, then fresh absence/fsync.
Uncertain journal transitions restore accounting even while closing, preserving
the original exception and charge. Incomplete resident records block every touched
backing's retirement, including RO companions. They never enter chat cleanup.

Native bridge qualification/current proof restores all typed indexes from one
mixed snapshot before publication. `native_teardown.py` retains bounded pending
accounting, exact member ID/typed-name collision guards and restore tombstones.
The journal revision closes readiness until the restored set exactly matches.
`bridge.accounting` spans each teardown or resident publication and its restoration, and
qualification and the pending snapshot take it, so a reader waits instead of finding the
journal ahead of memory, which would close admission for every sandbox. Never wait for it
under the provider's metadata lock: `ready`, which may run there, only tries it, and reads
another thread's publication as no fault. A stopped `--rm` primary reads `removing` until the
daemon finishes. In restricted mode who waits for the cleanup decides how long
(`native_removal_wait.py`): a person (the default), to the reader's deadline; a person
who needs a place, their `capacity_wait_timeout`; background work and shutdown,
`_OPEN_REMOVAL_SECONDS` after their own stop and not at all for a set found `removing`.
`CALLERS` in `test_native_restricted_removal_wait.py` lists every caller with its rule. The record
of a given-up set blocks its owner's other chats, so `TeardownFinisher` looks at it every 0.1 s
(every 10 s once it counts as stuck, after 30 s), on one thread that exists only while a set is left.
Docker stops, a synth's included, give no grace period: neither member ends on SIGTERM in time,
and nothing in them saves on the way (`_STOP_GRACE_SECONDS`).
`dead` is a state cleanup can still remove. `shutdown()` releases the lease of any set it
could not confirm absent, so the next Gateway's recovery is not refused for a TTL.
Only the bridge's typed `_NativeAccountingStale` identifies this snapshot mismatch.
Gateway reconciliation may requalify that same bridge/provider/owner once, after
resume has released SQL admission and the Home lock. Retry complete fresh row,
run, authority and graph reads under the original deadline; never retry unknown
graph replies or classify errors by message. Failed refresh retains the charge
and closes accounting. Requalification never occurs under metadata or SQL locks.
An absent primary still consumes capacity; deduplicate only its exact known ID.
Matching owner/name/explicit-target admission refuses unresolved evidence.
Independent same-owner sets remain separately counted and can be cleaned under
exact record capabilities; incidental Shared correlation is never an inferred
retirement target. No metadata lock encloses journal, Docker or store IO.
Ordinary reconciliation resumes same-daemon `target=None` records before running
primary enumeration. Limit each pass to four rotating attempts and the inherited
60-second Docker deadline, including initial proof. Retain all actual slot
admission through canonical cleanup; recheck exact record retention after admission
and inside the canonical holder reservation before claiming or inserting tracking
to prevent stale-snapshot resurrection. Held entries never starve later records;
foreign and targeted records remain counted without ordinary cleanup authority.
Cleanup invoked during another owner's acquire validates that inherited reference
against this provider's live gate, retains a separate admission for the actual
cleanup owner/slots and restores the original context on every exit. Never borrow
a different owner or relax general admission; stale or foreign-gate references
still refuse before publication or effects.
Canonical cleanup restores mixed accounting with `qualify(teardown=True)` during
closing, including uncertain-publication and terminal-sync retries. It requires
prior successful installation and fresh owning-runtime/daemon proof. Normal
qualification stays refused and memory readiness remains closed to new work.

Managed native chat primaries require installed `native_creation.py` accounting and the
exact owner-held journal. Persist pending before submission; preserve the existing
run/create timeout policy. Strict actual daemon/ID/name/attempt/slot inspection
precedes verified handoff then durable ACK. Opaque worker reservations fence
starting/count transfer across sync, async and prewarm cancellation. No metadata
lock encloses journal/Docker/store IO. Partial journal publication restores pending
accounting or closes admission. Pending denies guessed adoption/replacement/removal;
known exact returned or live tracked IDs may use canonical fenced cleanup.
Confirmed absence retires acknowledged handoffs only; unacknowledged evidence stays
reserved, with one exception. An attempt that never sent its primary is withdrawn by
the process that made it. `submitted` is written before the runner and lives only in
memory, so a restored handoff, which has no sandbox id, is refused. The pending record
keeps the name exclusive while the attempt's own sidecars and networks go, under one
60-second deadline, and it stays unless their absence is proved, because a leftover
set reads as a mismatch on that thread's next start.
Withdrawal releases, so it takes teardown authority and works while the runtime closes.
`LocalContainerBackend._withdraw_unsubmitted` owns this; nothing else clears pending.
A withdrawn attempt whose cause was a time limit (`NativeCreateUnconfirmed.only_slow`)
is made once more by either provider creator, under the same slot, lock and reservation
and as a new journal record, while `ready_timeout` counted from the first attempt has
not passed. The second attempt first passes admission's check again: no caller's Stop
(`acquisition_stop.py`, because the layers above wait a cancelled acquisition out), no
closed provider. An attempt under way is finished and withdrawn, not interrupted. A
refusal, a submitted request or unproved absence is never repeated. Managed agents'
residents are not covered. Test Stop through the lease manager, never on a creator:
`tests/test_native_create_slow_start.py`.
SDK-less quarantine retains actual identity, never a guessed client.
Unconfirmed create warnings expose bounded cause types, source locations, errno,
return code and retained attempt/submission facts. Never log exception messages,
subprocess argv/output, environment or relay tokens at this boundary.

With managed storage off, `_get_thread_mounts` retains the release-45 binds and
does not resolve a Space. Storage-on ordinary chats use a Gateway-owned
`ChatStorageHost` callback before acquire, prewarm, cache/warm/discovery adoption,
lease reuse and tool-client return. Exact actual Docker mounts, immutable
container identity, owner/thread and physical slot labels gate each candidate.
No qualified User Space means no user-data or ACP bind; Company alone unavailable
omits Shared. Extra mounts cannot overlay those destinations or expose any pool
slot, including unassigned slots; check planned mounts before creation and actual
mounts before return. Without a scoped native projection, reject storage-on mounts
before resolving default paths; `peek_scoped_paths()` never creates legacy roots.
Policy skill views stay in the operational area.
First-conversation capacity is checked before any sandbox build; existing thread
directories keep history readable, and unassigned User storage stays mountless.

A known mount-profile mismatch may retire a client only through the canonical
no-holder cleanup reservation and ordinary ownership fencing, then reacquire
once after absence proof. Held clients, unknown inspection/identity and admission
failures cannot authorize replacement. Keep provider and lease metadata locks
short; Docker/SQL work runs outside them. Bound-host reset/shutdown cannot join
prewarm on the owner loop: the Gateway drains them off-loop while admission is
still alive, then closes the bridge before SQL. Resident topology has a separate
storage admission and containment lifecycle.

`LocalContainerBackend._start_container(start=False)` prepares a stopped Docker
environment with the existing builder. Only host storage admission may activate
it after durable exact-ID registration and mount/containment verification. This
adds no thread identity or lease-based writer proof; see `deerflow/spaces/AGENTS.md`.

Instance SDK clients may use host-owned immutable-container control transport and
explicit admitted download roots. Legacy clients retain their existing root guard.
Keep the same HTTP protocol and SDK; no IP fallback or requester mounts are allowed.

Prewarming admits at most one speculative create per provider, before executor
submission. Busy requests skip immediately; the dedicated one-worker executor
has no admission queue and consumes neither default nor real-acquire workers.
In-process and cross-process locks are nonblocking for speculation. Cancellation
signals the existing readiness stop and drains creation/cleanup; reset and
shutdown close admission and drain the worker before serializer/store teardown.
Capacity, ownership, failed-destroy quarantine and unclaimed reaping still use
the ordinary provider lifecycle. Regressions: `test_sandbox_prewarm.py`.

## Network policy

Restricted AIO keeps sandboxes internal; a per-sandbox, ICC-disabled sidecar
handles egress and its token-authenticated API relay. Parse headers strictly;
reject policy-denied names before DNS and try all validated answers. Claim the
oldest unsurfaced denial; subagent/non-interactive runs drain and deny. Approvals
never replay tools; policy labels fence reuse. CONNECT/SNI cannot inspect
encrypted authority. Discovery and enumeration are read-only, including on a
policy or network-mode mismatch; only the provider may replace it after the
orphan grace, local teardown reservation, and cross-instance teardown lease.
Destroy the sandbox, sidecar, and both networks together.

## Stdin contracts per transport

AIO has two distinct stdin contracts: the persistent `/v1/shell` transport is a
PTY, while `/v1/bash` uses a subprocess pipe that stays open for writes. Keep
persistent shell stdin unchanged: the Lark broker shim already ignores TTY
input. Only fresh `_run_bash_exec` calls prefix the original command with a line
that starts with `exec < /dev/null` so default stdin gets immediate EOF; explicit
pipes/heredocs/files still override fd0. Those sessions are created and
released per invocation, so the prefix never closes a reusable terminal or
alters its state. Avoid brace-group/eval wrappers: they shift top-level
parsing (alias/extglob timing), disturb `PIPESTATUS` across calls, can fire an
`ERR` trap an extra time, or append a delimiter a trailing backslash consumes.

The broker shim forwards pipe/file input only after EOF: an idle pipe exits
124 without a broker request, and read errors fail rather than becoming empty
input. Window overrides must be finite positive seconds, at most 600. Broker
INFO logs contain argc/exit/elapsed only, never argument values.

Regressions: `tests/test_aio_sandbox.py`, `tests/test_lark_broker.py`.

## Stopping a `bash.exec` command

The same prefix line ends a command whose stop file exists. The abort writes
that file before it scans, so a request arriving after the sweep runs nothing;
closing the session refuses nothing, because the image creates it again. The
image exports the token inside the shell it starts, so that shell and its
subshells lack it in `/proc/<pid>/environ`. The abort finds them by the prefix
line in their arguments, before their children, or the script continues with its
next statement. Keep the prefix one line: the match is on it and line numbers in
error messages depend on it. Regression: `tests/test_sandbox_command_abort.py`.

## Persistent shell cancellation

Use an explicitly created default shell session from the first call; omitting
`id` creates a fresh AIO session and loses cwd, exports and cancellation targeting.
Only the first command exports a session token and records the shell PID plus
Linux start ticks in a private marker. Later commands stay unchanged. Abort
shortens the session idle wait, kills the matching parent shell before sweeping
its current descendants, then discards the session. Killing the foreground
child first allows trailing statements to run. Every sweep, with secrets too,
stops each process it finds and ends them only after the last one, as
process-table order does not say which is the parent. A parent sees a merely
stopped child only under job control, so the shells of a command with secrets
are also stopped parents first; other processes are not ordered. Before each later call, snapshot existing token-bearing PID/start-tick
identities on a separate control shell. Exact Docker transports run that scan
with a single noninteractive shell in the admitted container. Require its
completion marker before dispatch. A failed environment scan or unreadable
matching identity for a still-present process invalidates the snapshot.
The abort sweep preserves those jobs
and their descendants, including jobs started just before the cancelled call.
Age rounding cannot distinguish adjacent calls. An aborted in-flight command fences recovery,
including missing-session 404s, and an already aborted call cannot dispatch.
Every abort RPC has a timeout and disables retries. Warm-pool release detaches
the drained default shell before closing host sockets; reclaim restores its
id and token from a process-local `SandboxInfo.default_shell_state` that never
appears in persisted metadata. Scoped shells still close with their execution.

Regression: `tests/test_sandbox_command_abort.py` uses real Bash processes for
persistence, trailing statements, old jobs and recovery; `test_aio_sandbox.py`
pins the session lifecycle and unchanged-command contract.

Shell exec is submitted asynchronously and polled within the command deadline;
the final console record supplies this command's output (view output includes
older commands). This lets a cancelled caller drain even when an image's hard
timeout ignores idle changes. The HartMesh image also makes the vendor executor
loop observe its closed flag, so deleted sessions release their server workers;
the real-image smoke check covers a pending command with a hard timeout.

Shell capacity reserves `2 * subagent_runtime.max_running + 3`: persistent
lead/subagent shells, their temporary snapshot controls, and an abort control.
For a resident, multiply that budget by the provider's startup
`max_runs_per_synth_sandbox` and keep the larger of that value, ten and
the explicit persistent shell setting. Leave the Bash pool independent.
Only a missing-session rejection before acceptance permits resubmission.
After acceptance, a closed-session poll can confirm Stop when the same call's
parent and descendant sweeps, session kill and cleanup all have receipts.
Otherwise the command outcome stays unknown.

Cancelled callers wait for the abort control's bounded completion before normal
session cleanup. Cleanup itself kills foreground processes and must not overtake
the parent-shell kill, or Bash can execute the rest of the cancelled command.

`execution_outcome_uncertain` is monotonic per SDK client. Lost command/mutating-file
replies and failed session cleanup prevent Work completion confirmation even when
socket close returns. `requires_container_recycle` covers ambiguous session
creation and a corrupted default shell; a session ended by HartMesh's own abort
whose cleanup succeeded is replaced, not fenced. Neither flag grants permission
to retire a native storage writer.

Upstream's run-scoped command ownership (#7772: owner markers, owned shell/bash
polling, pidfd cleanup) stays off: `supports_command_cancellation = False`, so
no scope binds and the worker's run-cancel hook is a no-op (decision e).

Scoped env calls register in the same scope table and hold its lock through
fresh Bash creation, synchronous execution and cleanup. Only that private path
skips the shared implicit-shell lock. Releasing entries reject admission and stay
visible to close until drained; queued calls recheck identity. Exact per-call
pending tokens retain cancellation through all lock/permit waits, retries and
cleanup, independently of bounded abort-ID history. Scope release/close drains
the lock while the actual in-flight call remains available to the abort hook;
concurrent releases stay idempotent.
`scope_lock_held=True` requires ownership of the registered scope lock for the
whole invocation, including retries. Release has no separate drain deadline;
HTTP cleanup bounds do not bound that lock wait. A timed-out release must retain
ownership until work drains before client detach or reuse can be safe.
All env calls share a cancellable Bash semaphore, held through cleanup. Scoped
calls acquire it after the scope lock, then recheck registry admission; unscoped
calls acquire it after the shared lock. `AIO_BASH_MAX_SESSIONS` (default 50) sets
both provisioning and client limits. Docker reuse checks persisted env; remote
reuse requires Pod-attested capacity. Unknown metadata defers, never proves a
need for replacement. Keep this pool independent of persistent Shell capacity.
Regressions: `tests/test_aio_scoped_env_concurrency.py`, `tests/test_aio_bash_capacity.py`.

## Readiness polling

Build the async readiness client off the event loop. Drain construction and
close a late client on caller cancellation. If construction or close is
itself cancelled, log it and preserve the caller's original cancellation.
Regression: `tests/blocking_io/test_aio_sandbox_readiness_ssl.py`.

## Reuse admission

Open-mode creation returns its port reservation when the Docker or Apple
Container CLI raises `FileNotFoundError` or `PermissionError` during spawn.
Catch these only around the CLI call, preserving the original exception;
post-start errors cannot prove absence. Restricted creation must not opt in:
its proxy may already own the port, even if the final sandbox CLI cannot start.
Regressions: `tests/test_aio_sandbox_spawn_ports.py`.

Every start registers its port in `_unknown_cleanup_ports` before the CLI call and
compares its token before release. Destroy transfers that token to its teardown
entry so late startup failures cannot release a successor's port; success forgets
only its own token. A restricted start returns its port after a definite proxy
non-creation, confirmed removal or authoritative absence. Preserve the creation
error through rollback/probe failures and log their diagnostics.
Uncertain reservations wait for fenced `complete_absent_teardown` or a restart;
empty-URL destruction never infers ports from unrelated unknown entries.

`_START_TIMEOUT_SECONDS` bounds an unmanaged start. A managed `docker run` stays
unbounded: a killed request would remain pending for its owner. Resources carry
their start's `deerflow.start_token`. The next open start reconciles only this
process's tokens: remove an inspected `Created` generation by ID without force,
and return a port only for a vacant or provably foreign name. Restricted rollback
stops or removes a container, proxy or network only on a token match; peers share
the names, which authorize only fenced teardown. Regressions:
`test_aio_sandbox_spawn_ports.py`, `test_aio_sandbox_restricted_creation_ports.py`.

An implicit-shell fence is sticky for the container's lifetime, even after a
successful explicit recovery session. `requires_container_recycle` includes
that fence and ambiguous shell or bash creation tombstones; a pending creation
is a transient in-flight request and does not fence reuse. Once all holders
and command cleanup have drained, release treats any remaining pending create
as abandoned and recycles conservatively. Release persists a
generation-bound record in `{DEER_FLOW_HOME}/sandbox-quarantine` before stopping;
failed stops, lease expiry and Gateway restarts never clear it. Docker discovery
restores the container ID; provisioner responses restore the Pod UID. Unknown
generations fail closed against existing records. New generations can reuse the
logical sandbox ID. Gateways sharing containers must share this home as well as
the configured ownership store. Keep `get`/`get_scoped` free of storage IO.
Before creation, retire records only under a local reservation and teardown
lease, after `SandboxBackend.is_absent` confirms logical-ID vacancy. It must
distinguish missing resources from stopped/Pending/Terminating resources and
probe failures; DELETE acceptance and discovery returning None are insufficient.
Local absence matching compares Docker's fixed error scaffolding
case-insensitively — CLI v29 lowercases `Error: No such object:` to
`error: no such object:` — while the resource name stays byte-exact and the
whole message must match; Apple Container forms remain exact-match.
Missing-network errors may end with Docker CLI v29's exact `exit status 1` line;
other trailing diagnostics still fail closed.
Remote proofs use `/api/sandboxes/{id}/presence`, which inspects the Pod directly;
the ordinary status GET can return 404 merely because its Service is missing.
Remote create requires capability and storage qualification for every thread.
Create and discovery must attest the expected physical directory and Pod UID
before admission. Active and warm cache reuse and retained lease/tool use repeat
that attestation against the same immutable UID. Async checks run outside the
event loop. Uncertain mount evidence refuses reuse before policy-driven replacement.
Confirmed absence or a different Pod UID drops only the matching local cache
entry. Close its client without sending session cleanup through the Service,
and let the next acquisition qualify the current Pod.
Ordinary local Docker clients retain a memory-only recovery marker after a
lost command receipt. New work goes through fresh thread and mount admission.
An actionable unknown command result keeps the original submission count at
one. Scope cleanup and the deferred release record follow the exact client.
The command-specific receipt flag is separate from file and session cleanup.
Managed restricted recovery preserves paired resources when the primary is
absent and no complete durable teardown record exists. The operator checks
the retained Docker resources using the Gateway startup storage census.
This covers runtimes without a recoverable generation, including Apple Container.
`inspect_runtime` returns metadata independently of health, running state or
Service availability; only confirmed resource absence returns None. Probe failures
raise, including Docker context/daemon errors. Under the same teardown fences,
retry partial cleanup only if that current generation is quarantined, then prove
absence before retiring records. Preserve an unquarantined replacement generation
and its predecessor's records; unknown generations remain fenced.
Local retries recover published ports, including stopped Docker bindings, and
retain pending reservations by immutable generation until resource teardown
succeeds. Apple logical IDs are not generations or Docker policy metadata.
Remembered ports without a generation may be released only after confirmed name
vacancy; never attach them to metadata for a present replacement runtime.
A fenced sandbox still tracked by this instance is recycled inline on a later
acquire only when no execution holder remains. Ordinary release and destruction
reserve that idle transition atomically in the provider's lease manager; new
bindings cannot enter until teardown finishes. Slow cleanup stays outside the
metadata lock. Local teardown or ownership refusal returns false so acquire
defers. Shutdown explicitly closes the whole provider, including unfinished
executions. Genuine uncertainty is persisted even when live holders defer its
recycle; pending creation alone never triggers inline replacement.
Post-acquire client loss still raises `SandboxNotFoundError` after lease rollback.
Gateway sync preserves its missing-client response without a second release;
unrelated provider or cleanup errors propagate.
A Pod-attested broker mode outranks an unavailable deployment-level probe: the probe failure delays drift detection but never denies reuse of an attested runtime, while an unattested mode stays fail-closed. An unattested mode is unknown, not contradictory: during Gateway/provisioner skew, reuse defers without replacement so the healthy Pod survives until the provisioner attests it.
Before retiring records, `complete_absent_teardown` releases pending local ports
under those same fences after confirmed absence, including a timed-out stop that
actually removed the container.
It also clears deterministic local proxy/network leftovers before recreation;
unknown cleanup errors retain the quarantine record.
Explicit stop failures use that same generation-bound quarantine before dropping
tracking. Failed record writes retain metadata and fence cached lookups in memory.
Warm-to-active promotion clears an obsolete in-memory fence under the metadata
lock, only for the entry that passed reuse checks; a changed entry must retry.
Partial shutdown raises and remains retryable; successful resources are not retried,
and cleanup infrastructure closes only after every owned teardown completes.

Signal handlers are a fallback for hosts without a lifespan (embedded
`DeerFlowClient`, scripts). The handler runs `shutdown()` synchronously and
force-destroys every sandbox, so on the Gateway's event-loop thread it would
freeze the loop and kill in-flight runs before uvicorn starts the drain. Under
`hold_sandbox_shutdown_ownership()` the constructor therefore installs only
SIGHUP, which uvicorn does not handle; SIGTERM/SIGINT go to uvicorn and the
lifespan hook shuts the provider down after the run drain and MCP teardown. A
provider built before the declaration keeps its handlers: the Gateway declares
first, and uvicorn already replaced any earlier handler and re-raises captured
signals only after lifespan shutdown.

`shutdown()` closes admission (`_admission_closed`) under `_lock` before its
snapshot and never reopens it, even when a failed teardown resets
`_shutdown_called` for retry. `acquire`/`acquire_async`, the post-serializer
recheck and every active commit (warm reclaim, discovery, create) then raise
`SandboxCapacityExceededError(reason="shutdown")`. A refused warm reclaim stays
warm for shutdown to destroy; a refused create rolls back its container.

Broker capability failures are unknown, never confirmed negatives. Cache only
successful observations per provisioner endpoint/auth identity; a failed refresh
may retain a confirmed broker requirement. A provisioner lark-configuration conflict marks its create response; the
Gateway drops that endpoint's cached observation so the next acquire re-probes
instead of outliving the negative TTL. Acquisition validates actual mode in
active, warm, discovered and create responses. Policy replacement keeps the
existing ownership and local teardown fences; do not stop a live peer's Pod.
`bash` uses the admitted sandbox's mode, never a fresh deployment-wide probe.
Contradictory Pod observations bypass cached capabilities before replacement;
unattested observations are not contradictions and never trigger replacement.
One in-flight probe per endpoint/auth identity shares results/errors; cache locks
never cover network IO or waits. Failure retry time is separate from confirmation
freshness and cannot authorize credential mounts. All post-create registration
failures use the existing fenced cleanup, including policy/storage/probe errors.
Remote rollback requires `created: true`, a matching logical ID and an attested
Pod UID. Keep that identity through URL, mount and policy rejection. Use only
the distinct recovery route with Kubernetes UID and version preconditions.
Unknown-generation quarantine denies reuse without authorizing deletion.
Defer on uncertain health, endpoint drift or crash loops. Failed discovery
registration closes only its own HTTP client.

Regressions: `test_aio_sandbox_provider.py`, `test_sandbox_quarantine.py`,
`test_remote_sandbox_backend.py`, `test_provisioner_request_threading.py`.

## Read failure contract

`read_file` decodes the bounded download as strict UTF-8. Preserve stored
line endings. Oversize raises `EFBIG`. Other failures return safe text with
`SandboxReadFailure` identity and the original error. Only a download 404
permits creation: the known missing-file answer for this path, or any other
404 once `_confirms_absence` proves in the sandbox shell that nothing has the
path. An inconclusive check, directory, decoding error or interrupted stream
blocks a gated write. Native tests: `_aio_new_file_contract.py`.
Keep expected missing-file probes quiet. Never log raw SDK payloads.
Regressions: `test_aio_sandbox.py`.

HartMesh keeps per-tool-call abort authority. Pending Bash admission owns exact
cancellation events through lock/permit waits, dispatch, recovery and cleanup;
bounded abort-ID history is never the only pending-call fence. An uncertain
Bash close quarantines further session creation until sandbox recycle.

On cancellation, interrupt every marked process group before terminating children so the shell cannot continue to the next command. Bound egress denial history, preserve surfaced undecided requests, and deny when the policy database cannot be read. Record a denial best effort. A failed journal write must still return a denial.

Resident network decisions use the prepared record's relay CID and policy digest.
Keep the control command in `resident_network.py` compatible with running relays.
Proxy source participates in chat and resident policy identity. Take the SQLite
write lock before reading a surfaced request and commit its grant in that transaction.
Only `inspect` is for replay. A matching receipt survives grant expiry, and a
missing receipt proves neither retirement nor closure. The caller verifies the
original card, authority and interruption before requesting retirement.

AIO text reads stream the download endpoint under the 100 MB cap to preserve
stored line endings. Unreadable data carries a typed failure through the tool
boundary. Avoid printing remote errors or treating their display text as file
contents during replacement.

# DeerFlow adoption, December 4, 2026

## Scope and progress

HartMesh started at `8d192bb5c33db80f1eae003235c15cba1385b436`.
The preceding merge and reference frontend were pinned at
`ea1833bd7a04eba2a5d6989eaf03790e6a2496b0`. This run fixes the upstream
target at `0f270dfc5b21a66f8489ceffd23da658195da226`.
The table records the .96 disposition of all 325 incoming commits in reverse
topological order. Later releases are tracked under Subsequent adoptions.
Its dispositions cover 107 direct adoptions, 175 adaptations, six improvements
already provided by HartMesh and 37 deferrals. Each row explains its scope,
including any held parts of an adaptation. The progress entries identify
the implementation and test evidence.

1. **Gateway, runtime and provider reliability (rows 1–7).** [PR #683](https://github.com/altakleos/hartmesh/pull/683)
   incorporates upstream through `1e554721471e1df5cbbdf3224ba15d001a597efd`.
   Preserve the authenticated request in project and memory operations, the
   managed artifact projection, thread-state protections and deployment labels.
   Drain owned HTTP clients on cancellation. Recheck stream existence after
   temporary storage failure and own retries through Gateway shutdown.
   The reference frontend tree at this checkpoint is
   `ace8a968ae270dcd87e4887ed4c0213e2e6c9a96`.
   Independent review identified a cancelled HTTP constructor and two recovery
   issues: uncertain stream probes and retries surviving bridge shutdown. New
   tests reproduced each issue before the fix. Nine focused modules passed
   485 cases before the lifespan correction. The corrected recovery module
   passed 17 cases. An independent rerun of the recovery, retention and cleanup
   groups passed 68 cases and verified shutdown during an in-flight END.
   Backend formatting and lint, product frontend lint and type checks, and
   the guidance budget check passed. The [hosted run](https://github.com/altakleos/hartmesh/actions/runs/47312337276)
   passed all 46 selected jobs. The ten skipped jobs matched the path classifier.
   The merge on main, `602ed92ff9b803b0ee0ee880db65c80435ac0f89`,
   has the tested tree `42578ee66a7100d21a5d3c52ab68b13b92973450`.
2. **Admission, providers and artifact editing (rows 8–32).** [PR #684](https://github.com/altakleos/hartmesh/pull/684).
   The next upstream
   parent is `5d69e6e21c31f76bc42be041d1d40f776c1d9ecb`; the reference
   frontend tree is `c9003345633b880dcd3878bcf45f227365b14d47`.
   The product quotes text from the authorized artifact view. Applying a
   reviewed rewrite changes the draft, with the existing revision check at Save.
   Revoked edit authority, cancelled passage selections and concurrently edited
   drafts are covered separately. Background task cancellation keeps reads scoped
   to their task. Backend ports include owner-fenced scheduled launch recovery,
   account and checkpoint errors, archive validation, loop limits and search.
   The extension API advances from HartMesh 0.2.15 to 0.2.16; stop notifications
   expose approved decision fields and scheduling identifiers. Observers receive
   fixed error categories; detailed provider errors, unpresented filenames,
   evidence, run receipts and arbitrary caller metadata stay out of the projection.
   Three red-to-green regressions and a 44-case lifecycle suite cover this boundary.
   Session-bound workflow recovery and the existing compatibility suites remain
   in place (rows 20, 27 and 29). The lock updates Soup Sieve and dnspython
   while preserving the newer existing BoxLite. Configuration version 68
   distinguishes the new resource fields from the already shipped version 67.
   Positive string quantities use the validation intended by row 269.
   Eleven focused backend modules/selections passed 1,260 cases with 37 skips.
   Image preservation passed 16 offline cases. Gateway and storage validation
   passed 467 distinct cases and the extension API wheel passed 44 ABI tests.
   Product lint and TypeScript passed alongside 231 unit tests and 14 Chromium
   cases, including cancellation during side-chat creation and a conflicting
   draft update. The previous revision and this revision both exceeded the
   workflow example's five-second deadline on local disk. Its 71 tests passed
   with the local test process's sync-disabling preload. CI runs without that
   preload and supplies the ordinary filesystem qualification.
   Hosted blocking-I/O tests subsequently exposed three file-inventory and
   Telegram delivery failures. The first-party graph included the new private
   `loop_cap` checkpoint channel, so HartMesh's closed list of known state
   fields refused to issue a capture profile. Recognize this exact middleware
   field as auxiliary. Presentation still uses its existing four carriers, and
   unknown fields and middleware continue to disqualify capture. The ordinary
   and named-agent assemblies now qualify in full and delta mode.
   Hosted backend tests also caught the interaction between row 26 and the IM
   attachment display name. The channel adapter now translates colons before
   validating the final filename, preserving its extension. Raw uploads still
   reject colons. Both existing Telegram filename regressions failed before
   the fix. After independent review, channel and upload suites passed 441
   cases with 68 conditional skips.
3. **Runtime, sandbox tools, channels and voice (rows 33–108).** The upstream
   parent is `1dafd8a3b45fbb9b98ca13ab3291c8f432bc81ed` and the reference
   frontend tree is `943dbb8268d4bd1e686a769fa5bbe44faaf8141b`. The
   product can use an operator-configured transcription service in a signed-in
   chat. The Gateway checks run authority, and the browser discards recordings
   if the viewer or conversation changes. Deployment nginx strips internal
   credentials on this route. The browser recognition fallback remains available.
   Runtime changes cover scoped cache invalidation, non-text MCP results, tool
   progress, worker outcomes and memory cleanup. GitHub webhook runs lose the
   implicit shell token. Boxd and OpenSandbox's shared private-skill publication
   remain deferred under the ownership constraints recorded below.
   Independent review reproduced a run marked successful when provider failure
   followed a replay checkpoint. Freeze prior message IDs at the initial replay
   boundary. The mixed-order SQL fixture now creates only its own run tables.
   The release descriptor records result-aware loop detection, reads refreshed
   after writes and the existing per-tool cap. The release identity regression
   failed before this correction. All 370 release policy and loop checks passed.
   Worker rollback, Goal and recursion tests passed 194 cases. The two
   previously order-dependent SQLite tests passed together. The entire
   200-case selection passed both on normal disk and with the local sync shim.
   Independent
   sandbox, provider, skills and channel selections passed 2,264 with 19 skips.
   Additional selections passed 591 E2B, GitHub-token, transcription and Helm
   checks, 73 history and state cases, and 772 Gateway and configuration tests.
   The dedicated benchmark lane passed 409 with one skip. The CI and deployment
   scope selection passed 105 tests. Product lint, TypeScript, 24 voice unit
   tests and 35 Chromium scenarios passed, including the Chinese side-chat send
   control. The four changed public skill
   packages passed the existing review policy. This branch also integrates
   ingress and provisioner fixes from rows 251 and 304 ahead of their ancestry.
   All four shipped nginx configurations send management requests to the
   Gateway. Kubernetes server overrides validate both the trusted CA and the
   selected hostname. Credential refresh and broker-only mounts remain in place.
   The provider and ingress selections passed 330 tests with six deselections;
   independent checks included a real TLS handshake and Helm rendering with
   the provisioner enabled and disabled. On the combined tree, the ingress,
   TLS, chart and Compose profile selections passed 344 cases. The dedicated
   voice and strict blocking-I/O checks passed 50 cases and product lint and
   TypeScript passed again.
4. **Ownership, persistence and product controls (rows 109–216).** The upstream
   parent is `3b246c94262b0654ff291d9c0d2292d0c878c14a`; the reference
   frontend tree is `79fb6d843a2cac356a12bc39f862ccdc7a3216ae`. Retain
   the current migration chain and unattended-run permissions. Imported
   coordination workers, PAT management grants, queued attachment bytes and
   an additional mutable MCP credential store are deferred for the reasons in
   the table. The GitHub actor check from row 217 is included with row 213.
   The optional Agent Teams extension can use one owner-fenced PostgreSQL
   service or its existing SQLite store. The bundled extension CI supplies
   PostgreSQL to the Agent Teams tests and reports results by module. Of the
   25 store and flow cases, ten use the live database. The core shards exercise the workflow
   cluster against their own PostgreSQL service. Local storage configuration,
   lifecycle, off-loop and PostgreSQL validation tests passed 43 cases;
   ten require the hosted database. The two existing extension suites passed
   200 cases with the local file-sync shim. On the unmodified disk one manual
   scheduler tick admitted five of eight expected jobs during the combined
   run. The isolated case passed on both the preceding and candidate trees.
   A second normal-disk selection passed 389 of 390 cases. Two ticks did
   not yet admit the healthy job after restart, while all eight frozen slots
   survived. This isolated case also passed on both trees. With the local
   sync shim, all 390 passed. Hosted CI runs on an ordinary filesystem.
   Gateway startup verifies the operator's provisioner environment before
   creating a sandbox. Invalid create requests originally echoed all supplied
   environment values in a 422, including when a different field was missing.
   Two regression cases reproduced this. The corrected provisioner and TLS
   selections passed 125 cases. Configuration, doctor and wizard checks passed
   275 cases, scheduling checks passed 334 and the Gateway startup, runtime,
   extension admission and TUI selection passed 254 with two skips.
   Independent review verified that each branch ancestor belongs to the requested
   thread and checkpoint namespace. A copy with an unknown imported-history
   boundary cannot contribute memory. A complete graph step and a delivered
   file share the same run identity, and incomplete subagent writes keep the
   evidence partial. The 278-case evidence and event selection passed with
   37 optional skips. Seven Gateway suites passed 365 cases with 34 skips.
   Direct sandbox callers retain typed capacity failures. Tool messages let
   users retry after a valid interval and stop model retries. The offline
   benchmark selection passed 412 cases with one skip. All five changed public
   skills passed the existing review policy. The product suite passed 3,792
   cases before the final schedule-editor regressions were added. The 45
   schedule checks cover subsecond precision and retention of the original
   offset during the repeated hour at the end of daylight saving time.
   Independent branch tests passed 22 cases, including cleanup when owner
   lookup fails after files were published.
5. **Deployment and product changes (rows 217–325).** [PR #687](https://github.com/altakleos/hartmesh/pull/687)
   integrates upstream parent `0f270dfc5b21a66f8489ceffd23da658195da226` and the reference
   frontend tree is `91f870b9602e7510432caf2eb301e7dead07206b`.
   The Helm upgrade, credentials, names, mounts and ingress checks passed 28
   cases locally. Two volume-reopen cases and the single-host Compose database
   permission check require hosted Docker. Short dotted or numeric-leading
   release names use a DNS-safe hashed Service name while the installed
   credential Secret keeps its original name.
   Provisioner rollback and orphan cleanup require the Pod's identity and
   resource version. Only canonical sandbox Pods are eligible. Kubernetes
   failures expose a fixed error category or HTTP status. Four failing
   regressions passed after the correction, as did the full 158-case
   provisioner and Kubernetes TLS selection. Independent review found two
   more cases where a new or adopted Pod could report Running without a UID.
   Both now require a confirmed identity. All 261 provisioner tests passed on
   normal disk. Three failing Compose diagnostics
   reproduced credential exposure. All 30 mocked launcher cases passed after
   removing raw dotenv diagnostics.
   The checked-in examples supply 18 documentation manifests with validated
   optional icons and categories. The upstream-only postmortem example and
   marketing gallery remain outside the installed HartMesh catalog. SQLite's
   optimized search projection now supplies the stored owner to identify
   legacy default-user TUI threads without rewriting named-agent routes.
   The workspace-search, extension registry, retrieval and TUI selections
   passed 151 cases with the file-sync test shim and two PostgreSQL skips.
   A late writer could replace a peer's newer message index both on first
   publication and on update. The SQL transaction now compares the observed
   owner/thread revision before replacing any documents.
   The workspace snapshot selection passed 55 cases, including link retargets
   and bounded text capture. Wizard, support bundle and CI contract checks
   passed 246 cases, and 39 mocked production log and selection checks passed.
   Independent review covered the provider-specific subagent skill views,
   managed workspaces and current grants on repeated slash-skill activation.
   Local checks passed 1,471 provider/workspace cases, 1,322 file and search
   cases and 883 public-skill cases, with 2, 16 and 3 conditional skips.
   All seven changed public skill packages passed the repository policy using
   the two existing trusted skill-creator subprocess waivers. The runtime
   selection passed 2,021 cases with 121 skips. A separate Console, thread
   usage and feature selection passed 75 with ten skips. All 23 blocking-I/O
   router tests passed, including off-loop pricing reads with a mock SQLite
   session. The final product unit suite passed 3,850 tests across 396 files.
   Eight Chromium scenarios verified mobile/resized artifact panels, opaque
   HTML previews, chat reconnection, browser notifications and sidecar chat
   visibility. Eighty-two focused product cases covered the final UI changes.
   The full five affected browser specs passed all 27 cases at their existing
   deadlines after their sidecar fixture served the terminal stream when the
   client reconnected. Product lint and TypeScript passed.
   For the selected configuration, shared support bundles and their optional
   doctor output retain useful file, section and syntax locations without
   quoting raw malformed values. All 343 support, doctor and encoding cases
   passed independently. Backend lint and formatting passed for 4,728 files.
   The extracted WebSocket checks passed the existing account, sign-on-only,
   setup and managed-conversation tests, including signed session tokens.
   That selection passed 87 cases with 16 optional database skips.
   Full and ranged reads exercise OpenSandbox's file client and AIO's byte
   stream. Tests cover interrupted downloads, invalid UTF-8, literal error
   text, safe diagnostics and the full-file hash after a ranged read. The
   combined provider, read-before-write and file-read suites passed 703 cases.
   Independent reviewers traced participant removal across the live wait,
   durable run lookup and checkpoint read. Both wait endpoints now recheck
   access before returning a reply or fallback status. Ten HTTP timing cases
   passed on SQLite, along with 161 SDK, disconnect and idempotency cases.
   The Console HTTP fixture now creates the same batch tables as the existing
   migration. It charges a batch item and a run to their actor and confirms
   that losing access to the conversation removes both from the actor's
   totals. The related selections passed 123 cases with 46 conditional skips.

## Subsequent adoptions

- **Conversation file storage (row 295, HartMesh .97).** Ordinary directory
  names distinguish IDs across case-insensitive filesystems. Logical IDs remain
  in URLs and checkpoints. The offline upgrade checks ownership before moving
  files and run history. Managed Spaces retain the case-sensitive ext4 layout.
  See the [upgrade procedure](../../backend/docs/THREAD_STORAGE_UPGRADE.md).
- **Compose sandbox recovery (row 314, HartMesh .98).** Adapted the
  distinction between an uncertain command receipt and a confirmed lost
  container to HartMesh's ordinary conversation leases and synth resident
  attachments. Later work requires current storage and ownership checks.
  Commands with uncertain outcomes are never resubmitted by recovery.
- **Queued chat attachments (row 200, HartMesh .99).** Ported file selection
  into the product composer. Each queued follow-up carries its own files
  through ordinary conversation storage or the synth conversation's Home.
  The Gateway rechecks authority and records delivery against the child run.
  Interactive synth turns expose Queue to their requester. Steer stays textual
  and retains its ordinary-chat scope.
- **Edited turns with network approval (row 43, HartMesh .100).** HartMesh
  ends the edited run at the sandbox consent card. The card and replacement
  survive refresh. The answer starts a separate turn under the sender’s current
  authority and can continue the conversation once.
- **Historical changelog links (row 116, HartMesh .101).** Both changelogs point
  the seven affected historical references to the same full DeerFlow commit
  SHAs. The historical entries retain their wording and reference labels.

## Earlier decisions revisited

The November 16 record was subsequently updated for the scoped Shared
conversation, Home import, Chats search and Office preview implementations.
Those product contracts apply to related upstream fixes. Public unauthenticated
share/fork routes and automatic model-initiated cross-thread transfers still
require an authorized destination and exact delivered-file receipts. Existing
human-selected imports remain subject to current access checks.
Approval pause/resume must participate in Work settlement and reauthorize the
account and instance on continuation. Managed integration credentials retain
their per-user grants and revocation on active runs. Sandbox and memory changes
must respect instance ownership and portable storage. Each affected row names
the compatibility requirement or dependent capability.

## Source decisions

| Position | Upstream commit | Disposition | Intent, compatibility or dependency |
| ---: | --- | --- | --- |
| 1 | `dce29565c` | Adopt | Build the Tavily search and fetch TLS clients off the event loop. Close a newly constructed client even if the caller is cancelled while its worker thread is running. |
| 2 | `4167e2b55` | Adopt | Validate persisted runtime-event preferences as a mapping of real booleans before delivering notifications. Malformed or truthy string values must not opt users in. |
| 3 | `3d5e36013` | Adapt | Offload construction of first-party business HTTP clients. Upstream shields construction before entering the cleanup block, so cancellation can leak a client. Drain construction and close the owned client, preserving caller ownership of injected clients. |
| 4 | `557161c47` | Adapt | Add deploy/helm to Helm triage matching in the existing HartMesh workflow. Its existing event trust and label rules have diverged. |
| 5 | `4cd47819a` | Adapt | Move live config reads in eight router modules off-loop. Retain HartMesh storage decorators, effective-owner resolution, and explicit sandbox lease acquisition in the artifact route. |
| 6 | `13edf25b8` | Adapt | Fence memory event IDs, writes and duplicate END under the stream generation's condition. When orphan recovery retries, distinguish unknown retention state, expired stream and active producer. Preserve HartMesh's cleanup queue and fallback on unavailable retry support. |
| 7 | `1e5547214` | Adapt | Validate externally supplied graph mutation node names before compilation while keeping the empty-name fallback and existing protected checkpoint state. The private LangGraph constants require parity tests against the locked builder. |
| 8 | `d59738649` | Adapt | Port task cancellation cache changes to frontend-hm. Cancel only exact list/detail keys, pass AbortSignal through fetch, and keep unrelated task views and error rollback intact. |
| 9 | `39788402e` | Adapt | Guard launch-failure and requeue writes under the existing parent/row lock using both lease owner and attempt_count. A worker identity can be reused by a later claim. Preserve HartMesh's cancellation/recovery paths. |
| 10 | `209255a87` | Adapt | Carry the soupsieve 4.0 lock change into HartMesh's existing backend lock; retain its extra packages and normalized product versions. |
| 11 | `f95d4f635` | Adapt | Map mode mismatch to 409 and unavailable reconfiguration to 503 in all run preparation endpoints without revealing or probing another principal's checkpoints. |
| 12 | `1cd1a8ac6` | Adopt | Use fullmatch for a blob kind. The previous anchored expression accepted a trailing newline as part of a storage identifier. |
| 13 | `16c8e01a9` | Adapt | Update dnspython through the HartMesh backend lock and check the resolver-related tests; preserve other fork pins. |
| 14 | `c87e238dd` | Adapt | Port passage-range capture, quoting, review and apply into frontend-hm sidecar. Existing write grants, immutable artifacts and conflict/version checks must still govern persistence of edits. |
| 15 | `c2b29f118` | Adopt | Decode the full Gemini image before replacing an existing output. Invalid image bytes or failed decoding must leave the previous image readable. |
| 16 | `3751eb8da` | Adapt | Extend the public extension ABI with backward-compatible stop detail from the final persisted state. Include only metadata approved for trusted extensions and preserve HartMesh delivery/evidence privacy and package versions. |
| 17 | `f32570d53` | Adopt | Allow explicit resource limits and requests for OpenSandbox. Keep existing defaults, reject unsupported resource values and test config-to-SDK mapping. |
| 18 | `2cc30714c` | Adapt | Translate only the concurrent unique-email violation to the existing 400 error. Preserve unrelated database errors, managed account controls and session revocation. |
| 19 | `b6515b141` | Adopt | Reject conflicting archive trees (file as ancestor, colliding entries) before extraction. Preserve existing owner-scoped custom-skill installation, size and entry checks. |
| 20 | `c18df580f` | Defer | Unattended extension recovery permits execution after the interactive owner session has ended. Retain session-authorized recovery until revocation, re-authorization and uncertain-admission reconciliation are integrated into the opt-in host path. |
| 21 | `32dafbe2f` | Adopt | Add the opt-in Pi ACP configuration under the existing backend selection model. Enabling a binary must still require operator configuration and existing sandbox rules. |
| 22 | `524f60494` | Adopt | Scrub bearer tokens, authentication URLs and other credentials from scheduler IM error text before publication. |
| 23 | `fdb9deab6` | Adapt | Publish a scheduled-goal cleanup failure once the terminal state has been persisted. Retain local ownership-loss and stale-lease guards to avoid contradicting the durable outcome. |
| 24 | `5426576fa` | Adopt | When one tool crosses a repetition limit, execute calls from the batch that remain eligible. Preserve each call ID and deterministic error responses for excluded calls. |
| 25 | `ec3f3d4d2` | Adopt | Sanitize message identifiers before interpolating them in regeneration warnings so untrusted line breaks cannot create additional entries. |
| 26 | `a50663c2f` | Adapt | Reject colon characters during upload filename normalization. IM adapters first translate display-name colons to underscores and validate that result. Keep owner-scoped path and collision checks. |
| 27 | `8d60bef1b` | Already provided | HartMesh's test policy and adaptive/partitioned CI already serve this purpose. The upstream fixed six-shard configuration conflicts with the fork's measured gate and its local qualification rules. |
| 28 | `340822f2c` | Adopt | Compare complete channel-to-version mappings so permutations across channel identities cannot mistakenly compare equal. |
| 29 | `df544f126` | Defer | The blanket 32-suite deletion and nine rewrites use upstream-only uniqueness analysis. HartMesh test IDs/direct CI selections and additional behavior must be compared individually before removing coverage. |
| 30 | `39fa6447e` | Adopt | Normalize line breaks in the provider-reported OIDC callback error before logging; do not include raw sensitive callback parameters. |
| 31 | `8547666a3` | Adopt | Add the explicitly configured DeepSeek web search provider under the existing search interface. Preserve provider selection, bounded snippets, URL restrictions and credential handling. |
| 32 | `5d69e6e21` | Adapt | Map a race between owning a thread and moving its now-deleted row to 404. Include the existing owner/project predicates and avoid leaking either resource's existence. |
| 33 | `e0cccd6b3` | Defer | Boxd bootstraps and copies outputs through global user-data paths. Managed reads and publication require an operation-scoped storage capability. Revisit after the provider can use it. |
| 34 | `778dbe456` | Defer | The proposed durable coordination tables and ordering contract are dependencies of a separate worker execution model. Reconcile the migration graph, current principal and existing Work/instance state machine before activation. |
| 35 | `ccc1d1ea1` | Defer | The upstream project attachment composer is absent from the product. Ordinary HartMesh file attachments use a separate implementation. Revisit this browser-storage fix with the project UI. |
| 36 | `6b463d1f1` | Adapt | Keep user data directories searchable while preserving sandbox boundary checks and exclusion of genuine repository noise. Include managed workspace search offsets/globs. |
| 37 | `25a744a99` | Adapt | Use observed progress and per-run todo states when detecting loops. Preserve bounded retries, terminal/blocked semantics, and HartMesh's own continuation and work-state rules. |
| 38 | `c9ecf577c` | Adopt | Render rollingUpdate only for a RollingUpdate Helm strategy; Kubernetes rejects a Recreate deployment carrying that field. |
| 39 | `90ca57e97` | Adopt | Summarize non-text MCP errors by media type/count rather than decoding/logging binary payloads. |
| 40 | `585abb979` | Adapt | Validate external delegation state at the write boundary while preserving trusted server-managed delegation/provenance fields. Client input must never grant a delegation. |
| 41 | `3b1578fd9` | Defer | Upstream's 57-to-eight test reshuffle changes test paths used by HartMesh selectors and contract checks. Re-home individual tests only after proving selector and fork-only coverage parity. |
| 42 | `dab27449b` | Adapt | Replace wall-clock sleeps and uncooperative test processes with release signals or fast controlled exits. Preserve actual timeout, SIGTERM and escalation coverage in affected HartMesh tests. |
| 43 | `5991ab936` | Defer | This edit replay depends on upstream's waiting_for_input run state and approval/resume model. Revisit with the fork's pause, approval authorization, cancellation and rollback semantics together. |
| 44 | `b4b489d7f` | Adapt | Support individual Helm image tag overrides while retaining the validated chart appVersion fallback and HartMesh's independent distribution/image settings. |
| 45 | `50d04ddf7` | Defer | Managed coordination workers require the durable coordination state from 778dbe456. Do not expose the second scheduler/router without admission, sandbox ownership, revocation, recovery and deduplicated output integration. |
| 46 | `a96c9c031` | Adopt | Report concrete find-skills installer failure and exit information. Keep installation opt-in and avoid credential-bearing arguments in user-facing diagnostics. |
| 47 | `018a8d814` | Adapt | Represent provider exit_code in sandbox command results and consume it in bash-tool status. Preserve unknown exit status on backends unable to supply it and existing owner/lease checks. |
| 48 | `0ed574383` | Adapt | Reject malformed artifact lists at external state input. Preserve the separation between client-supplied paths and server-approved/presented artifacts. |
| 49 | `047805137` | Defer | Three suite deletions are justified only for upstream's tested tree; verify each mutation and fork-selected gate before removing HartMesh tests. |
| 50 | `a0c3968f2` | Adapt | Claim the channel failure reply before releasing its dedupe key. Keep HartMesh Telegram persistence/receipt ownership, retry safety and existing secret-safe message formatting. |
| 51 | `5bb4da91e` | Adapt | Run offline benchmark scripts in a separately selected, mandatory PR gate job. Include application and harness changes and the fork’s split benchmark suites. Keep sixteen core shards and main-push qualification. |
| 52 | `8113420c8` | Adapt | Generate titles after a real complete exchange, ignoring queued hints/control events and keeping HartMesh title overrides and thread access. |
| 53 | `92d884b6d` | Adopt | Replace the dead framework documentation URL in the guide while preserving HartMesh-specific middleware references. |
| 54 | `e3edd0511` | Defer | The 76-file upstream test deletion spans fork-owned regressions and named CI suites. Retain these until per-file behavior, gate selectors and replacement evidence have been audited. |
| 55 | `271f6e9ad` | Adopt | Match the todo reminder's terminal status list to the completion guard so an already accounted-for terminal item cannot request more work. |
| 56 | `c4ba92114` | Defer | Generic per-user remote MCP OAuth proposes a separate credential model, callback and migration. HartMesh has managed company and personal Connections authorities and current-grant checks. Reconcile encrypted token ownership, callbacks, sender and revocation before supporting additional remote servers. |
| 57 | `715d50851` | Adapt | Qualify optional OpenSandbox SDK 1.2.1 with its real client over a local test transport. Exercise creation, owner metadata, resource settings, bootstrap, renewal and destruction. |
| 58 | `1bd99c5ad` | Adopt | Keep native DeepSeek cache-hit counters even when a generic usage envelope is present. Preserve current provider routing and pricing metadata. |
| 59 | `6addd93d3` | Adapt | Explain the deployed HartMesh workspace URL using its published nginx address/port and operator override. Avoid copying upstream addresses over HartMesh defaults. |
| 60 | `8a6eb9c89` | Adopt | Restore queued hints if a model attempt returns empty and retries, consuming each only once after useful model output. |
| 61 | `477c8e04e` | Adopt | Remove unsupported image Markdown in Feishu card text without stripping literals inside code, preventing repeated update failure. |
| 62 | `ec2c881c6` | Adopt | Handle a closed stdout pipe also at final flush of short TUI print results. Suppress only broken pipe behavior. |
| 63 | `cd518c347` | Adapt | Exclude fallback evidence inherited from a previous checkpoint when deciding the current run outcome. Preserve local verified-delivery failures, ownership loss and rollback. |
| 64 | `649963148` | Defer | Upstream downgrades missing artifacts to an advisory for all non-Goal runs. HartMesh worker validates run-bound presented files and enforces verified output deliveries outside Goal mode. Preserve that contract. |
| 65 | `7afb74999` | Adopt | Validate provider video download destinations on every applicable fetch and avoid forwarding provider credentials through arbitrary redirects. |
| 66 | `62b7009f5` | Already provided | The product package and lockfile already resolve Next.js 16.4.5. Advance the upstream reference. |
| 67 | `9337f5b03` | Already provided | HartMesh already classifies backend/frontend impact in its trusted gate and resolves checks for unaffected scopes. Keep native, Compose, lockfile and fork-specific dependencies in that classifier. |
| 68 | `b41bd8b2e` | Adopt | Share bounded rate-limit cooldowns only among explicitly grouped quota peers. Avoid retaining or reporting credentials in bucket names or logs. |
| 69 | `40ef4f6ac` | Adapt | Check public target URLs before calling hosted web readers. Retain existing exceptions only for separately configured operator-owned endpoints and never disclose private input URLs to a hosted reader. |
| 70 | `2abcfa425` | Adopt | Honor user-specified search-glob data paths while preserving implicit exclusions for general repository sweeps and sandbox traversal controls. |
| 71 | `57cc925e5` | Adapt | Scan archive text independently of filename extension using bounded binary/text detection. Preserve HartMesh's trusted-base skill waivers, blockers, limits and custom-skill policies. |
| 72 | `8f1a6cddf` | Adapt | Use wcmatch 11.2. E2B 2.30.0 requires wcmatch below 11, so take E2B 2.64.0 and its transport dependencies at upstream versions. |
| 73 | `db55b1322` | Defer | The optional postmortem example reads sealed runtime evidence. Integrate with current caller entitlements, evidence redaction and extension ABI first, especially for shared Work and instance runs. |
| 74 | `317ced803` | Adopt | Follow same-origin MiniMax API redirects only after checking each destination, credential scope, protocol and bounded redirect count. |
| 75 | `9e85b2f36` | Already provided | HartMesh continued_conversations._seed writes server-owned SHARED_HISTORY_KEY on copied turns. Both the passive memory middleware and summarization hook filter it; test_shared_history_memory.py covers forged and imported markers. Upstream public-token share imports remain deferred. |
| 76 | `088189683` | Adopt | Redact inline base64 from MCP tool error strings before exposing errors; combine with binary error handling from 90ca57e97. |
| 77 | `6b1680c8d` | Already provided | The optional model-initiated shared-handoff tool and its upstream-only test case are absent. Keep the ordinary managed output-delivery fixture active on every supported platform. |
| 78 | `d834188dc` | Adopt | Rebuild the DeerMem index only from the owner's intended memory buckets so auxiliary files cannot become facts. |
| 79 | `7810b807f` | Adopt | Validate generated skill directory names and package only regular files. Preserve symlink/traversal protections and deterministic packaging. |
| 80 | `2c98fe40d` | Adopt | Split long Discord code blocks while preserving balanced fences and platform message limits, including long lines and surrounding text. |
| 81 | `702dd69c5` | Adapt | Update opentelemetry-api through the HartMesh lock; preserve integration packages and their resolver compatibility. |
| 82 | `900d1b65e` | Adopt | Return a validation error on a schedule timestamp whose timezone conversion would overflow the UTC range. |
| 83 | `dccb16383` | Adapt | Start execution timeout on actual subagent admission. Keep queue deadlines separate and preserve HartMesh cancellation, resource cleanup and deadline propagation. |
| 84 | `ee72fe281` | Adapt | Port the accessible sidecar send label to the product locales, including fallback/locale parity, in frontend-hm. |
| 85 | `5eb78f653` | Adapt | HartMesh already supports local browser speech recognition via core/voice-input. Add optional configured-service dictation only through authenticated, size-limited audio processing, preserving fallback, language and user-confirmed composition. |
| 86 | `0ebf8ce7b` | Defer | The artifact import writer check applies to upstream share_fork.py and its public-copy flow, absent in HartMesh. Preserve fail-closed non-POSIX behavior when adopting that flow. |
| 87 | `1c286b933` | Adapt | HartMesh already restores artifacts and todos on the history head. Filter malformed todo entries and preserve an explicit empty list. Keep the managed artifact projection and owner-scoped messages. |
| 88 | `3de205c5c` | Adopt | Validate all provider-returned image download URLs before fetching them, protecting credentials and existing local output preservation. |
| 89 | `e09cd88c2` | Adopt | Honor escaped backslash parity when splitting DingTalk table cells, preserving literal separator examples. |
| 90 | `6f9d6cd7c` | Defer | Remote skill publication can replace the projection under another live holder of the same physical sandbox. User and thread keys do not establish that holder’s lifetime and current grants. Revisit with holder-scoped replacement and revocation. |
| 91 | `559c2ccc9` | Adapt | Update demo startup instructions to the appropriate HartMesh checkout/compose paths while preserving runtime config requirements for non-static deployments. |
| 92 | `9809784e9` | Adapt | Apply named-agent tool groups in the embedded client without relaxing instance authorization, principal resolution or sandbox restrictions. |
| 93 | `9ba9bfad4` | Adopt | Reject a compaction summary with a provider length cap; retain the original transcript and avoid committing truncated memory. |
| 94 | `f95d77f96` | Adopt | Protect multi-backtick inline code while sanitizing Feishu markdown so literal examples survive. |
| 95 | `731453553` | Adopt | Bound disconnected MCP cleanup and release resources in their owning task; do not cancel unrelated shared or per-user sessions. |
| 96 | `8744c9c9a` | Adapt | Offer keyless Rapid-MLX as an explicit operator wizard choice with the correct local endpoint and no fabricated key. Preserve HartMesh setup defaults. |
| 97 | `7b84fd099` | Adapt | Allow the configured OpenViking write-failure policy to handle a refusal; verify non-owners never actually write under either soft-fail or strict modes. |
| 98 | `b6b0be211` | Adopt | Translate only the OpenSandbox provider's missing-file result to FileNotFoundError. Preserve authorization, transport, lease/renewal and other operational failures. |
| 99 | `aa7834975` | Adapt | Follow before-cursor history in the inner saver using the authorized thread/checkpoint scope. Preserve API ordering and deny unauthorized history access. |
| 100 | `a9b5dd80f` | Adopt | Bound DeerMem's parsed-document cache and invalidate on content signature changes while preserving owner separation. |
| 101 | `d322e88f2` | Adapt | Authenticate smoke tests with an explicitly configured disposable test account and a scoped cookie jar. Keep credentials out of logs; retain coverage for disabled authentication. |
| 102 | `e9d481e9f` | Defer | The postmortem workspace page depends on the authorized sealed-evidence extension from db55b1322. A future product page belongs in frontend-hm, scoped to runs readable by the current user. |
| 103 | `53e6042c2` | Adopt | Recognize multi-backtick inline code fences in DingTalk transformations without disturbing literal examples. |
| 104 | `ee54c9630` | Adapt | Separate trusted webhook admission from credentials used later by GitHub tools. Preserve HartMesh trigger actor/owner checks and the connection grant required to perform actions. |
| 105 | `9bd2bfa85` | Adapt | Acquire the SQLite lock for ordered run input appends without changing the run's status timestamp. Keep input dedupe, ordering and existing admission fences. |
| 106 | `25a59aa5c` | Adapt | Build the cwd prefix for the actual provider shell, including Windows cmd/PowerShell escaping. Preserve sandbox path validation and command context. |
| 107 | `29c5a1d7d` | Adopt | Retain recaptured archive batches in canonical checkpoint order, even when an older batch is recaptured after a newer one. |
| 108 | `1dafd8a3b` | Adapt | Delegate composed delta-history ordering to the inner checkpointer and version Redis cache keys. Verify sync/async cursor parity and current principal-scoped read/invalidation. |
| 109 | `eb48cde89` | Adapt | Fence the thread-status UPDATE by the expected owner, even if an earlier read found the same owner. Preserve HartMesh's additional lifecycle guards. |
| 110 | `917fc4599` | Adapt | Carry the injected skill store through prompt, middleware and sandbox projection. Validate both store owner and mount root and keep per-user managed integration projections. |
| 111 | `0ee78e1ea` | Adopt | Assign occurrence-stable synthetic IDs before todo tool dispatch. Keep both raw provider calls and normalized calls paired across retries. |
| 112 | `d8d159f83` | Adapt | Document local and isolated sandbox choices in the translated README using the actual HartMesh deployment defaults. |
| 113 | `096210709` | Adapt | The optional Agent Teams PostgreSQL backend adds single-worker ownership, restart and artifact reconciliation. Keep the HartMesh example's own run/frozen-admission contracts and credential handling. Check both stores. |
| 114 | `d6f1c1d0b` | Adopt | Regenerate one marked todo reminder from live state after an edit, escape user-controlled text and preserve other application messages. |
| 115 | `4bd3c4c6a` | Adapt | Expose Jina's received HTTP status as typed tool metadata, including after truncation. Keep provider response bodies out of terminal errors. Successful content and the existing retry, budget and URL-validation rules remain available. |
| 116 | `a02099ca1` | Adapt | The pinned frontend documentation carries the commit permalinks. Leave HartMesh's historical release notes in place. The same seven link repairs in the two changelogs can accompany release preparation. |
| 117 | `b4eb44f06` | Defer | Parking a Boxd machine after the final claim depends on row 33. Qualify it together with managed storage and holder-scoped release. |
| 118 | `30cdd2a7b` | Adapt | Add Redis Cluster ownership topology and same-slot operations as an opt-in. Preserve scoped sandbox ownership and cleanup and ensure failed cluster startup closes acquired clients. |
| 119 | `43e6225c0` | Adopt | Filter malformed stored artifact rows before durable-context presentation, keep valid rows and their bounded count. Only present rows that pass HartMesh output authority. |
| 120 | `17b8921ee` | Adapt | The local-file provider keeps its explicit operator opt-in for a trusted ordinary workflow. Refuse a host shell handle in managed instance runs before dispatch, including when the operator enabled ordinary host execution. Preserve isolated container shells, existing authorization and shell regression tests. |
| 121 | `ae5319792` | Adopt | Parse each Markdown table delimiter cell for DingTalk and leave fenced or malformed tables alone. |
| 122 | `e2b3f8542` | Adapt | Search archived thread history from the latest matching checkpoint when requested. Keep role filters, owner scope and exact checkpoint order for recaptured messages. |
| 123 | `b504fe880` | Defer | Issuing new PAT agent/schedule/admin-subagent management permissions expands HartMesh's deliberately narrow route/scope allowlist. Requires resource-level grants and revocation coverage through every admitted configuration route. |
| 124 | `81288bfca` | Adapt | Add the local development configuration reference with HartMesh's actual setup commands. |
| 125 | `76a47652f` | Adopt | Treat missing todo status as pending when inspecting live run status without returning message content. |
| 126 | `003f1576d` | Adopt | Remove the unused channel-connection repository close method after confirming no fork caller owns it. Keep runtime database shutdown with its owner. |
| 127 | `0877d9d4c` | Defer | Starting/recovering autonomous coordination workers requires its own durable grants, task ledger and authoritative run admission. The generic upstream recovery loop does not implement HartMesh synth access, revocation or settlement. Keep routes, lifespan hooks and 0059 together with the coordination decision. |
| 128 | `1e72197a5` | Adapt | Use the cheaper chat iterator path only for the client's own stream implementation, retaining values serialization for caller-overridden or wrapped streams. |
| 129 | `b7d1c577e` | Adopt | Resolve the configured ACP executable against its operator environment before subprocess launch. Keep transport output sanitized and drain verbose stderr. |
| 130 | `707640978` | Adapt | Re-read the persisted owner for initial schedule binding and each later action. Apply HartMesh’s shared off-loop account refusal for disabled or released accounts and local accounts made inert by sign-on-only mode. Retain token version, setup, role and explicit auth-disabled-mode checks. |
| 131 | `e212596a0` | Adapt | Apply named-agent model profiles in the embedded client using the effective configured model for the tool chain. Preserve caller overrides and runtime scope. |
| 132 | `6cefec0c9` | Adopt | A terminal OpenSandbox failure may retire only the instance whose callback fired, never a replacement for the same thread. |
| 133 | `12ca6379a` | Adapt | Translate local-file mode guidance after the local shell policy change and match the actual product defaults. |
| 134 | `ecfe8264e` | Adopt | Read the SQLite subagent-history inventory through one read-only snapshot and report unknown checkpoint namespaces separately. Operator diagnostic only. |
| 135 | `b66914424` | Adopt | Record and pass selected AIO service flags in the sandbox benchmark, retaining separate legacy and configured measurements. Keep HartMesh CI-only Docker qualification. |
| 136 | `7287c7945` | Adopt | Respect Slack Retry-After up to the allowed budget, retaining exponential backoff and bounded attempts. Later attachment-upload retries share this policy. |
| 137 | `ea1872e42` | Adapt | Remove the shadowed scheduled-task delete implementation. Preserve the effective guarded cancellation transaction and any HartMesh lease checks. |
| 138 | `0c1e2119d` | Adopt | Release idle per-thread event-store locks while keeping a shared lock alive through waiter handoff. |
| 139 | `0926db9c0` | Adapt | Validate the skill rollback history index strictly so booleans cannot select numeric entries. Preserve per-user mutation grants. |
| 140 | `cd9fbf296` | Adapt | Keep Feishu topics and card continuations on their actual channel-connection alias and sender identity. Keep Telegram bindings and authenticated HartMesh channel admission intact. |
| 141 | `fc0d4bd7b` | Adopt | Use stable output and preserved source digest for loop detection, ignoring per-call block identifiers without equating different outputs. |
| 142 | `b5e9999b1` | Adopt | Skip stored artifact entries without a valid handle and normalize malformed consumed_by metadata when marking use. Depends on the artifact-registry presentation fix. |
| 143 | `e59f35665` | Adapt | HartMesh filters SHARED_HISTORY_KEY when enqueuing memory. Preserve that marker during branch, compaction and private continuation and inspect restatements. Upstream's separate share-fork router and metadata cannot supply authority for HartMesh snapshots. |
| 144 | `9982c9199` | Defer | The veFaaS provider restores files from legacy thread directories and exports the default account’s private skills to shared storage. Its snapshots lack HartMesh's managed Home, Space and per-run grants. Qualify storage binding, revocation and snapshot teardown before offering it. |
| 145 | `6763d2ace` | Adapt | Convert MCP images into a supported text-only request view when the model lacks image support. Preserve original tool messages, raw receipts, output delivery and transport-specific formatting. |
| 146 | `f81d1633a` | Defer | Persisting run settings for coordination workers depends on the deferred task/grant store and 0060 migration. Retain authoritative settings on HartMesh admissions. |
| 147 | `fa20a53fa` | Adapt | Set the write_file output budget using the resolved model in the embedded client. Depends on named-agent model profiles. |
| 148 | `624a64a15` | Adopt | Map host paths in local grep output to virtual workspace/skill paths before shortening lines. Preserve filename punctuation. |
| 149 | `fc2b5b257` | Adapt | Walk linked checkpoint ancestry for edit/regenerate with a deadline, refuse sibling checkpoints and surface timeout. Keep HartMesh member/access checks, branch fencing and original-run receipts. |
| 150 | `4a763bfd7` | Adapt | Document nginx forwarding of LangGraph URLs against HartMesh's real public and internal paths. |
| 151 | `b8e03f71d` | Adopt | Offload unexpected sandbox initialization error sanitization and drain it on cancellation. Preserve structured error responses. |
| 152 | `178edb472` | Adapt | Scope OpenViking configuration, credential pools and session IDs to authenticated users/tenants and preserve legacy sessions. Fail closed when tenant credentials are absent and retain HartMesh memory ownership. |
| 153 | `ec189ccd2` | Adopt | Update the OpenSandbox benchmark adapter to pass the instance object needed for stale-callback fencing. |
| 154 | `efc98f116` | Adapt | Represent structured-only stdio MCP results as usable tool content while keeping raw artifacts and existing output limits. |
| 155 | `b5e19e03a` | Adopt | Expose a configurable positive output cap and visible truncation notice for optional Crawl4AI web fetch. |
| 156 | `6f5e24b50` | Adapt | Validate and forward bounded operator sandbox environment to provisioned Pods. Keep reserved capacity keys and broker-only host credentials out of user environment, preserve existing mount checks and slim profile flags. |
| 157 | `336b3d352` | Adapt | Point deployment guidance at the actual checkout-relative configuration and runtime paths. |
| 158 | `3a2ebca71` | Adopt | Preserve links and code-block boundaries when converting Feishu rich-text posts. |
| 159 | `8d6e774de` | Adapt | Allow multipart overhead on applicable nginx routes while retaining the application byte limit. Keep existing WebSocket priority, managed uploads and nginx variants in sync. |
| 160 | `4223e0710` | Adapt | Reclaim idle projection locks after the last operation or waiter, including an exception. Preserve thread/account isolation and existing file locks. |
| 161 | `c76d54a31` | Adapt | Use the published nginx port for operators checking readiness. Keep internal Gateway checks where the ingress is intentionally unavailable. |
| 162 | `339bd42e2` | Defer | The startup warning advertises enabling the upstream hitl_approval runtime. HartMesh uses separate authenticated approval and continuation contracts. Its own diagnostics must refer to available policy. |
| 163 | `b2061d848` | Adapt | Accept recursion-limit completion only when the terminal checkpoint belongs to this run, then drain cleanup and report the correct journal outcome. Preserve Goal evidence, Work capture and settlement fences. |
| 164 | `adba51688` | Defer | Atomic coordination decisions require the deferred coordinator/grant runtime, database ledger, recovery and 0061 migration. The dispatch route must be integrated with HartMesh cost, ownership and approval contracts before exposure. |
| 165 | `126ad9dc3` | Adopt | Skip compaction when the operator's summary template cannot render. Preserve state and report the exception type without the template or message text. |
| 166 | `cccadd172` | Adapt | Point local SSO examples to the nginx entry point and keep the configured external callback origin. |
| 167 | `2629c0bb7` | Adopt | Select the operator-configured ACP model through the agent protocol before the first prompt. |
| 168 | `1e19560e0` | Adapt | Run quickstart shell checks from the cloned repository. Keep the product's quickstart links and commands. |
| 169 | `5398a584c` | Adopt | Repair the image generation command's shell line continuation. |
| 170 | `5d9ee09df` | Adapt | Only retry event appends whose store proves no commit. Confirm rollback boundaries for both DB and JSONL and preserve existing producer-close ordering, delivery evidence and HartMesh capture fences. |
| 171 | `7643ca045` | Adapt | Use the same owner-scoped cross-process mutation lock for skill_manage and Gateway routes. Keep authority checks and content rescans before writes, and avoid a deployment-wide lock for private mutations. |
| 172 | `ee527cd39` | Adopt | Reject an empty video provider download before replacing an existing output. |
| 173 | `5d2f9014c` | Adapt | Port translated accessible names for send and stop to frontend-hm with all its supported language fallbacks. |
| 174 | `6e3746e04` | Adopt | Cancel the rest of a running AIO shell command and its child work within the command's owned execution context. Preserve other active sessions. |
| 175 | `72ca21dd4` | Adapt | Resolve embedded-client reasoning effort from configured defaults, saved agent settings and explicit overrides with the proper precedence. |
| 176 | `f56fb962d` | Defer | The OpenSandbox lazy-creation and reuse change depends on the shared mutable skill projection deferred in row 90. Active runs require independent, revocable views. Replacement fencing and atomic capacity remain independently eligible in rows 132 and 187. |
| 177 | `f9b7598fd` | Adapt | Support optional CPU/memory requests/limits for sandbox Pods after schema validation. Preserve existing resource defaults, broker-only mounts and request validation. |
| 178 | `882063d83` | Defer | Prewarming, snapshots, resume and image precaching depend on row 144. A reusable cloud snapshot needs a proven storage owner and bounded lifetime before it can be restored for another execution. |
| 179 | `5f964ba2f` | Adopt | Fold line breaks in project names and summaries so shelf entries stay on one line. |
| 180 | `526864b47` | Defer | This adds a second mutable credential authority and admin route for named agents, keyed by definition digest. HartMesh's signed-in person's credential, per-synth grant and per-dispatch revocation must be reconciled before admitting this runtime mode/migration. Preserve existing operator static named-agent bindings. |
| 181 | `f3dfb5511` | Adapt | Serialize complete JSONL skill-history records, readers and operation mirroring via a file lock through short writes. Retain current owner-scoped directories and permissions. |
| 182 | `aa9913c4c` | Adapt | Carry seconds through one-time schedule input/display in frontend-hm. The same patch also changes web_fetch Readability fallback and preservation of links, so review both. |
| 183 | `ad3e86b78` | Adapt | Return 404 for a .skill archive member request without a member path and retain artifact owner/provenance checks. |
| 184 | `c5758d1bb` | Adopt | Reject Windows device names during skill initialization before creating directories. |
| 185 | `bc6975779` | Adopt | Pair a result for a malformed tool-call ID with its executable sibling even when an invalid sibling has the same name. |
| 186 | `5c93f6d0b` | Adopt | Check the exact BoxLite box identity before eviction following a terminal asynchronous failure. |
| 187 | `80cbad058` | Adapt | Add the opt-in OpenSandbox overflow reject policy. Reserve actual creation/reclaimed slots atomically and preserve prior wait behavior and managed lifetime cleanup on failures. |
| 188 | `3efa7804b` | Adapt | Cancel eligible batch items in one transaction and roll back the parent and child changes together. Retain the active lease, cancellation and terminal outcome predicates. |
| 189 | `75b6f6ae6` | Adapt | Authorize the local acceptance path before inspecting filesystem metadata or reading contents, including batch and nonbatch lazy acquisition. Preserve HartMesh managed storage and verified output receipts. |
| 190 | `b63dd7a79` | Adapt | Map temporary sandbox-capacity rejection to a retryable structured tool error while preserving existing error classes. This patch also adjusts diagnostic redaction tests. |
| 191 | `8436b9b01` | Adopt | Scrub raw and encoded Browserless tokens from status, headers, logs and tool-visible errors before truncation. |
| 192 | `c29e1b700` | Adapt | Upstream share-markdown resolves suffixes on links. HartMesh uses Company shared snapshots and member authorities, so use its authorized routes. This commit separately restricts Readability's fallback to document body. |
| 193 | `53a03624d` | Adopt | Validate embedded IPv4 addresses in IPv6 destinations in the sandbox egress proxy. Preserve existing DNS and request-time policy gates. |
| 194 | `d3aad45fc` | Adapt | Reject an archive that supplies a directory in place of SKILL.md before publishing the skill. Keep user-scope transaction cleanup. |
| 195 | `9a1e1c439` | Adopt | Strip only enclosing Markdown fences and preserve Unicode line separators within the user's polished content. |
| 196 | `4dfb5ae47` | Adopt | Validate MiniMax prompt length and reject an empty OpenAI-compatible image response before writing to the output. |
| 197 | `08694c637` | Adapt | Resolve web chat mode against the custom lead's chosen reasoning settings. Preserve explicit model choices and the product's synth mode constraints in frontend-hm. |
| 198 | `f8cde989d` | Adapt | Map damaged skill members to the invalid-package response before mutating the user's skills. Pair with later encrypted/corrupt-member checks. |
| 199 | `3d157954e` | Adapt | Bound persisted sandbox egress-denial history, retain active reviews and fail closed if its database rejects the decision. Keep HartMesh's scoped pending cards and rejection behavior. |
| 200 | `5758c1034` | Defer | Queued attachment storage and the startup sweeper write/clean thread bytes outside HartMesh's managed-volume admissions. Requires owner-scoped staged delivery, per-run retention, verified receipt, capacity and revocation checks. Exclude coupled routes/UI/recovery hooks until qualified. |
| 201 | `af7a6ade1` | Adopt | Preserve literal hashes in Markdown report-section headings when eliminating duplicate headings. |
| 202 | `c0eefedc4` | Adapt | Normalize explicit once timestamps to UTC at the Gateway boundary while preserving earlier stored instants and validating nonexistent local times. Retain revision and lease fencing. |
| 203 | `349540c13` | Adapt | Keep retry-attempt token totals when finalizing a batch item or retrying a failed item. Retain generation, settlement and receipt boundaries. |
| 204 | `0890e94e8` | Adopt | Report invalid YAML timestamps as ordinary skill-review frontmatter findings. |
| 205 | `312b6fc1e` | Adopt | Pass literal CSV paths to the data-analysis importer, so filenames containing wildcard syntax import only the selected file. |
| 206 | `e0886e967` | Adapt | Persist reasoning selection separately across chat/model switches and reject only an explicit off setting for a mandatory-thinking model. Keep synth settings and capability filters. |
| 207 | `f189099c0` | Adapt | Apply the parent's interaction policy to already-admitted children so unattended runs cannot ask for clarification. Defer schedule API delegation, batch enrollment and migration 0063 until live account and grant checks, Goal budgets and synth tool policy cover the entire unattended run. |
| 208 | `e45da192f` | Adopt | Honor fractional Retry-After and retry-after-ms in Claude requests with bounded handling shared with the Codex provider. |
| 209 | `a92a87b96` | Defer | The veFaaS operator instructions and credential placeholders require the provider and snapshot support deferred in rows 144 and 178. |
| 210 | `d3109cafe` | Adapt | Port type-safe tool argument rendering to frontend-hm. Keep HartMesh file attribution, clarification state, task and verified receipt handling when a model returns malformed arguments. |
| 211 | `9157cf129` | Adapt | Trim the provisioner secret consistently at both ends, preserve auth enforcement and redact it from all transport errors. Test the blank-key behavior in each applicable operator mode. |
| 212 | `b21a4db15` | Adapt | Include session credentials in LangGraph SDK requests to the configured Gateway and preserve HartMesh's rotating CSRF token, reconnect/stream, static mode and origin rules. |
| 213 | `62a1f91ff` | Adopt | Require an authorized author identity for configured GitHub webhook triggers and enforce explicit author/association allowlists, retaining webhook signature validation. Couple with later strict sender-identity fix 57a5f5f02. |
| 214 | `aceff63eb` | Adapt | Document how the support bundle finds thread configuration while maintaining redaction and excluding user file contents by default. |
| 215 | `818eaf16f` | Adapt | Carry structured retry information for sandbox-capacity errors from the worker to frontend-hm. Keep existing recovery, cancellation, refusal and other toast behavior. |
| 216 | `3b246c942` | Adapt | Reserve the child thread under its actual owner before writing branch checkpoints. Fence cleanup and failure handling against takeovers while preserving HartMesh branch and participant access checks. |
| 217 | `57a5f5f02` | Adopt | Reject unsigned sender identity in an otherwise valid GitHub webhook. Do not fall back to the issue or comment author. Pair with trigger policy 62a1f91ff. |
| 218 | `7f864e3ed` | Adapt | Document the actual hosted and local HartMesh shard counts, blocking-I/O and live exclusions, and separate native/Compose gates. Upstream documents its own six shards. |
| 219 | `6e737805e` | Adapt | Add opt-in BytePlus model, image and video presets using managed credential resolution. Preserve existing defaults, trusted download handling, and HartMesh setup docs. |
| 220 | `46493c31f` | Adopt | Rescue reserved categories that would otherwise lose all low-ranked facts under eviction pressure. Keep repeated-update and over-cap eviction tests. |
| 221 | `080872727` | Adopt | Allow multiple off-loop business TLS context constructions. Retain the strict blocking-I/O check. |
| 222 | `4b6af7625` | Adapt | Include neutral provider setup and limitations in existing operator docs. DeerFlow landing-page promotions belong in the reference snapshot. |
| 223 | `ad58f4de7` | Adapt | Use own-property lookup for invalid login error codes in both product login error maps. The upstream patch fixes one lookup. The HartMesh SSO-only path uses a second map. |
| 224 | `ca134bbfb` | Adapt | Preserve original LF/CRLF bytes in AIO replacements with bounded reads and existing authorized paths, scope checks and output receipts. |
| 225 | `acafc36df` | Adopt | Catch invalid YAML timestamps in the skill validator and optimizer with an actionable error and no traceback. |
| 226 | `0483b048e` | Adopt | Add optional NVIDIA NIM setup with the published preset and custom endpoint support. Preserve existing provider selection. |
| 227 | `ffe7c53cf` | Adapt | Include subagent batch item usage in thread and console aggregates, preserving owner filtering, rate/cache accounting, and duplicate suppression. Port UI changes only to an existing HartMesh equivalent. |
| 228 | `5ded64239` | Defer | Feishu coordination admits durable tasks and fetches user documents through new worker and channel surfaces. Revisit with sender-bound delegation, managed Work admission, attachment ownership and durable migration qualification. |
| 229 | `5c33880c3` | Adopt | Add the MiniMax M3.1 Flash preset and thinking-mode coverage. Apply before 0f270dfc5. |
| 230 | `92841c77f` | Adapt | Document backing up Docker runtime data. Include the HartMesh database, managed disk and operator-controlled configuration/key restore requirements where applicable. |
| 231 | `dc4eed625` | Already provided | Single-parent commit with an empty tree delta to 92841c77f. Preserve history. |
| 232 | `a6a802872` | Adopt | Clear abandoned todos when the user replaces the active task, preserving normal corrections and continuation. |
| 233 | `3866a0909` | Adopt | Point failures during production startup to production logs. Pair with e56ae94b5 and be27d60c1. |
| 234 | `f2ad0199b` | Adapt | Initialize a writable PostgreSQL data subdirectory beneath root-owned volumes. Validate existing layouts and explicit credentials on upgrade before changing persistent chart behavior. |
| 235 | `712feb5ae` | Adopt | Reject partially parsed CSV imports before publishing a cached result. Keep row and dialect regressions and complete valid imports. |
| 236 | `c67f0dce7` | Adapt | Catch denied browser notifications at the UI boundary so terminal run state and cleanup still complete. |
| 237 | `8195bb3ad` | Adopt | Retain chart-created workspace PVCs across uninstall and continue honoring externally managed claims. |
| 238 | `bfa469d51` | Adapt | Compare creation identity before rolling back Pods and guard Service adoption and cleanup against races. Preserve sandbox ownership, scoped orphan reconciliation and existing broker-only mounts. |
| 239 | `75e4c7902` | Adapt | Explain which TUI threads use the Gateway and therefore appear on the web to the signed-in owner. |
| 240 | `579b12bbe` | Adapt | Make uploaded datasets searchable on remote sandboxes regardless of noisy extension. Preserve scoped mount/discovery policy for managed Spaces and skill projections. |
| 241 | `fa1a037c4` | Adapt | Reject malformed entries inside wrapped MCP definitions and preserve an ordinary bare server named mcpServers in the product editor. |
| 242 | `729a40b07` | Defer | The oversized-read file-preservation fix applies to Boxd, deferred in row 33. Include this regression when qualifying the provider. |
| 243 | `82c94ebe8` | Adapt | Associate embedded tool progress with the active thread/run config and preserve event filtering for account and instance streams. Pair with 46648fb78. |
| 244 | `2bbb362db` | Adopt | Cap bytes actually read when a local file grows between stat and read, and test oversize errors. Pair with 8e5a1202c. |
| 245 | `6ff94e093` | Adapt | Repair missing initial checkpoints only through an authorized idempotent thread create. Preserve a newer checkpoint, shared initialization state, account restrictions and instance lease binding. |
| 246 | `4eaee19b3` | Adapt | Extend the optional public extension metadata with validated categories and icons. Retain product registry authority and keep the upstream marketing gallery in the reference snapshot. |
| 247 | `813215fa3` | Adopt | Clarify Claude provider retry-header precedence in model docs aligned with the implemented bounded retry policy. |
| 248 | `b20c75481` | Adapt | Recover terminal state after stream rejoin attempts are exhausted. Retain optimistic turns, event ownership and HartMesh Work settlement. |
| 249 | `4e9eba77e` | Adapt | Compare expected project instructions before saving a stale draft so promoted facts survive. Coordinate with 1d83faa1f and d5cc9158b. Port only applicable product editing surfaces. |
| 250 | `e56ae94b5` | Adapt | Select production logs using the effective environment profile and preserve the current checkout and project resolution. Pair with 3866a0909 and be27d60c1. |
| 251 | `1cadae27e` | Adopt | Remove direct user-facing provisioner proxying from Docker and Helm nginx. Existing /api/sandboxes ingress bypasses the Gateway. Preserve browser WebSocket route ordering. |
| 252 | `5940d33d7` | Adopt | Append to binary E2B files without decoding and re-encoding original bytes. Keep mount and write authorization in the calling path. |
| 253 | `8e5a1202c` | Adopt | Open local files nonblocking, check the opened file descriptor is regular, and preserve allowed mounted symlink handling. Pair with 2bbb362db. |
| 254 | `7bc222183` | Adapt | Suppress side-chat optimistic writes into the main thread list. Coordinate with 95bc9a402 and retain account-scoped cache keys. |
| 255 | `b851fa686` | Adapt | Open HTML in an opaque sandbox and SVG as an image in the viewer. Preserve participant/file access and the existing embedded preview restrictions for active content. |
| 256 | `2537dc9c0` | Adopt | Treat corrupt, unsupported and encrypted compressed archive members as a client error while preserving host I/O errors and prior archive validation limits. |
| 257 | `587be4457` | Adopt | Index the matching GitHub agent and MCP operator guides where their underlying behavior ships. |
| 258 | `d8e9cb74d` | Adapt | Register view_image artifacts only after confirming a real image. Missing files cannot become delivered output evidence, including after context compaction. |
| 259 | `7239fb5a4` | Adapt | Reconcile only unambiguous expired trash. Preserve project documents where separate databases share a trash root and maintain managed-storage ownership boundaries. |
| 260 | `a20e3fa62` | Adopt | Keep in-memory stream IDs monotonic through clock rollback. Pair with 8c2506ccc and 5f513a64a. |
| 261 | `8c2506ccc` | Adapt | Fence publisher and subscriber operations during bridge close in memory and Redis. Retain lifecycle differences and retirement handling in HartMesh. |
| 262 | `ab92bebc2` | Adapt | Keep DeerFlow 2.3 history attributed to upstream. Preserve the HartMesh release changelog and version source policy. |
| 263 | `47d143ed5` | Adapt | Bound generated Redis/PostgreSQL Service names. Verify existing-name upgrades, claim stability and application connectivity alongside 8195bb3ad. |
| 264 | `ce6eabd42` | Adapt | Key a batch by originating model message as well as owning thread/context so retries reuse the right batch and distinct messages may reuse call IDs. Preserve employee job and Work idempotence. |
| 265 | `92b4c73a7` | Adapt | Pass the selected environment file's provisioner key to both trusted services. Keep shell precedence and existing root resolution, and avoid logging the secret. |
| 266 | `fb44d17fe` | Adapt | Port artifact filename truncation to the product viewer so long labels leave preview controls accessible. |
| 267 | `5f513a64a` | Adopt | Fence delayed in-memory cleanup by generation so retirement of a reused stream cannot discard new events. |
| 268 | `dec0315c7` | Adapt | Refresh native Gemini SDK/presets and API assumptions with pinned compatible dependencies. Preserve managed model restrictions and default selection. |
| 269 | `f65401aea` | Adapt | The positive resource-quantity validation landed with row 17. Defer the OpenSandbox persistent-volume option and its upload, recovery and deletion paths until ordinary thread ownership and managed storage can be qualified together. |
| 270 | `83f1776cb` | Adapt | Document the optional Langfuse environment and operator controls. Preserve existing trace privacy and secret handling. |
| 271 | `92687743f` | Adapt | Apply the persisted disconnect strategy only to the request that created the run. Both wait endpoints recheck conversation access after reading the final checkpoint or durable status. Preserve authorized cancellation, captured results, Work accounting and terminal settlement. |
| 272 | `be27d60c1` | Adapt | Resolve mounted runtime paths from the actual production env file, preserving checkout-relative behavior, shell precedence and non-executing dotenv parsing. |
| 273 | `91927db27` | Defer | The upstream advisory artifact-delivery wording depends on earlier receipt policy 649963148. Preserve the guarantee for tasks whose outputs require verified delivery evidence. |
| 274 | `8c663e820` | Adapt | Allow ConfigMap item mappings for skill directory layout, keeping existing managed skill projections and read-only mounting. |
| 275 | `115091776` | Adopt | Route Helm ingress and printed access instructions through the selected nginx Service port with existing bind defaults. |
| 276 | `b87007603` | Adopt | Make slide-composition failures exit nonzero and keep the original error. A missing deck must never report success. |
| 277 | `285b70291` | Adapt | Port finished-count terminology to HartMesh subagent progress where failed terminal items are counted. |
| 278 | `a5859af3b` | Adapt | Serialize simultaneous workspace index refreshes by thread inside the optional search extension. Keep queries and locks correctly scoped for installed storage. |
| 279 | `46648fb78` | Adapt | Derive the todo reminder from the embedded run/thread configuration. Pair with 82c94ebe8. |
| 280 | `98abc2672` | Adapt | Resolve explicit child skills independently of the parent selection but only within the authorized account and instance skill projection. Preserve revocation and mount constraints. |
| 281 | `f4cc34f39` | Adapt | Resolve launcher-relative config paths using the backend root while honoring explicit environment overrides. |
| 282 | `1d83faa1f` | Adapt | Version confirmed project rules with owner and storage authority. Coordinate pending edits and CAS with 4e9eba77e and d5cc9158b. |
| 283 | `1a1247f55` | Adapt | Enforce read-only skill files at each provider's write path and retain HartMesh mounted/managed path restrictions in addition to the common guard. |
| 284 | `8ba8798f0` | Adapt | Port hour-only UTC offset parsing and tests into the product one-time schedule renderer. |
| 285 | `b489ab1fb` | Adapt | Represent a successful empty embedded MCP resource without losing its raw result or inventing delivered bytes. Coordinate with d77b58bc1. |
| 286 | `ada20ceb1` | Adapt | Keep invalid persisted schedules visible and editable without silently replacing dates, switching recurrence or re-enabling a disabled task. |
| 287 | `22c2ca6e6` | Adapt | Reject duplicate skill frontmatter keys and preserve catalog limits, Unicode BOM handling, managed overlays and UTF-8 conventions. |
| 288 | `5c3899a6f` | Adopt | Construct the async Firecrawl client off the event loop and retain blocking-I/O coverage. |
| 289 | `196df841b` | Defer | The upstream attachment-upload-session cache is absent from the HartMesh product tree. Port weak file retention with the cache feature if that session implementation is adopted. |
| 290 | `c3c95fa7b` | Adapt | Generation-fence in-flight catalog refreshes after invalidation, including global and per-user projections affected by admin skill toggles. |
| 291 | `dbaaa1d9c` | Adopt | Retry Slack 429s at their actual attachment upload stage with a bound and Retry-After, preserving accepted operations and ambiguous outcomes. |
| 292 | `4d0ed05a5` | Adapt | Cap extracted Markdown at the configured character count, append a bounded truncation notice and include retained and original counts in the tool metadata. Supply dynamic page and iframe hints while preserving endpoint restrictions and escalation budgets. |
| 293 | `302ff6adf` | Adapt | Resolve the support bundle's runtime configuration with Gateway precedence while preserving diagnostic redaction. |
| 294 | `e50247a8a` | Defer | Automatic stale closure changes HartMesh issue and PR governance. It needs a HartMesh maintenance policy before activating the upstream workflow. |
| 295 | `f5af6a7de` | Defer | Thread case encoding includes a real Gateway startup migration of directories and changes the provisioner host path. Require ordinary-thread migration, backed/mounted-path exclusion, shared storage and rollback qualification first. |
| 296 | `335a61680` | Adapt | Compare a symlink's status and target in workspace snapshots without traversing into another mount. Retain original file provenance. |
| 297 | `509a60a22` | Adopt | Add DuckDuckGo and Serper domain filtering and URL normalization with malformed-host coverage. Treat result filtering as a search option. |
| 298 | `180ef1c20` | Adopt | Remove the retired Claude choice in the wizard without rewriting existing configured model IDs. |
| 299 | `56370da54` | Adapt | Share basic WebSocket handshake checks while preserving the browser route's exact non-null owner check and refusal of agent-bound instances before any sandbox lease. |
| 300 | `95bc9a402` | Adapt | Consolidate optimistic thread cache snapshots with 7bc222183 and preserve account partitioning, cleanup and side-chat separation. |
| 301 | `d5cc9158b` | Adapt | Treat captured project-rule suggestions as pending until an authorized owner approves. Scope source text to the right project and preserve versioned rules from 1d83faa1f. |
| 302 | `7cd1b5aaf` | Adopt | Use fresh database time after serialization for durable MCP control leases and keep ownership/revocation predicates. Pair with ccdcd3802. |
| 303 | `ccdcd3802` | Adapt | Use database time for coordination grant and channel lease expiry. Apply common primitives after 7cd1b5aaf. Coordination-specific code depends on the feature's admission decision. |
| 304 | `28e99319c` | Adopt | Verify the configured Kubernetes API certificate/hostname with the trusted CA when overriding the server. The existing provisioner branch disables validation. Preserve broker credentials and fail closed on invalid TLS. |
| 305 | `d013ccae0` | Defer | The redesigned DeerFlow landing page belongs in its pinned snapshot. HartMesh has an independent branded product surface. |
| 306 | `753ba70b0` | Adapt | Call authorize_model_use on the resolved input-polish model before inference. HartMesh already enforces runs:create but its handler lacks this model grant. |
| 307 | `ba9c6e9f3` | Adopt | Require an actual JSON boolean for the instrumental flag before dispatching a music request. |
| 308 | `cd9efaeca` | Adapt | Add optional preflight and verified multi-shot stitching to the video skill. Follow supported provider credentials, existing output handling and trusted local tool invocation. |
| 309 | `8f8d0f9af` | Adapt | Ignore expired scheduled queue heads while claiming successors and fence late workers with the existing claim identity and Work grant. |
| 310 | `670b545c5` | Adapt | Compare the stored schedule fields against the configuration used to validate edits. Preserve ownership, timezone and limits, and return a conflict on concurrent changes in both entry points. |
| 311 | `da72cebeb` | Adapt | Route default-agent TUI search hits as ordinary threads while preserving the authorized search corpus and thread access checks. |
| 312 | `fc213c8b1` | Adapt | Keep referenced source dependencies through retrieval and tool-output truncation, without widening existing source authority, redaction or total output budgets. |
| 313 | `430336435` | Adapt | Honor explicit PostgreSQL credentials on offline rendering while reusing installed secrets on upgrade. Pair with f2ad0199b and 47d143ed5. |
| 314 | `7681dba07` | Defer | AIO recovery changes provider lease state, sealed generations and ambiguous shell outcomes. Qualify ownership, shared/borrowed agent-instance lifetimes and managed storage reconciliation before enabling recovery. Never replay an ambiguous command. |
| 315 | `02db1eaeb` | Adapt | Keep upstream 2.3.0 translations and release history attributed to DeerFlow while preserving HartMesh release records. |
| 316 | `b097d668c` | Adapt | Read only manifest-authorized packaged demo files directly rather than issuing a request against the client-supplied origin. Apply to existing product mock routes and preserve range semantics. Landing-only layout stays in the snapshot. |
| 317 | `00469558c` | Adapt | The root Docker profile can offer the explicit single-host PostgreSQL overlay. Preserve existing deploy/compose PostgreSQL behavior, storage initialization and profile compatibility. |
| 318 | `746f01dda` | Defer | Shared stdio credentials introduce account secrets into an operator-launched process. Require a constrained env schema, encrypted per-account credential lifecycle, revocation, session isolation and child inheritance tests before availability. |
| 319 | `b8081bd8d` | Adapt | Point the product's memory proxy at the configured internal Gateway and keep its authenticated forwarding, query handling and CSRF protection. |
| 320 | `5dcccdee5` | Adapt | Render search source URLs/summaries through the product's validated source registry and safe text/link rendering. Preserve the distinction between display metadata and verified evidence. |
| 321 | `d77b58bc1` | Adapt | Convert empty model-facing tool messages to bounded text, preserving the original tool result, artifact and journal. Pair with b489ab1fb. |
| 322 | `c2929d44b` | Adopt | Reject writing the whole read-before-write placeholder before any side effect, and preserve legitimate files that merely contain the phrase. |
| 323 | `7ef565ba7` | Adapt | Replay an active slash skill across model calls within its turn while checking the current skill projection and revocation after cache invalidation or compaction. |
| 324 | `830027f1d` | Adapt | Preserve accepted batches after a source fails, while gating automatic continuation on committed success. Keep Work terminal/cancellation semantics and retry idempotence with ce6eabd42. |
| 325 | `0f270dfc5` | Adopt | Add MiniMax M4 to optional managed presets after the earlier MiniMax M3.1 Flash change. |

## Hosted merge evidence

- [PR #684](https://github.com/altakleos/hartmesh/pull/684) merged as `9aff29f4ac04f2123958f06b821eb7854a391bee` with tested tree `cca01e480ea2b9dc9b0cc2b3d59447e931d5f6e5`. Its [hosted check run](https://github.com/altakleos/hartmesh/actions/runs/47331016568) passed 53 jobs. The path and workflow rules accounted for all 4 skips.
- Two backend shards on the first tools candidate exposed the same stale OpenSandbox test fixture for full and ranged reads. The corrected test injects a refusal at the SDK file boundary and checks that the caller receives the original exception. The local read and provider suites passed 348 cases with one optional skip. With the optional OpenSandbox SDK installed, all 349 passed.
- [PR #685](https://github.com/altakleos/hartmesh/pull/685) merged as `e5c4d40bea3fb29d0ed465fc599eccd2e402936b` with tested tree `8914d99dc0f6aa4742b3e5ccc76edbac3c8742b9`. Its [hosted check run](https://github.com/altakleos/hartmesh/actions/runs/47348572729) passed 60 jobs. The path and workflow rules accounted for all 0 skips. The new [benchmark job](https://github.com/altakleos/hartmesh/actions/runs/47348572729/job/145094836813) passed 410 cases.
- The first ownership candidate exposed six Jina retry, response-limit and diagnostic tests that still expected raw HTTP error bodies. Their 26 failing cases reproduced locally. The revised tests check the exact safe message, typed status and retry timing. All 329 Jina cases and 45 related strict blocking-I/O checks passed.
- Later shards on the same candidate exposed stale assertions for Compose schema version 70 and the embedded SDK's read-only cached graph. The stream tests now drive the public event path with the graph for that request. Configuration and upgrade tests passed 35 cases. SDK and TUI checks passed 443, with 13 conditional skips.
- The embedded prompt now describes file delivery using tools the lead can actually call. A real child graph confirms that a reader cannot run a shell through delegation, including when the operator enables local Bash. Child tool assembly also applies the parent's interaction policy alongside the child's existing tool exclusions. The 276 delegation and scheduling cases passed, as did six graph cases for direct and extension tools in interactive and unattended runs.
- After #685 merged, a [main-branch test](https://github.com/altakleos/hartmesh/actions/runs/47356042070/job/145120709865) saved the assignment's service refusal and then failed to reserve a SQLite writer during Telegram shutdown. The trace did not identify the lock holder. An overlapping reader and competing writers reproduced the problem with the fixture's rollback journal. The installed-worker fixture now matches the Gateway's write-ahead logging. The assignment test keeps a reader open and checks that the exact accepted operation and its settled refusal are durable. Both SQLite unattended runs and three sender-fence tests passed without extending their timeouts.
- The last backend shard exposed remote file checks whose fixtures silently selected the configured local provider. Setting an explicit remote sandbox identity reproduced the intended protocol even on local-provider deployments. All 575 JSON, CSV and file criteria cases passed. Eight adapter cases separately confirmed that incomplete transport or an unresolved symlink leaves the result unchecked, while proven absence and complete invalid JSON give a definitive negative.
- [PR #686](https://github.com/altakleos/hartmesh/pull/686) merged as `741fbf243aecf2de39120b846f765fd55e0574b1` with tested tree `d188a6adab98ea52d176224263c1e2dbec17f7f9`. Its [hosted check run](https://github.com/altakleos/hartmesh/actions/runs/47371888268) passed 60 jobs. The [bundled extension job](https://github.com/altakleos/hartmesh/actions/runs/47371888268/job/145176877400) passed all 25 Agent Teams store and flow cases, including ten that use PostgreSQL.
- On the first final candidate the registry connection reset during the sandbox image download, before the native storage tests started. The independent chart job passed all 23 Helm cases, including both database volume layouts, and the Compose database login check. [Storage job](https://github.com/altakleos/hartmesh/actions/runs/47380600973/job/145210055589) · [Chart job](https://github.com/altakleos/hartmesh/actions/runs/47380600973/job/145210053807)
- The trusted-proxy and credentials-key test wrappers intercepted the launcher's dotenv query as well as its final Compose command. A recording CLI reproduced the duplicate `config` argument and the lost response. The shared test renderer now passes the query through, preserving its arguments, stdin and stdout. All 56 focused checks passed with a recording CLI, including quoted CRLF, shell precedence and a checkout path containing spaces and an apostrophe. [Hosted launcher failure](https://github.com/altakleos/hartmesh/actions/runs/47380600973/job/145210056669)
- The initial-checkpoint reservation also exposed three incomplete HTTP fixtures. Continued conversations now exercise a real reservation before the injected event-store failure and prove that repeating the request repairs the feed. The Telegram SDK fixture stores its reservation in the same database as the thread. It verifies that the strict GET reports missing binding authority and leaves the connection unmapped. The first-attachment fixture checks that an admitted source gets a destination checkpoint and refused sources or conflicting owners get none. Independent checks passed 136 cases across eight modules on disk. The Telegram SQLite selection passed all 61 cases. [Continuation and Telegram shard](https://github.com/altakleos/hartmesh/actions/runs/47380600973/job/145210056655) · [First-attachment shard](https://github.com/altakleos/hartmesh/actions/runs/47380600973/job/145210056807)
- The Work interaction test now presents the admitted run's thread, metadata and arguments to the same check used by batch submission and recovery. It verifies the assigned Work and attempt IDs and the 422 refusal. The three interaction cases and 13 related SQLite cases passed. Four independent restart checks confirmed that Work, instance and newly bound sources could not launch a follow-up, while an ordinary source produced one stored run ID. [Work and batch shard](https://github.com/altakleos/hartmesh/actions/runs/47380600973/job/145210056768)
- The connection-origin inventory now follows both wait routes into the service that reports run creation or reuse. It verifies the two internal forwarding calls as well as the eleven existing launch sites. Tests cover aliased imports and confirm that a session on an unrelated route has no connection origin. All 33 company-connection cases passed locally. [Hosted origin-inventory failure](https://github.com/altakleos/hartmesh/actions/runs/47380600973/job/145210056727)
- The storage feature test now supplies the same owner/project shelf inventory as the retention service. It covers a managed shelf both present in and absent from the catalog. A separate SQLite check through the public sweep reported the exact document changed to different bytes of the same size, kept both the document and an unindexed native file, and removed the expired private staging file. [Hosted storage fixture](https://github.com/altakleos/hartmesh/actions/runs/47380600973/job/145210057057)
- Native storage subsequently passed all 37 hosted cases. A separate package check resolved OpenTelemetry API 1.46.0 after its release between runs. It was the only changed version in the 50-package standalone example environment. FastAPI 0.165.1 called its logger with positional arguments which 1.46 requires by keyword. The example and skill-evolution test apps declare a temporary development dependency below 1.46. Fresh installs passed all 20 and 59 package tests respectively, with lint and formatting. The skill-evolution walkthrough uses the same development dependencies. [Native storage results](https://github.com/altakleos/hartmesh/actions/runs/47394585242/job/145256827411) · [Earlier package check](https://github.com/altakleos/hartmesh/actions/runs/47380600973/job/145210055940) · [Dependency failure](https://github.com/altakleos/hartmesh/actions/runs/47394585242/job/145256828016)

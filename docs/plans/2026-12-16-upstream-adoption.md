# DeerFlow adoption, December 16, 2026

## Scope

HartMesh base `b7a954d64c0ce5f2632d8c2bcbe663c8beddac8e`

Previous DeerFlow checkpoint `0f270dfc5b21a66f8489ceffd23da658195da226`

Fixed DeerFlow target `9a6a6089b1b911595edbb06b3809a07440abde27`

The inventory contains 213 commits in reverse topological order. The plan calls for
75 direct adoptions, 96 adaptations and 42 deferrals. Only the progress
entries identify integrated work.
Carry the exact upstream reference frontend at each checkpoint and port selected
client behavior separately. Preserve the published migration chain, local
release versions, deployment defaults and merge checks.

## Progress

1. **Channel ownership and Gateway authorization.** [Pull request and checks](https://github.com/altakleos/hartmesh/pull/813).
   Based on `b7a954d64c0ce5f2632d8c2bcbe663c8beddac8e`, with no preceding dependency.
   Row 1 advances the checkpoint to `83ed7ff98ca5428e23bc0a9a151e832b9f281bee`
   and the reference frontend to tree `dfdf920d42bde85d65522aaf722577e2f114bb14`.
   Includes early ports of rows 44, 63, 69, 125 and 202. Retest each when
   its source commit enters the ancestry. No later row is complete by implication.

2. **Protect analysis inputs.** [Pull request and checks](https://github.com/altakleos/hartmesh/pull/820).
   Based on `e1a80bce333f56e2217994965952ce3f73097e75`, after [#813](https://github.com/altakleos/hartmesh/pull/813).
   This early port of row 11 keeps the checkpoint at
   `83ed7ff98ca5428e23bc0a9a151e832b9f281bee`. Retest when row 11 enters
   the ancestry. A separate report remains writable with its original
   permissions. A link to any input must leave its contents intact.

3. **AIO client lifetime and tool results.** [Pull request and checks](https://github.com/altakleos/hartmesh/pull/822).
   Based on `9adc81fecd8dcbf335216305c65a4dc934e532ef`, after [#820](https://github.com/altakleos/hartmesh/pull/820).
   Rows 2 and 3 advance the checkpoint to `c3912a489f4e7ae069b34beb82fd9defb153a01d`
   and the reference frontend to tree `97efbd9952add6022ea816574117addfaeb6b814`.
   Desktop control remains deferred. Only the upstream reference client
   contains the corresponding catalog changes. Row 159 is an early port.
   Retest linked storage on publication and recovery when it enters the ancestry.

4. **Find and resume saved conversations.** [Pull request and checks](https://github.com/altakleos/hartmesh/pull/824).
   Based on `423d100c0dbf1618b1e80eb246819cadc5bf7a7a`, after [#822](https://github.com/altakleos/hartmesh/pull/822).
   Rows 4 and 5 advance the checkpoint to `21eb03f131c8e467d8072ce52b2fdf5503124570`.
   The reference frontend stays at tree `97efbd9952add6022ea816574117addfaeb6b814`.
   Rows 85 and 122 are early ports. Retest recent-title ordering and blank
   input when their source commits arrive. A stale selection or an unverifiable
   owner must prevent resume. A separate legacy checkpointer with persistent
   storage keeps new terminal chats in session memory. A Gateway may own the
   checkpoint through another database. Compaction with no usable source must preserve
   the prior archive.

5. **Recover failed batch items and memory searches.** [Pull request and checks](https://github.com/altakleos/hartmesh/pull/825).
   Based on `b6b0e69879070de4961154dd71c3429535c371e7`, after [#824](https://github.com/altakleos/hartmesh/pull/824).
   Rows 6 through 8 advance the checkpoint to `f9de6243d1b2088cc8c7f105a702c6e12cab607f`.
   The reference frontend stays at tree `97efbd9952add6022ea816574117addfaeb6b814`.
   Row 7 remains deferred. The website deployment and trigger stay absent.
   Row 8 preserves the scope of a search when an index is unavailable.
   Early ports cover SQLite writer reservation from row 25 and propagation
   of failed prerequisites from row 201. Retest upgrades, concurrent retries
   and paused dependency chains when each source change arrives.

6. **Recover interrupted streams and saved reports.** [Pull request and checks](https://github.com/altakleos/hartmesh/pull/826).
   Based on `9bdc17dc4f948b61d31bafee89defd2f69e5d6b3`, after [#825](https://github.com/altakleos/hartmesh/pull/825).
   Rows 9 through 11 advance the checkpoint to `f064b3f42f336dc316eeac2d0b1579047a90d0c2`
   and the reference frontend to tree `c6da477a36058cf7b11cb2e399659472809cb67c`.
   Row 9 keeps report previews isolated. Row 11 retains the export protection
   from [#820](https://github.com/altakleos/hartmesh/pull/820). Run details,
   streams and cancellation check the same access scope on cached and stored
   runs. Verify that a different owner cannot observe or stop a private run
   and that authorized conversation members can still read shared results.
   Early ports of rows 27, 90 and 172 keep the original run alive when a
   retry disconnects, signal Redis replay gaps and let a waiting request
   finish when cleanup precedes its first read. Retest those paths when
   their source commits arrive.

7. **Read large search results on a fresh thread.** [Pull request and checks](https://github.com/altakleos/hartmesh/pull/828).
   Based on `a9320dcc5290047705c8ae153acb0fa6a8c152be`, after [#826](https://github.com/altakleos/hartmesh/pull/826).
   This row 3 follow-up keeps the checkpoint at `f064b3f42f336dc316eeac2d0b1579047a90d0c2`.
   With unmounted AIO storage, read back the full result through the authorized
   sandbox even when search runs first. Denial must leave no host file or link.
   Check cold starts, read-only contexts and lease release in both tool paths.

8. **Keep DingTalk setup responsive.** [Pull request and checks](https://github.com/altakleos/hartmesh/pull/829).
   Based on `7982f7ee302e3f795da303b2e658e30370a429b9`, after [#828](https://github.com/altakleos/hartmesh/pull/828).
   Reconciled with HartMesh `a2705b859c74db03893e750a07678a3c749ad16c`
   to retain direct-message handling and the separate model fallback port.
   Row 12 advances the checkpoint to `fb5fe8d6fdce18cec7db7eace9a05927897b55b4`.
   The reference frontend stays at tree `c6da477a36058cf7b11cb2e399659472809cb67c`.
   Load origin trust certificates on a worker before opening an HTTP client.
   A TLS connection to an HTTPS proxy may still read its separate trust store
   on the event loop. Revisit that handshake if the transport exposes a way
   to offload it while retaining environment proxy and bypass rules.
   Exercise direct and group replies, stream setup, token renewal, downloads
   and uploads. Cancelling setup must leave no open client. Uploading a file
   must preserve its media type without consulting the host MIME registry
   on the event loop.

9. **Keep tool instructions stable when context changes.** [Pull request and checks](https://github.com/altakleos/hartmesh/pull/873).
   Based on `a720030cdf42d5a9855ad95ceecf2047dfc0cfff`, after [#829](https://github.com/altakleos/hartmesh/pull/829).
   Row 13 advances the checkpoint to `f590e4d08fd85aa580533069326312c8485ff19b`.
   The reference frontend stays at tree `c6da477a36058cf7b11cb2e399659472809cb67c`.
   Render current data only in the model request. Never add a synthetic
   user turn to the thread. Check that a first tool result preserves signed
   thinking, a revoked skill stays hidden and a cleared goal loses authority.
   Include the system instruction fix from row 115 and cover row 30 through
   dispatch accounting tests with and without steering. Retest both at
   their source checkpoints. Whole-history caching remains deferred.

10. **Compare skill runs on shared evaluations.** [Pull request and checks](https://github.com/altakleos/hartmesh/pull/875).
    Based on `beb12d4e3c2a3019ed060c0248c8f95b49aa3b66`, after [#873](https://github.com/altakleos/hartmesh/pull/873).
    Row 14 advances the checkpoint to `ace0aa938a4b55ca7ea5a0b5672151e68e75ee91`.
    The reference frontend stays at tree `c6da477a36058cf7b11cb2e399659472809cb67c`.
    An empty benchmark must fail without overwriting an earlier report.
    Give each shared evaluation equal weight even with unequal run counts.
    Keep missing measurements distinct from a measured zero and prevent
    a missing evaluation ID from creating a false match.

11. **Match GPT-6 sampling settings to the provider request.** [Pull request and checks](https://github.com/altakleos/hartmesh/pull/877).
    Based on `1b83bb24ee286082f9a235066e4055365a2f7b02`, after [#875](https://github.com/altakleos/hartmesh/pull/875).
    Rows 15–17 advance the checkpoint to `c93afef8b8f7b011271688dcdede973bb9f95339`
    and the reference frontend to tree `5bad908b0988d6f2b40a058a3c7981dd03547a00`.
    Check the request body for official GPT-6 Responses routes, including
    environment defaults, nested settings and SDK overrides. Keep sampling
    on custom endpoints, Azure, Chat Completions and when reasoning is off.
    Preserve the release provider catalog and tenant endpoint controls.
    Rows 16 and 17 affect only the reference client. HartMesh has no
    configurable truncation marker. Its connection form already gives a
    localized error for malformed URLs and requires credential-free HTTPS.

12. **Install remote sandbox SDKs on request.** [Pull request and checks](https://github.com/altakleos/hartmesh/pull/886).
    Based on `2d649681df1fe76cea57966e159cb243d329bf1a`, after [#877](https://github.com/altakleos/hartmesh/pull/877).
    Rows 18–20 advance the checkpoint to `1c74f95fbcc087c9f70d4c2358b02a05fc8af6d8`.
    The reference frontend stays at tree `5bad908b0988d6f2b40a058a3c7981dd03547a00`.
    Source installs and custom images can select OpenSandbox or Tenki
    alongside PostgreSQL. Verify that the selected SDK imports and that
    neither SDK enters the default or published profile. Keep the existing
    image build arguments so operators choose their own sandbox dependencies.
    Boxd and veFaaS remain absent until their providers meet the storage
    and lifecycle requirements. The Chinese development guide now locates
    the default state directory under `backend/` and names the home override.

13. **Check required fields in JSON deliverables.** [Pull request and checks](https://github.com/altakleos/hartmesh/pull/888).
    Based on `3b345210dd2a2377533a4ee616057e53a8aa70ba`, after [#886](https://github.com/altakleos/hartmesh/pull/886).
    Row 21 advances the checkpoint to `feba1a158b28818eb07f5c35c079e9bdd24b8e9a`.
    The reference frontend stays at tree `5bad908b0988d6f2b40a058a3c7981dd03547a00`.
    A task or batch can require exact top-level names in a JSON output.
    A missing name fails the check. A malformed list, incomplete read or
    revoked access leaves it unverified. Preserve the 50,000-byte limit,
    current storage permissions and existing retry rules. Parse name lists
    before bare file modes to avoid accepting malformed criteria, bringing
    forward that part of row 53. Markdown heading checks remain in row 53.
    Only new batches record the literal name format. Keep these checks
    unverified for older queued items whose original spelling is unknown.

14. **Resolve replay against visible run history.** [Pull request and checks](https://github.com/altakleos/hartmesh/pull/892).
    Based on `f887fe938f54fb7e87e87d3a26200bc834224a57`, after [#888](https://github.com/altakleos/hartmesh/pull/888).
    Row 22 advances the checkpoint to `227010fe8720a58f35db866779266437ec8a2589`.
    A failed edit can leave a long hidden history. Look up the visible
    answer in the caller's thread and check the original sender and run
    before replacing it. A pending input card, an active goal or conflicting
    evidence blocks editing. Drop earlier conversation references on replay.
    Only edit turns that a single run can replace. A confirmed card reply
    starts a new run. Allow regeneration of that reply with distinct evidence.
    Drop saved conversation references from client replay submissions too.
    For older records without a run ID, only infer a source from a summary
    in a single user's history.
    Require one exact match at the 2,000-character storage limit and check
    that it is the newest visible run. Never infer from shared summaries.
    Edit preparation requires changed text and a successful answer. A raw
    replay marker cannot prove that replacement text differs. Keep the
    current client controls and defer broader retries until prior actions
    can be reconciled reliably.

15. **Stop incomplete tool calls after an interrupted stream.** [Pull request and checks](https://github.com/altakleos/hartmesh/pulls?q=is%3Apr+head%3Async%2Fdeerflow-interrupted-streams).
    Based on `b801afe821966ba1e5f369b2caaa892939801e47`, after [#892](https://github.com/altakleos/hartmesh/pull/892).
    Row 23 advances the checkpoint to `3ed609a87fa26c07fd983de25fa6bb485930a1be`.
    A provider can stop sending data after a complete-looking tool argument.
    Without a finish signal, drop pending calls before dispatch. Keep earlier
    results, visible text and usage. Explain the interruption in the subtask,
    batch and schedule views. Keep older receipts readable.
    Remove the provider's own copies of a dropped call so the next request
    cannot send it again. A `<think>` pair quoted in inline code does not end
    the reasoning around it. Match each subtask result to its dispatch when a
    provider reuses an ID. Close the preview of a file write that was cut.
    Recheck the journal and client together at row 187.
    Cancel pending batch follow-ups in the source transaction so a restart
    cannot admit more work after the stop. A claim skips a locked batch and
    still refuses its stopped work. An owner's refusal outlasts a shutdown.
    A batch write that has started finishes before a shutdown cancels it.
    Bring forward DeepSeek handling from row 39 and the Goal turn boundary
    from row 196. A preamble before unfinished work cannot satisfy a Goal.
    Check both ports again at their source commits.

16. **Replan steered work and refuse unreadable files.** [Pull request and checks](https://github.com/altakleos/hartmesh/pulls?q=is%3Apr+head%3Async%2Fdeerflow-steer-sandbox-reads).
    Based on `170592323facea7a1e9d0940affa36216a4d7926`, the head of [the row 23 change](https://github.com/altakleos/hartmesh/pulls?q=is%3Apr+head%3Async%2Fdeerflow-interrupted-streams).
    Rows 24 through 37 advance the checkpoint to `d4359068ac35dd701c82c07cece1e1cebf0d4fb9`.
    An instruction sent into a running reply replans before the guards check
    the next actions, and discarded delegations give their places back.
    Unlike DeerFlow, give the replan check to the next existing hook
    (`steer_replan_slot.py`), and let it charge finished subtasks when no
    token budget is on. Every separate hook takes one graph step per model
    call from `recursion_limit`; keep that count unchanged on later syncs.
    Charge a delegation's usage once to the message that started it. Reading
    a file that is not UTF-8 fails instead of returning damaged text, and a
    write stops when the existing file cannot be checked. A question or card
    stops subtasks still running and keeps their results. The disconnect rule
    of row 27 was already present and gained tests. Accept a Goal verdict
    followed by prose, but keep its strict validation. The `cross-spawn`
    7.1.1 pin of row 89 came with this change.
    The coordination task list and index, the Cua desktop teardown, the issue
    scorer and the veFaaS changes stay out with rows 25, 31, 34 and 36.
17. **Pause batches when a provider is down.** [Pull request and checks](https://github.com/altakleos/hartmesh/pulls?q=is%3Apr+head%3Async%2Fdeerflow-batch-outages).
    Based on `ad596fb920e220a233afd5f824f423d6b39c7cab`, the head of [the change for rows 24 through 37](https://github.com/altakleos/hartmesh/pulls?q=is%3Apr+head%3Async%2Fdeerflow-steer-sandbox-reads).
    Rows 38 through 60 advance the checkpoint to `c91576fead144d83f80edeeb25538a01bfe60f33`.
    Three provider outages in a row pause a batch until its owner resumes it.
    An item waits before its next try and keeps its attempt when the provider
    failed before any tool ran. Migration 0079 stores the wait. A rollback
    needs a live run or a durable record, and a waiting client receives only
    its own run's reply. Edits and retries keep attached images.
    The code of rows 39, 44 and 57 was already present and was checked again;
    row 44 adds a paragraph to the guide.
    The tutorials, shared skill views for batch items, computer-session close
    handling, linked-issue protection and nightly images stay out with rows
    41, 46, 55, 58 and 60.
18. **Share the channel catalog and recover from context overflow.** [Pull request and checks](https://github.com/altakleos/hartmesh/pulls?q=is%3Apr+head%3Async%2Fdeerflow-channel-confirmation).
    Based on `8d061cbb3025adce5976e61a2285f126a299190f`, after [the change for rows 38 through 60](https://github.com/altakleos/hartmesh/pull/972).
    Rows 61 through 106 advance the checkpoint to `756927684728c0de425b601f098bf686b0200569`.
    The built-in channels share one catalog. A request that is too long for the
    model is trimmed on the way out, without changing saved history. The
    question that opened the turn and input that arrives during it stay. Images
    returned by tools reach OpenAI-compatible models. JSON, CSV and Markdown
    exports keep exact values. The code of rows 63, 69, 76, 85, 89 and 90 was
    already present and was checked again.
    Site approvals, the external extension proposal template, coordination
    grant rotation, shared skill views and the send-pin spacer stay out with
    rows 68, 83, 91, 98 and 105.
19. **Continue long files and keep usage with its run.** [Pull request and checks](https://github.com/altakleos/hartmesh/pulls?q=is%3Apr+head%3Async%2Fdeerflow-run-accounting).
    Based on `d0ff19a34b1265c6aaa15c99b1616c8f8a979813`, the head of [the change for rows 61 through 106](https://github.com/altakleos/hartmesh/pulls?q=is%3Apr+head%3Async%2Fdeerflow-channel-confirmation).
    Rows 107 through 213 advance the checkpoint to `9a6a6089b1b911595edbb06b3809a07440abde27`,
    the end of the pinned range.
    Reading can continue partway through a long line. Interrupted, timed-out
    and waiting runs count in both usage stores, and a subtask's model calls
    count once for the run that started it. Sandbox launches are tracked by
    attempt, so an uncertain launch keeps its port. One damaged scheduled run
    does not stop the recovery of others. Goal updates in the live stream carry
    the full conversation. The scans for links and pytest names in tool results
    (rows 162 and 171) were rewritten, because upstream's became slow on crafted text.
    The code of rows 121, 126, 143, 169 and 208 came with rows 61 through 106.
    The main code of rows 115, 122, 125, 157, 159, 166, 168, 172, 196, 201, 202
    and 207 was already present and was checked again.
    The coordination worker runtime, upstream site, tutorials and timing data,
    the opt-in event store, the schedule owner filter and the other rows marked
    Defer stay out. Row 213 counts as an adaptation, but its main change,
    editing several places in a file at once, is held.
    The recheck of row 187 that the row 23 entry asks for is done in the
    journal and the client. The reference frontend trees for the entries from
    row 22 on are `32f125a4c13c996c3d94ec5620f3d79a54dbcda8` (row 22),
    `2df0b46d329e9e0d859b6f884a1912a7c4b1891f` (row 23),
    `4b4b316a8aea3629115d3fd47d6bd432df3b4473` (row 37),
    `d604d72add55aee3eff42a506425be3a208e926c` (row 60),
    `fbed0ebe8ec9352ace60145ec96f10ded538889f` (row 106) and
    `5239ff642aa6590695cca309742bd25278b92cf7` (row 213).

## Local MCP behavior to preserve on sync

In `mcp/tools.py`, preserve the local result conversion alongside row 179.
Include distinct JSON details once, including for errors, after translating
local paths. Keep `_prepare_server_client` wired to `remote_calls.py` for
remote discovery and invocation so service confirmations and client metadata
survive updates to the adapter.

## Early port beyond the fixed target

DeerFlow `77d15401dca255ef8b238b8a61bb24de16ca000b` (#9252) supplied
the model fallback configuration, resolver, factory exclusions, lead,
embedded and subagent wiring, per-model circuits, retry and switch events,
vision selection and regression tests. This port advances neither the
checkpoint nor the inventory. The Compose renderer additionally checks
cross-references. Preserve endpoint restrictions, key selection and session
checks. Profiles without a chain kept their policy fingerprints through this
port; the product's model handler below has since changed every profile's
fingerprint once. Keep credentials out of diagnostics and nested policy settings.
DeerFlow's loops still release a half-open probe around the switch event, but
the product's handler sends no switch event (see 13 below), so no switch
event is ever interrupted.

Row 84 (`d127ddb79`) is reconciled with the switch in both call paths. A
backup model gets history trimmed to its own window at the switch and on
later calls, and tool images follow the backup's own vision setting. Keep the
upstream smaller-window trimming test. At #9252 retest
retry exhaustion, open circuits, authorization, redaction, non-switching
errors, graph reuse, vision, and client and subagent construction. Keep
the product stream silent on model changes. Adopt the reference frontend
only through its normal checkpoint. Reconcile examples and Helm versions
with the newer local schema and keep operator instructions in Compose.

## The product's model handler

Runs build `ModelSwitchMiddleware` (in the harness, beside DeerFlow's
handler: `model_switch_middleware.py`), a subclass of DeerFlow's
`LLMErrorHandlingMiddleware`. DeerFlow's file also carries
local changes, so compare both on each sync. The subclass overrides the methods DeerFlow's two call loops call
and copies neither loop. Where the product's files now differ from DeerFlow's,
each with the test that breaks when a sync drops it (`sync pins` is
`tests/test_model_switch_sync_pins.py`, `privacy` is
`tests/test_failed_model_call_privacy.py`):

1. `tool_error_handling_middleware.py`: `_build_runtime_middlewares` makes
   the subclass in both branches. Without a chain it passes the asked row as
   `asked_model` and leaves `primary_model_name` unset, so the breaker key and
   the policy parameters keep their values. Sync pins:
   `test_the_handler_built_for_a_run_is_the_products`,
   `test_without_stand_ins_the_handlers_policy_is_deerflows`.
2. `agents/lead_agent/agent.py`: `build_middlewares` passes the builder
   DeerFlow's arguments, which names `primary_model_name` only with a
   chain, and then calls the built handler's `ask` with the run's model, so
   the handler names the row asked with no chain too. Sync pins:
   `test_the_lead_agents_actual_assembly_builds_the_products_handler`.
3. `qualified_types` in the same file lists the subclass beside DeerFlow's
   class. Sync pins:
   `test_a_run_holding_the_products_handler_still_qualifies_its_outputs`.
4. `RunJournal.on_llm_error` in `runtime/journal.py` records a public class
   and the HTTP status, never the error's text, read by the called
   provider's signs (`class_from`). The handler names that provider
   in `call_failures.CALLED_PROVIDER` around each attempt, and
   `on_chat_model_start` keeps it for the call; it stays in the process, off
   the messages stream. Sync pins:
   `test_the_journal_records_a_failed_calls_class_and_status_never_its_text`,
   `test_the_journal_reads_the_named_providers_signs`;
   privacy: `test_a_run_whose_keys_all_fail_keeps_the_providers_words_private`,
   `test_an_answer_streams_no_model_provider_id`.
5. `RunJournal.on_chain_error` records `run.error` for a failed model call by
   the class its `llm.error` read, kept beside the error;
   `runtime/runs/worker.py` records and streams the sentence of a failed
   call that got out of the run (`_escaped_model_failure`). Sync pins:
   `test_a_failed_call_that_escapes_the_run_has_one_class_in_both_events`;
   privacy:
   `test_a_run_whose_model_error_escapes_the_graph_records_the_sentence`.
6. Background model calls log a failed call's status and code, never its
   text, and after silence alone its type and frames too, through
   `call_failures.log_failed_call`: the title
   (`title_middleware.py`), the summary (`summarization_middleware.py`), the
   goal evaluator (`worker.py`), follow-up suggestions
   (`app/gateway/routers/suggestions.py`), input polishing
   (`app/gateway/routers/input_polish.py`), drafting a goal from a chat
   (`app/gateway/routers/threads.py`), document summaries
   (`projects/summaries.py`) and the skill security scan
   (`skills/security_scanner.py`). DeerMem's `core/updater.py` does the same
   with its own helper, as DeerMem imports nothing from the rest of
   `deerflow`. Privacy: the
   `test_a_failing_*` and `test_failing_*` tests, one for each.
7. `runtime/runs/terminal.py` is the product's own file: its
   `MODEL_REFUSED_ERROR_REASONS` holds `key_refused` and `limit_reached`.
   `tests/test_run_worker_rollback.py`:
   `test_run_agent_marks_llm_error_fallback_as_error_status`.

The handler's policy parameters match DeerFlow's, but the assembly
descriptor names the class, so each profile's policy version and assembly
fingerprint change one time with this switch, chain or none.

A sync keeps all of these, and keeps the loops calling the overridden methods
with the same names and parameters; the last sync pins fail if a DeerFlow
method the class overrides is renamed, loses a parameter, or is no longer
called. A new DeerFlow failure reason must be mapped in `_classify_error` and
`models/call_failures.py`; `RETRIED_4XX` there must stay the 4xx statuses
DeerFlow retries (`test_the_4xx_statuses_that_refuse_nothing_are_those_deerflow_retries`). `TOO_LONG` stays unused until DeerFlow reports an
over-long conversation as its own reason.

### Stand-ins, key states and probes

The product's line of stand-ins, its key states and its probes differ from
DeerFlow's fallback behaviour in these further places, again each with its
pin (`ST` is `tests/test_model_stand_ins.py`, `KSR`
`tests/test_model_key_state_runs.py`, `KCR`
`tests/test_model_key_check_runs.py`, `KS` `tests/test_model_key_states.py`,
`KC` `tests/test_model_key_checks.py`):

8. The line itself. DeerFlow takes a row's `fallbacks` from the model list;
   the product writes every row's line (its own keys first, then the default,
   then the other rows, cut at DeerFlow's bound) over the list
   (`config/company_keys.py`, `_place_lines`), and a list's own `fallbacks`
   give way. `config/app_config.py` gains the accessors the line reads by,
   and `config/model_config.py` describes `fallbacks` as written by the
   Gateway, a list's own value accepted and not used.
   `tests/test_model_line.py`:
   `test_each_entry_knows_its_key_its_address_and_its_model`,
   `test_a_field_replaced_on_the_loaded_configuration_reaches_the_next_merge`.
9. Who stands in on which failure. DeerFlow switches on its own reasons;
   the handler also moves to a row's next key at once on a provider's sign
   (a reached limit, a refused key, a retired model) or HTTP 401 and 404, and
   treats a rejection through another company's key of the same model as a
   different model's. Sync pins and `ST` cover the loop's calls.
10. The clients' own retries. `models/factory.py` (`create_chat_model`'s
    `client_retries`, `_client_retries_off`), `models/fallbacks.py`
    (`client_retries_for`; `resolve_model_fallbacks` builds stand-ins with
    none), the lead agent's `_assemble_lead_agent_body`, the embedded
    client's `_ensure_agent_with_policy` and the subagent executor's
    `_create_agent`. `ST`:
    `test_with_a_stand_in_the_clients_own_retries_are_off`,
    `test_each_family_makes_one_call_with_its_clients_retries_off`,
    `test_a_class_with_its_own_retry_loop_makes_one_attempt_of_it`,
    `test_a_lone_row_is_built_with_the_retries_its_client_was_given`,
    `test_a_subagents_model_is_built_without_its_clients_retries_when_a_stand_in_may_answer`;
    `tests/test_client.py`:
    `test_builds_the_model_without_its_clients_retries_when_a_stand_in_may_answer`.
    The lead agent's bootstrap build has no pin of its own.
11. Silence. DeerFlow waits out a silent call's full retries; the handler
    gives it one attempt while another place is left and then a first-piece
    limit at that address, and a wait for a pacing slot
    (`models/request_admission.py`, `slot_taken`) is not silence. `ST`:
    `test_silence_gives_one_attempt_and_later_places_the_first_piece_limit`,
    `test_a_wait_for_a_pacing_slot_is_not_counted_as_silence`.
    `Retry-After` too: DeerFlow waits what the provider asks within its own
    budget; the handler's `_max_attempts_for` gives one attempt when the wait
    asked is over 10 seconds (`LONG_WAIT_MS`) and another place is left, and
    `_build_retry_delay_ms` waits 30 seconds at most (`LAST_WAIT_MS`) when
    none is. `ST`:
    `test_retry_after_over_long_wait_ms_ends_attempts_with_a_place_left`,
    `test_a_lone_row_waits_no_longer_than_last_wait_ms`.
12. Fingerprints. The descriptor names the line's identity
    (`ModelFallbacks.identity`, `row_identity_config`) in the lead agent,
    the subagent executor and `model_content_compatibility_middleware`, so
    a state that sets a key aside changes no fingerprint. `KSR`:
    `test_a_runs_fingerprint_is_the_same_before_during_and_after_a_state`,
    `test_a_subagents_fingerprint_is_the_same_before_during_and_after_a_state`.
    The lead agent's `build_middlewares` and `_build_runtime_middlewares`
    also hand the handler an empty chain that carries an identity; no test
    pins that alone.
13. Events. `runtime/events/catalog.py` adds `llm.stand_in`, written by
    `RunJournal.on_custom_event` and, for a subagent, by the task tool's
    `_report_stand_ins` and the token collector. `RunJournal.on_llm_error`
    marks `administrators_only` a failure the call moved on from to another
    of that model's keys (`same_model_next`), and the run-events route
    (`app/gateway/routers/thread_runs.py`, `list_run_events`) lists a
    person's events through `call_failures.person_view_of_run_events`.
    DeerFlow's switch event is not sent: the handler's
    `_emit_fallback_event` and `_aemit_fallback_event` return `None`, and
    the worker withholds `llm_model_fallback` (`_WITHHELD_CUSTOM_EVENTS`),
    so a switch is told only by `llm.stand_in`.
    `tests/test_worker_withholds_model_fallback.py`:
    `test_a_person_is_not_told_another_key_answered`,
    `test_the_notice_is_dropped_for_a_subagent_too`;
    `tests/test_run_event_stream_contract.py`:
    `test_contract_and_runtime_catalog_have_the_same_fixed_events`; `ST`:
    `test_another_model_answers_and_the_run_says_which`,
    `test_a_reply_by_the_same_model_on_its_second_key_leaves_the_person_nothing_of_the_first`;
    privacy:
    `test_a_failure_the_rows_next_key_answered_for_is_an_administrators_alone`;
    `tests/test_task_tool_usage_recorder.py`:
    `test_a_subagents_stand_in_is_stored_once_in_its_parents_run_events`;
    `tests/test_run_events_endpoint.py`:
    `test_a_person_reads_no_client_class_and_no_stored_words_of_a_failed_call`.
14. What a run found. The worker's `_run_agent_measured`, the embedded
    client's `_stream_releasing_run_findings` and the subagent executor's
    `stand_ins` keep a run's findings until it ends. `ST`:
    `test_a_run_that_fails_or_is_stopped_forgets_what_it_found`,
    `test_a_subagent_reads_its_parents_findings_by_run_id`;
    `tests/test_client.py`:
    `test_an_embedded_run_forgets_what_its_model_calls_found_when_it_ends`.
15. Key states. `models/factory.py` builds a row in a state as a model that
    sends nothing (`UnansweredChatModel`) and builds an entry only for a line
    that holds it (`_may_build`); memory's `_host_default_llm` reads the
    default as it is at each update, and DeerMem's updater logs an update
    that could not ask in one line; the embedded client's graph cache key
    holds the states. `KS`:
    `test_a_row_that_cannot_answer_is_built_as_a_model_that_sends_nothing`;
    `KSR`: `test_while_a_key_is_in_a_state_no_call_through_it_reaches_the_model_provider`,
    `test_memory_asks_the_default_model_as_it_is_at_each_update`,
    `test_a_memory_update_that_could_not_ask_is_logged_in_one_line`;
    `tests/test_model_line.py`:
    `test_an_entry_of_another_rows_key_builds_only_for_a_line_that_holds_it`;
    `tests/test_client.py`: `test_recreates_agent_when_key_states_change`.
16. Probes. The worker holds a run for a due probe (`_checked_before_run`,
    bounded, for the row `_row_asked` reads), the Gateway's `deps.py`
    registers the sender and refreshes the states at each admission, and
    `app.py` mounts the `model_states` router. `KCR`:
    `test_thirty_messages_at_once_wait_for_one_check_and_are_answered`,
    `test_the_gateway_sends_checks_from_its_start_until_it_stops`,
    `test_a_state_another_process_ended_is_left_from_the_next_run_built_with_the_gateways_configuration`;
    `KC`: `test_a_custom_agents_own_model_is_the_row_its_run_waits_for`;
    `tests/test_model_key_check_commands.py`:
    `test_check_again_refuses_members_and_runs_out_of_budget`.

DeerFlow's per-model circuits and retry events stay as the port left them;
its switch event is withheld (13). The line, the states and the probes are the product's own;
a sync that brings DeerFlow a line of its own must decide which one writes
`fallbacks`.

### Model administration

Keep the AI models view in `frontend-hm` connected to the administrator
routes. A change to the active set can move the default and change who
pays for messages. Test the confirmation flows in `ai-models.spec.ts`
and company key setup before adopting changes to model selection.

Check that search credentials still use their dedicated editor and that
the shared catalogue endpoint still serves model setup. The notice in
Settings uses a separate query with a deadline so an unavailable list
cannot block the other actions. A save or key check has its own lifecycle.
Exercise `model-notices.spec.ts` and `search-key.spec.ts` when adapting
the settings UI.

### Model selection and answer metadata

Keep the runtime boundary between model preferences and resolved routes.
The Gateway snapshots the available rows for a run. A preference can
outlive its entry in the catalogue. Preserve that preference when choosing
a substitute and keep disabled rows out of automatic retries too.

When adapting the model factory, run worker or journal, check these paths.

- `test_model_choice_store.py` covers concurrent changes to the default and
  the availability of the last route. Revision 0072 stores the choices.
- `test_model_not_offered.py` exercises admission with stale settings.
  `test_model_switch_sync_pins.py` checks the middleware's upstream surface.
- `test_answer_history.py` covers revision 0074 and the link from usage to
  the original answer. Do not reconstruct a completed call from the current
  catalogue.
- `test_ai_models_routes.py` and `test_model_notices.py` check the
  administrator view and when an outage is resolved. Keep restricted
  metadata out of member responses.

### Reply history and delivery

Preserve the link between an answer and its original message ID when adapting
the journal or worker. A branch copies that link into its initial history.
Regeneration can hide that history, so check visibility before suppressing
a repeated explanation. Run `test_answer_captions.py` and
`test_continue_shared_conversation.py` after changing either path.

Keep `serialize_for_stream` on both the worker's values path and
`_serialize_preview_chunk`. Filter events before publishing them so replay
gets the same result as a live reader. Model metadata can also appear
in stored responses. Apply the reader's projection to those
responses without rewriting tool arguments. Retain the application failure
marker in `person_view_of_messages` so clients can translate errors and
offer a retry. Check `test_model_response_views.py` and
`test_resend_chat_input.py`.

When changing channel delivery, look up the answer by run ID. Verify that
an overlapping run cannot supply the label for an earlier message with
`test_channel_answer_line.py`.

## Integration order and regression cases

- **Row 1 and early ports.** A person can connect two workspaces and unlink
  one without stopping the other. Reject mismatched attempts, revoked receipts,
  disabled owners and managed bot codes. A local bot can still chat after
  unlinking. Test notification recovery for the last revoked account.
  Reject ambiguous shutdown requests from older clients and keep managed
  Telegram bots out of personal controls during upgrades. Race code issuance
  against revocation and retry a failed WeChat notification-context write.
  An administrator can turn off a shared channel after confirmation. Check the
  role after reload, refuse shared setup by a personal token and reject a
  stale recording before reading it.
- **Rows 2–24.** Release short-lived sandbox clients only after dependent writes
  finish. Reject links out of tool storage (159). Use an append-only migration
  for retry arbitration, including upgrade locking (25) and failed prerequisites
  (201). Prove that an old failed item cannot start twice. Keep accounting
  across context updates (30), long-path projection (57) and both interrupted
  stream guards (39) together with their prerequisites. Keep input files intact
  on export failure and expose a replay gap after cleanup.
- **Rows 25–80.** Reconcile wait and cancellation against the correct run,
  including the early cleanup fix (172). Verify that queued messages cannot
  answer a later question (164). Exercise the effective provider extras (207),
  current file permissions, channel coexistence and scheduler error isolation.
  Pair the dependency override with 89 and provider cleanup with 121.
  Qualify batch outage handling with shutdown, backoff and unused-attempt
  fixes (157, 166, 168). Never retry an action whose outcome is uncertain.
- **Rows 81–124.** Recover from oversized model requests with the full trimming
  series (126, 143, 169, 208). Preserve the current question and its evidence.
  Check tool history with repeated identifiers (187), sandbox start timeouts
  and operator-selected defaults. A missing stream or broken output must
  remain distinguishable from success.
- **Rows 125–172.** Check client installation and cache refresh across peers,
  scheduled recovery with damaged records, terminal usage and cancelled
  cleanup. Verify durable work survives upgrades without a second admission.
- **Rows 173–213.** Check Goal evidence against the current turn, keep raw
  approval results distinct from notices, and preserve caller-owned schedules.
  Verify no worker wakeup, desktop controller, cross-owner schedule control
  or unreviewed release trigger is enabled. Recheck earlier ports against
  the full target and review the cumulative implementation.

## Earlier decisions revisited

The [previous adoption](2026-12-04-upstream-adoption.md#subsequent-adoptions)
records follow-up work on case-sensitive storage identities, interrupted
sandbox recovery, queued attachments, edited-turn approvals and historical
links. Preserve those implementations and exercise them on related changes.
A new container is insufficient proof of whether an earlier command completed.
Conversation transfers still require an authorized destination and delivery
evidence. Keep provider credentials scoped to their current owner. New worker
grants, parent wakeups and automated answers need equivalent admission,
revocation, cancellation and settlement before enabling them.

## Source decisions

| Row | DeerFlow | Decision | Scope and rationale |
| ---: | --- | --- | --- |
| 1 | `83ed7ff98` | Adapt | Separate personal unlink from confirmed administrator shutdown. Match a live receipt to the exact attempt and workspace. Keep managed Telegram separate and restore local notification bindings after unlink. Retain the existing bot setup and code dialogs. |
| 2 | `43486ed2d` | Defer | The optional Cua sidecar adds desktop control, observation storage and takeover. Revisit after per-owner authorization, approval, data retention and revocation are verified for both drivers. |
| 3 | `c3912a489` | Adapt | Release tool-only AIO leases after output persistence and worker drain. Keep exact producing clients, managed paths and resident execution ownership. |
| 4 | `aeb8e31f8` | Adapt | List local terminal history and verify the owner before resuming. The terminal is embedded. Keep signed-in conversations in the Web UI and omit the SDK lookup across all users. |
| 5 | `21eb03f13` | Adapt | Keep prior history when a capture has no usable text. Check the actual saved slice after truncation so whitespace alone cannot evict a source. |
| 6 | `1494b049a` | Adapt | Advance the retry generation atomically on failed-item reset. Append its nullable column after 0066_brief_changed_at and retain lease, usage and cancellation checks. |
| 7 | `27693b167` | Defer | Website publication uses upstream environments, secrets and release ownership. Revisit only for an independently authorized site deployment. |
| 8 | `f9de6243d` | Adapt | Retry malformed FTS queries as tokens. On index failure, search the same user, agent and category in saved facts. Keep search terms and identifiers out of diagnostics. |
| 9 | `76fe45720` | Adapt | Resolve relative or invalid report bases in the sandboxed preview and handle target-only bases. Keep existing content restrictions and omit upstream authenticated asset inlining. |
| 10 | `3d02b936e` | Adapt | Emit a replay gap on a valid cursor after in-memory cleanup, including a completed run reloaded from durable storage. Keep active streams on their original worker. |
| 11 | `f064b3f42` | Adapt | Reject input aliases, including changes during formatting or opening. Check the opened report before truncation to preserve access rules on shared storage. |
| 12 | `fb5fe8d6f` | Adopt | Load origin TLS trust off the event loop during DingTalk client setup. Preserve cancellation safety and specify the upload content type explicitly. |
| 13 | `f590e4d08` | Adapt | Keep the system rules stable across tool calls. Render live checkpoint data only in model requests. Defer whole-history caching until it can preserve compaction order and revoke old context without adding hidden turns to history. |
| 14 | `ace0aa938` | Adapt | Reject empty benchmarks and compare shared evaluations with equal weight. Handle missing IDs, display incomplete comparisons in both reports and keep report labels and notes as text. |
| 15 | `e6ef3da06` | Adapt | Use the release catalog and effective request settings to omit unsupported sampling fields on official GPT-6 Responses routes. Preserve compatible endpoints and disabled reasoning. |
| 16 | `480c359e1` | Defer | The product has no configurable code-point truncation marker. Revisit if a client introduces that helper. |
| 17 | `c93afef8b` | Defer | The capability-center plugin editor is absent. Revisit localized parser errors if that editor is introduced. |
| 18 | `fd3cfb98b` | Adapt | Expose the existing OpenSandbox and Tenki extras to builds without enabling them by default. Omit Boxd until that provider is supported. |
| 19 | `f8a15a817` | Defer | The veFaaS adapter is absent. Include its path alias checks when qualifying the complete provider with managed storage. |
| 20 | `1c74f95fb` | Adopt | Correct the Chinese development instructions to identify the backend working directory and the home override. |
| 21 | `feba1a158` | Adapt | Check required top-level JSON keys on complete bounded reads through current storage authorization. Preserve the distinction between unchecked and invalid output. |
| 22 | `227010fe8` | Adapt | Resolve visible replay sources and omit stale references. Require a successful answer and changed text during edit preparation. Revisit failed and unchanged turns once prior side effects can be reconciled. |
| 23 | `3ed609a87` | Adapt | Suppress unfinished tool calls on interrupted streams. Preserve run evidence and teach the product client the new subtask stop reason. |
| 24 | `09ab6527c` | Adapt | Use extended Windows paths for projection staging while preserving local skill ownership checks and CI policy. |
| 25 | `6c87b6f2e` | Adapt | Reserve the SQLite writer before a versioned upgrade reads the revision. Leave task listings and the coordination index out until the task and grant store is integrated. |
| 26 | `74a46bddf` | Adopt | Show the saved top-of-mind summary in the TUI memory command, tolerating incomplete data. |
| 27 | `38f2f5051` | Adapt | Apply disconnect cancellation only to the stream creator, preserving scoped idempotency and observer access checks. |
| 28 | `e177b94d4` | Adapt | Accept a complete leading JSON result followed by prose. Retain strict Goal verdict validation and reject ambiguous or incomplete structures. |
| 29 | `48253446c` | Adapt | Reject non-UTF-8 reads and block writes when the existing file cannot be checked. Preserve authorized managed and remote paths. |
| 30 | `c7c9e6a2b` | Adapt | Charge the original dispatch exactly once, including after steering. Test the actual graph. Request-only context leaves no synthetic turn for the usage scanner to skip. |
| 31 | `8e5bba126` | Defer | The teardown fix is specific to Cua. Include it when desktop session ownership and driver integration are approved. |
| 32 | `275bbefbf` | Adapt | Replan pending Steer input before downstream guards and release discarded delegations while retaining extension order, accounting and approvals. Run the check inside the next existing hook, not as a hook of its own, so that steering adds no graph step per model call. |
| 33 | `80ffe5163` | Adapt | Take the corrected cross-spawn override from row 89 in the product workspace, skipping the interim version. |
| 34 | `f877333e9` | Defer | The issue scorer sends issue text to a configured evaluator and assumes upstream labels. Reconsider with an approved triage workflow, label mapping and data boundary. |
| 35 | `8e209dc14` | Adapt | Allow literal bracketed words in ordinary prompts while retaining the existing guard for known incomplete suggestion prompts. The product has no upstream template picker. |
| 36 | `a00454e09` | Defer | The veFaaS readiness, startup and error changes require its missing provider. Revisit with the provider and its ownership and teardown tests. |
| 37 | `d4359068a` | Adopt | Use the patched MiniMax preset so reasoning survives tool turns without changing ordinary response whitespace. |
| 38 | `c94f2c481` | Adapt | Reject rollback without durable acceptance or a live executor. Carry the authorized cancelling actor through both APIs and keep uncertain results distinct. An interrupt still stops the local worker when its write fails. |
| 39 | `ad3a71279` | Adopt | Apply the interrupted tool-call stream guard to DeepSeek-family adapters as well. |
| 40 | `13d093adf` | Adapt | Return only a run's own checkpoint to wait callers, falling back to status after pruning and rechecking membership before delivery. |
| 41 | `b30e5019c` | Defer | The tutorials describe the separate upstream Compose stack. Revisit if HartMesh ships the tutorial site or equivalent commands. |
| 42 | `388a01b28` | Adopt | Normalize parsed fact times to UTC and use the latest confirmation as the extension reference. |
| 43 | `1dddf9efc` | Adapt | Pause durable batches on repeated provider failures, preserving attempt, usage and lease state with the delayed retry and shutdown fixes. |
| 44 | `55dea39d9` | Adapt | Check the resolved actor and final runtime name before shared setup. Preserve personal named setup, instance restrictions and internal owner checks. |
| 45 | `2b864c30e` | Adopt | Center bounded LightRAG excerpts on matching terms while keeping the original head fallback for sparse matches. |
| 46 | `79448fc35` | Defer | Sharing a pinned lead projection with durable items changes view isolation and teardown. Revisit with row 98 after revocation, ownership and stale-pin recovery are demonstrated for supported providers. |
| 47 | `8dcc2bf64` | Adapt | Keep a visible `/skill-name` command on edits and resolve it under current access. The product has no `@` picker, so drop API skill and extension selections that the sender cannot see in the edited text. |
| 48 | `67251896c` | Adopt | Skip scans for absent run-event rows and empty histories during in-memory deletion. |
| 49 | `7565dec44` | Adopt | Keep destructive-command detection linear on repeated input without losing existing matches. |
| 50 | `3e6ccdc56` | Adopt | Keep Feishu mentions from rich-text posts using text or a user identifier. |
| 51 | `5a96061e4` | Adopt | Use configured alias pricing for dated model snapshots only when exact pricing is absent. |
| 52 | `bcbc0706b` | Adapt | Use the installed backend environment for upgrades. Pair deferred installation with refreshed extras detection in row 207 and preserve explicit config selection. |
| 53 | `e2553382e` | Adapt | Check literal Markdown headings on complete bounded reads under existing storage authorization, with the parser declared in harness dependencies. |
| 54 | `7d59828c1` | Adopt | Reject length-capped rewrites instead of returning incomplete polished input. |
| 55 | `1c3b816bb` | Defer | The shielded follow-up close logic requires Cua. Include it with both earlier computer session patches when that feature is enabled. |
| 56 | `1417300e9` | Adapt | Retain inline images through authorized retries and edits while preserving upload provenance, current access and original user text. |
| 57 | `bf82c6af8` | Adopt | Use extended Windows paths consistently for projection locks, parser reads and long-path probes. |
| 58 | `751b48994` | Defer | Linked-issue protection depends on the omitted stale closure policy. Reconsider if the repository adopts automatic closure. |
| 59 | `71f1e6f60` | Adopt | Track detached MCP owner shutdown across loop eviction and cancellation until cleanup finishes. |
| 60 | `c91576fea` | Defer | The nightly overlay would run another distribution's images. Revisit with matching HartMesh artifacts and upgrade qualification. |
| 61 | `fbbe68c53` | Adopt | Move WeChat TLS and media type lookup off the event loop and close late clients when channel state changes. |
| 62 | `f52d78b1b` | Adapt | Share built-in channel metadata across registration and credential handling while keeping managed Telegram, notification preferences and webhook dispatch distinct. |
| 63 | `44eb525c8` | Adapt | Commit Slack and Telegram code consumption, binding and receipt together. A duplicate can confirm only the same live generation. Protect account holds and managed bot codes. |
| 64 | `9ecc73c99` | Adapt | Resolve effective Compose socket, port and bind host before start without logging the rest of the environment or changing bind defaults. |
| 65 | `d1cbabf5f` | Adapt | Support the H3 request format explicitly and retain the legacy MiniMax selection for existing installations. Avoid echoing provider error bodies. |
| 66 | `f99a36b0c` | Adopt | Bound regex time across a local grep operation and report exhaustion distinctly from an empty match set. |
| 67 | `2f0f4c0e8` | Adopt | Keep nonblank Feishu post titles, including posts without body text. |
| 68 | `190f2d912` | Defer | Upstream site reviewers have no role in this repository. Reconsider with an approved deployment and local ownership rules. |
| 69 | `abd7f183a` | Adapt | Apply atomic confirmation to the other built-in channels. Preserve private routing context and refuse old receipts after transfer, unlink or provider removal. |
| 70 | `4bdfc7369` | Adopt | Write losslessly representable DECIMAL values as JSON numbers and reject lossy exports before replacing results. |
| 71 | `53c29065d` | Adopt | Prepare TLS state off the event loop while preserving probe deadlines, proxy handling and cleanup. |
| 72 | `1ee6407cb` | Adapt | Test provider coexistence, scoped message routing and credential-safe failures against the local channel controls without importing upstream CI triggers. |
| 73 | `0c9dccd08` | Adopt | Keep prewarm URL and traceback detection linear on long input. |
| 74 | `036766f15` | Adapt | Retain exact-client recovery and fresh authorization after loss. Extract generation-fenced provisioner cleanup without default transparent restart or reuse on uncertain liveness. Unlike upstream, cleanup also removes a Service without a UID mark while its verified Pod still exists. |
| 75 | `f7bf72e22` | Adapt | Keep bounded, transactional inserts and existing item ceilings. Require template expansion to pass ordinary item validation, dependency checks and replay admission. |
| 76 | `99b260dcc` | Adapt | Distinguish failed remote reads from literal error-prefixed content before editing or checking deliverables. Retain managed-path validation. |
| 77 | `52e78271f` | Adopt | Document the 50-result limit for each arXiv search and how to report limited coverage. |
| 78 | `020b6676d` | Adapt | Index in-memory operations by thread and idempotency key, keeping actor scoping and index cleanup on replacement and deletion. |
| 79 | `4d3a5322c` | Adopt | Normalize malformed stored timezone errors in automatic and manual runs so only the affected schedule is paused. |
| 80 | `0ada4173a` | Adopt | Roll back failed FTS fact replacement so the prior index entry remains searchable. |
| 81 | `515d82d29` | Adopt | Rotate E2B warm eviction attempts when one termination remains unconfirmed without freeing its capacity prematurely. |
| 82 | `55576b218` | Adopt | Convert nested JSON values consistently and reject ambiguous map keys before writing. |
| 83 | `910848580` | Defer | The upstream proposal template routes contributors to a different organization. Revisit if HartMesh adopts a separate hosting and review process for new extensions. |
| 84 | `d127ddb79` | Adapt | Trim the outgoing request only, keeping current input, injected context and tool pairs intact. Combine with rows 126, 143, 169 and 208 before enabling recovery. |
| 85 | `49400e077` | Adopt | Find TUI resume titles using recent activity so recently updated older conversations remain discoverable. |
| 86 | `591d1af78` | Adapt | Preserve literal text in Markdown table exports and verify the rendered values against the product parser. |
| 87 | `8a9cb50ba` | Adopt | Strip hidden upload and activation blocks in linear time for memory and workspace search. |
| 88 | `da57678ad` | Adapt | Validate DingTalk delivery keys and recipient failures without logging bodies. Keep uncertain delivery distinct from confirmed rejection before retry. |
| 89 | `dfce44edb` | Adopt | Pin cross-spawn 7.1.1 in the product workspace and frozen lockfile, brought forward with row 33. |
| 90 | `872faafee` | Adopt | Report Redis replay gaps for valid cursors even if cleanup races the initial read. |
| 91 | `d0c0d6875` | Defer | Grant rotation is specific to the deferred coordination worker runtime. Reconsider with live revocation, cancellation and delivery authority integrated into current work execution. |
| 92 | `6da3fc1f1` | Adopt | Construct inbound attachment clients off the event loop and drain late construction on cancellation. |
| 93 | `b025bc147` | Adopt | Redact valid card numbers in additional grouped formats and retain the checksum filter. |
| 94 | `b318fe138` | Adopt | Use the loopback bind choice for OrbStack while preserving explicit host settings. |
| 95 | `00621b205` | Adopt | Bound sandbox audit pattern growth while preserving existing classifications. |
| 96 | `ec4783552` | Adopt | Serialize nested values as readable text in CSV, Markdown and console output. |
| 97 | `5588992ba` | Adopt | Explain encoding errors for readable non-UTF-8 input while preserving other CSV diagnostics. |
| 98 | `0e4afd8b1` | Defer | The checkpointed lead view depends on row 46. Revisit both when resumed and durable runs enforce current skill permissions without broadening child views. |
| 99 | `0bb27ea6b` | Adopt | Keep code-hint detection linear on blank lines while retaining indentation support. |
| 100 | `7fdea983c` | Adopt | Diff workspace snapshots off the event loop and drain cancellation before removing the baseline. |
| 101 | `cb783f4a2` | Adapt | Enable Claude prompt caching on explicit API-key presets and forbid silent fallback to local CLI credentials for managed providers. |
| 102 | `e3b890c3c` | Adapt | Project tool images into model-compatible content on vision routes. Keep generated image messages out of human input, approval and sender attribution. |
| 103 | `63953fe95` | Adopt | Bound the number and length of messages included in follow-up suggestion prompts. |
| 104 | `dafb6c56d` | Adapt | Override ExcelJS unzipper in Office Preview and verify the lockfile, notices and shipped worker against the bounded preview tests. |
| 105 | `256ed0a5a` | Defer | The product virtual list has no send-pin spacer. Reopen if scroll anchoring adopts one with content after the messages. |
| 106 | `756927684` | Adapt | Exercise lease failover around commit boundaries and isolate MCP shutdown tests while retaining local CI timing policy. |
| 107 | `21c865aab` | Adapt | Bound local startup and track uncertain launches by exact attempt identity. Do not free a port or tear down another owner's resources before reconciliation. |
| 108 | `8bec5296e` | Adopt | Match incoming Feishu image filenames to detected byte formats while preserving safe filenames for unknown formats. |
| 109 | `fc0702ae5` | Adapt | Share capacity failures among overlapping acquisitions for the same scoped lease only. Allow later independent retries after the original group drains. |
| 110 | `803d06b4a` | Adapt | Allow column-based continuation across long lines while preserving managed read authorization, truncation budgets and repeated-read detection. |
| 111 | `2dcb30d38` | Adopt | Treat nonzero WeChat errcode as rejection even with a successful ret and avoid including untrusted acknowledgement data in errors. |
| 112 | `c2c481478` | Adopt | Disable automatic ServiceAccount tokens and service links on sandbox Pods. |
| 113 | `9fbb35e4b` | Adopt | Neutralize untrusted page text and element names in browser tool results before model consumption. |
| 114 | `bf7baea89` | Defer | Eight shards would replace locally measured runner allocations. Revisit after comparing equivalent collection, elapsed time and cost on the same suite. |
| 115 | `71d6e30ca` | Adapt | Keep the system prompt stable when tools first add durable data, preserving signed thinking blocks and local tool-error handling. |
| 116 | `d59114121` | Adopt | Place activated skill content before task text while retaining task delimiters and selection checks. |
| 117 | `35e285c7c` | Adopt | Declare provisioner_url and warn without credentials when the API key is configured alone. |
| 118 | `04f741060` | Defer | Upstream timings omit HartMesh tests. Refresh estimates from successful local-project CI samples with the current test IDs. |
| 119 | `56c5587d9` | Adopt | Isolate local skill cache refresh tests from shared resets. |
| 120 | `460ff9870` | Adapt | Use uploaded dictionaries to interpret fields after schema checks. Treat document text as untrusted and surface discrepancies before reporting results. |
| 121 | `be8275780` | Adapt | Validate successful provisioner payloads before probing. Use fenced cleanup only for confirmed creations and preserve uncertain transport outcomes. |
| 122 | `ac49400b3` | Adopt | Reject blank TUI resume values before starting a run. |
| 123 | `555ed5ad6` | Adapt | Decode complete serialized tool calls for display and export, preserving malformed and duplicate-ID safeguards and independent file-delivery evidence. |
| 124 | `4261629e1` | Adopt | Separate E2B warm reuse from cold capacity waits while respecting the per-thread acquisition lock. |
| 125 | `192f741ff` | Adapt | Cache the live authorization configuration, signature and provider together on both sync and async paths. Preserve off-loop lookup and refusal on failure. |
| 126 | `5d3b3de8e` | Adopt | With the context guard, allow an exact-fit active turn to shed all older history. |
| 127 | `bbc4c23bb` | Adapt | Advance the run lease clock in rollback tests while retaining real transaction, heartbeat and cancellation interleavings. |
| 128 | `673fd3f41` | Adapt | Reuse an empty SQLite schema only with independent writable copies. Keep HartMesh share-mode coverage and confine reduced bcrypt cost to setup. |
| 129 | `e0a30bd54` | Defer | The consolidation rewrites provider, channel and executor fixtures and replaces timing data. Revisit after matching each local assertion and measuring the benefit on HartMesh shards. |
| 130 | `28143a34a` | Adapt | Count interrupted, timed-out and waiting runs in both usage stores. Keep owner filters and separate output receipt eligibility from token accounting. |
| 131 | `0a985246f` | Adapt | Exercise cross-Gateway cancellation with the opt-in local smoke model, bounded reads and Redis terminal checks. Preserve normal leases and suppress provider fallback. |
| 132 | `d3d82490c` | Defer | The disabled sidebar option adds another status and acknowledgement model. Revisit with a client that reconciles owned runs, shared threads and existing schedule notices. |
| 133 | `550d655eb` | Defer | The manual file-sharding pilot targets another test layout. Revisit when local timings show collection is material and the same tests run exactly once. |
| 134 | `4cde188b4` | Adopt | Deep-copy event payloads per subscriber and preserve sentinel identity. |
| 135 | `9afbab528` | Defer | Deleting three regressions offers little benefit. Revisit when equivalent assertions and test savings are demonstrated for the local suite. |
| 136 | `d27b23eb7` | Adapt | Bind embedded prompts and ACP tools to one client configuration. Keep managed storage, text-only and agent-specific tool restrictions in force. |
| 137 | `f4dd5b873` | Adopt | Read slide plans as UTF-8 with an optional byte order mark. |
| 138 | `e11ef89ba` | Adapt | Read a branched image only through its current authorized host copy and verify its inherited digest. Keep Space, sandbox generation and thread storage checks. |
| 139 | `001ea3040` | Adapt | Invalidate only the installing user's skill discovery and reset the embedded graph after success. Include peer notification from 5c4e3c21b. |
| 140 | `8a42822f9` | Adopt | Disable path-derived Hive columns when reading an explicit CSV so directory names cannot change the data. |
| 141 | `3c5b1eea1` | Defer | The guide describes an unqualified external runtime and data path. Include it when supported configurations verify per-owner access and retention. |
| 142 | `037bbdc16` | Adopt | Collapse whitespace before truncating a fallback title and handle blank messages. |
| 143 | `5f1f8b9b4` | Adopt | Reserve completion tokens and scale overflow recovery by provider counts. Avoid sending an unchanged retry when the active turn is too large. |
| 144 | `76f39605c` | Adopt | Time growth samples with the thread CPU clock and avoid collecting all generations between samples. |
| 145 | `71e52e8cf` | Defer | Replacing client regressions with shared serialization cases could miss local message handling. Revisit after mapping assertions and measuring test cost. |
| 146 | `67820429b` | Adopt | Stub the pnpm runner in dotenv path tests so the host installation cannot affect their result. |
| 147 | `4fb41f6f7` | Adopt | Shorten PII growth-test calibration without relaxing its scaling bound. |
| 148 | `34b81eaf1` | Adopt | Escape embedded line breaks in console data tables without changing exported values. |
| 149 | `dd044ca27` | Defer | This restart test requires the omitted coordination planner. Restore it if that planner gains supported admission and recovery. |
| 150 | `09a9b755e` | Adopt | Quote generated skill names so YAML-like names remain strings through packaging. |
| 151 | `399bf51e8` | Adapt | Recover damaged scheduled occurrences independently, retry only the same failed claim and preserve pauses, trial semantics, owner checks and atomic failure notices. |
| 152 | `c46ec10bf` | Adapt | Limit SQLite setup to Gateway tests and strengthen cookie assertions. Retain HartMesh registration restrictions and sign-on method coverage. |
| 153 | `d7d8505c9` | Adapt | Document behavior-level test audits with the existing focused-check and hosted qualification rules. Keep full coverage for changed contracts. |
| 154 | `5c4e3c21b` | Adapt | Notify peers after durable skill installation even when local invalidation fails. Keep the success result and scope resets to the owner. |
| 155 | `4956684fb` | Adapt | Include benchmark, blocking-I/O and extension coverage in consolidation guidance. Preserve hosted-only qualifications. |
| 156 | `05b3d72e3` | Adopt | Observe actual POSIX mutation lock contention in the multiprocess skill tests and retain the platform fallback. |
| 157 | `4ddfb7a03` | Adapt | Fence batch task creation during shutdown and drain acceptance work through repeated cancellation. Preserve settlement and unconfirmed worker outcomes. |
| 158 | `975368742` | Adapt | Share benchmark and extension marker discovery while checking the local CI selections and retaining all coverage assertions. |
| 159 | `d2cd553e5` | Adapt | Anchor host tool-output publication and restoration to no-follow directory handles, reject special files and retain managed sandbox paths and inline fallback. |
| 160 | `7b7902bb3` | Adopt | Generate valid mixed-line-ending test inputs directly while retaining empty and no-op cases. |
| 161 | `d34d8618d` | Adapt | Attribute child model calls and missing usage to the owning parent once. Preserve execution identity, batch totals and retry accounting. |
| 162 | `4c4032729` | Adopt | Remove pytest parameter labels before interpreting reported test counts so labels cannot satisfy an acceptance check. |
| 163 | `4f727e17c` | Adopt | Roll the Gateway on chart-managed external PostgreSQL URL changes using a non-secret revision. Preserve existing Secret references and support offline rendering. |
| 164 | `e26516070` | Adapt | Pause ordinary queued inputs before dispatch and recheck after reserving a run. Keep attachments, sender and retry identity. Omit the separate coordination inbox. |
| 165 | `8b39e06d7` | Adapt | Fence Redis writes as stopping begins, retry cancelled lease release with its token and drain owner cleanup before closing cluster clients. |
| 166 | `b11bcfe94` | Adapt | Delay proven pre-tool provider failures under the existing lease and budget. Reconcile uncertain actions before retry. Chain new columns after the HartMesh retry revision. |
| 167 | `e2f23328d` | Adapt | Exclude nested environment files from staged deployments and check the exact archive that will be uploaded. Reject unreadable or unsafe archives before network access. |
| 168 | `0a8d1339d` | Adapt | Return unstarted batch claims without consuming an attempt. Keep started work fenced until worker stop and settlement are confirmed. |
| 169 | `2d7d8f24e` | Adopt | Strip Responses continuation IDs only on rewritten outbound messages so trimmed history cannot be recovered by the provider. |
| 170 | `12879a7bd` | Defer | An opt-in event store must preserve fenced writes, retention and durable output evidence. Revisit with a concrete store passing recovery, deletion and receipt tests. |
| 171 | `9769e87ec` | Adopt | Exclude remote URL spans from artifact discovery while preserving nearby local references. |
| 172 | `eae22eae8` | Adapt | Check for retired streams in the wait consumer and on the first quiet read. Recover the owner-scoped terminal run and return only its pinned result. |
| 173 | `ae80d6ad7` | Defer | Persistent workers and parent wakeups introduce independent admissions and durable grants. Revisit when they use Work ownership, revocation, approval, cancellation and settlement. |
| 174 | `005cbbe37` | Adapt | Normalize MCP transport aliases before validation and authorization. Retain approved definitions, credential handling and rejection of unknown transports. |
| 175 | `79ddf44a3` | Defer | The scheduled writer assumes upstream timing data and workflow permissions. Revisit with local sampling, runner budgets and an approved maintenance policy. |
| 176 | `3b0889705` | Adapt | Retain the current wait for metadata and configuration, discard stale suggestions on identity or turn changes and require a visible successful reply. |
| 177 | `79fa96d72` | Adapt | Journal each Steer update once in its receiving run and retain the existing sender and receipt metadata. |
| 178 | `1485c7a61` | Adapt | Separate delayed draft events from ready checks in the local PR workflow. Preserve strict merge-group concurrency, path policy and required gates. |
| 179 | `a9dc4c2cb` | Adapt | Show projected structured MCP data before empty text blocks. Retain the original artifact, error handling and sanitization. |
| 180 | `4fb718b98` | Adapt | Use named time zones for run and batch usage, retaining fixed-offset callers and owner filters. Omit the upstream console UI. |
| 181 | `f9b8a5936` | Defer | Receipts and worker panels require the deferred coordination runtime. Reopen when worker authority and execution-bound answers are available. |
| 182 | `bb7e42822` | Adopt | Recognize CRLF code fences in Feishu cards and ignore null DingTalk image text. |
| 183 | `dc8463a1b` | Adapt | Stop promising conversion of binary .doc and .ppt files while preserving original uploads, supported conversions and extension handling. |
| 184 | `5a6914248` | Defer | The upstream knowledge-scope selector is absent. Revisit if a project picker with multi-file selection is added. |
| 185 | `f6c032cd9` | Adopt | Preserve leading indentation in piped CLI prompts and keep explicit arguments authoritative. |
| 186 | `5c8f8cf73` | Adopt | Skip delegation reconciliation when there are no in-progress entries from earlier runs. |
| 187 | `022ce0ffb` | Adapt | Match reused tool-call IDs to the issuing turn and preserve paired raw tool results and network notices in the journal. |
| 188 | `d3805bf48` | Defer | Worker mentions introduce new conversation references without an admitted worker owner. Revisit with access-checked worker relationships and edit replay. |
| 189 | `81f7f5298` | Defer | Composition snapshots add persistent metadata and estimates to ordinary chat. Revisit with a supported use for the breakdown and verified accounting after compaction. |
| 190 | `cba951d4b` | Defer | Selecting another schedule owner exposes private task details and adds cross-owner pause authority. Revisit with an explicit permission, audit trail and redacted response. |
| 191 | `98c3433fd` | Adapt | Publish materialized Goal checkpoint values for full and delta modes. Preserve ownership and output checks and skip a frame on failed materialization. |
| 192 | `dd3f65060` | Defer | The rollback targets unadmitted coordination resumes. Include it if durable workers ship with conclusive rejection and uncertain-admission reconciliation. |
| 193 | `14d1fb83f` | Adopt | Repair stale architecture links in setup, contribution and Chinese documentation. |
| 194 | `41e7a836c` | Defer | The upstream navigation registry omits local destinations and visibility rules. Reopen if customization can preserve Attention, plugin permissions and keyboard access. |
| 195 | `ab300b69d` | Defer | The site describes upstream Marketplace publication. Reopen with a supported marketplace and trusted installation policy. |
| 196 | `50023f34f` | Adopt | Require a durable visible assistant reply after the current Goal turn boundary before continuing, including hidden automatic turns. |
| 197 | `fa773e38a` | Defer | The upstream tutorial uses provider-specific video production and deployment instructions. Revisit with a supported publishing surface and execution profile. |
| 198 | `040a5e8d5` | Adopt | Point translated repository overviews at the maintained architecture document. |
| 199 | `787f3f6f6` | Defer | Parent-generated answers require the worker inbox. Revisit with an authorized worker workflow that binds text replies to the displayed execution and excludes approvals. |
| 200 | `3be8c84fd` | Adapt | Journal only admitted prompts, including pre-model pauses, and exclude checkpoint history on resumes. Keep run ownership, sender and receipt handling without introducing worker wakeups. |
| 201 | `1bc37bd1c` | Adapt | Fail blocked descendants in the same transaction as their prerequisite. Protect paused legacy batches against unintended launches on manual retry. |
| 202 | `3e146f278` | Adapt | Resolve the transcription endpoint after permission, session and viewer checks. Use the validated provider base and a fixed relative path without reading rejected audio. |
| 203 | `1efc7e026` | Adapt | Handle proxy failures without leaking arguments or assuming a decision. Preserve pending clarifications, separate raw results, authenticated network cards and unattended denials. |
| 204 | `0283078be` | Adopt | Validate skills PVC placeholders, conversions and relative subpaths at startup even when the skills volume is disabled. |
| 205 | `863780882` | Adopt | Support operator-only You.com domain filters with exclusion precedence and validation before sending requests. Leave unconfigured behavior unchanged. |
| 206 | `cb63d3a13` | Adopt | Recognize Discord threads the bot owns after restart or replacement. Keep mention requirements for unrelated human-created threads. |
| 207 | `4ae8d11cb` | Adapt | Recompute backend extras after a deferred config upgrade and resync only if changed. Preserve HartMesh startup, skip-install and frontend paths. |
| 208 | `0145ef5a3` | Adapt | Protect injected context, the active question, related tool results and durable updates during trimming. Keep HartMesh provenance and shared-history boundaries. |
| 209 | `e01ac221a` | Adopt | Cap cache reads at input tokens per model call before combining lead and child usage. |
| 210 | `54ca709b1` | Defer | Keep upstream milestone notes out of HartMesh changelogs. Revisit individual entries during release preparation after verifying delivered behavior. |
| 211 | `f514a01c5` | Defer | The authenticated workspace has no blog, author registry or MDX byline pipeline. Revisit with a supported public site. |
| 212 | `16a496147` | Adopt | Hash the file bytes used for each managed subagent snapshot and read SQL definitions consistently so same-size edits invalidate stale caches. |
| 213 | `9a6a6089b` | Adapt | Isolate the delayed MCP cleanup test from claim timeouts. Hold batch edits until bounded work, managed write guards, stale-read detection and provider schema compatibility are proven. |

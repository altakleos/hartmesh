Decide new tables and columns in `app/gateway/account_data/register.py`.

`0107_teams` starts the team directory empty and seeds the provider rules
once. Downgrade requires an empty directory and unchanged initial policy.

Keep the version 1 seed for 0107 and the version 2 seed for 0114 rollback.
Fresh metadata uses version 3. The 0114 downgrade can restore version 1 only
from an exact, unused seed, as described in [team permissions](../../../../../docs/TEAM_POLICY.md).

`0106_memory_item_vectors` adds an empty table and two fields per memory.
Downgrade drops the vectors and progress fields. All item rows stay in place.

`0105_synth_memories_in_rows`: each synth's facts move from `document` into rows; the column goes, and summaries with it.
What cannot be read is left out and logged without text. A synth's fact blocks downgrade.

`0104_memory_items`: memories' items and a person's marks as rows, and a revision for each memory; all start empty.
A stored item or mark, or a note of what was deleted, dropped or moved, blocks downgrade.

`0103_where_conversations_begin`: when conversations and task texts began; only
`prompt_changed_at` is filled. Downgrade drops it all.

`0102_conversations_begun_alone`: how a conversation with a synth began, empty for earlier ones.
It locks (`lock_tables`) all tables that revisions of the same release change: add a later one's to its list.
Downgrade drops it; empty never counts as alone.

`0101_memory_numbers`: the numbers of memories' names and the names of deleted private instances.
A number above 0, an agent's row without a time or a name left blocks downgrade.

`0100_memory_clearings`, after 0098: records of cleared memories and synths' memory marks.
Anything recorded blocks downgrade; a `memory_clearings` row without a time records nothing.

`0098_first_page_marks`, after 0099: marks accounts that had an answer; downgrade removes only the marks.

`0099_sign_in_synth`: two empty columns for a sign-in under way.

`0097_results_count_from_now`: writes `agent_work.news_from` again, for the release that opens tasks.

`0096_work_that_makes_news`: a partial index on `agent_work`, no data.

`0095_thread_model_choices`: a chosen model or thinking time blocks downgrade.

`0094_first_page`: any row blocks downgrade.

`0093_sign_in_choice`: a sign-in under way that named `without` blocks downgrade.

`0091_connection_choice`, `0092_company_choice`: switches and company connections in
place get `with`; an empty choice gives nothing. Less than `with` blocks downgrade.

`0090_agent_instance_jobs`: a row blocks downgrade.

`0089_tasks_of_synths`: 3 tables. Rows or synths' tasks block downgrade.

`0088_stored_nul`: PostgreSQL only; removes stored NULs from the JSON columns that queries open.
A new query on another free-text JSON column needs the same repair.

`0087_administrator_sources`: a `here` row blocks downgrade; the others are derived again.

`0086_password_links` (not resets), `0083_held_while_off`: a row blocks downgrade.

`0085_account_work`: a row or an unchanged act blocks downgrade.

`0084_batch_item_stop`: stop record.

`0082_account_acts`: a stored administrator or a limited account sets
`administrator_existed`. An act, a kept name or a fact no account shows blocks downgrade.

`0081_slack_shared_app`: `channel_app_tokens`. A row or Slack choice blocks downgrade.

`0080_provider_apps`: rows start as `own`. Use blocks downgrade.

`0079_batch_item_backoff`: active item waits and provider retries block downgrade.

`0078_channel_switches`: no row means on. A row blocks downgrade.
Older releases reject Telegram presses saved since; restore the backup to roll back.

`0076_search_keys`: search keys or history block downgrade.

`0067_batch_item_retry_generation`: explicit retries. Paused dependency failures
block downgrade. For 0067 and 0079, drain old writers and drop columns natively
to keep edges.

`0062_user_display_name`: no backfill. Drop the column natively to keep edges.

`0061_synth_connection_grants`: references cascade. Downgrade drops only them.

`0060_connection_sign_in`: keep the company and personal uniqueness predicates. Older releases need the pre-upgrade copy.

`0059_synths` rewrites agent rows
and schema in one transaction: on SQLite with foreign keys off, the writer taken
first, frozen-shape rebuilds and `foreign_key_check` before and after. An
unexpected shape aborts before any change. Downgrade refuses while `agent_instances` holds a row.
PostgreSQL takes all locks at once or none. Rebuild referenced tables this way.

`0058_agent_proposals`: before rollback disable new
proposals and decisions, reconcile or explicitly abandon linked lifecycle
operations, and retain an audit backup. Downgrade retains a used table once its linked intents are terminal.
Historical Work and adopted definition documents keep their original bytes.

`0057_run_cancel_actor_kind` adds the nullable first-accepted conversation
Stop role. Legacy bootstrap can create it first; the upgrade keeps its values.

`0056_upstream_adoption` joins HartMesh's published
`0053_work_operation_indexes` and upstream `0055_thread_shares` without DDL.
Upstream0053 approvals,0054 project memory and0055 share tables retain their
original ancestry; schema availability does not enable deferred runtime/routes.

### Schema Migrations (`packages/harness/deerflow/persistence/migrations/`)

`0053_work_operation_indexes` appends nonunique activation/operation leading-key
indexes to Work attempts/events after 0052. Global conflicting-evidence reads
must not hide other targets behind scoped predicates. Upgrade verifies existing
index shape; downgrade removes only these indexes.

HartMesh's own chain (`0027_account_access` … `0044_telegram_assistant_ids`) forks
from `0026_mcp_task_lease_tokens`; upstream's `0027_notification_deliveries` …
`0048_extension_execution_leases` are append-imported after it (`0027_notification_deliveries.down_revision
= "0044_telegram_assistant_ids"`). Step 2 imports upstream's `0049_run_inputs`/`0049_run_producer_fencing`
diamond unchanged, rejoining at `0051_merge_run_inputs_fencing`. The next upstream
adoption appends `0052_batch_continuation`; release 53 ancestry is frozen in
`tests/fixtures/migrations/release_53_ancestry.json` from its identified source commit.
The upgrade is one-way: a previous release refuses the unknown revision.
`0044_telegram_assistant_ids` widens only the nullable,
nonindexed inbox assistant-message-ID column from String(64) to Text. Preserve
opaque IDs unchanged; downgrade must refuse retained IDs longer than 64 before
DDL. Verify old-to-new and fresh-schema parity on both dialects. Its parent,
`0043_telegram_inbox_chat_scope`, widens the retained inbox primary key to
`(link_id, message_id, chat_id)` without changing records
or other schema. SQLite rebuilds only the child table with foreign keys enabled;
PostgreSQL changes its key transactionally. Downgrade serializes writers and
refuses retained cross-chat collisions before DDL. Current cold-ORM parity is
measured after 0044. Historical 0042/0043 DDL/metadata/ancestry/guards stay unchanged;
its existing-table validator recognizes only the exact independently frozen 0043
inbox shape for older-stamp replay. No live ORM or broad validation bypass.
Its parent `0042_telegram_bots`
adds fifteen Telegram binding, receipt and delivery tables with guarded downgrade
and no server defaults. It follows `0041_storage_host_replacements`, human input0039, Work0038, lifecycle0037 and identity0034,
conversations0035 and memory/provenance0036. These follow0033_storage_features.
They add adopted revisions, instances/grants, bindings, memory, lifecycle intent
and generic Work/attempt/event and human-input request/response/event/read records;
0041 adds host replacements, released seats, attachment attribution and Work containment facts,
and permits host-attributed Work events. Downgrade refuses used facts before DDL; SQLite
uses native DROP COLUMN for users.released_at to preserve referencing preferences.
0040 adds attempt candidates/settlement and human/nonhuman input attribution. Used instance facts cannot be
erased by downgrade. The preceding `0032_storage_lifecycle` follows `0031`/`0030`.
These add resource/grant/event, backing/operation and containment/backup facts
without moving current feature data. Cold startup
registration is in `persistence/models/__init__.py`. Pre-existing tables must
match frozen columns, defaults, keys, checks and FK behavior; PostgreSQL check
predicates are compared through server-canonicalized temporary definitions.
Downgrade refuses to erase used resource, binding or operation facts. Historical
ancestry fixtures stay immutable. Release44 freezes head0037 in
`tests/fixtures/migrations/release_44_ancestry.json`; keep the release39/43
fixtures unchanged and append future DDL after the published head. See `deerflow/spaces/AGENTS.md` for the
mandatory resource boundary and staged qualification limits.

DeerFlow's application tables (`runs`, `threads_meta`, `feedback`, `users`, `run_events`, plus the `channel_*` tables) are owned by alembic via a **hybrid bootstrap** strategy. LangGraph's checkpointer tables (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`) live in the same database but are owned by LangGraph and excluded from alembic's view via `migrations/_env_filters.py::include_object`.

**Convention**: every ORM model change (new column, new table, new index) MUST ship as an alembic revision under `migrations/versions/`. The Gateway runs `alembic upgrade head` automatically on startup; routine production upgrades do not require manual Alembic commands. The audited offline recovery below is an exception for the out-of-tree incarnation revision. A new revision must always chain onto the current head — never insert one ahead of an already-shipped revision (re-parenting it): alembic only walks forward from a database's stamped revision, so every database already stamped at or past the insertion point treats the inserted revision as an applied ancestor and never executes it. Inserting `0023_run_change_seq` ahead of the shipped `0023_user_preferences` stranded those databases without the run-change clock schema until `0025_repair_run_change_seq` re-applied it (#5516).

**Hybrid bootstrap** (`persistence/bootstrap.py::bootstrap_schema`, invoked from `persistence/engine.py::init_engine`):

0049 adds nullable producer identities (no backfill) and strict policy. Install
its PostgreSQL guard in both Alembic and metadata `after_create` for fresh bootstrap.
Activated policy forbids downgrade; dispose migration engines even on refusal.
0050 refreshes installed guards to admit host-authorized history seeds. 0051 joins
that branch with upstream 0049 Run inputs, preserving both revision histories.

| DB state                                  | Action                                  |
|-------------------------------------------|-----------------------------------------|
| empty (no DeerFlow tables)                | `create_all` + `alembic stamp head`     |
| legacy (DeerFlow tables, no `alembic_version`) | `create_all` (baseline tables only, backfill) + `alembic stamp 0001_baseline` + `upgrade head` |
| versioned (one locally known `alembic_version` row) | `alembic upgrade head`          |
| `0019_thread_incarnations` with all current ORM tables/columns | warn and skip migration |
| `0019_thread_incarnations` missing local tables/columns | refuse startup; offline recovery required |
| unknown revision, empty version table, or multiple version rows | fail closed and refuse to start |

The legacy branch handles pre-alembic databases that already have at least one DeerFlow-owned table. `create_all` runs first because stamping at `0001_baseline` makes alembic skip the baseline's own `create_table` DDL on the subsequent upgrade — so any baseline table introduced into `Base.metadata` after the user's DB was first provisioned (e.g. the `channel_*` tables from PR #1930 for users upgrading across multiple releases) would otherwise never be created, and the first request hitting that table would 500 with `no such table`. The backfill is **restricted to `_BASELINE_TABLE_NAMES`** so it does not also create tables that future revisions introduce — those revisions' own `op.create_table` would otherwise fail with `relation already exists`. A guard test pins `_BASELINE_TABLE_NAMES` against `0001_baseline.upgrade()`'s actual output, so editing 0001 to add or remove a table forces a matching update to the constant. Column-level shape (pre-#3658 vs post-#3658 vs manual-ALTER for `token_usage_by_model`) is answered by each `versions/*.py` revision via the idempotent helpers in `migrations/_helpers.py` (`safe_add_column` / `safe_drop_column`) which no-op when the change is already present and `logger.warning` on shape drift (both sides rendered through the connection's dialect, so model-shaped columns stay quiet). **Adding a new ORM column / table only requires a new revision file — no edit to `bootstrap.py` is needed** *unless* the new revision adds a new baseline table (rare; only happens when a new model is part of the baseline rather than introduced by its own revision).

The empty-DB path keeps using `create_all` because `Base.metadata` is the only authoritative schema source — `create_all` renders both SQLite (JSON, type affinity) and Postgres (JSONB, partial indexes) correctly. `0001_baseline.upgrade()` is therefore almost never executed in practice; it exists as a stamp target + chain root.

**Rolling forward compatibility**: the local chain is
`0018_oauth_identity_pg_partial` → `0019_projects` →
`0020_threads_meta_project_id` → `0021_batch_acceptance` →
`0019_thread_incarnations` → `0022_scheduled_occurrence_seq` →
`0023_run_change_seq` → `0023_user_preferences` →
`0024_project_documents` → `0025_repair_run_change_seq` →
`0026_mcp_task_lease_tokens` → HartMesh's `0027_account_access` …
`0044_telegram_assistant_ids` → `0027_notification_deliveries` →
`0028_parked_attempts` → `0029_scheduler_agent_tasks` →
`0030_notification_claim_tokens` → `0031_scheduled_streak_boundary` →
`0032_activity_and_task_events` → `0033_batch_result_artifact` → `0034_run_event_seq_watermark` →
`0035_login_throttle` → `0036_run_idempotency_request` →
`0037_project_document_summaries` → `0038_channel_thread_bindings` →
`0039_user_disabled` → `0040_scheduled_group_notice` →
`0041_im_notice_preferences` → `0042_channel_leases` →
`0043_runtime_im_notices` → `0044_channel_runtime_configs` →
`0045_completed_run_evidence` → `0046_skill_mutations` → `0047_mcp_oauth_tokens` → `0048_extension_execution_leases`, then `0049_run_inputs` and `0049_run_producer_fencing` → `0050_history_seed_authority`, joined by `0051_merge_run_inputs_fencing` → `0052_batch_continuation` → `0053_work_operation_indexes` (head).
The preference revision uses an owner/key table with a cascading users FK;
project documents use an owner-scoped shelf. MCP lease tokens, batch evidence,
and run-idempotency identity add nullable columns without historical backfill or
changing bootstrap's forward-compatibility floor. Resume identity stays private
in `idempotency_request_json`, never public `kwargs_json`; legacy rows remain NULL.
See the revision entries below for schema and test details.
The incarnation revision deliberately retains the exact id audited by the
rollback-floor binary; Alembic orders revisions by `down_revision`, not by the
numeric prefix.

The deployed `0020_threads_meta_project_id` rollback-floor binary knows none of
`0021_batch_acceptance`, `0019_thread_incarnations`,
`0022_scheduled_occurrence_seq`, or `0023_run_change_seq`. It treats only the incarnation revision as
forward-compatible, after reflection confirms every
table and column in its own ORM schema. The intervening acceptance columns and
the incarnation columns are nullable and have no server default, so old
repositories may omit them. Tests must prove old reads and writes across both
additive revisions; do not model the rollback binary with `0021` in its local
revision set.

The same incarnation revision id existed briefly as an out-of-tree child of
0018. Current and future binaries that know the reused
`0019_thread_incarnations` id validate a fixed table/column snapshot of the
canonical in-tree 0019 schema whenever they see that stamp. The original
0018-plus-incarnation shape is rejected because it lacks Projects and
batch-acceptance schema; matching the revision string alone is not proof of the
new ancestry. The fixed floor is deliberately not derived from `Base.metadata`:
a future binary may add mapped columns after 0019 and must validate this floor
before Alembic adds them. A binary that knows 0019 upgrades normally after the
check.

Tests that model the rollback binary by removing `0021_batch_acceptance` and
`0019_thread_incarnations` from the mocked local revision set exercise the
unknown-revision branch of the current implementation. They therefore use the
new fixed canonical-0019 floor; they do not execute the ORM-derived check from
the published 0020 binary. Reflection checks presence only; each migration
preflight owns type, nullability, and default compatibility.

Any other unknown revision, an empty version table, or multiple version rows
fails closed. Do not broaden the allowlist without proving that the rollback
repositories can read, insert, and update through the newer schema. The
exception is reviewed only for the additive `0021` JSON columns plus nullable
VARCHAR(32) `threads_meta.incarnation` and `mcp_tasks.thread_incarnation`
columns, all without non-NULL defaults, constraints, or data backfills. The
incarnation migration and tests cross-pin its revision id and DDL shape;
changing either requires a fresh old-repository compatibility audit. SQLite's
stale-upgrade recovery remains available only to a rollback binary whose
migration tree owns neither post-`0020` revision. A current binary owns both,
so migration failures remain fatal.

For an existing database with the original 0018-plus-incarnation shape, use the
[audited offline recovery procedure](../../../../../../docs/database-forward-revision-recovery.md).
Bootstrap never re-stamps an unknown revision automatically. After stopping all
writers, backing up, and verifying the exact additive schema, the operator may
purge-stamp the known 0018 parent and apply the Projects, acceptance, and
incarnation migrations through the current head;
the extra nullable columns and their data remain intact. A regression covers
this from the original schema.

**Concurrency safety**

Postgres polls `pg_try_advisory_lock` to avoid
`command_timeout` while waiting for the session lock. SQLite uses a per-engine
`asyncio.Lock` and `busy_timeout`. When upgrading a versioned SQLite database
below head, Alembic reserves its own writer with `BEGIN IMMEDIATE` before
reading the revision and holds it through stamping. For upgrades crossing
0059, suspend enabled foreign keys on that connection before reserving it.
Compare violations under the lock before migration and after stamping.
Use Postgres for multiple instances.

**Authoring a new revision**:
```bash
cd backend && make migrate-rev MSG="add foo column to runs"
```
This invokes `alembic revision --autogenerate` against the live ORM models. Review the generated file under `migrations/versions/` and switch raw `op.add_column` / `op.drop_column` calls to the idempotent helpers from `_helpers.py` before committing. There is no `make migrate` / `make migrate-stamp` target on purpose — upgrades run at Gateway startup. Before you create a unique index over rows that may exist, remove or settle the duplicates in the same revision: otherwise the upgrade fails on a database that has them (pattern: `_dedupe_active_runs_per_thread` in `0004_run_ownership.py`).

**Extension-owned tables.** An extension that persists data owns its schema end to end and must not register models against `deerflow.persistence.base.Base`: it keeps a private `MetaData`, one table prefix declared as `ExtensionSpec.table_prefix`, and its own alembic chain and version table, upgraded under a Postgres advisory lock. Read [the convention](../../../../../../docs/migrations-guidance-details.md#extension-owned-tables) first.

**Where things live**:
- `migrations/env.py` — alembic env, delegates filter to `_env_filters.py`, sets `render_as_batch=True` for SQLite ALTER support
- `migrations/_env_filters.py::include_object` — drops LangGraph checkpointer tables and any registered extension-owned tables (`EXTENSION_TABLE_PREFIXES`) from alembic's view
- `migrations/_env_filters.py::register_configured_extension_table_prefixes` — populates that set inside the alembic process, reading `plugins[*].table_prefix` from `config.yaml` and never importing extension code; called at import from `migrations/env.py`, because `load_extensions()` only ever runs in the Gateway
- `migrations/_helpers.py` — `safe_add_column` / `safe_drop_column`
- `migrations/versions/0001_baseline.py` — chain root, matches the schema `create_all` produces from `Base.metadata`
- `migrations/versions/0002_runs_token_usage.py` to `0026_mcp_task_lease_tokens.py` — released, so never change their ids, order or DDL. Before you touch what one of them made, read [what each does](../../../../../../docs/migrations-guidance-details.md#revisions-0002-to-0026).
- `migrations/versions/0027_notification_deliveries.py` to `0048_extension_execution_leases.py` — released, so never change their ids, order or DDL. `_helpers.py` guards only columns: guard a new table or index on its own with a fresh inspector, in upgrade and downgrade. The single-head pin lives in `tests/test_migration_0047_mcp_oauth_tokens.py`. Before you touch what one of them made, read [what each does](../../../../../../docs/migrations-guidance-details.md#revisions-0027-to-0048).
- `persistence/bootstrap.py` — `bootstrap_schema(engine, backend=...)`, the three-branch provisioning decision, locked revision validation, and the narrow 0019 forward-compatibility exception
- `extensions/loader.py::load_extensions` — registers each spec's `table_prefix` with `register_extension_table_prefix()`
- Tests: `tests/test_persistence_bootstrap.py` (branches), `tests/test_persistence_bootstrap_concurrency.py` (concurrency), `tests/test_persistence_bootstrap_regression.py` (issue #3682), `tests/test_persistence_migrations_env.py` (filter, including extension-owned tables), `tests/test_extension_loader.py::TestTablePrefixRegistration` (spec-to-filter wiring), `tests/blocking_io/test_persistence_bootstrap.py` (asyncio.to_thread anchor), `tests/test_migration_0004_run_ownership_dedupe.py` + `tests/test_migration_0007_scheduled_run_active_dedupe.py` (dedupe-before-unique-index pre-steps), `tests/test_migration_0025_repair_run_change_seq.py` (issue #5516 skipped-revision heal)

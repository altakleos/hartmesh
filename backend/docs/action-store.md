# Private storage for controlled actions

The action owner keeps decisions and competing attempts in one SQL
transaction. Ordinary traffic never opens this store. There is no Gateway
registration, scheduled job, or import from the [earlier attempt store](attempt-store.md).

## Initial setup

Use a dedicated synchronous SQLAlchemy engine per process, with regular
transactions and finite connection and statement timeouts. Point every worker
at the same durable primary. Use file-backed SQLite with reliable local locks
on one host or PostgreSQL with psycopg and a pinned, trusted search path.
Keep files, journals, database roles and backups inaccessible to other users,
sandboxes, exports and model tools. Disable parameter logging and debug tracing.

Only for an installation with **no prior controlled actions**, provision
with `ActionStore.create(engine, installation, secret)` once. Use the stable
server-side installation identity and a dedicated random secret of at least
32 bytes held outside the database. Workers reopen with
`ActionStore(engine, installation, secret)`. Never provision on failure.
The worker needs SELECT and UPDATE on both tables after setup.
Restrict schema changes to the provisioning role.

Version 1 uses two single-row tables outside the application ORM metadata.
`mcp_action_head` holds a random 32-byte store identifier and revision.
`mcp_action_history` holds the encrypted JSON document. The secret,
installation, store identifier and format version bind separate keys for
encryption and private comparison tokens. Each replacement uses AES-256-GCM
with a fresh random nonce and authenticates the revision. `seal(value)`
uses HMAC-SHA256 on canonical JSON. Keep tokens private. Possession conveys
no authority.

## Transactions and limits

Run synchronous `store.write()` blocks on a worker. SQLite uses full
synchronization and `BEGIN IMMEDIATE`. PostgreSQL uses synchronous commit,
a five-second lock timeout and a row lock on the head before reading the
document. Keep the block short. Check the selected sign-in and local rights
using this same transaction. Never open a second transaction, renew a
credential, call an external service or wait for user input inside it.
Use a result only after successful context exit. Changed
documents and their revisions commit together. Unchanged documents skip the
update.

The document holds the issuance serial, retirement floor, actions and
competing attempts. Both counters are monotonic. The action owner controls
validation, retention, deletion and access. Retain private preparation
references and only the exact data needed to recover outstanding work.
Remove closed forms and continuation state. Preserve unresolved evidence
and retire old creation identities even after dropping finished records.
Exclude credentials. Keep records, seals, answers and identifiers out of
model inputs, logs, shared history, telemetry and public diagnostics.

The limit is 8 MiB of compact UTF-8 JSON plus a 12-byte nonce and 16-byte
authentication tag. Each decision reads the whole bounded document with a
SQL length guard before fetching the payload. Changes rewrite it. Allow
memory for decoded objects and temporary copies. Monitor disk space for
SQLite journals, PostgreSQL row versions, indexes and write-ahead logs.
Run normal database maintenance including PostgreSQL vacuum. Logical erasure
cannot remove historical copies from media, journals or backups. Apply
separate access and retention limits to those copies.

## Failure and recovery

A missing row, failed authentication, stale revision observed by a worker,
invalid counters, oversized change, lock timeout or storage fault stops the
operation. Never infer an external outcome from a storage error. After a
crash preserve all journals and reopen the original primary. Check committed
state and current authority before doing anything further. Treat a possibly
departed exchange without a durable result as unknown.

A complete older snapshot with matching head and payload can authenticate
after a restart. A database alone cannot establish that it is the latest
copy. Before a restore or failover, stop and fence **all** controlled workers,
disable the caller and withhold its secret. Keep restored copies isolated.
Verify continuity against independent durable records of the primary and
transaction logs, including the last acknowledged commits. Check retained
drafts, deletion and revocation records as well. If any history may be
missing, keep the path inactive until independently reconciled. Never
substitute a new key or empty tables for lost evidence.

## Upgrade and rollback

Ordinary installation, upgrade and rollback require no application migration.
Existing service questions, tool approvals and earlier protected calls retain
their original stores. Before rolling back a controlled worker, stop admission,
drain exchanges and preserve both tables and the secret. An older build can
continue ordinary work while the controlled path remains disabled. Restore a
compatible reader and verify freshness before resuming. No format conversion
or in-place key rotation is supported.

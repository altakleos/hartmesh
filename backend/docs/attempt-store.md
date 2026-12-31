# Private attempt history

The controlled recovery path uses one installation-wide ledger for competing calls, including work belonging to different people. Ordinary traffic never provisions or consults this ledger. There is no main database migration.

## Provisioning and authority

For a new installation only, call `Store.create(directory)` once. Reopen with `Store(directory)` in every worker. Never call `create` on a failed reopen. Use a dedicated private directory on durable local POSIX storage. All workers must share the same directory, trusted service account and filesystem locks. Keep the ancestors stable and inaccessible to untrusted writers. Separate hosts, network filesystems and independent replicas are unsupported. Keep storage outside sandboxes, exports and public file trees.

Provisioning creates a mode 0700 directory if needed, a random installation key and a SQLite file, both mode 0600. An existing key, database or recovery journal prevents reprovisioning. The key authenticates the entire version 1 JSON document with HMAC-SHA256. A missing document, altered bytes, another installation's database, unexpected schema or failed integrity check blocks decisions. This assumes trusted storage and administrators. Someone with the key can forge data. The ledger alone cannot detect restoring an older valid copy from the same installation.

## Writing decisions

Run a short synchronous function on a file worker. Inside `with store.write() as rows`, validate the state, compare every relevant attempt and reserve or settle the action. Use the result only after successful context exit. Never call a service or wait for approval inside the transaction. Recheck current authority after waits. A successful commit does not grant permission to dispatch.

Each entry uses a server-issued 32-character lowercase hexadecimal key and a plain JSON object. The state machine owns field validation, access, evidence minimisation and deliberate deletion. Retain only private decision evidence. Do not store messages, file bytes, recipients in clear text, credentials or raw service replies. Nothing in this ledger belongs in model inputs, public errors or diagnostics. Protect storage and backups as sensitive plaintext.

SQLite takes a writer reservation before reading, uses full synchronization and a delete-mode rollback journal, and commits the complete authenticated map atomically. Unchanged maps avoid rewriting. An exception in the block rolls back the decision. Concurrent workers serialize during the decision only. A lock timeout, failed commit, loss of storage or invalid data means no handoff. Reopen and check committed state before proceeding. Treat an ambiguous external effect as unresolved.

## Capacity, recovery and removal

The ledger accepts at most 1,024 attempts and 8 MiB of compact UTF-8 JSON including keys and structure. Decisions read and validate the whole bounded map. A change rewrites it. Allow memory for decoded objects and temporary serialization. The database has a 24 MiB page ceiling. Reserve additional disk space for a rollback journal roughly the size of the database plus headers. Storage exhaustion refuses new decisions. No record expires or disappears automatically.

Only the authorised retention workflow may delete entries within a decision. Preserve outstanding uncertainty across account changes and removal. If required deletion would destroy necessary evidence, disable the protected path for affected work until safety can be established. SQLite scrubs freed pages with secure deletion and reuses the space. Media snapshots and backups require separate retention controls.

After a crash, reopen with the original key, database and any journal in place. SQLite recovers interrupted transactions. Never remove a journal or replace missing evidence with an empty ledger. For interrupted provisioning, prove no actions were admitted before starting over. For later loss, corruption or a stale backup, keep dispatch disabled until the complete current history can be established independently. A rollback to a build without this path leaves the directory untouched. Drain protected calls before rollback and keep the path disabled until compatible readers can verify continuity.

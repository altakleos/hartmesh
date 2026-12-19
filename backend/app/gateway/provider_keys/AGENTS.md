# Provider key changes

`ProviderKeyService` applies runtime configuration before persisting a provider
key change. Under its mutation lock, drain installation, database commit, and
failure rollback as one operation with `await_drained`. Cancellation of the
caller (including repeated cancellation) propagates only after that operation
settles; a started successful mutation still commits. Never restore the previous
configuration just because the caller was cancelled: the database commit may
already have succeeded. Keep filesystem work and config reloads off the event
loop.

Log mutation and rollback failures inside the drained operation so a cancelled
caller cannot hide them. Log exception types only; exception text may contain
credentials. Provider-key tests use explicit worker and commit barriers against
the real renderer, config loader, and SQLite repository.

The company model store uses a separate encryption label. Bind ciphertext
to the immutable ID and destination. Finish all remote calls before taking
the database lock, recheck the version and duplicates under it, and commit
the change and its event together. Use the public-only client for every
discovery or test, including addresses supplied by administrators.

Model calls use these keys through the harness's holder
(`deerflow/config/company_keys.py`; see `deerflow/config/AGENTS.md`). `load`
fills it at Gateway start, after `rewrap`. `change` reads every row under its
lock, in the transaction it writes, and hands them over only after the commit,
with the event's sequence as the version, so a slower reader never puts an
older state back. Any new write path must do the same. A key's address is its
provider's own when it equals the catalogue address after `discovery.address`.

Revision `0068_company_model_keys` adds empty company key, audit and rate
limit tables after the batch retry generation. Downgrade refuses to discard
keys or audit records. Restore a pre-upgrade backup in that case.

# Provider key changes

Company keys use single-table inheritance. Use the purpose-specific class
for each operation and the common base only for rotation. Search changes
serialize on the same lock. Their event sequence versions both the chosen
source and its keys. Probe and validate the destination before writing.

Search health changes only after a separate probe. Serialize publication
on the Gateway loop and discard results for superseded generations.
Keep scheduled retry windows across restarts. Never infer an account
restriction from an HTTP status without a matching catalogue rule.

`search_move.move_search_keys` imports existing credentials offline. Pass
the original profile and the bundled and installed search maps separately.
It preserves the current choice, verifies the stored keys and audit events
and deletes only matching original rows. False means an import needs retry.
`search_service.register` runs it before the first selection, on profiles
that preserve `builtin_search_tools`. A key left behind is unused and still
masks its `.env` value (`retained`), as `cn models` reports.

Each Gateway process holds the chosen search in memory and rereads it only
after its own change. The bundle runs one worker; with two, one would go on
with the old choice.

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
`company.address_changed` drives the API marker and the refusal to discover
or select at a different endpoint. A replacement uses fresh input. Compare
duplicates against other rows and verify the probed URL against the catalogue
before sealing. Moving a key updates imported presets and expires failures
even for an identical value. The old destination cannot report new failures
on the updated key.

For new credentials, check provider eligibility through `ProviderCatalog.offered`.
Continue to serve existing rows when a test setting is removed. A client can
send `version` on a write (query parameter on DELETE). Reject a stale request
before probing and check again inside the transaction that writes the result.
The response includes the current description when the row still exists.

Migration `0075_model_inventory` stores the complete filtered model IDs from
discovery and their timestamp in `reached` and `reached_at`. Missing data
means no baseline. The choices endpoint reads that snapshot or the selected
IDs locally, without opening credentials. A fresh discovery updates the
snapshot only. It consumes a check but leaves the key version and audit
history alone.

The add, replace and models routes validate input before the answer
begins, then stream NDJSON from a task apart from the request
(`company_model_keys._lines`): tests five at a time, the save once at the
end, even after the client left; `stop` cancels them at shutdown. A test reads
a failed answer once with `read_failure`, signs first; only the codes are
`discovery`'s own (`_failure_code`). Never pass the provider's text on.

Replacement reports lost IDs and waits for another PUT before dropping
anything. The caller resubmits the credential and a nonempty proper subset
of current IDs. Test those again within the streaming task without charging
another check. Refusals still prevent the save. Timeouts can be retained.
On the initial PUT, require a success for a nonempty selection and specifically
for a default relying exclusively on this key. Resolve that default while
holding the write lock. When selecting a new default, require explicit
`company_pays` consent if the first source uses company billing.

Revision `0068_company_model_keys` adds empty company key, audit and rate
limit tables after the batch retry generation. Downgrade refuses to discard
keys or audit records. Restore a pre-upgrade backup in that case.

## Model choices (`model_choices.py`)

Rows switched off and the chosen default live in `model_row_switches`,
`model_default_choice` (one row) and `model_choice_events` (revision
`0072_model_choices`; its downgrade refuses while a row is off or a record not
written by the Gateway itself exists). `switch` and `choose_default` take
`company._lock`, so they serialise with every key change, write the row and its
event, then hold and warm. Every administrator's act, on search keys too, takes
it through `company.lock_for`, which reads the role again: `not_administrator`
(403). `Actor.of` marks an account; a start or a command has no role to read. An act that would change nothing writes nothing: the
same administrator gets the facts back, anyone else `changed` with them.
Refusals are `Conflict` codes: `absent`, `off`, `default` (switching off the
default), `only_model`, `changed`. Routes: `routers/ai_models.py`
(`PUT /api/ai-models/switch`, `PUT /api/ai-models/default`).

A row the list starts switched off (`RowInfo.starts_off`) is off without a
switch: ask `RowInfo.on`, never `off is None`. `load_choices`, `choose_default`,
`switch` and `company.change` (`ticked`) write "on" down for a marked row in use, so
a mark never takes it away. Rules: `backend/docs/WHERE_TEXT_GOES.md`.

`company.change` calls `keep_default` to preview the change with the stored
choices. The change goes on while the default's row is still offered, under
its name or the one a setting joining or leaving a key gives it
(`held.carried`); otherwise it refuses `default` while any row is offered
afterwards, and `last_model` if `rows()` would be empty. When either merge
fails, the guard stands aside with the error's class logged, as the lists then
answer alone; `_merged` (for `switch` and `choose_default`) answers such a
merge with `_lists_with_choices`. Switches and the default store the row's
name, its model and `listed`; `switch` replaces a switch followed from a name
gone, and the other rows it reached keep a copy under their own names. `last_model` can be acknowledged from `routers/company_model_keys.py` alone
(DELETE `?last_model=1`, PUT models `"last_model": true`). An acknowledged change
logs a warning naming the administrator.

At start, `convert_moved_marks` (before `company.load`, needs the wrapping
secret) turns an earlier release's `off` mark on a moved saved model the lists
do not name into a row switched off by `gateway-move`. Its date comes from
the first `moved` event for the key. Without that record the mark stays.
Removing marks increments the key's version and records a `selection` event
in the transaction that stores the switches.

`load_choices` runs after the states. It holds the choices and, once
(`upgraded` event), keeps the default in
force when the lists name none; a kept default is released as soon as they name
one. While the wrapping secret is missing and model keys are stored (a company
key, or a model provider's setting under Provider keys; search keys do not
count), a start writes neither `kept` nor `upgraded`, and the first start with
the secret does it; `cn models` says why (`upgrade_waits_now`). A key the present
secret cannot open does not hold it back. A start whose merge fails writes
nothing either. That default comes from the configuration the start was handed, merged
with the keys read under the company lock. Rereading the file would put a
moved model after its own, and a Gateway may have been handed no file.

`describe()` includes the key row's `version` column.

## Moving saved keys and models (`move.py`)

`start_key_stores` runs at start, before the config is used:
`rewrap`, `reopen_moved_keys`, `move_saved_keys`, `register_search`,
`convert_moved_marks`, `load`, the service's `start`, `load_states`, then
`load_choices`. The result says whether to reread the config. The move takes
model keys saved under Provider keys and saved models (`catalog.enc`) to
`company_model_keys`. `0069` adds the marks (`unreadable`,
`setting`, `own_first`) and `company_moved_models`.

- One transaction under `company._lock`: write, record each saved model's
  (name, revision), read every row back, delete each moved `provider_keys` row
  by the ciphertext read; one gone or changed rolls all back. Keys match by
  decrypting; a recorded model is only dropped from the file, which serves
  none (`hold_moved`). A row the move empties goes. Then
  `ManagedModelStore.drop` drops the pairs under its locks; an empty file
  goes, then `key`.
- A model key goes to each provider its rows name (`setting_rows`), as named
  models, first where `.env` has the setting's key; none under an
  earlier-form customer file. A value another setting holds stays put
  (`_held_back`; reopen puts it back). An unreadable key stays sealed, marked,
  until a secret opens it; while it or a company key no secret opens is left
  (`unopened`, `shut`) saved models stay in the file.
- A saved model keeps its name, place and `runtime_config()` fields, minus the
  key (`test_moved_saved_model_requests.py`); `company.join` keeps one copy.
- Without `HARTMESH_PROVIDER_KEYS_SECRET` nothing moves or is added.

When a provider is missing, credentials and saved models stay in their
original stores. Models rejected by `runtime_config()` also stay there.

Under `/api/provider-keys`, only the catalogue, its pictures and cleanup
remain, behind administrator sessions. The former list, events, PUT and test
answer 409 `moved` without reading the body. DELETE clears only an unmigrated
`provider_keys` row, for a model or a search, under the mutation lock and the
operator policy, then releases the setting it masked. With no such row it
answers the same conflict. Never delete company credentials there. No route
reaches `ProviderKeyService.put`, `check` or `events`. Writes to
`/api/managed-models` answer `409 saved_models_moved`.

Rollback is the pre-upgrade backup. `cn models`
reports the move and what is left, with why (`unmoved`); its rows and `reach` read a setting's key.

## Key states (`key_states.py`)

`0070` adds `model_key_states` (one per key and model) and the append-only
`model_key_state_events` (max id = version); downgrade drops both. Only this
module writes them, holds them after commit, and logs without key or digest.
`load_states` runs after `service.start()`. A provider key's state keeps an
HMAC of the value (HKDF label of its own): no match, empty setting or no
secret ends it `replaced`; a previous-secret digest is resealed. Company
writes call `end_for_company_keys` in their transaction, then
`settle_company_change` before `company_keys.hold`; states of a key no secret
opens stay. The move at start does the same in `_write` (each row's value
read before it changes, company lock then states lock). `load_states` ends a
company key's state once the key is gone. Notes (`model_key_notes`,
`note`/`end_note`) mark a key refused twice with no sign; they are no state,
end with an answer (`key_states.answered` from the harness, called by the
model handler only, so title, summary and memory calls end none), a changed
value or a removed key, and `cn models` fails only for a setting's key. Notes
write no `model_key_state_events` row.
`begin`, `note` and `change_kind` take the failed call's configuration: the
key's value there must equal the current one, compared under the locks (a
company key's under its lock, then the states'; a setting's under the
states'), or nothing is written. Nothing that changes a setting's value at
runtime ends its states yet, so that lock guards no writer today.
`change_kind` ends one state and begins the other kind (key-wide for one
model, or back) in one transaction. Each write warms the merge off the loop,
and so does a removal that ended states without the secret.

Only `model_checks.py` calls `begin`, `change`, `change_kind` and `end` in the Gateway: one
fixed message, streamed to the first piece, one attempt, `CHECK_SECONDS` as
the client timeout and an outer limit, read as a person's failed call is
(`call_failures`, with signs), one log line without key or provider text. `register` runs after the states load;
each probe runs in an empty `contextvars.Context`. A due probe carries the
`due_at` it saw (`CheckTarget.seen`); `change`/`end` act only while the row
still has it. A `not_built_*` outcome records nothing, and it, a failed
sender or one never handed the probe gives back the key's 10-minute unsigned
mark (`key_states.request_check`). A key-wide recheck goes through the first
row whose model is not held through that key (`target_of`), so a held run may
wait on a probe of another model of the same key; the worker's wait is bounded
by `BEFORE_RUN_WAIT_SECONDS`, and the row it waits for falls back to the
agent's own model (`_row_asked`).
`refresh` at each run's admission reads only the version unless `cn` wrote.
`POST /api/model-states/{id}/check` (`routers/model_states.py`; a per-model
entry probes that model through each key of its row, `targets_asked`) and `cn models
check` hold `reserve_check`; a failed manual check writes nothing.

## Administration reads

`model_overview.read` uses the routing order and agent definitions. SQL
counts distinct users across live threads in a rolling 30-day window. Rows
with one company source also contribute to that key's distinct count. A
SQL NULL in runs.model_record identifies older runs. Count the primary
model for them. New runs start with JSON null and contribute only through
saved answers. Both nulls read as None in Python.

In an administrator's model list, pair each company source's `key` with
its `model_id` to find the saved selection. An alias can differ from the
row's own ID. Keep this pair out of the chat catalogue.

`model_notices.Overview` derives the summary without usage or agent reads.
Feature flags skip note details and key events as well. Keep settings and
secrets out of responses and use opaque IDs per occurrence.

| Input | Projection |
| --- | --- |
| Quota or refusal | Group affected rows by key |
| Unavailable model ID | Group withdrawals by source type, provider and ID |
| Silent provider routes | Report together if every route is silent and at least two are enabled |
| Other silence | Flag an uncovered default only. Suppress the attention flag if failover works |
| Unclassified refusal | Report the note independently of availability |
| Decryption failed or provider moved | Report without a timestamp. Recheck storage locally |

Manual probes share the existing budget. Stop a sequence of silent
routes at its first failure. Concurrent requests for one ID get a single
slot. Do not reuse a probe for a different destination, key value or
incident. A successful probe closes only its observed state and note.
Verify the binding and identities under the writer locks before clearing.
See `test_ai_models_routes.py` and `test_model_notices.py`.

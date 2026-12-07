# User persistence

`user_preferences` stores independent `(user_id, key)` rows in the shared SQL
database. PATCH upserts only supplied keys in one transaction; `null` resets a
field, disjoint edits commute, and same-field writes are last-commit-wins.

The Gateway's `GET/PATCH /api/v1/auth/preferences` allows only notification
enablement, the default model, conversation mode, and reasoning effort. It
requires a browser session plus `X-Expected-User-Id` matching that session (a
stale-tab guard, never an authorization source); PAT, internal, and auth-disabled
callers are rejected. Never persist arbitrary agent context or credentials
through this API. See `backend/docs/API.md` for the HTTP contract.

Local credential writes use `rehash_password` / `replace_password`, never a whole-user update. Rehash compares the verified hash and token version without changing other fields. Interactive password changes compare both and return 409 on a stale request; operator resets increment the persisted version unconditionally. SQL `RETURNING` supplies the write's cookie version before commit; do not reload it after commit and adopt a concurrent reset's version. Email casing is preserved on unchanged legacy addresses.

Password/rehash predicates exclude released seats; whole-user and sign-in writes
lock a fresh row and reject `released_at`, including after a sign-in rollback.
The nullable `users.display_name` is set at SSO creation and refreshed by the
targeted sign-in write. Seat release clears it in the account transaction.
Local disablement uses a private reserved issuer plus immutable account ID in
`disabled_identities`, never email or synthetic OAuth linkage. Exclude that issuer
from provider subject-only fallback. Issuer normalization is Python `issuer_key`;
SQL trim does not implement its whitespace rules. Identity-wide enablement must
check every covered account for seat release before changing disablement or holds.


`im_notifications.py` stores shared proactive-IM choices in the separate
`im_notification_preferences` owner/provider table (0041), without a users FK:
IM binding owners include the synthetic local `default` identity. Opt-out and
terminal cancellation of pending/sending outbox rows share one transaction;
reenabling never reopens them. PostgreSQL enqueue/patch lock preference rows in
provider order; SQLite uses the enclosing writer transaction. Browser preference
storage is unchanged. The app owns route auth, CSRF and stale-viewer checks.

Account creation and sign-in write `display_name_search` alongside
`display_name`. Seat release clears both. Keep the normalization in the
backfill migration frozen. The normalized value is private account data
and appears only in the account archive.

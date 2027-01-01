# Receiver identity in controlled calls

All successful credential installations get a new random sign-in identifier,
including a reconnect with the same key or timestamp. Normal renewal and
rewrapping preserve it. Ordinary tools still use their existing access,
destination and time checks. The new account comparison runs only with an
installed local verifier. No shipped provider supplies one. There are no
new user settings, public response fields or identity lookups.

## Evidence

A controlled host supplies an installation-specific secret and trusted
`Source`. Its local callbacks select a contract by service, check independent
adapter support and attest to the effective account and its organization
from the authenticated operation. The verified context belongs to that
operation alone. Never derive the account from display claims, user input,
address, timestamp or credential text. Never send the exchange, credential
material, account evidence or period to a model, transcript, export or log.
Keep the verifier trusted, synchronous, side-effect free and offline. It
must bind a response to the exact accepted credential exchange and return
no claim when that is impossible. The local receiver records in tests model
this obligation. A local adapter for company keys uses the per-probe
`key_exchange` context to match results even when the same key is
submitted concurrently. Provider configuration alone cannot meet it.

The qualification source must persist a distinct revision for every
uninterrupted period of support, including periods with identical settings.
Change it on withdrawal or incompatible changes, even when no caller is
active. All workers must consult that authority at use, under admissions
ordered with configuration changes. Unrelated edits leave it intact.
Without a reliable revision, withhold qualification.

On save, the repository runs the comparison under the winning row lock.
The first insert compares against no predecessor. If another insert won,
use the actual winning row. Only verified matching evidence in one namespace
keeps the old permission period. Other saves start a fresh period or leave
no proof. The stored digests bind the installation, scope, connection and
service destination. A rotation without identity information preserves
valid evidence. A qualified contradiction retires protected use without
changing legacy renewal. Version mismatches withhold authority.

## Controlled host

Pass a trusted `account_context()` yielding the connection store and current
catalogue entry. Bind the connection sessions and action store to the
same synchronous SQLAlchemy engine and schema. Read credentials within
the active review transaction so a nested writer cannot block it.
Supply the exact credential identity in `Authority.credential_sign_in`
beside the usual time binding and use the verified scoped account on the
route. The controlled host must admit the actual requester, lock current
rights through each decision, enforce limits and recheck sources. Keep
all local callbacks inside these admissions free of remote I/O and
independent writes. The final transaction checks the current connection row
under the same lock as the decision. No lock spans the receiver exchange.

Standing choices are a controlled in-memory example. Grant management needs
separate authority. Each use compares the verified period and exact scope.
Tools have a separate definition check. An allowance for outside material
cannot grant use of a service. Current restrictions can always limit use.
No reconnect can answer an existing question or move a prepared file.
To switch the sender on otherwise eligible work, call `change_sender`
then prepare a replacement. The original review deadline and comparison
start remain in force. Unresolved submissions retain their repeat evidence.

## Upgrade and rollback

Migration `0112_connection_binding` adds three nullable columns on
`service_connections`. Existing credentials get no evidence on upgrade.
The columns follow deletion of the connection. Keep credentials and their
evidence private in backups. Fence writers during migration or rollback.
Downgrade to `0111_schedule_sources` removes the columns, preserving legacy
credentials. Re-upgrade starts without proof. Never mix writer versions.
After restoring a database, keep controlled work disabled, rotate the
qualification revision and reconcile the [action history](action-store.md)
before resuming. An internally consistent old snapshot cannot prove its own
freshness. No previous grant can be inferred from restored credentials.

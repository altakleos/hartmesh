# Reviewing a controlled catalogue call

This is an internal synchronous component for offline callers. It has no
route, worker registration, model tool, notification, live schedule binding or
production provider. Normal calls and existing prompts keep their own behaviour.
An offline host may bind the [last action of a recurring run](scheduled-delivery.md).
The extension API cannot serialize approvals with a credential-bound handoff.
This code runs beside the [existing call checks](attempts.md) and shares their
preparation and effect comparison. Use one [action store](action-store.md)
for the installation. Do not mix stores or import the earlier harness ledger.

## Caller contract

An authenticated host supplies the original authority, including the exact
work incarnation, route, effective account and original sign-in. Use local,
trusted data for the operation, credentials, recovery guarantees, records,
restrictions, files and live access checks. Supply no secrets in arguments,
form text, opaque protocol state or reason strings. Run on a file worker.
Acquire current admissions before entering the component and order withdrawal
through the same gates. Hold these admissions through the final local check.
Host and declaration callbacks under the SQL lock must use local data only.

Use `Reviews.from_installation(store, host, adapter)` to read the provider's
optional top-level `action_review_wait_seconds` from the installed configuration.
Runtime overrides have no effect. Omission gives 259200
seconds. Supply a positive integer with an end before UTC year 10000.
The first local or service question saves the absolute deadline. Later
configuration changes apply only to new waits. The preparation and each
trusted service expiry can shorten effective validity. A lease grants no
extra time. Keep the clock synchronized across workers.

* Persist the server-issued `issue()` result with the originating work
  before calling `create`. The creation command is valid for one day before
  first use. Reuse exactly the same inputs after an interrupted response.
  Once reclaimed the identity is unusable. A new intent needs a separate
  issuance and passes the overlap check again.
* Only the authorized caller supplies `person()`, `company`,
  `admin(person)`, `reasons()` and optionally `can_answer(person)`.
  The default respondent is the requester. Delegation permits one local
  decision only. Recheck the respondent's authority through departure.
  Keep views and decision references private. Never pass them to a model,
  a transcript, external error, trace or log. Display only caller-approved
  plain text. A reason change cannot silently approve a pending action.
* `answer` accepts a current decision reference and an explicit choice.
  Use `cancel` to stop locally. `edit` retires the previous grant before
  any rewrite. `replace` requires fresh preparation and review. The comparison
  starts at original issuance, including while the action is being edited.
* `send` reserves the ready action. The in-process adapter calls the final
  gate once just before delivery. Keep exchanges shorter than the 60 second
  lease. Never retry inside an adapter. A lease can be reclaimed before
  handoff. Once released for transport, an expired lease without durable
  results leaves an unknown outcome. A receipt of submission alone leaves
  completion unknown. Direct the requester to the indicated service and
  account to check. Do not infer failure from a missing record.
* The adapter verifies one form, its opaque state and the meaning and
  duration of each offered value. Only the requester can advance a round.
  On a company account a lasting decision also needs current administrator
  rights. A service refusal is a separate exchange. Only a verified
  rejection before effect means nothing happened. A new question must
  establish absence of prior effect. A retry question must cover both calls.
* `send(retry=True)` is available once for a qualified lost initial reply.
  There is no timer, background retry or continuation replay. For an
  uncertain action the host can authorize one `status` read. Its verified
  receipt must bind the route, the chain ID and the exchange digest, which
  includes the exact round and answer. For a retry use the canonical digest
  of the ordered initial and retry digests together. The adapter must
  independently attest that the reference covers both submissions. With
  no recognized receipt the read is skipped. A status reservation lasts at
  most 60 seconds. An interrupted read consumes the check. Cleanup drops
  its recovery data after that limit. Preserve required outside-read
  evidence in the host. Neither a status result nor a late reply starts work.

## Lifetime

Keep one installation vault for prepared files. The action claims sole
custody and pins the saved body. A crash during transfer can strand the
grant until expiry. Never recreate it. On closure the component removes the
form and working data and retires the vault entry after commit. Purge expired
grants even after a crash. Uncertain calls can keep preparation while recovery
is possible. Run `cleanup` regularly. It removes settled actions and older
success evidence once no pending comparison needs it. It retains unresolved
attempts, including acknowledgements. The limits are 1024 actions and 1024
attempts subject to the store byte limit. Stop new work at capacity.

On deletion, disconnection or revoked custody, fence writers, call
`forget(binding)` for every affected context and purge corresponding files.
Discard proven non-dispatch. Only conservative anonymous evidence of
completed or possibly departed work can survive. Apply the installation's
deletion policy to backups, transaction logs and journals. See the
[storage guide](action-store.md) for provisioning, rollback and recovery.
Keep restored workers disabled until freshness is established.

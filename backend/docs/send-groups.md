# Selecting controlled sends

This private synchronous caller builds on [controlled reviews](action-review.md).
It has no route, live adapter or default registration. For recurring launches
use the [scheduled caller](scheduled-delivery.md#ordered-sends). An
extension cannot serialize local decisions, credential checks and leases with
the final handoff or participate in the encrypted history transaction.

## Preparing a selection

Use `Groups.from_installation(store, host, adapter, certify)` in a file worker.
The installation, authority, permissions, account, draft vault, receiver and
single-submission requirements for individual reviews all apply. Keep the
provider's review wait setting. Run callbacks locally inside the original
admissions, with revocation and the final check serialized. Never expose the
view, identities or errors to chat participants, logs or models.

An authorized caller supplies an ordered list of instructions. Each has
a distinct opaque source ID, exact arguments, an absolute validity limit and
a draft grant or null. Include the original work incarnation in authority.
Issue once and keep the command with the originating work. Issuance reserves
the identities and takes custody of every draft. As for individual calls,
a failed issuance can strand a grant until expiry. Do not reissue it. Retry
`create(intent, items)` with exactly the same inputs. All calls become
reviewable together. No child can be resumed through individual reviews.

Use a trusted host to supply the following local data.

* `work_authority()` identifies the original server work, including its
  incarnation and requester, even after access ends. It grants no permission.
  Check the live grant separately with `authorize()`. A failed check for
  another work item cannot close this selection.
* `delivery` returns a versioned mapping qualified for the route, coverage
  and typed operation. It identifies the actual message, optional subject
  and every recipient path and role. The installed receiver's independent
  `certify` must verify that mapping, including empty fields, and attest
  the effective sender and every destination and role in order from the
  final normalized call. Return the verified sender and ordered entries.
  Each entry indicates whether list membership is unverified. Verify the
  sender separately. Do not treat recipient addresses as identity records.
  Missing or incompatible declarations withhold preparation.
* Only a separately executable call can be selected independently. A shared
  envelope or an indivisible operation is one row with one whole decision.
  Show the exact mailing list address even when its members are unknown.
  Its members may include someone omitted from another send. Such a list
  supplies no evidence that recipients are disjoint.
* `reviewers`, `can_answer` and `inspect_send` enforce the current rights
  to approve and see every instruction. Sharing the underlying work grants
  no new authority. `display_name` returns only names that reader can see.
  Changes to displayed names require a new version before selection.
  Use opaque caller-authorized respondent IDs. A service form stays private
  to the requester, with the normal restrictions on lasting choices.
* `presentation` can return null or a sequence of strings interleaved
  with labelled, ordered values per row. This is a local display hint.
  A compact preview requires identical terms except for the direct
  recipients and verified text substitutions. It must expand exactly to
  every argument and file version. Otherwise read the individual previews.
  `search` only filters the local view. Keep the selected identities
  independently and submit them in review order, including hidden rows.

## Decisions and recovery

Call `view`, then `select` with the same group, review version and nonempty
list of row IDs. The winning decision records the respondent and closes
all exclusions in one transaction. Repeating that exact decision is safe
after a lost reply. No selection forwards a service answer.

Call `send` with the group and the specific current row. Each call can
hand off one exchange. Derive the next row only from durable successes.
The host must keep checking the prior respondent's authority. A new risk
or changed source can require a new local decision. Use `answer` on that
row and round only. Recheck qualified identities for repeat comparisons even
if the destination text stays unchanged. A changed alias can require consent
under the original deadline. The requester answers any service question separately.
Use `edit` before changing a row and `replace` with a newly prepared
instruction from the same source. A verified account switch before selection
requires `change_sender` and a fresh review. Each opened question keeps the
original action deadline across revisions, restarts and further rounds.

Use `cancel` to stop. An exchange already released may still finish. A
terminal failure, lost authority, expiration of the current row or unresolved
outcome stops later rows. A qualified lost initial response retains the
single protected retry under the original limits. Never retry the selection
or a service answer. A qualified `status` lookup can refine the individual
record after a stop. It cannot start work. Confirmed sending says nothing
about receipt. Start new work only by explicit new issuance.

## Limits and operations

One group admits 1 to 100 calls and at most 4 MiB of compact UTF-8 JSON
input, including IDs, file arguments and deadlines. Up to 100 respondents
and 256 destinations per call. The [draft vault](draft-vault.md) and
[action store](action-store.md) retain their own limits. At most 1,024
actions including grouped and unprepared rows, 1,024 attempt records and
8 MiB total encrypted-document plaintext. Leave room for questions, attempts
and recovery. Every transaction reads the bounded history. A full review
checks at most 4,950 internal pairs plus 100 times the retained attempts,
or 107,350 comparisons at capacity.
Each reservation and departure rechecks the current action and the group's
authority. No transaction spans a receiver exchange.

Use individual review cleanup and deletion for this history too. Reclaim
settled groups as units. Keep unresolved outcomes and the comparison
evidence needed by pending proposals. Closed rows release file grants and
discard message contents and forms. Respect local expiry and purge
unreachable grants after crashes.

No application migration is needed. Stop all controlled workers before
upgrading. The new reader accepts pending single actions unchanged.
Grouped children live separately in an optional section of the authenticated
document. Older controlled workers refuse that document, including for
single commands. Disable the controlled path for downgrade until all
groups have settled and been reclaimed with compatible code. Never strip
the section or roll back the database to enable an old worker. Follow the
action store restore procedure, fencing workers and verifying the latest
committed revision independently before any resumption. Keep ordinary
traffic isolated throughout.

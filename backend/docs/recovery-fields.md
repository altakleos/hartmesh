# Operation recovery declarations

The catalogue provider can add `recovery` to a non-lookup operation in a
[version 1 description](TOOL_DESCRIPTIONS.md). Only the private recovery
path uses these declarations. Installing them starts no work and changes
no service permissions.

```json
{
  "recovery": {
    "effect": "dispatch",
    "work": ["orders.id"],
    "targets": ["destination", "copies", "hidden"],
    "retry": {"field": "request_key", "seconds": 600},
    "status": {
      "tool": "check_dispatch",
      "field": "request",
      "echo": "id",
      "success": {"result": "delivered"},
      "failure": {"result": "rejected", "final": true}
    }
  }
}
```

Only `effect` is required. Give operations capable of the same business
effect the same stable identifier, including renamed tools. Independently
qualify this meaning for each service, destination, account and operation
variant. A service can violate a documented guarantee. Verify the API and
run isolated tests before using a declaration and after changes. If identity,
coverage or the service behaviour is uncertain, retain the risk.

## Comparing work

Each optional path list names 1–32 distinct fields in the typed inputs.
Separate object keys with dots. Arrays expand in order at every level.
For example, `orders.id` can select one reference per object in an array
of orders. Each selected leaf must be a non-null string without a default.
Extraction preserves duplicates and reads at most 256 identifiers of
1–1,024 characters per list. Missing inputs and nulls fail extraction.
An empty array contributes no identifiers.

* `work` names `reference` leaves. Check them against authoritative records
  for the signed-in account. Verify that they cover the complete action,
  including the final message and all attached versions. Test a mixed batch,
  changed text and a revised document for the same obligation.
* `targets` must enumerate every `recipient` leaf. Use only for a delivery
  where independent destinations establish distinct effects. Verify actual
  recipients at submission, including blind copies, aliases and expanded
  groups. Retain the verified comparison evidence across membership changes.
  Omit this declaration for a payment that merely sends a receipt.

These inputs identify records for verification. The host must authenticate
the records independently and bind them to the complete final call.
An absent mapping or empty result provides no evidence of separation.

## Checking and retrying

`status.tool` must name an independent, read-only `lookup` in this service,
without a selector or further lookup. Its only field must be the required,
non-null string `reference` named by `status.field`. Use only the exact
identifier bound to the original attempt. Without that binding, skip the
check. Verify authorization and the account again.

Verify the full protocol result before passing its complete flat record to
`Status.settle`. The record must contain the original identifier in `echo`'s
field plus exactly one of the two declared shapes. Each shape contains
1–16 named, non-null JSON scalars. Types matter. For example,
`{"id":"r8","result":"rejected","final":true}` qualifies only for attempt
`r8`. Check that success means completion and failure rules out any future
effect of the covered submission. Test extra fields, pending replies and
other attempts. Leave uncertain results unresolved.

`retry.field` names an optional top-level string of role `data`, without
nulls or defaults. Reserve it for the server's identifier before the initial
call. Verify that the service protects the identical final request under that
identifier for the same account for at least `seconds` (1–31,536,000).
Test a lost response and count effects independently at the service.
The server must enforce one retry across workers, preserve the original
deadline and disallow resubmission without timely proof of protection and
reply loss. These properties depend on state outside the pack.

## Installation and rollback

Install readers first. The preceding version 1 reader flags `recovery` as an
unknown field and discards all variants of that tool. Unrelated tools remain
available. Older packs retain their coverage hashes and supply no declarations.
Run the offline and candidate pack checks, inspect coverage and trust changes,
install the complete pack and restart. Verify the catalogue digest. A malformed
rule or incompatible status lookup fails the offline check and requires
attention. Restore the prior pack and restart before rolling back the reader.
Keep unresolved attempts through upgrades and recovery. Compare the active
rules with the original evidence before any use. Never apply new guarantees
retroactively or erase risk when a mapping disappears.

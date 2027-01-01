# Conditional edits in the controlled adapter

This extends [action review](action-review.md) for a single edit. The extension
API cannot bind a lookup to both the credential admission and the final
exchange. There is no live adapter, new permission, delegation path, model
tool or integration with normal calls. An unrecognized edit stays unavailable
here. A person can still use the service directly.

## Provider data

The optional UTF-8 file `connections/item-versions/<service-id>.json` has
a 64 KiB limit. Use the installed service ID and exact MCP URL. For example,
with schematic 64-character fingerprints, the shape is

```json
{
  "version": 1,
  "service_id": "loom",
  "destination": "https://loom.example.test/mcp",
  "tools": {
    "update": {
      "value": "move",
      "contract": "compare-v1",
      "coverage": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "trust": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "read_schema": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
      "write_schema": "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
      "condition": "expected",
      "reference": "id",
      "instance": "generation",
      "allocation": "assignment",
      "revision": "version",
      "terms": ["slot"],
      "replacement": "participants"
    }
  }
}
```

All keys are required except `replacement` and the selector value. No extra
keys. Use 1–128 tools and one mapping per tool. Supply `value` exactly when
the [description](TOOL_DESCRIPTIONS.md) selects a variant, preserving JSON
types. Field and contract names use the description grammar. Use
`ServiceDescriptions.coverage` and `.trust` from the service's parsed
description. Schema fingerprints use `tool_descriptions._digest` on each
input schema (SHA-256 of sorted compact ASCII-escaped JSON, lowercase hex).
The operation must be a change with one independent lookup on a different
tool. Its sole field takes the same required reference type. The existing
lookup declaration supplies tool, selector, argument and recipient path.

* Use flat object input schemas with `type` and `properties`. Optional
  `required` must be a subset of the required fields and selector.
  `additionalProperties` may be boolean. Declare exactly the selected
  operation's properties. Scalars take `type` and optionally
  `x-mcp-header`. A string array takes `type` and `items: {"type":"string"}`.
  Every wire conversion must preserve the exact JSON argument types.
* Supply required scalar changes (data, amount or text), the required
  reference, and one or more optional string reference slots. Reserve all
  slots for the host. `condition` selects just one. A configured retry ID
  remains a separate host field. No defaults, nulls or attachments.
* The optional replacement names a data array of string recipients.
  Omission preserves the old list. An empty replacement clears it.
  This adapter contract always notifies the union of previous and new
  recipients. Without the field, only the previous list applies.
* A read succeeds only with an empty `content` list and
  `structuredContent`. Follow the recipient path to its parent object.
  Accept only that branch. Its fields are the recipient list, the four
  distinct fields for reference, incarnation, assignment and revision,
  and 1–32 named scalar terms. No undeclared fields. For example, for
  `["row","people"]`, an eligible response could be

```json
{"content":[],"structuredContent":{"row":{"id":"46","generation":"g2","assignment":"a3","version":"v19","slot":9,"people":["box17"]}}}
```

Use complete resolved recipient identifiers, up to 256 per list, without
duplicates. Identifiers, versions and text terms are printable nonempty
strings up to 1024 characters without outer whitespace. The item reference
follows its declared type. Canonical arguments and read results each have a
64 KiB limit. The adapter must establish completeness and reject ambiguous
decoding, including duplicate fields.

The catalogue keeps a startup snapshot and includes readable files in the
pack digest. Offline and installed checks report faults as attention. A bad
tool loses only its mapping. Bad JSON, duplicate keys, unsupported file
format, an oversized file or a destination mismatch loses that file.
Diagnostics identify the file and, for individual mappings, the zero-based
tool position. Candidate comparisons report item conditions added, removed
or changed by service under `description_changes`. Adapter support and
current schemas are checked only in controlled work. Restart after replacing
the pack. A missing file supplies no mapping. Old readers ignore this
folder. Keep the [store rollback precautions](action-store.md) and stop
controlled workers before downgrading.

## Host agreement

Use `ItemReviews` in place of `Reviews` for this operation throughout its
lifetime. Keep all of the original host checks, including the qualified
[sign-in](account-continuity.md), and order revocation through the same
admissions. Install `Adapter(route, support.send, declare, items=support)`.
Only trusted installation code supplies `Support` for a specific
`Authority.binding`. Pin its contract independently as the digest of the list
`[service_id, destination, tool, declaration_without_condition]` and its
complete set of equivalent slots. Never derive this trust from the pack.
The promise includes the exact schemas and selectors, lookup completeness,
notification semantics and an atomic service comparison before any effect
on every submission, answer or retry. Successive assignments and
recreated items must never reuse version tokens. Do not install support
without that guarantee.

Supply these local checks under the existing admissions.

* `intent(auth)` returns the original `Intent` from trusted work. Bind
  owner, typed reference, immutable incarnation and assignment identifiers.
  Set `deliver` only when the lookup contributes to the work. The private
  input snapshot carries outside reads alongside the original sources.
  Rechecking the same facts is a server comparison. A changed preparation
  keeps previous evidence. A result may never supply its own intent.
* `read_schema(auth, tool)` returns the current lookup schema.
  `allow_lookup(auth, person, tool, arguments)` checks lookup rights.
  `allow_result(auth, person, preview)` checks visibility of every necessary
  field and audience member. `item_policy(auth, effect, audience, args)`
  must affirm `allow` or `ask` for the resolved change or send. Any other
  answer denies it. Keep the full preview private to authorized respondents.
* `support.read(request)` performs one bounded, credential-bound controlled
  lookup outside SQL transactions. Return `ReadReply(request, result)`.
  `support.verify(request, digest)` checks local proof against the exact
  request including its fresh ID. It cannot perform another lookup.
  Never treat that response as a receipt for the edit.

Recheck before each decision and possible handoff. The local departure
check compares the saved preparation and live grants. Service refusal
requires `Reply("stale", before_effect=True, exchange=exchange.digest)`
from the trusted adapter. This retires obsolete consent and asks the
service for current facts once. Submission is always a separate step.
Changed terms invalidate earlier decisions without extending their
deadline. Replacing a service round also requires a new local decision,
even if the original call was automatic. Lost replies and unverified
conflicts keep their uncertainty.
A refused retry cannot establish what happened to its predecessor.
Use the normal exact exchange receipt for status, including the combined
digest after retry. Status uses the saved edit with current authority
and performs no item read. Distinct references can point to the same
allocation. Concurrent edits can therefore wait on one another even
when their lookup keys differ. Uncertain submissions still need review.

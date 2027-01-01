# Describing catalogue tools

Providers can add `connections/tool-descriptions/<service-id>.json` to the product pack.
Install the reader first, then publish the complete pack and restart. To withdraw the
descriptions remove that file and restart. An older reader ignores this folder.
Existing connection permissions, critical and ordinary tool lists and verification
requirements apply independently of these descriptions. Use the service's original
tool names. No description is shared across connections by name.

## Example

```json
{
  "version": 1,
  "service_id": "studio",
  "tools": {
    "session": {
      "selector": "mode",
      "variants": [
        {
          "value": "plan",
          "effect": "add",
          "fields": {
            "topic": {"type": "string", "role": "text"},
            "members": {
              "role": "data", "type": "array", "required": false, "default": [],
              "items": {
                "role": "data", "type": "object",
                "fields": {"account": {"role": "recipient", "type": "string"}}
              }
            }
          },
          "trust": "fixed",
          "receipts": [{"content": [{"type": "text", "text": "Stored"}]}]
        },
        {
          "value": "cancel",
          "effect": "change",
          "fields": {"id": {"type": "integer", "role": "reference"}},
          "lookup": {
            "tool": "roster", "from": "id", "to": "number",
            "recipients": ["session", "members"]
          }
        }
      ]
    },
    "roster": {
      "effect": "lookup",
      "fields": {"number": {"type": "integer", "role": "reference"}}
    },
    "settle": {
      "effect": "send",
      "fields": {"fee": {"type": "integer", "role": "amount", "unit": "cent"}}
    },
    "stock_totals": {"effect": "lookup", "fields": {}, "trust": "internal"}
  }
}
```

## Operations and inputs

Use one operation directly or a selector and a nonempty list of variants.
The selector names a required top-level input separate from `fields`.
Each variant has one unique `value`, a string, boolean, integer or floating-point
number. Matching uses the parsed type and value. For example, false, 0 and 0.0
can select different operations. An unlisted value of a listed type is undescribed.
A missing selector or a different type is malformed.

Each operation requires an `effect` and a closed `fields` object. The effects are
`lookup`, `add`, `change` (including deletion) and `send` (including a transfer).
Every field and array item specifies a type and role.

| Type | Meaning |
| --- | --- |
| `string`, `boolean`, `integer` | Exact JSON type, without conversion |
| `number` | Integer or finite floating-point number |
| `object` | Requires its own closed `fields` |
| `array` | Requires one `items` definition for every element |

| Role | Meaning |
| --- | --- |
| `data`, `attachment` | General value or attachment |
| `text` | String |
| `amount` | Integer or number with a required `unit` identifier |
| `reference` | Nonempty string or integer identifying an item |
| `recipient` | Nonempty string or integer indicating a send |
| `notify` | Boolean indicating a send when true |

Fields are required by default. Use `required: false` to allow omission.
Optional fields can declare a typed scalar default or an empty array default.
Items cannot declare requiredness or defaults. Null requires `nullable: true`.
Defaults affect classification only and never modify a call.

A nested recipient or true notification flag turns an addition into a send.
For the example, an empty list means no recipients. The explicit empty default
extends this to omission. An omitted sending field without a default, or a null
in its place, leaves recipients unknown and cannot earn trust. A lookup operation
cannot contain sending fields. For an edit that includes sending fields, check
the existing recipients first. Clearing the list still requires this check.

A lookup maps one required non-null reference to one input of another operation
on the same connection. Supply `value` when the target uses a selector.
The recipient path lists 1 to 12 object keys in the target's structured result.
For example, cancelling session 7 calls for evidence from `roster` with
`{"number":7}`. Classification records the need and issues no request.
Missing, incompatible and circular targets leave it unresolved.
An offline caller can resolve a compatible edit with an additional
[item mapping](item-versions.md) and a qualified adapter.

List only compatible fields together. Separate alternatives with selectors.
For example, a variant accepting message text and an address must exclude
a conflicting draft ID. Unknown inputs at any depth invalidate a known call.
Leave combinations that cannot be expressed untrusted.

## Result guarantees

Omitting `trust` means `outside`. Use `internal` only if every success is limited
to internal data. If a result could contain contributions from outside the
organization, keep the entire operation outside even on replies without them.
Check the service contract and review changes regularly. A change of meaning
can be invisible to the reader.

Use `fixed` only for guaranteed fixed acknowledgements. Provide a nonempty
`receipts` array of complete parsed success objects with `content` and optional
`structuredContent`. Include every block, attachment and structured value.
Transport metadata and the separate error indicator are excluded. Object key order
is immaterial. Types, punctuation, extra data and list order matter. Errors,
unresolved lookups and unmatched calls never qualify. Matching establishes
only whether this result can be trusted for source tracking. It proves nothing
about whether a write completed.

## Limits and faults

Use strict JSON without duplicate keys. The file limit is 256 KiB.
A synthetic sample with 400 tools split evenly between two kinds of lookup,
nested additions and changes with references measured 85,635 bytes compact
and 183,351 bytes with two-space indentation. Other pack file limits stay unchanged.
Use ASCII letters, digits, hyphens or underscores for tool, field and unit
identifiers (1–128 characters). The existing service ID rules still apply.
Field definitions allow 12 levels including array items. Receipt nesting is
limited to 48 levels. Expressions and extra rule keys are unsupported.

An invalid envelope loses the entire file. An invalid rule loses every variant
of that tool. Other tools remain usable. Partial coverage is allowed.
Diagnostics use zero-based indices for variants, receipts and field positions
in file order. Resolve the reported fault and restart with a corrected pack.

## Installation and diagnosis

Install the reader first. Check the new directory with the offline pack
command and compare it with the installed copy using `--previous`. Inspect
the candidate report for changes in tool coverage and trust. Correct faults
before distributing the pack. Restart the Gateway to load the new snapshot.
To roll back, restore the prior pack and restart before downgrading the reader.

Files under `connections/tool-descriptions` count toward the catalogue digest.
The reader examines up to 200 files, reports up to ten tool faults per file
and counts the remainder. Installed and candidate checks flag invalid rules
for attention. The offline check exits unsuccessfully on those faults.
Verification logs differences for the account it checked, showing up to
20 safe names in each direction. A failed listing cannot establish which
tools are absent. Ordinary discovery does not perform this comparison.
Names, schemas and help from a server can reach a model at discovery time
even when it never calls a tool.

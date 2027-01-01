# Attachment fields in catalogue operations

Providers can extend an object with role `attachment` in a [version 1 tool
description](TOOL_DESCRIPTIONS.md). The private preparation code reads one
such object, or one path to it through objects and arrays. Here is an array
field named `enclosures` in an operation's `fields` object.

```json
{
  "enclosures": {
    "type": "array", "role": "data",
    "items": {
      "type": "object", "role": "attachment",
      "fields": {
        "title": {"type": "string", "role": "data"},
        "mime": {"type": "string", "role": "data"},
        "body": {"type": "string", "role": "data", "required": false},
        "asset": {"type": "string", "role": "reference", "required": false},
        "edition": {"type": "string", "role": "reference", "required": false}
      },
      "delivery": {
        "name": "title", "metadata": ["mime"],
        "content": "body", "encoding": "base64",
        "item": "asset", "revision": "edition", "contract": "export-v2"
      }
    }
  }
}
```

Every child must appear once in the mapping. Metadata can contain scalar
`data` or `reference` fields. Use an empty list if there are none. The server
binds their values through the complete arguments. The name is required and
nonempty. Source fields and the name cannot be nullable or have defaults.
Provide at least one of the following forms in the mapping.

* `content` plus `encoding` identifies a string of RFC 4648 standard Base64
  with required padding, zero pad bits and no whitespace. The empty string
  encodes zero bytes. Private extraction limits decoded bytes to 8 MiB
  across the call. It bounds encoded length before decoding and compares
  the canonical re-encoding. This costs linear time and temporary memory
  proportional to the payload. Storage limits also apply.
* `item` alone identifies mutable content. An item can also support a
  `revision` field with a required `contract` identifier using the tool name
  syntax. Both references take nonempty strings. Omitting the revision in a
  call leaves a mutable reference, even if the item looks versioned.

If both forms are available, mark all source fields optional. Each object must
supply exactly one of content and item. A revision requires an item. Arrays
preserve order and duplicates, up to 64 attachments. An explicit empty array
or declared empty array default can establish absence. Null, unexplained
omission, several attachment paths and unmapped attachments cannot. Ordinary
text links stay in the text. The server checks structure because only the
final classified call establishes which fields the service will receive.
Existing operation lookup requirements still apply. Private extraction
rejects operations with outstanding lookups.

## Checking a revision contract

Review the provider API and test the precise endpoint, operation variant,
field mapping and account configuration in isolation. Pin a revision, replace
the current item before collection and independently read back the delivered
bytes. Test a missing revision, revoked access and an incorrect item. Require
failure without fallback. Verify delayed collection too. Change the contract
identifier and repeat qualification when the service changes.

The identifier only selects evidence. The caller must independently establish
the qualified operation and destination, catalogue service, connection,
account and authorised item revision, including its review bytes. Use the
authoritative response for that specific version. Repeated reads of the latest
version cannot establish future behaviour. A service can silently break its
contract beyond the server's ability to detect it. No live verification or
delivery is enabled by installing these fields.

## Deployment

Upgrade readers first. Previous version 1 readers reject `delivery` as an unknown
field for the whole tool and retain independent tools. Existing packs still
load but supply no guarantee for unmapped attachments. Run the normal offline
and candidate checks, inspect coverage and trust differences, install the
complete pack and restart. Verify the catalogue digest. Invalid mappings
trigger attention and fail the offline check. To downgrade, restore the prior
pack and restart before reverting the reader. Recheck suspended work against
the active mapping. Removing a mapping prevents verified handoff.

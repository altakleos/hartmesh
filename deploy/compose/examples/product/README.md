# The example pack

This example pack uses eight fictional services on `example.com`. Copy the directory to your installation's operator directory to try the pack format.

See [Offering chat apps](../../README.md#offering-chat-apps) for the separate chat catalogue. Slack has a test date and one image. Discord needs verification mode.

## What it must print

```
cn pack --candidate /srv/hartmesh/operator/product.next
```

The summary line, where `<digest>` is twelve characters that change with any byte of the service files:

```
product pack at /srv/hartmesh/operator/product.next: connections.json format 1, revision fixture-1, sha256 <digest>; 8 services: 1 offered, 7 awaiting test, 0 left out; 2 guides; 1 picture; 2 problems
```

Then exactly these two lines:

```
product pack: 1 file is not part of the pack
product pack: connections/clients/sample-board.json: guide: missing for a client set up by hand
```

- The first is this file. The format counts every file at the top of a pack that is not part of it, `README.md` included, and does not print its name. Without this file the line is absent.
- The second is advisory, and on purpose: `sample-board` has a client made by hand and no guide, which the format allows.
- "1 picture": the summary counts the pictures of offered entries, and only `sample-mail` is offered.

With `HARTMESH_CONNECTION_VERIFY=on` on a verification installation, the same two problems follow this summary:

```
product pack at /srv/hartmesh/operator/product.next: connections.json format 1, revision fixture-1, sha256 <digest>; 8 services: 8 offered (7 untested, VERIFICATION MODE), 0 left out; 2 guides; 2 pictures; 2 problems
```

## Theme examples

`themes/` supplies four sample records, including a dark-only option,
a high-contrast palette and a theme with a font and drawings. The theme
summary for this directory ends in `4 themes in 2 categories, 0 left out; 1 font; default sample-plain; 0 problems`.
Changing a theme leaves the service digest intact.

## Model artwork

The [Tideglass entry](models/makers/tideglass.json) matches Harbor's Wave,
including its alias at Orchard. Its PNG depicts three overlapping rings,
drawn for this example. The model catalogue report includes
`Maker Tideglass: 1 prefix, picture`.

## What each file covers

| File | Shape |
| --- | --- |
| `pack.json` | Format 2 and revision |
| `connections/connections.json` | The format 1 index contains four categories in an order that is not alphabetical; `files` is used by no service |
| `connections/services/sample-mail.json` | A client made by hand and shared with a sibling; both kinds by sign-in; a company and a shared-synth limit with their notes; `authorize_params`; `issuer`; a picture and a glyph; **the one entry with `verified` set** |
| `connections/services/sample-calendar.json` | The sibling: the same client, other scopes, no limit, a glyph only, a general note |
| `connections/services/sample-crm.json` | A client made by hand, of its own; `resource`; a personal limit with its note |
| `connections/services/sample-board.json` | A client made by hand with **no guide and no client file**; a `display` with a category and neither picture nor glyph |
| `connections/services/sample-notes.json` | Registers itself; `revocation_endpoint`; **no `display` at all** |
| `connections/services/sample-pay.json` | A typed key, one secret field with help |
| `connections/services/sample-reach.json` | A typed key, two fields, one not secret, help for both |
| `connections/services/sample-desk.json` | Personal only; registers itself; `account_label` with `openid`; a picture and no glyph |
| `connections/clients/sample-suite.json` | Vendor; three steps with bold and every placeholder a step may carry; a `link` on step 1; the return address in step 2; a guide note; both disconnect notes |
| `connections/clients/sample-crm.json` | Two steps, no step marked for the return address, no vendor (both fallbacks) |
| `connections/clients/sample-reach.json` | A disconnect note alone, for a service connected with a typed key |
| `connections/pictures/sample-mail.png`, `connections/pictures/sample-desk.png` | Squares of one colour, 64 px and 96 px |

Every entry but `sample-mail` has `"verified": null`: it is offered only on a verification installation.

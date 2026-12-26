# Where text goes, and which models are offered

A message to a model ends up with a business: the one behind the key, and
perhaps a further one that it hands the message to. The product pack can carry a
description of these businesses. From that the Gateway tells people, for the
models set up on their installation, who receives their messages. Gaps in the
description are shown as gaps ("not known"). Requests themselves are sent as
ever; this is only about telling.

## Describing a business: `models/companies/<id>.json`

`deerflow/config/recipient_catalog.py` loads the folder into the `recipients` of
the `ProviderCatalog`. The code calls such a business a **recipient**, because
"company" is taken: in names like `company_keys` it is the customer.

```json
{
  "format": 1,
  "id": "orchard-labs",
  "name": "Orchard Labs",
  "model_providers": ["orchard"],
  "makers": ["orchard"],
  "runs": ["harbor:wave"],
  "web_search": ["built-in"],
  "facts": {
    "based_in": "AQ",
    "handles_in": {"places": ["AQ"], "mostly": true, "note": {"en": "...", "zh": "..."}},
    "trains": "no"
  },
  "through": {"harbor": {"trains": "may", "handles_in": null}},
  "read": "2026-01-01",
  "sources": ["https://orchard.example.com/terms"]
}
```

The first three keys are mandatory, with `format` fixed at `1` and `id` equal to
the file name. All others are optional:

| Key | What to put there |
| --- | --- |
| `model_providers` | ids from `models/providers/` behind which this business stands |
| `makers` | ids from `models/makers/`, if it also builds models |
| `runs` | models hosted here but sold by a reseller. Write the reseller's id, a colon, and the model string of the request, character for character |
| `web_search` | ids from `search/`, or `built-in`, whose queries arrive here |
| `facts.based_in` | seat of the business as an ISO 3166-1 alpha-2 code |
| `facts.owner_in` | the same for its parent; omit it when equal |
| `facts.handles_in` | where messages are processed. `places` mixes ISO codes with UN M49 region numbers, `mostly` admits exceptions, `note` adds a remark. A lone `note` is allowed and leaves the places open |
| `facts.trains` | `may` if messages can end up in training, otherwise `no` |
| `facts.trains_note` | own wording that is shown instead of the standard one for `trains` |
| `through` | deviations by reseller, see below |
| `read` | date on which somebody looked all this up |
| `sources` | links for the maintainers of the pack; no screen has them |

A remark has both languages, `en` and `zh`, each on a single line of up to 300
characters.

**Deviations.** An entry under `through` is keyed by a reseller's id and lists
facts that differ for messages arriving over it. Each listed fact is swapped as a
unit; `null` blanks it. Swapping `trains` discards the general `trains_note`. If
seat and parent coincide after the swap, the parent is dropped.

**Mistakes in a file.** Only a wrong mandatory key costs the entire file. Other
mistakes cost the value they are in, which then counts as a gap. Two details
follow from "never sound better than the truth": a broken deviation is a gap for
that reseller, not a return to the general value, and one bad part of
`handles_in` discards all of it, remark included. When two files claim the same
model provider or maker, neither gets it. `cn pack` and the log at startup list
each mistake with file, key and the check that failed, without quoting the value.
The models on offer and the saved keys do not depend on this folder at all.

**If the IT provider running the installation is itself described here**, its
name is reserved for administrators. The identity settings hold just a name, so
matching goes by name: either the file has the same one, or an entry in its
`model_providers` or `makers` does. A file under, say, the registered legal name
with no such entry can't be matched, and everyone would see it. Use the name from
the identity settings in that case.

## Working out the recipients

`deerflow/config/recipients.py` does this from the merged configuration plus the
catalogue and performs no I/O. All surfaces share it: the page, the confirmation
before a switch, the assistant's tool and `cn models`. For a model it builds one
`Way` per key in `RowInfo.sources`. Whether that key works at the moment plays no
part.

A way starts at the business behind the model provider; lacking a file, the model
provider stands in by name, with gaps throughout. It continues to those listing
the model string under `runs`. With more than one of these, the message reaches a
single one, but which is open. A provider flagged `passes_on` whose model nobody
lists leads to `ONWARD`, the placeholder for "somebody else".

Special cases:

- For the IT provider's own key the list decides. Lists in the old form lack the
  information; `model_lists._infer` derives it from class and address and
  ignores labels.
- If a customer's key was saved with a different address, that host is the
  recipient, and everything about it is a gap. The provider selected in the form
  proves nothing.
- No model provider on the row: a gap from start to end.
- Facts belong to a way (`Recipient.facts_by`). The same business may therefore
  be listed twice, with different facts.

`everybody()` unites the ways of all models that are switched on. Individual
choices are deliberately ignored, as background work and fallbacks can use any of
those models, and a reference to a disabled one is redirected to another. External
memory services (a model of their own, a different backend, a pre-screen, a
classifier) add a gap. `adds` and `drops` compute the difference one switch makes.

`handling()` condenses the places into one word:

| Value | When |
| --- | --- |
| `anywhere` | some recipient has no place at all |
| `countries` | each recipient has a complete list of countries |
| `partly` | in between: a region, `mostly`, or a remark |
| none | everything is switched off |

Out of scope: run tracing, extensions with model access of their own, and tools
that transmit content.

## `starts_off`: listed, but not yet offered

A `format: 2` list may set `starts_off: true` on a row. `model_lists._marks`
moves it to `model_policy.rows[]`, and `model_choices.starting_off` re-evaluates
it on each merge. The flag yields to people. It has no effect once an
administrator has moved the switch in either direction, whatever later versions of
the list say, nor on models served by a customer's key (even if the key can't be
decrypted right now), nor on any default: from the list, picked by an
administrator, or carried over by the upgrade. If all rows are flagged and nothing
else is on, the first of them is offered nevertheless, except one that was
switched off by hand. Old-form lists ignore the flag.

`company_keys._switched` applies the flag only while `WHERE_TEXT_GOES_READY` is
true. Before that a flagged row is offered like any other, since no screen could
tell its users why it went. `RowInfo.marked` carries the flag regardless: the
events below are recorded, so they count after the opening.
`RowInfo.will_start_off` is true for the rows it will then disable, and `cn` prints
their numbers.

Such a row reports `RowInfo.starts_off`. `RowInfo.off` is None, since there is no
person or date to report, so code must test `RowInfo.on`.

To keep the flag from ever removing something in use, the Gateway records an
explicit `on` event in `model_row_switches`:

- `gateway-start` does it at each start for flagged rows without a switch that are
  the current, kept or any former chosen default, or that a customer's key serves.
  It needs no wrapping secret for the latter;
- making a model the default records it, in the name of that administrator, for
  the new default and for the previous one;
- ticking it for a customer's key does too, unless it was switched off by hand.

Picking a model for oneself records nothing. The pick survives; until the model is
offered, messages use the default.

## `good_for`: headings and sequence

The values are `most_work` and `harder_work`. They may be set on a `format: 2`
row or, as a fallback, on a model in `models/providers/<id>.json`. Models lacking
both form an untitled group at the end.

`company_keys._in_order` is the only place that sorts: groups first, list position
second. It undoes the renderer's habit of putting the default on top. Models known
only from a customer's key are appended to their group. The page (`row_infos()`),
the picker in the chat and the fallback sequence all take this result, with two
exceptions: fallback begins with the default (`models[0]`, unchanged), and the
picker lists the default at the top of its group. Clients receive `good_for` only
for models that have a value. If none has, sequence and responses equal those of
earlier releases.

## The HTTP interface

`app/gateway/where_text_goes.py` assembles two responses, fresh each time and
marked uncacheable. They require a browser session. `language` takes the browser's
locale and falls back to English for anything but Chinese.

**Currently disabled.** The constant `WHERE_TEXT_GOES_READY`
(`deerflow/config/where_text_goes.py`) is not configurable. As long as it is false
the routes give 404 and are missing from the schema, and `starts_off` has no effect.
Parsing the pack and the sequence are independent of it. The release that enables it
can switch flagged models off, which belongs in its release notes.

### `GET /api/where-text-goes`

For anyone signed in, identical for all.

- `handling`: `state` as in the table above, plus the known `places`.
- `companies[]`: one element per recipient. `ref` is valid within the response.
  `kind` is `company`, `provider`, `address`, `unknown`, `unknown_onward` or
  `memory`. Then `name`, facts and `read`. `gets_it_first` marks a start of a way;
  `gets_it_from` lists the preceding refs. `runs[]` has the offered models, and
  `one_of` counts the candidates when the exact one is open.
- `web_search[]`: the selected engine followed by the built-in fallback, with
  `opens_pages` and `companies[]` (empty for a gap). The list is empty when
  searching is disabled.

Remarks for client code:

- Places come with `code`, `name` and `in_text`, the form for running text.
  `place_names.py` derives them from CLDR. Clients must not translate codes.
- Keys, addresses and provider ids are withheld. The IT provider appears with
  `is_your_provider` and without `name`; remarks mentioning it get a neutral
  phrase instead. Its names are those of its file and of the entries listed there.
  Replacement is by complete name and spares longer names found elsewhere in the
  pack.
- `handles_in.places` can be `[]` next to a `note`.
- Rows without `display_name` are labelled with `name`.

### `GET /api/ai-models/where-text-goes`

The administrators' variant. Nothing is withheld, hosts included. It has the line
`included`, stable `id`s, and recipients of disabled models (`gets_text: false`).
`models[]` holds every row with its `ways` (`key`, null for the IT provider's;
refs in `first` and `runs`; `passes_on`), `adds` and `drops`, and in addition:

- `passes_on`: a reseller none of whose models is claimed by a file.
- `maker_left_out`: we know who built the model, all recipients have files, and
  the builder is not one of them.
- `maker`: ref of the builder if it is among the recipients, null otherwise. A row
  on the page names it when several companies could be the one that runs the model.
- `cost`: compares a sample request (20k tokens in, 1k out) with the same on the
  default, see `deerflow/config/model_costs.py`. `times` is the ratio with one
  decimal, at least `"0.1"`. `step` selects a sentence: up to 0.15 `much_less`, 0.35
  `quarter`, 0.8 `half`, below 1.25 `same`, then `times`. `costly` starts at 1.75 and
  makes the page ask before such a default. `prices_of` is the earlier of the two
  price dates. The default gets a `cost` only if some other row has one. A model
  billed to the customer has `{"billed_by": name}`. The field is null when prices or
  currencies are missing or don't match, and when the default is billed to the
  customer.

`budget` on the top level is true if the IT provider declared an included amount and
no company key takes precedence. Only then may the page mention a budget; its size is
in no response.

`model_providers` covers what a key can be added for: by id, with facts and
`passes_on`.

## "Who can see what"

`GET /api/who-can-see` delivers a complete page of text for the caller. `parts[]`
have an `id` (`chats`, `kept`, `synths`, `models`, `others`), a `title` and
`blocks[]`:

| `kind` | Content |
| --- | --- |
| `text` | paragraph; `pieces[]` alternate between `text` and `strong` |
| `handling` | coloured box with `state`, `title`, `text` |
| `companies` | list of `name`, `from`, and `facts` as label/value pairs |
| `note` | date line under the list |
| `open_ai_models` | button, administrators only |
| `rows` | other receivers, `title` and `text`. `speaking` rows need a browser with dictation |

Wording happens on the server since the assistant quotes the same parts
(`in_words`); page and assistant can't diverge. The modules:
`who_can_see.py` selects and is pure, `who_can_see_texts.py` contains the strings,
`who_can_see_here.py` collects the current state. A failed lookup fails the
request. Dropping a part instead would read as an all-clear.

When changing anything here:

- Treat each string as a commitment. A new outbound path in the product can break
  one, so search the strings first.
- `others` lists web search or page opening, active services (also those added by
  URL, shared and personal), chat apps from `apps_in_use` plus a personal Telegram
  bot, speech, and external run records (`TracingConfig.leaves_the_server`). If the
  only candidate is browser dictation and the browser lacks it, the client drops
  the part.
- `_other_parts` is an allowlist check. Whatever tool, extension, sandbox,
  guardrail, memory check or program is configured but missing from `_KNOWN_PARTS`
  yields one generic row. Extend the allowlist only for something purely local or
  covered by another row.
- `kept` gains a sentence when `_stored_outside` finds a database host or a blob
  store beyond this installation. Sockets, loopback, undotted names, cluster
  services and `.docker.internal` count as inside, any other address as outside.
  A network mount under the storage folders can't be recognised.
- Image search is not listed separately in a business file and shares the ids of
  `web_search`. With a selected engine that lacks images the built-in one handles
  them, which the row mentions.

In the frontend, `core/who-can-see/api.ts` refetches on each visit. Dictation in
the browser is shown when the message box would use it; server-side speech
recognition has a server row. `openWhoCanSee(opener, part)` in
`components/workspace/settings/who-can-see.ts` navigates to a part by `id` and
restores the previous place on Back. Without the server feature the older strings
in `company-setup-*.ts` are used, and a test compares the surviving ones with the
server's.

## The assistant's tool

`who_can_see_what` (`deerflow/tools/builtins/who_can_see_tool.py`) gives the model
the page as plain text together with the configured model, the one that really
answered, and instructions for replying. It is read-only and never cached.

`bind_for_the_ai` in `who_can_see_here.py` attaches it when a run starts, provided
a signed-in person typed the message, be it on the web or over a connected chat
app, to whichever assistant. Subagents, assignments, schedules and foreign callers
go without.

- Private details (personal services; for administrators the IT provider's name and
  the included amount) are returned only if the caller is the sole reader.
  `nobody_else_reads` (`chat_readers.py`) checks on each call and says no for synth
  chats, chats bridged from an app, shared ones, and any it fails to inspect.
  Extend it with every new kind of access. Withhold details from the tool result
  itself; an instruction to keep them quiet can be talked around.
- The caller's identity travels as `WHO_CAN_SEE_CONTEXT_KEY`. The worker sets it,
  rejects an incoming one, and clears it when the run ends.
- Who built a model comes from `models/makers/` (`builders()`), shown under the name
  of its company file if there is one. No match means "not known". The display name
  is never evidence, and the rules say so to the assistant.
- The system prompt grows only when the tool is attached, so it is unchanged while
  the feature is disabled.
- The model passes the part as an argument, returned in the artifact as
  `{"who_can_see": {"part": "people" | "models"}}`. The web client turns it into one
  button (`frontend-hm/src/core/who-can-see/answers.ts`); chat apps get a localized
  sentence on finding the page.
- Errors are reported as errors, for chat apps with that sentence, so the model
  isn't tempted to improvise.

## Confirming a new recipient

Some actions would send everybody's messages to a business that gets none today.
`app/gateway/provider_keys/new_companies.py` makes sure an administrator has seen
it. Affected are

- `PUT /api/ai-models/switch`,
- `POST /api/company-model-keys`, `PUT /api/company-model-keys/{id}/models`,
- `PUT /api/company-model-keys/{id}`, since a new secret can revive models that
  were stopped by an unreadable key or a changed address.

The request carries the ids that were displayed in `companies`; no field equals an
empty list. In one transaction, holding the lock on customer keys, the server
merges before and after and compares. An unlisted newcomer aborts it with code
`new_companies` and the full list with facts, for the client to ask again. For
keys this is the final line of the stream, after testing. Listing too many ids is
fine. The memory service is not counted, and actions that only remove models are
exempt.

On success `added` and `gone` name the recipients gained and lost.

The previews (`POST .../check`, `POST .../discover`, `GET .../choices`) attach
`first`, `runs`, `maker` and `adds` to each model, with facts in `companies[]`. A model
switched off by hand adds none, as a key doesn't switch it back on. Previews inform;
only the action enforces. All of these accept `language`. With the feature disabled
the fields are gone and `companies` is rejected like any other unknown field.

## Frontend of "AI models"

In `frontend-hm/src/core/ai-models/`, `where.ts` parses the administrators'
response and `companies.ts` phrases it with `core/i18n/locales/model-companies-*.ts`.
Neither needs a component to be tested.

- The feature flag `where_text_goes` from `GET /api/features` turns it on. Off,
  unanswered and failed all give the released list. Such flags are read through
  `useGate` (`core/features/gates.ts`), which makes no request and needs neither a
  session nor a query client, so tests of released screens need no mock for it.
- After an error or 8 seconds a retry appears over the list. Models are shown
  without recipients meanwhile. Disabling one works; enabling is blocked, because
  the confirmation would lack its content.
- `contracts/where_text_goes_answers.v1.json` stores real responses. Backend tests
  generate and compare it (`tests/support/page_answers.py`), frontend tests parse
  it (`tests/unit/core/ai-models/server-answers.test.ts`). Extend it along with the
  response.
- The notice in the chat about unavailable models doesn't depend on this request.
- Null and absent values are displayed as gaps. Nameless recipients get no fact
  box; the sentence has already explained them.
- On `new_companies` the dialog reopens with the server's list; when adding a key
  the text above the button changes. A different selection resets it.
- Dates are calendar dates, never shifted by time zone.

## Operators: `cn`

`cn models` prints three sections. `where_text_goes` has a line per model, noting
`starts_off`, and a summary for all chats. `companies` is the to-do list for the
pack: model providers nobody describes, resold models without a host, `runs`
entries matching nothing, mistakes. `marks` shows who would notice a flag: recent
users of the model (30 days) and custom agents configured with it.

`cn models --check FILE` and `cn pack --candidate DIRECTORY` print it for a file
or pack that isn't installed yet, combined with the local keys and switches.
**Look at `marks` before rolling out new flags.** Those users and agents fall back
to the default without anyone on site having done something; switching the model on
beforehand prevents it. An extra line warns if the candidate also moves the
default off a flagged model. A list the Gateway would not start with produces
`models_refused` and the verdict `attention`.

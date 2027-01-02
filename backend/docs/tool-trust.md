# Controlled permissions for changing tools

This internal check extends [standing choices](account-continuity.md) for
offline [reviewed actions](action-review.md). No service is registered and
no existing connection gets a new permission. The extension API cannot order
a tool restriction with the credential check and the final release of a call.
These checks run together in the harness.

## Installation contract

The host supplies `tool_trust = ToolTrust(choices, listing, policy)`. Supply
the same trusted `Choices` for outside allowances through `input_choices`.
Keep independent reasons in `host.reasons()`. The new path considers only
ordinary task and connection grants from the older example. Its individual
and whole grants need their own evidence. An ordinary grant, operation rule
or provider review never creates a tool grant.

* Obtain a complete, authorized service listing in verification mode.
  Reject partial pages, ambiguous JSON and stale or unverified responses.
  Give `observe` the original definitions, a strictly increasing revision
  and a matching map of independently attested, stable tool IDs. A missing
  identity is represented by `None`. A service name, schema, URL or display
  label is insufficient proof. Change the ID when a tool is replaced.
  Never recycle it. Withhold affected use when continuity is uncertain.
  Supply the same verified identity across a rename. Keep all evidence private.
* Use the returned presentations throughout model preparation, including
  helper and search results. Continue to validate and submit against the live
  input schema. Definition fingerprints cover the complete original record.
  Only the descriptions recognized by the [review comparison](TOOL_REVIEWS.md)
  can differ for wording preservation. A separate delivery fingerprint checks
  the text and nested inputs at the model boundary. A generic approval or an
  old receipt alone cannot establish which wording reached the model.
* `listing(authority)` returns the current immutable observation.
  `policy(authority)` returns a provider `Policy` and independent `Limits`.
  Trusted data selects the permitted modes. No modes are enabled by default.
  Serialize listing, permission, policy and review changes with admissions,
  across workers. Publish each new observation with `publish(store, host)`
  before allowing use, including after a new sign-in or provider selection.
  If publication fails, withhold use until it succeeds. Never reuse revisions,
  including after reversion or restart. Do no network I/O under admission or
  the action lock. The authenticated host supplies all actors and checks live
  rights. No action may take an alternate submission path around these checks.

## Customer decisions

Use `inspect` only for an authorized manager. Its private result compares
the saved and current versions. Passing an action also evaluates retained
instructions and includes the reasons recorded at its last assessment.
Keep tokens, identifiers, definitions, changes and reasons out of shared
views, errors, logs and prompts. Pass the token from that review to `decide`
under fresh management authority.

| Mode | Effect |
| --- | --- |
| `tool` or `review` | The default individual choice requires the original definition. |
| `keep` | Require verifiable original wording in all contributing inputs. A prose edit requires the provider to select the approved original. |
| `future` | Include later definitions of the same tool, even if its powers grow. |
| `whole` | Cover later additions and revisions on this connection. Respect narrower choices. |
| `off` | Block use of the chosen tool, even after an action approval. |
| `inherit` | Explicitly remove the individual choice and apply the connection setting. |
| `stop` | Withdraw whole and individual positive grants together. Keep exclusions, unresolved reviews and separate outside allowances. |

Keep the original as the comparison point until a manager makes a new choice.
A detected change outside scope requires a new decision even after restart
or reversion. If proof is incomplete, check again when it returns.
An outage never establishes replacement. A verified reconnect can preserve a
grant for new work. A break in account continuity retires that permission.

A grant adds no access. It cannot answer a waiting question or authorize an
unmatched dispatch. Keep exact operation checks, independent reasons and
repeat checks. Evaluate a separate read exception against its exact checked
version, verified identity, connection and account period independently
of any delegation. The existing status query retains its own eligibility requirements.
At handoff, check the actual lookup tool for exclusions and pending reviews.
Missing status evidence leaves an uncertain delivery unresolved.

The customer may accept stale instructions or changes that are invisible in a
definition. An observed difference establishes neither service behavior nor
safety. Any future interface must explain whose account is used, who may act,
what could be shared or deleted without asking, possible new powers, the limits
of detection and how to withdraw.

## Storage and recovery

The optional records share the encrypted [action store](action-store.md) and
its 8 MiB limit. The listing holds at most 2,048 tools and 4 MiB, each
definition at most 256 KiB. The store admits up to 1,024 scopes and 2,048
individual settings per scope. Up to 2,048 names per scope can be retained
across renames, including names whose current occupant is unknown. A decision
on the verified identity leaves an unresolved name's restrictions intact.
If another tool takes that name, review it separately. If the same tool
returns, its current decision applies. Retain fingerprints and restrictions without
copying message bodies or raw definitions. Exhaustion withholds publication.
Use one primary, one host policy revision and one worker version. Update all
workers together before enabling the controlled source. Old workers reject the
additional history field. Legacy preparations lack identity proof and require
fresh preparation. Do not discard receipts or replay unresolved work.
Fence workers and take a complete snapshot before upgrade. For rollback,
restore matching software and data, reconcile possible departures and require
fresh authority before reactivation. Never remove the history field to
downgrade.

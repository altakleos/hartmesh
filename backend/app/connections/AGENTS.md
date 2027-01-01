# Service connections

Keep the internal [usage preview](../../docs/company-usage.md) read-only.
Use the installed catalogue and viewer's current synth and task rights on
each page. A retained response and a current grant are independent.

Keep [account proof](../../docs/account-continuity.md) local to the successful
credential exchange. Labels and sign-in claims alone convey no authority.

Keep the offline comparison aligned with saved credentials. The backend
image includes the Compose renderer for offline model validation. Keep
that file in the backend build fingerprint.

The Gateway and operator CLI share `app.connections.service`. Browser
administrator routes change service switches and installation clients.
Install the harness store before runtime initialization and sweep encrypted
values and expired sign-ins after migrations. Compute attention for the caller:
each faulty service once, by name, and only what that person can repair.
New company address definitions reserve catalogue IDs and the `my_` prefix.

While `first_page.FIRST_PAGE_READY` holds, an administrator connecting for the
company may ask (`switch_on`) for an off service to be enabled by it. Such an
attempt is let past "switched off" only while the switch is unmoved (`Switching`), and the switch is written in
the transaction that stores the connection (`switch_on_with_connection`).

A person's own sign-in may carry a `synth` (behind `synth_start.SYNTH_START_READY`).
A new connection, not a renewed one, is then switched on for it after being
stored, by `change_personal_grant`, which asks again whether the person may use
the synth and may switch (`may_switch`, what the switch's route asks; switching off asks nothing more); a chosen
`without` is not given once the lists are gone. A refusal keeps the connection and
the return line says so. An
administrator's such attempt switches the service on too, only with `switch_on`
(the question said so) and while both gates are open. A role ended on the way
stops it only while the service is still off. Until the switch is recorded
(`_SWITCH_WAIT`) no read takes the line.

The provider's app (`shared`, `sign_in_service.py`) is offered once the pack has
its test day and the service's address, and the settings its ID and secret.
`tests/test_provider_app_as_before.py` compares whole recorded answers: while one
is missing, only the operator may read more.
A connection and a pending sign-in remember their app in `client_origin`. Ask
`catalog.entry(service_id, origin)` for addresses and `store.registration` for
ID and secret; `connection_clients` holds the company's own apps only. Lock the
person, then `hold_client`, then the connection.
`store.app_for_sign_in` decides whose app a new sign-in uses. An administrator
chooses it in `app_choice.py`; saving an own app chooses that one. Every decision
about a client takes `hold_client`. A switch touches no connection and removes no
app. Removing the own app beside the provider's ends its access within the hour
(`end_client_access`); `kept` refuses one that is in use. Until then the
connection reads `app_removed` and counts for attention, and afterwards
`needs-reconnect`, also when nobody used it; both are worked out when read. From the sign-in
service only `invalid_grant` (`sign_in_service_refuses`) means that signing in
again helps. Every other fault is `sign-in-unreachable`: nothing is stored or
marked. The company's own app keeps its older rules.
`service_status.ask` keeps the service's word on each app (`open`, `stopped`,
`ended`) in `provider_apps`: at the start, every five minutes and before a
sign-in, never inside a transaction. No answer leaves the last word; an app
missing from an answer is ended. Slack's word is under `slack`, the company's
choice under `chat:slack`. `store.provider_app_state` reads the word. Work out
`app-unavailable` (`app_reason`) when reading and never store it, so that an
open app needs no repair. Say "needs reconnecting" only where a sign-in with
the app that `app_for_sign_in` names can be done now.
A sign-in with the provider's app is judged in `_finish`, under `hold_client`:
an `id_token` without the pack's `work_account_claim` is a private account.
`private_account` keeps that until the next sign-in; the switch
(`set_private_accounts`) is read before every call and gives
`private-not-allowed`, worked out like `app-unavailable` (`KEPT_REASONS`). A
refused account's name goes only to the person who signed in, a connected one's
only to its owner and administrators, and never into a conversation that others
may read (`synth_reader`).
`chat_sign_in.py` adds the provider's Slack app by the same callback. Its pending
sign-ins have the service ID `chat:slack`: `_consume` hands them over, and
`take_outcome` leaves them to `GET /api/channels/slack/app/return`. Ask whatever
can refuse before the code is exchanged, since from then on the app is in the
workspace. After that never drop a token: use it, or keep it as `leaving`, and
commit the outcome with it. A used-up state that led to no token is a possible
loss (`possible_loss`); only `_settle` reads it, also at each round of
`service_status.poll`. Nobody knows its workspace, so a token stored later
settles it only after a line that says so. Delete sign-ins through
`past_sign_ins`, which spares what was not told. Administrators only, read anew
in each transaction. Routes that leave an app also work once it is not offered.
`ChannelCatalog.shared_offered` alone decides that: the pack's day (or
verification) and permissions, the service's address, and all that
`config/sign_in_service.py` finds missing: ID, secret, keys, public host, database.
`chat_leaving.py` takes that app out of workspaces: Disconnect at once, before
anything is deleted, and `leaving` tokens in a loop of its own, which claims a
row (`tried_at`), asks without a transaction and forgets the token only after
the service's 204; every other answer means "not done". Any step may be the
process's last. Until somebody adds the app, `chat_app_added` wakes that loop.
Such a request and an exchange never overlap: each is claimed
under the app's lock, looks for the other and waits outside the transaction.
Going back to the own app ends accounts of any other workspace, or all where its
workspace is not known; `back_keeps_accounts` says so before. What administrators and
the operator are told comes from `app/channels/slack_app_state.py`, which reads
the database only, so that every process says the same.
Tell operators through `tell_operator`: one line when a fault begins, one when
it is over. Tests use `company` and `says` from
`tests/support/provider_app_company.py`, with a sign-in service on loopback;
say there what happened, not which answer to give. The browser tests get the same
company from `support/provider_app_gateway.py`.

The public GET callback resolves the session cookie and redirects with a return
marker. The signed-in person reads the recorded outcome through the private
connection list. Registration, exchange and cancellation use the restricted
HTTP client outside database transactions. Keep callback queries out of Gateway
and nginx logs, including nginx diagnostics when the Gateway is unavailable.

The Gateway supplies the ordinary chat suggestion tool with current personal
sign-in choices. Check eligibility when assembling tools and again when called.
Carry the service ID and display name in the tool artifact. The web client reads
current service state before it offers sign-in from a saved conversation.

After a key probe or company OAuth exchange, lock the administrator’s account row
and person key before storing credentials. Read account eligibility and the current
role ceiling in that transaction. A provider response confers no local authority.

`cn models` (`model_command.py`) adds `states` (each key or model in a state,
its kind and when it began) and `failing`; `_run` returns 1 while `failing`
is non-empty: a setting's key used up or turned away (`at_limit`, `refused`),
or not one row able to answer (the running rows merged with the company's
keys and the stored states). Before the state tables exist it reads no state.
Notes (`read_notes`, guarded by `has_table`) are listed under `states` with
status and code; a setting's key with one is also `failing`.
The stored model choices (guarded by `has_table`) join that merge: `choices`
lists the default in force with its source and each row on or off (who, or
the move, and the day), `choice_events` the latest ten. No row switched on is
its own first line and `failing`. A state or note of a key that serves only
rows switched off is marked not in use and is not `failing`. `--check` adds
`warnings`: the candidate file with the stored switches leaving no row on, or
leaving out the default an administrator chose.
`model_recipients.py` adds `where_text_goes`, `marks` and `companies` to `models`,
`models --check` and `pack --candidate` (`backend/docs/WHERE_TEXT_GOES.md`).
`cn models check SETTING` takes the key where `reach` does, checks it through
the setting's first row (`model_checks.send`, the client proven to carry the
key), and on success ends the key's state with `end_now` (`by: operator`)
and its note with `end_note_now`. A failure says "still" only for the kind
held (`_held_kinds`); one with no kind is worded from status and code.
It holds `reserve_check_now` and prints no key; the Gateway reads the write
at its next run's admission.

### Installation themes

`ConnectionService` loads the theme snapshot after the service catalogue, even
when no services are available. Keep file access in the startup worker. The
session routes under `/api/v1/themes` use only validated records and cached
font bytes. Use `theme_drawing` to compile backgrounds and keep file names
and operator diagnostics out of browser responses.

### Learning instructions

`config/prompt_pack.py` owns the file report shared by the standalone checker,
renderer and `cn pack`. Read candidates separately even with broken connections.
Only an invalid file affects the verdict. Never include text or unknown keys.
Gateway configuration publication pins the installed file before a synth binds
storage. See the [operator guide](../../../docs/guide/synth-memory-prompt.md).

### Search catalogue

`ConnectionService.searches` is a startup snapshot. For `cn pack --candidate`
read the proposed catalogue separately under the same verification setting.
Report its problems under `searches` and include them in the pack verdict.
`cn models` reads the running configuration and calls `operator_report` in
the model states transaction. Keep the command independent of Gateway
memory, include `web_search` even when the model merge fails and append
search failures to `failing`. Candidate previews and model probes bypass it.

## Sorted tools

An entry of the service pack may sort its tools: `"actions": {"critical":
["water_beds"], "ordinary": ["count_leaves"], "sorted": "2026-12-02"}`. All three
are needed and no name may come twice; otherwise the service is not offered. Treat
a tool that neither list names as critical. `display.choices` words the choice:
`without` and `with`, each a `name` (40) and a `text` (160), and an optional `note`
(300), as `{en, zh}` with `{service}` and `{product}`; one wrong word gives both
sides the general ones. The reader is `deerflow/mcp/service_pack.py`, only while
`synth_start.SYNTH_START_READY`; closed, `actions` is an unknown field
(`test_service_actions.py`).

A synth's switch for a person's own account keeps a `choice`. `with` gives what
`tools` offers, `without` the ordinary tools among them. Anything else gives
nothing, and so does `without` once the service sorts no tools (`choice_problem`).
Whoever writes a grant row, a held one too, passes the choice on. `_read` works the
limit out from the locked row before every call and after a renewed sign-in; never
trust the definition's list there. Switching on names no choice: `without` where the
tools are sorted, else `with`, so closed it is always `with`. Only the person reads
their choice (`test_synth_service_choice.py`).
`needed_services.py` answers with one code per asked service, for the reader and one
synth. Its codes and reasons are a contract with the page; which account works is
always `_state`'s word (`test_needed_services.py`).

The company's connection keeps its own `choice` in its row, for everybody and
everything that uses it, and the synth's switch for it another one in the extensions
file, beside `given_by`. At each call the stricter of the two holds (`strictest`), and
neither changes the other. An entry without a choice is from before and counts as
`with`; a connection added by address never has one. `stored_definitions` and `_read`
apply the row's, so do not build a definition elsewhere. `_read` also reads the file
again for the synth in `calling_synth`; a definition holds the limit but never whose it
is, so that synths share a list of tools. `save_connection` needs a `first_choice`,
which only a new company connection gets. Only an administrator changes the company's
(`company_choice.py`), only the synth's owner the synth's (`choose_for_grant`, or named while switching on), which is
never `with` while the company's is not. Closed, neither address exists and the file gets
no choice (`test_company_service_choice.py`, `test_company_choice_saved.py`). For a service
without `actions` answers name no `choice`, unless a saved one still limits (`choice_shown`).
Connecting may name the choice, in the sign-in's body or, as a service names its own
key fields, as `?choice=` with a key; it is saved with the new access, and without one a
connection in place keeps its own (`test_company_choice_connecting.py`). Whoever saves
one, named or not, ends the waiting questions it keeps back, with `ending_for_company`
in the same transaction; `held_by` in the question's row says whose choice it was
(`test_company_choice_ends_questions.py`). An administrator also reads `losing`: how many
shared synths have `with` or no choice, never a word of a private one
(`test_service_connection_setup.py`).

A model may call a tool it was not given. Where the name stands under a connection
whose choice limits it, `InstanceAuthorityMiddleware` refuses that one step, before
anything that would ask for approval, and the model writes on. A made-up name from
anywhere else still stops the run. The synth learns the choice's name and the tools it lacks from
the inventory note, which only the model is sent. Never put the choice into a stored
refusal or event: others in the conversation read those. For the company's connection
`service_choice_notes.py` writes the note, which names who can change it, and the
block in an ordinary chat's prompt; the event says `held_by`
(`test_company_choice_told.py`). The log names each tool once
per start that the pack does not sort or that an account's list lacks; the check in
verification mode returns both, and tools whose own marks do not fit their list. The
marks decide nothing (`test_synth_refused_step.py`).

## Provider review

Keep `review_command` in the standalone operator process. The command binds
that process's store for `probes.check`, suppresses logging during discovery
and requires a live test session before listing. Keep definitions on the
private terminal and in a separate candidate only. Recheck the whole listing,
account, connection version and catalogue at confirmation. Do not add a
customer route for capture. See [the workflow](../../docs/REVIEW_COMMAND.md).

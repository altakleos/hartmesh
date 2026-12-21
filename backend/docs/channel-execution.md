# Correlated channel execution

Managed Telegram model runs use this generic protocol. Publication recovery and
final-output completeness have their own contracts. A server receipt or successful
run status alone never proves a complete final answer.

## Host capability

`InboundMessage.execution_required` and `execution_context` are host-only values.
Literal `False` plus `None` preserves the ordinary path. A missing required
context, malformed flag or malformed context refuses before default-client
construction. A supplied valid context always uses its capability, including
when a check refuses. Metadata cannot manufacture or replace this capability.

The frozen scope captures publication, real human owner, connection, chat,
original thread, endpoint fingerprint and resolved factory or synth target
before asynchronous queueing or preparation. Conflicting carriers refuse. The
manager uses the supplied client without changing the current conversation map
or remembered target. It preserves original content and file metadata.

The generic facade uses a retained HTTP owner through public JSON/SSE methods.
It detaches JSON off-loop, validates the detached snapshot and dispatches only
that snapshot. Immediately before transport it awaits operation authorization,
requires literal current authorization, then checks the owner's dispatch gate.
The creating request carries a stable publication Idempotency-Key, explicit
continue-on-disconnect and null completion. It never retries a creating POST.
Read timeouts are 30 seconds; creating connect/pool timeouts are 5 seconds and
read/write timeouts 300 seconds. Streams use public SDK decoding without reconnect.
Post-response authorization runs inside the same retained owner task or stream
pump. Closing an iterator drains that check; a closed iterator cannot yield a
late part. Delivery also rechecks current read authority after its final await.
A stream frame reads what this process holds every time and takes the full check
at most once a second (`FRAME_AUTHORIZE_SECONDS`), because that check is about ten
SQL statements and a frame can arrive thirty times a second. A revocation only the
database knows therefore stops a stream within a second. Until then a frame can only
feed the preview of the chat already reading that turn, and each preview send has
its own check of the owner, the ceilings and the link. A final answer takes the full
delivery check.

Closing run admission blocks new creating dispatch only. A dispatched wait or
stream retains read authorization through manager drain. Preparation borrows the
owner; only final supervisor teardown closes it, before persistence. Network
cancellation stays prompt; started codec, SQL and resource cleanup remain owned
and drained. Errors carry fixed protocol text, never provider payloads or secrets.

## Creating v1

`RunCreateRequest.channel_execution` accepts exactly integer version 1 and a
32-character lowercase hexadecimal publication ID. Its presence requires trusted
internal authentication and a currently available real human owner. The Gateway
requires an existing thread owned by that exact human and an actual configured
`AgentConversations` authority. A bound instance also requires current access and
conversation readability before its normal host execution admission. Missing
authority returns 503; unavailable access returns 404 before readiness effects.

Version 1 admits one genuine visible human message, optionally carrying a closed
canonical `human_input_response`. The shared strict output-source reader rejects
unknown fields, coerced versions and malformed response data before stamping the
new publication. Hidden responses remain unsupported; a valid response mark alone
grants no action or network permission. The normal current owner/thread checks
still apply. Resume/checkpoint input, hidden/framework-only or ambiguous input, bootstrap,
Work activation, cancel-on-disconnect and non-reject concurrency are unsupported.
These checks precede instance readiness or preparation effects. Ordinary callers
retain their original ownership/validation order and defaults.

Incoming `channel_turn_id` markers are removed even for untyped internal message
input and from request/config metadata. On a detached normalized message, only
the admitted genuine human receives `channel_turn_id=<publication_id>`. Live
run/checkpoint metadata carries the same server stamp. The canonical persisted
input and request hash are computed after stamping; caller objects are unchanged.

Server-owned `runs.kwargs.channel_execution` contains version, publication ID,
raw human owner, thread, canonical factory (`lead_agent`) and the actual loaded
`AgentConfig.name` or null. The private worker carriers are pinned to that actual
definition. The run row's requested assistant alias can differ from its canonical
factory. The receipt is never recovered from request metadata or worker text.

For persistent instances, the custom-agent slot stays null. The durable thread
binding and host `AgentExecution` select the adopted definition; the v1 receipt
does not attest an instance ID or definition revision. A host channel scope can
carry a separate `instance_id`, which its thread read matches against the
Gateway's authoritative binding projection, never editable metadata.

Every idempotent reuse checks protocol presence in both directions, full receipt,
owner/thread, canonical input, requested assistant and disconnect mode. Existing
knowledge-default hash compatibility applies only alongside these checks. Legacy
metadata cannot promote a run to v1. Durable admission and worker attachment have
no intervening await. Only an actual v1 busy admission returns HTTP 409 with
`{"detail":{"code":"thread_busy"}}`; other conflicts and SSE error frames do not
establish busy status. Ordinary busy responses keep their text.

## Strict reads

Exact run, run-page and run-message endpoints opt in with
`X-DeerFlow-Require-Channel-Execution: 1`. Supported completed lookups acknowledge
`X-DeerFlow-Channel-Execution-Version: 1`. Unknown or duplicate request versions
return 422. Missing acknowledgement means uncertainty, including a legacy 404.

The server revalidates the real human and actual stored thread owner, then reads
under that raw human's context. It checks actual run owner/thread and validates
any present receipt before projecting a response. Explicit scope denials return
404 without acknowledgement. A completed supported lookup finding no run returns
404 with acknowledgement. Store, mapper, projection and backend failures return
a fixed 503 without acknowledgement, even if a backend raises HTTP 404 itself.
An already-started SQL source read drains before cancellation leaves its owner
scope and session; teardown must not abandon a database connection.

Bound conversation reads additionally require current access and being in the
conversation; an assignment's needs access alone.
They need no execution readiness. Every strict lookup refreshes the human,
stored owner, original binding, thread incarnation and grants after source reads,
before acknowledging data or absence. SQL requires its actual binding reader;
missing authority cannot become an ordinary thread. Memory-only startup issues
a no-instance proof bound to the exact Memory thread store. SQL startup clears
it, and observing a real binding reader retires any older memory proof.

`RunManager.get`/`aget` and `list_by_thread` use `require_store=True` together with
`raise_on_store_error=True`. Configured MemoryRunStore is valid authority. A cached
positive is process evidence, not a health probe; missing authority is rejected
even with cache. Actual misses and pages query the store. Strict hydration maps
observed rows before post-await cache precedence; pages validate duplicates too.
Malformed raw kwargs cannot become legacy receipt absence. Ordinary compatibility
and existing raise-only lifecycle semantics remain unchanged.

Message pages validate the complete event envelope, owner when present, exact
thread/run, strictly increasing positive sequence, exclusive cursor bounds,
message category, event type, content shape, metadata and timezone-aware timestamp
before acknowledgement. This proves a supported source lookup, not final-output
completeness. The facade also checks the acknowledgement and exact receipt scope;
absence or ambiguity permits further reads, never a second creating POST.

The run-events endpoint's strict read serves one query alone: `event_types=run.error`
with a `limit` of at most 64, no `task_id` and no `after_seq`; anything else returns
422 without acknowledgement. It checks the run as the message read does, and each
row's thread, run, owner when present, increasing sequence, event type, `error`
category, string content and metadata, then returns sequence, type, category,
content and metadata. The facade's `get_run_model_failure` reads it only for an
error-status run of its own publication and rereads the run afterwards. Evidence
comes only when every row records the same class with `error_type`
`ModelCallFailed`, and a `rejected_request` names its model. It is issued as
`ModelFailure` facts with the class as `reason`; the model's name stays on the
evidence and is never saved with the facts.

Output negotiation adds no database migration or configuration setting.

## Output and inventory negotiation

Only the Gateway's own internal callers may select output capture; anyone else
gets 403. Creating requests may select `output_capture: {"version": 1}` for sealed text or
`{"version": 2}` for text plus terminal inventory document1. These exact existing
encodings remain the defaults. The explicit request
`{"version": 2, "inventory_document_version": 2}` selects document2; the selector
accepts only integer2, and cannot accompany capture1. An idempotent retry must
match the entire original capture request. Receipts and inventory evidence keep
their existing version1 and atomic pair persistence.

Document2 distinguishes a positively qualified managed output view from the
host's run-bound `no_admitted_output_view` routing fact. A missing personal file
view, empty input, failed scan or absent provider is not that fact. The actual
host qualifier must be available before preparation. A viewless completion also
needs its original run/path/I/O-owner lease freshly confirmed, independently of
the qualified terminal presentation profile. Unqualified routing remains
incomplete. Host-owned ordinary instance runs can capture their admitted Home
through this format; the correlated channel admission remains a separate gate.
Work attempts do not qualify. Existing callers retain their behavior.

The output endpoint uses the existing strict channel-read header plus
`X-DeerFlow-Require-Output-Inventory: 1` or `2`. Exactly one supported value is
required when requesting inventory. The matching response header is
`X-DeerFlow-Output-Inventory-Version`. Protocol2 can return original documents1
and2; it never upgrades their format. A matched document must equal the format
selected by the durable creating request. Protocol1 refuses a saved selector2,
including pending and unavailable outcomes, without acknowledgement. The
text-only read remains unchanged.

The inventory response can include `model_line` for a successful text
answer. Derive it from the same owner's run before the final authority
check. Only its kind and two display names travel with the projection.

Both protocols audit the durable text and inventory sources, reread the original
pair/status/admission, then refresh current authority before acknowledgement. A
supported404 acknowledges only after actual backend/codec qualification and
fresh scope checks. Missing acknowledgement, malformed evidence or a backend
failure remains uncertainty, never empty inventory.

`ChannelExecutionFacade(..., capture_output=True, capture_inventory=True,
inventory_document_version=2)` explicitly selects the new request and read
protocol using its original retained HTTP owner. The property is read-only;
omission preserves the old body/header. An older peer may refuse the one
original creating POST before preparation/model work. The client does not
discover support with a second request, retry, downgrade or replace its owner.

See [durable output evidence](RUN_OUTPUT_EVIDENCE.md) and
[terminal inventory](RUN_OUTPUT_INVENTORY.md) for provenance and lifecycle rules.

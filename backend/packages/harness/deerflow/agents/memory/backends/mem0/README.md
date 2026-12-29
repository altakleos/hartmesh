# mem0 memory backend

Uses mem0 (Platform hosted API, or any API-compatible self-hosted server) as
DeerFlow's memory store. Fully stateless in-process: dedup, fact extraction,
and storage are server-side, so it is safe for multi-worker Gateway
deployments.

## Configuration

```yaml
memory:
  enabled: true
  injection_enabled: true
  manager_class: mem0
  mode: middleware            # or "tool"
  backend_config:
    api_key_env: MEM0_API_KEY          # key read from env, never in config.yaml
    base_url: https://api.mem0.ai      # or your self-hosted mem0 server
    allow_insecure_http: false         # true only for trusted local HTTP dev
    top_k: 8
    score_threshold: 0.1
    max_injection_chars: 12000
    timeout_seconds: 10
    startup_policy: fail_fast          # fail_fast | tolerate
    failure_policy:
      read: fail_open                  # fail_open | fail_closed
      write: log_and_drop              # log_and_drop | raise
```

Set the key in the environment: `export MEM0_API_KEY=...`

`base_url` must use HTTPS because every request carries the API key. For a
trusted local-development server that only exposes HTTP, opt in explicitly
with `allow_insecure_http: true`; do not use that setting across an untrusted
network.

## Identity mapping

Each memory has one name, which is mem0's `user_id`; the backend leaves
`agent_id` alone. `run_id` carries the conversation.

A manager from `bind` (the contract's [memories by name](../README.md#7-memories-by-name-optional))
takes each name's text from `memory_text`: a person's main chat, each custom
agent and each persistent agent instance have their own. A bound manager reads
several memories with one `{"user_id": {"in": [...]}}` filter, shares the
backend's HTTP client, and passes its limits (`top_k`, `max_injection_chars`) to
all of them together. `may_write` is asked with the account's id before a write
to a person's memory, and not at all for an instance's.

A search of several memories is one request with the same `in` filter over all of
them, `top_k` cut at 1000, ranked by mem0's score and, where scores are equal, by
`user_id` and record id. Each result must carry the `user_id` of a memory that was
asked for: otherwise, and whenever the request fails, the search fails, with either
read policy. A record sent twice counts once. A result without a score ranks as 0. mem0 documents no limit on the
number of values of `in`. mem0 hides superseded and expired memories by default,
and the search does not ask for them.

An instance's conversation arrives with who wrote before each person's text, for
example `Person {"name": "Ana"}: ` or `Person (name not recorded): `, so these
names are sent to mem0 as part of the text.

A call without `bind` goes to the account's own `user_id`, whichever agent it
is about: **mem0 does not keep one person's agents apart there**. Clearing
everything works; a request to clear a single agent raises
`NotImplementedError`. The embedded client calls the backend this way. A bound main chat starts out under that same id, so both ways read the same
records.

`remove` deletes each name with one request, eight at a time, tries every one of
them, and reports those that are left. mem0 queues a deletion and extracts facts
after a write has returned, so a late write can still land under a name that was
removed. An id that is blank or `*`, which mem0 reads as every memory, is never
sent with a deletion.

Only a 2xx answer counts as success. A redirect is not followed and fails the
call, so `base_url` has to be the address the server answers at itself. With
the default `startup_policy: fail_fast`, a `base_url` that answers with a
redirect keeps the backend from being built. The Gateway still starts and logs
a warning (`... warm-up skipped (Mem0ResponseError)`).

While the backend cannot be built, for this or another reason such as a wrong
key, chat runs succeed without memory: nothing is read, nothing is handed over,
and the log names the error's class. A person's and a synth's memory pages
answer 503, clearing answers 500, and the memory tools say that the memory
could not be read. A failed build is tried again 30 seconds later at the
earliest, or at once when the memory settings change, so callers do not each
wait for the service's time limit. An operating system or database error at the
build is not kept: the next call tries again.

Two cases differ: a build that fails with an operating system or database error
still ends a person's run in an error, and under `failure_policy.read:
fail_closed` a service that does not answer within the prompt's time limit ends
the run too.

### What mem0 has to do

A self-hosted server needs the `in` operator on `user_id` and deletion by
`user_id`; the startup check tests neither. The search of several memories also
needs `user_id` on every result.

mem0's public documentation does not say the following, and the backend relies
on it. Check it against your service:

- in which order a listing comes. Run context takes the first `top_k` records
  as they are returned, taken to be the newest; with several names in one
  filter, one memory's records could fill all of them;
- what the assistant said is stored under `user_id` when no other id is sent;
- deleting by `user_id` also deletes records that have a `run_id`.

### Records from earlier versions

Earlier versions sent a custom agent's name as `agent_id` beside `user_id`. By
mem0's documentation, what the person said was then stored under `user_id` alone,
and is read as the main chat's, and what the assistant said under `agent_id`
alone. Nothing reads or deletes those last records any more. No person's id is on
them, only the conversation's id as `run_id`. Deleting by `agent_id` in mem0
removes them for every person who has an agent of that name.

## Limitations

- `mode: middleware` recall is query-less (the `get_context` contract carries
  no query): the first `top_k` memories of mem0's listing are injected. For
  query-aware semantic recall use `mode: tool`.
- `mode: tool` retains the passive per-turn write middleware for this backend,
  because mem0 extracts and deduplicates facts from conversations through
  `add()`. The agent still gains query-aware `memory_search`, while new
  conversations continue accumulating memory even though fact CRUD is not
  available.
- Fact CRUD, `import_memory`, and Settings-page memory editing are not
  implemented (gateway returns 501). DeerMem remains the default backend.
- No migration of existing DeerMem data.
- `log_and_drop` write policy is at-most-once: a failed write is dropped.
- `memory_add`/`memory_update`/`memory_delete` are backed by fact CRUD, which
  this backend does not implement; they return a clear unsupported-operation
  error. Conversation writes still happen through the retained middleware.

## Async execution and failure behavior

The mem0 HTTP client is synchronous for compatibility with the
`MemoryManager` contract. DeerFlow offloads it at every async boundary: the
async middleware uses the manager's `a*` methods, and Gateway memory routes run
sync management calls in worker threads. A slow mem0 request therefore does
not block unrelated ASGI handlers or SSE heartbeats.

`failure_policy.read: fail_open` logs a recall failure and continues without
new memory context. `fail_closed` propagates the backend error through prompt
construction and aborts the run instead of silently degrading.

This policy covers run recall only (context injection and `memory_search`).
With either value, a failed read of the full memory is an error: the memory
routes (read, export, reload, status) return 503 with no service details,
Settings > Memory shows its load error, the data download
leaves out the person's memory and each custom agent's and
names what it left out, and the `memory_get` and `memory_add` tools report the
failure to the model. A bucket
that the service returned empty is an empty memory. The embedded client's
`get_memory`, `export_memory` and `reload_memory` raise `MemoryReadError`.

Context-injection deduplication follows the same read policy when a remote
record has a list or object ID. The whole recall falls back to empty context
or raises `MemoryReadError`, including when the invalid ID appears on a later
page; no partial context is returned. Diagnostics identify the ID field without
echoing the invalid ID or memory content. Existing scalar and absent-ID
handling, first-occurrence ordering, and whole-entry character budgets remain
unchanged.

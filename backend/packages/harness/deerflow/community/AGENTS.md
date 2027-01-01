# Community providers (`deerflow/community/`)

Optional search, fetch, knowledge and sandbox providers. The rules here apply to
every provider. A provider directory has its own guide only when it has a trap of
its own.

Call `web_reads.web_read` with the built-in name for delivered web material,
including service diagnostics and published screenshot artifacts. The search
guard forwards these signals only for the accepted reply. For a client that
returns errors as strings, `LocalWebFailure` distinguishes local guidance
without inspecting the wording. Convert it to plain text at the tool boundary.
Keep arguments, URLs and result data out of the signal. Test with
`tests/test_tool_sources.py` and `tests/test_web_read_delivery.py`.

## Verify

```bash
cd backend
python -m pytest tests -q -k "<provider name>"
make test-blocking-io
```

## Rules for every search and fetch provider

- **Validate a successful response before you normalize it.** A container of the
  wrong type, or a non-empty list that holds no objects, is a failure
  (`unreadable`), not an empty search. A missing, null or empty result list is an
  empty search. Skip non-object entries and keep the valid ones in order.
- **Never return the raw payload as a fallback.** It bypasses result-URL
  screening.
- **Screen result URLs with `url_safety.safe_public_result_url`.** Providers
  share this one copy. It is a string check without DNS, so a later downloader
  still enforces the address policy at connection time. Normalize the Unicode dot
  separators of IDNA before the check, and return the original URL for an
  allowed result.
- **Pair cited DeepSeek sources with excerpts.** Validate provider offsets
  against the full answer and apply configured PII redaction before slicing
  so clipped identifiers and later tool-result rewrites preserve attribution.
- **Do not log a failure.** The search guard writes it (see below). A diagnostic
  about a skipped entry may name its position or the container's type. Queries,
  URLs, credentials and payload values stay out of logs.
- **Resolve API keys through `provider_credentials.resolve_api_key`.**
- **Build the HTTPX client off the event loop.** TLS setup is synchronous.
  Requests and cleanup stay on the loop.
- **Test the real tool through an offline HTTPX transport.** Patch the
  provider's own `httpx` reference and leave the shared `httpx.Client` and
  `httpx.AsyncClient` unchanged. A test that mocks the normalizer or the tool's
  final output proves nothing about the boundary.

## The search guard (`search_guard.py`)

For catalogue routing use `search_runtime.routed_search_tool`. Pass the original
keyless entry and resolve the current selection at invocation. Each attempt
uses its own task-local config and guard. Keep a single outer tool event.
An empty answer is final. Only the adapter that answered determines whether
to add a period warning. `search_signs` inspects errors before SDK conversion.
Only the matched sign may identify a key failure. A log classification alone
does not qualify. Skip observations while queued. Use `check_search` for a
fixed, single-result web search without a fallback.

The rule for how a search or fetch fails lives here, not in the provider.
`get_available_tools` (`tools/tools.py`, after `_ensure_sync_invocable_tool`) wraps
every configured tool named `web_search`, `image_search` or `web_fetch` in
`guard_search_tool`, whichever provider module it comes from, so a provider added
later is held to it without a change to it. The guard:

- **Ends every call.** The limit is 20 s for a search (the provider's own retries
  included) and 60 s for a fetch, or the entry's `timeout`. `config/tool_config.py`
  checks that field when the configuration loads: 1 to 120 seconds, a number, or
  the load stops with an error that names the entry and the rule but never its
  values. The call is cancelled at the limit.
- **Reads every failure the same.** `SearchUnavailable`, any other exception, the
  limit, or a reply in no shape a search returns (a JSON list of objects, or an
  object with a `results` list and no `error` key; a fetch: non-empty text or a
  `Command`) becomes one fixed sentence per tool. Nothing the company wrote, no
  status text and no exception text reaches the AI. A tool with
  `response_format="content_and_artifact"` is judged by its content and answers
  the sentence with no artifact.
- **Writes the one log line.** At ERROR from `deerflow.community.search_guard`:
  `<tool> (<label>) failed: <kind>`, then the status and the silent sources when
  there are any. The label is the module name, or the module's `SEARCH_LABEL` when
  it has one. Never the question, the company's text or a key.
- **Passes nothing found as it is.** That is the tool's own empty shape.

A provider that has not been converted (DuckDuckGo, Sofya, You.com, Webz,
InfoQuest, Jina search, SpecStream, DeepSeek) keeps its own error replies. The
guard shows the AI the sentence for a search reply with an `error` key, and a
fetch that answers non-empty `Error: ...` text still shows that text. Nothing
found must still be its empty shape, as DuckDuckGo's web and image search now are.

A search counts any wait for a place in its process against its limit, so it
ends within the limit however many are asked at once (SearXNG's four places
included). The default fetch keeps its limit from when a read has its place, as
before the guard: it calls `call_waiting()` before it waits and `call_admitted()`
once it has it, so the limit pauses for the wait and restarts whole, and a queued
read can take longer in all. That wait stays bounded because every holder of a
place is itself held to its limit, except for the page's reduction: after `call_answered()` it runs without one,
as it did before the guard, bounded by the page's size, since cancellation could
not stop its worker thread anyway. A provider whose own wait shares the entry's
`timeout` (the default fetch's site deadline, Jina's `X-Timeout`, InfoQuest's crawl
timeout) ends it before
the limit with `inner_wait()`, so its own answer comes back first, and a retry
sleep longer than `call_remaining()` gives up at once as a reached limit. Call the
hooks from the call's own task, never from a child task or a thread. A search
written as a `BaseTool` subclass with its own `_run`/`_arun` has no function to
wrap: it is left unguarded, with a warning at assembly; write new searches as
`@tool` functions.

Tests (`backend/tests/`): every search the bundle offers has a row in
`support/search_rows/`; `test_search_failures_read_the_same.py` calls each row
through the guard against `support/search_standin.py` and checks that what the AI
reads, the stored message, the run's events and the logs carry neither the
company's text nor the question. `test_search_guard_assembly.py` (with
`support/raising_search.py`) shows tool assembly alone holds a search the product
has never seen; `test_search_call_limits.py` pins the limits and `timeout`;
`test_searxng_pinned_sources.py` runs the built-in search's outcomes against the
pinned SearXNG image with stand-in sources from `support/searxng_pinned`.

A new search provider must:

1. **Be a coroutine with an async client.** Cancellation then ends the call and
   closes its connection. A blocking tool still gets the deadline, but its thread
   runs on until its own client stops.
2. **Raise `SearchUnavailable(kind, status)` for every failure of the company**,
   `from None`. `kind_for_status` maps an HTTP status. A transport error or no
   answer is `no_answer`, a reply that cannot be read or has the wrong shape is
   `unreadable`, and an entry problem (no key, an invalid filter, a refused
   backend address) is `misconfigured` with the field name as status. A search
   made of several sources passes `sources=[(name, reason)]`. Carry no company
   text, query or exception text.
3. **Return its own empty shape for nothing found.** `[]`, or
   `{"query": …, "total_results": 0, "results": []}`, never an `error` key. A fetch
   whose page fails returns `describe_refusal` from `web_fetch_outcome` with a fixed
   reason.
4. **Log no failure of its own.**
5. **Add a row to `backend/tests/support/search_rows/`.** A module there exports
   `ROW`. `tests/test_search_failures_read_the_same.py` calls every row through the
   guard against a local stand-in (`support/search_standin.py`) that refuses,
   reaches a limit, fails, answers what no search answers, stalls and drips. It
   checks what the AI reads, the stored message, the run's events and every log
   record for the company's text and the question.
   `tests/test_search_guard_assembly.py` shows that assembly alone holds a search
   the product has never seen.

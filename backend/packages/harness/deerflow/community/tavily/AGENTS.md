# Tavily (`deerflow/community/tavily/`)

Shared provider rules are in the [community guide](../AGENTS.md).

```bash
cd backend && python -m pytest tests -q -k "tavily"
```

- **When no key resolves, pass an empty string to the SDK.** The SDK then never
  reads the raw `TAVILY_API_KEY` variable on its own.
- **Each tool owns its client for one call.** Shield the task that builds the
  client in a worker thread. On cancellation, wait for construction to finish
  and close any returned client on the event loop before propagating cancellation.
  Once construction completes normally, the request's `finally` closes the client.
- **Domain filters are deployment settings from the `web_search` tool config.**
  The model-visible signature stays `query` and `time_range`. An explicit empty
  list means no restriction of that kind and is preserved. An absent key is
  omitted.
- **A non-empty include list sends `include_domains_mode="filter"`**, so that
  inclusion restricts the sources and does not only boost them.
- **A failure of Tavily raises `SearchUnavailable`.** The search guard turns it
  into the one fixed sentence and writes the one log line, so this provider logs
  no failure. Classify by the SDK exception class or the HTTP status, never by
  its text: the SDK folds 403, 432 and 433 into one `ForbiddenError` without a
  status, so `_watch_statuses` records the status of each reply from a response
  hook, and without that hook the class decides. A missing key is `misconfigured`
  with status `api_key`, a transport error or Tavily timeout is `no_answer`, and
  a reply that is not an object, a container that is not a list, or a non-empty
  list with no objects is `unreadable`. Raise `from None`.
- **Nothing found and page failures are not failures.** `web_search` returns `[]`.
  `web_fetch` returns `describe_refusal` in fixed words, both for a page Tavily
  reports it could not extract (`failed_results`) and for no readable text; never
  Tavily's `error` text.
- **Tests drive the real tools and the real SDK client through an offline
  transport.** A non-object top-level payload needs a stubbed client, because the
  SDK rejects that shape before the tool sees it. The shared failure rule runs
  against `tests/support/search_rows/tavily.py`.

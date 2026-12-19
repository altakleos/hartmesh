# Serper (`deerflow/community/serper/`)

Shared provider rules are in the [community guide](../AGENTS.md). The operator
contract for domain filters is in
[CONFIGURATION.md](../../../../../docs/CONFIGURATION.md#serper-source-filters).

```bash
cd backend && python -m pytest tests -q -k "serper"
```

Tests mock HTTP. The behavior of the live Serper API is not verified by them.

- **Domain filters select sources. They are not a fetch policy or a factuality
  check.** Google `site:` operators are best-effort, so the local filter on the
  result URL host always runs. A deny entry wins over an allow entry. Do not
  truncate the restrictions, refill filtered results or relax the scope, and
  report the count that remains, including zero.
- **A failure of Serper raises `SearchUnavailable`.** The search guard turns it
  into the one fixed sentence and writes the one log line, so this provider logs
  no failure. Status maps through `kind_for_status`, a transport error is
  `no_answer`, a body that is not a JSON object is `unreadable`. Raise `from None`.
  Nothing found is the tool's own `{"query", "total_results": 0, "results": []}`,
  never an `error` key.
- **Reject an invalid filter, endpoint, key or retry setting before any HTTP
  call**, as `misconfigured` with the field name as status:
  `include_domains/exclude_domains`, `base_url`, `api_key`, `max_retries` or
  `retry_budget_seconds`. The line carries neither the configured value nor the
  query.
- **Resolve the endpoint and read the tool config once per call.** Every retry
  reuses the same endpoint, key and payload, also when config or environment
  changes during backoff. This keeps the endpoint and its key paired through a
  hot reload.
- **Send the key only in `X-API-KEY`.** Endpoint diagnostics omit URL
  credentials, query and fragment. The result-URL guard does not restrict the
  operator's API host.
- **Retries are off by default and share one monotonic budget.** The budget
  schedules attempts. The client is `httpx.AsyncClient`, built off the loop, and
  the whole call, retries included, runs under the guard's limit, which cancels
  the request and closes its connection; the budget can only shorten that limit.
  Retry connect failures, 502, 503, 504 and a 429 that carries a hint. Hint
  parsing is local to this provider, so it does not couple to Jina. A budget stop
  ends the call with the last failure and logs nothing of its own.
- **The shared failure rule runs against `tests/support/search_rows/serper.py`.**

# GroundRoute (`deerflow/community/groundroute/`)

Shared provider rules are in the [community guide](../AGENTS.md).

- **Both tools are coroutines and use `httpx.AsyncClient`.** A sync client runs
  the whole tool on the default executor and holds one of its threads for the
  network round trip, so providers queried in parallel queue behind each other.
- **The config file read stays off the event loop.** The tool body runs on the
  loop, so a file read in it blocks the loop.
- **A thread assertion alone does not prove the async client.** A mock transport
  runs its handler on the calling thread, so a provider that fell back to a sync
  client would pass. The blocking-I/O test also records which client factory the
  provider used.
- **One config read per call resolves the key and `max_results`.** Do not add a
  second wrapper around that read. A wrapper without a production caller drifts
  from the real call path.
- **A failure of GroundRoute raises `SearchUnavailable`.** The search guard turns
  it into the one fixed sentence and writes the one log line, so this provider
  logs no failure. Status maps through `kind_for_status`, a transport error is
  `no_answer`, an unreadable or malformed reply is `unreadable`, and a missing key
  is `misconfigured` with status `api_key`.
- **Nothing found is the tool's own shape.** `web_search` returns `[]`.
  `web_fetch` returns the page's failure from `describe_refusal` in fixed words,
  also for an entry with no readable text; never GroundRoute's text. A result
  whose leaf fields are not strings still returns text.

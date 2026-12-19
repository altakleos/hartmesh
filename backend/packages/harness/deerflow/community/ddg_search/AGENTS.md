# DuckDuckGo search (`deerflow/community/ddg_search/`)

Shared provider rules are in the [community guide](../AGENTS.md).

- **A search that matched nothing differs from a search that never ran.**
  `_search_text` failures return a structured error; an empty upstream result,
  or a result set the domain filters empty, returns the successful empty
  envelope (`total_results: 0`, `results: []`), never an `error` key. The exact
  SDK "No results found." sentinel becomes an empty list inside `_search_text`;
  rate limits, timeouts, blocked HTML, other SDK errors and a missing `ddgs`
  package remain errors.
- **Keep the exception type and message in the error text.** It is DDG's own
  reply, and DDG's own log line carries it. DDG is not converted to
  `SearchUnavailable`: the search guard in front of the tool shows the AI its fixed
  unavailable sentence for any reply with an `error` key, so neither the model nor
  the tool-result classifier reads this text. Nothing found must therefore stay
  the empty envelope, which passes.
- **Client construction stays inside the same `try`**, so a proxy or setup
  failure returns the same structured error.
- **SDK and client error tests replace `sys.modules["ddgs"]` with a fake SDK**
  whose constructor or `text()` raises.
- **Filter and post-processing tests may replace `_search_text` and
  `get_app_config`**, but must still invoke the real `web_search_tool` and its
  real normalization/output path. Never patch the normalizer or final output.

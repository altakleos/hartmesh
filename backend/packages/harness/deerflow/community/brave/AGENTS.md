# Brave Search

Both tools are coroutines. Every failure of the company raises
`SearchUnavailable`; the search guard (`community/search_guard.py`) turns it into
the one fixed sentence and writes the one log line, so this provider logs no
failure. Status maps through `kind_for_status`, a transport error is `no_answer`,
an unparsable reply is `unreadable`, and a missing key is `misconfigured` with
status `api_key`. Raise `from None`.

The question travels in the URL of Brave's GET request. Never log that URL,
`response.text` or exception text. httpx's own INFO request line names the URL;
`install_url_log_redaction` covers it and `tests/test_brave_response_shapes.py`
pins that.

Web search validates the HTTP-success payload before normalizing results:
`web` must be an object and `results` a list when present and non-null.
Wrong container types, including falsy values, are `unreadable`. Skip non-object
entries while preserving valid objects in order; an entirely malformed non-empty
list is `unreadable`, not an empty search. Missing/null containers, an empty
results list and images with no safe URL are nothing found: the tool's own shape
`{"query", "total_results": 0, "results": []}`, never an `error` key.
Preserve existing field defaults, query/count parameters, and image-search behavior.

`tests/test_brave_response_shapes.py` exercises the real tool and `_brave_get`
through an offline HTTPX transport with synthetic JSON bodies. Do not mock the
normalizer or substitute its final output. Patch the provider's `httpx` reference
with a local `AsyncClient` factory, `HTTPStatusError` and `RequestError`; never
replace the shared `httpx.AsyncClient`. Cover both the unchanged global client
and HTTP error handling. `tests/blocking_io/test_brave_search_async.py` pins the
config read and TLS setup off the loop; the shared failure rule runs against
`tests/support/search_rows/brave.py`.

Image result URLs use `community.url_safety.safe_public_result_url` (imported
as `_safe_public_url`); do not add a provider-local copy. It checks strings
without DNS and shares the non-public address predicate with fetch validation.
Tests: `tests/test_image_result_url_safety.py` plus the existing provider suite.

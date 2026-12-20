from support.search_rows import PAGE, Row


def _point(monkeypatch, base: str) -> None:
    monkeypatch.setenv("EXA_BASE_URL", base)


def _results(tool: str):
    if tool == "web_fetch":
        return {
            "requestId": "standin-request",
            "results": [{"id": PAGE, "url": PAGE, "title": "Standin page", "text": "The page text."}],
            "statuses": [{"id": PAGE, "status": "success", "source": "cached"}],
        }
    return {
        "requestId": "standin-request",
        "results": [{"id": "https://example.org/a", "url": "https://example.org/a", "title": "Standin", "highlights": ["A result."]}],
    }


def _empty(tool: str):
    if tool == "web_fetch":
        # Exa answers 200 and says, page by page, that it could not read one.
        return {"requestId": "standin-request", "results": [], "statuses": [{"id": PAGE, "status": "error", "source": "cached"}]}
    return {"requestId": "standin-request", "results": []}


ROW = Row(
    provider="exa",
    tools={"web_search": "deerflow.community.exa.tools:web_search_tool", "web_fetch": "deerflow.community.exa.tools:web_fetch_tool"},
    point=_point,
    results=_results,
    empty=_empty,
    # The stand-in is at a private address, which a delegated fetch refuses unless told its network is isolated.
    extra={"api_key": "standin-exa-key", "network_isolation_confirmed": True},
    limit_status=402,
)

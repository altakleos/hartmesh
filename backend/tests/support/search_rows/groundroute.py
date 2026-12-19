import importlib

from support.search_rows import PAGE, Row


def _point(monkeypatch, base: str) -> None:
    tools = importlib.import_module("deerflow.community.groundroute.tools")
    monkeypatch.setattr(tools, "_GROUNDROUTE_ENDPOINT", f"{base}/v1/search")


def _results(tool: str):
    if tool == "web_fetch":
        return {"results": [{"url": PAGE, "title": "Standin page", "content": "The page text.", "snippet": "A snippet."}]}
    return {"results": [{"url": "https://example.org/a", "title": "Standin", "snippet": "A result.", "source_engine": "serper"}]}


def _empty(tool: str):
    return {"results": []}


ROW = Row(
    provider="groundroute",
    tools={"web_search": "deerflow.community.groundroute.tools:web_search_tool", "web_fetch": "deerflow.community.groundroute.tools:web_fetch_tool"},
    point=_point,
    results=_results,
    empty=_empty,
    extra={"api_key": "standin-groundroute-key"},
)

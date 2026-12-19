import importlib

from support.search_rows import Row


def _point(monkeypatch, base: str) -> None:
    # Serply has no endpoint field: every request is built from this constant.
    tools = importlib.import_module("deerflow.community.serply.tools")
    monkeypatch.setattr(tools, "_SERPLY_BASE_URL", base)


def _results(tool: str):
    return {"results": [{"title": "Standin", "link": "https://example.org/a", "description": "A result.", "position": 1}]}


def _empty(tool: str):
    return {"results": []}


ROW = Row(
    provider="serply",
    tools={"web_search": "deerflow.community.serply.tools:web_search_tool"},
    point=_point,
    results=_results,
    empty=_empty,
    extra={"api_key": "standin-serply-key"},
)

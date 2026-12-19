import importlib
import json

from support.search_rows import Row


def _point(monkeypatch, base: str) -> None:
    # Tencent Cloud WSA has no endpoint field: every request goes to this constant.
    tools = importlib.import_module("deerflow.community.tencent_wsa.tools")
    monkeypatch.setattr(tools, "_SEARCH_ENDPOINT", f"{base}/SearchPro")


def _results(tool: str):
    # ``Pages`` is a list of JSON strings, as the company documents it.
    page = json.dumps({"title": "Standin", "url": "https://example.org/a", "passage": "A result.", "date": "2026-01-01", "site": "example.org", "score": 0.5})
    return {"Response": {"RequestId": "standin-request-id", "Pages": [page]}}


def _empty(tool: str):
    return {"Response": {"RequestId": "standin-request-id", "Pages": []}}


ROW = Row(
    provider="tencent_wsa",
    tools={"web_search": "deerflow.community.tencent_wsa.tools:web_search_tool"},
    point=_point,
    results=_results,
    empty=_empty,
    extra={"api_key": "standin-tencent-wsa-key"},
)

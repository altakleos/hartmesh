import importlib

from support.search_rows import Row


def _point(monkeypatch, base: str) -> None:
    tools = importlib.import_module("deerflow.community.brave.tools")
    monkeypatch.setattr(tools, "_BRAVE_WEB_ENDPOINT", f"{base}/res/v1/web/search")
    monkeypatch.setattr(tools, "_BRAVE_IMAGES_ENDPOINT", f"{base}/res/v1/images/search")


def _results(tool: str):
    if tool == "image_search":
        return {
            "results": [
                {
                    "title": "Standin",
                    "url": "https://example.org/a",
                    "source": "example.org",
                    "thumbnail": {"src": "https://example.org/a-small.png", "width": 200, "height": 100},
                    "properties": {"url": "https://example.org/a.png", "width": 800, "height": 400},
                }
            ]
        }
    return {"web": {"results": [{"title": "Standin", "url": "https://example.org/a", "description": "A result."}]}}


def _empty(tool: str):
    return {"results": []} if tool == "image_search" else {"web": {"results": []}}


ROW = Row(
    provider="brave",
    tools={"web_search": "deerflow.community.brave.tools:web_search_tool", "image_search": "deerflow.community.brave.tools:image_search_tool"},
    point=_point,
    results=_results,
    empty=_empty,
    extra={"api_key": "standin-brave-key"},
)

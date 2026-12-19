from support.search_rows import Row


def _point(monkeypatch, base: str) -> None:
    monkeypatch.setenv("SERPER_BASE_URL", base)


def _results(tool: str):
    if tool == "image_search":
        return {"images": [{"title": "Standin", "imageUrl": "https://example.org/a.png", "thumbnailUrl": "https://example.org/a-small.png", "link": "https://example.org/a"}]}
    return {"organic": [{"title": "Standin", "link": "https://example.org/a", "snippet": "A result."}]}


def _empty(tool: str):
    return {"images": []} if tool == "image_search" else {"organic": []}


ROW = Row(
    provider="serper",
    tools={"web_search": "deerflow.community.serper.tools:web_search_tool", "image_search": "deerflow.community.serper.tools:image_search_tool"},
    point=_point,
    results=_results,
    empty=_empty,
    extra={"api_key": "standin-serper-key"},
)

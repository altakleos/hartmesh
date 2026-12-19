from support.search_rows import Row


def _point(monkeypatch, base: str) -> None:
    pass  # the instance's address is the entry's base_url (address_field)


def _results(tool: str):
    row = {"url": "https://example.org/a", "title": "Standin", "content": "A result.", "img_src": "https://example.org/a.png"}
    return {"results": [row], "unresponsive_engines": []}


def _empty(tool: str):
    return {"results": [], "unresponsive_engines": []}


ROW = Row(
    provider="searxng",
    tools={"web_search": "deerflow.community.searxng.tools:web_search_tool", "image_search": "deerflow.community.searxng.tools:image_search_tool"},
    point=_point,
    results=_results,
    empty=_empty,
    address_field="base_url",
    places=4,
)

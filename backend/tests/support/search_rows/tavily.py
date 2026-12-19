from functools import partial

from support.search_rows import PAGE, Row


def _point(monkeypatch, base: str) -> None:
    # The SDK takes its endpoint as a constructor argument, which the tools do not set.
    from deerflow.community.tavily import tools

    monkeypatch.setattr(tools, "AsyncTavilyClient", partial(tools.AsyncTavilyClient, api_base_url=base))


def _results(tool: str):
    if tool == "web_fetch":
        return {"results": [{"url": PAGE, "raw_content": "A page body."}], "failed_results": [], "response_time": 0.1}
    return {"query": "standin", "results": [{"title": "Standin", "url": "https://example.org/a", "content": "A result.", "score": 0.9}], "response_time": 0.1}


def _empty(tool: str):
    if tool == "web_fetch":
        return {"results": [], "failed_results": [], "response_time": 0.1}
    return {"query": "standin", "results": [], "response_time": 0.1}


ROW = Row(
    provider="tavily",
    tools={"web_search": "deerflow.community.tavily.tools:web_search_tool", "web_fetch": "deerflow.community.tavily.tools:web_fetch_tool"},
    point=_point,
    results=_results,
    empty=_empty,
    extra={"api_key": "standin-tavily-key"},
    # The SDK reads 432 as its ForbiddenError; the tool tells it from a refusal by the status.
    limit_status=432,
)

import ipaddress

from support.search_rows import PAGE, Row


def _point(monkeypatch, base: str) -> None:
    from deerflow.community.firecrawl import tools

    # The tools send everything to the entry's ``base_url``; the harness builds
    # its entries before it knows the stand-in's port, so the read adds it.
    # ``fetch`` then runs the real screen of a delegated backend, which a stand-in
    # on a loopback address passes only with ``network_isolation_confirmed``.
    read = tools._get_tool_config_extra
    monkeypatch.setattr(tools, "_get_tool_config_extra", lambda name: {**read(name), "base_url": base})
    # The page's own address is screened by name before the stand-in is asked: keep that offline.
    monkeypatch.setattr("deerflow.community.url_safety.resolve_host_addresses", lambda host: [ipaddress.ip_address("93.184.216.34")])


def _results(tool: str):
    if tool == "web_fetch":
        return {"success": True, "data": {"markdown": "A page body.", "metadata": {"title": "Standin", "sourceURL": PAGE, "statusCode": 200}}}
    return {"success": True, "data": {"web": [{"url": "https://example.org/a", "title": "Standin", "description": "A result."}]}}


def _empty(tool: str):
    if tool == "web_fetch":
        return {"success": True, "data": {"markdown": "", "metadata": {"sourceURL": PAGE, "statusCode": 200}}}
    return {"success": True, "data": {"web": []}}


ROW = Row(
    provider="firecrawl",
    tools={"web_search": "deerflow.community.firecrawl.tools:web_search_tool", "web_fetch": "deerflow.community.firecrawl.tools:web_fetch_tool"},
    point=_point,
    results=_results,
    empty=_empty,
    extra={"api_key": "standin-firecrawl-key", "network_isolation_confirmed": True},
)

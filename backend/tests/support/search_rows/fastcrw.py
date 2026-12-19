import ipaddress

from support.search_rows import Row


def _point(monkeypatch, base: str) -> None:
    monkeypatch.setenv("CRW_API_URL", base)
    # The page's own address is screened by a name lookup; it must not leave this machine.
    monkeypatch.setattr("deerflow.community.url_safety.resolve_host_addresses", lambda hostname: [ipaddress.ip_address("93.184.216.34")])


def _results(tool: str):
    if tool == "web_fetch":
        return {"success": True, "data": {"markdown": "The page text.", "metadata": {"title": "Standin page", "sourceURL": "https://example.org/standin-page"}}}
    return {"success": True, "data": {"web": [{"url": "https://example.org/a", "title": "Standin", "description": "A result."}]}}


def _empty(tool: str):
    if tool == "web_fetch":
        # fastCRW answers 200 and the page gave it no text.
        return {"success": True, "data": {"markdown": "", "metadata": {"title": "Standin page"}}}
    return {"success": True, "data": {"web": []}}


ROW = Row(
    provider="fastcrw",
    tools={"web_search": "deerflow.community.fastcrw.tools:web_search_tool", "web_fetch": "deerflow.community.fastcrw.tools:web_fetch_tool"},
    point=_point,
    results=_results,
    empty=_empty,
    # The stand-in is at a private address, which a delegated fetch refuses unless told its network is isolated.
    extra={"api_key": "standin-fastcrw-key", "network_isolation_confirmed": True},
)

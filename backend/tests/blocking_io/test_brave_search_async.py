"""Brave tools run on the event loop: the config read and the TLS setup must not.

Both tools are coroutines, so the search guard can cancel them at its deadline
and the cancelled request closes its connection. Their body therefore runs on
the loop, where the config file read and the client's certificate loading would
block it. The strict gate fails if either lands on the loop; the recorded threads
prove they ran at all. Only the network response is replaced, at
``httpx.AsyncClient.send``.
"""

import json
import ssl
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from deerflow.community.brave import tools as brave_tools

pytestmark = pytest.mark.asyncio

_QUESTION = "synthetic brave question"


@pytest.mark.parametrize("tool_name", ["web_search", "image_search"])
async def test_brave_config_read_and_tls_setup_run_off_the_loop(tool_name, monkeypatch):
    loop_thread = threading.get_ident()
    config_threads: list[int] = []
    context_threads: list[int] = []
    requests: list[httpx.Request] = []
    original_context = ssl.create_default_context

    def load_config():
        # A real file read in the lookup, so the strict gate fails if it lands on the loop.
        Path(__file__).read_text(encoding="utf-8")
        config_threads.append(threading.get_ident())
        return SimpleNamespace(get_tool_config=lambda _: SimpleNamespace(model_extra={"api_key": "synthetic-key"}))

    def create_context(*args, **kwargs):
        context_threads.append(threading.get_ident())
        return original_context(*args, **kwargs)

    async def send(self, request, **kwargs):
        assert threading.get_ident() == loop_thread, "the request must be awaited on the loop"
        requests.append(request)
        return httpx.Response(200, request=request, json={"results": []} if tool_name == "image_search" else {"web": {"results": []}})

    monkeypatch.setattr(brave_tools, "get_app_config", load_config)
    monkeypatch.setattr(ssl, "create_default_context", create_context)
    monkeypatch.setattr(httpx.AsyncClient, "send", send)

    result = await getattr(brave_tools, f"{tool_name}_tool").ainvoke({"query": _QUESTION})

    assert json.loads(result) == {"query": _QUESTION, "total_results": 0, "results": []}
    assert len(config_threads) == 1 and config_threads[0] != loop_thread
    assert context_threads and all(thread != loop_thread for thread in context_threads)
    assert len(requests) == 1 and requests[0].url.host == "api.search.brave.com"

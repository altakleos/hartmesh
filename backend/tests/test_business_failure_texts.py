"""What a caller reads when a bundled business tool fails, through a real server process."""

import sys

import pytest

from deerflow.capabilities.business import build_server, connection_config
from deerflow.mcp.local_session import open_local_session

CREDENTIALS = {
    "dingtalk": {"access_token": "fixture-token", "sign_secret": "fixture-secret"},
    "wecom": {"webhook_key": "fixture-key"},
    "hubspot": {"access_token": "fixture-token"},
}
# The provider fails in the way that the sent text or address names.
SERVER = """import sys
import httpx
from deerflow.capabilities.business import build_server
original = httpx.AsyncClient
ANSWERS = {
    "refused": lambda: httpx.Response(403, text="fixture-token"),
    "too-long": lambda: httpx.Response(200, content=b" " * 2_000_001),
    "no-json": lambda: httpx.Response(200, text="<html>"),
    "a-list": lambda: httpx.Response(200, json=[]),
    "rejected": lambda: httpx.Response(200, json={"errcode": 310000, "errmsg": "fixture-token"}),
    "no-code": lambda: httpx.Response(200, json={}),
}
def handle(request):
    asked = request.content.decode() + str(request.url)
    for name, answer in ANSWERS.items():
        if name in asked:
            return answer()
    raise httpx.ConnectError("https://example.invalid/?access_token=fixture-token")
httpx.AsyncClient = lambda: original(transport=httpx.MockTransport(handle))
build_server(sys.argv[1]).run()
"""
UNKNOWN = "{0}: network request failed; delivery may be unknown, check before retrying"
SHARED = {
    "unreachable": UNKNOWN,
    "refused": "{0}: HTTP 403; check credentials, permissions and provider limits",
    "too-long": "Provider response exceeds the size limit",
    "no-json": "Provider returned an invalid JSON response",
    "a-list": "Provider returned an invalid response",
}


def _robot(limit):
    return [
        *(({"content": word}, text) for word, text in SHARED.items()),
        ({"content": "rejected"}, "{0}: provider rejected the message (code 310000); check robot settings and limits"),
        ({"content": "no-code"}, "{0}: provider rejected the message (code unknown); check robot settings and limits"),
        ({"content": " "}, "Message must contain 1–2048 UTF-8 bytes"),
        ({"content": "x" * 4097, "message_type": "markdown"}, f"Message must contain 1–{limit} UTF-8 bytes"),
        ({"content": "unreachable", "title": " "}, "Title must contain 1–100 characters"),
    ]


CASES = {
    "dingtalk": [("send_message", *case) for case in _robot(2048)],
    "wecom": [("send_message", *case) for case in _robot(4096)],
    "hubspot": [
        *(("get_companies", {"after": word}, text) for word, text in SHARED.items()),
        ("get_companies", {"after": "x" * 513}, "Invalid page size or cursor"),
        ("get_companies", {"after": "no-code"}, "HubSpot returned an invalid company list"),
        ("create_contact", {"email": "unreachable@example.test"}, UNKNOWN),
        ("create_contact", {"email": "nobody"}, "Supply a valid contact email"),
        ("create_contact", {"email": "a@example.test", "firstname": "x" * 1001}, "Contact fields must not exceed 1000 characters"),
        ("create_contact", {"email": "no-code@example.test"}, "HubSpot did not return a created contact ID"),
    ],
}


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", CREDENTIALS)
async def test_every_failure_reaches_the_caller_with_its_text(tmp_path, provider):
    script = tmp_path / "business_server.py"
    script.write_text(SERVER, encoding="utf-8")
    env = connection_config(provider, CREDENTIALS[provider])["env"]
    # Without -I the server runs the code under test, not what is installed.
    env["PYTHONPATH"] = ":".join(sys.path)

    async with open_local_session({"command": sys.executable, "args": [str(script), provider], "env": env}) as session:
        await session.initialize()
        for tool, arguments, expected in CASES[provider]:
            answer = await session.call_tool(tool, arguments)
            assert answer.is_error
            assert [block.text for block in answer.content] == [f"Error executing tool {tool}: {expected.format(provider)}"]
            assert "fixture-" not in answer.model_dump_json()


@pytest.mark.asyncio
async def test_a_missing_credential_reaches_the_caller_with_its_text(monkeypatch):
    monkeypatch.delenv("DEERFLOW_WECOM_WEBHOOK_KEY", raising=False)
    with pytest.raises(Exception, match="Error executing tool send_message: Invalid credential: webhook_key") as failure:
        await build_server("wecom").call_tool("send_message", {"content": "Report ready"})
    # The next version of the library shows the text of this kind of error alone.
    assert type(failure.value.__cause__).__name__ == "ToolError"

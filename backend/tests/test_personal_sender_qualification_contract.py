"""The signed rehearsal attributes calls to the fixture account that actually authorized them."""

import base64
import hashlib
import importlib.util
import runpy
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "docker/acceptance/connections"


def module(name):
    spec = importlib.util.spec_from_file_location(name, FIXTURE / (name + ".py"))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def test_scripted_reply_requires_a_real_call_result_and_withheld_tool_when_absent():
    reply = runpy.run_path(str(ROOT / "docker/acceptance/provider.py"))["reply"]
    name = "my_sample-mail_read_message"
    nonce = uuid4().hex

    def ask(phase, tools, tail=()):
        return reply({"tools": [{"function": {"name": n}} for n in tools], "messages": [{"role": "user", "content": f"acceptance:personal-sender:{phase}:{nonce}"}, *tail]})

    [call] = ask("read", [name])["tool_calls"]
    assert call["function"]["name"] == name and call["id"] == "call_personal_" + nonce
    emitted = {"role": "assistant", "tool_calls": [call]}
    received = {"role": "tool", "tool_call_id": call["id"], "content": [{"type": "text", "text": "Personal notice for beta."}]}
    assert ask("read", [name], [emitted, received]) == {"content": "Personal notice for beta."}
    assert ask("withdrawn", ["read_file"]) == {"content": "Personal Sample Mail is unavailable."}
    for phase, offered, tail in [("read", [], []), ("withdrawn", [name], []), ("read", [name], [emitted, {**received, "tool_call_id": "other"}]), ("read", [name], [emitted, {**received, "content": "not a provider result"}])]:
        with pytest.raises(ValueError):
            ask(phase, offered, tail)


def test_signed_dispatch_requires_both_named_images_and_checks_the_receipt():
    workflow = (ROOT / ".github/workflows/compose-instances.yml").read_text()
    gate = next(chunk for chunk in workflow.split("      - name: ") if chunk.startswith("Qualify personal connection senders"))
    assert "github.event_name == 'workflow_dispatch'" in gate and "inputs.connections == 'bundle-default'" in gate
    assert "inputs.backend_image != ''" in gate and "inputs.frontend_image != ''" in gate
    assert "personal-senders.json" in gate and "test_compose_personal_senders.py" in gate
    assert "GITHUB_SHA" in gate and "BACKEND_REF" in gate and "HARTMESH_BROWSER_FRONTEND" in gate


def test_mounted_sender_accounts_use_the_real_registration_schema(monkeypatch):
    from app.gateway.routers.auth import RegisterRequest

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("HARTMESH_VERIFY_PERSONAL_SENDERS", "signed")
    monkeypatch.setenv("HARTMESH_REQUIRE_BUNDLE_INSTANCES", "1")
    monkeypatch.syspath_prepend(str(ROOT / "backend/tests"))
    member = runpy.run_path(str(ROOT / "backend/tests/test_compose_personal_senders.py"))["member"]
    emails = []

    class PersonFixture:
        def __init__(self, bundle):
            self.client = SimpleNamespace(close=lambda: None)

        def request(self, method, path, **kwargs):
            if path == "/api/v1/auth/register":
                assert method == "POST" and kwargs["expected"] == 201
                emails.append(str(RegisterRequest.model_validate(kwargs["json"]).email))
                return None
            assert (method, path) == ("GET", "/api/v1/auth/me")
            return SimpleNamespace(json=lambda: {"system_role": "user"})

    monkeypatch.setitem(member.__globals__, "Person", PersonFixture)
    with ExitStack() as stack:
        for label in ("alpha", "beta"):
            assert member(None, stack, label).user["system_role"] == "user"
    assert len(emails) == 2 and len(set(emails)) == 2


@pytest.mark.asyncio
async def test_fixture_attributes_by_exchanged_bearer_and_keeps_all_provider_traffic_on_loopback(monkeypatch):
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    from deerflow.mcp import personal_network

    monkeypatch.syspath_prepend(str(FIXTURE))
    gateway = module("personal_sender_gateway")
    source = module("personal_sender_provider")
    original = httpx.AsyncHTTPTransport
    resolver = personal_network.resolve_host_addresses
    with source.Mail() as mail:
        candidate = gateway.catalogue(mail, verification=True).entry("sample-mail")
        assert candidate and candidate.verified is None and gateway.catalogue(mail).entry("sample-mail") is None
        client, mcp_client = gateway.offline_clients(mail)
        assert httpx.AsyncHTTPTransport is original and personal_network.resolve_host_addresses is resolver
        async with client() as http:
            with pytest.raises((httpx.HTTPError, ValueError)):
                await http.get("https://outside.example.test/")
            for label in source.PEOPLE:
                verifier = uuid4().hex * 2
                redirect = "https://workspace.example/api/connections/callback"
                query = urlencode(
                    {
                        "client_id": mail.client_id,
                        "redirect_uri": redirect,
                        "state": uuid4().hex,
                        "response_type": "code",
                        "code_challenge_method": "S256",
                        "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode(),
                        "resource": candidate.resource,
                    }
                )
                callback = source.control(mail.port, label, candidate.authorization_endpoint + "?" + query)
                code = parse_qs(urlsplit(callback).query)["code"][0]
                credentials = await http.post(
                    candidate.token_endpoint,
                    data={"grant_type": "authorization_code", "client_id": mail.client_id, "client_secret": mail.client_secret, "code_verifier": verifier, "code": code, "redirect_uri": redirect, "resource": candidate.resource},
                )
                assert credentials.status_code == 200
                before = source.control(mail.port)
                async with mcp_client({"Authorization": "Bearer " + credentials.json()["access_token"]}) as own, streamable_http_client(candidate.mcp_url, http_client=own) as (reader, writer):
                    async with ClientSession(reader, writer) as mcp:
                        await mcp.initialize()
                        result = await mcp.call_tool("read_message", {})
                        assert not result.is_error and result.content[0].text == f"Personal notice for {label}."
                after = source.control(mail.port)
                assert after[label]["calls"] == before[label]["calls"] + 1
                assert all(after[person] == values for person, values in before.items() if person != label)

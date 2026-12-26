"""Exercise the offline service profiles through the production public-only client."""

import base64
import hashlib
import ipaddress
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from support.service_endpoint_stub import Reply, ServiceAuthority, ServiceEndpointStub, route_service_stubs
from support.service_examples import example_catalogue, example_entry

from deerflow.mcp.personal_network import personal_httpx_client_factory
from deerflow.mcp.remote_http import personal_client

RETURN = "https://workspace.example/api/connections/callback"
VERIFIER = "offline-proof-key-" * 4


async def begin(client, service, client_id):
    challenge = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
    response = await client.get(
        service.endpoint("authorize"),
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": RETURN,
            "state": "state",
            "code_challenge_method": "S256",
            "code_challenge": challenge,
        },
    )
    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    assert location.scheme + "://" + location.netloc + location.path == RETURN
    return {k: v[0] for k, v in parse_qs(location.query).items()}


def grant(client_id, code):
    return {"client_id": client_id, "redirect_uri": RETURN, "grant_type": "authorization_code", "code_verifier": VERIFIER, "code": code}


async def discover(client, service, headers):
    return await client.post(service.endpoint("mcp"), json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=headers)


@pytest.mark.asyncio
@pytest.mark.parametrize("profile", [entry.id for entry in example_catalogue().valid_entries()])
async def test_each_service_profile_requires_its_own_credentials_to_list_and_call_a_tool(monkeypatch, profile):
    """Use a provided client, dynamically registered client or location-bound key, as applicable."""
    with ServiceEndpointStub(profile) as service:
        route_service_stubs(monkeypatch, service)
        async with personal_httpx_client_factory() as client:
            assert (await discover(client, service, {})).status_code == 401
            if service.typed_key:
                headers = {"Authorization": "Bearer " + service.key}
                for field in service.key_fields:
                    if not field.secret:
                        assert (await discover(client, service, headers)).status_code == 403
                        headers[field.header] = field.prefix + service.location
            else:
                auth = {}
                if not service.registered:
                    client_id = service.client_id
                    auth["client_secret"] = service.client_secret
                else:
                    registration = await client.post(
                        service.endpoint("register"),
                        json={
                            "client_name": "test",
                            "redirect_uris": [RETURN],
                            "grant_types": ["authorization_code", "refresh_token"],
                            "response_types": ["code"],
                            "token_endpoint_auth_method": "none",
                        },
                    )
                    assert registration.status_code == 201
                    client_id = registration.json()["client_id"]
                returned = await begin(client, service, client_id)
                assert returned["state"] == "state"
                exchanged = await client.post(service.endpoint("token"), data=grant(client_id, returned["code"]) | auth)
                assert exchanged.status_code == 200
                headers = {"Authorization": "Bearer " + exchanged.json()["access_token"]}
            tools = (await discover(client, service, headers)).json()["result"]["tools"]
            tool = tools[0]["name"]
            result = await client.post(service.endpoint("mcp"), headers=headers, json={"id": 3, "jsonrpc": "2.0", "method": "tools/call", "params": {"name": tool, "arguments": {}}})
            assert result.json()["result"]["isError"] is False


@pytest.mark.asyncio
async def test_code_is_bound_to_client_redirect_and_proof_and_renewal_rotates_before_revocation(monkeypatch):
    """A second redemption, the older renewal token, and a cancelled grant are all refused."""
    definition = example_entry("sample-mail").model_copy(update={"revocation_endpoint": "https://id.example.com/revoke"})
    with ServiceEndpointStub(definition.id, entry=definition) as service:
        route_service_stubs(monkeypatch, service)
        async with personal_httpx_client_factory() as client:
            token = service.endpoint("token")
            auth = {"client_id": service.client_id, "client_secret": service.client_secret}
            for changed, expected in [
                ({"code_verifier": "wrong"}, "invalid_grant"),
                ({"redirect_uri": RETURN + "/other"}, "invalid_grant"),
                ({"client_id": "unknown"}, "invalid_client"),
                ({"client_secret": "wrong"}, "invalid_client"),
            ]:
                code = (await begin(client, service, service.client_id))["code"]
                response = await client.post(token, data=grant(service.client_id, code) | auth | changed)
                assert response.json()["error"] == expected
            code = (await begin(client, service, service.client_id))["code"]
            form = grant(service.client_id, code) | auth
            initial = (await client.post(token, data=form)).json()
            assert (await client.post(token, data=form)).json()["error"] == "invalid_grant"
            renew = {"grant_type": "refresh_token", "refresh_token": initial["refresh_token"]} | auth
            rotated = (await client.post(token, data=renew)).json()
            assert rotated["refresh_token"] != initial["refresh_token"]
            assert (await client.post(token, data=renew)).json()["error"] == "invalid_grant"
            assert (await client.post(service.endpoint("revoke"), data={"token": rotated["refresh_token"], "token_type_hint": "refresh_token"} | auth)).status_code == 200
            assert (await discover(client, service, {"Authorization": "Bearer " + rotated["access_token"]})).status_code == 401


@pytest.mark.asyncio
async def test_sample_suite_approval_error_is_distinct_from_permission_and_expired_access(monkeypatch):
    """The provider can refuse one action while still accepting the same credential for discovery."""
    with ServiceEndpointStub("sample-mail") as service:
        route_service_stubs(monkeypatch, service)
        async with personal_httpx_client_factory() as client:
            code = (await begin(client, service, service.client_id))["code"]
            tokens = (await client.post(service.endpoint("token"), data=grant(service.client_id, code) | {"client_secret": service.client_secret})).json()
            headers = {"Authorization": "Bearer " + tokens["access_token"]}
            params = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "send_message", "arguments": {}}}
            service.approval_tool = "send_message"
            error = (await client.post(service.endpoint("mcp"), headers=headers, json=params)).json()["error"]
            assert (error["code"], error["data"]["requiredCapabilities"]) == (-32021, {"elicitation": {"form": {}}})
            service.approval_tool = None
            service.forbidden_tool = "send_message"
            assert (await client.post(service.endpoint("mcp"), headers=headers, json=params)).status_code == 403
            assert (await discover(client, service, headers)).status_code == 200
            service.expire_access(tokens["access_token"])
            assert (await discover(client, service, headers)).status_code == 401


@pytest.mark.asyncio
async def test_provider_can_omit_optional_fields_or_return_its_own_sign_in_error(monkeypatch):
    """Sign-in refusal, issuer and optional token fields are independently controllable."""
    with ServiceEndpointStub("sample-mail") as service:
        route_service_stubs(monkeypatch, service)
        async with personal_httpx_client_factory() as client:
            service.returned_issuer = None
            service.authorization_error = "access_denied"
            returned = await begin(client, service, service.client_id)
            assert returned == {"state": "state", "error": "access_denied", "error_description": "Synthetic sign-in refusal"}
            service.authorization_error = "server_error"
            service.returned_issuer = "https://elsewhere.test"
            returned = await begin(client, service, service.client_id)
            assert (returned["error"], returned["iss"]) == ("server_error", "https://elsewhere.test")

            service.expires_in = None
            service.issue_refresh = False
            service.account_email = "account@example.test"
            service.authorization_error = None
            code = (await begin(client, service, service.client_id))["code"]
            tokens = (await client.post(service.endpoint("token"), data=grant(service.client_id, code) | {"client_secret": service.client_secret})).json()
            assert tokens.keys() == {"access_token", "token_type", "id_token"}
            payload = tokens["id_token"].split(".")[1]
            assert json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))) == {"email": "account@example.test"}


@pytest.mark.asyncio
async def test_discovery_lures_and_rebound_names_do_not_escape_the_local_fixture(monkeypatch):
    """The actual public-only client refuses a changed DNS answer before opening another socket."""
    with ServiceEndpointStub("sample-notes") as service, ServiceEndpointStub("sample-board") as other:
        addresses = route_service_stubs(monkeypatch, service, other)
        service.lure = other.endpoint("token")
        service.unauthorized_once = service.lure
        async with personal_httpx_client_factory() as client:
            assert service.lure in (await discover(client, service, {})).headers["www-authenticate"]
            metadata = (await client.get(service.endpoint(".well-known/oauth-authorization-server"))).json()
            assert metadata["token_endpoint"] == service.lure
            service.redirects["/token"] = other.endpoint("token")
            assert (await client.post(service.endpoint("token"), data={"token": "sensitive"})).status_code == 307
            before = service.calls()
            addresses[service.host] = ipaddress.ip_address("127.0.0.1")
            with pytest.raises(ValueError, match="public HTTP"):
                await client.post(service.endpoint("token"), data={"token": "sensitive"})
            assert service.calls() == before
            assert not other.requests


@pytest.mark.asyncio
@pytest.mark.parametrize("coupled", [False, True])
async def test_shared_sample_suite_client_can_model_independent_or_coupled_cancellation(monkeypatch, coupled):
    """Two distinct credentials sharing one registration can have different upstream revocation policies."""
    authority = ServiceAuthority(revoke_all_for_client=coupled)
    mail_entry = example_entry("sample-mail").model_copy(update={"revocation_endpoint": "https://id.example.com/revoke"})
    with ServiceEndpointStub(mail_entry.id, authority=authority, entry=mail_entry) as mail, ServiceEndpointStub("sample-calendar", authority=authority) as calendar:
        route_service_stubs(monkeypatch, mail, calendar)
        async with personal_httpx_client_factory() as client:
            auth = {"client_id": mail.client_id, "client_secret": mail.client_secret}
            refresh = []
            for service in (mail, calendar):
                code = (await begin(client, service, service.client_id))["code"]
                tokens = (await client.post(service.endpoint("token"), data=grant(service.client_id, code) | auth)).json()
                refresh.append(tokens["refresh_token"])
            assert (await client.post(mail.endpoint("revoke"), data={"token": refresh[0]} | auth)).status_code == 200
            result = await client.post(calendar.endpoint("token"), data={"grant_type": "refresh_token", "refresh_token": refresh[1]} | auth)
            if coupled:
                assert result.json()["error"] == "invalid_grant"
            else:
                assert result.json()["refresh_token"] != refresh[1]


@pytest.mark.asyncio
async def test_registration_and_renewal_faults_are_scriptable_without_external_services(monkeypatch):
    """A client can encounter optional returned credentials, malformed registration, a temporary fault or a forgotten registration."""
    with ServiceEndpointStub("sample-notes") as service:
        route_service_stubs(monkeypatch, service)
        async with personal_httpx_client_factory() as client:
            form = {"redirect_uris": [RETURN], "token_endpoint_auth_method": "none"}
            for reply in [Reply(403, {"error": "access_denied"}), Reply(200, {}), Reply(200, {"client_id": "n" * 256})]:
                service.registration_reply = reply
                response = await client.post(service.endpoint("register"), json=form)
                assert (response.status_code, response.json()) == (reply.status, reply.body)
            service.registration_reply = None
            service.registration_extra = {"client_secret": "unused", "registration_client_uri": service.lure}
            response = await client.post(service.endpoint("register"), json=form)
            client_id = response.json()["client_id"]
            code = (await begin(client, service, client_id))["code"]
            tokens = (await client.post(service.endpoint("token"), data=grant(client_id, code))).json()
            refresh = {"client_id": client_id, "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]}
            for reply in [Reply(503), Reply(400, {"error": "invalid_grant"}), Reply(401, {"error": "invalid_client"})]:
                service.renewal_reply = reply
                response = await client.post(service.endpoint("token"), data=refresh)
                assert response.status_code == reply.status
            service.renewal_reply = None
            service.rotate_refresh = False
            assert "refresh_token" not in (await client.post(service.endpoint("token"), data=refresh)).json()
            service.revocation_status = 503
            revoked = await client.post(service.endpoint("revoke"), data={"client_id": client_id, "token": tokens["refresh_token"]})
            assert revoked.status_code == 503
            assert (await client.post(service.endpoint("token"), data=refresh)).status_code == 200
            del service.authority.clients[client_id]
            assert (await client.post(service.endpoint("token"), data=refresh)).json()["error"] == "invalid_client"


@pytest.mark.asyncio
async def test_mcp_sdk_initializes_and_uses_a_replacement_company_key(monkeypatch):
    """The normal streamable HTTP protocol works with both key versions, while withdrawal refuses the old one."""
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    with ServiceEndpointStub("sample-pay") as service:
        route_service_stubs(monkeypatch, service)
        for key in [service.key, "replacement-test-key"]:
            previous = service.key
            service.key = key
            async with personal_httpx_client_factory(headers={"Authorization": "Bearer " + key}) as client:
                if previous != key:
                    assert (await discover(client, service, {"Authorization": "Bearer " + previous})).status_code == 401
                async with personal_client({"Authorization": "Bearer " + key}) as own, streamable_http_client(service.endpoint("mcp"), http_client=own) as (reader, writer), ClientSession(reader, writer) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    result = await session.call_tool(tools.tools[0].name, {})
                    assert result.content[0].text == "sample-pay: read_record"
                    assert not result.is_error

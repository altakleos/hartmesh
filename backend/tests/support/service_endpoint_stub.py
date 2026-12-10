"""Stateful, entirely local sign-in, renewal, cancellation and MCP tool endpoints.

The named profiles represent supported credential shapes. They are synthetic and
do not establish what an external service accepts today. The server never
contacts the return address, metadata targets or any other service.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, NamedTuple
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import httpx

from deerflow.mcp import personal_network
from support.mcp_endpoint_stubs import EndpointStub

_TOOLS = {
    "gmail": ("create_draft", "get_message", "send_message", "reply", "forward", "create_filter"),
    "google-calendar": ("list_events",),
    "hubspot": ("get_user_details",),
    "notion": ("notion-search",),
    "atlassian": ("getAccessibleAtlassianResources",),
    "linear": ("list_issues",),
    "canva": ("search-designs",),
    "stripe": ("get_stripe_account_info",),
    "highlevel": ("contacts_get-contacts",),
}
_REGISTERED = {"notion", "atlassian", "linear", "canva"}
_KEYS = {"stripe", "highlevel"}


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


class Reply(NamedTuple):
    status: int
    body: Any = None
    headers: dict[str, str] | None = None


@dataclass(frozen=True)
class Code:
    client_id: str
    redirect_uri: str
    challenge: str
    resource: str | None


@dataclass(eq=False)
class Grant:
    client_id: str
    resource: str | None


@dataclass
class ServiceAuthority:
    """Share between two Google profiles to simulate independent or coupled cancellation."""

    clients: dict[str, str | None] = field(default_factory=dict)
    codes: dict[str, Code] = field(default_factory=dict)
    access: dict[str, Grant] = field(default_factory=dict)
    refresh: dict[str, Grant] = field(default_factory=dict)
    revoke_all_for_client: bool = False
    lock: threading.RLock = field(default_factory=threading.RLock)


class ServiceEndpointStub(EndpointStub):
    def __init__(self, profile: str, *, authority: ServiceAuthority | None = None, entry=None):
        self.profile = profile
        self.registered = entry.client == "registered" if entry else profile in _REGISTERED
        self.typed_key = entry.kinds.company == "key" if entry else profile in _KEYS
        self.example_entry = entry
        self.tools = tuple(dict.fromkeys((*(entry.tools.company or ()), *(entry.tools.personal or ())))) if entry else _TOOLS[profile]
        if entry and not self.tools:
            self.tools = ("read_record",)
        self.tool_results: dict[str, str] = {}
        self.host = f"{profile}.provider.test"
        self.origin = f"https://{self.host}"
        family = "google" if profile in {"gmail", "google-calendar"} else profile
        if entry:
            family = entry.client_key
        self.client_id = f"{family}-test-client"
        self.client_secret = f"{family}-test-secret"
        self.key = f"{profile}-test-key"
        self.location = "test-location"
        self.authority = authority if authority is not None else ServiceAuthority()
        self.key_values = {}
        self.expected_headers = {}
        if entry and self.typed_key:
            from deerflow.mcp.service_connections import key_headers

            self.key_values = {field.name: self.key if field.secret else self.location for field in entry.key_fields}
            self.expected_headers = key_headers(entry, self.key_values)
        if not self.registered and not self.typed_key:
            self.authority.clients[self.client_id] = self.client_secret

        self.returned_issuer: str | None = self.origin
        self.authorization_error: str | None = None
        self.registration_reply: Reply | None = None
        self.registration_extra: dict[str, Any] = {}
        self.exchange_reply: Reply | None = None
        self.renewal_reply: Reply | None = None
        self.renewal_delay = 0.0
        self.revocation_status = 200
        self.expires_in: int | None = 3600
        self.issue_refresh = True
        self.rotate_refresh = True
        self.account_email: str | None = None
        self.forbidden_tool: str | None = None
        self.approval_tool: str | None = None
        self.lure = "https://unlisted.provider.test/metadata"
        super().__init__()

    def endpoint(self, operation: str) -> str:
        """Dynamically registered profiles also accept revocation at the token URL."""
        if operation == "revoke" and self.registered:
            operation = "token"
        return f"{self.origin}/{operation}"

    def expire_access(self, access_token: str) -> None:
        with self.authority.lock:
            self.authority.access.pop(access_token, None)

    def _handler(self):
        stub = self

        class Handler(super()._handler()):
            def _reply(self, reply):
                self._send(reply.status, reply.body, headers=reply.headers)

            def do_GET(self) -> None:  # noqa: N802 - http.server naming
                self._record()
                target = urlsplit(self.path)
                if self._scripted(mcp_request=False):
                    return
                if target.path == "/authorize" and not stub.typed_key:
                    form = {key: values[0] for key, values in parse_qs(target.query).items()}
                    self._reply(stub._authorize(form))
                elif target.path == "/.well-known/oauth-authorization-server":
                    self._send(200, {"issuer": stub.origin, "authorization_endpoint": stub.lure, "token_endpoint": stub.lure})
                else:
                    self._send(405 if target.path == "/mcp" else 404)

            def do_POST(self) -> None:  # noqa: N802 - http.server naming
                body = self._record()
                path = urlsplit(self.path).path
                if self._scripted(mcp_request=path == "/mcp"):
                    return
                if path == "/register" and stub.registered:
                    self._reply(stub._register(json.loads(body)))
                elif path in {"/token", "/revoke"} and not stub.typed_key:
                    form = {key: values[0] for key, values in parse_qs(body.decode()).items()}
                    self._reply(stub._token_request(path, form))
                elif path == "/mcp":
                    self._reply(stub._mcp(self.headers, json.loads(body)))
                else:
                    self._send(404)

        return Handler

    def _register(self, registration) -> Reply:
        if self.registration_reply is not None:
            return self.registration_reply
        if not registration.get("redirect_uris") or registration.get("token_endpoint_auth_method") != "none":
            return Reply(400, {"error": "invalid_client_metadata"})
        client_id = f"registered-{uuid4().hex}"
        with self.authority.lock:
            self.authority.clients[client_id] = None
        return Reply(201, {"client_id": client_id, **self.registration_extra})

    def _authorize(self, form) -> Reply:
        with self.authority.lock:
            if form.get("client_id") not in self.authority.clients:
                return Reply(400, {"error": "invalid_client"})
            if not form.get("redirect_uri") or not form.get("state") or not form.get("code_challenge") or form.get("code_challenge_method") != "S256" or form.get("response_type") != "code":
                return Reply(400, {"error": "invalid_request"})
            response = {"state": form["state"]}
            if self.returned_issuer is not None:
                response["iss"] = self.returned_issuer
            if self.authorization_error:
                response.update(error=self.authorization_error, error_description="Synthetic sign-in refusal")
            else:
                code = uuid4().hex
                self.authority.codes[code] = Code(form["client_id"], form["redirect_uri"], form["code_challenge"], form.get("resource"))
                response["code"] = code
        return Reply(302, headers={"Location": f"{form['redirect_uri']}?{urlencode(response)}"})

    def _token_request(self, path, form) -> Reply:
        if form.get("grant_type") == "refresh_token" and self.renewal_delay:
            time.sleep(self.renewal_delay)  # Only this loopback request thread waits.
        with self.authority.lock:
            client_id = form.get("client_id")
            clients = self.authority.clients
            if client_id not in clients or form.get("client_secret") != clients[client_id]:
                return Reply(401, {"error": "invalid_client"})
            if path == "/revoke" or (self.registered and "token" in form):
                if self.profile == "hubspot":
                    if self.example_entry is None:
                        return Reply(404)
                return self._revoke(client_id, form["token"])
            if form.get("grant_type") == "authorization_code":
                if self.exchange_reply is not None:
                    return self.exchange_reply
                code = self.authority.codes.pop(form.get("code"), None)
                challenge = _b64url(hashlib.sha256(form.get("code_verifier", "").encode()).digest())
                if code is None or (code.client_id, code.redirect_uri, code.challenge, code.resource) != (client_id, form.get("redirect_uri"), challenge, form.get("resource")):
                    return Reply(400, {"error": "invalid_grant"})
                return self._issue(Grant(client_id, code.resource), refresh=self.issue_refresh)
            if form.get("grant_type") == "refresh_token":
                if self.renewal_reply is not None:
                    return self.renewal_reply
                token = form.get("refresh_token")
                grant = self.authority.refresh.get(token)
                if grant is None or grant.client_id != client_id or grant.resource != form.get("resource"):
                    return Reply(400, {"error": "invalid_grant"})
                if self.rotate_refresh:
                    del self.authority.refresh[token]
                return self._issue(grant, refresh=self.rotate_refresh)
        return Reply(400, {"error": "unsupported_grant_type"})

    def _issue(self, grant: Grant, *, refresh: bool) -> Reply:
        access_token = f"access-{uuid4().hex}"
        self.authority.access[access_token] = grant
        result = {"access_token": access_token, "token_type": "Bearer"}
        if self.expires_in is not None:
            result["expires_in"] = self.expires_in
        if refresh:
            refresh_token = f"refresh-{uuid4().hex}"
            self.authority.refresh[refresh_token] = grant
            result["refresh_token"] = refresh_token
        if self.account_email is not None:
            payload = _b64url(json.dumps({"email": self.account_email}).encode())
            result["id_token"] = f"eyJhbGciOiJub25lIn0.{payload}."
        return Reply(200, result)

    def _revoke(self, client_id: str, token: str) -> Reply:
        grant = self.authority.refresh.get(token) or self.authority.access.get(token)
        if self.revocation_status == 200 and grant is not None and grant.client_id == client_id:
            for tokens in (self.authority.refresh, self.authority.access):
                for value, owner in list(tokens.items()):
                    if owner is grant or (self.authority.revoke_all_for_client and owner.client_id == client_id):
                        del tokens[value]
        return Reply(self.revocation_status)

    def _mcp(self, headers, message) -> Reply:
        bearer = headers.get("Authorization", "").removeprefix("Bearer ")
        with self.authority.lock:
            accepted = bearer == self.key if self.typed_key else bearer in self.authority.access
        if self.expected_headers:
            accepted = all(headers.get(name) == value for name, value in self.expected_headers.items())
        elif not headers.get("Authorization", "").startswith("Bearer ") or not bearer:
            accepted = False
        if not accepted:
            return Reply(401, headers={"WWW-Authenticate": f'Bearer resource_metadata="{self.lure}"'})
        if self.profile == "highlevel" and headers.get("locationId") != self.location:
            if self.example_entry is None:
                return Reply(403)
        method = message.get("method")
        if method == "tools/list":
            result = {"tools": [{"name": name, "description": name, "inputSchema": {"type": "object", "properties": {}}} for name in self.tools]}
        elif method == "tools/call":
            name = message["params"]["name"]
            if name == self.forbidden_tool:
                return Reply(403)
            if name == self.approval_tool:
                return Reply(200, {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32021, "message": "MissingRequiredClientCapability", "data": {"requiredCapabilities": {"elicitation": {"form": {}}}}}})
            if name not in self.tools:
                return Reply(200, {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32602, "message": "Unknown tool"}})
            result = {"content": [{"type": "text", "text": self.tool_results.get(name, f"{self.profile}: {name}")}], "isError": False}
        else:
            response = self._answer(message)
            return Reply(202) if response is None else Reply(200, response)
        return Reply(200, {"jsonrpc": "2.0", "id": message["id"], "result": result})


def route_service_stubs(monkeypatch, *services: ServiceEndpointStub):
    """Send only vetted, pinned HTTPS requests for these names to their loopback servers.

    Returning the DNS map lets a test change an answer between requests. The
    inner transport can connect only to a fixture's local socket, even if a
    client tries an unexpected hostname or numeric address.
    """
    ports = {service.host: service.port for service in services}
    public_ip = ipaddress.ip_address("8.8.8.8")
    addresses = dict.fromkeys(ports, public_ip)
    monkeypatch.setattr(personal_network, "resolve_host_addresses", lambda host: [addresses[host]] if host in addresses else [])
    native = httpx.AsyncHTTPTransport

    class LoopbackTransport(native):
        async def handle_async_request(self, request):
            host = request.extensions.get("sni_hostname")
            if request.url.scheme != "https" or request.url.host != str(public_ip) or host not in ports:
                raise AssertionError("Only this test's pinned provider names may reach a socket")
            request.url = request.url.copy_with(scheme="http", host="127.0.0.1", port=ports[host])
            return await super().handle_async_request(request)

    monkeypatch.setattr(personal_network.httpx, "AsyncHTTPTransport", LoopbackTransport)
    return addresses

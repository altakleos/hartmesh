"""A sign-in service on loopback that keeps to what an installation may expect of one.

An installation has an ID, a secret and one return address here. Behind each
app stands its maker, whom this stand-in plays too: ``person`` signs in at the
maker, or ``declines``. Nothing here contacts another address.

- ``GET /{app}/authorize`` checks, asks the maker and sends the browser back.
- ``POST /{app}/token`` exchanges a code and renews, with ID and secret in the form.
- ``GET /status`` tells one word for each app, with ID and secret as HTTP Basic.
- ``POST /slack/connections`` names the address of a new line, if ``line`` is one.
- ``DELETE /{app}/workspaces/{team}`` takes a chat app out, with its token as JSON.

What goes wrong is said as what happened, not as an answer: ``maker`` is how
the maker of the app behaves, and an app is ``open``, ``stopped`` or ``ended``.
``slow`` and ``lost`` delay an answer or drop it after the work is done.
``answer`` breaks the promise on purpose with a scripted answer.
``holding`` keeps a request back until the test has done what must come first.

A chat app is added to a ``workspace`` instead. Its token does not run out, and
the first installation that adds it there has the workspace (``workspaces``).
``awaits_approval``: the person may not add it before somebody allows it.

``authority`` holds the accesses given out, so that the service whose tools are
called can be told which ones are good.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import socket
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit
from uuid import uuid4

from support.mcp_endpoint_stubs import EndpointStub
from support.service_endpoint_stub import Grant, Reply, ServiceAuthority

CODE_SECONDS = 60
SIGN_IN_SECONDS = 15 * 60


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


@dataclass
class App:
    state: str = "open"
    scopes: tuple[str, ...] | None = None  # The ones it may ask for; ``None`` is any.
    chat: bool = False


@dataclass(frozen=True)
class Installation:
    secret: str = field(repr=False)
    return_address: str


@dataclass(frozen=True)
class _Code:
    installation: str
    app: str
    challenge: str
    person: dict[str, str] | None
    scope: str | None
    made_at: float
    workspace: dict[str, str] | None = None


@dataclass(frozen=True)
class _Access:
    installation: str
    app: str
    person: dict[str, str] | None
    scope: str | None


class Held:
    """The requests of one kind that wait: ``reached`` once there is one, until ``go_on``."""

    def __init__(self, once: bool):
        self.once = once
        self.reached, self.go_on = threading.Event(), threading.Event()


async def until(condition):
    async with asyncio.timeout(20):
        while not condition():
            await asyncio.sleep(0.01)


def refusal(status: int, error: str, *, headers: dict[str, str] | None = None) -> Reply:
    return Reply(status, {"error": error, "error_description": "A made-up reason."}, headers)


UNAVAILABLE = refusal(503, "temporarily_unavailable")


class SignInServiceStub(EndpointStub):
    def __init__(self, *, host: str, apps: dict[str, App], installations: dict[str, Installation], authority: ServiceAuthority | None = None):
        self.host = host
        self.apps = apps
        self.installations = installations
        self.authority = authority if authority is not None else ServiceAuthority()
        self.person: dict[str, str] | None = {"email": "ana@example.test", "org": "example.test"}  # The claims of the ``id_token``; ``None`` gives none.
        self.declines = False
        self.awaits_approval = False
        self.workspace: dict[str, str] | None = {"id": "T1", "name": "Workspace T1"}  # The one the person picks; ``None`` is a whole organisation.
        self.workspaces: dict[str, str] = {}  # The installation that has each workspace.
        self.left: list[str] = []  # The workspaces a chat app was taken out of, in order.
        self.takes = 0  # Seconds the person spends at the maker; no test waits for them.
        self.maker = "works"  # Or ``refuses the person``, ``refuses the app``, ``fails``.
        self.expires_in: int | None = 3600
        self.renews = True  # Whether the maker gives a renewal token at all.
        self.rotates = False  # Whether it gives a new one at each renewal, ending the old one.
        self.slow: dict[str, float] = {}  # Seconds before the answer, by grant type or ``status``.
        self.lost: set[str] = set()  # The work is done and the answer is not sent.
        self.answer: dict[str, Any] = {}  # A ``Reply`` in place of the work, or text that is not JSON.
        self.line = None  # A ``slack_line_stub.LineStub``, which answers ``POST /slack/connections``.
        self.now = time.time
        self.issued: list[str] = []  # Every code and token made here, for "it is nowhere" checks.
        self._held: dict[str, Held] = {}
        self._codes: dict[str, _Code] = {}
        self._sealed: dict[str, _Access] = {}
        super().__init__()

    # What a test asks

    def requests_to(self, path: str) -> list[dict[str, str]]:
        """The parameters of each request to this path, in arrival order; one given twice fails."""
        found = []
        with self._lock:
            requests = [request for request in self.requests if urlsplit(request.path).path == path]
        for request in requests:
            pairs = parse_qsl(request.body.decode() or urlsplit(request.path).query, keep_blank_values=True)
            assert len(pairs) == len(dict(pairs)), "A parameter was sent twice."
            found.append(dict(pairs))
        return found

    def saw(self, secret: str) -> set[str]:
        """The paths at which the secret arrived, wherever in the request, as HTTP Basic too."""
        paths = set()
        with self._lock:
            requests = list(self.requests)
        for request in requests:
            fields = [value for values in parse_qs(request.body.decode() or urlsplit(request.path).query).values() for value in values]
            text = "\n".join((request.path, request.body.decode(), *fields, *request.headers.values(), *_basic(request.headers.get("authorization"))))
            if secret in text:
                paths.add(urlsplit(request.path).path)
        return paths

    @contextmanager
    def holding(self, kind: str, *, once: bool = False):
        """Keep back what comes in meanwhile, by the kinds of ``slow``, or only the first request. No time decides what is first then."""
        held = self._held[kind] = Held(once)
        try:
            yield held
        finally:
            if self._held.get(kind) is held:
                del self._held[kind]
            held.go_on.set()

    def _wait(self, kind: str) -> None:
        """Only the thread of this loopback request waits."""
        if held := self._held.get(kind):
            if held.once:
                del self._held[kind]
            held.reached.set()
            while not held.go_on.wait(0.05) and not self._closing.is_set():
                pass
        self._closing.wait(self.slow.get(kind, 0))

    # What the service does

    def _installation(self, client_id, secret) -> bool:
        known = self.installations.get(client_id)
        return known is not None and secret == known.secret

    def _authorize(self, app: str, form: dict[str, str]) -> Reply:
        known = self.installations.get(form.get("client_id"))
        if known is None or form.get("redirect_uri") != known.return_address:
            return Reply(400, "This sign-in cannot be started.")  # A plain page: nobody is sent anywhere.

        def back(**values):
            return Reply(302, headers={"Location": f"{known.return_address}?{urlencode({**values, 'state': form.get('state', '')})}"})

        if form.get("response_type") != "code" or not form.get("state") or not form.get("code_challenge") or form.get("code_challenge_method") != "S256":
            return back(error="invalid_request")
        allowed = self.apps[app].scopes
        if allowed is not None and not set(form.get("scope", "").split()) <= set(allowed):
            return back(error="invalid_scope")
        if self.apps[app].state != "open":
            return back(error="temporarily_unavailable")
        if self.takes > SIGN_IN_SECONDS:
            return Reply(400, "This sign-in took too long. Start again.")
        if self.declines:
            return back(error="access_denied")
        if self.awaits_approval:
            return back(error="approval_pending")
        code = self._made("code")
        self._codes[code] = _Code(form["client_id"], app, form["code_challenge"], self.person, form.get("scope"), self.now(), self.workspace)
        return back(code=code)

    def _made(self, kind: str) -> str:
        value = f"{kind}-{uuid4().hex}"
        self.issued.append(value)
        return value

    def _token(self, app: str, form: dict[str, str]) -> Reply:
        """The refusals, in the words an installation is promised."""
        if not self._installation(form.get("client_id"), form.get("client_secret")):
            return refusal(401, "invalid_client")
        grant = form.get("grant_type")
        if grant not in ("authorization_code", "refresh_token"):
            return refusal(400, "unsupported_grant_type")
        state = self.apps[app].state
        if state == "ended" or (state == "stopped" and grant == "authorization_code"):
            return UNAVAILABLE
        # A code works once, whatever comes of it. A renewal token stays.
        given = self._codes.pop(form.get("code"), None) if grant == "authorization_code" else self._sealed.get(form.get("refresh_token"))
        if given is None or (given.installation, given.app) != (form["client_id"], app):
            return refusal(400, "invalid_grant")
        if isinstance(given, _Code):
            proof = _b64url(hashlib.sha256(form.get("code_verifier", "").encode()).digest())
            if proof != given.challenge or form.get("redirect_uri") != self.installations[given.installation].return_address or self.now() - given.made_at > CODE_SECONDS:
                return refusal(400, "invalid_grant")
        if self.maker == "refuses the person":
            return refusal(400, "invalid_grant")
        if self.maker != "works":
            # The maker refuses the app itself, fails or says nothing that can be read. None of it is the person's fault.
            return UNAVAILABLE
        if self.apps[app].chat:
            return self._add(given)
        return self._issue(_Access(given.installation, app, given.person, given.scope), renewed=form.get("refresh_token"))

    def _add(self, given: _Code) -> Reply:
        if given.workspace is None:
            return refusal(409, "organisation_not_supported")
        team = given.workspace["id"]
        if self.workspaces.setdefault(team, given.installation) != given.installation:
            return refusal(409, "workspace_taken")
        return Reply(200, {"access_token": self._made("xoxb"), "token_type": "Bearer", "scope": given.scope, "team": given.workspace, "bot_user_id": f"B{team}"})

    def _issue(self, access: _Access, *, renewed: str | None) -> Reply:
        token = self._made("access")
        self.authority.access[token] = Grant(access.installation, None)
        answer: dict[str, Any] = {"access_token": token, "token_type": "Bearer"}
        if self.expires_in is not None:
            answer["expires_in"] = self.expires_in
        if access.scope is not None:
            answer["scope"] = access.scope
        if self.renews and (renewed is None or self.rotates):
            sealed = self._made("sealed")
            self._sealed[sealed] = access
            self._sealed.pop(renewed, None)
            answer["refresh_token"] = sealed
        if access.person is not None:
            answer["id_token"] = f"{_b64url(b'{}')}.{_b64url(json.dumps(access.person).encode())}."
            self.issued.append(answer["id_token"])
        return Reply(200, answer)

    def _leave(self, team: str, authorization: str | None, body: bytes) -> Reply:
        """Done before is done too. The maker does not say which of its tokens it had known."""
        given = _basic(authorization)
        if len(given) != 2 or not self._installation(*given):
            return refusal(401, "invalid_client")
        if self.workspaces.get(team, given[0]) != given[0]:
            return refusal(409, "workspace_taken")
        if self.maker != "works" or not json.loads(body)["token"]:
            return UNAVAILABLE
        self.workspaces.pop(team, None)
        self.left.append(team)
        return Reply(204)

    def _status(self, authorization: str | None) -> Reply:
        given = _basic(authorization)
        if len(given) != 2 or not self._installation(*given):
            return refusal(401, "invalid_client")
        return Reply(200, {name: app.state for name, app in self.apps.items()})

    def _handler(self):
        stub = self

        class Handler(super()._handler()):
            def _answer(self, reply, kind: str) -> None:
                stub._wait(kind)
                if kind in stub.lost:
                    self.close_connection = True
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                try:
                    if isinstance(reply, str) or isinstance(reply.body, str):
                        status, text = (200, reply) if isinstance(reply, str) else (reply.status, reply.body)
                        self.send_response(status)
                        self.send_header("Content-Type", "text/plain")
                        self.send_header("Content-Length", str(len(text.encode())))
                        self.end_headers()
                        self.wfile.write(text.encode())
                    else:
                        self._send(reply.status, reply.body, headers={"Cache-Control": "no-store", **(reply.headers or {})})
                except OSError:
                    pass  # Whoever asked has given up.

            def _app(self, operation: str) -> str | None:
                name, _, asked = urlsplit(self.path).path.strip("/").partition("/")
                return name if name in stub.apps and asked == operation else None

            def do_GET(self) -> None:  # noqa: N802 - http.server naming
                self._record()
                target = urlsplit(self.path)
                if target.path == "/status":
                    self._answer(stub.answer.get("status") or stub._status(self.headers.get("Authorization")), "status")
                elif app := self._app("authorize"):
                    with stub.authority.lock:
                        reply = stub._authorize(app, dict(parse_qsl(target.query)))
                    self._answer(reply, "authorize")
                else:
                    self._send(404)

            def do_POST(self) -> None:  # noqa: N802 - http.server naming
                form = dict(parse_qsl(self._record().decode()))
                app = self._app("token")
                if stub.line is not None and urlsplit(self.path).path == "/slack/connections":
                    self._answer(stub.line.connections(self.headers.get("Authorization")), "connections")
                    return
                if app is None:
                    self._send(404)
                    return
                kind = form.get("grant_type", "")
                reply = stub.answer.get(kind)
                if reply is None:
                    with stub.authority.lock:
                        reply = stub._token(app, form)
                self._answer(reply, kind)

            def do_DELETE(self) -> None:  # noqa: N802 - http.server naming
                body, (app, _, team) = self._record(), urlsplit(self.path).path.strip("/").partition("/workspaces/")
                if app not in stub.apps or not stub.apps[app].chat or not team:
                    self._send(404)
                    return
                stub._wait("before leaving")  # The maker has not been asked yet.
                with stub.authority.lock:
                    reply = stub.answer.get("leave") or stub._leave(team, self.headers.get("Authorization"), body)
                self._answer(reply, "leave")

        return Handler


def _basic(authorization: str | None) -> tuple[str, ...]:
    kind, _, value = (authorization or "").partition(" ")
    if kind.lower() != "basic":
        return ()
    try:
        name, separator, secret = base64.b64decode(value).decode().partition(":")
    except (binascii.Error, UnicodeDecodeError):
        return ()
    return (name, secret) if separator else ()

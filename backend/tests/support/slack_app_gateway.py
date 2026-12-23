"""The whole Gateway of one made-up company after another, with Slack and the sign-in service on loopback.

``main`` is the world outside: the sign-in service with its line, Slack with
its Web API and the socket of a company's own app, and ``/fixture``, where a
test builds a company, breaks something, or writes in Slack. It outlives the
Gateway, a process of its own that ``gateway`` runs: the product's application
with its real database, sessions, channel service and runs. Only its model is
an echo, its network ends at this machine, and what takes a minute takes
seconds.
"""

import asyncio
import base64
import json
import os
import signal
import sys
import time
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from support.provider_app import SERVICE_ID, SERVICE_SECRET, SETTINGS, WRAPPING
from support.provider_app_company import RETURN
from support.sign_in_service_stub import UNAVAILABLE, App, Installation, SignInServiceStub, refusal
from support.slack_app import DAY, write_slack_pack
from support.slack_line_stub import HOST, PUBLIC_IP, LineStub, message

ANOTHER = "another-installation"
OWN_HOST, OWN_IP = "socket.example.test", "9.9.9.9"
OWN = {"bot_token": "xoxb-made-up-own-bot", "app_token": "xapp-made-up-own-app"}
#: The Gateway's minutes last three seconds, and Slack's little more than one.
PACE = 0.05
SLACK_PACE = 0.02
ANSWERS = {"503": UNAVAILABLE, "401": refusal(401, "invalid_client"), "workspace taken": refusal(409, "workspace_taken")}


class Echo(BaseChatModel):
    @property
    def _llm_type(self):
        return "echo"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        text = next(str(message.content) for message in reversed(messages) if isinstance(message, HumanMessage))
        begin, end = "--- BEGIN USER INPUT ---\n", "\n--- END USER INPUT ---"
        text = text.split(begin, 1)[1].split(end, 1)[0] if begin in text else text
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=f"You asked: {text}"))])


def gateway(port: int):
    """The product's application. What it knows of the world outside is in ``SLACK_APP_WORLD``."""
    import ssl

    import pytest
    import slack_sdk
    from slack_sdk.web import async_client

    from app.channels import slack_line
    from app.connections import chat_leaving, service_status
    from app.gateway.routers import channel_connections
    from support import loopback_only
    from support.service_endpoint_stub import route_service_stubs

    world = json.loads(os.environ["SLACK_APP_WORLD"])
    with pytest.MonkeyPatch.context() as patches:
        guard = loopback_only.install(patches)
        guard.names |= {HOST: [PUBLIC_IP], OWN_HOST: [OWN_IP]}
        guard.routes |= {(PUBLIC_IP, 443): ("127.0.0.1", world["line"]), (OWN_IP, 443): ("127.0.0.1", world["own line"])}
        native = httpx.AsyncHTTPTransport
        route_service_stubs(patches, SimpleNamespace(host=HOST, port=world["signer"]))

        class Transport(httpx.AsyncHTTPTransport):
            async def handle_async_request(self, request):
                # The channels ask the Gateway itself.
                way = native if (request.url.scheme, request.url.host, request.url.port) == ("http", "127.0.0.1", port) else super()
                return await (way.handle_async_request(self, request) if way is native else way.handle_async_request(request))

        patches.setattr(httpx, "AsyncHTTPTransport", Transport)
        trust = ssl.create_default_context()
        for certificate in world["certificates"]:
            trust.load_verify_locations(certificate)
        for module, name in ((slack_sdk, "WebClient"), (async_client, "AsyncWebClient")):
            patches.setattr(module, name, partial(getattr(module, name), base_url=world["slack"], ssl=trust))
        for name, seconds in {"FIRST_PAUSE_SECONDS": 1, "LAST_PAUSE_SECONDS": 60, "HELD_SECONDS": 60, "DOWN_SECONDS": 60}.items():
            patches.setattr(slack_line, name, seconds * PACE)
        patches.setattr(channel_connections, "DOWN_SECONDS", 60 * PACE)
        patches.setattr(service_status, "POLL_SECONDS", 1)
        patches.setattr(chat_leaving, "LOOK_SECONDS", 1)
        # The channel service's round of fifteen seconds has no name of its own.
        sleep = asyncio.sleep
        patches.setattr(asyncio, "sleep", lambda delay, *rest: sleep(1 if delay == 15 else delay, *rest))
        uvicorn.run("app.gateway.app:app", host="127.0.0.1", port=port, access_log=False, log_config=None)


class Signer(SignInServiceStub):
    """It remembers whose token is for which workspace, as Slack does."""

    def __init__(self, **options):
        self.teams: dict[str, str] = {}
        super().__init__(**options)

    def _add(self, given):
        reply = super()._add(given)
        if reply.status == 200:
            self.teams[reply.body["access_token"]] = given.workspace["id"]
            self.line.no_workspace = False
        return reply

    def _leave(self, team, authorization, body):
        reply = super()._leave(team, authorization, body)
        if reply.status == 204:
            self.uninstall(team)
        return reply

    def uninstall(self, team):
        """Slack forgets the app's tokens there, and the service has a line for a workspace only."""
        self.teams = {token: at for token, at in self.teams.items() if at != team}
        self.line.no_workspace = not self.teams


class World:
    def __init__(self, folder: Path, port: int, gateway_port: int):
        self.folder, self.port, self.gateway_port = folder, port, gateway_port
        self.companies = 0
        self.process = None
        self.stack = None

    async def begin(self):
        """Slack and the sign-in service of a new company."""
        await self.end()
        self.companies += 1
        self.home = self.folder / f"company-{self.companies}"
        (self.home / "tenant").mkdir(parents=True)
        (self.home / "tenant/provider.json").write_text(json.dumps({"display_name": "Test Provider"}), encoding="utf-8")
        self.posts: list[dict] = []
        self.own_team = "T1"
        self.busy = False  # The next message to post is put off for a second.
        self.tries: dict[str, int | None] = {}
        self.sending: set[asyncio.Task] = set()
        self.stack = AsyncExitStack()
        self.signer = self.stack.enter_context(
            Signer(
                host=HOST,
                apps={"slack": App(chat=True)},
                installations={SERVICE_ID: Installation(SERVICE_SECRET, RETURN), ANOTHER: Installation("another-secret", "https://other.example.test/api/connections/callback")},
            )
        )
        self.line = self.signer.line = await self.stack.enter_async_context(LineStub({SERVICE_ID: SERVICE_SECRET}, self.folder))
        self.line.no_workspace = True
        self.own_line = await self.stack.enter_async_context(LineStub({"own": "own"}, self.folder, OWN_HOST))

    async def end(self):
        await self.stop(kill=True)
        if self.stack is not None:
            for task in self.sending:
                task.cancel()
            await self.stack.aclose()
            self.stack = None

    def configure(self, *, missing=(), verification=False, **pack):
        """The operator's pack and settings from the next start on."""
        self.packs = getattr(self, "packs", 0) + 1
        root = write_slack_pack(self.folder / f"pack-{self.packs}", **({"shared": {"verified": DAY}, "address": f"https://{HOST}"} | pack))
        from _replay_fixture import build_config_yaml, prepare_hermetic_extras

        model = "  - name: echo\n    display_name: Echo\n    use: support.slack_app_gateway:Echo\n    model: echo"
        gateway = f"http://127.0.0.1:{self.gateway_port}"
        config = build_config_yaml(model_block=model, home=self.home).replace("log_level: warning", "log_level: info")
        config += json_yaml(
            tenant_bundle={"path": str(self.home / "tenant")},
            product_pack={"path": str(root), "channel_verification": verification},
            connection_sign_in={"public_base_url": f"https://{urlsplit(RETURN).hostname}"},
            channels={"langgraph_url": gateway + "/api", "gateway_url": gateway},
        )
        (self.home / "config.yaml").write_text(config, encoding="utf-8")
        self.environment = {
            **os.environ,
            **WRAPPING,
            **{name: value for name, value in SETTINGS.items() if name not in missing},
            "DEER_FLOW_AUTH_DISABLED": "0",
            "DEER_FLOW_HOME": str(self.home),
            "DEER_FLOW_CONFIG_PATH": str(self.home / "config.yaml"),
            "DEER_FLOW_EXTENSIONS_CONFIG_PATH": str(prepare_hermetic_extras(self.home)),
            "DEER_FLOW_CREDENTIALS_KEY": base64.urlsafe_b64encode(b"k" * 32).decode(),
            "AUTH_JWT_SECRET": "made-up-session-secret",
            "SLACK_APP_WORLD": json.dumps(
                {
                    "slack": f"http://127.0.0.1:{self.port}/slack/",
                    "signer": self.signer.port,
                    "line": self.line.port,
                    "own line": self.own_line.port,
                    "certificates": [str(self.line.certificate), str(self.own_line.certificate)],
                }
            ),
        }

    async def start(self):
        with (self.home / "gateway.log").open("ab") as log:
            self.process = await asyncio.create_subprocess_exec(sys.executable, "-m", "support.slack_app_gateway", str(self.gateway_port), env=self.environment, stdout=log, stderr=log)
        async with httpx.AsyncClient(trust_env=False) as client:
            for _ in range(600):
                if self.process.returncode is not None:
                    raise RuntimeError((self.home / "gateway.log").read_text()[-4000:])
                try:
                    if (await client.get(f"http://127.0.0.1:{self.gateway_port}/health")).status_code == 200:
                        return
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.1)
        raise TimeoutError("The Gateway did not start.")

    async def stop(self, *, kill=False):
        process, self.process = self.process, None
        if process is None or process.returncode is not None:
            return
        process.send_signal(signal.SIGKILL if kill else signal.SIGTERM)
        await process.wait()

    # Slack

    def whose(self, token) -> dict | None:
        if token == OWN["bot_token"]:
            return {"user_id": "UOWN", "user": "old-bot", "team_id": self.own_team, "app": "own"}
        team = self.signer.teams.get(token)
        return team and {"user_id": f"B{team}", "user": "station", "team_id": team, "app": "provider"}

    def answer(self, method: str, token: str, said: dict[str, Any]) -> dict:
        if method == "apps.connections.open":
            if token != OWN["app_token"]:
                return {"ok": False, "error": "invalid_auth"}
            return self.own_line.connections("Basic " + base64.b64encode(b"own:own").decode()).body
        bot = self.whose(token)
        if bot is None:
            return {"ok": False, "error": "account_inactive" if token in self.signer.issued else "invalid_auth"}
        if method == "chat.postMessage":
            self.posts.append({"app": bot["app"], "team": bot["team_id"], "channel": said["channel"], "text": said["text"]})
        return {"ok": True, "ts": str(time.time()), "user": {"name": "somebody"}, "team": {"name": "Somewhere"}} | ({**bot} if method == "auth.test" else {})

    async def write(self, *, app="provider", text, user="U1", channel="D1", team="T1", again=False, pace=SLACK_PACE, wait=True):
        """Somebody writes to the bot. The number of Slack's try that was taken in, or None."""
        assert not text.startswith("/"), f"Slack knows no command {text.split()[0]} and sends nothing."
        kind, said = {}, text
        if not channel.startswith("D"):
            kind, said = {"kind": "app_mention"}, f"<@{'UOWN' if app == 'own' else f'B{team}'}> {text}"
        payload = message(said, ts=f"{time.time():.6f}", user=user, channel=channel, team=team, **kind)
        if again:
            payload["event"]["ts"] = self.last
        self.last = payload["event"]["ts"]
        line = self.line if app == "provider" else self.own_line

        async def send():
            self.tries[text] = await line.slack_sends(payload, pace)

        task = asyncio.create_task(send())
        self.sending.add(task)
        task.add_done_callback(self.sending.discard)
        if wait:
            await task
            return self.tries[text]
        return None


def json_yaml(**blocks) -> str:
    """JSON is YAML too."""
    return "".join(f"{name}: {json.dumps(block)}\n" for name, block in blocks.items())


def main():
    port, gateway_port = (int(os.environ.get(name, default)) for name, default in (("SLACK_APP_FIXTURE_PORT", "3917"), ("SLACK_APP_GATEWAY_PORT", "3918")))
    temporary = TemporaryDirectory()
    world = World(Path(temporary.name), port, gateway_port)

    @asynccontextmanager
    async def lifespan(app):
        with temporary:
            try:
                yield
            finally:
                await world.end()

    app = FastAPI(lifespan=lifespan)

    @app.post("/slack/{method}")
    async def slack(method: str, request: Request):
        if world.busy and method == "chat.postMessage":
            world.busy = False
            return JSONResponse({"ok": False, "error": "ratelimited"}, status_code=429, headers={"Retry-After": "1"})
        form = dict(await request.form()) if "json" not in request.headers.get("content-type", "") else await request.json()
        return world.answer(method, request.headers.get("authorization", "").removeprefix("Bearer "), form)

    @app.get("/fixture")
    async def ready():
        return {}

    @app.post("/fixture/company")
    async def company(body: dict[str, Any]):
        """A new company, or with ``keep`` the next start of the one that is there."""
        if body.pop("keep", False):
            await world.stop()
        else:
            await world.begin()
        world.configure(**body)
        await world.start()
        return {"signer": world.signer.port, "keys": OWN}

    @app.post("/fixture/gateway/{act}")
    async def act_on_gateway(act: str):
        if act in ("stop", "kill"):
            await world.stop(kill=act == "kill")
        if act in ("start", "restart"):
            await world.stop()
            await world.start()

    @app.post("/fixture/outside")
    async def outside(body: dict[str, Any]):
        """How the sign-in service, Slack and the person there behave from now on."""
        for name, value in body.items():
            if name == "word":
                world.signer.apps["slack"].state = value
            elif name == "taken":
                world.signer.workspaces[value] = ANOTHER
            elif name in ("line_away", "own_line_away"):
                line = world.line if name == "line_away" else world.own_line
                line.go() if value else setattr(line, "away", False)
            elif name == "removed":
                world.signer.uninstall(value)
                world.signer.workspaces.pop(value, None)
                await world.line.slack_sends({"team_id": value, "type": "event_callback", "event": {"type": "app_uninstalled"}})
            elif name == "cut":
                world.line.cut = value
            elif name in ("own_team", "busy"):
                setattr(world, name, value)
            else:
                assert hasattr(world.signer, name), name
                setattr(world.signer, name, {kind: ANSWERS[reply] for kind, reply in value.items()} if name == "answer" else set(value) if name == "lost" else value)

    @app.post("/fixture/write")
    async def write(body: dict[str, Any]):
        return {"taken": await world.write(**body)}

    @app.get("/fixture/state")
    async def state():
        return {
            "posts": world.posts,
            "tries": world.tries,
            "workspaces": world.signer.workspaces,
            "left": world.signer.left,
            "asked": [f"{method} {urlsplit(path).path}" for method, path in world.signer.calls()],
            "own_lines": len(world.own_line.lines),
            "own_line_up": world.own_line.line is not None,
        }

    @app.get("/fixture/secrets")
    async def secrets():
        """What nobody may read, and everything the operator can."""
        return {
            "codes": [value for value in world.signer.issued if value.startswith("code-")],
            "secrets": [SERVICE_SECRET, *OWN.values(), *(address.partition("ticket=")[2] for address in world.line.given), *(value for value in world.signer.issued if not value.startswith("code-"))],
            "log": (world.home / "gateway.log").read_text(encoding="utf-8"),
        }

    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False, log_level="warning")


if __name__ == "__main__":
    gateway(int(sys.argv[1])) if len(sys.argv) > 1 else main()

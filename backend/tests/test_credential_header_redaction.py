"""Values of credential headers stay out of logs, tracebacks and LangSmith run errors."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock

import pytest

from deerflow.logging_config import UrlRedactionFilter, redact_urls

KEY = "AIzaSyntheticKey0123456789"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A mapping's repr, a multidict's repr, JSON, and either inside another string's repr.
        (f"{{'x-goog-api-key': '{KEY}', 'accept': '*/*'}}", "{'x-goog-api-key': '<redacted>', 'accept': '*/*'}"),
        (f"<CIMultiDictProxy('Host': 'h', 'X-Goog-Api-Key': '{KEY}', 'Accept': '*/*')>", "<CIMultiDictProxy('Host': 'h', 'X-Goog-Api-Key': '<redacted>', 'Accept': '*/*')>"),
        (f'{{"x-api-key":"{KEY}","model":"m"}}', '{"x-api-key":"<redacted>","model":"m"}'),
        (f'E(\'{{"api-key": "{KEY}", "n": 1}} it\\\'s\')', 'E(\'{"api-key": "<redacted>", "n": 1} it\\\'s\')'),
        (f'E("{{\\"Authorization\\": \\"Bearer {KEY}\\", \\"n\\": 1}}")', 'E("{\\"Authorization\\": \\"<redacted>\\", \\"n\\": 1}")'),
        (f"{{'cookie': \"a='{KEY}'; b=2\", 'n': 1}}", "{'cookie': \"<redacted>\", 'n': 1}"),
        (f"{{'x-api-key': 'a\\'{KEY}', 'n': 1}}", "{'x-api-key': '<redacted>', 'n': 1}"),
        (f"{{'set-cookie': ['a={KEY}', 'b={KEY}'], 'n': 1}}", "{'set-cookie': ['<redacted>', '<redacted>'], 'n': 1}"),
        # Bytes and tuples.
        (f"{{b'proxy-authorization': b'Basic {KEY}', b'n': b'1'}}", "{b'proxy-authorization': b'<redacted>', b'n': b'1'}"),
        (f"[(b'x-api-key', b'{KEY}'), (b'accept', b'*/*')]", "[(b'x-api-key', b'<redacted>'), (b'accept', b'*/*')]"),
        (f"[('Authorization', 'Bearer {KEY}'), ('n', '1')]", "[('Authorization', '<redacted>'), ('n', '1')]"),
        # Header lines, real or inside a repr.
        (f"Authorization: Bearer {KEY} was refused", "Authorization: <redacted> was refused"),
        (f"x-api-key: {KEY}, model: m", "x-api-key: <redacted>, model: m"),
        (f"Host: h\r\nAPI-Key: {KEY}\r\nAccept: */*", "Host: h\r\nAPI-Key: <redacted>\r\nAccept: */*"),
        (f"send: b'GET / HTTP/1.1\\r\\nx-api-key: {KEY}\\r\\nAccept: */*\\r\\n'", "send: b'GET / HTTP/1.1\\r\\nx-api-key: <redacted>\\r\\nAccept: */*\\r\\n'"),
        (f"Cookie: session={KEY}; theme=dark was sent", "Cookie: <redacted> was sent"),
        (f"Set-Cookie: s={KEY}; Expires=Wed, 21 Oct 2026 07:28:00 GMT; HttpOnly and more", "Set-Cookie: <redacted> and more"),
        (f'WWW-Authenticate: Digest realm="a b", nonce="{KEY}" then', "WWW-Authenticate: <redacted> then"),
        (f"Authorization: {KEY}\nnext", "Authorization: <redacted>\nnext"),
        (f"authorization='Bearer {KEY}', n=1", "authorization='<redacted>', n=1"),
        (f"x-api-key={KEY} end", "x-api-key=<redacted> end"),
        (f"X-Subscription-Token: {KEY} end", "X-Subscription-Token: <redacted> end"),
        ("{'Location': '/signed/a?sig=SyntheticSignature', 'n': 1}", "{'Location': '<redacted>', 'n': 1}"),
        ("Location: /signed/a?sig=SyntheticSignature end", "Location: <redacted> end"),
        # Clients quote a value they refuse to send, such as a key saved with a line break after it.
        (f"Illegal header value b'Bearer {KEY}\\n'", "Illegal header value b'<redacted>'"),
        (f"E(\"Illegal header value b'{KEY} '\") end", "E(\"Illegal header value b'<redacted>'\") end"),
        (f"E('Illegal header value b\\'{KEY} \\'') end", "E('Illegal header value b\\'<redacted>\\'') end"),
        (
            f"Invalid leading whitespace, reserved character(s), or return character(s) in header value: 'Bearer {KEY}\\n' end",
            "Invalid leading whitespace, reserved character(s), or return character(s) in header value: '<redacted>' end",
        ),
        (f"Authorization: AWS4-HMAC-SHA256 Credential=AK/20261222/r/s/aws4_request, SignedHeaders=host;x-amz-date, Signature={KEY} end", "Authorization: <redacted> end"),
        (f"Authorization: GenieKey {KEY} end", "Authorization: <redacted> end"),
        (f"Authorization: SSWS {KEY}, n", "Authorization: <redacted>, n"),
        ("Authorization: Bearer my_synthetic_key end", "Authorization: <redacted> end"),
        (f"{{'Ocp-Apim-Subscription-Key': '{KEY}', 'PRIVATE-TOKEN': '{KEY}'}}", "{'Ocp-Apim-Subscription-Key': '<redacted>', 'PRIVATE-TOKEN': '<redacted>'}"),
        # Cut off before the closing quote: nothing marks the end of the value but the line's.
        (f"{{'x-api-key': '{KEY}", "{'x-api-key': '<redacted>"),
        ("{'x-api-key': 'Synthetic key\nnext {'a': 'b'}", "{'x-api-key': '<redacted>\nnext {'a': 'b'}"),
    ],
)
def test_credential_header_values_are_blanked_and_the_rest_stays(text: str, expected: str) -> None:
    assert redact_urls(text) == expected
    assert redact_urls(expected) == expected


@pytest.mark.parametrize(
    "text",
    [
        "authorization: denied for bob",
        "Authorization: Bearer token expired",
        "Authorization: REQUIRED.",
        "api-key: missing, set it in Settings",
        "x-api-key: 2 configured",
        "cookie: none; retrying",
        "the authorization header, the cookie and the api-key were checked",
        "location: Berlin, 3 rooms",
        "{'location': 'Berlin', 'authorization': None, 'cookie': ''}",
        "for name in ('authorization', 'cookie', 'x-api-key'):",
        "PAIR = ('authorization', 'cookie')",
        "def f(authorization: str | None = None, cookie: Optional[str] = None):",
        "x-api-key: %s",
        "authorization: permission_denied (code=E1042)",
        "authorization: PERMISSION_DENIED",
        "api-key: not_configured",
        "authorization: denied for user 1234567890",
        'WWW-Authenticate: Bearer realm="x", error="invalid_token"',
        "{'www-authenticate': 'Bearer error=\"insufficient_scope\", scope=\"a b\"'}",
        "{'location': '/mnt/a.md'}",
        "the header value was refused",
        "my-cookie: a=b",
        "token: 12 used of 500",
    ],
)
def test_text_without_a_credential_is_unchanged(text: str) -> None:
    assert redact_urls(text) == text


@pytest.mark.parametrize(
    "piece",
    [
        "cookie:",
        "cookie: a=",
        "'cookie': '",
        "'cookie': \\'",
        "('cookie', '",
        "location:/a",
        "'location': \"",
        'authorization: Digest a="',
        "authorization: AWS4-HMAC-SHA256 a=b;",
        "authorization: Custom a",
        "authorization: a_",
        "header value '",
        "header value: b\\'",
        "'set-cookie': ['a', ",
        "a-",
        "x-a-",
        "\\",
        "x-api-key: a",
    ],
)
def test_hostile_header_text_stays_linear_time(piece: str) -> None:
    for text in (piece * (1_000_000 // len(piece)), "'cookie': '" + piece * (1_000_000 // len(piece)), 'cookie: "' + piece * (1_000_000 // len(piece)) + "\n\n"):
        started = time.perf_counter()
        redact_urls(text)
        assert time.perf_counter() - started < 5


@pytest.fixture
def redirect_loop(monkeypatch):
    """A local address that redirects to itself for ever. Any other address is refused."""
    import socket

    class Loop(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("content-length", 0) or 0))
            self.send_response(302)
            self.send_header("Location", "/again?t=1")
            self.send_header("content-length", "0")
            self.end_headers()

        do_GET = do_POST

        def log_message(self, *args) -> None:
            pass

    connect = socket.socket.connect

    def local_only(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and address[0] != "127.0.0.1":
            raise OSError(f"not a local address: {address!r}")
        return connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Loop)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture(params=["\n", " "], ids=["newline", "space"])
def refused_key_error(request, redirect_loop) -> BaseException:
    """What an SDK client raises for a key with a line break or space after it: its cause quotes the key."""
    from langchain_openai import ChatOpenAI

    model = ChatOpenAI(model="m", api_key=KEY + request.param, base_url=redirect_loop, max_retries=0)
    assert str(model.root_async_client.base_url).startswith(redirect_loop)
    with pytest.raises(Exception) as caught:
        asyncio.run(model.ainvoke("hi"))
    assert KEY in str(caught.value.__cause__)
    return caught.value


@pytest.fixture
def loop_error(redirect_loop) -> BaseException:
    """What the installed Google client raises there: its repr quotes the request's headers."""
    from langchain_google_genai import ChatGoogleGenerativeAI

    model = ChatGoogleGenerativeAI(model="gemini-x", api_key=KEY, base_url=redirect_loop, max_retries=0)
    assert model.base_url == redirect_loop
    with pytest.raises(Exception) as caught:
        asyncio.run(model.ainvoke("hi"))
    assert KEY in repr(caught.value)
    return caught.value


def test_a_redirect_loops_error_reaches_neither_the_log_nor_langsmith_with_its_key(loop_error) -> None:
    from uuid import uuid4

    from deerflow.tracing.langsmith_tracer import RedactingLangChainTracer

    def log_record(message: str, *args) -> str:
        record = logging.LogRecord("x", logging.ERROR, __file__, 1, message, args, (RuntimeError, RuntimeError(repr(loop_error)), None))
        UrlRedactionFilter().filter(record)
        return logging.Formatter().format(record)

    client = MagicMock()
    tracer = RedactingLangChainTracer(project_name="p", client=client)
    run_id = uuid4()
    tracer.on_llm_start({}, ["hi"], run_id=run_id)
    tracer.on_llm_error(loop_error, run_id=run_id)
    sent = client.update_run.call_args.kwargs["error"]

    for text in (log_record("call failed: %r", loop_error), sent):
        assert KEY not in text
        assert "TooManyRedirects" in text
        assert "'x-goog-api-key': '<redacted>'" in text


def test_a_refused_keys_error_reaches_neither_the_log_nor_langsmith_with_the_key(refused_key_error) -> None:
    from uuid import uuid4

    from deerflow.tracing.langsmith_tracer import RedactingLangChainTracer

    record = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed", (), (type(refused_key_error), refused_key_error, refused_key_error.__traceback__))
    UrlRedactionFilter().filter(record)
    client = MagicMock()
    tracer = RedactingLangChainTracer(project_name="p", client=client)
    run_id = uuid4()
    tracer.on_llm_start({}, ["hi"], run_id=run_id)
    tracer.on_llm_error(refused_key_error, run_id=run_id)

    for text in (logging.Formatter().format(record), client.update_run.call_args.kwargs["error"]):
        assert KEY not in text
        assert "Illegal header value b'<redacted>'" in text


def test_a_refused_keys_error_reaches_no_person_with_the_key(refused_key_error, monkeypatch, caplog) -> None:
    _assert_no_person_reads_the_key(refused_key_error, monkeypatch, caplog)
    # A client that calls httpx itself raises the quoting error bare.
    _assert_no_person_reads_the_key(refused_key_error.__cause__, monkeypatch, caplog, own_text=False)


def test_a_redirect_loops_error_reaches_no_person_with_its_key(loop_error, monkeypatch, caplog) -> None:
    _assert_no_person_reads_the_key(loop_error, monkeypatch, caplog)


def _assert_no_person_reads_the_key(error: BaseException, monkeypatch, caplog, *, own_text: bool = True) -> None:
    """The chat's message, the run's record, and the tests of a model in Settings."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from uuid import uuid4

    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel

    from app.gateway.provider_keys import model_checks, probe
    from app.gateway.routers import managed_models
    from deerflow.agents.middlewares.llm_error_handling_middleware import _extract_error_detail
    from deerflow.models.call_failures import ModelCallFailed, deerflow_reading, log_failed_call, read_failure
    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.journal import RunJournal

    class Looping(GenericFakeChatModel):
        def _generate(self, *args, **kwargs):
            raise error

        async def _astream(self, *args, **kwargs):
            raise error
            yield

    def model() -> Looping:
        return Looping(messages=iter([]))

    caplog.handler.addFilter(UrlRedactionFilter())
    caplog.set_level(logging.DEBUG)
    failure = read_failure(error, None)
    failed = ModelCallFailed(entry="m", asked=True, model="M", failure=failure, deerflow=deerflow_reading(error), attempts=1)
    shown = [repr(failure), failure.message, str(failed), failed.sentence]
    if own_text:
        shown += [str(error), _extract_error_detail(error)]

    store = MemoryRunEventStore()

    async def record() -> list:
        journal = RunJournal("r", "t", store, flush_threshold=1)
        run_id = uuid4()
        journal.on_llm_error(error, run_id=run_id)
        journal.on_chain_error(error, run_id=uuid4())
        await journal.flush()
        return await store.list_events("t", "r")

    events = asyncio.run(record())
    assert events
    shown.append(json.dumps(events, default=str))

    monkeypatch.setattr(managed_models, "require_admin_user", AsyncMock())
    monkeypatch.setattr(managed_models, "_build_probe", lambda body: model())
    shown.append(repr(asyncio.run(managed_models.test_model(MagicMock(), MagicMock()))))
    monkeypatch.setattr(probe, "_build_client", lambda entry, key: model())
    shown.append(repr(asyncio.run(probe.probe_model({}, KEY))))
    monkeypatch.setattr(model_checks, "_client", lambda target, key: (model(), None))
    monkeypatch.setattr(model_checks, "_log", lambda target, outcome: None)
    shown.append(repr(asyncio.run(model_checks.send(SimpleNamespace(config=None, entry="m")))))

    log_failed_call(logging.getLogger("x"), logging.ERROR, "failed", error)
    shown.append(caplog.text)

    assert all(KEY not in text for text in shown)


@pytest.mark.parametrize("quoted", [f"Illegal header value b'Bearer {KEY}\\n'", f"0, headers={{'x-api-key': '{KEY}'}}"])
def test_a_tools_error_reaches_the_conversation_without_the_key(quoted: str) -> None:
    from types import SimpleNamespace

    from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware
    from deerflow.sandbox.tools import _sanitize_error

    address = "https://files.example.com/a/b"
    error = RuntimeError(f"{quoted} at {address}")
    message = ToolErrorHandlingMiddleware()._build_error_message(SimpleNamespace(tool_call={"name": "t", "id": "c"}), error)

    for text in (message.content, _sanitize_error(error)):
        assert KEY not in text
        # The model needs the rest to act on, addresses included.
        assert "RuntimeError" in text and "<redacted>" in text and address in text


@pytest.mark.parametrize(
    ("module", "provider"),
    [("e2b_sandbox.e2b_sandbox_provider", "E2BSandboxProvider"), ("opensandbox.provider", "OpenSandboxProvider"), ("tenki.provider", "TenkiSandboxProvider")],
)
def test_a_sandbox_services_key_is_read_without_outer_white_space(module: str, provider: str, monkeypatch) -> None:
    import importlib
    from types import SimpleNamespace

    loaded = importlib.import_module(f"deerflow.community.{module}")
    cls = getattr(loaded, provider)
    monkeypatch.setattr(loaded, "get_app_config", lambda: SimpleNamespace(sandbox=SimpleNamespace(api_key=f" {KEY}\n"), skills=SimpleNamespace(container_path="/mnt/skills")))

    assert cls._load_config(object.__new__(cls))["api_key"] == KEY

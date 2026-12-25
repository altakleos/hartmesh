"""A fresh submission can reuse an unanswered turn without restoring an old checkpoint."""

import asyncio
import socket
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from _router_auth_helpers import call_unwrapped, make_authed_test_app
from fastapi import HTTPException
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.gateway.routers import thread_runs

FILE = {"filename": "note.txt", "size": 4, "path": "/mnt/user-data/uploads/note.txt", "status": "uploaded"}
SCOPE = {"version": 1, "mode": "selected", "dataset_ids": ["news"]}


def human(**kwargs):
    return HumanMessage(id="source", content="injected block", additional_kwargs={"original_user_content": "show me", **kwargs})


def failure(id="failed", **kwargs):
    return AIMessage(id=id, content="unavailable", additional_kwargs={"error_type": "model_failure", "deerflow_error_fallback": True, **kwargs})


def snapshot(messages, id="head", parent=None):
    return SimpleNamespace(values={"messages": messages}, config={"configurable": {"thread_id": "desk", "checkpoint_id": id}}, parent_config=parent)


def prepare(monkeypatch, messages, *, older=None, own=None):
    head = snapshot(messages, parent=older.config if older else None)
    accessor = SimpleNamespace(aget=AsyncMock(side_effect=[head, older]))
    build = AsyncMock(return_value=(accessor, {}))
    monkeypatch.setattr(thread_runs, "build_thread_checkpoint_state_accessor", build)
    if own:
        monkeypatch.setattr(thread_runs, "require_own_turn", own)
    request = SimpleNamespace()
    result = asyncio.run(call_unwrapped(thread_runs.prepare_resend, "desk", thread_runs.ResendRequest(message_id="failed"), request))
    build.assert_awaited_once_with(request, thread_id="desk")
    return result


def test_only_original_conversation_fields_even_after_tools_and_later_turns(monkeypatch):
    source = human(files=[{**FILE, "extra": "skip"}], knowledge_scope=SCOPE, other="skip")
    messages = [
        source,
        AIMessage(content="", tool_calls=[{"id": "c", "name": "lookup", "args": {}}]),
        ToolMessage(content="result", tool_call_id="c"),
        failure(),
        HumanMessage(content="another"),
        AIMessage(content="done"),
    ]
    own = AsyncMock()
    available = AsyncMock(return_value={"note.txt": (4, FILE["path"])})
    monkeypatch.setattr(thread_runs, "_current_uploads", available)
    answer = prepare(monkeypatch, messages, own=own)
    assert answer.model_dump() == {"text": "show me", "files": [FILE], "knowledge_scope": SCOPE}
    assert own.await_args.args[1:] == ("desk", source)
    assert source.content == "injected block"
    assert len(messages) == 6


def test_compacted_message_is_read_from_its_parent_with_explicit_null_scope(monkeypatch):
    older = snapshot([human(), failure()], "previous")
    answer = prepare(monkeypatch, [HumanMessage(name="summary", content="compacted")], older=older)
    assert answer.model_dump() == {"text": "show me", "files": [], "knowledge_scope": None}


@pytest.mark.parametrize(
    "history",
    [
        [human(), failure(), HumanMessage(content="again", additional_kwargs={"resend_of": "failed"})],
        [human(), failure(), human(), failure("other")],
        [human(), failure(error_reason="rejected_request", error_model="Default")],
        [human(), AIMessage(id="failed", content="done")],
        [human(), failure(hide_from_ui=True)],
        [human(), human(hide_from_ui=True), failure()],
        [human(shared_history=True), failure()],
        [human(shared_history={}), failure()],
        [human(deerflow_imported_history="share"), failure()],
        [human(), failure(shared_history={"publication_id": "copied"})],
        [human(deerflow_scheduled_origin={"name": "Meeting"}), failure()],
        [human(knowledge_scope={"mode": "unknown"}), failure()],
        [failure()],
    ],
)
def test_cannot_reuse_hidden_stale_or_malformed_turns(monkeypatch, history):
    with pytest.raises(HTTPException) as caught:
        prepare(monkeypatch, history)
    assert caught.value.status_code in (404, 409)


@pytest.mark.parametrize("thread,namespace", [("elsewhere", ""), ("desk", "other")])
def test_bad_parent_links_are_never_followed(monkeypatch, thread, namespace):
    older = snapshot([human(), failure()], "previous")
    older.config["configurable"].update(thread_id=thread, checkpoint_ns=namespace)
    with pytest.raises(HTTPException) as caught:
        prepare(monkeypatch, [HumanMessage(name="summary", content="history")], older=older)
    assert caught.value.status_code == 404


@pytest.mark.parametrize("change", [{"size": 3}, {"status": "uploading"}, {"path": "/etc/note.txt"}, {"filename": "../note.txt"}, {"size": True}])
def test_does_not_resend_a_partial_or_changed_attachment_set(monkeypatch, change):
    monkeypatch.setattr(thread_runs, "_current_uploads", AsyncMock(return_value={"note.txt": (4, FILE["path"])}))
    with pytest.raises(HTTPException) as caught:
        prepare(monkeypatch, [human(files=[FILE, {**FILE, **change}]), failure()])
    assert caught.value.status_code == 409


def test_sender_check_precedes_file_lookup(monkeypatch):
    with pytest.raises(HTTPException) as caught:
        prepare(monkeypatch, [human(files=[FILE]), failure()], own=AsyncMock(side_effect=HTTPException(403)))
    assert caught.value.status_code == 403


def test_conversation_check_precedes_history_lookup(monkeypatch):
    app = make_authed_test_app(owner_check_passes=False)
    app.include_router(thread_runs.router)
    builder = AsyncMock()
    monkeypatch.setattr(thread_runs, "build_thread_checkpoint_state_accessor", builder)
    with TestClient(app) as client:
        response = client.post("/api/threads/desk/runs/resend/prepare", json={"message_id": "failed"})
    assert response.status_code == 404
    builder.assert_not_awaited()


def test_return_file_metadata_only_while_accessible(monkeypatch):
    from app.gateway.routers import uploads

    app = make_authed_test_app()
    app.include_router(thread_runs.router)
    head = snapshot([human(files=[FILE]), failure()])
    accessor = SimpleNamespace(aget=AsyncMock(return_value=head))
    monkeypatch.setattr(thread_runs, "build_thread_checkpoint_state_accessor", AsyncMock(return_value=(accessor, {})))
    original = SimpleNamespace(filename="note.txt", virtual_path=FILE["path"], size=4)
    listing = AsyncMock(side_effect=[SimpleNamespace(files=[original]), SimpleNamespace(files=[])])
    monkeypatch.setattr(uploads, "list_uploaded_files", listing)
    with TestClient(app) as client:
        path = "/api/threads/desk/runs/resend/prepare"
        response = client.post(path, json={"message_id": "failed"})
        assert response.status_code == 200
        assert response.json() == {"text": "show me", "files": [FILE], "knowledge_scope": None}
        assert client.post(path, json={"message_id": "failed"}).status_code == 409
    assert listing.await_args.args[0] == "desk"


def test_memory_never_learns_from_failure_notices():
    from deerflow.utils.messages import own_messages_for_memory

    answer = AIMessage(content="yes")
    assert own_messages_for_memory([human(), failure(), answer]) == [human(), answer]


@pytest.mark.parametrize("change", [{"files": []}, {"knowledge_scope": {"version": 1, "mode": "all"}}, {"resend_of": ""}])
def test_admission_does_not_accept_substitutions(monkeypatch, change):
    from app.gateway.services import _resend_scope

    source = thread_runs.ResendInput(text="show me", files=[FILE], knowledge_scope=SCOPE)
    monkeypatch.setattr(thread_runs, "prepare_resend", AsyncMock(return_value=source))
    data = {"resend_of": "failed", "files": [FILE], "knowledge_scope": SCOPE, **change}
    with pytest.raises(HTTPException) as caught:
        asyncio.run(_resend_scope(SimpleNamespace(), "desk", HumanMessage(content=source.text, additional_kwargs=data)))
    assert caught.value.status_code in (409, 422)


def test_notices_are_omitted_from_secondary_prompts_too():
    from deerflow.agents.middlewares.summarization_middleware import DeerFlowSummarizationMiddleware
    from deerflow.agents.middlewares.title_middleware import TitleMiddleware

    title = TitleMiddleware.__new__(TitleMiddleware)
    assert title._final_assistant_text(failure()) == ""
    assert title._final_assistant_text(failure().model_dump()) == ""
    summary = DeerFlowSummarizationMiddleware.__new__(DeerFlowSummarizationMiddleware)
    summary._app_config = None
    text = summary._summary_source_text([HumanMessage(content="first"), failure(), HumanMessage(content="next")])
    assert "first" in text and "next" in text
    assert "unavailable" not in text


@pytest.fixture
def loopback_only(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    resolve = socket.getaddrinfo

    def local_address(host, *args, **kwargs):
        if host != "127.0.0.1":
            raise PermissionError("Expected a local server")
        return resolve(host, *args, **kwargs)

    def restricted(connect):
        def local_connect(sock, address):
            if address[0] != "127.0.0.1":
                raise PermissionError("Expected a local server")
            return connect(sock, address)

        return local_connect

    monkeypatch.setattr(socket, "getaddrinfo", local_address)
    monkeypatch.setattr(socket.socket, "connect", restricted(socket.socket.connect))
    monkeypatch.setattr(socket.socket, "connect_ex", restricted(socket.socket.connect_ex))


def test_local_server_guard(loopback_only):
    with pytest.raises(PermissionError):
        socket.getaddrinfo("remote.invalid", 443)
    with socket.socket() as sock:
        for operation in (sock.connect, sock.connect_ex):
            with pytest.raises(PermissionError):
                operation(("192.0.2.1", 443))


@pytest.mark.parametrize("client", ["openai", "deepseek", "mimo", "minimax", "stepfun", "anthropic", "google"])
def test_clients_keep_both_inputs_without_an_intervening_answer(client, loopback_only):
    from langchain_anthropic import ChatAnthropic
    from langchain_google_genai import ChatGoogleGenerativeAI
    from langchain_openai import ChatOpenAI
    from support.model_provider_stand_in import ANSWER, ModelProviderStandIn

    from deerflow.models.patched_deepseek import PatchedChatDeepSeek
    from deerflow.models.patched_mimo import PatchedChatMiMo
    from deerflow.models.patched_minimax import PatchedChatMiniMax
    from deerflow.models.patched_stepfun import PatchedChatStepFun

    clients = {"openai": ChatOpenAI, "deepseek": PatchedChatDeepSeek, "mimo": PatchedChatMiMo, "minimax": PatchedChatMiniMax, "stepfun": PatchedChatStepFun, "anthropic": ChatAnthropic, "google": ChatGoogleGenerativeAI}
    with ModelProviderStandIn() as provider:
        base = provider.base_url()
        if client in ("anthropic", "google"):
            base = base.removesuffix("/v1")
        endpoint = {"api_base" if client == "deepseek" else "base_url": base}
        model = clients[client](api_key="local-only", model="example-model", max_retries=0, timeout=5, **endpoint)
        result = model.invoke([HumanMessage(content="morning"), HumanMessage(content="evening")])
        assert ANSWER in str(result.content)
        assert len(provider.calls) == 1
        body = provider.calls[0].body
        inputs = body["contents" if client == "google" else "messages"]
        assert all(item["role"] == "user" for item in inputs)
        assert str(inputs).index("morning") < str(inputs).index("evening")


@pytest.mark.parametrize(("sent", "kept"), [("garden", "garden"), (["garden"], None), ("", None)])
def test_the_row_the_message_answered_goes_with_it(monkeypatch, sent, kept):
    assert prepare(monkeypatch, [human(starter=sent), failure()]).starter == kept

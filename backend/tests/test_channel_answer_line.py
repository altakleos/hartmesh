"""Channel replies built from scoped, structured run evidence."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from langgraph_sdk.client import LangGraphClient

from app.channels.manager import ChannelManager
from app.channels.message_bus import InboundMessage, MessageBus
from app.channels.store import JsonChannelStore
from deerflow.models.call_failures import RUN_ERROR_TYPE


@pytest.mark.asyncio
async def test_wait_identifies_the_admitted_run_when_it_fails(monkeypatch):
    from _router_auth_helpers import make_authed_test_app
    from support.run_start import reporting_reuse

    from app.gateway.routers import thread_runs
    from deerflow.runtime import DisconnectMode, RunRecord, RunStatus
    from deerflow.runtime.stream_bridge.memory import MemoryStreamBridge

    record = RunRecord(run_id="r", thread_id="t", assistant_id=None, status=RunStatus.error, error="failed", on_disconnect=DisconnectMode.continue_)
    monkeypatch.setattr(thread_runs, "start_run_reporting_reuse", reporting_reuse(AsyncMock(return_value=record)))
    app = make_authed_test_app()
    app.include_router(thread_runs.router)
    app.state.stream_bridge = MemoryStreamBridge()
    app.state.run_manager = SimpleNamespace(get=AsyncMock(return_value=record))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api") as http:
        response = await http.post("/threads/t/runs/wait", json={"assistant_id": "lead_agent", "input": {"messages": []}})
    assert response.status_code == 200
    assert response.headers["Content-Location"] == "/api/threads/t/runs/r"
    assert response.json()["status"] == "error"


@pytest.mark.asyncio
async def test_no_bound_owner_never_gets_settings_copy(monkeypatch):
    from app.channels.model_sentences import model_error
    from app.telegram_bots import authority

    admin = AsyncMock(return_value=True)
    monkeypatch.setattr(authority, "is_administrator", admin)
    assert await model_error("error.no_model", "zh-CN", None) == "这里尚未设置 AI 模型。请联系管理员。"
    admin.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("channel", ["slack", "telegram", "feishu", "wecom", "buzz"])
@pytest.mark.parametrize(
    "kind,expected",
    [
        ("other_model", "Blue could not answer, so Green did.\nFinal"),
        ("after_children", "Blue could not answer, so Green did.\nFinal"),
        ("no_longer_offered", "Blue is no longer offered here, so Green answered.\nFinal"),
        ("subtask", "Final"),
        ("none", "Final"),
        ("rejected_request", "Blue did not accept this message. Change it, choose another model, or send /new to start a new one."),
        ("key_refused", "No AI model can answer right now. Your message is kept here. Ask an administrator."),
        ("limit_reached", "现在没有 AI 模型可以回答。你的消息已保留在这里。请在 Example 网页版中打开“AI 模型”查看原因。"),
        ("no_model", "No AI model is set up here yet. Open AI models in Example on the web."),
        ("values_limit_reached", "现在没有 AI 模型可以回答。你的消息已保留在这里。请在 Example 网页版中打开“AI 模型”查看原因。"),
        ("values_rejected_request", "Blue 没有接受这条消息。请修改消息、选择其他模型，或发送 /new 开始新的对话。"),
        ("values_previous", "Blue could not answer, so Green did.\nFinal"),
    ],
)
async def test_sdk_run_reply(monkeypatch, tmp_path, channel, kind, expected):
    from app.telegram_bots import authority

    streaming = channel != "slack"
    values = kind.startswith("values_")
    kind = kind.removeprefix("values_")
    admin = kind in {"limit_reached", "no_model"} or values
    locale = "zh-CN" if kind == "limit_reached" or values and kind != "previous" else "en-US"
    monkeypatch.setattr(authority, "is_administrator", AsyncMock(return_value=admin))
    monkeypatch.setattr("app.channels.brand.channel_product", lambda: "Example")
    bus = MessageBus()
    manager = ChannelManager(bus=bus, store=JsonChannelStore(path=tmp_path / "channels.json"))
    monkeypatch.setattr(type(manager._reply_locale), "locale_for", AsyncMock(return_value=locale))
    outbound = []

    async def capture(message):
        outbound.append(message)

    bus.subscribe_outbound(capture)
    msg = InboundMessage(channel_name=channel, chat_id="chat", user_id="user", owner_user_id="owner", text="Hi")
    failed = kind in {"key_refused", "limit_reached", "rejected_request"}
    reads = []

    def answer(request):
        if request.url.path.endswith("/runs/exact"):
            return httpx.Response(200, json={"run_id": "exact", "status": "success"})
        if request.method == "GET":
            reads.append(request.url.path)
            if request.url.params["event_types"] != ("run.error" if failed else "llm.stand_in"):
                return httpx.Response(200, json=[])
            if kind == "after_children" and not request.url.params.get("after_seq"):
                return httpx.Response(200, json=[{"seq": i, "event_type": "llm.stand_in", "metadata": {"task_id": "child"}, "content": {}} for i in range(1, 65)])
            if failed:
                row = {"seq": 1, "event_type": "run.error", "metadata": {"model": "Blue", "error_type": RUN_ERROR_TYPE}, "content": kind}
            else:
                line = {"kind": "other_model" if kind in {"subtask", "after_children", "previous"} else kind, "asked": "Blue", "answered": "Green"}
                row = {"seq": 65, "event_type": "llm.stand_in", "metadata": {"task_id": "child"} if kind == "subtask" else {}, "content": {"line": line}}
            return httpx.Response(200, json=[] if kind == "none" else [row])
        if kind == "no_model":
            return httpx.Response(409, json={"detail": {"code": kind, "message": "server only"}})
        headers = {"Content-Location": "/api/threads/thread/runs/exact"}
        if streaming:
            first = 'event: messages-tuple\ndata: [{"type":"AIMessageChunk","id":"first","content":"Partial"},{}]\n\n'
            last = 'event: error\ndata: {"message":"server only"}\n\n' if failed else 'event: values\ndata: {"messages":[{"type":"ai","id":"second","content":"Final"}]}\n\n'
            if values:
                marks = dict(deerflow_error_fallback=True, error_type="model_failure", error_model="Blue", error_reason=kind if failed else "limit_reached")
                user = {"type": "human", "content": "Hi"}
                messages = [user, {"type": "ai", "content": "Untranslated", "additional_kwargs": marks}]
                if kind == "previous":
                    messages.extend([user, {"type": "ai", "content": "Final"}])
                last = "event: values\ndata: " + json.dumps({"messages": messages}) + "\n\n"
            return httpx.Response(200, text=first + last + "event: end\ndata: null\n\n", headers={**headers, "Content-Type": "text/event-stream"})
        result = {"__error__": {"error": "Failed", "message": "server only"}} if failed else {"messages": [{"type": "ai", "content": "Final"}]}
        return httpx.Response(200, json=result, headers=headers)

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer), base_url="http://test/api") as http:
        await manager._handle_chat_on_thread(LangGraphClient(http), msg, "thread", storage_user_id="owner")
    assert [item.text for item in outbound if item.is_final] == [expected]
    assert reads == ["/api/threads/thread/runs/exact/events"] * (0 if kind == "no_model" else 2 if kind == "after_children" else 1)
    if streaming and kind != "no_model":
        assert "Partial" in outbound[0].text
        if values and failed:
            assert not outbound[-1].attachments and not outbound[-1].artifacts


@pytest.mark.parametrize("length", [200, 201, 255, 256])
def test_rejection_label_bound(length):
    from app.channels.run_errors import classify_model_failure

    label = "Z" * length
    row = {"seq": 1, "event_type": "run.error", "metadata": {"model": label, "error_type": RUN_ERROR_TYPE}, "content": "rejected_request"}
    assert classify_model_failure([row]) == (("rejected_request", label) if length <= 255 else None)


@pytest.mark.asyncio
@pytest.mark.parametrize("key,retry", [("error.model_unanswered", True), ("error.model_rejected", False), ("error.no_model", False)])
async def test_turn_outcome_retry_keyboard(key, retry):
    from app.telegram_bots.turns import ChatTurns

    plan = AsyncMock()
    turns = SimpleNamespace(
        services=SimpleNamespace(outbox=SimpleNamespace(plan_publication_outcome=plan), callbacks=None),
        _button=lambda *_: ["retry"],
        _source=AsyncMock(return_value={"key": key, "values": {}}),
        _guard=lambda _: None,
    )
    turn = SimpleNamespace(link=SimpleNamespace(agent_kind="ordinary"), record=SimpleNamespace(publication_id="id"))
    await ChatTurns._publication_outcome(turns, turn, key)
    assert plan.await_args.kwargs["keyboard"] == (["retry"] if retry else ())


@pytest.mark.asyncio
async def test_render_checks_current_binding_role(monkeypatch):
    from app.telegram_bots import authority
    from app.telegram_bots.adapter import TelegramBotChannel

    admin = AsyncMock(side_effect=[True, False])
    monkeypatch.setattr(authority, "is_administrator", admin)
    settings = SimpleNamespace(get=AsyncMock(return_value=SimpleNamespace(locale="en")))
    channel = SimpleNamespace(_services=SimpleNamespace(settings=settings, product_name="Example"))
    link = SimpleNamespace(agent_kind="ordinary", owner_user_id="owner", binding_generation=1)
    source = {"key": "error.model_unanswered", "values": {}}
    assert "Open AI models in Example" in await TelegramBotChannel._render_source(channel, link, source)
    assert "Ask an administrator." in await TelegramBotChannel._render_source(channel, link, source)
    assert [call.args for call in admin.await_args_list] == [("owner",), ("owner",)]


@pytest.mark.asyncio
async def test_missing_reply_target_sends_only_final():
    from app.channels.feishu import FeishuChannel
    from app.channels.message_bus import OutboundMessage
    from app.channels.wecom import WeComChannel

    feishu = FeishuChannel(MessageBus(), config={})
    feishu._create_card = AsyncMock()
    wecom = WeComChannel(MessageBus(), config={})
    wecom._ws_client = AsyncMock()
    for final in [False, True]:
        msg = OutboundMessage(channel_name="wecom", chat_id="1", thread_id="thread", text="answer" if final else "partial", is_final=final)
        await wecom.send(msg)
        msg.channel_name = "feishu"
        await feishu._send_card_message(msg)
    feishu._create_card.assert_awaited_once_with("1", "answer")
    wecom._ws_client.send_message.assert_awaited_once()
    assert "partial" not in str(wecom._ws_client.send_message.await_args)


@pytest.mark.asyncio
async def test_buzz_partial_fits_one_target_and_reused_id_starts_clean(tmp_path):
    from app.channels.buzz import EDIT_MAX_BYTES

    bus = MessageBus()
    manager = ChannelManager(bus=bus, store=JsonChannelStore(path=tmp_path / "channels.json"))
    outbound = []

    async def capture(message):
        outbound.append(message)

    async def stream(*args, **kwargs):
        assert "custom" in kwargs["stream_mode"]
        for text in ["warmup", "x" * EDIT_MAX_BYTES, None, "new answer"]:
            if text is None:
                yield SimpleNamespace(event="custom", data={"type": "llm.withdrawn", "withdrawn": ["same-id"]})
            else:
                yield SimpleNamespace(event="messages-tuple", data=[{"type": "AIMessageChunk", "id": "same-id", "content": text}, {}])
        yield SimpleNamespace(event="end", data=None)

    bus.subscribe_outbound(capture)
    msg = InboundMessage(channel_name="buzz", chat_id="1", user_id="user", text="Hi")
    await manager._handle_streaming_chat(SimpleNamespace(runs=SimpleNamespace(stream=stream)), msg, "thread", "lead_agent", {}, {}, {"role": "user", "content": "Hi"})
    assert outbound[0].text.startswith("warmup")
    assert all(len(item.text.encode()) <= EDIT_MAX_BYTES for item in outbound)
    assert outbound[-1].text == "new answer"

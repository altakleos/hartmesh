"""A bot conversation spanning an approval in a browser and a later Telegram update."""

import asyncio
import json
import secrets

import httpx
import pytest
import test_telegram_turn_composition as turns
from _service_question_gateway import answer_body
from _telegram_bot_test_support import update_payload
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from sqlalchemy import select
from telegram import Update
from test_telegram_turn_composition import _supervisor_logging as _supervisor_logging
from test_telegram_turn_composition import capture_environment as capture_environment
from test_telegram_turn_composition import output_store as output_store

from app.gateway.auth import config
from app.gateway.auth.jwt import create_access_token
from app.gateway.csrf_middleware import generate_csrf_token
from app.gateway.routers import service_questions
from app.telegram_bots.split import visible_text
from deerflow.agents.middlewares import service_question_middleware
from deerflow.mcp.remote_calls import replaying
from deerflow.mcp.service_questions import Choice, ServiceAsksFirst, ServiceForm
from deerflow.persistence.service_questions import ServiceQuestionRepository
from deerflow.persistence.service_questions.model import ServiceQuestionRow
from deerflow.persistence.telegram_bots.model import TelegramOutboxRow

BASE = "https://panel.example.test"
WEB_RESULT = "The record is filed."
FOLLOW_UP = "What number did it get?"


class Filing:
    def __init__(self):
        self.history = []
        self.submitted = []

        @tool
        async def file_record() -> str:
            """Submit a new record."""
            if replay := replaying.get():
                self.submitted.append((replay.state, replay.responses))
                return "Record 417"
            form = ServiceForm("approval", "decision", "Private title", "File this record?", (Choice("ALLOW", "File once", "once"), Choice("DENY", "Cancel", "decline")))
            raise ServiceAsksFirst(form, "private-state", "file_record", "ledger", vendor="Ledger")

        file_record.metadata = {service_question_middleware.TARGET_KEY: {"server": "ledger", "tool": file_record.name}}
        self.tool = file_record
        self.responses = [AIMessage("", tool_calls=[{"id": "filing", "name": file_record.name, "args": {}}]), AIMessage(WEB_RESULT), AIMessage("Number 417.")]

    async def finish(self, env):
        await asyncio.wait_for(env.first.done.wait(), 20)
        thread = env.record.scope.thread_id
        product = env.supervisor.product_name
        first = await _deliver(env, 501)
        assert visible_text(first["text"]) == f"Ledger asks you to approve this first. Telegram can't show Ledger's question: answer it in the conversation in {product}."
        assert first["reply_markup"]["inline_keyboard"] == [[{"text": "Open in " + product, "url": f"{BASE}/workspace/chats/{thread}"}]]
        assert not await env.supervisor.outbox.list_human_inputs(env.link, topic=None)

        await _answer(env.supervisor.app, f"/api/threads/{thread}")
        assert self.submitted == [("private-state", {"approval": {"action": "accept", "content": {"decision": "ALLOW"}}})]
        async with env.e.sf() as reader:
            replies = await reader.scalars(select(TelegramOutboxRow.dedupe_key).where(TelegramOutboxRow.link_id == env.link.id, TelegramOutboxRow.dedupe_key.like("reply:%")))
            assert replies.all() == ["reply:" + env.record.turn_id]

        env.boot.normal.enqueue("sendChatAction")
        env.boot.normal.enqueue("sendMessageDraft")
        incoming = update_payload(1702, message_id=712, account=env.link.telegram_user_id, text=FOLLOW_UP)
        assert await env.channel.handle_update(Update.de_json(incoming, env.channel.bot))
        next_turn = next(iter(env.supervisor.turns._turns.values()))
        await asyncio.wait_for(next_turn.done.wait(), 20)
        assert next_turn.record.scope.thread_id == thread
        assert len(self.history) == 3
        assert self.history[1][-1].type == "tool" and json.loads(self.history[1][-1].text)["content"] == "Record 417"
        assert self.history[2][-2].type == "ai" and self.history[2][-2].text == WEB_RESULT
        assert FOLLOW_UP in self.history[2][-1].text
        last = await _deliver(env, 502)
        assert visible_text(last["text"]) == "Number 417."
        assert last["reply_parameters"]["message_id"] == 712
        assert len([call for call in env.boot.normal.calls if call.endpoint == "sendMessage"]) == 2


async def _deliver(env, message_id):
    sent = {"message_id": message_id, "date": 1_893_456_000, "chat": {"id": env.link.chat_id, "type": "private"}, "text": "Delivered"}
    env.boot.normal.enqueue("sendMessage", result=sent)
    env.boot.clock.advance(2)
    await env.supervisor.sender.tick()
    await env.supervisor.sender.drain()
    return [call.parameters for call in env.boot.normal.calls if call.endpoint == "sendMessage"][-1]


async def _answer(app, path):
    csrf = generate_csrf_token()
    cookies = {"access_token": create_access_token(turns.OWNER), "csrf_token": csrf}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE, cookies=cookies, headers={"X-CSRF-Token": csrf}) as browser:
        state = (await browser.get(path + "/state")).raise_for_status().json()
        request = state["values"]["messages"][-1]["artifact"]["human_input"]
        assert request["source"] == "service_question"
        route = path + "/service-questions/" + request["request_id"]
        question = (await browser.get(route)).raise_for_status().json()
        assert question["state"] == "open" and question["message"] == "File this record?"
        body = answer_body(request["request_id"], question["choices"][0]["value"])
        result = (await browser.post(path + "/runs/wait", json=body)).raise_for_status().json()
        assert result["messages"][-1]["content"] == WEB_RESULT
        assert (await browser.get(route)).raise_for_status().json()["state"] == "answered"


@pytest.mark.asyncio
async def test_browser_approval_stays_in_history_without_an_extra_bot_reply(capture_environment, monkeypatch, tmp_path):
    e = capture_environment
    async with e.engine.begin() as connection:
        await connection.run_sync(ServiceQuestionRow.__table__.create)
    monkeypatch.setattr(config, "_auth_config", config.AuthConfig(jwt_secret=secrets.token_urlsafe(32)))
    monkeypatch.setattr(service_question_middleware, "_repository", lambda: ServiceQuestionRepository(e.sf))
    monkeypatch.setattr(service_questions, "get_session_factory", lambda: e.sf)
    monkeypatch.setattr("app.telegram_bots.pages._base_url", lambda: BASE)
    await turns.test_actual_managed_turn_creates_once_and_delivers_only_verified_output(e, monkeypatch, tmp_path, "text", managed_ingress=True, service=Filing())

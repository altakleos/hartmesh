"""A synth's answer reaches its chat once, whatever of it was shown while it was being written.

A whole chat turn (``_telegram_turn_stack``) over the frames a run really publishes: a real graph,
the run's output capture and its cleaning of live pieces.
"""

import asyncio
import json
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from _telegram_compose_turn_support import _answer_every_call
from _telegram_repository_test_support import db as db  # noqa: F401
from _telegram_turn_stack import only_turn, restart, send, stack
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from sqlalchemy import select
from test_telegram_publication_observation import output_projection
from test_telegram_supervisor import _supervisor_logging as _supervisor_logging  # noqa: F401

from app.telegram_bots.model_source import ModelSource
from app.telegram_bots.producer import OutboxSender
from app.telegram_bots.progress import WithdrawnPreview
from app.telegram_bots.streaming import LivePresentation
from deerflow.agent_instances.thinking_view import LiveThinking
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.telegram_bots.model import TelegramOutboxRow
from deerflow.runtime.events.store.db import DbRunEventStore
from deerflow.runtime.journal import RunJournal
from deerflow.runtime.runs.output import canonical_text_digest
from deerflow.runtime.runs.output_capture import OutputCaptureObserver
from deerflow.runtime.runs.schemas import RunStatus
from deerflow.runtime.runs.worker import _publish_stream_item
from deerflow.runtime.user_context import reset_current_user, set_current_user

ANSWER = "The answer."
#: ``(what the model sent, whether a part of it that was shown has to be taken back)``
CASES = {
    "space-after": ("<think>quince</think> The answer.\n\n", False),
    "space-before": ("\n\n The answer. <think>quince</think>", False),
    "no-opening-tag": ("quince weighed \n</think>\n\n The answer.", True),
    "blank-lines": ("\n\nThe answer.", False),
}


async def run_frames(record, raw, sessions):
    """What a synth's run publishes for a model that sends ``raw``, and the receipt of its answer."""
    scope = record.scope
    root, publication = uuid4(), record.publication_id
    human = HumanMessage("Please review the guide", id="synthetic-human", additional_kwargs={"channel_turn_id": publication})
    capture = OutputCaptureObserver(owner_user_id=scope.owner_user_id, thread_id=scope.thread_id, run_id="coordinator-run", publication_id=publication, hide_thinking=True)
    capture.begin_epoch(root, {"messages": [human]}, pre_existing_ids=set())
    journal = RunJournal("coordinator-run", scope.thread_id, DbRunEventStore(sessions), output_capture=capture)
    model = GenericFakeChatModel(messages=iter([AIMessage(raw, id="synthetic-assistant")]))

    async def node(state, config):
        return {"messages": [await model.ainvoke(state["messages"], config)]}

    builder = StateGraph(MessagesState)
    builder.add_node("model", node)
    builder.add_edge(START, "model")
    builder.add_edge("model", END)
    frames = []

    async def publish(run_id, event, data):
        frames.append((event, deepcopy(data)))

    thinking = LiveThinking()
    token = set_current_user(SimpleNamespace(id=scope.owner_user_id))
    try:
        async for mode, chunk in builder.compile().astream({"messages": [human]}, config={"run_id": root, "callbacks": [journal], "tags": ["lead_agent"]}, stream_mode=["messages"]):
            await _publish_stream_item(bridge=SimpleNamespace(publish=publish), run_id="coordinator-run", mode=mode, chunk=chunk, namespace=(), file_tool_chunk_batcher=None, subagent_events=None, output_capture=capture, thinking=thinking)
        await journal.quiesce_output_capture(flush=True)
        receipt = capture.receipt(status=RunStatus.success, cancelled=False)
    finally:
        await journal.close(flush=False)
        reset_current_user(token)
    return frames, receipt


def event_stream(frames, first=1):
    return "".join(f"id: {number}-0\nevent: {event}\ndata: {json.dumps(data)}\n\n" for number, (event, data) in enumerate(frames, first)).encode()


class Turn:
    """One chat turn whose run streams ``raw``, held before the end of its answer until released."""

    def __init__(self, db, monkeypatch, tmp_path, raw, mode, *, held):
        self.db, self.monkeypatch, self.tmp_path, self.raw, self.mode = db, monkeypatch, tmp_path, raw, mode
        self.release = asyncio.Event()
        #: How many pieces arrive before the stream waits; ``None`` sends all at once.
        self.held = held
        self.frames = None
        #: Set once the live preview has acted on a withdrawal.
        self.taken = asyncio.Event()
        #: How often the run's stream was opened.
        self.joins = 0

    async def until(self, condition, *, flush=True):
        """Let the turn go on until ``condition`` holds."""
        async with asyncio.timeout(60):
            while not condition():
                await self.advance(flush=flush)

    async def __aenter__(self):
        s = self.s = await stack(self.db, self.monkeypatch, self.tmp_path, live_presentation=True)
        s.services.config = s.services.config.model_copy(update={"streaming": self.mode})
        s.services.model_source = ModelSource(read_output=s.services.publications.read_output)
        _answer_every_call(s.e.request, self.monkeypatch)
        self.keep_the_chat()
        preview = LivePresentation.preview

        async def watched(presentation, value):
            await preview(presentation, value)
            if type(value) is WithdrawnPreview:
                self.taken.set()

        self.monkeypatch.setattr(LivePresentation, "preview", watched)

        async def deliver(**kwargs):
            return await s.e.channel.send_part(**{key: value for key, value in kwargs.items() if key != "link_id"})

        self.sender = OutboxSender(s.services.outbox, run_id="thinking-preview", deliver_part=deliver, eligibility=s.e.live.authority.delivery, jitter=lambda: 0)

        async def answer(request):
            if request.url.path.endswith("/join") and self.frames is not None:
                self.joins += 1

                async def body():
                    yield event_stream(self.frames[: self.held])
                    if self.held is not None:
                        await self.release.wait()
                        yield event_stream(self.frames[self.held :], self.held + 1)

                return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=body())
            return None

        s.gateway.ahead = answer
        assert await send(s, 800, "Please review the guide")
        async with asyncio.timeout(30):
            while not (s.gateway.runs and only_turn(s) and only_turn(s).record):
                await self.advance(flush=False)
        self.record = only_turn(s).record
        async with self.db.engine.begin() as connection:
            await connection.run_sync(RunEventRow.metadata.create_all)
        frames, receipt = await run_frames(self.record, self.raw, self.db.sessions)
        assert receipt.text_sha256 == canonical_text_digest(ANSWER)
        self.frames = frames
        return self

    async def __aexit__(self, *error):
        self.release.set()
        await self.sender.stop()
        await self.s.close()

    async def advance(self, *, flush=True):
        s = self.s
        s.e.clock.advance(1)
        await self.sender.tick()
        await self.sender.drain()
        turn = only_turn(s)
        if turn:
            turn.wake.set()
            if flush and turn.presentation is not None:
                await turn.presentation.flush()
        await asyncio.sleep(0.03)

    def calls(self):
        return [call for call in self.s.e.request.calls if call.endpoint in {"sendMessage", "editMessageText", "sendMessageDraft", "deleteMessage"}]

    def shown(self, words):
        return any(words in call.parameters.get("text", "") for call in self.calls())

    def finish(self):
        self.s.gateway.finish(self.record.publication_id, output=output_projection(self.record, text=ANSWER))

    async def delivered(self):
        query = select(TelegramOutboxRow).where(TelegramOutboxRow.link_id == self.s.e.link.id, TelegramOutboxRow.dedupe_key == "reply:" + self.record.turn_id)
        async with asyncio.timeout(30):
            while True:
                await self.advance()
                async with self.db.sessions() as reader:
                    row = (await reader.scalars(query)).one_or_none()
                if row is not None and row.state == "sent":
                    break
        for _ in range(3):
            await self.advance()
        return row

    def keep_the_chat(self):
        """The messages that stand in the chat, by id; a call to a refused endpoint changes nothing."""
        self.chat, self.keyboards, self.refused, self.flooded = {}, {}, set(), []
        request = self.s.e.request
        answered = request.do_request

        async def do_request(url, method, request_data=None, **kwargs):
            endpoint = url.rsplit("/", 1)[-1]
            parameters = request_data.parameters if request_data else {}
            if endpoint in self.flooded:
                self.flooded.remove(endpoint)
                return 429, json.dumps({"ok": False, "error_code": 429, "description": "Too Many Requests: retry after 1", "parameters": {"retry_after": 1}}).encode()
            if endpoint in self.refused:
                reason = "message can't be " + ("deleted" if endpoint == "deleteMessage" else "edited")
                return 400, json.dumps({"ok": False, "error_code": 400, "description": "Bad Request: " + reason}).encode()
            status, body = await answered(url, method, request_data, **kwargs)
            if status == 200 and endpoint == "sendMessage":
                sent = json.loads(body)["result"]["message_id"]
                self.chat[sent], self.keyboards[sent] = parameters["text"], str(parameters.get("reply_markup"))
            elif status == 200 and endpoint == "editMessageText":
                edited = parameters["message_id"]
                self.chat[edited], self.keyboards[edited] = parameters["text"], str(parameters.get("reply_markup"))
            elif status == 200 and endpoint == "editMessageReplyMarkup":
                self.keyboards[parameters["message_id"]] = str(parameters.get("reply_markup"))
            elif status == 200 and endpoint == "deleteMessage":
                self.chat.pop(parameters["message_id"], None)
            return status, body

        self.monkeypatch.setattr(request, "do_request", do_request)

    def standing(self):
        return list(self.chat.values())


def assert_nothing_waits(turn):
    """No placeholder and no Stop button stands beside the answer."""
    assert not any("Thinking" in text for text in turn.standing()), turn.standing()
    assert not any("Stop" in turn.keyboards[identity] for identity in turn.chat), turn.keyboards


def assert_answered_once(turn):
    standing = turn.standing()
    assert sum(ANSWER in text for text in standing) == 1, standing
    assert not any("quince" in text for text in standing), standing


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["draft", "edit"])
@pytest.mark.parametrize("case", CASES)
async def test_the_answer_arrives_once_after_it_was_shown_being_written(db, monkeypatch, tmp_path, case, mode):
    raw, _taken_back = CASES[case]
    async with Turn(db, monkeypatch, tmp_path, raw, mode, held=None) as turn:
        async with asyncio.timeout(30):
            while not turn.shown("answer"):
                await turn.advance()
                if CASES[case][1]:  # What has to be taken back may never have been sent.
                    break
        turn.finish()
        await turn.delivered()
        assert_answered_once(turn)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["draft", "edit"])
async def test_thinking_already_shown_is_taken_back_when_the_answer_turns_out_to_start_later(db, monkeypatch, tmp_path, mode):
    raw, _ = CASES["no-opening-tag"]
    async with Turn(db, monkeypatch, tmp_path, raw, mode, held=3) as turn:
        await shows_the_thinking(turn)
        turn.release.set()
        await turn.until(turn.taken.is_set)
        turn.finish()
        await turn.delivered()
        assert_answered_once(turn)
        if mode == "edit":
            assert any(call.endpoint == "deleteMessage" for call in turn.calls())


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES)
async def test_a_restart_after_the_preview_still_delivers_the_answer_once(db, monkeypatch, tmp_path, case):
    raw, _ = CASES[case]
    async with Turn(db, monkeypatch, tmp_path, raw, "draft", held=None) as turn:
        for _ in range(5):
            await turn.advance()
        recovery = await restart(turn.s)
        turn.s.services.model_source = ModelSource(read_output=turn.s.services.publications.read_output)
        turn.finish()
        try:
            await recovery.tick()
            await turn.delivered()
            await recovery.tick()
            await turn.advance()
        finally:
            await recovery.stop()
        replies = [call.parameters["text"] for call in turn.calls() if call.endpoint == "sendMessage" and ANSWER in call.parameters.get("text", "")]
        assert len(replies) == 1, replies


async def shows_the_thinking(turn):
    await turn.until(lambda: turn.shown("quince"))  # Nothing tells yet that this is thinking.


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["draft", "edit"])
async def test_a_run_that_ends_before_the_stream_has_caught_up_still_takes_its_preview_back(db, monkeypatch, tmp_path, mode):
    raw, _ = CASES["no-opening-tag"]
    async with Turn(db, monkeypatch, tmp_path, raw, mode, held=3) as turn:
        await shows_the_thinking(turn)
        presentation = only_turn(turn.s).presentation
        turn.finish()
        await turn.until(lambda: presentation.closed)
        turn.release.set()
        await turn.delivered()
        await turn.until(turn.taken.is_set)
        assert_answered_once(turn)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["draft", "edit"])
async def test_what_follows_the_withdrawal_does_not_show_the_thinking_again(db, monkeypatch, tmp_path, mode):
    async with Turn(db, monkeypatch, tmp_path, "quince weighed </think> The answer.", mode, held=0) as turn:
        turn.held = next(number for number, (event, _) in enumerate(turn.frames, 1) if event == "custom")
        await turn.until(turn.taken.is_set)
        # Until here the words could be sent: nothing told yet that they were thinking.
        before, opened = len(turn.calls()), turn.joins
        turn.release.set()
        await turn.until(lambda: turn.joins > opened)  # Every frame of the held stream has been read.
        for _ in range(3):
            await turn.advance()
        later = [call.parameters.get("text", "") for call in turn.calls()[before:]]
        assert not any("quince" in text for text in later), later
        turn.finish()
        await turn.delivered()
        assert_answered_once(turn)


@pytest.mark.asyncio
async def test_a_preview_telegram_will_not_delete_leaves_no_placeholder_behind(db, monkeypatch, tmp_path):
    raw, _ = CASES["no-opening-tag"]
    async with Turn(db, monkeypatch, tmp_path, raw, "edit", held=3) as turn:
        await shows_the_thinking(turn)
        turn.refused = {"deleteMessage"}
        turn.release.set()
        await turn.until(turn.taken.is_set)
        [kept] = [identity for identity, text in turn.chat.items() if "Thinking" in text]
        assert "h1:" in turn.keyboards[kept], turn.keyboards  # It can still be stopped from.
        turn.finish()
        await turn.delivered()
        assert_answered_once(turn)
        assert_nothing_waits(turn)


@pytest.mark.asyncio
async def test_a_preview_telegram_would_not_change_is_taken_back_when_the_preview_closes(db, monkeypatch, tmp_path):
    raw, _ = CASES["no-opening-tag"]
    async with Turn(db, monkeypatch, tmp_path, raw, "edit", held=3) as turn:
        await shows_the_thinking(turn)
        turn.refused = {"deleteMessage", "editMessageText"}
        turn.release.set()
        await turn.until(turn.taken.is_set)
        assert any("quince" in text for text in turn.standing())
        turn.refused = set()
        turn.finish()
        await turn.delivered()
        assert_answered_once(turn)


@pytest.mark.asyncio
async def test_an_earlier_part_of_a_long_preview_telegram_will_not_delete_holds_an_ellipsis(db, monkeypatch, tmp_path):
    # Longer than one message holds, so the preview goes on in a second one.
    raw = ("quince" * 40 + " ") * 25 + "</think> The answer."
    async with Turn(db, monkeypatch, tmp_path, raw, "edit", held=0) as turn:
        turn.held = next(number for number, (event, _) in enumerate(turn.frames, 1) if event == "custom") - 2
        await turn.until(lambda: sum("quince" in text for text in turn.standing()) == 2)
        first, _second = [identity for identity, text in turn.chat.items() if "quince" in text]
        turn.refused = {"deleteMessage"}
        turn.release.set()
        await turn.until(turn.taken.is_set)
        assert turn.chat[first] == "…", turn.chat
        turn.finish()
        await turn.delivered()
        assert_answered_once(turn)


async def ends_before_the_stream_has_caught_up(turn):
    presentation = only_turn(turn.s).presentation
    turn.finish()
    await turn.until(lambda: presentation.closed)


@pytest.mark.asyncio
async def test_a_preview_that_is_over_keeps_no_placeholder_and_no_stop_button(db, monkeypatch, tmp_path):
    raw, _ = CASES["no-opening-tag"]
    async with Turn(db, monkeypatch, tmp_path, raw, "edit", held=3) as turn:
        await shows_the_thinking(turn)
        turn.refused = {"deleteMessage"}
        await ends_before_the_stream_has_caught_up(turn)
        turn.release.set()
        await turn.delivered()
        await turn.until(turn.taken.is_set)
        assert_answered_once(turn)
        assert_nothing_waits(turn)


@pytest.mark.asyncio
async def test_what_an_ended_preview_could_not_take_back_is_tried_again_once_the_answer_is_planned(db, monkeypatch, tmp_path):
    raw, _ = CASES["no-opening-tag"]
    async with Turn(db, monkeypatch, tmp_path, raw, "edit", held=3) as turn:
        await shows_the_thinking(turn)
        await ends_before_the_stream_has_caught_up(turn)
        turn.refused = {"deleteMessage", "editMessageText"}
        presentation = only_turn(turn.s).presentation
        withdraw = presentation._withdraw

        async def then_allowed(value):
            await withdraw(value)
            turn.refused = set()

        monkeypatch.setattr(presentation, "_withdraw", then_allowed)
        turn.release.set()
        await turn.delivered()
        assert_answered_once(turn)
        assert_nothing_waits(turn)


@pytest.mark.asyncio
async def test_a_preview_given_up_on_leaves_no_placeholder_telegram_will_not_delete(db, monkeypatch, tmp_path):
    raw, _ = CASES["no-opening-tag"]
    async with Turn(db, monkeypatch, tmp_path, raw, "edit", held=3) as turn:
        await shows_the_thinking(turn)
        turn.refused = {"deleteMessage"}
        turn.release.set()
        await turn.until(turn.taken.is_set)
        await only_turn(turn.s).presentation.abandon()
        assert_nothing_waits(turn)


@pytest.mark.asyncio
async def test_a_deletion_telegram_rate_limits_is_repeated_once_the_named_seconds_have_passed(db, monkeypatch, tmp_path):
    raw, _ = CASES["no-opening-tag"]
    async with Turn(db, monkeypatch, tmp_path, raw, "edit", held=3) as turn:
        await shows_the_thinking(turn)
        [shown] = [identity for identity, text in turn.chat.items() if "quince" in text]
        turn.flooded = ["deleteMessage"]
        turn.release.set()
        # The bot waits out the rate limit on the test's clock, which only ``advance`` moves. A flush
        # in the same step would wait for that deletion to finish, so the clock would never move again.
        await turn.until(turn.taken.is_set, flush=False)
        assert not turn.flooded and shown not in turn.chat, turn.chat

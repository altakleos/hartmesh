from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from _router_auth_helpers import call_unwrapped
from fastapi import HTTPException, Response
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.base import empty_checkpoint, uuid6
from langgraph.checkpoint.memory import InMemorySaver
from support.run_start import reporting_reuse

from deerflow.runtime import DisconnectMode, RunManager, RunRecord, RunStatus
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.utils.messages import ORIGINAL_USER_CONTENT_KEY


def _checkpoint(
    checkpoint_id: str,
    messages: list[object],
    *,
    metadata: dict | None = None,
    goal: dict | None = None,
    next_tasks: tuple[str, ...] = (),
):
    channel_values = {"messages": messages}
    if goal is not None:
        channel_values["goal"] = goal
    return SimpleNamespace(
        config={
            "configurable": {
                "thread_id": "thread-1",
                "checkpoint_ns": "",
                "checkpoint_id": checkpoint_id,
                "checkpoint_map": None,
            }
        },
        checkpoint={"channel_values": channel_values},
        metadata=metadata or {},
        next=next_tasks,
    )


async def _put_memory_checkpoint(
    checkpointer: InMemorySaver,
    thread_id: str,
    messages: list[object],
    *,
    step: int,
    parent_config: dict | None = None,
    metadata: dict | None = None,
) -> dict:
    checkpoint = empty_checkpoint()
    checkpoint["id"] = str(uuid6())
    checkpoint["channel_values"] = {"messages": messages}
    checkpoint["channel_versions"] = {"messages": step}
    checkpoint_metadata = {
        "step": step,
        "source": "loop",
        "writes": {"test": {"messages": messages}},
        "parents": {},
    }
    checkpoint_metadata.update(metadata or {})
    return await checkpointer.aput(
        parent_config or {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}},
        checkpoint,
        checkpoint_metadata,
        {"messages": step},
    )


async def _collect_checkpoints(checkpointer: InMemorySaver, config: dict) -> list:
    return [checkpoint async for checkpoint in checkpointer.alist(config)]


class FakeCheckpointer:
    def __init__(self, history, *, latest=None, materialized_history=None, materialized_latest=None):
        self.history = history
        self.latest = latest
        self.materialized_history = materialized_history
        self.materialized_latest = materialized_latest
        self.alist_limits = []

    async def aget_tuple(self, config):
        checkpoint_id = config.get("configurable", {}).get("checkpoint_id")
        if checkpoint_id:
            return next((item for item in self.history if item.config["configurable"]["checkpoint_id"] == checkpoint_id), None)
        return self.latest or (self.history[0] if self.history else None)

    async def alist(self, config, limit=200):
        self.alist_limits.append(limit)
        for item in self.history[:limit]:
            yield item


def _snapshot(checkpoint_id: str, messages: list[object], *, metadata: dict | None = None):
    return SimpleNamespace(
        values={"messages": messages},
        config={
            "configurable": {
                "thread_id": "thread-1",
                "checkpoint_ns": "",
                "checkpoint_id": checkpoint_id,
                "checkpoint_map": None,
            }
        },
        metadata=metadata or {},
    )


def _human_input_response(
    value: str,
    *,
    request_id: str,
    source: str = "ask_clarification",
) -> dict:
    return {
        "version": 1,
        "kind": "human_input_response",
        "source": source,
        "request_id": request_id,
        "response_kind": "text",
        "value": value,
    }


class FakeAccessor:
    def __init__(self, checkpointer: FakeCheckpointer):
        self.checkpointer = checkpointer

    @staticmethod
    def _from_raw(checkpoint):
        return SimpleNamespace(
            values=dict(checkpoint.checkpoint.get("channel_values", {})),
            config=checkpoint.config,
            metadata=checkpoint.metadata,
            parent_config=getattr(checkpoint, "parent_config", None),
            next=getattr(checkpoint, "next", ()),
        )

    async def aget(self, config):
        materialized_latest = getattr(self.checkpointer, "materialized_latest", None)
        if materialized_latest is not None and not config.get("configurable", {}).get("checkpoint_id"):
            return materialized_latest
        raw = await self.checkpointer.aget_tuple(config)
        return self._from_raw(raw) if raw is not None else SimpleNamespace(values={}, config={}, metadata={})

    async def ahistory(self, config, *, limit=None):
        alist_limits = getattr(self.checkpointer, "alist_limits", None)
        if alist_limits is not None:
            alist_limits.append(limit)
        history = getattr(self.checkpointer, "materialized_history", None)
        if history is None:
            if hasattr(self.checkpointer, "history"):
                history = [self._from_raw(item) for item in self.checkpointer.history]
            else:
                history = [self._from_raw(item) async for item in self.checkpointer.alist(config, limit=limit)]
        return history[:limit]


@pytest.fixture(autouse=True)
def _patch_checkpoint_accessor(monkeypatch):
    from app.gateway import services
    from app.gateway.routers import thread_runs

    def build_accessor(request, *, thread_id, assistant_id=None, checkpoint_id=None):
        config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
        if checkpoint_id is not None:
            config["configurable"]["checkpoint_id"] = checkpoint_id
        return FakeAccessor(request.app.state.checkpointer), config

    async def build_thread_accessor(request, *, thread_id, checkpoint_id=None):
        return build_accessor(request, thread_id=thread_id, checkpoint_id=checkpoint_id)

    monkeypatch.setattr(services, "build_checkpoint_state_accessor", build_accessor)
    monkeypatch.setattr(thread_runs, "build_thread_checkpoint_state_accessor", build_thread_accessor)


class FakeEventStore:
    def __init__(self, rows):
        self.rows = [dict(row, seq=seq) for seq, row in enumerate(rows, 1)]

    async def list_messages(self, thread_id, *, limit=50, before_seq=None, after_seq=None, user_id=None):
        return [row for row in self.rows if before_seq is None or row["seq"] < before_seq][-limit:]


def _event_store_for_ai(
    content: str,
    *,
    message_id: str = "ai-1",
    run_id: str = "run-old",
) -> FakeEventStore:
    return FakeEventStore(
        [
            {
                "run_id": run_id,
                "event_type": "llm.ai.response",
                "category": "message",
                "content": {
                    "id": message_id,
                    "type": "ai",
                    "content": content,
                },
                "metadata": {"caller": "lead_agent"},
            }
        ]
    )


class FakeRunManager(RunManager):
    def __init__(self, records):
        super().__init__()
        self.records = records

    async def list_by_thread(self, thread_id, *, user_id=None, limit=100, raise_on_store_error=False):
        return self.records[:limit]

    async def get(self, run_id, *, user_id=None, raise_on_store_error=False):
        return next((record for record in self.records if record.run_id == run_id), None)


def _request(checkpointer, event_store, *, run_manager=None, user_id="user-1"):
    from app.gateway.auth_disabled import AUTH_SOURCE_SESSION

    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                checkpointer=checkpointer,
                run_event_store=event_store,
                run_manager=run_manager or FakeRunManager([]),
            )
        ),
        state=SimpleNamespace(user=SimpleNamespace(id=user_id), auth_source=AUTH_SOURCE_SESSION),
    )


def test_run_wait_readers_return_materialized_final_values() -> None:
    from app.gateway import services
    from app.gateway.routers import runs, thread_runs

    snapshot = SimpleNamespace(
        values={
            "messages": [
                HumanMessage(id="h1", content="question"),
                AIMessage(id="a1", content="answer"),
            ]
        },
        config={
            "configurable": {
                "thread_id": "thread-1",
                "checkpoint_ns": "",
                "checkpoint_id": "ckpt-2",
            }
        },
        parent_config={"configurable": {"checkpoint_id": "ckpt-1"}},
        metadata={"step": 2},
        next=(),
        tasks=(),
        created_at=None,
    )
    accessor = SimpleNamespace(aget=AsyncMock(return_value=snapshot))
    # A request's state, where the gate marks a synth's thread so that its hidden messages are left out.
    request = SimpleNamespace(state=SimpleNamespace())
    body = thread_runs.RunCreateRequest(
        assistant_id="lead-agent",
        config={"configurable": {"thread_id": "thread-1"}},
    )

    async def _scenario() -> tuple[dict, dict]:
        manager = RunManager()
        record = await manager.create("thread-1", "lead-agent")
        record.final_checkpoint_id = "ckpt-2"
        await manager.set_status(record.run_id, RunStatus.success)
        with (
            patch.object(thread_runs, "get_stream_bridge", return_value=object()),
            patch.object(thread_runs, "get_run_manager", return_value=manager),
            patch.object(thread_runs, "start_run_reporting_reuse", reporting_reuse(AsyncMock(return_value=record))),
            patch.object(
                services,
                "build_checkpoint_state_accessor",
                create=True,
                new=MagicMock(return_value=(accessor, snapshot.config)),
            ),
            patch.object(runs, "get_stream_bridge", return_value=object()),
            patch.object(runs, "get_run_manager", return_value=manager),
            patch.object(runs, "start_run_reporting_reuse", reporting_reuse(AsyncMock(return_value=record))),
            patch.object(
                services,
                "build_checkpoint_state_accessor",
                create=True,
                new=MagicMock(return_value=(accessor, snapshot.config)),
            ),
        ):
            thread_result = await call_unwrapped(thread_runs.wait_run, "thread-1", body, request, Response())
            stateless_result = await call_unwrapped(runs.stateless_wait, body, request)
        return thread_result, stateless_result

    thread_result, stateless_result = asyncio.run(_scenario())

    assert [message["id"] for message in thread_result["messages"]] == ["h1", "a1"]
    assert [message["id"] for message in stateless_result["messages"]] == ["h1", "a1"]


@pytest.mark.parametrize("role", ["admin", "user"])
def test_run_wait_readers_preserve_terminal_error_without_checkpoint(role: str) -> None:
    from app.gateway import services
    from app.gateway.routers import runs, thread_runs

    snapshot = SimpleNamespace(
        values={},
        config={"configurable": {"thread_id": "thread-1", "checkpoint_ns": ""}},
        parent_config=None,
        metadata={},
        next=(),
        tasks=(),
        created_at=None,
    )
    accessor = SimpleNamespace(aget=AsyncMock(return_value=snapshot))
    record = SimpleNamespace(
        run_id="run-1",
        thread_id="thread-1",
        task=None,
        status=RunStatus.error,
        error="run failed before checkpoint",
    )
    request = SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(system_role=role), auth_source="session"))
    body = thread_runs.RunCreateRequest(config={"configurable": {"thread_id": "thread-1"}})

    async def _scenario() -> tuple[dict, dict]:
        with (
            patch.object(thread_runs, "get_stream_bridge", return_value=object()),
            patch.object(thread_runs, "get_run_manager", return_value=object()),
            patch.object(thread_runs, "start_run_reporting_reuse", reporting_reuse(AsyncMock(return_value=record))),
            patch.object(
                services,
                "build_checkpoint_state_accessor",
                new=MagicMock(return_value=(accessor, snapshot.config)),
            ),
            patch.object(runs, "get_stream_bridge", return_value=object()),
            patch.object(runs, "get_run_manager", return_value=object()),
            patch.object(runs, "start_run_reporting_reuse", reporting_reuse(AsyncMock(return_value=record))),
            patch.object(
                services,
                "build_checkpoint_state_accessor",
                new=MagicMock(return_value=(accessor, snapshot.config)),
            ),
        ):
            thread_result = await call_unwrapped(thread_runs.wait_run, "thread-1", body, request, Response())
            stateless_result = await call_unwrapped(runs.stateless_wait, body, request)
        return thread_result, stateless_result

    thread_result, stateless_result = asyncio.run(_scenario())

    expected = {
        "status": "error",
        "error": "run failed before checkpoint",
        "__error__": {"error": "RunError", "message": "run failed before checkpoint"},
    }
    if role != "admin":
        expected = {"status": "error", "error": None, "__error__": {"error": "RunError", "message": "Run failed."}}
    assert thread_result == expected
    assert stateless_result == expected


@pytest.mark.parametrize("route_name", ["thread", "stateless"])
@pytest.mark.parametrize("role", ["admin", "user"])
def test_run_wait_readers_preserve_terminal_error_when_accessor_builder_fails(route_name: str, role: str) -> None:
    from app.gateway import services
    from app.gateway.routers import runs, thread_runs

    record = SimpleNamespace(
        run_id="run-1",
        thread_id="thread-1",
        task=None,
        status=RunStatus.error,
        error="run failed before checkpoint",
    )
    request = SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(system_role=role), auth_source="session"))
    body = thread_runs.RunCreateRequest(config={"configurable": {"thread_id": "thread-1"}})

    async def _scenario() -> dict:
        if route_name == "thread":
            with (
                patch.object(thread_runs, "get_stream_bridge", return_value=object()),
                patch.object(thread_runs, "get_run_manager", return_value=object()),
                patch.object(thread_runs, "start_run_reporting_reuse", reporting_reuse(AsyncMock(return_value=record))),
                patch.object(
                    services,
                    "build_checkpoint_state_accessor",
                    new=MagicMock(side_effect=RuntimeError("graph construction failed")),
                ),
            ):
                return await call_unwrapped(thread_runs.wait_run, "thread-1", body, request, Response())

        with (
            patch.object(runs, "get_stream_bridge", return_value=object()),
            patch.object(runs, "get_run_manager", return_value=object()),
            patch.object(runs, "start_run_reporting_reuse", reporting_reuse(AsyncMock(return_value=record))),
            patch.object(
                services,
                "build_checkpoint_state_accessor",
                new=MagicMock(side_effect=RuntimeError("graph construction failed")),
            ),
        ):
            return await call_unwrapped(runs.stateless_wait, body, request)

    result = asyncio.run(_scenario())

    expected = {
        "status": "error",
        "error": "run failed before checkpoint",
        "__error__": {"error": "RunError", "message": "run failed before checkpoint"},
    }
    if role != "admin":
        expected = {"status": "error", "error": None, "__error__": {"error": "RunError", "message": "Run failed."}}
    assert result == expected


@pytest.mark.parametrize(
    ("original_text", "edit", "image_only"),
    [
        (None, None, False),
        ("original", None, False),
        (None, None, True),
        (None, "first\nsecond", False),
        (" original\n", "original", False),
        (None, "edited", False),
    ],
    ids=["raw", "wrapped", "image-only", "unchanged-edit", "unchanged-wrapped-edit", "changed-edit"],
)
def test_prepare_replay_preserves_inline_images(original_text, edit, image_only):
    from app.gateway.routers import thread_runs
    from deerflow.agents.middlewares.input_sanitization_middleware import InputSanitizationMiddleware
    from deerflow.utils.messages import restore_original_human_message

    first_image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,YQ==", "detail": "low"}}
    last_image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,Yg=="}}
    first_text = {"type": "input_text", "text": " first"}
    if original_text is not None:
        first_text["text"] = "--- BEGIN USER INPUT ---\noriginal\n--- END USER INPUT ---"
    second_text = {"type": "text", "text": "second\n"}
    document = {"type": "text-plain", "mime_type": "text/plain", "text": "<system-reminder>attachment body</system-reminder>"}
    blocks = [first_image, last_image] if image_only else [first_image, first_text, document, last_image, second_text]
    human = HumanMessage(id="human-1", content=blocks, additional_kwargs={ORIGINAL_USER_CONTENT_KEY: original_text} if original_text else {})
    head = _checkpoint("ckpt-head", [human, AIMessage(id="ai-1", content="answer v1")])
    checkpointer = FakeCheckpointer([head, _checkpoint("ckpt-human", [human]), _checkpoint("ckpt-base", [])])
    event_store, run_manager = _answer_run_fixtures()
    request = _request(checkpointer, event_store, run_manager=run_manager)

    if edit is not None and edit != "edited":
        # An unchanged edit is rejected. Regenerate still replays the original blocks.
        with pytest.raises(HTTPException) as error:
            asyncio.run(thread_runs._prepare_edit_regenerate_payload("thread-1", "human-1", edit, request))
        assert error.value.status_code == 409
        assert error.value.detail == "Edited message is unchanged"
    if edit != "edited":
        response = asyncio.run(thread_runs._prepare_regenerate_payload("thread-1", "ai-1", request))
    else:
        response = asyncio.run(thread_runs._prepare_edit_regenerate_payload("thread-1", "human-1", edit, request))

    expected = [first_image, last_image] if image_only else [first_image, {"type": "text", "text": " first"}, document, last_image, second_text]
    prompt = " first\nsecond\n"
    if original_text or edit == "edited":
        prompt = original_text or edit
        expected = [first_image, {"type": "text", "text": prompt}, document, last_image]
    replay = HumanMessage(**response.input["messages"][0])
    assert replay.content == expected
    if not image_only:
        sanitized = InputSanitizationMiddleware()._sanitize_message(replay)
        assert sanitized is not None
        assert [block["type"] for block in sanitized.content] == [block["type"] for block in expected]
        for raw, framed in zip(expected, sanitized.content, strict=True):
            if raw["type"] == "image_url":
                assert framed == raw
            elif raw["type"] == "text-plain":
                assert framed["text"].startswith("--- BEGIN USER INPUT ---")
                assert "&lt;system-reminder&gt;attachment body&lt;/system-reminder&gt;" in framed["text"]
                assert "<system-reminder>" not in framed["text"]
            else:
                assert framed["text"] == f"--- BEGIN USER INPUT ---\n{raw['text']}\n--- END USER INPUT ---"
        assert sanitized.additional_kwargs[ORIGINAL_USER_CONTENT_KEY] == prompt
        assert restore_original_human_message(sanitized).content == expected
        assert replay.content == expected


@pytest.mark.parametrize("edit", [None, "caption A\ncaption B", "updated"])
@pytest.mark.parametrize("checkpoint_shape", ["upload", "legacy-upload", "legacy-raw", "legacy-preamble"])
def test_prepare_replay_restores_uploaded_blocks(checkpoint_shape, edit, tmp_path):
    from app.gateway.routers import thread_runs
    from deerflow.agents.middlewares.uploads_middleware import UploadsMiddleware

    image_a = {"type": "image_url", "image_url": {"url": "data:image/png;base64,YQ=="}}
    image_b = {"type": "image_url", "image_url": {"url": "data:image/png;base64,Yg=="}}
    document = {"type": "text-plain", "mime_type": "text/plain", "text": "body"}
    original = [image_a, {"type": "text", "text": " caption A"}, document, image_b, {"type": "text", "text": "caption B\n"}]
    human = HumanMessage(id="human-1", content=original, additional_kwargs={"files": [{"filename": "info.txt"}], "skill_references": ["research"]})
    if checkpoint_shape != "legacy-raw":
        update = UploadsMiddleware(base_dir=str(tmp_path)).before_agent({"messages": [human]}, SimpleNamespace(context={}))
        human = update["messages"][-1]
    if checkpoint_shape == "legacy-preamble":
        human.content[0]["text"] = human.content[0]["text"].replace("current_uploads", "uploaded_files")
    if checkpoint_shape in {"legacy-upload", "legacy-raw"}:
        # Prior versions joined every block with a text field, including the document.
        human.additional_kwargs[ORIGINAL_USER_CONTENT_KEY] = " caption A\nbody\ncaption B\n"
    head = _checkpoint("head", [human, AIMessage(id="ai-1", content="answer v1")])
    event_store, run_manager = _answer_run_fixtures()
    request = _request(FakeCheckpointer([head, _checkpoint("human", [human]), _checkpoint("base", [])]), event_store, run_manager=run_manager)

    if edit is not None and edit != "updated":
        # An unchanged edit is rejected. Regenerate still replays the original blocks.
        with pytest.raises(HTTPException) as error:
            asyncio.run(thread_runs._prepare_edit_regenerate_payload("thread-1", "human-1", edit, request))
        assert error.value.status_code == 409
        assert error.value.detail == "Edited message is unchanged"
    if edit != "updated":
        response = asyncio.run(thread_runs._prepare_regenerate_payload("thread-1", "ai-1", request))
    else:
        response = asyncio.run(thread_runs._prepare_edit_regenerate_payload("thread-1", "human-1", edit, request))
    replay = response.input["messages"][0]
    if edit == "updated":
        assert replay["content"] == [image_a, {"type": "text", "text": edit}, document, image_b]
        assert "skill_references" not in replay["additional_kwargs"]
    else:
        assert replay["content"] == original
        assert replay["additional_kwargs"]["skill_references"] == ["research"]


def test_regenerate_keeps_user_authored_upload_tag_and_caption_matching_document():
    from app.gateway.routers import thread_runs

    literal = "<current_uploads>example</current_uploads>\n\n"
    blocks = [{"type": "text", "text": literal}, {"type": "text-plain", "text": "body"}, {"type": "text", "text": "body"}]
    human = HumanMessage(content=blocks, additional_kwargs={ORIGINAL_USER_CONTENT_KEY: literal + "\nbody\nbody"})

    assert thread_runs._clean_human_message_for_regenerate(human)["content"] == blocks


def test_prepare_regenerate_payload_returns_clean_input_and_base_checkpoint():
    from app.gateway.routers import thread_runs

    human = HumanMessage(
        id="human-1",
        content="<current_uploads>injected</current_uploads>\n\n/data-analysis analyze data.csv",
        additional_kwargs={
            ORIGINAL_USER_CONTENT_KEY: "/data-analysis analyze data.csv",
            "files": [{"filename": "data.csv", "path": "/mnt/user-data/uploads/data.csv"}],
        },
    )
    ai = AIMessage(id="ai-1", content="answer v1")
    base = _checkpoint("ckpt-base", [])
    after_human = _checkpoint("ckpt-human", [human])
    latest = _checkpoint("ckpt-ai", [human, ai])
    checkpointer = FakeCheckpointer([latest, after_human, base])
    event_store = FakeEventStore(
        [
            {
                "run_id": "run-old",
                "event_type": "llm.ai.response",
                "category": "message",
                "content": {"id": "ai-1", "type": "ai", "content": "answer v1"},
                "metadata": {"caller": "lead_agent"},
            }
        ]
    )

    original_builder = thread_runs.build_thread_checkpoint_state_accessor
    thread_builder = AsyncMock(side_effect=original_builder)
    with patch.object(thread_runs, "build_thread_checkpoint_state_accessor", thread_builder):
        response = asyncio.run(thread_runs._prepare_regenerate_payload("thread-1", "ai-1", _request(checkpointer, event_store)))

    assert [call.kwargs["thread_id"] for call in thread_builder.await_args_list] == ["thread-1", "thread-1"]

    assert response.checkpoint == {
        "checkpoint_ns": "",
        "checkpoint_id": "ckpt-base",
        "checkpoint_map": None,
    }
    assert response.target_run_id == "run-old"
    assert response.metadata == {
        "regenerate_from_message_id": "ai-1",
        "regenerate_from_run_id": "run-old",
        "regenerate_checkpoint_id": "ckpt-base",
    }
    assert "title" not in response.input
    regenerated_human = response.input["messages"][0]
    assert regenerated_human["id"] == "human-1"
    assert regenerated_human["content"] == [{"type": "text", "text": "/data-analysis analyze data.csv"}]
    assert regenerated_human["additional_kwargs"] == {"files": [{"filename": "data.csv", "path": "/mnt/user-data/uploads/data.csv"}]}


@pytest.mark.parametrize("materialized_delta", [False, True], ids=["full", "delta"])
def test_prepare_regenerate_payload_replays_latest_confirmed_human_input_response(
    materialized_delta: bool,
):
    from app.gateway.routers import thread_runs

    original_human = HumanMessage(id="human-1", content="Help me plan a trip")
    first_clarification = ToolMessage(
        id="tool-city",
        tool_call_id="call-city",
        content="Which city?",
    )
    city_answer = HumanMessage(
        id="human-city",
        content="Shanghai",
        additional_kwargs={
            "hide_from_ui": True,
            "human_input_response": _human_input_response(
                "Shanghai",
                request_id="clarification:call-city",
            ),
        },
    )
    second_clarification = ToolMessage(
        id="tool-duration",
        tool_call_id="call-duration",
        content="How many days?",
    )
    duration_metadata = _human_input_response(
        "Five days",
        request_id="clarification:call-duration",
    )
    duration_answer = HumanMessage(
        id="human-duration",
        content="Five days",
        additional_kwargs={
            "hide_from_ui": True,
            "conversation_references": [{"thread_id": "source-thread"}],
            "human_input_response": duration_metadata,
        },
    )
    ai = AIMessage(id="ai-1", content="Here is your five-day Shanghai itinerary")
    before_question: list[object] = []
    before_city = [original_human, first_clarification]
    after_city = [*before_city, city_answer]
    before_duration = [*after_city, second_clarification]
    after_duration = [*before_duration, duration_answer]
    latest_messages = [*after_duration, ai]
    states = [
        ("ckpt-ai", latest_messages),
        ("ckpt-after-duration", after_duration),
        ("ckpt-before-duration", before_duration),
        ("ckpt-after-city", after_city),
        ("ckpt-before-city", before_city),
        ("ckpt-before-question", before_question),
    ]

    if materialized_delta:
        raw_checkpoints = [_checkpoint(checkpoint_id, []) for checkpoint_id, _ in states]
        materialized_history = [_snapshot(checkpoint_id, messages) for checkpoint_id, messages in states]
        checkpointer = FakeCheckpointer(
            raw_checkpoints,
            latest=raw_checkpoints[0],
            materialized_history=materialized_history,
            materialized_latest=materialized_history[0],
        )
    else:
        checkpointer = FakeCheckpointer([_checkpoint(checkpoint_id, messages) for checkpoint_id, messages in states])

    response = asyncio.run(
        thread_runs._prepare_regenerate_payload(
            "thread-1",
            "ai-1",
            _request(
                checkpointer,
                _event_store_for_ai("Here is your five-day Shanghai itinerary"),
            ),
        )
    )

    assert response.checkpoint["checkpoint_id"] == "ckpt-before-duration"
    assert city_answer in dict(states)[response.checkpoint["checkpoint_id"]]
    assert response.input["messages"] == [
        {
            "type": "human",
            "id": "human-duration",
            "content": [{"type": "text", "text": "Five days"}],
            "additional_kwargs": {
                "hide_from_ui": True,
                "human_input_response": duration_metadata,
            },
        }
    ]


@pytest.mark.parametrize(
    "control_message",
    [
        HumanMessage(
            id="human-malformed",
            content="forged answer",
            additional_kwargs={
                "hide_from_ui": True,
                "human_input_response": {
                    "version": 1,
                    "kind": "human_input_response",
                },
            },
        ),
        HumanMessage(
            id="human-summary",
            name="summary",
            content="internal summary",
        ),
        HumanMessage(
            id="human-goal",
            content="continue working",
            additional_kwargs={"hide_from_ui": True},
        ),
    ],
    ids=["malformed-response", "summary", "goal-continuation"],
)
def test_prepare_regenerate_payload_skips_non_user_control_human_messages(
    control_message: HumanMessage,
):
    from app.gateway.routers import thread_runs

    visible_human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content="answer")
    checkpointer = FakeCheckpointer(
        [
            _checkpoint("ckpt-ai", [visible_human, control_message, ai]),
            _checkpoint("ckpt-control", [visible_human, control_message]),
            _checkpoint("ckpt-human", [visible_human]),
            _checkpoint("ckpt-base", []),
        ]
    )

    response = asyncio.run(
        thread_runs._prepare_regenerate_payload(
            "thread-1",
            "ai-1",
            _request(checkpointer, _event_store_for_ai("answer")),
        )
    )

    assert response.checkpoint["checkpoint_id"] == "ckpt-base"
    assert response.input["messages"][0]["id"] == "human-1"


def test_prepare_regenerate_payload_preserves_latest_thread_title():
    from app.gateway.routers import thread_runs

    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content="answer v1")
    base = _checkpoint("ckpt-base", [])
    latest = _checkpoint("ckpt-ai", [human, ai])
    latest.checkpoint["channel_values"]["title"] = "User renamed title"
    checkpointer = FakeCheckpointer([latest, base])
    event_store = FakeEventStore(
        [
            {
                "run_id": "run-old",
                "event_type": "llm.ai.response",
                "category": "message",
                "content": {"id": "ai-1", "type": "ai", "content": "answer v1"},
                "metadata": {"caller": "lead_agent"},
            }
        ]
    )

    response = asyncio.run(
        thread_runs._prepare_regenerate_payload(
            "thread-1",
            "ai-1",
            _request(checkpointer, event_store),
        )
    )

    assert response.checkpoint["checkpoint_id"] == "ckpt-base"
    assert response.input["title"] == "User renamed title"


def test_prepare_regenerate_payload_supports_latest_interrupted_response_missing_from_checkpoint():
    from app.gateway.routers.thread_runs import _prepare_regenerate_payload

    human = HumanMessage(
        id="human-1",
        content="question",
        additional_kwargs={"run_id": "run-interrupted", "conversation_references": [{"thread_id": "source-thread"}]},
    )
    base = _checkpoint("ckpt-base", [])
    latest = _checkpoint("ckpt-human", [human])
    checkpointer = FakeCheckpointer([latest, base])
    run_manager = FakeRunManager(
        [
            SimpleNamespace(
                run_id="run-interrupted",
                thread_id="thread-1",
                user_id="user-1",
                status=RunStatus.interrupted,
            )
        ]
    )

    response = asyncio.run(
        _prepare_regenerate_payload(
            "thread-1",
            "lc_run--partial-response",
            _request(
                checkpointer,
                FakeEventStore([]),
                run_manager=run_manager,
            ),
        )
    )

    assert response.checkpoint["checkpoint_id"] == "ckpt-base"
    assert response.target_run_id == "run-interrupted"
    assert response.metadata == {
        "regenerate_from_message_id": "lc_run--partial-response",
        "regenerate_from_run_id": "run-interrupted",
        "regenerate_checkpoint_id": "ckpt-base",
    }
    assert response.input["messages"][0]["id"] == "human-1"
    assert "conversation_references" not in response.input["messages"][0]["additional_kwargs"]


@pytest.mark.parametrize(
    ("status", "record_thread_id"),
    [
        (RunStatus.success, "thread-1"),
        (RunStatus.interrupted, "another-thread"),
    ],
)
def test_prepare_regenerate_payload_does_not_accept_unverified_missing_response(
    status: RunStatus,
    record_thread_id: str,
):
    from app.gateway.routers.thread_runs import _prepare_regenerate_payload

    human = HumanMessage(
        id="human-1",
        content="question",
        additional_kwargs={"run_id": "source-run"},
    )
    checkpointer = FakeCheckpointer(
        [
            _checkpoint("ckpt-human", [human]),
            _checkpoint("ckpt-base", []),
        ]
    )
    run_manager = FakeRunManager(
        [
            SimpleNamespace(
                run_id="source-run",
                thread_id=record_thread_id,
                user_id="user-1",
                status=status,
            )
        ]
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            _prepare_regenerate_payload(
                "thread-1",
                "missing-response",
                _request(
                    checkpointer,
                    FakeEventStore([]),
                    run_manager=run_manager,
                ),
            )
        )

    assert exc.value.status_code == 404
    assert exc.value.detail == "Message missing-response not found"


def test_prepare_regenerate_payload_does_not_mutate_legacy_single_checkpoint_branch():
    from app.gateway.routers.thread_runs import _prepare_regenerate_payload

    checkpointer = InMemorySaver()
    source_thread_id = "source-thread"
    branch_thread_id = "legacy-branch"
    source_run_id = "source-run"
    human = HumanMessage(id="human-1", content="question", additional_kwargs={"run_id": source_run_id})
    ai = AIMessage(id="ai-1", content="answer")

    async def _seed() -> str:
        source_base_config = await _put_memory_checkpoint(checkpointer, source_thread_id, [], step=0)
        after_human = await _put_memory_checkpoint(
            checkpointer,
            source_thread_id,
            [human],
            step=1,
            parent_config=source_base_config,
        )
        source_head_config = await _put_memory_checkpoint(
            checkpointer,
            source_thread_id,
            [human, ai],
            step=2,
            parent_config=after_human,
        )
        source_head = await checkpointer.aget_tuple(source_head_config)
        assert source_head is not None

        legacy_head = copy.deepcopy(source_head.checkpoint)
        legacy_head_id = str(uuid6())
        legacy_head["id"] = legacy_head_id
        legacy_metadata = copy.deepcopy(source_head.metadata)
        legacy_metadata.update(
            {
                "source": "branch",
                "deerflow_branch": True,
                "branch_parent_thread_id": source_thread_id,
                "branch_parent_checkpoint_id": source_head_config["configurable"]["checkpoint_id"],
                "branch_parent_message_id": "ai-1",
            }
        )
        await checkpointer.aput(
            {"configurable": {"thread_id": branch_thread_id, "checkpoint_ns": ""}},
            legacy_head,
            legacy_metadata,
            dict(legacy_head["channel_versions"]),
        )
        return legacy_head_id

    legacy_head_id = asyncio.run(_seed())
    request = _request(checkpointer, FakeEventStore([]))

    with pytest.raises(HTTPException) as exc:
        asyncio.run(_prepare_regenerate_payload(branch_thread_id, "ai-1", request))

    assert exc.value.status_code == 409
    assert exc.value.detail == "Could not find an addressable checkpoint before the target user message"
    latest = asyncio.run(checkpointer.aget_tuple({"configurable": {"thread_id": branch_thread_id, "checkpoint_ns": ""}}))
    assert latest is not None
    assert latest.config["configurable"]["checkpoint_id"] == legacy_head_id
    branch_history = asyncio.run(_collect_checkpoints(checkpointer, {"configurable": {"thread_id": branch_thread_id, "checkpoint_ns": ""}}))
    assert [item.config["configurable"]["checkpoint_id"] for item in branch_history] == [legacy_head_id]


def test_prepare_regenerate_payload_rejects_legacy_branch_when_source_checkpoint_is_missing():
    from app.gateway.routers.thread_runs import _prepare_regenerate_payload

    checkpointer = InMemorySaver()
    branch_thread_id = "legacy-orphan"
    human = HumanMessage(id="human-1", content="question", additional_kwargs={"run_id": "source-run"})
    ai = AIMessage(id="ai-1", content="answer")

    async def _seed() -> None:
        await _put_memory_checkpoint(
            checkpointer,
            branch_thread_id,
            [human, ai],
            step=1,
            metadata={
                "source": "branch",
                "deerflow_branch": True,
                "branch_parent_thread_id": "deleted-source",
                "branch_parent_checkpoint_id": "missing-checkpoint",
                "branch_parent_message_id": "ai-1",
            },
        )

    asyncio.run(_seed())
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            _prepare_regenerate_payload(
                branch_thread_id,
                "ai-1",
                _request(checkpointer, FakeEventStore([])),
            )
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == "Could not find an addressable checkpoint before the target user message"
    branch_history = asyncio.run(_collect_checkpoints(checkpointer, {"configurable": {"thread_id": branch_thread_id, "checkpoint_ns": ""}}))
    assert len(branch_history) == 1


def test_prepare_edit_regenerate_payload_returns_new_human_and_edit_metadata():
    from app.gateway.routers import thread_runs

    human = HumanMessage(
        id="human-1",
        content="<current_uploads>injected</current_uploads>\n\noriginal question",
        name="researcher",
        additional_kwargs={
            ORIGINAL_USER_CONTENT_KEY: "original question",
            "files": [{"filename": "data.csv", "path": "/mnt/user-data/uploads/data.csv"}],
            "referenced_message_contexts": [{"message_id": "ai-prev", "quote": "quoted"}],
            "hide_from_ui": False,
            "run_id": "old-run",
            "timestamp": "2026-07-22T00:00:00Z",
            "middleware_private": "do-not-copy",
        },
    )
    ai = AIMessage(id="ai-1", content="answer v1")
    base = _checkpoint("ckpt-base", [])
    after_human = _checkpoint("ckpt-human", [human])
    latest = _checkpoint("ckpt-ai", [human, ai])
    checkpointer = FakeCheckpointer([latest, after_human, base])
    event_store = FakeEventStore(
        [
            {
                "run_id": "run-old",
                "event_type": "llm.ai.response",
                "category": "message",
                "content": {"id": "ai-1", "type": "ai", "content": "answer v1"},
                "metadata": {"caller": "lead_agent"},
            }
        ]
    )
    run_manager = FakeRunManager(
        [
            SimpleNamespace(
                run_id="run-old",
                status=RunStatus.success,
                thread_id="thread-1",
                user_id="user-1",
                metadata={},
                last_ai_message="answer v1",
            )
        ]
    )

    response = asyncio.run(
        thread_runs._prepare_edit_regenerate_payload(
            "thread-1",
            "human-1",
            "  updated question\nwith details  ",
            _request(checkpointer, event_store, run_manager=run_manager),
        )
    )

    assert response.checkpoint == {
        "checkpoint_ns": "",
        "checkpoint_id": "ckpt-base",
        "checkpoint_map": None,
    }
    assert response.target_run_id == "run-old"
    assert response.replacement_human_message_id != "human-1"
    assert response.source_message_ids == ["human-1", "ai-1"]
    assert response.metadata == {
        "replay_kind": "edit",
        "regenerate_from_message_id": "ai-1",
        "regenerate_from_run_id": "run-old",
        "regenerate_checkpoint_id": "ckpt-base",
        "edit_from_message_id": "human-1",
        "edit_message_id": response.replacement_human_message_id,
        "edit_version_group_id": "human-1",
    }
    replacement = response.input["messages"][0]
    assert replacement == {
        "type": "human",
        "id": response.replacement_human_message_id,
        "name": "researcher",
        "content": [{"type": "text", "text": "updated question\nwith details"}],
        "additional_kwargs": {
            "files": [{"filename": "data.csv", "path": "/mnt/user-data/uploads/data.csv"}],
            "referenced_message_contexts": [{"message_id": "ai-prev", "quote": "quoted"}],
        },
    }


def _first_turn_checkpointer() -> FakeCheckpointer:
    """First-turn history where the user message's id is swapped mid-run.

    ``DynamicContextMiddleware`` moves the first user message to ``{id}__user``
    and gives ``{id}`` to the injected reminder, so every checkpoint written
    before that node ran holds the same prompt under an id the replay-base
    lookup cannot match (#4531).
    """
    system = SystemMessage(id="human-1", content="<system-reminder>date</system-reminder>")
    swapped_human = HumanMessage(id="human-1__user", content="original question")
    raw_human = HumanMessage(id="human-1", content="original question")
    ai = AIMessage(id="ai-1", content="answer v1")
    return FakeCheckpointer(
        [
            _checkpoint("ckpt-head", [system, swapped_human, ai]),
            _checkpoint("ckpt-after-inject", [system, swapped_human], next_tasks=("LoopDetectionMiddleware.before_agent",)),
            _checkpoint("ckpt-mid", [raw_human], next_tasks=("DynamicContextMiddleware.before_agent",)),
            _checkpoint("ckpt-input", [], next_tasks=("__start__",)),
            _checkpoint("ckpt-empty", []),
        ]
    )


def _answer_run_fixtures() -> tuple[FakeEventStore, FakeRunManager]:
    event_store = FakeEventStore(
        [
            {
                "run_id": "run-old",
                "event_type": "llm.ai.response",
                "category": "message",
                "content": {"id": "ai-1", "type": "ai", "content": "answer v1"},
                "metadata": {"caller": "lead_agent"},
            }
        ]
    )
    run_manager = FakeRunManager([SimpleNamespace(run_id="run-old", thread_id="thread-1", user_id="user-1", status=RunStatus.success, metadata={}, last_ai_message="answer v1")])
    return event_store, run_manager


@pytest.mark.parametrize(
    "replacement",
    [
        "/summary shorten the report mentioning @research",
        "shorten the report mentioning @research",
        "quote @research twice: @research",
        "shorten the report about @public-skill",
        "ask @new-skill for a summary",
    ],
)
def test_edit_replays_visible_skill_command_without_inheriting_inline_selections(replacement):
    from app.gateway.routers import thread_runs

    human = HumanMessage(
        id="human-1",
        content="<current_uploads>@new-skill</current_uploads>\n/summary expand @research and @public-skill",
        additional_kwargs={
            ORIGINAL_USER_CONTENT_KEY: "/summary expand @research and @public-skill",
            "skill_references": ["research", "new-skill", "public-skill"],
            "extension_mentions": [{"namespace": "example", "provider": "members", "id": "one", "label": "research"}],
        },
    )
    ai = AIMessage(id="ai-1", content="answer v1")
    checkpointer = FakeCheckpointer([_checkpoint("head", [human, ai]), _checkpoint("base", [])])
    event_store, run_manager = _answer_run_fixtures()

    prepared = asyncio.run(thread_runs._prepare_edit_regenerate_payload("thread-1", "human-1", replacement, _request(checkpointer, event_store, run_manager=run_manager)))
    message = prepared.input["messages"][0]
    assert message["content"] == [{"type": "text", "text": replacement}]
    assert message["additional_kwargs"] == {}
    assert message["id"] != human.id


def test_prepare_edit_regenerate_payload_preserves_a_rename_the_replay_base_predates():
    """Replaying a turn must not roll the thread back to an older title (#4457)."""
    from app.gateway.routers import thread_runs

    human = HumanMessage(id="human-1", content="original question")
    ai = AIMessage(id="ai-1", content="answer v1")
    base = _checkpoint("ckpt-base", [])
    base.checkpoint["channel_values"]["title"] = "auto generated title"
    latest = _checkpoint("ckpt-ai", [human, ai])
    latest.checkpoint["channel_values"]["title"] = "User renamed title"
    event_store, run_manager = _answer_run_fixtures()

    response = asyncio.run(
        thread_runs._prepare_edit_regenerate_payload(
            "thread-1",
            "human-1",
            "edited question",
            _request(FakeCheckpointer([latest, base]), event_store, run_manager=run_manager),
        )
    )

    assert response.checkpoint["checkpoint_id"] == "ckpt-base"
    assert response.input["title"] == "User renamed title"


def test_prepare_edit_regenerate_payload_lets_an_untitled_base_name_the_edited_turn():
    """A base with no title belongs to a thread that has not been named yet.

    Pinning the current title there would keep a name generated from the prompt
    the edit just replaced, so leave the channel empty and let the title
    middleware name the rewritten turn.
    """
    from app.gateway.routers import thread_runs

    human = HumanMessage(id="human-1", content="original question")
    ai = AIMessage(id="ai-1", content="answer v1")
    latest = _checkpoint("ckpt-ai", [human, ai])
    latest.checkpoint["channel_values"]["title"] = "title of the replaced question"
    event_store, run_manager = _answer_run_fixtures()

    response = asyncio.run(
        thread_runs._prepare_edit_regenerate_payload(
            "thread-1",
            "human-1",
            "edited question",
            _request(FakeCheckpointer([latest, _checkpoint("ckpt-base", [])]), event_store, run_manager=run_manager),
        )
    )

    assert response.checkpoint["checkpoint_id"] == "ckpt-base"
    assert "title" not in response.input


def test_prepare_regenerate_payload_replays_the_pre_swap_user_message_id():
    """Replaying `{id}__user` would make the reminder middleware skip the turn.

    The replay base predates the injection, so the turn must re-enter the graph
    under the id the client originally sent or it loses its date/memory block.
    """
    from app.gateway.routers import thread_runs

    event_store, run_manager = _answer_run_fixtures()

    response = asyncio.run(
        thread_runs._prepare_regenerate_payload(
            "thread-1",
            "ai-1",
            _request(_first_turn_checkpointer(), event_store, run_manager=run_manager),
        )
    )

    assert response.checkpoint["checkpoint_id"] == "ckpt-empty"
    assert response.input["messages"][0]["id"] == "human-1"


def test_prepare_edit_regenerate_payload_skips_mid_run_replay_base_on_first_turn():
    """The replay base must predate the turn, not sit inside the run that produced it.

    ``ckpt-mid`` still holds the original prompt (under its pre-swap id) and owns
    the injection node's pending writes, so replaying from it re-adds the prompt
    the edit is meant to replace.
    """
    from app.gateway.routers import thread_runs

    event_store, run_manager = _answer_run_fixtures()

    response = asyncio.run(
        thread_runs._prepare_edit_regenerate_payload(
            "thread-1",
            "human-1__user",
            "edited question",
            _request(_first_turn_checkpointer(), event_store, run_manager=run_manager),
        )
    )

    assert response.checkpoint["checkpoint_id"] == "ckpt-empty"
    assert response.metadata["regenerate_checkpoint_id"] == "ckpt-empty"


def test_prepare_edit_regenerate_payload_resolves_a_long_first_turn():
    from app.gateway.routers import thread_runs

    event_store, run_manager = _answer_run_fixtures()
    checkpointer = _first_turn_checkpointer()
    messages = checkpointer.history[1].checkpoint["channel_values"]["messages"]
    checkpointer.history[1:1] = [_checkpoint(f"ckpt-middle-{index}", messages, next_tasks=("model",)) for index in range(468)]
    for checkpoint, parent in zip(checkpointer.history, checkpointer.history[1:]):
        checkpoint.parent_config = parent.config

    response = asyncio.run(
        thread_runs._prepare_edit_regenerate_payload(
            "thread-1",
            "human-1__user",
            "edited question",
            _request(checkpointer, event_store, run_manager=run_manager),
        )
    )

    assert response.checkpoint["checkpoint_id"] == "ckpt-empty"
    assert response.metadata["regenerate_checkpoint_id"] == "ckpt-empty"
    assert checkpointer.alist_limits == []


def test_prepare_edit_regenerate_rejects_sibling_after_exhausting_linked_history():
    from app.gateway.routers import thread_runs

    event_store, run_manager = _answer_run_fixtures()
    checkpointer = _first_turn_checkpointer()
    for checkpoint, parent in zip(checkpointer.history, checkpointer.history[1:]):
        checkpoint.parent_config = parent.config
    root = checkpointer.history[-1]
    root.checkpoint["channel_values"]["messages"] = [HumanMessage(id="human-1__user", content="original question")]
    # The chronological scan would mistake this older sibling for the replay base.
    checkpointer.history.append(_checkpoint("unrelated-sibling", []))

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            thread_runs._prepare_edit_regenerate_payload(
                "thread-1",
                "human-1__user",
                "edited question",
                _request(checkpointer, event_store, run_manager=run_manager),
            )
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == "Could not safely resolve the checkpoint before the target user message"
    assert checkpointer.alist_limits == []


def test_replay_lineage_timeout_does_not_scan_chronological_history(monkeypatch):
    from app.gateway import checkpoint_lineage
    from app.gateway.routers import thread_runs

    monkeypatch.setattr(checkpoint_lineage, "_REPLAY_LINEAGE_LOOKUP_TIMEOUT_SECONDS", 0)
    checkpointer = _first_turn_checkpointer()
    checkpointer.history[0].parent_config = checkpointer.history[1].config
    head = FakeAccessor._from_raw(checkpointer.history[0])

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            thread_runs._find_base_checkpoint_before_human(
                "thread-1",
                "human-1__user",
                _request(checkpointer, FakeEventStore([])),
                head_checkpoint=head,
            )
        )

    assert exc.value.status_code == 504
    assert exc.value.detail == "Timed out resolving the checkpoint before the target user message"
    assert checkpointer.alist_limits == []


def test_replay_lineage_preserves_checkpoint_store_timeout(monkeypatch):
    from app.gateway.routers import thread_runs

    checkpointer = _first_turn_checkpointer()
    checkpointer.history[0].parent_config = checkpointer.history[1].config
    head = FakeAccessor._from_raw(checkpointer.history[0])
    store_timeout = TimeoutError("checkpoint store timed out")
    get_tuple = AsyncMock(side_effect=store_timeout)
    monkeypatch.setattr(checkpointer, "aget_tuple", get_tuple)

    with pytest.raises(TimeoutError) as exc:
        asyncio.run(
            thread_runs._find_base_checkpoint_before_human(
                "thread-1",
                "human-1__user",
                _request(checkpointer, FakeEventStore([])),
                head_checkpoint=head,
            )
        )

    assert exc.value is store_timeout
    get_tuple.assert_awaited_once_with(head.parent_config)
    assert checkpointer.alist_limits == []


def test_prepare_edit_regenerate_payload_prefers_checkpoint_lineage():
    """Edit replay must resolve its base the same lineage-first way regenerate does.

    A chronological scan cannot tell sibling branches apart (#4358), so the head
    checkpoint has to reach the lineage walk.
    """
    from app.gateway.routers import thread_runs

    event_store, run_manager = _answer_run_fixtures()
    checkpointer = _first_turn_checkpointer()
    from app.gateway.checkpoint_lineage import CheckpointParentMissingError

    walk = AsyncMock(side_effect=CheckpointParentMissingError("no parent link"))

    with patch.object(thread_runs, "find_replay_checkpoint_before_message", walk):
        response = asyncio.run(
            thread_runs._prepare_edit_regenerate_payload(
                "thread-1",
                "human-1__user",
                "edited question",
                _request(checkpointer, event_store, run_manager=run_manager),
            )
        )

    assert walk.await_count == 1
    head_checkpoint = walk.await_args.args[1]
    assert head_checkpoint.config["configurable"]["checkpoint_id"] == "ckpt-head"
    # Legacy checkpoints without parent links still degrade to the bounded scan.
    assert response.checkpoint["checkpoint_id"] == "ckpt-empty"


@pytest.mark.parametrize(
    ("replacement_text", "detail"),
    [
        ("  \n\t", "Edited message cannot be empty"),
        ("  original question  ", "Edited message is unchanged"),
    ],
)
def test_prepare_edit_regenerate_payload_rejects_empty_or_unchanged_text(replacement_text: str, detail: str):
    from app.gateway.routers.thread_runs import _prepare_edit_regenerate_payload

    human = HumanMessage(id="human-1", content="original question")
    ai = AIMessage(id="ai-1", content="answer")
    checkpointer = FakeCheckpointer(
        [
            _checkpoint("ckpt-ai", [human, ai]),
            _checkpoint("ckpt-human", [human]),
            _checkpoint("ckpt-base", []),
        ]
    )
    event_store = FakeEventStore(
        [
            {
                "run_id": "run-old",
                "event_type": "llm.ai.response",
                "category": "message",
                "content": {"id": "ai-1", "type": "ai", "content": "answer"},
                "metadata": {"caller": "lead_agent"},
            }
        ]
    )
    run_manager = FakeRunManager([SimpleNamespace(run_id="run-old", thread_id="thread-1", user_id="user-1", status=RunStatus.success, metadata={}, last_ai_message="answer")])

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            _prepare_edit_regenerate_payload(
                "thread-1",
                "human-1",
                replacement_text,
                _request(checkpointer, event_store, run_manager=run_manager),
            )
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == detail


def test_prepare_edit_regenerate_payload_requires_latest_human_turn():
    from app.gateway.routers.thread_runs import _prepare_edit_regenerate_payload

    old_human = HumanMessage(id="human-old", content="old question")
    old_ai = AIMessage(id="ai-old", content="old answer")
    latest_human = HumanMessage(id="human-latest", content="latest question")
    latest_ai = AIMessage(id="ai-latest", content="latest answer")
    checkpointer = FakeCheckpointer(
        [
            _checkpoint("ckpt-latest", [old_human, old_ai, latest_human, latest_ai]),
            _checkpoint("ckpt-base", []),
        ]
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            _prepare_edit_regenerate_payload(
                "thread-1",
                "human-old",
                "edited old question",
                _request(checkpointer, FakeEventStore([])),
            )
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == "Only the latest completed user turn can be edited"


def test_prepare_edit_regenerate_payload_allows_answered_historical_clarification():
    from app.gateway.routers import thread_runs

    old_human = HumanMessage(id="human-old", content="ambiguous request")
    clarification = ToolMessage(
        id="tool-clarify",
        tool_call_id="call-clarify",
        content="need input",
        artifact={
            "human_input": {
                "version": 1,
                "kind": "human_input_request",
                "request_id": "clarify-1",
                "prompt": "Which format?",
            }
        },
    )
    clarification_answer = HumanMessage(
        id="human-clarify-answer",
        content="Use Markdown",
        additional_kwargs={
            "hide_from_ui": True,
            "human_input_response": {
                "version": 1,
                "kind": "human_input_response",
                "request_id": "clarify-1",
                "source": "user",
                "value": "Use Markdown",
            },
        },
    )
    latest_human = HumanMessage(id="human-latest", content="latest question")
    latest_ai = AIMessage(id="ai-latest", content="latest answer")
    historical_messages = [old_human, clarification, clarification_answer]
    checkpointer = FakeCheckpointer(
        [
            _checkpoint("ckpt-ai", [*historical_messages, latest_human, latest_ai]),
            _checkpoint("ckpt-human", [*historical_messages, latest_human]),
            _checkpoint("ckpt-base", historical_messages),
        ]
    )
    event_store = FakeEventStore(
        [
            {
                "run_id": "run-latest",
                "event_type": "llm.ai.response",
                "category": "message",
                "content": {"id": "ai-latest", "type": "ai", "content": "latest answer"},
                "metadata": {"caller": "lead_agent"},
            }
        ]
    )
    run_manager = FakeRunManager(
        [
            SimpleNamespace(
                run_id="run-latest",
                status=RunStatus.success,
                thread_id="thread-1",
                user_id="user-1",
                metadata={},
                last_ai_message="latest answer",
            )
        ]
    )

    response = asyncio.run(
        thread_runs._prepare_edit_regenerate_payload(
            "thread-1",
            "human-latest",
            "updated latest question",
            _request(checkpointer, event_store, run_manager=run_manager),
        )
    )

    assert response.checkpoint["checkpoint_id"] == "ckpt-base"
    assert response.target_run_id == "run-latest"
    assert response.source_message_ids == ["human-latest", "ai-latest"]


def test_prepare_edit_regenerate_payload_rejects_open_clarification_turn():
    from app.gateway.routers.thread_runs import _prepare_edit_regenerate_payload

    human = HumanMessage(id="human-1", content="question")
    tool = ToolMessage(
        id="tool-1",
        tool_call_id="call-1",
        content="need input",
        artifact={"human_input": {"request_id": "clarify-1", "status": "pending"}},
    )
    checkpointer = FakeCheckpointer(
        [
            _checkpoint("ckpt-tool", [human, tool]),
            _checkpoint("ckpt-human", [human]),
            _checkpoint("ckpt-base", []),
        ]
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            _prepare_edit_regenerate_payload(
                "thread-1",
                "human-1",
                "updated question",
                _request(checkpointer, FakeEventStore([])),
            )
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == "Only completed assistant text turns can be edited"


def test_prepare_edit_regenerate_payload_rejects_active_goal():
    from app.gateway.routers.thread_runs import _prepare_edit_regenerate_payload

    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content="answer")
    checkpointer = FakeCheckpointer(
        [
            _checkpoint("ckpt-ai", [human, ai], goal={"status": "active", "objective": "finish"}),
            _checkpoint("ckpt-human", [human]),
            _checkpoint("ckpt-base", []),
        ]
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            _prepare_edit_regenerate_payload(
                "thread-1",
                "human-1",
                "updated question",
                _request(checkpointer, FakeEventStore([])),
            )
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == "Cannot edit while a goal is active"


@pytest.mark.parametrize(
    "latest_values",
    [
        # Clearing a met goal leaves only its record.
        {"goal_outcome": {"status": "achieved", "objective": "finish", "reply_message_id": "ai-1"}},
        # POST /state stores an unbuilt goal the history head does not show as active.
        {"goal": {"objective": "finish"}},
    ],
    ids=["met-goal-record", "goal-without-status"],
)
def test_prepare_edit_regenerate_payload_allows_editing_without_an_active_goal(latest_values):
    from app.gateway.routers.thread_runs import _prepare_edit_regenerate_payload

    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content="answer v1")
    latest = _checkpoint("ckpt-ai", [human, ai])
    latest.checkpoint["channel_values"].update(latest_values)
    event_store, run_manager = _answer_run_fixtures()

    response = asyncio.run(
        _prepare_edit_regenerate_payload(
            "thread-1",
            "human-1",
            "updated question",
            _request(FakeCheckpointer([latest, _checkpoint("ckpt-human", [human]), _checkpoint("ckpt-base", [])]), event_store, run_manager=run_manager),
        )
    )

    assert response.checkpoint["checkpoint_id"] == "ckpt-base"


@pytest.mark.parametrize("status", [RunStatus.pending, RunStatus.running, RunStatus.error, RunStatus.timeout, RunStatus.interrupted])
def test_prepare_edit_regenerate_payload_requires_successful_source_run(status):
    from app.gateway.routers.thread_runs import _prepare_edit_regenerate_payload

    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content="answer")
    checkpointer = FakeCheckpointer(
        [
            _checkpoint("ckpt-ai", [human, ai]),
            _checkpoint("ckpt-human", [human]),
            _checkpoint("ckpt-base", []),
        ]
    )
    event_store = FakeEventStore(
        [
            {
                "run_id": "run-old",
                "event_type": "llm.ai.response",
                "category": "message",
                "content": {"id": "ai-1", "type": "ai", "content": "answer"},
                "metadata": {"caller": "lead_agent"},
            }
        ]
    )
    run_manager = FakeRunManager([SimpleNamespace(run_id="run-old", thread_id="thread-1", user_id="user-1", status=status, metadata={}, last_ai_message="answer")])

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            _prepare_edit_regenerate_payload(
                "thread-1",
                "human-1",
                "updated question",
                _request(checkpointer, event_store, run_manager=run_manager),
            )
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == "Only successful assistant runs can be edited and rerun"


def test_prepare_regenerate_uses_materialized_history_when_raw_messages_are_omitted():
    from app.gateway.routers.thread_runs import _prepare_regenerate_payload

    earlier_human = HumanMessage(id="human-0", content="earlier question")
    earlier_ai = AIMessage(id="ai-0", content="earlier answer")
    target_human = HumanMessage(id="human-1", content="question")
    target_ai = AIMessage(id="ai-1", content="answer")

    raw_latest = _checkpoint("ckpt-ai", [])
    raw_after_human = _checkpoint("ckpt-human", [])
    raw_base = _checkpoint("ckpt-base", [])
    materialized_history = [
        _snapshot("ckpt-ai", [earlier_human, earlier_ai, target_human, target_ai]),
        _snapshot("ckpt-human", [earlier_human, earlier_ai, target_human]),
        _snapshot("ckpt-base", [earlier_human, earlier_ai]),
    ]
    checkpointer = FakeCheckpointer(
        [raw_latest, raw_after_human, raw_base],
        latest=raw_latest,
        materialized_history=materialized_history,
        materialized_latest=materialized_history[0],
    )
    event_store = FakeEventStore(
        [
            {
                "run_id": "run-target",
                "event_type": "ai_message",
                "category": "message",
                "content": {"id": "ai-1", "type": "ai", "content": "answer"},
                "metadata": {"caller": "lead_agent"},
            }
        ]
    )

    response = asyncio.run(
        _prepare_regenerate_payload(
            "thread-1",
            "ai-1",
            _request(checkpointer, event_store),
        )
    )

    assert response.checkpoint["checkpoint_id"] == "ckpt-base"
    assert response.metadata["regenerate_checkpoint_id"] == "ckpt-base"
    assert response.input["messages"][0]["id"] == "human-1"
    assert checkpointer.alist_limits == [400]


def test_prepare_regenerate_maps_mode_mismatch_in_parent_lineage(monkeypatch):
    from app.gateway.routers import thread_runs
    from deerflow.runtime.checkpoint_mode import CheckpointModeMismatchError

    head = _snapshot("head", [HumanMessage(id="human-1", content="question")])
    head.parent_config = _snapshot("parent", []).config
    accessor = SimpleNamespace(aget=AsyncMock(side_effect=CheckpointModeMismatchError("Parent requires delta mode")), ahistory=AsyncMock())
    monkeypatch.setattr(thread_runs, "build_thread_checkpoint_state_accessor", AsyncMock(return_value=(accessor, head.config)))

    with pytest.raises(HTTPException) as error:
        asyncio.run(thread_runs._find_base_checkpoint_before_human("thread-1", "human-1", _request(FakeCheckpointer([]), FakeEventStore([])), head_checkpoint=head))

    assert error.value.status_code == 409
    assert error.value.detail == "Thread thread-1: Parent requires delta mode"
    accessor.ahistory.assert_not_awaited()


def test_prepare_regenerate_rejects_cyclic_lineage_without_chronological_fallback():
    from app.gateway.routers import thread_runs

    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content="answer")

    def linked_snapshot(checkpoint_id: str, messages: list[object], parent_id: str) -> SimpleNamespace:
        return SimpleNamespace(
            values={"messages": messages},
            config={
                "configurable": {
                    "thread_id": "thread-1",
                    "checkpoint_ns": "",
                    "checkpoint_id": checkpoint_id,
                }
            },
            metadata={},
            parent_config={
                "configurable": {
                    "thread_id": "thread-1",
                    "checkpoint_ns": "",
                    "checkpoint_id": parent_id,
                }
            },
        )

    head = linked_snapshot("head", [human, ai], "cycle")
    cycle = linked_snapshot("cycle", [human], "head")
    wrong_sibling_base = linked_snapshot("wrong-sibling", [], "root")
    by_id = {"head": head, "cycle": cycle}

    async def aget(config):
        return by_id[config["configurable"]["checkpoint_id"]]

    accessor = SimpleNamespace(
        aget=aget,
        ahistory=AsyncMock(return_value=[head, wrong_sibling_base]),
    )
    builder = AsyncMock(
        return_value=(
            accessor,
            {"configurable": {"thread_id": "thread-1", "checkpoint_ns": ""}},
        )
    )

    with patch.object(thread_runs, "build_thread_checkpoint_state_accessor", builder):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                thread_runs._find_base_checkpoint_before_human(
                    "thread-1",
                    "human-1",
                    _request(FakeCheckpointer([]), FakeEventStore([])),
                    head_checkpoint=head,
                )
            )

    assert exc.value.status_code == 409
    assert exc.value.detail == "Could not safely resolve the checkpoint before the target user message"
    accessor.ahistory.assert_not_awaited()


def test_prepare_regenerate_rejects_dangling_parent_without_chronological_fallback():
    from app.gateway.routers import thread_runs

    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content="answer")
    head = SimpleNamespace(
        values={"messages": [human, ai]},
        config={
            "configurable": {
                "thread_id": "thread-1",
                "checkpoint_ns": "",
                "checkpoint_id": "head",
            }
        },
        metadata={},
        parent_config={
            "configurable": {
                "thread_id": "thread-1",
                "checkpoint_ns": "",
                "checkpoint_id": "missing",
            }
        },
    )
    missing = SimpleNamespace(
        values={},
        config=head.parent_config,
        metadata=None,
        created_at=None,
        parent_config=None,
    )
    accessor = SimpleNamespace(
        aget=AsyncMock(return_value=missing),
        ahistory=AsyncMock(return_value=[head, _snapshot("wrong-sibling", [])]),
    )
    builder = AsyncMock(
        return_value=(
            accessor,
            {"configurable": {"thread_id": "thread-1", "checkpoint_ns": ""}},
        )
    )

    with patch.object(thread_runs, "build_thread_checkpoint_state_accessor", builder):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                thread_runs._find_base_checkpoint_before_human(
                    "thread-1",
                    "human-1",
                    _request(FakeCheckpointer([]), FakeEventStore([])),
                    head_checkpoint=head,
                )
            )

    assert exc.value.status_code == 409
    assert exc.value.detail == "Could not safely resolve the checkpoint before the target user message"
    accessor.ahistory.assert_not_awaited()


def test_prepare_regenerate_payload_rejects_non_latest_assistant():
    from app.gateway.routers.thread_runs import _prepare_regenerate_payload

    human = HumanMessage(id="human-1", content="question")
    old_ai = AIMessage(id="ai-old", content="old")
    latest_ai = AIMessage(id="ai-latest", content="latest")
    base = _checkpoint("ckpt-base", [])
    after_human = _checkpoint("ckpt-human", [human])
    latest = _checkpoint("ckpt-latest", [human, old_ai, latest_ai])
    checkpointer = FakeCheckpointer([latest, after_human, base])
    event_store = FakeEventStore(
        [
            {
                "run_id": "run-old",
                "event_type": "ai_message",
                "category": "message",
                "content": {"id": "ai-old", "type": "ai", "content": "old"},
                "metadata": {"caller": "lead_agent"},
            }
        ]
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(_prepare_regenerate_payload("thread-1", "ai-old", _request(checkpointer, event_store)))

    assert exc.value.status_code == 409
    assert exc.value.detail == "Only the latest assistant message can be regenerated"


@pytest.mark.parametrize(
    ("content", "summary"),
    [
        ("answer", "answer"),
        ("<think>Reasoning.</think>answer", "<think>Reasoning.</think>answer"),
        ("<think>Reasoning.</think>answer", "answer"),
        ("<think>" + "r" * 2400 + "</think>" + "a" * 2500, "a" * 2000),
        ("a" * 1999 + " b", "a" * 1999 + " "),
    ],
    ids=["plain", "legacy-summary", "visible-summary", "long-reasoning", "space-at-cap"],
)
def test_prepare_regenerate_payload_falls_back_to_matching_run_when_events_are_missing(content, summary):
    from app.gateway.routers.thread_runs import _prepare_regenerate_payload

    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content=content)
    base = _checkpoint("ckpt-base", [])
    after_human = _checkpoint("ckpt-human", [human])
    latest = _checkpoint("ckpt-ai", [human, ai])
    checkpointer = FakeCheckpointer([latest, after_human, base])
    run_manager = FakeRunManager(
        [
            RunRecord(run_id="run-latest", user_id="user-1", thread_id="thread-1", assistant_id="lead_agent", status=RunStatus.success, on_disconnect=DisconnectMode.continue_, last_ai_message=summary),
            SimpleNamespace(run_id="run-older", thread_id="thread-1", user_id="user-1", status=RunStatus.error, last_ai_message="answer"),
        ]
    )

    response = asyncio.run(
        _prepare_regenerate_payload(
            "thread-1",
            "ai-1",
            _request(checkpointer, FakeEventStore([]), run_manager=run_manager),
        )
    )

    assert response.target_run_id == "run-latest"
    assert response.metadata["regenerate_from_run_id"] == "run-latest"


def test_prepare_regenerate_payload_uses_server_stamped_human_run_id_without_parent_events():
    from app.gateway.routers.thread_runs import _prepare_regenerate_payload

    human = HumanMessage(id="human-1", content="question", additional_kwargs={"run_id": "parent-run"})
    ai = AIMessage(id="ai-1", content="answer")
    base = _checkpoint("ckpt-base", [])
    after_human = _checkpoint("ckpt-human", [human])
    latest = _checkpoint(
        "ckpt-ai",
        [human, ai],
        metadata={
            "deerflow_branch": True,
            "branch_parent_thread_id": "parent-thread",
            "branch_parent_checkpoint_id": "parent-checkpoint",
        },
    )
    checkpointer = FakeCheckpointer([latest, after_human, base])
    event_store = FakeEventStore([])

    response = asyncio.run(_prepare_regenerate_payload("thread-1", "ai-1", _request(checkpointer, event_store)))

    assert response.target_run_id == "parent-run"


def test_prepare_regenerate_payload_rejects_unverified_run_fallback_when_events_are_missing():
    from app.gateway.routers.thread_runs import _prepare_regenerate_payload

    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content="answer")
    base = _checkpoint("ckpt-base", [])
    after_human = _checkpoint("ckpt-human", [human])
    latest = _checkpoint("ckpt-ai", [human, ai])
    checkpointer = FakeCheckpointer([latest, after_human, base])
    run_manager = FakeRunManager(
        [
            SimpleNamespace(run_id="run-latest", user_id="user-1", thread_id="thread-1", status=RunStatus.success, last_ai_message="different"),
        ]
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            _prepare_regenerate_payload(
                "thread-1",
                "ai-1",
                _request(checkpointer, FakeEventStore([]), run_manager=run_manager),
            )
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == "Could not find source run for assistant message"


def test_prepare_regenerate_payload_requires_addressable_checkpoint_before_human():
    from app.gateway.routers.thread_runs import _prepare_regenerate_payload

    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content="answer")
    latest = _checkpoint("ckpt-ai", [human, ai])
    checkpointer = FakeCheckpointer([latest])
    event_store = FakeEventStore(
        [
            {
                "run_id": "run-old",
                "event_type": "llm.ai.response",
                "category": "message",
                "content": {"id": "ai-1", "type": "ai", "content": "answer"},
                "metadata": {"caller": "lead_agent"},
            }
        ]
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(_prepare_regenerate_payload("thread-1", "ai-1", _request(checkpointer, event_store)))

    assert exc.value.status_code == 409
    assert exc.value.detail == "Could not find an addressable checkpoint before the target user message"
    assert checkpointer.alist_limits == [400]


def test_prepare_regenerate_payload_reports_recent_checkpoint_scan_limit():
    from app.gateway.routers.thread_runs import _prepare_regenerate_payload

    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content="answer")
    latest = _checkpoint("ckpt-latest", [human, ai])
    history_without_human = [_checkpoint(f"ckpt-{index}", []) for index in range(201)]
    checkpointer = FakeCheckpointer(history_without_human, latest=latest)
    event_store = FakeEventStore(
        [
            {
                "run_id": "run-old",
                "event_type": "llm.ai.response",
                "category": "message",
                "content": {"id": "ai-1", "type": "ai", "content": "answer"},
                "metadata": {"caller": "lead_agent"},
            }
        ]
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(_prepare_regenerate_payload("thread-1", "ai-1", _request(checkpointer, event_store)))

    assert exc.value.status_code == 409
    assert exc.value.detail == "Could not locate target user message in recent checkpoint history (limit=200)"
    assert checkpointer.alist_limits == [400]


# Message ids come from checkpoint state, and run input keeps a client's id
# verbatim, so a thread owner controls them. A newline in one must not start a
# second line in the Gateway log.
_FORGED_LOG_LINE = "\n2026-01-01 00:00:00 INFO app.gateway.auth: forged line\r"


def test_prepare_regenerate_run_event_scan_warning_strips_newlines_from_message_id(caplog):
    from app.gateway.routers.thread_runs import REGENERATE_HISTORY_SCAN_LIMIT, _prepare_regenerate_payload

    ai_id = f"ai-1{_FORGED_LOG_LINE}"
    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id=ai_id, content="answer")
    checkpointer = FakeCheckpointer([_checkpoint("ckpt-ai", [human, ai])])
    unrelated_events = [{"run_id": "run-other", "event_type": "llm.ai.response", "category": "message", "content": {"id": "ai-other", "type": "ai", "content": "other"}}] * REGENERATE_HISTORY_SCAN_LIMIT

    with caplog.at_level("WARNING", logger="app.gateway.routers.thread_runs"), pytest.raises(HTTPException) as exc:
        asyncio.run(_prepare_regenerate_payload("thread-1", ai_id, _request(checkpointer, FakeEventStore(unrelated_events))))

    assert exc.value.status_code == 409
    [record] = [r for r in caplog.records if r.getMessage().startswith("Could not find source run for regenerate message")]
    logged = record.getMessage()
    assert "\n" not in logged and "\r" not in logged
    assert "ai-12026-01-01 00:00:00 INFO app.gateway.auth: forged line in recent run events" in logged


def test_prepare_regenerate_checkpoint_scan_warning_strips_newlines_from_human_message_id(caplog):
    from app.gateway.routers.thread_runs import _prepare_regenerate_payload

    human_id = f"human-1{_FORGED_LOG_LINE}"
    human = HumanMessage(id=human_id, content="question")
    ai = AIMessage(id="ai-1", content="answer")
    latest = _checkpoint("ckpt-latest", [human, ai])
    history_without_human = [_checkpoint(f"ckpt-{index}", []) for index in range(201)]
    checkpointer = FakeCheckpointer(history_without_human, latest=latest)
    event_store = FakeEventStore(
        [
            {
                "run_id": "run-old",
                "event_type": "llm.ai.response",
                "category": "message",
                "content": {"id": "ai-1", "type": "ai", "content": "answer"},
                "metadata": {"caller": "lead_agent"},
            }
        ]
    )

    with caplog.at_level("WARNING", logger="app.gateway.routers.thread_runs"), pytest.raises(HTTPException) as exc:
        asyncio.run(_prepare_regenerate_payload("thread-1", "ai-1", _request(checkpointer, event_store)))

    assert exc.value.status_code == 409
    [record] = [r for r in caplog.records if r.getMessage().startswith("Could not locate target user message")]
    logged = record.getMessage()
    assert "\n" not in logged and "\r" not in logged
    assert "human-12026-01-01 00:00:00 INFO app.gateway.auth: forged line in recent checkpoint history" in logged


def test_find_base_checkpoint_ignores_duration_only_checkpoints() -> None:
    from app.gateway.routers.thread_runs import _find_base_checkpoint_before_human

    human = HumanMessage(id="human-1", content="question")
    duration_checkpoints = [
        _checkpoint(
            f"duration-{index}",
            [],
            metadata={"writes": {"runtime_run_duration": {"run_ids": [f"run-{index}"]}}},
        )
        for index in range(200)
    ]
    base = _checkpoint("ckpt-base", [])
    after_human = _checkpoint("ckpt-human", [human])
    checkpointer = FakeCheckpointer([*duration_checkpoints, after_human, base])

    result = asyncio.run(_find_base_checkpoint_before_human("thread-1", "human-1", _request(checkpointer, FakeEventStore([]))))

    assert result.config == base.config
    assert checkpointer.alist_limits == [400]


@pytest.mark.asyncio
@pytest.mark.parametrize("anchor", ["journal", "human_stamp", "summary"])
@pytest.mark.parametrize("replacement", ["regenerated", "editing", "edited"])
async def test_hidden_source_cannot_be_replayed(anchor, replacement):
    from app.gateway.routers import thread_runs

    store = MemoryRunStore()
    await store.put("old", thread_id="thread-1", user_id="user-1", status="running")
    await store.update_run_progress("old", last_ai_message="answer")
    await store.update_status("old", "success")
    metadata = {"regenerate_from_run_id": "old"}
    if replacement != "regenerated":
        metadata["replay_kind"] = "edit"
    await store.put("replacement", thread_id="thread-1", user_id="user-1", status="running" if replacement == "editing" else "success", metadata=metadata)
    # Even the same answer in an unrelated turn does not override a hidden ID.
    await store.put("other", thread_id="thread-1", user_id="user-1", status="running")
    await store.update_run_progress("other", last_ai_message="answer")
    await store.update_status("other", "success")

    human = HumanMessage(id="human-1", content="question", additional_kwargs={"run_id": "old"} if anchor == "human_stamp" else {})
    ai = AIMessage(id="ai-1", content="answer")
    checkpointer = FakeCheckpointer([_checkpoint("head", [human, ai]), _checkpoint("base", [])])
    events = _event_store_for_ai("answer", run_id="old") if anchor == "journal" else FakeEventStore([])
    request = _request(checkpointer, events, run_manager=RunManager(store=store))
    with pytest.raises(HTTPException) as regenerate:
        await thread_runs._prepare_regenerate_payload("thread-1", ai.id, request)
    with pytest.raises(HTTPException) as edit:
        await thread_runs._prepare_edit_regenerate_payload("thread-1", human.id, "changed", request)
    assert regenerate.value.status_code == edit.value.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("hidden", ["superseded", "failed_edit"])
async def test_interrupted_stream_cannot_replay_a_hidden_attempt(hidden):
    from app.gateway.routers.thread_runs import _prepare_regenerate_payload

    store = MemoryRunStore()
    metadata = {"replay_kind": "edit", "regenerate_from_run_id": "original"} if hidden == "failed_edit" else {}
    await store.put("stopped", thread_id="thread-1", user_id="user-1", status="interrupted", metadata=metadata)
    if hidden == "superseded":
        await store.put("replacement", thread_id="thread-1", user_id="user-1", status="success", metadata={"regenerate_from_run_id": "stopped"})
    human = HumanMessage(id="human-1", content="question", additional_kwargs={"run_id": "stopped"})
    request = _request(FakeCheckpointer([_checkpoint("head", [human]), _checkpoint("base", [])]), FakeEventStore([]), run_manager=RunManager(store=store))
    with pytest.raises(HTTPException) as exc:
        await _prepare_regenerate_payload("thread-1", "partial-response", request)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("lookup", ["journal", "summary"])
async def test_rollback_restores_the_original_replay_source_after_a_long_failed_edit(lookup):
    from app.gateway.routers import thread_runs

    store = MemoryRunStore()
    events = MemoryRunEventStore()
    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content="answer")
    await store.put("original", thread_id="thread-1", user_id="user-1", status="running")
    if lookup == "journal":
        await events.put(thread_id="thread-1", run_id="original", event_type="llm.ai.response", category="message", content=ai.model_dump())
    else:
        await store.update_run_progress("original", last_ai_message=ai.content)
    await store.update_status("original", "success")
    for index in range(11):
        await store.put(f"failed-{index}", thread_id="thread-1", user_id="user-1", status="error", metadata={"replay_kind": "edit", "regenerate_from_run_id": "original"})
    if lookup == "journal":
        for _ in range(thread_runs.REGENERATE_HISTORY_SCAN_LIMIT):
            await events.put(thread_id="thread-1", run_id="failed-10", event_type="llm.ai.response", category="message", content=ai.model_dump())
        await events.put(thread_id="thread-1", run_id="child", event_type="llm.ai.response", category="message", content=ai.model_dump(), metadata={"caller": "subagent:helper"})

    request = _request(FakeCheckpointer([_checkpoint("head", [human, ai]), _checkpoint("base", [])]), events, run_manager=RunManager(store=store))
    regenerated = await thread_runs._prepare_regenerate_payload("thread-1", ai.id, request)
    edited = await thread_runs._prepare_edit_regenerate_payload("thread-1", human.id, "revised question", request)
    assert regenerated.target_run_id == edited.target_run_id == "original"


@pytest.mark.asyncio
@pytest.mark.parametrize("matches", [0, 1, 2])
async def test_summary_fallback_requires_one_authorized_match(matches):
    from app.gateway.routers.thread_runs import _prepare_regenerate_payload

    manager = RunManager()
    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content="same answer")
    request = _request(FakeCheckpointer([_checkpoint("head", [human, ai]), _checkpoint("base", [])]), FakeEventStore([]), run_manager=manager)
    for owner in ["user-1"] * matches + ["other"]:
        record = await manager.create("thread-1", user_id=owner)
        record.last_ai_message = ai.content
        await manager.set_status(record.run_id, RunStatus.success)
        if owner == "user-1":
            expected = record.run_id

    if matches == 1:
        assert (await _prepare_regenerate_payload("thread-1", ai.id, request)).target_run_id == expected
    else:
        with pytest.raises(HTTPException) as exc:
            await _prepare_regenerate_payload("thread-1", ai.id, request)
        assert exc.value.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["steered", "failed", "another_owner", "active_goal"])
async def test_edit_rechecks_the_source_before_replacing_the_turn(reason):
    from app.gateway.routers.thread_runs import replayed_turn
    from deerflow.runtime.runs.inputs import RunInputs

    manager = RunManager(store=MemoryRunStore())
    owner = "other" if reason == "another_owner" else "user-1"
    record = await manager.create("thread-1", user_id=owner)
    if reason == "steered":
        await RunInputs(manager.input_store, record.run_id, owner).submit("adjustment", "Add a second stop", "steer")
    await manager.set_status(record.run_id, RunStatus.error if reason == "failed" else RunStatus.success)
    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content="answer")
    events = _event_store_for_ai(ai.content, run_id=record.run_id)
    goal = {"objective": "Keep working", "status": "active"} if reason == "active_goal" else None
    request = _request(FakeCheckpointer([_checkpoint("head", [human, ai], goal=goal), _checkpoint("base", [])]), events, run_manager=manager)
    with pytest.raises(HTTPException) as exc:
        await replayed_turn("thread-1", request, {"replay_kind": "edit", "edit_from_message_id": human.id})
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_visible_answer_after_resume_takes_precedence_over_old_human_stamp():
    from app.gateway.routers import thread_runs

    store = MemoryRunStore()
    await store.put("original", thread_id="thread-1", user_id="user-1", status="success")
    await store.put("replacement", thread_id="thread-1", user_id="user-1", status="success", metadata={"regenerate_from_run_id": "original"})
    await store.put("resume", thread_id="thread-1", user_id="user-1", status="success")
    human = HumanMessage(id="human-1", content="question", additional_kwargs={"run_id": "original"})
    ai = AIMessage(id="ai-1", content="answer")
    request = _request(FakeCheckpointer([_checkpoint("head", [human, ai]), _checkpoint("base", [])]), _event_store_for_ai(ai.content, run_id="resume"), run_manager=RunManager(store=store))
    assert (await thread_runs._prepare_regenerate_payload("thread-1", ai.id, request)).target_run_id == "resume"
    assert (await thread_runs._prepare_edit_regenerate_payload("thread-1", human.id, "changed", request)).target_run_id == "resume"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "summary"),
    [(RunStatus.error, "same response"), (RunStatus.error, None), (RunStatus.timeout, "other"), (RunStatus.success, "other"), (RunStatus.success, None)],
)
async def test_latest_turn_cannot_borrow_a_previous_success_with_the_same_summary(status, summary):
    from app.gateway.routers import thread_runs

    manager = RunManager()
    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content="same response")
    for outcome, text in [(RunStatus.success, ai.content), (status, summary)]:
        run = await manager.create("thread-1", user_id="user-1")
        run.last_ai_message = text
        await manager.set_status(run.run_id, outcome)
    request = _request(FakeCheckpointer([_checkpoint("head", [human, ai]), _checkpoint("base", [])]), FakeEventStore([]), run_manager=manager)
    with pytest.raises(HTTPException) as edit:
        await thread_runs._prepare_edit_regenerate_payload("thread-1", human.id, "changed", request)
    with pytest.raises(HTTPException) as regenerate:
        await thread_runs._prepare_regenerate_payload("thread-1", ai.id, request)
    assert edit.value.status_code == regenerate.value.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["OK", "a" * 1999], ids=["short", "below-cap"])
async def test_replay_rejects_incomplete_summary_prefix(prefix):
    from app.gateway.routers import thread_runs

    manager = RunManager()
    run = await manager.create("thread-1", user_id="user-1")
    run.last_ai_message = prefix
    await manager.set_status(run.run_id, RunStatus.success)
    human = HumanMessage(id="human-1", content="question")
    ai = AIMessage(id="ai-1", content=prefix + ", sent it")
    request = _request(FakeCheckpointer([_checkpoint("head", [human, ai]), _checkpoint("base", [])]), FakeEventStore([]), run_manager=manager)
    with pytest.raises(HTTPException) as edit:
        await thread_runs._prepare_edit_regenerate_payload("thread-1", human.id, "changed", request)
    with pytest.raises(HTTPException) as regenerate:
        await thread_runs._prepare_regenerate_payload("thread-1", ai.id, request)
    assert edit.value.status_code == regenerate.value.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("evidence", ["no_answer", "missing", "issuer_stamp", "failed", "reply_stamp", "journal"])
async def test_card_reply_can_regenerate_but_edit_cannot_hide_both_runs(evidence):
    from app.gateway.routers import thread_runs

    store = MemoryRunStore()
    await store.put("issuer", thread_id="thread-1", user_id="user-1", status="running")
    await store.update_run_progress("issuer", last_ai_message="OK")
    await store.update_status("issuer", "success")
    human = HumanMessage(id="human", content="question", additional_kwargs={"run_id": "issuer"})
    card = ToolMessage(id="card", tool_call_id="call", content="Where?", artifact={"human_input": {"kind": "human_input_request", "request_id": "city"}})
    old = AIMessage(id="earlier", content="OK")
    kwargs = {"hide_from_ui": True, "human_input_response": _human_input_response("Paris", request_id="city")}
    if evidence in {"failed", "reply_stamp", "issuer_stamp"}:
        kwargs["run_id"] = "issuer" if evidence == "issuer_stamp" else "reply"
    reply = HumanMessage(id="reply-human", content="Paris", additional_kwargs=kwargs)
    before_reply = [human, card, old]
    messages = [*before_reply, reply]
    events = _event_store_for_ai(old.content, message_id=old.id, run_id="issuer")
    if evidence != "no_answer":
        messages.append(AIMessage(id="fresh", content="OK"))
    if evidence in {"journal", "reply_stamp", "failed"}:
        await store.put("reply", thread_id="thread-1", user_id="user-1", status="error" if evidence == "failed" else "success")
    if evidence == "journal":
        events = _event_store_for_ai("OK", message_id="fresh", run_id="reply")
    checkpointer = FakeCheckpointer([_checkpoint("head", messages), _checkpoint("card", before_reply), _checkpoint("base", [])])
    request = _request(checkpointer, events, run_manager=RunManager(store=store))
    replay = {"replay_kind": "edit", "edit_from_message_id": human.id}
    with pytest.raises(HTTPException) as edit:
        await thread_runs._prepare_edit_regenerate_payload("thread-1", human.id, "changed", request)
    with pytest.raises(HTTPException) as admission:
        await thread_runs.replayed_turn("thread-1", request, replay)
    assert edit.value.status_code == admission.value.status_code == 409
    if evidence in {"journal", "reply_stamp"}:
        regenerated = await thread_runs._prepare_regenerate_payload("thread-1", "fresh", request)
        assert regenerated.target_run_id == "reply"
        assert regenerated.checkpoint["checkpoint_id"] == "card"
    elif evidence == "no_answer":
        with pytest.raises(HTTPException) as stale:
            await thread_runs._prepare_regenerate_payload("thread-1", old.id, request)
        assert stale.value.status_code == 409
    elif evidence in {"missing", "issuer_stamp"}:
        with pytest.raises(HTTPException) as regenerate:
            await thread_runs._prepare_regenerate_payload("thread-1", "fresh", request)
        assert regenerate.value.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["same", "card", "split", "stamp", "alias"])
async def test_edit_can_replace_only_a_single_visible_run(source):
    from app.gateway.conversation_reader import read_visible_message_page
    from app.gateway.routers import thread_runs

    store, events = MemoryRunStore(), MemoryRunEventStore()
    manager = RunManager(store=store)
    human = HumanMessage(id="human", content="question", additional_kwargs={"run_id": "issuer"} if source == "stamp" else {})
    answer = AIMessage(id="fresh", content="OK")
    messages = [human.model_copy(update={"id": "human__user"}) if source == "alias" else human]
    if source == "card":
        messages.extend(
            [
                ToolMessage(id="card", tool_call_id="call", content="Where?", artifact={"human_input": {"kind": "human_input_request", "request_id": "city"}}),
                HumanMessage(id="reply", content="Paris", additional_kwargs={"hide_from_ui": True, "human_input_response": _human_input_response("Paris", request_id="city")}),
            ]
        )
    messages.append(answer)

    async def add(run_id, entries, metadata=None):
        await store.put(run_id, thread_id="thread-1", user_id="user-1", status="success", metadata=metadata or {})
        for message in entries:
            event_type = {"human": "llm.human.input", "ai": "llm.ai.response", "tool": "tool_message"}[message.type]
            await events.put(thread_id="thread-1", run_id=run_id, event_type=event_type, category="message", content=message.model_dump())

    if source == "same":
        await add("answer", messages)
    else:
        await add("issuer", [] if source == "stamp" else messages[:2] if source == "card" else [human])
        await add("answer", messages[2:] if source == "card" else [answer])
    request = _request(FakeCheckpointer([_checkpoint("head", messages), _checkpoint("base", [])]), events, run_manager=manager)
    prepare = thread_runs._prepare_edit_regenerate_payload("thread-1", messages[0].id, "changed", request)
    if source != "same":
        with pytest.raises(HTTPException) as edit:
            await prepare
        with pytest.raises(HTTPException) as admission:
            await thread_runs.replayed_turn("thread-1", request, {"replay_kind": "edit", "edit_from_message_id": messages[0].id})
        assert edit.value.status_code == admission.value.status_code == 409
    else:
        prepared = await prepare
        await add("replacement", [HumanMessage(id=prepared.replacement_human_message_id, content="changed"), AIMessage(id="new", content="new answer")], prepared.metadata)
    rows, _ = await read_visible_message_page(event_store=events, run_manager=manager, thread_id="thread-1", user_id="user-1", limit=200)
    assert [row["content"]["content"] for row in rows] == {"same": ["changed", "new answer"], "split": ["question", "OK"], "alias": ["question", "OK"], "stamp": ["OK"], "card": ["question", "Where?", "Paris", "OK"]}[source]


@pytest.mark.asyncio
@pytest.mark.parametrize("stamp", ["issuer", "reply"])
async def test_interrupted_card_reply_needs_its_own_stamp(stamp):
    from app.gateway.routers import thread_runs

    human = HumanMessage(id="human", content="question", additional_kwargs={"run_id": "issuer"})
    card = ToolMessage(id="card", tool_call_id="call", content="Where?", artifact={"human_input": {"kind": "human_input_request", "request_id": "city"}})
    reply = HumanMessage(id="reply", content="Paris", additional_kwargs={"run_id": stamp, "hide_from_ui": True, "human_input_response": _human_input_response("Paris", request_id="city")})
    store = MemoryRunStore()
    await store.put(stamp, thread_id="thread-1", user_id="user-1", status="interrupted")
    checkpoints = FakeCheckpointer([_checkpoint("head", [human, card, reply]), _checkpoint("card", [human, card]), _checkpoint("base", [])])
    request = _request(checkpoints, FakeEventStore([]), run_manager=RunManager(store=store))
    prepare = thread_runs._prepare_regenerate_payload("thread-1", "partial", request)
    if stamp == "issuer":
        with pytest.raises(HTTPException) as missing:
            await prepare
        assert missing.value.status_code == 404
    else:
        prepared = await prepare
        assert prepared.target_run_id == "reply"
        assert prepared.checkpoint["checkpoint_id"] == "card"


@pytest.mark.asyncio
@pytest.mark.parametrize("evidence", ["stamp", "prompt", "outside"])
async def test_edit_needs_prompt_evidence_when_visible_history_is_truncated(evidence, monkeypatch):
    from app.gateway.routers import thread_runs

    monkeypatch.setattr(thread_runs, "REGENERATE_HISTORY_SCAN_LIMIT", 2)
    human = HumanMessage(id="question", content="Question", additional_kwargs={"run_id": "answer"} if evidence == "stamp" else {})
    step = AIMessage(id="step", content="Step")
    answer = AIMessage(id="answer", content="OK")
    messages = [human, step, answer] if evidence != "prompt" else [human, answer]
    store, events = MemoryRunStore(), MemoryRunEventStore()
    for run in ("issuer", "answer"):
        await store.put(run, thread_id="thread-1", user_id="user-1", status="success")
    for message in [AIMessage(id="previous", content="Previous"), *messages]:
        run = "issuer" if message.id == "previous" or (message is human and evidence == "outside") else "answer"
        await events.put(thread_id="thread-1", run_id=run, event_type="llm.human.input" if message is human else "llm.ai.response", category="message", content=message.model_dump())
    request = _request(FakeCheckpointer([_checkpoint("head", messages), _checkpoint("base", [])]), events, run_manager=RunManager(store=store))
    prepare = thread_runs._prepare_edit_regenerate_payload("thread-1", human.id, "changed", request)
    if evidence == "outside":
        with pytest.raises(HTTPException) as edit:
            await prepare
        assert edit.value.status_code == 409
    else:
        assert (await prepare).target_run_id == "answer"


@pytest.mark.asyncio
@pytest.mark.parametrize("restamped", [True, False])
@pytest.mark.parametrize("first", ["visible", "superseded"])
@pytest.mark.parametrize("partial", [False, True])
async def test_edit_checks_prior_prompt_copies_before_the_latest_window(restamped, first, partial):
    from app.gateway.routers import thread_runs

    events, store = MemoryRunEventStore(), MemoryRunStore()
    question = HumanMessage(id="q", content="Original question")
    resumed = question.model_copy(update={"additional_kwargs": {"run_id": "resume"}}) if restamped else question
    answer = AIMessage(id="a", content="Complete")
    steps = [AIMessage(id=f"step-{i}", content="Working") for i in range(198)]
    await store.put("issuer", thread_id="thread-1", user_id="user-1", status="interrupted")
    metadata = {"regenerate_from_run_id": "issuer"} if first == "superseded" else {}
    await store.put("resume", thread_id="thread-1", user_id="user-1", status="success", metadata=metadata)
    early = [AIMessage(id="early", content="First answer")] if partial else []
    for run, entries in [("previous", [AIMessage(id="old", content="Previous")]), ("issuer", early or [question]), ("resume", [resumed, *steps, answer])]:
        for message in entries:
            await events.put(thread_id="thread-1", run_id=run, event_type="llm.human.input" if message.type == "human" else "llm.ai.response", category="message", content=message.model_dump())
    checkpoints = FakeCheckpointer([_checkpoint("head", [resumed, *early, *steps, answer]), _checkpoint("base", [])])
    request = _request(checkpoints, events, run_manager=RunManager(store=store))
    prepare = thread_runs._prepare_edit_regenerate_payload("thread-1", question.id, "changed", request)
    admission = thread_runs.replayed_turn("thread-1", request, {"replay_kind": "edit", "edit_from_message_id": question.id})
    if first == "visible":
        with pytest.raises(HTTPException) as edit:
            await prepare
        with pytest.raises(HTTPException) as replay:
            await admission
        assert edit.value.status_code == replay.value.status_code == 409
    else:
        assert (await prepare).target_run_id == (await admission).run_id == "resume"


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupted", [True, False])
@pytest.mark.parametrize("stamp", ["issuer", "responder"])
@pytest.mark.parametrize("journaled", [True, False])
@pytest.mark.parametrize("history", ["recent", "long", "long-with-answer"])
async def test_hidden_reply_stamp_must_agree_with_the_recorded_input(interrupted, stamp, journaled, history):
    from app.gateway.routers import thread_runs

    events, store = MemoryRunEventStore(), MemoryRunStore()
    human = HumanMessage(id="q", content="question")
    card = ToolMessage(id="card", tool_call_id="call", content="Where?", artifact={"human_input": {"kind": "human_input_request", "request_id": "city"}})
    reply = HumanMessage(id="reply", content="Paris", additional_kwargs={"run_id": stamp, "hide_from_ui": True, "human_input_response": _human_input_response("Paris", request_id="city")})
    if history != "recent":
        for index in range(200):
            await events.put(thread_id="thread-1", run_id="other", event_type="llm.ai.response", category="message", content=AIMessage(id=f"history-{index}", content="Older answer").model_dump())
    for run, entries in [("issuer", [human, card]), ("responder", [reply] if journaled else [])]:
        await store.put(run, thread_id="thread-1", user_id="user-1", status="interrupted" if interrupted else "success")
        for message in entries:
            await events.put(thread_id="thread-1", run_id=run, event_type="llm.human.input" if message.type == "human" else "tool_message", category="message", content=message.model_dump())
    messages = [human, card, reply]
    if not interrupted:
        messages.append(AIMessage(id="answer", content="OK"))
        if history == "long-with-answer":
            await events.put(thread_id="thread-1", run_id="responder", event_type="llm.ai.response", category="message", content=messages[-1].model_dump())
    checkpoints = FakeCheckpointer([_checkpoint("head", messages), _checkpoint("card", [human, card]), _checkpoint("base", [])])
    request = _request(checkpoints, events, run_manager=RunManager(store=store))
    prepare = thread_runs._prepare_regenerate_payload("thread-1", "answer", request)
    if stamp == "issuer" and (interrupted or history != "long-with-answer"):
        with pytest.raises(HTTPException) as conflict:
            await prepare
        assert conflict.value.status_code in {404, 409}
    else:
        assert (await prepare).target_run_id == "responder"

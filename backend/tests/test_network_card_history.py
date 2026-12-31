"""A history read never opens a replacement or infers a person's choice."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deerflow.agent_instances.network_answers import NetworkRequestExpired


def card(key):
    return {"type": "tool", "id": key, "artifact": {"human_input": {"version": 1, "kind": "human_input_request", "source": "sandbox_network", "request_id": key}}}


@pytest.mark.parametrize("case", ["saved", "inspection_revoked", "relay_revoked", "relay_unknown"])
def test_reopened_message_page_keeps_guidance_only_for_current_readers(monkeypatch, case):
    from fastapi.testclient import TestClient
    from test_thread_messages_page import _make_app

    from app.gateway.routers import thread_runs
    from deerflow.runtime import RunRecord
    from deerflow.runtime.events.store.memory import MemoryRunEventStore

    store = MemoryRunEventStore()
    reply = {"version": 1, "kind": "human_input_response", "source": "sandbox_network", "request_id": "question", "response_kind": "option", "option_id": "allow_temporary", "value": "Allow"}

    async def seed():
        await store.put(thread_id="thread-1", run_id="first", event_type="tool.end", category="message", content=card("question"), metadata={"caller": "lead_agent"})
        await store.put(
            thread_id="thread-1",
            run_id="last",
            event_type="llm.human.input",
            category="message",
            content={"type": "human", "id": "answer", "content": "Allow", "additional_kwargs": {"hide_from_ui": True, "human_input_response": reply}},
            metadata={"caller": "lead_agent"},
        )

    async def authorized_synth(request, thread_id):
        request.state.agent_conversation_thread_id = thread_id
        return None

    asyncio.run(seed())
    record = RunRecord(run_id="last", thread_id="thread-1", assistant_id=None, status="interrupted", on_disconnect="cancel", stop_reason="network-allow-unapplied" if case == "saved" else None)
    app = _make_app(store, records={"last": record})
    monkeypatch.setattr(thread_runs, "_run_scope_user_id", authorized_synth)
    allowed = True

    async def current_reader(request, thread_id):
        return allowed

    def inspect_decision(*args, action):
        nonlocal allowed
        assert action == "inspect"
        if case == "relay_unknown":
            raise RuntimeError("Unavailable")
        allowed = False
        return "retired"

    async def inspect_thread(request, thread_id):
        nonlocal allowed
        if case == "inspection_revoked":
            from app.gateway.refusals import SynthUnavailable

            allowed = False
            raise SynthUnavailable()
        provider = SimpleNamespace(resident_network_decision=inspect_decision)
        return SimpleNamespace(authority=SimpleNamespace(instances=SimpleNamespace(residents=SimpleNamespace(provider=provider))))

    snapshot = SimpleNamespace(values={"messages": [card("question"), {"type": "human", "additional_kwargs": {"run_id": "last", "human_input_response": reply}}], "sandbox": {"sandbox_id": "original"}})
    accessor = SimpleNamespace(aget=AsyncMock(return_value=snapshot))
    monkeypatch.setattr(thread_runs, "require_conversation", current_reader)
    monkeypatch.setattr("app.gateway.agent_conversations.inspection_for_read", inspect_thread)
    monkeypatch.setattr("app.gateway.services.build_thread_checkpoint_state_accessor", AsyncMock(return_value=(accessor, {})))
    monkeypatch.setattr("deerflow.agent_instances.network_answers.require_original", AsyncMock())
    with TestClient(app) as client:
        for _ in range(2):
            response = client.get("/api/threads/thread-1/messages/page")
            if case.endswith("_revoked"):
                assert not allowed
                assert response.status_code == 404
                assert "data" not in response.json()
                return
            rows = response.json()["data"]
            assert [row["content"]["id"] for row in rows] == ["question", "answer"]
            assert rows[-1].get("network_outcome") == ("unapplied" if case == "saved" else None)
            assert rows[-1]["content"]["additional_kwargs"]["human_input_response"] == reply


@pytest.mark.asyncio
@pytest.mark.parametrize("fault,expired", [(None, False), (NetworkRequestExpired(), True), (RuntimeError(), False)])
async def test_only_proved_closure_marks_the_exact_open_card(monkeypatch, fault, expired):
    from app.gateway.routers.thread_runs import _network_card_history

    request = SimpleNamespace(state=SimpleNamespace(agent_conversation_thread_id="thread"))
    execution = object()
    snapshot = SimpleNamespace(values={"messages": [card("first"), card("last")], "sandbox": {"sandbox_id": "original"}})
    accessor = SimpleNamespace(aget=AsyncMock(return_value=snapshot))
    verify = AsyncMock(side_effect=fault)
    monkeypatch.setattr("app.gateway.agent_conversations.inspection_for_read", AsyncMock(return_value=execution))
    monkeypatch.setattr("app.gateway.services.build_thread_checkpoint_state_accessor", AsyncMock(return_value=(accessor, {})))
    monkeypatch.setattr("deerflow.agent_instances.network_answers.require_original", verify)
    rows = [{"content": card("first")}, {"content": card("last")}]
    await _network_card_history(request, "ordinary", rows, {})
    verify.assert_not_awaited()
    await _network_card_history(request, "thread", rows, {})
    verify.assert_awaited_once_with(execution, "original")
    assert rows[0] == {"content": card("first")}
    assert rows[1] == {"content": card("last"), **({"network_outcome": "expired"} if expired else {})}
    snapshot.values["messages"].append({"type": "human", "content": "Another question"})
    await _network_card_history(request, "thread", [{"content": card("last")}], {})
    verify.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,reason,expected",
    [
        ("interrupted", "network-allow-unapplied", "unapplied"),
        ("error", "network-request-expired", "expired"),
        ("success", "network-request-expired", None),
        ("error", "network-allow-unapplied", "unapplied"),
        ("error", None, None),
    ],
)
async def test_saved_choice_carries_only_its_runs_confirmed_outcome(status, reason, expected):
    from app.gateway.routers.thread_runs import _network_card_history

    request = SimpleNamespace(state=SimpleNamespace(agent_conversation_thread_id="thread"))
    answer = {"version": 1, "kind": "human_input_response", "source": "sandbox_network", "request_id": "last", "response_kind": "option", "option_id": "allow_temporary", "value": "allow_temporary"}
    row = {"run_id": "run", "content": {"type": "human", "additional_kwargs": {"hide_from_ui": True, "human_input_response": answer}}}
    await _network_card_history(request, "thread", [row], {"run": SimpleNamespace(status=status, stop_reason=reason)})
    assert row.get("network_outcome") == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("result", ["pending", "retired", "confirmed", "missing"])
async def test_older_interruption_reads_only_the_original_retirement(monkeypatch, result):
    from unittest.mock import Mock

    from app.gateway.routers.thread_runs import _network_card_history

    request = SimpleNamespace(state=SimpleNamespace(agent_conversation_thread_id="thread"))
    answer = {"version": 1, "kind": "human_input_response", "source": "sandbox_network", "request_id": "last", "response_kind": "option", "option_id": "allow_temporary", "value": "Allow"}
    row = {"run_id": "run", "content": {"type": "human", "additional_kwargs": {"run_id": "run", "hide_from_ui": True, "human_input_response": answer}}}
    record = SimpleNamespace(status="interrupted", stop_reason="cancelled")
    execution = Mock()
    decision = execution.authority.instances.residents.provider.resident_network_decision
    decision.return_value = result
    snapshot = SimpleNamespace(values={"messages": [card("last"), row["content"]], "sandbox": {"sandbox_id": "original"}})
    accessor = SimpleNamespace(aget=AsyncMock(return_value=snapshot))
    monkeypatch.setattr("app.gateway.agent_conversations.inspection_for_read", AsyncMock(return_value=execution))
    monkeypatch.setattr("app.gateway.services.build_thread_checkpoint_state_accessor", AsyncMock(return_value=(accessor, {})))
    monkeypatch.setattr("deerflow.agent_instances.network_answers.require_original", AsyncMock())
    await _network_card_history(request, "thread", [row], {"run": record})
    decision.assert_called_once_with("original", "last", "allow_temporary", action="inspect")
    assert row.get("network_outcome") == ("unapplied" if result == "retired" else None)
    snapshot.values["messages"].append({"type": "human", "content": "Something else"})
    await _network_card_history(request, "thread", [row], {"run": record})
    decision.assert_called_once()

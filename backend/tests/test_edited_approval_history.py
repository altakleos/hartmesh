"""A signed edit and a returned Human Input card through Gateway's real graph, worker, journal and checkpoints."""

import os
import sqlite3
from contextlib import closing, contextmanager
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from _edited_approval_gateway import DECISION_REPLY, EDITED, FOLLOWUP, FOLLOWUP_REPLY, HOST, MODEL_WAITING, ORIGINAL, ORIGINAL_REPLY, answer_body, serve_edited_gateway
from test_turn_phase_gateway_stream_e2e import _register_and_create_thread, _run_body

from deerflow.utils.messages import message_to_text


@pytest.fixture(scope="module", params=["sqlite", "postgres"])
def edited_gateway(request, tmp_path_factory):
    home = tmp_path_factory.mktemp("edited-approval")
    if request.param == "sqlite":
        with serve_edited_gateway(home) as gateway:
            yield gateway
        return
    with _postgres_database() as (database, _), serve_edited_gateway(home, database=database) as gateway:
        yield gateway


@contextmanager
def _postgres_database():
    uri = os.environ.get("TEST_POSTGRES_URI")
    if not uri:
        pytest.skip("requires TEST_POSTGRES_URI")
    import psycopg
    from psycopg import sql

    schema = "edited_approval_" + uuid4().hex
    with psycopg.connect(uri, autocommit=True) as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            yield {"backend": "postgres", "postgres_schema": schema, "postgres_url": uri}, db
        finally:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_served_gateway_closes_its_sync_session_and_preserves_the_parent_pool(tmp_path):
    from sqlalchemy import text

    from deerflow.config.database_config import DatabaseConfig
    from deerflow.persistence.agents import sql

    # Use the same URL to distinguish session ownership even when an enclosing
    # fixture has already connected to this exact database and schema.
    with _postgres_database() as (database, observer):
        url = DatabaseConfig(**database).app_sync_sqlalchemy_url
        parent = sql.get_sync_sessionmaker(url)
        parent_engine = sql._engines[url]
        try:
            with parent() as session:
                parent_pid = session.scalar(text("SELECT pg_backend_pid()"))
            with serve_edited_gateway(tmp_path, database=database):
                with sql.get_sync_sessionmaker(url)() as session:
                    gateway_pid = session.scalar(text("SELECT pg_backend_pid()"))
                assert gateway_pid != parent_pid
            assert sql._engines[url] is parent_engine
            assert observer.execute("SELECT pid FROM pg_stat_activity WHERE pid = ANY(%s)", ([parent_pid, gateway_pid],)).fetchall() == [(parent_pid,)]
        finally:
            with sql._engines_lock:
                sql._engines.pop(url, None)
            parent_engine.dispose()


def _get(client, path):
    response = client.get(path)
    response.raise_for_status()
    return response.json()


def _post(client, path, body):
    response = client.post(path, json=body)
    assert response.is_success, response.text
    return response.json()


def _messages(client, thread):
    return _get(client, thread + "/state")["values"]["messages"]


def _feed(client, thread):
    return _get(client, thread + "/messages/page")["data"]


def _matches(message, text):
    return text in message_to_text(message)


@pytest.fixture
def source_turn(edited_gateway, monkeypatch, tmp_path):
    from deerflow.community.aio_sandbox import network_proxy

    policy_path = tmp_path / "policy.sqlite"
    monkeypatch.setattr(network_proxy, "POLICY_DB", policy_path)
    with httpx.Client(base_url=edited_gateway.loopback_url, timeout=60) as client:
        csrf, thread_id = _register_and_create_thread(client, edited_gateway.loopback_url)
        client.headers["X-CSRF-Token"] = csrf
        thread = "/api/threads/" + thread_id
        state = _post(client, thread + "/runs/wait", _run_body(ORIGINAL))
        assert _matches(state["messages"][-1], ORIGINAL_REPLY)
        original = next(message for message in state["messages"] if message["type"] == "human" and _matches(message, ORIGINAL))
        source_run = _get(client, thread + "/runs")[0]
        yield SimpleNamespace(client=client, thread=thread, original_id=original["id"], source_run_id=source_run["run_id"], policy_path=policy_path)


def _prepare(source, text):
    prepared = _post(source.client, source.thread + "/runs/edit-regenerate/prepare", {"human_message_id": source.original_id, "replacement_text": text})
    assert prepared["target_run_id"] == source.source_run_id
    return {**_run_body(text), **{key: prepared[key] for key in ("input", "metadata", "checkpoint")}}


@pytest.fixture
def pending_edit(source_turn):
    source = source_turn
    body = _prepare(source, EDITED)
    edited = _post(source.client, source.thread + "/runs/wait", body)
    assert "messages" in edited, edited
    card = edited["messages"][-1].get("artifact", {}).get("human_input")
    assert card and card["source"] == "sandbox_network" and card["details"]["host"] == HOST
    edit_run = _get(source.client, source.thread + "/runs")[0]
    assert edit_run["status"] == "success" and edit_run["metadata"]["regenerate_from_run_id"] == source.source_run_id
    return SimpleNamespace(**vars(source), card=card, edit_run_id=edit_run["run_id"], replacement_id=body["metadata"]["edit_message_id"])


def _assert_replacement(e):
    messages = _messages(e.client, e.thread)
    feed = _feed(e.client, e.thread)
    assert e.source_run_id not in {row["run_id"] for row in feed}
    for history in (messages, [row["content"] for row in feed]):
        assert not any(_matches(message, ORIGINAL) or _matches(message, ORIGINAL_REPLY) or message["id"] == e.original_id for message in history)
        (replacement,) = [message for message in history if message["type"] == "human" and _matches(message, EDITED)]
        assert replacement["id"].removesuffix("__user") == e.replacement_id
        assert [message["artifact"]["human_input"] for message in history if (message.get("artifact") or {}).get("human_input")] == [e.card]
    cards = [row for row in feed if (row["content"].get("artifact") or {}).get("human_input") == e.card]
    assert [row["run_id"] for row in cards] == [e.edit_run_id]


@pytest.mark.parametrize("decision", ["allow_temporary", "deny"])
def test_edited_network_card_and_answer_have_one_visible_history(pending_edit, decision):
    e = pending_edit
    _assert_replacement(e)
    answered = _post(e.client, e.thread + "/runs/wait", answer_body(e.card, decision))
    assert _matches(answered["messages"][-1], DECISION_REPLY)
    _assert_replacement(e)
    answers = [message["additional_kwargs"]["human_input_response"] for message in _messages(e.client, e.thread) if message["additional_kwargs"].get("human_input_response")]
    assert [(answer["request_id"], answer["option_id"]) for answer in answers] == [(e.card["request_id"], decision)]
    with closing(sqlite3.connect(e.policy_path)) as policy:
        assert policy.execute("SELECT host, decision FROM events WHERE request_id = ?", (e.card["request_id"],)).fetchone() == (HOST, decision)
        assert policy.execute("SELECT host, port FROM grants").fetchall() == ([(HOST, 443)] if decision == "allow_temporary" else [])
    followup = _post(e.client, e.thread + "/runs/wait", _run_body(FOLLOWUP))
    assert _matches(followup["messages"][-1], FOLLOWUP_REPLY)
    _assert_replacement(e)


def _cancel_at_model(source, body, *, action="interrupt", before_cancel=None):
    MODEL_WAITING.clear()
    record = _post(source.client, source.thread + "/runs", body)
    path = source.thread + "/runs/" + record["run_id"]
    try:
        assert MODEL_WAITING.wait(timeout=30), _get(source.client, path)
        if before_cancel is not None:
            before_cancel()
    finally:
        stopped = source.client.post(path + "/cancel", params={"action": action, "wait": "true"})
        assert stopped.status_code == 204, stopped.text
    terminal = _get(source.client, path)
    assert terminal["status"] == ("error" if action == "rollback" else "interrupted")
    return record["run_id"]


@pytest.mark.parametrize("outcome", ["interrupted", "error"])
def test_unfinished_replacement_restores_the_source_turn(source_turn, outcome):
    source = source_turn
    replacement = "probe:hang" if outcome == "interrupted" else "probe:error"
    body = _prepare(source, replacement)
    if outcome == "interrupted":
        run_id = _cancel_at_model(source, body)
    else:
        _post(source.client, source.thread + "/runs/wait", body)
        run = _get(source.client, source.thread + "/runs")[0]
        assert run["status"] == "error"
        run_id = run["run_id"]
    feed = _feed(source.client, source.thread)
    assert {row["run_id"] for row in feed} == {source.source_run_id}
    assert run_id != source.source_run_id
    for history in (_messages(source.client, source.thread), [row["content"] for row in feed]):
        assert any(_matches(message, ORIGINAL) for message in history)
        assert any(_matches(message, ORIGINAL_REPLY) for message in history)
        assert not any(_matches(message, replacement) for message in history)


@pytest.mark.parametrize("action", ["interrupt", "rollback"])
def test_cancel_after_a_decision_preserves_the_successful_edit(pending_edit, monkeypatch, action):
    e = pending_edit

    def assert_granted():
        with closing(sqlite3.connect(e.policy_path)) as db:
            assert db.execute("SELECT decision FROM events WHERE request_id = ?", (e.card["request_id"],)).fetchone() == ("allow_temporary",)
            assert db.execute("SELECT host, port FROM grants").fetchall() == [(HOST, 443)]

    # Hold inference after the real decision. Rollback can restore messages,
    # but it cannot take back a grant already committed by the proxy.
    body = answer_body(e.card, "allow_temporary")
    with monkeypatch.context() as model_patch:
        model_patch.setattr("_edited_approval_gateway.HOLD_MODEL_ON", body["input"]["messages"][0]["content"])
        answer_run_id = _cancel_at_model(e, body, action=action, before_cancel=assert_granted)
    assert_granted()
    # Refresh reads the journal. Even rollback retains the hidden response
    # that tells the page which card was answered and by which run.
    (answer_row,) = [row for row in _feed(e.client, e.thread) if row["content"]["additional_kwargs"].get("human_input_response")]
    assert answer_row["run_id"] == answer_run_id
    answer_kwargs = answer_row["content"]["additional_kwargs"]
    assert answer_kwargs["hide_from_ui"] is True
    assert answer_kwargs["human_input_response"] == body["input"]["messages"][0]["additional_kwargs"]["human_input_response"]
    _assert_replacement(e)
    messages = _messages(e.client, e.thread)
    if action == "rollback":
        assert messages[-1]["artifact"]["human_input"] == e.card
        assert not any(message["additional_kwargs"].get("human_input_response") for message in messages)
    else:
        assert any(message["additional_kwargs"].get("human_input_response") for message in messages)
    runs = [row["run_id"] for row in _get(e.client, e.thread + "/runs")]
    stale = e.client.post(e.thread + "/runs/wait", json=body)
    assert stale.status_code == 409, stale.text
    assert [row["run_id"] for row in _get(e.client, e.thread + "/runs")] == runs
    followup = _post(e.client, e.thread + "/runs/wait", _run_body(FOLLOWUP))
    assert _matches(followup["messages"][-1], FOLLOWUP_REPLY)


@pytest.mark.parametrize("action", ["regenerate", "edit-regenerate"])
def test_replay_omits_prior_conversation_references_from_prepared_and_persisted_input(source_turn, action):
    source = source_turn
    message = _run_body("Read the new itinerary.")
    references = [{"thread_id": "source-thread", "title": "Earlier conversation"}]
    message["input"]["messages"][0]["additional_kwargs"] = {"conversation_references": references}
    state = _post(source.client, source.thread + "/runs/wait", message)
    human, answer = state["messages"][-2:]
    assert human["additional_kwargs"]["conversation_references"] == references
    body = {"message_id": answer["id"]} if action == "regenerate" else {"human_message_id": human["id"], "replacement_text": "Read the revised itinerary."}
    prepared = _post(source.client, source.thread + "/runs/" + action + "/prepare", body)
    assert "conversation_references" not in prepared["input"]["messages"][0]["additional_kwargs"]
    replay = {**_run_body(""), **{key: prepared[key] for key in ("input", "metadata", "checkpoint")}}
    _post(source.client, source.thread + "/runs/wait", replay)
    persisted = _messages(source.client, source.thread)[-2]
    assert persisted["type"] == "human" and persisted["id"] == prepared["input"]["messages"][0]["id"]
    assert "conversation_references" not in persisted["additional_kwargs"]
    run = _get(source.client, source.thread + "/runs")[0]
    assert run["status"] == "success" and "conversation_references" not in run["kwargs"]

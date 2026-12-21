"""Two signed browser tabs answering the network card returned by a real edited turn."""

import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
from _edited_approval_gateway import EDITED, FOLLOWUP, FOLLOWUP_REPLY, ItinerarySandbox, answer_body
from test_edited_approval_history import _cancel_at_model, _prepare
from test_edited_approval_history import edited_gateway as edited_gateway
from test_edited_approval_history import pending_edit as pending_edit
from test_edited_approval_history import source_turn as source_turn
from test_turn_phase_gateway_stream_e2e import _run_body


def receipt(edit):
    with closing(sqlite3.connect(edit.policy_path)) as db:
        return db.execute(
            "SELECT decision, decided_at FROM events WHERE request_id = ?",
            (edit.card["request_id"],),
        ).fetchone()


def runs(edit):
    response = edit.client.get(edit.thread + "/runs")
    response.raise_for_status()
    return [run["run_id"] for run in response.json()]


def test_second_tab_answer_and_transport_retry_do_not_start_another_turn(pending_edit, monkeypatch):
    from deerflow.runtime.runs.manager import RunManager

    edit = pending_edit
    url = edit.thread + "/runs/wait"
    answer = answer_body(edit.card, "allow_temporary")
    key = {"Idempotency-Key": "first-browser-delivery"}
    before = runs(edit)
    unmatched = answer_body(edit.card, "deny")
    unmatched["input"]["messages"][0]["additional_kwargs"]["human_input_response"]["value"] = "Allow network access for this sandbox"
    assert edit.client.post(url, json=unmatched).status_code == 422
    del unmatched["input"]["messages"][0]["additional_kwargs"]["human_input_response"]["option_id"]
    assert edit.client.post(url, json=unmatched).status_code == 422
    assert receipt(edit) == (None, None) and runs(edit) == before
    # One transport lookup can race the earlier delivery's commit; the second
    # lookup after the now-closed card must find the actual stored run.
    retained = RunManager.find_idempotent_run
    lookup_count = 0

    async def initially_missing(*args, **kwargs):
        nonlocal lookup_count
        lookup_count += 1
        return None if lookup_count == 1 else await retained(*args, **kwargs)

    edit.client.post(url, json=answer, headers=key).raise_for_status()
    with monkeypatch.context() as committed:
        committed.setattr(RunManager, "find_idempotent_run", initially_missing)
        edit.client.post(url, json=answer, headers=key).raise_for_status()
    assert lookup_count >= 2
    different = edit.client.post(url, json=answer_body(edit.card, "deny"), headers=key)
    assert different.status_code == 409
    after = runs(edit)
    assert after[1:] == before
    applied = receipt(edit)
    assert applied[0] == "allow_temporary" and applied[1] is not None
    # Re-delivery of the identical request keeps its ordinary keyed run receipt.
    edit.client.post(url, json=answer, headers=key).raise_for_status()
    for stale in (answer, answer_body(edit.card, "deny")):
        response = edit.client.post(url, json=stale)
        assert response.status_code == 409, response.text
    assert runs(edit) == after
    assert receipt(edit) == applied

    state = edit.client.get(edit.thread + "/state").json()["values"]
    prepared = edit.client.post(edit.thread + "/runs/regenerate/prepare", json={"message_id": state["messages"][-1]["id"]})
    prepared.raise_for_status()
    replay = {**_run_body(""), **{key: prepared.json()[key] for key in ("input", "checkpoint", "metadata")}}
    regenerated = edit.client.post(url, json=replay)
    regenerated.raise_for_status()
    assert regenerated.json()["messages"][-1]["type"] == "ai"
    assert receipt(edit) == applied
    edit.client.post(url, json=_run_body(FOLLOWUP)).raise_for_status()
    settled = runs(edit)
    assert edit.client.post(url, json=replay).status_code == 409
    assert runs(edit) == settled and receipt(edit) == applied


def test_continuing_without_a_decision_closes_the_edited_card_for_a_stale_tab(pending_edit, monkeypatch):
    from app.gateway import services

    edit = pending_edit
    url = edit.thread + "/runs/wait"
    open_state = edit.client.get(edit.thread + "/state").json()
    response = edit.client.post(url, json=_run_body(FOLLOWUP))
    response.raise_for_status()
    assert FOLLOWUP_REPLY in str(response.json()["messages"][-1]["content"])
    dismissed = edit.client.get(edit.thread + "/state").json()["values"]["messages"]
    before = runs(edit)
    stale = edit.client.post(url, json=answer_body(edit.card, "allow_temporary"))
    assert stale.status_code == 409, stale.text
    assert receipt(edit) == (None, None)
    assert runs(edit) == before

    # A peer can finish the ordinary follow-up between the initial checkpoint
    # read and the durable reservation. Let preflight see the real earlier
    # snapshot; the worker holding the slot must still read today's head.
    verify = services._require_current_network_card
    checks = []

    async def verify_after_peer_commit(*args, **kwargs):
        checks.append(1)
        if len(checks) == 1:
            with monkeypatch.context() as earlier:
                config = {"configurable": {"checkpoint_id": open_state["checkpoint_id"]}}
                snapshot = SimpleNamespace(config=config, values=open_state["values"])
                earlier.setattr(services, "build_thread_checkpoint_state_accessor", AsyncMock(return_value=(SimpleNamespace(aget=AsyncMock(return_value=snapshot)), config)))
                return await verify(*args, **kwargs)
        return await verify(*args, **kwargs)

    monkeypatch.setattr(services, "_require_current_network_card", verify_after_peer_commit)
    raced = edit.client.post(url, json=answer_body(edit.card, "allow_temporary"))
    raced.raise_for_status()
    assert raced.json()["status"] == "error"
    assert len(checks) == 2 and receipt(edit) == (None, None)
    state = edit.client.get(edit.thread + "/state").json()["values"]
    assert state["messages"] == dismissed


def test_existing_card_with_later_assistant_text_can_still_be_answered(source_turn, monkeypatch):
    from deerflow.sandbox import middleware

    source = source_turn
    url = source.thread + "/runs/wait"
    # Recreate the historical graph behavior, including its real persisted
    # assistant response after the tool card. Restore current behavior for the answer.
    with monkeypatch.context() as legacy:
        legacy.setattr(middleware, "_has_pending_network_notice", lambda *_: False)
        edited = source.client.post(url, json=_prepare(source, EDITED))
        edited.raise_for_status()
    messages = edited.json()["messages"]
    assert messages[-1]["type"] == "ai"
    [source.card] = [message["artifact"]["human_input"] for message in messages if (message.get("artifact") or {}).get("human_input")]
    human = next(message for message in messages if message["type"] == "human" and EDITED in str(message["content"]))
    repeat = source.client.post(source.thread + "/runs/edit-regenerate/prepare", json={"human_message_id": human["id"], "replacement_text": "Another edit"})
    assert repeat.status_code == 409, repeat.text
    assert receipt(source) == (None, None)
    source.client.post(url, json=answer_body(source.card, "deny")).raise_for_status()
    assert receipt(source)[0] == "deny"


def test_custom_allowlist_provider_without_receipt_reader_remembers_a_rolled_back_answer(pending_edit, monkeypatch):
    from deerflow.runtime.runs.manager import RunManager
    from deerflow.sandbox.sandbox_provider import SandboxProvider

    edit = pending_edit
    url = edit.thread + "/runs/wait"
    answer = answer_body(edit.card, "deny")
    monkeypatch.setattr(ItinerarySandbox, "network_policy_request_pending", SandboxProvider.network_policy_request_pending)
    before = runs(edit)
    with monkeypatch.context() as switched:
        switched.setattr(ItinerarySandbox, "sandbox_network_mode", lambda _: "open")
        assert edit.client.post(url, json=answer).status_code == 409
    original_list = RunManager.list_by_thread
    other_owner = SimpleNamespace(user_id="another-customer", run_id="unrelated", kwargs={"input": answer["input"]})

    async def with_unrelated_record(manager, thread_id, **options):
        records = await original_list(manager, thread_id, **options)
        if options.get("require_store"):
            assert options["raise_on_store_error"] and options["user_id"]
            return [other_owner, *records]
        return records

    async def incomplete_page(_manager, _thread_id, **options):
        return [other_owner] * options["limit"]

    with monkeypatch.context() as unavailable:
        unavailable.setattr(RunManager, "list_by_thread", incomplete_page)
        assert edit.client.post(url, json=answer).status_code == 503
    assert runs(edit) == before and receipt(edit) == (None, None)
    with monkeypatch.context() as held:
        held.setattr(RunManager, "list_by_thread", with_unrelated_record)
        held.setattr("_edited_approval_gateway.HOLD_MODEL_ON", answer["input"]["messages"][0]["content"])
        accepted = _cancel_at_model(edit, answer, action="rollback")
    assert receipt(edit)[0] == "deny"
    assert edit.client.get(edit.thread + "/state").json()["values"]["messages"][-1]["artifact"]["human_input"] == edit.card
    assert edit.client.post(url, json=answer).status_code == 409
    assert runs(edit) == [accepted, *before]


def test_revoked_session_cannot_answer_an_edited_network_card(pending_edit):
    edit = pending_edit
    url = edit.thread + "/runs/wait"
    before = runs(edit)
    # One browser changes the account password; the other still has its original session.
    with httpx.Client(base_url=edit.client.base_url, cookies=edit.client.cookies, headers={"X-CSRF-Token": edit.client.headers["X-CSRF-Token"]}, timeout=60) as renewed:
        renewed.post("/api/v1/auth/change-password", json={"current_password": "very-strong-password-123", "new_password": "replacement-password-456"}).raise_for_status()
        renewed.headers["X-CSRF-Token"] = renewed.cookies["csrf_token"]
        answer = answer_body(edit.card, "deny")
        refused = edit.client.post(url, json=answer)
        assert refused.status_code == 401, refused.text
        assert receipt(edit) == (None, None)
        listed = renewed.get(edit.thread + "/runs")
        listed.raise_for_status()
        assert [run["run_id"] for run in listed.json()] == before
        renewed.post(url, json=answer).raise_for_status()
        assert receipt(edit)[0] == "deny"

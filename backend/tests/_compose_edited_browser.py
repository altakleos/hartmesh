"""Exercise edit, decision and continued chat through a signed Chromium page."""

import json
import re
import time
from contextlib import suppress
from urllib.parse import urlsplit

ORIGINAL = "Summarize the old itinerary."
ORIGINAL_REPLY = "The old itinerary is ready."
EDITED = "Check the revised itinerary online."
HOST = "itinerary.example"
DECISION_REPLY = "The network decision was received."
DECISION_ARTIFACT = "itinerary-decision.txt"
FOLLOWUP = "Which itinerary are we discussing?"
FOLLOWUP_REPLY = "We are discussing the revised itinerary."


def message_text(message):
    content = message.get("content", "")
    if isinstance(content, str):
        return content
    return "".join(block["text"] for block in content if isinstance(block, dict) and block.get("type") == "text")


def record_reply_failure(page, reply, session, endpoint, decision, evidence):
    def describe(message):
        extra = message.get("additional_kwargs") or {}
        return {"id": message.get("id"), "role": message.get("type"), "runtime_presentation": extra.get("presented_by") == "runtime"}

    facts = {}
    with suppress(Exception):
        facts["rendered"] = reply.evaluate_all("""matches => matches.map(node => ({
            tag: node.tagName,
            group: node.closest('[data-message-group-index]')?.getAttribute('data-message-group-index'),
            assistant: Boolean(node.closest('[data-assistant-turn]')),
            visible: Boolean(node.getClientRects().length),
        }))""")
    with suppress(Exception):
        rows = session.request("GET", endpoint + "/messages/page", timeout=8).json()["data"]
        facts["history"] = [dict(describe(row["content"]), run_id=row["run_id"], seq=row["seq"]) for row in rows if message_text(row["content"]) == DECISION_REPLY]
    with suppress(Exception):
        state = session.request("GET", endpoint + "/state", timeout=8).json()["values"]["messages"]
        facts["checkpoint"] = [describe(message) for message in state if message_text(message) == DECISION_REPLY]
    with suppress(Exception):
        (evidence / f"edited-{decision}-reply-failure.json").write_text(json.dumps(facts, indent=2), encoding="utf-8")
        page.screenshot(path=evidence / f"edited-{decision}-reply-failure.png", timeout=8_000)


def edit_and_answer(page, session, origin, thread_id, decision, read_policy, evidence=None, *, read_effect=None):
    from playwright.sync_api import expect

    endpoint = f"/api/threads/{thread_id}"
    stream = f"/api/langgraph/threads/{thread_id}/runs/stream"
    transcript = page.get_by_test_id("main-message-list")
    decision_reply = transcript.get_by_text(DECISION_REPLY, exact=True)

    def post_response(path):
        return page.expect_response(lambda response: response.request.method == "POST" and urlsplit(response.url).path == path, timeout=90_000)

    def run_id(response):
        assert response.ok, f"Run stream returned HTTP {response.status}: {response.text()[:500]}"
        location = response.header_value("content-location")
        assert location and location.startswith(endpoint + "/runs/"), location
        return location.rsplit("/", 1)[-1]

    def history():
        return session.request("GET", endpoint + "/messages/page").json()["data"]

    def wait_success(run):
        deadline = time.monotonic() + 60
        while True:
            status = session.request("GET", endpoint + "/runs/" + run).json()["status"]
            if status == "success":
                return
            assert status in {"pending", "running"}, (run, status)
            assert time.monotonic() < deadline, (run, status)
            time.sleep(0.2)

    def send(text):
        composer = page.get_by_role("textbox", name="Message", exact=True)
        composer.fill(text, timeout=30_000)
        with post_response(stream) as submitted:
            page.get_by_role("button", name="Send", exact=True).click(timeout=30_000)
        return run_id(submitted.value)

    def expect_edited_history():
        replacement = transcript.get_by_text(EDITED, exact=True)
        expect(replacement).to_be_visible(timeout=30_000)
        expect(replacement).to_have_count(1)
        expect(transcript.get_by_text(ORIGINAL, exact=True)).to_have_count(0)
        expect(transcript.get_by_text(ORIGINAL_REPLY, exact=True)).to_have_count(0)
        return replacement.inner_text()

    page.goto(f"{origin}/workspace/chats/{thread_id}", wait_until="domcontentloaded", timeout=30_000)
    source_run = send(ORIGINAL)
    expect(transcript.get_by_text(ORIGINAL_REPLY, exact=True)).to_be_visible(timeout=60_000)
    wait_success(source_run)
    transcript.get_by_text(ORIGINAL, exact=True).hover()
    edit_label = "Edit my message and ask again"
    transcript.get_by_role("button", name=edit_label, exact=True).click()
    editor = transcript.get_by_role("textbox", name=edit_label, exact=True)
    expect(editor).to_have_value(ORIGINAL)
    editor.fill(EDITED)
    with post_response(stream) as rerun, post_response(endpoint + "/runs/edit-regenerate/prepare") as prepared_edit:
        page.get_by_role("button", name="Update and rerun", exact=True).click()
    prepared = prepared_edit.value
    assert prepared.ok, f"Edit preparation returned HTTP {prepared.status}: {prepared.text()[:500]}"
    prepared = prepared.json()
    assert prepared["target_run_id"] == source_run
    edit_run = run_id(rerun.value)
    card = transcript.get_by_test_id("human-input-card")
    approve = card.get_by_role("button", name=re.compile(r"^Allow for \d+ (minutes|seconds)$"))
    decline = card.get_by_role("button", name="Deny this request", exact=True)
    lifetime = card.get_by_role("button", name="Allow until this sandbox closes", exact=True)

    def expect_open_card():
        expect(card).to_contain_text(HOST, timeout=90_000)
        expect(approve).to_be_enabled(timeout=90_000)
        expect(decline).to_be_enabled()
        expect(lifetime).to_be_enabled()
        return expect_edited_history()

    before_refresh = expect_open_card()
    wait_success(edit_run)
    page.reload(wait_until="domcontentloaded", timeout=30_000)
    after_refresh = expect_open_card()
    rows = history()
    assert source_run not in {row["run_id"] for row in rows}
    (replacement,) = [row["content"] for row in rows if row["run_id"] == edit_run and message_text(row["content"]) == EDITED]
    assert replacement["id"].removesuffix("__user") == prepared["replacement_human_message_id"].removesuffix("__user")
    ((request_row, request),) = [(row, row["content"]["artifact"]["human_input"]) for row in rows if (row["content"].get("artifact") or {}).get("human_input", {}).get("source") == "sandbox_network"]
    assert request_row["run_id"] == edit_run
    assert request["details"]["host"] == HOST
    pending = read_policy(request["request_id"])
    assert pending["event"]["decision"] is None and pending["grant"] is None
    if evidence:
        page.screenshot(path=evidence / f"edited-{decision}-request.png")

    choice = approve if decision == "allow_temporary" else decline
    receipt = f"“{choice.inner_text()}” was selected for {HOST}:{request['details']['port']}."
    if decision == "deny":
        receipt += " Other permissions are unchanged."
    with post_response(stream) as answered:
        choice.click()
    answer = answered.value
    continuation = run_id(answer)
    answer_body = answer.request.post_data_json
    (control_message,) = answer_body["input"]["messages"]
    control = control_message["additional_kwargs"]
    assert control["hide_from_ui"] is True
    decision_response = control["human_input_response"]
    assert (decision_response["source"], decision_response["request_id"], decision_response["option_id"]) == ("sandbox_network", request["request_id"], decision)
    expect(decision_reply).to_be_visible(timeout=60_000)
    wait_success(continuation)
    committed = read_policy(request["request_id"])
    assert committed["event"]["decision"] == decision and committed["event"]["decided_at"]
    assert (committed["grant"] is not None) == (decision == "allow_temporary")
    effect = read_effect() if read_effect else None

    # Re-submit the exact captured card answer as fresh stale input through Chromium.
    # Dropping the transport key exercises stale-card detection rather than keyed reuse.
    csrf = answer.request.header_value("x-csrf-token")
    assert csrf
    stale = page.request.post(f"{origin}{stream}", data=answer_body, headers={"X-CSRF-Token": csrf}, timeout=30_000)
    assert stale.status == 409, f"Stale card returned HTTP {stale.status}: {stale.text()[:500]}"
    assert read_policy(request["request_id"]) == committed

    page.reload(wait_until="domcontentloaded", timeout=30_000)
    expect_edited_history()
    expect(card.get_by_text("Answered", exact=True)).to_be_visible(timeout=30_000)
    expect(card.get_by_text(receipt, exact=True)).to_be_visible()
    expect(card.get_by_role("button", include_hidden=True)).to_have_count(0)
    expect(transcript.get_by_text(message_text(control_message), exact=True)).to_have_count(0)
    shows_presentation = None
    try:
        expect(decision_reply).to_have_count(1, timeout=30_000)
        expect(decision_reply).to_be_visible()
        if read_effect:
            reply_group = transcript.locator("[data-message-group-index]").filter(has=page.get_by_text(DECISION_REPLY, exact=True))
            expect(reply_group).to_have_count(1)
            # The current presentation may group the reply's returned files
            # separately from its text. They still precede its reply actions.
            open_label = f"Open {DECISION_ARTIFACT}, Text document"
            open_file = page.get_by_role("button", name=open_label, exact=True)
            file_row = transcript.get_by_role("listitem").filter(has=open_file)
            if decision == "allow_temporary":
                expect(file_row).to_have_count(1, timeout=30_000)
                expect(file_row.get_by_role("button", name=open_label, exact=True)).to_be_visible()
                file_group = file_row.locator("xpath=ancestor::*[@data-message-group-index][1]")
                actions_group = transcript.locator("[data-message-group-index]").filter(has=page.get_by_test_id("latest-reply-actions"))
                reply_index = int(reply_group.get_attribute("data-message-group-index"))
                file_index = int(file_group.get_attribute("data-message-group-index"))
                actions_index = int(actions_group.get_attribute("data-message-group-index"))
                assert reply_index <= file_index <= actions_index
                with page.expect_download() as received:
                    file_row.get_by_role("button", name=f"Download {DECISION_ARTIFACT}", exact=True).click()
                download = received.value
                href = urlsplit(download.url)
                assert href.path == f"{endpoint}/artifacts/mnt/user-data/outputs/{DECISION_ARTIFACT}"
                assert href.query == "download=true"
                assert download.suggested_filename == DECISION_ARTIFACT
                assert download.path().read_bytes() == b"approved once\n"
                shows_presentation = True
            else:
                expect(file_row).to_have_count(0)
                expect(transcript.get_by_text(DECISION_ARTIFACT, exact=True)).to_have_count(0)
                shows_presentation = False
    except AssertionError:
        if evidence:
            record_reply_failure(page, decision_reply, session, endpoint, decision, evidence)
        raise
    visible_decision = decision_reply.inner_text()
    followup_run = send(FOLLOWUP)
    followup_reply = transcript.get_by_text(FOLLOWUP_REPLY, exact=True)
    expect(followup_reply).to_be_visible(timeout=60_000)
    wait_success(followup_run)
    expect_edited_history()
    if read_effect:
        assert read_effect() == effect
    if evidence:
        page.screenshot(path=evidence / f"edited-{decision}-continued.png")

    rows = history()
    (decision_row,) = [row for row in rows if (row["content"].get("additional_kwargs") or {}).get("human_input_response", {}).get("request_id") == request["request_id"]]
    assert decision_row["run_id"] == continuation
    assert decision_row["content"]["additional_kwargs"]["human_input_response"] == decision_response
    assert request_row["seq"] < decision_row["seq"]
    assert [message_text(row["content"]) for row in rows if row["run_id"] == followup_run] == [FOLLOWUP, FOLLOWUP_REPLY]
    runs = session.request("GET", endpoint + "/runs").json()
    assert {run["run_id"]: run["status"] for run in runs} == dict.fromkeys((source_run, edit_run, continuation, followup_run), "success")
    edit_record = next(run for run in runs if run["run_id"] == edit_run)
    assert edit_record["metadata"]["regenerate_from_run_id"] == source_run and edit_record["metadata"]["replay_kind"] == "edit"
    return {
        "thread_id": thread_id,
        "source_run_id": source_run,
        "edit_run_id": edit_run,
        "continuation_run_id": continuation,
        "followup_run_id": followup_run,
        "replacement_message_id": replacement["id"],
        "request_id": request["request_id"],
        "decision": decision,
        "policy": committed,
        "stale_status": stale.status,
        "visible_replacement_before_refresh": before_refresh,
        "visible_replacement": after_refresh,
        "visible_decision_reply": visible_decision,
        "visible_followup": followup_reply.inner_text(),
        "presentation_in_reply": shows_presentation,
        "artifact": effect,
    }

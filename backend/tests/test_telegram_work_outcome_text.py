"""Product wording distinguishes conclusive refusals from unknown actions."""

from types import SimpleNamespace

import pytest

from app.telegram_bots import errors
from app.telegram_bots.authority import CeilingRefused
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, NotGiver


class UnprintableDenied(AgentDenied):
    def __str__(self):
        raise AssertionError("exception wording must not be inspected")


@pytest.mark.parametrize("kind,key", [("respond", "denied.respond"), ("decide", "denied.decide"), ("accept", "denied.accept"), ("changes_requested", "denied.changes"), ("route", "denied.other"), ("other", "denied.other")])
def test_denial_uses_kind_and_class_without_exception_wording(kind, key):
    assert errors.text_key_for(kind, UnprintableDenied("private words")) == key


@pytest.mark.parametrize("kind", ["respond", "decide", "accept", "changes_requested", "stop", "other"])
def test_a_missing_account_permission_never_names_the_owner(kind):
    """What the account may do is not who owns the synth, so no action gives an owner-only sentence for it."""
    assert errors.text_key_for(kind, CeilingRefused()) == "denied.permission"
    assert errors.text_key_for(kind, UnprintableDenied("private words", reason="not-owner")) != "denied.permission"


@pytest.mark.parametrize("kind", ["respond", "decide", "accept", "changes_requested", "stop", "other"])
def test_an_account_without_access_says_the_synth_is_not_available(kind):
    from app.telegram_bots.authority import AccessOff

    assert errors.text_key_for(kind, AccessOff()) == "access.agent_off"


@pytest.mark.parametrize("kind,key", [("respond", "denied.respond"), ("decide", "denied.decide"), ("accept", "denied.accept"), ("changes_requested", "denied.changes")])
@pytest.mark.parametrize("refusal", [AgentDenied("private words", reason="not-owner"), AgentDenied("private words", reason="ownerless")])
def test_what_is_not_this_persons_to_do_is_said_and_not_offered_again(kind, key, refusal):
    assert errors.text_key_for(kind, refusal) == key
    assert errors.text_key_for(kind, NotGiver()) == "denied.not_giver"


@pytest.mark.parametrize("kind", ["decide", "accept"])
def test_unresolved_attempt_is_a_conclusive_refusal_without_automatic_retry(kind):
    assert errors.text_key_for(kind, AgentConflict("arbitrary wording", reason="attempt-unresolved")) == "decide.wait"
    assert errors.text_key_for(kind, AgentConflict("attempt-unresolved in text only")) == "stale.changed_resend"


def test_unknown_exception_is_never_called_a_failed_action():
    assert errors.text_key_for("respond", TimeoutError("denied")) == "act.unconfirmed"
    assert errors.text_key_for("route", AgentConflict("private")) == "tap.failed"


def act(kind="respond", state="done", reason=None, **body):
    return SimpleNamespace(kind=kind, state=state, reason=reason, body=body)


@pytest.mark.parametrize("permissions,expected", [("shared", "ask.cant_saved"), ("owner", "ask.cant_saved_manager")])
@pytest.mark.parametrize("disposition", ["cannot_provide", "wrong_recipient"])
def test_cannot_reason_uses_the_owners_wording_whatever_was_saved(permissions, expected, disposition):
    from app.telegram_bots.work_outcomes import outcome_text

    cannot = outcome_text(act(disposition=disposition), purpose="information", permissions=permissions, attempt_status=None)
    assert cannot.key == expected and cannot.open_assignment == (permissions == "owner")


@pytest.mark.parametrize("running", [True, False])
def test_supplied_answer_distinguishes_running_from_saved_for_later(running):
    from app.telegram_bots.work_outcomes import outcome_text

    shown = outcome_text(act(disposition="supplied", text="Exact <answer>"), purpose="information", permissions="shared", attempt_status="running" if running else None)
    assert shown.key == ("ask.saved_running" if running else "ask.saved_next")
    assert shown.open_assignment != running and shown.echo == "Exact <answer>"


@pytest.mark.parametrize("purpose", ["decision", "review"])
def test_plain_reply_to_management_request_is_only_a_comment(purpose):
    from app.telegram_bots.work_outcomes import outcome_text

    shown = outcome_text(act(disposition="supplied", text="A comment"), purpose=purpose, permissions="owner", attempt_status=None)
    assert shown.key == "decide.comment_saved" and not shown.open_assignment and shown.echo is None


def test_unknown_pending_keeps_waiting_and_uncertain_offers_exact_action_retry():
    from app.telegram_bots.work_outcomes import outcome_text

    options = dict(purpose="information", permissions="owner", attempt_status=None)
    assert outcome_text(act(state="pending"), **options) is None
    uncertain = outcome_text(act(state="uncertain"), **options)
    assert uncertain.key == "act.unconfirmed" and uncertain.retry_action and not uncertain.open_assignment
    waiting = outcome_text(act("accept", state="pending", reason="attempt-unresolved"), **options)
    assert waiting.key == "decide.wait" and not waiting.retry_action


@pytest.mark.parametrize("locale", ["en", "zh-CN"])
def test_outcome_previews_escape_full_typed_content_and_keep_navigation_web_only(locale):
    from app.telegram_bots.work_outcomes import present_outcome

    note = "<unsafe & complete> " * 100 + "😀" * 2000
    result = present_outcome(act("changes_requested", note=note), purpose="review", permissions="owner", attempt_status=None, locale=locale, values={"name": "Taylor"})
    assert len(result.parts) > 1
    assert "".join(part["visible_text"] for part in result.parts).count("<unsafe & complete>") == 100
    assert all("<unsafe" not in part["html"] for part in result.parts)
    assert result.text.open_assignment and not result.text.retry_action


@pytest.mark.parametrize("kind", ["respond", "decide", "accept", "changes_requested"])
@pytest.mark.parametrize("reason,key", [("ceiling", "denied.permission"), ("access-off", "access.agent_off")])
def test_an_action_refused_for_the_account_says_so(kind, reason, key):
    from app.telegram_bots.work_outcomes import outcome_text

    assert outcome_text(act(kind, state="refused", reason=reason), purpose="review", permissions="owner", attempt_status=None).key == key


@pytest.mark.parametrize("kind,key", [("decide", "decide.saved_next"), ("accept", "review.done_line"), ("changes_requested", "review.changes_saved")])
def test_success_kind_selects_fixed_outcome(kind, key):
    from app.telegram_bots.work_outcomes import present_outcome

    shown = present_outcome(act(kind, note="Preserved request"), purpose="review", permissions="owner", attempt_status=None, locale="en", values={"name": "Taylor", "time": "10:20", "person": "Casey"})
    assert shown.text.key == key
    assert shown.parts


@pytest.mark.parametrize("status", ["starting", "stopping", "uncertain"])
def test_unsettled_attempt_does_not_promise_that_the_answer_will_be_read(status):
    from app.telegram_bots.work_outcomes import present_outcome

    shown = present_outcome(act(disposition="supplied", text="Answer"), purpose="information", permissions="shared", attempt_status=status, locale="en", values={"name": "Taylor"})
    assert shown.text.key == "ask.saved_waiting" and not shown.text.open_assignment
    assert "will read" not in "".join(part["visible_text"] for part in shown.parts)


@pytest.mark.parametrize("kind", ["respond", "decide"])
@pytest.mark.parametrize("status,continued,told", [(None, False, True), ("stopping", False, True), ("running", False, False), ("running", True, False)])
def test_who_answers_somebody_elses_task_is_told_who_can_resume_it(kind, status, continued, told):
    from app.telegram_bots.work_outcomes import present_outcome

    purpose = "decision" if kind == "decide" else "information"
    saved = act(kind, disposition="supplied", text="Answer", note="Note")
    shown = present_outcome(saved, purpose=purpose, permissions="owner", attempt_status=status, continued=continued, locale="en", values={"name": "Taylor"}, holder="casey", holder_name="Casey Morgan")
    assert ("Only Casey Morgan can resume it." in shown.parts[-1]["visible_text"]) == told
    assert not told or not shown.text.open_assignment


@pytest.mark.parametrize("kind,key", [("respond", "ask.saved"), ("decide", "decide.saved"), ("changes_requested", "review.changes_recorded")])
def test_later_web_activation_uses_only_confirmed_saved_effect_wording(kind, key):
    from app.telegram_bots.work_outcomes import present_outcome

    shown = present_outcome(act(kind, disposition="supplied", text="Answer", note="Note"), purpose="information", permissions="owner", attempt_status="running", continued=True, locale="en", values={"name": "Taylor"})
    assert shown.text.key == key
    assert "has not" not in "".join(part["visible_text"] for part in shown.parts)

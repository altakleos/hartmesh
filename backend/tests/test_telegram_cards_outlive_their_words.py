"""A card that was sent keeps working after its words were changed, and only then."""

from copy import deepcopy
from hashlib import sha256

import pytest
from _storage_spaces_test_support import operation
from _telegram_bot_test_support import make_update
from _telegram_repository_test_support import db as db
from sqlalchemy import func, select
from test_telegram_assignment_entrypoints import installed_prompt
from test_telegram_assignment_proposal_cards import proposal_cards as proposal_cards
from test_telegram_callback_commands import press
from test_telegram_work_interaction_delivery import guard_for, selected
from test_telegram_work_management_delivery import open_card, prepare_management
from test_telegram_work_preview_recovery import dispatch
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_telegram_work_start import prepare_startable
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots.assignment_answers import AssignmentAnswers
from app.telegram_bots.callbacks import CallbackRefused, start_refresh_keyboard
from app.telegram_bots.card_shape import same_buttons, same_parts, same_plan
from app.telegram_bots.producer import PermanentDeliveryError, ProductSourceRetired
from app.telegram_bots.texts import en, zh_cn
from deerflow.agent_instances.work_contract import WorkCommand
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow, TelegramInboundMarkRow, TelegramOutboxRow

# How these cards read in the release before "task".
BEFORE = {
    "assign.card_title": "New assignment for {name}",
    "assign.card_title_proposed": "Assignment proposed by {name}",
    "assign.just_answer_message": "Do this here in the conversation, without an assignment.",
    "work.change_title": "Changing this assignment for {name}. Tap Edit and say what should be different.",
    "work.withdraw_confirm": 'Withdraw "{objective_full}"? {name} will not work on this assignment. A withdrawn assignment can be reopened on the web.',
    "label.next_assignments": "Next assignments",
}
WORDINGS = ["an older release", "a later release"]


@pytest.fixture(params=WORDINGS)
def later(request, monkeypatch):
    """A card is written in one release. Call this, and the next release is running."""
    if request.param == "an older release":
        today = {key: en.TEXTS[key] for key in BEFORE}
        for key, words in BEFORE.items():
            monkeypatch.setitem(en.TEXTS, key, words)
        return lambda: [monkeypatch.setitem(en.TEXTS, key, words) for key, words in today.items()]

    def reword():
        for texts in (en.TEXTS, zh_cn.TEXTS):
            for key, words in list(texts.items()):
                monkeypatch.setitem(texts, key, "Reworded: " + words)

    return reword


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["assign_save", "assign_start"])
async def test_the_buttons_of_a_new_task_card_work_in_the_next_release(work_delivery, monkeypatch, later, action):
    e = work_delivery
    owner, _calls = await installed_prompt(e, monkeypatch)
    e.acts = owner.host.acts
    await prepare_startable(e, monkeypatch)
    e.clock.advance(1)
    try:
        assert await e.channel.handle_update(make_update(6141, account=e.link.chat_id, text="Review the handbook"))
        await e.channel._drain_ingress()
        async with e.db.sessions() as reader:
            mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 6141, e.link.chat_id))
            card = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["assignment_intent"]["draft_id"].as_string() == mark.route_target_id))
            e.identity = card.id
            before = await reader.scalar(select(func.count()).select_from(AgentWorkRow))
        await dispatch(e, 6142)
        assert not e.dispatch_errors, e.dispatch_errors
        button = await selected(e, action)
        later()
        e.channel.bot.request.enqueue("answerCallbackQuery", result=True)
        assert await e.channel.handle_update(press(e, 6143, button.id, message_id=6142))
        await e.channel._drain_ingress()
        async with e.db.sessions() as reader:
            saved = await reader.get(TelegramActRow, button.id)
            assert saved is not None and saved.state == "done"
            assert await reader.scalar(select(func.count()).select_from(AgentWorkRow)) == before + 1
            started = await reader.get(TelegramActRow, sha256((button.id + ":activate").encode()).hexdigest()[:32])
            assert (started is not None and started.state == "done") is (action == "assign_start")
        assert len(e.launches) == int(action == "assign_start")
    finally:
        await owner.stop()


@pytest.mark.asyncio
async def test_just_answer_works_in_the_next_release_and_keeps_the_words_of_the_press(proposal_cards, later):
    e = proposal_cards
    e.identity = await e.proposals.plan_terminal(e.proposal_record, e.link, guard=e.proposal_guard)
    await dispatch(e, 7543)
    button = await selected(e, "assign_answer")
    later()
    stage = await AssignmentAnswers(e.assignments).stage(e.link, button.id, update_id=8543, chat_id=e.link.chat_id, message_id=7543, message_thread_id=None, guard=e.proposal_guard)
    assert stage.text == en.TEXTS["assign.just_answer_message"]


@pytest.mark.asyncio
async def test_an_answer_waiting_during_an_update_is_read_after_it(proposal_cards, later):
    e = proposal_cards
    e.identity = await e.proposals.plan_terminal(e.proposal_record, e.link, guard=e.proposal_guard)
    await dispatch(e, 7543)
    button = await selected(e, "assign_answer")
    stage = await AssignmentAnswers(e.assignments).stage(e.link, button.id, update_id=8543, chat_id=e.link.chat_id, message_id=7543, message_thread_id=None, guard=e.proposal_guard)
    later()
    assert await e.sender.outbox.inbox.read_submission(e.link, stage, guard=e.proposal_guard) == stage


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "confirm", "act_kind"), [("work_withdraw", "work_withdraw_confirm", "cancel"), ("work_change", "work_change_save", "edit")])
async def test_the_cards_that_change_a_task_work_in_the_next_release(work_delivery, later, kind, confirm, act_kind):
    e = work_delivery
    plans, button = await prepare_management(e, kind)
    await open_card(e, plans, button)
    control = await selected(e, confirm)
    later()
    act = await plans.confirm(e.link, control.id, chat_id=e.link.chat_id, message_id=control.message_id, message_thread_id=None, guard=await guard_for(e))
    assert act.id == control.id and act.kind == act_kind


async def damaged(e, change):
    async with e.db.sessions.begin() as writer:
        row = await writer.get(TelegramOutboxRow, e.identity)
        payload, parts = deepcopy(row.payload), deepcopy(row.parts)
        change(payload, parts)
        row.payload, row.parts = payload, parts


def other_revision(payload, _parts):
    payload["work_news_basis"]["source"]["work"]["intent"]["expected_revision"] += 1


def other_button(payload, _parts):
    for keyboard in (payload["work_news_basis"]["keyboard"], payload["product_keyboard_basis"]):
        keyboard[0][0]["target_id"] = "f" * 32


def other_text(_payload, parts):
    parts[-1]["html"] = parts[-1]["visible_text"] = "Something the person never saw"


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [other_revision, other_button, other_text])
async def test_a_card_that_stands_for_something_else_is_refused_in_any_wording(work_delivery, later, change):
    e = work_delivery
    plans, button = await prepare_management(e, "work_withdraw")
    await open_card(e, plans, button)
    control = await selected(e, "work_withdraw_confirm")
    later()
    await damaged(e, change)
    with pytest.raises((CallbackRefused, ProductSourceRetired, PermanentDeliveryError)):
        await plans.confirm(e.link, control.id, chat_id=e.link.chat_id, message_id=control.message_id, message_thread_id=None, guard=await guard_for(e))
    async with e.db.sessions() as reader:
        assert await reader.get(TelegramActRow, control.id) is None
        assert (await reader.get(TelegramCallbackRow, control.id)).consumed_at is None


@pytest.mark.asyncio
async def test_a_task_changed_since_its_card_was_sent_is_not_withdrawn_from_it(work_delivery, later):
    e = work_delivery
    plans, button = await prepare_management(e, "work_withdraw")
    await open_card(e, plans, button)
    control = await selected(e, "work_withdraw_confirm")
    later()
    now = await e.human.work.get(actor=e.actor, instance_id=e.instance.id, work_id=e.work["id"])
    request = WorkCommand(operation_id=operation(), expected_revision=now["revision"], expected_assignment_revision=now["assignment_revision"], action="edit", objective="Review the appendix only")
    await e.human.work.command(actor=e.actor, instance_id=e.instance.id, work_id=e.work["id"], request=request)
    with pytest.raises((CallbackRefused, ProductSourceRetired, PermanentDeliveryError)):
        await plans.confirm(e.link, control.id, chat_id=e.link.chat_id, message_id=control.message_id, message_thread_id=None, guard=await guard_for(e))


def text(words, index=0, **other):
    return {"kind": "text", "html": words, "visible_text": words, "protect_content": False, "source_ref": {"key": "a.card", "values": {"id": "one", "part": index}}, **other}


def test_a_card_may_need_more_messages_in_other_words():
    long = [text("The first half", 0), text("the second", 1, stored_keyboard=True)]
    short = [text("All of it", 0, stored_keyboard=True)]
    assert same_parts(long, short) and same_parts(short, long)


@pytest.mark.parametrize(
    "stored",
    [
        [],
        [text("All of it")],
        [text("All of it", protect_content=True, stored_keyboard=True)],
        [text("All of it", source_ref={"key": "a.card", "values": {"id": "two", "part": 0}}, stored_keyboard=True)],
        [text("All of it", stored_keyboard=True), {"kind": "photo", "files": [], "source_ref": {"key": "a.card", "values": {"id": "one", "part": 1}}}],
    ],
)
def test_a_card_that_differs_in_more_than_words_is_another_one(stored):
    try:
        same = same_parts(stored, [text("All of it", stored_keyboard=True)])
    except ValueError:
        same = False
    assert not same


@pytest.mark.parametrize("damage", [{"visible_text": "Other words"}, {"html": None}, {"source_ref": {"key": "a.card", "values": {"id": "one", "part": 3}}}])
def test_a_damaged_message_is_no_card(damage):
    with pytest.raises(ValueError):
        same_parts([{**text("All of it"), **damage}], [text("All of it")])


def test_comparing_leaves_the_card_as_it_was():
    files = [{"filename": "a file", "source": None}, {"filename": "notes.txt", "source": {"id": "one"}}]
    stored = [{"kind": "document", "files": files}]
    before = deepcopy(stored)
    assert same_parts(stored, [{"kind": "document", "files": [{**files[0], "filename": "one file"}, files[1]]}])
    assert not same_parts(stored, [{"kind": "document", "files": [files[0], {**files[1], "filename": "other.txt"}]}])
    assert stored == before


def test_a_button_is_what_it_does_and_not_what_it_says():
    start = {"label": "label.start", "kind": "work_start", "target_kind": "work", "target_id": "one", "payload": {"work_id": "one"}, "expires_at": None}
    renamed = {**start, "label": "label.choice", "label_values": {"label": "Go"}}
    assert same_buttons([[start]], [[renamed]]) and start_refresh_keyboard([[start]], [[renamed]])
    for other in ([[{**start, "target_id": "two"}]], [[{**start, "kind": "work_change"}]], [[start, start]], [[start], [start]], []):
        assert not same_buttons([[start]], other) and not start_refresh_keyboard([[start]], other)


def test_a_message_planned_again_after_an_update_is_the_stored_one():
    plan = {"finish_route": False, "parts": [text("Old words")], "keyboard": []}
    assert same_plan(plan, {**plan, "parts": [text("New words")]})
    assert not same_plan(plan, {**plan, "finish_route": True})
    assert not same_plan(None, plan)

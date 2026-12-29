"""A hand-over that holds what a person said, and no reply, is learned from.

The scripted model keeps every sentence of ``FACTS`` found in its input and records what it
was shown, so a sentence shown twice was learned twice.
"""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage
from test_cleared_memory_stays_cleared import Chat as ClearedChat
from test_cleared_memory_stays_cleared import at_home as at_home
from test_compaction_learns_once import NEOVIM, RUST, TEA, Chat, _no_timers, human, reply, tool_step
from test_memory_clearing_records import url as url

from deerflow.agents.memory.backends.deermem.deermem.core import message_processing
from deerflow.utils.messages import IMPORTED_HISTORY_KEY, SENDER_KIND_HOST, SENDER_KIND_KEY, SENDER_KIND_PERSON, SENDER_KIND_STRANGER, SENDER_KIND_UNKNOWN, SENDER_KINDS, SUMMARY_MESSAGE_NAME


@pytest.fixture
def chat(tmp_path, monkeypatch):
    with _no_timers():
        yield Chat(tmp_path, monkeypatch)


def failed(message_id: str) -> AIMessage:
    return AIMessage(content="The model could not be reached.", id=message_id, additional_kwargs={"deerflow_error_fallback": True})


def answer(text: str, message_id: str = "clarified"):
    response = {"version": 1, "kind": "human_input_response", "source": "ask_clarification", "request_id": "r1", "response_kind": "text", "value": text}
    return human(text, message_id, hide_from_ui=True, human_input_response=response)


def shown(chat: Chat, fact: str) -> int:
    return sum(text.count(fact) for text in chat.model.shown)


def test_a_conversation_continued_from_a_copy_learns_what_the_person_says(chat):
    chat.messages = [human("Copied question.", "c1", **{IMPORTED_HISTORY_KEY: "share"}), reply("c2", RUST), human(TEA, "q1"), reply("a1", RUST)]
    chat.end_run()
    chat.save()

    assert chat.remembered() == {TEA}
    assert RUST not in chat.model.shown[0] and "Copied question." not in chat.model.shown[0]


@pytest.mark.parametrize(
    "messages",
    [[human(TEA, "q1")], [human(TEA, "q1"), failed("a1")], [human(TEA, "q1"), *tool_step(1)], [human("Which drink?", "q0"), answer(TEA)]],
    ids=["unanswered", "failed", "only-tool-calls", "clarification-answer"],
)
def test_what_a_person_said_is_learned_without_a_reply_and_only_once(chat, messages):
    chat.messages = list(messages)
    chat.end_run()
    chat.save()
    assert chat.remembered() == {TEA}

    chat.end_run()
    chat.save()
    chat.messages += [human(RUST, "q9"), reply("a9")]
    chat.end_run()
    chat.save()

    assert chat.remembered() == {TEA, RUST}
    assert shown(chat, TEA) == 1


def test_a_compacted_part_without_a_reply_is_learned_and_not_again_afterwards(chat):
    # The question that is being answered stays in the conversation; an earlier one goes.
    chat.messages = [human(TEA, "q1"), *tool_step(1), human("Go on.", "q2"), *tool_step(2)]
    chat.compact(keep=2)
    assert "q1" not in [message.id for message in chat.messages]
    chat.save()
    assert chat.remembered() == {TEA}

    chat.messages += [reply("a1")]
    chat.end_run()
    chat.save()

    assert shown(chat, TEA) == 1


NOT_A_PERSON = (SENDER_KIND_HOST, SENDER_KIND_STRANGER, SENDER_KIND_UNKNOWN)

NOBODY_SPOKE = {
    "hidden-note": [human(TEA, "h1", hide_from_ui=True)],
    "failed-hidden-run": [human(TEA, "h1", hide_from_ui=True), failed("a1")],
    "old-summary": [human(TEA, "h1").model_copy(update={"name": SUMMARY_MESSAGE_NAME})],
    **{f"sent-by-{kind}": [human(TEA, "h1", **{SENDER_KIND_KEY: kind})] for kind in NOT_A_PERSON},
    "a-reply-alone": [human(TEA, "h1", hide_from_ui=True), reply("a1", RUST)],
    "upload-only": [human("<current_uploads>\nnotes.pdf\n</current_uploads>", "h1")],
    "picture-only": [human("", "h1")],
}


@pytest.mark.parametrize("by_compaction", [False, True], ids=["after-a-run", "compacting"])
@pytest.mark.parametrize("messages", NOBODY_SPOKE.values(), ids=NOBODY_SPOKE.keys())
def test_no_model_is_asked_when_nobody_said_anything(chat, messages, by_compaction):
    chat.messages = list(messages)
    if by_compaction:
        chat.messages += [*tool_step(1), human("Go on.", "later"), *tool_step(2)]
        chat.compact(keep=2)
        assert "h1" not in [message.id for message in chat.messages]
    else:
        chat.end_run()
    assert chat.memory._queue.pending_count == 0
    chat.save()

    assert chat.model.shown == []


@pytest.mark.parametrize("kind", NOT_A_PERSON)
def test_an_answered_run_is_learned_as_before_whoever_sent_it(chat, kind):
    chat.messages = [human(TEA, "h1", **{SENDER_KIND_KEY: kind}), reply("a1", RUST)]
    chat.end_run()
    chat.save()

    assert chat.remembered() == {TEA, RUST}


def test_a_persons_stamped_message_teaches_without_a_reply(chat):
    chat.messages = [human(TEA, "q1", **{SENDER_KIND_KEY: SENDER_KIND_PERSON})]
    chat.end_run()
    chat.save()

    assert chat.remembered() == {TEA}


def test_what_is_left_of_a_compacted_part_has_to_hold_something_too(chat):
    """What was learned is taken out first. What stays of the part is the host's input alone."""
    chat.messages = [human(TEA, "q1"), reply("a1")]
    chat.end_run()
    chat.save()

    chat.messages += [human("Work on the task.", "h1", **{SENDER_KIND_KEY: SENDER_KIND_HOST}), *tool_step(1), human("Go on.", "q2"), *tool_step(2)]
    chat.compact(keep=2)
    assert "h1" not in [message.id for message in chat.messages]
    chat.save()

    assert len(chat.model.shown) == 1


def test_nothing_from_before_a_clearing_is_learned_without_a_reply(at_home):
    async def body(home):
        chat = ClearedChat(home)
        chat.ask(TEA)
        chat.messages[0].additional_kwargs[IMPORTED_HISTORY_KEY] = "share"
        chat.ask(TEA)
        await home.clear()
        await chat.end_run()
        await home.save()
        assert home.model.shown == [] and await chat.remembered() == set()

        chat.ask(RUST)
        await chat.end_run()
        await home.save()
        assert await chat.remembered() == {RUST}
        assert len(home.model.shown) == 1 and TEA not in home.model.shown[0]

    at_home(body)


WORDLESS = {
    **{f"sent-by-{kind}": human("Work on the task.", "x", **{SENDER_KIND_KEY: kind}) for kind in NOT_A_PERSON},
    "old-summary": human("Earlier talk.", "x").model_copy(update={"name": SUMMARY_MESSAGE_NAME}),
    "picture-only": human("", "x"),
}


@pytest.mark.parametrize("by_compaction", [False, True], ids=["after-a-run", "compacting"])
@pytest.mark.parametrize("wordless", WORDLESS.values(), ids=WORDLESS.keys())
def test_no_model_is_asked_when_only_what_nobody_said_is_new(chat, wordless, by_compaction):
    """What is left after the learned part is what counts, not the whole conversation."""
    chat.messages = [human(TEA, "q1")]
    chat.end_run()
    chat.save()
    assert len(chat.model.shown) == 1

    for turn in range(4):
        chat.messages += [wordless.model_copy(update={"id": f"x{turn}"}), failed(f"f{turn}")]
        if by_compaction:
            chat.messages += [*tool_step(2 * turn), human("", f"g{turn}"), *tool_step(2 * turn + 1)]
            chat.compact(keep=2)
        else:
            chat.end_run()
        chat.save()

    assert len(chat.model.shown) == 1


def test_the_backend_and_the_host_spell_the_stamp_alike():
    assert (message_processing._SENDER_KIND_KEY, message_processing._SENDER_KIND_PERSON) == (SENDER_KIND_KEY, SENDER_KIND_PERSON)
    assert set(NOT_A_PERSON) == SENDER_KINDS - {SENDER_KIND_PERSON}


@pytest.mark.parametrize("by_compaction", [False, True], ids=["after-a-run", "compacting"])
@pytest.mark.parametrize("kind", NOT_A_PERSON)
def test_beside_a_persons_words_what_others_sent_is_left_out_while_nothing_is_answered(chat, kind, by_compaction):
    chat.messages = [human(NEOVIM, "s1", **{SENDER_KIND_KEY: kind}), failed("f1"), human(TEA, "q1")]
    if by_compaction:
        chat.messages += [*tool_step(1), human("", "later"), *tool_step(2)]
        chat.compact(keep=2)
    else:
        chat.end_run()
    chat.save()

    assert chat.remembered() == {TEA}
    assert shown(chat, NEOVIM) == 0


def test_what_stands_before_a_reply_is_handed_over_whole_and_what_follows_it_is_not(chat):
    stranger = {SENDER_KIND_KEY: SENDER_KIND_STRANGER}
    chat.messages = [human(NEOVIM, "s1", **stranger), failed("f1"), human(TEA, "q1"), reply("a1"), human(RUST, "s2", **stranger), failed("f2")]
    chat.end_run()
    chat.save()

    assert chat.remembered() == {NEOVIM, TEA}
    assert shown(chat, RUST) == 0


def test_a_skipped_hand_over_is_learned_with_the_next_reply_as_before(chat):
    """A skip does not move the mark, so the reply that comes later is learned with what it follows."""
    chat.messages = [human(TEA, "q1")]
    chat.end_run()
    chat.save()
    chat.messages += [human(NEOVIM, "s1", **{SENDER_KIND_KEY: SENDER_KIND_STRANGER}), failed("f1")]
    chat.end_run()
    chat.save()
    assert len(chat.model.shown) == 1

    chat.messages += [human(RUST, "q2"), reply("a2")]
    chat.end_run()
    chat.save()

    assert chat.remembered() == {TEA, NEOVIM, RUST}
    assert shown(chat, TEA) == 1


def test_what_was_left_out_beside_a_persons_words_does_not_come_back(chat):
    chat.messages = [human(NEOVIM, "s1", **{SENDER_KIND_KEY: SENDER_KIND_STRANGER}), failed("f1"), human(TEA, "q1")]
    chat.end_run()
    chat.save()

    chat.messages += [human(RUST, "q2"), reply("a2")]
    chat.end_run()
    chat.save()

    assert chat.remembered() == {TEA, RUST}
    assert shown(chat, NEOVIM) == 0


def test_a_question_sent_again_under_its_id_is_not_shown_again(chat):
    """The reply is learned alone: the question again could bring back what a person removed since."""
    chat.messages = [human(TEA, "q1"), failed("a1")]
    chat.end_run()
    chat.save()
    chat.forget(TEA)

    chat.messages = [chat.messages[0], reply("a1-again", RUST)]
    chat.end_run()
    chat.save()

    assert chat.remembered() == {RUST}
    assert TEA not in chat.model.shown[-1]

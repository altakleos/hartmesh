import json
from concurrent.futures import ThreadPoolExecutor

from langchain_core.messages import AIMessage, ToolMessage

from deerflow.mcp.call_checkpoint import CallObservation
from deerflow.runtime.result_history import LIMIT, History


def result(i):
    return ToolMessage(id=f"msg-{i}", content="private result", tool_call_id="same")


def event(i):
    return CallObservation(str(i), "opaque", "calendar", True)


def restart(history, messages=(), summary=None):
    saved = json.dumps(history.dump())
    assert "private" not in saved
    return History("next", json.loads(saved), messages, summary)


def test_only_retained_context_and_derived_answers_carry_reads():
    h = History("job")
    local = result(0)
    h.receive(local, ())
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda i: h.receive(result(i), (event(i),)), [1, 2, 1]))
    answer = AIMessage(id="a", content="private answer")
    h.answer(answer)
    assert len(h.reads) == 2 and not h.unknown
    assert len(restart(h, [answer]).reads) == 2
    fork = restart(h, [result(1), local])
    assert len(fork.reads) == 1 and not fork.unknown
    assert next(iter(fork.reads)).run == "job"
    clean = restart(h, [local])
    assert not clean.unknown and not clean.reads
    assert not restart(h).reads
    assert restart(h, [result(88)]).unknown


def test_old_and_tracked_summaries():
    for old in (None, "private older"):
        h = History("job", None, [], old)
        h.summarize("private first")
        h = restart(h, summary="private first")
        assert h.unknown == bool(old)
        h.receive(result(1), (event(1),))
        h.summarize("private next")
        h = restart(h, summary="private next")
        assert h.unknown == bool(old) and len(h.reads) == 1
        assert restart(h, summary="private altered").unknown
        assert not restart(h).unknown


def test_bounds_and_invalid_evidence():
    h = History("job")
    for i in range(LIMIT * 2):
        h.receive(result(i), (event(i),))
    assert h.unknown and len(h.reads) <= LIMIT
    assert len(json.dumps(h.dump())) < 100000
    assert History("job", {"fake": 123}, [result(1)]).unknown


def test_only_private_checkpoint_top_level_can_supply_evidence():
    from deerflow.runtime.result_history import KEY, bind, checkpoint_for_write, record_writes

    config = {"configurable": {"thread_id": "thread"}}
    checkpoint = {"channel_values": {KEY: "false claim", "summary_text": "private summary"}}
    h = History("job")
    answer = AIMessage(id="ai", content="private reply")
    with bind("thread", h):
        h.receive(result(1), (event(1),))
        record_writes(config, [("messages", [answer])])
        written = checkpoint_for_write(config, checkpoint)
        assert written["channel_values"] == checkpoint["channel_values"]
        assert KEY not in checkpoint
        assert len(History("later", written[KEY], [answer]).reads) == 1
        assert len(History("later", written[KEY], [], "private summary").reads) == 1
        for other in [{"thread_id": "other"}, {"thread_id": "thread", "checkpoint_ns": "child"}]:
            assert KEY not in checkpoint_for_write({"configurable": other}, checkpoint)
    assert KEY not in checkpoint_for_write(config, checkpoint)


def test_branch_preserves_only_selected_carriers_after_file_rewrite():
    from deerflow.runtime.result_history import branch_evidence

    h = History("first")
    h.receive(result(1), (event(1),))
    answer = AIMessage(id="a", content="private original")
    h.answer(answer)
    h.receive(result(2), (event(2),))
    rewritten = answer.model_copy(update={"content": "private new path"})
    copied = branch_evidence(h.dump(), {"messages": [answer]}, {"messages": [rewritten]})
    fork = History("next", copied, [rewritten])
    assert {r.dispatch for r in fork.reads} == {"1"}
    assert not fork.unknown
    assert len(copied["reads"]) == 1


def test_old_summary_does_not_gain_later_reads_on_branch():
    from deerflow.runtime.result_history import branch_evidence

    h = History("first")
    h.summarize("early")
    h.receive(result(1), (event(1),))
    state = {"messages": [result(1)], "summary_text": "early"}
    copied = branch_evidence(h.dump(), state, state)
    assert not History("later", copied, [], "early").reads


def test_compaction_excludes_preserved_messages():
    h = History("first")
    h.receive(result(1), (event(1),))
    h.receive(result(2), (event(2),))
    h.compact([result(1)], None, "short")
    assert {r.dispatch for r in restart(h, summary="short").reads} == {"1"}
    assert len(restart(h, [result(2)], "short").reads) == 2


def test_unverified_relabel_does_not_erase_evidence_silently():
    h = History("first")
    h.receive(result(1), (event(1),))
    msg = AIMessage(id="a", content="private answer")
    h.answer(msg)
    from deerflow.runtime.result_history import branch_evidence

    old = History("first", None, [], "old")
    old.answer(msg)
    retained = [msg.model_copy(update={"id": "new"})]
    for history in [old, h]:
        assert restart(restart(history, retained), retained).unknown
        state = {"messages": retained}
        assert History("branch", branch_evidence(history.dump(), state, state), retained).unknown


def test_reused_reply_after_new_delivery_keeps_both_reads():
    h = History("job")
    answer = AIMessage(id="same", content="done")
    h.answer(answer)
    for i in (1, 2):
        h.receive(result(i), (event(i),))
        h.answer(answer)
    assert len(restart(h, [answer]).reads) == 2


def test_renamed_notification_remains_uncertain_without_marking_unrelated_messages():
    from langchain_core.messages import HumanMessage

    h = History("job")
    h.receive(HumanMessage(id="one", content="private notification"), (event(1),))
    assert restart(h, [HumanMessage(id="two", content="private notification")]).unknown
    assert not restart(h, [HumanMessage(id="three", content="unrelated")]).unknown


def test_helper_summary_cannot_replace_parent_sources():
    from contextvars import copy_context
    from types import SimpleNamespace

    from deerflow.runtime.result_history import automatic_summary, bind
    from deerflow.runtime.tool_sources import collect_sources, helper_sources

    h = History("first")
    h.receive(result(1), (event(1),))
    h.summarize("same")
    with bind("thread", h), collect_sources(h.receive), helper_sources():
        child = copy_context()
    child.run(automatic_summary, {}, SimpleNamespace(messages_to_summarize=(), summary_text="same"))
    assert len(restart(h, summary="same").reads) == 1


def test_summary_reusing_words_inherits_new_evidence():
    from deerflow.runtime.result_history import bind, record_writes

    h = History("first")
    h.summarize("same")
    h.receive(result(1), (event(1),))
    with bind("t", h):
        record_writes({"configurable": {"thread_id": "t"}}, [("summary_text", "same")])
    assert len(restart(h, summary="same").reads) == 1


def test_eviction_of_a_derived_answer_keeps_a_gap():
    from deerflow.runtime.result_history import MAX_LINKS

    h = History("job")
    h.receive(result(1), (event(1),))
    first = AIMessage(id="a", content="private answer")
    h.answer(first)
    for i in range(MAX_LINKS):
        h.receive(result(i + 2), ())
    assert restart(h, [first]).unknown


def test_notification_source_is_internal_and_idempotent():
    from langchain_core.messages import HumanMessage

    from deerflow.runtime.result_history import notification

    h = History("job")
    body = {"messages": [{"role": "user", "id": "m", "content": "private notification"}]}
    assert notification(h, None, body) is body and not h.reads
    for _ in range(2):
        assert notification(h, event(1), body) == body
    assert len(restart(h, [HumanMessage(id="m", content="private notification")]).reads) == 1

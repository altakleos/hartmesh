"""A retained input keeps both kinds of evidence across its next use."""

import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage, ToolMessage
from test_result_history import event, restart, result

from deerflow.runtime import result_history as history
from deerflow.runtime.instruction_history import MAX_ITEMS
from deerflow.runtime.tool_sources import collect_sources, delivery, helper_sources, save_output
from deerflow.sandbox import file_material as files
from deerflow.scheduler import instruction_sources

A = ("name", "a" * 64)
B = ("definition", "b" * 64)


@pytest.mark.parametrize("branch", [True, False])
@pytest.mark.parametrize("damage", ["origin", "files", "instructions", "overflow", "truncated", "body", "id"])
def test_damaged_checkpoint_retains_scheduled_delivery(branch, damage):
    h = history.History("first")
    later = HumanMessage(id="scheduled-next", content="schedule")
    messages = [HumanMessage(id="one", content="earlier"), later]
    read = history.Read("job", "lookup", "external", "list")
    origin = history.Contribution(frozenset([read]), False, frozenset([A]))
    task = {"id": "task", "user_id": "actor"}
    with instruction_sources.bind(task, {"id": "next"}, later.content, origin):
        instruction_sources.receive(h, dict(user_id="actor", task_id="task", occurrence_id="next"), SimpleNamespace(user_id="actor"), {"messages": messages})
    raw = h.dump()
    key = history._message(later)
    if damage == "origin":
        del raw["links"][key]
    elif damage == "files":
        raw["files"] = [False]
    elif damage == "instructions":
        raw["instructions"]["links"] = None
    elif damage == "truncated":
        raw["links"][key].pop()
        raw["instructions"]["links"][key].pop()
    elif damage in ("body", "id"):
        messages[1] = later.model_copy(update={"content" if damage == "body" else "id": "altered"})
        unrelated = history.History("unrelated", raw, messages[:1])
        assert not unrelated.reads and not unrelated.unknown
        assert not unrelated.instructions.items and not unrelated.instructions.unknown
    else:
        raw["links"][key][0] = hex((1 << history.LIMIT) | 1)
        raw["instructions"]["links"][key][0] = hex((1 << MAX_ITEMS) | 1)
    if branch:
        changed = [messages[0], messages[1].model_copy(update={"content": "remapped"})]
        raw = history.branch_evidence(raw, {"messages": messages}, {"messages": changed})
        messages = changed
    restored = history.History("second", raw, messages)
    restored.compact(messages, None, "short")
    for selected in [restored, restart(restored, summary="short")]:
        assert selected.reads == (set() if damage in ("origin", "id") else {read})
        assert selected.unknown == (damage in ("origin", "overflow", "truncated", "body", "id"))
        assert selected.instructions.items == (set() if damage in ("instructions", "id") else {A})
        assert selected.instructions.unknown == (damage in ("instructions", "overflow", "truncated", "body", "id"))


def test_identical_text_does_not_copy_sources_between_turns():
    h = history.History("first")
    prompt = HumanMessage(id="earlier", content="Prepare the list")
    later = HumanMessage(id="scheduled-next", content=prompt.content)
    read = history.Read("job", "lookup", "service", "list")
    source = history.Contribution(frozenset({read}), False, frozenset({A}))
    h.receive(later, (history.Transfer("next", source),))
    isolated = restart(h, [prompt])
    h.compact([prompt], None, "summary")
    for unrelated in (isolated, restart(h, summary="summary")):
        assert unrelated.unknown and unrelated.instructions.unknown
        assert not unrelated.reads and not unrelated.instructions.items
    retained = restart(h, [later])
    assert retained.reads == {read} and retained.instructions.items == {A}
    assert not retained.unknown and not retained.instructions.unknown


def test_unidentified_messages_do_not_share_an_id():
    h = history.History("first")
    h.receive(HumanMessage(content="preview"), (event(1),))
    other = restart(h, [HumanMessage(content="ordinary")])
    assert not other.reads and not other.unknown and not other.instructions.unknown


def test_duplicates_affect_only_references_to_the_repeated_rows():
    h = history.History("first")
    for i, item in enumerate([A, B, ("name", "c" * 64)]):
        read = history.Read("one", str(i), "sample", "list")
        h.receive(result(i), (history.Transfer(str(i), history.Contribution(frozenset({read}), False, frozenset({item}))),))
    data = h.dump()
    data["reads"][0] = data["reads"][1]
    data["instructions"]["items"][data["instructions"]["items"].index(list(A))] = list(B)
    retained = history.History("new", data, [result(0)])
    assert retained.unknown and {read.dispatch for read in retained.reads} == {"1"}
    assert retained.instructions.items == {B} and retained.instructions.unknown
    other = history.History("new", data, [result(2)])
    assert not other.unknown and not other.instructions.unknown


@pytest.mark.parametrize("storage", ["history", "private", "blob", "image"])
def test_full_instruction_table_cannot_erase_the_outside_read(tmp_path, storage, monkeypatch):
    from deerflow.sandbox import delayed_material

    h = history.History("producer")
    h.receive(result(1), (event(1),))
    h.instructions.add([("definition", f"{i:064x}") for i in range(MAX_ITEMS)])
    target = tmp_path / "data" / "large"
    target.parent.mkdir()
    control = tmp_path / "control"
    control.mkdir(mode=0o700)
    info = target.parent.stat()
    location = files.Location(target.parent, target.name, "user", (info.st_dev, info.st_ino), control.stat().st_ino if storage == "private" else None)
    small = files.Location(target.parent, "small", "user", location.expected, location.control)
    monkeypatch.setattr(files, "locate", lambda *_: location)
    runtime = SimpleNamespace(context={})
    metadata = {"blob_ref": "one"}
    with history.bind("first", h):
        with files.writing(small, "old", origin=history.Contribution(frozenset(), False)):
            (target.parent / small.name).write_text("old")
        if storage == "blob":
            files.remember_blob("path", "digest", history.contribution())
        elif storage == "image":
            delayed_material.saved_image(runtime, "path", metadata, history.contribution())
        else:
            with files.writing(location, "new"):
                target.write_text("new")
    index = (control / ".material").read_text() if storage == "private" else json.dumps(h.files)
    assert len(index) <= files.MAX_TOTAL
    with history.bind("next", restart(h)):
        if storage == "blob":
            _, restored = files.restored(runtime, "path", "digest")
        elif storage == "image":
            with delayed_material.image(runtime, "path", metadata) as saved:
                restored = saved.origin
        else:
            restored = files.lookup(location, files.before(location), "new")
        assert restored.reads == h.reads and not restored.unknown
        assert restored.instruction_gap and restored.instructions < h.instructions.items and restored.instructions
        assert not files.lookup(small, files.before(small), "old").unknown


def test_older_helper_append_cannot_reuse_coverage(tmp_path, monkeypatch):
    target = tmp_path / "note"
    location = files.Location(tmp_path, target.name, "owner")
    h = history.History("new")
    h.instructions.add([B])
    h.receive(result(1), (event(1),))
    with history.bind("first", h), files.writing(location, "first"):
        target.write_text("first")

    # The older helper shares the file index and skips its parent's A.
    # It unpacks instructions as a set and repacks in sorted order.
    def old_unpack(record):
        rows, unknown, items, gap = record
        return history.Contribution(frozenset(history.Read(*row) for row in rows), unknown, frozenset(map(tuple, items)), gap)

    def old_pack(origin):
        return [list(map(list, sorted(origin.reads))), origin.unknown, list(map(list, sorted(origin.instructions))), origin.instruction_gap]

    parent = restart(h)
    parent.instructions.add([A])
    helper = history.History(parent.run)
    helper.files = parent.files
    with monkeypatch.context() as patch:
        patch.setattr(files, "pack", old_pack)
        patch.setattr(files, "unpack", old_unpack)
        with history.bind("older", helper), files.appending(location, "second"), target.open("a") as stream:
            stream.write("second")
    upgraded = restart(parent)
    with history.bind("current", upgraded):
        material = files.lookup(location, files.before(location), "firstsecond")
        assert material.reads == h.reads and material.instructions == {B} and material.instruction_gap
        with files.appending(location, "third"), target.open("a") as stream:
            stream.write("third")
    with history.bind("again", restart(upgraded)):
        assert files.lookup(location, files.before(location), "firstsecondthird") == material


@pytest.mark.parametrize("legacy", [False, True])
def test_independent_gaps_in_retained_summary(legacy):
    h = history.History("initial")
    h.receive(result(1), (event(1), event(2)))
    h.instructions.add([B])
    h.summarize("first")
    raw = h.dump()
    if legacy:
        # Older summaries can retain the result's definition without the producer's.
        raw["instructions"] = {k: raw["instructions"][k] for k in ("items", "links")}
    else:
        raw["reads"].pop()
    restored = history.History("new", raw, [], "first")
    restored.compact([], "first", "second")
    assert not history.History("other", raw).instructions.unknown
    for current in [restored, restart(restored, summary="second")]:
        assert {r.dispatch for r in current.reads} == ({"1", "2"} if legacy else {"1"})
        assert current.unknown != legacy
        assert current.instructions.unknown == legacy and current.instructions.items == {B}
    with history.bind("next", restored):
        saved = files.pack(history.contribution())
    assert files.unpack(saved).instructions == {B} and files.unpack(saved).instruction_gap == legacy
    assert not files.unpack(files.pack(history.Contribution(frozenset(), False))).instruction_gap
    assert files.unpack([[], False, [], False]).instruction_gap
    assert files.unpack([saved[0], False, [list(B)], False]).instruction_gap


def test_rollback_reader_preserves_the_known_fingerprints():
    current = files.pack(history.Contribution(frozenset(), False, frozenset([A, B])))
    # The previous reader only understood two trailing values. It discarded
    # all instructions on any other shape.
    _, _, items, gap = current
    legacy = history.History("rollback")
    legacy.receive(result(1), (history.Transfer("reopen", history.Contribution(frozenset(), False, frozenset((kind, digest) for kind, digest in items), gap)),))
    legacy.summarize("short")
    data = legacy.dump()
    del data["instructions"]["producer"]
    current = history.History("upgrade", data, [], "short")
    assert current.instructions.unknown and current.instructions.items == {A, B}
    assert not current.unknown


@pytest.mark.parametrize("helper", [True, False])
@pytest.mark.parametrize("gap", [True, False])
def test_writers_keep_producer_and_own_instructions(tmp_path, monkeypatch, helper, gap):
    source = history.History("producer")
    source.instructions.add([A], gap)
    source.receive(result(1), (event(1),))
    target = tmp_path / "saved"
    location = files.Location(tmp_path, target.name, "host")
    monkeypatch.setattr(files, "locate", lambda *_: location)
    with history.bind("thread", source), collect_sources(source.receive), delivery(SimpleNamespace(tool_call={"id": "out"})) as finish:
        if helper:
            with helper_sources():
                history.active_history().instructions.add([B])
                with files.writing(location, "saved"):
                    target.write_text("saved")
        else:
            history.inherit(history.Contribution(frozenset(), False, frozenset([B])))
            with save_output("path", "saved"):
                target.write_text("saved")
        assert source.instructions.items == {A}
        finish(ToolMessage(content="notice", tool_call_id="out"))
    assert not helper or source.instructions.items == {A}
    fresh = restart(source)
    with history.bind("next", fresh):
        assert history.contribution() == history.Contribution(frozenset(), False)
        material = files.lookup(location, files.before(location), "saved")
        assert material == history.Contribution(frozenset(source.reads), False, frozenset([A, B]), gap)

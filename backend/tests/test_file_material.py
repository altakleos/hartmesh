import json
import os
from types import SimpleNamespace as NS

import pytest
from test_result_history import event, result

from deerflow.runtime.result_history import Contribution, History, bind
from deerflow.sandbox import file_material as files


@pytest.mark.parametrize("outside", [False, True])
def test_saved_version_is_independent_of_returned_text(tmp_path, outside):
    target = tmp_path / "note"
    history = History("original")
    if outside:
        history.receive(result(1), (event(1),))
    with bind("thread", history):
        key = files.Location(tmp_path, "note", "owner")
        with files.writing(key, "hello"):
            target.write_text("hello")
        dumped = json.dumps(history.dump())
        assert str(tmp_path) not in dumped and "hello" not in dumped
    restored = History("next", json.loads(dumped))
    assert not restored.reads
    with bind("thread", restored):
        proof = files.before(key)
        assert files.lookup(key, proof, "hello") == Contribution(history.reads, False)
        assert files.lookup(key, proof, "changed").unknown
        assert files.lookup(files.Location(tmp_path, "note", "other"), proof, "hello").unknown
        target.unlink()
        target.write_text("hello")
        assert files.lookup(key, proof, "hello").unknown
        assert files.lookup(key, files.before(key), "hello").unknown
        with files.writing(key, "hello"):
            target.write_text("other")
        assert files.lookup(key, files.before(key), "other").unknown
        with pytest.raises(RuntimeError), files.writing(key, "hello"):
            target.write_text("hello")
            raise RuntimeError
        assert files.lookup(key, files.before(key), "hello").unknown
        alias = tmp_path / "alias"
        alias.symlink_to(target)
        assert files.before(files.Location(tmp_path, "alias", "owner")) is None
        os.link(target, tmp_path / "link")
        assert files.before(key) is None


def test_scoped_chat_paths(tmp_path, monkeypatch):
    from langchain_core.messages import ToolMessage

    from deerflow.runtime.tool_sources import collect_sources, delivery
    from deerflow.sandbox import tools
    from deerflow.spaces.chat_paths import ThreadMounts

    info = tmp_path.stat()
    volume = NS(data_path=tmp_path, device=info.st_dev, root_inode=info.st_ino, spec=NS(filesystem_uuid="volume"))
    mounts = ThreadMounts("reader", "thread", volume)
    monkeypatch.setattr("deerflow.config.paths.get_paths", lambda: NS(mounts=lambda *a, **k: mounts))
    monkeypatch.setattr(tools, "_resolved_user_id", lambda _: "reader")
    path = "/mnt/user-data/workspace/a"
    target = tmp_path / "conversations/thread/user-data/workspace/a"
    target.parent.mkdir(parents=True)
    sandbox = NS(write_file=lambda path, text, append: target.write_text(text), read_file=lambda path: target.read_text(), id="s")
    runtime = NS(context={"thread_id": "thread"}, state={}, config={}, tool_call_id="id")
    monkeypatch.setattr(tools, "ensure_sandbox_initialized", lambda _: sandbox)
    monkeypatch.setattr(tools, "ensure_thread_directories_exist", lambda _: None)
    monkeypatch.setattr(tools, "is_local_sandbox", lambda _: False)
    history = History("first")
    history.receive(result(1), (event(1),))
    with bind("thread", history):
        assert tools.write_file_tool.func(runtime, path, "hello") == "OK"
        assert history.files
    from deerflow.agents.middlewares.tool_output_budget_middleware import _externalize
    from deerflow.mcp.call_checkpoint import _emit

    outputs = target.parent.parent / "outputs"
    outputs.mkdir()
    auto = History("delivery")
    with bind("thread", auto), collect_sources(auto.receive), delivery(NS(runtime=runtime, tool_call={"id": "a"})) as finish:
        _emit(event(3))
        virtual = _externalize("complete", tool_name="lookup", tool_call_id="a", outputs_path=str(outputs), storage_subdir="saved")
        finish(ToolMessage(content="short", tool_call_id="a"))
    with bind("thread", History("later", auto.dump())):
        item = files.locate(runtime, virtual)
        assert files.lookup(item, files.before(item), "complete") == Contribution(auto.reads, False)
    for changed in (False, True):
        restored = History("next", history.dump())
        if changed:
            target.write_text("hello")
        with bind("thread", restored), collect_sources(restored.receive), delivery(NS(tool_call={"id": "id"})) as finish:
            response = tools.read_file_tool.func(runtime, path)
            finish(response if isinstance(response, ToolMessage) else ToolMessage(content=response, tool_call_id="id"))
        assert restored.unknown == changed
        if not changed:
            assert restored.reads == history.reads


def test_source_follows_admitted_copy_not_the_blob(tmp_path):
    def volume(name):
        folder = tmp_path / name
        folder.mkdir()
        control = folder / "control"
        control.mkdir(mode=0o700)
        data = folder / "data"
        data.mkdir()
        return NS(data_path=data, control_path=control, backing_handle=name, device=data.stat().st_dev, root_inode=data.stat().st_ino, control_inode=control.stat().st_ino)

    a, b = volume("a"), volume("b")
    original = History("source")
    versions = frozenset({("definition", "a" * 64)})
    original.instructions.add(versions)
    original.receive(result(1), (event(1),))
    with bind("thread", original):
        with files.writing(files.on_volume(a, "one"), "same"):
            (a.data_path / "one").write_text("same")
    with bind("second", History("local")):
        with files.writing(files.on_volume(a, "two"), "same"):
            (a.data_path / "two").write_text("same")
    for name in ("one", "two"):
        src = files.on_volume(a, name)
        dest = files.on_volume(b, name)
        stamp = files.before(src)
        data = (a.data_path / name).read_bytes()
        origin = files.lookup(src, stamp, data)
        with files.copying(dest, data, origin):
            (b.data_path / name).write_bytes(data)
        with bind("fresh", History("other")):
            expected = Contribution(original.reads, False, versions) if name == "one" else Contribution(frozenset(), False)
            assert files.lookup(dest, files.before(dest), "same") == expected
        (b.data_path / name).write_bytes(data)
        assert files.lookup(dest, files.before(dest), data).unknown


@pytest.mark.parametrize("replace", [True, False])
def test_second_writer_during_publication_cannot_inherit_version(tmp_path, replace):
    target = tmp_path / "note"
    location = files.Location(tmp_path, "note", "a")
    with bind("scope", History("run")):
        with files.writing(location, "same"):
            target.write_text("same")
            if replace:
                other = tmp_path / "other"
                other.write_text("same")
                other.replace(target)
            else:
                target.write_text("same")
        assert files.lookup(location, files.before(location), "same").unknown


@pytest.mark.parametrize("names", [[], ["unverified"]])
def test_listed_names_and_empty_notice(tmp_path, monkeypatch, names):
    from deerflow.sandbox import tools

    sandbox = NS(list_dir=lambda path: names, glob=lambda *a, **k: (names, False))
    runtime = NS(context={"thread_id": "thread"}, state={}, config={}, tool_call_id="id")
    monkeypatch.setattr(tools, "ensure_sandbox_initialized", lambda _: sandbox)
    monkeypatch.setattr(tools, "ensure_thread_directories_exist", lambda _: None)
    monkeypatch.setattr(tools, "is_local_sandbox", lambda _: False)
    monkeypatch.setattr(tools, "_drop_disabled_skill_paths", lambda value, **kwargs: value)
    calls = []
    monkeypatch.setattr("deerflow.runtime.result_history.inherit", lambda: calls.append(1))
    path = "/mnt/user-data/workspace"
    for tool, kwargs in ((tools.ls_tool, {}), (tools.glob_tool, {"pattern": "*"})):
        response = tool.func(runtime, path=path, **kwargs)
        assert len(calls) == int(bool(names)), response
        calls.clear()


def test_append_retains_known_reads(tmp_path):
    target = tmp_path / "note"
    location = files.Location(tmp_path, "note", "a")
    original = History("original")
    original.receive(result(1), (event(1),))
    with bind("thread", original):
        with files.writing(location, "first"):
            target.write_text("first")
        reopened = History("later", original.dump())
    with bind("thread", reopened):
        with files.appending(location, "second"):
            with target.open("a") as handle:
                handle.write("second")
        assert files.lookup(location, files.before(location), "firstsecond").reads == original.reads


def test_parent_swap_during_actual_read(tmp_path):
    parent = tmp_path / "folder"
    parent.mkdir()
    location = files.Location(tmp_path, "folder/note", "owner")
    with bind("thread", History("one")):
        with files.writing(location, "same"):
            (parent / "note").write_text("same")
        with files.reading(location) as check:
            parent.rename(tmp_path / "away")
            parent.mkdir()
            (parent / "note").write_text("same")
            delivered = (parent / "note").read_text()
            parent.rename(tmp_path / "new")
            (tmp_path / "away").rename(parent)
            assert check(delivered).unknown
        assert not files.lookup(location, files.before(location), "same").unknown


def test_append_checks_the_prefix_at_publication(tmp_path, monkeypatch):
    from contextlib import contextmanager

    target = tmp_path / "note"
    location = files.Location(tmp_path, "note", "a")
    original = files.publication

    @contextmanager
    def replaced(*args, **kwargs):
        target.write_text("same")
        with original(*args, **kwargs) as stable:
            yield stable

    with bind("thread", History("one")):
        with files.writing(location, "same"):
            target.write_text("same")
        monkeypatch.setattr(files, "publication", replaced)
        with files.appending(location, "next"):
            with target.open("a") as handle:
                handle.write("next")
        assert files.lookup(location, files.before(location), "samenext").unknown


@pytest.mark.parametrize("error,uncertain", [(FileNotFoundError(), False), (RuntimeError("provider response"), True)])
def test_returned_error_has_distinct_evidence(monkeypatch, error, uncertain):
    from deerflow.sandbox import tools

    def fail(*a, **kw):
        raise error

    rt = NS(context={"thread_id": "thread"}, state={}, config={}, tool_call_id="id")
    monkeypatch.setattr(tools, "ensure_sandbox_initialized", lambda _: NS(list_dir=fail))
    monkeypatch.setattr(tools, "ensure_thread_directories_exist", lambda _: None)
    monkeypatch.setattr(tools, "is_local_sandbox", lambda _: False)
    monkeypatch.setattr(tools, "read_current_file_content", fail)
    calls = []
    monkeypatch.setattr("deerflow.runtime.result_history.inherit", lambda *a: calls.append(1))
    for tool in (tools.ls_tool, tools.read_file_tool):
        response = tool.func(rt, path="/mnt/user-data/workspace/note")
        assert bool(calls) == uncertain, response
        calls.clear()


def test_library_export_rejects_switch_back_to_identical_source(tmp_path):
    control = tmp_path / "control"
    control.mkdir(mode=0o700)
    data = tmp_path / "data"
    data.mkdir()
    folder = data / "folder"
    folder.mkdir()
    volume = NS(data_path=data, backing_handle="one", device=data.stat().st_dev, root_inode=data.stat().st_ino, control_inode=control.stat().st_ino)
    location = files.on_volume(volume, "folder/note")
    with bind("thread", History("one")), files.writing(location, "same"):
        (folder / "note").write_text("same")

    def read():
        folder.rename(data / "away")
        folder.mkdir()
        (folder / "note").write_text("same")
        value = (folder / "note").read_bytes()
        folder.rename(data / "other")
        (data / "away").rename(folder)
        return value, None

    with files.library_copy("owner", "folder/note"):
        copied, _ = files.exported(volume, "owner", "folder/note", read)
        with files.saving_copy(volume, "owner", "saved", copied):
            (data / "saved").write_bytes(copied)
    saved = files.on_volume(volume, "saved")
    assert files.lookup(saved, files.before(saved), copied).unknown

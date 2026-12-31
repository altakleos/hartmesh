import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from langchain_core.messages import ToolMessage
from test_result_history import event, result

from deerflow.runtime.result_history import History, bind
from deerflow.runtime.tool_sources import collect_sources, delivery, helper_sources
from deerflow.sandbox.tools import _execute_bash_command


@pytest.fixture
def file_delivery(tmp_path, monkeypatch):
    from deerflow.sandbox import file_material as files
    from deerflow.sandbox import tools

    path = "/mnt/user-data/workspace/note"
    target = tmp_path / "note"
    location = files.Location(tmp_path, "note", "owner")
    runtime = SimpleNamespace(context={"thread_id": "thread"}, state={}, config={}, tool_call_id="same")
    sandbox = SimpleNamespace(id="s", read_file=Mock(side_effect=lambda _: target.read_text()), write_file=Mock(side_effect=lambda _, text: target.write_text(text)))
    monkeypatch.setattr(tools, "ensure_sandbox_initialized", lambda _: sandbox)
    monkeypatch.setattr(tools, "ensure_thread_directories_exist", lambda _: None)
    monkeypatch.setattr(tools, "is_local_sandbox", lambda _: False)
    monkeypatch.setattr(files, "locate", lambda *_: location)
    source = History("source")
    source.receive(result(1), (event(1),))

    def write(text):
        with bind("thread", source), files.writing(location, text):
            target.write_text(text)

    def read(prior=None, **kwargs):
        h = History("later", (prior or source).dump())
        with bind("thread", h), collect_sources(h.receive), delivery(SimpleNamespace(runtime=runtime, tool_call={"id": "same"})) as finish:
            message = finish(tools.read_file_tool.func(runtime, path, **kwargs))
        return message, h

    return SimpleNamespace(write=write, read=read, source=source, sandbox=sandbox, path=path, target=target, runtime=runtime)


def test_matching_read_text_does_not_imply_a_local_rejection(file_delivery):
    from deerflow.sandbox.read_file_contract import READ_FILE_INVALID_RANGE

    f = file_delivery
    f.write(READ_FILE_INVALID_RANGE)
    literal, read = f.read()
    rejected, local = f.read(start_line=2, end_line=1)
    assert literal.content == rejected.content == READ_FILE_INVALID_RANGE
    assert read.reads == f.source.reads and not read.unknown
    assert not local.reads and not local.unknown
    f.sandbox.read_file.assert_called_once()


def test_fixed_missing_notice_and_quoted_provider_failure(file_delivery):
    from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox, ApiError
    from deerflow.sandbox.read_file_contract import SandboxReadFailure

    f = file_delivery
    aio = AioSandbox.__new__(AioSandbox)
    aio._client = Mock()
    aio._client.file.download_file.side_effect = ApiError(status_code=404, body={"success": False, "message": f"File does not exist: {f.path}"})
    f.sandbox.read_file = aio.read_file
    notice, local = f.read()
    aio._client.file.download_file.side_effect = ApiError(status_code=502, body={})
    status, upstream = f.read()
    assert "HTTP 502" in status.content and upstream.unknown
    f.sandbox.read_file = lambda _: SandboxReadFailure(notice.content, FileNotFoundError(f.path), missing=True)
    quoted, remote = f.read()
    assert notice.content == quoted.content and "not found" in notice.content
    assert not local.unknown and not local.reads
    assert remote.unknown and not remote.reads


@pytest.mark.parametrize("race", [True, False])
def test_replace_verifies_retained_lines_and_empty_edit_preserves_origin(file_delivery, race):
    from deerflow.sandbox.tools import str_replace_tool

    f = file_delivery
    f.write("first\nsecond")
    _, h = f.read()
    h.receive(result(2), (event(2),))
    if race:
        f.target.write_text("first\nchanged")
    with bind("thread", h):
        assert str_replace_tool.func(f.runtime, f.path, "first" if race else "", "replacement") == "OK"
    message, later = f.read(h)
    if race:
        assert message.content == "replacement\nchanged" and later.unknown
    else:
        f.sandbox.write_file.assert_not_called()
        assert message.content == "first\nsecond" and not later.unknown and later.reads == f.source.reads


def test_command_gap_is_independent_of_network_and_helper():
    history = History("owner")
    command = Mock()
    command.execute_command.return_value = "OK"
    request = SimpleNamespace(tool_call={"id": "id"})
    with bind("thread", history), collect_sources(history.receive), delivery(request) as outer:
        with helper_sources() as forward, delivery(request) as inner:
            assert _execute_bash_command(command, "echo OK", runtime=SimpleNamespace(context={}), env=None) == "OK"
            inner(ToolMessage(content="OK", tool_call_id="id"))
        assert not history.unknown
        forward()
        delivered = outer(ToolMessage(content="finished", tool_call_id="id"))
    assert history.unknown and not history.reads
    assert History("later", history.dump(), [delivered]).unknown
    assert command.execute_command.call_count == 1


def test_source_retains_origin_on_transfer():
    from deerflow.runtime.result_history import contribution, inherit

    source = History("first")
    source.receive(result(1), (event(1),))
    with bind("thread", source):
        prior = contribution()
    request = SimpleNamespace(tool_call={"id": "id"})
    recipient = History("next")
    with bind("other", recipient), collect_sources(recipient.receive), delivery(request) as finish:
        inherit(prior)
        inherit(prior)
        inherit(None)
        message = finish(ToolMessage(content="visible", tool_call_id="id"))
    assert recipient.unknown and recipient.reads == source.reads
    assert History("new", recipient.dump(), [message]).reads == source.reads
    assert not History("new", recipient.dump(), []).unknown
    assert "first" not in repr(message)


def test_helper_reads_writes_and_saved_outputs_wait_for_delivery(tmp_path, monkeypatch):
    from contextvars import copy_context

    from deerflow.runtime.result_history import inherit
    from deerflow.runtime.tool_sources import save_output
    from deerflow.sandbox import file_material as files

    def locate(runtime, path):
        return files.Location(tmp_path, path, "owner")

    monkeypatch.setattr(files, "locate", locate)
    origin = History("origin")
    origin.receive(result(1), (event(1),))
    with bind("thread", origin), files.writing(locate(None, "input"), "exact"):
        (tmp_path / "input").write_text("exact")

    def read(name):
        location = locate(None, name)
        return files.lookup(location, files.before(location), (tmp_path / name).read_bytes())

    request = SimpleNamespace(tool_call={"id": "same"})

    def work():
        with delivery(request) as inner:
            inherit(read("input"))
            with save_output("saved", "exact"):
                (tmp_path / "saved").write_text("exact")
            inner(result(2))
        with files.writing(locate(None, "written"), "derived"):
            (tmp_path / "written").write_text("derived")
        with delivery(request) as inner:
            inherit()
            inner(result(3))

    for delivered in (False, True):
        history = History("parent", origin.dump())
        with bind("thread", history), collect_sources(history.receive), delivery(request) as outer:
            with helper_sources() as forward:
                child = copy_context()
            child.run(work)
            for name in ("saved", "written"):
                material = read(name)
                assert material.reads == origin.reads and not material.unknown
            if delivered:
                forward()
            assert not history.reads and not history.unknown
            report = outer(result(4))
        for retained in (history, History("later", history.dump(), [report])):
            assert retained.unknown is delivered
            assert retained.reads == (origin.reads if delivered else set())


@pytest.mark.asyncio
async def test_cancelled_helper_leaves_its_saved_file_without_a_report(tmp_path):
    from deerflow.mcp.call_checkpoint import _emit
    from deerflow.sandbox import file_material as files

    ready = asyncio.Event()
    request = SimpleNamespace(tool_call={"id": "same"})
    location = files.Location(tmp_path, "note", "owner")

    async def worker():
        with delivery(request) as finish:
            _emit(event(1))
            finish(result(1))
        with files.writing(location, "text"):
            (tmp_path / "note").write_text("text")
        ready.set()
        await asyncio.Future()

    parent = History("run")
    with bind("thread", parent), collect_sources(parent.receive), delivery(request) as outer:
        with helper_sources():
            task = asyncio.create_task(worker())
        await asyncio.wait_for(ready.wait(), timeout=5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        outer(result(2))
    assert not parent.reads and not parent.unknown
    with bind("thread", History("new", parent.dump())):
        evidence = files.lookup(location, files.before(location), "text")
        assert not evidence.unknown and [item.dispatch for item in evidence.reads] == ["1"]

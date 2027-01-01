"""Only material that reached the request belongs to the receiver."""

import hashlib
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from test_result_history import event, result

from deerflow.runtime.result_history import History, bind, branch_evidence
from deerflow.runtime.tool_sources import collect_sources, delivery
from deerflow.sandbox import file_material as files


@pytest.mark.parametrize("missing", [True, False])
def test_image_delivery_distinguishes_quoted_errors_from_local_notice(tmp_path, monkeypatch, missing):
    from unittest.mock import Mock

    from test_view_image_middleware import budget_image_runtime, view_image_tool

    runtime, payloads = budget_image_runtime.__wrapped__(tmp_path, monkeypatch)
    runtime.state["sandbox"] = {"sandbox_id": "sandbox"}
    error = FileNotFoundError if missing else OSError
    sandbox = SimpleNamespace(download_file=Mock(side_effect=error("provider detail")))
    monkeypatch.setattr("deerflow.sandbox.sandbox_provider.get_sandbox_provider", lambda: SimpleNamespace(get=lambda _: sandbox))
    h = History("run")
    with bind("thread", h), collect_sources(h.receive), delivery(SimpleNamespace(runtime=runtime, tool_call={"id": "same"})) as finish:
        message = finish(view_image_tool.func(runtime=runtime, image_path=next(iter(payloads)), tool_call_id="same")).update["messages"][0]
    assert ("provider detail" in message.content) is not missing
    assert h.unknown is not missing and not h.reads
    assert h.instructions.unknown is not missing


@pytest.mark.parametrize("converted", [False, True])
@pytest.mark.parametrize("text", ["# from command", "from command"])
def test_attachment_and_historical_companion_read(tmp_path, monkeypatch, converted, text):
    from test_uploads_middleware_core_logic import _human, _middleware, _runtime, _uploads_dir

    from deerflow.tools.builtins.list_uploaded_files_tool import _list_uploaded_files_impl
    from deerflow.uploads.companions import register_companion
    from deerflow.utils import file_outline

    directory = _uploads_dir(tmp_path)
    runtime = _runtime()
    runtime.state = {}
    markdown = directory / "paper.md"
    original = directory / "paper.pdf" if converted else markdown
    middleware = _middleware(tmp_path)
    for first in (True, False):
        markdown.write_text("# clean", encoding="utf-8")
        if converted:
            original.write_bytes(b"unchanged")
            register_companion(original, markdown)
        resolve = file_outline.resolve_companion

        def swap(path):
            selected = resolve(path)
            markdown.write_text(text, encoding="utf-8")
            return selected

        if converted:
            monkeypatch.setattr(file_outline, "resolve_companion", swap)
        else:
            markdown.write_text(text, encoding="utf-8")
        h = History("receiver")
        with bind("thread", h), collect_sources(h.receive):
            if first:
                human = _human("check", [{"filename": original.name}])
                human.id = "msg"
                message = middleware.before_agent({"messages": [human]}, runtime)["messages"][-1]
            else:
                with delivery(SimpleNamespace(runtime=runtime, tool_call={"id": "call"})) as finish:
                    listing = _list_uploaded_files_impl(True, runtime=runtime, _paths=middleware._paths)
                    message = finish(ToolMessage(content=json.dumps(listing), tool_call_id="call"))
            assert "from command" in message.content
            assert h.unknown and not h.reads
            resumed = History("later", h.dump(), [message])
            assert resumed.unknown and resumed.instructions.unknown
            assert "from command" not in json.dumps(h.dump())
        monkeypatch.setattr(file_outline, "resolve_companion", resolve)


@pytest.mark.parametrize("text", ["# verified", "verified"])
def test_upload_evidence_survives_human_message_and_historical_listing(tmp_path, monkeypatch, text):
    from test_uploads_middleware_core_logic import _human, _middleware, _runtime, _uploads_dir

    from deerflow.tools.builtins.list_uploaded_files_tool import _list_uploaded_files_impl

    runtime = _runtime()
    runtime.state = {}
    middleware = _middleware(tmp_path)
    directory = _uploads_dir(tmp_path)
    key = files.Location(directory, "paper.md", "user")
    monkeypatch.setattr(files, "locate", lambda rt, path: key if path == "/mnt/user-data/uploads/paper.md" else None)
    producer = History("source")
    producer.receive(result(1), (event(1),))
    producer.instructions.add([("definition", "a" * 64)])
    with bind("thread", producer), files.writing(key, text):
        (directory / key.name).write_text(text, encoding="utf-8")
    human = _human("question", [{"filename": key.name}])
    human.id = "msg"
    h = History("receiving", producer.dump())
    with bind("thread", h):
        message = middleware.before_agent({"messages": [human]}, runtime)["messages"][-1]
        assert "verified" in message.content
        assert h.reads == producer.reads and not h.unknown
    # Pause immediately after upload expansion, before any assistant reply.
    saved = json.loads(json.dumps(h.dump()))
    state = {"messages": [message]}
    for checkpoint in (saved, branch_evidence(saved, state, state)):
        resumed = History("resume", checkpoint, [message])
        assert resumed.reads == producer.reads
        assert resumed.instructions.items == producer.instructions.items and not resumed.instructions.unknown
    # Expansion can also follow a server delivery. The unexpanded message
    # retains just its own evidence and the expanded one retains both.
    earlier = History("earlier", producer.dump())
    earlier.receive(human, (event(2),))
    with bind("thread", earlier):
        expanded = middleware.before_agent({"messages": [human]}, runtime)["messages"][-1]
    for selected, expected in [(human, {"2"}), (expanded, {"1", "2"})]:
        restored = History("new", earlier.dump(), [selected])
        assert {read.dispatch for read in restored.reads} == expected and not restored.unknown
    assert not History("new", saved, [human]).instructions.unknown
    assert not History("new", saved, [human]).instructions.items
    saved.pop("instructions")
    assert History("legacy", saved, [message]).instructions.unknown
    later = History("listing", producer.dump())
    with bind("thread", later), collect_sources(later.receive), delivery(SimpleNamespace(runtime=runtime, tool_call={"id": "call"})) as finish:
        listing = _list_uploaded_files_impl(True, runtime=runtime, _paths=middleware._paths)
        message = finish(ToolMessage(content=json.dumps(listing), tool_call_id="call"))
        assert "verified" in message.content
        assert later.reads == producer.reads and later.unknown


def test_saved_image_and_live_replacement_are_different(tmp_path, monkeypatch):
    from test_view_image_middleware import _image_urls, _view_budget_image, budget_image_runtime

    from deerflow.agents.middlewares.view_image_middleware import ViewImageMiddleware
    from deerflow.storage import BlobRef

    runtime, payloads = budget_image_runtime.__wrapped__(tmp_path, monkeypatch)
    virtual = next(iter(payloads))
    payload = payloads[virtual]

    class Store:
        gets = 0

        def put_bytes(self, data, **kw):
            return BlobRef(sha256=hashlib.sha256(data).hexdigest(), size=len(data), kind="viewed-image", content_type="image/png")

        def get_bytes(self, ref):
            self.gets += 1
            return payload

    store = Store()
    monkeypatch.setattr("deerflow.storage.get_blob_store_if_enabled", lambda: store)
    from pathlib import Path

    target = Path(runtime.state["thread_data"]["outputs_path"]) / "0.png"
    key = files.Location(target.parent, target.name, "user")
    monkeypatch.setattr(files, "locate", lambda rt, path: key)
    producer = History("source")
    producer.receive(result(1), (event(1),))
    with bind("thread", producer):
        with files.writing(key, payload):
            target.write_bytes(payload)
    viewed = History("viewer", producer.dump())
    with bind("thread", viewed):
        request = _view_budget_image(runtime, virtual, "c")
        assert not viewed.reads
    target.unlink()
    target.write_bytes(payload)
    saved = json.loads(json.dumps(viewed.dump()))
    assert str(target) not in str(saved)
    receiver = History("receive", saved)
    with bind("thread", receiver):
        assert _image_urls(ViewImageMiddleware()._inject(request))
        assert receiver.reads == producer.reads and not receiver.unknown
    assert store.gets == 1
    omitted = History("omit", saved)
    with bind("thread", omitted), monkeypatch.context() as omit:
        omit.setattr(files, "locate", lambda *a: pytest.fail("omitted path lookup"))
        assert not _image_urls(ViewImageMiddleware(max_injected_total_chars=1)._inject(request))
        assert not omitted.reads and not omitted.unknown and store.gets == 1
        legacy = History("legacy")
        with bind("thread", legacy):
            assert not _image_urls(ViewImageMiddleware(max_injected_total_chars=1)._inject(request))
            assert legacy.unknown and not legacy.reads and store.gets == 1
    monkeypatch.setattr("deerflow.storage.get_blob_store_if_enabled", lambda: None)
    fallback = History("live", saved)
    with bind("thread", fallback):
        assert _image_urls(ViewImageMiddleware()._inject(request))
        assert fallback.unknown and not fallback.reads
        reply = AIMessage(content="answer", id="id")
        fallback.answer(reply)
        assert History("next", fallback.dump(), [reply]).unknown
    replacement = History("replacement", saved)
    replacement.receive(result(2), (event(2),))
    with bind("thread", replacement), files.writing(key, payload):
        target.write_bytes(payload)
    fresh = History("fresh", replacement.dump())
    with bind("thread", fresh):
        assert _image_urls(ViewImageMiddleware()._inject(request))
        assert fresh.reads == replacement.reads and not fresh.unknown
        assert not fresh.reads.intersection(producer.reads)


@pytest.mark.parametrize("phase", ["receipt", "live"])
def test_temporary_image_directory_swap_cannot_borrow_proof(tmp_path, monkeypatch, phase):
    from importlib import import_module
    from pathlib import Path

    from test_view_image_middleware import _image_urls, _view_budget_image, budget_image_runtime

    from deerflow.agents.middlewares.view_image_middleware import ViewImageMiddleware
    from deerflow.storage import BlobRef

    runtime, payloads = budget_image_runtime.__wrapped__(tmp_path, monkeypatch)
    virtual = next(iter(payloads))
    data = payloads[virtual]
    folder = Path(runtime.state["thread_data"]["outputs_path"])
    target = folder / "0.png"
    key = files.Location(folder.parent, "outputs/0.png", "user")
    monkeypatch.setattr(files, "locate", lambda *_: key)
    producer = History("writer")
    producer.receive(result(1), (event(1),))
    with bind("thread", producer), files.writing(key, data):
        target.write_bytes(data)
    alternative = folder.with_name("alternative")
    alternative.mkdir()
    (alternative / target.name).write_bytes(data)
    backup = folder.with_name("backup")
    tool = import_module("deerflow.tools.builtins.view_image_tool")
    read = tool.read_host_image
    phases = []

    def swapped(path):
        phases.append(phase)
        folder.rename(backup)
        alternative.rename(folder)
        try:
            return read(path)
        finally:
            folder.rename(alternative)
            backup.rename(folder)

    if phase == "receipt":
        ref = BlobRef(sha256=hashlib.sha256(data).hexdigest(), size=len(data), kind="viewed-image", content_type="image/png")
        store = SimpleNamespace(put_bytes=lambda *a, **kw: ref, get_bytes=lambda ref: data)
        monkeypatch.setattr("deerflow.storage.get_blob_store_if_enabled", lambda: store)
        monkeypatch.setattr(tool, "read_host_image", swapped)
    receipt = History("receipt", producer.dump())
    with bind("thread", receipt):
        request = _view_budget_image(runtime, virtual, "c")
        assert not receipt.reads and not receipt.unknown
    if phase == "live":
        monkeypatch.setattr(tool, "read_host_image", swapped)
    receiving = History("receiver", receipt.dump())
    with bind("thread", receiving):
        assert _image_urls(ViewImageMiddleware()._inject(request))
        assert phases == [phase]
        assert receiving.unknown and not receiving.reads

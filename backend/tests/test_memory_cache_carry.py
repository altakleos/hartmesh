"""The file storage keeps its cached document over a commit of at most one written and one removed fact.

It may do so only while what it then answers is what a fresh storage reads.
"""

import json
import logging
import os
import random
import threading
from pathlib import Path

import pytest

from deerflow.agents.memory.backends.deermem.deermem.config import DeerMemConfig
from deerflow.agents.memory.backends.deermem.deermem.core import storage as storage_module
from deerflow.agents.memory.backends.deermem.deermem.core.markdown_storage import MarkdownMemoryStorage
from deerflow.agents.memory.backends.deermem.deermem.core.storage import FileMemoryStorage

SCOPE = {"user_id": "alice"}
STORAGES = [FileMemoryStorage, MarkdownMemoryStorage]


def _storage(kind, root: Path):
    return kind(DeerMemConfig(storage_path=str(root)))


def _fact(fact_id: str, content: str) -> dict:
    return {"id": fact_id, "content": content, "category": "context", "confidence": 0.8, "createdAt": "2026-01-01T00:00:00Z", "source": "manual"}


def _revision(storage, agent: str) -> int:
    return storage.load(agent, **SCOPE)["revision"]


def _apply(storage, agent: str = "a", *, upserts=(), deletes=(), summaries=None, revision=None) -> dict:
    change = {"upserts": list(upserts), "upsertRevisions": {}, "deletes": list(deletes)}
    facts = {fact["id"]: fact for fact in storage.load(agent, **SCOPE)["facts"]}
    change["upsertRevisions"] = {fact["id"]: facts.get(fact["id"], {}).get("revision") for fact in upserts}
    change["deleteRevisions"] = {fact_id: facts[fact_id]["revision"] for fact_id in deletes if fact_id in facts}
    if summaries is not None:
        change["summaries"] = summaries
    return storage.apply_changes(change, agent_name=agent, expected_manifest_revision=_revision(storage, agent) if revision is None else revision, **SCOPE)


def _seeded(kind, root: Path, count: int = 3):
    storage = _storage(kind, root)
    for index in range(count):
        _apply(storage, upserts=[_fact(f"fact_{index}", f"Fact {index}")])
    storage.load("a", **SCOPE)
    return storage


def _count_reads(monkeypatch, storage) -> list[str]:
    """The agent of every time all of an agent's fact files are read."""
    reads: list[str] = []
    load_all = storage._load_agent_facts

    def counted(path, agent_name, **kwargs):
        if agent_name is not None:
            reads.append(agent_name)
        return load_all(path, agent_name, **kwargs)

    monkeypatch.setattr(storage, "_load_agent_facts", counted)
    return reads


def _scribble(document: dict) -> None:
    document.get("user", {}).clear()
    for fact in document.get("facts", document.get("upsertedFacts", [])):
        fact["content"] = "scribbled"
        fact.setdefault("topics", []).append("scribbled")
    document.get("facts", []).clear()


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("kind", STORAGES)
def test_every_cached_read_is_what_a_fresh_storage_reads(kind, seed, tmp_path, monkeypatch):
    """Two storages on one folder change it by turns, over two agents of one person."""
    random_ = random.Random(seed)
    writers = [_storage(kind, tmp_path), _storage(kind, tmp_path)]
    words = ["Orders", "close", "at", "noon\r\n", "Zürich\n", "Казани", " "]
    kinds = ["create", "create", "edit", "edit", "edit", "unchanged", "delete", "replace", "import", "clear", "summary", "failed", "scribble"]
    created = 0
    for _step in range(150):
        writer = writers[random_.randrange(2)]
        agent = random_.choice(["a", "a", "a", "b"])
        for one in writers:
            if random_.random() < 0.7:
                one.load(agent, **SCOPE)
        facts = writer.load(agent, **SCOPE)["facts"]
        ids = [fact["id"] for fact in facts]
        action = random_.choice(kinds if len(ids) > 2 else ["create"])
        text = "".join(random_.choices(words, k=4)).strip() or "text"
        created += 1
        new = _fact(f"fact_{random_.randrange(10**6):06d}_{created}", text)
        if action == "create":
            _apply(writer, agent, upserts=[new])
        elif action == "edit":
            _apply(writer, agent, upserts=[{**random_.choice(facts), "content": text, "confidence": random_.choice([0.1, 0.9])}])
        elif action == "unchanged":
            _apply(writer, agent, upserts=[random_.choice(facts)])
        elif action == "delete":
            _apply(writer, agent, deletes=[random_.choice(ids)])
        elif action == "replace":
            _apply(writer, agent, upserts=[new], deletes=[random_.choice(ids)])
        elif action == "import":
            _apply(writer, agent, upserts=[new, _fact(f"{new['id']}_2", text)], deletes=ids[:2], summaries={"user": {}})
        elif action == "clear":
            _apply(writer, agent, deletes=ids)
        elif action == "summary":
            _apply(writer, agent, summaries={"user": {"workContext": {"summary": text, "updatedAt": "2026-01-01T00:00:00Z"}}})
        elif action == "failed":
            with monkeypatch.context() as broken:
                write = storage_module._atomic_write

                def refuse_manifest(path, raw, write=write):
                    if path.name == "memory.json":
                        raise OSError("disk full")
                    write(path, raw)

                broken.setattr(storage_module, "_atomic_write", refuse_manifest)
                with pytest.raises(OSError):
                    _apply(writer, agent, upserts=[new])
        else:
            answer = _apply(writer, agent, upserts=[{**facts[0], "content": text}])
            _scribble(answer)
            _scribble(writer.load(agent, **SCOPE))
        fresh = _storage(kind, tmp_path)
        for name in ("a", "b"):
            expected = fresh.load(name, **SCOPE)
            for one in writers:
                assert one.load(name, **SCOPE) == expected, (action, name)


@pytest.mark.parametrize("kind", STORAGES)
def test_an_edit_and_the_read_after_it_open_all_fact_files_only_after_another_writer(kind, tmp_path, monkeypatch):
    storage = _seeded(kind, tmp_path)
    reads = _count_reads(monkeypatch, storage)

    def edit_then_read(text: str) -> int:
        reads.clear()
        _apply(storage, upserts=[{**storage.load("a", **SCOPE)["facts"][0], "content": text}])
        assert storage.load("a", **SCOPE)["facts"][0]["content"] == text
        return len(reads)

    assert edit_then_read("first") == 0
    _apply(_storage(kind, tmp_path), upserts=[_fact("fact_new", "from another process")])
    assert edit_then_read("second") == 1
    for change in ({"upserts": [_fact("fact_more", "one more")]}, {"deletes": ["fact_more"]}):
        reads.clear()
        _apply(storage, **change)
        assert storage.load("a", **SCOPE) == _storage(kind, tmp_path).load("a", **SCOPE)
        assert not reads


@pytest.mark.parametrize(
    "change",
    [
        {"upserts": [_fact("fact_x", "x"), _fact("fact_y", "y")]},
        {"deletes": ["fact_0", "fact_1"]},
        {"upserts": [_fact("fact_x", "x")], "summaries": {"user": {}}},
    ],
    ids=["several facts", "clear", "with summaries"],
)
def test_a_larger_change_drops_the_cache(change, tmp_path):
    storage = _seeded(FileMemoryStorage, tmp_path)
    _apply(storage, **change)
    assert ("alice", "a") not in storage._memory_cache


def _left_over_journal(storage, root: Path) -> None:
    (root / "users" / "alice" / ".memory.journal.json").write_text('{"operationId": "done", "state": "committed"}', encoding="utf-8")


def _fact_file_changed_by_hand(storage, root: Path) -> None:
    """Or read while a commit that was then rolled back had written it: the manifest does not tell."""
    (path,) = (root / "users" / "alice" / "agents" / "a" / "facts").glob("**/fact_1.md")
    path.write_text(path.read_text(encoding="utf-8").replace("Fact 1", "Changed by hand"), encoding="utf-8")


def _summary_written_elsewhere(storage, root: Path) -> None:
    _apply(_storage(FileMemoryStorage, root), summaries={"user": {"workContext": {"summary": "new", "updatedAt": "2026-01-01T00:00:00Z"}}})


def _whole_document_saved(storage, root: Path) -> None:
    """``save`` caches what it wrote without having read the fact files first."""
    storage.save(storage.load("a", **SCOPE), "a", **SCOPE)
    assert ("alice", "a") in storage._memory_cache


@pytest.mark.parametrize("doubt", [_left_over_journal, _fact_file_changed_by_hand, _summary_written_elsewhere, _whole_document_saved])
def test_a_doubtful_entry_is_not_carried(doubt, tmp_path):
    storage = _seeded(FileMemoryStorage, tmp_path)
    doubt(storage, tmp_path)
    # Read from the file: a storage's load would finish a left-over journal itself.
    revision = json.loads((tmp_path / "users" / "alice" / "memory.json").read_text(encoding="utf-8"))["revision"]
    storage.apply_changes({"upserts": [_fact("fact_x", "x")], "upsertRevisions": {"fact_x": None}}, agent_name="a", expected_manifest_revision=revision, **SCOPE)
    assert ("alice", "a") not in storage._memory_cache
    assert storage.load("a", **SCOPE) == _storage(FileMemoryStorage, tmp_path).load("a", **SCOPE)


def test_an_entry_read_without_a_summary_is_not_carried(tmp_path):
    """As after an unreadable summary was set aside: nothing then shows which revision was read."""
    storage = _seeded(MarkdownMemoryStorage, tmp_path)
    (tmp_path / "users" / "alice" / "memory.json").unlink()
    storage._memory_cache.clear()
    storage.load("a", **SCOPE)
    _apply(storage, upserts=[_fact("fact_x", "x")])
    assert ("alice", "a") not in storage._memory_cache


def test_a_commit_stands_when_the_cache_cannot_be_kept(tmp_path, monkeypatch, caplog):
    storage = _seeded(FileMemoryStorage, tmp_path)

    def broken(*_args, **_kwargs):
        raise OSError("gone")

    monkeypatch.setattr(storage, "_document_from_memory_file", broken)
    with caplog.at_level(logging.WARNING):
        storage.apply_changes({"upserts": [_fact("fact_x", "x")], "upsertRevisions": {"fact_x": None}}, agent_name="a", expected_manifest_revision=3, **SCOPE)
    monkeypatch.undo()
    assert ("alice", "a") not in storage._memory_cache
    assert "fact_x" in [fact["id"] for fact in storage.load("a", **SCOPE)["facts"]]


def test_no_other_writer_gets_between_the_commit_and_the_kept_entry(tmp_path, monkeypatch):
    storage = _seeded(FileMemoryStorage, tmp_path)
    other = _storage(FileMemoryStorage, tmp_path)
    revision = _revision(storage, "a")
    carry = storage._carry_cache_over_commit
    writer = threading.Thread(target=_apply, args=(other,), kwargs={"upserts": [_fact("fact_other", "other")]})
    waited: list[bool] = []

    def while_another_writes(*args, **kwargs):
        writer.start()
        writer.join(timeout=0.5)
        waited.append(writer.is_alive())
        carry(*args, **kwargs)

    monkeypatch.setattr(storage, "_carry_cache_over_commit", while_another_writes)
    storage.apply_changes({"upserts": [_fact("fact_x", "x")], "upsertRevisions": {"fact_x": None}}, agent_name="a", expected_manifest_revision=revision, **SCOPE)
    writer.join(timeout=10)
    assert waited == [True]
    assert storage.load("a", **SCOPE) == _storage(FileMemoryStorage, tmp_path).load("a", **SCOPE)


def test_a_summary_replaced_while_the_entry_is_built_is_noticed_at_the_next_read(tmp_path, monkeypatch):
    """By a writer that takes no lock: the signature is taken before the summary is read."""
    storage = _seeded(FileMemoryStorage, tmp_path)
    carried = storage._document_from_memory_file
    manifest = tmp_path / "users" / "alice" / "memory.json"

    def replaced_behind(*args, **kwargs):
        document = carried(*args, **kwargs)
        manifest.write_text(manifest.read_text(encoding="utf-8").replace('"revision": 4', '"revision": 40'), encoding="utf-8")
        return document

    monkeypatch.setattr(storage, "_document_from_memory_file", replaced_behind)
    storage.apply_changes({"upserts": [_fact("fact_x", "x")], "upsertRevisions": {"fact_x": None}}, agent_name="a", expected_manifest_revision=3, **SCOPE)
    monkeypatch.undo()
    assert storage.load("a", **SCOPE)["revision"] == 40


@pytest.mark.parametrize("operation", ["load", "reload"])
def test_fact_files_are_signed_before_they_are_read(operation, tmp_path, monkeypatch):
    """A fact file replaced once it has been read is noticed before the entry is kept."""
    storage = _seeded(FileMemoryStorage, tmp_path)
    storage._memory_cache.clear()
    read = storage._read_document

    def then_changed(*args, **kwargs):
        document = read(*args, **kwargs)
        _fact_file_changed_by_hand(storage, tmp_path)
        return document

    with monkeypatch.context() as patched:
        patched.setattr(storage, "_read_document", then_changed)
        getattr(storage, operation)("a", **SCOPE)
    storage.apply_changes({"upserts": [_fact("fact_x", "x")], "upsertRevisions": {"fact_x": None}}, agent_name="a", expected_manifest_revision=3, **SCOPE)
    assert storage.load("a", **SCOPE) == _storage(FileMemoryStorage, tmp_path).load("a", **SCOPE)


def test_the_entry_is_a_copy_of_the_document_it_was_given(tmp_path, monkeypatch):
    """Nothing keeps a hand on that document today; the entry must not depend on it."""
    storage = _seeded(FileMemoryStorage, tmp_path)
    document = storage.load("a", **SCOPE)
    built: list[dict] = []
    read = storage._read_document

    def kept(*args, **kwargs):
        built.append(read(*args, **kwargs))
        return built[-1]

    monkeypatch.setattr(storage, "_read_document", kept)
    assert storage.save(document, "a", **SCOPE)
    _scribble(built[-1])
    assert storage.load("a", **SCOPE) == _storage(FileMemoryStorage, tmp_path).load("a", **SCOPE)


def test_a_fact_file_rewritten_in_place_with_its_old_time_is_read_again(tmp_path):
    storage = _seeded(FileMemoryStorage, tmp_path)
    (path,) = (tmp_path / "users" / "alice" / "agents" / "a" / "facts").glob("**/fact_1.md")
    before = path.stat()
    rewritten = path.read_text(encoding="utf-8").replace("Fact 1", "Fact 9")
    path.write_text(rewritten, encoding="utf-8")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    assert (after.st_ino, after.st_size, after.st_mtime_ns) == (before.st_ino, before.st_size, before.st_mtime_ns)

    _apply(storage, upserts=[_fact("fact_x", "x")])
    fact = next(fact for fact in storage.load("a", **SCOPE)["facts"] if fact["id"] == "fact_1")
    assert fact["content"] == "Fact 9"
    _apply(storage, upserts=[{**fact, "category": "preference"}])
    assert "Fact 9" in path.read_text(encoding="utf-8")


def test_a_written_fact_gone_before_the_entry_is_built_drops_the_cache(tmp_path, monkeypatch):
    storage = _seeded(FileMemoryStorage, tmp_path)
    carry = storage._carry_cache_over_commit

    def removed_first(*args, **kwargs):
        (path,) = (tmp_path / "users" / "alice" / "agents" / "a" / "facts").glob("**/fact_x.md")
        path.unlink()
        carry(*args, **kwargs)

    monkeypatch.setattr(storage, "_carry_cache_over_commit", removed_first)
    _apply(storage, upserts=[_fact("fact_x", "x")])
    assert ("alice", "a") not in storage._memory_cache
    assert storage.load("a", **SCOPE) == _storage(FileMemoryStorage, tmp_path).load("a", **SCOPE)

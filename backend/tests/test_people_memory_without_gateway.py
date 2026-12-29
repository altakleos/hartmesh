"""Programs without the Gateway and people's memories in the database: they bring it up to date first and move nothing.

The switch that puts people's memories there is turned on by these tests.
"""

from __future__ import annotations

import logging
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from test_people_memory_in_rows import ANN
from test_personal_data_register import _postgres

from deerflow.agents.memory import database_storage, reset_memory_manager
from deerflow.agents.memory import manager as manager_module
from deerflow.agents.memory.database_pool import MemoryUnavailable
from deerflow.client import DeerFlowClient
from deerflow.config.database_config import DatabaseConfig
from deerflow.config.memory_config import MemoryConfig, get_memory_config, set_memory_config
from deerflow.persistence import bootstrap, engine

SCRIPTS = Path(__file__).parents[1] / "scripts"
LOAD_SAMPLE = Path(__file__).parents[2] / "scripts" / "load_memory_sample.py"
FACT = "The shop opens at nine"


@pytest.fixture(params=["sqlite", "postgresql"])
def database(request, tmp_path, monkeypatch):
    """A database that nobody has opened yet, as the settings name it."""
    monkeypatch.setattr(engine, "_brought_up", set())
    if request.param == "sqlite":
        yield DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path / "data"))
        return
    with _postgres() as server:
        # One that does not exist yet: the program makes it, as the Gateway would.
        url = sa.engine.make_url(server.langgraph_url)
        name = url.database + "_fresh"
        yield DatabaseConfig(backend="postgres", postgres_url=url.set(database=name).render_as_string(hide_password=False))
        with sa.create_engine(url.set(drivername="postgresql+psycopg"), isolation_level="AUTOCOMMIT").connect() as connection:
            connection.execute(sa.text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def people_in(tmp_path, monkeypatch):
    """The installation's settings keep people's memories in *database*; its client is that of a program."""
    before = get_memory_config()

    def configured(database):
        memory = MemoryConfig(enabled=True, backend_config={"storage_path": str(tmp_path / "files"), "retrieval_adapter": ""})
        monkeypatch.setattr(database_storage, "PEOPLE_MOVED", True)
        monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(database=database, memory=memory))
        monkeypatch.setattr(manager_module, "_host_default_llm", lambda: object())
        monkeypatch.setattr("deerflow.client.get_effective_user_id", lambda: ANN)
        reset_memory_manager()
        set_memory_config(memory)
        client = DeerFlowClient.__new__(DeerFlowClient)
        client._agent_name = None
        return client

    yield configured
    reset_memory_manager()
    set_memory_config(before)


def upgrades(monkeypatch, fail=False):
    """How often the schema was brought up to date."""
    found, real = [], bootstrap.bootstrap_schema

    async def noted(*args, **kwargs):
        found.append(args)
        if fail and len(found) == 1:
            raise RuntimeError("postgresql://ann:secret@host/db")
        return await real(*args, **kwargs)

    monkeypatch.setattr(bootstrap, "bootstrap_schema", noted)
    return found


def test_the_first_program_brings_the_database_up_to_date_once_and_keeps_no_file(database, people_in, tmp_path, monkeypatch):
    done = upgrades(monkeypatch)
    client = people_in(database)
    client.create_memory_fact(FACT)
    # A database that did not exist is made first, and then brought up to date.
    first = len(done)
    assert first and [fact["content"] for fact in client.get_memory()["facts"]] == [FACT]
    client.clear_memory()
    assert client.get_memory()["facts"] == [] and len(done) == first
    # Another manager in this process asks nothing again.
    reset_memory_manager()
    client.create_memory_fact(FACT)
    assert len(done) == first and not list((tmp_path / "files").rglob("*.md"))


def test_one_that_cannot_says_so_writes_no_file_and_tries_again(database, people_in, tmp_path, monkeypatch, caplog):
    done = upgrades(monkeypatch, fail=True)
    client = people_in(database)
    with caplog.at_level(logging.WARNING), pytest.raises(Exception) as failed:
        client.create_memory_fact(FACT)
    assert isinstance(failed.value.__cause__ or failed.value, (MemoryUnavailable, OSError))
    assert "secret" not in caplog.text and "RuntimeError" in caplog.text
    assert not list((tmp_path / "files").rglob("*.md"))
    client.create_memory_fact(FACT)
    assert len(done) > 1 and client.get_memory()["facts"]


def test_a_process_whose_engine_was_opened_has_done_it(database, people_in, monkeypatch):
    import asyncio

    async def opened():
        await engine.init_engine_from_config(database)
        await engine.close_engine()

    asyncio.run(opened())
    done = upgrades(monkeypatch)
    people_in(database).create_memory_fact(FACT)
    assert done == []


@pytest.mark.parametrize("path", [SCRIPTS / "migrate_memory_markdown.py", LOAD_SAMPLE])
def test_a_tool_that_works_on_memory_files_says_what_to_do_instead(path, people_in, tmp_path, monkeypatch, capsys):
    people_in(DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path)))
    target = tmp_path / "memory.json"
    arguments = ["--all-users", "--storage-path", str(tmp_path)] if path.name.startswith("migrate") else ["--target", str(target)]
    monkeypatch.setattr(sys, "argv", [path.name, *arguments])
    with pytest.raises(SystemExit) as ended:
        runpy.run_path(str(path), run_name="__main__")
    said = capsys.readouterr().out + str(ended.value)
    assert "kept in the database" in said and not target.exists()


def test_in_files_the_tools_work_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: pytest.fail("not asked"))
    assert database_storage.people_in_database() is False
    monkeypatch.setattr(database_storage, "PEOPLE_MOVED", True)

    def none():
        raise FileNotFoundError("config.yaml")

    monkeypatch.setattr("deerflow.config.app_config.get_app_config", none)
    assert database_storage.people_in_database() is False


def test_moving_the_old_global_memory_file_says_who_takes_it_over(tmp_path, monkeypatch, caplog):
    sys.path.insert(0, str(SCRIPTS))
    try:
        import migrate_user_isolation as script
    finally:
        sys.path.remove(str(SCRIPTS))
    (tmp_path / "memory.json").write_text("{}", encoding="utf-8")
    paths = SimpleNamespace(base_dir=tmp_path, user_memory_file=lambda user_id: tmp_path / "users" / user_id / "memory.json")
    monkeypatch.setattr(script, "people_in_database", lambda: True)
    with caplog.at_level(logging.WARNING):
        script.migrate_memory(paths, "ann")
    assert "kept in the database" in caplog.text and (tmp_path / "users" / "ann" / "memory.json").exists()

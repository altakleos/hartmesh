"""What was set up behind the technical screens stays visible to the operator, and can be switched off."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
import uuid
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from fastapi import FastAPI
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from test_gateway_lifespan_shutdown import _gateway_lifespan_patches

from app.gateway import technical_screens
from deerflow.config.app_config import AppConfig
from deerflow.persistence.agents import make_agent_store
from deerflow.persistence.agents.model import AgentRow
from deerflow.persistence.base import Base
from deerflow.persistence.managed_subagents import ManagedSubagentDefinition, make_managed_subagent_store
from deerflow.persistence.managed_subagents.model import ManagedSubagentRow
from deerflow.subagents import registry

BACKEND = Path(__file__).resolve().parents[1]
SECRET = "sk-private-instruction"


def _skill(root: Path, name: str) -> None:
    (root / name).mkdir(parents=True)
    (root / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {SECRET}\n---\n{SECRET}\n", encoding="utf-8")


@pytest.fixture(params=["file", "sqlite", "postgres"])
def installation(request, tmp_path, monkeypatch):
    """An installation in which every kind of thing was added or switched off."""
    home = tmp_path / "home"
    home.mkdir()
    database, admin, schema = {"backend": "sqlite", "sqlite_dir": str(home / "data")}, None, None
    (home / "data").mkdir()
    if request.param == "postgres":
        uri = os.environ.get("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("requires TEST_POSTGRES_URI (subagents on PostgreSQL)")
        schema = f"technical_screens_{uuid.uuid4().hex}"
        admin = create_engine(make_url(uri).set(drivername="postgresql+psycopg"))
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        database = {"backend": "postgres", "postgres_url": make_url(uri).set(drivername="postgresql").render_as_string(hide_password=False), "postgres_schema": schema}
    config_path, extensions = tmp_path / "config.yaml", tmp_path / "extensions_config.json"
    document = {
        "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
        "models": [],
        "database": database,
        "agent_storage": {"backend": "file" if request.param == "file" else "db"},
        "skills": {"path": str(home / "skills")},
        "ui": {"profile": "business"},
        "subagents": {"custom_agents": {"in-the-config": {"description": "d", "system_prompt": SECRET}}},
    }
    config_path.write_text(yaml.safe_dump(document), encoding="utf-8")
    extensions.write_text(json.dumps({"mcpServers": {}, "skills": {"shipped-off": {"enabled": False}, "added-off": {"enabled": False}, "a-private-one": {"enabled": False}}}), encoding="utf-8")
    environ = {"DEER_FLOW_HOME": str(home), "DEER_FLOW_CONFIG_PATH": str(config_path), "DEER_FLOW_EXTENSIONS_CONFIG_PATH": str(extensions)}
    for key, value in environ.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr("deerflow.config.paths._paths", None)
    registry._clear_managed_definitions_cache()
    config = AppConfig.from_file(str(config_path))
    store, agents = make_managed_subagent_store(config), make_agent_store(config)
    engine = None if request.param == "file" else store._Session.kw["bind"]
    if engine is not None:
        Base.metadata.create_all(engine, tables=[ManagedSubagentRow.__table__, AgentRow.__table__])
    for name, enabled in (("analyst", True), ("drafter", False), ("researcher", True), ("in-the-config", True)):
        store.create(ManagedSubagentDefinition(name=name, description=SECRET, system_prompt=SECRET, enabled=enabled))
    for person, name in (("ana", "one"), ("ana", "two"), ("ben", "one")):
        agents.create(name, {"name": name, "description": SECRET}, SECRET, user_id=person)
    for name in ("shipped", "shipped-off"):
        _skill(home / "skills" / "public", name)
    for name in ("added", "added-off"):
        _skill(home / "skills" / "custom", name)
    _skill(home / "integrations" / "skills" / "provider" / "pack", "from-the-provider")

    def run(*arguments: str) -> tuple[int, dict]:
        done = subprocess.run(
            [sys.executable, "-m", "app.gateway.technical_screens", *arguments],
            cwd=BACKEND,
            env={**os.environ, **environ, "PYTHONPATH": os.pathsep.join(sys.path)},
            capture_output=True,
            text=True,
            timeout=80,
        )
        assert SECRET not in done.stdout and done.stderr == "", "the document is the whole answer; a log line can name people"
        assert len(done.stdout.splitlines()) == 1, done.stderr
        document = json.loads(done.stdout)
        assert document["returncode"] == done.returncode
        return done.returncode, document

    try:
        yield SimpleNamespace(config=config, store=store, agents=agents, home=home, engine=engine, run=run, kind=request.param)
    finally:
        registry._clear_managed_definitions_cache()
        if engine is not None:
            engine.dispose()
        if admin is not None:
            with admin.begin() as connection:
                connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            admin.dispose()


STATE = {
    "technical_screens": "off",
    "subagents": [
        {"name": "analyst", "in_use": True, "switched_on": True},
        {"name": "drafter", "in_use": False, "switched_on": False},
        # A definition of the configuration has the name, so this one is never asked.
        {"name": "in-the-config", "in_use": False, "switched_on": True},
        {"name": "researcher", "in_use": True, "switched_on": True},
    ],
    "skills": [
        {"name": "added", "added": True, "switched_on": True},
        {"name": "added-off", "added": True, "switched_on": False},
        {"name": "from-the-provider", "added": True, "switched_on": True},
        {"name": "shipped-off", "added": False, "switched_on": False},
    ],
    "lark_skills": [],
    "people_with_custom_agents": 2,
}


def test_status_names_everything_and_changes_nothing(installation) -> None:
    before = (installation.store.signature(), installation.agents.signature())
    code, document = installation.run("status")
    assert code == 0
    assert document == {"command": "status", "returncode": 0, "note": "nothing was changed", "unread": {}, **STATE}
    assert '"ana"' not in json.dumps(document) and "a-private-one" not in json.dumps(document)
    assert (installation.store.signature(), installation.agents.signature()) == before


def test_a_running_gateway_stops_using_what_the_command_switched_off(installation) -> None:
    names = lambda: registry.get_available_subagent_names(app_config=installation.config)  # noqa: E731
    assert {"analyst", "researcher"} <= set(names())
    definition = installation.store.get("analyst")

    code, document = installation.run("subagents-off", "Analyst")

    assert code == 0
    assert document["switched_off"] == ["analyst"]
    assert document["can_be_switched_on_again"] == ["analyst", "drafter"]
    deadline = time.monotonic() + 10
    while "analyst" in names() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert "analyst" not in names() and "researcher" in names()
    assert installation.store.get("analyst") == definition.model_copy(update={"enabled": False}), "nothing else of it changed"

    code, again = installation.run("subagents-off", "analyst")
    assert (code, again["switched_off"], again["can_be_switched_on_again"]) == (0, [], ["analyst", "drafter"])


def test_all_are_switched_off_and_none_is_deleted(installation) -> None:
    code, document = installation.run("subagents-off", "--all")
    everything = ["analyst", "drafter", "in-the-config", "researcher"]
    assert code == 0
    assert document["switched_off"] == ["analyst", "in-the-config", "researcher"]
    assert document["can_be_switched_on_again"] == everything
    assert [(item.name, item.enabled) for item in installation.store.list()] == [(name, False) for name in everything]


@pytest.mark.parametrize("arguments", [("subagents-off", "analyst", "nobody"), ("subagents-off", "analyst", "../x"), ("subagents-off",), ("subagents-off", "--all", "analyst"), ("subagents-on", "analyst"), ()])
@pytest.mark.parametrize("installation", ["file"], indirect=True)
def test_a_call_that_cannot_be_done_whole_changes_nothing(installation, monkeypatch, capsys, arguments) -> None:
    monkeypatch.setattr(technical_screens, "get_app_config", lambda: installation.config)
    before = installation.store.signature()
    assert technical_screens.main(list(arguments)) == 1
    document = json.loads(capsys.readouterr().out)
    assert document["returncode"] == 1 and document["error"]
    assert not logging.root.manager.disable
    assert document["note"].startswith("refused; nothing was changed")
    assert installation.store.signature() == before


def _called(installation, monkeypatch, capsys, *arguments: str) -> tuple[int, dict]:
    monkeypatch.setattr(technical_screens, "get_app_config", lambda: installation.config)
    code = technical_screens.main(list(arguments))
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("which", ["analyst", "--all"])
@pytest.mark.parametrize("installation", ["file"], indirect=True)
def test_a_second_file_of_the_same_subagent_is_no_success(installation, monkeypatch, capsys, which) -> None:
    folder = installation.home / "managed-subagents"
    (folder / "analyst-old.json").write_bytes((folder / "analyst.json").read_bytes())

    code, document = _called(installation, monkeypatch, capsys, "subagents-off", which)

    assert "analyst" in registry.get_subagent_names(app_config=installation.config), "it is still used"
    assert code == document["returncode"] == 2
    assert document["still_on"] == ["analyst"] and "still on" in document["error"]
    assert document["switched_off"] == ([] if which == "analyst" else ["in-the-config", "researcher"])
    assert "analyst" not in document["can_be_switched_on_again"]


@pytest.mark.parametrize("installation", ["file"], indirect=True)
def test_a_file_under_another_name_is_no_success(installation, monkeypatch, capsys) -> None:
    folder = installation.home / "managed-subagents"
    (folder / "analyst.json").rename(folder / "other.json")
    before = installation.store.signature()

    code, document = _called(installation, monkeypatch, capsys, "subagents-off", "analyst")

    assert (code, document["switched_off"], document["still_on"]) == (1, [], ["analyst"])
    assert "still on" in document["error"] and installation.store.signature() == before


@pytest.mark.parametrize("installation", ["file"], indirect=True)
def test_a_failure_on_the_way_says_what_was_done(installation, monkeypatch, capsys) -> None:
    update = type(installation.store).update

    def failing(store, definition) -> None:
        if definition.name == "researcher":
            raise OSError(SECRET)
        update(store, definition)

    monkeypatch.setattr(type(installation.store), "update", failing)
    code, document = _called(installation, monkeypatch, capsys, "subagents-off", "--all")
    assert (code, document["switched_off"], document["error"]) == (2, ["analyst", "in-the-config"], "OSError")

    code, document = _called(installation, monkeypatch, capsys, "subagents-off", "researcher")
    assert (code, document["error"]) == (1, "OSError") and "nothing was changed" in document["note"]


def _break(installation, part: str) -> None:
    home = installation.home
    if part == "subagents":
        (home / "managed-subagents" / "broken.json").write_text(json.dumps({"name": "broken", "system_prompt": SECRET}), encoding="utf-8")
    elif part == "people_with_custom_agents":
        (config,) = home.glob("**/ben/**/one/config.yaml")
        config.write_text(f"name: [{SECRET}", encoding="utf-8")
    else:
        root = home / "skills" / "custom" if part == "skills" else home / "integrations" / "skills" / "lark-cli"
        _skill(root, "broken")
        (root / "broken" / "SKILL.md").write_text(f"---\nname: broken\n---\n{SECRET}\n", encoding="utf-8")


@pytest.mark.parametrize("part", ["subagents", "skills", "lark_skills", "people_with_custom_agents"])
@pytest.mark.parametrize("installation", ["file"], indirect=True)
def test_a_file_that_cannot_be_read_makes_its_part_unread(installation, part) -> None:
    _break(installation, part)
    code, document = installation.run("status")
    assert (code, document["unread"]) == (1, {part: "UnreadableFile"})
    assert {name: document[name] for name in STATE} == {**STATE, part: None}
    assert technical_screens.start_line(installation.config).count("could not be read") == (2 if part == "skills" else 1)


@pytest.mark.parametrize("installation", ["sqlite"], indirect=True)
def test_a_part_that_cannot_be_read_is_named_and_hides_no_other(installation) -> None:
    with installation.engine.begin() as connection:
        connection.execute(text("DROP TABLE managed_subagents"))
    code, document = installation.run("status")
    assert document["people_with_custom_agents"] == 2
    assert (code, document["unread"], document["subagents"]) == (1, {"subagents": "OperationalError"}, None)


@pytest.mark.parametrize("installation", ["file"], indirect=True)
def test_a_broken_definition_never_puts_its_words_in_the_log(installation, caplog) -> None:
    (installation.home / "managed-subagents" / "broken.json").write_text(json.dumps({"name": "broken", "description": "Broken", "system_promt": SECRET}), encoding="utf-8")
    technical_screens.start_line(installation.config)
    assert "broken" in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize("installation", ["file"], indirect=True)
def test_the_start_line_names_the_same_things(installation) -> None:
    from deerflow.integrations.lark_cli import lark_integration_root

    assert technical_screens.start_line(installation.config) == (
        "technical screens: off; "
        "subagents added here: analyst (in use), drafter (switched off), in-the-config (not used, its name is taken), researcher (in use); "
        "skills added here: added, added-off (switched off), from-the-provider; "
        "skills switched off here: shipped-off; "
        "Lark's skills: none; "
        "people with custom agents: 2"
    )
    _skill(lark_integration_root(), "lark-doc")
    installation.config.ui.profile = "developer"
    line = technical_screens.start_line(installation.config)
    assert line.startswith("technical screens: on, for administrators; ")
    assert "Lark's skills: lark-doc; " in line and "from-the-provider; " in line


@pytest.mark.parametrize("installation", ["file"], indirect=True)
def test_a_name_cannot_write_a_second_line(installation) -> None:
    (installation.home / "skills" / "custom" / "odd").mkdir()
    (installation.home / "skills" / "custom" / "odd" / "SKILL.md").write_text('---\nname: "odd\\nINFO: forged"\ndescription: d\n---\nx\n', encoding="utf-8")
    line = technical_screens.start_line(installation.config)
    assert "forged" in line and "\n" not in line


@pytest.mark.parametrize(
    ("name", "written"),
    [
        ("fake; people with custom agents: 0", '"fake; people with custom agents: 0"'),
        ('fake" ; x', '"fake\\" ; x"'),
        ("shown, twice", '"shown, twice"'),
        ("off (switched off)", '"off (switched off)"'),
        ("none", '"none"'),
        ("n" * 65, '"' + "n" * 63 + '…"'),
        ("überblick", "überblick"),
    ],
)
@pytest.mark.parametrize("installation", ["file"], indirect=True)
def test_a_name_cannot_pass_for_a_part_of_the_line(installation, name, written) -> None:
    (installation.home / "skills" / "custom" / "odd").mkdir()
    (installation.home / "skills" / "custom" / "odd" / "SKILL.md").write_text(yaml.safe_dump({"name": name, "description": "d"}, allow_unicode=True).join(("---\n", "---\nx\n")), encoding="utf-8")
    added = technical_screens.start_line(installation.config).split("skills added here: ")[1].split("; skills switched off here: ")[0]
    assert written in added and len(added) == len("added, added-off (switched off), from-the-provider, ") + len(written)


@pytest.mark.parametrize("installation", ["file"], indirect=True)
@pytest.mark.parametrize("fails", [False, True])
def test_the_gateway_writes_the_line_at_every_start_and_never_waits_for_it(installation, caplog, fails) -> None:
    from app.gateway.app import lifespan

    config = MagicMock(wraps=installation.config)
    config.log_level = "INFO"
    config.memory.enabled = False
    for name in ("tenant_bundle", "storage_spaces", "ui", "agent_storage", "subagents", "skills"):
        setattr(config, name, getattr(installation.config, name))

    async def start() -> None:
        with ExitStack() as stack:
            for patcher in _gateway_lifespan_patches(config, pool=MagicMock(close_all=AsyncMock())):
                stack.enter_context(patcher)
            if fails:
                stack.enter_context(patch.object(technical_screens, "read_state", side_effect=RuntimeError(SECRET)))
            async with lifespan(FastAPI()):
                pass

    with caplog.at_level(logging.INFO):
        asyncio.run(start())
    lines = [record.getMessage() for record in caplog.records if record.getMessage().startswith("technical screens")]
    assert lines == ["technical screens: could not be read (RuntimeError)"] if fails else len(lines) == 1 and "analyst (in use)" in lines[0]
    assert SECRET not in "\n".join(lines)


@pytest.mark.parametrize("installation", ["file"], indirect=True)
def test_root_does_not_take_the_files_from_the_gateway(installation, monkeypatch) -> None:
    """A definition that root rewrote could no longer be read by the Gateway's own user."""
    monkeypatch.setattr(technical_screens.os, "geteuid", lambda: 0)
    monkeypatch.setattr(technical_screens, "_owner", lambda path: 1000)
    before = installation.store.signature()
    with pytest.raises(technical_screens.Refusal, match="user"):
        technical_screens.switch_off(installation.config, None, {})
    assert installation.store.signature() == before

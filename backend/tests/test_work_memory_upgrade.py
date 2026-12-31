"""Changing a provider's learning template takes effect at startup."""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_agent_instances import instances as instances
from test_synth_learns_once import Synth, said
from test_synth_memory_prescreen import PRACTICE, SETTINGS, answer, flush, screening

from deerflow.agents.memory.backends.deermem.deermem.core import prompt
from deerflow.config import app_config, prompt_pack


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_override", [False, True])
async def test_replacing_and_restoring_the_pack_switches_all_learning_rules_together(instances, tmp_path, monkeypatch, agent_override):
    root = tmp_path / "catalog"
    folder = root / "prompts"
    folder.mkdir(parents=True)
    (root / "connections").mkdir()
    (root / "connections" / "connections.json").write_text("{", encoding="utf-8")
    entry = folder / "prompts.json"
    old = tmp_path / "templates"
    source = Path(prompt.__file__).parent / "prompts"
    for dest in [old, old / "analyst"] if agent_override else [old]:
        dest.mkdir()
        for path in source.glob("*.yaml"):
            shutil.copy(path, dest)
    config = SimpleNamespace(product_pack=SimpleNamespace(path=root))
    monkeypatch.setattr(app_config, "peek_loaded_app_config", lambda **kwargs: config)
    monkeypatch.setenv("TEST_PROMPT", "never interpolate")
    model = Mock(invoke=Mock(return_value=answer(True)))
    _, records, hooks = screening("enforce", *[0.01] * 5)
    bot = await Synth.start(instances, tmp_path, monkeypatch, **SETTINGS, **hooks, prompts_dir=str(old))
    bot.base._llm = model

    async def check(active):
        model.reset_mock()
        await flush(bot, await bot.chat(), said(PRACTICE, 1))
        assert records[-1]["prescreen"]["verdict"] == "skip"
        assert model.invoke.call_count == int(active)
        if active:
            messages = model.invoke.call_args.args[0]
            assert messages[0].content.startswith("$TEST_PROMPT\n")
            assert "never interpolate" not in str(messages)
            assert [f["content"] for f in await bot.facts()] == [PRACTICE]

    await check(False)
    entry.write_text(json.dumps({"format": 1, "synth_memory_update": "$TEST_PROMPT"}), encoding="utf-8")
    await check(False)
    prompt_pack.installed.cache_clear()
    await check(True)
    entry.unlink()
    await check(True)
    prompt_pack.installed.cache_clear()
    await check(False)

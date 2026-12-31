"""A synth's database memory still extracts after the user-level judge votes to skip."""

import asyncio
import json
import logging
import statistics
from unittest.mock import Mock

import httpx
import pytest
from langchain_core.messages import AIMessage
from test_agent_instances import instances as instances
from test_memory_prescreen import _answer, _judge, _prescreen, _Server
from test_memory_prescreen_eval_script import _record, eval_script
from test_people_memory_in_rows import ANN, texts
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template
from test_synth_learns_once import Synth, said

from deerflow.agents.memory.manager import _host_default_extraction_callback

PRACTICE = "The monthly inventory takes place on Fridays."
SETTINGS = {"staleness_review_enabled": False, "consolidation_enabled": False, "debounce_seconds": 300}


def answer(learn=False):
    fact = {"content": PRACTICE, "category": "context", "scope": "project", "confidence": 0.95, "authority": "descriptive", "durability": "durable", "from": [1]}
    return AIMessage(content=json.dumps({"newFacts": [fact] if learn else []}), usage_metadata={"input_tokens": 75, "output_tokens": 25, "total_tokens": 100})


def screening(mode, *probabilities):
    replies = iter(probabilities)
    server = _Server(lambda request: httpx.Response(200, json=_answer(next(replies))))
    records = []

    def collect(record):
        _host_default_extraction_callback(record)
        records.append(record)

    return server, records, {"judge": _judge(_prescreen(server, mode=mode), prescreen_mode=mode), "extraction_callback": collect}


async def flush(synth, chat, messages):
    queued = await synth.hand_over(chat, messages)
    await asyncio.to_thread(queued._queue.flush)


def test_personal_database_still_consumes_a_skip(process, caplog):
    caplog.set_level(logging.INFO)
    server, records, hooks = screening("enforce", 0.01)
    model = Mock()
    memory = process(**SETTINGS, **hooks, host_llm=model)
    memory.add(thread_id="batch", messages=said(PRACTICE, 1), user_id=ANN)
    memory._queue.flush()
    assert server.count == len(records) == 1
    assert records[0]["prescreen"]["verdict"] == "skip"
    assert "synth_memory_always_extract" not in records[0]
    personal = eval_script.parse_record(1, records[0])
    assert personal.population == eval_script.NETWORK and personal.censored
    assert "verdict=skip" in caplog.text and "synth_memory_always_extract=True" not in caplog.text
    model.invoke.assert_not_called()
    assert texts(memory) == []
    memory.add(thread_id="batch", messages=said(PRACTICE, 1), user_id=ANN)
    memory._queue.flush()
    assert len(records) == 1


def compare_with_older_records(records, **options):
    # An enabling shadow sample from before the destination marker existed.
    sample = [_record(prescreen={"digest": str(i)}, trivial_only=False, reviewed=True, labels=["identity", "preference", "correction"]) for i in range(300)]
    before = eval_script.build_report(sample, source="test", **options)
    assert before["gate_summary"]["enable_recommended"]
    report = eval_script.build_report([*sample, *records], source="test", **options)
    for section in ("model", "review", "sensitive_stratum", "baseline_heuristic", "censoring", "gates", "gate_summary"):
        assert report[section] == before[section]
    assert report["input"]["records"] == len(sample) + len(records)
    return report


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["shadow", "enforce"])
async def test_ordinary_synth_batches_are_measured_but_never_scored(instances, tmp_path, monkeypatch, caplog, capsys, mode):
    caplog.set_level(logging.INFO)
    server, records, hooks = screening(mode, 0.01, 0.01, 0.92)
    synth = await Synth.start(instances, tmp_path, monkeypatch, **SETTINGS, **hooks)
    synth.base._llm = Mock(invoke=Mock(side_effect=[answer(True), answer(), answer()]))
    for text in (PRACTICE, "That was clear.", "The draft is open."):
        await flush(synth, await synth.chat(), said(text, 1))
    assert server.count == len(records) == 3
    assert [r["prescreen"]["verdict"] for r in records] == ["skip", "skip", "extract"]
    assert all(r["prescreen"]["mode"] == mode and r["prescreen"]["cached"] is False and r["prescreen"]["signals"] == [] for r in records)
    assert [r["mutations_accepted"] for r in records] == [1, 0, 0]
    assert [fact["content"] for fact in await synth.facts()] == [PRACTICE]
    assert all(r["synth_memory_always_extract"] is True for r in records)
    assert [line.split("verdict=")[1].split()[0] for line in caplog.messages if "synth_memory_always_extract=True" in line] == ["skip", "skip", "extract"]

    records[0].update(reviewed=True, labels=["preference"], trivial_only=False)
    for record in records[1:]:
        record["trivial_only"] = True
    path = tmp_path / "records.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    parsed = eval_script.load_records(path).records
    report = compare_with_older_records(parsed)
    separate = report["populations"]["always_extract"]
    assert separate["records"] == 3 and separate["modes"] == {mode: 3}
    assert separate["verdicts"] == {"skip": 2, "extract": 1, "none": 0}
    assert separate["saved_calls"] == separate["misses"] == separate["scored_skips"] == 0
    latency = [r["prescreen"]["duration_ms"] for r in records]
    assert separate["latency_ms"] == {"samples": 3, "p50": statistics.median(latency), "p95": max(latency)}
    assert separate["tokens"] == {"records": 3, "input": 225, "output": 75, "total": 300}
    assert separate["cost"]["total_usd"] is None
    prices = eval_script.Prices(input_per_mtok=10, output_per_mtok=20)
    priced = compare_with_older_records(parsed, prices=prices)
    assert priced["populations"]["always_extract"]["cost"]["total_usd"] == pytest.approx(0.00375)
    annotated = [eval_script.parse_record(i, dict(r, cost_usd=0.01)) for i, r in enumerate(records)]
    billed = compare_with_older_records(annotated, prices=prices)
    assert billed["populations"]["always_extract"]["cost"]["total_usd"] == pytest.approx(0.03)
    assert billed["populations"]["always_extract"]["cost"]["pricing"] == "record cost_usd"
    eval_script.print_report(billed)
    output = capsys.readouterr().out
    assert "always_extract" in output and "in=225 out=75 total=300" in output and "$0.0300" in output
    assert "extraction model" in output and "pre-screen reports no usage in tokens" in output
    with pytest.raises(SystemExit):
        eval_script.main(["--help"])
    help_text = capsys.readouterr().out
    assert "extraction model" in help_text and "pre-screen reports no usage in tokens" in help_text


@pytest.mark.asyncio
async def test_failed_extraction_after_skip_retries_with_cached_verdict(instances, tmp_path, monkeypatch):
    server, records, hooks = screening("enforce", 0.01)
    synth = await Synth.start(instances, tmp_path, monkeypatch, **SETTINGS, **hooks)
    synth.base._llm = Mock(invoke=Mock(side_effect=[RuntimeError("unavailable"), answer(True)]))
    chat, batch = await synth.chat(), said(PRACTICE, 1)
    await flush(synth, chat, batch)
    assert await synth.marks() == {} and await synth.facts() == []
    await flush(synth, chat, batch)
    assert await synth.marks() == {chat: ["id", "a1"]}
    assert [fact["content"] for fact in await synth.facts()] == [PRACTICE]
    assert server.count == 1
    assert [(r["success"], r["prescreen"]["verdict"], r["prescreen"]["cached"]) for r in records] == [(False, "skip", False), (True, "skip", True)]
    parsed = [eval_script.parse_record(i, r) for i, r in enumerate(records)]
    separate = compare_with_older_records(parsed)["populations"]["always_extract"]
    assert separate["records"] == separate["verdicts"]["skip"] == 2
    assert separate["cached"] == {"true": 1, "false": 1, "unknown": 0}
    assert separate["extraction_failures"] == 1
    assert eval_script.build_report(parsed, source="test")["gates"] == eval_script.build_report([], source="test")["gates"]


@pytest.mark.asyncio
async def test_shutdown_does_not_ask_the_judge(instances, tmp_path, monkeypatch):
    server, records, hooks = screening("enforce", 0.01)
    synth = await Synth.start(instances, tmp_path, monkeypatch, **SETTINGS, **hooks)
    synth.base._llm = Mock(invoke=Mock(return_value=answer(True)))
    await synth.run(await synth.chat(), said(PRACTICE, 1))
    assert server.count == 0 and len(records) == 1 and "prescreen" not in records[0]
    assert eval_script.classify_population(records[0]) == eval_script.UNJUDGED
    assert [fact["content"] for fact in await synth.facts()] == [PRACTICE]

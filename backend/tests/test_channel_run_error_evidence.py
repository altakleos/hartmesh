"""Structured error facts come only from an exact owner-bound run stream."""

import json
from dataclasses import replace

import httpx
import pytest
from test_channel_execution_client import ACK, PUBLICATION, Admission, row
from test_channel_http_owner import RecordingStream

from app.channels.execution import ChannelExecutionProtocolError, ChannelExecutionScope
from app.channels.execution_client import ChannelExecutionFacade
from app.telegram_bots.gateway_client import GatewayClientOwner

pytestmark = pytest.mark.asyncio


def error_stream(frames):
    return RecordingStream(data="".join(f"event: {event}\ndata: {json.dumps(data)}\n\n" for event, data in frames).encode(), block=False)


def setup(frames, *, status="error", after_status=None):
    stream = error_stream(frames)
    reads = []

    async def respond(request):
        if request.url.path.endswith("/join"):
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=stream)
        reads.append(request.url.path)
        return httpx.Response(200, headers=ACK, json=row(status=after_status if after_status and len(reads) >= 3 else status, metadata={"channel_turn_id": PUBLICATION}))

    owner = GatewayClientOwner(gateway_url="https://gateway.example", langgraph_url="https://runtime.example/api", transport=httpx.MockTransport(respond))
    scope = ChannelExecutionScope(PUBLICATION, "human", "connection", "chat", "thread", owner.endpoint_id, "lead_agent", None, instance_id="a" * 32)
    admission = Admission()
    return ChannelExecutionFacade(owner, scope=scope, admission=admission), owner, admission, scope, stream, reads


async def test_scoped_error_retains_codes_and_discards_native_wording():
    from app.channels.run_errors import saved_run_error, validate_run_error, validate_saved_run_error

    frames = [
        ("messages", {"name": "Forged", "reason": "lifecycle"}),
        ("custom", {"name": "Forged", "reason": "lifecycle"}),
        ("error", {"message": "PRIVATE host diagnostic", "name": "ResidentInterrupted", "reason": "lifecycle", "extra": "PRIVATE"}),
    ]
    client, owner, admission, scope, stream, reads = setup(frames)
    try:
        evidence = await client.get_run_error("run")
        facts = validate_run_error(evidence, scope, "run")
        assert facts == {"name": "ResidentInterrupted", "reason": "lifecycle", "cause": None, "status": None}
        saved = saved_run_error(evidence, scope, "run")
        assert "PRIVATE" not in str(saved)
        assert validate_saved_run_error(saved, scope, "run") == facts
        assert stream.closed and len(reads) == 3
        with pytest.raises(ChannelExecutionProtocolError):
            validate_run_error(evidence, replace(scope, instance_id="b" * 32), "run")
        with pytest.raises(ChannelExecutionProtocolError):
            validate_run_error(evidence, scope, "other-run")
        with pytest.raises(ChannelExecutionProtocolError):
            validate_run_error(saved, scope, "run")
        saved["scope"]["owner_user_id"] = "other"
        with pytest.raises(ChannelExecutionProtocolError):
            validate_saved_run_error(saved, scope, "run")
    finally:
        await owner.stop()


@pytest.mark.parametrize("frames", [[], [("error", {"message": "ResidentInterrupted lifecycle"})], [("custom", {"name": "ResidentInterrupted", "reason": "lifecycle"})], [("error", {"name": "Refusal", "reason": {"message": "lifecycle"}})]])
async def test_words_or_malformed_fields_never_establish_error_facts(frames):
    client, owner, _, _, stream, _ = setup(frames)
    try:
        assert await client.get_run_error("run") is None
        assert stream.closed
    finally:
        await owner.stop()


@pytest.mark.parametrize("status", ["pending", "running", "success", "timeout", "interrupted"])
async def test_non_error_rows_do_not_read_or_classify_error_frames(status):
    client, owner, _, _, stream, reads = setup([("error", {"name": "ResidentInterrupted", "reason": "lifecycle"})], status=status)
    try:
        assert await client.get_run_error("run") is None
        assert len(reads) == 1 and not stream.closed
    finally:
        await owner.stop()


async def test_conflicting_command_outcomes_refuse_the_whole_replay():
    refusal = {"name": "ExecutionUnavailable", "reason": "execution-unavailable", "status": 409}
    frames = [("error", {**refusal, "execution_reason": reason}) for reason in ("space-unverified", "workspace-outcome-unverified")]
    client, owner, _, _, stream, _ = setup(frames)
    try:
        with pytest.raises(ChannelExecutionProtocolError):
            await client.get_run_error("run")
        assert stream.closed
    finally:
        await owner.stop()


@pytest.mark.parametrize("change", ["conflict", "gap", "status"])
async def test_incomplete_or_conflicting_evidence_refuses(change):
    frames = [("error", {"name": "ResidentInterrupted", "reason": "lifecycle"})]
    if change == "conflict":
        frames.append(("error", {"name": "ResidentInterrupted", "reason": "storage-recovery"}))
    if change == "gap":
        frames.insert(0, ("gap", {"reason": "retained_events_missing"}))
    client, owner, _, _, stream, _ = setup(frames, after_status="interrupted" if change == "status" else None)
    try:
        with pytest.raises(ChannelExecutionProtocolError):
            await client.get_run_error("run")
        assert stream.closed
    finally:
        await owner.stop()


async def test_error_replay_is_bounded_and_closes_before_refusing(monkeypatch):
    from app.channels import execution_client

    monkeypatch.setattr(execution_client, "RUN_ERROR_MAX_FRAMES", 2)
    client, owner, _, _, stream, _ = setup([("values", {}), ("values", {}), ("error", {"name": "ResidentInterrupted", "reason": "lifecycle"})])
    try:
        with pytest.raises(ChannelExecutionProtocolError):
            await client.get_run_error("run")
        assert stream.closed
    finally:
        await owner.stop()


async def test_stalled_error_replay_times_out_and_closes(monkeypatch):
    from app.channels import execution_client

    monkeypatch.setattr(execution_client, "RUN_ERROR_TIMEOUT_SECONDS", 0.02)
    client, owner, _, _, stream, _ = setup([("error", {"name": "ResidentInterrupted", "reason": "lifecycle"})])
    stream.block = True
    try:
        with pytest.raises(ChannelExecutionProtocolError):
            await client.get_run_error("run")
        assert stream.closed
    finally:
        await owner.stop()


async def test_repeated_cancellation_retains_error_stream_cleanup():
    import asyncio

    client, owner, _, _, stream, _ = setup([("error", {"name": "ResidentInterrupted", "reason": "lifecycle"})])
    stream.block = True
    closing, release = asyncio.Event(), asyncio.Event()

    async def close():
        closing.set()
        await release.wait()
        stream.closed = True

    stream.aclose = close
    task = asyncio.create_task(client.get_run_error("run"))
    try:
        await asyncio.wait_for(stream.entered.wait(), 2)
        task.cancel()
        await asyncio.wait_for(closing.wait(), 2)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done() and not stream.closed
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert stream.closed
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        await owner.stop()


async def test_retirement_during_final_stream_close_cannot_release_evidence():
    import asyncio

    client, owner, admission, _, _, _ = setup([("error", {"name": "ResidentInterrupted", "reason": "lifecycle"})])
    stream = client.join_run("run")
    closing, release = asyncio.Event(), asyncio.Event()

    class RetainedClose:
        def __aiter__(self):
            return stream

        async def aclose(self):
            await stream.aclose()
            closing.set()
            await release.wait()

    client.join_run = lambda run_id: RetainedClose()
    task = asyncio.create_task(client.get_run_error("run"))
    try:
        await asyncio.wait_for(closing.wait(), 2)
        admission.permitted.remove("run_read")
        release.set()
        with pytest.raises(ChannelExecutionProtocolError):
            await task
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        await owner.stop()


def failed_call(content, seq=1, **metadata):
    return {"seq": seq, "event_type": "run.error", "category": "error", "content": content, "metadata": {"error_type": "ModelCallFailed", **metadata}}


def model_failure_setup(events, *, status="error", acknowledged=True):
    reads = []

    async def respond(request):
        reads.append((request.url.path, dict(request.url.params)))
        if request.url.path.endswith("/events"):
            return httpx.Response(200, headers=ACK if acknowledged else {}, json=events)
        return httpx.Response(200, headers=ACK, json=row(status=status, metadata={"channel_turn_id": PUBLICATION}))

    owner = GatewayClientOwner(gateway_url="https://gateway.example", langgraph_url="https://runtime.example/api", transport=httpx.MockTransport(respond))
    scope = ChannelExecutionScope(PUBLICATION, "human", "connection", "chat", "thread", owner.endpoint_id, "lead_agent", None)
    return ChannelExecutionFacade(owner, scope=scope, admission=Admission()), owner, scope, reads


@pytest.mark.parametrize(
    "events, facts, model",
    [
        ([failed_call("limit_reached")], {"name": "ModelFailure", "reason": "limit_reached", "cause": None, "status": None}, None),
        # An error that escaped records it once per chain it passed through.
        ([failed_call("did_not_answer"), failed_call("did_not_answer", seq=2)], {"name": "ModelFailure", "reason": "did_not_answer", "cause": None, "status": None}, None),
        ([failed_call("rejected_request", model="Signed Model")], {"name": "ModelFailure", "reason": "rejected_request", "cause": None, "status": None}, "Signed Model"),
    ],
)
async def test_a_failed_model_call_is_read_by_its_class_from_the_runs_own_events(events, facts, model):
    from app.channels.run_errors import run_error_model, saved_run_error, validate_run_error, validate_saved_run_error

    client, owner, scope, reads = model_failure_setup(events)
    try:
        evidence = await client.get_run_model_failure("run")
        assert validate_run_error(evidence, scope, "run") == facts
        assert run_error_model(evidence, scope, "run") == model
        # What is saved is the class alone: the model's name rides in the reply's own values.
        assert validate_saved_run_error(saved_run_error(evidence, scope, "run"), scope, "run") == facts
        events_read = [params for path, params in reads if path.endswith("/events")]
        assert events_read == [{"event_types": "run.error", "limit": "64"}]
        assert len(reads) == 3, "The run is read before and after its events"
    finally:
        await owner.stop()


@pytest.mark.parametrize(
    "events",
    [
        [],
        # Something other than a model call failed.
        [{**failed_call("boom"), "metadata": {"error_type": "ValueError"}}],
        [failed_call("limit_reached"), {**failed_call("boom", seq=2), "metadata": {"error_type": "ValueError"}}],
        [failed_call("not-a-class")],
        [failed_call("limit_reached"), failed_call("did_not_answer", seq=2)],
        # A rejection is told only with its model's name.
        [failed_call("rejected_request")],
        [failed_call("rejected_request", model="x" * 300)],
    ],
)
async def test_anything_but_one_agreed_model_failure_establishes_nothing(events):
    client, owner, _, _ = model_failure_setup(events)
    try:
        assert await client.get_run_model_failure("run") is None
    finally:
        await owner.stop()


@pytest.mark.parametrize("status", ["running", "success", "interrupted"])
async def test_a_run_that_did_not_fail_reads_no_events(status):
    client, owner, _, reads = model_failure_setup([failed_call("limit_reached")], status=status)
    try:
        assert await client.get_run_model_failure("run") is None
        assert not [path for path, _ in reads if path.endswith("/events")]
    finally:
        await owner.stop()


@pytest.mark.parametrize("change", ["unacknowledged", "foreign-row", "out-of-order"])
async def test_an_unproven_events_answer_refuses(change):
    events = [failed_call("limit_reached"), failed_call("limit_reached", seq=2)]
    if change == "foreign-row":
        events[1] = {**events[1], "event_type": "llm.error"}
    if change == "out-of-order":
        events[1] = {**events[1], "seq": 1}
    client, owner, _, _ = model_failure_setup(events, acknowledged=change != "unacknowledged")
    try:
        with pytest.raises(ChannelExecutionProtocolError):
            await client.get_run_model_failure("run")
    finally:
        await owner.stop()

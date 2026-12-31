"""Fixed host classifications never derive retry authority from displayed text."""

import ast
import importlib
import inspect
import textwrap
from dataclasses import replace
from types import MappingProxyType, SimpleNamespace

import pytest

from app.channels import manager
from app.channels.execution import ChannelExecutionBusyError, ChannelExecutionContext, ChannelExecutionProtocolError, ChannelExecutionScope
from app.channels.execution_client import ValidatedRun
from app.channels.outcomes import capture_creation_refusal
from app.gateway.channel_execution import ChannelExecutionReceipt
from app.telegram_bots.texts import catalog


def errors():
    return importlib.import_module("app.telegram_bots.errors")


def scoped_run(*, status="error", reason=None, custom=False):
    scope = ChannelExecutionScope(
        publication_id="a" * 32, owner_user_id="human", connection_id="connection", chat_id="7001", thread_id="original-thread", endpoint_id="endpoint", assistant_id="lead_agent", agent_name="custom-agent" if custom else None
    )
    receipt = ChannelExecutionReceipt(version=1, publication_id=scope.publication_id, owner_user_id=scope.owner_user_id, thread_id=scope.thread_id, assistant_id=scope.assistant_id, agent_name=scope.agent_name)
    row = {
        "run_id": "actual-run",
        "thread_id": scope.thread_id,
        "assistant_id": "lead_agent",
        "status": status,
        "stop_reason": reason,
        "metadata": {"channel_turn_id": scope.publication_id},
        "kwargs": {"channel_execution": receipt.model_dump()},
    }
    return scope, ValidatedRun(MappingProxyType(row), receipt)


@pytest.mark.parametrize("custom", [False, True])
@pytest.mark.parametrize(
    "reason,key,retry",
    [
        ("sandbox_capacity_exceeded", "busy.queued", True),
        ("files-full", "chat.files_full", False),
        ("orphan_recovered", "refused.interrupted", False),
        ("gateway_stopped", "chat.restarted", False),
        # Limits and refused keys: no model could answer, as the web says.
        ("model_refused", "error.model_unanswered", False),
        (None, "error.generic", False),
        ("unknown-host-code", "error.generic", False),
        ("busy", "error.generic", False),
    ],
)
def test_only_the_current_ordinary_run_reason_selects_a_fixed_failure(custom, reason, key, retry):
    scope, run = scoped_run(reason=reason, custom=custom)
    result = errors().classify_run(run, scope)
    assert (result.text_key, result.retry_later) == (key, retry)


def model_failure(scope, cls, model=None):
    from app.channels.run_errors import _issue_run_error

    return _issue_run_error(scope, "actual-run", {"name": "ModelFailure", "reason": cls, "cause": None, "status": None}, model=model)


@pytest.mark.parametrize("custom", [False, True])
@pytest.mark.parametrize(
    "cls, model, key, values",
    [
        ("did_not_answer", None, "error.model_unanswered", {}),
        ("no_longer_offered", None, "error.model_unanswered", {}),
        ("limit_reached", None, "error.model_unanswered", {}),
        ("rejected_request", "Signed Model", "error.model_rejected", {"model": "Signed Model"}),
        ("rejected_request", "Z" * 255, "error.model_rejected", {"model": "Z" * 255}),
    ],
)
def test_a_run_that_ended_on_a_failed_model_call_is_told_the_products_own_sentence(custom, cls, model, key, values):
    """The class the run recorded picks the sentence the web shows for it, naming the command for a new chat."""
    from app.telegram_bots.render import render_plain
    from deerflow.models.call_failures import sentence

    scope, run = scoped_run(custom=custom)
    told = replace(run, error_evidence=model_failure(scope, cls, model))

    result = errors().classify_run(told, scope)

    assert (result.text_key, result.retry_later) == (key, False)
    assert errors().failure_values(told, scope) == values
    assert render_plain(key, "en", **values) == sentence(cls, model).replace("start a new chat.", "send /new to start a new one.")
    assert errors().classify_saved_run(run, scope, saved(told, scope)).text_key == key


def saved(run, scope):
    from app.channels.run_errors import saved_run_error

    return saved_run_error(run.error_evidence, scope, "actual-run")


def test_an_error_no_model_call_caused_keeps_the_general_sentence():
    from app.channels.run_errors import _issue_run_error

    scope, run = scoped_run()
    other = replace(run, error_evidence=_issue_run_error(scope, "actual-run", {"name": "SomethingElse", "reason": "did_not_answer", "cause": None, "status": None}))

    assert errors().classify_run(other, scope).text_key == "error.generic"
    assert errors().classify_run(run, scope).text_key == "error.generic"
    assert errors().failure_values(other, scope) == {}


class Facade:
    def __init__(self, scope, *, model=None, host=None):
        self.scope, self.model, self.host, self.reads = scope, model, host, []

    async def get_run_error(self, run_id):
        self.reads.append(("host", run_id))
        return self.host

    async def get_run_model_failure(self, run_id):
        self.reads.append(("model", run_id))
        return self.model


@pytest.mark.asyncio
@pytest.mark.parametrize("custom", [False, True])
async def test_an_ordinary_chats_unexplained_error_reads_how_its_model_call_failed(custom):
    scope, run = scoped_run(custom=custom)
    facade = Facade(scope, model=model_failure(scope, "did_not_answer"))

    read = await errors().read_error_evidence(run, scope, facade)

    assert facade.reads == [("model", "actual-run")]
    assert errors().classify_run(read, scope).text_key == "error.model_unanswered"


@pytest.mark.asyncio
async def test_a_failed_read_of_how_the_run_failed_keeps_the_general_sentence(caplog):
    scope, run = scoped_run()

    class Unreadable(Facade):
        async def get_run_model_failure(self, run_id):
            self.reads.append(("model", run_id))
            raise ChannelExecutionProtocolError()

    facade = Unreadable(scope)

    read = await errors().read_error_evidence(run, scope, facade)

    assert facade.reads == [("model", "actual-run")]
    assert read is run and errors().classify_run(read, scope).text_key == "error.generic"
    assert "ChannelExecutionProtocolError" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("status, reason", [("success", None), ("error", "model_refused"), ("error", "files-full"), ("error", "recursion_capped"), ("interrupted", None)])
async def test_a_run_already_explained_reads_nothing_more(status, reason):
    scope, run = scoped_run(status=status, reason=reason)
    facade = Facade(scope, model=model_failure(scope, "did_not_answer"))

    assert await errors().read_error_evidence(run, scope, facade) is run
    assert facade.reads == []


@pytest.mark.asyncio
async def test_an_uncertain_command_cannot_be_replaced_by_a_model_failure():
    from app.channels.run_errors import _issue_run_error, host_error_facts

    scope, run = scoped_run()
    scope = replace(scope, instance_id="a" * 32)
    facts = host_error_facts({"name": "ExecutionUnavailable", "reason": "execution-unavailable", "execution_reason": "workspace-outcome-unverified", "status": 409})
    facade = Facade(scope, model=model_failure(scope, "did_not_answer"), host=_issue_run_error(scope, "actual-run", facts))
    read = await errors().read_error_evidence(run, scope, facade)
    assert errors().classify_run(read, scope).command_uncertain
    assert errors().classify_saved_run(run, scope, saved(read, scope)).command_uncertain
    assert await errors().read_error_evidence(read, scope, facade) is read
    assert facade.reads == [("host", "actual-run")]


@pytest.mark.asyncio
async def test_an_agents_chat_reads_its_host_facts_before_its_model_call():
    from app.channels.run_errors import _issue_run_error

    scope, run = scoped_run()
    scope = replace(scope, instance_id="a" * 32)
    interrupted = _issue_run_error(scope, "actual-run", {"name": "ResidentInterrupted", "reason": "lifecycle", "cause": None, "status": None})
    facade = Facade(scope, model=model_failure(scope, "did_not_answer"), host=interrupted)

    read = await errors().read_error_evidence(run, scope, facade)

    assert facade.reads == [("host", "actual-run")]
    assert errors().classify_run(read, scope).text_key == "refused.interrupted_manager"
    facade = Facade(scope, model=model_failure(scope, "rejected_request", "Signed Model"))
    read = await errors().read_error_evidence(run, scope, facade)
    assert facade.reads == [("host", "actual-run"), ("model", "actual-run")]
    assert errors().classify_run(read, scope).text_key == "error.model_rejected"


@pytest.mark.parametrize("status", ["success", "interrupted", "timeout"])
def test_capacity_reason_cannot_retry_a_success_or_an_external_interruption(status):
    scope, run = scoped_run(status=status, reason="sandbox_capacity_exceeded")
    result = errors().classify_run(run, scope)
    if status == "success":
        assert result is None
    else:
        assert (result.text_key, result.retry_later) == ("error.generic", False)


@pytest.mark.parametrize("wording", [manager.THREAD_BUSY_MESSAGE, "sandbox_capacity_exceeded", "SandboxCapacityExceededError", "busy", "files-full"])
@pytest.mark.parametrize("status", ["success", "error"])
def test_model_or_error_wording_never_confers_a_retry(wording, status):
    scope, run = scoped_run(status=status)
    run.row["kwargs"]["input"] = {"messages": [{"role": "assistant", "content": wording}]}
    row = dict(run.row, error=wording, last_ai_message=wording, text=wording, run_stop_reason="sandbox_capacity_exceeded")
    result = errors().classify_run(ValidatedRun(MappingProxyType(row), run.receipt), scope)
    assert result is None if status == "success" else (result.text_key, result.retry_later) == ("error.generic", False)


@pytest.mark.parametrize("change", ["plain-dict", "no-proof", "different-proof", "changed-stored-proof", "missing-marker", "wrong-thread", "pending", "running", "resident-target", "bad-reason", "missing-run-id"])
def test_a_noncanonical_or_uncorrelated_run_never_selects_a_failure(change):
    scope, run = scoped_run(reason="sandbox_capacity_exceeded")
    row, proof = dict(run.row), run.receipt
    if change == "plain-dict":
        run = row
    else:
        if change == "no-proof":
            proof = None
        elif change == "different-proof":
            proof = proof.model_copy(update={"publication_id": "b" * 32})
        elif change == "changed-stored-proof":
            row["kwargs"] = {"channel_execution": proof.model_dump() | {"publication_id": "b" * 32}}
        elif change == "missing-marker":
            row["metadata"] = {}
        elif change == "wrong-thread":
            row["thread_id"] = "another-thread"
        elif change in {"pending", "running"}:
            row["status"] = change
        elif change == "resident-target":
            scope = replace(scope, assistant_id="resident-instance")
        elif change == "bad-reason":
            row["stop_reason"] = ["sandbox_capacity_exceeded"]
        elif change == "missing-run-id":
            row.pop("run_id")
        run = ValidatedRun(MappingProxyType(row), proof)
    with pytest.raises(ChannelExecutionProtocolError):
        errors().classify_run(run, scope)


def test_no_model_reply_for_a_refused_host_start():
    from app.channels.execution import ChannelExecutionNoModelError
    from app.channels.execution_client import ChannelExecutionFacade

    scope, _run = scoped_run()
    context = ChannelExecutionContext(scope, SimpleNamespace(), SimpleNamespace(current=lambda operation: True))
    response = SimpleNamespace(status_code=409, body={"detail": {"code": "no_model", "message": "internal"}})
    with pytest.raises(ChannelExecutionNoModelError) as caught:
        ChannelExecutionFacade._creating_status(response)
    proof = capture_creation_refusal(context, caught.value)
    result = errors().classify_creation_refusal(proof, scope)
    assert (result.text_key, result.retry_later) == ("error.no_model", False)
    with pytest.raises(ChannelExecutionProtocolError):
        errors().classify_creation_refusal(proof, replace(scope, publication_id="b" * 32))


def test_only_the_original_opaque_creating_refusal_selects_thread_waiting():
    scope, _run = scoped_run()
    context = ChannelExecutionContext(scope, SimpleNamespace(), SimpleNamespace(current=lambda operation: True))
    proof = capture_creation_refusal(context, ChannelExecutionBusyError())
    result = errors().classify_creation_refusal(proof, scope)
    assert (result.text_key, result.retry_later) == ("busy.thread", True)
    for fake in [{"code": "thread_busy"}, manager.THREAD_BUSY_MESSAGE, ChannelExecutionBusyError()]:
        with pytest.raises(ChannelExecutionProtocolError):
            errors().classify_creation_refusal(fake, scope)
    with pytest.raises(ChannelExecutionProtocolError):
        errors().classify_creation_refusal(proof, replace(scope, publication_id="b" * 32))


def test_every_selected_fixed_key_exists_in_both_catalogs_and_is_not_a_startup_claim():
    module = errors()
    keys = set(module.RUN_STOP_REASONS.values()) | {"error.generic", "busy.thread"}
    for locale in ["en", "zh-CN"]:
        assert keys <= catalog(locale).keys()
    assert module.RUN_STOP_REASONS["orphan_recovered"] == "refused.interrupted"
    assert catalog("en")["refused.interrupted"] == "{name}'s reply stopped. Your message is kept. Ask {name} to continue."
    assert "{name}" in catalog("zh-CN")["refused.interrupted"]
    with pytest.raises(TypeError):
        module.RUN_STOP_REASONS["model-provided-retry"] = "busy.queued"


def test_upstream_literals_unchanged():
    expected = {
        "THREAD_BUSY_MESSAGE": "This conversation is already processing another request. Please wait for it to finish and try again.",
        "BOUND_IDENTITY_UNAVAILABLE_MESSAGE": "Channel connection verification is temporarily unavailable. Please try again later or contact your administrator.",
    }
    assert {name: getattr(manager, name) for name in expected} == expected
    inline = {
        # Upstream split _handle_message into a wrapper and _dispatch_message, which holds the body.
        "_dispatch_message": ["An internal error occurred. Please try again.", "Channel execution protocol refused"],
        "_load_thread_agent": ["This conversation has an invalid stored agent selection. Use /agent use <name> to start a valid conversation."],
        "_handle_chat_on_thread": ["(No response from agent)"],
        "_handle_streaming_chat": ["An error occurred while processing your request. Please try again.", "(No response from agent)"],
    }
    for name, sentences in inline.items():
        tree = ast.parse(textwrap.dedent(inspect.getsource(getattr(manager.ChannelManager, name))))
        strings = [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and type(node.value) is str]
        assert all(strings.count(sentence) == 1 for sentence in sentences), name
    assert manager._format_artifact_text(["/mnt/user-data/outputs/one.txt"]) == "Created File: 📎 one.txt"
    assert manager._format_artifact_text(["/mnt/user-data/outputs/one.txt", "/mnt/user-data/outputs/two.txt"]) == "Created Files: 📎 one.txt、two.txt"

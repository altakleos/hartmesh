"""Reading a failed model call, and the words a person is given for it.

``deerflow.models.call_failures`` matches a failed call against its model
provider's entry (``model_provider_catalog.classify``) and gives the five
classes and three sentences people see. Neither it nor the handler that uses it
names a model provider: that is data in the pack.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import openai
import pytest
from langchain_openai import ChatOpenAI

import deerflow.config as config_package
from deerflow.agents.middlewares import model_switch_middleware
from deerflow.config import company_keys
from deerflow.config.model_provider_catalog import Provider, load_providers
from deerflow.models import call_failures
from deerflow.models.call_failures import CLASSES, SHOWN, TOO_LONG, UNANSWERED, ModelCallFailed, read_failure, scrub, secrets_of, sentence

MARKER = "marked-provider-words-9921"
KEY = "sent-key-stand-in-77aa"


def provider(signs: dict) -> Provider:
    bundled = json.loads((Path(config_package.__file__).parent / "model_providers" / "openai.json").read_text(encoding="utf-8"))
    return Provider.model_validate({**bundled, "id": "signed", "signs": signs, "same_as": {}})


def status_error(status: int, body: dict | None, *, headers: dict | None = None, cls=openai.APIStatusError):
    request = httpx.Request("POST", "http://127.0.0.1:1/v1/chat/completions")
    response = httpx.Response(status, json=body, headers=headers or {}, request=request) if body is not None else httpx.Response(status, headers=headers or {}, request=request)
    return cls(MARKER, response=response, body=(body or {}).get("error", body))


def test_the_classes_and_sentences_are_the_products_own_words():
    assert CLASSES == ("did_not_answer", "limit_reached", "key_refused", "no_longer_offered", "rejected_request")
    assert SHOWN == {
        "did_not_answer": "did not answer",
        "limit_reached": "limit reached",
        "key_refused": "key refused",
        "no_longer_offered": "no longer offered",
        "rejected_request": "rejected the request",
    }
    assert UNANSWERED == "No AI model can answer right now. Your message is kept here. Ask an administrator."
    # Unused for now: it waits until DeerFlow reports an over-long conversation as its own reason.
    assert TOO_LONG.format(model="Large") == "This conversation is too long for Large to go on. Start a new chat."
    assert sentence("rejected_request", "Large") == "Large did not accept this message. Change it, choose another model, or start a new chat."
    for cls in ("did_not_answer", "limit_reached", "key_refused", "no_longer_offered"):
        assert sentence(cls, "Large") == UNANSWERED


def test_neither_file_names_a_model_provider():
    bundled = load_providers(None).providers
    assert len(bundled) > 10
    for module in (call_failures, model_switch_middleware):
        text = Path(module.__file__).read_text(encoding="utf-8").casefold()
        named = sorted(provider_id for provider_id, entry in bundled.items() if provider_id.casefold() in text or entry.name.casefold() in text)
        assert named == [], f"{Path(module.__file__).name} names {named}"


def test_a_sign_decides_from_the_whole_body():
    signed = provider({"limit_reached": [{"status": 429, "is": ["spend_limit_reached"], "where": "error.code"}], "key_refused": [{"status": 403, "is": ["NO_BALANCE"], "where": "error.reason", "of": "model"}]})

    failure = read_failure(status_error(429, {"error": {"code": "spend_limit_reached", "message": f"{MARKER} {KEY}"}}), signed, secrets=(KEY,))
    assert (failure.status, failure.code, failure.sign, failure.of, failure.silent) == (429, "spend_limit_reached", "limit_reached", "key", False)
    # The provider's words are kept for the one log line, scrubbed of the call's key.
    assert MARKER in failure.message and KEY not in failure.message
    assert MARKER not in repr(failure)

    failure = read_failure(status_error(403, {"error": {"reason": "NO_BALANCE"}}), signed)
    assert (failure.sign, failure.of) == ("key_refused", "model")

    # The same status without the sign's value is no sign.
    assert read_failure(status_error(429, {"error": {"code": "rate_limit_exceeded"}}), signed).sign is None


def test_a_sign_reads_the_body_behind_a_wrapping_error():
    signed = provider({"limit_reached": [{"status": 429, "is": ["spend_limit_reached"], "where": "error.code"}]})
    try:
        try:
            raise status_error(429, {"error": {"code": "spend_limit_reached"}})
        except openai.APIStatusError as inner:
            raise ValueError("wrapped") from inner
    except ValueError as outer:
        assert read_failure(outer, signed).sign == "limit_reached"


def test_without_a_sign_the_general_rules_hold():
    assert read_failure(status_error(401, {"error": {"message": MARKER}}), None).sign == "key_refused"
    gone = read_failure(status_error(404, {"error": {"message": MARKER}}), None)
    assert (gone.sign, gone.of) == ("no_longer_offered", "model")
    for status in (400, 402, 403, 413, 422, 429, 451, 500):
        assert read_failure(status_error(status, {"error": {"message": MARKER}}), None).sign is None
    assert read_failure(status_error(503, None), None).status == 503


@pytest.mark.parametrize(
    ("error", "silent"),
    [
        (httpx.ReadTimeout("read"), True),
        (openai.APITimeoutError(request=httpx.Request("POST", "http://127.0.0.1:1")), True),
        (TimeoutError(), True),
        (httpx.ConnectError("refused"), False),
        (openai.APIConnectionError(request=httpx.Request("POST", "http://127.0.0.1:1")), False),
    ],
)
def test_silence_is_a_call_that_timed_out(error, silent):
    failure = read_failure(error, None)
    assert (failure.silent, failure.status, failure.sign) == (silent, None, None)


@pytest.mark.parametrize(
    ("status", "body", "deerflow", "cls"),
    [
        (429, {"error": {"code": "insufficient_quota"}}, (False, "quota"), "limit_reached"),
        (402, {"error": {}}, (False, "generic"), "key_refused"),
        (403, {"error": {}}, (False, "auth"), "key_refused"),
        (451, {"error": {}}, (False, "generic"), "key_refused"),
        (400, {"error": {}}, (False, "generic"), "rejected_request"),
        (413, {"error": {}}, (False, "generic"), "rejected_request"),
        (422, {"error": {}}, (False, "generic"), "rejected_request"),
        (401, {"error": {}}, (False, "auth"), "key_refused"),
        (404, {"error": {}}, (False, "generic"), "no_longer_offered"),
        (429, {"error": {}}, (True, "transient"), "did_not_answer"),
        (429, {"error": {"code": "limit_burst_rate"}}, (True, "burst_rate"), "did_not_answer"),
        (500, {"error": {}}, (True, "transient"), "did_not_answer"),
    ],
)
def test_each_failure_has_one_public_class(status, body, deerflow, cls):
    error = status_error(status, body)
    assert call_failures.deerflow_reading(error) == deerflow
    assert call_failures.public_class(read_failure(error, None), deerflow) == cls


def test_a_failure_with_no_status_reads_as_unanswered():
    for error in (ValueError("no generations found in stream."), RuntimeError("anything"), httpx.ReadTimeout("read")):
        assert call_failures.public_class(read_failure(error, None), call_failures.deerflow_reading(error)) == "did_not_answer"


def _raised_while(outer: BaseException, inner: BaseException, *, cause: bool) -> BaseException:
    """*outer*, raised while *inner* was handled: from it when *cause*, else with it as context only."""
    try:
        try:
            raise inner
        except BaseException as handled:
            if cause:
                raise outer from handled
            raise outer
    except BaseException as raised:
        return raised


def test_a_status_outside_4xx_with_deerflows_generic_reason_is_not_a_refused_key():
    # A stream that reports an error after its 200, as some clients raise it.
    stream = status_error(200, {"type": "error", "error": {"type": "overloaded_error", "message": MARKER}})
    assert call_failures.deerflow_reading(stream) == (False, "generic")
    assert call_failures.public_class(read_failure(stream, None), (False, "generic")) == "did_not_answer"
    # A server error behind a wrapper DeerFlow reads as generic.
    wrapped = _raised_while(RuntimeError("wrapper"), status_error(503, None, cls=openai.InternalServerError), cause=True)
    assert call_failures.deerflow_reading(wrapped) == (False, "generic")
    assert read_failure(wrapped, None).status == 503
    assert call_failures.public_class(read_failure(wrapped, None), (False, "generic")) == "did_not_answer"
    # A 4xx with that reason stays a refused key.
    assert call_failures.public_class(read_failure(status_error(451, {"error": {}}), None), (False, "generic")) == "key_refused"


def test_signs_are_read_from_the_error_and_its_direct_cause_only():
    refused = status_error(401, {"error": {"message": MARKER}})
    # Raised from the refusal: its direct cause is the provider's answer.
    assert read_failure(_raised_while(ValueError("wrapped"), refused, cause=True), None).sign == "key_refused"
    # Raised while handling it: DeerFlow reads the outer timeout, and so does the product.
    during = read_failure(_raised_while(TimeoutError("read timed out"), refused, cause=False), None)
    assert (during.status, during.sign, during.silent) == (None, None, True)
    # Two causes down is not read either.
    deeper = _raised_while(RuntimeError("outer"), _raised_while(ValueError("middle"), refused, cause=True), cause=True)
    assert read_failure(deeper, None).status is None


def test_scrub_removes_the_calls_key_exactly():
    assert scrub(f"{MARKER}: the key {KEY} is unknown ({KEY})", KEY) == f"{MARKER}: the key [key removed] is unknown ([key removed])"
    assert scrub("no key here", KEY, "", None) == "no key here"


def test_scrub_removes_a_masked_form_of_a_key():
    masked = "sk-proj-abcd" + "*" * 32 + "WXYZ"
    text = f"Incorrect API key provided: {masked}. You can find your API key in your account."
    assert scrub(text, KEY) == "Incorrect API key provided: [key removed]. You can find your API key in your account."
    assert scrub("2 * 3 and **bold**", KEY) == "2 * 3 and **bold**"


def test_the_key_a_built_model_sends_is_read_from_the_model_itself():
    model = ChatOpenAI(model="m", api_key=KEY, base_url="http://127.0.0.1:1/v1")
    assert KEY in secrets_of(model)
    assert secrets_of(object()) == ()


def test_a_key_kept_in_a_private_attribute_is_read_too():
    from pydantic import BaseModel, PrivateAttr

    class Client(BaseModel):
        _access_token: str = PrivateAttr(default="")
        stop_token: str = "</s>"

    client = Client()
    client._access_token = KEY
    # A short text under such a name is no key: removing it would cut it out of every log line.
    assert secrets_of(client) == (KEY,)


@pytest.mark.parametrize("placeholder", ["no-key", "x", "EMPTY", "ollama", "none"])
def test_a_short_placeholder_key_is_not_removed_from_logs(placeholder):
    """A local model's stand-in key (``api_key: EMPTY``, say) is a word, and removing it would cut words out of every line."""
    from pydantic import SecretStr

    assert secrets_of(SimpleNamespace(api_key=SecretStr(placeholder))) == ()
    assert secrets_of(SimpleNamespace(api_key=SecretStr(KEY))) == (KEY,)


def test_a_call_failed_outside_the_handler_logs_its_status_and_code_with_its_arguments(caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    log = logging.getLogger("test.failed_calls")
    refused = status_error(403, {"error": {"code": "forbidden", "message": f"{MARKER} {KEY}"}})

    call_failures.log_failed_call(log, logging.WARNING, "Job %s failed", refused, "job-1")
    call_failures.log_failed_call(log, logging.WARNING, "Job %s failed", TypeError("bad block"), "job-2")
    call_failures.log_failed_call(log, logging.WARNING, "Job %s failed", TypeError("bad block"), "job-3", traceback=False)

    first, second, third = [record for record in caplog.records if record.name == "test.failed_calls"]
    assert (first.getMessage(), first.exc_info) == ("Job job-1 failed (HTTP 403, code forbidden)", None)
    # An error of the code around the call holds no provider text: its type, and its traceback unless asked not to,
    # as text in the line, so a masked key inside it can be removed.
    assert second.getMessage() == "Job job-2 failed (TypeError)\nTypeError: bad block" and second.exc_info is None
    assert (third.getMessage(), third.exc_info) == ("Job job-3 failed (TypeError)", None)


def test_a_database_error_logged_outside_the_handler_keeps_its_type_and_traceback(caplog):
    """A text ``code`` on an error no provider sent (every SQLAlchemy error has one) is not a provider's answer."""
    import logging

    from sqlalchemy.exc import OperationalError

    caplog.set_level(logging.DEBUG)
    log = logging.getLogger("test.failed_calls")
    try:
        raise OperationalError("UPDATE usage SET n = n + 1", {}, Exception("database is locked"))
    except OperationalError as raised:
        locked = raised

    call_failures.log_failed_call(log, logging.WARNING, "Summary generation failed for document %s", locked, "doc-1")

    (record,) = [record for record in caplog.records if record.name == "test.failed_calls"]
    assert record.getMessage().startswith("Summary generation failed for document doc-1 (OperationalError)\nTraceback")
    assert "database is locked" in record.getMessage()


POOL_FULL = "QueuePool limit of size 5 overflow 10 reached, connection timed out"


def _pool_timeout() -> BaseException:
    """A database pool's ``TimeoutError``, raised: silence by its name, though no provider fell silent."""
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    def take_a_connection():
        # The text is named, so the frame's source line does not print it.
        raise PoolTimeout(POOL_FULL)

    try:
        take_a_connection()
    except PoolTimeout as raised:
        return raised


@pytest.mark.parametrize("traceback", [True, False], ids=["with-traceback", "without"])
def test_a_pool_timeout_outside_the_handler_keeps_its_type_and_frames(caplog, traceback):
    import logging

    caplog.set_level(logging.DEBUG)
    log = logging.getLogger("test.failed_calls")

    call_failures.log_failed_call(log, logging.WARNING, "Summary generation failed for document %s", _pool_timeout(), "doc-1", traceback=traceback)

    (record,) = [record for record in caplog.records if record.name == "test.failed_calls"]
    told = record.getMessage()
    assert told.splitlines()[0] == "Summary generation failed for document doc-1 (no answer, no code, TimeoutError)"
    assert ("take_a_connection" in told) is traceback and record.exc_info is None
    # Frames alone: silence is read from the type, so its text is withheld as a provider's would be.
    assert "QueuePool" not in told


def _over(refused: BaseException, shape: str) -> BaseException:
    """A RuntimeError whose traceback prints *refused*: raised while handling it, two causes above it, or above a group of it."""
    if shape == "raised-while-handling":
        return _raised_while(RuntimeError("cleanup failed"), refused, cause=False)
    if shape == "two-causes-down":
        return _raised_while(RuntimeError("job failed"), _raised_while(ValueError("bad reply"), refused, cause=True), cause=True)
    return _raised_while(RuntimeError("job failed"), ExceptionGroup("tasks", [refused]), cause=True)


@pytest.mark.parametrize("shape", ["raised-while-handling", "two-causes-down", "in-a-group"])
def test_an_error_whose_traceback_would_print_a_providers_words_is_logged_without_it(caplog, shape):
    import logging
    import traceback

    caplog.set_level(logging.DEBUG)
    log = logging.getLogger("test.failed_calls")
    refused = status_error(403, {"error": {"code": "forbidden", "message": f"{MARKER} {KEY}"}})

    call_failures.log_failed_call(log, logging.WARNING, "Job %s failed", _over(refused, shape), "job-1")

    (record,) = [record for record in caplog.records if record.name == "test.failed_calls"]
    told = record.getMessage() + ("".join(traceback.format_exception(*record.exc_info)) if record.exc_info else "")
    assert MARKER not in told and KEY not in told
    # Its type, and the status and code of the model provider's error inside it.
    assert record.getMessage().startswith("Job job-1 failed (RuntimeError, over a model provider's error: HTTP 403, code forbidden)")
    # Then the frames where it was raised, without any error's text, so the bug can still be found.
    assert "_raised_while" in record.getMessage()


def test_the_catalogue_is_the_held_one_else_the_releases_own():
    assert set(call_failures.catalogue()) == set(load_providers(None).providers)
    signed = provider({})
    company_keys.hold((), {"signed": signed}, version=1)
    assert dict(call_failures.catalogue()) == {"signed": signed}


def test_a_stand_in_configuration_falls_back_to_the_entry_name_and_the_general_rules():
    from types import SimpleNamespace

    # The model provider, the name people read, and the row.
    assert call_failures.row_facts(SimpleNamespace(), "large") == (None, "large", "large")

    class Broken:
        def get_model_config(self, name):
            raise ValueError("unreadable configuration")

    # A configuration that cannot be read is not mistaken for one without signs.
    with pytest.raises(ValueError):
        call_failures.row_facts(Broken(), "large")


def test_a_failed_call_carries_no_provider_words():
    failure = read_failure(status_error(429, {"error": {"message": f"{MARKER} {KEY}"}}), None)
    raised = ModelCallFailed(entry="large", asked=True, model="Large", failure=failure, deerflow=(True, "transient"), attempts=3, headers=httpx.Headers({"retry-after": "1"}), status_code=429)
    assert (raised.cls, raised.sentence, raised.stand_in_left) == ("did_not_answer", UNANSWERED, False)
    assert MARKER not in str(raised) and KEY not in str(raised) and "429" in str(raised)
    assert raised.__cause__ is None and raised.__context__ is None
    assert raised.failure.message == ""
    assert all(MARKER not in repr(value) and KEY not in repr(value) for value in vars(raised).values())
    assert raised.status_code == 429 and raised.failure.status == 429
    assert raised.response.headers.get("retry-after") == "1"

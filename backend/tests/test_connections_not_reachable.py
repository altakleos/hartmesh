"""What the model is told of a connection that a new run cannot reach, and whose tools are not remembered.

Such a connection is kept and needs nobody. Without a word of it the model
would not know that it is there, or would quietly use another account.
"""

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from support.provider_app_company import BOTH_DATABASES, as_person
from support.provider_app_company import company as company
from support.provider_app_company import database as database
from support.service_endpoint_stub import Reply
from test_lead_agent_model_resolution import model_control_assembly as model_control_assembly
from test_provider_app_ended import _chat, _inventory
from test_provider_app_ended import synth as synth

from deerflow.agent_instances import connection_tools
from deerflow.agents.lead_agent import agent as lead_agent
from deerflow.agents.lead_agent.agent import _reconnect_prompt
from deerflow.capabilities.runtime import installation_id
from deerflow.config.agents_config import AgentConfig
from deerflow.mcp import service_connections
from deerflow.tools import tools as tools_module

pytestmark = pytest.mark.asyncio
HEAD = "<connections_not_reachable>"
MINE, COMPANYS = "- Fern Mail (the person's own)", "- Fern Mail (the company's)"


def _forget():
    """A new process, or a while later: the tools are not remembered."""
    service_connections._cache.clear()


def _silence(here, *people):
    """The sign-in service does not answer, and the access of these connections has run out."""
    here.signer.lost = {"refresh_token"}
    for person in people:
        here.end_access(person)


async def _start(person):
    return await asyncio.to_thread(_chat, person)


def _says_what_to_do(text):
    assert "cannot be reached right now" in text and "works again by itself" in text
    assert "Do not tell" in text and "to reconnect" in text and "company's account" in text and "without saying so" in text
    # Nothing of the other side, and nothing that a connection holds.
    assert not any(word in text.lower() for word in ("http", "example.test", "token", "secret", "sign-in service", "error", "timeout"))


@BOTH_DATABASES
async def test_a_chat_is_told_which_connection_cannot_be_renewed_and_has_it_again_by_itself(company, database):
    here = company()
    await here.connect("ana")
    await here.connect("dora", scope="company")
    _silence(here, "ana", None)
    _forget()
    before = [(row.state, row.version) for row in (here.row("ana"), here.row())]
    tools, prompt = await _start("ana")
    assert tools == set() and prompt.count(HEAD) == 1 and f"{COMPANYS}\n{MINE}" in prompt
    _says_what_to_do(prompt)
    assert "needs reconnecting" not in prompt and "connections_not_available" not in prompt
    # Another person reads of the company's only.
    _, prompt = await _start("ben")
    assert COMPANYS in prompt and MINE not in prompt
    assert [(row.state, row.version) for row in (here.row("ana"), here.row())] == before
    assert here.view("ana")["personal"]["state"] == "connected" and here.service.feature("dora", True)["attention"] == 0

    here.signer.lost = set()
    tools, prompt = await _start("ana")
    assert {name.partition("_")[0] for name in tools} == {"fern-mail", "my"} and prompt == ""


async def test_a_chat_says_that_the_persons_own_is_missing_beside_the_companys_that_works(company):
    here = company()
    await here.connect("ana")
    await here.connect("dora", scope="company")
    _silence(here, "ana")
    _forget()
    tools, prompt = await _start("ana")
    assert tools and all(name.startswith("fern-mail_") for name in tools)
    assert MINE in prompt and COMPANYS not in prompt
    _says_what_to_do(prompt)


async def test_a_chat_with_remembered_tools_starts_as_before(company):
    here = company()
    await here.connect("ana")
    first = await _start("ana")
    _silence(here, "ana")
    assert await _start("ana") == first and first[0] and first[1] == ""
    # The action itself says that it was not done.
    tool = await here.tool("ana")
    assert (await here.use(tool, "ana")).reason == "sign-in-unreachable"


@pytest.mark.parametrize(
    ("fault", "told"),
    [
        (httpx.ConnectError("secret-token refused at https://mcp.example.test"), True),
        (httpx.ReadTimeout("secret-token at https://mcp.example.test"), True),
        (httpx.HTTPStatusError("secret-token", request=httpx.Request("POST", "https://mcp.example.test"), response=httpx.Response(503)), True),
        ("slow", True),
        # These do not pass by themselves.
        (ValueError("secret-token"), False),
        (httpx.HTTPStatusError("secret-token", request=httpx.Request("POST", "https://mcp.example.test"), response=httpx.Response(403)), False),
    ],
    ids=["no answer", "too late", "503", "out of time", "no tools", "403"],
)
@pytest.mark.parametrize("own", [False, True], ids=["provider's app", "own app"])
async def test_a_service_that_is_down_is_told_the_same_way_with_either_app(company, synth, monkeypatch, own, fault, told):
    here = company(own=own, **({"shared": None} if own else {}))
    await here.connect("ana")
    await here.connect("dora", scope="company")
    here_synth = synth(here)
    _forget()

    async def listed(*_):
        if fault == "slow":
            await asyncio.sleep(30)
        raise fault

    monkeypatch.setattr(service_connections, "_list_tools", listed)
    if fault == "slow":
        monkeypatch.setattr(service_connections, "DISCOVERY_SECONDS", 1)
    tools, prompt = await _start("ana")
    assert tools == set()
    if told:
        assert f"{COMPANYS}\n{MINE}" in prompt
        _says_what_to_do(prompt)
    else:
        assert prompt == ""
    tools, names = await here_synth.issue()
    assert tools == [] and [ready for _, ready in names] == [False, False]
    assert ["note" in item for item in _inventory(names).values()] == [told, told]


def _answers(here, monkeypatch, status):
    """What the service's own address says from now on; None: it takes the request and closes."""

    def answer(*_):
        if status is None:
            raise ConnectionAbortedError
        return Reply(status, None, {"Content-Type": "text/html"})

    monkeypatch.setattr(here.vendor, "_mcp", answer)


async def _told(here_synth):
    """Whether a chat of Ana's and a synth of hers are told of both connections, or neither is."""
    _forget()
    tools, prompt = await _start("ana")
    assert tools == set()
    if prompt:
        assert f"{COMPANYS}\n{MINE}" in prompt
        _says_what_to_do(prompt)
    tools, names = await here_synth.issue()
    assert tools == [] and ["note" in item for item in _inventory(names).values()] == [bool(prompt)] * 2
    return bool(prompt)


@pytest.mark.parametrize(("status", "told"), [(None, True), (408, True), (429, True), (502, True), (403, False), (404, False)], ids=lambda value: "lost" if value is None else str(value))
@pytest.mark.parametrize("own", [False, True], ids=["provider's app", "own app"])
async def test_what_can_pass_by_itself_is_told(company, synth, monkeypatch, own, status, told):
    here = company(own=own, **({"shared": None} if own else {}))
    await here.connect("ana")
    await here.connect("dora", scope="company")
    here_synth = synth(here)
    _answers(here, monkeypatch, status)
    assert await _told(here_synth) is told


@pytest.mark.parametrize("own", [False, True], ids=["provider's app", "own app"])
async def test_a_page_instead_of_an_answer_passes_where_the_service_answered_before(company, synth, monkeypatch, own):
    here = company(own=own, **({"shared": None} if own else {}))
    for person, scope in (("ana", "personal"), ("dora", "company"), ("ben", "personal")):
        await here.connect(person, scope=scope)
    here_synth = synth(here)
    with monkeypatch.context() as page:
        _answers(here, page, 200)
        assert await _told(here_synth) is False, "It may never have been a service of this kind."
    # Whoever used it: it is the same service.
    assert await here.call("ben") is None
    _answers(here, monkeypatch, 200)
    assert await _told(here_synth) is True


async def test_a_page_passes_where_this_process_listed_the_tools_before(company, monkeypatch):
    here = company()
    await here.connect("ana")
    assert (await _start("ana"))[0]
    with service_connections._cache_lock:
        for key, (_, result) in list(service_connections._cache.items()):
            service_connections._cache[key] = (0, result)
    _answers(here, monkeypatch, 200)
    assert MINE in (await _start("ana"))[1]


@pytest.mark.parametrize("word", ["ended", "removed"])
async def test_a_connection_is_named_once_with_what_changed_since_it_was_tried(company, word):
    here = company()
    await here.connect("ana")
    _silence(here, "ana")
    _forget()

    def chat():
        with as_person("ana"):
            _chat_tools("ana")
            if word == "ended":
                here.says("ended")
            else:
                here.change("ana", state="needs-reconnect", state_reason="renewal-refused")
            return _reconnect_prompt("ana"), _reconnect_prompt("ana")

    first, again = await asyncio.to_thread(chat)
    assert first.count("- Fern Mail") == 1 and HEAD not in first and first == again


def _chat_tools(person):
    from deerflow.mcp.service_tools import get_service_connection_tools

    return get_service_connection_tools(person, set())


async def test_what_was_not_reached_is_told_to_that_run_only(company):
    here = company()
    await here.connect("ana")
    _silence(here, "ana")
    _forget()

    def runs():
        with as_person("ana"):
            _chat_tools("ana")
            told = _reconnect_prompt("ana")
            # The next one in the same place found no connections to try.
            _chat_tools("ben")
            return told, _reconnect_prompt("ben"), _reconnect_prompt("ana")

    told, *others = await asyncio.to_thread(runs)
    assert MINE in told and others == ["", ""]


@pytest.mark.parametrize("agent", [None, "researcher"], ids=["chat", "custom agent"])
async def test_the_run_that_is_built_carries_it(company, model_control_assembly, monkeypatch, agent):
    here = company()
    await here.connect("ana")
    _silence(here, "ana")
    _forget()
    config, *_ = model_control_assembly
    if agent:
        monkeypatch.setattr(lead_agent, "load_agent_config", lambda *args, **kwargs: AgentConfig(name=agent))

    def tools(**_):
        found, _config = _chat_tools("ana")
        return found

    monkeypatch.setattr("deerflow.tools.get_available_tools", tools)

    def build():
        with as_person("ana"):
            return lead_agent._make_lead_agent({"context": {"user_id": "ana", **({"agent_name": agent} if agent else {})}}, app_config=config)

    built = await asyncio.to_thread(build)
    assert MINE in built["system_prompt"] and not [tool for tool in built["tools"] if "fern" in tool.name]


@pytest.mark.parametrize(("plugins", "told"), [(None, True), ([], False), (["its own"], True), (["another"], False)], ids=["a chat", "no plugins", "this one", "another"])
async def test_the_tools_of_a_chat_are_read_where_its_words_are_written(company, monkeypatch, tmp_path, plugins, told):
    """The ordinary list of tools leaves the same word behind, and none of a connection that the agent is not given."""
    file = tmp_path / "extensions.json"
    file.write_text('{"mcpServers":{}}', encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    here = company()
    await here.connect("ana")
    _silence(here, "ana")
    _forget()
    config = SimpleNamespace(tools=[], models=[], get_model_config=lambda _: None, skill_evolution=SimpleNamespace(enabled=False), acp_agents={})

    [(name, definition)] = service_connections.stored_definitions(owner_user_id="ana").items()
    selected = plugins and [installation_id(name, definition.model_dump()) if plugin == "its own" else plugin for plugin in plugins]

    def chat():
        with as_person("ana"):
            tools_module.get_available_tools(app_config=config, mcp_plugins=selected)
            return _reconnect_prompt("ana")

    assert (MINE in await asyncio.to_thread(chat)) is told


@pytest.mark.parametrize("database", ["sqlite"], indirect=True)
async def test_a_synth_is_told_whose_connection_cannot_be_reached_and_has_it_again_by_itself(company, database, synth):
    here = company()
    await here.connect("ana")
    await here.connect("dora", scope="company")
    here_synth = synth(here)
    _silence(here, "ana", None)
    _forget()
    tools, names = await here_synth.issue()
    assert tools == [] and names == [("fern-mail", False), ("my_fern-mail", False)] and names.personal_names == ["my_fern-mail"]
    told = {name: item["note"] for name, item in _inventory(names).items()}
    assert "the company's Fern Mail" in told["fern-mail"] and "their own Fern Mail" in told["my_fern-mail"]
    for note in told.values():
        assert "cannot be reached right now" in note and "works again by itself" in note and "Do not tell" in note
        assert not any(word in note.lower() for word in ("http", "example.test", "token", "secret", "sign-in service", "action"))
    assert "without saying so" in told["my_fern-mail"]
    assert "its note" in connection_tools.personal_connection_guidance(names, "Test", tools)

    here.signer.lost = set()
    tools, names = await here_synth.issue()
    assert tools and names == [("fern-mail", True), ("my_fern-mail", True)] and names.notes == {}
    # What is remembered is used as before, and only the action is refused.
    _silence(here, "ana", None)
    again, names = await here_synth.issue()
    assert [tool.name for tool in again] == [tool.name for tool in tools] and names.notes == {}
    assert (await here_synth.call(again[0]))[0].reason == "sign-in-unreachable"


async def test_a_synth_that_works_alone_reads_it_of_the_companys(company, synth):
    here = company()
    await here.connect("ana")
    await here.connect("dora", scope="company")
    alone = synth(here, "assignment")
    _silence(here, None)
    _forget()
    tools, names = await alone.issue()
    assert tools == [] and list(_inventory(names)) == ["fern-mail"]
    assert "cannot be reached right now" in _inventory(names)["fern-mail"]["note"]

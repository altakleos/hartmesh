"""mem0 keeps each memory under one name: the adapter's ``bind`` and ``remove``, and its unbound calls.

The service is ``_mem0_standin``; no test asks the real one.
"""

from __future__ import annotations

import asyncio
import threading

import httpx
import pytest
from _mem0_standin import Mem0StandIn
from langchain_core.messages import AIMessage, HumanMessage

from deerflow.agents.memory import MemoryManagerError, MemoryNotRemoved, get_memory_manager, reset_memory_manager
from deerflow.agents.memory.backends.mem0.client import Mem0Client
from deerflow.agents.memory.backends.mem0.mem0_manager import Mem0Manager
from deerflow.agents.memory.manager import InstanceMemoryName, MemoryReadError, PersonMemoryName
from deerflow.config.memory_config import MemoryConfig, get_memory_config, set_memory_config

MAIN = PersonMemoryName("alice")
HELPER = PersonMemoryName("alice", "Helper")
BOB_HELPER = PersonMemoryName("bob", "helper")
BOT = InstanceMemoryName("0123456789abcdef0123456789abcdef", number=1)
BOT_TEXT = "0123456789abcdef0123456789abcdef.bot.1"


def said(*texts: str) -> list[HumanMessage]:
    return [HumanMessage(content=text) for text in texts]


@pytest.fixture
def mem0(monkeypatch: pytest.MonkeyPatch):
    service = Mem0StandIn().install(monkeypatch)
    yield service
    assert service.rejected == []
    # No call carries an agent_id, in a body, a filter or a deletion.
    assert not [call for call in service.calls if "agent_id" in str(call[2:])]


def built(**config) -> Mem0Manager:
    return Mem0Manager.from_config({"startup_policy": "tolerate", **config})


def bound(backend: Mem0Manager, *names, write=...) -> Mem0Manager:
    return backend.bind(write=names[0] if write is ... else write, read=names)


def facts(manager: Mem0Manager, **who) -> set[str]:
    return {fact["content"] for fact in manager.get_memory(**who)["facts"]}


def test_two_people_tell_one_bot_and_neither_person_has_it(mem0):
    backend = built()
    bot = bound(backend, BOT)
    bot.add("t1", said('Person {"name": "Ines"}: blue forms'), user_id="alice", agent_name="ferry")
    bot.add("t2", said('Person {"name": "Tom"}: net prices'), user_id="bob")

    assert mem0.texts(BOT_TEXT) == ['Person {"name": "Ines"}: blue forms', 'Person {"name": "Tom"}: net prices']
    assert facts(bot, user_id="bob") == set(mem0.texts(BOT_TEXT))
    assert not facts(bound(backend, MAIN)) and not facts(backend, user_id="bob")
    assert [body["run_id"] for _, body in mem0.requests("POST", "/v3/memories/add/")] == ["t1", "t2"]


def test_the_main_chat_reads_its_custom_agents_and_an_agent_its_own_alone(mem0):
    backend = built()
    bound(backend, HELPER).add("t1", [*said("tide table"), AIMessage(content="noted the tide")])
    main = bound(backend, MAIN, HELPER)
    main.add("t2", said("lighthouse"))

    assert mem0.texts("alice.agent.helper.0") == ["tide table", "noted the tide"]
    assert mem0.texts("alice") == ["lighthouse"]
    assert facts(main) == {"tide table", "noted the tide", "lighthouse"}
    assert facts(bound(backend, HELPER)) == {"tide table", "noted the tide"}
    assert not facts(bound(backend, BOB_HELPER))
    # From one conversation to the next, in a run's context and in a search.
    assert bound(backend, HELPER).get_context("alice").splitlines() == ["- noted the tide", "- tide table"]
    assert [fact["content"] for fact in asyncio.run(main.asearch("lighthouse"))] == ["lighthouse"]
    assert mem0.requests("POST", "/v3/memories/")[0][1] == {"filters": {"user_id": {"in": ["alice", "alice.agent.helper.0"]}}}


def test_what_mem0_stores_late_is_under_the_earlier_name_and_the_next_removal_takes_it(mem0):
    backend = built()
    mem0.hold = True
    bound(backend, HELPER).add("t1", said("old plan"))
    cleared = PersonMemoryName("alice", "helper", number=1)
    backend.remove([HELPER])
    mem0.store_late()

    assert mem0.texts("alice.agent.helper.0") == ["old plan"]
    for manager in (bound(backend, cleared), bound(backend, MAIN, cleared)):
        assert not facts(manager) and manager.get_context("alice") == "" and manager.search("plan") == []
    backend.remove([HELPER, cleared])
    assert mem0.records == []


def test_several_names_are_read_in_pages_newest_first_within_the_limits(mem0):
    backend = built(top_k=3)
    for index in range(150):
        mem0.seed(f"main {index}", user_id="alice")
        mem0.seed(f"helper {index}", user_id="alice.agent.helper.0")
    mem0.seed("somebody else", user_id="bob")
    main = bound(backend, MAIN, HELPER)

    assert len(main.get_memory()["facts"]) == 300
    assert [params for params, _ in mem0.requests("POST", "/v3/memories/")] == [{"page": "1", "page_size": "200"}, {"page": "2", "page_size": "200"}]
    assert main.get_context("alice") == "- helper 149\n- main 149\n- helper 148"
    assert len(main.search("helper", top_k=7)) == 7
    mem0.records[0]["categories"] = ["preference"]
    assert [fact["content"] for fact in main.search("main", category="preference")] == ["main 0"]
    assert main.export_memory() == main.get_memory()


def test_binding_asks_nothing_of_mem0_and_shares_the_client(mem0):
    backend = built()
    manager = bound(backend, MAIN, HELPER)

    assert mem0.calls == []
    assert manager._client is backend._client and type(manager) is Mem0Manager
    assert manager.mode == backend.mode


@pytest.mark.parametrize(
    ("write", "read"),
    [
        (MAIN, []),
        (MAIN, [object()]),
        (object(), [MAIN]),
        (PersonMemoryName("*"), [MAIN]),
        (None, [PersonMemoryName("")]),
    ],
)
def test_what_cannot_be_bound_is_refused(mem0, write, read):
    with pytest.raises(ValueError):
        built().bind(write=write, read=read)


def test_two_spellings_of_one_agent_are_read_once(mem0):
    manager = bound(built(), HELPER, PersonMemoryName("alice", "helper"))
    manager.get_memory()

    assert mem0.requests("POST", "/v3/memories/")[0][1] == {"filters": {"user_id": "alice.agent.helper.0"}}


def test_a_manager_bound_for_reading_only_hands_nothing_over(mem0):
    reader = bound(built(failure_policy={"write": "log_and_drop"}), MAIN, write=None)

    with pytest.raises(MemoryManagerError):
        reader.add("t1", said("x"), user_id="alice")
    with pytest.raises(MemoryManagerError):
        asyncio.run(reader.aadd("t1", said("x"), user_id="alice"))
    with pytest.raises(MemoryManagerError):
        reader.add_nowait("t1", [], user_id="alice")
    assert mem0.calls == []


def test_a_bound_manager_refuses_what_the_contract_refuses(mem0):
    backend = built()
    manager = bound(backend, MAIN)

    for call in (manager.clear_memory, manager.delete_memory, manager.reload_memory):
        for who in ({}, {"user_id": "alice"}):
            with pytest.raises(NotImplementedError):
                call(**who)
    for call in (manager.close, lambda: manager.shutdown_flush(1), lambda: manager.forget_thread("t1"), manager.cancel_by_agent, manager.warm):
        with pytest.raises(MemoryManagerError):
            call()
    assert mem0.calls == []
    # The backend itself still answers all of them, on a client nothing has closed.
    assert backend.shutdown_flush(1) and backend.forget_thread("t1") and backend.cancel_by_agent() == 0 and backend.warm() is None
    assert backend.get_memory(user_id="alice") == {"facts": []}


@pytest.mark.parametrize(("name", "asked"), [(PersonMemoryName("alice", "helper", number=2), ["alice"]), (BOT, [])])
def test_may_write_is_asked_with_the_account_and_never_with_a_name(mem0, name, asked):
    accounts: list[str] = []

    def may_write(user_id):
        accounts.append(user_id)
        return user_id != "alice"

    backend = Mem0Manager.from_config({"startup_policy": "tolerate"}, may_write=may_write)
    bound(backend, name).add("t1", said("x"), user_id="somebody")

    assert accounts == asked
    assert len(mem0.records) == (0 if asked else 1)


def test_remove_tries_every_name_and_says_what_is_left(mem0, caplog):
    backend = built(failure_policy={"write": "log_and_drop"})
    names = [PersonMemoryName("alice", number=n) for n in range(20)]
    for n in range(20):
        mem0.seed("x", user_id=f"alice.main.{n}" if n else "alice", run_id="t1")
    mem0.seed("bot", user_id=BOT_TEXT)
    unknown = object()
    mem0.refuse = {"alice.main.3"}

    with pytest.raises(MemoryNotRemoved) as error:
        backend.remove([*names, unknown, BOT])

    assert error.value.names == (names[3], unknown)
    assert [record["user_id"] for record in mem0.records] == ["alice.main.3"]
    assert sorted(params["user_id"] for params, _ in mem0.requests("DELETE", "/v1/memories/")) == sorted(["alice", BOT_TEXT, *(f"alice.main.{n}" for n in range(1, 20))])
    assert "did not delete" in caplog.text
    mem0.refuse = set()
    backend.remove([*names, BOT])
    backend.remove([BOT])  # a name that holds nothing
    backend.remove([])
    assert mem0.records == []


def test_remove_deletes_eight_at_a_time(mem0):
    together = threading.Barrier(8, timeout=10)
    running, most, lock = [0], [0], threading.Lock()

    def on_delete():
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        together.wait()
        with lock:
            running[0] -= 1

    mem0.on_delete = on_delete
    built().remove([PersonMemoryName("alice", number=n) for n in range(24)])

    assert most[0] == 8


@pytest.mark.parametrize("user_id", ["*", " * ", "   "])
def test_an_id_that_means_everybody_reaches_nothing(mem0, user_id):
    mem0.seed("x", user_id="alice")
    backend = built()

    for call in (backend.clear_memory, backend.delete_memory, backend.get_memory):
        with pytest.raises(MemoryManagerError):
            call(user_id=user_id)
    with pytest.raises(MemoryManagerError):
        backend.add("t1", said("x"), user_id=user_id)
    with pytest.raises(ValueError):
        backend._client.delete_all_memories(user_id=user_id)
    assert mem0.calls == [] and mem0.texts("alice") == ["x"]


def test_an_empty_id_is_no_identity(mem0):
    backend = built()
    mem0.seed("x", user_id="alice")

    assert backend.get_memory(user_id="") == {"facts": []}
    assert backend.get_context("") == "" and backend.search("x", user_id="") == []
    backend.add("t1", said("y"), user_id="")
    assert mem0.requests("POST", "/v3/memories/add/") == [({}, {"messages": [{"role": "user", "content": "y"}], "run_id": "t1"})]


def test_an_empty_agent_name_still_names_one_agent(mem0):
    mem0.seed("x", user_id="alice")
    backend = built()

    for call in (backend.clear_memory, backend.delete_memory):
        with pytest.raises(NotImplementedError):
            call(user_id="alice", agent_name="")
    assert mem0.calls == [] and mem0.texts("alice") == ["x"]


def test_may_write_is_asked_of_an_unbound_write_without_a_user(mem0):
    accounts: list[str | None] = []

    def may_write(user_id):
        accounts.append(user_id)
        return False

    Mem0Manager.from_config({"startup_policy": "tolerate"}, may_write=may_write).add("t1", said("x"))

    assert accounts == [None] and mem0.calls == []


def test_the_stand_in_refuses_a_deletion_by_two_ids():
    service = Mem0StandIn()
    service.seed("x", user_id="alice", run_id="t1")
    with httpx.Client(base_url="https://api.mem0.ai", headers={"Authorization": "Token k"}, transport=service.transport) as http:
        answer = http.delete("/v1/memories/", params={"user_id": "alice", "run_id": "t1"})

    assert answer.status_code == 400 and len(service.rejected) == 1 and service.texts("alice") == ["x"]


def test_a_redirect_fails_the_construction_of_a_fail_fast_backend(mem0):
    mem0.redirect = 301

    with pytest.raises(Exception, match="-> 301"):
        Mem0Manager.from_config({})


def test_the_client_refuses_to_delete_without_an_id(mem0):
    client = Mem0Client(base_url="https://api.mem0.ai", api_key="k", transport=mem0.transport)

    for user_id in ("", None):
        with pytest.raises(ValueError):
            client.delete_all_memories(user_id=user_id)
    assert mem0.calls == []


def test_without_a_binding_every_agent_shares_the_accounts_memory(mem0):
    backend = built()
    backend.add("t1", said("tide table"), user_id="alice", agent_name="Helper")
    backend.add("t2", [*said("lighthouse"), AIMessage(content="noted")], user_id="alice")

    for agent_name in (None, "Helper", "other"):
        assert facts(backend, user_id="alice", agent_name=agent_name) == {"tide table", "lighthouse", "noted"}
        assert "tide table" in backend.get_context("alice", agent_name=agent_name)
        assert [fact["content"] for fact in backend.search("tide", user_id="alice", agent_name=agent_name)] == ["tide table"]
    assert facts(bound(backend, MAIN)) == {"tide table", "lighthouse", "noted"}
    for agent_name in ("Helper", "__default__"):
        for call in (backend.clear_memory, backend.delete_memory):
            with pytest.raises(NotImplementedError):
                call(user_id="alice", agent_name=agent_name)
            with pytest.raises(NotImplementedError):
                call(agent_name=agent_name)
    assert mem0.requests("DELETE", "/v1/memories/") == []
    backend.clear_memory(user_id="alice")
    assert mem0.records == []


def test_what_is_under_the_accounts_id_is_the_main_chats(mem0):
    mem0.seed("from before", user_id="alice", run_id="t0")
    backend = built()

    assert facts(bound(backend, MAIN, HELPER)) == {"from before"}
    assert not facts(bound(backend, HELPER))
    backend.remove([MAIN])
    assert mem0.records == []


@pytest.mark.parametrize("policy", ["fail_open", "fail_closed"])
def test_a_bound_read_that_fails_follows_the_read_policy(mem0, policy):
    manager = bound(built(failure_policy={"read": policy}), MAIN, HELPER)
    mem0.down = True

    if policy == "fail_open":
        assert manager.get_context("alice") == "" and manager.search("x") == []
    else:
        for read in (lambda: manager.get_context("alice"), lambda: manager.search("x")):
            with pytest.raises(MemoryReadError):
                read()
    with pytest.raises(MemoryReadError):
        manager.get_memory()


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_a_redirect_is_not_success_and_is_not_followed(mem0, status):
    mem0.seed("x", user_id="alice")
    backend = built(failure_policy={"read": "fail_closed", "write": "raise"})
    mem0.redirect = status

    with pytest.raises(MemoryNotRemoved) as error:
        backend.remove([MAIN, HELPER])
    assert error.value.names == (MAIN, HELPER)
    for call in (backend.clear_memory, backend.delete_memory):
        with pytest.raises(MemoryManagerError):
            call(user_id="alice")
    assert len(mem0.calls) == 4  # one request each, none sent on to the Location
    for read in (lambda: backend.get_memory(user_id="alice"), lambda: backend.get_context("alice"), lambda: backend.search("x", user_id="alice")):
        with pytest.raises(MemoryReadError):
            read()
    with pytest.raises(MemoryManagerError):
        backend.add("t1", said("y"), user_id="alice")
    assert len(mem0.calls) == 8 and mem0.texts("alice") == ["x"]


def test_the_configured_backend_takes_names(mem0, monkeypatch):
    before = get_memory_config()
    reset_memory_manager()
    set_memory_config(MemoryConfig(manager_class="mem0", backend_config={"startup_policy": "tolerate"}))
    try:
        backend = get_memory_manager()
        assert type(backend).takes_names()
        bound(backend, BOT).add("t1", said("x"))
        assert mem0.texts(BOT_TEXT) == ["x"]
    finally:
        set_memory_config(before)
        reset_memory_manager()

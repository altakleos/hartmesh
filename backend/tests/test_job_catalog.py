"""Which jobs a new synth may begin with: the customer's list, else the pack's, else the release's own."""

import json
import os

import httpx
import pytest
import sqlalchemy as sa
import yaml
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from support.provider_app import build, seed
from support.provider_app import write_pack as write_services
from test_agent_instances import instances as instances
from test_agent_instances import request_app
from test_compose_tenant_bundle import CATALOG, TEMPLATE, _environ
from test_compose_tenant_bundle import render_config as render_config
from test_tenant_bundle import _role

from app.connections import pack_report
from deerflow.config import synth_start
from deerflow.config.app_config import AppConfig
from deerflow.config.job_catalog import load_jobs
from deerflow.config.tenant_bundle import load_tenant_bundle
from deerflow.config.ui_config import RoleConfig
from deerflow.mcp import service_catalog
from deerflow.mcp.service_catalog import load_service_pack
from deerflow.persistence.base import Base

PACK_FILE = "roles/roles.json"
RELEASED = [RoleConfig(**_role(id="released"))]
OFFERED, UNTESTED = "fern-mail", "alder-forms"
FILE = {"file": {"en": "The planting plan", "zh": "种植计划"}, "for": "message"}


def words(english):
    return {"en": english, "zh": "中" + english}


def service(identifier=OFFERED, **changes):
    return {"service": identifier, "with": words("Reads the harvest letters."), "without": words("Paste the letters here."), **changes}


def job(identifier="orchard", **changes):
    entry = {"id": identifier, "title": words("Mind the orchard"), "text": words("Says what is ripe"), "name": words("Orchard helper"), "instructions": words("Count the trees.\nSay which are ripe."), **changes}
    return {field: value for field, value in entry.items() if value is not ...}


def write_list(root, document):
    (root / "roles").mkdir(parents=True, exist_ok=True)
    (root / PACK_FILE).write_text(document if isinstance(document, str) else json.dumps(document), encoding="utf-8")
    return root


def new(*entries, **document):
    return {"format": 1, "roles": list(entries), **document}


def write_tenant(root, document):
    root.mkdir(parents=True, exist_ok=True)
    (root / "roles.json").write_text(document if isinstance(document, str) else json.dumps(document), encoding="utf-8")
    return root


def read(pack, customer=None):
    return load_jobs(pack, customer, RELEASED, load_service_pack(pack))


def ids(result):
    return [entry.id for entry in result.jobs]


@pytest.fixture
def pack(tmp_path):
    return write_services(tmp_path / "pack")


@pytest.fixture
def opened(monkeypatch):
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", True)


def test_every_field_is_read(pack):
    policy = {"enabled": True, "responsibilities": [{"key": "ripe", "label": "Ripe fruit"}]}
    entry = job(icon="table", needs=[FILE, {**FILE, "for": "library"}, service()], requires=[OFFERED], first=words("  Here is the plan:\nit is "), skills=["data-analysis"], work_policy=policy)

    result = read(write_list(pack, new(entry)))

    assert (result.source, result.problems) == ("pack", ())
    (found,) = result.jobs
    assert found.shown() == {
        "id": "orchard",
        "icon": "table",
        "title": words("Mind the orchard"),
        "text": words("Says what is ripe"),
        "name": words("Orchard helper"),
        "instructions": words("Count the trees.\nSay which are ripe."),
        "needs": entry["needs"],
        "first": {"en": "Here is the plan:\nit is ", "zh": "中  Here is the plan:\nit is "},
    }
    assert (found.requires, found.skills, found.work_policy.responsibilities[0].key) == ((OFFERED,), ("data-analysis",), "ripe")


def test_what_an_entry_leaves_out_is_empty(pack):
    (found,) = read(write_list(pack, new(job()))).jobs

    assert (found.icon, found.needs, found.requires, found.first, found.skills, found.work_policy) == (None, (), (), None, (), None)


@pytest.mark.parametrize(
    ("entry", "said"),
    [
        ("SECRET", ": not a JSON object"),
        (job("Orchard"), ".id: "),
        (job("x" * 41), ".id: "),
        (job(""), ".id: "),
        (job(7), ".id: "),
        (job(id=...), ".id: "),
        (job("before"), ".id: repeated"),
        (job(SECRET=1), ": unknown field"),
        (job(soul="SECRET"), ": unknown field"),
        (job(icon="rocket"), ".icon: "),
        (job(icon=None), ".icon: "),
        *((job(**{field: ...}), f".{field}: missing") for field in ("title", "text", "name", "instructions")),
        *((job(**{field: "SECRET"}), f".{field}: both en and zh are needed") for field in ("title", "text", "name", "instructions", "first")),
        *((job(**{field: {"en": "SECRET"}}), f".{field}: both en and zh are needed") for field in ("title", "text", "name", "instructions", "first")),
        (job(title=words("T") | {"fr": "SECRET"}), ".title: both en and zh are needed"),
        *((job(**{field: {"en": "x", "zh": "S" * (limit + 1)}}), f".{field}.zh: longer than {limit} characters") for field, limit in (("title", 60), ("text", 120), ("name", 60), ("instructions", 16_000), ("first", 2000))),
        *((job(**{field: words("SECRET {name}")}), f".{field}.en: a placeholder") for field in ("title", "text", "name", "instructions", "first")),
        *((job(**{field: words("SECRET\nline")}), f".{field}.en: a control or reordering character") for field in ("title", "text", "name")),
        (job(title={"en": 7, "zh": "中"}), ".title.en: not text"),
        (job(first={"en": "  ", "zh": "中"}), ".first.en: empty"),
        (job(instructions=words("SECRET\u202e")), ".instructions.en: a control or reordering character"),
        (job(instructions=words("SECRET\u0085line")), ".instructions.en: a control or reordering character"),
        *((job(**{field: words("SECRET\U000e0049")}), f".{field}.en: an invisible character") for field in ("title", "text", "name", "instructions", "first")),
        (job(needs=[{**FILE, "file": words("SECRET\u2060file")}]), ".needs[1].file.en: an invisible character"),
        *((job(needs=[service(**{field: words("SECRET\ufe0f")})]), f".needs[1].{field}.en: an invisible character") for field in ("with", "without")),
        (job(first=words("SECRET\tline")), ".first.en: a control or reordering character"),
        (job(first=words("SECRET\u2028line")), ".first.en: a line or paragraph separator"),
        (job(name={"en": "\u3164", "zh": "中"}), ".name.en: nothing that can be seen"),
        (job(needs={}), ".needs: "),
        (job(needs=None), ".needs: "),
        (job(needs=[FILE] * 5), ".needs: "),
        (job(needs=["SECRET"]), ".needs[1]: "),
        (job(needs=[FILE, {"time": "SECRET"}]), ".needs[2]: "),
        (job(needs=[{"file": words("Plan")}]), ".needs[1]: "),
        (job(needs=[{**FILE, "note": "SECRET"}]), ".needs[1]: "),
        (job(needs=[{**FILE, **service()}]), ".needs[1]: "),
        (job(needs=[{**FILE, "for": "SECRET"}]), ".needs[1].for: "),
        (job(needs=[{**FILE, "for": ["message"]}]), ".needs[1].for: "),
        (job(needs=[{**FILE, "file": words("S" * 61)}]), ".needs[1].file.en: longer than 60 characters"),
        (job(needs=[{**FILE, "file": words("SECRET {file}")}]), ".needs[1].file.en: a placeholder"),
        (job(needs=[{**FILE, "file": words("SECRET\nfile")}]), ".needs[1].file.en: a control or reordering character"),
        (job(needs=[service("no-such-service")]), ".needs[1].service: not a service of the pack"),
        (job(needs=[service(["SECRET"])]), ".needs[1].service: not a service of the pack"),
        (job(needs=[{"service": OFFERED, "with": words("SECRET")}]), ".needs[1]: "),
        *((job(needs=[service(**{field: {"en": "SECRET"}})]), f".needs[1].{field}: both en and zh are needed") for field in ("with", "without")),
        *((job(needs=[service(**{field: words("S" * 161)})]), f".needs[1].{field}.en: longer than 160 characters") for field in ("with", "without")),
        *((job(needs=[service(**{field: words("SECRET {service}")})]), f".needs[1].{field}.en: a placeholder") for field in ("with", "without")),
        (job(requires="fern-mail"), ".requires: "),
        (job(requires=[OFFERED] * 5), ".requires: "),
        (job(requires=[OFFERED, "no-such-service"]), ".requires[2]: not a service of the pack"),
        (job(requires=[None]), ".requires[1]: not a service of the pack"),
        (job(skills="SECRET"), ".skills: not a list"),
        (job(skills=["data-analysis"] * 17), ".skills: more than 16 entries"),
        (job(skills=["data-analysis", 1]), ".skills[2]: not text"),
        (job(work_policy="SECRET"), ".work_policy: not a JSON object"),
        (job(work_policy={"SECRET": 1}), ".work_policy: unknown field"),
        (job(work_policy={"enabled": "SECRET"}), ".work_policy.enabled: neither true nor false"),
        (job(work_policy={"default_priority": "SECRET"}), ".work_policy.default_priority: not 'low', 'normal', 'high' or 'urgent'"),
        (job(work_policy={"max_derived_per_activation": 21}), ".work_policy.max_derived_per_activation: more than 20"),
        (job(work_policy={"max_derived_per_activation": 0}), ".work_policy.max_derived_per_activation: less than 1"),
        (job(work_policy={"max_derived_per_activation": "SECRET"}), ".work_policy.max_derived_per_activation: not a whole number"),
        (job(work_policy={"responsibilities": [{"key": "ripe", "label": "SECRET"}] * 2}), ".work_policy: Responsibility keys must be unique"),
        (job(work_policy={"responsibilities": [{"key": "ripe", "label": "Ripe"}, {"key": "sour", "label": ""}]}), ".work_policy.responsibilities[2].label: empty"),
        (job(work_policy={"responsibilities": [{"key": "ripe", "label": "S" * 129}]}), ".work_policy.responsibilities[1].label: longer than 128 characters"),
        (job(work_policy={"responsibilities": [{"key": "ripe"}]}), ".work_policy.responsibilities[1].label: missing"),
    ],
)
def test_a_faulty_entry_is_left_out_alone_and_named_without_its_words(pack, entry, said):
    result = read(write_list(pack, new(job("before"), entry, job("after"))))

    assert (result.source, ids(result)) == ("pack", ["before", "after"])
    (problem,) = result.problems
    assert problem.startswith(f"{PACK_FILE}: roles[2]{said}")
    assert "SECRET" not in problem and "SSS" not in problem and "no-such-service" not in problem


def test_eight_entries_at_their_longest_are_read_and_a_ninth_is_not(pack):
    longest = {"en": "“" * 16_000, "zh": "”" * 16_000}
    document = new(*(job(f"job-{n}", title=words("T" * 59), instructions=longest, first=longest | {"en": "x" * 2000, "zh": "y" * 2000}) for n in range(9)))

    result = read(write_list(pack, document))

    assert ids(result) == [f"job-{n}" for n in range(8)]
    assert result.problems == (f"{PACK_FILE}: roles[9] and later: more than 8 entries",)


def test_the_customer_s_list_wins_whole_over_the_pack_s_and_the_pack_s_over_the_release_s(pack, tmp_path):
    write_list(pack, new(job("from-pack"), job("also-from-pack")))
    tenant = write_tenant(tmp_path / "tenant", new(job("from-customer")))

    assert (read(pack, tenant).source, ids(read(pack, tenant))) == ("customer", ["from-customer"])
    assert (read(pack).source, ids(read(pack))) == ("pack", ["from-pack", "also-from-pack"])
    (pack / PACK_FILE).unlink()
    assert (read(pack, tmp_path).source, ids(read(pack, tmp_path)), read(pack).problems) == ("release", ["released"], ())
    assert (read(None).source, ids(read(None))) == ("release", ["released"])


def test_an_empty_list_is_a_list_without_jobs(pack, tmp_path):
    result = read(write_list(pack, new()))
    assert (result.source, result.jobs, result.problems) == ("pack", (), ())

    write_list(pack, new(job()))
    for document in ([], new()):
        result = read(pack, write_tenant(tmp_path / "tenant", document))
        assert (result.source, result.jobs, result.problems) == ("customer", (), ())


DEEP = '{"format": 1, "roles": [{"id": "deep", "title": ' + "[" * 1500 + "]" * 1500 + "}]}"
BROKEN = [
    "{SECRET",
    '{"format": 2, "roles": []}',
    '{"format": true, "roles": []}',
    '{"roles": []}',
    '{"format": 1, "roles": {}}',
    '{"format": 1, "roles": [], "roles": []}',
    "7",
    " " * 5_000_000,
    "[" * 30_000,
    DEEP,
]


@pytest.mark.parametrize("body", [*BROKEN, json.dumps(new({"SECRET": 1}, job("Bad Id")))], ids=[*map(str, range(len(BROKEN))), "all faulty"])
@pytest.mark.parametrize("where", ["pack", "customer"])
def test_a_broken_file_and_one_with_only_faulty_entries_are_named_and_the_next_list_counts(pack, tmp_path, body, where):
    write_list(pack, body if where == "pack" else new(job("from-pack")))
    tenant = write_tenant(tmp_path / "tenant", body) if where == "customer" else None

    result = read(pack, tenant)

    assert (result.source, ids(result)) == (("release", ["released"]) if where == "pack" else ("pack", ["from-pack"]))
    assert result.problems and all("roles.json: " in problem and "SECRET" not in problem for problem in result.problems)
    assert len(result.problems) == (2 if "Bad Id" in body else 1)


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ("{SECRET", "not valid JSON"),
        ("7", 'not {"format": 1, "roles": [...]}'),
        ('{"format": 2, "roles": []}', "format: missing or not 1"),
        ('{"roles": []}', "format: missing or not 1"),
        ('{"format": 1}', "roles: missing or not a list"),
        ('{"format": 1, "roles": {"SECRET": 1}}', "roles: missing or not a list"),
        ('{"format": 1, "roles": [], "roles": []}', "a key written twice"),
    ],
)
@pytest.mark.parametrize("where", ["pack", "customer"])
def test_the_report_says_what_is_wrong_with_a_file_as_a_whole(pack, tmp_path, body, said, where):
    if where == "pack":
        result, name = read(write_list(pack, body)), PACK_FILE
    else:
        result, name = read(pack, write_tenant(tmp_path / "tenant", body)), "customer's roles.json"

    assert result.problems == (f"{name}: {said}",)


@pytest.mark.parametrize("what", ["folder", "pipe", "link"])
def test_something_else_in_the_file_s_place_in_the_pack_is_not_read(pack, tmp_path, what):
    target = write_list(pack, new()) / PACK_FILE
    target.rename(tmp_path / "elsewhere.json")
    if what == "folder":
        target.mkdir()
    elif what == "pipe":
        os.mkfifo(target)
    else:
        target.symlink_to(tmp_path / "elsewhere.json")

    assert (read(pack).source, read(pack).problems) == ("release", (f"{PACK_FILE}: cannot be read",))


def test_a_field_the_document_does_not_have_is_said_and_the_jobs_are_read(pack):
    result = read(write_list(pack, new(job(), note="SECRET")))

    assert (ids(result), result.problems) == (["orchard"], (f"{PACK_FILE}: unknown fields ignored",))


def test_a_key_written_twice_leaves_out_that_entry(pack):
    twice = json.dumps(job("twice"))[:-1] + ', "title": {"en": "SECRET", "zh": "z"}}'
    result = read(write_list(pack, f'{{"format": 1, "roles": [{json.dumps(job())}, {twice}]}}'))

    assert (ids(result), result.problems) == (["orchard"], (f"{PACK_FILE}: roles[2]: a key written twice",))


@pytest.mark.parametrize("wrapped", [False, True])
def test_the_customer_may_go_on_writing_today_s_form(pack, tmp_path, wrapped):
    entries = [_role(description="D" * 200, soul="Keep {this}.\n\nAnd this."), _role(id="Bad Id"), _role(id="long", name="S" * 61), _role(id="odd", SECRET=1), job()]
    result = read(pack, write_tenant(tmp_path / "tenant", new(*entries) if wrapped else entries))

    assert (result.source, ids(result)) == ("customer", ["researcher", "orchard"])
    old = result.jobs[0]
    assert old.title == old.name == {"en": "Researcher", "zh": "Researcher"}
    assert old.text == {"en": "D" * 200, "zh": "D" * 200} and old.instructions["zh"] == "Keep {this}.\n\nAnd this."
    assert (old.skills, old.needs, old.first) == (("data-analysis",), (), None)
    name = "customer's roles.json: roles"
    assert result.problems == (f"{name}[2].id: not made of a to z, 0 to 9 and - only", f"{name}[3].name: longer than 60 characters", f"{name}[4]: unknown field")


def test_every_fault_of_an_entry_in_today_s_form_is_said_in_words(pack, tmp_path):
    entry = _role(SECRET=1, id="", description="SECRET\nline", soul=7, skills=["data-analysis", None])
    del entry["name"]
    result = read(pack, write_tenant(tmp_path / "tenant", [entry, _role()]))

    assert result.problems == ("customer's roles.json: roles[1].id: empty; name: missing; description: must not contain control or reordering characters; soul: not text; skills[2]: not text; unknown field",)


def test_the_pack_may_not_write_today_s_form(pack):
    result = read(write_list(pack, new(_role(), job())))

    assert (ids(result), result.problems) == (["orchard"], (f"{PACK_FILE}: roles[1]: unknown field",))
    assert read(write_list(pack, [_role()])).problems == (f'{PACK_FILE}: a bare list, not {{"format": 1, "roles": [...]}}',)


def test_a_service_that_is_not_offered_hides_what_hangs_on_it_and_is_no_fault(pack):
    write_list(pack, new(job("waits", requires=[OFFERED, UNTESTED]), job("goes", requires=[OFFERED], needs=[service(UNTESTED), FILE, service()])))

    for verification, shown, needs in ((False, ["goes"], [FILE, service()]), (True, ["waits", "goes"], [service(UNTESTED), FILE, service()])):
        catalogue = load_service_pack(pack, verification=verification)
        result = load_jobs(pack, None, RELEASED, catalogue)
        assert (ids(result), result.problems) == (["waits", "goes"], ())
        listed = result.listed(catalogue)
        assert [entry.id for entry in listed] == shown
        assert listed[-1].shown()["needs"] == needs


def test_a_service_the_administrator_switched_off_is_still_offered(pack):
    """The person learns at the job that somebody has to switch it on."""
    need = service()
    engine = sa.create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    connections = build(write_list(pack, new(job("goes", requires=[OFFERED], needs=[need]))), sessions)
    seed(sessions, connections.catalog)
    connections.set_enabled(OFFERED, False, actor="host:operator", operator=True)

    assert next(row for row in connections.services()["services"] if row["service_id"] == OFFERED)["status"] == "off"
    (goes,) = load_jobs(pack, None, RELEASED, connections.catalog).listed(connections.catalog)
    assert goes.shown()["needs"] == [need]
    engine.dispose()


def test_a_service_of_the_pack_whose_own_file_is_faulty_is_no_fault_of_the_job(pack):
    (pack / f"connections/services/{OFFERED}.json").write_text("{", encoding="utf-8")
    result = read(write_list(pack, new(job("waits", requires=[OFFERED]), job("goes", needs=[service()]))))

    assert (ids(result), result.problems) == (["waits", "goes"], ())
    (goes,) = result.listed(load_service_pack(pack))
    assert (goes.id, goes.needs) == ("goes", ())


@pytest.mark.parametrize("connections", ["unreadable", "no pack"])
def test_without_a_readable_pack_nobody_judges_a_service(pack, tmp_path, connections):
    if connections == "unreadable":
        (pack / "connections/connections.json").write_text("{", encoding="utf-8")
    tenant = write_tenant(tmp_path / "tenant", new(job("waits", requires=["no-such-service"]), job("goes", needs=[service("no-such-service")])))
    result = read(pack if connections == "unreadable" else None, tenant)

    assert (ids(result), result.problems) == (["waits", "goes"], ())
    assert [entry.id for entry in result.listed(service_catalog.current_service_catalog())] == ["goes"]


def test_the_released_roles_are_jobs_as_they_stand():
    released = [RoleConfig(**role) for role in yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))["ui"]["roles"]]
    result = load_jobs(None, None, released, load_service_pack(None))

    assert [(entry.id, entry.title["en"], entry.text["zh"], entry.instructions["en"], list(entry.skills)) for entry in result.jobs] == [(role.id, role.name, role.description, role.soul, role.skills) for role in released]
    assert len(released) == 3


def test_the_pack_report_and_the_check_before_a_start_name_the_jobs_and_their_faults(opened, pack, tmp_path, capsys, monkeypatch, render_config):
    write_list(pack, new(job(), job("broken", first="SECRET")))
    tenant = write_tenant(tmp_path / "tenant", new(job(requires=["no-such-service"])))
    said = ["roles: 1 job", f"{PACK_FILE}: roles[2].first: both en and zh are needed, and no other", "customer's roles: 0 jobs", "customer's roles.json: roles[1].requires[1]: not a service of the pack"]

    pack_report.main([str(pack), "--tenant", str(tenant)])
    assert [line for line in capsys.readouterr().out.splitlines() if "roles" in line] == said

    for name, value in _environ().items():
        monkeypatch.setenv(name, value)
    document = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    document |= {"product_pack": {"path": str(pack)}, "tenant_bundle": {"path": str(tenant)}}
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    assert render_config.main(["--template", str(tmp_path / "config.yaml"), "--catalog", str(CATALOG), "--check"]) == 0
    output = capsys.readouterr()
    assert [line for line in output.out.splitlines() if "roles" in line] == said
    assert "roles" not in output.err


def test_open_the_pack_s_folder_is_read_and_the_customer_s_file_has_one_reader(opened, pack, tmp_path):
    write_list(pack, new())

    assert load_service_pack(pack).report.problems == ()
    bundle = load_tenant_bundle(write_tenant(tmp_path / "tenant", new()))
    assert (bundle.roles, bundle.problems) == (None, ())


@pytest.mark.asyncio
async def test_open_the_route_gives_the_jobs_and_the_same_list_as_roles(opened, pack, tmp_path, monkeypatch, instances, caplog):
    from app.gateway.routers import agent_instances as routes
    from deerflow.agent_instances import roles

    write_list(pack, new(job("waits", requires=[UNTESTED]), job(needs=[service(UNTESTED), FILE], skills=["no-such-skill"]), job("broken", icon="rocket")))
    config = AppConfig.model_validate({"sandbox": {"use": "test"}, "product_pack": {"path": str(pack)}, "tenant_bundle": {"path": str(tmp_path)}, "ui": {"roles": [_role(skills=[])]}})
    monkeypatch.setattr(roles, "get_app_config", lambda: config)
    monkeypatch.setattr("app.gateway.deps.get_config", lambda: config)
    monkeypatch.setattr(routes, "get_agents_api_config", lambda: type("Enabled", (), {"enabled": True}))
    monkeypatch.setattr(service_catalog, "_current", load_service_pack(pack))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=request_app(instances[0])), base_url="http://test") as client:
        path = "/api/agent-instances/roles"
        answer = (await client.get(path)).json()
        assert (await client.get(path)).json() == answer
        assert answer.keys() == {"roles", "jobs", "own_words"} and answer["own_words"] == {"state": "no-model"}
        (shown,) = answer["jobs"]
        assert len(shown.pop("digest")) == 64
        assert shown == {**job(), "icon": None, "needs": [FILE], "first": None}
        assert answer["roles"] == [
            {"id": "orchard", "name": "Mind the orchard", "description": "Says what is ripe", "soul": "Count the trees.\nSay which are ripe.", "skills": [], "work_policy": None},
        ]
        assert caplog.text.count(f"{PACK_FILE}: roles[3].icon: ") == 1
        assert caplog.text.count("job orchard: skills: unknown skill") == 1 and "no-such-skill" not in caplog.text
        write_tenant(tmp_path, [_role(skills=[])])
        answer = (await client.get(path)).json()
        assert answer["roles"] == [{**_role(skills=[]), "work_policy": None}] and [entry["id"] for entry in answer["jobs"]] == ["researcher"]

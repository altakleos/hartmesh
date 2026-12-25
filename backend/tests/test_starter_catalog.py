"""Which rows a new chat may offer: the customer's list, else the pack's, else the product's own."""

import json
import os

import pytest

from app.connections import pack_report
from deerflow.config.starter_catalog import load_starters
from deerflow.mcp.service_catalog import load_service_pack

PACK_FILE = "starters/starters.json"


def words(english):
    return {"en": english, "zh": "中" + english}


def ask(identifier="garden", **changes):
    return {"id": identifier, "does": "ask", "title": words("Plan a garden"), "question": words("What grows there?"), **changes}


def write_pack(root, entries, **document):
    (root / "starters").mkdir(parents=True, exist_ok=True)
    (root / PACK_FILE).write_text(json.dumps({"format": 1, "starters": entries, **document}), encoding="utf-8")
    return root


def write_tenant(root, document):
    root.mkdir(parents=True, exist_ok=True)
    (root / "starters.json").write_text(document if isinstance(document, str) else json.dumps(document), encoding="utf-8")
    return root


def ids(result):
    return [row.id for row in result.rows]


def test_without_a_file_the_product_has_its_own_four_rows(tmp_path):
    for pack, tenant in ((None, None), (tmp_path / "absent", tmp_path), (tmp_path, None)):
        result = load_starters(pack, tenant, product="Toni's Helper")

        assert (result.source, result.problems, result.unreadable) == ("product", (), False)
        assert [(row.id, row.does, row.days, row.icon) for row in result.rows] == [
            ("your-work", "ask", 3, None),
            ("file", "attach", 3, None),
            ("voice", "speak", 3, None),
            ("chat-app", "chat_app", 3, None),
        ]
        assert "Toni's Helper" in result.rows[0].help["en"] and "Toni's Helper" in result.rows[0].help["zh"]
        assert result.rows[3].title is None


def test_the_customer_s_list_wins_over_the_pack_s_and_the_pack_s_over_the_product_s(tmp_path):
    pack = write_pack(tmp_path / "pack", [ask("from-pack")])
    tenant = write_tenant(tmp_path / "tenant", {"format": 1, "starters": [ask("from-customer")]})

    assert (load_starters(pack, tenant).source, ids(load_starters(pack, tenant))) == ("customer", ["from-customer"])
    assert (load_starters(pack, None).source, ids(load_starters(pack, None))) == ("pack", ["from-pack"])


@pytest.mark.parametrize("where", ["pack", "customer"])
def test_an_empty_list_is_a_list_without_rows(tmp_path, where):
    pack = write_pack(tmp_path / "pack", [] if where == "pack" else [ask()])
    tenant = write_tenant(tmp_path / "tenant", []) if where == "customer" else None

    result = load_starters(pack, tenant)

    assert (result.source, result.rows, result.problems) == (where, (), ())


def test_every_kind_is_read_with_what_belongs_to_it(tmp_path):
    entries = [
        ask(days=30, icon="table", text=words("With {product}"), help=words("Two lines")),
        {"id": "a-file", "does": "attach", "title": words("A file"), "days": 1},
        {"id": "aloud", "does": "speak", "title": words("Aloud")},
        {"id": "draft", "does": "write", "title": words("Draft"), "message": words("Dear {product},\nplease {keep} this.")},
        {"id": "apps", "does": "chat_app"},
    ]

    result = load_starters(write_pack(tmp_path, entries), None, product="Casey")

    assert result.problems == ()
    garden, file, aloud, draft, apps = result.rows
    assert (garden.days, garden.icon, garden.text["en"], garden.question["zh"], garden.help["en"]) == (30, "table", "With Casey", "中What grows there?", "Two lines")
    assert (file.days, file.text, aloud.days) == (1, None, 3)
    assert draft.message["en"] == "Dear Casey,\nplease {keep} this."
    assert (apps.title, apps.text, apps.days) == (None, None, 3)


def test_the_old_form_is_read_as_rows_that_write_into_the_box(tmp_path):
    tenant = write_tenant(tmp_path, [{"id": "weekly", "title": "Weekly note ", "prompt": "Write the note.\n"}])

    result = load_starters(None, tenant)

    (row,) = result.rows
    assert (row.id, row.does, row.days, row.text) == ("weekly", "write", 3, None)
    assert row.title == {"en": "Weekly note", "zh": "Weekly note"} and row.message == {"en": "Write the note.", "zh": "Write the note."}
    assert result.problems == ()


@pytest.mark.parametrize(
    ("entry", "said"),
    [
        ("not an object", "not a JSON object"),
        (ask("Bad Id"), "id: "),
        (ask("x" * 65), "id: "),
        (ask(does="sing"), "does: "),
        (ask(days=0), "days: "),
        (ask(days=31), "days: "),
        (ask(days=True), "days: "),
        (ask(days="3"), "days: "),
        (ask(icon="rocket"), "icon: "),
        (ask(title={"en": "SECRET"}), "title: both en and zh are needed"),
        (ask(title=words("S" * 61)), "title.en: longer than 60 characters"),
        (ask(text=words("S" * 121)), "text.en: longer than 120 characters"),
        (ask(question=words("S" * 121)), "question.en: longer than 120 characters"),
        (ask(help=words("S" * 241)), "help.en: longer than 240 characters"),
        (ask(title=words("SECRET\u202e")), "title.en: a control or reordering character"),
        (ask(title=words("SECRET\nline")), "title.en: a control or reordering character"),
        (ask(title=words("   ")), "title.en: empty"),
        (ask(title={"en": 7, "zh": "中"}), "title.en: not text"),
        ({"id": "a", "does": "ask", "question": words("Why?")}, "title: missing"),
        ({"id": "a", "does": "ask", "title": words("T")}, "question: missing"),
        ({"id": "a", "does": "write", "title": words("T")}, "message: missing"),
        ({"id": "a", "does": "write", "title": words("T"), "message": words("S" * 2001)}, "message.en: longer than 2000 characters"),
        ({"id": "a", "does": "attach", "title": words("T"), "question": words("SECRET")}, "question: not for this kind"),
        ({"id": "a", "does": "chat_app", "title": words("SECRET")}, "title: not for this kind"),
        ({"id": "a", "does": "chat_app", "icon": "phone"}, "icon: not for this kind"),
        (ask(**{"SECRET\nKEY": 1}), "unknown field"),
        (ask(title=words("\u200d\u2060") | {"en": "\u200d\u2060"}), "title.en: nothing that can be seen"),
        (ask(title={"en": "\u3164\u3164", "zh": "中"}), "title.en: nothing that can be seen"),
        (ask(title=words("SECRET\u2028line")), "title.en: a line or paragraph separator"),
        ({"id": "a", "does": "write", "title": words("T"), "message": words("SECRET\u2029line")}, "message.en: a line or paragraph separator"),
        ({"id": "a", "title": words("T")}, "does: missing"),
    ],
)
def test_an_invalid_entry_drops_out_with_a_neutral_report(tmp_path, entry, said):
    result = load_starters(write_pack(tmp_path, [ask("before"), entry, ask("after")]), None)

    assert ids(result) == ["before", "after"]
    (problem,) = result.problems
    assert problem.startswith("starters/starters.json: starters[2]") and said in problem
    assert "SECRET" not in problem and "SSS" not in problem


def test_a_repeated_id_is_left_out_and_so_is_what_follows_the_sixth_entry(tmp_path):
    entries = [ask("one"), ask("one"), *(ask(f"row-{n}") for n in range(3, 9))]

    result = load_starters(write_pack(tmp_path, entries), None)

    assert ids(result) == ["one", "row-3", "row-4", "row-5", "row-6"]
    assert [line.split(": ", 1)[1] for line in result.problems] == [
        "starters[2].id: repeated",
        "starters[7] and later: more than 6 entries",
    ]
    # A repeated one has its row.
    assert result.left_out == ("row-7", "row-8")


@pytest.mark.parametrize("where", ["pack", "customer"])
def test_the_ids_of_entries_without_a_row_are_known_where_they_can_be_read(tmp_path, where):
    entries = [ask("good"), ask("broken", days=99), "SECRET", {"id": 7}, {"id": "Not an id"}, {"id": "bare"}]
    pack = write_pack(tmp_path / "pack", entries if where == "pack" else [ask("other", days=99)])
    tenant = write_tenant(tmp_path / "tenant", {"format": 1, "starters": entries}) if where == "customer" else None

    result = load_starters(pack, tenant)

    assert (result.source, ids(result), result.left_out) == (where, ["good"], ("broken", "bare"))


def test_a_very_long_list_is_reported_in_one_line(tmp_path):
    (tmp_path / "starters").mkdir()
    (tmp_path / PACK_FILE).write_text('{"format": 1, "starters": [' + ",".join("0" * 30_000) + "]}", encoding="utf-8")

    assert len(load_starters(tmp_path, None).problems) == 7


@pytest.mark.parametrize(
    "entry",
    [
        '{"id": "a", "id": "b", "does": "chat_app"}',
        '{"id": "a", "does": "attach", "title": {"en": "one", "en": "SECRET", "zh": "z"}}',
    ],
)
def test_a_key_written_twice_in_an_entry_leaves_out_that_entry(tmp_path, entry):
    (tmp_path / "starters").mkdir()
    (tmp_path / PACK_FILE).write_text(f'{{"format": 1, "starters": [{json.dumps(ask("before"))}, {entry}, {json.dumps(ask("after"))}]}}', encoding="utf-8")

    result = load_starters(tmp_path, None)

    assert ids(result) == ["before", "after"]
    assert result.problems == ("starters/starters.json: starters[2]: a key written twice",)


@pytest.mark.parametrize(
    ("entry", "said"),
    [
        ({"id": "a", "title": "T"}, "prompt: missing"),
        ({"id": "a", "prompt": "SECRET"}, "title: missing"),
        ({"id": "a", "title": "T", "prompt": "p", "SECRET": 1}, "unknown field"),
    ],
)
@pytest.mark.parametrize("wrapped", [False, True])
def test_an_old_entry_is_reported_by_the_field_that_is_wrong(tmp_path, entry, said, wrapped):
    tenant = write_tenant(tmp_path, {"format": 1, "starters": [entry]} if wrapped else [entry])
    # Inside the new form only a prompt marks an entry as an old one.
    expected = "does: missing" if wrapped and "prompt" not in entry else said

    assert load_starters(None, tenant).problems == (f"customer's starters.json: starters[1].{expected}" if ":" in expected else f"customer's starters.json: starters[1]: {expected}",)


@pytest.mark.parametrize("target", ["nowhere.json", "no-folder/starters.json"])
def test_a_customer_s_link_that_leads_nowhere_is_reported(tmp_path, target):
    (tmp_path / "starters.json").symlink_to(tmp_path / target)

    result = load_starters(None, tmp_path)

    assert (result.source, result.unreadable) == ("product", True)
    assert result.problems == ("customer's starters.json: cannot be read",)


@pytest.mark.parametrize(
    "body",
    [
        "{SECRET",
        '{"format": 2, "starters": []}',
        '{"format": true, "starters": []}',
        '{"starters": []}',
        '{"format": 1, "starters": {}}',
        '{"format": 1, "format": 1, "starters": []}',
        "7",
        " " * 70_000,
        "[" * 30_000,
    ],
)
@pytest.mark.parametrize("where", ["pack", "customer"])
def test_a_broken_file_is_reported_and_the_next_list_is_used(tmp_path, body, where):
    pack = write_pack(tmp_path / "pack", [ask("from-pack")])
    tenant = None
    if where == "pack":
        (pack / PACK_FILE).write_text(body, encoding="utf-8")
    else:
        tenant = write_tenant(tmp_path / "tenant", body)

    result = load_starters(pack, tenant)

    assert result.source == ("product" if where == "pack" else "pack")
    assert result.unreadable
    (problem,) = result.problems
    assert problem.endswith("starters.json: cannot be read") and "SECRET" not in problem


@pytest.mark.parametrize("where", ["pack", "customer"])
def test_a_file_too_deep_to_walk_is_reported_like_a_broken_one(tmp_path, where, capsys, monkeypatch):
    """The parser takes this depth, and a walk through what it gives does not."""
    monkeypatch.setattr("app.gateway.first_page.FIRST_PAGE_READY", True)
    pack = write_pack(tmp_path / "pack", [ask("from-pack")])
    tenant = tmp_path / "tenant"
    body = '{"format": 1, "starters": [{"id": "deep", "title": ' + "[" * 1500 + "]" * 1500 + "}]}"
    if where == "pack":
        (pack / PACK_FILE).write_text(body, encoding="utf-8")
    else:
        write_tenant(tenant, body)

    result = load_starters(pack, tenant)
    assert (result.source, result.unreadable) == ("product" if where == "pack" else "pack", True)
    pack_report.main([str(pack), "--tenant", str(tenant)])
    assert f"{result.problems[0]}\n" in capsys.readouterr().out and result.problems[0].endswith("starters.json: cannot be read")


@pytest.mark.parametrize("what", ["folder", "pipe", "link"])
def test_something_else_in_the_file_s_place_in_the_pack_is_not_read(tmp_path, what):
    (tmp_path / "starters").mkdir()
    target = tmp_path / PACK_FILE
    if what == "folder":
        target.mkdir()
    elif what == "pipe":
        os.mkfifo(target)
    else:
        (tmp_path / "elsewhere.json").write_text('{"format": 1, "starters": []}', encoding="utf-8")
        target.symlink_to(tmp_path / "elsewhere.json")

    result = load_starters(tmp_path, None)

    assert (result.source, result.unreadable) == ("product", True)


def test_a_field_the_document_does_not_have_is_said_and_the_rows_are_read(tmp_path):
    result = load_starters(write_pack(tmp_path, [ask()], note="SECRET"), None)

    assert ids(result) == ["garden"]
    assert result.problems == ("starters/starters.json: unknown fields ignored",)


def test_the_pack_report_names_the_rows_and_their_faults(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("app.gateway.first_page.FIRST_PAGE_READY", False)
    pack_report.main([str(tmp_path)])
    assert "starters:" not in capsys.readouterr().out

    write_pack(tmp_path / "pack", [ask(), ask("broken", days=99)])
    tenant = write_tenant(tmp_path / "tenant", "{SECRET")
    pack_report.main([str(tmp_path / "pack"), "--tenant", str(tenant)])
    assert "starters" not in capsys.readouterr().out

    monkeypatch.setattr("app.gateway.first_page.FIRST_PAGE_READY", True)
    pack_report.main([str(tmp_path / "pack"), "--tenant", str(tenant)])

    out = capsys.readouterr().out
    assert "starters: 1 row\n" in out
    assert "starters/starters.json: starters[2].days: " in out
    assert "customer's starters.json: cannot be read" in out
    assert "SECRET" not in out


def test_the_pack_s_folder_is_one_this_release_reads(tmp_path):
    write_pack(tmp_path, [])
    (tmp_path / "pack.json").write_text('{"format": 2, "revision": "r1"}', encoding="utf-8")

    assert not any(line.startswith("product pack: starters") or "not a folder" in line for line in load_service_pack(tmp_path).report.problems)

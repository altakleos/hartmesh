"""What a deployment's list says of a model besides how to call it: starts off, its heading, the day of its price, what is included."""

from __future__ import annotations

import hashlib

import pytest
import yaml
from support.recipient_pack import provider
from test_company_keys import ANSWER, CONFIG, agent, ask, lists, stand_in  # noqa: F401 - fixtures

from deerflow.config.app_config import reset_app_config
from deerflow.config.model_lists import ListFault, read_lists, resolve_lists
from deerflow.config.model_provider_catalog import load_providers

ENVIRON = {"RELAY_KEY": "stand-in"}
LINE = {"en": "Included up to a normal amount.", "zh": "正常用量内包含。"}


def row(name, **fields):
    return {"name": name, "display_name": name.title(), "model_provider": "relay", "model": name, "api_key": "$RELAY_KEY", **fields}


def written(**document) -> dict:
    return yaml.safe_load(yaml.safe_dump({"format": 2, **document}))


@pytest.fixture
def root(tmp_path):
    provider(tmp_path, "relay", "small", {"id": "large", "name": "Large", "entry": {}, "good_for": "harder_work"})
    return tmp_path


def resolve(root, customer=None, **shared):
    if shared:
        (root / "models/models.yaml").write_text(yaml.safe_dump({"format": 2, **shared}), encoding="utf-8")
    return resolve_lists(read_lists(root, customer), (), ENVIRON, lambda entry: None)


def marks(policy) -> dict:
    return {line["name"]: {name: line[name] for name in ("starts_off", "good_for") if name in line} for line in policy["rows"]}


def test_marks_stand_beside_the_rows_and_never_on_them(root):
    models = [row("small", good_for="most_work"), row("large", starts_off=True, good_for="harder_work"), row("other", starts_off=False)]
    active, policy = resolve(root, models=models, included=LINE)
    assert marks(policy) == {"small": {"good_for": "most_work"}, "large": {"starts_off": True, "good_for": "harder_work"}, "other": {}}
    assert policy["included"] == LINE
    # Whatever stands on a row can be sent to a model provider, and is part of what an approval of a skill hangs on.
    assert not any(field in entry for entry in active for field in ("starts_off", "good_for", "included"))


def test_a_customers_row_replaces_the_marks_with_the_row_and_its_line_replaces_the_packs(root):
    shared = {"models": [row("small"), row("large", starts_off=True, good_for="harder_work")], "included": LINE}
    _, policy = resolve(root, written(models=[row("large")]), **shared)
    assert marks(policy) == {"small": {}, "large": {}} and policy["included"] == LINE
    own = {"en": "Ask us.", "zh": "请咨询我们。"}
    _, policy = resolve(root, written(models=[row("large", good_for="most_work")], included=own), **shared)
    assert marks(policy)["large"] == {"good_for": "most_work"} and policy["included"] == own


@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize(
    "document,place",
    [
        ({"models": [row("small", starts_off="marker")]}, "models[0]: starts_off: "),
        ({"models": [row("small", starts_off=None)]}, "models[0]: starts_off: "),
        ({"models": [row("small", good_for="marker")]}, "models[0]: good_for: "),
        ({"models": [row("small", good_for=["most_work"])]}, "models[0]: good_for: "),
        ({"models": [row("small", pricing={"listed": "marker"})]}, "models[0]: pricing.listed: "),
        ({"models": [row("small", pricing={"listed": "2026-02-30"})]}, "models[0]: pricing.listed: "),
        ({"models": [row("small", pricing={"listed": "2026-12-01T10:00:00"})]}, "models[0]: pricing.listed: "),
        ({"models": [row("small", pricing={"listed": 20261201})]}, "models[0]: pricing.listed: "),
        ({"models": [row("small")], "included": "marker"}, "included: "),
        ({"models": [row("small")], "included": {"en": "marker"}}, "included: "),
        ({"models": [row("small")], "included": {**LINE, "marker": "marker"}}, "included: "),
        ({"models": [row("small")], "included": {"en": "x" * 201, "zh": "x"}}, "included: "),
        ({"models": [row("small", starts_off=True)], "default": "small"}, "default: "),
    ],
)
def test_a_fault_refuses_the_list_by_file_place_and_rule(root, local, document, place):
    with pytest.raises(ListFault) as refused:
        if local:
            resolve(root, written(**document))
        else:
            resolve(root, **document)
    assert f"{'customer' if local else 'pack'} models.yaml: {place}" in str(refused.value) and "marker" not in str(refused.value)


def test_a_default_may_be_marked_in_the_other_file(root):
    shared = {"models": [row("small"), row("large", starts_off=True)], "default": "small"}
    _, policy = resolve(root, written(default="large"), **shared)
    assert policy["requested_default"] == "large" and marks(policy)["large"] == {"starts_off": True}
    _, policy = resolve(root, written(models=[row("small", starts_off=True)]), **shared)
    assert policy["requested_default"] == "small" and marks(policy)["small"] == {"starts_off": True}


@pytest.mark.parametrize("written_as", ["2026-12-01", "'2026-12-01'"])
def test_the_day_of_a_price_is_kept_as_text_in_deerflows_field(root, written_as):
    text = f"format: 2\nmodels:\n  - {{name: small, display_name: Small, model_provider: relay, model: small, api_key: $RELAY_KEY, pricing: {{currency: EUR, input_per_million: 1, listed: {written_as}}}}}\n"
    (root / "models/models.yaml").write_text(text, encoding="utf-8")
    active, _ = resolve(root)
    assert active[0]["pricing"] == {"currency": "EUR", "input_per_million": 1, "listed": "2026-12-01"}


def test_the_lists_order_is_kept_beside_the_default_that_goes_first(root):
    models = [row("small", good_for="most_work"), row("large"), row("other")]
    active, policy = resolve(root, models=models, default="other")
    assert [entry["name"] for entry in active] == ["other", "small", "large"]
    assert policy["order"] == ["small", "large", "other"]


def test_a_list_without_the_fields_is_reported_as_before(tmp_path):
    provider(tmp_path, "relay", "small", "large")
    active, policy = resolve(tmp_path, models=[row("small"), row("large")], default="large")
    assert [entry["name"] for entry in active] == ["large", "small"]
    assert not {"order", "included"} & policy.keys()
    assert set(policy["rows"][0]) == {"name", "provider", "setting", "available", "source", "action"}


def test_a_file_of_the_earlier_form_is_left_as_it_is(root):
    customer = {"models": [{"name": "small", "use": "langchain_openai:ChatOpenAI", "base_url": "https://relay.test/v1", "model": "small", "starts_off": True}]}
    _, policy = resolve(root, customer)
    assert marks(policy) == {"small": {}}


def test_a_model_providers_model_takes_a_heading_strictly(root):
    models = load_providers(root).providers["relay"].models
    assert [model.good_for for model in models] == [None, "harder_work"]
    provider(root, "relay", {"id": "large", "name": "Large", "entry": {}, "good_for": "marker"})
    catalog = load_providers(root)
    assert "relay" not in catalog.providers and "marker" not in "".join(catalog.problems)


def test_the_descriptive_keys_stay_out_of_requests(lists, stand_in):  # noqa: F811
    """Also where a file of the earlier form leaves them on the row: what the provider is sent stays the same."""
    from deerflow.agents.assembly_descriptor import _MODEL_METADATA_FIELDS

    def sent(**fields) -> dict:
        document = yaml.safe_load(CONFIG)
        document["models"][0].update(fields)
        lists.path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
        reset_app_config()
        stand_in.seen.clear()
        assert ask(agent("large")) == ANSWER
        (request,) = stand_in.seen
        return request.body

    pricing = {"currency": "EUR", "input_per_million": 1, "listed": "2026-12-01"}
    assert sent() == sent(pricing=pricing, starts_off=False, good_for="most_work")
    assert {"pricing", "starts_off", "good_for"} <= _MODEL_METADATA_FIELDS


def test_marks_undo_no_approval_of_a_skill(root):
    from deerflow.config.app_config import AppConfig
    from deerflow.skills.mutations.scanner import CandidateScanner

    def version(**fields):
        active, policy = resolve(root, models=[row("small"), row("large", **fields)])
        config = AppConfig.model_validate({"sandbox": {"use": "test"}, "models": active, "model_policy": policy})
        return CandidateScanner._policy(config)

    assert version() == version(starts_off=True, good_for="harder_work")
    assert len(version()) == len(hashlib.sha256().hexdigest())

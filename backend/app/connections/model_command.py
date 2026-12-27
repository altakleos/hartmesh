"""Inspect the running model order or preview a customer file without applying it."""

import asyncio
import os
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import yaml
from sqlalchemy import inspect, select

from app.gateway.provider_keys import company
from app.gateway.provider_keys.cipher import PREVIOUS_WRAPPING_KEY_ENV, WRAPPING_KEY_ENV, ProviderKeyCipher, WrappingKeyInvalid
from app.gateway.provider_keys.profile import ProfileRenderer, RenderRefused
from app.gateway.provider_keys.service import CONFIG_PATH_ENV, EFFECTIVE_CONFIG_NAME, ProviderKeyService
from deerflow.config.company_keys import ROW_REF, KeyRef, _requested_default
from deerflow.config.managed_models import NO_KEY, ManagedModelStore
from deerflow.config.model_lists import provider_stamp, unread_fallbacks
from deerflow.config.model_provider_catalog import load_providers
from deerflow.persistence.company_models import CompanyKey, CompanyModelEvent, CompanyModelKey, CompanyMovedModel
from deerflow.persistence.provider_keys import ProviderKeyRow


class CommandFault(ValueError):
    """Fixed diagnostic safe for the terminal."""


def _company_keys_allowed(policy):
    """Whether the lists take company keys; where they do not, the provider keeps the model keys."""
    return policy["mode"] != "earlier form" and (policy.get("company_keys") or {}).get("allowed", True)


def describe(policy, carried=None):
    """The policy's lines; *carried* is the rows each setting's readable company keys carry, by name."""
    carried = (carried or {}) if _company_keys_allowed(policy) else {}
    lines = [policy["mode"], "default: " + str(policy["default"] or "none")]
    requested = policy.get("requested_default")
    if requested and requested != policy["default"]:
        row = next((r for r in policy["rows"] if r["name"] == requested), None)
        why = f" ({row['setting']} is not set)" if row and row["setting"] and not row["available"] else ""
        lines.append(f"the lists' default {requested} is left out{why}; " + (f"{policy['default']} is the default in its place" if policy["default"] else "no model is the default in its place"))
    # Only where the customer file leaves the model keys to the provider; elsewhere
    # a key saved under Provider keys is one of the company's keys.
    if policy["customer"] and not _company_keys_allowed(policy):
        lines.append("Provider keys: changes unavailable while the customer file is installed")
    for row in policy["rows"]:
        setting = row["setting"]
        if setting is None:
            state = "no setting"
        elif row["available"]:
            state = f"{setting} set"
        elif row["name"] in carried.get(setting, ()):
            # Saved under Provider keys, or moved from there, with this row: it answers through it.
            state = f"{setting} is one of the company's keys"
        elif setting in carried:
            # A row a later release added: the key moved with the rows of its day.
            # (Empty where the customer file leaves the keys to the provider.)
            state = f"not served: the company's key for {setting} does not include this row; review the selected models in AI models"
        else:
            state = f"left out: {setting} is not set"
        lines.append(f"{row['name']} ({row['source']} {row['action']}) {state}")
    lines.extend(unread_fallbacks(name) for name in policy.get("unread_fallbacks", ()))
    for entry in policy["providers"]:
        name, recognised = entry["id"], entry["limit"]
        lines.append(f"{name}: " + ("limit recognised" if recognised else "limit not recognised"))
    for state, pair in policy["try_again"].items():
        lines.append(state + ": " + ", ".join(f"{key} {v} min ({policy['sources'][state][key]})" for key, v in pair.items()))
    return lines


def reach(provider, key):
    """Every identifier the key lists, through the listing an administrator's key check uses.

    That listing follows every page and drops Google's ``models/`` prefix,
    so each printed identifier can be pasted into a row's ``model``.
    """
    from app.gateway.provider_keys.discovery import Destination, ProbeError, address

    try:
        return sorted(asyncio.run(Destination(provider, address(provider.address)).discover(key)))
    except ProbeError as exc:
        raise CommandFault("listing failed: " + str(exc)) from None


def _apply_saved_keys(profile, env, setting=None):
    # A separate CLI process inherits only the deployment seeds. Reproduce
    # startup precedence on a private copy, including unreadable overrides.
    from app.connections.cli import _load_service

    names = {p.variable for p in profile.providers if setting is None or p.variable == setting}
    if not names:
        return
    service = _load_service()
    try:
        with service.store.transaction() as session:
            query = select(ProviderKeyRow.variable, ProviderKeyRow.ciphertext).where(ProviderKeyRow.variable.in_(names))
            stored = dict(session.execute(query).all())
    finally:
        service.close()
    keys = ProviderKeyService(renderer=profile, repository=None, environ=env)
    for name, value in keys.read_settings(stored).items():
        if value:
            env[name] = value
        else:
            env.pop(name, None)


def _company_settings():
    """The keys saved under Provider keys, or moved from there, that can be read.

    Returns, per setting, a mapping of provider to key, and the names of the
    rows those keys carry (not those switched off).
    """
    from app.connections.cli import _load_service

    wrapper = company.cipher()
    keys, rows = {}, {}
    service = _load_service()
    try:
        with service.store.transaction() as session:
            query = select(CompanyModelKey).where(CompanyModelKey.setting.is_not(None)).order_by(CompanyModelKey.sequence)
            for row in session.scalars(query):
                opened = company.read_key(row, wrapper)
                if opened is not None and row.provider is not None:
                    keys.setdefault(row.setting, {}).setdefault(row.provider, opened.key)
                    rows.setdefault(row.setting, set()).update(model["name"] for model in row.models if "name" in model and not model.get("off"))
    finally:
        service.close()
    return keys, rows


BACKUPS = (
    "This installation no longer keeps what the move took in the form the earlier release stored it in; the copy taken before the upgrade does. Restoring that copy is how to return to the earlier release, and it loses the keys added since."
)


def _saved_records(store):
    """The saved-models file's entries; None when it cannot be read."""
    try:
        return store.list()
    except ValueError:
        return None


def _company_report(profile, pack):
    """The ``company_keys`` lines; *pack* is the running configuration's product pack path."""
    from app.connections.cli import _load_service
    from app.gateway.provider_keys.move import MOVED, NO_SECRET, SHUT, shut, unmoved, unopened, waiting_reason

    lines = []
    wrapper = company.cipher()
    providers = company.pack_providers(pack)
    if problem := company.secret_problem(wrapper):
        lines.append(problem)
    model_settings = {p.variable for p in profile.providers if p.kind == "models"}
    store = ManagedModelStore()
    on_disk = store.path.exists()
    records = _saved_records(store) if on_disk else []
    stuck: list[str] = []
    service = _load_service()
    try:
        with service.store.transaction() as session:
            company_rows = list(session.scalars(select(CompanyKey).order_by(CompanyKey.sequence)))
            closed_settings, closed_places = shut(company_rows, wrapper)
            rows = [row for row in company_rows if isinstance(row, CompanyModelKey)]
            for row in rows:
                where = (row.provider or row.address) + (f" ({row.setting})" if row.setting else "")
                if company.address_changed(row, providers):
                    lines.append(f"{where}: address moved. Replace this key to use the new endpoint.")
                opened = company.read_key(row, wrapper) if wrapper is not None else None
                if row.unreadable or (wrapper is not None and opened is None):
                    lines.append(f"{where}: the current secret does not open it; give the secret it was sealed under as {PREVIOUS_WRAPPING_KEY_ENV}, remove it, or add the key again")
                elif opened is not None and opened.key == NO_KEY:
                    # A custom model saved with no key: there are no characters to show.
                    lines.append(f"{where}: no key")
                else:
                    lines.append(where + (f" ending in {row.last_four}" if row.last_four else ""))
            moved = session.execute(select(CompanyModelEvent.sequence).where(CompanyModelEvent.action == MOVED).limit(1)).first() is not None
            query = select(ProviderKeyRow.variable, ProviderKeyRow.ciphertext, ProviderKeyRow.changed_at, ProviderKeyRow.changed_by)
            stored = {variable: SimpleNamespace(ciphertext=ciphertext, changed_at=changed_at, changed_by=changed_by) for variable, ciphertext, changed_at, changed_by in session.execute(query)}
            # The record of moved models comes with this release's first start: before it, none is moved.
            recorded = set()
            if inspect(session.connection()).has_table(CompanyMovedModel.__tablename__):
                recorded = {(name, revision) for name, revision in session.execute(select(CompanyMovedModel.name, CompanyMovedModel.revision))}
            left = []
            if on_disk or any(variable in model_settings for variable in stored):
                # Only where something is left: the catalogue and the render are read for it alone.
                if records and wrapper is not None:
                    try:
                        sealed = ProviderKeyCipher.from_environ(os.environ)
                    except WrappingKeyInvalid:
                        sealed = None
                    stuck = unopened(sealed, {variable: row.ciphertext for variable, row in stored.items()}, closed_settings) if sealed is not None else []
                left = unmoved(profile, dict(os.environ), stored, providers, rows, wrapper, records, recorded, bool(stuck or closed_places))
    finally:
        service.close()
    lines.extend(f"Not moved: {what}: {reason}." for what, reason in left)
    if any(reason == SHUT for _, reason in left):
        lines.append(waiting_reason(stuck, closed_places))
    if any(reason == NO_SECRET and what.startswith("saved model") for what, reason in left):
        lines.append("Until then the saved-models file still serves its models.")
    if on_disk and records is not None and not any(what.startswith("saved model") for what, _ in left):
        lines.append("The saved-models file is still on disk and is no longer served. The next Gateway start removes it; if it cannot, its log says why.")
    if moved:
        lines.append(BACKUPS)
    return lines


# What a state is called where an operator reads it.
STATE_WORDS = {"at_limit": "at its limit", "refused": "refused", "not_answering": "not answering", "gone": "no longer offered"}
NO_ANSWER = "no model can answer"
NONE_ON = "every model is off: people's messages have no model to go to"
# A state or note of a key that only rows switched off are asked through.
NOT_IN_USE = "; not in use: every model it serves is switched off"
# Where the default in force comes from (``model_choices.DefaultSource``).
DEFAULT_WORDS = {"administrator": "chosen by {by} on {day}", "lists": "named by the model lists", "upgrade": "kept at startup on {day}", "first": "the first model switched on"}


def _day(moment):
    return (moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)).date().isoformat()


def _stored_choices(session):
    """The stored choices and the latest of them; nothing before this release's first start made the tables."""
    from app.gateway.provider_keys.model_choices import latest_now, read_now
    from deerflow.config.model_choices import NO_CHOICES
    from deerflow.persistence.model_choices import ModelChoiceEvent, ModelDefaultChoice, ModelRowSwitch

    tables = inspect(session.connection())
    if not all(tables.has_table(table.__tablename__) for table in (ModelRowSwitch, ModelDefaultChoice, ModelChoiceEvent)):
        return NO_CHOICES, []
    return read_now(session), latest_now(session)


def _choices_lines(merged, events, waits=None):
    """The ``choices`` lines: the default in force and where it comes from, each row on or off, the latest choices.

    *waits* says what keeps the earlier release's default from being recorded; None once it is.
    """
    from app.gateway.provider_keys.model_choices import MOVED_BY

    facts = merged.default_facts()
    if facts is None:
        lines = [NONE_ON]
    else:
        words = DEFAULT_WORDS[facts.source].format(by=facts.by or "nobody", day=_day(facts.at) if facts.at else "")
        lines = [f"default in force: {facts.name}, {words}"]
    if waits:
        lines.append(f"earlier release's default: waiting, {waits}")
    requested = _requested_default(merged)
    for info in merged.row_infos():
        if info.starts_off:
            lines.append(f"{info.name}: off, the model list starts it switched off")
        elif info.on and info.marked:
            if info.will_start_off:
                why = "which acts only once the pages about it are open"
            else:
                why = "which a default ignores" if info.name == requested else "but it is set up here"
            lines.append(f"{info.name}: on; the model list starts it switched off, {why}")
        elif info.on:
            lines.append(f"{info.name}: on")
        elif info.off.by_id == MOVED_BY:
            lines.append(f"{info.name}: off, as it was in the earlier release it moved from ({_day(info.off.at)})")
        else:
            lines.append(f"{info.name}: off, switched off by {info.off.by} on {_day(info.off.at)}")
    latest = [f"{_day(event.at)} {event.action}" + (f" {event.name}" if event.name else "") + f" by {event.actor or event.actor_id}" for event in events]
    return lines, latest


def _states_report(running, policy):
    """The ``states`` lines (who, which kind, since when), the ``failing`` reasons, and the ``choices`` lines with the latest choices.

    A setting's own key used up or turned away is a reason; so is a list in
    which no row is able to answer for any cause, found by merging the rows
    the Gateway runs with the stored company keys, states and choices. An
    empty ``rows()`` gets its own first line, whatever emptied it. A state or
    note of a key that only rows switched off are asked through is said to be
    not in use, and is no reason.
    """
    from app.connections.cli import _load_service
    from app.gateway.provider_keys.key_states import COMPANY, NOTE_WORDS, read_notes, read_states
    from app.gateway.provider_keys.model_choices import upgrade_waits_now
    from app.gateway.provider_keys.search_service import operator_report
    from deerflow.config.app_config import AppConfig
    from deerflow.config.company_keys import Held, merge
    from deerflow.config.key_states import NO_STATES
    from deerflow.config.model_choices import Choices, RowSwitch
    from deerflow.config.search_catalog import load_searches
    from deerflow.persistence.model_key_states import ModelKeyNote, ModelKeyState

    pack = running.get("product_pack") or {}
    providers = load_providers(pack.get("path")).providers
    searches = load_searches(pack.get("path"), verification=pack.get("model_verification") is True)
    wrapper = company.cipher()
    service = _load_service()
    try:
        with service.store.transaction() as session:
            # Before this release's first start the tables are not there: no state, nothing moved.
            tables = inspect(session.connection())
            states, unsealed = read_states(session) if tables.has_table(ModelKeyState.__tablename__) else (NO_STATES, frozenset())
            fields = ("key_kind", "key_ref", "provider", "began_at", "status", "code")
            notes = [SimpleNamespace(**{name: getattr(row, name) for name in fields}) for row in read_notes(session)] if tables.has_table(ModelKeyNote.__tablename__) else []
            rows = list(session.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence)))
            keys = company._held(rows, wrapper, providers, warn=False) if _company_keys_allowed(policy) else []
            endings = {row.id: row.last_four for row in rows}
            moved = set()
            if tables.has_table(CompanyMovedModel.__tablename__):
                moved = {tuple(record) for record in session.execute(select(CompanyMovedModel.name, CompanyMovedModel.revision))}
            choices, events = _stored_choices(session)
            waits = upgrade_waits_now(session, providers)
            # Keep both inventories on one read-only database snapshot. The
            # command runs in a separate process from the Gateway.
            search_lines, search_failures = operator_report(session, running, dict(os.environ), searches)
    finally:
        service.close()

    merged = error = None
    serves = {}
    try:
        config = AppConfig.model_validate(
            {
                "models": running.get("models") or [],
                "model_policy": policy,
                "product_pack": running.get("product_pack"),
                "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
            }
        )
        merged = merge(config, Held(tuple(keys), providers, -1), states, choices)
        infos = merged.row_infos()
        if any(not info.on for info in infos):
            # Which rows each key and model is asked for, with every row on.
            everything = Choices({info.name: RowSwitch(info.name, False, "", "", datetime.now(UTC), info.identity, info.listed) for info in infos})
            every = merge(config, Held(tuple(keys), providers, -1), states, everything)
            for model in every.models:
                for subject in ((every.key_ref_of(model.name), None), (every.key_ref_of(model.name), every.model_id_of(model.name))):
                    serves.setdefault(subject, set()).add(every.row_of(model.name))
    except Exception as exc:  # noqa: BLE001 - the states are still reported; the type alone, as text could quote a key
        error = exc

    def unused(subject):
        reached = serves.get(subject)
        return bool(reached) and reached <= {info.name for info in merged.row_infos() if not info.on}

    lines, failing = [], []
    for state in states.by_subject.values():
        if state.key.kind == "company":
            ending = endings.get(state.key.ref)
            who = COMPANY + (f" ending in {ending}" if ending else "")
        elif state.key.ref.startswith(ROW_REF):
            # A key no setting names: people know it by its model.
            who = f"the key of {state.key.ref.removeprefix(ROW_REF)}"
        else:
            who = state.key.ref
        line = f"{who}{f' ({state.model})' if state.model else ''} at {state.provider or 'an unknown model provider'}: {STATE_WORDS[state.kind]} since {state.began_at.isoformat()}"
        if state.subject in unsealed:
            if wrapper is None:
                line += f"; written while {WRAPPING_KEY_ENV} was not set, so it does not survive a Gateway restart"
            else:
                line += "; its key could not be read when it was written, so it does not survive a Gateway restart"
        idle = unused(state.subject)
        lines.append(line + (NOT_IN_USE if idle else ""))
        if state.key.kind == "provider" and state.model is None and not idle:
            failing.append(f"{who} is {STATE_WORDS[state.kind]}")
    for note in notes:
        # Notes set nothing aside; they give the operator what a new sign would be written from.
        if note.key_kind == "company":
            ending = endings.get(note.key_ref)
            who = COMPANY + (f" ending in {ending}" if ending else "")
        elif note.key_ref.startswith(ROW_REF):
            who = f"the key of {note.key_ref.removeprefix(ROW_REF)}"
        else:
            who = note.key_ref
        found = f"HTTP {note.status if note.status is not None else 'none'}, code {note.code or 'none'}"
        began = note.began_at if note.began_at.tzinfo is not None else note.began_at.replace(tzinfo=UTC)
        idle = unused((KeyRef(note.key_kind, note.key_ref), None))
        lines.append(f"{who} at {note.provider or 'an unknown model provider'}: {NOTE_WORDS} since {began.isoformat()} ({found})" + (NOT_IN_USE if idle else ""))
        if note.key_kind == "provider" and not idle:
            failing.append(f"{who} {NOTE_WORDS} ({found})")

    if merged is None:
        failing.append(f"the models could not be checked ({type(error).__name__})")
        return lines, failing + search_failures, {"choices": [], "choice_events": [], "web_search": search_lines}
    chosen, latest = _choices_lines(merged, events, waits)
    answering = any(merged.answers(row.name) for row in merged.rows())
    if not answering:
        # A saved model a previous release kept in its file, not moved yet, answers with its own key.
        names = {row.name for row in merged.rows()}
        try:
            kept = [model for model in ManagedModelStore().list() if model.enabled and model.name not in names and model.name not in choices.off() and (model.name, model.revision) not in moved]
        except ValueError:
            kept = []
        answering = any(states.by_subject.get((KeyRef("provider", f"{ROW_REF}{model.name}"), None)) is None for model in kept)
    if not answering:
        failing.append(NO_ANSWER)
    return lines, failing + search_failures, {"choices": chosen, "choice_events": latest, "web_search": search_lines}


def _company_key_id(setting, provider_id, wrapper):
    """The id of the company's key saved for *setting* at *provider_id* that ``_company_settings`` reads first."""
    from app.connections.cli import _load_service

    service = _load_service()
    try:
        with service.store.transaction() as session:
            query = select(CompanyModelKey).where((CompanyModelKey.setting == setting) & (CompanyModelKey.provider == provider_id)).order_by(CompanyModelKey.sequence)
            for row in session.scalars(query):
                if company.read_key(row, wrapper) is not None:
                    return row.id
    finally:
        service.close()
    return None


def check_setting(running, policy, setting, keys):
    """``models check``: probe each key ``models reach`` would use, through the earliest row that key serves.

    *keys* maps each model provider to its key and whether that key is a
    company key. The probes draw on the per-minute budget the administrators'
    route uses. On success the key-wide entry, and the entry of the probed
    model through that key, are closed (``by: operator``); a failure is only
    reported. The Gateway picks the write up when it admits its next run.
    The output never contains a key or provider text.
    """
    import time

    from app.connections.cli import _load_service
    from app.gateway.provider_keys import model_checks
    from app.gateway.provider_keys.key_states import end_note_now, end_now
    from app.gateway.provider_keys.probe import _ConfigWithOneModel, with_key
    from deerflow.config.app_config import AppConfig
    from deerflow.config.key_states import CheckTarget
    from deerflow.config.model_config import ModelConfig

    wrapper = company.cipher()
    base = AppConfig.model_validate(
        {
            "models": running.get("models") or [],
            "model_policy": policy,
            "product_pack": running.get("product_pack"),
            "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
        }
    )
    entries = {entry.get("name"): entry for entry in running.get("models") or []}
    targets = {}
    for pid, (key, is_company) in keys.items():
        row = next((r for r in policy["rows"] if r["setting"] == setting and r["provider"] == pid and r["name"] in entries), None)
        if row is None:
            raise CommandFault("no available setting for this list")
        entry = ModelConfig(**{**with_key(entries[row["name"]], setting, key), "api_key": key})
        subject = KeyRef("company", _company_key_id(setting, pid, wrapper)) if is_company else KeyRef("provider", setting)
        if subject.ref is None:
            raise CommandFault("no available setting for this list")
        targets[pid] = (CheckTarget(key=subject, model=entry.model, entry=entry.name, row=row["name"], purpose="asked", config=_ConfigWithOneModel(base, entry)), key)

    service = _load_service()
    try:
        with service.store.transaction(write=True) as session:
            for _ in targets:
                company.reserve_check_now(session, time.time())
    except company.Conflict:
        raise CommandFault("too many checks; try again in a minute") from None
    finally:
        service.close()

    results, failing = {}, []
    for pid, (target, key) in targets.items():
        outcome = asyncio.run(model_checks.send(target, key=key))
        who = setting if target.key.kind == "provider" else f"{COMPANY_WORDS} for {setting}"
        ended = []
        if outcome.works:
            service = _load_service()
            try:
                with service.store.transaction(write=True) as session:
                    ended = [state for model in (None, target.model) if (state := end_now(session, target.key, model=model, by="operator", at=outcome.at)) is not None]
                    end_note_now(session, target.key)
            finally:
                service.close()
            said = f"{who} works" + ("; what it was in has ended" if ended else "")
        else:
            said = f"checked at {outcome.at.isoformat()}: {who} {_failed_words(outcome, _held_kinds(target))}"
            failing.append(said)
        results[pid] = {
            "said": said,
            "works": outcome.works,
            "kind": outcome.kind,
            "at": outcome.at.isoformat(),
            "status": outcome.status,
            "code": outcome.code,
            "ended": [STATE_WORDS[state.kind] for state in ended],
        }
    return {"check": results, "failing": failing}


COMPANY_WORDS = "the company's key"


def _held_kinds(target):
    """The kinds held now for the checked key, and for the checked model through it."""
    from app.connections.cli import _load_service
    from app.gateway.provider_keys.key_states import read_states
    from deerflow.persistence.model_key_states import ModelKeyState

    service = _load_service()
    try:
        with service.store.transaction() as session:
            if not inspect(session.connection()).has_table(ModelKeyState.__tablename__):
                return set()
            states, _ = read_states(session)
    finally:
        service.close()
    return {state.kind for subject in ((target.key, None), (target.key, target.model)) if (state := states.by_subject.get(subject)) is not None}


def _failed_words(outcome, held):
    """What a failed check found, in an operator's words: "still" only for the kind already held."""
    from app.gateway.provider_keys import model_checks

    if outcome.kind is not None:
        words = STATE_WORDS[outcome.kind]
        return f"is still {words}" if outcome.kind in held else f"is {words}"
    found = f"HTTP {outcome.status if outcome.status is not None else 'none'}, code {outcome.code or 'none'}"
    if model_checks.sent_nothing(outcome):
        return f"could not be checked ({found})"
    if outcome.refused:
        return f"was refused, with no reason the model provider's signs give ({found})"
    return f"did not answer the check ({found})"


def inspect_models(options):
    profile = ProfileRenderer.from_environ(os.environ)
    if not profile:
        raise CommandFault("no deployment profile")
    path = Path(os.environ[CONFIG_PATH_ENV])
    running = _in_use(path)
    policy = running["model_policy"]
    keys, carried = _company_settings()
    if options.action:
        setting = options.setting
        if not setting or options.check:
            raise CommandFault(f"expected models {options.action} SETTING")
        # The company's key saved for this setting answers first, as it does for the rows.
        companys = keys.get(setting, {}) if _company_keys_allowed(policy) else {}
        matches = {r["provider"] for r in policy["rows"] if r["setting"] == setting and (r["available"] or r["provider"] in companys)}
        providers = load_providers((running.get("product_pack") or {}).get("path")).providers
        stamps = {p["id"]: p["stamp"] for p in policy["providers"]}
        if not matches or any(pid not in providers or provider_stamp(providers[pid]) != stamps.get(pid) or setting not in providers[pid].key.settings for pid in matches):
            raise CommandFault("no available setting for this list")
        env = dict(os.environ)
        if policy["mode"] != "earlier form":
            _apply_saved_keys(profile, env, setting)
        keys = {pid: companys.get(pid) or env.get(setting) for pid in matches}
        if not all(keys.values()):
            raise CommandFault("no available setting for this list")
        if options.action == "check":
            return check_setting(running, policy, setting, {pid: (keys[pid], pid in companys) for pid in sorted(matches)})
        return {"models": {pid: reach(providers[pid], keys[pid]) for pid in sorted(matches)}}
    if options.setting:
        raise CommandFault("invalid arguments")
    report = {"running": describe(policy, carried)}
    if not options.check and (unreadable := _unreadable_lists(profile, running)):
        report["running"].append(unreadable)
    if options.check:
        try:
            env = dict(os.environ, HARTMESH_MODELS_FILE=str(options.check))
            if profile.pin_model_inputs(env):
                _apply_saved_keys(profile, env)
            candidate = profile.render(env)
        except RenderRefused as exc:
            raise CommandFault(str(exc)) from None
        candidate = yaml.safe_load(candidate)
        report["candidate"] = describe(candidate["model_policy"], carried)
        report["warnings"] = _candidate_warnings(running, candidate)
        report.update(_recipients(candidate, would=True))
    if not options.check:
        report["company_keys"] = _company_report(profile, (running.get("product_pack") or {}).get("path"))
        report["states"], report["failing"], chosen = _states_report(running, policy)
        report.update(chosen)
        report.update(_recipients(running))
    return report


def _unreadable_lists(profile, running):
    """The line for model lists on disk that a start would now refuse, naming the command that names the fault; or None.

    The exit status stays as it was: the running models still answer.
    """
    env = dict(os.environ)
    if not profile.lists_refused(env):
        return None
    listed = profile.operator_models_file(env)
    command = f"cn models --check {listed}" if listed else f"cn pack --candidate {(running.get('product_pack') or {}).get('path')}"
    return f"the model list on disk cannot be read, so a Gateway start would refuse it; `{command}` names the file and field"


def _in_use(path: Path) -> dict:
    """The configuration this installation runs on: *path*, or what was rendered from it."""
    effective = path.with_name(EFFECTIVE_CONFIG_NAME)
    return yaml.safe_load((effective if effective.exists() else path).read_text(encoding="utf-8"))


def inspect_pack(directory):
    """What *directory*, used as this installation's pack, would say of its models: lines, and why its list is refused (or None).

    The template is rendered with that pack, the customer's own file and the
    settings and keys of today, as the Gateway would at its next start.
    """
    profile = ProfileRenderer.from_environ(os.environ)
    if not profile:
        return {}, None
    env = dict(os.environ)
    try:
        profile = profile.with_pack(directory)
        if profile.pin_model_inputs(env):
            _apply_saved_keys(profile, env)
        document = yaml.safe_load(profile.render(env))
    except RenderRefused as exc:
        return {}, str(exc)
    return _recipients(document, would=True), None


def _recipients(document, *, would=False):
    """Where each model's text goes, what the marks switch off, and what is missing of the companies (``model_recipients``)."""
    from app.connections import model_recipients
    from app.connections.cli import _load_service
    from deerflow.config import where_text_goes
    from deerflow.config.app_config import AppConfig

    catalog = load_providers((document.get("product_pack") or {}).get("path"))
    # While the pages are closed, a pack and lists that say nothing of it are reported as before.
    told = where_text_goes.WHERE_TEXT_GOES_READY or bool(catalog.recipients)
    service = _load_service()
    try:
        # The store of custom agents and the memory are the installation's own, which a pack or a list does not change.
        installed = AppConfig.from_file()
        with service.store.transaction() as session:
            merged, _ = _merged(document, catalog.providers, session, memory=installed.memory)
            if not told and not any(info.marked or info.good_for for info in merged.row_infos()):
                return {}
            # Counted only for models a mark touches.
            touched = {info.name for info in merged.row_infos() if info.starts_off or info.will_start_off}
            use = model_recipients.read_use(session, installed) if touched else model_recipients.Use(None, None)
            kept = touched & use.chosen if would else frozenset()
            if kept:
                # The next start writes these down as on (``model_choices._keep_marked``).
                merged, _ = _merged(document, catalog.providers, session, kept=kept, memory=installed.memory)
            was = _merged(_in_use(Path(os.environ[CONFIG_PATH_ENV])), catalog.providers, session)[0].default_row() if would and touched else None
    except Exception as exc:  # noqa: BLE001 - the rest is still reported; the type alone, as text could quote a key
        if not told:
            return {}
        return {"where_text_goes": [f"where text goes could not be worked out ({type(exc).__name__})"], "marks": [], "companies": []}
    finally:
        service.close()
    return model_recipients.report(merged, catalog, use, would=would, kept=kept, was=was)


def _merged(document, providers, session, *, kept=(), **settings):
    """*document*'s rows merged with the stored company keys and choices, as the Gateway would merge them; and the choices.

    *kept*: models that count as switched on.
    """
    from deerflow.config.app_config import AppConfig
    from deerflow.config.company_keys import Held, merge
    from deerflow.config.key_states import NO_STATES
    from deerflow.config.model_choices import RowSwitch

    policy = document["model_policy"]
    choices, _ = _stored_choices(session)
    if kept:
        choices = replace(choices, switches={**choices.switches, **{name: RowSwitch(name, False, "", "", datetime.now(UTC)) for name in kept}})
    rows = list(session.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence))) if inspect(session.connection()).has_table(CompanyModelKey.__tablename__) else []
    keys = company._held(rows, company.cipher(), providers, warn=False) if _company_keys_allowed(policy) else []
    config = AppConfig.model_validate({"models": document.get("models") or [], "model_policy": policy, "product_pack": document.get("product_pack"), "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, **settings})
    return merge(config, Held(tuple(keys), providers, -1), NO_STATES, choices), choices


def _candidate_warnings(running, candidate):
    """What the stored choices would meet under a candidate file: every row off, or the chosen default left out.

    The candidate's rows are merged with the stored company keys and
    switches, as the Gateway would merge them after the file is installed.
    """
    from app.connections.cli import _load_service

    providers = load_providers((running.get("product_pack") or {}).get("path")).providers
    service = _load_service()
    try:
        with service.store.transaction() as session:
            merged, choices = _merged({**candidate, "product_pack": running.get("product_pack")}, providers, session)
    finally:
        service.close()
    warnings = []
    if not merged.rows():
        warnings.append("with this file and today's switches, every model would be off")
    from deerflow.config.model_choices import chosen_row

    chosen = choices.default
    if chosen is not None and not chosen.kept and chosen_row(chosen, [info.row() for info in merged.row_infos()]) is None:
        warnings.append(f"this file leaves out {chosen.name}, the default {chosen.by} chose; another model would be the default")
    return warnings

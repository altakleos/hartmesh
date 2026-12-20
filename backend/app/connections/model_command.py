"""Inspect the running model order or preview a customer file without applying it."""

import asyncio
import os
from pathlib import Path

import yaml
from sqlalchemy import select

from app.gateway.provider_keys import company
from app.gateway.provider_keys.profile import ProfileRenderer, RenderRefused
from app.gateway.provider_keys.service import CONFIG_PATH_ENV, EFFECTIVE_CONFIG_NAME, ProviderKeyService
from deerflow.config.model_lists import provider_stamp
from deerflow.config.model_provider_catalog import load_providers
from deerflow.persistence.company_models import CompanyModelKey
from deerflow.persistence.provider_keys import ProviderKeyRow


class CommandFault(ValueError):
    """Fixed diagnostic safe for the terminal."""


def describe(policy):
    lines = [policy["mode"], "default: " + str(policy["default"] or "none")]
    requested = policy.get("requested_default")
    if requested and requested != policy["default"]:
        row = next((r for r in policy["rows"] if r["name"] == requested), None)
        why = f" ({row['setting']} is not set)" if row and row["setting"] and not row["available"] else ""
        lines.append(f"the lists' default {requested} is left out{why}; " + (f"{policy['default']} is the default in its place" if policy["default"] else "no model is the default in its place"))
    if policy["customer"]:
        lines.append("Provider keys: changes unavailable while the customer file is installed")
    for row in policy["rows"]:
        setting = row["setting"]
        state = "no setting" if setting is None else f"{setting} set" if row["available"] else f"left out: {setting} is not set"
        lines.append(f"{row['name']} ({row['source']} {row['action']}) {state}")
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


def _company_report():
    from app.connections.cli import _load_service

    lines = []
    if problem := company.secret_problem(company.cipher()):
        lines.append(problem)
    service = _load_service()
    try:
        with service.store.transaction() as session:
            query = select(CompanyModelKey.provider, CompanyModelKey.address, CompanyModelKey.last_four).order_by(CompanyModelKey.sequence)
            for provider, address, suffix in session.execute(query):
                lines.append((provider or address) + (f" ending in {suffix}" if suffix else ""))
    finally:
        service.close()
    return lines


def inspect_models(options):
    profile = ProfileRenderer.from_environ(os.environ)
    if not profile:
        raise CommandFault("no deployment profile")
    path = Path(os.environ[CONFIG_PATH_ENV])
    effective = path.with_name(EFFECTIVE_CONFIG_NAME)
    running = yaml.safe_load((effective if effective.exists() else path).read_text(encoding="utf-8"))
    policy = running["model_policy"]
    if options.action:
        setting = options.setting
        if not setting or options.check:
            raise CommandFault("expected models reach SETTING")
        matches = {r["provider"] for r in policy["rows"] if r["setting"] == setting and r["available"]}
        providers = load_providers((running.get("product_pack") or {}).get("path")).providers
        stamps = {p["id"]: p["stamp"] for p in policy["providers"]}
        if not matches or any(pid not in providers or provider_stamp(providers[pid]) != stamps.get(pid) or setting not in providers[pid].key.settings for pid in matches):
            raise CommandFault("no available setting for this list")
        env = dict(os.environ)
        if policy["mode"] != "earlier form":
            _apply_saved_keys(profile, env, setting)
        key = env.get(setting)
        if not key:
            raise CommandFault("no available setting for this list")
        return {"models": {pid: reach(providers[pid], key) for pid in sorted(matches)}}
    if options.setting:
        raise CommandFault("invalid arguments")
    report = {"running": describe(policy)}
    if options.check:
        try:
            env = dict(os.environ, HARTMESH_MODELS_FILE=str(options.check))
            if profile.pin_model_inputs(env):
                _apply_saved_keys(profile, env)
            candidate = profile.render(env)
        except RenderRefused as exc:
            raise CommandFault(str(exc)) from None
        report["candidate"] = describe(yaml.safe_load(candidate)["model_policy"])
    if not options.check:
        report["company_keys"] = _company_report()
    return report

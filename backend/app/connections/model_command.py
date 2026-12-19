"""Inspect the running model order or preview a customer file without applying it."""

import json
import os
from pathlib import Path

import httpx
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
    mode = provider.listing.key_in
    headers = {"Accept-Encoding": "identity"}
    if mode == "bearer":
        headers["Authorization"] = "Bearer " + key
    else:
        headers[mode] = key
        if mode == "x-api-key":
            headers["anthropic-version"] = "2023-06-01"
    group, item = provider.listing.ids.split("[].")
    url = provider.address.rstrip("/") + provider.listing.path
    with httpx.Client(follow_redirects=False, timeout=15) as client, client.stream("GET", url, headers=headers) as response:
        if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
            raise CommandFault("listing failed")
        body = bytearray()
        for chunk in response.iter_bytes():
            body.extend(chunk)
            if len(body) > 1024 * 1024:
                raise CommandFault("listing too large")

    records = json.loads(body)[group]
    if not isinstance(records, list):
        raise CommandFault("invalid listing")
    return sorted({r[item] for r in records if isinstance(r, dict) and isinstance(r.get(item), str) and r[item].isprintable() and 0 < len(r[item]) <= 200 and key not in r[item]})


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

"""Enrich model routing facts with historical activity and catalogue metadata."""

from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import UTC, timedelta

from sqlalchemy import case, func, select, union_all

from app.gateway.provider_keys import company, model_choices
from app.gateway.provider_keys.model_notices import Overview, in_memory
from deerflow.config import company_keys, key_states
from deerflow.config.app_config import get_app_config
from deerflow.config.company_keys import KeyRef
from deerflow.config.model_provider_catalog import load_providers, logo_of
from deerflow.persistence import agents, managed_subagents
from deerflow.persistence.company_models import CompanyModelEvent
from deerflow.persistence.model_choices import ModelChoiceEvent
from deerflow.persistence.model_key_states import ModelKeyNote
from deerflow.persistence.readers import reader_session
from deerflow.persistence.run.model import RunModelAnswerRow, RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow


def _current() -> Overview:
    # A concurrent write swaps the entire holder. Don't combine models from
    # one snapshot with credentials or pauses from another.
    while True:
        keys, states = company_keys.held(), key_states.held_states()
        view = in_memory(get_app_config())
        if keys is company_keys.held() and states is view.states:
            return view


async def snapshot(sessions) -> Overview:
    view = await asyncio.to_thread(_current)
    if view.noted or view.broken:
        async with reader_session(sessions) as db:
            if view.noted:
                for note in await db.scalars(select(ModelKeyNote)):
                    view.note_details[KeyRef(note.key_kind, note.key_ref)] = (note.began_at.replace(tzinfo=UTC), note.provider)
                view.noted = view.noted.intersection(view.note_details)
            if view.broken:
                events = select(CompanyModelEvent.key_id, func.max(CompanyModelEvent.sequence)).where(CompanyModelEvent.action.in_(("added", "moved", "replaced"))).group_by(CompanyModelEvent.key_id)
                view.events = dict((await db.execute(events)).all())
    return view


def _activity(now, exclusive):
    """Aggregate both by row and by exclusive key. Keep user identifiers in SQL."""
    start = now - timedelta(days=30)
    answer = RunModelAnswerRow
    recorded = (
        select(answer.row.label("name"), answer.user_id.label("person"))
        .join(RunRow, RunRow.run_id == answer.run_id)
        .join(ThreadMetaRow, ThreadMetaRow.thread_id == RunRow.thread_id)
        .where(answer.at.between(start, now), RunRow.operation_kind == "run")
    )
    # Upgraded installations have no per-call table for earlier runs. Use
    # the chosen model up to that transition only. While the event is
    # deferred (missing encryption configuration), ignore incomplete runs.
    transition = select(func.min(ModelChoiceEvent.at)).where(ModelChoiceEvent.action == "upgraded").scalar_subquery()
    historic = (
        select(RunRow.model_name, RunRow.user_id)
        .join(ThreadMetaRow, ThreadMetaRow.thread_id == RunRow.thread_id)
        .where(
            RunRow.operation_kind == "run",
            RunRow.model_name.is_not(None),
            RunRow.model_record.is_(None),
            RunRow.created_at.between(start, now),
            case((transition.is_(None), RunRow.status == "success"), else_=RunRow.created_at < transition),
        )
    )
    calls = union_all(recorded, historic).cte()
    count = func.count(func.distinct(calls.c.person))
    by_row = select(calls.c.name, count, False).group_by(calls.c.name)
    if not exclusive:
        return by_row
    owner = case(exclusive, value=calls.c.name).label("owner")
    by_key = select(owner, count, True).group_by(owner)
    return union_all(by_row, by_key)


def _inventory(config):
    users = Counter(model.model for _, model in agents.make_agent_store(config).list_all())
    workers = Counter(agent.model for agent in managed_subagents.get_managed_subagent_store(config).list() if agent.model != "inherit")
    return users, workers, load_providers(config.product_pack.path)


async def read(sessions) -> dict:
    view = await snapshot(sessions)
    config = view.config
    infos = config.row_infos()
    exclusive = {r.name: r.sources[0].key for r in infos if len(r.sources) == 1 and r.sources[0].kind == "company"}
    custom, workers, catalog = await asyncio.to_thread(_inventory, config)
    owned = defaultdict(list)
    for row, key in exclusive.items():
        owned[key].append(row)
    async with reader_session(sessions) as db:
        people = {(is_key, name): count for name, count, is_key in await db.execute(_activity(key_states.clock(), exclusive))}

    def stats(name, is_key=False):
        included = owned[name] if is_key else [name]
        return dict(people_last_30_days=people.get((is_key, name), 0), custom_agents=sum(custom[r] for r in included), subagents=sum(workers[r] for r in included))

    rows = []
    for row in infos:
        off = {"by": row.off.by or None, "at": row.off.at.isoformat()} if row.off else None
        rows.append(
            dict(
                name=row.name,
                model_provider=row.model_provider,
                display_name=row.display_name,
                logo=logo_of(catalog, row.model_provider, row.model_id, row.display_name or row.name),
                asked=[asdict(source) if source.kind == "company" else {"kind": "provider"} for source in row.sources],
                on=row.off is None,
                switched_off=off,
                default=row.name == view.default,
                answering=config.answers(row.name),
                **stats(row.name),
            )
        )

    default = None
    if view.default:
        entry = view.answering(view.default)
        default = dict(**model_choices.default_facts(config.default_facts()), answering=config.answers(view.default), answered_by=config.row_of(entry) if entry else None)
    return dict(
        **view.summary(),
        rows=rows,
        default=default,
        keys=[dict(id=key, state=view.key_state(KeyRef("company", key)), **stats(key, True)) for key in view.keys],
        model_providers={p["id"]: dict(name=p["name"], letter=p["name"].lstrip()[:1].upper(), picture=p["picture"]) for p in catalog.public()},
        problem=company.secret_problem(company.cipher()),
        provider_keeps_keys=view.managed,
    )

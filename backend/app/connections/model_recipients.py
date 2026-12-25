"""The operator's view of the recipients: printed by ``cn models`` and, for a pack not yet installed, ``cn pack``.

``deerflow.config.recipients`` has the rules and this module the lines. Beside
a ``starts_off`` mark it gives the number of recent users and of custom agents
that would notice. It only reads.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import inspect, select

from deerflow.config import where_text_goes
from deerflow.config.model_choices import RowInfo
from deerflow.config.model_provider_catalog import ProviderCatalog
from deerflow.config.recipient_catalog import FOLDER
from deerflow.config.recipients import ONWARD, Everybody, Party, Way, everybody

NO_COMPANIES = f"the pack has no {FOLDER}/: nothing is known of who gets the text but the model providers' names"


@dataclass(frozen=True)
class Use:
    """Whom a model answers here; None: it could not be read."""

    # Recent users (30 days) by model row.
    people: Mapping[str, int] | None
    # Custom agents configured with it, by model row.
    agents: Mapping[str, int] | None
    # Models an administrator chose as the default at any time: the next start writes them down as on.
    chosen: frozenset[str] = frozenset()


def read_use(session, config) -> Use:
    """What *session*'s database and *config*'s store of custom agents say; neither is created here."""
    from app.gateway.provider_keys.model_overview import _activity
    from deerflow.config import key_states
    from deerflow.persistence import agents
    from deerflow.persistence.model_choices import ModelChoiceEvent
    from deerflow.persistence.run.model import RunModelAnswerRow, RunRow

    tables = inspect(session.connection())
    people = chosen = None
    if all(tables.has_table(table.__tablename__) for table in (RunModelAnswerRow, RunRow)):
        people = {name: count for name, count, _ in session.execute(_activity(key_states.clock(), {}))}
    if tables.has_table(ModelChoiceEvent.__tablename__):
        chosen = frozenset(session.scalars(select(ModelChoiceEvent.name).where(ModelChoiceEvent.action == "chosen")))
    try:
        custom = Counter(agent.model for _, agent in agents.make_agent_store(config).list_all() if agent.model)
    except Exception:  # noqa: BLE001 - said as not known; the error's text can quote the database's address
        custom = None
    return Use(people, custom, chosen or frozenset())


def _name(party: Party) -> str:
    if party == ONWARD:
        return "companies that are not known"
    if party.kind == "unknown":
        return "not known"
    if party.kind == "address":
        return f"the address {party.name}, of which nothing is known"
    return f"{party.name} (no file in {FOLDER}/)" if party.kind == "provider" else str(party.name)


def _way(way: Way) -> str:
    onward = [_name(party) for party in way.runs if party.id != way.first.id]
    if len(way.runs) > 1:
        return f"{_name(way.first)}, then one of {', '.join(_name(party) for party in way.runs)}"
    return f"{_name(way.first)}, then {onward[0]}" if onward else _name(way.first)


def _model_line(info: RowInfo, ways: Iterable[Way]) -> str:
    said = "; or ".join(dict.fromkeys(_way(way) for way in ways)) or "nowhere, no key here reaches it"
    return f"{info.name}: {said}" + ("; the model list starts it switched off" if info.marked else "")


def _count(count: int | None) -> str:
    return "not known" if count is None else str(count)


def _mark_line(info: RowInfo, use: Use, would: bool) -> str:
    people = None if use.people is None else use.people.get(info.name, 0)
    custom = None if use.agents is None else use.agents.get(info.name, 0)
    switches = "would switch off" if would else "switches off"
    return f"the mark {switches} {info.name}. Users within 30 days: {_count(people)}. Custom agents: {_count(custom)}"


def _default_lines(infos: Iterable[RowInfo], now: str | None, was: str | None) -> list[str]:
    """That a list takes the default away from a model and marks it, too: two changes at once for whoever chose nothing."""
    if now is None or now == was or not any(info.name == was and info.starts_off for info in infos):
        return []
    return [f"the default would change from {was} to {now}, and the mark would switch off {was}: whoever chose no model gets {now} from then on"]


def gaps(catalog: ProviderCatalog, everyone: Everybody, models: Iterable[tuple[str | None, str]]) -> list[str]:
    """What the pack does not say of the companies: a file missing, faulty, or naming a model that nothing has.

    *models* are the models of the lists, as model provider and identifier.
    """
    if not catalog.recipients and not any(f"{FOLDER}/" in line for line in catalog.problems):
        return [NO_COMPANIES]
    known = {f"{provider}:{model}" for provider, model in models}
    for provider in catalog.providers.values():
        known.update(f"{provider.id}:{model}" for model in (*(model.id for model in provider.models), *provider.same_as))
    lines: dict[str, None] = {}
    for name, ways in everyone.ways.items():
        for way in ways:
            if way.first.kind == "provider":
                lines[f"{way.first.name}: no file in {FOLDER}/ names this model provider"] = None
            if ONWARD in way.runs:
                lines[f"{name}: {way.first.name} passes it on, and no file in {FOLDER}/ says to whom"] = None
    for recipient in catalog.recipients.values():
        for model in recipient.runs:
            if model.partition(":")[0] in catalog.providers and model not in known:
                lines[f"{FOLDER}/{recipient.id}.json: runs: no model here has the identifier {model}"] = None
    lines.update(dict.fromkeys(line for line in (*catalog.notes, *catalog.problems) if f"{FOLDER}/" in line))
    return list(lines)


def report(config, catalog: ProviderCatalog, use: Use, *, would: bool = False, kept: Collection[str] = (), was: str | None = None) -> dict[str, list[str]]:
    """The lines for *config*, merged with the stored keys and choices. *would*: it is not in use yet.

    *kept*: marked models that the start would write down as on. *was*: the default in use.
    """
    everyone, infos = everybody(config, catalog), config.row_infos()
    lines = [_model_line(info, everyone.ways[info.name]) for info in infos]
    parties = {party: None for party, _ in everyone.parties()}
    if everyone.memory and everyone.on:
        lines.append("memory: handled by an external service, not known")
    names = dict.fromkeys(str(party.name) for party in parties if party.name)
    unknown = any(party.kind == "unknown" for party in parties)
    if everyone.on:
        lines.append(f"everybody's chats can go to: {', '.join([*names, *(['others that are not known'] if unknown else [])])}")
    models = [(info.model_provider, info.model_id) for info in infos]
    return {
        "where_text_goes": lines,
        "marks": [
            *_default_lines(infos, config.default_row(), was),
            *(f"{name}: the mark has no effect, an administrator had it as the default before" for name in sorted(kept)),
            *(_mark_line(info, use, would) for info in infos if info.starts_off),
            *(f"{info.name}: the mark does not count before the pages about it are open" for info in infos if info.marked and not where_text_goes.WHERE_TEXT_GOES_READY),
        ],
        "companies": gaps(catalog, everyone, models),
    }

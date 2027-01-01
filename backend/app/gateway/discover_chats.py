"""Match only current messages resolved by the same reader that opens a hit."""

from dataclasses import dataclass
from datetime import datetime

from deerflow_extension_api.search import SearchMessage
from fastapi import HTTPException
from sqlalchemy import func, or_, select

from app.gateway.agent_conversations import synth_reads_allowed
from app.gateway.auth import people
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.search_corpus import available_message_search_provider
from app.gateway.search_storage import shared_journal
from deerflow.access import conversations
from deerflow.agent_instances import conversation_people
from deerflow.persistence.agent_instances.model import AgentConversationRow as Binding
from deerflow.persistence.models.run_event import RunEventRow as Event
from deerflow.persistence.run.model import RunRow as Run
from deerflow.persistence.thread_meta.model import ThreadMetaRow as Chat
from deerflow.utils.time import coerce_iso


@dataclass(frozen=True)
class Evidence:
    found: bool = False
    coverage: str = "complete"
    anchor: SearchMessage | None = None
    participant_terms: tuple[str, ...] = ()

    @property
    def complete(self):
        return self.coverage == "complete"


async def inspect_term(provider, corpus, chat, term, batch):
    cursor = None
    while True:
        page = await provider.search(corpus, query=term, threads=(chat,), limit=batch, cursor=cursor)
        if page.indexing:
            return Evidence(coverage="indexing")
        candidates = [r for r in page.items if r.thread_id == chat.thread_id and r.incarnation == chat.incarnation]
        if candidates:
            current = await corpus.latest_messages(chat, {r.message_id for r in candidates})
            for hit in candidates:
                message = current.get(hit.message_id)
                if message and message.seq == hit.seq and term in message.text.casefold():
                    return Evidence(True, anchor=message)
        if not page.cursor:
            return Evidence()
        if page.cursor == cursor:
            return Evidence(coverage="partial")
        cursor = page.cursor


async def check(corpus, view, chat, *, names, additional=(), batch=32):
    fields = (chat.title.casefold(), *view.date(datetime.fromisoformat(chat.updated_at)), *(s.casefold() for s in additional))
    missing = [term for term in view.terms if not any(term in field for field in fields)]
    participants = tuple(term for term in missing if any(term in name.casefold() for name in names))
    missing = [term for term in missing if term not in participants]
    anchor = None
    if missing:
        provider = available_message_search_provider(corpus.request)
        if provider is None:
            return Evidence(coverage="unavailable")
        for term in missing:
            try:
                result = await inspect_term(provider, corpus, chat, term, batch)
            except Exception:
                return Evidence(coverage="unavailable")
            if not result.found:
                return result
            if anchor is None or result.anchor.seq > anchor.seq:
                anchor = result.anchor
    return Evidence(True, anchor=anchor, participant_terms=participants) if await corpus.owns(chat) else Evidence()


async def participant_names(request, thread_id):
    from app.gateway.routers.agent_instances import list_participants

    state = request.state
    if state.auth_source != AUTH_SOURCE_SESSION or not state.auth.has_permission("agents", "read"):
        return ()
    authority = getattr(request.app.state, "agent_conversations", None)
    binding = await authority.binding(thread_id) if authority else None
    if not binding:
        return ()
    try:
        page = await list_participants(binding, thread_id, request)
        ids = [p["user_id"] for p in page["participants"]]
        return await _names(ids)
    except HTTPException as exc:
        if exc.status_code not in (401, 403, 404, 501):
            raise
        return ()


async def _names(ids, session=None):
    names = []
    for i in range(0, len(ids), people.DIRECTORY_LIMIT):
        batch = ids[i : i + people.DIRECTORY_LIMIT]
        rows = await people.lookup_people(query=None, ids=batch, limit=len(batch), session=session)
        names.extend(p["name"] for p in rows if p.get("name") and p["id"] in batch)
    return tuple(names)


async def readable(corpus):
    store = corpus.thread_store
    scope = await store._scope(corpus.user_id, include_synths=synth_reads_allowed(corpus.request))
    return select(Chat.thread_id).where(scope, store._flag(None, "deerflow_sidecar", None) == 0)


async def replay_check(corpus, history, heads):
    """Bracket the final read with the manager's ordered overrides, outside SQL."""
    scopes = {key: None if row.shared_history else corpus.user_id for (key, _), row in heads.items() if key in history}

    async def snapshot(keys):
        records = await corpus.run_manager.live_search_replays(keys) if keys else {}
        return {key: tuple(row for row in records.get(key, ()) if scopes[key] is None or row[0] == scopes[key]) for key in keys}

    before = await snapshot(scopes.keys())

    async def current(used):
        if not used.issubset(scopes):
            return False
        after = await snapshot(used)
        return all(before[key] == after[key] for key in used)

    return current


async def heads(corpus, threads, history):
    """Remember the live title, activity and journal position before provider waits."""
    if not threads:
        return {}
    query = await positions(corpus, threads, history)
    async with corpus.thread_store._sf() as session:
        return await read_positions(session, query)


async def positions(corpus, threads, history):
    base = (await readable(corpus)).add_columns(Chat.incarnation, Chat.created_at, Chat.display_name, Chat.updated_at)
    plain = {key for key, _ in threads} - history
    queries = [base.where(Chat.thread_id.in_(plain))] if plain else []
    if history and corpus.request.state.auth.has_permission("runs", "read"):
        shared = select(Binding.thread_id).where(Binding.thread_id == Chat.thread_id).correlate(Chat).exists()

        def stamp(table, aggregate, *conditions):
            scope = or_(shared, conversations.requested_by(table, corpus.user_id))
            return select(aggregate).where(table.thread_id == Chat.thread_id, scope, *conditions).correlate(Chat).scalar_subquery()

        source = Run.metadata_json["regenerate_from_run_id"].as_string()
        journal = [shared.label("shared_history"), stamp(Run, func.max(Run.updated_at), source.is_not(None), source != "")]
        if shared_journal(corpus.thread_store, corpus.event_store):
            journal.extend(stamp(Event, measure, Event.category == "message") for measure in (func.max(Event.seq), func.count(Event.seq)))
        queries.append(base.add_columns(*journal).where(Chat.thread_id.in_(history)))
    return queries


async def read_positions(session, queries):
    result = {}
    for query in queries:
        rows = await session.execute(query)
        result.update({(row.thread_id, row.incarnation or coerce_iso(row.created_at)): row for row in rows})
    return result


async def admission(corpus, threads, before, history, participant_terms):
    query = await positions(corpus, threads, history)

    async def current(session):
        live = await read_positions(session, query)
        if threads != live.keys() or any(before.get(key) != value for key, value in live.items()):
            return False
        if participant_terms and (corpus.request.state.auth_source != AUTH_SOURCE_SESSION or not corpus.request.state.auth.has_permission("agents", "read")):
            return False
        for thread, terms in participant_terms.items():
            ids = [row.user_id for row in await conversation_people.current(session, thread)]
            names = await _names(ids, session)
            if not all(any(term in name.casefold() for name in names) for term in terms):
                return False
        return True

    return current


async def candidates(corpus, batch, after=None):
    """Keyset over authorized rows. Release the database connection before message lookup."""
    store = corpus.thread_store
    while True:
        query = await readable(corpus)
        if after is not None:
            query = query.where(Chat.thread_id > after)
        async with store._sf() as session:
            ids = (await session.scalars(query.order_by(Chat.thread_id).limit(batch))).all()
        for thread in ids:
            yield thread
        if len(ids) < batch:
            return
        after = ids[-1]

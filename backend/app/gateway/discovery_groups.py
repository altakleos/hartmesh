"""Rank admitted chats and tasks with a bounded lookahead."""

from bisect import insort
from datetime import UTC, datetime

from fastapi import HTTPException

from app.gateway import discover_chats as chats
from app.gateway import discover_files, discover_people
from app.gateway import discover_tasks as tasks
from app.gateway.conversation_pages import limits, require_session
from app.gateway.search_storage import shared_journal
from app.gateway.work_discovery import View
from deerflow.persistence.readers import one_moment


class Page:
    def __init__(self, after, limit):
        self.after = after
        self.limit = limit
        self.rows = []
        self.contributors = []
        self.threads = set()
        self.history = set()
        self.participant_terms = {}
        self.work = {}
        self.coverage = "complete"

    def observe(self, state):
        if state != "complete":
            if self.coverage == "complete":
                self.coverage = state
            elif self.coverage != state:
                self.coverage = "partial"

    def add(self, key, at, item, *, participants=()):
        self.contributors.append(key)
        if "thread_id" in item:
            self.threads.add((item["thread_id"], item["incarnation"]))
            if "message_id" in item:
                self.history.add(item["thread_id"])
            if participants:
                self.participant_terms[item["thread_id"]] = participants
        when = at if at.tzinfo else at.replace(tzinfo=UTC)
        order = [-int(when.timestamp() * 1000000), key]
        if self.after is None or order > self.after:
            insort(self.rows, (order, key, item | dict(at=when.isoformat())), key=lambda entry: entry[0])
            del self.rows[self.limit + 1 :]

    def result(self):
        more = len(self.rows) > self.limit
        return dict(items=[row for _, _, row in self.rows[: self.limit]], more=more, after=self.rows[self.limit - 1][0] if more else None, total=len(self.contributors) if self.coverage == "complete" else None, coverage=self.coverage)


def link(chat, evidence):
    item = dict(thread_id=chat.thread_id, incarnation=chat.incarnation)
    if evidence.anchor:
        item.update(message_id=evidence.anchor.message_id)
    return item


async def discussion(corpus, view, chat, batch, extra=()):
    names = await chats.participant_names(corpus.request, chat.thread_id) if view.terms else ()
    return await chats.check(corpus, view, chat, names=names, additional=extra, batch=batch)


async def ordinary(corpus, view, page, thread, batch):
    chat = await corpus.thread(thread)
    if not chat or await tasks.parent(corpus.request, thread):
        return
    evidence = await discussion(corpus, view, chat, batch)
    page.observe(evidence.coverage)
    if evidence.found:
        page.add("thread:" + thread, datetime.fromisoformat(chat.updated_at), dict(kind="chat", title=chat.title, **link(chat, evidence)), participants=evidence.participant_terms)


async def work(corpus, view, pages, task, batch):
    fields = tuple(field for field in (task.title, *task.words) if field)
    activity = task.at
    latest = None
    participants = ()
    direct = all(any(term in field.casefold() for field in fields) for term in view.terms)
    first = selected = None
    coverage = "complete"
    async for thread in task.discussions():
        chat = await corpus.thread(thread)
        if chat is None:
            continue
        owner = await tasks.parent(corpus.request, thread)
        if not owner or owner.key != task.key:
            continue
        if first is None:
            first = chat
        if corpus.request.state.auth.has_permission("runs", "read"):
            rows, _ = await corpus._page(thread, limit=1, activity=True)
            if rows and rows[-1].get("created_at"):
                stamp = rows[-1]["created_at"]
                at = stamp if isinstance(stamp, datetime) else datetime.fromisoformat(stamp)
                at = at if at.tzinfo else at.replace(tzinfo=UTC)
                if at > activity:
                    latest, activity = chat, at
        if selected:
            continue
        # A task-only match is a fallback, not evidence that this rerun
        # contains the words. Otherwise combine discussion and task fields.
        evidence = await discussion(corpus, view, chat, batch, () if direct else fields)
        if evidence.found:
            selected = link(chat, evidence)
            participants = evidence.participant_terms
        if not evidence.complete:
            coverage = evidence.coverage
    group = "chats" if task.completed_once and first else "tasks"
    page = pages.get("recent") or pages.get(group)
    if not page:
        return
    if selected is None and not direct:
        page.observe(coverage)
        return
    item = task.public()
    if selected:
        item.update(selected)
    elif first:
        if not await corpus.owns(first):
            raise changed()
        item.update(link(first, chats.Evidence()))
    if latest:
        page.threads.add((latest.thread_id, latest.incarnation))
        page.history.add(latest.thread_id)
    page.add(task.key, activity, item, participants=participants)
    page.work.setdefault(task.kind, {})[item["id"]] = task


async def restore(corpus, view, pages, keys, batch):
    for name, entries in keys.items():
        for key in entries:
            if key.startswith("thread:"):
                await ordinary(corpus, view, pages[name], key.removeprefix("thread:"), batch)
            else:
                task = await tasks.current(corpus.request, key)
                if task:
                    await work(corpus, view, {name: pages[name]}, task, batch)


async def ranked(corpus, view, groups, cursor, limit, batch):
    corpus.page_size = batch
    # Keep only identities in the sealed continuation. Repeated reads may
    # change the score or remove a candidate but cannot resurrect stale text.
    state = cursor if isinstance(cursor, dict) else {}
    after = state.get("after") if state else cursor
    limit = min(limit, state.get("window", 16))
    pages = {name: Page(after, limit) for name in groups}
    if not hasattr(corpus.thread_store, "_sf"):
        for page in pages.values():
            page.observe("unavailable")
        return {name: page.result() for name, page in pages.items()}, {}
    if state:
        (name,) = groups
        await restore(corpus, view, pages, {name: state["keys"]}, batch)
        pages[name].observe("partial")
    remaining = batch
    phase = state.get("phase", "chat")
    last = state.get("last")

    def pending():
        return {name: dict(items=[], more=True, total=None, coverage="partial", after=dict(after=after, window=limit, phase=phase, last=last, keys=[key for _, key, _ in page.rows])) for name, page in pages.items()}

    plain = pages.get("recent") or pages.get("chats")
    if phase == "chat":
        if plain:
            async for thread in chats.candidates(corpus, batch, last):
                if not remaining:
                    return pending(), {}
                await ordinary(corpus, view, plain, thread, batch)
                remaining -= 1
                last = thread
        phase, last = "task", None
    async for task in tasks.tasks(corpus.request, batch, last):
        if not remaining:
            return pending(), {}
        await work(corpus, view, pages, task, batch)
        remaining -= 1
        last = [task.kind, task.key.split(":", 1)[1]]
    return {}, pages


async def confirm(corpus, view, pages, batch, requirements):
    # One request visits at most a batch plus the sealed lookahead. Keep
    # identities for all contributors, including matches below the cut and
    # before the cursor, until other groups have finished their scans.
    history = set().union(*(page.history for page in pages.values()))
    watches = {}
    if history and not corpus.request.state.auth.has_permission("runs", "read"):
        raise changed()
    if history and not shared_journal(corpus.thread_store, corpus.event_store):
        signals = getattr(corpus.event_store, "history_changes", None)
        if signals is None:
            raise changed()
        watches = {key: signals.watch(key) for key in history}
    before = await chats.heads(corpus, set().union(*(page.threads for page in pages.values())), history)
    replays = await chats.replay_check(corpus, history, before)
    checked = {name: Page(page.after, page.limit) for name, page in pages.items()}
    await restore(corpus, view, checked, {name: page.contributors for name, page in pages.items()}, batch)
    for name, page in pages.items():
        current = checked[name]
        current.observe(page.coverage)
        if current.contributors != page.contributors or current.rows != page.rows:
            current.observe("partial")
    threads = set().union(*(page.threads for page in checked.values()))
    used = set().union(*(page.history for page in checked.values()))
    participants = {thread: terms for page in checked.values() for thread, terms in page.participant_terms.items()}
    allow = await chats.admission(corpus, threads, before, used, participants) if threads else None
    readers = []
    if any(page.work for page in checked.values()):
        async for sf, kind, query in tasks._sources(corpus.request):
            expected = {key: task for page in checked.values() for key, task in page.work.pop(kind, {}).items()}
            if expected:
                readers.append((sf, kind, query, expected))
        if any(page.work for page in checked.values()):
            raise changed()

    async def admission(session):
        if allow and not await allow(session):
            return False
        for sf, kind, query, expected in readers:
            if not await tasks.unchanged(session, sf, kind, query, expected):
                return False
        return True

    async def stable():
        return await replays(used) and not any(signal.is_set() for key, signal in watches.items() if key in used)

    return {name: page.result() for name, page in checked.items()}, admission, stable


def changed():
    return HTTPException(409, "Search access changed. Start the search again.")


async def verify(session, requirements):
    """Check every contributor against its original reader in the final snapshot."""
    for query, expected in requirements.items():
        column = query.selected_columns[0]
        rows = await session.execute(query.where(column.in_([row[0] for row in expected])))
        if not expected.issubset(set(rows)):
            raise changed()


async def search(request, body, corpus):
    budget = await limits()
    view = View(request, body, budget.seconds)
    after = view.open(body.group, body.cursor) if body.cursor is not None else None
    limit = body.limit or budget.group_page
    names = [body.group] if body.group else (["chats", "tasks", "files", "people"] if view.terms else ["recent"])
    requirements = {}
    admission = None
    stable = None
    file_checks = []
    groups = set(names) - {"files", "people"}
    output, pages = await ranked(corpus, view, groups, after, limit, budget.batch) if groups else ({}, {})
    if "files" in names:
        files = await discover_files.matches(request, view.terms, after=after, limit=limit, defer=True)
    if "people" in names:
        output["people"] = await discover_people.matches(request, body.query, after=after, limit=limit, defer=True)
    if pages:
        results, admission, stable = await confirm(corpus, view, pages, budget.batch, requirements)
        output.update(results)
    if "files" in names:
        output["files"] = files if isinstance(files, dict) else await discover_files.confirm(request, view.terms, files, requirements, checks=file_checks)
    if hasattr(corpus.thread_store, "_sf"):
        async with one_moment(corpus.thread_store._sf) as session:
            await require_session(request, session, corpus.user_id)
            if admission and not await admission(session):
                raise changed()
            await verify(session, requirements)
            if "people" in names and output["people"] is None:
                output["people"] = await discover_people.confirm(request, body.query, after or {}, limit, session)
    elif "people" in names and output["people"] is None:
        raise HTTPException(503, "Account checks are unavailable.")
    if file_checks and not await discover_files.unchanged(request, view.terms, file_checks, counted=output["files"]["total"] is not None):
        raise changed()
    if stable and not await stable():
        raise changed()
    for name, page in output.items():
        position = page.pop("after")
        page["cursor"] = view.seal(name, position) if position is not None else None
    return output

"""Session directory data; account identifiers never confer authority."""

from bisect import insort
from contextlib import aclosing
from typing import Annotated

from fastapi import HTTPException
from pydantic import AfterValidator

from app.gateway.auth.mode import account_refusal, local_registration_open
from app.gateway.deps import get_user_repo
from deerflow.persistence.user.directory import folded_text, shown_name
from deerflow.spaces.contract import PrincipalRef
from deerflow.utils.file_io import run_file_io


def _identifier(value: str) -> str:
    PrincipalRef("human", value)
    return value


UserIdentifier = Annotated[str, AfterValidator(_identifier)]


DIRECTORY_LIMIT = 50


async def _pages(repository, query, ids, exact, session):
    borrowed = {"session": session} if session is not None else {}
    if query is not None and not exact and hasattr(repository, "directory_candidates"):
        async with aclosing(repository.directory_candidates(query, batch=DIRECTORY_LIMIT, **borrowed)) as candidates:
            async for batch in candidates:
                yield batch
        return
    offset = 0
    while True:
        batch = await repository.lookup_users(query=query, ids=ids, exact=exact, offset=offset, **borrowed)
        yield batch
        if ids is not None or len(batch) < DIRECTORY_LIMIT:
            return
        offset += len(batch)


async def exact_only():
    try:
        return await run_file_io(local_registration_open)
    except Exception:
        return True


async def lookup_people(*, query: str | None, ids: list[str] | None, limit: int, session=None) -> list[dict]:
    if (query is None) == (ids is None):
        raise HTTPException(400, "Give either query or ids")
    if ids is not None and len(ids) > 50:
        raise HTTPException(400, "At most 50 ids")
    exact = await exact_only()
    if query is not None and not exact and len(query) > 64:
        raise HTTPException(400, "Search text is at most 64 characters")
    # NUL cannot be stored on either supported installation's directory.
    if query is not None and "\x00" in query:
        return []
    repository = get_user_repo()
    if repository is None:
        return []
    people, seen = [], set()
    ranked = []
    async with aclosing(_pages(repository, query, ids, exact, session)) as pages:
        async for users in pages:
            active = await run_file_io(lambda: [account_refusal(user) is None for user in users])
            for user, live in zip(users, active, strict=True):
                identity = str(user.id)
                if identity in seen or user.released_at is not None or (ids is None and not live):
                    continue
                person = {"id": identity, "email": user.email, "name": shown_name(user.display_name, user.email), "active": live}
                seen.add(identity)
                if ids is not None or exact:
                    people.append(person)
                    if ids is None:
                        return people
                else:
                    email = folded_text(user.email)
                    key = (user.display_name_search if user.display_name_search is not None else email, email, user.email, identity)
                    # Use the same Unicode ordering on both stores and keep only
                    # the best matching live accounts, even across candidate pages.
                    insort(ranked, (key, person))
                    if len(ranked) > limit:
                        _, dropped = ranked.pop()
                        seen.discard(dropped["id"])
    return people if ids is not None or exact else [person for _, person in ranked]

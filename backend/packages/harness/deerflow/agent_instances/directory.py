"""Trusted non-login directory; a browser identifier never binds an actor."""

from contextlib import contextmanager
from contextvars import ContextVar

from sqlalchemy import select

from deerflow.agent_instances.contract import InstanceIdentity
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.spaces.contract import PrincipalRef, ResolvedPrincipal
from deerflow.spaces.principals import Lookup

_provisioning = ContextVar("agent_principal_provisioning", default=None)


class InstanceDirectory:
    def __init__(self, session_factory, *, human: Lookup):
        self.session_factory = session_factory
        self.human = human

    @contextmanager
    def provisioning(self, reference: PrincipalRef):
        """Only the host creation transaction may validate a pending grant target."""
        token = _provisioning.set((self, reference))
        try:
            yield
        finally:
            _provisioning.reset(token)

    async def owner_gone(self, instance, session=None) -> bool:
        """Whether this synth's owner has an account that is turned off or released.

        A synth without an owner works for the people it is shared with. So does one
        whose owner's account is on but cannot sign in yet (inert).
        """
        return instance.owner_id is not None and await self.departed(PrincipalRef("human", instance.owner_id), session)

    async def departed(self, person, session=None) -> bool:
        """Whether this person's account is turned off or released; one that is only inert is neither."""
        return await self._left("departed", person, session)

    async def released(self, person, session=None) -> bool:
        """Whether this person's seat is released, which is final."""
        return await self._left("released", person, session)

    async def _left(self, fact, person, session):
        read = getattr(self.human, fact, None)
        if callable(read):
            return await read(person, session=session)
        borrowed = getattr(self.human, "in_session", None)
        return (await borrowed(person, session) if session is not None and callable(borrowed) else await self.human(person)) is None

    async def account_on(self, user_id, session=None) -> bool:
        """Whether this person's account is on, so that a synth may be given to them.

        An account that is on but cannot sign in yet (inert) is on.
        """
        if not self.is_person_id(user_id):
            return False
        person = PrincipalRef("human", user_id)
        answer = getattr(self.human, "account_on", None)
        return await answer(person, session=session) if callable(answer) else not await self.departed(person, session)

    async def person_name(self, user_id, session=None) -> str:
        """The name a refusal calls this person by, or their id when the host has none."""
        name = getattr(self.human, "display_name", None)
        return (await name(PrincipalRef("human", user_id), session=session) if callable(name) and self.is_person_id(user_id) else None) or user_id

    @staticmethod
    def is_person_id(user_id) -> bool:
        """Whether this can be a person's id at all, before anything is asked about it."""
        try:
            PrincipalRef("human", user_id)
        except ValueError:
            return False
        return True

    async def lookup(self, reference: PrincipalRef) -> ResolvedPrincipal | None:
        async with self.session_factory() as session, session.begin():
            return await self.lookup_in_session(reference, session)

    async def lookup_in_session(self, reference, session):
        if not isinstance(reference, PrincipalRef) or reference.kind != "nonhuman":
            return None
        if not session.in_transaction() or not session.is_active:
            raise ValueError("Borrowed instance lookup requires an active transaction")
        row = (await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.principal_id == reference.subject_id).execution_options(populate_existing=True))).scalar_one_or_none()
        if row is None:
            return None
        try:
            identity = InstanceIdentity.from_row(row)
        except (TypeError, ValueError):
            return None
        if identity.principal != reference or identity.home_id is None:
            return None
        allowed_pending = row.status == "provisioning" and _provisioning.get() == (self, reference)
        if row.status != "active" and not allowed_pending:
            return None
        if await self.owner_gone(identity, session):
            return None
        # Provisioning company resources belongs to the authenticated human,
        # never the resident principal or the creator's historical admin role.
        return ResolvedPrincipal(reference)

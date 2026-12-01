"""The operator gives an owner to a synth that has none, by the host's authority.

It is the product's owner assignment for a customer where no administrator can
sign in. It checks no limit, closes no workspace and gives nobody a file right,
so it waits for nothing.
"""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import func, select

from app.gateway.agent_operator_contract import CommandRefused
from app.gateway.synth_owner_lines import over_limit_text
from deerflow.agent_instances import ownership
from deerflow.persistence.user.access import issuer_key
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef
from deerflow.utils.file_io import await_drained

#: Who the history names for a change of owner the provider's operator made.
OPERATOR_ACTOR = "host:operator"


class OperatorOwners:
    async def _person(self, *, email, issuer, subject):
        """The one account the operator names, as the account commands name one."""
        if email is not None:
            async with self.files.registry._sf() as session:
                identities = list((await session.scalars(select(UserRow.id).where(func.lower(UserRow.email) == email.strip().lower()))).all())
            if len(identities) != 1:
                raise CommandRefused(f"no account, or more than one, holds the address {email!r}")
            person = await self.repository.get_user_by_id(identities[0])
            if person is None:
                raise CommandRefused(f"no account, or more than one, holds the address {email!r}")
            return person
        people = await self.repository.list_users_by_identity(issuer_key(issuer), subject.strip())
        if not people:
            raise CommandRefused(f"no account exists for subject {subject!r} at issuer {issuer!r}")
        if len(people) != 1:
            raise CommandRefused(f"{len(people)} accounts have subject {subject!r} at this issuer; address one of them by --email")
        return people[0]

    async def _assign_owner(self, *, instance_id, email=None, issuer=None, subject=None):
        person = await self._person(email=email, issuer=issuer, subject=subject)
        person_id, named = str(person.id), subject if email is None else email
        await self._require_daemon()
        host_id = self.adapter.host_id
        agents = self.agents

        async def perform():
            async with agents._sf() as session, session.begin():
                await agents._reserve_writer(session)
                # The person's key first: their account cannot be turned off, nor a synth
                # shared with them, before this commits.
                await ownership.hold_people(session, [person_id])
                row = await ownership.lock_synth(session, instance_id)
                if row is None:
                    raise CommandRefused(f"no synth has id {instance_id}")
                if row.status == "deleted":
                    raise CommandRefused(f"{instance_id} is deleted")
                if row.status == "provisioning":
                    raise CommandRefused(f"{instance_id} is not set up yet (status provisioning)")
                if row.owner_id == person_id:
                    return "unchanged", None, None
                if row.owner_id is not None:
                    raise CommandRefused(f"{instance_id} has an owner: its owner hands it to another person in the product, or an administrator changes its owner there", reason="not-ownerless")
                if not await agents.directory.account_on(person_id, session):
                    raise CommandRefused(f"the account of subject {named!r} is turned off; an owner must be able to sign in", reason="person-unavailable")
                before, reason = row.previous_owner_id, row.ownerless_reason
                now, operation_id = datetime.now(UTC), uuid4().hex
                await ownership.record_change(session, row, operation_id=operation_id, actor_id=OPERATOR_ACTOR, action=ownership.ASSIGN_OWNER, owner_id=person_id, previous_owner_id=None, operator_host_id=host_id)
                await ownership.set_owner(session, row, person_id, how="assigned", by=None, seen=None, now=now)
                # The previous owner stays one of its people, unless their seat is released.
                kept = before != person_id and not await agents.directory.released(PrincipalRef("human", before), session)
                if kept:
                    await ownership.keep_access(session, row, before, by=None, now=now)
                return "assigned", operation_id, {"id": before, "reason": reason, "kept_access": kept}

        verdict, operation_id, previous = await await_drained(perform())
        async with self.files.registry._sf() as session:
            owned = await ownership.owned_count(session, person_id)
        if previous is not None:
            earlier = await self.repository.get_user_by_id(previous["id"])
            previous = {"id": previous["id"], "email": earlier.email if earlier else None, "reason": previous["reason"], "kept_access": previous["kept_access"]}
        per_user = self.config.agents_api.synths_per_user
        local = not (person.oauth_provider and person.oauth_id)
        owner = {"id": person_id, "email": person.email, "issuer": None if local else person.oauth_issuer, "subject": None if local else person.oauth_id}
        if verdict == "unchanged":
            note = f"{person.email} already owns synth {instance_id}; nothing was changed"
        else:
            note = f"{person.email} owns synth {instance_id} now"
            note += "; the previous owner keeps access" if previous["kept_access"] else "; the previous owner's seat is released, so they keep no access" if previous["id"] != person_id else ""
        if owned > per_user:
            note += "; " + over_limit_text(f"{person.email} now", owned, per_user)
        return self._answer(
            "assign-owner",
            note,
            instance_id=instance_id,
            verdict=verdict,
            previous_owner=previous,
            owner=owner,
            owned=owned,
            per_user=per_user,
            lifecycle_operation_id=operation_id,
        )

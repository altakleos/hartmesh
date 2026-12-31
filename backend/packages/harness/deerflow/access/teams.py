"""Team administration decisions. Neither ancestry nor membership grants resource access."""

from dataclasses import dataclass

from deerflow.persistence.user.access import issuer_key, local_account


class Denied(PermissionError):
    pass


def require(condition):
    if not condition:
        raise Denied("Team change unavailable")


def distinct(a, b):
    if a.id == b.id:
        return False
    if local_account(a) or local_account(b) or a.oauth_id != b.oauth_id:
        return True
    return bool(a.oauth_issuer and b.oauth_issuer and issuer_key(a.oauth_issuer) != issuer_key(b.oauth_issuer))


@dataclass
class Roster:
    name: str | None
    parent_id: str | None
    people: dict[str, str]
    on: frozenset[str]
    able: frozenset[str]

    @property
    def acting_managers(self):
        return tuple(sorted(i for i, role in self.people.items() if role == "manager" and i in self.able))

    @property
    def nobody_on(self):
        return not self.on

    @property
    def no_acting_manager(self):
        return not self.acting_managers

    def authorize(self, policy, person, action):
        require(person in self.able and policy.allows(action, self.people.get(person)))

    def may_lose_manager(self, person):
        return self.acting_managers != (person,)

    def check_departure(self, person, successor, accounts):
        require(person in self.able)
        candidates = {other for other in self.able if distinct(accounts[person], accounts[other])} if not self.may_lose_manager(person) else set()
        require(successor in candidates if candidates else successor is None)

"""Build administrative notices from one routing snapshot. No remote calls or storage access."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from app.gateway.provider_keys import company
from app.gateway.provider_keys.discovery import ProbeError, address
from deerflow.config import company_keys, key_states
from deerflow.config.app_config import AppConfig
from deerflow.config.company_keys import CompanyKey, Held, KeyRef
from deerflow.config.key_states import CheckTarget, KeyState, States, blocking
from deerflow.config.model_provider_catalog import canonical


def _id(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, default=str, separators=(",", ":")).encode()).hexdigest()


def _classification(state: KeyState) -> str | None:
    if state.kind == "at_limit":
        return f"{state.key.kind}_key_limit"
    if state.kind == "refused":
        return "company_key_refused" if state.key.kind == "company" else "provider_key_unanswered"
    if state.model is None:
        return "provider_key_unanswered" if state.key.kind == "provider" else None
    if state.kind == "gone":
        return "model_gone"
    return None


def _broken(key: CompanyKey, held: Held) -> str | None:
    if key.key is None:
        return "company_key_unreadable"
    if company.address_changed(key, held.providers):
        try:
            address(held.providers[key.provider].address)
        except ProbeError:
            return None
        return "company_key_moved"
    return None


@dataclass(frozen=True)
class Incident:
    """An internal handle to the affected states. Only the projection below goes into a response."""

    id: str
    kind: str
    rows: tuple[str, ...]
    since: datetime | None = None
    subject: KeyRef | None = None
    provider: str | None = None
    states: tuple[KeyState, ...] = ()

    @property
    def silence(self) -> bool:
        return self.kind == "default_unanswered" or (self.kind == "provider_key_unanswered" and all(s.kind == "not_answering" for s in self.states))


class Overview:
    def __init__(self, config: AppConfig, held: Held, states: States, noted: frozenset[KeyRef]):
        self.config = config
        self.base = config.without_states()
        self.states = states
        self.keys = {k.id: k for k in held.keys}
        self.broken = {k.id: kind for k in held.keys if (kind := _broken(k, held))}
        self.providers = held.providers
        self.noted = noted
        self.rows = [row.name for row in config.rows()]
        self.default = config.default_row()
        self.served: dict[KeyRef, dict[str, str]] = defaultdict(dict)
        for entry in self.base.models:
            key = self.base.key_ref_of(entry.name)
            if key is not None:
                self.served[key][self.base.row_of(entry.name)] = self.base.model_id_of(entry.name)
        policy = getattr(config, "model_policy", None) or {}
        self.managed = policy.get("mode") == "earlier form" or not policy.get("company_keys", {}).get("allowed", True)
        self.note_details: dict[KeyRef, tuple[datetime, str | None]] = {}
        self.events: dict[str, int] = {}

    def key_state(self, ref: KeyRef) -> str:
        if ref.ref in self.broken:
            return "needs_replacing"
        own = blocking(self.states, ref, None)
        if own and own.kind in key_states.KEY_KINDS:
            return own.kind
        if ref in self.noted:
            return "turns_away"
        models = self.served.get(ref)
        if not models:
            return "unused"
        if all(blocking(self.states, ref, model) for model in models.values()):
            return "not_answering"
        return "working"

    def answering(self, row: str) -> str | None:
        """Resolve an available entry, including its key, before reducing it to a public row."""
        model = self.config.get_row_config(row)
        if model is None:
            return None
        return next((name for name in (row, *model.fallbacks) if self.config.state_of(name) is None), None)

    def _by_state(self) -> Iterable[Incident]:
        groups = defaultdict(list)
        quiet = defaultdict(dict)
        affected = defaultdict(set)
        covered = set()
        for state in self.states.by_subject.values():
            key = state.key
            models = self.served.get(key, {})
            names = [row for row, model in models.items() if state.model is None or model == state.model]
            if not names:
                continue
            if state.kind == "not_answering" and state.model is not None:
                quiet[key].update(dict.fromkeys(names, state))
            elif kind := _classification(state):
                subject = (key.kind, state.provider, state.model) if kind == "model_gone" else key
                groups[kind, subject].append(state)
                affected[kind, subject].update(names)

        for key, silent in quiet.items():
            if key.kind == "provider" and len(silent) >= 2 and len(silent) == len(self.served[key]) and not blocking(self.states, key, None):
                group = ("provider_key_unanswered", key)
                groups[group] = list(dict.fromkeys(silent[r] for r in self.rows if r in silent))
                affected[group] = set(silent)

        for (kind, subject), entries in groups.items():
            covered.update(entries)
            first = min(entries, key=lambda s: s.began_at)
            names = tuple(r for r in self.rows if r in affected[kind, subject])
            # Silence across all routes recurs when the last route falls
            # silent again, though the earliest outage may still be open.
            start = max(s.began_at for s in entries) if kind == "provider_key_unanswered" else first.began_at
            yield Incident(_id(kind, subject, start), kind, names, first.began_at, first.key, first.provider, tuple(entries))

        if self.default and not self.config.answers(self.default):
            blocked = []
            for key, models in self.served.items():
                if self.default in models and (stop := blocking(self.states, key, models[self.default])):
                    blocked.append(stop)
            uncovered = [item for item in blocked if item not in covered]
            if uncovered:
                began = min(item.began_at for item in uncovered)
                kind = "default_unanswered"
                # A route reported separately can restore the default
                # and then fail again while our own probe targets persist.
                start = max(item.began_at for item in blocked)
                yield Incident(_id(kind, self.default, start), kind, (self.default,), began, states=tuple(uncovered))

    def incidents(self) -> Iterable[Incident]:
        yield from self._by_state()
        for ref in self.noted:
            if not self.served.get(ref):
                continue
            names = tuple(r for r in self.rows if self.config.key_ref_of(r) == ref and self.config.answers(r))
            began, provider = self.note_details.get(ref, (None, None))
            kind = "unknown_refusal"
            yield Incident(_id(kind, ref, began), kind, names, began, ref, provider)
        for key_id, kind in self.broken.items():
            key = self.keys[key_id]
            endpoint = address(self.providers[key.provider].address) if kind == "company_key_moved" else None
            occurrence = _id(kind, key_id, self.events.get(key_id), endpoint)
            names = defaultdict(list)
            if key.provider is not None:
                for row in self.config.row_infos():
                    names[canonical(self.providers, row.model_provider, row.model_id)].append(row.name)
            else:
                for name, model in self.served.get(KeyRef("company", key.id), {}).items():
                    names[None, model].append(name)
            models = [m.name for m in key.named]
            for model in key.models:
                models.extend(names.get(canonical(self.providers, key.provider, model), [model]))
            models = list(dict.fromkeys(models))
            yield Incident(occurrence, kind, tuple(models), subject=KeyRef("company", key_id), provider=key.provider)

    def _meanwhile(self, row: str, unknown: bool) -> dict:
        entry = None if unknown else self.answering(row)
        route = None
        if entry:
            company_id = self.config.key_of(entry)
            if company_id:
                route = dict(kind="company", key=company_id, model_provider=self.keys[company_id].provider)
            else:
                model = self.config.get_model_config(entry)
                route = dict(kind="provider", model_provider=getattr(model, "model_provider", None))
        return dict(model=row, answered_by=self.config.row_of(entry) if entry else None, through=route)

    def _project(self, issue: Incident) -> dict:
        target = None
        if ref := issue.subject:
            target = dict(kind=ref.kind, model_provider=issue.provider)
            if ref.kind == "company":
                if len({s.key for s in issue.states}) <= 1:
                    target["id"] = ref.ref
                target["model_provider"] = self.keys[ref.ref].provider

        unknown = issue.kind == "unknown_refusal"
        offline = issue.kind in ("company_key_moved", "company_key_unreadable")
        answers = [] if offline else [self._meanwhile(row, unknown) for row in issue.rows]
        nobody = not any(item["answered_by"] for item in answers)
        if unknown or offline:
            nobody = not any(self.config.answers(r) and (not unknown or self.config.key_ref_of(r) != issue.subject) for r in self.rows)
        alternate = None
        for item in answers:
            via = item["through"]
            if via and via["kind"] == "company" and item["answered_by"] == item["model"]:
                alternate = {"id": via["key"], "model_provider": via["model_provider"]}
                break
        return dict(
            id=issue.id,
            kind=issue.kind,
            since=issue.since,
            key=target,
            models=list(issue.rows),
            meanwhile=answers,
            answering_key=alternate,
            nobody_can_reply=nobody,
            provider_keeps_keys=self.managed,
            asks=issue.kind != "default_unanswered" or nobody,
        )

    def asks(self) -> bool:
        return not self.rows or any(item.kind != "default_unanswered" or self.answering(self.default) is None for item in self.incidents())

    def summary(self) -> dict:
        issues = sorted(self.incidents(), key=lambda i: (i.since or datetime.max.replace(tzinfo=UTC), i.kind, i.id))
        notices = [self._project(issue) for issue in issues]
        return dict(switched_on=len(self.rows), asks_for_administrator=self.asks(), notices=notices)

    def targets(self, issue: Incident) -> Iterable[CheckTarget]:
        if issue.kind == "unknown_refusal":
            if target := key_states.target_of_key(self.base, issue.subject):
                yield target
        elif issue.kind == "model_gone":
            seen = set()
            for state in issue.states:
                for target in key_states.targets_asked(self.base, state, self.states):
                    if (target.key, target.model) not in seen:
                        yield target
                        seen.add((target.key, target.model))
        else:
            for state in issue.states:
                if target := key_states.target_of(self.base, state, "asked", self.states):
                    yield target
                    if state.model is None:
                        return


def in_memory(config: AppConfig) -> Overview:
    return Overview(config, company_keys.held(), key_states.held_states(), key_states.noted())

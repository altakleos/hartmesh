"""Deployment-owned brief templates, independent of enrolled agent resources."""

import logging

from deerflow.agent_instances.contract import JobChanged
from deerflow.config import synth_start
from deerflow.config.app_config import get_app_config
from deerflow.config.tenant_bundle import configured_tenant_bundle
from deerflow.config.ui_config import RoleConfig
from deerflow.skills.types import SkillCategory

logger = logging.getLogger(__name__)
_last_skill_problems: tuple[str, ...] | None = None


def role_templates() -> list[dict]:
    """Read current operator data; advertise only enabled public skill references."""
    if synth_start.SYNTH_START_READY:
        return roles_and_jobs()["roles"]
    config = get_app_config()
    bundle = configured_tenant_bundle(config.tenant_bundle.path)
    roles = bundle.roles if bundle.roles is not None else config.ui.roles
    source = "tenant bundle: roles.json" if bundle.roles is not None else "ui.roles"
    return _with_public_skills(config, roles, source)


def roles_and_jobs() -> dict[str, list[dict]]:
    """The jobs of this installation, and the same list as the readers of roles take it: in English.

    Whoever creates a synth from a job sends its ``digest`` back, so that nobody gets another job than the one they read.
    """
    from deerflow.config.job_catalog import digest_of

    _found, jobs, rows = _read_jobs()
    shown = [job.shown() for job in jobs]
    return {"roles": rows, "jobs": [{**job, "digest": digest_of(job)} for job in shown]}


def listed_job(job_id: str, digest: str):
    """The job a person read, with every need it has, and the settings it gives a synth; or ``JobChanged``."""
    from deerflow.config.job_catalog import digest_of

    found, jobs, rows = _read_jobs()
    for job, row in zip(jobs, rows, strict=True):
        if job.id == job_id and digest_of(job.shown()) == digest:
            whole = next(entry for entry in found.jobs if entry.id == job_id)
            return whole, {name: row[name] for name in ("skills", "work_policy") if row[name] is not None}
    raise JobChanged()


def _read_jobs():
    """The list that counts, those of its jobs that are shown, and their rows as roles."""
    from deerflow.config.job_catalog import load_jobs
    from deerflow.mcp.service_catalog import current_service_catalog

    config, catalogue = get_app_config(), current_service_catalog()
    found = load_jobs(config.product_pack.path, config.tenant_bundle.path, config.ui.roles, catalogue)
    jobs = found.listed(catalogue)
    roles = [RoleConfig(id=job.id, name=job.title["en"], description=job.text["en"], soul=job.instructions["en"], skills=list(job.skills), work_policy=job.work_policy) for job in jobs]
    source = {"customer": "tenant bundle: roles.json", "pack": "product pack: roles.json", "release": "ui.roles"}[found.source]
    return found, jobs, _with_public_skills(config, roles, source, found.problems, names=[f"job {job.id}" for job in jobs])


def public_skills(names) -> list[str]:
    """Those of these skills that a role may name now."""
    return [name for name in names if name in _public(get_app_config())] if names else []


def _public(config) -> set[str]:
    from deerflow.agents.lead_agent.prompt import get_enabled_skills_for_config

    return {skill.name for skill in get_enabled_skills_for_config(config, user_id=None) if skill.category == SkillCategory.PUBLIC}


def _with_public_skills(config, roles, source: str, told: tuple[str, ...] = (), names: list[str] | None = None) -> list[dict]:
    """The rows of these roles. What is wrong is journalled once per change, with what the reader ``told``."""
    global _last_skill_problems
    public = _public(config) if any(role.skills for role in roles) else set()
    result, problems = [], list(told)
    for index, role in enumerate(roles):
        row = role.model_dump(mode="json")
        row["skills"] = [name for name in role.skills if name in public]
        if len(row["skills"]) != len(role.skills):
            problems.append(f"{source}: {names[index]}: skills: unknown skill" if names else f"{source}: {index}.skills: unknown skill")
        result.append(row)
    current = tuple(problems)
    if current != _last_skill_problems:
        _last_skill_problems = current
        for problem in current:
            logger.warning("%s", problem)
    return result

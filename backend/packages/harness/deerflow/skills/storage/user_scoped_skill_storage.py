"""User-scoped SkillStorage that isolates custom skills per user.

Custom skills are stored under ``{base_dir}/users/{user_id}/skills/custom/``
instead of the global ``{base_dir}/skills/custom/``. Public skills are still
read from the global ``{base_dir}/skills/public/`` (read-only).

Layout::

    <host_root>/public/<name>/SKILL.md                   ← global, read-only
    <user_custom_root>/<name>/SKILL.md                   ← per-user, read-write
    <integrations_root>/<provider>/<name>/SKILL.md       ← global, read-only
    <user_custom_root>/.history/<name>.jsonl             ← per-user history
    <user_skills_root>/_skill_states.json                ← per-user enabled state
    <global_custom_root>/<name>/SKILL.md                 ← legacy fallback, read-only

Fallback: when a user has no custom skills yet, global ``skills/custom/``
skills are yielded as ``SkillCategory.LEGACY`` (read-only) so they are
visible but cannot be edited/deleted by the user. This preserves backward
compatibility during migration without leaking mutable access to legacy
skills. Legacy skills are mounted at ``/mnt/skills/legacy/<name>/`` in
the sandbox so their supporting files (references, templates, scripts,
assets) are accessible to the agent.

Enabled/disabled state for CUSTOM and LEGACY skills is stored per-user in
``_skill_states.json`` (keyed by skill name). PUBLIC skill state remains
global in ``extensions_config.json``. This prevents cross-user bleed when
two users own same-named custom skills.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import os
import re
import shutil
import tempfile
from collections.abc import Iterable
from pathlib import Path

from deerflow.constants import DEFAULT_SKILLS_CONTAINER_PATH
from deerflow.skills.diagnostics import SkillLoadDiagnostic
from deerflow.skills.parser import parse_skill_file
from deerflow.skills.permissions import make_skill_written_path_sandbox_readable
from deerflow.skills.storage.local_skill_storage import LocalSkillStorage
from deerflow.skills.storage.skill_storage import SKILL_MD_FILE, walk_skill_directories
from deerflow.skills.types import SkillCategory
from deerflow.utils.atomic_write import cleanup_failed_atomic_write
from deerflow.utils.host_paths import extended_length_path

logger = logging.getLogger(__name__)


class UserScopedSkillStorage(LocalSkillStorage):
    """Skill storage with per-user isolation for custom skills.

    Inherits all public-skill behaviour from :class:`LocalSkillStorage`
    (reading from ``_host_root/public/``). Custom-skill paths are
    redirected to ``_user_custom_root`` so each user's custom skills
    live in their own directory tree.

    Fallback: when the user's custom directory is empty and the global
    ``skills/custom/`` has content, those legacy skills are loaded as
    ``SkillCategory.LEGACY`` — they appear in listings but are treated
    as read-only (cannot be edited/deleted). This preserves backward
    compatibility during migration without giving users mutable access
    to other users' legacy skills.

    **Design note**: once a user creates their first custom skill, the
    per-user directory exists and the global custom fallback no longer
    applies — LEGACY skills disappear from that user's listing. This is
    intentional (shadow-mount semantics: the user's own directory
    shadows the global one).
    """

    def __init__(
        self,
        user_id: str,
        host_path: str | None = None,
        container_path: str = DEFAULT_SKILLS_CONTAINER_PATH,
        app_config=None,
    ) -> None:
        super().__init__(host_path=host_path, container_path=container_path, app_config=app_config)

        from deerflow.config.paths import _validate_user_id, get_paths

        self._user_id = _validate_user_id(user_id)
        paths = get_paths()
        self._paths = paths
        self._user_custom_root: Path = paths.user_custom_skills_dir(self._user_id)
        self._integrations_root: Path = paths.integration_skills_dir()
        self._user_skills_root: Path = paths.user_skills_dir(self._user_id)
        self._global_custom_root: Path = self._host_root / SkillCategory.CUSTOM.value
        self._skill_states_file: Path = self._user_skills_root / "_skill_states.json"

    @property
    def skill_origins_file(self) -> Path:
        return self._user_skills_root / "_skill_origins.json"

    @staticmethod
    def _validate_origin(origin: dict) -> dict:
        keys = {"source_id", "source_name", "source_category", "revision"}
        if not isinstance(origin, dict) or set(origin) != keys or not all(isinstance(value, str) for value in origin.values()):
            raise ValueError("Invalid private skill origin metadata.")
        source_name = LocalSkillStorage.validate_skill_name(origin["source_name"])
        category = origin["source_category"]
        identifier = origin["source_id"]
        if (
            source_name != origin["source_name"]
            or category not in {"public", "legacy", "integrations"}
            or not identifier.startswith(category + ":")
            or len(identifier) > 256
            or any(ord(c) < 32 for c in identifier)
            or not re.fullmatch(r"[0-9a-f]{64}", origin["revision"])
        ):
            raise ValueError("Invalid private skill origin metadata.")
        return dict(origin)

    def _read_skill_origins(self) -> dict[str, dict]:
        self._require_private_writable_path(self.skill_origins_file)
        try:
            with extended_length_path(self.skill_origins_file).open("rb") as file:
                raw = file.read(262145)
        except FileNotFoundError:
            return {}
        try:
            if len(raw) > 262144:
                raise ValueError("Private skill origin metadata exceeds its limit.")
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict) or set(data) != {"version", "origins"} or type(data["version"]) is not int or data["version"] != 1 or not isinstance(data["origins"], dict) or len(data["origins"]) > 2048:
                raise ValueError("Invalid private skill origin metadata.")
            result = {}
            for name, origin in data["origins"].items():
                if self.validate_skill_name(name) != name:
                    raise ValueError("Invalid private skill origin name.")
                result[name] = self._validate_origin(origin)
            return result
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, KeyError) as exc:
            raise ValueError("Invalid private skill origin metadata.") from exc

    def get_skill_origin(self, name: str) -> dict | None:
        return self._read_skill_origins().get(self.validate_skill_name(name))

    def _set_skill_origin(self, name: str, origin: dict | None) -> None:
        """Caller holds the owner projection mutation lock before publication."""
        name = self.validate_skill_name(name)
        origins = self._read_skill_origins()
        if origin is None:
            if name not in origins:
                return
            del origins[name]
        else:
            origins[name] = self._validate_origin(origin)
        encoded = json.dumps({"version": 1, "origins": origins}, ensure_ascii=False).encode("utf-8")
        if len(encoded) > 262144:
            raise ValueError("Private skill origin metadata exceeds its limit.")
        self._user_skills_root.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile("wb", dir=self._user_skills_root, prefix=".skill-origin-", delete=False) as file:
                temporary = Path(file.name)
                file.write(encoded)
            temporary.replace(self.skill_origins_file)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def require_new_private_name(self, name: str, *, allow_baseline_override: bool = False) -> None:
        from deerflow.skills.private_variants import provider_skill_sources

        name = self.validate_skill_name(name)
        if allow_baseline_override is not True and any(source["name"] == name for source in provider_skill_sources(self)):
            raise ValueError("Shadowing a provider baseline requires explicit override consent; prefer a distinct private name.")

    # ------------------------------------------------------------------
    # Per-user skill enabled state (CUSTOM / LEGACY only)
    # ------------------------------------------------------------------

    def _read_skill_states(self) -> dict[str, dict[str, bool]]:
        """Read per-user skill enabled states from ``_skill_states.json``.

        Returns a dict keyed by skill name, each value being
        ``{"enabled": True/False}``.  Returns an empty dict if the file
        does not exist or cannot be decoded.

        Undecodable bytes degrade to "no overrides", i.e. FAIL OPEN: every
        skill the user had disabled reads as enabled again.  That matches what
        malformed JSON already did, and it is deliberate - the alternative,
        denying every custom skill, locks a user out of their own tree over one
        stray byte.  ``sandbox/tools.py::_is_disabled_skill_path`` says corrupt
        state must fail CLOSED on purpose: it decides access for one already
        named skill, where denying is the safe verdict.  The two are not in
        conflict; do not "align" them without deciding which side loses data.
        """
        states_file = extended_length_path(self._skill_states_file)
        if not states_file.exists():
            return {}
        try:
            with open(states_file, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
            # A decode failure means the user's disabled set is discarded, and the
            # next toggle rewrites this file: keep the reason in the log.
            logger.warning("Failed to read skill states file %s: %s", self._skill_states_file, exc)
        return {}

    def _require_private_writable_path(self, target: Path) -> None:
        """Linked operator packages remain readable, never customer writable."""
        base = self._paths.base_dir
        try:
            relative = target.relative_to(base)
            target.relative_to(self._user_skills_root)
        except ValueError:
            raise ValueError("Private skill mutation requires an owner path; linked packages are read-only.") from None
        current = extended_length_path(base)
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise ValueError("Linked private skill paths are read-only.")

    def remove_custom_skill_file(self, name: str, relative_path: str) -> str | None:
        self._require_private_writable_path(self.get_skill_history_file(name))
        self._require_private_writable_path(self.get_custom_skill_dir(name) / relative_path)
        return super().remove_custom_skill_file(name, relative_path)

    def delete_custom_skill(self, name: str, *, history_meta: dict | None = None) -> None:
        target = self.get_custom_skill_dir(name)
        if not target.is_symlink():
            return super().delete_custom_skill(name, history_meta=history_meta)
        # An owner's alias may be removed without modifying its operator tree.
        self._require_private_writable_path(target.parent)
        self._require_private_writable_path(self.get_skill_history_file(name))
        with self._skill_projection_mutation(remove=((SkillCategory.CUSTOM, Path(name)),)):
            if history_meta is not None:
                self.append_history(name, {**history_meta, "prev_content": self.read_custom_skill(name)})
            if not target.is_symlink():
                raise ValueError("Linked package changed during alias deletion.")
            target.unlink()

    def append_history(self, name: str, record: dict) -> None:
        self._require_private_writable_path(self.get_skill_history_file(name))
        super().append_history(name, record)

    def _commit_skill_install(self, skill_dir: Path, skill_name: str, custom_dir: Path, target: Path, *, origin: dict | None = None, allow_baseline_override: bool = False) -> None:
        from deerflow.skills.installer import SkillAlreadyExistsError, _move_staged_skill_into_reserved_target

        self._require_private_writable_path(self.get_skill_history_file(skill_name))
        self._require_private_writable_path(target)
        self._require_private_writable_path(self.skill_origins_file)
        with self._skill_projection_mutation():
            if target.exists():
                raise SkillAlreadyExistsError(f"Skill '{skill_name}' already exists")
            self.require_new_private_name(skill_name, allow_baseline_override=allow_baseline_override)
            previous_origin = self.get_skill_origin(skill_name)
            try:
                with tempfile.TemporaryDirectory(prefix=f".installing-{skill_name}-", dir=custom_dir) as staging_root:
                    staging_target = Path(staging_root) / skill_name
                    shutil.copytree(skill_dir, staging_target)
                    # The source ceiling exists before the package can be discovered.
                    self._set_skill_origin(skill_name, origin)
                    _move_staged_skill_into_reserved_target(staging_target, target)
                make_skill_written_path_sandbox_readable(custom_dir, target)
            except BaseException:
                if not target.exists():
                    self._set_skill_origin(skill_name, previous_origin)
                raise

    def _write_skill_states(self, states: dict[str, dict[str, bool]]) -> None:
        """Persist per-user skill enabled states to ``_skill_states.json``.

        Atomic write via a temp file in the same directory followed by
        ``Path.replace`` (POSIX-atomic on the same filesystem). Without this,
        a crash/SIGTERM/disk-full mid-write would leave the file truncated
        or empty; ``_read_skill_states`` would then return ``{}`` and
        ``get_skill_enabled_state`` would silently re-enable every skill
        the user had disabled. Mirrors the pattern used by
        ``LocalSkillStorage.write_custom_skill`` in this same module.
        """
        self._require_private_writable_path(self._skill_states_file)
        self._user_skills_root.mkdir(parents=True, exist_ok=True)
        fd, tmp_path_str = tempfile.mkstemp(
            dir=str(self._user_skills_root),
            prefix=".skill_states_",
            suffix=".json.tmp",
        )
        tmp_path = Path(tmp_path_str)
        try:
            handle = os.fdopen(fd, "w", encoding="utf-8", newline="")
            fd = None  # The file object now owns the descriptor.
            with handle:
                json.dump(states, handle, indent=2)
            tmp_path.replace(self._skill_states_file)
        except BaseException:
            cleanup_failed_atomic_write(tmp_path, fd)
            raise

    def get_skill_enabled_state(self, skill_name: str) -> bool:
        """Return the enabled state for a custom/legacy skill.

        Default is ``True`` (newly created skills are enabled by default).
        """
        states = self._read_skill_states()
        entry = states.get(skill_name)
        if entry is None:
            return True
        return entry.get("enabled", True)

    def set_skill_enabled_state(self, skill_name: str, enabled: bool) -> None:
        """Set the enabled state for a custom/legacy skill and persist."""
        removal_names = (skill_name,) if not enabled else ()
        with self._skill_projection_mutation(remove_names=removal_names, names=(skill_name,)):
            states = self._read_skill_states()
            states[skill_name] = {"enabled": enabled}
            self._write_skill_states(states)

    # ------------------------------------------------------------------
    # Path helpers — redirect custom skill paths to user directory
    # ------------------------------------------------------------------

    def get_custom_skill_dir(self, name: str) -> Path:
        """Per-user custom skill directory: ``<user_custom_root>/<name>/``."""
        normalized_name = self.validate_skill_name(name)
        return self._user_custom_root / normalized_name

    def get_custom_skill_file(self, name: str) -> Path:
        """Per-user custom SKILL.md path."""
        return self.get_custom_skill_dir(name) / SKILL_MD_FILE

    def get_skill_history_file(self, name: str) -> Path:
        """Per-user custom skill history: ``<user_custom_root>/.history/<name>.jsonl``."""
        normalized_name = self.validate_skill_name(name)
        return self._user_custom_root / ".history" / f"{normalized_name}.jsonl"

    # ------------------------------------------------------------------
    # Enabled state — override to use per-user state for custom/legacy
    # ------------------------------------------------------------------

    def load_skills(self, *, enabled_only: bool = False) -> list:
        from deerflow.skills.mutations.guard import managed_read

        with managed_read(self):
            return self._load_skills_unlocked(enabled_only=enabled_only)

    def _load_skills_unlocked(self, *, enabled_only: bool = False) -> list:
        """Discover all skills and merge enabled state per isolation scope.

        Delegates skill discovery and PUBLIC enabled-state to
        :meth:`LocalSkillStorage.load_skills` (which reads from the
        overridden ``_iter_skill_files``).  Then overrides CUSTOM/LEGACY
        enabled state with per-user ``_skill_states.json`` so that two
        users each owning a same-named custom skill can toggle independently.

        Calling ``super().load_skills()`` preserves the full template-method
        flow (discover → global enabled-state merge → filter → sort) so
        that patching ``LocalSkillStorage.load_skills`` in tests still
        intercepts the call.
        """
        # Let the parent do full discovery + global enabled-state merge.
        # The overridden _iter_skill_files() routes custom reads to
        # _user_custom_root and legacy reads to _global_custom_root.
        skills = super().load_skills(enabled_only=False)

        # Override enabled state for CUSTOM / LEGACY with per-user state,
        # ANDed with the global extensions_config default. This preserves a
        # pre-upgrade global disable of a shared custom/legacy skill from
        # being silently re-enabled by an absent per-user entry, while still
        # letting the per-user state override the global default when both
        # are present. PUBLIC skill state remains governed solely by
        # extensions_config (handled by ``super().load_skills`` above). Re-read
        # from disk here too so another worker's update cannot be masked by
        # this process's singleton cache while rebuilding a user projection.
        from deerflow.config.extensions_config import ExtensionsConfig, _describe_load_failure

        try:
            extensions_config = ExtensionsConfig.from_file()
        except Exception as e:
            # Same degraded mode as ``LocalSkillStorage.load_skills``: a config
            # that cannot be read says nothing about which skills are enabled,
            # so the per-user AND cannot be evaluated. Raising here would take
            # the whole user-scoped listing down over an unrelated defect in the
            # file, so fail closed instead — every skill is listed, none is
            # enabled. ``from_file`` resolves ``$VAR`` placeholders before
            # validation, so only the failure shape is safe to log (see
            # ``_describe_load_failure``).
            logger.warning("Failed to load extensions config; treating every user-scoped skill as disabled (%s)", _describe_load_failure(e))
            skills = [dataclasses.replace(s, enabled=False) for s in skills]
        else:
            # Private provenance and state errors must remain visible rather
            # than being mistaken for an unreadable extensions config.
            origins = self._read_skill_origins()
            baseline_names = set()
            if any(s.category == SkillCategory.CUSTOM for s in skills):
                from deerflow.skills.parser import parse_skill_file

                for category, root, path in self._iter_skill_files():
                    if category == SkillCategory.CUSTOM:
                        continue
                    baseline = parse_skill_file(path, category=category, relative_path=path.parent.relative_to(root))
                    if baseline is not None:
                        baseline_names.add(baseline.name)
            skills = [
                dataclasses.replace(
                    s,
                    enabled=self.get_skill_enabled_state(s.name)
                    and extensions_config.is_skill_enabled(s.name, s.category.value if hasattr(s.category, "value") else s.category)
                    and (s.name not in origins or extensions_config.is_skill_enabled(origins[s.name]["source_name"], origins[s.name]["source_category"])),
                    origin=origins.get(s.name) if s.category == SkillCategory.CUSTOM else None,
                    overrides_baseline=s.category == SkillCategory.CUSTOM and s.name in baseline_names,
                )
                if dataclasses.is_dataclass(s) and not isinstance(s, type) and (s.category.value if hasattr(s.category, "value") else s.category) != SkillCategory.PUBLIC.value
                else s
                for s in skills
            ]
        if enabled_only:
            skills = [s for s in skills if s.enabled]

        return skills

    # ------------------------------------------------------------------
    # Skill iteration — public from global, custom from user dir + fallback
    # ------------------------------------------------------------------

    def public_skill_exists(self, name: str) -> bool:
        """Check if a skill exists as public **or** as a global-custom fallback.

        The global ``skills/custom/`` directory contains legacy skills that
        are presented as ``SkillCategory.LEGACY`` to users who have no
        per-user custom skills yet. This override ensures those skills are
        recognised as "read-only" so ``ensure_custom_skill_is_editable``
        can give a helpful error message instead of ``FileNotFoundError``.
        """
        normalized_name = self.validate_skill_name(name)
        # Standard public check
        if (self._host_root / SkillCategory.PUBLIC.value / normalized_name / SKILL_MD_FILE).exists():
            return True
        # Global custom fallback check (legacy skills visible to all users)
        if (self._global_custom_root / normalized_name / SKILL_MD_FILE).exists():
            return True
        return False

    def ensure_custom_skill_is_editable(self, name: str) -> None:
        """Override to handle global-custom fallback skills gracefully.

        When a user tries to edit/delete a legacy global-custom skill (one
        that appears as ``SkillCategory.LEGACY`` due to fallback), we tell
        them to create their own version rather than raising a confusing
        ``FileNotFoundError``.
        """
        self._require_private_writable_path(self.get_skill_history_file(name))
        self._require_private_writable_path(self.get_custom_skill_dir(name))
        if self.custom_skill_exists(name):
            return
        # Check both public and global-custom fallback
        normalized_name = self.validate_skill_name(name)
        is_global_public = (self._host_root / SkillCategory.PUBLIC.value / normalized_name / SKILL_MD_FILE).exists()
        is_global_custom_fallback = (self._global_custom_root / normalized_name / SKILL_MD_FILE).exists()
        if is_global_public:
            raise ValueError(f"'{name}' is a built-in skill. Use the skill_manage tool to create your own version — it will shadow the built-in one.")
        is_integration = any((candidate / SKILL_MD_FILE).exists() for candidate in self._integrations_root.glob(f"*/{normalized_name}") if candidate.is_dir())
        if is_global_custom_fallback:
            raise ValueError(f"'{name}' is a legacy shared skill (not editable). To customise it, create your own version with the same name — it will shadow the shared one.")
        if is_integration:
            raise ValueError(f"'{name}' is a managed integration skill and cannot be edited. Create a custom skill with another name if you need a modified workflow.")
        raise FileNotFoundError(f"Custom skill '{name}' not found.")

    def load_custom_skill_diagnostics(self) -> list[SkillLoadDiagnostic]:
        """Scan only owned packages; legacy/shared and external links are excluded.

        Unlike runtime discovery's external-package compatibility, management
        diagnostics cannot establish ownership outside the caller's custom root.
        Root ancestors must not redirect into another user's storage either.
        """
        from deerflow.skills.mutations.guard import managed_read

        with managed_read(self):
            root = self._user_custom_root
            expected = self._paths.base_dir.resolve() / "users" / self._user_id / "skills" / "custom"
            if root.resolve() != expected or not root.is_dir():
                return []
            diagnostics: list[SkillLoadDiagnostic] = []
            for current, dirs, files in walk_skill_directories(root):
                package_dir = Path(current)
                if not package_dir.resolve().is_relative_to(expected):
                    dirs.clear()
                    continue
                dirs[:] = sorted(name for name in dirs if not name.startswith("."))
                if SKILL_MD_FILE not in files:
                    continue
                dirs.clear()
                try:
                    skill_file = (package_dir / SKILL_MD_FILE).resolve(strict=True)
                    if not skill_file.is_relative_to(expected):
                        continue
                    # Preserve the logical SKILL.md name for owned internal links.
                    parse_skill_file(package_dir / SKILL_MD_FILE, SkillCategory.CUSTOM, package_dir.relative_to(root), diagnostics=diagnostics)
                except (OSError, RuntimeError):
                    # A concurrently removed/retargeted package is not a YAML error.
                    continue
            return diagnostics

    def _iter_skill_files(self) -> Iterable[tuple[SkillCategory, Path, Path]]:
        # 1. Public skills: always from global root
        public_path = self._host_root / SkillCategory.PUBLIC.value
        if extended_length_path(public_path).is_dir():
            for current_root, dir_names, file_names in walk_skill_directories(public_path):
                dir_names[:] = sorted(name for name in dir_names if not name.startswith("."))
                if SKILL_MD_FILE not in file_names:
                    continue
                dir_names.clear()
                yield SkillCategory.PUBLIC, public_path, Path(current_root) / SKILL_MD_FILE

        # Existing integration packs retain their ordering. Explicit operator
        # provider packs have stable precedence over legacy fallback.
        integration_path = self._integrations_root
        yield from self._iter_category_files(SkillCategory.INTEGRATION, integration_path, exclude_provider=True)
        custom_files = iter(self._iter_category_files(SkillCategory.CUSTOM, self._user_custom_root))
        first_custom = next(custom_files, None)
        if first_custom is None:
            yield from self._iter_category_files(SkillCategory.LEGACY, self._global_custom_root)
        yield from self._iter_category_files(SkillCategory.INTEGRATION, integration_path / "provider", category_root=integration_path)
        if first_custom is not None:
            yield first_custom
            yield from custom_files

    @staticmethod
    def _iter_category_files(category, root, *, category_root=None, exclude_provider=False):
        if not extended_length_path(root).is_dir():
            return
        for current_root, dir_names, file_names in walk_skill_directories(root):
            dir_names[:] = sorted(name for name in dir_names if not name.startswith(".") and not (exclude_provider and Path(current_root) == root and name == "provider"))
            if SKILL_MD_FILE not in file_names:
                continue
            dir_names.clear()
            yield category, category_root or root, Path(current_root) / SKILL_MD_FILE

    # ------------------------------------------------------------------
    # Install — redirect custom_dir to user directory
    # ------------------------------------------------------------------

    async def ainstall_skill_from_archive(self, archive_path: str | Path, *, allow_baseline_override: bool = False, origin: dict | None = None, source_check=None, name_check=None) -> dict:
        from deerflow.utils.file_io import await_drained

        return await await_drained(self._ainstall_skill_from_archive(archive_path, allow_baseline_override=allow_baseline_override, origin=origin, source_check=source_check, name_check=name_check))

    async def _ainstall_skill_from_archive(self, archive_path, *, allow_baseline_override, origin, source_check, name_check):
        from deerflow.skills.installer import _scan_skill_archive_contents_or_raise

        logger.info("Installing skill from %s for user %s", archive_path, self._user_id)
        path = Path(archive_path)
        custom_dir = self._user_custom_root

        # Ensure user custom directory exists. This is filesystem work too, so
        # it goes through the same worker-thread discipline as the phases below
        # — the install route awaits this coroutine on the Gateway event loop.
        await asyncio.to_thread(self._require_private_writable_path, custom_dir)
        await asyncio.to_thread(custom_dir.mkdir, parents=True, exist_ok=True)

        # The per-file security scan is an async LLM call and must stay on the
        # event loop; every filesystem phase around it runs in a worker thread.
        tmp = await asyncio.to_thread(tempfile.mkdtemp)
        try:
            skill_dir, skill_name, target = await asyncio.to_thread(self._prepare_skill_archive, path, Path(tmp), custom_dir, archive_path)

            if name_check is not None:
                await name_check(skill_name)
            await asyncio.to_thread(self.require_new_private_name, skill_name, allow_baseline_override=allow_baseline_override)
            await _scan_skill_archive_contents_or_raise(skill_dir, skill_name, app_config=self._app_config)
            if source_check is not None:
                await asyncio.to_thread(source_check)

            await asyncio.to_thread(self._commit_skill_install, skill_dir, skill_name, custom_dir, target, origin=origin, allow_baseline_override=allow_baseline_override)
            logger.info("Skill %r installed to %s for user %s", skill_name, target, self._user_id)
        finally:
            try:
                await asyncio.wait_for(
                    asyncio.to_thread(self._cleanup_install_tmp, tmp),
                    timeout=5.0,
                )
            except TimeoutError:
                logger.warning("Timed out cleaning up skill install temp dir %s", tmp)

        return {
            "success": True,
            "skill_name": skill_name,
            "message": f"Skill '{skill_name}' installed successfully for user '{self._user_id}'",
        }

    # ------------------------------------------------------------------
    # Write — ensure user custom dir exists before writing
    # ------------------------------------------------------------------

    def write_custom_skill(self, name: str, relative_path: str, content: str) -> None:
        with self._skill_projection_mutation(names=(name,)):
            self._require_private_writable_path(self.get_skill_history_file(name))
            self._require_private_writable_path(self.get_custom_skill_dir(name) / relative_path)
            if not self.get_custom_skill_dir(name).exists():
                self._set_skill_origin(name, None)
            target = self.validate_relative_path(relative_path, self.get_custom_skill_dir(name))
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = None
            try:
                with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", delete=False, dir=str(target.parent)) as tmp_file:
                    tmp_path = Path(tmp_file.name)
                    tmp_file.write(content)
                tmp_path.replace(target)
                make_skill_written_path_sandbox_readable(self.get_custom_skill_dir(name), target)
            finally:
                if tmp_path is not None:
                    cleanup_failed_atomic_write(tmp_path)

    # ------------------------------------------------------------------
    # Public helpers
    # ------------------------------------------------------------------

    @property
    def user_id(self) -> str:
        """The user ID this storage is scoped to."""
        return self._user_id

    def get_user_custom_root(self) -> Path:
        """Host path to this user's custom skills root directory."""
        return self._user_custom_root

    def get_integrations_root(self) -> Path:
        """Host path to the global managed integration skills root directory."""
        return self._integrations_root

    def get_user_integrations_root(self) -> Path:
        """Compatibility alias for :meth:`get_integrations_root`."""
        return self.get_integrations_root()

    # ------------------------------------------------------------------
    # Path validation — accept public, per-user custom, and integration roots
    # ------------------------------------------------------------------

    def validate_skill_file_path(self, skill_file: Path) -> Path:
        """Accept files under the public, per-user custom, or integration root.

        Custom and managed integration skills live outside ``_host_root``, so
        the default implementation's single-root check would reject them.
        One-level package-directory symlinks under either configured custom-skill
        category root retain the operator-managed external-skill compatibility
        of the base storage.
        """
        if skill_file.is_symlink():
            raise ValueError(f"Resolved skill file {skill_file} must stay within the configured skill roots and cannot be a symlink.")
        resolved_file = skill_file.resolve()
        allowed_roots = (
            self._host_root.resolve(),
            self._user_custom_root.resolve(),
            self._integrations_root.resolve(),
        )
        for allowed_root in allowed_roots:
            try:
                resolved_file.relative_to(allowed_root)
                return resolved_file
            except ValueError:
                continue
        if any(self._is_external_skill_directory_symlink(skill_file, custom_root) for custom_root in (self._user_custom_root, self._global_custom_root)):
            return resolved_file
        raise ValueError(
            f"Resolved skill file {resolved_file} must stay within the global skills root "
            f"({self._host_root.resolve()}), the per-user custom root "
            f"({self._user_custom_root.resolve()}), or the managed integration skills root "
            f"({self._integrations_root.resolve()})."
        )

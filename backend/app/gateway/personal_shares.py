"""Project a person's proven Company copies onto their own file metadata."""

from datetime import datetime

from pydantic import BaseModel

from app.gateway.authz import get_auth_context
from deerflow.config.paths import USER_FILES_VIRTUAL_PREFIX, get_paths
from deerflow.features.paths import FeaturePaths
from deerflow.files import resolve_shared_file, resolve_user_file
from deerflow.files.shared_attribution import observed_file
from deerflow.files.store import StoreError, selected_revision
from deerflow.spaces.contract import Permission
from deerflow.utils.file_io import run_file_io


class PersonalShare(BaseModel):
    publication_id: str
    path: str
    published_at: datetime
    current: bool
    can_remove: bool
    revision: str | None = None


async def personal_shares(request, owner, entries) -> dict[str, PersonalShare]:
    repo = getattr(request.app.state, "shared_publications_repo", None)
    if not entries or repo is None:
        return {}
    paths = get_paths()
    if isinstance(paths, FeaturePaths):
        from app.gateway.storage_features import current_feature_service

        try:
            paths.shared_dir()
        except PermissionError:
            return {}
        share_space = await current_feature_service(request, "hm.shared").resource()
        removal_available = share_space.status == "active" and bool(share_space.permissions & Permission.EXPORT)
    else:
        removal_available = True
    auth = get_auth_context(request)
    can_remove = bool(removal_available and auth and auth.has_permission("threads", "delete"))
    by_source = {f"{USER_FILES_VIRTUAL_PREFIX}/{entry.path}": entry for entry in entries}
    candidates = await repo.live_personal_sources(owner, list(by_source))
    if not candidates:
        return {}

    records = await repo.live_publications(paths=list({row["path"] for row in candidates}))

    def observe():
        matches = {}
        for candidate in candidates:
            entry = by_source[candidate["from_path"]]
            latest = records.get(candidate["path"])
            if entry.path in matches or latest is None or latest["publication_id"] != candidate["publication_id"]:
                continue
            try:
                copy = observed_file(resolve_shared_file(candidate["path"]), use_cache=True)
            except (OSError, StoreError):
                continue
            if not copy.matches(candidate):
                continue
            current = False
            if entry.size == candidate["size"]:
                try:
                    current = observed_file(resolve_user_file(owner, entry.path), use_cache=True).matches(candidate)
                except (OSError, StoreError):
                    pass
            matches[entry.path] = PersonalShare(
                publication_id=candidate["publication_id"],
                path=candidate["path"],
                published_at=candidate["published_at"],
                current=current,
                can_remove=can_remove,
                revision=selected_revision(candidate["path"], copy.metadata) if isinstance(paths, FeaturePaths) else None,
            )
        return matches

    return await run_file_io(observe)

"""Select PR checks from the complete Git diff and the target branch's path policy."""

import json
import re
import subprocess
import sys

COMPONENTS = ("backend", "frontend", "compose", "docker")
FULL = {**dict.fromkeys(COMPONENTS, True), "specialized": ["*"]}
MANIFEST = ".github/pr-check-paths.json"
POLICY_FILES = {
    MANIFEST,
    ".github/CODEOWNERS",
    ".github/workflows/pr-check-scope.yml",
    ".github/workflows/pr-gate.yml",
    ".github/workflows/main-backend.yml",
    ".github/workflows/backend-unit-tests.yml",
    "scripts/check_backend_reuse.py",
    "backend/tests/test_backend_reuse.py",
    "backend/tests/test_pr_check_scope.py",
    "backend/tests/test_pr_gate.py",
    "scripts/check_pr_results.py",
    "scripts/pr_check_scope.py",
    ".github/telegram-extended.txt",
    "scripts/telegram_ci.py",
    "backend/tests/test_telegram_ci.py",
}
DOCUMENTATION = {
    "CODE_OF_CONDUCT.md",
    "README.md",
    "README_fr.md",
    "README_ja.md",
    "README_ko.md",
    "README_pt.md",
    "README_ru.md",
    "README_zh.md",
    "docs/OFFLINE_REPORT_PRESENTATION.md",
    "docs/TENANT_PRESENTATION.md",
    "docs/plans/2026-12-12-pr-merge-time.md",
}
PRESENTATION = {
    "frontend-hm/src/components/ui/badge.tsx",
    "frontend-hm/src/components/ui/separator.tsx",
    "frontend-hm/src/components/ui/skeleton.tsx",
    "frontend-hm/src/styles/globals.css",
}
REGULAR_CHANGES = {
    b"A": (b":000000", b"100644"),
    b"D": (b":100644", b"000000"),
    b"M": (b":100644", b"100644"),
}
COMMIT = re.compile(rb"[0-9a-f]{40}")


def git(*args: str) -> bytes:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, timeout=30
    ).stdout


def changed_paths(base: str, head: str) -> set[str]:
    """Use deletion plus addition for renames so neither path disappears."""
    if not COMMIT.fullmatch(base.encode()) or not COMMIT.fullmatch(head.encode()):
        raise ValueError("Expected full commit SHAs")
    ancestor = git("merge-base", "--all", base, head).strip()
    if not COMMIT.fullmatch(ancestor):
        raise ValueError("Expected one merge base")
    raw = git(
        "diff",
        "--raw",
        "-z",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "--no-relative",
        "--ignore-submodules=none",
        ancestor.decode(),
        head,
        "--",
    )
    records = raw.split(b"\0")
    if records[-1] or len(records) % 2 != 1:
        raise ValueError("Malformed Git diff")
    paths = set()
    for record, path in zip(records[:-1:2], records[1::2], strict=True):
        old_mode, new_mode, _, _, status = record.split()
        if not path or REGULAR_CHANGES.get(status) != (old_mode, new_mode):
            raise ValueError("Non-regular file change")
        paths.add(path.decode("utf-8"))
    return paths


def match_pattern(pattern: str) -> re.Pattern:
    """Compile the literal, single-star, and directory globstar forms used by our workflows."""
    if not isinstance(pattern, str) or not re.fullmatch(r"[A-Za-z0-9_.*/-]+", pattern):
        raise ValueError("Unsupported path pattern")
    parts = pattern.split("/")
    fragments = []
    for index, part in enumerate(parts):
        last = index == len(parts) - 1
        if part == "**":
            fragments.append(r".*" if last else r"(?:[^/]+/)*")
        else:
            if part in ("", ".", "..") or "**" in part:
                raise ValueError("Unsupported path pattern")
            fragments.append(re.escape(part).replace(r"\*", r"[^/]*"))
            if not last:
                fragments.append("/")
    return re.compile("".join(fragments), re.DOTALL)


def unique_keys(pairs: list[tuple]) -> dict:
    document = dict(pairs)
    if len(document) != len(pairs):
        raise ValueError("Duplicate manifest key")
    return document


def specialized_checks(base: str, paths: set[str]) -> list[str]:
    manifest = json.loads(
        git("show", f"{base}:{MANIFEST}"), object_pairs_hook=unique_keys
    )
    if not isinstance(manifest, dict) or not manifest:
        raise ValueError("Expected a path manifest")
    selected = []
    for workflow, patterns in manifest.items():
        if (
            not re.fullmatch(r"[a-z0-9-]+\.ya?ml", workflow)
            or not isinstance(patterns, list)
            or not patterns
        ):
            raise ValueError("Invalid workflow path rules")
        regexes = [match_pattern(pattern) for pattern in patterns]
        if any(regex.fullmatch(path) for regex in regexes for path in paths):
            selected.append(workflow)
    return sorted(selected)


def is_presentation(path: str) -> bool:
    return path in PRESENTATION or (
        path.startswith("frontend-hm/src/components/ui/") and path.endswith(".css")
    )


# Keep the allowlist narrow:
# no app routes, API clients, shared fixtures, build inputs or identity settings.
UI = re.compile(
    r"frontend-hm/(?:AGENTS\.md|src/components/ui/[\w-]+\.tsx?"
    r"|src/core/i18n/locales/[\w-]+\.ts"
    r"|tests/unit/components/[\w./-]+\.test\.tsx?"
    r"|tests/e2e/[\w-]+\.spec\.ts)"
)
INTERACTION = re.compile(
    r"frontend-hm/src/components/workspace/"
    r"(?:chats/chat-page|artifacts/(?:artifact-file-detail|artifact-file-list|context|returned-file-actions)"
    r"|input-box|recent-chat-list"
    r"|workspace-skip-link|thread-delete-dialog|workspace-nav-chat-list)\.tsx"
)


# Measure the next additions without changing any required outcomes.
PREVIEW_UI = {
    "frontend-hm/tests/e2e/utils/pressable-target.ts",
    "frontend-hm/tests/e2e/utils/shared-controls.tsx",
}
PREVIEW_INTERACTION = {
    "frontend-hm/src/components/ai-elements/prompt-input.tsx",
    "frontend-hm/src/components/workspace/instances/execution-notice.tsx",
    "frontend-hm/src/components/workspace/instances/file-refusal.tsx",
    "frontend-hm/src/components/workspace/instances/save-to-library.tsx",
}


# A change made only of these files can reduce the backend run. Changes to the
# backend, tooling, contracts, dependency versions and unrecognized paths stay full.
FRONTEND_SOURCE = re.compile(
    r"frontend-hm/(?:src|tests)/(?:[\w.()\[\]-]+/)*[\w.-]+\.(?:tsx?|css|mjs)"
)
SENSITIVE_FRONTEND = re.compile(
    r"(?:^|[/_.()\-])(?:api|auth|authentication|authorization|account|identity|session|"
    r"permissions?|security|channels?|credentials?|secrets?|tokens?|gateway|fixtures?|login|password)(?:$|[/_.()\-])",
    re.IGNORECASE,
)


def direct_telegram_change(base: str, head: str, paths: set[str]) -> bool:
    """Include both old and new sides, even for changes in shared UI files."""
    if any("telegram" in path.casefold() for path in paths):
        return True
    ancestor = git("merge-base", base, head).strip().decode("ascii")
    patch = git(
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-renames",
        "--no-color",
        "--unified=0",
        ancestor,
        head,
        "--",
        "frontend-hm/src",
    )
    if b"Binary files " in patch or any(
        line.startswith((b"+", b"-")) and b"telegram" in line.lower()
        for line in patch.splitlines()
    ):
        return True
    # Also check full blobs for imports and nested Telegram labels. Guidance,
    # browser fixtures and already approved interaction files are excluded from
    # this broader scan. Dedicated Telegram paths are always checked above.
    sources = sorted(
        p
        for p in paths
        if p.startswith("frontend-hm/src/")
        and not p.endswith("/AGENTS.md")
        and not INTERACTION.fullmatch(p)
    )
    if not sources:
        return False
    result = subprocess.run(
        [
            "git",
            "--literal-pathspecs",
            "grep",
            "-q",
            "-i",
            "-F",
            "-e",
            "telegram-bots",
            "-e",
            "/telegram/",
            "-e",
            "telegramBots",
            ancestor,
            head,
            "--",
            *sources,
        ],
        capture_output=True,
        timeout=30,
    )
    return result.returncode != 1  # Only a definite no-match is eligible.


def plan(
    base: str, head: str, *, preview: bool = False, merge_group: bool = False
) -> dict:
    paths = changed_paths(base, head)
    if not paths or paths & POLICY_FILES:
        return FULL
    specialized = specialized_checks(base, paths)
    frontend = paths - DOCUMENTATION
    if any(p.startswith("frontend-hm/") for p in paths) and not {
        "e2e-tests.yml",
        "replay-e2e.yml",
    }.issubset(specialized):
        return FULL
    broad = {**FULL, "specialized": specialized}
    ui_only = bool(frontend) and all(p.startswith("frontend-hm/") for p in frontend)
    if ui_only and (
        any(SENSITIVE_FRONTEND.search(p) for p in frontend)
        or direct_telegram_change(base, head, frontend)
    ):
        return broad
    other = {p for p in frontend if not is_presentation(p) and not UI.fullmatch(p)}
    if preview:
        other -= PREVIEW_UI
    if all(
        INTERACTION.fullmatch(p) or (preview and p in PREVIEW_INTERACTION)
        for p in other
    ):
        return {
            "frontend": bool(frontend),
            "backend": False,
            "compose": bool(other),
            "docker": bool(other),
            "specialized": specialized,
        }
    if ui_only and all(
        p in {"frontend-hm/AGENTS.md", "frontend-hm/src/AGENTS.md"}
        or FRONTEND_SOURCE.fullmatch(p)
        for p in frontend
    ):
        # Backend tests cannot import the product UI. They see it only by
        # reading the repository, so a run may leave out the Telegram behaviour
        # modules and the strict I/O suite, which do not. Every other backend
        # unit test stays. The main-branch reuse check plans without an event,
        # so this does not depend on one. The calling workflow decides whether
        # the reduction is switched on.
        broad["repository_only"] = True
        # Only the queued integration may use the older, smaller reduction.
        if merge_group:
            broad["telegram_essential"] = True
    return broad


def main() -> None:
    try:
        base, head, *options = sys.argv[1:]
        if options not in ([], ["--preview"], ["--merge-group"]):
            raise ValueError("Invalid scope options")
        result = plan(
            base,
            head,
            preview=options == ["--preview"],
            merge_group=options == ["--merge-group"],
        )
    except (ValueError, OSError, subprocess.SubprocessError):
        result = FULL
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()

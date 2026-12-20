"""PR check selection against real Git histories and a trusted base policy."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "pr_check_scope.py"
WORKFLOW = ROOT / ".github" / "workflows" / "pr-check-scope.yml"
COMPONENTS = ("backend", "frontend", "compose", "docker")
FULL = {**dict.fromkeys(COMPONENTS, True), "specialized": ["*"]}
MANIFEST = ".github/pr-check-paths.json"
PATHS = {
    "e2e-tests.yml": ["frontend-hm/**"],
    "extension-package-check.yml": ["examples/deerflow-extension-*/**"],
    "replay-e2e.yml": ["frontend-hm/**", "backend/app/gateway/**"],
    "storage-check.yml": ["backend/**/storage.py", "backend/tests/only_one_*.py"],
}


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def write(repo, path, content="change\n"):
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(content, encoding="utf-8")


def commit(repo):
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "fixture", "--allow-empty")
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q")
    git(path, "config", "user.email", "fixture@example.invalid")
    git(path, "config", "user.name", "fixture")
    git(path, "config", "commit.gpgsign", "false")
    write(path, "README.md", "documentation\n")
    write(path, MANIFEST, json.dumps(PATHS))
    commit(path)
    return path


def classify(repo, base, head=None):
    process = subprocess.run([sys.executable, "-I", str(SCRIPT), base, head or git(repo, "rev-parse", "HEAD")], cwd=repo, check=True, capture_output=True, text=True)
    return json.loads(process.stdout)


def test_documentation_scope_uses_the_merge_base(repo):
    split = git(repo, "rev-parse", "HEAD")
    write(repo, "backend/app/gateway/main.py")
    base = commit(repo)
    git(repo, "checkout", "--detach", split)
    (repo / "README.md").unlink()
    write(repo, "README_zh.md")
    assert classify(repo, base, commit(repo)) == {**dict.fromkeys(COMPONENTS, False), "specialized": []}


def test_presentation_styles_and_docs_keep_frontend_checks(repo):
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "frontend-hm/src/components/ui/nested/panel.css")
    write(repo, "frontend-hm/src/styles/globals.css")
    write(repo, "frontend-hm/src/components/ui/skeleton.tsx")
    write(repo, "docs/TENANT_PRESENTATION.md")
    assert classify(repo, base, commit(repo)) == {**dict.fromkeys(COMPONENTS, False), "frontend": True, "specialized": ["e2e-tests.yml", "replay-e2e.yml"]}


@pytest.mark.parametrize(
    "path",
    [
        "AGENTS.md",
        ".github/workflows/pr-check-scope.yml",
        "backend/tests/test_pr_check_scope.py",
        "backend/packages/harness/deerflow/config/AGENTS.md",
        "backend/app/gateway/auth/pat.py",
        "contracts/ui.json",
        "deploy/compose/README.md",
        "docker/nginx/nginx.conf",
        "frontend-hm/package.json",
        "frontend-hm/src/app/(auth)/login/page.tsx",
        "frontend-hm/src/components/ui/shared/index.tsx",
        "frontend-hm/src/components/ui/README.md",
        "frontend-hm/src/styles/integration.css",
        "scripts/pr_check_scope.py",
        "skills/public/runtime/SKILL.md",
        "docs/unknown.md",
        "unknown\nREADME.md",
    ],
)
def test_an_unlisted_or_high_risk_path_requires_the_full_suite(repo, path):
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "README.md")
    write(repo, "frontend-hm/src/components/ui/panel.css")
    write(repo, path)
    result = classify(repo, base, commit(repo))
    assert all(result[key] for key in COMPONENTS)


@pytest.mark.parametrize("source,destination", [("backend/README.md", "README_zh.md"), ("README_zh.md", "backend/README.md")])
def test_a_rename_across_scopes_counts_both_names(repo, source, destination):
    write(repo, source)
    base = commit(repo)
    (repo / destination).parent.mkdir(parents=True, exist_ok=True)
    git(repo, "mv", source, destination)
    result = classify(repo, base, commit(repo))
    assert all(result[key] for key in COMPONENTS)


@pytest.mark.parametrize("mode", ["100755", "120000"])
def test_mode_changes_to_a_fast_path_require_the_full_suite(repo, mode):
    base = git(repo, "rev-parse", "HEAD")
    blob = git(repo, "rev-parse", "HEAD:README.md")
    git(repo, "update-index", "--cacheinfo", f"{mode},{blob},README.md")
    git(repo, "commit", "-qm", "change mode")
    assert classify(repo, base) == FULL


def test_empty_diff_and_unavailable_or_invalid_shas_use_the_full_suite(repo):
    head = git(repo, "rev-parse", "HEAD")
    assert classify(repo, head) == FULL
    assert classify(repo, "f" * 40) == FULL
    assert classify(repo, "--not-a-sha") == FULL


def test_specialized_paths_match_named_nested_renamed_and_deleted_files(repo):
    write(repo, "examples/deerflow-extension-foo/a/nested.txt")
    write(repo, "backend/app/gateway/thread.py")
    base = commit(repo)
    git(repo, "mv", "examples/deerflow-extension-foo/a/nested.txt", "README_zh.md")
    (repo / "backend/app/gateway/thread.py").unlink()
    write(repo, "backend/storage.py")
    assert classify(repo, base, commit(repo))["specialized"] == ["extension-package-check.yml", "replay-e2e.yml", "storage-check.yml"]


def test_one_star_does_not_match_a_slash(repo):
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "backend/tests/only_one_nested/fixture.py")
    assert classify(repo, base, commit(repo))["specialized"] == []


@pytest.mark.parametrize(
    "path",
    [
        "backend/app/connections/service.py",
        "backend/tests/support/service_gateway.py",
        "backend/tests/support/service_endpoint_stub.py",
        "backend/tests/support/mcp_endpoint_stubs.py",
        "backend/tests/support/service_suggestion_chat.py",
        "backend/packages/harness/deerflow/tools/builtins/suggest_connection_tool.py",
    ],
)
def test_connection_gateway_and_fixture_changes_select_the_settings_browser(repo, path):
    write(repo, MANIFEST, (ROOT / MANIFEST).read_text(encoding="utf-8"))
    base = commit(repo)
    write(repo, path)
    assert "e2e-tests.yml" in classify(repo, base, commit(repo))["specialized"]


@pytest.mark.parametrize("path", [MANIFEST, ".github/workflows/pr-gate.yml", ".github/workflows/pr-check-scope.yml", "scripts/pr_check_scope.py"])
def test_policy_changes_require_all_specialized_workflows(repo, path):
    base = git(repo, "rev-parse", "HEAD")
    write(repo, path, json.dumps({**PATHS, "new-check.yml": ["new/area/**"]}))
    assert classify(repo, base, commit(repo)) == FULL


@pytest.mark.parametrize("manifest", ["{invalid", '{"malformed.yml":["!backend/**"]}', '{"malformed.yml":["backend/foo**bar"]}', '{"dupe.yml":["first/**"],"dupe.yml":["second/**"]}', None])
def test_invalid_or_missing_trusted_manifest_keeps_all_checks(repo, manifest):
    if manifest is None:
        (repo / MANIFEST).unlink()
    else:
        write(repo, MANIFEST, manifest)
    base = commit(repo)
    write(repo, "README_zh.md")
    assert classify(repo, base, commit(repo)) == FULL


def workflow_outputs(repo, tmp_path, *, event, base="", head="", checkout="success", queue=""):
    workflow = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    script = next(step["run"] for step in workflow["jobs"]["scope"]["steps"] if step.get("id") == "plan")
    output = tmp_path / "github-output"
    output.unlink(missing_ok=True)  # Every Actions step receives a fresh output file.
    subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", script],
        cwd=repo,
        env={**os.environ, "EVENT_NAME": event, "GITHUB_SHA": head, "BASE_SHA": base, "HEAD_SHA": head, "CHECKOUT_OUTCOME": checkout, "QUEUE": queue, "GITHUB_OUTPUT": str(output), "RUNNER_TEMP": str(tmp_path)},
        check=True,
    )
    return {key: value if key in {"preview", "admission"} else json.loads(value) for key, value in (line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())}


@pytest.mark.parametrize("event", ["merge_group", "push", "workflow_dispatch"])
def test_events_without_trusted_revisions_require_every_workflow(repo, tmp_path, event):
    assert workflow_outputs(repo, tmp_path, event=event) == FULL


def test_base_policy_controls_pr_outputs(repo, tmp_path):
    write(repo, "scripts/pr_check_scope.py", SCRIPT.read_text(encoding="utf-8"))
    base = commit(repo)
    write(repo, "frontend-hm/src/components/ui/panel.css")
    assert workflow_outputs(repo, tmp_path, event="pull_request", base=base, head=commit(repo)) == {
        **dict.fromkeys(COMPONENTS, False),
        "frontend": True,
        "specialized": ["e2e-tests.yml", "replay-e2e.yml"],
    }
    write(repo, "scripts/pr_check_scope.py", f"print({json.dumps(json.dumps({**dict.fromkeys(COMPONENTS, False), 'specialized': []}))})\n")
    assert workflow_outputs(repo, tmp_path, event="pull_request", base=base, head=commit(repo)) == FULL


def test_missing_base_policy_or_checkout_keeps_the_full_suite(repo, tmp_path):
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "README.md")
    head = commit(repo)
    assert workflow_outputs(repo, tmp_path, event="pull_request", base=base, head=head) == FULL
    write(repo, "scripts/pr_check_scope.py", SCRIPT.read_text(encoding="utf-8"))
    base = commit(repo)
    write(repo, "README_zh.md")
    assert workflow_outputs(repo, tmp_path, event="pull_request", base=base, head=commit(repo), checkout="failure") == FULL


def preview(repo, base, head):
    return json.loads(subprocess.check_output([sys.executable, "-I", str(SCRIPT), base, head, "--preview"], cwd=repo))


def test_merge_group_checks_combined_delta_from_exact_base(repo, tmp_path):
    write(repo, "scripts/pr_check_scope.py", SCRIPT.read_text(encoding="utf-8"))
    base = commit(repo)
    write(repo, "backend/app/gateway/search.py")
    commit(repo)
    write(repo, "frontend-hm/src/components/ui/badge.tsx")
    head = commit(repo)
    expected = {**dict.fromkeys(COMPONENTS, True), "specialized": ["e2e-tests.yml", "replay-e2e.yml"]}
    assert workflow_outputs(repo, tmp_path, event="merge_group", base=base, head=head) == expected
    write(repo, "scripts/pr_check_scope.py", 'print("{}")')
    assert workflow_outputs(repo, tmp_path, event="merge_group", base=base, head=commit(repo)) == FULL


def test_merge_group_rejects_unrelated_base_or_mismatched_checkout(repo, tmp_path):
    write(repo, "scripts/pr_check_scope.py", SCRIPT.read_text(encoding="utf-8"))
    common = commit(repo)
    write(repo, "README.md", "base")
    base = commit(repo)
    git(repo, "checkout", "--detach", common)
    write(repo, "README.md", "head")
    head = commit(repo)
    assert workflow_outputs(repo, tmp_path, event="merge_group", base=base, head=head) == FULL
    git(repo, "checkout", "--detach", base)
    assert workflow_outputs(repo, tmp_path, event="merge_group", base=common, head=head) == FULL


@pytest.mark.parametrize(("source", "integration"), [("ui/dialog.tsx", False), ("workspace/input-box.tsx", True), ("workspace/chats/chat-page.tsx", True)])
def test_qualified_ui_paths_select_browser_and_integration_checks(repo, tmp_path, source, integration):
    write(repo, "scripts/pr_check_scope.py", SCRIPT.read_text(encoding="utf-8"))
    base = commit(repo)
    write(repo, "README.md")
    write(repo, "frontend-hm/AGENTS.md")
    write(repo, "frontend-hm/src/components/" + source)
    write(repo, "frontend-hm/tests/e2e/conversation.spec.ts")
    write(repo, "frontend-hm/tests/unit/components/dialog.dom.test.tsx")
    head = commit(repo)
    required = classify(repo, base, head)
    assert required == {"frontend": True, "backend": False, "compose": integration, "docker": integration, "specialized": ["e2e-tests.yml", "replay-e2e.yml"]}
    actual = workflow_outputs(repo, tmp_path, event="pull_request", base=base, head=head)
    assert actual == required


@pytest.mark.parametrize(
    "path",
    [
        "frontend-hm/src/app/(auth)/login/page.tsx",
        "frontend-hm/src/core/api/api-client.ts",
        "frontend-hm/src/components/workspace/workspace-auth-provider.tsx",
        "frontend-hm/src/components/workspace/chats/conversation-privacy.tsx",
        "frontend-hm/src/components/workspace/connections/setup.tsx",
        "frontend-hm/playwright.config.ts",
        "frontend-hm/tests/fixtures/shared.json",
        "backend/app/gateway/search.py",
        "contracts/test.json",
        "frontend-hm/Dockerfile",
        "unknown.md",
        ".github/workflows/main-backend.yml",
        "scripts/check_backend_reuse.py",
    ],
)
def test_mixed_unknown_and_sensitive_changes_stay_broad(repo, path):
    write(repo, path)
    base = commit(repo)
    (repo / path).unlink()
    write(repo, "frontend-hm/src/components/ui/dialog.tsx")
    head = commit(repo)
    result = preview(repo, base, head)
    assert classify(repo, base, head) == result
    assert all(result[key] for key in COMPONENTS)
    if path.endswith(("main-backend.yml", "check_backend_reuse.py")):
        assert result == FULL


def test_preview_cannot_drop_browser_or_replay_if_manifest_is_incomplete(repo):
    write(repo, MANIFEST, json.dumps({"e2e-tests.yml": ["frontend-hm/**"]}))
    base = commit(repo)
    write(repo, "frontend-hm/src/components/ui/dialog.tsx")
    head = commit(repo)
    assert preview(repo, base, head) == classify(repo, base, head) == FULL


def test_rollout_notes_do_not_require_product_workflows(repo):
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "docs/plans/2026-12-12-pr-merge-time.md")
    assert classify(repo, base, commit(repo)) == {**dict.fromkeys(COMPONENTS, False), "specialized": []}


@pytest.mark.parametrize(("source", "lane"), [("tests/e2e/utils/shared-controls.tsx", "ui"), ("src/components/workspace/instances/execution-notice.tsx", "integration")])
def test_more_ui_paths_remain_observation_only(repo, tmp_path, source, lane):
    write(repo, "scripts/pr_check_scope.py", SCRIPT.read_text(encoding="utf-8"))
    base = commit(repo)
    write(repo, "frontend-hm/" + source)
    head = commit(repo)
    required = classify(repo, base, head)
    assert all(required[c] for c in COMPONENTS)
    # Omitting every backend check is still only observed. The required plan
    # can ask for the backend tests that read the repository.
    assert required.pop("repository_only") is True
    assert workflow_outputs(repo, tmp_path, event="pull_request", base=base, head=head) == {**required, "backend_repository": True, "preview": lane}


def test_group_after_failed_predecessor_uses_rebuilt_commit(repo, tmp_path):
    write(repo, "scripts/pr_check_scope.py", SCRIPT.read_text(encoding="utf-8"))
    base = commit(repo)
    write(repo, "frontend-hm/src/components/ui/dialog.tsx")
    abandoned = commit(repo)
    git(repo, "checkout", "--detach", base)
    write(repo, "backend/app/gateway/search.py")
    rebuilt = commit(repo)
    assert workflow_outputs(repo, tmp_path, event="merge_group", base=base, head=abandoned) == FULL
    assert workflow_outputs(repo, tmp_path, event="merge_group", base=base, head=rebuilt)["backend"]


@pytest.mark.parametrize("event", ["pull_request", "merge_group"])
def test_only_pull_requests_can_use_queue_admission(repo, tmp_path, event):
    write(repo, "scripts/pr_check_scope.py", SCRIPT.read_text(encoding="utf-8"))
    base = commit(repo)
    write(repo, "backend/app/gateway/search.py")
    head = commit(repo)
    actual = workflow_outputs(repo, tmp_path, event=event, base=base, head=head, queue="true")
    if event == "pull_request":
        # Admission waits for the backend lint. The frontend job reports beside it.
        assert actual == {**dict.fromkeys(COMPONENTS, False), "specialized": [], "admission": "true", "lint_backend": True}
    else:
        assert actual == {**dict.fromkeys(COMPONENTS, True), "specialized": ["replay-e2e.yml"]}


@pytest.mark.parametrize("case", ["enabled", "absent", "wrong-app", "strict", "partial", "unrelated", "head-only", "invalid", "offline"])
def test_fast_admission_requires_one_active_main_queue_with_bound_gate(tmp_path, case):
    workflow = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    step = next(step for step in workflow["jobs"]["scope"]["steps"] if step.get("id") == "queue")
    assert step["if"] == "github.event_name == 'pull_request' && github.event.pull_request.base.ref == 'main'"
    rules = [
        {"type": "merge_queue", "parameters": {"grouping_strategy": "ALLGREEN"}, "ruleset_id": 9},
        {"type": "pull_request", "ruleset_id": 9},
        {"type": "required_status_checks", "ruleset_id": 9, "parameters": {"required_status_checks": [{"context": "Queue gate", "integration_id": 15368}]}},
    ]
    if case == "absent":
        rules = []
    elif case == "strict":
        rules[2]["parameters"]["required_status_checks"][0]["context"] = "PR gate"
    elif case == "wrong-app":
        rules[2]["parameters"]["required_status_checks"][0]["integration_id"] = 1000
    elif case == "partial":
        rules.pop(1)
    elif case == "unrelated":
        rules[0]["ruleset_id"] = 10
    elif case == "head-only":
        rules[0]["parameters"]["grouping_strategy"] = "HEADGREEN"
    gh = tmp_path / "gh"
    gh.write_text('#!/bin/sh\n[ "$*" = "api repos/owner/repo/rules/branches/main" ] || exit 1\necho "$RESPONSE"\nexit "$STATUS"\n')
    gh.chmod(0o755)
    output = tmp_path / "output"
    output.touch()
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}", RESPONSE="bad" if case == "invalid" else json.dumps(rules), STATUS="1" if case == "offline" else "0", GITHUB_OUTPUT=str(output), GITHUB_REPOSITORY="owner/repo")
    subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, check=True)
    assert output.read_text().strip() == ("enabled=true" if case == "enabled" else "")


def test_queue_preserves_all_checks_on_policy_changes(repo, tmp_path):
    write(repo, "scripts/pr_check_scope.py", SCRIPT.read_text(encoding="utf-8"))
    base = commit(repo)
    write(repo, MANIFEST, json.dumps({**PATHS, "additional.yml": ["other/**"]}))
    assert workflow_outputs(repo, tmp_path, event="pull_request", base=base, head=commit(repo), queue="true") == FULL


def test_only_the_integrated_unrelated_frontend_delta_can_reduce_telegram(repo, tmp_path):
    write(repo, "scripts/pr_check_scope.py", SCRIPT.read_text(encoding="utf-8"))
    base = commit(repo)
    write(repo, "frontend-hm/src/components/workspace/instances/execution-notice.tsx")
    write(repo, "frontend-hm/tests/e2e/provider-support.spec.ts")
    write(repo, "README.md")
    head = commit(repo)
    actual = workflow_outputs(repo, tmp_path, event="merge_group", base=base, head=head)
    assert actual.pop("telegram_essential") is True
    assert actual.pop("backend_repository") is True
    assert actual == {**dict.fromkeys(COMPONENTS, True), "specialized": ["e2e-tests.yml", "replay-e2e.yml"], "preview": "integration"}
    requested = workflow_outputs(repo, tmp_path, event="pull_request", base=base, head=head)
    assert "telegram_essential" not in requested
    # The backend tests that read the repository are the same for a pull request
    # and its queue entry, and the main-branch reuse check plans without an event.
    assert requested["backend_repository"] is True
    assert classify(repo, base, head) == {**dict.fromkeys(COMPONENTS, True), "specialized": ["e2e-tests.yml", "replay-e2e.yml"], "repository_only": True}
    unchecked = workflow_outputs(repo, tmp_path, event="merge_group", base=base, head=head, checkout="failure")
    assert "telegram_essential" not in unchecked and "backend_repository" not in unchecked


@pytest.mark.parametrize("value", ['"true"', "1", "null", "[]"])
def test_a_selection_the_workflow_cannot_read_runs_every_check(repo, tmp_path, value):
    plan = '{"backend":true,"frontend":true,"compose":true,"docker":true,"specialized":["e2e-tests.yml"],"repository_only":' + value + "}"
    write(repo, "scripts/pr_check_scope.py", f"print({plan!r})\n")
    base = commit(repo)
    write(repo, "frontend-hm/src/components/workspace/instances/execution-notice.tsx")
    assert workflow_outputs(repo, tmp_path, event="merge_group", base=base, head=commit(repo)) == FULL


def test_a_plan_without_backend_tests_cannot_ask_for_the_reduced_backend_run(repo, tmp_path):
    plan = '{"backend":false,"frontend":true,"compose":true,"docker":true,"specialized":["e2e-tests.yml"],"repository_only":true}'
    write(repo, "scripts/pr_check_scope.py", f"print({plan!r})\n")
    base = commit(repo)
    write(repo, "frontend-hm/src/components/workspace/instances/execution-notice.tsx")
    actual = workflow_outputs(repo, tmp_path, event="merge_group", base=base, head=commit(repo))
    assert actual == {"backend": False, "frontend": True, "compose": True, "docker": True, "specialized": ["e2e-tests.yml"]}


@pytest.mark.parametrize(
    "path",
    [
        "frontend-hm/tests/e2e/telegram-bots.spec.ts",
        "frontend-hm/src/components/workspace/telegram/bot-row.tsx",
        "frontend-hm/src/core/telegram-bots/api.ts",
        "frontend-hm/src/core/api/api-client.ts",
        "frontend-hm/src/app/(auth)/login/page.tsx",
        "frontend-hm/tests/fixtures/private.json",
        "frontend-hm/package.json",
        "backend/app/telegram_bots/adapter.py",
        "backend/packages/harness/deerflow/persistence/base.py",
        "backend/tests/test_telegram_supervisor.py",
        ".github/telegram-extended.txt",
        "scripts/telegram_ci.py",
        "contracts/future.json",
        "unknown",
    ],
)
def test_mixed_or_sensitive_changes_keep_all_telegram_tests(repo, tmp_path, path):
    write(repo, "scripts/pr_check_scope.py", SCRIPT.read_text(encoding="utf-8"))
    write(repo, path)
    base = commit(repo)
    (repo / path).unlink()
    write(repo, "frontend-hm/src/components/workspace/messages/new.tsx")
    actual = workflow_outputs(repo, tmp_path, event="merge_group", base=base, head=commit(repo))
    assert actual["backend"] is True and "telegram_essential" not in actual and "backend_repository" not in actual


@pytest.mark.parametrize("path", ["frontend-hm/tests/e2e/telegram-bots.spec.ts", "frontend-hm/src/core/i18n/locales/en-US.ts"])
def test_even_otherwise_narrow_paths_run_backend_for_direct_telegram_changes(repo, path):
    write(repo, path, "const telegramBots = 1;\n")
    base = commit(repo)
    write(repo, path, "const labels = {};\n")
    result = classify(repo, base, commit(repo))
    assert result["backend"] and "telegram_essential" not in result and "repository_only" not in result


@pytest.mark.parametrize(
    "path,header",
    [
        ("frontend-hm/src/components/workspace/messages/web-page-links.tsx", 'import { link } from "@/core/telegram-bots/web-pages";'),
        ("frontend-hm/src/core/i18n/locales/en-US.ts", "const copy = { telegramBots: {"),
        ("frontend-hm/tests/e2e/channels.spec.ts", "const settings = {"),
        ("frontend-hm/tests/fixtures/product-gateway.mjs", "const server = {"),
    ],
)
def test_shared_integrations_and_sensitive_paths_stay_full(repo, tmp_path, path, header):
    write(repo, "scripts/pr_check_scope.py", SCRIPT.read_text(encoding="utf-8"))
    write(repo, path, header + "\n label: 'old'\n")
    base = commit(repo)
    write(repo, path, header + "\n label: 'new'\n")
    actual = workflow_outputs(repo, tmp_path, event="merge_group", base=base, head=commit(repo))
    assert actual["backend"] is True and "telegram_essential" not in actual and "backend_repository" not in actual


def test_unrelated_changes_with_frontend_guidance_are_eligible_but_a_later_backend_change_is_not(repo, tmp_path):
    write(repo, "scripts/pr_check_scope.py", SCRIPT.read_text(encoding="utf-8"))
    write(repo, "frontend-hm/src/AGENTS.md", "See /telegram/ for the bot UI.\n")
    base = commit(repo)
    write(repo, "frontend-hm/src/AGENTS.md", "See /telegram/ for the bot UI.\nAnother rule.\n")
    write(repo, "frontend-hm/src/components/workspace/scheduled-task-notices.tsx")
    eligible = workflow_outputs(repo, tmp_path, event="merge_group", base=base, head=commit(repo))
    assert eligible["telegram_essential"] is True and eligible["backend_repository"] is True
    write(repo, "backend/app/gateway/middleware.py")
    mixed = workflow_outputs(repo, tmp_path, event="merge_group", base=base, head=commit(repo))
    assert "telegram_essential" not in mixed and "backend_repository" not in mixed

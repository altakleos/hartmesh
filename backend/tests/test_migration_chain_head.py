"""The migration chain ends in this distribution's own revisions, in one line.

Published ancestry is immutable. New work, including imported upstream DDL,
must be reachable from the published head as well as on a fresh database.
The release-39 fixture comes from its tag; never regenerate it from HEAD to
accommodate an ancestry change. Later releases add separate historical fixtures.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory

from deerflow.persistence import bootstrap

LAST_UPSTREAM_REVISION = "0026_mcp_task_lease_tokens"
DISTRIBUTION_REVISIONS = (
    "0027_account_access",
    "0028_provider_keys",
    "0029_shared_publications",
    "0030_storage_spaces",
    "0031_storage_files",
    "0032_storage_lifecycle",
    "0033_storage_features",
    "0034_agent_instances",
    "0035_agent_conversations",
    "0036_agent_instance_memory",
    "0037_agent_lifecycle",
    "0038_agent_work",
    "0039_human_input",
    "0040_work_execution",
    "0041_storage_host_replacements",
    "0042_telegram_bots",
    "0043_telegram_inbox_chat_scope",
    "0044_telegram_assistant_ids",
)
# Upstream DeerFlow's revisions through b537d9c16, appended after the last
# published distribution head (plan §5.3: append-import, never insert).
IMPORTED_UPSTREAM_REVISIONS = (
    "0027_notification_deliveries",
    "0028_parked_attempts",
    "0029_scheduler_agent_tasks",
    "0030_notification_claim_tokens",
    "0031_scheduled_streak_boundary",
    "0032_activity_and_task_events",
    "0033_batch_result_artifact",
    "0034_run_event_seq_watermark",
    "0035_login_throttle",
    "0036_run_idempotency_request",
    "0037_project_document_summaries",
    "0038_channel_thread_bindings",
    "0039_user_disabled",
    "0040_scheduled_group_notice",
    "0041_im_notice_preferences",
    "0042_channel_leases",
    "0043_runtime_im_notices",
    "0044_channel_runtime_configs",
    "0045_completed_run_evidence",
    "0046_skill_mutations",
    "0047_mcp_oauth_tokens",
    "0048_extension_execution_leases",
)
CHAIN_AFTER_UPSTREAM_BASE = DISTRIBUTION_REVISIONS + IMPORTED_UPSTREAM_REVISIONS
# Upstream's revisions through fcbb14e83 (sync step 2), imported exactly as
# upstream ships them: two children of 0048, rejoined by a merge revision.
IMPORTED_UPSTREAM_DIAMOND = {
    "0049_run_inputs": "0048_extension_execution_leases",
    "0049_run_producer_fencing": "0048_extension_execution_leases",
    "0050_history_seed_authority": "0049_run_producer_fencing",
    "0051_merge_run_inputs_fencing": ("0049_run_inputs", "0050_history_seed_authority"),
}
HEAD = "0114_team_responses"
PUBLISHED_FIXTURES = [
    "release_39_ancestry.json",
    "release_43_ancestry.json",
    "release_44_ancestry.json",
    "release_45_ancestry.json",
    "release_46_ancestry.json",
    "release_50_ancestry.json",
    "release_53_ancestry.json",
    "release_54_ancestry.json",
    "release_59_ancestry.json",
    "release_60_ancestry.json",
    "release_87_ancestry.json",
    "release_90_ancestry.json",
    "release_93_ancestry.json",
    "release_95_ancestry.json",
    "release_153_ancestry.json",
    "release_159_ancestry.json",
    "release_160_ancestry.json",
]


def test_the_chain_has_one_head_and_it_is_the_last_appended_revision():
    script = ScriptDirectory(str(bootstrap._MIGRATIONS_DIR))
    assert script.get_heads() == [HEAD]
    assert bootstrap._get_head_revision() == HEAD


def test_the_step_two_import_keeps_upstreams_diamond_on_the_appended_chain():
    script = ScriptDirectory(str(bootstrap._MIGRATIONS_DIR))
    for revision, parent in IMPORTED_UPSTREAM_DIAMOND.items():
        assert script.get_revision(revision).down_revision == parent
        assert len(revision) <= 32, "alembic_version.version_num is VARCHAR(32)"
    fresh = [step.revision.revision for step in script._upgrade_revs("head", "base")]
    assert fresh[-1] == HEAD
    assert script.get_revision(HEAD).down_revision == "0113_team_questions"
    assert script.get_revision("0113_team_questions").down_revision == "0112_connection_binding"
    assert script.get_revision("0112_connection_binding").down_revision == "0111_schedule_sources"
    assert script.get_revision("0111_schedule_sources").down_revision == "0110_task_search"
    assert script.get_revision("0110_task_search").down_revision == "0109_conversation_pages"
    assert script.get_revision("0109_conversation_pages").down_revision == "0108_colleagues"
    assert script.get_revision("0108_colleagues").down_revision == "0107_teams"
    assert script.get_revision("0107_teams").down_revision == "0106_memory_item_vectors"
    assert script.get_revision("0106_memory_item_vectors").down_revision == "0105_synth_memories_in_rows"
    assert script.get_revision("0105_synth_memories_in_rows").down_revision == "0104_memory_items"
    assert script.get_revision("0104_memory_items").down_revision == "0103_where_conversations_begin"
    assert script.get_revision("0103_where_conversations_begin").down_revision == "0102_conversations_begun_alone"
    assert script.get_revision("0102_conversations_begun_alone").down_revision == "0101_memory_numbers"
    assert script.get_revision("0101_memory_numbers").down_revision == "0100_memory_clearings"
    assert script.get_revision("0100_memory_clearings").down_revision == "0098_first_page_marks"
    # Numbered before the order of the merges was known: 0098 comes after 0099.
    assert script.get_revision("0098_first_page_marks").down_revision == "0099_sign_in_synth"
    assert script.get_revision("0099_sign_in_synth").down_revision == "0097_results_count_from_now"
    assert script.get_revision("0097_results_count_from_now").down_revision == "0096_work_that_makes_news"
    assert script.get_revision("0096_work_that_makes_news").down_revision == "0095_thread_model_choices"
    assert script.get_revision("0095_thread_model_choices").down_revision == "0094_first_page"
    assert script.get_revision("0094_first_page").down_revision == "0093_sign_in_choice"
    assert script.get_revision("0093_sign_in_choice").down_revision == "0092_company_choice"
    assert script.get_revision("0092_company_choice").down_revision == "0091_connection_choice"
    assert script.get_revision("0091_connection_choice").down_revision == "0090_agent_instance_jobs"
    assert script.get_revision("0090_agent_instance_jobs").down_revision == "0089_tasks_of_synths"
    assert script.get_revision("0089_tasks_of_synths").down_revision == "0088_stored_nul"
    assert script.get_revision("0088_stored_nul").down_revision == "0087_administrator_sources"
    assert script.get_revision("0087_administrator_sources").down_revision == "0086_password_links"
    assert script.get_revision("0086_password_links").down_revision == "0085_account_work"
    assert script.get_revision("0085_account_work").down_revision == "0084_batch_item_stop"
    assert script.get_revision("0084_batch_item_stop").down_revision == "0083_held_while_off"
    assert script.get_revision("0083_held_while_off").down_revision == "0082_account_acts"
    assert script.get_revision("0082_account_acts").down_revision == "0081_slack_shared_app"
    assert script.get_revision("0081_slack_shared_app").down_revision == "0080_provider_apps"
    assert script.get_revision("0080_provider_apps").down_revision == "0079_batch_item_backoff"
    assert script.get_revision("0079_batch_item_backoff").down_revision == "0078_channel_switches"
    assert script.get_revision("0078_channel_switches").down_revision == "0077_search_health"
    assert script.get_revision("0077_search_health").down_revision == "0076_search_keys"
    assert script.get_revision("0076_search_keys").down_revision == "0075_model_inventory"
    assert script.get_revision("0075_model_inventory").down_revision == "0074_answer_history"
    assert script.get_revision("0074_answer_history").down_revision == "0073_service_questions"
    assert script.get_revision("0073_service_questions").down_revision == "0072_model_choices"
    assert script.get_revision("0072_model_choices").down_revision == "0071_model_key_notes"
    assert script.get_revision("0071_model_key_notes").down_revision == "0070_model_key_states"
    assert script.get_revision("0070_model_key_states").down_revision == "0069_company_key_marks"
    assert script.get_revision("0069_company_key_marks").down_revision == "0068_company_model_keys"
    assert script.get_revision("0068_company_model_keys").down_revision == "0067_batch_item_retry_generation"
    assert script.get_revision("0067_batch_item_retry_generation").down_revision == "0066_brief_changed_at"
    assert script.get_revision("0066_brief_changed_at").down_revision == "0065_scheduled_task_web_notices"
    assert script.get_revision("0065_scheduled_task_web_notices").down_revision == "0064_connection_issued_hosts"
    assert script.get_revision("0064_connection_issued_hosts").down_revision == "0063_directory_name_search"
    assert script.get_revision("0063_directory_name_search").down_revision == "0062_user_display_name"
    assert script.get_revision("0062_user_display_name").down_revision == "0061_synth_connection_grants"
    assert script.get_revision("0061_synth_connection_grants").down_revision == "0060_connection_sign_in"
    assert script.get_revision("0060_connection_sign_in").down_revision == "0059_synths"
    assert script.get_revision("0059_synths").down_revision == "0058_agent_proposals"
    assert script.get_revision("0058_agent_proposals").down_revision == "0057_run_cancel_actor_kind"
    assert script.get_revision("0057_run_cancel_actor_kind").down_revision == "0056_upstream_adoption"
    assert set(script.get_revision("0056_upstream_adoption").down_revision) == {"0053_work_operation_indexes", "0055_thread_shares"}
    assert script.get_revision("0053_work_operation_indexes").down_revision == "0052_batch_continuation"
    assert script.get_revision("0055_thread_shares").down_revision == "0054_project_memory"
    assert script.get_revision("0054_project_memory").down_revision == "0053_tool_approvals"
    assert script.get_revision("0053_tool_approvals").down_revision == "0052_batch_continuation"
    assert script.get_revision("0052_batch_continuation").down_revision == "0051_merge_run_inputs_fencing"
    diamond_positions = [fresh.index(revision) for revision in IMPORTED_UPSTREAM_DIAMOND]
    assert max(diamond_positions) < fresh.index("0052_batch_continuation")


def test_each_distribution_revision_follows_the_one_before():
    """One line: HartMesh's published revisions, then the imported upstream ones."""
    script = ScriptDirectory(str(bootstrap._MIGRATIONS_DIR))
    previous = LAST_UPSTREAM_REVISION
    for revision in CHAIN_AFTER_UPSTREAM_BASE:
        assert script.get_revision(revision).down_revision == previous
        assert len(revision) <= 32, "alembic_version.version_num is VARCHAR(32)"
        previous = revision


def _assert_published_upgrade(script: ScriptDirectory, fixture_name: str = "release_39_ancestry.json") -> None:
    published = json.loads((Path(__file__).parent / "fixtures/migrations" / fixture_name).read_text(encoding="utf-8"))
    for revision, ancestry in published["revisions"].items():
        actual = script.get_revision(revision)
        assert actual.down_revision == (tuple(ancestry["down_revision"]) if isinstance(ancestry["down_revision"], list) else ancestry["down_revision"]), f"Published parent changed: {revision}"
        assert actual.dependencies == ancestry["depends_on"], f"Published dependencies changed: {revision}"
    fresh = [step.revision.revision for step in script._upgrade_revs("head", "base")]
    upgrade = [step.revision.revision for step in script._upgrade_revs("head", published["head"])]
    assert upgrade == [revision for revision in fresh if revision not in published["revisions"]]


@pytest.mark.parametrize("fixture_name", PUBLISHED_FIXTURES)
def test_published_ancestry_and_previous_release_upgrade_plan(fixture_name):
    _assert_published_upgrade(ScriptDirectory(str(bootstrap._MIGRATIONS_DIR)), fixture_name)


@pytest.mark.parametrize("reparent_published", [False, True], ids=["append-import", "reject-inserted-ancestor"])
@pytest.mark.parametrize("fixture_name", PUBLISHED_FIXTURES)
def test_future_import_is_executed_from_published_head(tmp_path, reparent_published, fixture_name):
    """An inserted ancestor can pass fresh/head checks but be skipped on upgrade."""
    versions = tmp_path / "versions"
    shutil.copytree(bootstrap._MIGRATIONS_DIR / "versions", versions, ignore=shutil.ignore_patterns("__pycache__"))
    imported = "0033_synthetic_import"
    parent = LAST_UPSTREAM_REVISION if reparent_published else HEAD
    (versions / "0033_synthetic_import.py").write_text(f"revision = {imported!r}\ndown_revision = {parent!r}\ndef upgrade():\n    pass\ndef downgrade():\n    pass\n", encoding="utf-8")
    if reparent_published:
        first = versions / "0027_account_access.py"
        first.write_text(first.read_text(encoding="utf-8").replace(f'"{LAST_UPSTREAM_REVISION}"', f'"{imported}"'), encoding="utf-8")
    script = ScriptDirectory(str(tmp_path))
    assert len(script.get_heads()) == 1
    assert imported in [step.revision.revision for step in script._upgrade_revs("head", "base")]
    if reparent_published:
        assert script._upgrade_revs("head", HEAD) == []
        with pytest.raises(AssertionError, match="Published parent changed"):
            _assert_published_upgrade(script, fixture_name)
    else:
        assert [step.revision.revision for step in script._upgrade_revs("head", HEAD)] == [imported]
        _assert_published_upgrade(script, fixture_name)

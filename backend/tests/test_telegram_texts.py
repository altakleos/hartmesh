"""Telegram product wording and complete presentation contracts."""

import re
from string import Formatter

import pytest

from app.telegram_bots.render import render_plain
from app.telegram_bots.texts import FIRST_KEYS, catalog, forms, words

STAGE_ONE_KEYS = frozenset(
    """
    hello.chat hello.custom_agent hello.privacy hello.link_expired hello.refused
    hello.account_taken hello.again stranger help.chat help.custom_agent privacy.full privacy.voice
    activity.read activity.write activity.edit activity.list activity.command activity.search activity.fetch
    activity.browser activity.image activity.subtask activity.present activity.work activity.other answer.thinking
    busy.followup busy.followup_full busy.queued busy.cancelled busy.gave_up busy.thread error.generic error.command_uncertain refused.interrupted
    service.approval chat.restarted chat.conversation_deleted chat.files_full stop.answer stop.nothing stop.failed file.saved_ask_plain file.saved_ask_photo
    file.saved_ask_many answer.on_web file.too_large_in file.not_saved file.own_full file.own_preparing file.own_no_seat file.own_unchecked file.own_unavailable
    file.too_large_out file.out_failed file.out_busy voice.unavailable voice.too_long voice.daily_limit voice.first_notice
    voice.agreed voice.not_used voice.writing voice.heard voice.failed voice.unclear media.unsupported
    update.refused edit.ignored token.pasted token.pasted_kept clarify.options clarify.more_choices clarify.answer_line
    clarify.other_prompt clarify.form_field clarify.form_yes clarify.form_no clarify.form_done clarify.form_review clarify.form_answer
    net.ask_plain net.allowed net.kept net.cancelled net.stale new.confirm_plain new.done new.kept new.in_topic new.files_full
    cmd.unknown cmd.agent cmd.skill_off cmd.skill_unavailable cmd.skill_failed stranger.waiting error.model_refused error.model_unanswered error.model_rejected settings.state_basic link.conflict
    link.conflict_over.plain link.conflict_over.chat link.conflict_over.agent link.conflict_over.custom_agent link.limited link.back_online link.removed access.off
    access.back custom_agent.deleted unavailable.ask_admin unavailable.next unavailable.reference
    stale.other_person stale.not_waiting tap.failed form.required delivery.failed delivery.gone prompt.closed prompt.unavailable
    prompt.discarded profile.name.chat profile.short.chat profile.short.custom_agent
    profile.description.chat profile.description.custom_agent profile.removed
    web.list web.memory web.conversations web.conversation web.addSynth web.telegram
    web.timezone web.scheduled web.account web.fileTooLarge web.resultTooLarge
    """.split()
)
INSTANCE_FILE_KEYS = frozenset(
    {"file.saving", "file.waiting", "file.saved_ask", "file.saved", "file.saved_as", "file.same", "file.files_full", "file.files_full_ask", "file.files_busy", "file.unconfirmed", "file.not_active", "file.bad_name"}
)
INSTANCE_AVAILABILITY_KEYS = frozenset("unavailable.off unavailable.paused unavailable.moved unavailable.files_unchecked unavailable.fix".split())
INSTANCE_FAILURE_KEYS = frozenset("busy.two_conversations busy.starting_elsewhere refused.restarting refused.files_busy start.ws_1 start.ws_30 start.ws_failed refused.files_full refused.files_full_ask".split())
INSTANCE_FAILURE_KEYS |= {"start.ws_failed_again", "refused.interrupted_manager", "refused.interrupted_recovery", "net.blocked_ask", "net.blocked"}
LIFECYCLE_KEYS = frozenset("access.agent_off agent.paused agent.deleted".split())
INSTANCE_PRESENTATION_KEYS = frozenset(
    "hello.synth hello.connections privacy.connections privacy.connections_more privacy.connections_unavailable help.agent privacy.synth privacy.memory privacy.protected "
    "new.confirm new.done_instance profile.short.agent profile.description.agent".split()
)
INSTANCE_PRESENTATION_KEYS |= {"net.ask_instance", "net.expired", "net.unapplied", "net.chose_allow", "net.chose_deny", "net.cancelled_request"}
POLICY_KEYS = frozenset({"policy.off", "policy.on", "policy.on_protected", "policy.protected", "policy.unprotected"})


AGENT_LIST_KEYS = frozenset("cmd.other_chat synths.list synths.shared synths.none agents.line_work agents.line_idle agents.line_plain agents.more agents.presentation".split())


WORK_REQUEST_KEYS = frozenset(
    (
        "ask.info ask.decision ask.works_for ask.comment_line review.ready result.files_above result.done result.waiting_review result.suggestion concealed.result concealed.question concealed.decision concealed.review "
        "ask.type_prompt ask.cant_prompt ask.is_this_answer "
        "decide.confirm decide.confirm_note decide.own_prompt decide.note_prompt review.accept_confirm review.changes_prompt review.changes_confirm "
        "voice.confirm_answer voice.discarded voice.transcript_part voice.answer_too_long ask.answer_too_long "
        "decide.done_line concealed.place_free "
        "ask.saved decide.saved review.changes_recorded ask.saved_echo ask.saved_file ask.saved_next ask.saved_running ask.saved_waiting ask.cant_saved ask.cant_saved_manager decide.saved_next decide.wait decide.comment_saved "
        "ask.saved_for ask.saved_for_nobody "
        "review.done_line review.changes_saved denied.respond denied.decide denied.accept denied.changes denied.other denied.not_giver denied.permission stale.changed_resend stale.closed stale.replaced stale.withdrawn act.unconfirmed"
    ).split()
)


WORK_NEWS_KEYS = frozenset(
    "request.answered_elsewhere request.answered_by request.assessed request.withdrawn "
    "request.answered decision.recorded decision.note result.accepted result.changes "
    "work.cancelled work.changed work.reopened attempt.stopped attempt.stopped_changed "
    "attempt.stopped_withdrawn work.proposed remind.ready_to_resume concealed.info concealed.proposed".split()
)
WORK_NEWS_FIRST_KEYS = frozenset(
    "request.answered decision.recorded result.accepted result.changes work.cancelled work.changed work.reopened attempt.stopped attempt.stopped_changed attempt.stopped_withdrawn work.proposed remind.ready_to_resume".split()
)
WORK_NEWS_KEYS |= frozenset(
    (
        "interrupted interrupted.title_not_started interrupted.reason.container-absent interrupted.reason.run-orphaned interrupted.reason.run-never-started interrupted.reason.start-failed "
        "interrupted.reason.outcome-uncertain interrupted.reason.idle interrupted.reason.lifecycle interrupted.reason.storage-recovery interrupted.reason.operator interrupted.reason.host-replaced interrupted.reason.unknown "
        "attempt.work_kept attempt.stopped_restart attempt.failed attempt.failed.busy attempt.failed.run-limit attempt.failed.restarting attempt.failed.starting-elsewhere attempt.failed.start-failed "
        "attempt.failed.files-full attempt.failed.files-full_ask attempt.failed.storage-busy attempt.failed.other attempt.failed.step_limit attempt.failed.step_limit_ask attempt.failed.step_limit_stopped "
        "attempt.no_result attempt.no_result_excerpt attempt.latest attempt.wrote_last "
        "concealed.no_result concealed.interrupted concealed.not_started"
    ).split()
)
WORK_NEWS_FIRST_KEYS |= frozenset(
    "interrupted interrupted.title_not_started attempt.failed attempt.failed.other attempt.failed.step_limit attempt.failed.step_limit_ask attempt.failed.step_limit_stopped "
    "attempt.stopped_restart attempt.no_result attempt.no_result_excerpt".split()
)
WORK_NEWS_FIRST_KEYS |= frozenset("status.starting status.working status.waiting_you status.waiting_answer status.checking status.stopping status.stopped status.finished status.ended".split())
WORK_NEWS_KEYS |= WORK_NEWS_FIRST_KEYS | {"concealed.progress"}
WORK_NEWS_FIRST_KEYS |= {"digest.header", "digest.header_news", "link.token_rejected_other"}
WORK_NEWS_KEYS |= WORK_NEWS_FIRST_KEYS | set("concealed.digest concealed.digest_news summary.item.question summary.item.decision summary.item.review summary.button.question summary.button.decision summary.button.review".split())

WORK_NEWS_KEYS |= frozenset(
    (
        "settings.state settings.overview settings.quiet_on settings.quiet_place settings.quiet_off settings.notify_all settings.notify_questions "
        "settings.notify_none settings.on settings.off settings.label_notify settings.label_quiet settings.label_summary "
        "settings.label_locale settings.label_questions settings.label_none settings.other_hours settings.messages_choose settings.messages_questions "
        "settings.messages_off settings.quiet_choose settings.quiet_prompt settings.quiet_bad settings.summary_choose settings.language_choose"
    ).split()
)
WORK_NEWS_KEYS |= frozenset("summary.header summary.finished summary.working summary.interrupted summary.waiting summary.item.resume summary.item.start summary.more summary.button.off summary.off concealed.summary".split())
WORK_NEWS_KEYS |= frozenset("summary.button.resume summary.button.start summary.button.work_list".split())


WORK_VIEW_KEYS = frozenset(
    (
        "work.list work.list.working work.list.waiting work.list.other work.list.row work.list_page work.list_more work.empty "
        "work.needs.answer work.needs.decision work.needs.review work.needs.resume work.detail work.detail.latest work.detail.criteria work.detail.due work.detail.given "
        "work.status.not_started work.status.starting work.status.working work.status.stopping work.status.stopped work.status.interrupted work.status.did_not_start work.status.failed work.status.no_result work.status.checking "
        "work.status.waiting_you_answer work.status.waiting_you_decision work.status.review_you work.status.waiting_answer work.status.waiting_decision "
        "work.status.review work.status.done work.status.withdrawn work.status.needs_confirmation work.something_else"
    ).split()
)


EXECUTION_KEYS = frozenset(
    (
        "start.saved_expired start.changed start.already start.not_settled start.needs_review start.closed start.brief_changed start.settings_changing start.source_missing "
        "start.busy_wait start.busy_gave_up start.cancelled start.cancel_unconfirmed start.refused.run-limit start.refused.restarting start.refused.storage-busy start.refused.files-full "
        "start.wait_seconds start.wait_two_minutes busy.work_limit busy.work_limit_many busy.work_limit_which busy.place_free stop.not_yours stop.unconfirmed "
        "start.superseded busy.work_limit_over busy.work_limit_which_no_time busy.work_limit_which_no_person busy.work_limit_which_basic stop.which stop.others denied.start"
    ).split()
)

ASSIGNMENT_KEYS = frozenset(
    (
        "assign.prompt assign.resend assign.ask_done assign.too_long assign.suggestion_too_long assign.card assign.due assign.card_title assign.card_title_proposed "
        "assign.due_note assign.edit_prompt assign.original_request "
        "assign.replaced assign.started_line assign.saved_line assign.discarded assign.answering assign.just_answer_message assign.draft_failed stale.draft assign.saving assign.not_saved assign.save_cancelled assign.save_unconfirmed"
    ).split()
)

MANAGEMENT_KEYS = frozenset(
    (
        "work.change_title work.change_saved work.change_saved_running work.change_none denied.change denied.withdraw "
        "work.action_waiting work.action_cancelled work.stop_unconfirmed work.withdraw_confirm work.withdraw_confirm_running work.withdrawn"
    ).split()
)


SCHEDULED_NOTICE_KEYS = frozenset({"scheduled.failed", "scheduled.paused"})
TASK_FIRST_KEYS = frozenset({"task.unfinished", "task.skipped"})
TASK_KEYS = TASK_FIRST_KEYS | frozenset(
    "task.again task.next task.why.error task.why.limit task.why.paused task.why.paused_before task.why.file_gone task.why.waited task.why.not_started "
    "task.held.question task.held.answered task.held.changes task.hour task.hours task.minutes task.today task.yesterday "
    "task.changes_prompt task.changes_confirm task.changes_saved task.changes_confirm_long task.changes_saved_long task.changes_typed task.changes_changed task.changes_unsent "
    "task.newer.result task.newer.done task.newer.working task.newer.question task.newer.resume task.newer.stopped task.newer.unfinished task.newer.coming task.newer.withdrawn".split()
)


def test_text_catalog_locales_have_equal_keys():
    assert set(catalog("en")) == set(catalog("zh-CN"))
    assert (
        ASSIGNMENT_KEYS
        | MANAGEMENT_KEYS
        | EXECUTION_KEYS
        | WORK_VIEW_KEYS
        | WORK_NEWS_KEYS
        | WORK_REQUEST_KEYS
        | AGENT_LIST_KEYS
        | STAGE_ONE_KEYS
        | INSTANCE_FILE_KEYS
        | POLICY_KEYS
        | INSTANCE_PRESENTATION_KEYS
        | LIFECYCLE_KEYS
        | INSTANCE_FAILURE_KEYS
        | INSTANCE_AVAILABILITY_KEYS
        | SCHEDULED_NOTICE_KEYS
        | TASK_KEYS
        | {"error.model_unanswered_admin", "error.no_model", "error.no_model_admin", "error.model_too_long"}
        == {key for key in catalog("en") if not key.startswith(("label.", "menu."))}
    )
    assert catalog("zh_cn") is catalog("zh-CN")
    assert catalog("unrecognised") is catalog("en")
    assert all(text and "<br>" not in text for text in catalog("en").values())
    with pytest.raises(TypeError):
        catalog("en")["new.key"] = "changed"


@pytest.mark.parametrize(
    ("key", "en", "zh"),
    [
        ("denied.start", "Permission to start this task is missing. Ask an administrator.", "没有开始此任务的权限。请联系管理员。"),
        ("denied.permission", "Your account does not have the permission for this. Ask an administrator.", "你的账号没有执行此操作的权限。请联系管理员。"),
        (
            "file.out_busy",
            "Nova's files are being changed right now, so a.txt could not be sent here. Open it in Example on the web in a few minutes.",
            "Nova 的文件正在更改，因此未能在这里发送 a.txt。请过几分钟在 Example 网页版打开。",
        ),
    ],
)
def test_permission_and_busy_file_texts(key, en, zh):
    values = {"name": "Nova", "file": "a.txt", "product": "Example"}
    assert (render_plain(key, "en", **values), render_plain(key, "zh-CN", **values)) == (en, zh)


@pytest.mark.parametrize(
    ("key", "en", "zh"),
    [
        ("status.starting", '"Totals"\nGetting Workspace ready…', "“Totals”\n正在准备 Workspace…"),
        ("start.ws_1", "Workspace is getting ready for the next step…", "Workspace 正在为下一步做准备…"),
        ("start.ws_30", "Workspace is still getting ready. This can take longer after a quiet period.", "Workspace 仍在准备中。一段时间未使用后，准备工作可能会久一些。"),
        ("start.ws_failed", "Workspace could not get ready. Your message is kept. Try again.", "Workspace 未能准备就绪。你的消息已保留。请重试。"),
    ],
)
def test_preparation_and_startup_keep_the_name(key, en, zh):
    values = {"name": "Workspace", "objective": "Totals"}
    assert render_plain(key, "en", **values) == render_plain(key, "unrecognised", **values) == en
    assert render_plain(key, "zh-CN", **values) == zh


def test_chat_texts_never_say_i():
    forbidden = re.compile(r"\b(?:I|I'm|I'll|I've|me|my)\b", re.I)
    assert not [(key, text) for key, text in catalog("en").items() if not key.startswith("label.") and forbidden.search(text)]


@pytest.mark.parametrize(
    "locale,expected",
    [("en", "Stopped. The text above is unfinished. Messages that were waiting were not answered."), ("zh-CN", "已停止。上面的文字尚未完成。等待中的消息未获回答。")],
)
def test_two_sentences_of_a_stop_join_as_the_language_joins_them(locale, expected):
    assert render_plain("stop.answer", locale, written=True, waiting=True) == expected


def test_chat_texts_use_no_personal_pronoun_after_name():
    assert not [key for key, text in catalog("en").items() if "{name}" in text and re.search(r"\b(?:his|her|she|he)\b", text, re.I)]


@pytest.mark.parametrize("locale", ["en", "zh-CN"])
def test_every_text_says_synth_for_what_used_to_have_two_kinds(locale):
    texts = [*catalog(locale).values(), *(text for variants in forms(locale).values() for text in variants.values()), *words(locale).values()]
    retired = re.compile(
        r"AI (?:assistant|employee)s?|AI ?(?:助理|助手|员工)|监督者|\bsupervisor\b|\bcan (?:chat|see all work|manage)\b|\bretire\b|\bbring back\b|company copy|configuration proposal|/(?:assistants|employees)",
        re.IGNORECASE,
    )
    assert not [text for text in texts if retired.search(text)]


def test_what_a_synth_is_told_to_do_is_called_its_instructions():
    texts = [*catalog("en").values(), *(text for variants in forms("en").values() for text in variants.values()), *words("en").values()]
    assert not [text for text in texts if re.search(r"\bbriefs?\b", text, re.IGNORECASE)]


def test_telegram_refusal_text_tables_drop_removed_reasons():
    from app.telegram_bots.execution_notices import _ACCESS_REASONS, _START_REASONS
    from app.telegram_bots.file_outcomes import _REFUSED

    removed = {
        "ai-assistant-limit",
        "ai-assistant-none-free",
        "ai-employee-limit",
        "owned-space",
        "managers-only",
        "manage-required",
        "grant-required",
        "agent-personal",
        "work-off",
        "different-definition-owner",
        "managers-active",
    }
    assert removed.isdisjoint(_ACCESS_REASONS.keys() | _START_REASONS.keys() | _REFUSED.keys())


def test_chat_texts_use_no_internal_term():
    for locale in ("en", "zh-CN"):
        assert not [key for key, text in catalog(locale).items() if re.search(r"\b(?:workspaces?|sandboxes|sandbox)\b|沙箱|工作区|工作环境", text, re.I)]
    assert not [key for key, text in catalog("en").items() if re.search(r"\b(?:attempt|attachment|inspect|sandbox|thread|container)\b", text, re.I)]
    for key, text in catalog("en").items():
        verbs_removed = re.sub(r"\b(?:is running|can run|chat runs without files)\b", "", text)
        if key == "scheduled.paused":
            assert "will not run until you resume it" in verbs_removed
            verbs_removed = verbs_removed.replace("will not run until you resume it", "", 1)
        if key.startswith("task.newer."):
            # A task runs, here as on its page; only the noun is ours.
            verbs_removed = re.sub(r"\b(?:has run again|about to run again|run the task again|Run it again)\b", "", verbs_removed)
        assert not re.search(r"\bruns?\b", verbs_removed)


@pytest.mark.parametrize(
    ("key", "en", "zh"),
    [
        ("interrupted.reason.storage-recovery", "{name} stopped during this task. Check the files before continuing.", "{name} 在处理这项任务时停止了工作。继续前请检查文件。"),
        ("refused.interrupted_recovery", "{name}'s reply stopped. Your message is kept. Check the files before continuing.", "{name} 的回复已停止。你的消息已保留。继续前请检查文件。"),
    ],
)
def test_file_recovery_reports_the_observed_interruption(key, en, zh):
    assert catalog("en")[key] == en
    assert catalog("zh-CN")[key] == zh


@pytest.mark.parametrize("key", ["busy.two_conversations", "start.refused.run-limit", "attempt.failed.run-limit"])
def test_busy_synth_does_not_guess_how_many_conversations_it_has(key):
    from app.telegram_bots.render import render_plain

    for locale, phrase in [("en", "busy with other work"), ("zh-CN", "忙于其他工作")]:
        text = render_plain(key, locale, name="Aster", objective="Totals")
        assert "Aster" in text and phrase in text
        assert "two" not in text and "两" not in text


# Two of these are about something else than a piece of work, one asks for that piece by a sentence of its own,
# and two say who can resume in the very words of the browser.
OTHER_RESUMING = {"agent.paused", "scheduled.paused", "task.newer.unfinished", "ask.saved_for", "ask.saved_for_nobody"}


def test_resuming_has_one_name_in_chinese_and_it_is_the_one_in_the_browser():
    named = {key for key, text in catalog("en").items() if re.search(r"\bresume\b", text, re.IGNORECASE)} - OTHER_RESUMING
    assert {"label.resume", "label.confirm_resume", "label.save_resume", "summary.button.resume"} <= named
    assert {key: catalog("zh-CN")[key] for key in named if "恢复执行" not in catalog("zh-CN")[key]} == {}


def test_localized_templates_keep_the_same_placeholders_and_current_commands():
    def placeholders(text):
        return {name for _, name, _, _ in Formatter().parse(text) if name}

    for key, english in catalog("en").items():
        assert placeholders(english) == placeholders(catalog("zh-CN")[key])
        assert "!" not in english
    for locale in ("en", "zh-CN"):
        for key in ("hello.chat", "help.chat"):
            assert "/synths" in catalog(locale)[key]
    assert "- /settings sets when your synths may message you, and the language" in catalog("en")["help.chat"]
    assert "writes here first" in catalog("en")["help.agent"]
    assert "Deciding, accepting, allowing" in catalog("en")["link.conflict_over.agent"]
    assert "changing or withdrawing a task" in catalog("en")["link.conflict_over.agent"]
    for locale in ("en", "zh-CN"):
        for key in ("hello.synth", "help.agent", "settings.messages_questions", "settings.messages_off"):
            assert "/work" in catalog(locale)[key]
        assert "/task" in catalog(locale)["help.agent"]
        for key in ("help.agent", "help.custom_agent"):
            assert "/synths" not in catalog(locale)[key]


def test_chat_texts_name_no_storage_term_and_no_size():
    assert not [key for key, text in catalog("en").items() if re.search(r"\b(?:Space|slot|pool)\b|\b\d+\s*(?:GB|TB|GiB|MiB)\b", text, re.I)]
    assert {amount for text in catalog("en").values() for amount in re.findall(r"\b(\d+) MB\b", text)} == {"20", "50"}


def test_alert_texts_fit_200_characters():
    for locale in ("en", "zh-CN"):
        for key in ("link.limited", "stale.other_person", "stale.not_waiting"):
            assert len(render_plain(key, locale, product="P" * 64)) <= 200


def test_first_keys_are_exact_fixed_notice_subset():
    assert FIRST_KEYS == WORK_NEWS_FIRST_KEYS | POLICY_KEYS | SCHEDULED_NOTICE_KEYS | TASK_FIRST_KEYS | {
        "ask.info",
        "ask.decision",
        "review.ready",
        "result.done",
        "result.waiting_review",
        "assign.card_title",
        "assign.card_title_proposed",
        "assign.started_line",
        "assign.saved_line",
    } | frozenset(
        {
            "agent.deleted",
            "hello.privacy",
            "link.conflict",
            "link.conflict_over.plain",
            "link.conflict_over.chat",
            "link.conflict_over.agent",
            "link.conflict_over.custom_agent",
            "link.back_online",
            "link.removed",
            "access.off",
            "access.back",
            "delivery.failed",
        }
    )


def test_a_failed_model_call_reads_as_the_products_own_sentence():
    from deerflow.models.call_failures import NOT_ACCEPTED, UNANSWERED

    in_chat = NOT_ACCEPTED.replace("start a new chat.", "send /new to start a new one.")
    assert in_chat != NOT_ACCEPTED
    assert (catalog("en")["error.model_unanswered"], catalog("en")["error.model_rejected"]) == (UNANSWERED, in_chat)


def test_chat_transport_templates_agree():
    from app.channels.model_sentences import SENTENCES

    assert SENTENCES["zh-CN"].keys() == SENTENCES["en-US"].keys()
    for language, texts in SENTENCES.items():
        for key, text in texts.items():
            if key.startswith("error."):
                assert catalog("en" if language == "en-US" else language)[key] == text
            assert all(word not in text.lower() for word in ("api key", "config", "credential", "fallback", "llm", "provider", "quota", "您"))


def test_no_text_sends_a_user_to_the_provider():
    for locale in ("en", "zh-CN"):
        for key in ("chat.files_full", "file.own_full", "file.own_preparing", "file.own_no_seat", "file.own_unchecked", "file.own_unavailable", "unavailable.next", "unavailable.reference"):
            values = {name: "value" for _, name, _, _ in Formatter().parse(catalog(locale)[key]) if name}
            values.update(provider="SERVICE-PROVIDER", product="HartMesh", file="notes.txt", code="storage-missing")
            text = render_plain(key, locale, **values)
            assert "SERVICE-PROVIDER" not in text
            assert "storage-missing" not in text


@pytest.mark.parametrize("locale", ["en", "zh-CN"])
@pytest.mark.parametrize("sharing", ["private", "shared"])
def test_synth_help_and_hello_hide_missing_roles(locale, sharing):
    values = {"name": "A & B", "product": "HartMesh", "email": "reader@example.test", "role": None, "role_description": None, "sharing": sharing, "owner": "owner@example.test", "reader_is_manager": True, "voice_enabled": False}
    hello = render_plain("hello.synth", locale, **values)
    help_ = render_plain("help.agent", locale, **values)
    assert "A & B" in hello and "A & B" in help_
    assert all(text not in hello + help_ for text in ("None", "()", "（）", "voice note", "语音消息"))
    assert "/work" in hello and "/work" in help_ and "/task" in help_
    full = render_plain("privacy.full", locale, protected=True, **values)
    assert render_plain("privacy.protected", locale, **values) in full


ENGLISH = {
    "private": "Only you can use Robin. It can never be shared.",
    "conversation": "Only you and Robin can read this conversation, here and in HartMesh on the web. Nobody can be added to it.",
    "owner": "Robin remembers what it learns in every conversation and task, and may use it with anyone it is shared with, now or later. You can see and change what it remembers.",
    "other": "Robin remembers what it learns in every conversation and task, and may use it with anyone it is shared with, now or later. owner@example.test can see and change what it remembers.",
    "ownerless": "Robin remembers what it learns in every conversation and task, and may use it with anyone it is shared with, now or later. Its next owner will be able to see what it remembers.",
}
CHINESE = {
    "private": "只有你能使用 Robin，它永远无法共享。",
    "conversation": "只有你和 Robin 可以阅读此对话，无论在这里还是在 HartMesh 网页版。",
    "owner": "你可以查看和修改这些记忆。",
    "other": "owner@example.test 可以查看和修改这些记忆。",
    "ownerless": "它的下一位所有者将能查看这些记忆。",
}


@pytest.mark.parametrize("key", ["hello.synth", "privacy.full"])
@pytest.mark.parametrize("locale,expected", [("en", ENGLISH), ("zh-CN", CHINESE)])
@pytest.mark.parametrize("reader", ["owner", "other", "ownerless"])
def test_a_shared_synth_says_what_it_remembers_in_the_readers_form(key, locale, expected, reader):
    owner = None if reader == "ownerless" else "owner@example.test"
    text = render_plain(key, locale, name="Robin", product="HartMesh", email="reader@example.test", role=None, sharing="shared", owner=owner, reader_is_manager=reader == "owner", protected=False)
    assert expected["conversation"] in text and expected[reader] in text
    assert not [form for form in {"private", "owner", "other", "ownerless"} - {reader} if expected[form] in text]


@pytest.mark.parametrize("key", ["hello.synth", "privacy.full"])
@pytest.mark.parametrize("locale,expected", [("en", ENGLISH), ("zh-CN", CHINESE)])
def test_a_private_synth_says_only_that_nobody_else_can_use_it(key, locale, expected):
    text = render_plain(key, locale, name="Robin", product="HartMesh", email="reader@example.test", role=None, sharing="private", owner="owner@example.test", reader_is_manager=True, protected=False)
    assert expected["private"] in text
    assert not [form for form in ("conversation", "owner", "other", "ownerless") if expected[form] in text]


@pytest.mark.parametrize("locale", ["en", "zh-CN"])
def test_a_lost_chat_names_neither_the_synth_nor_its_owner(locale):
    assert not [name for _, name, _, _ in Formatter().parse(catalog(locale)["access.agent_off"]) if name]

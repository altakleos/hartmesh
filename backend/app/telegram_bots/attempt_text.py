"""Pure interruption wording; provenance and navigation belong to the source."""

from html import escape

from app.telegram_bots.render import _clip, render

ATTEMPT_KEYS = frozenset({"interrupted", "attempt.failed", "attempt.no_result", "attempt.stopped_restart"})
CONTAINED_REASONS = frozenset({"container-absent", "run-orphaned", "run-never-started", "start-failed", "outcome-uncertain", "idle", "lifecycle", "storage-recovery", "operator", "host-replaced"})
FAILED_REASONS = frozenset({"busy", "run-limit", "restarting", "starting-elsewhere", "start-failed", "files-full", "storage-busy"})
NOT_STARTED = frozenset({"run-never-started", "start-failed"})
FILES_REASONS = frozenset({"outcome-uncertain", "host-replaced", "storage-recovery"})


def concealed_attempt(key, values):
    if key == "interrupted" and values.get("reason") in NOT_STARTED:
        return "concealed.not_started"
    return "concealed.interrupted" if key in {"interrupted", "attempt.stopped_restart"} else "concealed.no_result"


def limit_text(seconds, locale):
    if seconds % 3600:
        return render("task.minutes", locale, n=max(1, round(seconds / 60)))
    return render("task.hour", locale) if seconds == 3600 else render("task.hours", locale, n=seconds // 3600)


def with_next(body, key, locale, moment):
    """Add when the task runs next. After several lines it has its own."""
    sentence = render(key, locale, next=moment)
    return body + ("\n" if "\n" in body else "" if locale == "zh-CN" else " ") + sentence


def attempt_html(key, values, locale):
    """``time`` stands beside the values of work that a time of a task started; then the task gives the name."""
    time = values.get("time")
    if time is None:
        return _attempt_html(key, values, locale)
    if time["reason"] == "limit":
        body = render("task.why.limit", locale, name=values["name"], limit=limit_text(time["limit"], locale))
    elif time["reason"] is not None:
        body = render("task.why." + time["reason"], locale, name=values["name"])
    elif key == "attempt.failed" and values.get("step_limit") is not True and values.get("reason") not in FAILED_REASONS:
        body = render("task.why.error", locale, name=values["name"])
    else:
        body = _attempt_html(key, values, locale).partition("\n")[2]
    if time["next"] is not None:
        body = with_next(body, "task.again", locale, time["next"])
    return render("task.unfinished", locale, task=time["task"]) + "\n" + body


def _attempt_html(key, values, locale):
    if key == "interrupted":
        reason = values.get("reason")
        title = "interrupted.title_not_started" if reason in NOT_STARTED else "interrupted"
        lines = [render(title, locale, **values), render("interrupted.reason." + (reason if reason in CONTAINED_REASONS else "unknown"), locale, **values)]
        if reason in CONTAINED_REASONS - NOT_STARTED - {"storage-recovery", "host-replaced"}:
            lines.append(render("attempt.work_kept", locale))
        if reason == "operator" and values.get("ask_administrator") is True and values.get("reader_is_administrator") is not True:
            lines.append(render("unavailable.ask_admin", locale))
        return "\n".join(lines)
    if key == "attempt.failed":
        reason = values.get("reason")
        if values.get("step_limit") is True:
            if values.get("resume_offered") is not True:
                form = "step_limit_stopped"
            else:
                form = "step_limit" if values.get("reader_is_manager") is True else "step_limit_ask"
            return render("attempt.failed." + form, locale, **values)
        if reason not in FAILED_REASONS:
            return render("attempt.failed.other", locale, **values)
        form = "files-full_ask" if reason == "files-full" and values.get("reader_is_manager") is not True else reason
        return render(key, locale, **values) + "\n" + render("attempt.failed." + form, locale, **values)
    if key == "attempt.no_result":
        excerpt = values.get("excerpt")
        lines = [render("attempt.no_result_excerpt" if excerpt else key, locale, **values)]
        if values.get("progress"):
            lines.append(render("attempt.latest", locale, **values))
        if excerpt:
            lines.extend((render("attempt.wrote_last", locale, **values), escape(_clip(excerpt, 600, at_word=True), quote=True)))
        return "\n".join(lines)
    if key == "attempt.stopped_restart":
        return render(key, locale, **values)
    raise ValueError("unsupported-attempt-notice")

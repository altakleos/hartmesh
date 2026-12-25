"""Pure wording for a qualified Work action; no read, command or retry authority."""

from dataclasses import dataclass

from app.telegram_bots.errors import WORK_DENIALS, key_for_reader
from deerflow.agent_instances import agent_access
from deerflow.agent_instances.work import UNRESOLVED


@dataclass(frozen=True)
class WorkOutcomeText:
    key: str
    echo: str | None = None
    open_assignment: bool = False
    retry_action: bool = False
    refresh_request: bool = False


def outcome_text(act, *, purpose, permissions, attempt_status, continued=False, holder=None):
    """The caller must qualify the exact receipt and current reader before display.

    ``holder`` is who has the task in hand, if it is not the reader: only that person resumes it.
    """
    if act.state == "uncertain":
        return WorkOutcomeText("act.unconfirmed", retry_action=True)
    if act.state in {"pending", "waiting"}:
        if act.reason == "attempt-unresolved":
            return WorkOutcomeText("decide.wait" if act.kind in {"decide", "accept"} else "tap.failed")
        if act.reason == "actions-paused":
            return WorkOutcomeText("link.limited")
        return None
    if act.state == "refused":
        # The account's permissions and its access are not who owns the synth.
        if act.reason == "ceiling":
            return WorkOutcomeText("denied.permission")
        if act.reason == "access-off":
            return WorkOutcomeText("access.agent_off")
        return WorkOutcomeText("tap.failed" if act.reason in {"invalid", "storage-busy"} else WORK_DENIALS.get(act.kind, "denied.other"))
    if act.state == "conflict":
        return WorkOutcomeText("stale.changed_resend", refresh_request=True)
    if act.state != "done":
        raise ValueError("unsupported-work-outcome")
    if act.kind == "respond":
        disposition = act.body.get("disposition", "supplied")
        if disposition != "supplied":
            return WorkOutcomeText(key_for_reader("ask.cant_saved", permissions), open_assignment=agent_access.manages(permissions))
        if purpose in {"decision", "review"}:
            return WorkOutcomeText("decide.comment_saved")
        unresolved = attempt_status in UNRESOLVED
        key = "ask.saved" if continued else "ask.saved_running" if attempt_status == "running" else "ask.saved_waiting" if unresolved else "ask.saved_next"
        return WorkOutcomeText(key, echo=act.body.get("text"), open_assignment=not unresolved and holder is None)
    if act.kind == "decide":
        return WorkOutcomeText("decide.saved" if continued else "decide.saved_next", open_assignment=holder is None)
    if act.kind == "accept":
        return WorkOutcomeText("review.done_line")
    if act.kind == "changes_requested":
        return WorkOutcomeText("review.changes_recorded" if continued else "review.changes_saved", open_assignment=True)
    raise ValueError("unsupported-work-outcome")


@dataclass(frozen=True)
class WorkOutcomePresentation:
    text: WorkOutcomeText
    parts: tuple[dict, ...]


def present_outcome(act, *, purpose, permissions, attempt_status, locale, values, protected=False, continued=False, file_answer=None, holder=None, holder_name=None):
    """Render complete text only; the receipt owner separately installs controls."""
    from app.telegram_bots.render import render
    from app.telegram_bots.split import split_html, visible_text

    shown = outcome_text(act, purpose=purpose, permissions=permissions, attempt_status=attempt_status, continued=continued, holder=holder)
    if shown is None:
        return None
    supplied = dict(values)
    if act.kind == "changes_requested" and act.state == "done":
        supplied["text"] = act.body["note"]
    html = render(shown.key, locale, **supplied)
    if holder is not None and attempt_status != "running" and shown.key in {"ask.saved_next", "ask.saved_waiting", "decide.saved_next"}:
        # An empty one cannot use the synth now.
        html += "\n" + (render("ask.saved_for", locale, person=holder_name) if holder else render("ask.saved_for_nobody", locale))
    if act.kind == "decide" and act.state == "done" and "decision_time" in supplied:
        html = render("decide.done_line", locale, time=supplied["decision_time"], decision=act.body["note"]) + "\n\n" + html
    if shown.echo is not None:
        if file_answer is None:
            html = render("ask.saved_echo", locale, text=shown.echo) + "\n\n" + html
        else:
            names = file_answer["files"] if "files" in file_answer else [file_answer["file"]]
            prefix = "\n".join(render("ask.saved_file", locale, file=name, name=values["name"]) for name in names)
            if file_answer["caption"]:
                prefix += "\n\n" + render("ask.saved_echo", locale, text=file_answer["caption"])
            html = prefix + "\n\n" + html
    return WorkOutcomePresentation(shown, tuple({"kind": "text", "html": part, "visible_text": visible_text(part), "protect_content": protected} for part in split_html(html)))

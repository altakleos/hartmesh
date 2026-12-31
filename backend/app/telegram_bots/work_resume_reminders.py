"""Saved-answer reminders qualify unchanged, unresumed information requests."""

from datetime import timedelta

from sqlalchemy import exists, null, select

from app.telegram_bots.notifications import aware
from app.telegram_bots.producer import ProductSourceRetired
from app.telegram_bots.statement_aliases import aliased
from app.telegram_bots.work_answer_news import AnswerNews
from app.telegram_bots.work_result_identity import digest
from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.human_input import HumanInput
from deerflow.persistence.agent_instances.work import AgentWorkEventRow
from deerflow.persistence.user.model import UserRow


class ResumeReminder(AnswerNews):
    def __init__(self, link, item):
        super().__init__(item)
        self.link = link

    def extend(self, query):
        result = super().extend(query)
        self.later_column = len(result.column_descriptions)
        later, event = aliased(AgentWorkEventRow), AgentWorkEventRow
        resumed = exists(select(later.id).where(later.work_id == event.work_id, later.revision > event.revision, later.action.in_(("activate", "stop", "edit", "cancel", "reopen"))).correlate(event))
        # Only whoever has the task in hand can do what the reminder asks for.
        return result.add_columns(resumed, task_access.who_else(self.link.owner_user_id, account=aliased(UserRow)) if timed_tasks.SYNTH_TASKS_READY else null())

    def qualify(self, rows, event, work, intent):
        signature = super().qualify(rows, event, work, intent)
        _receipt, request, response, unresolved = rows[0][self.column : self.column + 4]
        if response.actor_id != self.link.owner_user_id:
            raise ProductSourceRetired()
        if rows[0][self.later_column] or rows[0][self.later_column + 1] is not None or unresolved or request.state != "answered" or not HumanInput._source_current(request, work):
            raise ProductSourceRetired("resumed")
        self.due = aware(response.created_at) + timedelta(minutes=60)
        return digest([signature, self.due.isoformat()])

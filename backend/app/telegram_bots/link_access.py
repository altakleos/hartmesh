"""Join what a link's owner holds of its synth, without reading everybody's rows first."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import and_

from deerflow.access import synths as agent_access

if TYPE_CHECKING:
    from app.telegram_bots.links import BotLink


def access_of(grant, instance, bot, link: BotLink):
    """On what to join ``agent_access.people()`` (``grant``) to the link's row ``bot`` and its synth's row ``instance``.

    The first two conditions decide. The other two name the synth and the person of the link the caller captured: with
    them PostgreSQL looks up this one row, and without them it reads every owner and every grant for each question. They
    take nothing away from a caller that refuses a row which no longer has the captured owner and synth. Every caller
    must do that.
    """
    return and_(agent_access.for_person(grant, instance, bot.owner_user_id), grant.c.instance_id == link.agent_ref, grant.c.user_id == link.owner_user_id)

"""What a model is told of a choice that limits the company's connection: its name, what is missing, and who can change it.

An administrator's choice holds everybody back, an owner's only the synth. Where both do, the administrator's is told.
"""

from sqlalchemy import select

from deerflow.agent_instances.contract import Refusal
from deerflow.mcp.service_connections import get_connection_store, held_back
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.service_connections.model import WITH, ServiceConnectionRow
from deerflow.persistence.user.access import holds_admin_role
from deerflow.persistence.user.directory import reads_as_address
from deerflow.persistence.user.model import UserRow

_WHERE = "in Settings, Connections, under Company connections"
_MISSING = " So you do not have: {names}."
_NEWER = " {service} also offers something newer that is not available to you yet."

GUIDANCE = (
    "Asked for something that such a setting leaves out, do the part you can do, for instance prepare the text, then say in one sentence what is still undone, "
    "that the company's connection is on that setting, by its name in the person's language, and who can change it. "
    "Never say or suggest that it was done, and do not try to get the same result through another tool, or through another account without saying so."
)


def missing(held, service):
    return ((_MISSING if held.critical else "") + (_NEWER if held.newer else "")).format(names=", ".join(held.critical), service=service)


def _company_holds_back(db, service_id):
    found = db.execute(select(ServiceConnectionRow.choice).where(ServiceConnectionRow.service_id == service_id, ServiceConnectionRow.scope == "company")).one_or_none()
    return found is not None and found.choice != WITH


def held_by(service_id):
    """For the event of a refused step: whose choice kept it back, the company's where both do. Empty where it cannot be read."""
    try:
        with get_connection_store().transaction() as db:
            return {"held_by": "company" if _company_holds_back(db, service_id) else "synth"}
    except Refusal:
        return {}


def _who(db, synth_id, reader):
    synth = db.get(AgentInstanceRow, synth_id)
    owner = db.get(UserRow, synth.owner_id) if synth and synth.owner_id else None
    if owner is None:
        return " You have no owner who can change it. An administrator can assign one."
    if reader == owner.id:
        return " The person who sent this message is your owner and can change it in your settings."
    # The model's provider reads this with every step, and so may everybody who writes to the synth: no address, also not as a name.
    name = (owner.display_name or "").strip()
    if not name or reads_as_address(name):
        return " Your owner can change it in your settings. Your page says who owns you, and you may say so."
    return f" Your owner, {name}, can change it in your settings."


def synth_note(definition, service, names, *, synth_id, reader):
    """For a synth's inventory, or None where nothing is kept back. ``reader``: who wrote to it; None where it works alone."""
    held = held_back(definition, names)
    if held is None:
        return None
    called = f'"{held.choice.en}" (in Chinese: "{held.choice.zh}")'
    try:
        with definition.store_for_use().transaction() as db:
            if _company_holds_back(db, definition.service_connection["service_id"]):
                note = f"The company's {service} connection is set to {called} for everybody."
                who = f" The person who sent this message can change it {_WHERE}." if reader and holds_admin_role(db, db.get(UserRow, reader)) else " An administrator can change it."
            else:
                note, who = f"The company's {service} connection is set to {called} for you.", _who(db, synth_id, reader)
    except Refusal:
        note, who = f"The company's {service} connection is set to {called}.", ""
    return note + missing(held, service) + who


def chat_prompt(limited, user_id):
    """For a chat without a synth. ``limited``: each company connection the run has, by name, with what is kept back."""
    if not limited:
        return ""
    with get_connection_store().transaction() as db:
        administrator = holds_admin_role(db, db.get(UserRow, user_id))
    lines = "\n".join(f'- {service}: "{held.choice.en}" (in Chinese: "{held.choice.zh}").{missing(held, service)}' for service, held in limited)
    who = f"The person can change it {_WHERE}." if administrator else "An administrator can change it; the person cannot."
    return f"\n\n<company_connections_with_a_setting>\nAn administrator set what these connections of the company may be used for, by everybody:\n{lines}\n{who} {GUIDANCE}\n</company_connections_with_a_setting>"

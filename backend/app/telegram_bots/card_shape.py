"""What a stored card stands for, apart from the words it was written in.

A card keeps the facts it was made from, its text and its buttons. The facts
are checked by whoever reads the card; here its text and buttons are compared
with what the same facts give today. A release may word that differently, or
need another number of messages for it. So sentences and labels never decide:
only what kind of message each one is and what each button does.
"""

from app.telegram_bots.split import visible_text
from app.telegram_bots.work_actions import same_body, thaw

_WORDS = {"html", "visible_text"}
# Only the last message of a card carries these.
_LAST = {"stored_keyboard", "force_reply"}


def _button(button):
    return {key: value for key, value in button.items() if key not in {"label", "label_values"}}


def same_buttons(stored, rendered):
    """Whether each button is at its place and does the same, whatever it says."""
    return same_body([[_button(button) for button in line] for line in stored], [[_button(button) for button in line] for line in rendered])


def _shape(parts):
    result = []
    for index, part in enumerate(parts):
        if any(part.get(key) for key in _LAST) and index != len(parts) - 1:
            raise ValueError("invalid-card")
        if "html" in part and (type(part["html"]) is not str or part.get("visible_text") != visible_text(part["html"])):
            raise ValueError("invalid-card")
        value = {key: thaw(item) for key, item in part.items() if key not in _WORDS | _LAST}
        source = value.get("source_ref")
        if source is not None and "part" in source["values"]:
            if type(source["values"]["part"]) is not int or source["values"]["part"] != index:
                raise ValueError("invalid-card")
            del source["values"]["part"]
        if "files" in value:
            # A file that can't be named is called "a file". The card itself keeps its words.
            value["files"] = [{key: item for key, item in file.items() if key != "filename" or file["source"] is not None} for file in value["files"]]
        # One text sent as several messages is one text.
        if "html" in part and result and result[-1] == (True, value):
            continue
        result.append(("html" in part, value))
    return result, {key: parts[-1].get(key) for key in _LAST} if parts else {}


def same_parts(stored, rendered):
    """Whether both are the same card. Stored parts that are no card at all raise ``ValueError``."""
    return same_body(_shape(stored), _shape(rendered))


def same_plan(stored, planned):
    """Whether a message planned again is the one already stored, whose words then stay."""

    def rest(plan):
        return {key: value for key, value in plan.items() if key not in {"parts", "keyboard"}}

    try:
        return same_body(rest(stored), rest(planned)) and same_parts(stored["parts"], planned["parts"]) and same_buttons(stored["keyboard"], planned["keyboard"])
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return False

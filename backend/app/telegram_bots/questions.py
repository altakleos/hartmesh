"""Who a question of an assignment waits for: the synth's owner, whoever that is when it is read.

A question names nobody. Without an owner it waits for the next one.
"""


def waits_for(owner_id, person) -> bool:
    """Whether the questions of a synth with this owner wait for this person."""
    return owner_id is not None and owner_id == person


def answerable(request) -> bool:
    """Whether the reader of this view may answer or decide the question it shows."""
    return request["can_answer"] if request["purpose"] == "information" else request["can_decide"]

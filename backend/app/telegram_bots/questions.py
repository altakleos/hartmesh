"""Whether the reader of a question may answer it. Whom one waits for is ``task_relations.waits_for_reader``."""


def answerable(request) -> bool:
    """Whether the reader of this view may answer or decide the question it shows."""
    now, before = ("can_answer", "can_respond") if request["purpose"] == "information" else ("can_decide", "can_manage")
    # A message sent before the upgrade holds the view as it was read then.
    return request[now] if now in request else request[before]


def may_decline(request) -> bool:
    """Whether the reader may say that they can't answer: only whoever has the task in hand. Others who read it leave the question to those who can."""
    return request.get("can_recover_response", True)

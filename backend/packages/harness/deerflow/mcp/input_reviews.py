"""Private evidence for a single prepared revision, inside the review transaction."""

from deerflow.mcp.account_continuity import check_sender
from deerflow.mcp.standing_choices import Choices, Task
from deerflow.runtime.instruction_history import Instructions
from deerflow.runtime.result_history import Read, for_work
from deerflow.sandbox.file_material import GAP, pack, unpack


def _task(host):
    identify = getattr(host, "task_identity", None)
    if callable(identify):
        try:
            task = identify()
            if type(task) is Task:
                return task, task.approval_scope()
        except Exception:
            pass
    return None, None


def _seal(store, action):
    return store.seal([action["chain"], action["wire"], action["inputs"]])


def capture(store, host, action, original):
    if "item" in action and "inputs" in action:
        # A new version of this item still uses the original work.
        include_item(store, action)
        return
    auth = host.authorize()
    if auth.binding != action["owner"]:
        raise ValueError("Action unavailable")
    material = for_work(auth.work)
    if original:
        for file in original.files:
            material = material.merge(file.source)
    action["inputs"] = dict(material=pack(material), task=_task(host)[1])
    from deerflow.mcp.task_sending import capture_run

    capture_run(store, host, auth, action["inputs"])
    if "item" in action:
        include_item(store, action)
    else:
        action["input_binding"] = _seal(store, action)


def include_item(store, action):
    if read := action["item"].get("source"):
        material = unpack(action["inputs"]["material"])
        action["inputs"]["material"] = pack(material._replace(reads=material.reads | {Read(*read)}))
    action["input_binding"] = _seal(store, action)


def _allowed(store, host, task_binding, call, verified):
    choices = getattr(host, "input_choices", None)
    if type(choices) is not Choices:
        return False
    auth = host.authorize()
    if not auth.credential_sign_in or auth.binding != call.owner:
        return False
    current = check_sender(store.transaction(), host, auth)
    if verified is None:
        task, identity = _task(host)
    else:
        # Never ask a second adapter to resolve the task again after the
        # ordinary decision, or use a detached copy of the permission set.
        if choices is not verified.choices:
            return False
        task = verified.task
        identity = task.approval_scope() if task else None
    return choices.allows_outside(current, auth, task if identity == task_binding else None, call.match)


def _unmatched(host, material):
    if not material.instructions:
        return set()
    ledger = Instructions()
    ledger.add(material.instructions)
    try:
        # Use the installation's current reviews, including other services.
        definition, _, _ = host.checkpoint()
        return ledger.unmatched(definition.store_for_use().catalog)
    except Exception:
        return ledger.items


def assess(store, host, action, call, original, verified=None):
    if "inputs" in action or "input_binding" in action:
        if "inputs" not in action or _seal(store, action) != action.get("input_binding"):
            raise ValueError("Action unavailable")
        material = unpack(action["inputs"]["material"])
        task = action["inputs"]["task"]
    else:
        # A pre-upgrade proposal cannot borrow the caller's current context.
        material, task = GAP, None
        if original:
            for file in original.files:
                material = material.merge(file.source)
    unmatched = _unmatched(host, material)
    action["input_facts"] = dict(outside=bool(material.reads), origin_gap=material.unknown, instruction_gap=material.instruction_gap, unreviewed=bool(unmatched))
    reasons = []
    if call.match.effect in ("send", "change"):
        if material.reads and not _allowed(store, host, task, call, verified):
            reasons.append("outside")
        if material.unknown:
            reasons.append("origin")
        if material.instruction_gap or unmatched:
            reasons.append("instructions")
    return reasons, sorted(f"{kind}:{digest}" for kind, digest in unmatched) if "instructions" in reasons else []

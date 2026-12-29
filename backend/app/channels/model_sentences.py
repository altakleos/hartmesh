"""Localized, plain-text model updates for chat transports."""

from urllib.parse import quote

from app.channels.run_errors import classify_model_failure

SENTENCES = {
    "en-US": {
        "other_model": "{asked} could not answer, so {answered} did.",
        "other_model_without_pictures": "{asked} could not answer, so {answered} did, without the pictures.",
        "no_longer_offered": "{asked} is no longer offered here, so {answered} answered.",
        "error.model_unanswered": "No AI model can answer right now. Your message is kept here. Ask an administrator.",
        "error.model_unanswered_admin": "No AI model can answer right now. Your message is kept here. Open AI models in {product} on the web to see why.",
        "error.no_model": "No AI model is set up here yet. Ask an administrator.",
        "error.no_model_admin": "No AI model is set up here yet. Open AI models in {product} on the web.",
        "error.model_rejected": "{model} did not accept this message. Change it, choose another model, or send /new to start a new one.",
        "error.model_too_long": "This conversation is too long for {model} to go on. Send /new to start a new one.",
    },
    "zh-CN": {
        "other_model": "{asked} 未能回答，因此由 {answered} 回答。",
        "other_model_without_pictures": "{asked} 未能回答，因此由 {answered} 回答，但它看不到图片。",
        "no_longer_offered": "这里不再提供 {asked}，因此由 {answered} 回答。",
        "error.model_unanswered": "现在没有 AI 模型可以回答。你的消息已保留在这里。请联系管理员。",
        "error.model_unanswered_admin": "现在没有 AI 模型可以回答。你的消息已保留在这里。请在 {product} 网页版中打开“AI 模型”查看原因。",
        "error.no_model": "这里尚未设置 AI 模型。请联系管理员。",
        "error.no_model_admin": "这里尚未设置 AI 模型。请在 {product} 网页版中打开“AI 模型”。",
        "error.model_rejected": "{model} 没有接受这条消息。请修改消息、选择其他模型，或发送 /new 开始新的对话。",
        "error.model_too_long": "这段对话对 {model} 来说太长，无法继续。请发送 /new 开始新的对话。",
    },
}


async def reader_key(key, owner):
    from app.telegram_bots.authority import is_administrator

    if key in {"error.model_unanswered", "error.no_model"} and owner and await is_administrator(owner):
        return key + "_admin"
    return key


def withdrawals(data):
    # A model's attempt given up, or a preview found to have shown thinking.
    if type(data) is dict and data.get("type") in ("llm.withdrawn", "preview.withdrawn") and type(values := data.get("withdrawn")) is list and all(type(item) is str and item for item in values):
        return frozenset(values)
    return frozenset()


def line_text(line, locale):
    language = "zh-CN" if locale == "zh-CN" else "en-US"
    return SENTENCES[language][line.kind].format(asked=line.asked, answered=line.answered)


async def run_notice(client, thread, receipt, headers, *, failed, locale, owner):
    """Read the SDK's acknowledged run only, under its original owner."""
    from app.gateway.model_lines import run_caption

    if receipt.get("thread_id") != thread or not (run := receipt.get("run_id")):
        return None
    path = f"/threads/{quote(thread, safe='')}/runs/{quote(run, safe='')}/events"

    async def read(params):
        rows = await client.http.get(path, headers=headers, params={"event_types": "run.error" if failed else "llm.stand_in", **params})
        if any(row.get("thread_id", thread) != thread or row.get("run_id", run) != run for row in rows):
            raise ValueError("Unexpected event scope")
        return rows

    try:
        if not failed:
            line = await run_caption(read)
            return line_text(line, locale) if line else None
        failure = classify_model_failure(await read({"limit": 64}))
    except Exception:
        # A missing or unreadable record proves no switch and no failure class.
        return None
    if failure:
        key = "error.model_rejected" if failure[0] == "rejected_request" else "error.model_unanswered"
        return await model_error(key, locale, owner, model=failure[1])
    return None


async def model_error(key, locale, owner, *, model=None):
    from app.channels.brand import channel_product

    key = await reader_key(key, owner)
    return SENTENCES[locale][key].format(product=channel_product(), model=model)

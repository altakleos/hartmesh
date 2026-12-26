"""While the first page's gate is closed, the API description says nothing of it."""

# What the first page adds to the description. Paths and schemas are matched
# by their last part, fields and parameters by their whole name.
NAMES = {"first_page", "starter", "dictated", "switch_on", "switches_on", "SwitchingSignInRequest"}
# The released schemas the first page adds to: exactly the released fields, so
# that nothing of it is in them under any name. A field the release itself gains
# is added here.
RELEASED_FIELDS = {
    "FeaturesResponse": """accounts agent_instances agents_api ai_models_attention branding browser_control channel_pictures
        connection_sign_in conversation_references customer_administration file_browser knowledge_base mcp_tasks
        message_search password_links people people_search returned_work run_inputs scheduled_tasks shared_conversations storage_spaces subagent_batches
        synth_tasks telegram thread_activity ui voice_input""",
    "ResendInput": "files knowledge_scope text",
    "SignInRequest": "return_to scope",
}


def _names(value):
    """Every name a client could be written against: keys, and what parameters and lists call things."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"description", "summary"}:
                continue
            yield key
            if key in {"name", "$ref"} and isinstance(item, str):
                yield item
            if key == "required" and isinstance(item, list):
                yield from item
            yield from _names(item)
    elif isinstance(value, list):
        for item in value:
            yield from _names(item)


def test_nothing_of_the_first_page_is_described():
    from app.gateway import first_page
    from app.gateway.app import create_app

    assert first_page.FIRST_PAGE_READY is False
    description = create_app().openapi()
    described = set(_names(description))
    assert len(described) > 1000, "the walk has lost the description"
    assert sorted(name for name in described if name.rsplit("/", 1)[-1] in NAMES or "first-page" in name) == []
    schemas = description["components"]["schemas"]
    assert {name: sorted(schemas[name]["properties"]) for name in RELEASED_FIELDS} == {name: sorted(fields.split()) for name, fields in RELEASED_FIELDS.items()}

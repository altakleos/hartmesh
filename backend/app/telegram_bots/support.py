"""Resolve operator support from installation settings, off the event loop."""


def support_name(config=None) -> str | None:
    from deerflow.config.app_config import get_app_config
    from deerflow.config.product_identity import identity_for
    from deerflow.config.tenant_bundle import configured_tenant_bundle

    if config is None:
        config = get_app_config()
    provider = identity_for(config).get("provider")
    if provider:
        return provider["name"]
    from deerflow.config.identity_pack import selected

    if selected(config)[0].owns_provider:
        return None
    path = getattr(getattr(config, "tenant_bundle", None), "path", None)
    return configured_tenant_bundle(path).provider_name

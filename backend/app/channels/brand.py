"""Read the product already admitted by the running Gateway."""


def channel_product() -> str:
    from deerflow.config.app_config import peek_loaded_app_config
    from deerflow.config.ui_config import product_name

    return product_name(peek_loaded_app_config())


def channel_provider() -> str:
    """Who provides the product, or the product's own name where nobody is named."""
    from deerflow.config.app_config import peek_loaded_app_config
    from deerflow.config.product_identity import identity_for

    provider = identity_for(peek_loaded_app_config())["provider"]
    return provider["name"] if provider else channel_product()

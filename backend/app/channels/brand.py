"""Read the product already admitted by the running Gateway."""


def channel_product() -> str:
    from deerflow.config.app_config import peek_loaded_app_config
    from deerflow.config.ui_config import product_name

    return product_name(peek_loaded_app_config())

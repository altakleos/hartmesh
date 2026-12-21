"""Configuration for offline tests that admit a run with a stub worker."""


def run_model(name="parent"):
    return {"name": name, "use": "test:Chat", "model": name}


def run_config():
    from deerflow.config.app_config import AppConfig

    return AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "models": [run_model()]})

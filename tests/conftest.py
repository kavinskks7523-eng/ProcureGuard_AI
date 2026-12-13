"""Safety net: no test may touch the developer's real database or models folder, even if it forgets to use a fixture."""
import pytest


@pytest.fixture(autouse=True)
def _isolate_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("PROCUREGUARD_DB_PATH", str(tmp_path / "default_test.db"))
    models = tmp_path / "default_models"
    monkeypatch.setenv("PROCUREGUARD_MODEL_DIR", str(models))
    import config.settings
    import fraud.engine
    monkeypatch.setattr(config.settings, "MODEL_DIR", models)       # MODEL_DIR is read at import time, so patch the loaded values too
    monkeypatch.setattr(fraud.engine, "MODEL_DIR", models)

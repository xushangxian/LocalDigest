"""Global test isolation: never write into the user's real logs/ directory."""
import pytest

from localdigest import config as cfgmod


@pytest.fixture(autouse=True)
def _isolate_log_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(cfgmod.config, "log_dir", str(tmp_path))

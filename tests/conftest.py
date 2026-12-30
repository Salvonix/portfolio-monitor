import pytest


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """Every test gets its own local folder: nothing touches the real reports or price cache."""
    monkeypatch.setenv("PORTMON_HOME", str(tmp_path / "home"))
    return tmp_path / "home"

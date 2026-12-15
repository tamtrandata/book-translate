import pytest

from standin import StandIn


@pytest.fixture
def standin():
    with StandIn() as s:
        yield s


@pytest.fixture(autouse=True)
def private_home(tmp_path, monkeypatch):
    """Every test gets its own key folder so none touches the real one."""
    monkeypatch.setenv("BOOKTRANS_HOME", str(tmp_path / "home"))
    for p in ("DEEPSEEK", "OPENROUTER"):
        monkeypatch.delenv(f"{p}_API_KEY", raising=False)

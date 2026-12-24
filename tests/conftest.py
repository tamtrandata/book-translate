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


@pytest.fixture(autouse=True)
def babeldoc_downloads_as_shipped(monkeypatch):
    """engine/assets.install wraps BabelDOC's download for the whole process, and a build run in a test or a figure
    label printed in one calls it. Setting the attribute to itself makes monkeypatch put back the function this test
    started with, so no test hands the next one a wrapped download."""
    from babeldoc.assets import assets

    monkeypatch.setattr(assets, "download_file", assets.download_file)

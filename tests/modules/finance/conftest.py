import pytest


@pytest.fixture(autouse=True)
def payment_journal_volume(tmp_path, monkeypatch):
    """Processes within one test share one journal volume. Tests never share it, nor use the host's."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("LONGHAO_SPENDING_LOOKUP_ONLY", raising=False)

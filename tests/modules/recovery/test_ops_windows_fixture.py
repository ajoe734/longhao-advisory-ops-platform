"""Exercise the hosted delivery evidence hook without a listener or browser."""
import json
from pathlib import Path

from fastapi.testclient import TestClient

from qa.test_ux_v4_recovery import act, get


def test_windows_delivery_original_and_independent_closure(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[3]
    monkeypatch.syspath_prepend(str(root / "tools/ux5-ops-windows"))
    monkeypatch.syspath_prepend(str(root / "tests/e2e/ux4_uat/windows"))
    import run_ops
    import run_windows

    for key, value in run_windows.environment().items():
        if key.startswith("LONGHAO_"):
            monkeypatch.setenv(key, value)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    build = run_windows.build_fixture

    def offline_build(mode):
        # The helper itself patches uvicorn.run during seeding.
        result = build(mode)
        monkeypatch.chdir(tmp_path)
        return result

    def exercise(mode):
        app, _, _ = run_windows.build_fixture(mode)
        uid = Path("delivery.txt").read_text(encoding="ascii")
        operator, supervisor = "delivery-operator", "delivery-supervisor"
        with TestClient(app) as client:
            pending = get(client, "delivery", uid, operator)
            assert pending.json()["state"] == "unknown"
            result = act(client, "delivery", pending, operator)
            assert result.json()["provider_ref"] == "synthetic-ops-original", result.text
            confirmed = get(client, "delivery", uid, supervisor)
            closed = act(client, "delivery", confirmed, supervisor, "close",
                         root_cause="callback_lost", follow_up="provider_improvement")
            assert closed.json()["resolution"]["closure"]["effects"] == 1, closed.text

    monkeypatch.setattr(run_windows, "build_fixture", offline_build)
    monkeypatch.setattr(run_windows, "serve_fixture", exercise)
    run_ops.serve()
    assert json.loads((tmp_path / "provider.json").read_text()) == {
        "original_lookups": 1, "sends": 0, "reference": "synthetic-ops-original",
    }

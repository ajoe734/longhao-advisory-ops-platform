"""Acceptance coverage for the UX v4 shared shell worklist contract."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY


ROOT = Path(__file__).resolve().parents[1]


def auth(persona: str) -> dict[str, str]:
    return {"Authorization": PERSONAS_BY_KEY[persona].authorization}


def test_worklist_returns_actionable_fields_and_unknown_recovery_for_authorized_operator():
    client = TestClient(create_app(PlatformRuntime.bootstrap()))
    response = client.get("/api/v1/work-items", headers=auth("delivery-operator"))

    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    item = items[0]
    assert item["workspace"] == "發布與交付"
    assert item["status"] == "unknown_external_result"
    assert item["safe_recovery"] == "查詢原交付"
    assert item["correlation_reference"] == "corr-delivery-synth-001"
    assert {"source", "reason", "assignee", "due_at", "next_step", "open_path"} <= set(item)
    assert "allowed_roles" not in item


def test_worklist_enforces_server_side_role_filtering_and_denies_non_staff():
    client = TestClient(create_app(PlatformRuntime.bootstrap()))

    sales = client.get("/api/v1/work-items", headers=auth("sales"))
    assert sales.status_code == 200
    assert {item["workspace"] for item in sales.json()["items"]} == {"業務機會與績效"}
    assert "team_summary" not in sales.json()

    denied = client.get("/api/v1/work-items", headers=auth("member-a"))
    assert denied.status_code == 403
    assert denied.json()["code"] == "WORKSPACE_ACCESS_DENIED"


def test_worklist_permits_successful_empty_state_and_privileged_team_summary():
    client = TestClient(create_app(PlatformRuntime.bootstrap()))

    empty = client.get("/api/v1/work-items", headers=auth("contract-operator"))
    assert empty.status_code == 200
    assert empty.json()["items"] == []

    admin = client.get("/api/v1/work-items", headers=auth("platform-admin"))
    assert admin.status_code == 200
    assert len(admin.json()["items"]) >= 12
    assert admin.json()["team_summary"]["scope"] == "合成資料／僅供開發驗收"


def test_shared_shell_exposes_v4_navigation_state_recovery_and_failure_ui():
    workbench = (ROOT / "apps/admin/src/shell/workbench.tsx").read_text(encoding="utf-8")
    app = (ROOT / "apps/admin/src/App.tsx").read_text(encoding="utf-8")
    platform = (ROOT / "apps/admin/src/platform.ts").read_text(encoding="utf-8")
    css = (ROOT / "apps/admin/src/styles.css").read_text(encoding="utf-8")

    for label in (
        "我的工作", "客戶與申辦", "投資組合與訂閱", "研究與決策", "發布與交付",
        "業務機會與績效", "服務與客服", "財會與獎金", "法遵與AML", "稽核",
        "人員與權限", "系統與資安", "經營分析",
    ):
        assert label in workbench
    assert "preserveWorkListContext" in workbench
    assert "returnToWorkList" in workbench
    assert "scrollTo" in workbench
    assert "工作清單載入失敗" in workbench
    assert "這不是空清單" in workbench
    assert "重新載入" in workbench
    assert "沒有工作台權限" in workbench
    assert "unknown_external_result" in workbench
    assert "<Workbench" in app
    assert "ReturnToWorkListButton" in app
    assert '|| "/work"' in platform
    assert "@media (max-width: 1024px)" in css
    # The UX v4 home is additive; all pre-existing registry deep links remain registered.
    assert '"path":"/customers"' in (ROOT / "apps/admin/src/registry.json").read_text(encoding="utf-8")

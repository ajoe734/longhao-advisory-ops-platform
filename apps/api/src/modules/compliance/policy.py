"""UC-18 governance sources and the production-safe gate for new services."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

SERVICES = {
    "model_signal_subscription": "將共用模型組合的訊號列為可訂閱服務。",
    "dedicated_member_portfolio": "親帶會員使用獨立 Portfolio，由合格人員負責個別決策。",
}
DOCUMENTS = {
    "business_plan_v25": (
        "營業計畫 v25",
        "原有三層服務、共用研究及 AI 不自動產生個別建議界線，需核對新增服務的營業範圍及責任。",
        "compliance_supervisor",
    ),
    "internal_control": (
        "內部管理制度 v3（01-01、01-02-02、01-02-04）",
        "補訂適用判定、分析師責任、交付覆核、留存、例外處理及訓練。",
        "compliance_reviewer",
    ),
    "contract": (
        "適用服務契約／約定服務版本",
        "以新版契約確認固定費、交付範圍、權限、服務開始／終止及風險。",
        "contract_supervisor",
    ),
    "disclosure": (
        "適用對客揭露／服務說明",
        "同步審核對客文案、限制、風險、適用對象及生效版次。",
        "compliance_supervisor",
    ),
}


def baseline() -> dict[str, Any]:
    return {
        "version": 1,
        "lines": [
            {
                "service_scope": service,
                "document": document,
                "baseline_source": source,
                "gap": f"{description}{gap}",
                "responsible_role": role,
                "company_status": "TBD",
                "versions": [],
            }
            for service, description in SERVICES.items()
            for document, (source, gap, role) in DOCUMENTS.items()
        ],
    }


def distinct_evidence(*items: Mapping[str, Any] | None) -> bool:
    present = [item for item in items if item is not None]
    if any(
        not isinstance(item, Mapping)
        or not isinstance(item.get("asset_id"), str) or not item["asset_id"]
        or not isinstance(item.get("sha256"), str) or not item["sha256"]
        for item in present
    ):
        return False
    return (
        len({item["asset_id"] for item in present}) == len(present)
        and len({item["sha256"] for item in present}) == len(present)
    )


def prerequisites_complete(row: dict[str, Any]) -> bool:
    document = row.get("document_evidence")
    training = row.get("training_evidence")
    filing = row.get("filing_receipt")
    return (
        document is not None
        and training is not None
        and filing is not None
        and distinct_evidence(document, training, filing)
    )


def is_effective(row: dict[str, Any]) -> bool:
    return (
        row.get("state") == "approved"
        and row.get("effective_at") is not None
        and prerequisites_complete(row)
    )


def effective_references(board: dict[str, Any], service: str) -> list[dict]:
    return [
        {"document": line["document"], "revision": row["revision"], "revision_sha256": row["revision_sha256"]}
        for line in board["lines"] if line["service_scope"] == service
        for row in line["versions"] if is_effective(row)
    ]


def simulated_ready(board: dict[str, Any], service: str) -> bool:
    return len(effective_references(board, service)) == len(DOCUMENTS)

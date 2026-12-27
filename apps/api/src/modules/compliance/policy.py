"""UC-18 governance sources and the production-safe gate for new services."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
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


AREAS = ("policy", "contract", "disclosure", "permission", "rule", "training")
PREREQUISITES = {"training_evidence": "compliance_reviewer", "filing_receipt": "compliance_reviewer"}


def prerequisite(row: Mapping[str, Any], name: str) -> Mapping[str, Any] | None:
    """The attachment sent with the revision, or the one supplied later. Neither is ever replaced."""
    if row.get(name) is not None:
        return row[name]
    return next((item[name] for item in row.get("supplements", ()) if item[name] is not None), None)


def missing_prerequisites(row: Mapping[str, Any]) -> list[str]:
    return [name for name in PREREQUISITES if prerequisite(row, name) is None]


def attachments(row: Mapping[str, Any]) -> tuple:
    return row.get("document_evidence"), *(prerequisite(row, name) for name in PREREQUISITES)


def prerequisites_complete(row: Mapping[str, Any]) -> bool:
    items = attachments(row)
    return all(item is not None for item in items) and distinct_evidence(*items)


def due(row: Mapping[str, Any], now: datetime) -> bool:
    return row.get("effective_from") is None or datetime.fromisoformat(row["effective_from"]) <= now


def missing_change_source(row: Mapping[str, Any]) -> bool:
    """A structured assessment cannot opt out of the impact checks by dropping its source."""
    return row.get("change_source") is None and any(name in row for name in ("applies", "impacts", "effective_from"))


def transition_required(versions: list[dict], row: Mapping[str, Any]) -> bool:
    """A document that was ever in force has contracts or cases that must keep a stated version."""
    return row.get("applies") is not False and any(
        item["revision"] < row["revision"] and item["effective_at"] is not None for item in versions)


def assessment_gaps(versions: list[dict], row: Mapping[str, Any]) -> list[str]:
    """What still prevents a decision on the assessment itself, as opposed to its later prerequisites."""
    if row.get("applies") is False:
        return []
    gaps = ["transition"] if transition_required(versions, row) and row.get("transition") is None else []
    if row.get("change_source") is not None:
        named = [item["area"] for item in row.get("impacts", ())]
        gaps += [f"impact:{area}" for area in AREAS if area not in named]
    return gaps


def open_items(board: Mapping[str, Any], now: datetime) -> list[dict]:
    """Who still owes what before the latest version of each document can be decided or take effect."""
    items = []
    for line in board["lines"]:
        row = line["versions"][-1] if line["versions"] else None
        if row is None or row["state"] not in ("submitted", "pending_effective"):
            continue
        owed = [(code, line["responsible_role"]) for code in assessment_gaps(line["versions"], row)]
        if row.get("applies") is not False:
            owed += [(name, PREREQUISITES[name]) for name in missing_prerequisites(row)]
            if not due(row, now):
                owed.append(("effective_from", "compliance_supervisor"))
        items += [{"service_scope": line["service_scope"], "document": line["document"], "revision": row["revision"],
                   "code": code, "responsible_role": role} for code, role in owed]
    return items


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

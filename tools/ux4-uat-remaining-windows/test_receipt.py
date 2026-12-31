"""Offline negative and strict 390-item reconciliation tests for tools/ux4-uat-remaining-windows/run_operations.py."""
from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
from copy import deepcopy
import hashlib
import os
from zipfile import ZipFile
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import run_operations as ro  # noqa: E402

DEV7 = ro._load_dev7_module()
RUNNER_SHA = "b" * 40
RUN_ID = "00000000-0000-4000-8000-000000000099"
FAKE_PNG = (
    b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\x05\xa0\0\0\x03\x84"
    + b"\x41" * 96
    + b"\0\0\0\0IEND\xaeB\x60\x82"
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _png_for(tag: str) -> bytes:
    payload = tag.encode("utf-8").ljust(96, b"\x42")[:96]
    return b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\x05\xa0\0\0\x03\x84" + payload + b"\0\0\0\0IEND\xaeB\x60\x82"


def _sample_path_for_regex(pattern: str) -> str:
    s = pattern.lstrip("^").rstrip("$")
    s = s.replace(r"(?:/.*)?", "")
    s = re.sub(r"\(\?:/[^)]*\)\?", "", s)
    s = re.sub(r"\(\?:([^|)]+)\|[^)]*\)", r"\1", s)
    s = s.replace(".*", "replay")
    s = s.replace(r"[^/]+", "00000000-0000-4000-8000-000000000001")
    s = s.replace(r".+", "sample")
    s = s.replace("(", "").replace(")", "")
    return s


TWO_MEMBERS = {"publication": "00000000-0000-4000-8000-0000000000a5", "decision": "00000000-0000-4000-8000-0000000000a6"}


def _recipient(n: int) -> dict[str, object]:
    """A recipient of the two-member publication X1 and X7 read. flow-model reads another one, see _make_item."""
    ids = [f"00000000-0000-4000-8000-0000000002{n}{k}" for k in range(4)]
    return {
        "delivery_id": ids[0], "customer_id": ids[1],
        "state": "delivered", "accepted_at": "2026-12-27T00:00:00Z", "receipt_id": ids[2], "event_id": ids[3],
        "content_sha256": "a" * 64,
    }


def _reversal(n: int, amount: str) -> dict[str, object]:
    entry, recipient, adjustment = (f"00000000-0000-4000-8000-0000000002{n}{k}" for k in range(3))
    return {"run_id": "00000000-0000-4000-8000-000000000200", "entry_id": entry, "recipient_id": recipient,
            "adjustment_id": adjustment, "amount": amount, "currency": "TWD"}


def _commission_rows(original_ids: dict[str, object]) -> str:
    return " ".join(
        f"{r['run_id']} {r['entry_id']} {r['recipient_id']} {r['amount']} TWD {r['adjustment_id']} · approved · {r['amount']} TWD"
        for r in original_ids.get("commission_reversals") or []
    )


def _callback_replay() -> dict[str, object]:
    refund, journal = "00000000-0000-4000-8000-0000000000d1", "00000000-0000-4000-8000-000000000001"
    return {
        "available": True, "refund_id": refund, "callback_refund_id": refund,
        "callback_event_id": "00000000-0000-4000-8000-0000000000d2",
        "quarantined_event_id": "00000000-0000-4000-8000-0000000000d3",
        "duplicate_status": "duplicate", "quarantined_status": "quarantined",
        "receipt_id": "00000000-0000-4000-8000-000000000009",
        "journal_ids_before": [journal], "journal_ids_after": [journal],
        "submit_count_before": 1, "submit_count_after": 1,
        "before_refund_version": 1, "after_refund_version": 1,
    }


def _refund_page(refund: object, state: str, extra: str = "") -> str:
    return f"UI-29・M14 退款核決 退款 {refund} 重查進度 目前進度 {state} 申請／核准金額 500 TWD{extra}"


M10_CLOCK = {"v1_batch": "2027-01-02T02:00:00.000000Z", "v2_batch": "2027-01-04T02:00:00.000000Z", "matured": "2027-01-21T02:00:00.000000Z"}
X10_EFFECTIVE = "2027-01-03T02:00:00.000000Z"


def _sample_value_for_id_key(key: str) -> object:
    sample_uuid = "00000000-0000-4000-8000-000000000001"
    if key.endswith("_sha256"):
        return "a" * 64
    if key == "evaluation_version":
        return "00000000-0000-4000-8000-0000000000e1"
    if key == "period":
        return {"start": "2026-12-25", "end": "2026-12-29", "timezone": "Asia/Taipei", "as_of": "2026-12-27T00:00:00Z"}
    if key == "metric":
        return "valid_delivery_rate"
    if key in ("version", "before_staff_revision", "before_change_revision", "recuse_revision", "revised_revision", "approved_revision") or key.endswith("_version") or key.endswith("_version_number"):
        return 1
    if key == "payment_ids":
        return [
            "00000000-0000-4000-8000-0000000000c1",
            "00000000-0000-4000-8000-0000000000c2",
            "00000000-0000-4000-8000-0000000000c3",
        ]
    if key == "models":
        return ["MODEL-SYN-01", "model-b"]
    if key in ("catalog_ids", "sales_s01", "history_opportunity_ids"):
        return [sample_uuid]
    if key == "m10_clock":
        return dict(M10_CLOCK)
    if key == "compared_cohort":
        return {"offer": "o"}
    if key == "qualification_effective_at":
        return "2026-12-27T00:00:00+00:00"
    if key == "qualification_valid_until":
        return "2027-12-27T00:00:00+00:00"
    if key == "review_due_at":
        return "2027-01-26T00:00:00+00:00"
    if key == "approval_at":
        return "2026-12-27T11:44:04Z"
    if key == "approval_note":
        return "合成範圍覆核"
    if key == "restricted_evidence_preview":
        return "AML 合成作業證據"
    if key == "recipient_count":
        return 2
    if key == "recipients":
        return [_recipient(1), _recipient(2)]
    if key == "commission_reversals":
        return [_reversal(1, "-15"), _reversal(2, "-35")]
    if key in ("commission_run_id", "commission_entry_id", "commission_recipient_id", "adjustment_id"):
        return _reversal(1, "-15")[{"commission_run_id": "run_id", "commission_entry_id": "entry_id",
                                    "commission_recipient_id": "recipient_id", "adjustment_id": "adjustment_id"}[key]]
    if key == "synthetic_webhook_replay":
        return _callback_replay()
    if key == "confirmed_refund_id":
        return "00000000-0000-4000-8000-0000000000d1"
    if key == "draft_state":
        return "ready_to_sign"
    if key == "publication_state":
        return "corrected"
    if key == "withdrawn_state":
        return "withdrawn"
    if key == "correction_publication_id":
        return "00000000-0000-4000-8000-0000000000e3"
    if key == "withdrawn_publication_id":
        return "00000000-0000-4000-8000-0000000000e4"
    if key in ("v1_mature_denominator", "v2_mature_denominator", "mature_cohort_denominator", "upgrade_denominator", "renewal_denominator"):
        return 10
    if key == "reversal_amount":
        return "-15"
    if key == "service_contribution":
        return 1000.0
    if key == "cross_tenant_identity":
        return ro.SECOND_TENANT_KEY
    if key == "assessment_state":
        return "not_suitable"
    if key == "matching_state":
        return "no_match"
    if key == "matching_reason":
        return "suitability_denied"
    if key == "reassigned_staff_id":
        return "00000000-0000-4000-8000-0000000000f1"
    if key == "cross_tenant_id":
        return ro.SECOND_TENANT_ID
    if key == "recuse_evidence_id":
        return "00000000-0000-4000-8000-0000000000e1"
    if key == "assign_evidence_id":
        return "00000000-0000-4000-8000-0000000000e2"
    if key == "export_balanced_totals":
        return "34285.71 TWD ／ 34285.71 TWD"
    if key == "export_id":
        return "00000000-0000-4000-8000-000000000005"
    if key == "revenue_run_id":
        return "00000000-0000-4000-8000-000000000004"
    if key == "settlement_import_id":
        return "00000000-0000-4000-8000-000000000006"
    if key == "eligible_model":
        return "低風險模型"
    if key == "excluded_model":
        return "跨境模型"
    if key == "needs_review_model":
        return "待確認模型"
    if key == "kpi_refund_source_id":
        return "00000000-0000-4000-8000-000000000007"
    if key == "decision_event_id":
        return "00000000-0000-4000-8000-000000000008"
    if key == "receipt_id":
        return "00000000-0000-4000-8000-000000000009"
    if key == "approved_run_id":
        return "00000000-0000-4000-8000-0000000000aa"
    if key == "rule_version":
        return "v1"
    if key in ("pending_prepared_by", "prepared_by", "remediation_actor_id"):
        return "00000000-0000-4000-8000-0000000000a1"
    if key in ("pending_approved_by", "approved_by", "close_reviewer_actor_id"):
        return "00000000-0000-4000-8000-0000000000a2"
    if key == "rejected_application_id":
        return "00000000-0000-4000-8000-0000000000b1"
    if key == "receipt_event_id":
        return "00000000-0000-4000-8000-0000000000d1"
    if key == "unavailable_metric":
        return "service_cost_per_customer"
    if key in ("dates", "midnight_dates"):
        return ["2026-12-26", "2026-12-27", "2026-12-28"]
    if key in ("pending_version", "rejected_application_version", "original_contract_version"):
        return 1
    return sample_uuid


def _set_nested(obj: dict[str, object], dotted_key: str, value: object) -> None:
    parts = dotted_key.split(".")
    cur: dict[str, object] = obj
    for part in parts[:-1]:
        nxt = cur.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[part] = nxt
        cur = nxt
    cur[parts[-1]] = value


def _sample_assertion(item_id: str, chk: str, original_ids: dict[str, object]) -> dict[str, object]:
    labels = {
        "F01_visible": "我的工作", "F01_assigned": str(original_ids.get("assignee_id")),
        "F04_visible": "異 hash 隔離中",
        "f05_signed_version": str(original_ids.get("report_version_id")),
        "f05_signed_bundle": str(original_ids.get("bundle_manifest_sha256")),
        "f05_signed_report": f"{original_ids.get('report_version_id')} {original_ids.get('bundle_manifest_sha256')} {original_ids.get('report_sha256')}",
        "receipts_outbox": str(original_ids.get("outbox_event_id")),
        "F11_delivered_id": f"{original_ids.get('publication_id')} 交付 {original_ids.get('model_delivery')}",
        "F11_accepted_id": str(original_ids.get("private_delivery")),
        "F11_unknown_id": str(original_ids.get("unknown_delivery")),
        "F11_replacement_id": f"{original_ids.get('correction_publication_id')} 交付 {original_ids.get('correction_id')}",
        "F11_correction": "更正原交付 " + str(original_ids.get("model_delivery")),
        **{"F11_" + k: "目前狀態：" + k for k in ("delivered", "accepted", "unknown")},
        "F12_contract_visible": str(original_ids.get("contract_id")),
        "F12_portfolio_visible": str(original_ids.get("portfolio_ref")),
        "F12_history": "版本 " + str(original_ids.get("authorization_version")),
        "F12_member_report_visible": "執行狀態未知",
        "F13_visible": str(original_ids.get("customer_id")),
        "F13_cross_customer_denied": "無權限",
        "uc21_kpi_unknown_resolution_receipt": "Unknown 未解時間來源紀錄",
        "uc21_unknown_todo_visible": "確認訊號交付結果",
        "uc21_selected_delivery": "交付 " + str(original_ids.get("unknown_delivery")),
        "uc21_selected_unknown": "目前狀態：unknown",
        "uc18_replay_denied": "已存在相同使用證據，請核對使用紀錄。",
        "uc18_recovered_history": "1 筆合成使用 · NT$ 10.00",
        "uc18_approved_saved": "已保存法遵決定。",
        "uc18_use_recorded": "uc18-placement-1",
        "uc19_self_pending": "個人交易申報・待覆核・",
        "uc19_reassigned_assignee_visible": str(original_ids.get("reassigned_staff_id")),
        "uc19_original_view_new_assignee": f"承辦 {original_ids.get('reassigned_staff_id')}",
        "F15_journal_visible": str(original_ids.get("journal_id")),
        "F16_payment": str(original_ids.get("referred_payment_id")),
        "F16_supervisor_case": str(original_ids.get("aml_case_id")),
        "F18_event": str(original_ids.get("event_id")),
        "F18_evidence_pack": str(original_ids.get("evidence_pack_sha256")),
        "F18_report": str(original_ids.get("report_sha256")),
        "F18_reviewed_report": str(original_ids.get("report_sha256")),
        "F18_owner_sees_closed_finding": "已結案",
        "F12_member_a_isolated": "目前沒有可檢視的親帶契約",
        "model_delivery_state": "目前狀態：delivered",
        "F21_midnight_before_snapshot": f"{(original_ids.get('midnight_dates') or ['2026-12-26', '2026-12-27', '2026-12-28'])[0]} 至 {(original_ids.get('midnight_dates') or ['2026-12-26', '2026-12-27', '2026-12-28'])[1]}（不含） · Asia/Taipei",
        "F21_midnight_after_snapshot": f"{(original_ids.get('midnight_dates') or ['2026-12-26', '2026-12-27', '2026-12-28'])[1]} 至 {(original_ids.get('midnight_dates') or ['2026-12-26', '2026-12-27', '2026-12-28'])[2]}（不含） · Asia/Taipei",
        "F19_approved": "個人交易申報・已核准・",
        "F19_change": str(original_ids.get("change_id")),
        "receipts_publication_visible": str(original_ids.get("publication_id")),
        "F06_visible": "新客有效留資／行銷聯絡 3c4e11d4 ・共 2 筆 按優先序列 未指派 認領",
        "F10_visible": str(original_ids.get("application_id")),
        "uc19_trade_submitted": "個人交易申報・待覆核・",
        "x10_funnel_v1": "o・v1・m o・v2・m",
        "x5_control_publication": str(original_ids.get("publication_id")),
        "x5_control_delivery": str(original_ids.get("delivery_id")),
        "x5_draft_visible": str(original_ids.get("review_case_id")),
        "x5_v1_returned_visible": "退回",
        "x5_scope_pending_visible": "發布範圍待整合驗證",
        "forms_blank_error": "請輸入訂閱申辦 ID",
        "forms_format_error_preserved": "原契約 ID 請填寫有效的 UUID",
        "forms_missing_recognition": "earned_reversal_amount requires recognition_id",
        "forms_corrected_preview_receipt": "退款 100 TWD",
        "forms_f15_visible": "依原發票試算退款",
    }
    exact = {
        **ro.EXACT_DOM_FIELDS,
        "F01_draft": "草稿 " + str(original_ids.get("draft_id")),
        "F15_pending_actors": f"{original_ids.get('pending_prepared_by')} ／ {original_ids.get('pending_approved_by')}",
        "F18_remediation_actor": f"補正 2026-12-27T00:00:00Z · {original_ids.get('remediation_actor_id')} · 補正說明",
        "F18_close_review_actor": f"複查結案 · 2026-12-27T00:01:00Z · {original_ids.get('close_reviewer_actor_id')} · 獨立結案",
        "F10_rejected_preceding_contract": str(original_ids.get("contract_id")),
        "uc16_pending_amount": "500 TWD ／ —",
        "uc16_pending_maker": f"{original_ids.get('prepared_by')} ／ 待核准",
        "uc16_pending_payment": str(original_ids.get("payment_id")),
        "uc16_pending_allocation_row": f"{original_ids.get('invoice_line_id')} {original_ids.get('recognition_id')} 0 TWD 500 TWD 0 TWD",
        "uc16_approved_actors": f"{original_ids.get('prepared_by')} ／ {original_ids.get('approved_by')}",
        "model_preceding_contract": str(original_ids.get("preceding_contract_id")),
        "model_delivery_receipt": f"回執 {original_ids.get('receipt_id')} · 事件 {original_ids.get('receipt_event_id')}",
        **{"F02_v" + n + "_digest": original_ids.get("F02_v" + n + "_sha256") for n in "12"},
        **{"F02_v" + n + "_disclosure": original_ids.get("F02_v" + n + "_disclosure") for n in "12"},
        "F04_source": original_ids.get("conflict_sha256"),
        "F04_before": original_ids.get("before_pct"), "F04_after": original_ids.get("after_pct"),
        "F04_assigned": "已指派分析師 " + str(original_ids.get("analyst_id")),
        "F11_publication": "原發布 " + str(original_ids.get("publication_id")),
        "F11_withdrawn_publication": "原發布 " + str(original_ids.get("withdrawn_publication_id")),
        "uc19_signing_block": f"承辦 {original_ids.get('staff_id')}・本人簽署狀態：有未解除的標的利益衝突",
        "x1_publication_row_count": len(original_ids.get("recipients") or []),
        "flow_control_commission_row_count": len(original_ids.get("commission_reversals") or []),
        "F11_receipt": f"回執 {original_ids.get('receipt_id')} · 事件 {original_ids.get('event_id')}",
        "F11_entitlement": f"權益 {original_ids.get('entitlement_id')} · 快照版本 {original_ids.get('entitlement_version')}",
        "uc19_blocked_title": str(original_ids.get("work_title")),
        "x4_decision": str(original_ids.get("decision_id")),
        "F13_contract": str(original_ids.get("contract_id")),
        "F13_sources": 6,
        **{"F13_summary_" + key: "查看實際摘要（1）" for key in ro.CUSTOMER_TABS},
        **{"F13_rows_" + key: 1 for key in ro.CUSTOMER_TABS},
        "F17_reviewed_policy": str(original_ids.get("policy_revision_sha256")),
        "F17_maker": f"v{original_ids.get('policy_revision')} · 退回補正 · 提案人 {original_ids.get('policy_maker')}",
        "F17_checker": f"退修 · {original_ids.get('policy_returned_at')} · {original_ids.get('policy_checker')}",
        "F19_person": f"人員 ID {original_ids.get('staff_id')}・版本 {original_ids.get('people_version')}",
        "F19_qual_valid_until_visible": str(original_ids.get("qualification_valid_until")),
        "F06_before": "未指派",
        "F06_consent": str(original_ids.get("consent_evidence_id"))[:8],
        "F06_claimed": str(original_ids.get("owner_id"))[:8] + "…",
        "F07_cohort": "方案・v1・2026-12",
        "F07_window": "初次接觸／合成來源批次・7 天觀察期",
        "F07_sample": "4／4",
        "uc15_original_source": "差異 " + str(original_ids.get("reconciliation_id")),
        "uc15_returned_evidence": "覆核證據 " + str(original_ids.get("review_evidence_id")),
        "uc15_returned_recorded": "狀態 resolved · 覆核人 " + str(original_ids.get("checker_id")) if item_id == "F08" else "狀態 investigating · 覆核人 尚未覆核",
        "F08_trace_recognition_run": str(original_ids.get("revenue_run_id")),
        "uc15_trace_recognition_run": str(original_ids.get("revenue_run_id")),
        "F14_response_draft": "草稿 " + str(original_ids.get("response_draft_id")),
        "F08_revenue_visible": "批次 " + str(original_ids.get("revenue_run_id")),
        "uc15_revenue_run_posted": "批次 " + str(original_ids.get("revenue_run_id")),
        "uc15_revenue_run_manifest_sha": str(original_ids.get("revenue_manifest_sha256")),
        "uc15_accounting_export_id": f"{original_ids.get('export_id')} · prepared · 2 筆",
        "uc15_accounting_export_balanced": str(original_ids.get("export_balanced_totals")),
        "uc15_accounting_export_sha": str(original_ids.get("export_sha256")),
        "uc15_unmatched_source_id": "差異 " + str(original_ids.get("reconciliation_id")),
        "uc16_payment_visible": f"{original_ids.get('payment_id')} · paid · 36000 TWD",
        "uc16_contract_visible": str(original_ids.get("contract_id")),
        "upgrade_contract_href": f"#/contracts/{original_ids.get('contract_id')}",
        "F03_eligible_visible": f"{original_ids.get('eligible_model')} · 符合資格 · 符合目前規則",
        "F03_exclusion_visible": f"{original_ids.get('excluded_model')} · 已排除 · 市場受限制",
        "F03_needs_review_visible": f"{original_ids.get('needs_review_model')} · 需釐清 · 固定方案或上架版本待確認",
        "x8_same_lookup_key": str(original_ids.get("lookup_key_sha256")),
        "F20_original": str(original_ids.get("unknown_delivery")),
        "x6_original_id": str(original_ids.get("signature_id")),
        "x6_reviewer_original_id": str(original_ids.get("signature_id")),
        "uc18_sha_visible": str(original_ids.get("revision_sha256")),
        "uc18_pending_sha": str(original_ids.get("revision_sha256")),
        "uc18_use_id": str(original_ids.get("use_id")),
        "uc18_use_sha": str(original_ids.get("approved_revision_sha256")),
        "x5_stale_review_412_visible": "版次已更新，請重新核對後送出。",
        "forms_format_input_kept": "bad-contract",
        "forms_cross_field_input_kept": "100",
    }
    labels.update({
        "uc15_f21_reconciliation_detail_visible": "對帳自動匹配率來源紀錄",
        "F03_visible": "適合度詳情",
        "f03_suitability_detail": "適合度詳情",
        "legendflow_sync": f"synthetic-legendflow:{original_ids.get('application_id')}",
        "model_decision_inbox_visible": str(original_ids.get("decision_event_id")),
        "model_version_visible": str(original_ids.get("report_version_id")),
        "model_bundle_visible": str(original_ids.get("bundle_manifest_sha256")),
        "model_publication_visible": str(original_ids.get("publication_id")),
        "model_delivery_visible": str(original_ids.get("delivery_id")),
        "customer_360_visible": str(original_ids.get("customer_id")),
        "standard_customer": str(original_ids.get("customer_id")),
        "fulfillment_35_min": "35 分鐘",
        "fulfillment_contract_service": str(original_ids.get("contract_service_id")),
        "cost_unavailable_no_invented_rate": "不可計算",
        "standard_cost_drill_visible": "每戶服務成本來源紀錄",
        "advisor_sees_portfolio": str(original_ids.get("portfolio_ref")),
        "supervisor_sees_portfolio": str(original_ids.get("portfolio_ref")),
        "private_auth_history_visible": f"版本 {original_ids.get('authorization_version')}",
        "private_adoption_not_execution": "執行狀態未知",
        "member_a_isolated": "目前沒有可檢視的親帶契約",
        "private_version_visible": str(original_ids.get("report_version_id")),
        "private_bundle_visible": str(original_ids.get("bundle_manifest_sha256")),
        "private_delivery_visible": f"發布 {original_ids.get('publication_id')} 交付 {original_ids.get('delivery_id')}",
        "worklist_s01_visible": "S01",
        "sales_opportunity_visible": "業務機會",
        "sales_opportunity_converted": "已轉換",
        "funnel_screening_visible": "篩選品質 升級 10 續約 10",
        "sales_economics_visible": "三條服務鏈的收入與成本 服務貢獻 800",
        "flow_control_payment": str(original_ids.get("payment_id")),
        "flow_control_economics": "三條服務鏈的收入與成本",
        "flow_control_aml_case": f"案件 {original_ids.get('aml_case_id')}",
        "flow_control_audit_independent_review": f"獨立複核 {original_ids.get('evidence_pack_sha256')}",
        "x3_no_match_reason_visible": "適合度未通過，停止推薦",
        "x3_matching_assessment_visible": str(original_ids.get("assessment_id")),
        "F19_review_due_visible": "複核期限 2027/1/26 上午8:00:00",
        "F19_reassignment_effect_visible": f"承辦 {original_ids.get('reassigned_staff_id')}",
        "flow_control_sales_neutral_aml": "申請檢核狀態",
        "flow_control_material_visible": "v2",
        "flow_control_people_visible": "人員資格與權限",
        "flow_control_recovery_visible": "結果",
        "F05_visible": str(original_ids.get("review_case_id")),
        "f05_diff_visible": "版本比較",
        "F07_visible": "績效 方案・v1・2026-12 初次接觸／合成來源批次・7 天觀察期 來源整體 4／4",
        "F08_visible": "PSP 與銀行差異",
        "F09_sales_queue_denied": "無權限",
        "F10_new_app_progress_visible": "訂閱進度",
        "F10_legendflow_sync": f"已收到合成回執 synthetic-legendflow:{original_ids.get('application_id')}",
        "F11_visible": str(original_ids.get("model_delivery")),
        "F11_unknown_notice": "結果未明，僅查詢原交付，不重送。",
        "F14_visible": "客服",
        "F14_handoff_visible": "獨立法遵／申訴",
        "F15_visible": "退款工作佇列",
        "F17_policy_heading": "制度版本與公司核定",
        "F19_visible": "人員資格與權限",
        "handoff_unauthorized_denied": "forbidden",
        "handoff_complaint_section": "原案件交接",
        "handoff_complaint_queue": "獨立法遵／申訴",
        "audit_plans_heading": "年度／專案稽核",
        "receipts_audit_events_visible": "稽核事件",
        "uc20_scope_target": str(original_ids.get("scope_aggregate_id")),
        "uc20_sample_in_scope": f"內控例外 · {original_ids.get('scope_aggregate_id')} · m14.record_control_exception · recorded",
        "uc20_remediation_submitted": "已提交改善證據",
        "uc20_plan_report_issued": "專案 · 報告已留存 · 制度狀態 TBD",
        "uc21_lookup_timeline_entry": "2026/12/27 · 財務作業員 · 查原筆：結果未知",
        "uc21_handoff_timeline_entry": "2026/12/27 · 財務作業員 · 交接 財務覆核員",
        "uc17_referral_received": "已收件。",
        "uc17_edd_recorded": "uc17_edd_review",
        "uc17_restricted_evidence_id": str(original_ids.get("restricted_evidence_id")),
        "uc17_sales_denied_case": "無權限檢視此資料",
        "uc17_escalate_recorded": "uc17_escalate_for_return",
        "uc17_return_reason_visible": "uc17_supervisor_return_info",
        "uc17_re_escalate_recorded": "uc17_re_escalate",
        "uc17_neutral_status_only": "申請檢核狀態",
        "uc19_people_visible": "人員資格與權限",
        "uc19_hr_people_visible": "人員資格與權限",
        "uc19_recuse_recorded": "迴避已記錄。",
        "uc19_reassign_recorded": "改派已記錄。",
        "uc19_compliance_supervisor_view": "人員資格與權限",
        "uc19_hr_supervisor_view": "人員資格與權限",
        "aml_restricted_heading": "AML/CFT 受限工作區",
        "sales_neutral_panel": "申請檢核狀態",
        "x2_member_a_empty": "目前沒有可檢視的親帶契約",
        "x2_member_b_has_contract": str(original_ids.get("contract_id")),
        "x2_withdrawal_confirmed": "已撤回資料授權。",
        "x2_advisor_revoked": "目前沒有可檢視的親帶契約",
        "x2_supervisor_revoked": "待會員確認資料用途",
        "x6_revoked_alert": "找不到原業務物件",
        "x6_kpi_denied": "目前身分無權查看此資料。",
        "x6_reviewer_sees_pending": str(original_ids.get("signature_id")),
        "x7_delivery_visible": f"{original_ids.get('model_publication')} 交付 {original_ids.get('model_delivery')}",
        "x9_officer_sees_case": f"案件 {original_ids.get('aml_case_id')} 目前階段：已解除（版本 {original_ids.get('case_version')}）",
        "x9_supervisor_sees_case": f"案件 {original_ids.get('aml_case_id')} 目前階段：已解除（版本 {original_ids.get('case_version')}）",
        "x9_sales_denied_aml_case": "無權限檢視此資料",
        "x9_sales_neutral_panel": "申請檢核狀態",
        "uc16_service_line_visible": f"{original_ids.get('invoice_line_id')} 34285.71 TWD",
        "uc21_still_unknown_not_failed": f"結果未知 {original_ids.get('unknown_delivery')}",
        "uc21_kpi_refund_source_visible": f"M14 refund_unknown {original_ids.get('kpi_refund_source_id')}",
    })
    if item_id == "UC-21.normal":
        exact["snapshot"] = "指標口徑 " + str(original_ids["metric_version"])
    if item_id == "F21":
        spec = ro.KPI_SPECS["automatic_reconciliation_rate"]
        exact.update({
            "source route": "#/finance/reconciliation",
            "destination heading": "財務對帳",
            "snapshot": f"Asia/Taipei · 指標口徑 {original_ids['metric_version']}",
            "source version": f"{spec['source']} · {original_ids['source_version']}",
            "metric": "50%",
            "denominator": f"分母：{spec['denominator_label']} 2 · 觀測 1 · 待結果 0",
            "drill heading": f"{spec['title']}來源紀錄",
        })
    if item_id.startswith("KPI-"):
        metric_id = item_id[4:]
        spec = ro.KPI_SPECS[metric_id]
        unit = spec["unit"]
        is_unavail = metric_id == "service_cost_per_customer"
        metric_val = "不可計算" if is_unavail else ("50%" if unit == "ratio" else ("1.25 分鐘" if unit == "minutes" else "100 元"))
        comp_val = "不可計算" if is_unavail else "完整"
        denom_val = f"分母：{spec['denominator_label']} {'—' if is_unavail else '2'} · 觀測 1 · 待結果 0"
        exact.update({
            "metric": metric_val,
            "completeness": comp_val,
            "denominator": denom_val,
            "source version": f"{spec['source']} · {original_ids['source_version']}",
            "drill heading": f"{spec['title']}來源紀錄",
            "destination heading": str(spec["destination"] or "財務對帳"),
            "return to F21": "#/crm/funnel",
        })
    if item_id == "flow-sales" and chk == "sales_cohort_version":
        val = f"方案・{original_ids['rule_version']}・2026-12"
        return {"check": chk, "kind": "dom", "passed": True, "expected": val, "actual": val}
    def dom(expected: object, actual: object) -> dict[str, object]:
        return {"check": chk, "kind": "dom", "passed": True, "expected": expected, "actual": actual}

    if chk in ("x1_signed_version_visible", "x1_decision_event_visible"):
        value = original_ids["report_version_id" if chk == "x1_signed_version_visible" else "decision_event_id"]
        return dom(f"includes {value}", f"簽署確認 {value} 已簽署")
    if chk in ("x7_first_delivery_visible", "x7_second_delivery_visible"):
        line = f"{original_ids['model_publication']} 交付 {original_ids['model_delivery' if chk.startswith('x7_first') else 'member_b_delivery']}"
        return dom(f"includes {line}", f"通路交付 {line} legendflow 已送達")
    if chk == "x7_operator_cannot_suspend":
        note = "不具暫停權限的原因由伺服器決定，按鈕不可操作。"
        return dom(f"includes {note}", f"契約與權限明細 契約編號 {original_ids['contract_id']} 狀態 effective 服務權限明細 "
                   f"model_signal_subscription active 2026-12-31 ～ 2027-01-31 decision-1 暫停{note}")
    if chk == "x7_supervisor_contract_denied":
        return dom("includes 無權限查看此契約。", "契約明細 無權限查看此契約。")
    if chk == "x1_model_delivery_visible":
        recips = original_ids["recipients"]
        listed = f"發布 {original_ids['publication_id']} 共 {len(recips)} 筆 " + " ".join(
            f"{original_ids['publication_id']} 交付 {r['delivery_id']} {r['customer_id'][:8]}… delivered" for r in recips
        )
        return dom(f"includes {original_ids['delivery_id']}", listed)
    if chk.startswith("x1_recipient_"):
        _, _, n, part = chk.split("_")
        r = original_ids["recipients"][int(n) - 1]
        line = f"會員 {r['customer_id']} · 交付 {r['delivery_id']}"
        if part == "state":
            return dom(f"includes 目前狀態：{r['state']}", f"重驅與收件對帳 {original_ids['publication_id']} 交付 {r['delivery_id']} 目前狀態：{r['state']}・已嘗試 1 次 {line}")
        value = line if part == "delivery" else f"回執 {r['receipt_id']} · 事件 {r['event_id']}"
        return dom(value, value)
    if chk == "x8_pending_unknown":
        return dom("includes 外部結果未知，待查原單", _refund_page(original_ids["pending_refund_id"], "外部結果未知，待查原單"))
    if chk == "x8_confirmed_single_journal":
        return dom(f"includes {original_ids['journal_id']}", _refund_page(
            original_ids["confirmed_refund_id"], "外部成功，已調帳",
            f" 外退回執 {original_ids['receipt_id']} 退款分配快照 退款調帳 2026-12-30 · {original_ids['journal_id']} 科目 借方 貸方"))
    if chk == "flow_control_refund":
        payment = original_ids["payment_id"]
        return dom(f"includes {original_ids['journal_id']}", _refund_page(
            original_ids["refund_id"], "外部成功，已調帳",
            f" 原付款 {payment} 外部退款編號 原認列 {original_ids['recognition_id']} 原付款／狀態 {payment} · paid · 36000 TWD"
            f" 退款調帳 2026-12-30 · {original_ids['journal_id']} 科目 借方 貸方 {_commission_rows(original_ids)}"))
    if chk == "flow_control_commission_trace":
        return dom("includes 原獎金批次與退款調整", f"原獎金批次與退款調整 {_commission_rows(original_ids)}")
    if chk == "f05_signer_preview_visible":
        version = original_ids["uploaded_version_id"]
        return dom(f"includes {version}", f"簽署確認 將簽的精確版本 {version}（v{original_ids['report_version_number']}） 內容雜湊")
    if chk == "F19_qual_effective_visible":
        qid = original_ids["qualification_change_id"]
        return dom(f"includes 異動編號 {qid}・預定生效", f"異動編號 {qid}・預定生效 2026/12/27 上午8:00:00")
    if item_id == "UC-21.recovered" and chk == "uc21_recoverable_succeeded_state":
        rid = str(original_ids["recoverable_delivery"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": "已成功 or 供應商已回報成功", "actual": f"訊號投遞 · 已成功 · 原物件 ID {rid}"}
    if item_id == "midnight" and chk == "cost:sum":
        return {"check": chk, "kind": "dom", "passed": True, "expected": 900.01, "actual": 900.01}
    if item_id == "F21" and chk == "F21_midnight_before_total":
        return {"check": chk, "kind": "dom", "passed": True, "expected": 1200, "actual": 1200}
    if item_id == "F21" and chk == "F21_midnight_after_total":
        return {"check": chk, "kind": "dom", "passed": True, "expected": 108000, "actual": 108000}
    if item_id == "KPI-refund_completion_time" and chk == "kpi_bound_source_visible":
        rid = str(original_ids["refund_id"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes M14 refund_request {rid}", "actual": f"M14 refund_request {rid} · 2026/12/27 · 1"}
    if item_id in ("KPI-automatic_reconciliation_rate", "F21") and chk == "kpi_bound_source_visible":
        sid = str(original_ids["settlement_import_id"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes M14 settlement_import {sid}", "actual": f"M14 settlement_import {sid} · 2026/12/27 · 1"}
    if item_id == "KPI-valid_delivery_rate" and chk == "kpi_bound_source_visible":
        rcpt = str(original_ids["receipt_id"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes M09 delivery_receipt {rcpt}", "actual": f"M09 delivery_receipt {rcpt} · 2026/12/27 · 1"}
    if item_id == "KPI-service_cost_per_customer" and chk == "kpi_bound_source_visible":
        return {"check": chk, "kind": "dom", "passed": True, "expected": "includes M13 ", "actual": "M13 fulfilment 00000000-0000-4000-8000-000000000001"}
    if item_id == "midnight" and chk == "revenue:posted:3:total":
        return {"check": chk, "kind": "dom", "passed": True, "expected": "104000", "actual": "104000"}
    if item_id == "F10" and chk == "F10_legendflow_sync":
        ref = f"synthetic-legendflow:{original_ids['application_id']}"
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes {ref}", "actual": f"已收到合成回執 {ref}"}
    if item_id == "UC-20.recovered" and chk == "uc20_plan_report_issued":
        return {"check": chk, "kind": "dom", "passed": True, "expected": "includes 報告已留存", "actual": "專案 · 報告已留存 · 制度狀態 TBD"}
    if chk in labels and chk not in exact:
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes {labels[chk]}", "actual": labels[chk]}
    if chk in exact:
        return {"check": chk, "kind": "dom", "passed": True, "expected": exact[chk], "actual": exact[chk]}
    if chk in ro.COUNT_ZERO_CHECKS:
        return {"check": chk, "kind": "dom", "passed": True, "expected": 0, "actual": 0}
    if chk in ro.COUNT_ONE_CHECKS:
        return {"check": chk, "kind": "dom", "passed": True, "expected": 1, "actual": 1}
    if chk in ro.BOOL_TRUE_CHECKS:
        return {"check": chk, "kind": "dom", "passed": True, "expected": True, "actual": True}
    if chk in ro.BOOL_FALSE_CHECKS:
        return {"check": chk, "kind": "dom", "passed": True, "expected": False, "actual": False}
    if item_id == "midnight" and chk in ("midnight:before:total", "midnight:after:total", "midnight:midnight:total"):
        val = {"midnight:before:total": 1200, "midnight:after:total": 108000, "midnight:midnight:total": 109200}[chk]
        return {"check": chk, "kind": "dom", "passed": True, "expected": val, "actual": val}
    if ro.POSITIVE_NUMERIC_RE.fullmatch(chk):
        return {"check": chk, "kind": "dom", "passed": True, "expected": 1200, "actual": 1200}
    if ro.MIDNIGHT_COUNT_RE.fullmatch(chk) or ro.REVENUE_JOURNALS_RE.fullmatch(chk):
        return {"check": chk, "kind": "dom", "passed": True, "expected": 1, "actual": 1}
    if chk == "f05_source_download_sha256":
        dl_sha = str(original_ids["source_download_sha256"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": "64-hex sha256 and bytes > 0", "actual": {"sha256": dl_sha, "bytes": 64}}
    if item_id == "F04" and chk == "F04_review_href":
        val = f"#/reviews/{original_ids['review_case_id']}"
        return {"check": chk, "kind": "dom", "passed": True, "expected": val, "actual": val}
    if item_id == "F10" and chk == "F10_contract_href":
        val = f"#/contracts/{original_ids['upgrade_contract_id']}"
        return {"check": chk, "kind": "dom", "passed": True, "expected": val, "actual": val}
    if chk in ro.HASH_ROUTE_CHECKS:
        return {"check": chk, "kind": "dom", "passed": True, "expected": "#/crm/funnel", "actual": "#/crm/funnel"}
    if item_id == "UC-15.normal":
        value = chk.rsplit("_", 1)[1] + " TWD"
        return {"check": chk, "kind": "dom", "passed": True, "expected": value, "actual": value}
    if item_id == "UC-15.entry":
        needle = str(original_ids["contract_id"]) if chk == "uc15_contract_link_visible" else "effective"
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes {needle}", "actual": f"ok {needle}"}
    if item_id == "UC-16.normal" and chk == "uc16_approved_state":
        return {"check": chk, "kind": "dom", "passed": True, "expected": "includes 已核准，待送出", "actual": "目前進度 已核准，待送出"}
    if item_id == "UC-16.exception" and chk == "uc16_timeout_unknown":
        return {"check": chk, "kind": "dom", "passed": True, "expected": "includes 外部結果未知，待查原單", "actual": "目前進度 外部結果未知，待查原單"}
    if item_id == "UC-16.return" and chk == "uc16_same_lookup_key_after_handoff":
        lk = str(original_ids["lookup_key_sha256"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": lk, "actual": lk}
    if item_id == "UC-16.recovered" and chk in ("uc16_journal_visible", "uc16_receipt_visible"):
        needle = str(original_ids["journal_id"] if chk == "uc16_journal_visible" else (original_ids.get("receipt_id") or original_ids["journal_id"]))
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes {needle}", "actual": f"ok {needle}"}
    if item_id == "UC-17.entry" and chk == "uc17_case_links_payment":
        pid = str(original_ids["payment_id"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes {pid}", "actual": pid}
    if item_id == "UC-18.return" and chk in ("uc18_returned_state", "uc18_v2_visible", "uc18_v2_submitted"):
        if chk == "uc18_v2_visible":
            return {"check": chk, "kind": "dom", "passed": True, "expected": "token v2", "actual": "v2"}
        needle = {"uc18_returned_state": "退回補正", "uc18_v2_submitted": "待法遵覆核"}[chk]
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes {needle}", "actual": needle}
    if item_id == "UC-19.recovered" and chk in ("uc19_independent_approved", "uc19_hr_sees_approved"):
        return {"check": chk, "kind": "dom", "passed": True, "expected": "includes 個人交易申報・已核准・", "actual": "個人交易申報・已核准・2026"}
    if item_id == "UC-20.normal" and chk == "uc20_evidence_pack_sha":
        pack_sha = str(original_ids["evidence_pack_sha256"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes {pack_sha}", "actual": f"證據包 {pack_sha}"}
    if item_id == "UC-17.normal" and chk == "uc17_restricted_evidence_preview":
        val = str(original_ids["restricted_evidence_preview"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": val, "actual": val}
    if item_id == "UC-19.entry":
        if chk == "uc19_signer_id_visible":
            val = f"人員 ID {original_ids['staff_id']}・版本 {original_ids['people_version']}"
            return {"check": chk, "kind": "dom", "passed": True, "expected": val, "actual": val}
        if chk == "uc19_signer_roles_visible":
            return {"check": chk, "kind": "dom", "passed": True, "expected": "analyst、analyst_signer", "actual": "analyst、analyst_signer"}
        if chk == "uc19_review_due_visible":
            return {"check": chk, "kind": "dom", "passed": True, "expected": "includes 複核期限", "actual": "複核期限 2027/1/26 上午8:00:00"}
        if chk == "uc19_qual_effective_visible":
            qid = str(original_ids["qualification_change_id"])
            return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes 異動編號 {qid}・預定生效", "actual": f"異動編號 {qid}・預定生效 2026/12/27 上午8:00:00"}
        if chk == "uc19_qual_valid_until":
            val = str(original_ids["qualification_valid_until"])
            return {"check": chk, "kind": "dom", "passed": True, "expected": val, "actual": val}
    if item_id == "UC-20.entry":
        if chk == "uc20_scope_sha256":
            val = str(original_ids["scope_sha256"])
            return {"check": chk, "kind": "dom", "passed": True, "expected": val, "actual": val}
        if chk == "uc20_scope_approved":
            val = f"核定 {original_ids['approval_at']} · {original_ids['approval_actor_id']} · {original_ids['approval_note']}"
            return {"check": chk, "kind": "dom", "passed": True, "expected": val, "actual": val}
    if item_id == "UC-20.recovered" and chk == "uc20_board_report_sha":
        report_sha = str(original_ids["report_sha256"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": report_sha, "actual": report_sha}
    if item_id == "F04":
        if chk == "F04_event_visible":
            val = str(original_ids["event_id"])
            return {"check": chk, "kind": "dom", "passed": True, "expected": val, "actual": val}
        if chk == "F04_review_href":
            val = f"#/reviews/{original_ids['review_case_id']}"
            return {"check": chk, "kind": "dom", "passed": True, "expected": val, "actual": val}
    if item_id == "F10":
        if chk == "F10_models_count":
            return {"check": chk, "kind": "dom", "passed": True, "expected": 2, "actual": 2}
        if chk == "F10_models_visible":
            val = "、".join(str(m) for m in original_ids["models"])
            return {"check": chk, "kind": "dom", "passed": True, "expected": val, "actual": val}
        if chk == "F10_contract_href":
            val = f"#/contracts/{original_ids['upgrade_contract_id']}"
            return {"check": chk, "kind": "dom", "passed": True, "expected": val, "actual": val}
        if chk == "F10_preceding_contract":
            val = str(original_ids["contract_id"])
            return {"check": chk, "kind": "dom", "passed": True, "expected": val, "actual": val}
    if item_id == "midnight" and chk == "midnight:midnight:payment_ids":
        val = ",".join(str(p) for p in original_ids["payment_ids"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": val, "actual": val}
    if item_id == "UC-20.return" and chk == "uc20_finding_returned":
        return {"check": chk, "kind": "dom", "passed": True, "expected": "includes 退回補正", "actual": "退回補正"}
    if item_id == "UC-21.normal" and chk == "uc21_original_delivery_matches":
        did = str(original_ids["unknown_delivery"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": did, "actual": did}
    if item_id == "UC-21.return" and chk == "uc21_refund_id_preserved":
        rid = str(original_ids["refund_id"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": rid, "actual": rid}
    if item_id == "UC-21.recovered" and chk in ("uc21_recoverable_original_id", "uc21_recoverable_original_id_after"):
        rid = str(original_ids["recoverable_delivery"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": rid, "actual": rid}
    if item_id == "receipts" and chk in ("receipts_model_version", "receipts_bundle_sha", "receipts_model_delivery", "receipts_audit_pack_sha"):
        key_map = {
            "receipts_model_version": "report_version_id",
            "receipts_bundle_sha": "bundle_manifest_sha256",
            "receipts_model_delivery": "delivery_id",
            "receipts_audit_pack_sha": "audit_pack_sha256",
        }
        needle = str(original_ids[key_map[chk]])
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes {needle}", "actual": f"ok {needle}"}
    if item_id == "UC-19.return" and chk == "uc19_original_assignee_cannot_process":
        value = f"origRowPresent=true; assignee_id={original_ids['reassigned_staff_id']}; allowed_actions=none; origDomBlocked=true"
        return dom(value, value)
    if item_id == "flow-control" and chk == "flow_control_audit_pack_sha":
        pack_sha = str(original_ids["evidence_pack_sha256"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes {pack_sha}", "actual": f"pack {pack_sha}"}
    if item_id == "flow-control" and chk in ("flow_control_commission_reversal_visible", "flow_control_commission_run_visible"):
        run, entry = original_ids["commission_run_id"], original_ids["commission_entry_id"]
        key = run if "run_visible" in chk else entry
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes {key}", "actual": f"{run} {entry}"}
    if item_id == "flow-control" and chk == "flow_control_commission_recipient_visible":
        recipient = original_ids["commission_recipient_id"]
        return {"check": chk, "kind": "dom", "passed": True, "expected": recipient, "actual": recipient}
    if item_id == "flow-control" and chk == "flow_control_commission_reversal_amount_visible":
        value = f"{original_ids['adjustment_id']} · approved · -15 TWD"
        return {"check": chk, "kind": "dom", "passed": True, "expected": value, "actual": value}
    if item_id == "X10" and chk == "x10_v2_approved_visible":
        rv = str(original_ids["rule_version"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"{rv} · 已核准", "actual": f"{rv} · 已核准"}
    if item_id == "X10" and chk in ("x10_v1_mature_denominator_visible", "x10_v2_mature_denominator_visible"):
        version = "v1" if "v1" in chk else "v2"
        value = f"o・{version}・m · 100／10"
        return {"check": chk, "kind": "dom", "passed": True, "expected": value, "actual": value}
    sales = {
        "sales_mature_cohort_visible": "4／4",
        "sales_upgrade_denominator_visible": "分母：升級 10 · 觀測 11 · 待結果 2",
        "sales_renewal_denominator_visible": "分母：續約 10 · 觀測 11 · 待結果 2",
        "sales_contribution_visible": "800",
    }
    if item_id == "flow-sales" and chk in sales:
        return {"check": chk, "kind": "dom", "passed": True, "expected": sales[chk], "actual": sales[chk]}
    if item_id == "X9" and chk == "x9_cross_tenant_not_found":
        return {"check": chk, "kind": "dom", "passed": True, "expected": "找不到 or 不存在 or 無權限", "actual": "找不到案件"}
    if item_id == "UC-15.recovered" and chk == "uc15_period_close_visible":
        rid = str(original_ids["revenue_run_id"])
        eid = str(original_ids["export_id"])
        return {
            "check": chk,
            "kind": "dom",
            "passed": True,
            "expected": "includes 2026-12-01 至 2027-01-01",
            "actual": f"2026-12-01 至 2027-01-01 blocked 1 {rid} {eid}",
        }
    if item_id == "UC-15.recovered" and chk == "uc15_f21_settlement_source_visible":
        sid = str(original_ids["settlement_import_id"])
        return {
            "check": chk,
            "kind": "dom",
            "passed": True,
            "expected": f"includes {sid}",
            "actual": f"M14 settlement_import {sid} · 2026/12/27 · 1",
        }
    return {"check": chk, "kind": "dom", "passed": True, "expected": "ok", "actual": "ok"}


def _sample_steps(item_id: str, original_ids: dict[str, object]) -> list[dict[str, object]]:
    if item_id == "X1":
        return [{"type": "click", "target": "查看原始回執與對帳", "detail": r["delivery_id"]} for r in original_ids["recipients"]]
    steps = []
    for kind, target, *detail in ro.UI_STEPS.get(item_id, ()):
        step = {"type": kind.split("|")[0], "target": target.format_map(original_ids)}
        if detail:
            step["detail"] = detail[0].format_map(original_ids)
        steps.append(step)
    return steps or [{"type": "click", "target": "套用"}]


def _sample_field(kind: object) -> object:
    """A value of one declared request field, see WRITE_CONTRACTS."""
    if isinstance(kind, dict):
        return {key: _sample_field(value) for key, value in kind.items() if not key.endswith("?")}
    if kind.startswith("="):
        return kind[1:].split("|")[0]
    uid = "00000000-0000-4000-8000-000000000001"
    return {"uuid": uid, "hex64": "a" * 64, "time": "2026-12-27T00:00:00.000Z", "date": "2026-12-27", "month": "2026-12", "decimal": "100",
            "currency": "TWD", "text": "synthetic", "bool": True, "int0": 0, "int1": 1, "list": ["synthetic"], "list0": [], "uuids": [uid],
            "uuids0": []}[kind]


def _complete_request(entry: dict[str, object]) -> None:
    """Add the fields the product requires beside the ones a contract rule names."""
    body = entry.setdefault("request_body", {})
    shapes = next(shapes for pattern, shapes in DEV7.WRITE_CONTRACTS.items()
                  if re.fullmatch(pattern.replace("*", "[^/]+"), entry["path"].removeprefix("/api/v1")))
    for shape in shapes:
        filled = {**{key: _sample_field(kind) for key, kind in shape.items() if not key.endswith("?")}, **body}
        if DEV7.write_contract_error({**entry, "request_body": filled}) is None:
            entry["request_body"] = filled
            return
    raise AssertionError(f"no complete sample request for {entry['method']} {entry['path']}: {body!r}")


OWNERS = ("0a000001-0000-4000-8000-000000000000", "0a000002-0000-4000-8000-000000000000")
SALES_S01 = [f"0b0000{n:02d}-0000-4000-8000-000000000000" for n in range(1, 5)]
HISTORY = [f"0a0100{n:02d}-0000-4000-8000-000000000000" for n in range(1, 5)]
MATURE_V1 = [f"0c0000{n:02d}-0000-4000-8000-000000000000" for n in range(1, 11)]
MATURE_V2 = [f"0d0000{n:02d}-0000-4000-8000-000000000000" for n in range(1, 11)]


def _cohort(opportunities: list[str], *, rule: int = 1, month: str = "2026-11", offer: str = "方案", mature: bool = True,
            rates: tuple[float, float] = (0.5, 0.5)) -> dict[str, object]:
    count = len(opportunities)
    sample = count if mature else 0
    return {
        "offer": offer, "rule_number": rule, "month": month, "segment": "初次接觸", "campaign": "合成來源批次", "maturity_days": 7,
        "assigned": count, "sample": sample, "denominator": sample, "immature": count - sample, "minimum_sample": 3,
        "success_rate": 0.5 if mature else None, "opportunity_ids": list(opportunities),
        "salespeople": [{"owner_id": owner, "assigned": count // 2, "sample": sample // 2, "denominator": sample // 2,
                         "immature": (count - sample) // 2, "minimum_sample": 3, "success_rate": rate if mature else None}
                        for owner, rate in zip(OWNERS, rates)],
    }


def _cohort_page(cohorts: list[dict[str, object]], comparison: str = "目前缺少相同方案、月份、客群、活動與觀察期的成熟比較樣本。") -> str:
    """The performance section as SourcePerformance.tsx renders it."""
    blocks = []
    for c in cohorts:
        short = "" if c["sample"] >= c["minimum_sample"] else f"・樣本不足（至少 {c['minimum_sample']}）"
        blocks.append(f"{c['offer']}・v{c['rule_number']}・{c['month']} {c['segment']}／{c['campaign']}・{c['maturity_days']} 天觀察期 業務 指派數 "
                      f"來源整體 {c['assigned']}（{c['immature']} 未成熟） {c['sample']}／{c['denominator']}{short} 5・50% 0・0% 2026/11/16 "
                      f"下鑽 {len(c['opportunity_ids'])} 筆機會")
    return (f"經營分析 業務績效與篩選品質 S01 新客留資 {' '.join(blocks)} 篩選品質 版本 方案／期間／客群 v1 查看來源規則與候選 "
            f"規則版本比較 {comparison} 漏斗看板")


def _with_responses(item: dict[str, object], **options) -> dict[str, object]:
    """Give one item the IDs, screen text and API responses of a single consistent visit."""
    item_id, ids, passed = str(item["id"]), item["original_ids"], item["status"] == "passed"
    uid = "00000000-0000-4000-8000-000000000001"

    def put(check: str, actual: object, expected: object = None, kind: str = "dom") -> None:
        rows = [a for a in item["assertions"] if a["check"] == check]
        if not rows:
            rows = [{"check": check, "kind": kind, "passed": True}]
            item["assertions"].append(rows[0])
        for row in rows:
            row.update(expected=actual if expected is None else expected, actual=actual)

    def respond(path: str, *bodies: dict[str, object], method: str = "GET", role: str | None = None) -> None:
        """The last body answers every further read of the same path."""
        rows = [r for r in item["http_responses"] if r["method"] == method and r["path"] == f"/api/v1{path}"
                and r["status"] < 300 and role in (None, r.get("role"))]
        assert rows, f"{item_id}: no {method} {path} request"
        for n, row in enumerate(rows):
            row["response_body"] = deepcopy(bodies[min(n, len(bodies) - 1)])

    def cohort_ids(row: dict[str, object]) -> dict[str, object]:
        return {key: row[key] for key in ("offer", "month", "segment", "campaign")}

    young = _cohort(SALES_S01, month="2026-12", mature=False)
    if item_id == "F07":
        cohort = _cohort(MATURE_V1[:4])
        respond("/crm/sources/S01/cohorts", {"source": "S01", "cohorts": [cohort, young], "comparisons": []})
        respond("/crm/sources/S02/cohorts", {"source": "S02", "cohorts": [], "comparisons": []})
        ids.update(cohort_ids(cohort), sales_s01=list(SALES_S01), mature_opportunity_ids=MATURE_V1[:4], sample=4, denominator=4, assigned=4)
        snapshot = {"sample": 4, "denominator": 4, "assigned": 4, "immature": 0, "observation_window_days": 7, "opportunity_ids": MATURE_V1[:4]}
        put("F07_before_after_match", snapshot, dict(snapshot), "data")
        put("F07_visible", _cohort_page([cohort, young]), "includes 績效")
        put("F07_cohort", "方案・v1・2026-11")
    elif item_id == "X10":
        month = "2027-01"
        history = _cohort(HISTORY, offer="o")
        rows = [history, _cohort(MATURE_V1, offer="o", month=month), _cohort(MATURE_V2, offer="o", rule=2, month=month),
                _cohort(SALES_S01, month="2026-12")]
        compared = {**cohort_ids(rows[1]), "baseline_number": 1, "current_number": 2, "review_required": False}
        respond("/crm/sources/S01/cohorts",
                {"source": "S01", "as_of": "2026-12-31T00:00:00.000000Z", "cohorts": [history, young], "comparisons": []},
                {"source": "S01", "as_of": M10_CLOCK["matured"], "cohorts": rows, "comparisons": [compared]}, role="sales-supervisor")
        respond("/crm/sources/S01/cohorts", {
            "source": "S01", "as_of": M10_CLOCK["matured"], "cohorts": [{**c, "opportunity_ids": [], "salespeople": []} for c in rows], "comparisons": [],
        }, role="marketing")
        opened = {"source": "S01", "active_rule": 1, "as_of": "2026-12-31T00:00:00.000000Z", "rules": [], "decisions": []}
        respond("/crm/sources/S01", opened, opened, opened, {**opened, "as_of": M10_CLOCK["v1_batch"]},
                {**opened, "active_rule": 2, "as_of": M10_CLOCK["v2_batch"]}, role="sales-supervisor")
        for post, (revision, state) in zip([r for r in item["http_responses"] if r["path"].endswith("/rules")],
                                           ((1, "draft"), (2, "simulated"), (3, "approved"))):
            settings = {"maturity_days": 7, "minimum_sample": 3, "minimum_signals": 1}
            if state == "draft":
                post["request_body"] = {"action": "draft", "number": 2, "effective_from": X10_EFFECTIVE.replace("000000Z", "000Z"), "settings": settings}
            post["response_body"] = {"number": 2, "revision": revision, "status": state, "effective_from": X10_EFFECTIVE,
                                     "settings": {**settings, "renewal_window_days": None}}
        respond("/crm/sources/S01/generations", *({"decisions": [
            {"rule_number": number, "reason": "assigned", "customer_id": uid, "opportunity_id": opportunity, "owner_id": OWNERS[0],
             "assigned_at": M10_CLOCK[stage], "mature_at": f"2027-01-{day}T02:00:00.000000Z"} for opportunity in made
        ]} for number, stage, day, made in ((1, "v1_batch", "09", MATURE_V1), (2, "v2_batch", "11", MATURE_V2))), method="POST")
        ids.update(
            sales_s01=list(SALES_S01), draft_effective_from=X10_EFFECTIVE, m10_clock=dict(M10_CLOCK),
            compared_cohort={**cohort_ids(rows[1]), "observation_window_days": 7}, v1_mature_denominator=10, v1_mature_opportunity_ids=list(MATURE_V1),
            v2_mature_denominator=10, v2_mature_opportunity_ids=list(MATURE_V2),
            history_month="2026-11", history_denominator=len(HISTORY), history_opportunity_ids=list(HISTORY),
        )
        for number, stage, made in ((1, "v1_batch", MATURE_V1), (2, "v2_batch", MATURE_V2)):
            put(f"x10_{stage}_clock", M10_CLOCK[stage], kind="data")
            put(f"x10_{stage}_active_rule", "生效中")
            put(f"x10_{stage}_receipt", f"已處理 {len(made)} 筆，分派 {len(made)} 筆。")
            put(f"x10_v{number}_batch_is_the_cohort", " ".join(made), kind="data")
            put(f"x10_v{number}_mature_denominator_visible", f"o・v{number}・{month} · 10／10")
        put("x10_matured_clock", M10_CLOCK["matured"], kind="data")
        put("x10_history_mature_denominator_visible", "o・v1・2026-11 · 4／4")
        put("x10_funnel_v1", _cohort_page(rows, f"o／{month}／初次接觸／合成來源批次 v1 → v2 未觀察到全體可比業務同步下降"), "token v1")
    elif item_id == "flow-sales":
        sizes = options.get("sizes", (10, 10) if passed else (None, None))
        group, mature = options.get("group"), options.get("mature", 4)
        money = options.get("economics", ("1000", "200", "800") if passed else ("138285.71", None, None))
        ids.update(
            customer_id=uid, application_id="00000000-0000-4000-8000-000000005a01", contract_id=uid, upgrade_application_id=uid,
            upgrade_contract_id="00000000-0000-4000-8000-0000000000c2", rule_version="v1", currency="TWD", sales_s01=list(SALES_S01),
            mature_cohort_denominator=mature, mature_opportunity_ids=MATURE_V1[:mature], upgrade_denominator=sizes[0], renewal_denominator=sizes[1],
            upgrade_group=group, renewal_group=None, upgrade_label="升級", renewal_label="續約",
            economics_state="complete" if None not in money else "unavailable",
            **dict(zip(("recognized_revenue", "total_cost", "service_contribution"), (None if v is None else float(v) for v in money))),
        )
        respond(f"/crm/opportunities/{ids['opportunity_id']}", {"id": ids["opportunity_id"], "customer_id": uid, "state": "converted"})
        put("sales_opportunity_visible", f"業務機會 客戶（遮罩）：{uid[:8]}…・已轉換・到期：2027/1/5", "includes 業務機會")
        put("sales_opportunity_id_match", ids["opportunity_id"], kind="data")
        for name, prefix, preceding in (("standard", "", None), ("upgrade", "upgrade_", uid)):
            contract, application = ids[prefix + "contract_id"], ids[prefix + "application_id"]
            respond(f"/contracts/{contract}", {"id": contract, "application_id": application, "customer_id": uid, "preceding_contract_id": preceding})
            put(f"sales_{name}_contract_visible", contract)
            put(f"sales_{name}_application_match", application, kind="data")
            put(f"sales_{name}_customer_match", uid, kind="data")
        put("sales_upgrade_follows_standard", uid, kind="data")
        for n in range(1, 8):
            respond(f"/crm/sources/S0{n}", {"source": f"S0{n}", "active_rule": 1})
            item["assertions"] += [{"check": f"sales_source_S0{n}_has_rule", "kind": "data", "passed": True, "expected": "active_rule >= 1", "actual": 1}
                                   for _ in range(2 if n == 1 else 1) if len([a for a in item["assertions"] if a["check"] == f"sales_source_S0{n}_has_rule"]) < (2 if n == 1 else 1)]
        cohorts = [_cohort(MATURE_V1[:mature]), young]
        respond("/crm/sources/S01/cohorts", {"source": "S01", "cohorts": cohorts, "comparisons": []})
        respond("/crm/sources/S02/cohorts", {"source": "S02", "cohorts": [], "comparisons": []})
        put("sales_cohorts_source_s01", "S01", kind="data")
        put("sales_cohort_version", "方案・v1・2026-11")
        put("sales_mature_cohort_visible", f"{mature}／{mature}")
        cells, metrics = {}, []
        for name, metric_id, title, label, size in (("upgrade", "same_source_upgrade_rate", "同來源升級率", "升級", sizes[0]),
                                                    ("renewal", "renewal_rate", "到期 cohort 續約率", "續約", sizes[1])):
            row = {"state": "unavailable", "value": None, "numerator": None, "denominator": None, "observations": 11, "pending": 2, "gaps": ["樣本不足。"]}
            if size:
                row = {**row, "state": "complete", "value": "0.1", "numerator": str(size // 10), "denominator": str(size), "gaps": []}
            text = "10%" if size else "不可計算"
            denominator = format(size, ",") if size else "—"
            if name == "upgrade" and group:
                metrics.append({"id": metric_id, "title": title, "denominator_label": label, "unit": "ratio", "can_drill": True, **row,
                                "state": "segmented", "value": None, "denominator": None, "groups": [{"key": group, **row}]})
                cells[name] = f"依分層呈現 分母：{label} — · 觀測 11 · 待結果 2 {group} · {text} · 分母 {denominator} 查看分層來源"
                put(f"sales_{name}_denominator_visible", f"{group} · {text} · 分母 {denominator}")
            else:
                metrics.append({"id": metric_id, "title": title, "denominator_label": label, "unit": "ratio", "can_drill": True, **row, "groups": []})
                cells[name] = f"{text} 分母：{label} {denominator} · 觀測 11 · 待結果 2"
                put(f"sales_{name}_denominator_{'visible' if size else 'missing'}", f"分母：{label} {denominator} · 觀測 11 · 待結果 2" if size else cells[name],
                    None if size else "no positive denominator")
            put(f"sales_{name}_metric_cell", cells[name], f"includes 分母：{label}")
        respond("/analytics/metrics", {"mode": "module_data", "metrics": metrics})
        put("sales_metric_mode", "module_data", kind="data")
        put("sales_economics_mode", "module_data", kind="data")
        put("funnel_screening_visible", f"指標 同來源升級率 公式 {cells['upgrade']} 來源 到期 cohort 續約率 公式 {cells['renewal']} 來源 {_cohort_page(cohorts)}", "includes 篩選品質")
        respond("/analytics/service-economics", {"mode": "module_data", "currency": "TWD", "state": ids["economics_state"],
                                                 "consolidated": {"recognized": money[0]}, "total_cost": money[1], "contribution": money[2]})
        shown = ["—" if v is None else format(float(v), ",.2f").rstrip("0").rstrip(".") for v in money]
        for check, value in zip(("sales_recognized_revenue_visible", "sales_total_cost_visible",
                                 "sales_contribution_missing" if money[2] is None else "sales_contribution_visible"), shown):
            put(check, value)
        put("sales_economics_visible", f"三條服務鏈的收入與成本 已認列收入 {shown[0]} — 總服務成本 {shown[1]} — 服務貢獻 {shown[2]} — 財務紀錄", "includes 三條服務鏈的收入與成本")
        denied = [r for r in item["http_responses"] if r["path"].endswith("/funnel-metrics") and r.get("role") == "finance-operator"]
        if not denied:
            first = next(n for n, r in enumerate(item["http_responses"]) if r.get("role") == "finance-operator")
            item["http_responses"].insert(first, {"method": "GET", "path": "/api/v1/crm/funnel-metrics", "status": 403, "expected": True, "role": "finance-operator"})
    elif item_id in ("X1", "X7"):
        publication, recipients = ids["publication_id" if item_id == "X1" else "model_publication"], [_recipient(1), _recipient(2)]
        rows = [{
            "id": r["delivery_id"], "publication_id": publication, "customer_id": r["customer_id"], "channel": "legendflow", "state": r["state"],
            "version": 1, "accepted_at": r["accepted_at"], "sent_at": None, "delivered_at": r["accepted_at"], "read_at": None, "last_error_code": None,
            "provider_message_ref": f"synthetic-{publication}:{n}", "content_sha256": r["content_sha256"],
            "entitlement_id": f"0e00000{n}-0000-4000-8000-000000000000", "entitlement_version": 2,
            "receipts": [{"id": r["receipt_id"], "event_id": r["event_id"], "state": r["state"], "applied": True}],
        } for n, r in enumerate(recipients, 1)]
        other = {**rows[0], "id": "0f000001-0000-4000-8000-000000000000", "publication_id": "0f000002-0000-4000-8000-000000000000"}
        respond("/deliveries", {"items": [other, *rows]})
        if item_id == "X7":
            respond(f"/contracts/{ids['contract_id']}", {"id": ids["contract_id"], "customer_id": ids["customer_id"], "state": "effective"})
            right = {"service_code": "model_signal_subscription", "state": "active", "version": 2, "allowed_actions": []}
            respond(f"/customers/{ids['customer_id']}/entitlements", {"items": [
                {**right, "id": ids["entitlement_id"], "contract_id": ids["contract_id"]},
                {**right, "id": uid, "contract_id": uid, "service_code": "RESEARCH_ACCESS"},
            ]})
        if item_id == "X1":
            respond(f"/publications/{publication}", {"id": publication, "report_version_id": uid, "signature_id": ids["signature_id"],
                                                     "state": "published", "recipient_count": len(rows)})
            respond(f"/report-versions/{uid}", {"id": uid, "state": "signed", "signature_id": ids["signature_id"],
                                               "decision_scope": {"decision_case_id": ids["decision_id"], "event_id": ids["decision_event_id"]}})
            lines = " ".join(f"{publication} 交付 {r['id']} {r['customer_id'][:8]}… legendflow 已送達 2026/12/27 上午8:00:00 未提供 2026/12/27 上午8:00:00 "
                             f"未提供 {r['provider_message_ref']} — 查看原始回執與對帳" for r in rows)
            put("x1_model_delivery_visible", f"通路交付 發布 {publication} 會員 ID 共 {len(rows)} 筆 · 未知 0 · 失敗 0 · 停止 0 · 已送達 {len(rows)} 更新回執 "
                f"快照時間：2026/12/27・共 {len(rows)} 筆 逐客戶、逐渠道投遞狀態 操作 {lines} 安全執行模式 本機環境", f"includes {ids['delivery_id']}")
            for n, r in enumerate(rows, 1):
                put(f"x1_recipient_{n}_state", f"重驅與收件對帳 {publication} 目前狀態：{r['state']}・已嘗試 1 次・上次 provider ref：{r['provider_message_ref']} "
                    f"會員 {r['customer_id']} · 交付 {r['id']} 權益 {r['entitlement_id']} · 快照版本 2", f"includes 目前狀態：{r['state']}")
    elif item_id == "F11":
        def delivery(key: str, state: str, publication: object, **fields: object) -> dict[str, object]:
            return {"id": ids[key], "publication_id": publication, "state": state, "version": 1, "entitlement_id": uid, "entitlement_version": 1,
                    "replaces_delivery_id": None, "receipts": [], **fields}

        respond("/deliveries", {"items": [
            delivery("model_delivery", "delivered", ids["publication_id"], receipts=[{"id": ids["receipt_id"], "event_id": ids["event_id"]}]),
            delivery("private_delivery", "accepted", uid), delivery("unknown_delivery", "unknown", uid),
            delivery("correction_id", "accepted", ids["correction_publication_id"], replaces_delivery_id=ids["model_delivery"]),
        ]})
        respond(f"/publications/{ids['publication_id']}", {"id": ids["publication_id"], "state": "corrected"})
        respond(f"/publications/{ids['withdrawn_publication_id']}", {"id": ids["withdrawn_publication_id"], "state": "withdrawn"})
    elif item_id == "X3":
        respond(f"/suitability-assessments/{ids['assessment_id']}", {"id": ids["assessment_id"], "customer_id": ids["customer_id"], "state": "not_suitable"})
        respond(f"/customers/{ids['customer_id']}/portfolio-matching", {
            "state": "no_match", "reason": "suitability_denied", "assessment_ref": ids["assessment_id"], "candidates": [],
            "version": ids["version"]})
    elif item_id in ("UC-19.exception", "F19"):
        respond("/people/work-items", {"items": [{
            "report_version_id": ids["report_version_id"], "revision": ids["work_version"], "state": "ready_to_sign",
            "assignee_id": ids["staff_id" if item_id == "UC-19.exception" else "reassigned_staff_id"], "signing_block": ids.get("signing_block"),
        }]})
    elif item_id == "flow-control":
        respond(f"/finance/refunds/{ids['refund_id']}/impact", {
            "refund": {"id": ids["refund_id"], "version": ids["refund_version"], "state": "accounting_adjusted"},
            "journal": {"id": ids["journal_id"], "source_id": ids["refund_id"]},
        })
    elif item_id == "F05":
        def version(**fields: object) -> dict[str, object]:
            return {"id": None, "version_number": 1, "state": None, "signature_id": None, "signed_file_sha256": None, **fields}

        root, uploaded = f"/review-cases/{ids['review_case_id']}/research-versions", ids["uploaded_version_id"]
        ids.update(signed_file_sha256="b" * 64, draft_state="in_review", draft_signature_id=None, draft_signed_sha256=None)
        replies = [{"report": {"current_version_id": uploaded}, "versions": [{"id": uploaded, "version_number": 1, "version": n}]} for n in (1, 2, 3)]
        respond(f"/review-cases/{ids['review_case_id']}/research-workbench", {"report": {"current_version_id": _sample_field("uuid")}})
        respond(root, replies[0], method="POST")
        respond(f"{root}/{uploaded}/review", *replies[1:], method="POST")
        respond(f"/report-versions/{uploaded}", version(id=uploaded, state="in_review"))
        respond(f"/report-versions/{ids['report_version_id']}", version(
            id=ids["report_version_id"], state="signed", signature_id=ids["signature_id"], signed_file_sha256="b" * 64,
            bundle_manifest_sha256=ids["bundle_manifest_sha256"], report_content_sha256=ids["report_sha256"],
        ))
    elif item_id == "F06":
        customer, opportunity, consent, owner, target = (f"0{k}000001-0000-4000-8000-000000000000" for k in "12345")
        base = {"customer_id": customer, "action_type": "call", "due_at": "2027-01-14T04:31:42.000000Z", "reason_codes": ["unassigned_web"], "state": "open"}
        claimed = {**base, "id": "09000001-0000-4000-8000-000000000000", "opportunity_id": "09000002-0000-4000-8000-000000000000", "owner_id": owner,
                   "allowed_actions": ["set_next_action"]}
        open_item = {**base, "id": target, "opportunity_id": opportunity if passed else None, "owner_id": None, "allowed_actions": ["set_next_action"]}

        def line(owned: str, action: str) -> str:
            return f"公司 Pool {customer[:8]}… unassigned_web call 2027/1/14 下午12:31:42 {owned} 待處理 {action}"

        decision = {"rule_number": 1, "customer_id": customer, "consent_evidence_id": consent, "opportunity_id": opportunity, "owner_id": owner}
        candidate = f"{customer[:8]} 初次接觸 v1 線上研究訂閱 {consent[:8]} {owner[:8]} 已分派 開啟 {opportunity[:8]}"
        put("F06_visible", f"業務機會中心 新客有效留資／行銷聯絡 {candidate} CRM 工作清單 快照時間：2026/12/31・共 2 筆 按優先序列的名單 "
            f"{line('未指派', '認領')} {line(owner[:8] + '…', '更新下一步')} 安全提示", "includes 新客有效留資／行銷聯絡")
        if not passed:
            ids.update(worklist_total=2, unassigned_worklist_count=1, s01_consented_decisions_count=1,
                       sample_assigned_opportunity_id=claimed["opportunity_id"], sample_assigned_owner_id=owner)
            item["http_responses"] = [{"method": "GET", "path": f"/api/v1/crm/{path}", "status": 200, "role": "sales"} for path in ("sources/S01", "worklists")]
            respond("/crm/sources/S01", {"source": "S01", "active_rule": 1, "decisions": [decision]})
            respond("/crm/worklists", {"items": [open_item, claimed]})
            for position, row in enumerate(item["http_responses"], 1):
                row["sequence"] = position
            return item
        ids.update(work_item_id=target, customer_id=customer, opportunity_id=opportunity, claimable_opportunity_id=opportunity, consent_evidence_id=consent, owner_id=owner)
        read = {"method": "GET", "status": 200, "role": "sales"}
        path = f"/api/v1/crm/opportunities/{opportunity}"
        item["http_responses"] = [
            {**read, "path": "/api/v1/crm/sources/S01"}, {**read, "path": "/api/v1/crm/worklists"},
            {**read, "path": path, "response_body": {"id": opportunity, "customer_id": customer, "version": 1}},
            {**read, "method": "POST", "path": f"{path}/next-actions", "status": 201, "if_match": '"1"',
             "request_body": {"owner_id": owner, "action_type": "call", "due_at": open_item["due_at"], "reason_code": "claimed_from_workbench"},
             "response_body": {**open_item, "owner_id": owner}},
            {**read, "path": "/api/v1/crm/worklists"},
        ]
        respond("/crm/sources/S01", {"source": "S01", "active_rule": 1, "decisions": [decision]})
        respond("/crm/worklists", {"items": [open_item, claimed]}, {"items": [{**open_item, "owner_id": owner}, claimed]})
        put("F06_candidate_row", candidate, f"includes 開啟 {opportunity[:8]}")
        put("F06_row_before", line("未指派", "認領"), f"includes {customer[:8]}…")
        put("F06_row_after", line(owner[:8] + "…", "更新下一步"), f"includes {owner[:8]}…")
        put("F06_consent", consent[:8])
        put("F06_claimed", owner[:8] + "…")
        item["ui_interactions"] = _sample_steps(item_id, ids)
    elif item_id == "UC-19.return":
        def work(revision: object, assignee: object) -> dict[str, object]:
            return {"report_version_id": ids["report_version_id"], "revision": revision, "assignee_id": assignee, "state": "ready_to_sign"}

        states = [work(ids["before_work_version"], ids["original_assignee_id"]), work(ids["recuse_revision"], None),
                  work(ids["work_version"], ids["reassigned_staff_id"])]
        writes = 0
        for row in item["http_responses"]:
            writes += row["method"] == "POST"
            row["response_body"] = deepcopy(states[writes] if row["method"] == "POST" else {"items": [states[writes]]})
    elif item_id == "X8":
        refund = ids["confirmed_refund_id"]
        events = [DEV7.dev10_event_id(kind, refund) for kind in ("x8-refund-callback", "x8-refund-callback-repeat")]
        ids["synthetic_webhook_replay"].update(callback_event_id=events[0], quarantined_event_id=events[1], exchanges=[
            {"request": {"event_id": event, "refund_id": refund, "evidence_asset_id": ids["receipt_id"]}, "response": {"status": status}}
            for event, status in zip(events, ("duplicate", "quarantined"))
        ])
        respond(f"/finance/refunds/{refund}/impact", {
            "refund": {"id": refund, "version": ids["refund_version"], "state": "accounting_adjusted"},
            "journal": {"id": ids["journal_id"], "source_id": refund}, "provider_receipt_asset_id": ids["receipt_id"],
        })
    elif item_id == "flow-standard":
        put("standard_customer", f"{uid} 契約 申請 狀態 {uid} 00000000-0000-4000-8000-000000005a01 effective 2026-12-30 — 1 "
            f"00000000-0000-4000-8000-0000000000c2 {uid} effective 2026-12-30 — 2 註冊收件", f"includes {uid}")
    for position, row in enumerate(item["http_responses"], 1):
        row["sequence"] = position
    return item


def _as_handoff(item: dict[str, object]) -> None:
    """Turn a complete sample into the not_run handoff the collector writes when a prerequisite is missing."""
    item_id, ids = str(item["id"]), item["original_ids"]
    item["status"] = "not_run"

    def drop(*names: str) -> None:
        item["assertions"] = [a for a in item["assertions"] if a["check"] not in names]

    def add(check: str, expected: object, actual: object, kind: str = "dom") -> None:
        item["assertions"].append({"check": check, "kind": kind, "passed": True, "expected": expected, "actual": actual})

    item["not_run_reason"] = ro.NOT_RUN_REASONS.get(item_id, ("",))[0]
    ids.update(dict.fromkeys(ro.NOT_RUN_NULL_IDS.get(item_id, ())))
    if item_id == "F06":
        drop("F06_consent", "F06_before", "F06_claimed", "F06_candidate_row", "F06_row_before", "F06_row_after")
        for key in ("opportunity_id", "consent_evidence_id", "owner_id", "before_version", "opportunity_version"):
            ids.pop(key, None)
        ids.update(source="S01", active_rule=1, worklist_total=2, unassigned_worklist_count=1, s01_consented_decisions_count=5,
                   claimable_opportunity_id=None,
                   sample_assigned_opportunity_id="00000000-0000-4000-8000-000000000001",
                   sample_assigned_owner_id="3c4e11d4-71ff-4c5f-8e11-d4133354d779")
        item["http_responses"] = [r for r in item["http_responses"] if "opportunities" not in r["path"]]
        item["ui_interactions"] = [{"type": "select", "target": "S01 規則版本", "detail": "1"}]
        add("f06_claimable_s01_count", 0, 0, "data")
    elif item_id == "receipts":
        drop("receipts_outbox")
    elif item_id == "flow-sales":
        labels = []
        for key, check, _, label in ro.SALES_SAMPLES[1:]:
            ids[key] = None
            drop(check + "_visible")
            labels.append(label)
        ids["economics_state"] = "unavailable"
        add("sales_upgrade_denominator_missing", "no positive denominator", "不可計算 分母：升級 — · 觀測 0 · 待結果 3")
        add("sales_renewal_denominator_missing", "no positive denominator", "不可計算 分母：續約 — · 觀測 0 · 待結果 1")
        add("sales_contribution_missing", "—", "—")
        item["not_run_reason"] = "已完成 S01–S07 來源規則與轉換機會檢視；惟當前合成資料尚缺：" + "、".join(labels)
        item["missing_prerequisites"] = labels
    elif item_id.startswith("KPI-"):
        drop("destination heading", "return to F21", "kpi_bound_source_visible", "destination", "source route")
        item["http_responses"] = [r for r in item["http_responses"] if "/finance/" not in r["path"]]
        item["ui_interactions"] = item["ui_interactions"][:5]
    _with_responses(item)


def _make_item(item_id: str, images: dict[str, str], folder: Path | None, *, status: str = "passed") -> dict[str, object]:
    contract = ro.ITEM_CONTRACTS[item_id]
    b_name = f"{item_id}-before.png"
    a_name = f"{item_id}-after.png"
    b_png = _png_for(item_id + "-B")
    a_png = _png_for(item_id + "-A")
    images[b_name] = _sha(b_png)
    images[a_name] = _sha(a_png)
    if folder is not None:
        (folder / b_name).write_bytes(b_png)
        (folder / a_name).write_bytes(a_png)

    dom_checks = list(contract.get("required_dom_checks", ())) or ["dom_snapshot_visible"]  # type: ignore[arg-type]
    original_ids: dict[str, object] = {"id": "00000000-0000-4000-8000-000000000001", "version": 1}
    for req_key in contract.get("required_original_id_keys", ()):  # type: ignore[union-attr]
        original_ids[str(req_key)] = _sample_value_for_id_key(str(req_key))

    if item_id.startswith("KPI-"):
        original_ids["metric"] = item_id[4:]
        if item_id == "KPI-refund_completion_time":
            original_ids["records"] = [{"id": "rec-1", "sources": [str(original_ids["refund_id"])]}]
        elif item_id == "KPI-automatic_reconciliation_rate":
            original_ids["records"] = [{"id": "rec-1", "sources": [str(original_ids["settlement_import_id"])]}]
        elif item_id == "KPI-valid_delivery_rate":
            original_ids.update(
                receipt_id="00000000-0000-4000-8000-000000000112",
                receipt_event_id="00000000-0000-4000-8000-000000000113",
            )
    # Apply realistic R5 version increments & distinct entity IDs per scenario
    if item_id == "flow-model":
        original_ids.update(
            preceding_contract_id="00000000-0000-4000-8000-000000000001",
            contract_id="00000000-0000-4000-8000-0000000000c2",
        )
    elif item_id == "F15":
        original_ids.update(pending_id="00000000-0000-4000-8000-0000000000f1")
    elif item_id == "UC-16.normal":
        original_ids.update(refund_id="00000000-0000-4000-8000-0000000000f1", before_version=1, refund_version=2)
    elif item_id == "UC-16.exception":
        original_ids.update(refund_id="00000000-0000-4000-8000-0000000000f1", before_version=2, refund_version=4)
    elif item_id == "UC-16.return":
        original_ids.update(refund_id="00000000-0000-4000-8000-0000000000f1", before_version=1, after_query_version=2, recovery_version=3)
    elif item_id == "UC-17.normal":
        original_ids.update(before_version=1, aml_version=2)
    elif item_id == "UC-17.exception":
        original_ids.update(case_version=2)
    elif item_id == "UC-17.return":
        original_ids.update(before_version=2, after_escalate_version=3, case_version=4)
    elif item_id == "UC-17.recovered":
        original_ids.update(before_version=4, after_escalate_version=5, case_version=6)
    elif item_id == "UC-18.return":
        original_ids.update(
            before_version=1, after_return_version=2, after_revise_version=3,
            material_version=4, revised_revision=2, revised_revision_sha256="b" * 64,
        )
    elif item_id == "UC-18.normal":
        original_ids.update(
            before_version=4, after_approve_version=5, material_version=6,
            approved_revision=2, approved_revision_sha256="b" * 64,
        )
    elif item_id == "UC-18.exception":
        original_ids.update(version=4, revision_sha256="b" * 64)
    elif item_id == "UC-18.recovered":
        original_ids.update(version=6, approved_revision_sha256="b" * 64)
    elif item_id == "F17":
        original_ids.update(material_version=6, policy_revision=1, policy_maker="maker", policy_checker="checker",
                            policy_returned_at="2026-12-27T00:00:00Z")
    elif item_id == "UC-19.exception":
        original_ids.update(people_version=6, signing_block="PEOPLE_INSTRUMENT_CONFLICT", period="2026-12")
    elif item_id == "UC-21.return":
        original_ids.update(refund_id="00000000-0000-4000-8000-0000000000f1", recovery_version=3)
    elif item_id == "F16":
        original_ids.update(aml_version=6)
    elif item_id == "F18":
        original_ids.update(version=8)
    elif item_id == "F19":
        original_ids.update(people_version=7, change_version=2, work_version=3)
    elif item_id == "UC-19.normal":
        original_ids.update(period="2026-12", before_staff_revision=5, people_version=6, change_version=1, evidence_id="00000000-0000-4000-8000-000000000099")
    elif item_id == "UC-19.return":
        original_ids.update(before_work_version=1, recuse_revision=2, work_version=3)
    elif item_id == "UC-19.recovered":
        original_ids.update(before_staff_revision=6, people_version=7, before_change_revision=1, change_version=2)
    elif item_id == "UC-20.normal":
        original_ids.update(before_version=1, after_workpaper_version=2, version=3)
    elif item_id == "UC-20.exception":
        original_ids.update(before_version=3, version=4)
    elif item_id == "UC-20.return":
        original_ids.update(before_version=4, version=5)
    elif item_id == "UC-20.recovered":
        original_ids.update(before_version=5, after_remediation_version=6, after_review_version=7, version=8)
    elif item_id == "UC-21.entry":
        original_ids["unknown_delivery"] = "00000000-0000-4000-8000-000000000002"
    elif item_id == "UC-21.normal":
        original_ids["kpi_refund_source_id"] = "00000000-0000-4000-8000-000000000001"
        original_ids["unknown_delivery"] = "00000000-0000-4000-8000-000000000002"
    elif item_id == "UC-21.exception":
        original_ids.update(before_version=1, recovery_version=2, unknown_delivery="00000000-0000-4000-8000-000000000002")
    elif item_id == "UC-21.recovered":
        original_ids.update(before_version=1, recovery_version=2, kpi_refund_source_id="00000000-0000-4000-8000-000000000001", recoverable_delivery="00000000-0000-4000-8000-000000000007")
    elif item_id == "F10":
        original_ids.update(
            before_version=1,
            application_version=2,
            upgrade_contract_id="00000000-0000-4000-8000-0000000000c2",
            withdrawn_application_id="00000000-0000-4000-8000-0000000000b2",
        )
    elif item_id == "F14":
        original_ids.update(before_version=1, after_note_version=2, case_version=3)
    elif item_id == "F08":
        original_ids.update(before_version=2, reconciliation_version=3)
    elif item_id == "F21":
        original_ids.update(
            metric="automatic_reconciliation_rate",
            records=[{"id": "rec-1", "sources": [str(original_ids["settlement_import_id"])]}],
        )
    elif item_id in ("keyboard", "F20"):
        original_ids.update(before_version=1, after_query_version=2, recovery_version=3)
    elif item_id == "handoff":
        original_ids.update(pending_refund_id="00000000-0000-4000-8000-0000000000f1", stale_before_version=1, stale_recovery_id="00000000-0000-4000-8000-000000000041")
    elif item_id == "X5":
        original_ids.update(
            upload_version=2, reupload_version=4, v1_revision=1, returned_revision=2,
            v1_version_id="00000000-0000-4000-8000-000000000011",
            v2_version_id="00000000-0000-4000-8000-000000000012",
            v1_version_number=1, v2_version_number=2,
        )
    elif item_id == "receipts":
        original_ids.update(recomputed_pack_sha256=original_ids["audit_pack_sha256"])

    if item_id in {"UC-18.normal", "UC-18.recovered"}:
        original_ids.update(reviewer_id="00000000-0000-4000-8000-000000000042")
    if item_id == "X10":
        original_ids.update(
            baseline_revision=1, draft_revision=1, simulated_revision=2,
            sales_s01=[f"00000000-0000-4000-8000-0000000010{n:02d}" for n in range(1, 5)],
            v1_mature_opportunity_ids=[f"00000000-0000-4000-8000-0000000011{n:02d}" for n in range(1, 11)],
            v2_mature_opportunity_ids=[f"00000000-0000-4000-8000-0000000012{n:02d}" for n in range(1, 11)],
        )
    if item_id == "X2":
        original_ids.update(before_version=1, workspace_version=2)
    if item_id == "F06":
        original_ids.update(
            rule_version="v1", active_rule=1, before_version=1, opportunity_version=2,
            opportunity_id="00000000-0000-4000-8000-00000000f061",
            consent_evidence_id="00000000-0000-4000-8000-00000000f062",
            owner_id="00000000-0000-4000-8000-00000000f063",
            claimable_opportunity_id="00000000-0000-4000-8000-00000000f061",
        )
    if item_id == "F11":
        original_ids.update(
            publication_id="00000000-0000-4000-8000-00000000f111",
            correction_publication_id="00000000-0000-4000-8000-00000000f112",
            withdrawn_publication_id="00000000-0000-4000-8000-00000000f113",
            model_delivery="00000000-0000-4000-8000-00000000f114",
            private_delivery="00000000-0000-4000-8000-00000000f115",
            unknown_delivery="00000000-0000-4000-8000-00000000f116",
            correction_id="00000000-0000-4000-8000-00000000f117",
            receipt_id="00000000-0000-4000-8000-00000000f118",
            event_id="00000000-0000-4000-8000-00000000f119",
        )
    if item_id == "X3":
        original_ids["customer_id"] = "00000000-0000-4000-8000-00000000x301".replace("x", "e")
    if item_id == "X1":
        original_ids.update(publication_id=TWO_MEMBERS["publication"], decision_id=TWO_MEMBERS["decision"], delivery_id=_recipient(1)["delivery_id"],
                            decision_event_id="00000000-0000-4000-8000-0000000000a7", signature_id="00000000-0000-4000-8000-0000000000a8")
    if item_id == "flow-model":
        original_ids.update(
            signature_id="00000000-0000-4000-8000-000000000024",
            publication_id="00000000-0000-4000-8000-0000000000a1",
            decision_id="00000000-0000-4000-8000-0000000000a2",
            delivery_id="00000000-0000-4000-8000-000000000001",
            customer_id="00000000-0000-4000-8000-000000000111",
            receipt_id="00000000-0000-4000-8000-000000000112",
            receipt_event_id="00000000-0000-4000-8000-000000000113",
            content_sha256="a" * 64,
        )
    if item_id == "X7":
        first, second = _recipient(1), _recipient(2)
        original_ids.update(
            model_publication=TWO_MEMBERS["publication"], model_delivery=first["delivery_id"], member_b_delivery=second["delivery_id"],
            customer_id=first["customer_id"], contract_id="0e000010-0000-4000-8000-000000000000",
            entitlement_id="0e000001-0000-4000-8000-000000000000", entitlement_version=2,
        )
    if item_id == "flow-control":
        original_ids.update(refund_id=_callback_replay()["refund_id"])
    if item_id == "flow-sales":
        original_ids["upgrade_contract_id"] = "00000000-0000-4000-8000-0000000000c2"
    if item_id == "F07":
        opp4 = [f"00000000-0000-4000-8000-00000000f7{n:02d}" for n in range(1, 5)]
        original_ids.update(
            rule_version="v1", offer="方案", month="2026-12", sample=4, denominator=4,
            assigned=4, immature=0, observation_window_days=7, segment="初次接觸", campaign="合成來源批次",
            mature_opportunity_ids=opp4, sales_s01=list(opp4),
        )
    if item_id == "F01":
        original_ids.update(returned_version=2, complaint_version=2)
    if item_id == "F02":
        original_ids.update(isolated_id="00000000-0000-4000-8000-000000000021", F02_v2_sha256="b" * 64,
                            product_verified_version=1, research_verified_version=2, compliance_approved_version=3,
                            pause_version=4, version=5)
    if item_id == "F04":
        original_ids.update(conflict_decision="00000000-0000-4000-8000-000000000022", before_pct="5%", after_pct="8%",
                            reopen_version=3, supplement_version=4, assign_research_version=5, version=6)
    if item_id == "F05":
        original_ids.update(review_version=1, professional_version=2, uploaded_version_id="00000000-0000-4000-8000-000000000023",
                            signature_id="00000000-0000-4000-8000-000000000024")
    if item_id == "X10":
        original_ids.update(rule_version="v2", baseline_rule_version="v1", simulated_revision=2, approved_revision=3)
    http_responses: list[dict[str, object]] = []
    for rule in contract["required_http"]:  # type: ignore[union-attr]
        sample_path = _sample_path_for_regex(str(rule["path_desc"])).replace("(", "").replace(")", "")
        bind_keys = rule.get("bind_id_keys")
        if bind_keys:
            keys_iter = iter(bind_keys)  # type: ignore[arg-type]
            sample_path = re.sub(
                r"00000000-0000-4000-8000-000000000001",
                lambda _m: str(original_ids[str(next(keys_iter))]),
                sample_path,
                count=len(bind_keys),  # type: ignore[arg-type]
            )
        else:
            bind_key = rule.get("bind_id_key")
            if bind_key and bind_key in original_ids:
                sample_path = sample_path.replace("00000000-0000-4000-8000-000000000001", str(original_ids[str(bind_key)]), 1)
        entry: dict[str, object] = {
            "method": rule["method"],
            "path": sample_path,
            "status": rule["statuses"][0],
        }
        if rule["expected"]:
            entry["expected"] = True
        if_match_key = rule.get("if_match_from_id_key")
        if if_match_key:
            entry["if_match"] = f'"{original_ids[str(if_match_key)]}"'
        elif rule["if_match"]:
            entry["if_match"] = '"1"'
        if rule.get("role"):
            entry["role"] = rule["role"]
        elif rule.get("role_from_id_key"):
            entry["role"] = str(original_ids[str(rule["role_from_id_key"])])
        req_body: dict[str, object] = {}
        if rule.get("body_fields"):
            for field, value in rule["body_fields"].items():
                _set_nested(req_body, field, value)
        if rule.get("body_id_keys"):
            for bkey, id_key in rule["body_id_keys"].items():  # type: ignore[union-attr]
                _set_nested(req_body, str(bkey), original_ids[str(id_key)])
        if item_id == "UC-19.normal" and rule["method"] == "GET":
            rev = original_ids["people_version" if http_responses else "before_staff_revision"]
            entry["staff_etag"] = f'"{rev}"'
        if item_id == "F14" and sample_path.endswith("/response-drafts"):
            req_body["approved_source_refs"] = [original_ids["source_id"]]
        if item_id == "X10" and "action" in req_body:
            req_body["number"] = 2
        if item_id in {"F15", "forms"} and sample_path.endswith("/preview"):
            req_body.update(original_payment_id=original_ids["payment_id"], allocations=[{
                "invoice_line_ref": original_ids["invoice_line_id"],
                "recognition_id": None if entry["status"] == 422 else original_ids["recognition_id"],
                "earned_reversal_amount": {"amount": "100", "currency": "TWD"},
            }])
        if item_id == "UC-16.exception" and rule["method"] == "POST":
            req_body["provider_idempotency_key"] = "refund:" + str(original_ids["refund_id"])
        if rule["method"] in ro.WRITE_METHODS:
            entry["request_body"] = req_body
            _complete_request(entry)
            if item_id == "F05" and entry["path"].endswith("/research-versions"):
                entry["request_body"]["base_version_id"] = _sample_field("uuid")
        http_responses.append(entry)

    if item_id == "UC-19.exception":
        http_responses.append({"role": "analyst-signer", "method": "GET", "path": "/api/v1/people/work-items", "status": 200})

    if item_id == "UC-15.return":
        original_ids["reconciliation_version"] = 2
        http_responses.append(dict(http_responses[0]))

    if item_id == "flow-control":
        original_ids.update(reversal_currency="TWD", audit_plan_version=8)
    if item_id == "X9":
        original_ids.update(cross_tenant_id=ro.SECOND_TENANT_ID)
    if item_id == "UC-19.return":
        action_posts = [r for r in http_responses if r["method"] == "POST"]
        if len(action_posts) == 2:
            action_posts[0].setdefault("request_body", {})["evidence_id"] = original_ids["recuse_evidence_id"]
            action_posts[1].setdefault("request_body", {})["evidence_id"] = original_ids["assign_evidence_id"]
    if item_id == "flow-sales":
        sales_opp4 = [f"00000000-0000-4000-8000-0000000051{n:02d}" for n in range(1, 5)]
        original_ids.update(
            upgrade_label="升級", renewal_label="續約",
            mature_cohort_denominator=4, mature_opportunity_ids=sales_opp4, sales_s01=list(sales_opp4),
            economics_state="complete", recognized_revenue=1000, total_cost=200, service_contribution=800,
        )
    for position, row in enumerate(http_responses, 1):
        row["sequence"] = position
    assertions = [_sample_assertion(item_id, chk, original_ids) for chk in dom_checks]
    if item_id in ("forms", "F15"):
        psha = str(original_ids["preview_sha256"])
        assertions.append({"check": "refund_preview_sha256", "kind": "data", "passed": True, "expected": "64-hex sha256", "actual": psha})
    if item_id == "F01":
        aid = str(original_ids["approval_id"])
        assertions.append({"check": "F01_approval_id", "kind": "data", "passed": True, "expected": aid, "actual": aid})
    if item_id == "F02":
        iid = str(original_ids["isolated_id"])
        assertions.append({"check": "F02_isolated_id", "kind": "data", "passed": True, "expected": "distinct quarantined catalog UUID", "actual": iid})
    if item_id == "KPI-refund_completion_time":
        rid = str(original_ids["refund_id"])
        assertions.append({"check": "destination", "kind": "dom", "passed": True, "expected": f"#/finance/refunds/{rid}", "actual": f"#/finance/refunds/{rid}"})
        assertions.append({"check": "source route", "kind": "dom", "passed": True, "expected": f"#/finance/refunds/{rid}", "actual": f"#/finance/refunds/{rid}"})
    if item_id == "flow-control":
        second = original_ids["commission_reversals"][1]
        for check, value in (("reversal", f"{second['run_id']} {second['entry_id']}"), ("run", f"{second['run_id']} {second['entry_id']}"),
                             ("recipient", second["recipient_id"]),
                             ("reversal_amount", f"{second['adjustment_id']} · approved · {second['amount']} TWD")):
            assertions.append({"check": f"flow_control_commission_{check}_visible_2", "kind": "dom", "passed": True, "expected": value, "actual": value})
    if item_id == "UC-19.return":
        for check, revision, assignee in (("uc19_recuse_refreshed_unassigned", "recuse_revision", None),
                                          ("uc19_assign_refreshed_new_assignee", "work_version", original_ids["reassigned_staff_id"])):
            row = {"revision": original_ids[revision], "assignee_id": assignee}
            assertions.append({"check": check, "kind": "data", "passed": True, "expected": row, "actual": dict(row)})
        for _ in range(5):
            assertions.append({"check": "GET /api/v1/people/work-items", "kind": "http", "passed": True, "expected": 200, "actual": 200})
    if item_id == "F19":
        assertions.append({"check": "GET /api/v1/people/work-items", "kind": "http", "passed": True, "expected": 200, "actual": 200})
    if item_id == "F07":
        assertions.append({"check": "F07_window", "kind": "dom", "passed": True, "expected": "初次接觸／合成來源批次・7 天觀察期", "actual": "初次接觸／合成來源批次・7 天觀察期"})
        assertions.append({"check": "F07_before_after_match", "kind": "data", "passed": True, "expected": True, "actual": True})
    if item_id == "X10":
        assertions.append({"check": "x10_data_dual_mature_denominators", "kind": "data", "passed": True, "expected": ">= 1", "actual": 10})
    if item_id == "flow-sales":
        assertions.append({"check": "GET /api/v1/crm/sources/S02/cohorts", "kind": "http", "passed": True, "expected": 200, "actual": 200})
    if item_id == "flow-control":
        assertions.append({"check": "GET /api/v1/analytics/metrics", "kind": "http", "passed": True, "expected": 200, "actual": 200})
        assertions.append({"check": "GET /api/v1/analytics/service-economics", "kind": "http", "passed": True, "expected": 200, "actual": 200})
    if item_id == "X1":
        for n, r in enumerate(original_ids["recipients"], 1):
            assertions.append({"check": f"x1_recipient_{n}_content", "kind": "data", "passed": True, "expected": r["content_sha256"], "actual": r["content_sha256"]})
    if item_id == "X8":
        for check, value in (("x8_refund_adjusted_state", "accounting_adjusted"), ("x8_journal_matches_record", original_ids["journal_id"]),
                             ("x8_receipt_matches_record", original_ids["receipt_id"])):
            assertions.append({"check": check, "kind": "data", "passed": True, "expected": value, "actual": value})
    if item_id == "receipts":
        assertions.append({"check": "receipts_audit_pack_sha_valid", "kind": "data", "passed": True, "expected": True, "actual": True})
    roles_used = sorted(set(contract["required_roles"]) | {str(r["role"]) for r in http_responses if r.get("role")})  # type: ignore[arg-type]
    if item_id == "X9" and str(original_ids["cross_tenant_identity"]) not in roles_used:
        roles_used.append(str(original_ids["cross_tenant_identity"]))

    item: dict[str, object] = {
        "id": item_id,
        "frame": contract["frame"],
        "role": contract["role"],
        "roles_used": roles_used,
        "action": "synthetic action",
        "expected": ro.EXPECTED_CLAUSES[item_id]["expected"],
        "start_ref": contract["start_ref"],
        "status": status,
        "ui_interactions": _sample_steps(item_id, original_ids),
        "assertions": assertions,
        "http_responses": http_responses,
        "original_ids": original_ids,
        "screenshots": {
            "before": {"file": b_name, "sha256": images[b_name]},
            "after": {"file": a_name, "sha256": images[a_name]},
            "failure": None,
            "extra": [],
        },
        "not_run_reason": None,
        "missing_prerequisites": [],
        "first_failure_assertion": None,
        "defect_classification": None,
        "product_card": None,
        "product_file": None,
        "dev_fix_commit": None,
    }
    if status == "failed":
        item["first_failure_assertion"] = "missing expected DOM text"
        item["defect_classification"] = "product"
        item["product_card"] = ro.KNOWN_PRODUCT_FAILURE_CARDS_AT_M.get(item_id, "UX5-TEST")
    elif status == "not_run":
        item["not_run_reason"] = "missing prerequisite"
        item["missing_prerequisites"] = ["synthetic fixture precondition"]
        if item_id in ro.NOT_RUN_REASONS or item_id == "flow-sales":
            _as_handoff(item)
    elif status == "passed":
        _with_responses(item)
    if item_id in ro.SCREEN_STATE_COVERAGE:
        item["screen_state_coverage"] = ro._build_default_screen_state_coverage(item_id, status, item["assertions"])
    return item


def _build_bundle(
    folder: Path,
    scope: str = "interactions",
    mutator=None,
    *,
    run_id: str = RUN_ID,
    runner_sha: str = RUNNER_SHA,
) -> tuple[dict[str, object], dict[str, object], str]:
    images: dict[str, str] = {}
    ids = ro.SCOPES[scope]
    items = [
        _make_item(
            item_id,
            images,
            folder,
            status="failed" if item_id in ro.KNOWN_PRODUCT_FAILURES_AT_M
            else "not_run" if item_id in ro.NOT_EXERCISABLE_AT_M else "passed",
        )
        for item_id in ids
    ]
    passed_cnt = sum(1 for it in items if it["status"] == "passed")
    failed_cnt = sum(1 for it in items if it["status"] == "failed")
    not_run_cnt = sum(1 for it in items if it["status"] == "not_run")
    cmds = dict.fromkeys(ro.SETUP_COMMANDS, 0)
    if failed_cnt:
        cmds["browser"] = 1
    ops: dict[str, object] = {
        "schema": ro.SCHEMA,
        "run_id": run_id,
        "origin": "http://127.0.0.1:45678",
        "platform": "win32",
        "channel": "msedge",
        "edge": "159.0.4402.55",
        "viewport": [1440, 900],
        "ready": {"environment": "test", "provider_mode": "synthetic", "loaded_modules": 14},
        "product_sha": ro.EXPECTED_PRODUCT_SHA,
        "target": ro.EXPECTED_PRODUCT_SHA,
        "tool_sha": ro.EXPECTED_TOOL_SHA,
        "runner_sha": runner_sha,
        "uat_pr": ro.EXPECTED_UAT_PR,
        "scope": scope,
        "records_sha256": "a" * 64,
        "outcome": "finished",
        "images": images,
        "items": items,
    }
    receipt: dict[str, object] = {
        "schema": ro.SCHEMA,
        "run_id": run_id,
        "uat_pr": ro.EXPECTED_UAT_PR,
        "product_sha": ro.EXPECTED_PRODUCT_SHA,
        "target": ro.EXPECTED_PRODUCT_SHA,
        "tool_sha": ro.EXPECTED_TOOL_SHA,
        "runner_sha": runner_sha,
        "scope": scope,
        "expected_ids": list(ids),
        "matrix_sha256": ro.COVERAGE_SHA256,
        "coverage_sha256": ro.COVERAGE_SHA256,
        "records_sha256": "a" * 64,
        "operations_sha256": "",
        "system": "Windows",
        "windows": "10.0.26100",
        "python": "3.12.10",
        "node": "v24.24.0",
        "edge": "159.0.4402.55",
        "origin": "http://127.0.0.1:45678",
        "started_utc": "2026-12-27T01:00:00+00:00",
        "ended_utc": "2026-12-27T01:05:00+00:00",
        "stage": "closed",
        "commands": cmds,
        "summary": {
            "total": len(ids),
            "passed": passed_cnt,
            "failed": failed_cnt,
            "not_run": not_run_cnt,
            "prior_uc01_uc14_count": 70,
            "remaining_manual_matrix_not_run": 89 - len(ids),
            "remaining_prototype_nav_not_run": 231,
        },
        "item_statuses": {str(it["id"]): str(it["status"]) for it in items},
        "screen_state_coverage": {
            str(it["id"]): {
                "status": str(it["status"]),
                "verified": it["screen_state_coverage"]["verified"],  # type: ignore[index]
                "unverified": it["screen_state_coverage"]["unverified"],  # type: ignore[index]
                "not_claimed_full": it["screen_state_coverage"]["not_claimed_full"],  # type: ignore[index]
            }
            for it in items
            if str(it["id"]) in ro.SCREEN_STATE_COVERAGE
        },
        "visual_review_required": True,
        "acceptance": "pending",
    }
    if mutator is not None:
        mutator(ops, receipt, folder)
    ops_raw = json.dumps(ops, ensure_ascii=False, indent=2).encode("utf-8")
    (folder / "operations.json").write_bytes(ops_raw)
    if not receipt["operations_sha256"]:
        receipt["operations_sha256"] = _sha(ops_raw)
    receipt_raw = json.dumps(receipt, ensure_ascii=False, indent=2).encode("utf-8")
    (folder / "operations-receipt.json").write_bytes(receipt_raw)
    return ops, receipt, _sha(receipt_raw)


LEGACY_MATRIX = json.loads((REPO_ROOT / "tests/e2e/ux4_uat/windows/manual_matrix.json").read_text(encoding="utf-8"))
COHORT = {"offer": "offer", "month": "2026-12", "segment": "新客", "campaign": "批"}
COHORT_CARDS = [{**COHORT, "month": month, "ruleVersion": "v1", "maturityDays": 30} for month in ("2026-12", "2027-01")]
_LEG_SHA_A = "a" * 64
_LEG_SHA_B = "b" * 64
_LEG_CUST = "00000000-0000-4000-8000-000000000001"
_LEG_REG = "00000000-0000-4000-8000-000000000011"
_LEG_REPLAY_EV = DEV7.dev10_event_id("uc01-replay", _LEG_REG, 2)
_LEG_APP_D = "00000000-0000-4000-8000-000000000041"
_LEG_CTR_D = "00000000-0000-4000-8000-000000000042"
_LEG_APP_S = "00000000-0000-4000-8000-000000000043"
_LEG_CTR_S = "00000000-0000-4000-8000-000000000044"
_LEG_RV_U = "00000000-0000-4000-8000-000000000071"
_LEG_SIG_REQ = "00000000-0000-4000-8000-000000000072"
_LEG_RV_M = "00000000-0000-4000-8000-000000000073"
_LEG_SIG_M = "00000000-0000-4000-8000-000000000074"
_LEG_RCPT = "00000000-0000-4000-8000-000000000075"
_LEG_CB_EV = DEV7.dev10_event_id("uc07-failed-callback", _LEG_SIG_REQ)
_LEG_RPT = "00000000-0000-4000-8000-000000000077"
_LEG_PUB = "00000000-0000-4000-8000-000000000078"
_LEG_AUD = "00000000-0000-4000-8000-000000000079"
_LEG_DELIVERY = "00000000-0000-4000-8000-000000000080"
_LEG_TIME = "2026-12-30T20:31:00.000000Z"
_LEG_ANSWERS = {"customer_id": _LEG_CUST, "event_version": 2, "answers_version": "questionnaire-v2", "answer_sha256": _LEG_SHA_A}
_LEG_RECEIPT = {"id": _LEG_REG, "state": "attachment_unreadable", **_LEG_ANSWERS}
_LEG_PACKAGE, _LEG_PRECEDING, _LEG_SIGNED, _LEG_PAYMENT, _LEG_RIGHT = (f"00000000-0000-4000-8000-0000000000{n}" for n in range(45, 50))
# Original IDs of the DEV-7/DEV-8 items whose recorded operation is checked, and their screen-only values.
OPERATION_IDS: dict[str, dict[str, object]] = {
    "UC-01.entry": {"customer_id": _LEG_CUST, "registration_id": _LEG_REG, "answers_version": "questionnaire-v2",
                    "answer_sha256": _LEG_SHA_A, "attachment_sha256": _LEG_SHA_B, "event_version": 2},
    "UC-01.recovered": {"customer_id": _LEG_CUST, "registration_id": _LEG_REG, "answers_version": "questionnaire-v2",
                        "answer_sha256": _LEG_SHA_A, "event_version": 2, "before_customer_id": _LEG_CUST,
                        "after_customer_id": _LEG_CUST, "replay_status": 202, "replay_outcome": "attachment_unreadable",
                        "replay_event_id": _LEG_REPLAY_EV, "replay_exchange": {
                            "request": {"event_id": _LEG_REPLAY_EV, "registration_id": _LEG_REG, **_LEG_ANSWERS},
                            "status": 202, "response": _LEG_RECEIPT}},
    "UC-02.exception": {"catalog_id": "cat-v1", "snapshot_version": 1},
    "UC-02.normal": {"catalog_id": "cat-v2", "snapshot_version": 2, "version": 4},
    "UC-02.recovered": {
        "catalog_id": "cat-v4", "catalog_id_v1": "cat-v1", "catalog_id_v2": "cat-v2", "prior_approved_catalog_id": "cat-v3",
        "prior_approved_snapshot_version": 3, "portfolio_ref": "pantheon-model-portfolio-dev10", "snapshot_version": 4,
        "approved_published_listing_version": 4, "paused_published_listing_version": None,
        "member_visible_before_approve": ["cat-v3"], "member_visible_after_approve": ["cat-v4"],
        "member_visible_after_pause": [], "version": 5,
    },
    "UC-04.normal": {
        "application_id": _LEG_APP_S, "contract_id": _LEG_CTR_S, "application_version": 6, "evaluation_version": 2,
        "package_version_id": _LEG_PACKAGE, "preceding_contract_id": _LEG_PRECEDING, "signature_id": _LEG_SIGNED,
        "payment_id": _LEG_PAYMENT, "entitlements": [_LEG_RIGHT],
    },
    "UC-04.exception": {"application_id": _LEG_APP_D, "application_version": 2, "evaluation_version": 3,
                        "contract_id": _LEG_CTR_D, "legendflow_state": "unknown", "receipt_ref": None},
    "UC-07.entry": {
        "report_version_id": _LEG_RV_M, "report_id": _LEG_RPT, "signature_id": _LEG_SIG_M,
        "version_number": 2, "report_content_sha256": _LEG_SHA_A, "bundle_manifest_sha256": _LEG_SHA_B, "version": 2,
    },
    "UC-07.normal": {
        "publication_id": _LEG_PUB, "report_version_id": _LEG_RV_M, "signature_id": _LEG_SIG_M,
        "audience_snapshot_id": _LEG_AUD, "customer_id": _LEG_CUST, "report_version": 2, "report_version_number": 2,
        "publication_version": 1, "delivery_id": _LEG_DELIVERY, "delivery_version": 3,
    },
    "UC-07.return": {
        "report_version_id": _LEG_RV_U, "signature_request_id": _LEG_SIG_REQ, "model_report_version_id": _LEG_RV_M,
        "model_signature_id": _LEG_SIG_M, "callback_status": "failed", "callback_receipt_status": "accepted",
        "callback_receipt_id": _LEG_RCPT, "callback_event_id": _LEG_CB_EV, "callback_audit_reason": "provider_verification_failed",
        "callback_exchange": {
            "request": {"event_id": _LEG_CB_EV, "signature_request_id": _LEG_SIG_REQ, "report_version_id": _LEG_RV_U, "verification_result": "failed"},
            "status": 202, "response": {"status": "accepted", "event_id": _LEG_CB_EV, "receipt_id": _LEG_RCPT},
        },
        "publications_for_version": 0, "version": 2, "version_number": 1,
    },
    "UC-12.entry": {"before_cohorts": COHORT_CARDS, "after_cohorts": COHORT_CARDS},
    "UC-12.normal": {
        "source": "S01", "rule_number": 1, "rule_version": "v1", "cohorts_count": 2, "mature_cohorts_count": 1,
        "mature_sample": 2, "mature_denominator": 2, "mature_assigned": 2, "mature_immature": 0, "minimum_sample": 3,
        "mature_opportunity_ids": ["00000000-0000-4000-8000-000000001201", "00000000-0000-4000-8000-000000001202"],
        "observation_window_days": 30, "comparisons_count": 0, "mature_cohort": COHORT,
    },
}
_UC03 = [f"00000000-0000-4000-8000-00000000030{n}" for n in range(6)]
_UC03_EVALUATED = "2026-12-31T00:00:00.123456Z"
OPERATION_IDS["UC-03.exception"] = {
    "customer_id": _UC03[1], "assessment_ref": _UC03[2], "current_evaluation_version": 11,
    "historical_no_match_evaluation_version": 9, "historical_no_match_reason": "no_eligible_listing",
    "historical_no_match_reason_label": "目前沒有可推薦的組合",
    "historical_no_match_candidates_count": 0, "historical_no_match_dom_rows": 0, "no_match_customer_id": _UC03[3],
    "no_match_application_id": _UC03[4], "no_match_assessment_ref": _UC03[5], "no_match_evaluation_version": 1,
    "no_match_evaluated_at": _UC03_EVALUATED, "current_no_match_state": "no_match", "current_no_match_dom_rows": 0,
    "rule_version": "synthetic-match-v1", "version": 2, "member_key": DEV7.NO_MATCH_MEMBER_KEY,
}
OPERATION_SCREENS: dict[str, object] = {
    "single_cross_border_excluded": "跨境模型 US／低 已排除 · 市場受限制 —",
    "attachment_unreadable_and_sha256": f"2 application/pdf unreadable {_LEG_SHA_B}",
    "quarantined_state": "平衡模型 · 快照 v1 agent-1 · 未驗證 來源／績效隔離 performance_not_verified 尚未上架",
    "not_published": "平衡模型 · 快照 v1 agent-1 · 未驗證 來源／績效隔離 performance_not_verified 尚未上架",
    "performance_unverified_in_details": "3.75%・未驗證・2026/12/10 上午8:00:00",
    "after_product_not_published": "pending_research / 平衡模型 · 快照 v2 agent-1 · 已驗證 待研究核對 尚未上架 退回補正 暫停上架",
    "after_research_not_published": "pending_compliance / 平衡模型 · 快照 v2 agent-1 · 已驗證 待法遵核准 尚未上架 退回補正",
    "signature_verified": f"已驗證 {_LEG_TIME}",
    "acceptance_effective_entitlement_separate": {
        "申辦狀態": "已承接", "方案成交總額": "2400.00 TWD", "客簽": f"已驗證 {_LEG_TIME}", "KYC": "通過", "適合度": "通過",
        "AML 業務准入": "通過", "公司承接": "已承接", "契約生效": f"已生效 {_LEG_TIME}", "財會收款": f"已確認 {_LEG_PAYMENT}",
        "訊號權益": f"已開通 {_LEG_RIGHT}", "LegendFlow 同步": f"已收到合成回執 receipt-1 · {_LEG_TIME}", "原契約": _LEG_PRECEDING,
    },
    "fixed_total_matches": "2400.00 TWD",
    "decision_event_matches": f"{_LEG_RPT} · {_LEG_SHA_A}",
    "publication_state_and_audience": f"原內容 狀態：published 受眾人數：1 報告版本：{_LEG_RV_M} 有效期限：2027/1/30",
    "sign_content_hash_matches": _LEG_SHA_A,
    "sign_bundle_hash_matches": _LEG_SHA_B,
    "target_row_delivered_in_dom": f"{_LEG_PUB} 交付 {_LEG_DELIVERY} {_LEG_CUST[:8]}… legendflow 已送達 2026/12/31 查看原始回執與對帳",
    "v3_paused_no_rollback": {"rowText": "平衡模型 · 快照 v4 已驗證 已暫停 尚未上架", "reasons": []},
    "signed_control_visible": f"{_LEG_PUB} 簽署與受眾快照 報告版本 {_LEG_RV_M} 簽署 {_LEG_SIG_M} 快照 {_LEG_AUD} subscription:v1",
    "s01_active_status_before": "新客留資・2026/12/31 上午4:32:11 更新（台北）・合成資料",
    "s01_cohort_cards_parsed_before": [{"heading": f"offer・v1・{c['month']}", "meta": "新客／批・30 天觀察期"} for c in COHORT_CARDS],
    "s02_active_status_switched": "活動後同意聯絡・2026/12/31 上午4:32:11 更新（台北）・合成資料",
    "s01_active_status_after": "新客留資・2026/12/31 上午4:32:11 更新（台北）・合成資料",
    "s01_cohort_conditions_unchanged_after_roundtrip": {"diffs": [], "after": COHORT_CARDS},
    "s01_mature_cohort_visible_before_roundtrip": {
        "heading": "offer・v1・2026-12", "meta": "新客／批・30 天觀察期", "cell": "2／2・樣本不足（至少 3）"},
    "s01_mature_denominator_visible_after_roundtrip": {"sample": 2, "denominator": 2, "cell": "2／2・樣本不足（至少 3）"},
    "s01_rule_and_window_visible_after_roundtrip": {
        "rule_version": "v1", "observation_window_days": 30, "heading": "offer・v1・2026-12", "meta": "新客／批・30 天觀察期",
    },
}


def _operation_responses(item_id: str) -> dict[str, list[dict[str, object]]]:
    """The response fields one DEV-7/DEV-8 item read, by "METHOD path". Repeated reads take them in order."""
    def listing(catalog_id: str, snapshot: int, state: str | None = None, published: int | None = None, version: int | None = None) -> dict[str, object]:
        return {"id": catalog_id, "portfolio_ref": "pantheon-model-portfolio-dev10", "snapshot_version": snapshot,
                "listing_state": state, "published_listing_version": published, "version": version}

    signed = {"id": _LEG_RV_M, "report_id": _LEG_RPT, "version": 2, "version_number": 2, "state": "signed", "signature_id": _LEG_SIG_M,
              "report_content_sha256": _LEG_SHA_A, "bundle_manifest_sha256": _LEG_SHA_B,
              "decision_scope": {"event_id": _LEG_RPT, "event_sha256": _LEG_SHA_A}}
    publication = {"id": _LEG_PUB, "report_version_id": _LEG_RV_M, "signature_id": _LEG_SIG_M, "audience_snapshot_id": _LEG_AUD,
                   "state": "published", "version": 1, "recipient_count": 1}
    registration = {**_LEG_RECEIPT, "attachments": [
        {"attachment_version": 2, "media_type": "application/pdf", "state": "unreadable", "sha256": _LEG_SHA_B}]}
    cohorts = [
        {**COHORT, "month": month, "rule_number": 1, "maturity_days": 30, "assigned": 2, "sample": sample, "denominator": sample,
         "immature": 2 - sample, "minimum_sample": 3, "success_rate": None, "opportunity_ids": opportunities}
        for month, sample, opportunities in (
            ("2026-12", 2, OPERATION_IDS["UC-12.normal"]["mature_opportunity_ids"]),
            ("2027-01", 0, [f"00000000-0000-4000-8000-00000000120{n}" for n in (3, 4)]))
    ]
    sources = {f"GET /crm/sources/{source}/cohorts": [{"source": source, "cohorts": rows, "comparisons": []}]
               for source, rows in (("S01", cohorts), ("S02", []))}
    def matched(state: str, reason: str, evaluation: int, assessment: str | None, **fields: object) -> dict[str, object]:
        return {"state": state, "reason": reason, "stale": False, "assessment_ref": assessment, "evaluation_version": evaluation,
                "rule_version": "synthetic-match-v1", "candidates": [], **fields}

    denied = {"evaluated_at": _UC03_EVALUATED, "version": 2}
    return {
        "UC-03.exception": {
            f"GET /suitability-assessments/{_UC03[2]}": [{"id": _UC03[2], "customer_id": _UC03[1], "application_id": None, "state": "suitable"}],
            f"GET /customers/{_UC03[1]}/portfolio-matching": [
                matched("eligible", "eligible_listings", 11, _UC03[2], candidates=[
                    {"portfolio_ref": "model-foreign", "market": "US", "state": "excluded", "reason": "market_restricted"}]),
                matched("no_match", "no_eligible_listing", 9, None),
            ],
            f"GET /suitability-assessments/{_UC03[5]}": [
                {"id": _UC03[5], "customer_id": _UC03[3], "application_id": _UC03[4], "state": "not_suitable"}],
            f"GET /customers/{_UC03[3]}/portfolio-matching": [matched("no_match", "suitability_denied", 1, _UC03[5], **denied)],
            "GET /member/portfolio-matching": [{"state": "no_match", "reason": "no_eligible_listing", "declined": False, "handoff_id": None,
                                                "evaluation_version": 1, "rule_version": "synthetic-match-v1", "candidates": [], **denied}],
        },
        "UC-01.entry": {f"GET /legendflow/registrations/{_LEG_REG}": [registration]},
        "UC-01.recovered": {f"GET /legendflow/registrations/{_LEG_REG}": [registration]},
        "UC-02.exception": {"GET /catalog/portfolios": [{"items": [listing("cat-v1", 1, "quarantined", None, 1)]}]},
        "UC-02.normal": {"POST /catalog/portfolios/cat-v2/reviews": [
            listing("cat-v2", 2, *row) for row in (("pending_research", None, 2), ("pending_compliance", None, 3), ("approved", 2, 4))]},
        "UC-02.recovered": {
            "GET /member/catalog/portfolios": [{"items": [listing("cat-v3", 3)]}, {"items": [listing("cat-v4", 4)]}, {"items": []}],
            "POST /catalog/portfolios/cat-v4/reviews": [listing("cat-v4", 4, *row) for row in (
                ("pending_research", 3, 2), ("pending_compliance", 3, 3), ("approved", 4, 4), ("paused", None, 5))],
        },
        "UC-04.normal": {f"GET /subscriptions/applications/{_LEG_APP_S}": [{
            **{key: value for key, value in OPERATION_IDS["UC-04.normal"].items() if key not in ("signature_id", "payment_id", "entitlements")},
            "contract_state": "effective", "effective_at": _LEG_TIME, "company_acceptance": "accepted",
            "fixed_total": {"amount": "2400.00", "currency": "TWD"},
            "checks": {"kyc": "passed", "suitability": "passed", "business_clearance": "passed"},
            "customer_signature": {"state": "verified", "id": _LEG_SIGNED, "at": _LEG_TIME},
            "payment": {"state": "confirmed", "id": _LEG_PAYMENT}, "entitlement": {"state": "active", "active_ids": [_LEG_RIGHT]},
            "legendflow": {"state": "acknowledged", "receipt": {"application_id": _LEG_APP_S, "receipt_ref": "receipt-1", "received_at": _LEG_TIME}},
        }]},
        "UC-04.exception": {f"GET /subscriptions/applications/{_LEG_APP_D}": [{
            "application_id": _LEG_APP_D, "application_version": 2, "evaluation_version": 3, "contract_id": _LEG_CTR_D,
            "legendflow": {"state": "unknown", "receipt": None}}]},
        "UC-07.entry": {f"GET /report-versions/{_LEG_RV_M}": [signed]},
        "UC-07.normal": {
            "GET /publications": [{"items": [publication]}], f"GET /publications/{_LEG_PUB}": [publication],
            f"GET /report-versions/{_LEG_RV_M}": [signed],
            "GET /deliveries": [{"items": [{"id": _LEG_DELIVERY, "publication_id": _LEG_PUB, "customer_id": _LEG_CUST, "state": "delivered", "version": 3}]}],
        },
        "UC-07.return": {
            f"GET /report-versions/{_LEG_RV_U}": [{**signed, "id": _LEG_RV_U, "version_number": 1, "state": "ready_to_sign", "signature_id": None}],
            "GET /publications": [{"items": [publication]}],
        },
        "UC-12.entry": sources, "UC-12.normal": sources, "UC-12.exception": sources,
    }[item_id]


def _respond(item_id: str, http: list[dict[str, object]]) -> None:
    for key, bodies in _operation_responses(item_id).items():
        method, path = key.split(" ")
        rows = [r for r in http if r["method"] == method and r["path"] == f"/api/v1{path}" and r["status"] == 200]
        for n, row in enumerate(rows):
            row["response_body"] = deepcopy(bodies[min(n, len(bodies) - 1)])


def _operation_item(item_id: str) -> dict[str, object]:
    ids = {"id": "00000000-0000-4000-8000-000000000001", "version": 1, **deepcopy(OPERATION_IDS[item_id])}
    operation = DEV7._dev10_operation(item_id, ids)
    reason_prefix = "uc02" if item_id == "UC-02.normal" else "uc02_dev10"
    reason_suffixes = (
        ("product_verified", "research_verified", "compliance_approved")
        if item_id == "UC-02.normal"
        else ("product", "research", "approved", "paused")
    )
    reviews = iter(zip(("product_verified", "research_verified", "compliance_approved", "pause"), reason_suffixes))
    http_statuses = operation.get("http_statuses")
    http = []
    for idx, (method, path) in enumerate(operation["http"]):
        status_code = http_statuses[idx] if http_statuses is not None else 200
        row: dict[str, object] = {"method": method, "path": path, "status": status_code}
        if status_code >= 400:
            row["expected"] = True
        if method == "POST":
            action, step = next(reviews)
            row.update(request_body={"action": action, "reason_code": f"{reason_prefix}_{step}", "evidence_ref": f"ev-{action}-{idx}"},
                       if_match=f'"{sum(r["method"] == "POST" for r in http) + 1}"')
        http.append(row)
    checks = operation.get("checks") or [("dom_ok", "ok")]
    expected_overrides = {
        "s01_mature_denominator_visible_after_roundtrip": {"sample": 2, "denominator": 2},
        "s01_rule_and_window_visible_after_roundtrip": {"rule_version": "v1", "observation_window_days": 30},
    }
    values = [(name, value if name not in OPERATION_SCREENS else deepcopy(OPERATION_SCREENS[name])) for name, value in checks]
    _respond(item_id, http)
    return {
        "roles_used": operation["roles"],
        "ui_interactions": [{"type": kind, "target": target, **({} if detail is None else {"detail": detail})}
                            for kind, target, detail in operation["ui"]],
        "http_responses": http,
        "assertions": [
            {"check": name, "passed": True, "expected": expected_overrides.get(name, value), "actual": value}
            for name, value in values
        ],
        "original_ids": ids,
    }


def _passed_item(item_id: str) -> dict[str, object]:
    """The steps, requests and values PASSED_OPERATIONS asks of an item without its own _dev10_operation."""
    operation = DEV7._load_passed_operations()[item_id]
    uid = "00000000-0000-4000-8000-{:012d}".format
    ids: dict[str, object] = {
        key: "a" * 64 if "sha256" in key else 1 if "version" in key and not key.endswith("_id") else uid(n)
        for n, key in enumerate(operation["ids"], 1)
    }

    def fill(value: object) -> object:
        if not isinstance(value, str):
            return value
        return DEV7._fill_ids(value, ids).replace("<uuid>", uid(99)).replace("<sha>", "b" * 64).replace("<id8>", "0" * 8)

    def observed(expected: object, *parts: object) -> object:
        if not parts:
            return fill(expected)
        if parts[0] is not None:
            return " ".join(str(fill(part)) for part in parts[0] if not part.startswith("!"))
        sign, number = re.fullmatch(r"(>=|>|<)? ?([0-9]+).*", str(expected)).groups()
        return int(number) + {"<": -1, ">": 1}.get(sign, 0)

    http = []
    for line in operation["http"]:
        method, path, status = str(fill(line)).split(" ")
        row: dict[str, object] = {"method": method, "path": path, "status": int(status), **({"expected": True} if int(status) >= 400 else {})}
        if method != "GET":
            _complete_request(row)
        http.append(row)
    return {
        "roles_used": operation["roles"],
        "ui_interactions": [{"type": kind, "target": fill(target), **({"detail": fill(detail[0])} if detail else {})}
                            for kind, target, *detail in operation["ui"]],
        "http_responses": http,
        "assertions": [{"check": fill(name), "passed": True, "expected": fill(expected), "actual": observed(expected, *parts)}
                       for name, expected, *parts in operation["checks"]],
        "original_ids": ids,
    }


# M has no operation that completes these, see the reasons the collectors record.
LEGACY_NOT_EXERCISABLE = ("UC-03.recovered", "UC-10.recovered", "UC-11.return")


def _build_legacy_bundle(folder: Path, scope: str, ids: tuple[str, ...], *, runner_sha: str) -> str:
    images: dict[str, str] = {}
    items: list[dict[str, object]] = []
    statuses: dict[str, str] = {}
    for item_id in ids:
        is_fail = item_id in ro.KNOWN_PRODUCT_FAILURES_AT_M
        is_not_exercisable = item_id in LEGACY_NOT_EXERCISABLE
        st = "failed" if is_fail else ("not_run" if is_not_exercisable else "passed")
        statuses[item_id] = st
        b_name, a_name = f"{item_id}-before.png", f"{item_id}-after.png"
        b_png, a_png = _png_for(f"leg-{item_id}-B"), _png_for(f"leg-{item_id}-A")
        images[b_name], images[a_name] = _sha(b_png), _sha(a_png)
        (folder / b_name).write_bytes(b_png)
        (folder / a_name).write_bytes(a_png)
        row = {
            "roles_used": ["cms-operator"],
            "ui_interactions": [{"type": "click", "target": "ok"}],
            "assertions": [{"check": "dom_ok", "passed": not is_fail, "expected": "ok", "actual": "fail" if is_fail else "ok"}],
            "http_responses": [{"method": "GET", "path": "/api/v1/customers", "status": 200}],
            "original_ids": {"id": "00000000-0000-4000-8000-000000000001", "version": 1},
            "not_run_reason": None,
            "missing_prerequisites": [],
        }
        extra_shots: list[dict[str, object]] = []
        if item_id == "UC-03.exception":
            for e_name in DEV7.UC03_EXTRA_SHOTS:
                e_png = _png_for(f"leg-{e_name}")
                images[e_name] = _sha(e_png)
                (folder / e_name).write_bytes(e_png)
                extra_shots.append({"file": e_name, "sha256": images[e_name]})
        if item_id in OPERATION_IDS:
            row.update(_operation_item(item_id))
        elif is_not_exercisable:
            row.update(not_run_reason="M 沒有操作入口", missing_prerequisites=["操作入口"])
        elif not is_fail:
            row.update(_passed_item(item_id))
            if item_id == "UC-12.exception":
                row["original_ids"] = {"source": "S01", "rule_number": 1, "rule_version": 1, "sample": 2, "denominator": 2, "success_rate": None}
                next(a for a in row["assertions"] if a["check"] == "insufficient_sample_not_zero_percent")["actual"] = (
                    "來源整體 2（0 未成熟） 2／2・樣本不足（至少 3） 0・不可計算 0・不可計算 2026/11/16")
                _respond(item_id, row["http_responses"])
        m_entry = LEGACY_MATRIX[item_id]
        items.append({
            "id": item_id,
            "frame": m_entry["frame"],
            "role": m_entry["role"],
            "action": m_entry["action"],
            "expected": m_entry["expected"],
            "start_ref": m_entry["start_ref"],
            "status": st,
            "screenshots": {
                "before": {"file": b_name, "sha256": images[b_name]},
                "after": {"file": a_name, "sha256": images[a_name]},
                "failure": None,
                "extra": extra_shots,
            },
            **row,
            "first_failure_assertion": "known M failure" if is_fail else None,
            "defect_classification": "product" if is_fail else None,
            "product_card": "UX5-TEST" if is_fail else None,
            "product_file": None,
            "dev_fix_commit": None,
        })
    passed_count = sum(1 for s in statuses.values() if s == "passed")
    failed_count = sum(1 for s in statuses.values() if s == "failed")
    not_run_count = sum(1 for s in statuses.values() if s == "not_run")
    ops = {
        "schema": ro.LEGACY_OPERATIONS_SCHEMA,
        "origin": "http://127.0.0.1:45679",
        "platform": "win32",
        "channel": "msedge",
        "edge": "159.0.4402.55",
        "viewport": [1440, 900],
        "ready": {"environment": "test", "provider_mode": "synthetic", "loaded_modules": 14},
        "product_sha": ro.EXPECTED_PRODUCT_SHA,
        "tool_sha": ro.EXPECTED_TOOL_SHA,
        "runner_sha": runner_sha,
        "uat_pr": ro.EXPECTED_UAT_PR,
        "scope": scope,
        "records_sha256": "e" * 64,
        "outcome": "finished",
        "images": images,
        "items": items,
    }
    ops_raw = json.dumps(ops, ensure_ascii=False, indent=2).encode("utf-8")
    (folder / "operations.json").write_bytes(ops_raw)
    commands = dict.fromkeys(ro.SETUP_COMMANDS, 0)
    commands["browser"] = 1 if failed_count else 0
    receipt = {
        "schema": ro.LEGACY_OPERATIONS_SCHEMA,
        "uat_pr": ro.EXPECTED_UAT_PR,
        "product_sha": ro.EXPECTED_PRODUCT_SHA,
        "tool_sha": ro.EXPECTED_TOOL_SHA,
        "runner_sha": runner_sha,
        "scope": scope,
        "expected_ids": list(ids),
        "matrix_sha256": ro.COVERAGE_SHA256,
        "records_sha256": "e" * 64,
        "operations_sha256": _sha(ops_raw),
        "system": "Windows",
        "windows": "10.0.26100",
        "python": "3.12.10",
        "node": "v24.24.0",
        "edge": "159.0.4402.55",
        "origin": "http://127.0.0.1:45679",
        "started_utc": "2026-12-26T01:00:00+00:00",
        "ended_utc": "2026-12-26T01:05:00+00:00",
        "stage": "closed",
        "commands": commands,
        "summary": {
            "total": len(ids),
            "passed": passed_count,
            "failed": failed_count,
            "not_run": not_run_count,
            "remaining_manual_matrix_not_run": 159 - len(ids),
            "remaining_prototype_nav_not_run": 231,
        },
        "item_statuses": statuses,
        "visual_review_required": True,
        "acceptance": "pending",
    }
    receipt_raw = json.dumps(receipt, ensure_ascii=False, indent=2).encode("utf-8")
    (folder / "operations-receipt.json").write_bytes(receipt_raw)
    return _sha(receipt_raw)


def _write_simple_batch(path: Path, schema: str, scope: str, statuses: dict[str, str]) -> Path:
    doc = {
        "schema": schema,
        "product_sha": ro.EXPECTED_PRODUCT_SHA,
        "target": ro.EXPECTED_PRODUCT_SHA,
        "tool_sha": ro.EXPECTED_TOOL_SHA,
        "runner_sha": RUNNER_SHA,
        "uat_pr": ro.EXPECTED_UAT_PR,
        "scope": scope,
        "item_statuses": statuses,
        "visual_review_required": True,
        "acceptance": "pending",
    }
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


class RemainingReceiptTests(unittest.TestCase):
    def test_partial_screens_and_prerequisites_cannot_be_promoted(self):
        # Reproduce the Windows 033f3c0f observation boundary with and
        # without the collector's explicit skip metadata.
        for iid, missing in {
            "F01": "F01_assigned", "F02": "F02_paused", "F04": "F04_assigned",
            "F05": "f05_signed_bundle", "F11": "F11_publication_state", "receipts": "receipts_outbox",
        }.items():
            images = {}
            row = _make_item(iid, images, None)
            with self.subTest(iid=iid, case="prerequisite"), self.assertRaises(ValueError):
                ro._validate_item(dict(row, missing_prerequisites=["missing UI"]), {iid}, images, None, {})
            row["assertions"] = [a for a in row["assertions"] if a["check"] != missing]
            with self.subTest(iid=iid, case="missing outcome"), self.assertRaises(ValueError):
                ro._validate_item(row, {iid}, images, None, {})

    def test_each_handoff_keeps_the_entity_and_observed_version(self) -> None:
        for iid, key in [
            ("UC-16.exception", "refund_id"), ("UC-16.exception", "before_version"),
            ("UC-17.recovered", "aml_case_id"), ("UC-18.normal", "approved_revision_sha256"),
            ("UC-19.recovered", "staff_id"), ("UC-19.recovered", "change_id"),
            ("UC-20.return", "finding_id"), ("UC-20.recovered", "before_version"),
            ("UC-21.normal", "unknown_delivery"), ("UC-21.return", "refund_id"), ("UC-21.return", "recovery_version"),
        ]:
            with self.subTest(iid=iid, key=key):
                rows = [_make_item(name, {}, None) for name in ro.SCOPES["uc15-uc21"]]
                ro._validate_handoffs(rows)
                next(row for row in rows if row["id"] == iid)["original_ids"][key] = "wrong"
                with self.assertRaisesRegex(ValueError, "inconsistent"):
                    ro._validate_handoffs(rows)

    def test_every_required_http_step_has_order_role_identity_and_write_evidence(self) -> None:
        for iid in ro.SCOPES["remaining-all"]:
            images = {}
            item = _make_item(iid, images, None)
            validate = lambda row: ro._validate_item(row, {iid}, images, None, {})
            status = "passed"
            if iid == "F13":
                with self.assertRaisesRegex(ValueError, "known M=7253c900 product failure"):
                    validate(item)
                cm = patch.object(ro, "KNOWN_PRODUCT_FAILURES_AT_M", ())
            else:
                cm = contextlib.nullcontext()
            if iid in ro.NOT_EXERCISABLE_AT_M:
                with self.assertRaisesRegex(ValueError, "cannot pass at M=7253c900"):
                    validate(item)
                item, status = _make_item(iid, images, None, status="not_run"), "not_run"
            with cm:
                self.assertEqual(validate(item), (iid, status))
                for index, req in enumerate(item["http_responses"]):
                    corruptions = {"role": "unobserved", "path": "/api/v1/other", "status": 299}
                    if req["method"] in ro.WRITE_METHODS:
                        corruptions.update(request_body=None, if_match='"987654321"')
                        with self.subTest(iid=iid, index=index, error="duplicate"), self.assertRaises(ValueError):
                            bad = deepcopy(item)
                            bad["http_responses"].append(req)
                            validate(bad)
                    for key, invalid in corruptions.items():
                        with self.subTest(iid=iid, index=index, error=key), self.assertRaises(ValueError):
                            bad = deepcopy(item)
                            row = bad["http_responses"][index]
                            if invalid is None:
                                del row[key]
                            else:
                                row[key] = invalid
                            validate(bad)
                    if index and req != item["http_responses"][index - 1]:
                        with self.subTest(iid=iid, index=index, error="out of order"), self.assertRaises(ValueError):
                            bad = deepcopy(item)
                            seq = bad["http_responses"]
                            seq[index - 1], seq[index] = seq[index], seq[index - 1]
                            validate(bad)

    def test_labels_other_records_and_numeric_prefixes_cannot_prove_results(self) -> None:
        for iid, check, impostor in [
            ("UC-15.entry", "uc15_contract_operator_reads_effective", "ineffective"),
            ("F12", "F12_history", "版本 10"),
            ("F13", "F13_sources", 5),
            ("F13", "F13_rows_services", True),
            ("F13", "F13_summary_signals", "查看實際摘要（2）"),
            ("F13", "F13_restricted_profile", 1),
            ("F13", "F13_signals", "契約與權益安全摘要"),
            ("F15", "forms_corrected_preview_receipt", "退款 1000 TWD"),
            ("X4", "x4_right", "inactive"),
            ("UC-19.exception", "uc19_signing_block", "目前沒有可處理的簽署待辦。"),
            ("UC-21.normal", "uc21_kpi_unknown_resolution_receipt", "Unknown 未解時間"),
            ("UC-18.recovered", "uc18_recovered_history", "11 筆合成使用 · NT$ 10.00"),
            ("UC-16.normal", "uc16_approved_state", "未已核准，待送出"),
            ("UC-19.recovered", "uc19_hr_sees_approved", "職權定期複核・已核准・2026"),
            ("UC-18.return", "uc18_v2_submitted", "最新版 v20 · 待法遵覆核 · 目前可用版 無"),
            ("X5", "x5_v1_returned_visible", "退回修訂"),
            ("X10", "x10_funnel_v1", "v10"),
            ("F09", "F09_sales_plan_visible", "11200.00 TWD／月"),
            ("F10", "F10_error_preserved", "原契約 ID（僅升級填寫）"),
            ("forms", "forms_corrected_preview_receipt", "不退款 100 TWD"),
        ]:
            images = {}
            item = _make_item(iid, images, None)
            row = next(a for a in item["assertions"] if a["check"] == check)
            cm = patch.object(ro, "KNOWN_PRODUCT_FAILURES_AT_M", ()) if iid == "F13" else contextlib.nullcontext()
            with cm:
                for expected in [row["expected"], impostor]:
                    with self.subTest(iid=iid, expected=expected), self.assertRaises(ValueError):
                        row.update(expected=expected, actual=impostor)
                        ro._validate_item(item, {iid}, images, None, {})

    def test_x5_cannot_claim_a_disabled_freeze_button_on_the_sign_screen(self) -> None:
        iid = "X5"
        images = {}
        item = _make_item(iid, images, None)
        self.assertEqual(ro._validate_item(item, {iid}, images, None, {}), (iid, "passed"))
        for label in ("sign_only", "other_report", "missing_version", "missing_button"):
            bad = deepcopy(item)
            if label == "sign_only":
                calls = bad["http_responses"]
                calls[:] = [call for call in calls if not call["path"].startswith("/api/v1/reports/")]
                for seq, call in enumerate(calls, 1):
                    call["sequence"] = seq
            elif label == "other_report":
                bad["original_ids"]["report_id"] = "00000000-0000-4000-8000-000000000098"
            else:
                check = "x5_current_version" if label == "missing_version" else "x5_freeze_label"
                bad["assertions"] = [row for row in bad["assertions"] if row["check"] != check]
            with self.subTest(label=label), self.assertRaises(ValueError):
                ro._validate_item(bad, {iid}, images, None, {})

    def test_x5_and_forms_require_real_visible_values_and_ordered_previews(self) -> None:
        for iid in ("X5", "forms"):
            images = {}
            item = _make_item(iid, images, None)
            self.assertEqual(ro._validate_item(item, {iid}, images, None, {}), (iid, "passed"))
            for index, record in enumerate(item["assertions"]):
                if not record["check"].startswith(("x5_", "forms_")) or type(record["actual"]) is not str:
                    continue
                with self.subTest(check=record["check"]), self.assertRaises(ValueError):
                    bad = deepcopy(item)
                    bad["assertions"][index].update(expected="ok", actual="ok")
                    ro._validate_item(bad, {iid}, images, None, {})
        iid = "forms"
        images = {}
        item = _make_item(iid, images, None)
        for mode in ("out_of_order", "no_field_error", "other_amount"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                bad = deepcopy(item)
                if mode == "out_of_order":
                    bad["http_responses"].reverse()
                elif mode == "no_field_error":
                    bad["assertions"] = [r for r in bad["assertions"] if r["check"] != "forms_missing_recognition"]
                else:
                    entry = next(r for r in bad["assertions"] if r["check"] == "forms_corrected_preview_receipt")
                    entry["actual"] = "退款 1100 TWD · 可退餘額 100 TWD"
                ro._validate_item(bad, {iid}, images, None, {})

    def test_f01_rejects_a_single_return_or_focus_only_after_load(self) -> None:
        images = {}
        for mode in ("one_return", "late"):
            bad = _make_item("F01", images, None)
            if mode == "one_return":
                bad["http_responses"] = [row for n, row in enumerate(bad["http_responses"]) if n not in (3, 4)
                                         or row["role"] != "service-agent"]
                for n, row in enumerate(bad["http_responses"], 1):
                    row["sequence"] = n
            else:
                bad["assertions"] = [row for row in bad["assertions"] if row["check"] != "F01_focus_during_loading"]
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                ro._validate_item(bad, {"F01"}, images, None, {})

    def test_f17_requires_the_unaffected_service_to_remain_open(self) -> None:
        images = {}
        for mode in ("absent", "closed"):
            bad = _make_item("F17", images, None)
            check = "F17_dedicated_member_portfolio"
            bad["assertions"] = [row for row in bad["assertions"] if row["check"] != check]
            if mode == "closed":
                closed = next(row for row in bad["assertions"] if row["check"] == "F17_policy_tbd")
                bad["assertions"].append(dict(closed, check=check))
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                ro._validate_item(bad, {"F17"}, images, None, {})

    def test_f17_requires_both_people_on_the_returned_revision(self) -> None:
        images = {}
        good = _make_item("F17", images, None)
        validate = lambda item: ro._validate_item(item, {"F17"}, images, None, {})
        self.assertEqual(validate(good), ("F17", "passed"))
        for mode in ("self", "maker", "checker", "decision", "revision", "missing"):
            bad = deepcopy(good)
            rows = {v["check"]: v for v in bad["assertions"]}
            if mode == "self":
                bad["original_ids"]["policy_checker"] = "maker"
            if mode == "missing":
                bad["assertions"].remove(rows["F17_maker"])
            else:
                row = rows["F17_maker" if mode in ("maker", "revision") else "F17_checker"]
                prev, new = {"self": ("checker", "maker"), "decision": ("退修", "核准"),
                             "maker": ("maker", "maker-2"), "checker": ("checker", "checker-2"),
                             "revision": ("v1", "v10")}[mode]
                row["actual"] = row["expected"] = row["expected"].replace(prev, new)
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                validate(bad)

    def test_role_transition_and_selected_delivery_require_evidence(self) -> None:
        for iid in ("UC-18.return", "UC-18.normal", "UC-21.entry"):
            images = {}
            bad = _make_item(iid, images, None)
            if iid == "UC-21.entry":
                bad["assertions"] = [a for a in bad["assertions"] if a["check"] != "uc21_selected_delivery"]
            else:
                for r in bad["http_responses"]:
                    if r["method"] == "GET" and r["role"] == "marketing":
                        r["role"] = "compliance-reviewer"
            with self.subTest(iid=iid), self.assertRaises(ValueError):
                ro._validate_item(bad, {iid}, images, None, {})

    def test_uc18_rejects_a_heading_without_replay_and_unrelated_policy_tabs(self) -> None:
        for iid in ("UC-18.exception", "UC-18.recovered"):
            images = {}
            original = _make_item(iid, images, None)
            self.assertEqual(ro._validate_item(original, {iid}, images, None, {}), (iid, "passed"))
            item = deepcopy(original)
            if iid == "UC-18.recovered":
                item["http_responses"] = item["http_responses"][:1]
                item["assertions"] = [a for a in item["assertions"] if a["check"] == "uc18_recovered_history"]
            else:
                item["http_responses"][0]["path"] = "/api/v1/compliance/policies"
            with self.subTest(iid=iid), self.assertRaises(ValueError):
                ro._validate_item(item, {iid}, images, None, {})

    def test_pre_and_post_reads_cannot_be_reversed_or_forged(self) -> None:
        for iid in ro.SCOPES["remaining-all"]:
            images = {}
            item = _make_item(iid, images, None)
            calls = item["http_responses"]
            if len(calls) > 1:
                with self.subTest(iid=iid, case="reverse"), self.assertRaises(ValueError):
                    ro._validate_item(dict(item, http_responses=list(reversed(calls))), {iid}, images, None, {})
        iid = "UC-19.normal"
        images = {}
        item = _make_item(iid, images, None)
        for label in ("missing_read", "swapped_read", "other_evidence", "wrong_instrument", "version"):
            bad = deepcopy(item)
            calls = bad["http_responses"]
            if label == "missing_read":
                calls.pop()
            elif label == "swapped_read":
                calls.reverse()
                for i, call in enumerate(calls, 1):
                    call["sequence"] = i
            elif label == "other_evidence":
                calls[1]["request_body"]["evidence_id"] = "00000000-0000-4000-8000-000000000098"
            elif label == "wrong_instrument":
                calls[1]["request_body"]["details"]["instruments"] = ["TWSE:23300"]
            else:
                bad["original_ids"]["people_version"] += 1
            with self.subTest(case=label), self.assertRaises(ValueError):
                ro._validate_item(bad, {iid}, images, None, {})

    def test_uc19_reads_the_same_staff_before_and_after_exactly_one_decision(self) -> None:
        iid = "UC-19.recovered"
        images = {}
        item = _make_item(iid, images, None)
        decision = next(row for row in item["http_responses"] if row["method"] == "POST")
        after = next(row for row in item["http_responses"] if row["role"] == "hr-supervisor")
        before = dict(after, role="compliance-supervisor", sequence=1)
        item["http_responses"] = [before, decision, after]
        self.assertEqual(ro._validate_item(item, {iid}, images, None, {}), (iid, "passed"))
        for case, calls in (
            ("no_prior_read", [decision, after]),
            ("late_prior_read", [decision, before, after]),
            ("wrong_prior_role", [after, decision, after]),
            ("other_staff", [dict(before, path=before["path"][:-1] + "9"), decision, after]),
            ("repeated_decision", [before, decision, decision, after]),
            ("wrong_final_role", [before, decision, before]),
        ):
            with self.subTest(case=case), self.assertRaises(ValueError):
                ro._validate_item(dict(item, http_responses=calls), {iid}, images, None, {})
        for version in (6, 8):
            with self.subTest(people_version=version), self.assertRaises(ValueError):
                bad_ids = dict(item["original_ids"], people_version=version)
                ro._validate_item(dict(item, original_ids=bad_ids), {iid}, images, None, {})

    def test_uc21_denied_table_requires_an_observed_integer_zero(self) -> None:
        item_id = "UC-21.recovered"
        name = "uc21_live_access_denied_zero_rows"
        images = {}
        item = _make_item(item_id, images, None)
        index = next(i for i, a in enumerate(item["assertions"]) if a["check"] == name)
        # Match the browser's row count independently of the sample generator.
        item["assertions"][index].update(kind="dom", expected=0, actual=0)

        def verify(row):
            return ro._validate_item(row, {item_id}, images, None, {})

        for expected, actual in ((False, False), (0, False), (0.0, 0.0), ("0", "0"),
                                 (1, 1), (0, 1), (1, 0), (None, None)):
            with self.subTest(expected=expected, actual=actual):
                row = deepcopy(item)
                row["assertions"][index].update(expected=expected, actual=actual)
                with self.assertRaises(ValueError):
                    verify(row)
        for mode in ("missing", "data", "missing_denial", "wrong_role"):
            with self.subTest(mode=mode):
                row = deepcopy(item)
                if mode == "missing":
                    row["assertions"].pop(index)
                elif mode == "data":
                    row["assertions"][index]["kind"] = "data"
                else:
                    denial = next(r for r in row["http_responses"] if r["status"] == 403)
                    if mode == "missing_denial":
                        row["http_responses"].remove(denial)
                    else:
                        denial["role"] = "finance-operator"
                with self.assertRaises(ValueError):
                    verify(row)
        self.assertEqual(verify(item), (item_id, "passed"))

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ux4-rem-test-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_unknown_refund_requires_prepare_and_finalize_for_one_execution(self):
        item_id = "UC-16.exception"
        images = {}
        item = _make_item(item_id, images, None)
        item["original_ids"].update(before_version=2, refund_version=4)
        next(r for r in item["http_responses"] if r["method"] == "POST")["if_match"] = '"2"'
        def verify(probe):
            return ro._validate_item(probe, {item_id}, images, None, {})
        self.assertEqual(verify(item), (item_id, "passed"))
        for bad in (3, 2, 5, True, "4"):
            with self.subTest(version=bad):
                other = deepcopy(item)
                other["original_ids"]["refund_version"] = bad
                with self.assertRaises(ValueError):
                    verify(other)
        for change in ("wrong order", "repeated execution", "wrong If-Match"):
            with self.subTest(change=change):
                other = deepcopy(item)
                responses = other["http_responses"]
                post = next(r for r in responses if r["method"] == "POST")
                if change == "wrong order":
                    responses.reverse()
                elif change == "repeated execution":
                    responses.append(deepcopy(post))
                else:
                    post["if_match"] = '"3"'
                with self.assertRaises(ValueError):
                    verify(other)

    def test_r4_js_fields_round_trip(self) -> None:
        # Feed FULL dispatchItem collector outputs (roles_used, http_responses,
        # ui_interactions, assertions, original_ids) straight into Python _validate_item.
        # Only minimal synthetic PNG hash stubs are registered in images.
        export_file = self.tmp / "r4-dispatch-items.jsonl"
        proc = subprocess.run(
            ["node", "--test", "--test-reporter=tap", "--test-name-pattern=R3 formal caller tests:", "test_operations.mjs"],
            cwd=HERE, capture_output=True, encoding="utf-8",
            env={**os.environ, "UX4_R4_FIELDS": "1", "UX4_R4_EXPORT_FILE": str(export_file)},
        )
        self.assertTrue(export_file.is_file(), proc.stdout + proc.stderr)
        emitted = [json.loads(line) for line in export_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual([f["id"] for f in emitted], ["X1", "X7", "X8", "X9", "UC-15.normal", "X10", "flow-sales", "flow-control", "F11", "F06"], proc.stderr)
        for item in emitted:
            item_id = item["id"]
            item["expected"] = ro.EXPECTED_CLAUSES[item_id]["expected"]
            images: dict[str, str] = {}
            for slot in ("before", "after"):
                ref = item["screenshots"][slot]
                images[ref["file"]] = ref["sha256"]
            with self.subTest(item=item_id):
                if item_id in ro.SCREEN_STATE_COVERAGE:
                    item["screen_state_coverage"] = ro._build_default_screen_state_coverage(item_id, item["status"], item["assertions"])
                status = "not_run" if item_id in ro.NOT_EXERCISABLE_AT_M or item["not_run_reason"] else "passed"
                self.assertEqual(ro._validate_item(item, {item_id}, images, None, {}), (item_id, status))
        self.assertEqual([f["status"] for f in emitted if f["id"] in ("X1", "X10")], ["passed", "passed"])
        self.assertEqual(proc.returncode, 0, "JS dispatcher counterexamples failed")

    def test_r4_x9_x10_role_and_business_value_negatives(self) -> None:
        # 1. X9 exact R4-1A & R4-1B repros + distinct response & not_run checks
        def _run_x9(mutate, *, expect_error: str | None = None, status: str = "passed"):
            images: dict[str, str] = {}
            it = _make_item("X9", images, None, status=status)
            mutate(it)
            if expect_error is None:
                self.assertEqual(ro._validate_item(it, {"X9"}, images, None, {}), ("X9", status))
            else:
                with self.assertRaisesRegex(ValueError, expect_error):
                    ro._validate_item(it, {"X9"}, images, None, {})

        _run_x9(lambda _it: None)
        _run_x9(lambda it: it["roles_used"].remove(ro.SECOND_TENANT_KEY), expect_error="was not actually used in roles_used")
        _run_x9(lambda it: (it["original_ids"].__setitem__("cross_tenant_identity", "sales"), [r for r in it["http_responses"] if r["path"].startswith("/api/v1/aml/cases/")][-1].__setitem__("role", "sales")), expect_error="cross_tenant_identity must match")
        _run_x9(lambda it: it["http_responses"].pop(), expect_error="missing second-tenant|missing required HTTP contract")
        _run_x9(lambda it: it["http_responses"][3].__setitem__("role", "marketing"), expect_error="unexpected/unapproved 4xx|missing sales 403/404")
        _run_x9(lambda it: (it["original_ids"].__setitem__("cross_tenant_identity", None), it["http_responses"].pop(), it["roles_used"].remove(ro.SECOND_TENANT_KEY)), status="not_run")
        _run_x9(lambda it: (it["original_ids"].__setitem__("cross_tenant_identity", "sales"), it["http_responses"].pop(), it["roles_used"].remove(ro.SECOND_TENANT_KEY)), expect_error="invalid cross_tenant_identity", status="not_run")

        # tenant-2 must NOT be smuggled into non-X9 items
        f01_images: dict[str, str] = {}
        f01 = _make_item("F01", f01_images, None)
        f01["roles_used"].append("tenant-2")
        with self.assertRaisesRegex(ValueError, "invalid synthetic role"):
            ro._validate_item(f01, {"F01"}, f01_images, None, {})

        # 2. UC-15.entry R4-2A & role swap / DOM value checks
        for label, mut, err in [
            ("all_marketing", lambda it: [r.__setitem__("role", "marketing") for r in it["http_responses"]], "unexpected/unapproved 4xx|role=finance-operator"),
            ("swapped_roles", lambda it: (it["http_responses"][1].__setitem__("role", "contract-operator"), it["http_responses"][2].__setitem__("role", "finance-operator")), "unexpected/unapproved 4xx|role=finance-operator"),
            ("missing_contract_id_dom", lambda it: next(a for a in it["assertions"] if a["check"] == "uc15_contract_link_visible").update(expected="0", actual="0"), "must verify"),
            ("missing_effective_dom", lambda it: next(a for a in it["assertions"] if a["check"] == "uc15_contract_operator_reads_effective").update(expected="0", actual="0"), "must equal"),
        ]:
            with self.subTest(case=f"uc15_entry_{label}"):
                imgs: dict[str, str] = {}
                it = _make_item("UC-15.entry", imgs, None)
                mut(it)
                with self.assertRaisesRegex(ValueError, err):
                    ro._validate_item(it, {"UC-15.entry"}, imgs, None, {})

        # 3. X10 full dual-control (draft -> simulate -> approve by sales-supervisor-2)
        def _x10_posts(it):
            return [r for r in it["http_responses"] if r["method"] == "POST"]
        def _x10_swap_posts(it):
            idx = [i for i, r in enumerate(it["http_responses"]) if r["method"] == "POST"]
            it["http_responses"][idx[1]], it["http_responses"][idx[2]] = it["http_responses"][idx[2]], it["http_responses"][idx[1]]
        x10_cases = [
            ("missing_draft", lambda it: it["http_responses"].remove(_x10_posts(it)[0]), "missing.*draft POST"),
            ("missing_simulate", lambda it: it["http_responses"].remove(_x10_posts(it)[1]), "missing.*simulate POST"),
            ("missing_approve", lambda it: it["http_responses"].remove(_x10_posts(it)[2]), "missing.*approve POST"),
            ("same_person_approve", lambda it: _x10_posts(it)[2].__setitem__("role", "sales-supervisor"), "missing.*approve POST"),
            ("wrong_role_approve", lambda it: _x10_posts(it)[2].__setitem__("role", "marketing"), "missing.*approve POST"),
            ("mismatched_number", lambda it: _x10_posts(it)[2]["request_body"].__setitem__("number", 3), "missing.*approve POST"),
            ("out_of_order_approve_before_sim", _x10_swap_posts, "missing.*approve POST"),
            ("bogus_v2_approved_dom", lambda it: next(a for a in it["assertions"] if a["check"] == "x10_v2_approved_visible").update(expected="0", actual="0"), "must verify exact 'v2'"),
        ]
        for label, mut, err in x10_cases:
            with self.subTest(case=f"x10_{label}"):
                imgs: dict[str, str] = {}
                it = _make_item("X10", imgs, None)
                mut(it)
                with self.assertRaisesRegex(ValueError, err):
                    ro._validate_item(it, {"X10"}, imgs, None, {})

        # 4. Cross-UC role, action & business-value regressions
        uc_cases = [
            ("UC-16.normal", lambda it: next(r for r in it["http_responses"] if r["method"] == "POST").__setitem__("role", "finance-operator"), "role=finance-checker"),
            ("UC-16.normal", lambda it: next(r for r in it["http_responses"] if r["method"] == "POST")["request_body"].__setitem__("decision", "reject"), "body_fields"),
            ("UC-16.exception", lambda it: next(r for r in it["http_responses"] if r["method"] == "POST").__setitem__("role", "finance-operator"), "role=refund-service"),
            ("UC-16.return", lambda it: next(a for a in it["assertions"] if a["check"] == "uc16_same_lookup_key_after_handoff").update(expected="0", actual="0"), "must equal"),
            ("UC-17.return", lambda it: next(r for r in it["http_responses"] if r["path"].endswith("/decision")).__setitem__("role", "aml-officer"), "role=aml-supervisor"),
            ("UC-17.return", lambda it: next(r for r in it["http_responses"] if r["path"].endswith("/decision"))["request_body"].__setitem__("decision", "approve"), "body_fields"),
            ("UC-18.return", lambda it: next(r for r in it["http_responses"] if r["path"].endswith("/decisions"))["request_body"].__setitem__("decision", "approve"), "body_fields"),
            ("UC-19.recovered", lambda it: next(r for r in it["http_responses"] if r["method"] == "POST").__setitem__("role", "hr-supervisor"), "role=compliance-supervisor"),
            ("UC-20.normal", lambda it: next(a for a in it["assertions"] if a["check"] == "uc20_evidence_pack_sha").update(expected="includes SHA-256", actual="SHA-256"), "must verify"),
            ("UC-20.recovered", lambda it: next(a for a in it["assertions"] if a["check"] == "uc20_board_report_sha").update(expected="includes 報告 SHA-256", actual="報告 SHA-256"), "must equal"),
            ("midnight", lambda it: next(a for a in it["assertions"] if a["check"] == "midnight:midnight:total").update(expected=999, actual=999), "midnight total must equal 109200"),
        ]
        for iid, mut, err in uc_cases:
            with self.subTest(case=f"{iid}_{err}"):
                imgs: dict[str, str] = {}
                it = _make_item(iid, imgs, None)
                mut(it)
                with self.assertRaisesRegex(ValueError, err):
                    ro._validate_item(it, {iid}, imgs, None, {})

    def test_r4_field_mutations(self) -> None:
        for item_id, check, wrong in [
            ("X10", "x10_v1_mature_denominator_visible", "o・v2・m · 100／10"),
            ("X10", "x10_v2_mature_denominator_visible", "o・v2・m · 100／100"),
            ("flow-sales", "sales_mature_cohort_visible", "100／100"),
            ("flow-sales", "sales_upgrade_denominator_visible", "分母：升級 100 · 觀測 11 · 待結果 2"),
            ("flow-sales", "sales_renewal_denominator_visible", "分母：升級 10 · 觀測 11 · 待結果 2"),
            ("flow-sales", "sales_contribution_visible", "10,000"),
            ("flow-control", "flow_control_commission_run_visible", "wrong-run"),
            ("flow-control", "flow_control_commission_recipient_visible", "wrong-person"),
            ("flow-control", "flow_control_commission_reversal_visible", "entry 00000000-0000-4000-8000-0000000000030"),
            ("flow-control", "flow_control_commission_reversal_amount_visible",
             "00000000-0000-4000-8000-000000000001 · approved · -100.00 USD"),
            ("flow-control", "flow_control_commission_reversal_amount_visible",
             "00000000-0000-4000-8000-000000000001 · approved · -100.00000000000000001 TWD"),
        ]:
            with self.subTest(check=check, wrong=wrong):
                images = {}
                item = _make_item(item_id, images, None)
                ro._validate_item(item, {item_id}, images, None, {})
                assertion = next(a for a in item["assertions"] if a["check"] == check)
                assertion.update(expected=wrong, actual=wrong)
                if check == "flow_control_commission_reversal_visible":
                    assertion["expected"] = "includes " + item["original_ids"]["commission_entry_id"]
                with self.assertRaises(ValueError):
                    ro._validate_item(item, {item_id}, images, None, {})

    def test_r4_grouped_counts_and_display_formats(self) -> None:
        images = {}
        item = _make_item("flow-sales", images, None)
        _with_responses(item, group="S01", sizes=(1230, 10), mature=10, economics=("0", "1000.25", "-1000.25"))
        shown = {a["check"]: a["actual"] for a in item["assertions"]}
        self.assertEqual([shown[f"sales_{key}_visible"] for key in ("upgrade_denominator", "contribution", "total_cost")],
                         ["S01 · 10% · 分母 1,230", "-1,000.25", "1,000.25"])
        ro._validate_item(item, {"flow-sales"}, images, None, {})
        item["original_ids"]["upgrade_group"] = "S02"
        with self.assertRaisesRegex(ValueError, "wrong upgrade denominator"):
            ro._validate_item(item, {"flow-sales"}, images, None, {})

    def test_r4_uc15_in_memory_copies(self) -> None:
        label = "清算總額／費用／淨額 "
        correct = label + "36000 TWD ／ 720 TWD ／ 35280 TWD"
        path = os.environ.get("UX4_R4_OPERATIONS_ZIP")
        if path:
            raw = Path(path).read_bytes()
            self.assertEqual(_sha(raw), "da0528f4c90b57bc9be496febd78b044a6e15485ee6f244fb2b3204cdc3e3629")
            with ZipFile(io.BytesIO(raw)) as archive:
                self.assertEqual(_sha(archive.read("evidence/operations-receipt.json")),
                                 "e8bed4906e7313283ac060cd809673602e40eea851c20d62a6cc8cbb05ad8a18")
                original = json.loads(archive.read("evidence/operations.json"))
            runner = "a6b3a8ebec74b0d95537b202e8866f13a80a713a"
        else:
            original, _, _ = _build_bundle(self.tmp, "remaining-all")
            runner = RUNNER_SHA
            item = next(x for x in original["items"] if x["id"] == "UC-15.normal")
            for a in item["assertions"]:
                a.update(expected="includes " + a["check"].rsplit("_", 1)[1], actual="原付款 " + correct + " 清算附件及 SHA-256 " + "a" * 64)

        def validate(doc):
            return ro.validate_operations_data(
                doc, expected_ids=ro.SCOPES["remaining-all"], candidate_sha=ro.EXPECTED_TOOL_SHA,
                product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=ro.EXPECTED_UAT_PR, runner_sha=runner,
            )["summary"]

        if path:
            # R3 recorded no request order and lacks the delivery evidence now
            # required. Keep the original bundle intact and rejected.
            with self.assertRaisesRegex(ValueError, r"^KPI-eligible_match_rate: reordered HTTP responses"):
                validate(original)
            images = original["images"]
            delivery_rate = next(i for i in original["items"] if i["id"] == "KPI-valid_delivery_rate")
            with self.assertRaisesRegex(
                ValueError, r"^KPI-valid_delivery_rate: missing required visible DOM assertion.*"
                            r"kpi_bound_source_visible.*kpi_receipt_dom_count",
            ):
                ro._validate_item(delivery_rate, {"KPI-valid_delivery_rate"}, images, None, {})
            # Isolate the settlement page so earlier KPI failures cannot
            # mask the version, sequence or amount checks on UC-15.
            item_ok = deepcopy(next(i for i in original["items"] if i["id"] == "UC-15.normal"))
            with self.assertRaisesRegex(ValueError, "cannot equal entity ID"):
                ro._validate_item(item_ok, {"UC-15.normal"}, original["images"], None, {})
            item_ok["original_ids"].pop("trace_version", None)
            item_ok["original_ids"]["invoice_version"] = 1
            with self.assertRaisesRegex(ValueError, r"^UC-15\.normal: reordered HTTP responses"):
                ro._validate_item(item_ok, {"UC-15.normal"}, original["images"], None, {})
            for position, row in enumerate(item_ok["http_responses"], 1):
                row["sequence"] = position
            self.assertEqual(ro._validate_item(item_ok, {"UC-15.normal"}, original["images"], None, {}), ("UC-15.normal", "passed"))
            for case, value in [
                ("self", "0"), ("tenfold", label + "360000 TWD ／ 7200 TWD ／ 352800 TWD"),
                ("swapped", label + "35280 TWD ／ 36000 TWD ／ 720 TWD"), ("unlabelled", "36000 720 35280"),
                ("currency", correct.replace("720 TWD", "720 USD")), ("duplicates", correct + " " + correct),
                ("extra", correct + " ／ 25 TWD"), ("split", correct),
            ]:
                with self.subTest(case=case):
                    row = deepcopy(item_ok)
                    for a in row["assertions"]:
                        if a["kind"] != "dom":
                            continue
                        self.assertIn(correct, a["actual"])
                        if case == "self":
                            a.update(expected=value, actual=value)
                        elif case == "split":
                            a["actual"] += " " + a["check"]
                        else:
                            a["actual"] = a["actual"].replace(correct, value)
                    with self.assertRaisesRegex(ValueError, "UC-15.normal"):
                        ro._validate_item(row, {"UC-15.normal"}, original["images"], None, {})
        else:
            result = validate(original)
            for case, value in [
                ("self", "0"), ("tenfold", label + "360000 TWD ／ 7200 TWD ／ 352800 TWD"),
                ("swapped", label + "35280 TWD ／ 36000 TWD ／ 720 TWD"), ("unlabelled", "36000 720 35280"),
                ("currency", correct.replace("720 TWD", "720 USD")), ("duplicates", correct + " " + correct),
                ("extra", correct + " ／ 25 TWD"), ("split", correct),
            ]:
                with self.subTest(case=case):
                    doc = deepcopy(original)
                    row = next(i for i in doc["items"] if i["id"] == "UC-15.normal")
                    for a in row["assertions"]:
                        if a["kind"] != "dom":
                            continue
                        self.assertIn(correct, a["actual"])
                        if case == "self":
                            a.update(expected=value, actual=value)
                        elif case == "split":
                            a["actual"] += " " + a["check"]
                        else:
                            a["actual"] = a["actual"].replace(correct, value)
                    with self.assertRaisesRegex(ValueError, "UC-15.normal"):
                        validate(doc)
            self.assertEqual(validate(original), result)

    def test_valid_89_item_bundle_passes_strict_verify(self) -> None:
        folder = self.tmp / "all89"
        folder.mkdir()
        _, _, digest = _build_bundle(folder, "remaining-all")
        for runner in (None, "1" * 40, ro.EXPECTED_TOOL_SHA, ro.EXPECTED_PRODUCT_SHA):
            with self.subTest(runner=runner), self.assertRaisesRegex(ValueError, "runner_sha"):
                ro.verify_bundle(folder, digest, candidate_sha=ro.EXPECTED_TOOL_SHA,
                                 product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="remaining-all",
                                 runner_sha=runner)
        with self.assertRaisesRegex(ValueError, "failed item"):
            ro.verify_bundle(
                folder,
                digest,
                candidate_sha=ro.EXPECTED_TOOL_SHA,
                product_sha=ro.EXPECTED_PRODUCT_SHA,
                uat_pr=ro.EXPECTED_UAT_PR,
                scope="remaining-all",
                runner_sha=RUNNER_SHA,
            )
        res = ro.verify_bundle(
            folder,
            digest,
            candidate_sha=ro.EXPECTED_TOOL_SHA,
            product_sha=ro.EXPECTED_PRODUCT_SHA,
            uat_pr=ro.EXPECTED_UAT_PR,
            scope="remaining-all",
            runner_sha=RUNNER_SHA,
            allow_item_failures=True,
        )
        self.assertEqual(res["total"], 89)
        self.assertEqual(res["passed"], 84)
        self.assertEqual(res["failed"], 1)
        self.assertFalse(res["browser_pass"])
        self.assertTrue(res["integrity_only"])
        self.assertEqual(res["acceptance"], "pending")

    def test_r3_null_whitespace_types_and_4xx_allowlist(self) -> None:
        # 1. Exact R3 Probe 1A (synthetic 89-item): all DOM except flow_control_audit_pack_sha set to null
        f_null = self.tmp / "r3_null_dom"
        f_null.mkdir()

        def mut_null_dom(o, _r, _f):
            for it in o["items"]:
                for a in it["assertions"]:
                    if a["kind"] == "dom" and a["check"] != "flow_control_audit_pack_sha":
                        a["expected"] = None
                        a["actual"] = None

        _, _, d_null = _build_bundle(f_null, "remaining-all", mut_null_dom)
        with self.assertRaisesRegex(ValueError, "has null expected"):
            ro.verify_bundle(f_null, d_null, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="remaining-all")

        # 2. Whitespace / empty string / type mismatch rejected; legitimate 0 and False preserved
        type_cases = [
            ("empty_dom_str", "screens", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "F01")["assertions"][0].update(expected="", actual=""), "empty/whitespace"),
            ("whitespace_dom_str", "screens", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "F01")["assertions"][0].update(expected="   ", actual="   "), "empty/whitespace"),
            ("int_on_string_dom_check", "screens", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "F01")["assertions"][0].update(expected=0, actual=0), "non-empty string"),
            ("str_on_zero_count_check", "kpi", lambda o, _r, _f: next(a for a in o["items"][0]["assertions"] if a["check"] == "no metrics or records after denial").update(expected="0", actual="0"), "integer expected=0"),
            ("true_on_false_bool_check", "cross", lambda o, _r, _f: next(a for a in next(x for x in o["items"] if x["id"] == "X5")["assertions"] if a["check"] == "x5_zero_publication_for_draft").update(expected=True, actual=True), "expected=False"),
            ("duplicate_pack_sha_fallback", "flows", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "flow-control")["assertions"].append({"check": "flow_control_audit_pack_sha", "kind": "dom", "passed": True, "expected": "includes SHA-256", "actual": "SHA-256"}), "exact 64-hex evidence_pack_sha256"),
            ("self_compare_commission_dom", "flows", lambda o, _r, _f: next(a for a in next(x for x in o["items"] if x["id"] == "flow-control")["assertions"] if a["check"] == "flow_control_commission_reversal_visible").update(expected="00000000-0000-4000-8000-000000000003", actual="00000000-0000-4000-8000-000000000003"), "not self-comparison"),
            ("x9_dom_leaks_case_id", "cross", lambda o, _r, _f: next(a for a in next(x for x in o["items"] if x["id"] == "X9")["assertions"] if a["check"] == "x9_cross_tenant_not_found").update(expected="找不到", actual="找不到 00000000-0000-4000-8000-000000000001"), "leaked restricted aml_case_id"),
            ("forged_403_on_keyboard_passed", "remaining-all", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "keyboard")["http_responses"].append({"method": "POST", "path": "/api/v1/people/changes/x/decision", "status": 403, "expected": True, "request_body": {"decision": "approve", "reason": "r"}}), "unapproved 4xx"),
            (
                "forged_403_on_keyboard_not_run",
                "interactions",
                lambda o, r, _f: (
                    next(x for x in o["items"] if x["id"] == "keyboard").update(
                        status="not_run",
                        not_run_reason="missing fixture",
                        missing_prerequisites=["fixture"],
                        http_responses=[{"method": "POST", "path": "/api/v1/people/changes/x/decision", "status": 403, "expected": True, "request_body": {"decision": "approve", "reason": "r"}}],
                    ),
                    r["item_statuses"].__setitem__("keyboard", "not_run"),
                    r["summary"].update(passed=4, not_run=1),
                ),
                "unapproved 4xx",
            ),
        ]
        for name, scope, mutate, pattern in type_cases:
            with self.subTest(name=name):
                folder = self.tmp / name
                folder.mkdir()
                _, _, digest = _build_bundle(folder, scope, mutate)
                with self.assertRaisesRegex(ValueError, pattern):
                    ro.verify_bundle(folder, digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope=scope)

        # 3. Legitimate 0 and False and scenario-approved expected 4xx MUST remain accepted
        f_ok = self.tmp / "r3_legit_zero_false_4xx"
        f_ok.mkdir()

        def mut_legit(o, _r, _f):
            requests = next(x for x in o["items"] if x["id"] == "flow-sales")["http_responses"]
            requests.append({
                "sequence": len(requests) + 1,
                "method": "GET",
                "path": "/api/v1/crm/opportunities/00000000-0000-4000-8000-000000000001/source-case",
                "status": 404,
                "role": "sales",
                "expected": True,
            })

        _, _, d_ok = _build_bundle(f_ok, "remaining-all", mut_legit)
        res_ok = ro.verify_bundle(f_ok, d_ok, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="remaining-all", allow_item_failures=True)
        self.assertEqual(res_ok["passed"], 84)
        self.assertEqual(res_ok["failed"], 1)
        self.assertTrue(res_ok["integrity_only"])

    def test_codex2_finding3_repro_and_contract_negatives_rejected(self) -> None:
        # Exact Codex2 repro: 500 + wrong-role + http_status + matrix_sha256="c"*64
        f_repro = self.tmp / "f3_repro"
        f_repro.mkdir()

        def mut_repro(o, r, _f):
            r["matrix_sha256"] = "c" * 64
            for it in o["items"]:
                it["http_responses"] = [{"method": "GET", "path": "/api/v1/x", "status": 500}]
                it["roles_used"] = ["wrong-role"]
                it["assertions"] = [{"check": "http_status", "passed": True, "expected": 200, "actual": 200}]

        _, _, d_repro = _build_bundle(f_repro, "remaining-all", mut_repro)
        with self.assertRaisesRegex(ValueError, "matrix_sha256 mismatch"):
            ro.verify_bundle(f_repro, d_repro, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="remaining-all")

        # Individual contract negative cases
        cases = [
            ("wrong_matrix_sha", "interactions", lambda _o, r, _f: r.__setitem__("matrix_sha256", "c" * 64), "matrix_sha256 mismatch"),
            ("http_500", "interactions", lambda o, _r, _f: o["items"][0]["http_responses"].append({"method": "GET", "path": "/api/v1/x", "status": 500}), "5xx HTTP response"),
            ("http_503_even_expected", "interactions", lambda o, _r, _f: o["items"][0]["http_responses"].append({"method": "GET", "path": "/api/v1/x", "status": 503, "expected": True}), "5xx HTTP response"),
            ("unknown_role", "interactions", lambda o, _r, _f: o["items"][0]["roles_used"].append("wrong-role"), "invalid synthetic role"),
            ("missing_checker_role", "uc15-uc21", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "UC-16.normal").__setitem__("roles_used", ["finance-operator"]), "missing required role"),
            ("http_status_only", "interactions", lambda o, _r, _f: o["items"][0].__setitem__("assertions", [{"check": "http_status", "kind": "http", "passed": True, "expected": 200, "actual": 200}]), "visible DOM assertion"),
            ("kind_http_only", "interactions", lambda o, _r, _f: o["items"][0].__setitem__("assertions", [{"check": "dom_ok", "kind": "http", "passed": True, "expected": "ok", "actual": "ok"}]), "visible DOM assertion"),
            ("missing_kind", "interactions", lambda o, _r, _f: o["items"][0]["assertions"][0].pop("kind"), "kind missing or invalid"),
            ("response_json_as_dom", "interactions", lambda o, _r, _f: o["items"][0].__setitem__("assertions", [{"check": "response_json", "kind": "dom", "passed": True, "expected": "OK", "actual": "OK"}]), "cannot claim kind='dom'"),
            ("contradictory_expected_actual", "interactions", lambda o, _r, _f: o["items"][0]["assertions"][0].update(expected="OK", actual="ERROR"), "expected=True|inconsistent expected='OK' vs actual='ERROR'"),
            ("missing_required_dom_check", "interactions", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "midnight")["assertions"].pop(0), "missing passing check|missing required visible DOM assertion"),
            ("missing_required_oid_key", "interactions", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "midnight")["original_ids"].pop("approved_run_id"), "missing passing check|missing required original_ids key"),
            ("negative_version_str", "interactions", lambda o, _r, _f: o["items"][0]["original_ids"].__setitem__("version", "-1"), "invalid original version"),
            ("zero_version_str", "interactions", lambda o, _r, _f: o["items"][0]["original_ids"].__setitem__("version", "0"), "invalid original version"),
            ("unrelated_version_str", "interactions", lambda o, _r, _f: o["items"][0]["original_ids"].__setitem__("version", "unrelated"), "invalid original version"),
            ("null_version", "interactions", lambda o, _r, _f: o["items"][0]["original_ids"].__setitem__("version", None), "invalid original version"),
            ("bad_if_match_unrelated", "uc15-uc21", lambda o, _r, _f: next(r for r in next(x for x in o["items"] if x["id"] == "UC-16.normal")["http_responses"] if r["method"] == "POST").__setitem__("if_match", "unrelated"), "if_match invalid"),
            ("bad_if_match_neg", "uc15-uc21", lambda o, _r, _f: next(r for r in next(x for x in o["items"] if x["id"] == "UC-16.normal")["http_responses"] if r["method"] == "POST").__setitem__("if_match", '"-1"'), "if_match invalid"),
            ("bad_if_match_star", "uc15-uc21", lambda o, _r, _f: next(r for r in next(x for x in o["items"] if x["id"] == "UC-16.normal")["http_responses"] if r["method"] == "POST").__setitem__("if_match", "*"), "if_match invalid"),
            ("unrelated_write_entity_id", "uc15-uc21", lambda o, _r, _f: next(r for r in next(x for x in o["items"] if x["id"] == "UC-16.normal")["http_responses"] if r["method"] == "POST").__setitem__("path", "/api/v1/finance/refunds/99999999-9999-4999-8999-999999999999/approval"), "bind_id_key=refund_id"),
            ("missing_write_post", "uc15-uc21", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "UC-16.normal").__setitem__("http_responses", [{"method": "GET", "path": "/api/v1/finance/refunds/1", "status": 200}]), "missing required HTTP contract"),
            ("missing_if_match", "uc15-uc21", lambda o, _r, _f: next(r for r in next(x for x in o["items"] if x["id"] == "UC-16.normal")["http_responses"] if r["method"] == "POST").pop("if_match"), "if_match=True"),
            ("missing_expected_403", "uc15-uc21", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "UC-15.entry")["http_responses"].pop(1), "missing required HTTP contract GET"),
            ("x9_missing_404_rejected", "cross", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "X9")["http_responses"].pop(4), "missing second-tenant|missing required HTTP contract GET"),
            ("x8_missing_lookup_post", "cross", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "X8")["http_responses"].pop(0), "missing required HTTP contract POST"),
            ("x1_single_recipient", "cross", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "X1")["original_ids"].__setitem__("recipient_count", 1), "recipient_count >= 2"),
            ("flow_control_sha_fallback", "flows", lambda o, _r, _f: next(a for a in next(x for x in o["items"] if x["id"] == "flow-control")["assertions"] if a["check"] == "flow_control_audit_pack_sha").update(expected="includes SHA-256", actual="SHA-256"), "exact 64-hex evidence_pack_sha256"),
            ("uc15_no_reread", "uc15-uc21", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "UC-15.return")["http_responses"].pop(), "same source reread"),
            ("uc15_wrong_decision", "uc15-uc21", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "UC-15.return")["http_responses"][1]["request_body"].update(decision="accept_timing"), "expected reject"),
            ("uc15_wrong_version", "uc15-uc21", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "UC-15.return")["original_ids"].update(before_version=2), "mismatched versions"),
            ("uc15_wrong_evidence", "uc15-uc21", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "UC-15.return")["original_ids"].update(review_evidence_id="other"), "matching review evidence"),
            ("flow_control_unearned", "flows", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "flow-control")["original_ids"].update(reversal_amount=0), "negative reversal"),
            ("flow_control_mixed", "flows", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "flow-control")["original_ids"].update(adjustment_id="other"), "matching approved adjustment"),
            ("finance_masked_sales", "flows", lambda o, _r, _f: next(h for x in o["items"] if x["id"] == "flow-sales" for h in x["http_responses"] if h["path"].endswith("/analytics/metrics")).update(role="finance-operator"), "for sales-supervisor"),
            ("flow_sales_zero_denom", "flows", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "flow-sales")["original_ids"].__setitem__("upgrade_denominator", 0), "positive upgrade_denominator"),
            ("seeded_placeholder", "interactions", lambda o, _r, _f: o["items"][0]["original_ids"].__setitem__("audit_plan_id", "seeded"), "placeholder value"),
            ("wrong_frame", "interactions", lambda o, _r, _f: o["items"][0].__setitem__("frame", "F99"), "frame mismatch"),
            ("wrong_role_meta", "interactions", lambda o, _r, _f: o["items"][0].__setitem__("role", "member-a"), "role mismatch"),
            ("wrong_start_ref", "interactions", lambda o, _r, _f: o["items"][0].__setitem__("start_ref", "bad.ref"), "start_ref mismatch"),
        ]
        for name, scope, mutate, pattern in cases:
            with self.subTest(name=name):
                folder = self.tmp / name
                folder.mkdir()
                _, _, digest = _build_bundle(folder, scope, mutate)
                with self.assertRaisesRegex(ValueError, pattern):
                    ro.verify_bundle(folder, digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope=scope)

    def test_rejects_missing_and_duplicate_ids(self) -> None:
        f1 = self.tmp / "missing"
        f1.mkdir()

        def drop_last(ops, _r, folder):
            rem = ops["items"].pop()
            for slot in ("before", "after"):
                name = rem["screenshots"][slot]["file"]
                ops["images"].pop(name)
                (folder / name).unlink()

        _, _, d1 = _build_bundle(f1, "interactions", drop_last)
        with self.assertRaisesRegex(ValueError, "missing item ids"):
            ro.verify_bundle(f1, d1, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="interactions")

        f2 = self.tmp / "dup"
        f2.mkdir()
        _, _, d2 = _build_bundle(f2, "interactions", lambda ops, _r, _f: ops["items"].append(dict(ops["items"][0])))
        with self.assertRaisesRegex(ValueError, "duplicate item id"):
            ro.verify_bundle(f2, d2, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="interactions")

    def test_rejects_wrong_version_target_and_mixed_runs(self) -> None:
        wrong_sha = "0" * 40
        cases = [
            ("wrong_product", lambda o, r, _f: (o.__setitem__("product_sha", wrong_sha), r.__setitem__("product_sha", wrong_sha)), "product_sha mismatch"),
            ("wrong_target", lambda o, r, _f: (o.__setitem__("target", wrong_sha), r.__setitem__("target", wrong_sha)), "target mismatch"),
            ("wrong_tool", lambda o, r, _f: (o.__setitem__("tool_sha", wrong_sha), r.__setitem__("tool_sha", wrong_sha)), "tool_sha mismatch"),
            ("mixed_run_id", lambda o, _r, _f: o.__setitem__("run_id", "00000000-0000-4000-8000-000000000077"), "run_id mismatch"),
            ("mixed_origin", lambda o, _r, _f: o.__setitem__("origin", "http://127.0.0.1:49999"), "origin mismatch"),
            ("mixed_records", lambda o, _r, _f: o.__setitem__("records_sha256", "d" * 64), "records_sha256 mismatch"),
            ("mixed_edge", lambda o, _r, _f: o.__setitem__("edge", "158.0.0.1"), "edge mismatch"),
            ("reused_shot", lambda o, _r, _f: o["items"][1]["screenshots"].__setitem__("before", o["items"][0]["screenshots"]["before"]), "reused across items"),
            ("edge2_impersonation", lambda _o, r, _f: r.__setitem__("schema", "UX4-UAT-Edge/2"), "wrong receipt schema"),
            ("acceptance_passed", lambda _o, r, _f: r.__setitem__("acceptance", "passed"), "acceptance must remain pending"),
        ]
        for name, mutate, pattern in cases:
            with self.subTest(name=name):
                folder = self.tmp / name
                folder.mkdir()
                _, _, digest = _build_bundle(folder, "interactions", mutate)
                with self.assertRaisesRegex(ValueError, pattern):
                    ro.verify_bundle(folder, digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="interactions")

    def test_rejects_api_only_missing_ui_missing_role_and_bad_skip(self) -> None:
        cases = [
            ("no_ui", lambda o, _r, _f: o["items"][0].__setitem__("ui_interactions", []), "real UI interaction"),
            ("api_only_assertion", lambda o, _r, _f: o["items"][0].__setitem__("assertions", [{"check": "api_only_200", "kind": "http", "passed": True, "expected": 200, "actual": 200}]), "visible DOM assertion"),
            ("no_version", lambda o, _r, _f: o["items"][0].__setitem__("original_ids", {"id": "abc"}), "original version"),
            ("no_roles", lambda o, _r, _f: o["items"][0].__setitem__("roles_used", []), "roles_used"),
            ("unexpected_4xx", lambda o, _r, _f: o["items"][0]["http_responses"].append({"method": "GET", "path": "/api/v1/x", "status": 403}), "unexpected/unapproved 4xx"),
            ("skipped_status", lambda o, r, _f: (o["items"][0].__setitem__("status", "skipped"), r["item_statuses"].__setitem__(o["items"][0]["id"], "skipped")), "invalid item status"),
            ("not_run_no_reason", lambda o, r, _f: (o["items"][0].update(status="not_run", not_run_reason="", missing_prerequisites=[]), r["item_statuses"].__setitem__(o["items"][0]["id"], "not_run"), r["summary"].update(passed=4, not_run=1)), "not_run_reason"),
        ]
        for name, mutate, pattern in cases:
            with self.subTest(name=name):
                folder = self.tmp / name
                folder.mkdir()
                _, _, digest = _build_bundle(folder, "interactions", mutate)
                with self.assertRaisesRegex(ValueError, pattern):
                    ro.verify_bundle(folder, digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="interactions")

    def test_f3_r2_combined_probe_rejected_and_valid_non_numeric_versions_accepted(self) -> None:
        # Exact Codex2 R2 Finding 3 probe MUST be rejected
        f_r2 = self.tmp / "f3_r2_probe"
        f_r2.mkdir()

        def mut_r2(o, _r, _f):
            for it in o["items"]:
                it.update(
                    original_ids={"version": "-1"},
                    assertions=[{"check": "response_json", "passed": True, "expected": "OK", "actual": "ERROR"}],
                )
                for resp in it["http_responses"]:
                    if resp.get("if_match"):
                        resp["if_match"] = "unrelated"

        _, _, d_r2 = _build_bundle(f_r2, "remaining-all", mut_r2)
        with self.assertRaises(ValueError):
            ro.verify_bundle(f_r2, d_r2, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="remaining-all")

        # Valid non-numeric versions must remain accepted
        for idx, ver in enumerate(("v1", "v2", "synthetic-v1", "ux4-kpi-v2", "m08/m09:subscription:v1", "5f8aa0e9-7f65-47d4-b8ed-ad1953cb225c", "1.2.3")):
            with self.subTest(valid_version=ver):
                folder = self.tmp / f"valid_ver_{idx}"
                folder.mkdir()
                _, _, digest = _build_bundle(folder, "interactions", lambda o, _r, _f, v=ver: o["items"][0]["original_ids"].__setitem__("version", v))
                res = ro.verify_bundle(folder, digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="interactions")
                self.assertEqual(res["passed"], 5)
                self.assertTrue(res["browser_pass"])

    def test_reject_not_run_and_product_failure_integrity_flags(self) -> None:
        nr_folder = self.tmp / "not_run"
        nr_folder.mkdir()

        def set_nr(o, r, _f):
            it = o["items"][0]
            it.update(status="not_run", not_run_reason="external missing", missing_prerequisites=["fixture"])
            r["item_statuses"][it["id"]] = "not_run"
            r["summary"].update(passed=4, not_run=1)

        _, _, nr_digest = _build_bundle(nr_folder, "interactions", set_nr)
        with self.assertRaisesRegex(ValueError, "required items cannot be skipped"):
            ro.verify_bundle(nr_folder, nr_digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="interactions", reject_not_run=True)

        fail_folder = self.tmp / "failed"
        fail_folder.mkdir()

        def set_fail(o, r, _f):
            it = o["items"][0]
            it.update(status="failed", first_failure_assertion="dom mismatch", defect_classification="product", product_card="UX5-FOO")
            r["item_statuses"][it["id"]] = "failed"
            r["summary"].update(passed=4, failed=1)
            r["commands"]["browser"] = 1

        _, _, fail_digest = _build_bundle(fail_folder, "interactions", set_fail)
        with self.assertRaisesRegex(ValueError, "failed item"):
            ro.verify_bundle(fail_folder, fail_digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="interactions")

        integ = ro.verify_bundle(fail_folder, fail_digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="interactions", allow_item_failures=True)
        self.assertTrue(integ["integrity_only"])
        self.assertFalse(integ["browser_pass"])
        self.assertEqual(integ["acceptance"], "pending")

        # Codex2 R2 Finding 4: observed 5xx / unexpected 4xx / failing assertion masked by not_run MUST be rejected
        masked_cases = [
            (
                "not_run_masked_500",
                lambda o, r, _f: (
                    set_nr(o, r, _f),
                    o["items"][0]["http_responses"].append({"method": "GET", "path": "/api/v1/deliveries", "status": 500}),
                ),
                "masked observed 5xx",
            ),
            (
                "not_run_masked_403",
                lambda o, r, _f: (
                    set_nr(o, r, _f),
                    o["items"][0]["http_responses"].append({"method": "GET", "path": "/api/v1/deliveries", "status": 403}),
                ),
                "masked observed unexpected/unapproved 4xx",
            ),
            (
                "not_run_masked_assertion",
                lambda o, r, _f: (
                    set_nr(o, r, _f),
                    o["items"][0]["assertions"].append({"check": "x_failed", "kind": "dom", "passed": False, "expected": "a", "actual": "b"}),
                ),
                "masked failing assertion",
            ),
        ]
        for name, mutate, pattern in masked_cases:
            with self.subTest(name=name):
                mf = self.tmp / name
                mf.mkdir()
                _, _, md = _build_bundle(mf, "interactions", mutate)
                with self.assertRaisesRegex(ValueError, pattern):
                    ro.verify_bundle(mf, md, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="interactions")
                with self.assertRaisesRegex(ValueError, pattern):
                    ro.verify_bundle(mf, md, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="interactions", allow_item_failures=True)

    def test_interrupted_collect_preserves_original_evidence_and_fails_verify(self) -> None:
        out_dir = self.tmp / "interrupted"
        tool_root = self.tmp / "fake_tool"
        (tool_root / "tests/e2e/ux4_uat/windows").mkdir(parents=True)

        class FakeInspect:
            ROOT = tool_root

            @staticmethod
            def tool_revision():
                return ro.EXPECTED_TOOL_SHA

            @staticmethod
            def matrix():
                return ro.COVERAGE_SHA256, ro.AUTHORITATIVE_CASES

        class FakeBinding:
            class Binding:
                def __init__(self, *args):
                    pass

                def verify(self, *args):
                    pass

        class FakeRunWindows:
            @staticmethod
            def preflight():
                pass

            @staticmethod
            def verify_manual_tools(_sha):
                pass

            @staticmethod
            def environment():
                return {}

            @staticmethod
            def instructions(cases):
                return {k: {} for k in ro.SCOPES["interactions"]}

            @staticmethod
            def export_product(repo, _env, report, _receipt):
                report["product_sha"] = ro.EXPECTED_PRODUCT_SHA
                (repo / "apps/api").mkdir(parents=True)
                (repo / "apps/api/pyproject.toml").write_text('[project]\ndependencies = []\n', encoding="utf-8")
                (repo / "apps/admin/dist").mkdir(parents=True)
                (repo / "apps/admin/dist/index.html").write_text("<html></html>", encoding="utf-8")
                (repo / "listener.json").write_text('"http://127.0.0.1:45678"', encoding="utf-8")
                (repo / "records.json").write_text("{}", encoding="utf-8")

            @staticmethod
            def bind_instructions(guide, _records):
                return guide

            @staticmethod
            def stop_tree(_proc):
                pass

        class FakeProc:
            def __init__(self, cmd, **_kw):
                self.pid = 9999
                self.returncode = 130
                self._is_node = cmd[0] == "node"

            def communicate(self, timeout=None):
                if self._is_node:
                    (out_dir / "partial.png").write_bytes(FAKE_PNG)
                    (out_dir / "operations.json").write_text(json.dumps({"edge": "159.0.4402.55", "outcome": "running"}), encoding="utf-8")
                    raise KeyboardInterrupt("simulated interrupt")
                return b"v24.24.0\n", b""

            def poll(self):
                return 0 if not self._is_node else 130

            def wait(self, timeout=None):
                return self.returncode

            def kill(self):
                pass

            @property
            def stdin(self):
                return io.BytesIO()

        with (
            patch.object(ro, "_load_pinned_modules", return_value=(tool_root, FakeInspect, FakeBinding, FakeRunWindows)),
            patch.object(ro, "_run_capture_command", return_value="v24.24.0"),
            patch.object(ro, "subprocess", spec=subprocess) as commands,
        ):
            commands.Popen.side_effect = FakeProc
            rc = ro.collect(
                out_dir,
                tool_root,
                candidate_sha=ro.EXPECTED_TOOL_SHA,
                product_sha=ro.EXPECTED_PRODUCT_SHA,
                uat_pr=ro.EXPECTED_UAT_PR,
                scope="interactions",
                runner_sha=RUNNER_SHA,
            )

        self.assertEqual(rc, 1)
        self.assertTrue((out_dir / "operations-receipt.json").is_file())
        self.assertTrue((out_dir / "operations.json").is_file())
        self.assertTrue((out_dir / "partial.png").is_file())
        receipt_bytes = (out_dir / "operations-receipt.json").read_bytes()
        receipt = json.loads(receipt_bytes.decode("utf-8"))
        self.assertNotEqual(receipt["stage"], "closed")
        with self.assertRaises(ValueError):
            ro.verify_bundle(out_dir, _sha(receipt_bytes), candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="interactions")

    def test_reconcile_matrix_strict_bundles_and_rejects_bare_or_forged(self) -> None:
        states = ("entry", "normal", "exception", "return", "recovered")
        dev7_ids = tuple(f"UC-{u:02}.{s}" for u in range(1, 8) for s in states)
        dev8_ids = tuple(f"UC-{u:02}.{s}" for u in range(8, 15) for s in states)

        # Bare receipt JSON file (Codex2 Finding 4 repro) MUST be rejected!
        _, all_cases, _ = ro.load_authoritative_matrix()
        forged_statuses = {k: ("not_run" if k in ro.KNOWN_PRODUCT_FAILURES_AT_M else "passed") for k in all_cases}
        bare = _write_simple_batch(self.tmp / "bare.json", ro.SCHEMA, "interactions", forged_statuses)
        with self.assertRaisesRegex(ValueError, "bare receipt rejected"):
            ro.reconcile_matrix([(bare, "0" * 64)], require_complete_390=True)

        # Build 4 real complete bundle directories
        d7 = self.tmp / "dev7"
        d7.mkdir()
        ops_runner = "7" * 40
        sha7 = _build_legacy_bundle(d7, "uc01-uc07", dev7_ids, runner_sha=ops_runner)

        d8 = self.tmp / "dev8"
        d8.mkdir()
        sha8 = _build_legacy_bundle(d8, "uc08-uc14", dev8_ids, runner_sha=ops_runner)

        drem = self.tmp / "rem"
        drem.mkdir()
        _, _, sha_rem = _build_bundle(drem, "remaining-all", run_id="00000000-0000-4000-8000-000000000101", runner_sha="3" * 40)

        proto_mod = ro._load_sibling_module("_test_proto_rec", "tools/ux4-uat-prototype-windows/run_prototype.py")
        proto_test = ro._load_sibling_module("_test_proto_helper", "tools/ux4-uat-prototype-windows/test_receipt.py")
        dproto = self.tmp / "proto"
        dproto.mkdir()
        _, _, sha_proto = proto_test._build_bundle(
            dproto, scope="prototype-all", session_mode="unauthenticated_probe", status="not_run", runner_sha="3" * 40,
        )

        # Codex2 R2 Finding 4: DEV-9 batches MUST fail without trusted runner_sha or when runner_sha disagrees
        b_int = self.tmp / "f4_int"
        b_int.mkdir()
        b_kpi = self.tmp / "f4_kpi"
        b_kpi.mkdir()
        _, _, sha_int = _build_bundle(b_int, "interactions", run_id="00000000-0000-4000-8000-000000000201", runner_sha="1" * 40)
        _, _, sha_kpi = _build_bundle(b_kpi, "kpi", run_id="00000000-0000-4000-8000-000000000202", runner_sha="2" * 40)
        with self.assertRaisesRegex(ValueError, "requires trusted runner_sha"):
            ro.reconcile_matrix([(b_int, sha_int), (b_kpi, sha_kpi)])
        with self.assertRaisesRegex(ValueError, "runner_sha mismatch"):
            ro.reconcile_matrix([(b_int, sha_int), (b_kpi, sha_kpi)], runner_sha="1" * 40)
        with self.assertRaisesRegex(ValueError, "runner_sha mismatch"):
            ro.reconcile_matrix([(b_int, sha_int)], runner_sha="9" * 40)

        # Two runners never combine, even when each is the trusted one. Only the exact PR #710 receipts may.
        mixed = dict(runner_sha="3" * 40, ops_runner_sha=ops_runner, prototype_runner_sha="3" * 40)
        four = [(d7, sha7), (d8, sha8), (drem, sha_rem), (dproto, sha_proto)]
        for batches in (four, four[:3], [four[0], four[2]]):
            with self.assertRaisesRegex(ValueError, "mixed runners across DEV-7/DEV-8/DEV-9"):
                ro.reconcile_matrix(batches, **mixed)
        with patch.object(ro, "PR710_RECEIPTS", frozenset((sha7, sha8))):
            with self.assertRaisesRegex(ValueError, "mixed runners across DEV-7/DEV-8/DEV-9"):
                ro.reconcile_matrix(four, **mixed, require_complete_390=True)
        with patch.object(ro, "PR710_RECEIPTS", frozenset((sha7, sha8, sha_rem))):
            report = ro.reconcile_matrix(four, **mixed, require_complete_390=True)
        self.assertEqual(report["total"], 390)
        self.assertEqual(report["failed"], 6)
        self.assertEqual(report["not_run"], 238)
        self.assertEqual(report["passed"], 146)
        self.assertEqual(report["missing"], 0)
        self.assertEqual(report["runner_sha"], "3" * 40)
        self.assertEqual(report["ops_runner_sha"], ops_runner)
        self.assertEqual(report["prototype_runner_sha"], "3" * 40)
        self.assertEqual(report["known_product_failures_at_m"]["F13"], "failed")
        markdown = ro.format_reconciliation_markdown(report)
        for entry in report["items"]:
            self.assertEqual(markdown.count(f"| `{entry['id']}` | `{entry['status']}` |"), 1)
            self.assertEqual(list(entry["screenshot_sha256"]), entry["screenshots"])
            if entry["status"] == "passed":
                self.assertGreaterEqual(len(entry["screenshot_sha256"]), 2)
            for filename, digest in entry["screenshot_sha256"].items():
                batch = {"uc01-uc07": d7, "uc08-uc14": d8, "remaining-all": drem, "prototype-all": dproto}
                self.assertEqual(_sha((batch[entry["batch_scope"]] / filename).read_bytes()), digest)
        self.assertEqual({b["scope"]: b["runner_sha"] for b in report["batches"]}["uc01-uc07"], ops_runner)
        self.assertEqual({b["scope"]: b["runner_sha"] for b in report["batches"]}["uc08-uc14"], ops_runner)
        self.assertFalse(report["operational_acceptance_eligible"])
        self.assertEqual(report["acceptance"], "pending")

        # Same-version tri-batch (A/A/A) + separately pinned prototype (P) succeeds;
        # without --prototype-runner-sha only the published prototype runner is trusted; mixing DEV-7 (A) with DEV-8 (historical) is rejected.
        d7_a = self.tmp / "dev7_a"
        d8_a = self.tmp / "dev8_a"
        dproto_p = self.tmp / "proto_p"
        d7_a.mkdir()
        d8_a.mkdir()
        dproto_p.mkdir()
        sha7_a = _build_legacy_bundle(d7_a, "uc01-uc07", dev7_ids, runner_sha="3" * 40)
        sha8_a = _build_legacy_bundle(d8_a, "uc08-uc14", dev8_ids, runner_sha="3" * 40)
        _, _, sha_proto_p = proto_test._build_bundle(
            dproto_p, scope="prototype-all", session_mode="unauthenticated_probe", status="not_run", runner_sha="5" * 40,
        )
        same_ver = ro.reconcile_matrix(
            [(d7_a, sha7_a), (d8_a, sha8_a), (drem, sha_rem), (dproto_p, sha_proto_p)],
            runner_sha="3" * 40,
            prototype_runner_sha="5" * 40,
            require_complete_390=True,
        )
        self.assertEqual(same_ver["total"], 390)
        self.assertEqual(same_ver["failed"], 6)
        self.assertEqual(same_ver["ops_runner_sha"], "3" * 40)
        self.assertEqual(same_ver["prototype_runner_sha"], "5" * 40)
        with self.assertRaisesRegex(ValueError, "runner_sha mismatch"):
            ro.reconcile_matrix(
                [(d7_a, sha7_a), (d8_a, sha8_a), (drem, sha_rem), (dproto_p, sha_proto_p)],
                runner_sha="3" * 40,
                require_complete_390=True,
            )
        with self.assertRaisesRegex(ValueError, "legacy runner_sha mismatch"):
            ro.reconcile_matrix(
                [(d7_a, sha7_a), (d8, sha8), (drem, sha_rem), (dproto, sha_proto)],
                runner_sha="3" * 40,
                require_complete_390=True,
            )
        # F13 forged as passed or with wrong defect_classification at frozen M MUST be rejected
        drem_f13_pass = self.tmp / "rem_f13_pass"
        drem_f13_pass.mkdir()
        def _mut_f13_pass(o, r, _f):
            it = next(x for x in o["items"] if x["id"] == "F13")
            it["status"] = "passed"
            it["first_failure_assertion"] = None
            it["defect_classification"] = None
            it["product_card"] = None
            r["item_statuses"]["F13"] = "passed"
            r["summary"]["passed"] += 1
            r["summary"]["failed"] -= 1
            r["commands"]["browser"] = 0
        _, _, sha_f13_pass = _build_bundle(drem_f13_pass, "remaining-all", _mut_f13_pass, run_id="00000000-0000-4000-8000-000000000199", runner_sha="3" * 40)
        with self.assertRaisesRegex(ValueError, "F13"):
            ro.reconcile_matrix([(d7_a, sha7_a), (d8_a, sha8_a), (drem_f13_pass, sha_f13_pass), (dproto, sha_proto)], runner_sha="3" * 40, prototype_runner_sha="3" * 40, require_complete_390=True)
        drem_f13_op = self.tmp / "rem_f13_op"
        drem_f13_op.mkdir()
        def _mut_f13_op(o, _r, _f):
            it = next(x for x in o["items"] if x["id"] == "F13")
            it["defect_classification"] = "operation"
        _, _, sha_f13_op = _build_bundle(drem_f13_op, "remaining-all", _mut_f13_op, run_id="00000000-0000-4000-8000-000000000198", runner_sha="3" * 40)
        with self.assertRaisesRegex(ValueError, "F13"):
            ro.reconcile_matrix([(d7_a, sha7_a), (d8_a, sha8_a), (drem_f13_op, sha_f13_op), (dproto, sha_proto)], runner_sha="3" * 40, prototype_runner_sha="3" * 40, require_complete_390=True)

        # Prototype with mismatched runner_sha rejected
        dproto_bad = self.tmp / "proto_bad"
        dproto_bad.mkdir()
        _, _, sha_proto_bad = proto_test._build_bundle(
            dproto_bad, scope="prototype-all", session_mode="unauthenticated_probe", status="not_run", runner_sha="4" * 40,
        )
        with self.assertRaisesRegex(ValueError, "runner_sha mismatch"):
            ro.reconcile_matrix([(drem, sha_rem), (dproto_bad, sha_proto_bad)], runner_sha="3" * 40)

        # Wrong trusted receipt SHA-256 rejected
        with self.assertRaisesRegex(ValueError, "trusted receipt sha256 mismatch"):
            ro.reconcile_matrix([(drem, "f" * 64)], runner_sha="3" * 40)

        # Missing IDs rejected under require_complete_390
        with self.assertRaisesRegex(ValueError, "incomplete 390-item matrix"):
            ro.reconcile_matrix([(d7_a, sha7_a), (d8_a, sha8_a), (drem, sha_rem)], runner_sha="3" * 40, require_complete_390=True)

        # Duplicate ID across batches rejected
        ddup = self.tmp / "dup"
        ddup.mkdir()
        _, _, sha_dup = _build_bundle(ddup, "interactions", run_id="00000000-0000-4000-8000-000000000102", runner_sha="3" * 40)
        with self.assertRaisesRegex(ValueError, "duplicate item ID across batches"):
            ro.reconcile_matrix([(drem, sha_rem), (ddup, sha_dup)], runner_sha="3" * 40)

        # Duplicate run_id across batches rejected
        ddup_run = self.tmp / "dup_run"
        ddup_run.mkdir()
        _, _, sha_dup_run = _build_bundle(ddup_run, "interactions", run_id="00000000-0000-4000-8000-000000000101", runner_sha="3" * 40)
        with self.assertRaisesRegex(ValueError, "duplicate run_id across batches"):
            ro.reconcile_matrix([(drem, sha_rem), (ddup_run, sha_dup_run)], runner_sha="3" * 40)

        wrong = self.tmp / "wrong-legacy"
        wrong.mkdir()
        forged = _build_legacy_bundle(wrong, "uc01-uc07", dev7_ids, runner_sha="6" * 40)
        with self.assertRaisesRegex(ValueError, "requires trusted runner_sha/ops_runner_sha"):
            ro.reconcile_matrix([(wrong, forged)])
        with self.assertRaisesRegex(ValueError, "legacy runner_sha mismatch"):
            ro.reconcile_matrix([(wrong, forged)], ops_runner_sha=ops_runner)

        # Changing a known M failure from failed -> not_run MUST be rejected
        d_nr_fail = self.tmp / "nr_known_fail"
        d_nr_fail.mkdir()
        sha_nr_fail = _build_legacy_bundle(d_nr_fail, "uc01-uc07", dev7_ids, runner_sha=ops_runner)
        ops_p = d_nr_fail / "operations.json"
        rec_p = d_nr_fail / "operations-receipt.json"
        ops_doc = json.loads(ops_p.read_text(encoding="utf-8"))
        rec_doc = json.loads(rec_p.read_text(encoding="utf-8"))
        for it in ops_doc["items"]:
            if it["id"] == "UC-01.return":
                it.update(status="not_run", not_run_reason="hid failure", missing_prerequisites=["fake"])
        ops_raw = json.dumps(ops_doc, ensure_ascii=False, indent=2).encode("utf-8")
        ops_p.write_bytes(ops_raw)
        rec_doc["operations_sha256"] = _sha(ops_raw)
        rec_doc["item_statuses"]["UC-01.return"] = "not_run"
        rec_doc["summary"]["failed"] -= 1
        rec_doc["summary"]["not_run"] += 1
        rec_raw = json.dumps(rec_doc, ensure_ascii=False, indent=2).encode("utf-8")
        rec_p.write_bytes(rec_raw)
        with self.assertRaisesRegex(ValueError, "cannot overwrite known.*as 'not_run'"):
            ro.reconcile_matrix([(d_nr_fail, _sha(rec_raw))], ops_runner_sha=ops_runner)

        # Forged parse_batch_spec without digest rejected
        with self.assertRaisesRegex(ValueError, "batch spec must be"):
            ro.parse_batch_spec(str(drem))

        _ = proto_mod

    def test_check_skip_rejects_non_readme_diff_and_non_pr_event(self) -> None:
        repo = self.tmp / "gitrepo"
        repo.mkdir()
        subprocess.check_call(["git", "init", "-b", "main"], cwd=repo, stdout=subprocess.DEVNULL)
        subprocess.check_call(["git", "config", "user.email", "test@synthetic.invalid"], cwd=repo)
        subprocess.check_call(["git", "config", "user.name", "Test"], cwd=repo)
        readme = repo / ro.README_REL_PATH
        readme.parent.mkdir(parents=True)
        readme.write_text("initial", encoding="utf-8")
        subprocess.check_call(["git", "add", "."], cwd=repo)
        subprocess.check_call(["git", "commit", "-m", "init"], cwd=repo, stdout=subprocess.DEVNULL)
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo).decode().strip()

        res = ro.evaluate_readme_only_skip(
            repo,
            head_sha=head,
            candidate_sha=ro.EXPECTED_TOOL_SHA,
            product_sha=ro.EXPECTED_PRODUCT_SHA,
            uat_pr=120,
            event_name="workflow_dispatch",
        )
        self.assertFalse(res["skip"])

        res2 = ro.evaluate_readme_only_skip(
            repo,
            head_sha=head,
            candidate_sha=ro.EXPECTED_TOOL_SHA,
            product_sha=ro.EXPECTED_PRODUCT_SHA,
            uat_pr=120,
            scope="kpi",
        )
        self.assertFalse(res2["skip"])

    def test_r5_finding3_all_seven_repros_and_generalizations(self) -> None:
        # Build a clean valid remaining-all bundle and verify single-field mutations fail
        def check_rejected(item_id: str, mutator, label: str) -> None:
            images: dict[str, str] = {}
            base = _make_item(item_id, images, None)
            ro._validate_item(base, set(ro.SCOPES["remaining-all"]), images, None, {})
            mut = deepcopy(base)
            mutator(mut)
            with self.assertRaises(ValueError, msg=f"expected rejection for {label}"):
                ro._validate_item(mut, set(ro.SCOPES["remaining-all"]), images, None, {})

        # 1. UC-17.entry POST original_payment_id swapped
        check_rejected(
            "UC-17.entry",
            lambda it: next(r for r in it["http_responses"] if r["method"] == "POST")["request_body"].update(
                original_payment_id="00000000-0000-4000-8000-000000000099"
            ),
            "UC-17.entry wrong original_payment_id",
        )
        # 2. UC-18.normal uses revision=1 and sha='a'*64
        check_rejected(
            "UC-18.normal",
            lambda it: next(r for r in it["http_responses"] if "/uses" in r["path"])["request_body"].update(
                revision=1, revision_sha256="a" * 64
            ),
            "UC-18.normal uses rev1",
        )
        # 3. UC-20.return review URL finding UUID swapped
        def swap_finding(it: dict[str, object], needle: str) -> None:
            for r in it["http_responses"]:  # type: ignore[union-attr]
                if r["method"] == "POST" and needle in r["path"]:
                    r["path"] = re.sub(
                        r"/findings/[^/]+/",
                        "/findings/00000000-0000-4000-8000-000000000098/",
                        r["path"],
                    )
        check_rejected("UC-20.return", lambda it: swap_finding(it, "/review"), "UC-20.return wrong finding UUID")
        # 4. UC-19.normal remove request_body
        check_rejected(
            "UC-19.normal",
            lambda it: next(r for r in it["http_responses"] if r["method"] == "POST").pop("request_body", None),
            "UC-19.normal missing request_body",
        )
        # 5. UC-16.normal if_match '"9999"'
        check_rejected(
            "UC-16.normal",
            lambda it: next(r for r in it["http_responses"] if r["method"] == "POST").update(if_match='"9999"'),
            "UC-16.normal bad if_match",
        )
        # 6a. UC-16.return remove both POST if_match & reverse http_responses
        def strip_ifmatch_and_reverse(it: dict[str, object]) -> None:
            for r in it["http_responses"]:  # type: ignore[union-attr]
                if r["method"] == "POST":
                    r.pop("if_match", None)
            it["http_responses"].reverse()  # type: ignore[union-attr]
        check_rejected("UC-16.return", strip_ifmatch_and_reverse, "UC-16.return no if_match + reversed")
        # 6b. UC-16.return reverse order ONLY (keeping valid if_match headers)
        check_rejected("UC-16.return", lambda it: it["http_responses"].reverse(), "UC-16.return reversed only")
        # 7. UC-18.return uc18_v2_visible.actual = 'v20'
        check_rejected(
            "UC-18.return",
            lambda it: next(a for a in it["assertions"] if a["check"] == "uc18_v2_visible").update(actual="v20"),
            "UC-18.return v20 substring",
        )

        # Generalizations
        # UC-16.exception requires prepare and finalize in the pinned unknown-result path
        images_16e: dict[str, str] = {}
        it_16e = _make_item("UC-16.exception", images_16e, None)
        it_16e["original_ids"].update(before_version=2, refund_version=4)  # type: ignore[union-attr]
        next(r for r in it_16e["http_responses"] if r["method"] == "POST")["if_match"] = '"2"'  # type: ignore[union-attr]
        ro._validate_item(it_16e, set(ro.SCOPES["remaining-all"]), images_16e, None, {})
        for bad_ver in (2, 3, 5):
            bad_16e = deepcopy(it_16e)
            bad_16e["original_ids"]["refund_version"] = bad_ver  # type: ignore[index]
            with self.assertRaises(ValueError, msg=f"UC-16.exception refund_version={bad_ver} must fail"):
                ro._validate_item(bad_16e, set(ro.SCOPES["remaining-all"]), images_16e, None, {})

        check_rejected("UC-20.exception", lambda it: swap_finding(it, "/remediation"), "UC-20.exception wrong finding")
        check_rejected(
            "UC-20.exception",
            lambda it: next(r for r in it["http_responses"] if r["method"] == "POST").update(if_match='"99"'),
            "UC-20.exception wrong if_match",
        )
        check_rejected("UC-20.recovered", lambda it: it["http_responses"].reverse(), "UC-20.recovered reversed")
        check_rejected("UC-20.recovered", lambda it: swap_finding(it, "/review"), "UC-20.recovered wrong finding")
        check_rejected(
            "UC-21.exception",
            lambda it: next(r for r in it["http_responses"] if r["method"] == "POST").update(if_match='"99"'),
            "UC-21.exception wrong if_match",
        )
        check_rejected(
            "UC-21.recovered",
            lambda it: next(r for r in it["http_responses"] if r["method"] == "POST").update(if_match='"99"'),
            "UC-21.recovered wrong if_match",
        )
        check_rejected("UC-18.return", lambda it: it["http_responses"].reverse(), "UC-18.return reversed")
        check_rejected("UC-17.return", lambda it: it["http_responses"].reverse(), "UC-17.return reversed")
        check_rejected(
            "X10",
            lambda it: next(a for a in it["assertions"] if a["check"] == "x10_v2_approved_visible").update(actual="v20 · 已核准"),
            "X10 v20 substring",
        )
        check_rejected(
            "X10",
            lambda it: next(a for a in it["assertions"] if a["check"] == "x10_v2_approved_visible").update(actual="v2 · 草稿"),
            "X10 missing approved status",
        )

    def test_r5_finding2_rejects_entity_id_as_version_and_preserves_contract_uuids(self) -> None:
        sample_uuid = "8a4f469f-16bb-455a-a59e-167ccb4792dd"
        for item_id, extra_ids in (
            ("UC-15.normal", {"recognition_id": sample_uuid, "analytics_version": sample_uuid}),
            ("UC-16.entry", {"settlement_import_id": sample_uuid, "trace_version": sample_uuid}),
            ("UC-21.entry", {"unknown_delivery": sample_uuid, "delivery_version": sample_uuid}),
            ("UC-17.exception", {"aml_case_id": sample_uuid, "case_version": sample_uuid}),
        ):
            images: dict[str, str] = {}
            it = _make_item(item_id, images, None)
            it["original_ids"].update(extra_ids)  # type: ignore[union-attr]
            if item_id == "UC-17.exception":
                for r in it["http_responses"]:  # type: ignore[union-attr]
                    if "/aml/cases/" in r["path"]:
                        r["path"] = f"/api/v1/aml/cases/{sample_uuid}"
            with self.assertRaisesRegex(ValueError, "cannot equal entity ID"):
                ro._validate_item(it, set(ro.SCOPES["remaining-all"]), images, None, {})

        # Genuine contract UUID evaluation_version (distinct from assessment_id) remains valid
        images_f03: dict[str, str] = {}
        f03 = _make_item("F03", images_f03, None)
        self.assertNotEqual(f03["original_ids"]["assessment_id"], f03["original_ids"]["evaluation_version"])  # type: ignore[index]
        ro._validate_item(f03, set(ro.SCOPES["remaining-all"]), images_f03, None, {})

    def test_r5_finding1_rejects_old_r4_smoke_items(self) -> None:
        env_zip = os.environ.get("UX4_R5_OPERATIONS_ZIP")
        zip_path = Path(env_zip) if env_zip else Path("/tmp/ux4-r4-reconcile/rem.zip")
        if not zip_path.exists():
            self.skipTest("R4 operations.zip not present")
        with ZipFile(zip_path) as zf:
            raw = json.loads(zf.read("evidence/operations.json").decode("utf-8"))
        with self.assertRaises(ValueError):
            ro.validate_operations_data(
                raw,
                expected_ids=ro.SCOPES["remaining-all"],
                candidate_sha=ro.EXPECTED_TOOL_SHA,
                product_sha=ro.EXPECTED_PRODUCT_SHA,
                uat_pr=120,
                runner_sha="8522d1256cf66eaec225e2149b11992428abd7b0",
            )
        expected_ids = set(ro.SCOPES["remaining-all"])
        images = raw["images"]
        for bad_id in (
            "UC-19.return", "UC-15.recovered", "UC-21.recovered", "X5",
            "F01", "F05", "F10", "F14", "forms", "keyboard", "handoff", "receipts",
        ):
            it = next(x for x in raw["items"] if x["id"] == bad_id)
            with self.assertRaises(ValueError, msg=f"R4 false-pass {bad_id} must be rejected"):
                ro._validate_item(it, expected_ids, images, None, {})

    def test_uc15_recovered_requires_exact_revenue_run_export_and_settlement_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "rem"
            root.mkdir(parents=True)
            base, _, _ = _build_bundle(root, "remaining-all")
            expected_ids = set(ro.SCOPES["remaining-all"])
            images = base["images"]

            def _item(mutator) -> dict[str, object]:
                copy = deepcopy(base)
                it = next(x for x in copy["items"] if x["id"] == "UC-15.recovered")
                mutator(it)
                return it

            # Positive baseline passes
            ro._validate_item(_item(lambda _it: None), expected_ids, images, None, {})

            # Missing GET /api/v1/finance/accounting-exports/<export_id>
            with self.assertRaises(ValueError):
                ro._validate_item(
                    _item(lambda it: it["http_responses"].__setitem__(
                        slice(None),
                        [h for h in it["http_responses"] if not h["path"].startswith("/api/v1/finance/accounting-exports/")],
                    )),
                    expected_ids, images, None, {},
                )

            # Accounting export GET bound to a different UUID
            def _wrong_export_http(it):
                for h in it["http_responses"]:
                    if h["path"].startswith("/api/v1/finance/accounting-exports/"):
                        h["path"] = "/api/v1/finance/accounting-exports/00000000-0000-4000-8000-0000000000ff"
            with self.assertRaises(ValueError):
                ro._validate_item(_item(_wrong_export_http), expected_ids, images, None, {})

            # Mismatched batch ID in uc15_revenue_run_posted
            def _wrong_batch_dom(it):
                for a in it["assertions"]:
                    if a.get("check") == "uc15_revenue_run_posted":
                        a["expected"] = a["actual"] = "批次 00000000-0000-4000-8000-0000000000ff"
            with self.assertRaises(ValueError):
                ro._validate_item(_item(_wrong_batch_dom), expected_ids, images, None, {})

            # period_close row missing export_id or revenue_run_id
            for drop_key in ("export_id", "revenue_run_id"):
                def _missing_close_ref(it, dk=drop_key):
                    for a in it["assertions"]:
                        if a.get("check") == "uc15_period_close_visible":
                            a["actual"] = a["actual"].replace(str(it["original_ids"][dk]), "")
                with self.assertRaises(ValueError, msg=f"period_close missing {drop_key} must fail"):
                    ro._validate_item(_item(_missing_close_ref), expected_ids, images, None, {})

            # Unbalanced debit != credit totals
            def _unbalanced(it):
                bad = "34285.71 TWD ／ 10000.00 TWD"
                it["original_ids"]["export_balanced_totals"] = bad
                for a in it["assertions"]:
                    if a.get("check") == "uc15_accounting_export_balanced":
                        a["expected"] = a["actual"] = bad
            with self.assertRaises(ValueError):
                ro._validate_item(_item(_unbalanced), expected_ids, images, None, {})

            # Missing settlement_import_id in F21 drilldown
            def _wrong_settlement(it):
                for a in it["assertions"]:
                    if a.get("check") == "uc15_f21_settlement_source_visible":
                        a["actual"] = "M14 settlement_import 00000000-0000-4000-8000-0000000000ff · 1"
            with self.assertRaises(ValueError):
                ro._validate_item(_item(_wrong_settlement), expected_ids, images, None, {})

    def test_all_89_items_reject_every_required_dom_check_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "rem"
            root.mkdir(parents=True)
            base, _, _ = _build_bundle(root, "remaining-all")
            expected_ids = set(ro.SCOPES["remaining-all"])
            images = base["images"]
            total_checked = 0
            for item_id in ro.SCOPES["remaining-all"]:
                if item_id == "F13":
                    orig_item = _make_item("F13", images, None)
                    with self.assertRaisesRegex(ValueError, "known M=7253c900 product failure"):
                        ro._validate_item(deepcopy(orig_item), expected_ids, images, None, {})
                    cm = patch.object(ro, "KNOWN_PRODUCT_FAILURES_AT_M", ())
                else:
                    orig_item = next(x for x in base["items"] if x["id"] == item_id)
                    cm = contextlib.nullcontext()
                with cm:
                    ro._validate_item(deepcopy(orig_item), expected_ids, images, None, {})
                    for chk in ro.ITEM_CONTRACTS[item_id]["required_dom_checks"]:
                        matches = [idx for idx, a in enumerate(orig_item["assertions"]) if a["kind"] == "dom" and a["check"] == chk]
                        self.assertEqual(len(matches), 1, f"{item_id}: expected exactly 1 DOM assertion for {chk}")
                        orig_act = orig_item["assertions"][matches[0]]["actual"]
                        if isinstance(orig_act, bool):
                            mut_vals = [not orig_act]
                        elif isinstance(orig_act, int):
                            mut_vals = [999999 if orig_act != 999999 else 888888]
                        elif isinstance(orig_act, float):
                            mut_vals = [999999.5]
                        elif isinstance(orig_act, dict):
                            mut_vals = [{"sha256": "0" * 64, "bytes": 0}]
                        else:
                            mut_vals = ["BOGUS_MUTATED_VALUE_XYZ_999", "疑似洗錢 命中"]
                        for mut_val in mut_vals:
                            bad_item = deepcopy(orig_item)
                            bad_item["assertions"][matches[0]]["expected"] = mut_val
                            bad_item["assertions"][matches[0]]["actual"] = mut_val
                            with self.assertRaises(ValueError, msg=f"{item_id}.{chk} accepted mutated expected=actual={mut_val!r}"):
                                ro._validate_item(bad_item, expected_ids, images, None, {})
                        total_checked += 1
            self.assertGreater(total_checked, 300)

    def test_pr625_findings_1_to_4_regressions_and_rejects_a8570091(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "rem"
            root.mkdir(parents=True)
            base, _, _ = _build_bundle(root, "remaining-all")
            expected_ids = set(ro.SCOPES["remaining-all"])
            images = base["images"]

            # Finding 1: F08 revenue_run_id must match UC-15.recovered and never match midnight.approved_run_id
            bad_mid = deepcopy(base)
            mid_id = next(x for x in bad_mid["items"] if x["id"] == "midnight")["original_ids"]["approved_run_id"]
            f08 = next(x for x in bad_mid["items"] if x["id"] == "F08")
            f08["original_ids"]["revenue_run_id"] = mid_id
            for a in f08["assertions"]:
                if a["check"] == "F08_revenue_visible":
                    a["expected"] = a["actual"] = f"批次 {mid_id}"
                elif a["check"] == "F08_trace_recognition_run":
                    a["expected"] = a["actual"] = mid_id
            for h in f08["http_responses"]:
                if h["path"].startswith("/api/v1/finance/revenue-runs/"):
                    h["path"] = f"/api/v1/finance/revenue-runs/{mid_id}"
            with self.assertRaisesRegex(ValueError, "revenue_run_id|required UI step"):
                ro.validate_operations_data(
                    bad_mid, expected_ids=ro.SCOPES["remaining-all"],
                    candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA,
                    uat_pr=120, runner_sha=RUNNER_SHA,
                )

            # Finding 2a: UC-15.exception heading only or 9999 TWD rejected
            bad_exc = deepcopy(next(x for x in base["items"] if x["id"] == "UC-15.exception"))
            next(a for a in bad_exc["assertions"] if a["check"] == "uc15_unmatched_discrepancy").update(actual="差異")
            with self.assertRaises(ValueError):
                ro._validate_item(bad_exc, expected_ids, images, None, {})
            bad_exc2 = deepcopy(next(x for x in base["items"] if x["id"] == "UC-15.exception"))
            next(a for a in bad_exc2["assertions"] if a["check"] == "uc15_unmatched_discrepancy").update(actual="unmatched_settlement · 0 TWD · 9999 TWD · open")
            with self.assertRaises(ValueError):
                ro._validate_item(bad_exc2, expected_ids, images, None, {})

            # Finding 2b: F03 duplicate model or wrong status rejected
            bad_f03 = deepcopy(next(x for x in base["items"] if x["id"] == "F03"))
            next(a for a in bad_f03["assertions"] if a["check"] == "F03_needs_review_visible").update(
                expected="待確認模型 · 符合資格 · 符合目前規則", actual="待確認模型 · 符合資格 · 符合目前規則",
            )
            with self.assertRaises(ValueError):
                ro._validate_item(bad_f03, expected_ids, images, None, {})

            # Finding 2c: flow-model upgrade_effective not started or missing decision detail GET rejected
            bad_fm = deepcopy(next(x for x in base["items"] if x["id"] == "flow-model"))
            next(a for a in bad_fm["assertions"] if a["check"] == "upgrade_effective").update(
                expected="契約生效 尚未開始", actual="契約生效 尚未開始",
            )
            with self.assertRaises(ValueError):
                ro._validate_item(bad_fm, expected_ids, images, None, {})
            bad_fm2 = deepcopy(next(x for x in base["items"] if x["id"] == "flow-model"))
            bad_fm2["http_responses"] = [h for h in bad_fm2["http_responses"] if not h["path"].startswith("/api/v1/decision-cases/")]
            with self.assertRaises(ValueError):
                ro._validate_item(bad_fm2, expected_ids, images, None, {})

            # Finding 2d: UC-16.entry missing service line & UC-21.recovered colliding refund ID rejected
            bad_16 = deepcopy(next(x for x in base["items"] if x["id"] == "UC-16.entry"))
            next(a for a in bad_16["assertions"] if a["check"] == "uc16_service_line_visible").update(actual="missing")
            with self.assertRaises(ValueError):
                ro._validate_item(bad_16, expected_ids, images, None, {})
            bad_21 = deepcopy(next(x for x in base["items"] if x["id"] == "UC-21.recovered"))
            bad_21["original_ids"]["kpi_refund_source_id"] = bad_21["original_ids"]["recoverable_delivery"]
            with self.assertRaises(ValueError):
                ro._validate_item(bad_21, expected_ids, images, None, {})

            # Finding 3: UC-17.recovered neutral status with AML hit marker rejected
            bad_17 = deepcopy(next(x for x in base["items"] if x["id"] == "UC-17.recovered"))
            next(a for a in bad_17["assertions"] if a["check"] == "uc17_neutral_status_only").update(
                expected="申請檢核狀態 疑似洗錢 命中", actual="申請檢核狀態 疑似洗錢 命中",
            )
            with self.assertRaises(ValueError):
                ro._validate_item(bad_17, expected_ids, images, None, {})

            # Finding 4: UC-15.recovered mutated recognition_id rejected via handoff
            bad_rec = deepcopy(base)
            next(x for x in bad_rec["items"] if x["id"] == "UC-15.recovered")["original_ids"]["recognition_id"] = "11111111-2222-3333-4444-555555555555"
            with self.assertRaisesRegex(ValueError, "recognition_id"):
                ro.validate_operations_data(
                    bad_rec, expected_ids=ro.SCOPES["remaining-all"],
                    candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA,
                    uat_pr=120, runner_sha=RUNNER_SHA,
                )

            # Commit A2: duplicate valid drill heading (2x) and audit_plans_heading (2x) pass; mutating any single occurrence fails
            dup_base = deepcopy(base)
            kpi_item = next(x for x in dup_base["items"] if x["id"] == "KPI-valid_delivery_rate")
            drill_orig = next(a for a in kpi_item["assertions"] if a["kind"] == "dom" and a["check"] == "drill heading")
            kpi_item["assertions"].append(deepcopy(drill_orig))
            audit_item = next(x for x in dup_base["items"] if x["id"] == "UC-20.recovered")
            audit_orig = next(a for a in audit_item["assertions"] if a["kind"] == "dom" and a["check"] == "audit_plans_heading")
            audit_item["assertions"].append(deepcopy(audit_orig))
            # Secondary-needle checks allow primary in expected and both primary+secondary in actual
            uc21_exc = next(x for x in dup_base["items"] if x["id"] == "UC-21.exception")
            uc21_dom = next(a for a in uc21_exc["assertions"] if a["kind"] == "dom" and a["check"] == "uc21_still_unknown_not_failed")
            uc21_dom["expected"] = "includes 結果未知"
            uc21_dom["actual"] = f"結果未知 原物件 ID {uc21_exc['original_ids']['unknown_delivery']}"
            uc16_ent = next(x for x in dup_base["items"] if x["id"] == "UC-16.entry")
            uc16_dom = next(a for a in uc16_ent["assertions"] if a["kind"] == "dom" and a["check"] == "uc16_service_line_visible")
            uc16_dom["expected"] = f"includes {uc16_ent['original_ids']['invoice_line_id']}"
            uc16_dom["actual"] = f"{uc16_ent['original_ids']['invoice_line_id']} 34285.71 TWD"
            fp_item = next(x for x in dup_base["items"] if x["id"] == "flow-private")
            fp_item["original_ids"]["publication_id"] = "00000000-0000-4000-8000-000000000009"
            fp_dom = next(a for a in fp_item["assertions"] if a["kind"] == "dom" and a["check"] == "private_delivery_visible")
            fp_dom["expected"] = f"includes {fp_item['original_ids']['delivery_id']}"
            fp_dom["actual"] = f"發布 {fp_item['original_ids']['publication_id']} 交付 {fp_item['original_ids']['delivery_id']}"
            ro.validate_operations_data(
                dup_base, expected_ids=ro.SCOPES["remaining-all"],
                candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA,
                uat_pr=120, runner_sha=RUNNER_SHA,
            )
            for target_id, target_check, bad_val in [
                ("KPI-valid_delivery_rate", "drill heading", "錯誤標題"),
                ("UC-20.recovered", "audit_plans_heading", "錯誤稽核標題"),
            ]:
                for occ_idx in (0, 1):
                    mut = deepcopy(dup_base)
                    t_item = next(x for x in mut["items"] if x["id"] == target_id)
                    matches = [a for a in t_item["assertions"] if a["kind"] == "dom" and a["check"] == target_check]
                    matches[occ_idx]["expected"] = bad_val
                    matches[occ_idx]["actual"] = bad_val
                    with self.assertRaises(ValueError, msg=f"{target_id}/{target_check}[{occ_idx}] mutation should fail"):
                        ro._validate_item(t_item, expected_ids, images, None, {})
            for target_id, target_check, bad_actual in [
                ("UC-21.exception", "uc21_still_unknown_not_failed", "結果未知"),
                ("UC-16.entry", "uc16_service_line_visible", f"{uc16_ent['original_ids']['invoice_line_id']} 0 TWD"),
                ("flow-private", "private_delivery_visible", f"交付 {fp_item['original_ids']['delivery_id']}"),
            ]:
                mut = deepcopy(dup_base)
                t_item = next(x for x in mut["items"] if x["id"] == target_id)
                next(a for a in t_item["assertions"] if a["kind"] == "dom" and a["check"] == target_check)["actual"] = bad_actual
                with self.assertRaises(ValueError, msg=f"{target_id}/{target_check} missing secondary needle should fail"):
                    ro._validate_item(t_item, expected_ids, images, None, {})

        # Reject historical a8570091 artifact if cached locally
        a857_path = Path("/tmp/ux4-dev9-antigravity-a8570091/rem/evidence/operations.json")
        if a857_path.exists():
            a857_ops = json.loads(a857_path.read_text(encoding="utf-8"))
            with self.assertRaises(ValueError):
                ro.validate_operations_data(
                    a857_ops,
                    expected_ids=ro.SCOPES["remaining-all"],
                    candidate_sha=ro.EXPECTED_TOOL_SHA,
                    product_sha=ro.EXPECTED_PRODUCT_SHA,
                    uat_pr=120,
                    runner_sha="a85700919c8aac0dc1518b9589859e2e9f8946c0",
                )

    def test_pr625_round2_findings_1_to_4_regressions_and_rejects_4d7323fe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "rem"
            root.mkdir(parents=True)
            base, _, _ = _build_bundle(root, "remaining-all")
            expected_ids = set(ro.SCOPES["remaining-all"])
            images = base["images"]

            def _item(iid: str, mutator):
                it = deepcopy(next(x for x in base["items"] if x["id"] == iid))
                mutator(it)
                return it

            # Finding 1 (P1): UC-19.entry rejects marketing / blank review_due / wrong valid_until / staff_id mismatch
            for desc, fn in [
                ("marketing_role", lambda it: next(a for a in it["assertions"] if a["check"] == "uc19_signer_roles_visible").update(expected="marketing", actual="marketing")),
                ("blank_review_due", lambda it: next(a for a in it["assertions"] if a["check"] == "uc19_review_due_visible").update(actual="複核期限 —")),
                ("wrong_valid_until", lambda it: next(a for a in it["assertions"] if a["check"] == "uc19_qual_valid_until").update(actual="2099-01-01T00:00:00+00:00")),
                ("inverted_dates", lambda it: it["original_ids"].update(qualification_effective_at="2028-12-27T00:00:00+00:00")),
                ("http_unbound_staff", lambda it: it["original_ids"].update(staff_id="00000000-0000-4000-8000-0000000000ff")),
            ]:
                with self.assertRaises(ValueError, msg=f"UC-19.entry {desc} must fail"):
                    ro._validate_item(_item("UC-19.entry", fn), expected_ids, images, None, {})
            # Handoff: UC-19.entry.staff_id must match UC-19.normal.staff_id
            bad_ho = deepcopy(base)
            u19e = next(x for x in bad_ho["items"] if x["id"] == "UC-19.entry")
            new_sid = "00000000-0000-4000-8000-0000000000e9"
            u19e["original_ids"]["staff_id"] = new_sid
            for a in u19e["assertions"]:
                if a["check"] == "uc19_signer_id_visible":
                    a["expected"] = a["actual"] = f"人員 ID {new_sid}・版本 1"
            for h in u19e["http_responses"]:
                if h["path"].startswith("/api/v1/people/staff/"):
                    h["path"] = f"/api/v1/people/staff/{new_sid}"
            with self.assertRaisesRegex(ValueError, "staff_id|required UI step"):
                ro.validate_operations_data(
                    bad_ho, expected_ids=ro.SCOPES["remaining-all"],
                    candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA,
                    uat_pr=120, runner_sha=RUNNER_SHA,
                )

            # Finding 2 (P1): UC-17.normal rejects missing/echoed/wrong restricted evidence preview
            for desc, fn in [
                ("missing_ev_id", lambda it: it.update(assertions=[a for a in it["assertions"] if a["check"] != "uc17_restricted_evidence_id"])),
                ("echoed_reason", lambda it: (it["original_ids"].update(restricted_evidence_preview="uc17_edd_review"), next(a for a in it["assertions"] if a["check"] == "uc17_restricted_evidence_preview").update(expected="uc17_edd_review", actual="uc17_edd_review"))),
                ("wrong_preview", lambda it: next(a for a in it["assertions"] if a["check"] == "uc17_restricted_evidence_preview").update(actual="WRONG")),
            ]:
                with self.assertRaises(ValueError, msg=f"UC-17.normal {desc} must fail"):
                    ro._validate_item(_item("UC-17.normal", fn), expected_ids, images, None, {})

            # Finding 3a (P2): UC-21.return rejects wrong handoff role / missing timeline / resubmit button
            for desc, fn in [
                ("wrong_role", lambda it: next(a for a in it["assertions"] if a["check"] == "uc21_handoff_role").update(expected="待業務人員接手", actual="待業務人員接手")),
                ("missing_lookup", lambda it: next(a for a in it["assertions"] if a["check"] == "uc21_lookup_timeline_entry").update(actual="無紀錄")),
                ("missing_handoff", lambda it: next(a for a in it["assertions"] if a["check"] == "uc21_handoff_timeline_entry").update(actual="無交接")),
                ("has_resubmit", lambda it: next(a for a in it["assertions"] if a["check"] == "uc21_return_no_resubmit").update(expected=1, actual=1)),
            ]:
                with self.assertRaises(ValueError, msg=f"UC-21.return {desc} must fail"):
                    ro._validate_item(_item("UC-21.return", fn), expected_ids, images, None, {})

            # Finding 3b (P2): UC-20.return rejects wrong owner
            with self.assertRaises(ValueError):
                ro._validate_item(
                    _item("UC-20.return", lambda it: next(a for a in it["assertions"] if a["check"] == "uc20_finding_owner").update(expected="責任人 其他", actual="責任人 其他")),
                    expected_ids, images, None, {},
                )

            # Finding 3c (P2): UC-20.entry rejects bad scope_sha256 / approval / out-of-scope sample
            for desc, fn in [
                ("bad_sha", lambda it: it["original_ids"].update(scope_sha256="f" * 64)),
                ("wrong_approval", lambda it: next(a for a in it["assertions"] if a["check"] == "uc20_scope_approved").update(expected="核定 fake", actual="核定 fake")),
                ("sample_outside_scope", lambda it: next(a for a in it["assertions"] if a["check"] == "uc20_sample_in_scope").update(actual="其他主體 outside-uuid")),
            ]:
                with self.assertRaises(ValueError, msg=f"UC-20.entry {desc} must fail"):
                    ro._validate_item(_item("UC-20.entry", fn), expected_ids, images, None, {})

            # Finding 3d (P2): F10 rejects 9999.00, 尚未生效, 失敗, 1 model
            for desc, fn in [
                ("wrong_total", lambda it: next(a for a in it["assertions"] if a["check"] == "F10_total_amount").update(expected="9999.00 TWD", actual="9999.00 TWD")),
                ("not_effective", lambda it: next(a for a in it["assertions"] if a["check"] == "F10_contract_effective").update(expected="尚未生效", actual="尚未生效")),
                ("sync_failed", lambda it: next(a for a in it["assertions"] if a["check"] == "F10_legendflow_sync").update(actual=f"失敗 synthetic-legendflow:{it['original_ids']['application_id']}")),
                ("single_model", lambda it: next(a for a in it["assertions"] if a["check"] == "F10_models_count").update(expected=1, actual=1)),
            ]:
                with self.assertRaises(ValueError, msg=f"F10 {desc} must fail"):
                    ro._validate_item(_item("F10", fn), expected_ids, images, None, {})

            # Finding 3e (P2): F15 & UC-16.recovered reject 外部失敗
            for iid, chk in (("F15", "F15_confirmed_state"), ("UC-16.recovered", "uc16_confirmed_state")):
                with self.assertRaises(ValueError, msg=f"{iid} must reject 外部失敗"):
                    ro._validate_item(
                        _item(iid, lambda it, c=chk: next(a for a in it["assertions"] if a["check"] == c).update(expected="外部失敗", actual="外部失敗")),
                        expected_ids, images, None, {},
                    )

            # Finding 3f (P2): UC-20.recovered rejects finding not closed / plan still 證據已封存
            for desc, fn in [
                ("not_closed", lambda it: next(a for a in it["assertions"] if a["check"] == "uc20_finding_closed").update(expected="UX4 合成缺失項目 · 中 · 退回補正", actual="UX4 合成缺失項目 · 中 · 退回補正")),
                ("still_sealed", lambda it: next(a for a in it["assertions"] if a["check"] == "uc20_plan_report_issued").update(actual="專案 · 證據已封存 · 報告已留存")),
            ]:
                with self.assertRaises(ValueError, msg=f"UC-20.recovered {desc} must fail"):
                    ro._validate_item(_item("UC-20.recovered", fn), expected_ids, images, None, {})

            # Finding 4 (P3): Every cited key must be bound; forms.assessment_id removed from required keys
            self.assertNotIn("assessment_id", ro.ITEM_CONTRACTS["forms"]["required_original_id_keys"])
            for iid, key, bad_val in [
                ("F01", "approval_id", "00000000-0000-4000-8000-0000000000ff"),
                ("F02", "isolated_id", "00000000-0000-4000-8000-0000000000ff"),
                ("F04", "event_id", "00000000-0000-4000-8000-0000000000ff"),
                ("F04", "review_case_id", "00000000-0000-4000-8000-0000000000ff"),
                ("forms", "preview_sha256", "f" * 64),
                ("F15", "preview_sha256", "f" * 64),
                ("UC-20.entry", "scope_sha256", "f" * 64),
                ("midnight", "payment_ids", ["00000000-0000-4000-8000-0000000000ff"] * 3),
                ("UC-19.entry", "staff_id", "00000000-0000-4000-8000-0000000000ff"),
            ]:
                with self.assertRaises(ValueError, msg=f"{iid}.{key} mutation must fail"):
                    ro._validate_item(_item(iid, lambda it, k=key, v=bad_val: it["original_ids"].update({k: v})), expected_ids, images, None, {})

        # Reject historical 4d7323fe artifact if cached locally
        zip_4d = Path("/tmp/ux4-dev9-antigravity-4d7323fe/rem.zip")
        if zip_4d.exists():
            with ZipFile(zip_4d) as zf:
                ops_4d = json.loads(zf.read("evidence/operations.json"))
            with self.assertRaises(ValueError):
                ro.validate_operations_data(
                    ops_4d,
                    expected_ids=ro.SCOPES["remaining-all"],
                    candidate_sha=ro.EXPECTED_TOOL_SHA,
                    product_sha=ro.EXPECTED_PRODUCT_SHA,
                    uat_pr=120,
                    runner_sha="4d7323fe1dff27e94b4bc9dff60ca22c20a150af",
                )

    def test_pr625_r3_screen_state_parity_with_operations_mjs(self) -> None:
        script = (
            "import { SEVEN_SCREEN_STATES, SCREEN_STATE_COVERAGE } from './operations.mjs';"
            "console.log(JSON.stringify({ states: SEVEN_SCREEN_STATES, coverage: SCREEN_STATE_COVERAGE }));"
        )
        proc = subprocess.run(["node", "--input-type=module", "-e", script], cwd=HERE, capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["states"], list(ro.SEVEN_SCREEN_STATES))
        self.assertEqual(data["coverage"], json.loads(json.dumps(ro.SCREEN_STATE_COVERAGE)))

    def test_pr625_r3_expected_clauses_and_screen_state_coverage_integrity(self) -> None:
        # 1. Clause definition self-verification catches missing/altered verbatim text and unlinked handoff proof
        matrix_path = REPO_ROOT / "tests/e2e/ux4_uat/windows/manual_matrix.json"
        matrix = json.loads(matrix_path.read_text(encoding="utf-8"))
        self.assertEqual(set(ro.EXPECTED_CLAUSES), set(ro.SCOPES["remaining-all"]))
        for iid in ro.SCOPES["remaining-all"]:
            self.assertEqual(ro.EXPECTED_CLAUSES[iid]["expected"], matrix[iid]["expected"])

        orig_f15 = ro.EXPECTED_CLAUSES["F15"]
        try:
            # Altered expected character
            ro.EXPECTED_CLAUSES["F15"] = {**orig_f15, "expected": orig_f15["expected"] + "。"}
            with self.assertRaises(ValueError):
                ro._verify_expected_clauses_definition()
            # Dropped clause
            ro.EXPECTED_CLAUSES["F15"] = {**orig_f15, "clauses": orig_f15["clauses"][:-1]}
            with self.assertRaises(ValueError):
                ro._verify_expected_clauses_definition()
            # Unlinked handoff_proof
            bad_clause = {**orig_f15["clauses"][0], "handoff_proof": ("F01", ("nonexistent_a", "nonexistent_b"))}
            ro.EXPECTED_CLAUSES["F15"] = {**orig_f15, "clauses": (bad_clause, *orig_f15["clauses"][1:])}
            with self.assertRaises(ValueError):
                ro._verify_expected_clauses_definition()
        finally:
            ro.EXPECTED_CLAUSES["F15"] = orig_f15
        ro._verify_expected_clauses_definition()

        # 2. Missing clause check / role / HTTP rejected at runtime validation
        def _item(iid: str, mut=None):
            imgs: dict[str, str] = {}
            it = _make_item(iid, imgs, None)
            if mut:
                mut(it)
            return it, imgs

        it, imgs = _item("F15", lambda x: x.update(assertions=[a for a in x["assertions"] if a["check"] != "F15_pending_actors"]))
        with self.assertRaisesRegex(ValueError, "missing passing check|F15_pending_actors"):
            ro._validate_item(it, {"F15"}, imgs, None, {})
        it, imgs = _item("F15", lambda x: x.update(expected=x["expected"][:-1]))
        with self.assertRaisesRegex(ValueError, "expected text mismatch"):
            ro._validate_item(it, {"F15"}, imgs, None, {})

        # 3. 7-state SCREEN_STATE_COVERAGE validation rejects missing / omitted / overlapping / false-full / fake-verified
        for desc, mut in [
            ("missing", lambda x: x.pop("screen_state_coverage")),
            ("omit_unverified", lambda x: x["screen_state_coverage"]["unverified"].pop("載入中")),
            ("overlap", lambda x: x["screen_state_coverage"]["verified"].update({"載入中": "fake"})),
            ("false_full", lambda x: x["screen_state_coverage"].update(not_claimed_full=False)),
            ("fake_verified", lambda x: (x["screen_state_coverage"]["unverified"].pop("載入中"), x["screen_state_coverage"]["verified"].update({"載入中": "fake"}))),
        ]:
            it, imgs = _item("F02", mut)
            with self.subTest(desc=desc), self.assertRaises(ValueError):
                ro._validate_item(it, {"F02"}, imgs, None, {})

        # 4. Rendered markdown tables contain all 89 items and all 15 7-state F items
        clause_md = ro.format_expected_clauses_markdown({"F15": "passed"})
        for iid in ro.SCOPES["remaining-all"]:
            self.assertIn(f"`{iid}`", clause_md)
        self.assertIn("`passed`", clause_md)
        state_md = ro.format_screen_state_coverage_markdown()
        for iid in ro.SCREEN_STATE_COVERAGE:
            self.assertIn(f"`{iid}`", state_md)
        self.assertIn("不得宣稱已完整涵蓋 7 種狀態", state_md)

    def test_render_screen_states_preserves_unobserved_and_partial_states(self) -> None:
        ops, _, _ = _build_bundle(self.tmp, "remaining-all")
        items = {it["id"]: it for it in ops["items"]}
        for iid in ("F06", "F07", "F11"):
            item = items[iid]
            if iid == "F06":
                item.update(_make_item(iid, ops["images"], None, status="not_run"))
            elif iid == "F07":
                item.update(status="not_run", missing_prerequisites=["fixture"], not_run_reason="fixture", assertions=[])
            item["screen_state_coverage"] = ro._build_default_screen_state_coverage(
                iid, item["status"], item["assertions"])
        path = self.tmp / "operations.json"
        path.write_text(json.dumps(ops), encoding="utf-8")
        args = ["--render-screen-states", "--ops-json", str(path), "--runner-sha", RUNNER_SHA]
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            self.assertEqual(ro.run_cli(args), 0)
        rows = {line.split(" | ")[0]: line for line in output.getvalue().splitlines()}
        for iid in ("F06", "F07"):
            self.assertIn("| `not_run` | 無 | **正常**（本輪項目狀態為 not_run", rows[f"| `{iid}`"])
        self.assertIn("| `not_run` | **正常**", rows["| `F11`"])
        self.assertIn("| `passed` | **正常**", rows["| `F02`"])
        with patch("sys.stderr", new_callable=io.StringIO) as errors:
            self.assertEqual(ro.run_cli([*args[:-1], "1" * 40]), 1)
            self.assertIn("runner_sha mismatch", errors.getvalue())
            ops["items"].append(items["F06"])
            path.write_text(json.dumps(ops), encoding="utf-8")
            self.assertEqual(ro.run_cli(args), 1)
            self.assertIn("duplicate item id", errors.getvalue())

    def test_pr625_r3_abc_verifier_negatives_and_kpi_uuid_swap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            ops, _receipt, _sha = _build_bundle(folder, scope="remaining-all")
            expected_ids = set(ro.SCOPES["remaining-all"])
            images = ops["images"]

            def _item(iid: str, mut=None):
                base_it = next(x for x in ops["items"] if x["id"] == iid)
                it = deepcopy(base_it)
                if mut:
                    mut(it)
                return it

            def _assert_rejected(iid: str, desc: str, mut, pattern: str | None = None):
                it = _item(iid, mut)
                if pattern:
                    with self.subTest(item=iid, case=desc), self.assertRaisesRegex(ValueError, pattern):
                        ro._validate_item(it, expected_ids, images, folder, {})
                else:
                    with self.subTest(item=iid, case=desc), self.assertRaises(ValueError):
                        ro._validate_item(it, expected_ids, images, folder, {})

            # A1 F15
            _assert_rejected("F15", "same_actor", lambda it: it["original_ids"].update(pending_approved_by=it["original_ids"]["pending_prepared_by"]))
            _assert_rejected("F15", "maker_sees_approve", lambda it: next(a for a in it["assertions"] if a["check"] == "F15_pending_maker_cannot_approve").update(actual=1))
            _assert_rejected("F15", "missing_pending_actors", lambda it: it.update(assertions=[a for a in it["assertions"] if a["check"] != "F15_pending_actors"]))

            # A2 F18
            _assert_rejected("F18", "owner_can_close", lambda it: next(a for a in it["assertions"] if a["check"] == "F18_owner_cannot_close").update(actual=1))
            _assert_rejected("F18", "same_rem_close_actor", lambda it: it["original_ids"].update(close_reviewer_actor_id=it["original_ids"]["remediation_actor_id"]))
            _assert_rejected("F18", "missing_evidence_pack", lambda it: it.update(assertions=[a for a in it["assertions"] if a["check"] != "F18_evidence_pack"]))

            # A3 F10
            _assert_rejected("F10", "bad_rejected_status", lambda it: next(a for a in it["assertions"] if a["check"] == "F10_rejected_status").update(actual="核准"))
            _assert_rejected("F10", "orig_not_effective", lambda it: next(a for a in it["assertions"] if a["check"] == "F10_original_contract_effective").update(actual="terminated"))
            _assert_rejected("F10", "orig_terminated", lambda it: next(a for a in it["assertions"] if a["check"] == "F10_original_not_terminated").update(actual="2026-12-27"))

            # A4 F21
            _assert_rejected("F21", "unavail_zero", lambda it: next(a for a in it["assertions"] if a["check"] == "F21_unavailable_metric").update(expected="0", actual="0"))
            _assert_rejected("F21", "bad_midnight_before_total", lambda it: next(a for a in it["assertions"] if a["check"] == "F21_midnight_before_total").update(expected=0, actual=0))
            _assert_rejected("F21", "bad_midnight_after_total", lambda it: next(a for a in it["assertions"] if a["check"] == "F21_midnight_after_total").update(expected=999, actual=999))

            # B5 UC-16.normal
            _assert_rejected("UC-16.normal", "bad_amount", lambda it: next(a for a in it["assertions"] if a["check"] == "uc16_pending_amount").update(expected="999 TWD ／ —", actual="999 TWD ／ —"))
            _assert_rejected("UC-16.normal", "missing_alloc", lambda it: next(a for a in it["assertions"] if a["check"] == "uc16_pending_allocation_row").update(actual="other row"))
            _assert_rejected("UC-16.normal", "same_actor", lambda it: it["original_ids"].update(approved_by=it["original_ids"]["prepared_by"]))

            # B6 KPIs: fake UUID swap on all UUIDs must fail both _validate_item (records binding) and _validate_handoffs
            fake_uuid = "ffffffff-ffff-4fff-8fff-ffffffffffff"
            for iid, key in [
                ("KPI-refund_completion_time", "refund_id"),
                ("KPI-automatic_reconciliation_rate", "settlement_import_id"),
                ("F21", "settlement_import_id"),
            ]:
                bad_ops = deepcopy(ops)
                target = next(x for x in bad_ops["items"] if x["id"] == iid)
                old_id = str(target["original_ids"][key])
                target["original_ids"][key] = fake_uuid
                target["original_ids"]["records"] = [{"id": "rec-1", "sources": [fake_uuid]}]
                for a in target["assertions"]:
                    if isinstance(a.get("expected"), str):
                        a["expected"] = a["expected"].replace(old_id, fake_uuid)
                    if isinstance(a.get("actual"), str):
                        a["actual"] = a["actual"].replace(old_id, fake_uuid)
                for h in target["http_responses"]:
                    if isinstance(h.get("path"), str):
                        h["path"] = h["path"].replace(old_id, fake_uuid)
                with self.subTest(item=iid, case="fake_uuid_swap"), self.assertRaises(ValueError):
                    ro.validate_operations_data(
                        bad_ops,
                        expected_ids=ro.SCOPES["remaining-all"],
                        candidate_sha=ro.EXPECTED_TOOL_SHA,
                        product_sha=ro.EXPECTED_PRODUCT_SHA,
                        uat_pr=ro.EXPECTED_UAT_PR,
                        runner_sha=RUNNER_SHA,
                        folder=folder,
                    )
            _assert_rejected("KPI-valid_delivery_rate", "dup_receipt_count", lambda it: next(a for a in it["assertions"] if a["check"] == "kpi_receipt_dom_count").update(actual=2))
            _assert_rejected("KPI-valid_delivery_rate", "missing_receipt_source", lambda it: it.update(assertions=[a for a in it["assertions"] if a["check"] != "kpi_bound_source_visible"]))

            # B7 flow-model
            _assert_rejected("flow-model", "missing_receipt_id", lambda it: it["original_ids"].pop("receipt_id"))
            _assert_rejected("flow-model", "not_delivered", lambda it: next(a for a in it["assertions"] if a["check"] == "model_delivery_state").update(actual="目前狀態：accepted"))
            _assert_rejected("flow-model", "multi_delivery", lambda it: next(a for a in it["assertions"] if a["check"] == "model_pub_single_delivery").update(actual=2))
            _assert_rejected("flow-model", "same_preceding_contract", lambda it: it["original_ids"].update(preceding_contract_id=it["original_ids"]["contract_id"]))

            # B8 F02
            _assert_rejected("F02", "missing_pending_product", lambda it: it.update(assertions=[a for a in it["assertions"] if a["check"] != "F02_pending_product"]))
            _assert_rejected("F02", "wrong_quarantined_state", lambda it: next(a for a in it["assertions"] if a["check"] == "F02_quarantined_state").update(actual="正常"))

            # C UC-21.entry & F12
            _assert_rejected("UC-21.entry", "unauth_item_visible", lambda it: next(a for a in it["assertions"] if a["check"] == "uc21_no_unauthorized_work_items").update(actual=1))
            _assert_rejected("UC-21.entry", "member_a_not_denied", lambda it: next(a for a in it["assertions"] if a["check"] == "uc21_unauthorized_role_denied").update(actual="我的工作"))
            _assert_rejected("UC-21.entry", "member_a_nonzero_items", lambda it: next(a for a in it["assertions"] if a["check"] == "uc21_unauthorized_zero_work_items").update(actual=1))
            _assert_rejected("F12", "member_a_sees_b_contract", lambda it: next(a for a in it["assertions"] if a["check"] == "F12_member_a_no_b_contract").update(actual=1))
            _assert_rejected("F12", "missing_member_a_isolated", lambda it: it.update(assertions=[a for a in it["assertions"] if a["check"] != "F12_member_a_isolated"]))

            # Full 89-item bundle passes integrity validation (88 passed + frozen F13 product failure)
            res = ro.validate_operations_data(
                ops,
                expected_ids=ro.SCOPES["remaining-all"],
                candidate_sha=ro.EXPECTED_TOOL_SHA,
                product_sha=ro.EXPECTED_PRODUCT_SHA,
                uat_pr=ro.EXPECTED_UAT_PR,
                runner_sha=RUNNER_SHA,
                folder=folder,
            )
            self.assertEqual(res["summary"]["passed"], 84)
            self.assertEqual(res["summary"]["failed"], 1)
            self.assertEqual(len(res["screen_state_coverage"]), 15)

    def test_dev10_codex738_mutation_rejections(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ux4-dev10-738-") as tmp:
            folder = Path(tmp)
            ops, _, _ = _build_bundle(folder, scope="remaining-all")

            fff = "00000000-0000-4000-8000-000000000fff"

            def _validate_copy(mutate) -> None:
                cand = deepcopy(ops)
                mutate(cand)
                ro.validate_operations_data(
                    cand,
                    expected_ids=ro.SCOPES["remaining-all"],
                    candidate_sha=ro.EXPECTED_TOOL_SHA,
                    product_sha=ro.EXPECTED_PRODUCT_SHA,
                    uat_pr=ro.EXPECTED_UAT_PR,
                    runner_sha=RUNNER_SHA,
                    folder=folder,
                )

            def _check_accepted(label: str, mutate) -> None:
                with self.subTest(label):
                    _validate_copy(mutate)

            def _check_rejected(label: str, mutate) -> None:
                with self.subTest(label), self.assertRaises(ValueError, msg=f"expected rejection for {label}"):
                    _validate_copy(mutate)

            def _item(o, iid):
                return next(x for x in o["items"] if x["id"] == iid)

            def _screen(o, iid, check, value):
                for a in _item(o, iid)["assertions"]:
                    if a["check"] == check:
                        a.update(expected=value, actual=value)

            # The complete handoffs in the base bundle are accepted. Each of these edits breaks one of them.
            _check_accepted("complete_bundle", lambda o: None)
            for change in (
                {"after_refund_version": 99}, {"receipt_id": "other"}, {"available": False}, {"submit_count_after": 2},
                {"submit_count_before": 0}, {"journal_ids_after": [fff]}, {"journal_ids_before": []},
                {"journal_ids_after": [_sample_value_for_id_key("journal_id"), fff]}, {"callback_refund_id": fff},
                {"refund_id": fff}, {"duplicate_status": "accepted"}, {"quarantined_status": "duplicate"},
                {"quarantined_event_id": "00000000-0000-4000-8000-0000000000d2"}, {"callback_event_id": None},
            ):
                _check_rejected(f"X8_replay_{change}", lambda o, change=change: _item(o, "X8")["original_ids"]["synthetic_webhook_replay"].update(change))
            for key in ("synthetic_webhook_replay", "pending_refund_id", "receipt_id", "journal_id"):
                _check_rejected(f"X8_without_{key}", lambda o, key=key: _item(o, "X8")["original_ids"].pop(key))
            _check_rejected("X8_other_pending_refund", lambda o: _item(o, "X8")["original_ids"].update(pending_refund_id=fff))
            _check_rejected("X8_pending_is_confirmed", lambda o: _item(o, "X8")["original_ids"].update(
                pending_refund_id=_item(o, "X8")["original_ids"]["confirmed_refund_id"]))
            for key, value in (("refund_version", 99), ("refund_id", fff), ("journal_id", fff)):
                _check_rejected(f"flow_control_other_{key}", lambda o, key=key, value=value: _item(o, "flow-control")["original_ids"].update({key: value}))
            for key in ("publication_id", "correction_publication_id", "withdrawn_publication_id", "unknown_delivery", "correction_id"):
                _check_rejected(f"F11_other_{key}", lambda o, key=key: _item(o, "F11")["original_ids"].update({key: fff}))
                _check_rejected(f"F11_without_{key}", lambda o, key=key: _item(o, "F11")["original_ids"].pop(key))
            _check_rejected("F11_claims_both_ends", lambda o: _item(o, "F11")["original_ids"].update(publication_state="withdrawn"))
            _check_rejected("F11_drops_the_missing_withdrawal", lambda o: _item(o, "F11")["original_ids"].pop("same_publication_withdrawal"))

            for iid, changes in (
                ("flow-control", {"recognition_id": fff}),
                ("flow-control", {"material_id": fff}),
                ("flow-control", {"audit_plan_version": 99}),
                ("UC-19.return", {"original_assignee_id": fff}),
                ("UC-19.return", {"original_assignee_id": _sample_value_for_id_key("reassigned_staff_id")}),
                ("F19", {"review_due_at": "2027-01-27T00:00:00+00:00"}),
                ("UC-19.exception", {"period": "2026-11"}),
                ("UC-19.exception", {"period": None}),
                ("X9", {"case_version": 99}),
                ("X9", {"cross_tenant_id": None}),
            ):
                _check_rejected(f"{iid}_{changes}", lambda o, iid=iid, changes=changes: next(x for x in o["items"] if x["id"] == iid)["original_ids"].update(changes))
            # Finding 5: UC-19.exception mutated report_version_id
            _check_rejected("UC-19.exception_report_version_mismatch", lambda o: next(x for x in o["items"] if x["id"] == "UC-19.exception")["original_ids"].update(report_version_id="00000000-0000-4000-8000-000000000fff"))
            # Finding 5: UC-19.return deleted POST evidence_id
            _check_rejected("UC-19.return_missing_evidence_id", lambda o: next(r for r in next(x for x in o["items"] if x["id"] == "UC-19.return")["http_responses"] if r["method"] == "POST")["request_body"].pop("evidence_id", None))
            # Finding 5: UC-19.return=not_run while F19=passed
            def _mut_uc19_ret_nr(o):
                it = next(x for x in o["items"] if x["id"] == "UC-19.return")
                it["status"] = "not_run"
                it["not_run_reason"] = "missing second signer"
                it["missing_prerequisites"] = ["second signer"]
                it["http_responses"] = []
            _check_rejected("UC-19.return_not_run_with_F19_passed", _mut_uc19_ret_nr)
            # bf4993d7 regression: UC-19.return data assertion expected/actual must match as dicts, not str vs dict
            def _mut_uc19_data_type(o):
                it = next(x for x in o["items"] if x["id"] == "UC-19.return")
                row = next(a for a in it["assertions"] if a["check"] == "uc19_recuse_refreshed_unassigned")
                row["expected"] = "revision=2, assignee_id=null"
            _check_rejected("UC-19.return_data_str_vs_dict", _mut_uc19_data_type)
            # bf4993d7 regression: F19_review_due_visible rejects blank dash
            _check_rejected("F19_blank_review_due", lambda o: next(a for a in next(x for x in o["items"] if x["id"] == "F19")["assertions"] if a["check"] == "F19_review_due_visible").update(actual="複核期限 —"))
            # Finding 6: X3 DOM says 適合度詳情 適合 (not 不適合)
            _check_rejected("X3_suitable_dom", lambda o: next(a for a in next(x for x in o["items"] if x["id"] == "X3")["assertions"] if a["check"] == "x3_assessment_visible").update(actual="適合度詳情 適合"))
            # Finding 6: flow-control mutated referred_payment_id or AML DOM "案件 0 筆"
            _check_rejected("flow_control_referred_payment_mismatch", lambda o: next(x for x in o["items"] if x["id"] == "flow-control")["original_ids"].update(referred_payment_id="00000000-0000-4000-8000-000000000fff"))
            _check_rejected("flow_control_aml_zero_cases", lambda o: next(a for a in next(x for x in o["items"] if x["id"] == "flow-control")["assertions"] if a["check"] == "flow_control_aml_case").update(actual="案件 0 筆"))
            # Finding 6: X9 unconfigured tenant-3-sales
            def _mut_x9(o):
                it = next(x for x in o["items"] if x["id"] == "X9")
                old = it["original_ids"]["cross_tenant_identity"]
                it["original_ids"]["cross_tenant_identity"] = "tenant-3-sales"
                it["roles_used"] = ["tenant-3-sales" if r == old else r for r in it["roles_used"]]
                for h in it["http_responses"]:
                    if h.get("role") == old:
                        h["role"] = "tenant-3-sales"
            _check_rejected("X9_unconfigured_tenant_3_sales", _mut_x9)

    def test_dev10_codex749_forged_passes_and_empty_handoffs(self) -> None:
        """Counterexamples from the #749 review: relabelled evidence must not raise the passed count."""
        fff = "00000000-0000-4000-8000-000000000fff"
        ops, _, _ = _build_bundle(self.tmp, "remaining-all")

        def validate(mutate) -> dict[str, object]:
            doc = deepcopy(ops)
            mutate({row["id"]: row for row in doc["items"]})
            return ro.validate_operations_data(
                doc, expected_ids=ro.SCOPES["remaining-all"], candidate_sha=ro.EXPECTED_TOOL_SHA,
                product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=ro.EXPECTED_UAT_PR, runner_sha=RUNNER_SHA,
            )

        def rejected(label: str, mutate, pattern: str) -> None:
            with self.subTest(label), self.assertRaisesRegex(ValueError, pattern):
                validate(mutate)

        def screen(row, check: str, value: object) -> None:
            for a in row["assertions"]:
                if a["check"] == check:
                    a.update(expected=value, actual=value)

        def promote(row) -> None:
            row.update(status="passed", not_run_reason=None, missing_prerequisites=[])

        validate(lambda items: None)

        # 2. Items the fixed product cannot exercise never pass, whatever their records claim.
        def forged_f05(items):
            promote(items["F05"])
            ids = items["F05"]["original_ids"]
            ids.update(draft_signature_id=ids["review_case_id"], draft_signed_sha256=ids["source_download_sha256"])

        def forged_f11(items):
            promote(items["F11"])
            items["F11"]["original_ids"]["publication_state"] = "withdrawn"
            screen(items["F11"], "F11_publication_state", "狀態：withdrawn")

        def forged_x8(items):
            row = items["X8"]
            promote(row)
            row["original_ids"]["synthetic_webhook_replay"].update(available=False, submit_count_after=2)
            refund = row["original_ids"]["confirmed_refund_id"]
            row["http_responses"].insert(-1, {"method": "POST", "path": f"/api/v1/finance/refunds/{refund}/replay", "status": 200,
                                              "role": "finance-operator", "request_body": {"reason": "synthetic"}})
            for n, r in enumerate(row["http_responses"], 1):
                r["sequence"] = n
            for check, value in (("x8_single_submission_after_replay", str(row["original_ids"]["receipt_id"])), ("x8_single_posting_after_replay", 1)):
                row["assertions"].append({"check": check, "kind": "dom", "passed": True, "expected": value, "actual": value})

        rejected("F05 reuses other IDs as a signature", forged_f05, "F05: cannot pass at M")
        rejected("F11 relabelled as withdrawn", forged_f11, "F11: cannot pass at M")
        rejected("X8 forged replay", forged_x8, "X8: no request contract")
        rejected("X7 relabelled", lambda items: promote(items["X7"]), "X7: cannot pass at M")

        # 2. X1 needs a separate delivery and receipt for every recipient.
        def x1(mutate):
            def run(items):
                row = items["X1"]
                mutate(row, row["original_ids"]["recipients"])
            return run

        def one_recipient_twice(items):
            row = items["X1"]
            ids = row["original_ids"]
            ids["recipients"][1] = {**ids["recipients"][0], "delivery_id": ids["publication_id"]}
            row["ui_interactions"][1]["detail"] = ids["publication_id"]

        rejected("X1 second delivery is the publication", one_recipient_twice, "X1")
        for iid in ("X1", "X10"):
            rejected(f"{iid} relabelled as not run", lambda items, iid=iid: items[iid].update(
                status="not_run", not_run_reason="缺少樣本", missing_prerequisites=["樣本"]), f"{iid}: the collector performs this operation")
        rejected("X1 count only", x1(lambda row, r: (row["original_ids"].update(recipients=r[:1]))), "X1: every recipient")
        for key in ("delivery_id", "customer_id", "receipt_id", "event_id"):
            rejected(f"X1 shared {key}", x1(lambda row, r, key=key: r[1].update({key: r[0][key]})), f"own {key}|every recipient")
        rejected("X1 second receipt never opened", x1(lambda row, r: row["ui_interactions"].pop()), "receipt must be opened")
        rejected("X1 second receipt not on screen", x1(lambda row, r: screen(row, "x1_recipient_2_receipt", f"回執 {fff} · 事件 {fff}")), "recipient 2")
        rejected("X1 other content", x1(lambda row, r: r[1].update(content_sha256="b" * 64)), "recipient 2")
        rejected("X1 undefined state", x1(lambda row, r: r[1].update(state=None)), "recipient 2")

        # 4. An unrelated click cannot replace the item's own operations.
        for iid in ("X3", "F07", "UC-19.exception", "UC-19.return", "F19", "flow-control", "X9", "UC-17.recovered", "F16", "KPI-refund_completion_time"):
            rejected(f"{iid} unrelated click", lambda items, iid=iid: items[iid].update(
                ui_interactions=[{"type": "click", "target": "無關"}]), re.escape(iid) + ": missing required UI step")
        for iid, index in (("X3", 0), ("UC-19.exception", 2), ("UC-19.return", 0), ("UC-19.return", 1), ("F19", 1), ("flow-control", 1), ("X9", 2)):
            rejected(f"{iid} step {index} on another record", lambda items, iid=iid, index=index: items[iid]["ui_interactions"][index].update(
                detail=fff), re.escape(iid) + ": missing required UI step")
        rejected("UC-19.return reversed steps", lambda items: items["UC-19.return"]["ui_interactions"].reverse(), "missing required UI step")
        rejected("X3 conclusion about another product", lambda items: screen(
            items["X3"], "x3_assessment_conclusion", "適合 其他標的：不適合"), "x3_assessment_conclusion")
        for check in ("x9_sales_denied_aml_case", "x9_sales_neutral_panel", "x9_cross_tenant_not_found"):
            for key in ("aml_case_id", "payment_id"):
                def leak(items, check=check, key=key):
                    row = items["X9"]
                    row["original_ids"]["payment_id"] = fff  # Tell the payment apart from the case.
                    a = next(a for a in row["assertions"] if a["check"] == check)
                    a["actual"] += " " + str(row["original_ids"][key])
                rejected(f"X9 {check} leaks {key}", leak, "leaked")

        # 5. A dependent item cannot outlive its prerequisite, and needs the same person, case and payment.
        for prerequisite, dependents in (
            ("UC-19.entry", "UC-19.normal|F19"), ("UC-19.normal", "UC-19.exception|UC-19.recovered"),
            ("UC-17.recovered", "F16|X9|flow-control"), ("UC-18.recovered", "F17|flow-control"),
            ("UC-20.recovered", "F18|flow-control"), ("UC-19.return", "F19"), ("UC-16.normal", "UC-16.exception|F15"),
        ):
            def skip(items, prerequisite=prerequisite):
                items[prerequisite].update(status="not_run", not_run_reason="未執行", missing_prerequisites=["fixture"],
                                           assertions=[], http_responses=[], ui_interactions=[], original_ids={})
            rejected(f"{prerequisite} skipped", skip, f"({dependents.replace('.', chr(92) + '.')}): cannot pass while prerequisite {re.escape(prerequisite)}")

        def blocked_chain(items):
            """What the collector writes: every dependent names the prerequisite that did not pass."""
            for iid, waiting in (("UC-20.return", None), ("UC-20.recovered", ["UC-20.return"]),
                                 ("F18", ["UC-20.recovered"]), ("flow-control", ["UC-20.recovered"])):
                items[iid].update(
                    status="not_run", assertions=[], http_responses=[], ui_interactions=[], original_ids={},
                    not_run_reason="fixture" if waiting is None else ro.BLOCKED_REASON_PREFIX + "、".join(waiting),
                    missing_prerequisites=waiting or ["fixture"],
                )
            items["F18"]["screen_state_coverage"] = ro._build_default_screen_state_coverage("F18", "not_run", [])

        self.assertEqual(validate(blocked_chain)["summary"]["not_run"], 8)

        def false_block(items):
            blocked_chain(items)
            items["flow-control"].update(not_run_reason=ro.BLOCKED_REASON_PREFIX + "UC-17.recovered", missing_prerequisites=["UC-17.recovered"])

        rejected("blocked by an item that passed", false_block, "flow-control: blocked reason")
        rejected("blocked item keeps evidence", lambda items: (blocked_chain(items), items["F18"]["original_ids"].update(audit_plan_id=fff)), "cannot claim evidence")
        rejected("no prerequisite to be blocked by", lambda items: items["X4"].update(
            status="not_run", not_run_reason=ro.BLOCKED_REASON_PREFIX + "F01", missing_prerequisites=["F01"],
            assertions=[], http_responses=[], ui_interactions=[], original_ids={}), "no prerequisite")
        rejected("UC-19.exception other assignee", lambda items: screen(
            items["UC-19.exception"], "uc19_signing_block", f"承辦 {fff}・本人簽署狀態：有未解除的標的利益衝突"), "uc19_signing_block")
        for value in (
            "origRowPresent=false; assignee_id=unrelated; allowed_actions=sign; origDomBlocked=true",
            "origRowPresent=true; assignee_id=none; allowed_actions=none; origDomBlocked=true",
        ):
            rejected(f"UC-19.return {value}", lambda items, value=value: screen(
                items["UC-19.return"], "uc19_original_assignee_cannot_process", value), "uc19_original_assignee_cannot_process")
        rejected("UC-19.return refreshed row differs", lambda items: screen(
            items["UC-19.return"], "uc19_assign_refreshed_new_assignee", {"revision": 3, "assignee_id": fff}), "recorded work item")
        rejected("F19 qualification since 1999", lambda items: items["F19"]["original_ids"].update(
            qualification_effective_at="1999-12-27T00:00:00+00:00"), "F19: qualification start")

        def f19_and_screen_1999(items):
            row = items["F19"]
            row["original_ids"]["qualification_effective_at"] = "1999-12-27T00:00:00+00:00"
            a = next(a for a in row["assertions"] if a["check"] == "F19_qual_effective_visible")
            a["actual"] = a["actual"].replace("2026/12/27", "1999/12/27")

        rejected("F19 disagrees with UC-19.entry", f19_and_screen_1999, "F19: inconsistent qualification_effective_at received from UC-19.entry")

        def edit_text(iid, check, old, new):
            def run(items):
                a = next(a for a in items[iid]["assertions"] if a["check"] == check)
                self.assertIn(old, a["actual"])
                a["actual"] = a["actual"].replace(old, new)
            return run

        payment = str(_sample_value_for_id_key("payment_id"))
        rejected("flow-control refund of another payment", edit_text("flow-control", "flow_control_refund", f"原付款 {payment}", f"原付款 {fff}"), "refund page must show")
        second = _reversal(2, "-35")
        row_text = f" {second['run_id']} {second['entry_id']} {second['recipient_id']} -35 TWD {second['adjustment_id']} · approved · -35 TWD"
        rejected("flow-control second reversal not read", lambda items: items["flow-control"].update(assertions=[
            a for a in items["flow-control"]["assertions"] if not a["check"].endswith("_2")]), "_2 must read")
        rejected("flow-control second reversal not recorded", lambda items: items["flow-control"]["original_ids"]["commission_reversals"].pop(), "do not match the approved reversals|row count")
        rejected("flow-control refund page lacks a reversal", edit_text("flow-control", "flow_control_refund", row_text, ""), "do not match the approved reversals")
        rejected("flow-control unapproved row", edit_text("flow-control", "flow_control_commission_trace", "· approved · -35", "· proposed · -35"), "do not match the approved reversals")

        # 6. A handoff keeps the evidence and the explicit nulls behind its reason.
        def handoff(iid):
            def run(items):
                if items[iid]["status"] != "not_run":
                    items[iid].update(status="not_run", missing_prerequisites=["fixture"])
                    _as_handoff(items[iid])
                    if iid in ro.SCREEN_STATE_COVERAGE:
                        items[iid]["screen_state_coverage"] = ro._build_default_screen_state_coverage(iid, "not_run", items[iid]["assertions"])
                return items[iid]
            return run

        for iid in (*ro.NOT_RUN_REASONS, "flow-sales"):
            with self.subTest(iid=iid, case="complete handoff"):
                validate(handoff(iid))
            for field, empty in (("original_ids", {}), ("assertions", []), ("http_responses", []), ("roles_used", [])):
                rejected(f"{iid} handoff without {field}", lambda items, iid=iid, field=field, empty=empty: handoff(iid)(items).update(
                    {field: empty}, **({"screen_state_coverage": ro._build_default_screen_state_coverage(iid, "not_run", [])}
                                       if field == "assertions" and iid in ro.SCREEN_STATE_COVERAGE else {})), re.escape(iid))
            rejected(f"{iid} handoff without steps", lambda items, iid=iid: handoff(iid)(items).update(ui_interactions=[]), re.escape(iid))
            rejected(f"{iid} handoff with another reason", lambda items, iid=iid: handoff(iid)(items).update(not_run_reason="未執行"), re.escape(iid) + ": (unknown not_run reason|reason must name)")
        for iid, keys in ro.NOT_RUN_NULL_IDS.items():
            for key in keys:
                rejected(f"{iid} {key} filled with zero", lambda items, iid=iid, key=key: handoff(iid)(items)["original_ids"].update({key: 0}), f"{iid}: {key} must be an explicit null")
                rejected(f"{iid} {key} dropped", lambda items, iid=iid, key=key: handoff(iid)(items)["original_ids"].pop(key), f"{iid}: {key} must be an explicit null")
        for key in ("upgrade_denominator", "renewal_denominator", "service_contribution"):
            rejected(f"flow-sales {key} filled with zero", lambda items, key=key: handoff("flow-sales")(items)["original_ids"].update({key: 0}), "flow-sales: reason must name")
        rejected("flow-sales hides a real denominator", lambda items: screen(
            handoff("flow-sales")(items), "sales_upgrade_denominator_missing", "50% 分母：升級 4 · 觀測 4 · 待結果 0"), "without a positive denominator|no positive denominator")
        rejected("X10 v1 denominator filled with zero", lambda items: items["X10"]["original_ids"].update(v1_mature_denominator=0), "X10")
        rejected("F06 count not on screen", lambda items: handoff("F06")(items)["original_ids"].update(unassigned_worklist_count=0), "F06: worklist counts")

    def test_dev10_samples_bind_ids_responses_and_screen(self) -> None:
        """Counterexamples from the #738 review of 5710ba18. Each changes one or two of the three sources, never all."""
        ops, _, _ = _build_bundle(self.tmp, "remaining-all")
        other = "00000000-0000-4000-8000-000000000fff"

        def validate(mutate) -> dict[str, object]:
            doc = deepcopy(ops)
            mutate({row["id"]: row for row in doc["items"]})
            return ro.validate_operations_data(
                doc, expected_ids=ro.SCOPES["remaining-all"], candidate_sha=ro.EXPECTED_TOOL_SHA,
                product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=ro.EXPECTED_UAT_PR, runner_sha=RUNNER_SHA,
            )

        def rejected(label: str, mutate, pattern: str) -> None:
            with self.subTest(label), self.assertRaisesRegex(ValueError, pattern):
                validate(mutate)

        def one(iid, mutate, *, handoff: bool = False):
            def run(items):
                if handoff:
                    _as_handoff(items[iid])
                    items[iid]["missing_prerequisites"] = items[iid]["missing_prerequisites"] or ["fixture"]
                    if iid in ro.SCREEN_STATE_COVERAGE:
                        items[iid]["screen_state_coverage"] = ro._build_default_screen_state_coverage(iid, "not_run", items[iid]["assertions"])
                mutate(items[iid])
            return run

        def shown(row, check: str, change) -> None:
            rows = [a for a in row["assertions"] if a["check"] == check]
            assert rows, check
            for a in rows:
                a["actual"] = change(a["actual"])

        def bodies(row, path: str, method: str = "GET") -> list[dict[str, object]]:
            found = [r["response_body"] for r in row["http_responses"] if r["method"] == method and r["path"].endswith(path) and "response_body" in r]
            assert found, path
            return found

        def text(check: str, old: str, new: str):
            def change(row):
                before = next(a["actual"] for a in row["assertions"] if a["check"] == check)
                assert old in before, (check, old, before)
                shown(row, check, lambda value: value.replace(old, new))
            return change

        def drop(row, keep) -> None:
            row["http_responses"] = [r for r in row["http_responses"] if keep(r)]
            for n, r in enumerate(row["http_responses"], 1):
                r["sequence"] = n

        def without(iid: str, n: int, *keys: str):
            def change(row):
                body = [r for r in row["http_responses"] if r["method"] == "POST"][n]["request_body"]
                for key in keys:
                    del body[key]
            return one(iid, change, handoff=iid in ("F05",))

        # The complete samples pass, so each rejection below comes from its own change.
        self.assertEqual([validate(lambda items: None)["item_statuses"][i] for i in ("X10", "flow-sales", "X1", "F06", "F07")], ["passed"] * 5)

        # 1. X10: a second version needs its own cohort, sample and comparison.
        def reuse_v1(row):
            row["original_ids"]["v2_mature_opportunity_ids"] = list(row["original_ids"]["v1_mature_opportunity_ids"])

        def reuse_v1_everywhere(row):
            reuse_v1(row)
            for body in bodies(row, "/cohorts")[1:2]:
                body["cohorts"][2]["opportunity_ids"] = list(body["cohorts"][1]["opportunity_ids"])

        # The supervisor reads the cohorts before the change and after both windows closed, marketing reads them last.
        def cohort_body(change, read=1):
            return lambda row: change(bodies(row, "/cohorts")[read])

        def batch(number, change):
            return lambda row: change(bodies(row, "/generations", "POST")[number - 1]["decisions"])

        history, v1, v2 = 0, 1, 2
        rejected("X10 reuses the v1 opportunities", one("X10", reuse_v1), "X10: v2 cohort")
        rejected("X10 reuses the v1 opportunities in the response too", one("X10", reuse_v1_everywhere), "X10: v1 and v2 share an opportunity")
        rejected("X10 v2 heading only", one("X10", cohort_body(lambda b: b["cohorts"].pop(v2))), "X10: cohort headings")
        rejected("X10 heading added after the section", one("X10", lambda row: shown(row, "x10_funnel_v1", lambda v: v + " o・v3・2026-11 ")), "outside the cohort section")
        for field, value in (("month", "2026-10"), ("segment", "舊客"), ("campaign", "其他"), ("maturity_days", 30)):
            rejected(f"X10 v2 of another {field}", one("X10", cohort_body(lambda b, f=field, v=value: b["cohorts"][v2].update({f: v}))), "X10: ")
        rejected("X10 comparison missing", one("X10", cohort_body(lambda b: b["comparisons"].clear())), "X10: comparison")
        rejected("X10 comparison not on screen", one("X10", text("x10_funnel_v1", "v1 → v2", "v1 → v3")), "comparison is not on screen")
        rejected("X10 comparison verdict differs", one("X10", cohort_body(lambda b: b["comparisons"][0].update(review_required=True))), "X10: comparison")
        rejected("X10 one salesperson", one("X10", cohort_body(lambda b: [b["cohorts"][n]["salespeople"].pop() for n in (v1, v2)])), "same salespeople")
        rejected("X10 marketing sees opportunities", one("X10", cohort_body(lambda b: b["cohorts"][v1].update(opportunity_ids=[other]), read=2)), "marketing view")

        # X10: the older denominator stays what it was, and every sample comes from its own batch and time.
        def effective(moment):
            return lambda row: [
                row["original_ids"].update(draft_effective_from=f"{moment}T00:00:00.000000Z"),
                next(r for r in row["http_responses"] if r["method"] == "POST")["request_body"].update(effective_from=f"{moment}T00:00:00.000Z"),
                *(b.update(effective_from=f"{moment}T00:00:00.000000Z") for b in bodies(row, "/rules", "POST")),
            ]

        rejected("X10 v2 effective after its batch", one("X10", effective("2027-01-06")), "does not take effect between the batches")
        rejected("X10 v2 effective before the v1 batch", one("X10", effective("2027-01-01")), "does not take effect between the batches")
        rejected("X10 older denominator changed", one("X10", cohort_body(lambda b: b["cohorts"][history].update(sample=3, denominator=3, immature=1))), "X10: ")
        rejected("X10 older cohort lost", one("X10", cohort_body(lambda b: b["cohorts"].pop(history))), "X10: ")
        rejected("X10 older cohort was read as another", one("X10", cohort_body(lambda b: b["cohorts"][0]["opportunity_ids"].__setitem__(0, other), read=0)), "X10: older cohort")
        rejected("X10 history of the new batch", one("X10", lambda row: row["original_ids"].update(history_opportunity_ids=list(MATURE_V1))), "X10: history")
        rejected("X10 no cohort read before the change", one("X10", lambda row: drop(row, lambda r, first=row["http_responses"][0]: r is not first)), "X10: the cohorts must be read before the change")
        rejected("X10 cohorts read on another clock", one("X10", cohort_body(lambda b: b.update(as_of="2027-01-22T02:00:00.000000Z"))), "X10: M10 clock")
        rejected("X10 clock without a stage", one("X10", lambda row: row["original_ids"]["m10_clock"].pop("v2_batch")), "missing the M10 clock stages")
        for number, stage in ((1, "v1_batch"), (2, "v2_batch")):
            rejected(f"X10 v{number} batch of other opportunities", one("X10", batch(number, lambda d: d[0].update(opportunity_id=other))), f"X10: v{number} batch")
            rejected(f"X10 v{number} batch under the other rule", one("X10", batch(number, lambda d, n=number: d[0].update(rule_number=3 - n))), "another rule or time")
            rejected(f"X10 v{number} batch at another time", one("X10", batch(number, lambda d: d[0].update(assigned_at="2027-01-05T02:00:00.000000Z"))), "another rule or time")
            rejected(f"X10 v{number} batch not mature", one("X10", batch(number, lambda d: d[0].update(mature_at="2027-02-01T02:00:00.000000Z"))), "another rule or time")
            rejected(f"X10 v{number} was not in force", one("X10", lambda row, n=number: bodies(row, "/sources/S01")[-3 + n].update(active_rule=3 - n)), "not in force")
            rejected(f"X10 v{number} batch never generated", one("X10", lambda row, n=number: drop(
                row, lambda r: r["request_body"].get("number") != n if r["path"].endswith("/generations") else True)), "X10: each version needs one batch")
            rejected(f"X10 v{number} batch without its step", one("X10", lambda row, n=number: row.update(ui_interactions=[
                s for s in row["ui_interactions"] if s.get("detail") != f"v{n}"])), "X10: missing required UI step")
            rejected(f"X10 {stage} receipt differs", one("X10", lambda row, stage=stage: next(
                a for a in row["assertions"] if a["check"] == f"x10_{stage}_receipt").update(expected="已處理 9 筆，分派 9 筆。", actual="已處理 9 筆，分派 9 筆。")), f"X10: x10_{stage}_receipt")
        rejected("X10 generation without its rule number", one("X10", lambda row: next(
            r for r in row["http_responses"] if r["path"].endswith("/generations"))["request_body"].clear()), "product contract")
        rejected("X10 draft without its rule", without("X10", 0, "effective_from", "settings"), "product contract")

        # 2. flow-sales: group, denominator, amounts and state come from the response of that visit.
        def sales_group(row):
            row["original_ids"].update(upgrade_group="S99", upgrade_denominator=3)
            shown(row, "sales_upgrade_denominator_visible", lambda _: "S99 · 100% · 分母 3")
            for a in row["assertions"]:
                if a["check"] == "sales_upgrade_denominator_visible":
                    a["expected"] = a["actual"]

        def sales_amounts(row):
            row["original_ids"].update(recognized_revenue=15, total_cost=3, service_contribution=12)
            for a in row["assertions"]:
                if a["check"] == "sales_contribution_visible":
                    a.update(expected="12", actual="12")
            text("sales_economics_visible", "服務貢獻 800", "服務貢獻 12")(row)

        rejected("flow-sales invented group", one("flow-sales", sales_group), "flow-sales: upgrade sample")
        rejected("flow-sales invented amounts", one("flow-sales", sales_amounts), "flow-sales: recognized_revenue")
        rejected("flow-sales denominator only on screen", one("flow-sales", lambda row: bodies(row, "/analytics/metrics")[0]["metrics"][0].update(denominator="7")), "sales_upgrade_metric_cell")
        rejected("flow-sales metric on the page differs", one("flow-sales", text("funnel_screening_visible", "分母：升級 10", "分母：升級 —")), "same_source_upgrade_rate on the page|contradicts")
        rejected("flow-sales state differs", one("flow-sales", lambda row: bodies(row, "/service-economics")[1].update(state="unavailable")), "flow-sales: economics")
        rejected("flow-sales upgrade application for the standard contract", one("flow-sales", lambda row: row["original_ids"].update(
            application_id=row["original_ids"]["upgrade_application_id"])), "flow-sales: standard contract")
        rejected("flow-sales upgrade does not follow the contract", one("flow-sales", lambda row: bodies(row, "0000000000c2")[0].update(preceding_contract_id=other)), "flow-sales: upgrade contract")
        rejected("flow-sales application of another contract", lambda items: [
            items["flow-sales"]["original_ids"].update(application_id=other), bodies(items["flow-sales"], "/contracts/00000000-0000-4000-8000-000000000001")[0].update(application_id=other),
            shown(items["flow-sales"], "sales_standard_application_match", lambda _: other),
            next(a for a in items["flow-sales"]["assertions"] if a["check"] == "sales_standard_application_match").update(expected=other),
        ], "not the application of contract_id on the flow-standard screen")
        for label, change, pattern in (
            ("without mature opportunities", lambda row: row["original_ids"].pop("mature_opportunity_ids"), "mature_opportunity_ids"),
            ("without source checks", lambda row: row.update(assertions=[a for a in row["assertions"] if not a["check"].startswith("sales_source_")]), "sales_source_S01_has_rule"),
            ("without the opportunity match", lambda row: row.update(assertions=[a for a in row["assertions"] if a["check"] != "sales_opportunity_id_match"]), "sales_opportunity_id_match"),
            ("without the data modes", lambda row: row.update(assertions=[a for a in row["assertions"] if not a["check"].endswith("_mode")]), "_mode"),
            ("without the reads after 套用", lambda row: drop(row, lambda r, last=[r for r in row["http_responses"] if r["path"].endswith("/service-economics")][0]:
                                                        r.get("role") != "finance-operator" or r is last), "missing required HTTP contract"),
            ("without the denied funnel", lambda row: drop(row, lambda r: not r["path"].endswith("/funnel-metrics")), "denied the sales funnel"),
            ("forgets the recognized revenue", lambda row: row["original_ids"].update(recognized_revenue=None), "flow-sales: recognized_revenue"),
        ):
            rejected(f"flow-sales handoff {label}", one("flow-sales", change, handoff=True), pattern)

        # 3. X1: the list, its totals, the opened delivery and the receipt describe the same recipients.
        def only_first(body):
            body["items"] = [r for r in body["items"] if r["id"] != _recipient(2)["delivery_id"]]

        rejected("X1 second recipient is not in the response", one("X1", lambda row: only_first(bodies(row, "/deliveries")[0])), "X1: recipients")
        rejected("X1 publication has one recipient", one("X1", lambda row: bodies(row, f"/publications/{row['original_ids']['publication_id']}")[0].update(recipient_count=1)), "X1: publication")
        for key in ("decision_id", "decision_event_id", "signature_id", "report_version_id"):
            rejected(f"X1 another {key}", one("X1", lambda row, key=key: row["original_ids"].update({key: other})), "X1: ")
        rejected("X1 version is not signed", one("X1", lambda row: bodies(row, "/report-versions/00000000-0000-4000-8000-000000000001")[0].update(state="ready_to_sign")), "X1: signed version")
        rejected("X1 publication of another version", one("X1", lambda row: bodies(row, f"/publications/{row['original_ids']['publication_id']}")[0].update(report_version_id=other)), "X1: publication")
        rejected("X1 one delivered", one("X1", text("x1_model_delivery_visible", "已送達 2", "已送達 1")), "the page does not show")
        rejected("X1 row appended after the page", one("X1", lambda row: shown(row, "x1_model_delivery_visible", lambda v: v.replace("— 查看原始回執與對帳 安全", "安全") + " — 查看原始回執與對帳")), "X1: delivery rows")
        rejected("X1 row without its state", one("X1", text("x1_model_delivery_visible", "legendflow 已送達", "legendflow 結果未知（待對帳）")), "X1: delivery rows")
        rejected("X1 shared provider reference", one("X1", lambda row: bodies(row, "/deliveries")[0]["items"][2].update(
            provider_message_ref=bodies(row, "/deliveries")[0]["items"][1]["provider_message_ref"])), "X1: ")
        rejected("X1 opened the first delivery twice", one("X1", text("x1_recipient_2_state", "synthetic-", "other-")), "recipient 2 opened another delivery")
        rejected("X7 delivery of another publication", one("X7", lambda row: bodies(row, "/deliveries")[0]["items"][1].update(publication_id=other)), "X7: deliveries")
        rejected("X7 one recipient", one("X7", lambda row: row["original_ids"].update(recipient_count=1)), "X7: recipient_count")
        rejected("X7 second delivery is the first", one("X7", lambda row: row["original_ids"].update(member_b_delivery=row["original_ids"]["model_delivery"])), "X7: ")
        rejected("X7 contract of another customer", one("X7", lambda row: bodies(row, row["original_ids"]["contract_id"])[0].update(customer_id=other)), "X7: contract")
        rejected("X7 entitlement already suspended", one("X7", lambda row: bodies(row, "/entitlements")[0]["items"][0].update(state="suspended")), "X7: entitlement")
        rejected("X7 operator may suspend", one("X7", lambda row: bodies(row, "/entitlements")[0]["items"][0].update(allowed_actions=["suspend_entitlement"])), "may suspend after all")
        rejected("X7 enabled button", one("X7", lambda row: next(a for a in row["assertions"] if a["check"] == "x7_operator_enabled_suspend_buttons").update(actual=1, expected=1)), "x7_operator_enabled_suspend_buttons")
        rejected("X7 supervisor read the contract", one("X7", lambda row: row["http_responses"][-1].update(status=200)), "X7: ")
        rejected("X7 supervisor never tried", one("X7", lambda row: row["http_responses"].pop()), "X7: missing required HTTP contract")
        rejected("X7 supervisor sees the contract", one("X7", lambda row: shown(row, "x7_supervisor_contract_denied", lambda v: f"{v} {row['original_ids']['contract_id']}")), "was not refused the contract page")
        rows = deepcopy(ops["items"])
        by_id = {row["id"]: row for row in rows}
        by_id["flow-model"]["original_ids"]["decision_id"] = by_id["X1"]["original_ids"]["decision_id"]
        with self.subTest("X1 is the single-member signal of flow-model"), self.assertRaisesRegex(ValueError, "cannot stand in for the two-member one"):
            ro._validate_handoffs(rows)

        # 4. F06: the same row before and after the claim, and a request the product accepts.
        def claim(row):
            return next(r for r in row["http_responses"] if r["method"] == "POST")

        rejected("F06 request without action and due time", one("F06", lambda row: [claim(row)["request_body"].pop(k) for k in ("action_type", "due_at")]), "product contract")
        rejected("F06 request for another action", one("F06", lambda row: claim(row)["request_body"].update(action_type="meeting")), "F06: claim request")
        rejected("F06 no list before the claim", one("F06", lambda row: drop(row, lambda r, first=[r for r in row["http_responses"] if r["path"].endswith("/worklists")][0]: r is not first)), "not the one read before the claim|missing required HTTP contract")
        rejected("F06 no list after the claim", one("F06", lambda row: row["http_responses"].pop()), "must be read before and after the claim")
        rejected("F06 already assigned before", one("F06", lambda row: bodies(row, "/worklists")[0]["items"][0].update(owner_id=other)), "F06: ")
        rejected("F06 still unassigned after", one("F06", lambda row: bodies(row, "/worklists")[1]["items"][0].update(owner_id=None)), "F06: item after the claim")
        rejected("F06 consent of another opportunity", one("F06", lambda row: bodies(row, "/sources/S01")[0]["decisions"][0].update(opportunity_id=other)), "F06: consent")
        rejected("F06 consent not on the page", one("F06", text("F06_visible", " 0300", " 0399")), "candidate row is not on screen")
        rejected("F06 another row after the claim", one("F06", text("F06_row_after", "unassigned_web", "renewal_due")), "same row")
        rejected("F06 handoff hides a claimable item", one("F06", lambda row: bodies(row, "/worklists")[0]["items"][0].update(
            opportunity_id=bodies(row, "/sources/S01")[0]["decisions"][0]["opportunity_id"]), handoff=True), "the response has one")

        # 5. F07: both reads, the recorded snapshots and the page hold the same sample.
        def snapshots(change):
            def run(row):
                a = next(a for a in row["assertions"] if a["check"] == "F07_before_after_match")
                a["expected"], a["actual"] = change(a["expected"]), change(a["actual"])
            return run

        rejected("F07 opportunities of the immature cohort", one("F07", lambda row: row["original_ids"].update(mature_opportunity_ids=list(SALES_S01))), "F07: mature cohort")
        rejected("F07 empty snapshots", one("F07", snapshots(lambda v: {**v, "sample": 0, "denominator": 0, "assigned": 0, "immature": 0, "opportunity_ids": []})), "F07_before_after_match")
        rejected("F07 snapshots without values", one("F07", snapshots(lambda _: True)), "F07_before_after_match")
        rejected("F07 changed between the reads", one("F07", lambda row: bodies(row, "/S01/cohorts")[0]["cohorts"][0]["opportunity_ids"].__setitem__(0, other)), "F07: ")
        rejected("F07 page shows another sample", one("F07", text("F07_visible", "來源整體 4（0 未成熟） 4／4", "來源整體 4（1 未成熟） 3／3")), "F07")

        # 6. Requests the product refuses, and IDs of another record.
        for iid, n, keys in (("UC-19.return", 0, ("reason",)), ("UC-19.return", 1, ("reason",)), ("UC-19.normal", 0, ("effective_at",)),
                             ("UC-19.recovered", 0, ("reason",)), ("F05", 0, ("content", "change_summary", "signal_text")),
                             ("F05", 1, ("note", "checklist")), ("F05", 2, ("note", "checklist"))):
            rejected(f"{iid} request {n} without {keys}", without(iid, n, *keys), re.escape(iid) + ": request body")
        rejected("UC-19.return recusal changed nobody", one("UC-19.return", lambda row: [
            b["items"][0].update(assignee_id=row["original_ids"]["original_assignee_id"]) for b in bodies(row, "/people/work-items")[1:2]]), "work item after the recusal")
        rejected("F05 signed file of the download", one("F05", lambda row: row["original_ids"].update(signed_file_sha256=row["original_ids"]["source_download_sha256"])), "F05: signed model version")

        def orphan_signature(items):
            items["flow-model"].update(status="not_run", not_run_reason="未執行", missing_prerequisites=["fixture"], assertions=[],
                                       http_responses=[], ui_interactions=[], original_ids={})
            items["F05"]["original_ids"]["signature_id"] = items["F11"]["original_ids"]["receipt_id"]

        rejected("F05 signature of a receipt while flow-model is absent", orphan_signature, "F05: signed model version")
        for key in ("callback_event_id", "quarantined_event_id"):
            rejected(f"X8 {key} is the receipt", one("X8", lambda row, key=key: row["original_ids"]["synthetic_webhook_replay"].update(
                {key: row["original_ids"]["receipt_id"]})), "X8: (?:callback events|callback does not belong)")
        rejected("X8 exchange of another refund", one("X8", lambda row: row["original_ids"]["synthetic_webhook_replay"]["exchanges"][0]["request"].update(refund_id=other)), "X8: callback exchanges")
        # IDs, a base revision and a status that no response of the visit has.
        rejected("X3 another matching version", one("X3", lambda row: row["original_ids"].update(version=row["original_ids"]["version"] + 1)), "X3: matching version")
        rejected("X3 response without its version", one("X3", lambda row: bodies(row, "/portfolio-matching")[0].pop("version")), "X3: matching version")

        def upload(row):
            return next(r for r in row["http_responses"] if r["method"] == "POST" and r["path"].endswith("/research-versions"))

        rejected("F05 revision of another base", one("F05", lambda row: upload(row)["request_body"].update(base_version_id=other)), "F05: base_version_id")
        rejected("F05 revision without a base", one("F05", lambda row: upload(row)["request_body"].pop("base_version_id")), "F05: base_version_id")
        rejected("F05 workbench not read before the upload", one("F05", lambda row: drop(row, lambda r: not r["path"].endswith("/research-workbench"))), "F05: missing required HTTP contract")
        for iid in ("X3", "F07", "flow-control", "F05"):
            def forge(row):
                read = next(r for r in row["http_responses"] if r["method"] == "GET" and r["status"] == 200)
                row["assertions"].append({"check": f"GET {read['path']}", "kind": "http", "passed": True, "expected": 500, "actual": 500})
            rejected(f"{iid} asserts a status no response has", one(iid, forge), f"{iid}: .* asserts HTTP 500")
        # The remaining cases of this card read their own record too.
        for iid, path, change, pattern in (
            ("F11", "/deliveries", lambda b: b["items"][0].update(receipts=[]), "receipt does not belong"),
            ("F11", "/deliveries", lambda b: b["items"][2].update(state="accepted"), "F11: unknown_delivery"),
            ("F11", "/deliveries", lambda b: b["items"][3].update(replaces_delivery_id=None), "F11: correction"),
            ("X3", "/portfolio-matching", lambda b: b.update(candidates=[{}]), "X3: matching"),
            ("X3", "-000000000001", lambda b: b.update(customer_id=other), "X3: assessment"),
            ("UC-19.exception", "/people/work-items", lambda b: b["items"][0].update(signing_block=None), "UC-19.exception: signing_block"),
            ("F19", "/people/work-items", lambda b: b["items"][0].update(assignee_id=other), "F19: work item"),
            ("flow-control", "/impact", lambda b: b["journal"].update(id=other), "flow-control: refund"),
        ):
            rejected(f"{iid} {path} read another state", one(iid, lambda row, path=path, change=change: change(bodies(row, path)[0])), pattern)
        rejected("no response kept", one("F07", lambda row: [r.pop("response_body", None) for r in row["http_responses"]]), "kept no response fields")

    def test_pinned_710_originals_reconcile_without_the_later_fields(self) -> None:
        """The #710 originals predate the handed-over IDs. Only those three receipts may omit them."""
        ops_runner, new_runner = "c" * 40, "d" * 40

        def legacy(name: str, ops: dict[str, object]) -> None:
            for row in ops["items"]:
                for response in row["http_responses"]:
                    response.pop("response_body", None)
                if name == "d9" and row["id"] == "X7":
                    del row["original_ids"]["report_version_id"]
                elif name == "d9" and row["id"] == "X1":
                    row["original_ids"] = {k: v for k, v in row["original_ids"].items() if k != "recipients"}
                    row.update(status="not_run", not_run_reason="fixture", missing_prerequisites=["fixture"])
                elif row["id"] in ("UC-01.recovered", "UC-02.recovered", "UC-03.exception", "UC-04.exception", "UC-07.return", "UC-12.normal", "X10",
                                   "flow-sales", "F06", "F07", "F19", "UC-19.return", "UC-19.exception", "flow-control", "X9"):
                    row.update(status="not_run", not_run_reason="fixture", missing_prerequisites=["fixture"])
                    if "screen_state_coverage" in row:
                        row["screen_state_coverage"] = ro._build_default_screen_state_coverage(row["id"], "not_run", row["assertions"])

        def write(folder: Path, name: str, ids: tuple[str, ...], runner: str, mutate) -> str:
            folder.mkdir()
            if name == "d9":
                ops, receipt, _ = _build_bundle(folder, "remaining-all", runner_sha=runner)
            else:
                _build_legacy_bundle(folder, "uc01-uc07" if name == "d7" else "uc08-uc14", ids, runner_sha=runner)
                ops, receipt = (json.loads((folder / f).read_text(encoding="utf-8")) for f in ("operations.json", "operations-receipt.json"))
            mutate(name, ops)
            statuses = {row["id"]: row["status"] for row in ops["items"]}
            receipt["item_statuses"] = {i: statuses[i] for i in receipt["expected_ids"]}
            receipt["summary"].update({k: list(statuses.values()).count(k) for k in ("passed", "failed", "not_run")})
            if name == "d9":
                receipt["screen_state_coverage"] = {row["id"]: {"status": row["status"], **row["screen_state_coverage"]}
                                                    for row in ops["items"] if "screen_state_coverage" in row}
            raw = json.dumps(ops, ensure_ascii=False).encode("utf-8")
            (folder / "operations.json").write_bytes(raw)
            receipt["operations_sha256"] = _sha(raw)
            raw = json.dumps(receipt, ensure_ascii=False).encode("utf-8")
            (folder / "operations-receipt.json").write_bytes(raw)
            return _sha(raw)

        proto_test = ro._load_sibling_module("_test_proto_helper_710", "tools/ux4-uat-prototype-windows/test_receipt.py")
        dev8 = ro._load_sibling_module("_test_dev8_710", "tools/ux4-uat-operations-uc08-14/run_operations.py")
        scopes = {"d7": DEV7.SCOPES["uc01-uc07"], "d8": dev8.SCOPES["uc08-uc14"], "d9": ()}
        with tempfile.TemporaryDirectory(prefix="ux4-710-") as name:
            td = Path(name)
            (td / "dp").mkdir()
            _, _, prototype = proto_test._build_bundle(td / "dp", scope="prototype-all", session_mode="unauthenticated_probe", status="not_run", runner_sha=RUNNER_SHA)
            pinned = {key: write(td / key, key, ids, RUNNER_SHA if key == "d9" else ops_runner, legacy) for key, ids in scopes.items()}
            current = {f"new-{key}": write(td / f"new-{key}", key, ids, new_runner, lambda *_: None) for key, ids in scopes.items()}

            def reconcile(*folders: str, runner: str = RUNNER_SHA, ops: str = ops_runner, receipts=frozenset(pinned.values())) -> tuple[int, str]:
                load, known = ro._load_sibling_module, {**pinned, **current}

                def load_pinned(*args):
                    module = load(*args)
                    if hasattr(module, "PR710_RECEIPTS"):
                        module.PR710_RECEIPTS = receipts
                    return module

                args = ["--reconcile-matrix", "--require-complete-390", "--runner-sha", runner, "--ops-runner-sha", ops,
                        "--prototype-runner-sha", RUNNER_SHA, "--batch", f"{td / 'dp'}={prototype}", "--report-json", str(td / "r.json"), "--report-md", str(td / "r.md")]
                for folder in folders:
                    args += ["--batch", f"{td / folder}={known[folder]}"]
                errors = io.StringIO()
                with (patch.object(ro, "PR710_RECEIPTS", receipts), patch.object(ro, "_load_sibling_module", load_pinned),
                      contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors)):
                    return ro.run_cli(args), errors.getvalue()

            self.assertEqual(reconcile("d7", "d8", "d9"), (0, ""))
            self.assertEqual(json.loads((td / "r.json").read_text(encoding="utf-8"))["total"], 390)
            self.assertEqual(reconcile("new-d7", "new-d8", "new-d9", runner=new_runner, ops=new_runner), (0, ""))
            # The exception follows the receipt digest, not the shape of the file or a flag.
            for label, folders, options, pattern in (
                ("not pinned", ("d7", "d8", "d9"), {"receipts": frozenset()}, "does not match the response"),
                ("pinned DEV-7/8 with a new DEV-9", ("d7", "d8", "new-d9"), {"runner": new_runner}, "mixed runners"),
                ("new DEV-7/8 with the pinned DEV-9", ("new-d7", "new-d8", "d9"), {"ops": new_runner}, "mixed runners"),
                ("pinned DEV-7 with a new DEV-8", ("d7", "new-d8", "d9"), {}, "runner_sha mismatch"),
            ):
                with self.subTest(label):
                    code, error = reconcile(*folders, **options)
                    self.assertEqual(code, 1, label)
                    self.assertRegex(error, pattern)

    @unittest.skipUnless(os.environ.get("UX4_PR710_ORIGINALS"), "needs the four extracted #710 originals")
    def test_real_710_originals_reconcile(self) -> None:
        """README command 1 on the published originals: dev7, dev8, rem and proto below UX4_PR710_ORIGINALS."""
        root = Path(os.environ["UX4_PR710_ORIGINALS"])
        report = self.tmp / "710.json"
        args = ["--reconcile-matrix", "--require-complete-390", "--runner-sha", "45050e6e6b992fed6f193c5e8b098b81ffcfdcc4",
                "--ops-runner-sha", "b3dd6ad6681ef79c7e10c53e2c7d1eb083fc3e9a", "--prototype-runner-sha", ro.PROTOTYPE_RUNNER_SHA,
                "--report-json", str(report), "--report-md", str(self.tmp / "710.md")]
        for name, receipt in (("dev7", "operations"), ("dev8", "operations"), ("rem", "operations"), ("proto", "prototype")):
            folder = root / name / "evidence"
            args += ["--batch", f"{folder}={_sha((folder / f'{receipt}-receipt.json').read_bytes())}"]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ro.run_cli(args), 0)
        totals = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual([totals[k] for k in ("passed", "failed", "not_run", "missing")], [119, 6, 265, 0])

    def test_dev10_prerequisites_match_the_collector(self) -> None:
        script = "import { PREREQUISITES, EXECUTION_ORDER } from './operations.mjs'; console.log(JSON.stringify([PREREQUISITES, EXECUTION_ORDER]));"
        res = subprocess.run(["node", "--input-type=module", "-e", script], cwd=HERE, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0, res.stderr)
        prerequisites, order = json.loads(res.stdout)
        self.assertEqual({k: tuple(v) for k, v in prerequisites.items()}, ro.PREREQUISITES)
        for iid, waiting in ro.PREREQUISITES.items():
            for p in waiting:
                self.assertLess(order.index(p), order.index(iid), f"{p} must run before {iid}")

    def test_dev10_second_tenant_and_reconcile_rejections(self) -> None:
        # Second-tenant key must satisfy verifier regex and be distinct from all tenant-1 personas.
        self.assertRegex(ro.SECOND_TENANT_KEY, ro.SECOND_TENANT_IDENTITY_RE)
        self.assertNotIn(ro.SECOND_TENANT_KEY, ro.VALID_SYNTHETIC_ROLES)
        self.assertNotEqual(ro.SECOND_TENANT_ID, "3e624789-e990-5c6b-bf39-82de2afce2c8")

        # Reject duplicate item ID in validate_operations_data and wrong runner_sha / product_sha.
        with tempfile.TemporaryDirectory(prefix="ux4-dev10-neg-") as tmp:
            folder = Path(tmp)
            ops, _, _ = _build_bundle(folder, scope="remaining-all")
            dup_ops = deepcopy(ops)
            dup_ops["items"].append(deepcopy(dup_ops["items"][0]))
            with self.assertRaises(ValueError):
                ro.validate_operations_data(
                    dup_ops,
                    expected_ids=ro.SCOPES["remaining-all"],
                    candidate_sha=ro.EXPECTED_TOOL_SHA,
                    product_sha=ro.EXPECTED_PRODUCT_SHA,
                    uat_pr=ro.EXPECTED_UAT_PR,
                    runner_sha=RUNNER_SHA,
                    folder=folder,
                )
            mixed_ops = deepcopy(ops)
            mixed_ops["product_sha"] = "f" * 40
            with self.assertRaises(ValueError):
                ro.validate_operations_data(
                    mixed_ops,
                    expected_ids=ro.SCOPES["remaining-all"],
                    candidate_sha=ro.EXPECTED_TOOL_SHA,
                    product_sha=ro.EXPECTED_PRODUCT_SHA,
                    uat_pr=ro.EXPECTED_UAT_PR,
                    runner_sha=RUNNER_SHA,
                    folder=folder,
                )
            wrong_tenant_ops = deepcopy(ops)
            x9 = next(it for it in wrong_tenant_ops["items"] if it["id"] == "X9")
            x9["original_ids"]["cross_tenant_identity"] = "aml-officer"
            with self.assertRaises(ValueError):
                ro.validate_operations_data(
                    wrong_tenant_ops,
                    expected_ids=ro.SCOPES["remaining-all"],
                    candidate_sha=ro.EXPECTED_TOOL_SHA,
                    product_sha=ro.EXPECTED_PRODUCT_SHA,
                    uat_pr=ro.EXPECTED_UAT_PR,
                    runner_sha=RUNNER_SHA,
                    folder=folder,
                )

    def test_dev10_canonical_audit_baseline(self) -> None:
        # Resolve canonical repo root cleanly even inside an isolated git worktree.
        common_dir = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=Path(__file__).resolve().parent,
            text=True,
        ).strip()
        common_path = Path(common_dir)
        if not common_path.is_absolute():
            common_path = (Path(__file__).resolve().parent / common_path).resolve()
        canonical_root = common_path.parent
        audit_json = canonical_root / ".artifacts" / "ux4-uat-acceptance-audit-7253c900" / "reconcile-390.json"
        if not audit_json.is_file():
            self.skipTest(f"canonical audit artifact not present on this host: {audit_json}")
        doc = json.loads(audit_json.read_text(encoding="utf-8"))
        self.assertEqual(doc["total"], 390)
        self.assertEqual(doc["missing"], 0)
        self.assertEqual(doc["passed"], 119)
        self.assertEqual(doc["failed"], 6)
        self.assertEqual(doc["not_run"], 265)
        self.assertFalse(doc["operational_acceptance_eligible"])
        self.assertEqual(doc["acceptance"], "pending")
        ids = [row["id"] for row in doc["items"]]
        self.assertEqual(len(ids), 390)
        self.assertEqual(len(set(ids)), 390)

    def test_dev10_second_tenant_authenticator_wrapper(self) -> None:
        from types import SimpleNamespace
        from uuid import UUID

        api_src = str(REPO_ROOT / "apps/api/src")
        if api_src not in sys.path:
            sys.path.insert(0, api_src)
        try:
            import httpx  # noqa: F401
        except ImportError:
            self.skipTest("httpx not installed on bare Python path; run with API PYTHONPATH")
        orig_called = []

        class _FakeAuth:
            def personas(self):
                return [{"key": "aml-officer", "roles": ["aml_officer"]}]

            def authenticate(self, req):
                orig_called.append(req.headers.get("authorization"))
                return "tenant-1-principal"

        runtime = SimpleNamespace(
            config=SimpleNamespace(environment="test", synthetic_providers=True),
            base_authenticator=_FakeAuth(),
        )
        info = ro.install_second_tenant_persona(runtime)
        self.assertEqual(info["identity_key"], ro.SECOND_TENANT_KEY)
        self.assertEqual(info["tenant_id"], ro.SECOND_TENANT_ID)
        keys = [p["key"] for p in runtime.base_authenticator.personas()]
        self.assertIn("aml-officer", keys)
        self.assertIn(ro.SECOND_TENANT_KEY, keys)
        p2 = runtime.base_authenticator.authenticate(
            SimpleNamespace(headers={"authorization": info["authorization"]})
        )
        self.assertEqual(p2.tenant_id, UUID(ro.SECOND_TENANT_ID))
        self.assertEqual(p2.roles, frozenset({"aml_officer"}))
        # Idempotent re-install does not duplicate persona entry.
        ro.install_second_tenant_persona(runtime)
        self.assertEqual(
            sum(1 for p in runtime.base_authenticator.personas() if p["key"] == ro.SECOND_TENANT_KEY),
            1,
        )
        # Non-test environment must be refused.
        prod_rt = SimpleNamespace(
            config=SimpleNamespace(environment="production", synthetic_providers=False),
            base_authenticator=_FakeAuth(),
        )
        with self.assertRaises(ValueError):
            ro.install_second_tenant_persona(prod_rt)

    def test_dev10_member_identity_and_rule_clock_stay_in_the_test_host(self) -> None:
        """The added member signs in beside the others, and the M10 clock moves only while a marker file is there."""
        from dataclasses import dataclass
        from types import SimpleNamespace

        api_src = str(REPO_ROOT / "apps/api/src")
        if api_src not in sys.path:
            sys.path.insert(0, api_src)
        try:
            import httpx  # noqa: F401
            from modules.crm.synthetic_sources import synthetic_id  # noqa: F401
        except ImportError:
            self.skipTest("API dependencies not installed; run with API PYTHONPATH")

        class _FakeAuth:
            def personas(self):
                return [{"key": "member-a"}]

            def authenticate(self, request):
                return "member-a"

        def runtime(environment="test"):
            return SimpleNamespace(config=SimpleNamespace(environment=environment, synthetic_providers=environment == "test"),
                                   base_authenticator=_FakeAuth())

        host = runtime()
        for _ in range(2):  # A second call keeps the first identity.
            member = DEV7.install_member_persona(host, ro.MODEL_MEMBER_KEY, "合成客戶丙")
        self.assertEqual([p["key"] for p in host.base_authenticator.personas()], ["member-a", ro.MODEL_MEMBER_KEY])
        request = SimpleNamespace(headers={"authorization": member["authorization"]})
        principal = host.base_authenticator.authenticate(request)
        self.assertEqual((str(principal.actor_id), principal.actor_type, principal.roles), (member["actor_id"], "customer", frozenset({"member"})))
        self.assertEqual(host.base_authenticator.authenticate(SimpleNamespace(headers={"authorization": "Bearer other"})), "member-a")
        with self.assertRaisesRegex(Exception, "UNTRUSTED_TENANT_HEADER|verified identity"):
            host.base_authenticator.authenticate(SimpleNamespace(headers={"authorization": member["authorization"], "x-tenant-id": "t"}))
        with self.assertRaisesRegex(ValueError, "synthetic test environment"):
            DEV7.install_member_persona(runtime("production"), ro.MODEL_MEMBER_KEY, "合成客戶丙")

        @dataclass(frozen=True)
        class Signal:
            id: str
            source: str
            customer_id: str
            consent_evidence_id: str
            occurred_at: datetime
            consent_granted: bool = True

        def workbench(environment="test"):
            first = Signal("s", "S01", "c", "e", datetime(2026, 12, 1, tzinfo=timezone.utc))
            m10 = SimpleNamespace(_clock=lambda: "own clock", source_inputs=SimpleNamespace(signal_records={"s": first}))
            return m10, SimpleNamespace(client=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(runtime=runtime(environment)))),
                                        service=lambda module, name: m10)

        m10, seeder = workbench()
        plan = ro.install_rule_clock(seeder, self.tmp)
        moments = {key: datetime.fromisoformat(value) for key, value in plan.items()}
        self.assertLess(datetime.now(timezone.utc), moments["v1_batch"])
        self.assertLess(moments["v1_batch"], moments["effective_from"])
        self.assertLess(moments["effective_from"], moments["v2_batch"])
        self.assertLess(moments["v2_batch"] + timedelta(days=7), moments["matured"])
        self.assertEqual(len({m.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m") for m in moments.values()}), 1)
        signals = [row for key, row in m10.source_inputs.signal_records.items() if key != "s"]
        self.assertEqual([len(signals), len({r.customer_id for r in signals}), len({r.consent_evidence_id for r in signals})], [12, 12, 12])
        self.assertEqual(sum(r.occurred_at < moments["effective_from"] for r in signals), 6)
        self.assertEqual(sum(moments["effective_from"] <= r.occurred_at <= moments["v2_batch"] for r in signals), 6)
        self.assertEqual(m10._clock(), "own clock")
        for stage in ro.RULE_CLOCK_STAGES:
            (self.tmp / f".x10-clock-{stage}").touch()
            self.assertEqual(m10._clock(), moments[stage])
        with self.assertRaisesRegex(ValueError, "fresh clock"):
            ro.install_rule_clock(workbench()[1], self.tmp)
        for stage in ro.RULE_CLOCK_STAGES:
            (self.tmp / f".x10-clock-{stage}").unlink()
        self.assertEqual(m10._clock(), "own clock")
        with self.assertRaisesRegex(ValueError, "synthetic test host"):
            ro.install_rule_clock(workbench("production")[1], self.tmp)

    def test_dev10_tri_batch_readme_only_skip_rules_and_negatives(self) -> None:
        dev7 = ro._load_dev7_module()
        dev7_ids = list(dev7.DEV7_CONFIG.scopes["uc01-uc07"])
        dev8_ids = list(dev7._DEV8_SIBLING_CONFIG.scopes["uc08-uc14"])
        dev9_ids = list(ro.SCOPES["remaining-all"])

        def make_readme(title: str, ids: list[str], ev_sha: str, rec_sha: str, failed_id: str | None = None, card: str = "UX4-PROFILE") -> str:
            rows = []
            for iid in ids:
                if failed_id and iid == failed_id:
                    rows.append(f"| `{iid}` | `failed` | `tester` | `POST 422` | `{iid}.png` | 產品缺陷（`{card}`）：synthetic |")
                else:
                    rows.append(f"| `{iid}` | `passed` | `tester` | `GET 200` | `{iid}.png` | synthetic ok |")
            failed = 1 if failed_id else 0
            passed = len(ids) - failed
            exit_code = 1 if failed else 0
            return "\n".join([
                f"# {title}",
                "",
                "| 項目 | 值 |",
                "| --- | --- |",
                f"| 工具基準／PR #120 候選 `C` | `{ro.EXPECTED_TOOL_SHA}`（`refs/pull/120/head`） |",
                f"| 受測產品合併版 `M` | `{ro.EXPECTED_PRODUCT_SHA}`（PR `#120`） |",
                "",
                "## 執行紀錄",
                "",
                "| 項目 | 結果 |",
                "| --- | --- |",
                f"| 收證提交（Commit A） | `{ev_sha}` |",
                "| Run／attempt | [52699999999](https://example.invalid/runs/52699999999)／1 |",
                f"| 主控台 Operations Receipt SHA-256 | `{rec_sha}` |",
                f"| {len(ids)} 項結果統計 | **`passed: {passed}`、`failed: {failed}`、`not_run: 0`** |",
                f"| `collect` 退出碼 | `{exit_code}`（synthetic status） |",
                "",
                f"## {len(ids)} 項逐項結果",
                "",
                "| ID | 狀態 | 角色 | HTTP 狀態 | 截圖原件 | 說明 |",
                "| --- | --- | --- | --- | --- | --- |",
                *rows,
                "",
            ])

        def write_file(repo: Path, rel: str, text: str) -> None:
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8", newline="\n")

        def make_repo(name: str) -> tuple[Path, str]:
            repo = self.tmp / name
            repo.mkdir()
            subprocess.check_call(["git", "init", "-b", "main"], cwd=repo, stdout=subprocess.DEVNULL)
            subprocess.check_call(["git", "config", "user.email", "test@synthetic.invalid"], cwd=repo)
            subprocess.check_call(["git", "config", "user.name", "Test"], cwd=repo)
            subprocess.check_call(["git", "config", "core.autocrlf", "false"], cwd=repo)
            prev = "1" * 40
            write_file(repo, "tools/ux4-uat-operations-windows/run_operations.py", "# dev7 v1\n")
            write_file(repo, "tools/ux4-uat-operations-uc08-14/run_operations.py", "# dev8 v1\n")
            write_file(repo, "tools/ux4-uat-remaining-windows/run_operations.py", "# dev9 v1\n")
            write_file(repo, ro.DEV7_README_REL_PATH, make_readme("DEV-7", dev7_ids, prev, "a" * 64, "UC-01.return"))
            write_file(repo, ro.DEV8_README_REL_PATH, make_readme("DEV-8", dev8_ids, prev, "b" * 64, "UC-08.recovered", "UX5-DELIVERY"))
            write_file(repo, ro.DEV9_README_REL_PATH, make_readme("DEV-9", dev9_ids, prev, "c" * 64, "F13"))
            subprocess.check_call(["git", "add", "."], cwd=repo)
            subprocess.check_call(["git", "commit", "-m", "Commit A"], cwd=repo, stdout=subprocess.DEVNULL)
            sha_a = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo).decode().strip()
            return repo, sha_a

        def write_all(repo: Path, sha_a: str, *, r7: str = "d" * 64, r8: str = "e" * 64, r9: str = "f" * 64, e7: str | None = None, e8: str | None = None, e9: str | None = None) -> None:
            write_file(repo, ro.DEV7_README_REL_PATH, make_readme("DEV-7", dev7_ids, e7 or sha_a, r7, "UC-01.return"))
            write_file(repo, ro.DEV8_README_REL_PATH, make_readme("DEV-8", dev8_ids, e8 or sha_a, r8, "UC-08.recovered", "UX5-DELIVERY"))
            write_file(repo, ro.DEV9_README_REL_PATH, make_readme("DEV-9", dev9_ids, e9 or sha_a, r9, "F13"))

        def commit_head(repo: Path, msg: str) -> str:
            subprocess.check_call(["git", "add", "."], cwd=repo)
            subprocess.check_call(["git", "commit", "-m", msg], cwd=repo, stdout=subprocess.DEVNULL)
            return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo).decode().strip()

        def eval_both(repo: Path, head: str, **kwargs):
            return (
                ro.evaluate_readme_only_skip(
                    repo, head_sha=head, candidate_sha=ro.EXPECTED_TOOL_SHA,
                    product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, **kwargs,
                ),
                dev7.evaluate_readme_only_skip(
                    repo, head_sha=head, candidate_sha=ro.EXPECTED_TOOL_SHA,
                    product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, config=dev7.DEV7_CONFIG, **kwargs,
                ),
                dev7.evaluate_readme_only_skip(
                    repo, head_sha=head, candidate_sha=ro.EXPECTED_TOOL_SHA,
                    product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, config=dev7._DEV8_SIBLING_CONFIG, **kwargs,
                ),
            )

        # Positive: all 3 READMEs updated together against direct parent Commit A.
        repo, sha_a = make_repo("triad_ok")
        write_all(repo, sha_a)
        sha_b = commit_head(repo, "Commit B all three")
        for res in eval_both(repo, sha_b):
            self.assertTrue(res["skip"], res["reason"])
            self.assertEqual(set(res["changed_files"]), set(ro.OPERATIONS_TRIAD_READMES))

        # Negative: expected receipt SHA-256 mismatch.
        for res in eval_both(repo, sha_b, expected_receipt_sha256="9" * 64):
            self.assertFalse(res["skip"])
            self.assertIn("receipt SHA-256 mismatch", str(res["reason"]))

        # Negative: extra non-README file.
        repo2, sha_a2 = make_repo("triad_non_readme")
        write_all(repo2, sha_a2)
        write_file(repo2, "docs/unrelated.md", "nope\n")
        sha_b2 = commit_head(repo2, "Commit B with extra file")
        for res in eval_both(repo2, sha_b2):
            self.assertFalse(res["skip"])
            self.assertIn("non-README changes", str(res["reason"]))

        # Negative: recorded Commit A is NOT the direct parent.
        repo3, sha_a3 = make_repo("triad_not_parent")
        write_file(repo3, ro.DEV9_README_REL_PATH, make_readme("DEV-9", dev9_ids, sha_a3, "2" * 64, "F13"))
        commit_head(repo3, "Intermediate commit")
        write_all(repo3, sha_a3)
        sha_b3 = commit_head(repo3, "Commit B citing grandparent")
        for res in eval_both(repo3, sha_b3):
            self.assertFalse(res["skip"])
            self.assertIn("not the direct parent", str(res["reason"]))

        # Negative: unchanged receipt digest from direct parent.
        repo4, sha_a4 = make_repo("triad_stale_receipt")
        write_all(repo4, sha_a4, r7="a" * 64)
        sha_b4 = commit_head(repo4, "Commit B stale DEV-7 receipt")
        for res in eval_both(repo4, sha_b4):
            self.assertFalse(res["skip"])
            self.assertIn("unchanged from direct parent", str(res["reason"]))

        # Negative: duplicate receipt digest across batches.
        repo5, sha_a5 = make_repo("triad_dup_receipt")
        write_all(repo5, sha_a5, r8="d" * 64, r9="d" * 64)
        sha_b5 = commit_head(repo5, "Commit B dup receipt")
        for res in eval_both(repo5, sha_b5):
            self.assertFalse(res["skip"])
            self.assertIn("duplicate receipt SHA-256", str(res["reason"]))

        # Negative: missing any one batch README update.
        for idx, omit in enumerate(ro.OPERATIONS_TRIAD_READMES):
            repo_m, sha_am = make_repo(f"triad_omit_{idx}")
            write_all(repo_m, sha_am)
            subprocess.check_call(["git", "checkout", sha_am, "--", omit], cwd=repo_m, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            sha_bm = commit_head(repo_m, f"Commit B omit {omit}")
            for res in eval_both(repo_m, sha_bm):
                self.assertFalse(res["skip"])
                self.assertRegex(str(res["reason"]), r"missing required batch README update|does not include|evidence_sha not found")

    def test_every_uc01_to_uc14_pass_needs_its_own_operation(self) -> None:
        """No item passes on its status: each step, request, assertion, observed value and original ID has to be on record."""
        dev8 = ro._load_sibling_module("_test_dev8_operations", "tools/ux4-uat-operations-uc08-14/run_operations.py")
        table = DEV7._load_passed_operations()
        for scope, expected_ids in (("uc01-uc07", DEV7.SCOPES["uc01-uc07"]), ("uc08-uc14", dev8.SCOPES["uc08-uc14"])):
            with tempfile.TemporaryDirectory(prefix="ux4-passed-") as td:
                _build_legacy_bundle(Path(td), scope, expected_ids, runner_sha=RUNNER_SHA)
                ops = json.loads((Path(td) / "operations.json").read_text(encoding="utf-8"))

            def validate(item: dict[str, object]) -> None:
                DEV7._validate_item(item, set(expected_ids), ops["images"], None)

            for row in ops["items"]:
                iid = row["id"]
                validate(deepcopy(row))
                if row["status"] != "passed":
                    flipped = {**deepcopy(row), "status": "passed", "not_run_reason": None, "missing_prerequisites": [],
                               "first_failure_assertion": None, "defect_classification": None, "product_card": None}
                    for check in flipped["assertions"]:
                        check.update(passed=True, actual=check["expected"])
                    self.assertNotIn(iid, table)
                    with self.subTest(item=iid), self.assertRaisesRegex(ValueError, "cannot pass at M=|does not capture same-member F10"):
                        validate({**flipped, "assertions": flipped["assertions"] or [{"check": "ok", "passed": True, "expected": 1, "actual": 1}],
                                  "ui_interactions": flipped["ui_interactions"] or [{"type": "click", "target": "ok"}],
                                  "http_responses": flipped["http_responses"] or [{"method": "GET", "path": "/api/v1/customers", "status": 200}]})
                    continue
                if iid not in table:
                    self.assertIsNotNone(DEV7._dev10_operation(iid, row["original_ids"]), iid)
                    continue
                changes = [(f"no {field}[{n}]", lambda item, field=field, n=n: item[field].pop(n))
                           for field in ("ui_interactions", "http_responses", "assertions") for n in range(len(row[field]))]
                changes += [(f"no {key}", lambda item, key=key: item["original_ids"].pop(key)) for key in table[iid]["ids"]]
                changes += [(f"{'and '.join(keys)} of assertions[{n}]", lambda item, n=n, keys=keys: item["assertions"][n].update(dict.fromkeys(keys, "無關內容")))
                            for n in range(len(row["assertions"])) for keys in (("actual",), ("expected", "actual"))]
                changes += [("another role", lambda item: item["roles_used"].append("system-admin")),
                            ("an extra write", lambda item: item["http_responses"].append(
                                {"method": "POST", "path": "/api/v1/aml/payment-referrals", "status": 202, "request_body": {"original_payment_id": _sample_field("uuid")}}))]
                for label, change in changes:
                    item = deepcopy(row)
                    change(item)
                    with self.subTest(item=iid, change=label), self.assertRaises(ValueError):
                        validate(item)

    def test_pr749_six_groups_reconcile_matrix_end_to_end(self) -> None:
        """Exercise the official run_cli --reconcile-matrix --require-complete-390 path across all 6 PR #749 groups."""
        def _sync_batch(folder: Path, ops: dict[str, object], receipt: dict[str, object]) -> str:
            items = ops["items"]  # type: ignore[assignment]
            counts = {"passed": 0, "failed": 0, "not_run": 0}
            item_statuses = {}
            for it in items:  # type: ignore[union-attr]
                counts[it["status"]] += 1
                item_statuses[it["id"]] = it["status"]
            receipt["item_statuses"] = item_statuses
            summary = receipt["summary"]  # type: ignore[assignment]
            summary.update(counts)  # type: ignore[union-attr]
            if "screen_state_coverage" in receipt and isinstance(receipt["screen_state_coverage"], dict):
                cov = receipt["screen_state_coverage"]
                for it in items:  # type: ignore[union-attr]
                    if it["id"] in cov:
                        cov[it["id"]]["status"] = it["status"]
            raw_ops = json.dumps(ops, ensure_ascii=False, indent=2).encode("utf-8")
            (folder / "operations.json").write_bytes(raw_ops)
            receipt["operations_sha256"] = _sha(raw_ops)
            raw_rec = json.dumps(receipt, ensure_ascii=False, indent=2).encode("utf-8")
            (folder / "operations-receipt.json").write_bytes(raw_rec)
            return _sha(raw_rec)

        def _make_4batch(td: Path, mutator=None) -> tuple[list[str], Path]:
            dev7_ids = DEV7.SCOPES["uc01-uc07"]
            dev8_ids = ro._load_sibling_module("_test_dev8_g", "tools/ux4-uat-operations-uc08-14/run_operations.py").SCOPES["uc08-uc14"]
            d7 = td / "d7"
            d8 = td / "d8"
            d9 = td / "d9"
            dp = td / "dp"
            for p in (d7, d8, d9, dp):
                p.mkdir()
            s7 = _build_legacy_bundle(d7, "uc01-uc07", dev7_ids, runner_sha=RUNNER_SHA)
            s8 = _build_legacy_bundle(d8, "uc08-uc14", dev8_ids, runner_sha=RUNNER_SHA)
            _, _, s9 = _build_bundle(d9, "remaining-all", runner_sha=RUNNER_SHA)
            proto_test = ro._load_sibling_module("_test_proto_helper_g6", "tools/ux4-uat-prototype-windows/test_receipt.py")
            _, _, sp = proto_test._build_bundle(
                dp, scope="prototype-all", session_mode="unauthenticated_probe", status="not_run", runner_sha=RUNNER_SHA,
            )
            # Load mutable dicts
            ops_map = {k: json.loads((p / "operations.json").read_text(encoding="utf-8")) for k, p in (("d7", d7), ("d8", d8), ("d9", d9))}
            rec_map = {k: json.loads((p / "operations-receipt.json").read_text(encoding="utf-8")) for k, p in (("d7", d7), ("d8", d8), ("d9", d9))}
            # Keep dev7/dev8 schema as operations-windows/2 so reconcile_matrix accepts matching runner_sha
            if mutator is not None:
                mutator(ops_map, rec_map)
                s7 = _sync_batch(d7, ops_map["d7"], rec_map["d7"])
                s8 = _sync_batch(d8, ops_map["d8"], rec_map["d8"])
                s9 = _sync_batch(d9, ops_map["d9"], rec_map["d9"])
            out_json = td / "reconcile.json"
            out_md = td / "reconcile.md"
            args = [
                "--reconcile-matrix",
                "--require-complete-390",
                "--runner-sha", RUNNER_SHA,
                "--ops-runner-sha", RUNNER_SHA,
                "--prototype-runner-sha", RUNNER_SHA,
                "--batch", f"{d7}={s7}",
                "--batch", f"{d8}={s8}",
                "--batch", f"{d9}={s9}",
                "--batch", f"{dp}={sp}",
                "--report-json", str(out_json),
                "--report-md", str(out_md),
            ]
            return args, out_json

        def _by(ops_map, b, iid):
            return next(it for it in ops_map[b]["items"] if it["id"] == iid)

        def _drop_seqs(it, seqs):
            it["http_responses"] = [r for r in it["http_responses"] if r.get("sequence") not in seqs]
            for idx, r in enumerate(it["http_responses"], 1):
                r["sequence"] = idx

        # Control: valid 390-row 4-batch bundle passes rc=0
        with tempfile.TemporaryDirectory(prefix="ux4-p749-ok-") as td:
            args, out_json = _make_4batch(Path(td))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = ro.run_cli(args)
            self.assertEqual(rc, 0)
            rep = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(rep["total"], 390)

        # All 6 rejection groups must exit non-zero through the official CLI entry
        cases = [
            ("G1_x10_filter_unrelated", lambda o, r: _by(o, "d9", "X10")["ui_interactions"][5].__setitem__("detail", "unrelated")),
            ("G1_flow_sales_missing_retained", lambda o, r: _by(o, "d9", "flow-sales")["assertions"].append(
                {"check": "sales_upgrade_denominator_missing", "kind": "dom", "passed": True, "expected": "no positive denominator", "actual": "—"}
            )),
            ("G2_x1_total_mismatch", lambda o, r: next(
                a for a in _by(o, "d9", "X1")["assertions"] if a["check"] == "x1_model_delivery_visible"
            ).__setitem__("actual", "發布 00000000-0000-4000-8000-0000000000a1 共 1 筆")),
            ("G2_x7_pub_swap", lambda o, r: _by(o, "d9", "X7")["original_ids"].__setitem__("model_publication", "00000000-0000-4000-8000-000000009999")),
            ("G2_f05_sig_equals_review", lambda o, r: _by(o, "d9", "F05")["original_ids"].__setitem__(
                "signature_id", _by(o, "d9", "F05")["original_ids"]["review_case_id"]
            )),
            ("G3_f06_passed_with_handoff_field", lambda o, r: _by(o, "d9", "F06")["original_ids"].__setitem__(
                "sample_assigned_opportunity_id", "00000000-0000-4000-8000-000000000001"
            )),
            ("G4_f07_dup_sales_s01", lambda o, r: _by(o, "d9", "F07")["original_ids"].__setitem__(
                "sales_s01", [_by(o, "d9", "F07")["original_ids"]["sales_s01"][0]] * 4
            )),
            ("G4_uc12_expected_denom_0", lambda o, r: next(
                a for a in _by(o, "d8", "UC-12.normal")["assertions"] if a["check"] == "s01_mature_denominator_visible_after_roundtrip"
            )["expected"].__setitem__("denominator", 0)),
            ("G5_uc19_del_work_items", lambda o, r: _drop_seqs(_by(o, "d9", "UC-19.return"), {1, 3, 4, 6, 7})),
            ("G5_f19_del_work_items", lambda o, r: _drop_seqs(_by(o, "d9", "F19"), {2})),
            ("G5_x8_del_recovery_get", lambda o, r: _drop_seqs(_by(o, "d9", "X8"), {1, 3})),
            ("G5_x9_del_check_statuses", lambda o, r: _drop_seqs(_by(o, "d9", "X9"), {5})),
            ("G5_f05_del_artifact_get", lambda o, r: _drop_seqs(_by(o, "d9", "F05"), {2})),
            ("G5_flow_sales_del_s02_cohorts", lambda o, r: _drop_seqs(_by(o, "d9", "flow-sales"), {12})),
            ("G5_x10_del_source_rereads", lambda o, r: _drop_seqs(_by(o, "d9", "X10"), {1, 3, 5, 8})),
            ("G5_flow_control_del_analytics", lambda o, r: _drop_seqs(_by(o, "d9", "flow-control"), {3, 4})),
            ("G6_uc07_entry_not_run", lambda o, r: _by(o, "d7", "UC-07.entry").update(
                status="not_run", not_run_reason="cleared", missing_prerequisites=["t"], assertions=[]
            )),
            ("G6_uc01_event_missing", lambda o, r: _by(o, "d7", "UC-01.recovered")["original_ids"].__setitem__("replay_event_id", "missing")),
            ("G6_uc04_contract_eq_app", lambda o, r: _by(o, "d7", "UC-04.exception")["original_ids"].__setitem__(
                "contract_id", _by(o, "d7", "UC-04.exception")["original_ids"]["application_id"]
            )),
            ("G6_uc02_no_evidence_ref", lambda o, r: [
                resp["request_body"].pop("evidence_ref", None)
                for resp in _by(o, "d7", "UC-02.recovered")["http_responses"] if resp["method"] == "POST"
            ]),
            ("G6_uc03_empty_role_metrics_500", lambda o, r: (
                _by(o, "d7", "UC-03.exception").__setitem__("roles_used", []),
                _by(o, "d7", "UC-03.exception")["screenshots"].__setitem__("extra", []),
            )),
            *((f"flipped_{iid}", lambda o, r, batch=batch, iid=iid: _by(o, batch, iid).update(
                status="passed", not_run_reason=None, missing_prerequisites=[])) for batch, iid in (
                ("d7", "UC-03.recovered"), ("d8", "UC-10.recovered"), ("d8", "UC-11.return"))),
            ("G6_ctrl_unrelated", lambda o, r: _by(o, "d7", "UC-02.normal").__setitem__(
                "assertions", [{"check": "unrelated", "passed": True, "expected": True, "actual": True}]
            )),
        ]
        for label, mut in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory(prefix="ux4-p749-") as td:
                args, _ = _make_4batch(Path(td), mutator=mut)
                err_buf = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_buf):
                    rc = ro.run_cli(args)
                self.assertNotEqual(rc, 0, f"{label} should have been rejected")
                self.assertTrue(err_buf.getvalue().strip(), f"{label} produced empty stderr")


if __name__ == "__main__":
    unittest.main()

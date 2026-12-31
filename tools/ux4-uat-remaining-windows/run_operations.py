"""Run, verify, and reconcile UX4-UAT remaining 89 product operations and the full 390-item matrix.

Uses the pinned UX4-UAT tool checkout (6d0f8743...) and fixed product commit
M (7253c900...) without modifying any pinned files or DEV-6/7/8 tools.
Writes its own closed receipt schema (`UX4-UAT-Remaining-Windows/1`), integrates
draft KPI operations directly into this single entrypoint, and never impersonates
`UX4-UAT-Edge/2` or grants mother-card UX4-UAT acceptance.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from uuid import UUID, uuid4

SCHEMA = "UX4-UAT-Remaining-Windows/1"
LEGACY_OPERATIONS_SCHEMA = "UX4-UAT-Operations-Windows/1"
PROTOTYPE_SCHEMA = "UX4-UAT-Prototype-Windows/1"
EXPECTED_PRODUCT_SHA = "7253c90065bbc2c5591360c4e25bb14255fe3efa"
EXPECTED_TOOL_SHA = "6d0f8743eeb086827dec7559f3f8f829a19edeec"
MATRIX_BASE = "aac0ca10cd5289f4028e986dd6cdf77168df2b08"
EXPECTED_UAT_PR = 120
TOTAL_MATRIX_ITEMS = 390
TOTAL_MANUAL_MATRIX_ITEMS = 159
TOTAL_PROTOTYPE_NAV_ITEMS = 231
README_REL_PATH = "tools/ux4-uat-remaining-windows/README.md"
DEV7_README_REL_PATH = "tools/ux4-uat-operations-windows/README.md"
DEV8_README_REL_PATH = "tools/ux4-uat-operations-uc08-14/README.md"
DEV9_README_REL_PATH = "tools/ux4-uat-remaining-windows/README.md"
OPERATIONS_TRIAD_READMES = (
    DEV7_README_REL_PATH,
    DEV8_README_REL_PATH,
    DEV9_README_REL_PATH,
)
_DEV8_TRIGGER_SHARED_FILES = frozenset((
    "tools/ux4-uat-operations-windows/run_operations.py",
    "tools/ux4-uat-operations-windows/operations.mjs",
    "tools/ux4-uat-operations-windows/test_operations.mjs",
))
SIBLING_README_REL_PATHS = (
    DEV7_README_REL_PATH,
    DEV8_README_REL_PATH,
    "tools/ux4-uat-prototype-windows/README.md",
)

KNOWN_PRODUCT_FAILURES_AT_M: tuple[str, ...] = (
    "UC-01.return",
    "UC-02.return",
    "UC-06.entry",
    "UC-06.recovered",
    "UC-08.recovered",
    "F13",
)
KNOWN_PRODUCT_FAILURE_SCHEMAS_AT_M: dict[str, str] = {
    "UC-01.return": LEGACY_OPERATIONS_SCHEMA,
    "UC-02.return": LEGACY_OPERATIONS_SCHEMA,
    "UC-06.entry": LEGACY_OPERATIONS_SCHEMA,
    "UC-06.recovered": LEGACY_OPERATIONS_SCHEMA,
    "UC-08.recovered": LEGACY_OPERATIONS_SCHEMA,
    "F13": "UX4-UAT-Remaining-Windows/1",
}
KNOWN_PRODUCT_FAILURE_CARDS_AT_M: dict[str, str] = {
    "F13": "UX4-PROFILE",
}
# The fixed product or this runner cannot perform the operation, so no evidence can pass these items.
NOT_EXERCISABLE_AT_M: dict[str, str] = {
    "F05": "the runner never signs, so the revision it uploads has no signature receipt",
    "F11": "M08 ends a publication as corrected or withdrawn, never both",
    "X7": "the admin has no control to revoke one recipient after publication",
    "X8": "the admin has no control to replay a PSP callback",
}

SETUP_COMMANDS = (
    "node",
    "npm",
    "product",
    "archive",
    "venv",
    "dependencies",
    "admin",
    "build",
    "fixture",
    "browser",
)
VALID_STATUSES = ("passed", "failed", "not_run")
VALID_INTERACTION_TYPES = (
    "click",
    "fill",
    "select",
    "keyboard",
    "file_upload",
    "dialog",
    "goto",
    "reload",
)
WRITE_METHODS = frozenset(("POST", "PUT", "PATCH", "DELETE"))
VALID_DEFECT_CLASSES = ("product", "operation", "environment")
PNG_HEADER = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\x05\xa0\0\0\x03\x84"
PNG_FOOTER = b"\0\0\0\0IEND\xaeB\x60\x82"
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
ROLE_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
SECOND_TENANT_IDENTITY_RE = re.compile(r"^tenant-(?:[2-9]|[1-9]\d+)(?:-[a-z][a-z0-9-]{0,40})?$")
SAFE_IMAGE_NAME = re.compile(r"^[A-Za-z0-9._-]+\.png$")
NON_DOM_CHECK_RE = re.compile(
    r"^(?:api_only_|http_status$|status_code$|response_json$|response_body$|api_|http_|json_|(?:GET|POST|PUT|PATCH|DELETE)\s+/|query:)",
    re.IGNORECASE,
)
PLACEHOLDER_VALUES = frozenset({"seeded", "placeholder", "unknown", "n/a", "tbd", "todo"})
INVALID_VERSION_TOKENS = PLACEHOLDER_VALUES | frozenset({
    "null", "none", "error", "invalid", "unrelated", "fake", "bogus", "nan", "true", "false", "wrong",
})
POSITIVE_INT_STR_RE = re.compile(r"^[1-9]\d*$")
VALID_VERSION_TOKEN_RE = re.compile(r"^(?:[A-Za-z0-9][A-Za-z0-9._:/-]{0,70}[-:/_.])?v[1-9]\d*(?:\.\d+)*$")
VALID_SEMVER_RE = re.compile(r"^[1-9]\d*\.\d+(?:\.\d+)?$")
VALID_IF_MATCH_RE = re.compile(
    r'^(?:W/)?"?(?:[1-9]\d*|v[1-9]\d*(?:\.\d+)*|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"?$'
)
GE_CHECK_RE = re.compile(r"^(?:[a-z0-9_]+\s+)?([>=]+)\s*(\d+(?:\.\d+)?)(?:\s+\w+)?$", re.IGNORECASE)
VALID_SYNTHETIC_ROLES: frozenset[str] = frozenset((
    "accounting-adapter", "aml-adapter", "aml-officer", "aml-officer-2", "aml-supervisor",
    "analyst", "analyst-2", "analyst-reviewer", "analyst-signer",
    "audit-finance-owner", "audit-reviewer", "audit-service-owner",
    "cms-operator", "cms-supervisor", "commission-approver", "commission-operator",
    "company-acceptor", "compliance-reviewer", "compliance-supervisor",
    "contract-operator", "contract-supervisor", "delivery-operator", "delivery-supervisor",
    "entitlement-service", "finance-checker", "finance-operator",
    "hr-maker-checker", "hr-operator", "hr-supervisor", "internal-auditor", "kyc-reviewer",
    "legendflow-adapter", "marketing", "member-a", "member-b",
    "member-portfolio-advisor", "member-portfolio-advisor-2", "member-portfolio-supervisor",
    "ownership-service", "pantheon-adapter", "payment-adapter", "payroll-adapter", "payroll-operator",
    "platform-admin", "product-operator", "refund-service", "research-intake-service",
    "research-supervisor", "sales", "sales-2", "sales-supervisor", "sales-supervisor-2",
    "servant-adapter", "service-agent", "service-agent-2", "service-messaging-adapter",
    "service-response-service", "service-supervisor", "signature-adapter",
    "suitability-authorizer", "suitability-reviewer", "worker",
))

REPO_ROOT = Path(__file__).resolve().parents[2]
COVERAGE_PATH = REPO_ROOT / "tests/e2e/ux4_uat/windows/coverage.json"
MANUAL_MATRIX_PATH = REPO_ROOT / "tests/e2e/ux4_uat/windows/manual_matrix.json"


def require(ok: object, message: str) -> None:
    if not ok:
        raise ValueError(message)


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def unique_object_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def decode_json(data: bytes) -> object:
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique_object_pairs)


def write_json(path: Path, obj: object) -> bytes:
    raw = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(raw)
    tmp.replace(path)
    return raw


def check_loopback(origin: object) -> str:
    require(isinstance(origin, str), "invalid loopback origin")
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", origin)
    require(match and 1024 <= int(match[1]) <= 65535, "invalid loopback origin")
    return origin


def check_uuid(value: object, label: str) -> str:
    require(isinstance(value, str) and value.strip() != "", f"missing/empty {label}")
    try:
        parsed = UUID(value)
    except ValueError as exc:
        raise ValueError(f"invalid UUID for {label}: {value!r}") from exc
    require(str(parsed) == value, f"non-canonical UUID for {label}: {value!r}")
    return value


def check_regular_file(path: Path, name: str) -> bytes:
    is_junction = getattr(path, "is_junction", lambda: False)()
    require(
        not path.is_symlink() and not is_junction and path.is_file(),
        f"missing or unsafe file: {name}",
    )
    return path.read_bytes()


def check_sha_binding(
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    *,
    runner_sha: str | None = None,
    require_runner_sha: bool = False,
) -> None:
    require(HEX40.fullmatch(candidate_sha) is not None, "invalid candidate_sha format")
    require(HEX40.fullmatch(product_sha) is not None, "invalid product_sha format")
    require(
        product_sha != MATRIX_BASE,
        f"product_sha must not be legacy MATRIX_BASE {MATRIX_BASE}",
    )
    require(
        candidate_sha == EXPECTED_TOOL_SHA,
        f"candidate_sha mismatch: expected {EXPECTED_TOOL_SHA}, got {candidate_sha}",
    )
    require(
        product_sha == EXPECTED_PRODUCT_SHA,
        f"product_sha mismatch: expected {EXPECTED_PRODUCT_SHA}, got {product_sha}",
    )
    require(
        uat_pr == EXPECTED_UAT_PR and type(uat_pr) is int,
        f"uat_pr mismatch: expected {EXPECTED_UAT_PR}, got {uat_pr}",
    )
    if require_runner_sha or runner_sha is not None:
        require(runner_sha not in (candidate_sha, product_sha), "runner_sha must identify the independent DEV-9 runner")
        require(
            isinstance(runner_sha, str) and HEX40.fullmatch(runner_sha) is not None,
            f"invalid runner_sha format: {runner_sha!r}",
        )
        require(
            runner_sha != MATRIX_BASE,
            f"runner_sha must not be legacy MATRIX_BASE {MATRIX_BASE}",
        )


def _check_non_empty_str(value: object, label: str) -> str:
    require(isinstance(value, str) and value.strip() != "", f"missing/empty {label}")
    return value


def _is_version_key(key: str) -> bool:
    return key == "version" or key.endswith("_version") or key.endswith("_version_number")


INT_VERSION_KEYS: frozenset[str] = frozenset((
    "before_version",
    "after_query_version",
    "matching_version",
    "upload_version",
    "professional_version",
    "v1_revision",
    "returned_revision",
    "reupload_version",
    "draft_revision",
    "simulated_revision",
    "baseline_revision",
    "after_return_version",
    "after_revise_version",
    "after_approve_version",
    "after_escalate_version",
    "after_workpaper_version",
    "after_remediation_version",
    "after_review_version",
    "before_work_version",
    "before_staff_revision",
    "before_change_revision",
    "stale_before_version",
    "recuse_revision",
    "reconciliation_version",
    "refund_version",
    "invoice_version",
    "revenue_run_version",
    "case_version",
    "aml_version",
    "material_version",
    "people_version",
    "change_version",
    "work_version",
    "recovery_version",
    "audit_plan_version",
    "review_version",
    "delivery_version",
    "complaint_version", "opportunity_version",
    "workspace_version",
    "authorization_version",
    "customer_version",
    "contract_version",
    "application_version",
    "pending_version",
    "rejected_application_version",
    "original_contract_version",
    "report_version_number",
    "v1_version_number",
    "v2_version_number",
    "approved_revision",
    "revised_revision",
))


def _contains_field(text: str, value: str) -> bool:
    left = r"(?<![A-Za-z0-9_.-])" if re.match(r"[A-Za-z0-9]", value) else ""
    right = r"(?![A-Za-z0-9_.-])" if re.search(r"[A-Za-z0-9]$", value) else ""
    return bool(value) and re.search(left + re.escape(value) + right, text) is not None


def _has_version_token(text: str, token: str) -> bool:
    if not isinstance(text, str) or not isinstance(token, str) or not token.strip():
        return False
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(token.strip())}(?![A-Za-z0-9_.-])", text) is not None


def _get_nested(obj: object, dotted_key: str) -> tuple[bool, object]:
    cur = obj
    for part in dotted_key.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False, None
        cur = cur[part]
    return True, cur


def _validate_version_entity_separation(item_id: str, original_ids: dict[str, object]) -> None:
    entity_values: set[str] = set()
    for k, v in original_ids.items():
        if not isinstance(k, str):
            continue
        if _is_version_key(k) or k.endswith("_sha256") or k in ("period", "dates", "state_notes", "records"):
            continue
        if isinstance(v, str) and v.strip():
            entity_values.add(v.strip())
        elif isinstance(v, list):
            for el in v:
                if isinstance(el, str) and el.strip():
                    entity_values.add(el.strip())
    for k, v in original_ids.items():
        if isinstance(k, str) and _is_version_key(k) and isinstance(v, str) and v.strip() in entity_values:
            raise ValueError(f"{item_id}: version key {k!r} cannot equal entity ID {v!r}")
        numeric = k in INT_VERSION_KEYS or (k == "version" and k in ITEM_CONTRACTS[item_id]["required_original_id_keys"])
        if k == "policy_version" and item_id == "F17":
            numeric = True
        if numeric:
            require(
                type(v) is int and v >= 1,
                f"{item_id}: aggregate version key {k!r} must be a positive integer, got {v!r}",
            )


def _is_valid_original_version(value: object) -> bool:
    if type(value) is int:
        return value >= 1
    if isinstance(value, str):
        if value == "" or value != value.strip():
            return False
        if value.lower() in INVALID_VERSION_TOKENS:
            return False
        return bool(
            POSITIVE_INT_STR_RE.fullmatch(value)
            or UUID_RE.fullmatch(value)
            or VALID_VERSION_TOKEN_RE.fullmatch(value)
            or VALID_SEMVER_RE.fullmatch(value)
        )
    return False


def _has_original_version(original_ids: dict[str, object]) -> bool:
    return any(
        _is_version_key(key) and _is_valid_original_version(value)
        for key, value in original_ids.items()
    )


def _is_non_empty_id_value(key: str, value: object) -> bool:
    if value is None or isinstance(value, bool):
        return False
    if key.endswith("_sha256"):
        return isinstance(value, str) and HEX64.fullmatch(value) is not None
    if isinstance(value, str):
        return value.strip() != "" and value.strip().lower() not in PLACEHOLDER_VALUES
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, list):
        return len(value) > 0
    if isinstance(value, dict):
        return len(value) > 0
    return False


def _validate_original_ids(
    item_id: str,
    original_ids: dict[str, object],
    contract: dict[str, object],
) -> None:
    require(len(original_ids) >= 1, f"{item_id}: passed item requires original_ids")
    for key, value in original_ids.items():
        if isinstance(key, str) and _is_version_key(key):
            require(
                _is_valid_original_version(value),
                f"{item_id}: invalid original version for {key!r}: {value!r}",
            )
    _validate_version_entity_separation(item_id, original_ids)
    require(
        _has_original_version(original_ids),
        f"{item_id}: passed item original_ids requires a valid original version (version / *_version / *_version_number)",
    )
    placeholder = _contains_placeholder(original_ids)
    require(
        placeholder is None,
        f"{item_id}: passed item original_ids contains forbidden placeholder value: {placeholder}",
    )
    required_keys = contract.get("required_original_id_keys", ())
    for req_key in required_keys:  # type: ignore[union-attr]
        require(
            req_key in original_ids,
            f"{item_id}: missing required original_ids key {req_key!r}",
        )
        require(
            _is_non_empty_id_value(str(req_key), original_ids[req_key]),
            f"{item_id}: invalid/empty required original_ids[{req_key!r}]: {original_ids[req_key]!r}",
        )


def _contains_placeholder(value: object) -> str | None:
    if isinstance(value, str):
        if value.strip().lower() in PLACEHOLDER_VALUES:
            return value
        return None
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str) and (
                _is_version_key(k) or k.endswith("_id")
            ):
                hit = _contains_placeholder(v)
                if hit is not None:
                    return f"{k}={hit!r}"
    elif isinstance(value, list):
        for elem in value:
            hit = _contains_placeholder(elem)
            if hit is not None:
                return hit
    return None


def _is_visible_dom_assertion(check: dict[str, object]) -> bool:
    name = check.get("check")
    return (
        isinstance(name, str)
        and name.strip() != ""
        and not NON_DOM_CHECK_RE.match(name.strip())
        and check.get("kind") == "dom"
        and check.get("passed") is True
    )


def _has_visible_assertion(assertions: list[dict[str, object]]) -> bool:
    return any(_is_visible_dom_assertion(a) for a in assertions)


def _exact_equal(expected: object, actual: object) -> bool:
    if isinstance(expected, bool) or isinstance(actual, bool):
        return type(expected) is type(actual) and expected is actual
    return expected == actual


CUSTOMER_TABS = {"contracts": "契約與權益", "profile": "投資 Profile", "portfolios": "Portfolio",
                 "signals": "訊號與研究交付", "opportunities": "業務機會", "services": "服務與客服"}
SIGNING_BLOCKS = {"PEOPLE_INSTRUMENT_CONFLICT": "有未解除的標的利益衝突",
                  "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING": "資格缺少或已到期",
                  "PEOPLE_ACCESS_REVIEW_EXPIRED": "職權複核期限已到"}

COUNT_ZERO_CHECKS: frozenset[str] = frozenset((
    "F02_quarantined", "F04_cannot_take",
    "no metrics or records after denial",
    "unexpected HTTP rejection",
    "maker_cannot_self_approve_refund",
    "F14_internal_note_separated", "no_residual_recovery_rows_after_switch",
    "uc21_absent_from_unknown_queue",
    "uc21_live_access_denied_zero_rows",
    "uc16_maker_cannot_self_approve",
    "F16_no_attachments", "F09_no_disabled_purchase", "F09_sales_cannot_order", "x3_no_choices", "x3_empty_table",
    "uc16_no_resubmit_button",
    "x8_no_resubmit_button", "x8_no_replay_control", "x7_no_revoke_control", "x10_no_draft_entry", "x10_v2_cohort_count",
    "uc18_marketing_cannot_decide", "uc18_no_usage",
    "uc20_owner_cannot_close_finding",
    "uc19_self_cannot_approve_own_change", "uc19_no_sign_link", "F13_no_residual",
    *("F13_restricted_" + key for key in CUSTOMER_TABS),
    "x9_sales_no_restricted_attachment",
    "x10_marketing_no_drill_link",
    "x6_no_residual_rows",
    "x6_no_residual_facts",
    "x6_no_residual_actions",
    "x6_no_m07_panels",
    "x6_kpi_no_drill",
    "uc21_return_no_resubmit",
    "F15_pending_maker_cannot_approve",
    "F18_owner_cannot_close",
    "uc21_no_unauthorized_work_items",
    "uc21_unauthorized_zero_work_items",
    "F12_member_a_no_b_contract",
    "F09_no_price_edit_input",
))
COUNT_ONE_CHECKS: frozenset[str] = frozenset((
    "F04_received_once", "checker_sees_approval_control",
    "uc16_single_journal_entry",
    "x6_single_lookup_post",
    "kpi_receipt_dom_count",
    "model_pub_single_delivery",
))
COUNT_POS_INT_CHECKS: frozenset[str] = frozenset((
    "rendered rows",
    "source count",
    "private_single_recipient_delivery",
    "x1_publication_row_count",
    "flow_control_commission_row_count",
    "F10_models_count",
))
COUNT_NONNEG_INT_CHECKS: frozenset[str] = frozenset((
    "cohort count",
    "page length",
    "query size",
))
MIDNIGHT_COUNT_RE = re.compile(r"^midnight:(?:before|after|midnight):count$")
REVENUE_JOURNALS_RE = re.compile(r"^revenue:(?:calculated|posted):\d+:journals$")
POSITIVE_NUMERIC_RE = re.compile(
    r"^(?:midnight:(?:before|after|midnight):total|F21_midnight_(?:before|after)_total|cost:(?:shared_research|ai|data|labor|fulfilment|sum))$"
)
BOOL_TRUE_CHECKS: frozenset[str] = frozenset((
    "keyboard_tab_order_recorded",
    "keyboard_return_focus_visible",
    "x5_draft_cannot_freeze",
    "x6_sign_disabled",
    "x6_return_same_row",
    "x6_return_focus_visible",
    "x6_return_collapsed",
    "receipts_audit_pack_sha_valid",
    "uc21_return_same_row",
    "uc21_return_focus_visible",
    "uc21_return_scroll_restored",
    "keyboard_after_query_return_ok",
    "F01_user_focus", "F01_return_focus_scroll", "F01_focus_during_loading",
    "F20_same_focus",
    "F20_dual_scroll_restored",
))
BOOL_FALSE_CHECKS: frozenset[str] = frozenset((
    "x5_zero_publication_for_draft",
    "x5_zero_delivery_for_draft",
    "uc17_no_restricted_note_leak",
))
HTTP_STATUS_CHECK_RE = re.compile(r"^(?:(?:GET|POST|PUT|PATCH|DELETE)\s+/|.*_(?:http|http_status|http_404)$)")
HASH_ROUTE_CHECKS: frozenset[str] = frozenset((
    "return to F21",
    "source route",
    "destination",
    "source href",
    "F04_review_href",
    "F10_contract_href",
))


def _check_non_null_non_empty_value(item_id: str, name: str, label: str, val: object) -> None:
    require(val is not None, f"{item_id}: passed assertion {name!r} has null {label}")
    if isinstance(val, str):
        require(val.strip() != "", f"{item_id}: passed assertion {name!r} has empty/whitespace {label}")
    elif isinstance(val, (list, dict)):
        require(len(val) > 0, f"{item_id}: passed assertion {name!r} has empty {label}")
    elif isinstance(val, float):
        require(math.isfinite(val), f"{item_id}: passed assertion {name!r} has non-finite {label}: {val!r}")


def _check_passed_assertion_consistency(
    item_id: str,
    check: dict[str, object],
    original_ids: dict[str, object] | None = None,
) -> None:
    name = str(check["check"])
    kind = check["kind"]
    expected = check["expected"]
    actual = check["actual"]
    oids = original_ids or {}

    _check_non_null_non_empty_value(item_id, name, "expected", expected)
    _check_non_null_non_empty_value(item_id, name, "actual", actual)

    # Type and semantic rules checked BEFORE equality
    if item_id == "F13" and (name == "F13_sources" or name.startswith("F13_rows_")):
        require(type(actual) is int and type(expected) is int and actual == expected > 0,
                f"F13: invalid visible count for {name}")
        return
    if name in COUNT_ZERO_CHECKS:
        require(
            type(expected) is int and type(actual) is int and expected == 0 and actual == 0,
            f"{item_id}: passed assertion {name!r} must have integer expected=0 and actual=0, got expected={expected!r} actual={actual!r}",
        )
        return
    if name in COUNT_ONE_CHECKS:
        require(
            type(expected) is int and type(actual) is int and expected == 1 and actual == 1,
            f"{item_id}: passed assertion {name!r} must have integer expected=1 and actual=1, got expected={expected!r} actual={actual!r}",
        )
        return
    if name in COUNT_POS_INT_CHECKS:
        require(
            type(expected) is int and type(actual) is int and expected >= 1 and expected == actual,
            f"{item_id}: passed assertion {name!r} must have matching integer >= 1, got expected={expected!r} actual={actual!r}",
        )
        return
    if name in COUNT_NONNEG_INT_CHECKS or MIDNIGHT_COUNT_RE.fullmatch(name) or REVENUE_JOURNALS_RE.fullmatch(name):
        require(
            type(expected) is int and type(actual) is int and expected >= 0 and expected == actual,
            f"{item_id}: passed assertion {name!r} must have matching integer >= 0, got expected={expected!r} actual={actual!r}",
        )
        return
    if POSITIVE_NUMERIC_RE.fullmatch(name):
        require(
            not isinstance(expected, bool)
            and not isinstance(actual, bool)
            and isinstance(expected, (int, float))
            and isinstance(actual, (int, float))
            and math.isfinite(expected)
            and math.isfinite(actual)
            and expected > 0
            and actual == expected,
            f"{item_id}: passed assertion {name!r} must have matching finite number > 0, got expected={expected!r} actual={actual!r}",
        )
        return
    if name in BOOL_TRUE_CHECKS:
        require(
            expected is True and actual is True,
            f"{item_id}: passed assertion {name!r} must have expected=True and actual=True, got expected={expected!r} actual={actual!r}",
        )
        return
    if name in BOOL_FALSE_CHECKS:
        require(
            expected is False and actual is False,
            f"{item_id}: passed assertion {name!r} must have expected=False and actual=False, got expected={expected!r} actual={actual!r}",
        )
        return
    if name == "refund_preview_sha256":
        require(
            expected == "64-hex sha256"
            and isinstance(actual, str)
            and HEX64.fullmatch(actual) is not None
            and actual == str(oids.get("preview_sha256", "")),
            f"{item_id}: {name!r} must match 64-hex original_ids.preview_sha256, got expected={expected!r} actual={actual!r}",
        )
        return
    if name == "F02_isolated_id":
        require(
            expected == "distinct quarantined catalog UUID"
            and isinstance(actual, str)
            and UUID_RE.fullmatch(actual) is not None
            and actual == str(oids.get("isolated_id", ""))
            and actual != str(oids.get("catalog_id", "")),
            f"{item_id}: {name!r} must match distinct UUID original_ids.isolated_id, got expected={expected!r} actual={actual!r}",
        )
        return
    if name == "F01_approval_id":
        require(
            isinstance(actual, str)
            and UUID_RE.fullmatch(actual) is not None
            and expected == actual
            and actual == str(oids.get("approval_id", "")),
            f"{item_id}: {name!r} must match UUID original_ids.approval_id, got expected={expected!r} actual={actual!r}",
        )
        return
    if name == "f05_source_download_sha256":
        require(
            expected == "64-hex sha256 and bytes > 0"
            and isinstance(actual, dict)
            and isinstance(actual.get("sha256"), str)
            and HEX64.fullmatch(actual["sha256"]) is not None
            and type(actual.get("bytes")) is int
            and actual["bytes"] > 0,
            f"{item_id}: passed dom assertion {name!r} has invalid sha256/bytes payload: expected={expected!r} actual={actual!r}",
        )
        expected_dl_sha = oids.get("source_download_sha256")
        if expected_dl_sha is not None:
            require(
                actual["sha256"] == str(expected_dl_sha),
                f"{item_id}: {name!r} sha256={actual['sha256']!r} disagrees with original_ids.source_download_sha256={expected_dl_sha!r}",
            )
        return
    if name in ("sales_upgrade_denominator_missing", "sales_renewal_denominator_missing"):
        require(
            expected == "no positive denominator" and isinstance(actual, str) and actual.strip() != ""
            and re.search(r"分母(?:：\S+)? [1-9]", actual) is None,
            f"{item_id}: {name!r} must show the metric without a positive denominator, got {actual!r}",
        )
        return
    if name.startswith("CRM widget "):
        require(
            type(expected) is int and type(actual) is int and 100 <= expected <= 599 and actual == expected,
            f"{item_id}: passed assertion {name!r} must have matching HTTP status int, got expected={expected!r} actual={actual!r}",
        )
        return

    if kind == "http":
        if HTTP_STATUS_CHECK_RE.match(name):
            require(
                type(actual) is int and 100 <= actual <= 599,
                f"{item_id}: passed http assertion {name!r} actual must be HTTP status int, got {actual!r}",
            )
            if expected == "2xx" and 200 <= actual < 300:
                return
            if expected == "200 or 204" and actual in (200, 204):
                return
            if expected == "403 or 404" and actual in (403, 404):
                return
            if type(expected) is int and actual == expected:
                return
            raise ValueError(
                f"{item_id}: passed http assertion {name!r} has inconsistent expected={expected!r} vs actual={actual!r}"
            )
        if name.startswith("query:"):
            require(
                isinstance(expected, str) and isinstance(actual, str) and expected == actual,
                f"{item_id}: passed http assertion {name!r} must have matching non-empty strings, got expected={expected!r} actual={actual!r}",
            )
            return
        if _exact_equal(expected, actual):
            return
        if expected == "2xx" and type(actual) is int and 200 <= actual < 300:
            return
        if expected == "200 or 204" and type(actual) is int and actual in (200, 204):
            return
        if expected == "403 or 404" and type(actual) is int and actual in (403, 404):
            return
        raise ValueError(
            f"{item_id}: passed http assertion {name!r} has inconsistent expected={expected!r} vs actual={actual!r}"
        )

    if kind == "dom":
        require(
            isinstance(expected, str) and isinstance(actual, str) and expected.strip() != "" and actual.strip() != "",
            f"{item_id}: passed dom assertion {name!r} must have non-empty string expected/actual, got expected={expected!r} actual={actual!r}",
        )
        if name in HASH_ROUTE_CHECKS:
            require(
                actual.startswith("#/"),
                f"{item_id}: passed dom assertion {name!r} actual must start with '#/', got {actual!r}",
            )
        if name == "flow_control_audit_pack_sha":
            pack_sha = str(oids.get("evidence_pack_sha256", ""))
            require(
                HEX64.fullmatch(pack_sha) is not None and pack_sha in expected and pack_sha in actual,
                f"{item_id}: flow_control_audit_pack_sha must verify exact 64-hex evidence_pack_sha256 (not 'SHA-256' fallback)",
            )
        elif name == "flow_control_commission_reversal_visible":
            cid = str(oids.get("commission_entry_id", ""))
            require(
                cid != "" and cid in expected and cid in actual and (expected.startswith("includes ") or expected != actual),
                f"{item_id}: {name!r} must verify commission_entry_id {cid!r} in DOM (not self-comparison)",
            )
        elif name == "x9_cross_tenant_not_found":
            cid = str(oids.get("aml_case_id", ""))
            require(
                cid == "" or cid not in actual,
                f"{item_id}: {name!r} actual DOM leaked restricted aml_case_id {cid!r}",
            )

        if _exact_equal(expected, actual):
            return
        if expected.startswith("token ") and len(expected) > 6:
            if _has_version_token(actual, expected[6:]):
                return
        elif expected.startswith("includes ") and len(expected) > 9:
            needle = expected[9:]
            if _contains_field(actual, needle):
                return
        elif " or " in expected:
            parts = [p.strip() for p in expected.split(" or ") if p.strip()]
            if any(_contains_field(actual, p) for p in parts):
                return
        raise ValueError(
            f"{item_id}: passed dom assertion {name!r} has inconsistent expected={expected!r} vs actual={actual!r}"
        )

    if kind == "data":
        if _exact_equal(expected, actual):
            return
        if isinstance(expected, str) and expected.startswith("includes ") and len(expected) > 9:
            if isinstance(actual, str) and expected[9:] in actual:
                return
        if isinstance(expected, str):
            m = GE_CHECK_RE.match(expected.strip())
            if m and m.group(1) == ">=" and isinstance(actual, (int, float)) and not isinstance(actual, bool):
                if actual >= float(m.group(2)):
                    return
            if expected.strip() == "< 0" and isinstance(actual, (int, float)) and not isinstance(actual, bool):
                if math.isfinite(actual) and actual < 0:
                    return
            if expected == "service_cost_per_customer present" and actual == "service_cost_per_customer":
                return
            if expected == "M13 fulfilment source" and isinstance(actual, list) and len(actual) > 0:
                return
            if isinstance(actual, str) and expected.strip() != "" and expected in actual:
                return
        raise ValueError(
            f"{item_id}: passed data assertion {name!r} has inconsistent expected={expected!r} vs actual={actual!r}"
        )


def _rule(
    method: str,
    path_pattern: str,
    statuses: tuple[int, ...],
    *,
    if_match: bool = False,
    if_match_from_id_key: str | None = None,
    expected: bool = False,
    bind_id_key: str | None = None,
    bind_id_keys: tuple[str, ...] | None = None,
    role: str | None = None,
    role_from_id_key: str | None = None,
    body_fields: dict[str, object] | None = None,
    body_id_keys: dict[str, str] | None = None,
) -> dict[str, object]:
    return {
        "method": method,
        "path_re": re.compile(path_pattern),
        "path_desc": path_pattern,
        "statuses": statuses,
        "if_match": if_match or (if_match_from_id_key is not None),
        "if_match_from_id_key": if_match_from_id_key,
        "expected": expected,
        "bind_id_key": bind_id_key,
        "bind_id_keys": bind_id_keys,
        "role": role,
        "role_from_id_key": role_from_id_key,
        "body_fields": dict(body_fields) if body_fields is not None else None,
        "body_id_keys": dict(body_id_keys) if body_id_keys is not None else None,
    }


def _rule_matches_http(
    rule: dict[str, object],
    resp: dict[str, object],
    original_ids: dict[str, object],
) -> bool:
    if resp["method"] != rule["method"]:
        return False
    m = rule["path_re"].fullmatch(resp["path"])  # type: ignore[union-attr]
    if m is None:
        return False
    if resp["status"] not in rule["statuses"]:  # type: ignore[operator]
        return False
    if rule["expected"] and resp.get("expected") is not True:
        return False
    if resp["method"] in WRITE_METHODS:
        if not isinstance(resp.get("request_body"), dict) or not resp["request_body"]:
            return False
        if not rule["if_match"] and resp.get("if_match") is not None:
            return False
    if rule["if_match"]:
        if_match_val = resp.get("if_match")
        if not isinstance(if_match_val, str) or VALID_IF_MATCH_RE.fullmatch(if_match_val) is None:
            return False
    if_match_key = rule.get("if_match_from_id_key")
    if if_match_key is not None:
        expected_ver = original_ids.get(str(if_match_key))
        if expected_ver is None or resp.get("if_match") != f'"{expected_ver}"':
            return False
    bind_id_keys = rule.get("bind_id_keys")
    if bind_id_keys is not None:
        for idx, bkey in enumerate(bind_id_keys, start=1):  # type: ignore[arg-type]
            expected_entity = original_ids.get(str(bkey))
            if expected_entity is None or str(expected_entity).strip() == "":
                return False
            if not m.lastindex or m.lastindex < idx or m.group(idx) != str(expected_entity):
                return False
    else:
        bind_id_key = rule.get("bind_id_key")
        if bind_id_key is not None and m.lastindex and m.lastindex >= 1:
            expected_entity = original_ids.get(str(bind_id_key))
            if expected_entity is None or str(expected_entity).strip() == "":
                return False
            elif m.group(1) != str(expected_entity):
                return False
    req_role = rule.get("role")
    if req_role is not None:
        resp_role = resp.get("role")
        if resp_role != req_role:
            return False
    role_from_key = rule.get("role_from_id_key")
    if role_from_key is not None:
        expected_role = original_ids.get(str(role_from_key))
        resp_role = resp.get("role")
        if expected_role is None or str(expected_role).strip() == "" or resp_role is None:
            return False
        if resp_role != str(expected_role):
            return False
    body_fields = rule.get("body_fields")
    if body_fields is not None:
        req_body = resp.get("request_body")
        if not isinstance(req_body, dict):
            return False
        for key, expected_val in body_fields.items():  # type: ignore[union-attr]
            found, actual_val = _get_nested(req_body, str(key))
            if not found or not _exact_equal(expected_val, actual_val):
                return False
    body_id_keys = rule.get("body_id_keys")
    if body_id_keys is not None:
        req_body = resp.get("request_body")
        if not isinstance(req_body, dict):
            return False
        for key, id_key in body_id_keys.items():  # type: ignore[union-attr]
            expected_val = original_ids.get(str(id_key))
            if expected_val is None or str(expected_val).strip() == "":
                return False
            found, actual_val = _get_nested(req_body, str(key))
            if not found or not _exact_equal(expected_val, actual_val):
                return False
    return True


def _validate_ordered_http_sequence(
    item_id: str,
    http_responses: list[dict[str, object]],
    original_ids: dict[str, object],
    rules: list[dict[str, object]],
) -> list[dict[str, object]]:
    matched: list[dict[str, object]] = []
    cursor = 0
    for step_idx, rule in enumerate(rules):
        hit = None
        for idx in range(cursor, len(http_responses)):
            resp = http_responses[idx]
            if _rule_matches_http(rule, resp, original_ids):
                hit = resp
                cursor = idx + 1
                break
        require(
            hit is not None,
            f"{item_id}: missing required HTTP contract {rule['method']} {rule['path_desc']} "
            f"at ordered step[{step_idx}] bind_id_key={rule.get('bind_id_key')} "
            f"role={rule.get('role')} if_match={rule['if_match']} version={rule.get('if_match_from_id_key')} "
            f"body_fields={rule.get('body_fields')} body_id_keys={rule.get('body_id_keys')}",
        )
        assert hit is not None
        matched.append(hit)
    return matched


def _is_approved_expected_4xx(
    resp: dict[str, object],
    contract: dict[str, object],
    original_ids: dict[str, object],
    status: str,
) -> bool:
    if resp.get("expected") is not True:
        return False
    allowed = contract.get("allowed_expected_http", ())
    for rule in allowed:  # type: ignore[union-attr]
        if _rule_matches_http(rule, resp, original_ids):
            return True
    return False


CATALOG_REVIEWS = (("product_verified", "product-operator"), ("research_verified", "research-supervisor"),
                   ("compliance_approved", "compliance-reviewer"), ("pause", "product-operator"))


def _build_item_contracts(
    remaining_ids: tuple[str, ...],
    manual_matrix: dict[str, dict[str, object]],
) -> dict[str, dict[str, object]]:
    # Base matrix binding for all 89 items
    contracts: dict[str, dict[str, object]] = {}
    for item_id in remaining_ids:
        meta = manual_matrix[item_id]
        contracts[item_id] = {
            "frame": meta["frame"],
            "role": meta["role"],
            "start_ref": meta["start_ref"],
            "required_roles": {meta["role"]},
            "required_http": [],
            "required_dom_checks": (),
            "required_original_id_keys": (),
        }

    # KPI (13 items)
    for item_id in remaining_ids:
        if item_id.startswith("KPI-"):
            role = str(manual_matrix[item_id]["role"])
            metric_id = item_id[4:]
            contracts[item_id]["required_roles"] = {role, "compliance-reviewer"}
            req_http = [
                _rule("GET", r"^/api/v1/analytics/metrics$", (200,), role=role),
                _rule("GET", rf"^/api/v1/analytics/metrics/{re.escape(metric_id)}/records$", (200,), role=role),
            ]
            req_dom = [
                "metric", "denominator", "completeness", "source version",
                "drill heading", "destination heading", "return to F21",
                "no metrics or records after denial",
            ]
            req_ids = ["metric", "metric_version", "source_version", "period"]
            if metric_id == "refund_completion_time":
                req_http.append(_rule("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", (200,), bind_id_key="refund_id", role="finance-operator"))
                req_dom.append("kpi_bound_source_visible")
                req_ids.append("refund_id")
            elif metric_id == "automatic_reconciliation_rate":
                req_dom.append("kpi_bound_source_visible")
                req_ids.append("settlement_import_id")
            elif metric_id == "valid_delivery_rate":
                req_dom.extend(["kpi_bound_source_visible", "kpi_receipt_dom_count"])
                req_ids.extend(["receipt_id", "receipt_event_id"])
            elif metric_id == "service_cost_per_customer":
                req_dom.append("kpi_bound_source_visible")
            req_http.append(_rule("GET", r"^/api/v1/analytics/metrics$", (403,), expected=True, role="compliance-reviewer"))
            contracts[item_id]["required_http"] = req_http
            contracts[item_id]["required_dom_checks"] = tuple(req_dom)
            contracts[item_id]["required_original_id_keys"] = tuple(req_ids)

    # Interactions (5 items)
    contracts["midnight"]["required_http"] = [
        _rule("GET", r"^/api/v1/analytics/metrics$", (200,), role="finance-operator"),
        _rule("GET", r"^/api/v1/analytics/service-economics$", (200,), role="finance-operator"),
        _rule("GET", r"^/api/v1/finance/revenue-runs/([^/]+)$", (200,), bind_id_key="approved_run_id", role="finance-operator"),
    ]
    contracts["midnight"]["required_dom_checks"] = (
        "midnight:before:total", "midnight:after:total", "midnight:midnight:total",
        "midnight:midnight:payment_ids",
        "cost:sum", "revenue:posted:3:total",
    )
    contracts["midnight"]["required_original_id_keys"] = ("dates", "approved_run_id", "payment_ids", "revenue_run_version")
    contracts["keyboard"]["required_roles"] = {"service-agent", "delivery-operator"}
    contracts["keyboard"]["required_http"] = [
        _rule("GET", r"^/api/v1/operations/recovery$", (200,), role="delivery-operator"),
        _rule("GET", r"^/api/v1/operations/recovery/([^/]+)$", (200,), bind_id_key="case_id", role="delivery-operator"),
        _rule("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", (200,), if_match_from_id_key="before_version", bind_id_key="case_id", role="delivery-operator", body_fields={"action": "query_original"}),
        _rule("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", (200,), if_match_from_id_key="after_query_version", bind_id_key="case_id", role="delivery-operator", body_fields={"action": "handoff", "reason": "callback_evidence_required"}),
    ]
    contracts["keyboard"]["required_dom_checks"] = (
        "keyboard_tab_order_recorded", "keyboard_after_query_return_ok", "keyboard_return_focus_visible",
    )
    contracts["keyboard"]["required_original_id_keys"] = (
        "case_id", "before_version", "after_query_version", "recovery_version",
    )
    contracts["forms"]["required_roles"] = {"member-a", "finance-operator"}
    contracts["forms"]["required_http"] = [
        _rule("POST", r"^/api/v1/subscriptions/applications$", (422,), expected=True, role="member-a", body_fields={"preceding_contract_id": "bad-contract", "plan_id": "model_signal"}, body_id_keys={"handoff_id": "handoff_id"}),
        _rule("GET", r"^/api/v1/finance/payments/([^/]+)/trace$", (200,), bind_id_key="payment_id", role="finance-operator"),
        _rule("POST", r"^/api/v1/finance/refunds/preview$", (422,), expected=True, role="finance-operator"),
        _rule("POST", r"^/api/v1/finance/refunds/preview$", (200,), role="finance-operator"),
    ]
    contracts["forms"]["required_dom_checks"] = (
        "forms_blank_error", "forms_format_error_preserved", "forms_format_input_kept",
        "forms_missing_recognition", "forms_cross_field_input_kept", "forms_corrected_preview_receipt", "forms_f15_visible",
    )
    contracts["forms"]["required_original_id_keys"] = (
        "payment_id", "preview_sha256", "invoice_version", "matching_version", "handoff_id", "invoice_line_id", "recognition_id",
    )
    contracts["handoff"]["required_roles"] = {"finance-operator", "finance-checker", "sales", "delivery-operator", "service-supervisor"}
    contracts["handoff"]["required_http"] = [
        _rule("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", (200,), bind_id_key="pending_refund_id", role="finance-operator"),
        _rule("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", (200,), bind_id_key="pending_refund_id", role="finance-checker"),
        _rule("GET", r"^/api/v1/finance/refunds/([^/]+)(?:/impact)?$", (403,), expected=True, bind_id_key="pending_refund_id", role="sales"),
        _rule("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", (200,), if_match_from_id_key="stale_before_version", bind_id_key="stale_recovery_id", role="delivery-operator", body_fields={"action": "query_original"}),
        _rule("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", (412,), expected=True, if_match_from_id_key="stale_before_version", bind_id_key="stale_recovery_id", role="delivery-operator", body_fields={"action": "query_original"}),
        _rule("GET", r"^/api/v1/service-cases/([^/]+)$", (200,), bind_id_key="complaint_id", role="service-supervisor"),
    ]
    contracts["handoff"]["required_dom_checks"] = (
        "maker_cannot_self_approve_refund", "checker_sees_approval_control",
        "handoff_unauthorized_denied", "handoff_stale_version_412_visible",
        "handoff_complaint_section", "handoff_complaint_queue",
    )
    contracts["handoff"]["required_original_id_keys"] = (
        "pending_refund_id", "refund_version", "stale_recovery_id", "stale_before_version",
        "complaint_id", "complaint_version",
    )
    contracts["receipts"]["required_roles"] = {"analyst", "service-agent", "delivery-operator", "internal-auditor"}
    contracts["receipts"]["required_http"] = [
        _rule("GET", r"^/api/v1/report-versions/([^/]+)$", (200,), bind_id_key="report_version_id", role="analyst"),
        _rule("GET", r"^/api/v1/publications/([^/]+)$", (200,), role="service-agent", bind_id_key="publication_id"),
        _rule("GET", r"^/api/v1/deliveries$", (200,), role="delivery-operator"),
        _rule("GET", r"^/api/v1/audit/plans/([^/]+)$", (200,), bind_id_key="audit_plan_id", role="internal-auditor"),
        _rule("GET", r"^/api/v1/audit/events$", (200,), role="internal-auditor"),
    ]
    contracts["receipts"]["required_dom_checks"] = (
        "receipts_model_version", "receipts_bundle_sha", "receipts_publication_visible",
        "receipts_model_delivery", "audit_plans_heading", "receipts_audit_pack_sha",
        "receipts_audit_events_visible", "receipts_outbox",
    )
    contracts["receipts"]["required_original_id_keys"] = (
        "signature_id", "report_version_id", "report_version_number",
        "bundle_manifest_sha256", "publication_id", "delivery_id", "content_sha256",
        "audit_plan_id", "audit_pack_sha256", "recomputed_pack_sha256", "audit_plan_version", "outbox_event_id",
    )

    # Flows (5 items)
    contracts["flow-model"]["required_roles"] = {
        "suitability-reviewer", "member-a", "research-supervisor",
        "analyst", "service-agent", "delivery-operator", "cms-operator",
    }
    contracts["flow-model"]["required_http"] = [
        _rule("GET", r"^/api/v1/suitability-assessments/([^/]+)$", (200,), bind_id_key="assessment_id", role="suitability-reviewer"),
        _rule("GET", r"^/api/v1/subscriptions/applications/([^/]+)$", (200,), bind_id_key="application_id", role="member-a"),
        _rule("GET", r"^/api/v1/decision-cases$", (200,), role="research-supervisor"),
        _rule("GET", r"^/api/v1/decision-cases/([^/]+)$", (200,), bind_id_key="decision_id", role="research-supervisor"),
        _rule("GET", r"^/api/v1/report-versions/([^/]+)$", (200,), bind_id_key="report_version_id", role="analyst"),
        _rule("GET", r"^/api/v1/publications/([^/]+)$", (200,), bind_id_key="publication_id", role="service-agent"),
        _rule("GET", r"^/api/v1/deliveries$", (200,), role="delivery-operator"),
        _rule("GET", r"^/api/v1/customers/([^/]+)/360$", (200,), bind_id_key="customer_id", role="cms-operator"),
    ]
    contracts["flow-model"]["required_dom_checks"] = (
        "f03_suitability_detail", "upgrade_effective", "upgrade_contract_href", "model_preceding_contract", "legendflow_sync",
        "model_decision_inbox_visible", "model_version_visible", "model_bundle_visible",
        "model_publication_visible", "model_pub_single_delivery", "model_delivery_visible",
        "model_delivery_state", "model_delivery_receipt", "customer_360_visible",
    )
    contracts["flow-model"]["required_original_id_keys"] = (
        "customer_id", "customer_version", "assessment_id", "application_id",
        "contract_id", "preceding_contract_id", "decision_id", "decision_event_id", "report_version_id", "report_version_number",
        "bundle_manifest_sha256", "publication_id", "delivery_id", "receipt_id", "receipt_event_id",
        "evaluation_version", "application_version",
    )
    contracts["flow-standard"]["required_roles"] = {"cms-operator", "analyst-signer", "service-supervisor"}
    contracts["flow-standard"]["required_http"] = [
        _rule("GET", r"^/api/v1/customers/([^/]+)/360$", (200,), bind_id_key="customer_id", role="cms-operator"),
        _rule("GET", r"^/api/v1/service-cases/([^/]+)$", (200,), bind_id_key="case_id", role="analyst-signer"),
        _rule("GET", r"^/api/v1/analytics/metrics$", (200,), role="service-supervisor"),
        _rule("GET", r"^/api/v1/analytics/metrics/service_cost_per_customer/records$", (200,), role="service-supervisor"),
    ]
    contracts["flow-standard"]["required_dom_checks"] = (
        "standard_customer", "fulfillment_35_min", "fulfillment_contract_service",
        "cost_unavailable_no_invented_rate", "standard_cost_drill_visible",
    )
    contracts["flow-standard"]["required_original_id_keys"] = (
        "customer_id", "customer_version", "contract_id", "case_id",
        "case_version", "contract_service_id", "metric_version", "source_version",
    )
    contracts["flow-private"]["required_roles"] = {
        "member-portfolio-advisor", "member-portfolio-supervisor",
        "member-b", "member-a", "analyst", "delivery-operator",
    }
    contracts["flow-private"]["required_http"] = [
        _rule("GET", r"^/api/v1/member-portfolio-workspaces/([^/]+)$", (200,), bind_id_key="contract_id", role="member-portfolio-advisor"),
        _rule("GET", r"^/api/v1/member-portfolio-workspaces/([^/]+)$", (200,), bind_id_key="contract_id", role="member-portfolio-supervisor"),
        _rule("GET", r"^/api/v1/member-portfolio-workspaces/([^/]+)$", (200,), bind_id_key="contract_id", role="member-b"),
        _rule("GET", r"^/api/v1/member-portfolio-workspaces$", (200,), role="member-a"),
        _rule("GET", r"^/api/v1/report-versions/([^/]+)$", (200,), bind_id_key="report_version_id", role="analyst"),
        _rule("GET", r"^/api/v1/deliveries$", (200,), role="delivery-operator"),
    ]
    contracts["flow-private"]["required_dom_checks"] = (
        "advisor_sees_portfolio", "supervisor_sees_portfolio",
        "private_auth_history_visible", "private_adoption_not_execution",
        "member_a_isolated", "private_version_visible", "private_bundle_visible",
        "private_delivery_visible",
    )
    contracts["flow-private"]["required_original_id_keys"] = (
        "contract_id", "portfolio_ref", "authorization_id", "authorization_version",
        "workspace_version", "report_version_id", "report_version_number",
        "bundle_manifest_sha256", "publication_id", "delivery_id",
    )
    contracts["flow-sales"]["required_roles"] = {"sales-supervisor", "sales", "contract-operator", "finance-operator"}
    contracts["flow-sales"]["required_http"] = [
        *(
            _rule("GET", rf"^/api/v1/crm/sources/S0{i}$", (200,), role="sales-supervisor")
            for i in range(1, 8)
        ),
        _rule("GET", r"^/api/v1/crm/sources/S01$", (200,), role="sales-supervisor"),
        _rule("GET", r"^/api/v1/crm/opportunities/([^/]+)$", (200,), bind_id_key="opportunity_id", role="sales"),
        _rule("GET", r"^/api/v1/contracts/([^/]+)$", (200,), bind_id_key="contract_id", role="contract-operator"),
        _rule("GET", r"^/api/v1/contracts/([^/]+)$", (200,), bind_id_key="upgrade_contract_id", role="contract-operator"),
        _rule("GET", r"^/api/v1/crm/sources/S01/cohorts$", (200,), role="sales-supervisor"),
        _rule("GET", r"^/api/v1/analytics/metrics$", (200,), role="sales-supervisor"),
        _rule("GET", r"^/api/v1/crm/sources/S02/cohorts$", (200,), role="sales-supervisor"),
        _rule("GET", r"^/api/v1/crm/sources/S01/cohorts$", (200,), role="sales-supervisor"),
        # The page loads once and is read again after 套用.
        *(rule for _ in range(2) for rule in (
            _rule("GET", r"^/api/v1/analytics/metrics$", (200,), role="finance-operator"),
            _rule("GET", r"^/api/v1/analytics/service-economics$", (200,), role="finance-operator"),
        )),
    ]
    contracts["flow-sales"]["required_dom_checks"] = (
        "worklist_s01_visible", "sales_opportunity_visible", "sales_opportunity_converted",
        "sales_standard_contract_visible", "sales_upgrade_contract_visible",
        "funnel_screening_visible", "sales_economics_visible",
        "sales_upgrade_metric_cell", "sales_renewal_metric_cell",
        "sales_recognized_revenue_visible", "sales_total_cost_visible",
        "sales_cohort_version", "sales_mature_cohort_visible", "sales_upgrade_denominator_visible",
        "sales_renewal_denominator_visible", "sales_contribution_visible",
    )
    contracts["flow-sales"]["required_original_id_keys"] = (
        "opportunity_id", "customer_id", "application_id", "contract_id",
        "upgrade_application_id", "upgrade_contract_id", "rule_version", "sales_s01",
        "mature_cohort_denominator", "mature_opportunity_ids", "upgrade_denominator",
        "renewal_denominator", "service_contribution",
    )
    contracts["flow-control"]["required_roles"] = {
        "finance-operator", "finance-checker", "aml-officer",
        "sales", "compliance-reviewer", "internal-auditor", "audit-reviewer", "compliance-supervisor",
    }
    contracts["flow-control"]["required_http"] = [
        _rule("GET", r"^/api/v1/finance/payments/([^/]+)/trace$", (200,), bind_id_key="payment_id", role="finance-operator"),
        _rule("GET", r"^/api/v1/crm/funnel-metrics$", (403,), expected=True, role="finance-operator"),
        _rule("GET", r"^/api/v1/analytics/metrics$", (200,), role="finance-operator"),
        _rule("GET", r"^/api/v1/analytics/service-economics$", (200,), role="finance-operator"),
        _rule("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", (200,), bind_id_key="refund_id", role="finance-operator"),
        _rule("GET", r"^/api/v1/commissions/refunds/([^/]+)/trace$", (200,), bind_id_key="refund_id", role="finance-operator"),
        _rule("GET", r"^/api/v1/aml/cases$", (200,), role="aml-officer"),
        _rule("GET", r"^/api/v1/aml/check-statuses$", (200,), role="sales"),
        _rule("GET", r"^/api/v1/compliance/materials$", (200,), role="compliance-reviewer"),
        _rule("GET", r"^/api/v1/audit/plans/([^/]+)$", (200,), bind_id_key="audit_plan_id", role="internal-auditor"),
        _rule("GET", r"^/api/v1/audit/plans/([^/]+)$", (200,), bind_id_key="audit_plan_id", role="audit-reviewer"),
        _rule("GET", r"^/api/v1/people/staff$", (200,), role="compliance-supervisor"),
        _rule("GET", r"^/api/v1/operations/recovery$", (200,), role="finance-checker"),
    ]
    contracts["flow-control"]["required_dom_checks"] = (
        "flow_control_payment", "flow_control_economics", "flow_control_refund",
        "flow_control_commission_trace", "flow_control_commission_row_count", "flow_control_commission_reversal_visible",
        "flow_control_commission_run_visible", "flow_control_commission_recipient_visible",
        "flow_control_commission_reversal_amount_visible",
        "flow_control_aml_case", "flow_control_sales_neutral_aml",
        "flow_control_material_visible", "flow_control_audit_pack_sha",
        "flow_control_audit_independent_review",
        "flow_control_people_visible", "flow_control_recovery_visible",
    )
    contracts["flow-control"]["required_original_id_keys"] = (
        "payment_id", "refund_id", "refund_version", "journal_id",
        "commission_entry_id", "commission_run_id", "commission_recipient_id",
        "recognition_id", "adjustment_id", "reversal_amount", "reversal_currency", "commission_reversals",
        "referred_payment_id", "aml_case_id", "material_id",
        "audit_plan_id", "audit_plan_version", "evidence_pack_sha256",
    )

    # Screens (21 items)
    screen_http: dict[str, list[dict[str, object]]] = {
        "F01": [
            _rule("GET", r"^/api/v1/work-items$", (200,), role="service-agent"),
            _rule("GET", r"^/api/v1/service-cases/([^/]+)$", (200,), role="service-agent", bind_id_key="case_id"),
            _rule("GET", r"^/api/v1/work-items$", (200,), role="service-agent"),
            _rule("GET", r"^/api/v1/service-cases/([^/]+)$", (200,), role="service-agent", bind_id_key="case_id"),
            _rule("GET", r"^/api/v1/work-items$", (200,), role="service-agent"),
            _rule("GET", r"^/api/v1/service-cases/([^/]+)/responses$", (200,), role="service-agent-2", bind_id_key="support_case_id"),
            _rule("POST", r"^/api/v1/service-response-drafts/([^/]+)/approval$", (201,), role="service-agent-2",
                  bind_id_key="draft_id", if_match_from_id_key="draft_version",
                  body_fields={"decision": "reject", "approval_mode": "human_reviewed", "reason_code": "needs_revision",
                               "template_version": "manual", "policy_version": "synthetic-m13-service-v1"},
                  body_id_keys={"draft_content_sha256": "draft_sha256"}),
            _rule("GET", r"^/api/v1/service-cases/([^/]+)/responses$", (200,), role="service-agent-2", bind_id_key="support_case_id"),
            _rule("GET", r"^/api/v1/service-cases/([^/]+)$", (200,), role="service-supervisor", bind_id_key="complaint_id"),
            _rule("POST", r"^/api/v1/service-cases/([^/]+)/assignment$", (200,), role="service-supervisor",
                  bind_id_key="complaint_id", if_match_from_id_key="before_version",
                  body_fields={"reason_code": "independent_handler"}, body_id_keys={"assignee_id": "assignee_id"}),
            _rule("GET", r"^/api/v1/service-cases/([^/]+)$", (200,), role="service-supervisor", bind_id_key="complaint_id"),
        ],
        "F02": [
            _rule("GET", r"^/api/v1/catalog/portfolios$", (200,), role="research-supervisor"),
            *(rule for action, role in CATALOG_REVIEWS for rule in (
                _rule("GET", r"^/api/v1/catalog/portfolios$", (200,), role=role),
                _rule("POST", r"^/api/v1/catalog/portfolios/([^/]+)/reviews$", (200,), role=role,
                      bind_id_key="catalog_id", if_match_from_id_key=action + "_version",
                      body_fields={"action": action, "reason_code": "f02_" + action},
                      body_id_keys={"evidence_ref": action + "_evidence_id"}),
                _rule("GET", r"^/api/v1/catalog/portfolios$", (200,), role=role),
            )),
        ],
        "F03": [
            _rule("GET", r"^/api/v1/suitability-assessments/([^/]+)$", (200,), bind_id_key="assessment_id", role=str(manual_matrix["F03"]["role"])),
            _rule("GET", r"^/api/v1/customers/([^/]+)/portfolio-matching$", (200,), bind_id_key="customer_id", role=str(manual_matrix["F03"]["role"])),
        ],
        "F04": [
            _rule("GET", r"^/api/v1/decision-cases$", (200,), role="research-supervisor"),
            _rule("GET", r"^/api/v1/decision-cases/([^/]+)$", (200,), role="research-supervisor", bind_id_key="conflict_decision"),
            _rule("GET", r"^/api/v1/decision-cases/([^/]+)$", (200,), role="research-supervisor", bind_id_key="return_decision"),
            *(rule for action in ("reopen", "supplement", "assign_research") for rule in (
                _rule("POST", r"^/api/v1/decision-cases/([^/]+)/actions$", (200,), role="research-supervisor",
                      bind_id_key="return_decision", if_match_from_id_key=action + "_version",
                      body_fields={"action": action, "reason": "f04_" + action},
                      body_id_keys={"analyst_id": "analyst_id"} if action == "assign_research" else None),
                _rule("GET", r"^/api/v1/decision-cases/([^/]+)$", (200,), role="research-supervisor", bind_id_key="return_decision"),
            )),
        ],
        "F05": [
            _rule("GET", r"^/api/v1/review-cases/([^/]+)$", (200,), bind_id_key="review_case_id", role="analyst"),
            _rule("GET", r"^/api/v1/review-cases/([^/]+)/research-workbench$", (200,), bind_id_key="review_case_id", role="analyst"),
            _rule("GET", r"^/api/v1/review-cases/([^/]+)/research-artifacts/[^/]+$", (200,), bind_id_key="review_case_id", role="analyst"),
            _rule("POST", r"^/api/v1/review-cases/([^/]+)/research-versions$", (201,), if_match_from_id_key="upload_version", bind_id_key="review_case_id", role="analyst", body_fields={
                "filename": "f05-revision.md", "change_summary": "F05 修訂與版本比較", "signal_text": "合成對客訊號修訂文案"}),
            _rule("POST", r"^/api/v1/review-cases/([^/]+)/research-versions/([^/]+)/review$", (201,), if_match_from_id_key="review_version", bind_id_keys=("review_case_id", "uploaded_version_id"), role="analyst-reviewer", body_fields={
                "review_type": "professional", "disposition": "approve", "note": "F05 獨立專業覆核通過",
                "checklist": {"source_confirmed": True, "figures_confirmed": True, "risks_confirmed": True}}),
            _rule("POST", r"^/api/v1/review-cases/([^/]+)/research-versions/([^/]+)/review$", (201,), if_match_from_id_key="professional_version", bind_id_keys=("review_case_id", "uploaded_version_id"), role="compliance-reviewer", body_fields={
                "review_type": "compliance", "disposition": "approve", "note": "F05 獨立法遵覆核通過",
                "checklist": {"source_confirmed": True, "figures_confirmed": True, "risks_confirmed": True}}),
            _rule("GET", r"^/api/v1/report-versions/([^/]+)$", (200,), role="analyst-signer", bind_id_key="uploaded_version_id"),
            _rule("GET", r"^/api/v1/report-versions/([^/]+)$", (200,), role="analyst", bind_id_key="report_version_id"),
        ],
        "F06": [
            _rule("GET", r"^/api/v1/crm/worklists$", (200,), role="sales"),
            _rule("GET", r"^/api/v1/crm/opportunities/([^/]+)$", (200,), bind_id_key="opportunity_id", role="sales"),
            _rule("POST", r"^/api/v1/crm/opportunities/([^/]+)/next-actions$", (201,), bind_id_key="opportunity_id",
                  role="sales", if_match_from_id_key="before_version", body_fields={"reason_code": "claimed_from_workbench"},
                  body_id_keys={"owner_id": "owner_id"}),
            _rule("GET", r"^/api/v1/crm/worklists$", (200,), role="sales"),
        ],
        "F07": [
            _rule("GET", rf"^/api/v1/crm/sources/{source}/cohorts$", (200,), role="sales-supervisor")
            for source in ("S01", "S02", "S01")
        ],
        "F08": [
            _rule("GET", r"^/api/v1/finance/payments/([^/]+)/trace$", (200,), bind_id_key="payment_id", role="finance-operator"),
            _rule("GET", r"^/api/v1/finance/reconciliation-items$", (200,), role="finance-checker"),
            _rule("GET", r"^/api/v1/finance/reconciliation-items/([^/]+)/source$", (200,), bind_id_key="reconciliation_id", role="finance-checker"),
            _rule("POST", r"^/api/v1/finance/reconciliation-items/([^/]+)/resolution$", (200,), if_match_from_id_key="before_version", bind_id_key="reconciliation_id", role="finance-checker", body_fields={"decision": "accept_timing", "reason_code": "f08_timing", "payment_id": None}, body_id_keys={"evidence_asset_id": "review_evidence_id"}),
            _rule("GET", r"^/api/v1/finance/reconciliation-items/([^/]+)/source$", (200,), bind_id_key="reconciliation_id", role="finance-checker"),
            _rule("GET", r"^/api/v1/finance/revenue-runs$", (200,), role="finance-operator"),
            _rule("GET", r"^/api/v1/finance/revenue-runs/([^/]+)$", (200,), role="finance-operator", bind_id_key="revenue_run_id"),
        ],
        "F09": [
            _rule("GET", r"^/api/v1/applications$", (403,), expected=True, role="sales"),
            _rule("GET", r"^/api/v1/subscriptions/plans$", (200,), role="sales"),
            _rule("GET", r"^/api/v1/subscriptions/plans$", (200,), role="member-a"),
            _rule("GET", r"^/api/v1/member/portfolio-matching$", (200,), role="member-a"),
        ],
        "F10": [
            _rule("POST", r"^/api/v1/member/portfolio-matching/selection$", (200,), role="member-a", if_match_from_id_key="matching_version", body_fields={"action": "select", "portfolio_refs": ["MODEL-SYN-01", "model-b"]}),
            _rule("POST", r"^/api/v1/subscriptions/applications$", (422,), expected=True, role="member-a", body_fields={"preceding_contract_id": "bad-contract", "plan_id": "model_signal"}, body_id_keys={"handoff_id": "handoff_id"}),
            _rule("POST", r"^/api/v1/subscriptions/applications$", (201,), role="member-a", body_fields={"preceding_contract_id": None, "plan_id": "model_signal"}, body_id_keys={"handoff_id": "handoff_id"}),
            _rule("POST", r"^/api/v1/applications/([^/]+)/withdrawal$", (200,), if_match_from_id_key="before_version", bind_id_key="withdrawn_application_id", role="member-a", body_fields={"reason_code": "member_declined_subscription"}),
            _rule("GET", r"^/api/v1/subscriptions/applications/([^/]+)$", (200,), bind_id_key="application_id", role="member-a"),
            _rule("GET", r"^/api/v1/subscriptions/applications/([^/]+)$", (200,), bind_id_key="rejected_application_id", role="member-a"),
            _rule("GET", r"^/api/v1/contracts/([^/]+)$", (200,), bind_id_key="contract_id", role="contract-operator"),
        ],
        "F11": [
            _rule("GET", r"^/api/v1/deliveries$", (200,), role="delivery-operator"),
            _rule("GET", r"^/api/v1/publications/([^/]+)$", (200,), role="service-agent", bind_id_key="withdrawn_publication_id"),
            _rule("GET", r"^/api/v1/publications/([^/]+)$", (200,), role="service-agent", bind_id_key="publication_id"),
        ],
        "F12": [
            _rule("GET", r"^/api/v1/member-portfolio-workspaces/([^/]+)$", (200,), bind_id_key="contract_id", role="member-portfolio-advisor"),
            _rule("GET", r"^/api/v1/member-portfolio-workspaces/([^/]+)$", (200,), bind_id_key="contract_id", role="member-b"),
            _rule("GET", r"^/api/v1/member-portfolio-workspaces$", (200,), role="member-a"),
        ],
        "F13": [
            _rule("GET", r"^/api/v1/customers$", (200,), role="cms-operator"),
            _rule("GET", r"^/api/v1/customers/([^/]+)/360$", (200,), bind_id_key="customer_id", role="cms-operator"),
            _rule("GET", r"^/api/v1/customers/([^/]+)/360$", (403, 404), expected=True, bind_id_key="customer_id", role="member-b"),
        ],
        "F14": [
            _rule("GET", r"^/api/v1/service-cases$", (200,), role="service-agent"),
            _rule("GET", r"^/api/v1/service-cases/([^/]+)$", (200,), bind_id_key="support_case_id", role="service-agent"),
            _rule("POST", r"^/api/v1/service-cases/([^/]+)/interactions$", (201,), if_match_from_id_key="before_version", bind_id_key="support_case_id", role="service-agent", body_fields={"channel": "web", "direction": "internal", "summary": "F14 內部處理筆記（不對客顯示）"}, body_id_keys={"content_asset_id": "evidence_id"}),
            _rule("GET", r"^/api/v1/service-cases/([^/]+)$", (200,), bind_id_key="support_case_id", role="service-agent"),
            _rule("POST", r"^/api/v1/service-cases/([^/]+)/interactions$", (201,), if_match_from_id_key="after_note_version", bind_id_key="support_case_id", role="service-agent", body_fields={"channel": "web", "direction": "inbound", "summary": "F14 合成來訊摘要"}, body_id_keys={"content_asset_id": "evidence_id"}),
            _rule("GET", r"^/api/v1/service-cases/([^/]+)$", (200,), bind_id_key="support_case_id", role="service-agent"),
            _rule("POST", r"^/api/v1/service-cases/([^/]+)/response-drafts$", (202,), if_match_from_id_key="case_version", bind_id_key="support_case_id", role="service-agent", body_fields={"intent": "billing_explanation", "knowledge_version": "service-kb-2026.11", "requested_tone": "professional", "model_policy_version": "local-drafting-v1"}),
            _rule("GET", r"^/api/v1/service-cases/([^/]+)/responses$", (200,), bind_id_key="support_case_id", role="service-agent"),
            _rule("GET", r"^/api/v1/service-cases/([^/]+)$", (200,), role="service-supervisor", bind_id_key="complaint_id"),
        ],
        "F15": [
            _rule("GET", r"^/api/v1/finance/payments/([^/]+)/trace$", (200,), bind_id_key="payment_id", role="finance-operator"),
            _rule("POST", r"^/api/v1/finance/refunds/preview$", (200,), role="finance-operator",
                  body_fields={"requested_amount": {"amount": "100", "currency": "TWD"}},
                  body_id_keys={"original_payment_id": "payment_id"}),
            _rule("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", (200,), bind_id_key="refund_id", role="finance-operator"),
            _rule("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", (200,), bind_id_key="pending_id", role="finance-operator"),
        ],
        "F16": [
            _rule("GET", r"^/api/v1/aml/cases$", (200,), role="aml-officer"),
            _rule("GET", r"^/api/v1/aml/cases/([^/]+)$", (200,), role="aml-officer", bind_id_key="aml_case_id"),
            _rule("GET", r"^/api/v1/aml/cases/([^/]+)$", (200,), role="aml-supervisor", bind_id_key="aml_case_id"),
            _rule("GET", r"^/api/v1/aml/check-statuses$", (200,), role="sales"),
        ],
        "F17": [
            _rule("GET", r"^/api/v1/compliance/materials$", (200,), role=str(manual_matrix["F17"]["role"])),
            _rule("GET", r"^/api/v1/compliance/policies$", (200,), role=str(manual_matrix["F17"]["role"])),
        ],
        "F18": [
            _rule("GET", r"^/api/v1/audit/plans/([^/]+)$", (200,), bind_id_key="audit_plan_id", role="internal-auditor"),
            _rule("GET", r"^/api/v1/audit/plans/([^/]+)/samples/([^/]+)/evidence$", (200,),
                  bind_id_keys=("audit_plan_id", "sample_id"), role="internal-auditor"),
            _rule("GET", r"^/api/v1/audit/plans/([^/]+)$", (200,), bind_id_key="audit_plan_id", role="audit-reviewer"),
            _rule("GET", r"^/api/v1/audit/workspace$", (200,), role="audit-finance-owner"),
        ],
        "F19": [
            _rule("GET", r"^/api/v1/people/staff/([^/]+)$", (200,), bind_id_key="staff_id", role=str(manual_matrix["F19"]["role"])),
            _rule("GET", r"^/api/v1/people/work-items$", (200,), role="research-supervisor"),
        ],
        "F20": [
            _rule("GET", r"^/api/v1/operations/recovery$", (200,), role="delivery-operator"),
            _rule("GET", r"^/api/v1/operations/recovery/([^/]+)$", (200,), role="delivery-operator", bind_id_key="unknown_delivery"),
            _rule("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", (200,), if_match_from_id_key="before_version", bind_id_key="unknown_delivery", role="delivery-operator", body_fields={"action": "query_original"}),
            _rule("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", (200,), if_match_from_id_key="after_query_version", bind_id_key="unknown_delivery", role="delivery-operator", body_fields={"action": "handoff", "reason": "callback_evidence_required"}),
            _rule("GET", r"^/api/v1/operations/recovery$", (403,), expected=True, role="member-a"),
        ],
        "F21": [
            _rule("GET", r"^/api/v1/analytics/metrics$", (200,), role="finance-operator"),
            _rule("GET", r"^/api/v1/analytics/metrics/automatic_reconciliation_rate/records$", (200,), role="finance-operator"),
            _rule("GET", r"^/api/v1/finance/reconciliation-items$", (200,), role="finance-operator"),
            _rule("GET", r"^/api/v1/analytics/metrics$", (200,), role="finance-operator"),
            _rule("GET", r"^/api/v1/analytics/metrics$", (200,), role="finance-operator"),
            _rule("GET", r"^/api/v1/analytics/service-economics$", (200,), role="finance-operator"),
            _rule("GET", r"^/api/v1/analytics/metrics$", (200,), role="finance-operator"),
            _rule("GET", r"^/api/v1/analytics/service-economics$", (200,), role="finance-operator"),
            _rule("GET", r"^/api/v1/analytics/metrics$", (403,), expected=True, role="compliance-reviewer"),
        ],
    }
    screen_roles: dict[str, set[str]] = {
        "F01": {"service-agent", "service-agent-2", "service-supervisor"},
        "F02": {role for _, role in CATALOG_REVIEWS},
        "F11": {"delivery-operator", "service-agent"},
        "F05": {"analyst", "analyst-reviewer", "compliance-reviewer", "analyst-signer"},
        "F08": {"finance-operator", "finance-checker"},
        "F09": {"sales", "member-a"},
        "F10": {"member-a", "contract-operator"},
        "F12": {"member-portfolio-advisor", "member-b", "member-a"},
        "F13": {"cms-operator", "member-b"},
        "F14": {"service-agent", "service-supervisor"},
        "F16": {"aml-officer", "aml-supervisor", "sales"},
        "F18": {"internal-auditor", "audit-reviewer", "audit-finance-owner"},
        "F20": {"delivery-operator", "member-a"},
        "F21": {"finance-operator", "compliance-reviewer"},
    }
    screen_dom_checks: dict[str, tuple[str, ...]] = {
        "F01": ("F01_visible", "F01_filter_preserved", "F01_return_focus_scroll", "F01_focus_during_loading", "F01_user_focus",
                "F01_draft", "F01_returned", "F01_assigned"),
        "F02": ("F02_visible", "F02_quarantined", "F02_quarantined_state", "F02_pending_product", "F02_listing_pending_product",
                "F02_v1_digest", "F02_v2_digest",
                "F02_v1_risk", "F02_v2_risk", "F02_v1_disclosure", "F02_v2_disclosure",
                "F02_pending_research", "F02_pending_compliance", "F02_approved", "F02_paused",
                "F02_listing_pending_research", "F02_listing_pending_compliance", "F02_listing_approved", "F02_listing_paused"),
        "F03": ("F03_visible", "F03_eligible_visible", "F03_exclusion_visible", "F03_needs_review_visible"),
        "F04": ("F04_visible", "F04_source", "F04_cannot_take", "F04_before", "F04_after", "F04_received_once",
                "F04_event_visible", "F04_assigned", "F04_review", "F04_review_href", "F04_history"),
        "F05": ("F05_visible", "f05_source_download_sha256", "f05_diff_visible", "f05_signer_preview_visible",
                "f05_signed_version", "f05_signed_bundle", "f05_signed_report"),
        "F06": ("F06_visible", "F06_consent", "F06_candidate_row", "F06_before", "F06_row_before", "F06_claimed", "F06_row_after"),
        "F07": ("F07_visible", "F07_cohort", "F07_sample"),
        "F08": ("F08_visible", "F08_trace_recognition_run", "F08_trace_amounts", "uc15_original_source", "uc15_returned_recorded", "uc15_returned_evidence", "F08_revenue_visible"),
        "F09": ("F09_sales_plan_visible", "F09_sales_queue_denied", "F09_capacity", "F09_sales_cannot_order", "F09_no_disabled_purchase", "F09_no_price_edit_input"),
        "F10": ("F10_error_preserved", "F10_input_kept", "F10_new_app_progress_visible", "F10_withdrawn_visible", "F10_visible",
                "F10_total_amount", "F10_models_count", "F10_models_visible", "F10_contract_effective", "F10_contract_href",
                "F10_legendflow_sync", "F10_preceding_contract",
                "F10_rejected_status", "F10_rejected_preceding_contract", "F10_original_contract_effective", "F10_original_not_terminated"),
        "F11": ("F11_visible", "F11_unknown_notice", "F11_delivered_id", "F11_delivered",
                "F11_accepted_id", "F11_accepted", "F11_unknown_id", "F11_unknown", "F11_receipt", "F11_entitlement",
                "F11_publication", "F11_publication_state", "F11_replacement_id", "F11_correction",
                "F11_withdrawn_publication", "F11_withdrawn_state"),
        "F12": ("F12_contract_visible", "F12_portfolio_visible", "F12_member_report_visible", "F12_history", "F12_withdraw",
                "F12_member_a_isolated", "F12_member_a_no_b_contract"),
        "F13": ("F13_visible", "F13_contract", "F13_sources", "F13_cross_customer_denied", "F13_no_residual",
                *(prefix + key for key in CUSTOMER_TABS for prefix in ("F13_", "F13_status_", "F13_summary_", "F13_restricted_", "F13_rows_"))),
        "F14": ("F14_visible", "F14_internal_note_separated", "F14_timeline_internal_separated", "F14_inbound_visible", "F14_response_draft", "F14_handoff_visible"),
        "F15": ("F15_visible", "F15_confirmed_state", "F15_journal_visible", "forms_corrected_preview_receipt",
                "F15_pending_actors", "F15_pending_maker_cannot_approve"),
        "F16": ("aml_restricted_heading", "F16_payment", "F16_supervisor_case", "sales_neutral_panel", "F16_no_attachments"),
        "F17": ("F17_policy_heading", "F17_policy_tbd", "F17_dedicated_member_portfolio",
                "F17_reviewed_policy", "F17_maker", "F17_checker"),
        "F18": ("audit_plans_heading", "F18_event", "F18_evidence_pack", "F18_paper", "F18_report", "F18_reviewed_report",
                "F18_remediation_actor", "F18_close_review_actor", "F18_owner_cannot_close", "F18_owner_sees_closed_finding"),
        "F19": ("F19_visible", "F19_person", "F19_review_due_visible", "F19_qual_effective_visible", "F19_qual_valid_until_visible", "F19_approved", "F19_change", "F19_reassignment_effect_visible"),
        "F20": ("F20_original", "F20_query_receipt", "F20_handoff_receipt", "F20_same_focus", "F20_dual_scroll_restored", "no_residual_recovery_rows_after_switch"),
        "F21": ("snapshot", "metric", "source version", "denominator", "drill heading", "kpi_bound_source_visible",
                "destination heading", "source route", "return to F21",
                "F21_unavailable_metric", "F21_unavailable_completeness",
                "F21_midnight_before_snapshot", "F21_midnight_before_total",
                "F21_midnight_after_snapshot", "F21_midnight_after_total",
                "f21_denied_visible", "no metrics or records after denial"),
    }
    screen_id_keys: dict[str, tuple[str, ...]] = {
        "F01": ("case_id", "case_version", "support_case_id", "draft_id", "draft_version", "returned_version",
                "draft_sha256", "approval_id", "complaint_id", "assignee_id", "before_version", "complaint_version"),
        "F02": ("catalog_id", "isolated_id", "version", "F02_v1_sha256", "F02_v2_sha256", "F02_v1_disclosure",
                "F02_v2_disclosure", *(action + suffix for action, _ in CATALOG_REVIEWS for suffix in ("_version", "_evidence_id"))),
        "F03": ("assessment_id", "customer_id", "evaluation_version", "eligible_model", "excluded_model", "needs_review_model"),
        "F04": ("conflict_decision", "return_decision", "version", "conflict_sha256", "event_id", "before_pct",
                "after_pct", "analyst_id", "review_case_id", "reopen_version", "supplement_version", "assign_research_version"),
        "F05": ("review_case_id", "uploaded_version_id", "report_version_number", "source_download_sha256", "review_version", "upload_version", "professional_version",
                "report_version_id", "signature_id", "signed_file_sha256", "bundle_manifest_sha256", "report_sha256", "draft_state"),
        "F06": ("work_item_id", "customer_id", "opportunity_id", "rule_version", "consent_evidence_id", "owner_id", "before_version", "opportunity_version"),
        "F07": ("sales_s01", "mature_opportunity_ids", "rule_version", "offer", "month", "sample", "denominator"),
        "F08": ("reconciliation_id", "review_evidence_id", "checker_id", "before_version", "reconciliation_version", "payment_id", "recognition_id", "invoice_version", "revenue_run_id", "revenue_run_version"),
        "F09": ("models", "matching_version"),
        "F10": ("application_id", "withdrawn_application_id", "rejected_application_id", "contract_id", "upgrade_contract_id",
                "models", "before_version", "application_version", "rejected_application_version", "original_contract_version",
                "matching_version", "handoff_id"),
        "F11": ("model_delivery", "private_delivery", "unknown_delivery", "delivery_version", "publication_id",
                "receipt_id", "event_id", "entitlement_id", "entitlement_version", "correction_id",
                "publication_state", "correction_publication_id", "withdrawn_publication_id", "withdrawn_state"),
        "F12": ("contract_id", "portfolio_ref", "workspace_version", "authorization_version"),
        "F13": ("customer_id", "contract_id", "customer_version"),
        "F14": ("evidence_id", "source_id", "response_draft_id", "draft_version", "after_note_version", "support_case_id", "complaint_id", "before_version", "case_version"),
        "F15": ("payment_id", "refund_id", "journal_id", "pending_id", "pending_prepared_by", "pending_approved_by",
                "pending_version", "invoice_version", "refund_version", "preview_sha256", "invoice_line_id", "recognition_id"),
        "F16": ("referred_payment_id", "aml_case_id", "aml_version"),
        "F17": ("material_id", "policy_version", "policy_revision_sha256", "material_version", "use_id",
                "policy_revision", "policy_maker", "policy_checker", "policy_returned_at"),
        "F18": ("audit_plan_id", "finding_id", "version", "sample_id", "event_id", "report_sha256", "evidence_pack_sha256",
                "remediation_actor_id", "close_reviewer_actor_id"),
        "F19": ("staff_id", "people_version", "change_id", "change_version", "report_version_id", "reassigned_staff_id", "work_version", "review_due_at", "qualification_change_id", "qualification_effective_at", "qualification_valid_until"),
        "F20": ("before_version", "after_query_version", "unknown_delivery", "recovery_version"),
        "F21": ("metric", "metric_version", "source_version", "period", "settlement_import_id", "unavailable_metric", "midnight_dates"),
    }
    for sid, rules in screen_http.items():
        contracts[sid]["required_http"] = rules
        contracts[sid]["required_dom_checks"] = screen_dom_checks[sid]
        contracts[sid]["required_original_id_keys"] = screen_id_keys[sid]
        if sid in screen_roles:
            contracts[sid]["required_roles"] = screen_roles[sid]

    # Cross (10 items)
    contracts["X1"]["required_roles"] = {"service-agent", "delivery-operator"}
    contracts["X1"]["required_http"] = [
        _rule("GET", r"^/api/v1/publications/([^/]+)$", (200,), bind_id_key="publication_id", role="service-agent"),
        _rule("GET", r"^/api/v1/deliveries$", (200,), role="delivery-operator"),
    ]
    contracts["X1"]["required_dom_checks"] = (
        "x1_model_delivery_visible", "x1_publication_row_count",
        *(f"x1_recipient_{n}_{part}" for n in (1, 2) for part in ("delivery", "state", "receipt")),
    )
    contracts["X1"]["required_original_id_keys"] = ("decision_id", "publication_id", "delivery_id", "content_sha256", "recipient_count", "recipients", "version")
    contracts["X2"]["required_roles"] = {"member-a", "member-b", "member-portfolio-advisor", "member-portfolio-supervisor"}
    contracts["X2"]["required_http"] = [
        _rule("GET", r"^/api/v1/member-portfolio-workspaces$", (200,), role="member-a"),
        _rule("POST", r"^/api/v1/member-portfolio-workspaces/([^/]+)/authorization$", (200,), if_match_from_id_key="before_version", bind_id_key="contract_id", role="member-b", body_fields={"scopes": [], "policy_version": "synthetic-member-portfolio-v1"}, body_id_keys={"policy_sha256": "policy_sha256"}),
        _rule("GET", r"^/api/v1/member-portfolio-workspaces$", (200,), role="member-portfolio-advisor"),
        _rule("GET", r"^/api/v1/member-portfolio-workspaces$", (200,), role="member-portfolio-supervisor"),
    ]
    contracts["X2"]["required_dom_checks"] = (
        "x2_member_a_empty", "x2_member_b_has_contract",
        "x2_withdrawal_confirmed", "x2_advisor_revoked", "x2_supervisor_revoked",
    )
    contracts["X2"]["required_original_id_keys"] = ("contract_id", "authorization_id", "before_version", "workspace_version", "policy_sha256")
    contracts["X3"]["required_http"] = [
        _rule("GET", r"^/api/v1/suitability-assessments/([^/]+)$", (200,), bind_id_key="assessment_id", role="suitability-reviewer"),
        _rule("GET", r"^/api/v1/customers/([^/]+)/portfolio-matching$", (200,), bind_id_key="customer_id", role="suitability-reviewer"),
    ]
    contracts["X3"]["required_dom_checks"] = (
        "x3_assessment_visible", "x3_assessment_conclusion", "x3_no_match_empty_candidates",
        "x3_no_match_reason_visible", "x3_matching_assessment_visible",
        "x3_no_choices", "x3_empty_table",
    )
    contracts["X3"]["required_original_id_keys"] = (
        "assessment_id", "customer_id", "assessment_state", "matching_state", "matching_reason", "version",
    )
    contracts["X4"]["required_roles"] = {"member-a", "contract-operator"}
    contracts["X4"]["required_http"] = [
        _rule("GET", r"^/api/v1/subscriptions/applications/([^/]+)$", (200,), bind_id_key="rejected_application_id", role="member-a"),
        _rule("GET", r"^/api/v1/contracts/([^/]+)$", (200,), bind_id_key="original_contract_id", role="contract-operator"),
        _rule("GET", r"^/api/v1/customers/([^/]+)/entitlements$", (200,), bind_id_key="customer_id", role="contract-operator"),
    ]
    contracts["X4"]["required_dom_checks"] = ("x4_rejected_status", "x4_original_effective", "x4_service", "x4_right", "x4_decision", "x4_not_terminated")
    contracts["X4"]["required_original_id_keys"] = ("rejected_application_id", "original_contract_id", "application_version", "contract_version", "customer_id", "entitlement_version", "decision_id")
    contracts["X5"]["required_roles"] = {"analyst", "analyst-reviewer", "service-agent", "delivery-operator"}
    contracts["X5"]["required_http"] = [
        _rule("GET", r"^/api/v1/review-cases/([^/]+)$", (200,), bind_id_key="review_case_id", role="analyst"),
        _rule("POST", r"^/api/v1/review-cases/([^/]+)/research-versions$", (201,), if_match_from_id_key="upload_version", bind_id_key="review_case_id", role="analyst", body_fields={"filename": "x5-v1.md"}),
        _rule("POST", r"^/api/v1/review-cases/([^/]+)/research-versions/([^/]+)/review$", (201,), if_match_from_id_key="v1_revision", bind_id_keys=("review_case_id", "v1_version_id"), role="analyst-reviewer", body_fields={"review_type": "professional", "disposition": "return"}),
        _rule("POST", r"^/api/v1/review-cases/([^/]+)/research-versions$", (201,), if_match_from_id_key="reupload_version", bind_id_key="review_case_id", role="analyst", body_fields={"filename": "x5-v2.md"}, body_id_keys={"base_version_id": "v1_version_id"}),
        _rule("POST", r"^/api/v1/review-cases/([^/]+)/research-versions/([^/]+)/review$", (412,), expected=True, if_match_from_id_key="returned_revision", bind_id_keys=("review_case_id", "v1_version_id"), role="analyst-reviewer", body_fields={"review_type": "professional", "disposition": "approve"}),
        _rule("GET", r"^/api/v1/report-versions/([^/]+)$", (200,), bind_id_key="v2_version_id", role="analyst"),
        _rule("GET", r"^/api/v1/reports/([^/]+)/versions$", (200,), bind_id_key="report_id", role="analyst"),
        _rule("GET", r"^/api/v1/publications$", (200,), role="service-agent"),
        _rule("GET", r"^/api/v1/deliveries$", (200,), role="delivery-operator"),
    ]
    contracts["X5"]["required_dom_checks"] = (
        "x5_draft_visible", "x5_v1_returned_visible", "x5_stale_review_412_visible",
        "x5_current_version", "x5_freeze_label",
        "x5_scope_pending_visible", "x5_control_publication", "x5_control_delivery", "x5_draft_cannot_freeze", "x5_zero_publication_for_draft", "x5_zero_delivery_for_draft",
    )
    contracts["X5"]["required_original_id_keys"] = (
        "review_case_id", "report_id", "v1_version_id", "v2_version_id", "publication_id", "delivery_id",
        "v1_version_number", "v2_version_number", "review_version", "upload_version", "v1_revision", "returned_revision", "reupload_version",
    )
    contracts["X6"]["required_roles"] = {"compliance-reviewer", "analyst-reviewer"}
    contracts["X6"]["required_http"] = [
        _rule("GET", r"^/api/v1/operations/recovery/([^/]+)$", (200,), bind_id_key="signature_id", role="compliance-reviewer"),
        _rule("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", (404,), expected=True, bind_id_key="signature_id", role="compliance-reviewer", if_match_from_id_key="before_version", body_fields={"action": "query_original"}),
        _rule("GET", r"^/api/v1/report-versions/([^/]+)$", (404,), expected=True, bind_id_key="report_version_id", role="compliance-reviewer"),
        _rule("GET", r"^/api/v1/analytics/metrics$", (403,), expected=True, role="compliance-reviewer"),
        _rule("GET", r"^/api/v1/analytics/metrics/unknown_resolution_time/records$", (200,), role="analyst-reviewer"),
    ]
    contracts["X6"]["required_dom_checks"] = (
        "x6_sign_disabled", "x6_return_same_row", "x6_revoked_alert", "x6_original_id", "x6_return_focus_visible",
        "x6_return_collapsed", "x6_single_lookup_post", "x6_no_residual_actions", "x6_no_m07_panels", "x6_kpi_no_drill",
        "x6_no_residual_rows", "x6_no_residual_facts", "x6_version_denied",
        "x6_kpi_denied", "x6_reviewer_sees_pending", "x6_reviewer_original_id",
    )
    contracts["X6"]["required_original_id_keys"] = ("before_version", "signature_id", "report_version_id", "report_version_number")
    contracts["X7"]["required_roles"] = {"delivery-operator"}
    contracts["X7"]["required_http"] = [_rule("GET", r"^/api/v1/deliveries$", (200,), role="delivery-operator")]
    contracts["X7"]["required_dom_checks"] = ("x7_delivery_visible", "x7_no_revoke_control")
    contracts["X7"]["required_original_id_keys"] = (
        "model_delivery", "model_publication", "report_version_id", "recipient_count", "version",
    )
    contracts["X8"]["required_roles"] = {"finance-operator"}
    contracts["X8"]["required_http"] = [
        _rule("GET", r"^/api/v1/operations/recovery/([^/]+)$", (200,), bind_id_key="pending_refund_id", role="finance-operator"),
        _rule("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", (200,), bind_id_key="pending_refund_id", role="finance-operator", if_match_from_id_key="before_version", body_fields={"action": "query_original"}),
        _rule("GET", r"^/api/v1/operations/recovery/([^/]+)$", (200,), bind_id_key="pending_refund_id", role="finance-operator"),
        _rule("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", (200,), bind_id_key="pending_refund_id", role="finance-operator"),
        _rule("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", (200,), bind_id_key="confirmed_refund_id", role="finance-operator"),
        _rule("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", (200,), bind_id_key="confirmed_refund_id", role="finance-operator"),
    ]
    contracts["X8"]["required_dom_checks"] = (
        "x8_same_lookup_key", "x8_pending_unknown", "x8_no_resubmit_button", "x8_confirmed_single_journal", "x8_no_replay_control",
    )
    contracts["X8"]["required_original_id_keys"] = (
        "before_version", "pending_refund_id", "confirmed_refund_id", "journal_id", "receipt_id", "lookup_key_sha256",
        "refund_version", "synthetic_webhook_replay",
    )
    contracts["X9"]["required_roles"] = {"aml-officer", "aml-supervisor", "sales"}
    contracts["X9"]["required_http"] = [
        _rule("GET", r"^/api/v1/aml/cases$", (200,), role="aml-officer"),
        _rule("GET", r"^/api/v1/aml/cases/([^/]+)$", (200,), bind_id_key="aml_case_id", role="aml-officer"),
        _rule("GET", r"^/api/v1/aml/cases/([^/]+)$", (200,), bind_id_key="aml_case_id", role="aml-supervisor"),
        _rule("GET", r"^/api/v1/aml/cases/([^/]+)$", (403, 404), expected=True, bind_id_key="aml_case_id", role="sales"),
        _rule("GET", r"^/api/v1/aml/check-statuses$", (200,), role="sales"),
        _rule("GET", r"^/api/v1/aml/cases/([^/]+)$", (404,), expected=True, bind_id_key="aml_case_id", role_from_id_key="cross_tenant_identity"),
    ]
    contracts["X9"]["required_dom_checks"] = (
        "x9_officer_sees_case", "x9_supervisor_sees_case", "x9_sales_denied_aml_case",
        "x9_sales_no_restricted_attachment", "x9_sales_neutral_panel",
        "x9_cross_tenant_not_found",
    )
    contracts["X9"]["required_original_id_keys"] = ("aml_case_id", "payment_id", "case_version", "cross_tenant_identity")
    contracts["X10"]["required_roles"] = {"sales-supervisor", "sales-supervisor-2", "marketing"}
    contracts["X10"]["required_http"] = [
        _rule("GET", r"^/api/v1/crm/sources/S01$", (200,), role="sales-supervisor"),
        _rule("POST", r"^/api/v1/crm/sources/S01/rules$", (200, 201), if_match_from_id_key="baseline_revision", role="sales-supervisor", body_fields={"action": "draft"}),
        _rule("GET", r"^/api/v1/crm/sources/S01$", (200,), role="sales-supervisor"),
        _rule("POST", r"^/api/v1/crm/sources/S01/rules$", (200, 201), if_match_from_id_key="draft_revision", role="sales-supervisor", body_fields={"action": "simulate"}),
        _rule("GET", r"^/api/v1/crm/sources/S01$", (200,), role="sales-supervisor"),
        _rule("GET", r"^/api/v1/crm/sources/S01$", (200,), role="sales-supervisor-2"),
        _rule("POST", r"^/api/v1/crm/sources/S01/rules$", (200, 201), if_match_from_id_key="simulated_revision", role="sales-supervisor-2", body_fields={"action": "approve"}),
        _rule("GET", r"^/api/v1/crm/sources/S01$", (200,), role="sales-supervisor-2"),
        _rule("GET", r"^/api/v1/crm/sources/S01/cohorts$", (200,), role="sales-supervisor"),
        _rule("GET", r"^/api/v1/crm/sources/S01/cohorts$", (200,), role="marketing"),
    ]
    contracts["X10"]["required_dom_checks"] = (
        "x10_v2_approved_visible", "x10_funnel_v1",
        "x10_v1_mature_denominator_visible", "x10_v2_mature_denominator_visible",
        "x10_marketing_no_drill_link",
    )
    contracts["X10"]["required_original_id_keys"] = (
        "sales_s01", "rule_version", "baseline_rule_version", "baseline_revision", "draft_revision", "simulated_revision",
        "v1_mature_denominator", "v2_mature_denominator", "v1_mature_opportunity_ids", "v2_mature_opportunity_ids",
    )

    # UC-15..21 (35 items)
    contracts["UC-15.entry"]["required_roles"] = {"finance-operator", "contract-operator"}
    contracts["UC-15.entry"]["required_http"] = [
        _rule("GET", r"^/api/v1/finance/payments/([^/]+)/trace$", (200,), bind_id_key="payment_id", role="finance-operator"),
        _rule("GET", r"^/api/v1/contracts/([^/]+)$", (403,), expected=True, bind_id_key="contract_id", role="finance-operator"),
        _rule("GET", r"^/api/v1/contracts/([^/]+)$", (200,), bind_id_key="contract_id", role="contract-operator"),
    ]
    contracts["UC-15.entry"]["required_dom_checks"] = ("uc15_contract_link_visible", "uc15_contract_operator_reads_effective")
    contracts["UC-15.entry"]["required_original_id_keys"] = ("payment_id", "contract_id", "contract_version")
    contracts["UC-15.normal"]["required_http"] = [_rule("GET", r"^/api/v1/finance/payments/([^/]+)/trace$", (200,), bind_id_key="payment_id", role="finance-operator")]
    contracts["UC-15.normal"]["required_dom_checks"] = ("uc15_gross_36000", "uc15_fee_720", "uc15_net_35280")
    contracts["UC-15.normal"]["required_original_id_keys"] = ("payment_id", "invoice_version")
    contracts["UC-15.exception"]["required_http"] = [_rule("GET", r"^/api/v1/finance/reconciliation-items/([^/]+)/source$", (200,), bind_id_key="reconciliation_id", role="finance-operator")]
    contracts["UC-15.exception"]["required_dom_checks"] = ("uc15_unmatched_discrepancy", "uc15_unmatched_source_id", "uc15_unmatched_source_state")
    contracts["UC-15.exception"]["required_original_id_keys"] = ("reconciliation_id", "reconciliation_version")
    contracts["UC-15.return"]["required_http"] = [
        _rule("GET", r"^/api/v1/finance/reconciliation-items/([^/]+)/source$", (200,), bind_id_key="reconciliation_id", role="finance-checker"),
        _rule("POST", r"^/api/v1/finance/reconciliation-items/([^/]+)/resolution$", (200,), if_match_from_id_key="before_version", bind_id_key="reconciliation_id", role="finance-checker", body_fields={"decision": "reject", "reason_code": "uc15_return_check", "payment_id": None}, body_id_keys={"evidence_asset_id": "review_evidence_id"}),
    ]
    contracts["UC-15.return"]["required_dom_checks"] = (
        "uc15_original_source", "uc15_returned_recorded", "uc15_returned_evidence",
    )
    contracts["UC-15.return"]["required_original_id_keys"] = (
        "settlement_import_id", "reconciliation_id", "before_version", "reconciliation_version", "review_evidence_id",
    )
    contracts["UC-15.recovered"]["required_http"] = [
        _rule("GET", r"^/api/v1/finance/payments/([^/]+)/trace$", (200,), bind_id_key="payment_id", role="finance-operator"),
        _rule("GET", r"^/api/v1/finance/revenue-runs/([^/]+)$", (200,), bind_id_key="revenue_run_id", role="finance-operator"),
        _rule("GET", r"^/api/v1/finance/period-closes$", (200,), role="finance-operator"),
        _rule("GET", r"^/api/v1/finance/accounting-exports$", (200,), role="finance-operator"),
        _rule("GET", r"^/api/v1/finance/accounting-exports/([^/]+)$", (200,), bind_id_key="export_id", role="finance-operator"),
        _rule("GET", r"^/api/v1/analytics/metrics$", (200,), role="finance-operator"),
        _rule("GET", r"^/api/v1/analytics/metrics/automatic_reconciliation_rate/records$", (200,), role="finance-operator"),
    ]
    contracts["UC-15.recovered"]["required_dom_checks"] = (
        "uc15_trace_recognition_run",
        "uc15_revenue_run_posted",
        "uc15_revenue_run_manifest_sha",
        "uc15_period_close_visible",
        "uc15_accounting_export_id",
        "uc15_accounting_export_balanced",
        "uc15_accounting_export_sha",
        "uc15_f21_reconciliation_detail_visible",
        "uc15_f21_settlement_source_visible",
    )
    contracts["UC-15.recovered"]["required_original_id_keys"] = (
        "payment_id",
        "recognition_id",
        "settlement_import_id",
        "revenue_run_id",
        "revenue_run_version",
        "revenue_manifest_sha256",
        "export_id",
        "export_sha256",
        "export_balanced_totals",
        "metric_version",
    )

    contracts["UC-16.entry"]["required_http"] = [_rule("GET", r"^/api/v1/finance/payments/([^/]+)/trace$", (200,), bind_id_key="payment_id", role="finance-operator")]
    contracts["UC-16.entry"]["required_dom_checks"] = ("uc16_payment_visible", "uc16_contract_visible", "uc16_service_line_visible")
    contracts["UC-16.entry"]["required_original_id_keys"] = ("payment_id", "contract_id", "invoice_line_id", "invoice_version")
    contracts["UC-16.normal"]["required_roles"] = {"finance-operator", "finance-checker"}
    contracts["UC-16.normal"]["required_http"] = [
        _rule("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", (200,), bind_id_key="refund_id", role="finance-operator"),
        _rule("POST", r"^/api/v1/finance/refunds/([^/]+)/approval$", (200,), if_match_from_id_key="before_version", bind_id_key="refund_id", role="finance-checker", body_fields={"decision": "approve"}),
    ]
    contracts["UC-16.normal"]["required_dom_checks"] = (
        "uc16_pending_amount", "uc16_pending_maker", "uc16_pending_payment",
        "uc16_pending_allocation_row", "uc16_maker_cannot_self_approve",
        "uc16_approved_state", "uc16_approved_actors",
    )
    contracts["UC-16.normal"]["required_original_id_keys"] = (
        "refund_id", "payment_id", "invoice_line_id", "recognition_id",
        "prepared_by", "approved_by", "before_version", "refund_version",
    )
    contracts["UC-16.exception"]["required_roles"] = {"refund-service", "finance-operator"}
    contracts["UC-16.exception"]["required_http"] = [
        _rule("GET", r"^/api/v1/finance/refunds/([^/]+)$", (200,), bind_id_key="refund_id", role="refund-service"),
        _rule("POST", r"^/api/v1/finance/refunds/([^/]+)/execution$", (202,), if_match_from_id_key="before_version", bind_id_key="refund_id", role="refund-service", body_id_keys={"approval_record_id": "refund_id", "original_payment_id": "payment_id"}, body_fields={"last_provider_status": "not_submitted"}),
        _rule("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", (200,), bind_id_key="refund_id", role="finance-operator"),
    ]
    contracts["UC-16.exception"]["required_dom_checks"] = ("uc16_timeout_unknown", "uc16_no_resubmit_button")
    contracts["UC-16.exception"]["required_original_id_keys"] = ("payment_id", "refund_id", "before_version", "refund_version")
    contracts["UC-16.return"]["required_roles"] = {"finance-operator", "finance-checker"}
    contracts["UC-16.return"]["required_http"] = [
        _rule("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", (200,), if_match_from_id_key="before_version", bind_id_key="refund_id", role="finance-operator", body_fields={"action": "query_original"}),
        _rule("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", (200,), if_match_from_id_key="after_query_version", bind_id_key="refund_id", role="finance-operator", body_fields={"action": "handoff"}),
        _rule("GET", r"^/api/v1/operations/recovery/([^/]+)$", (200,), bind_id_key="refund_id", role="finance-checker"),
    ]
    contracts["UC-16.return"]["required_dom_checks"] = ("uc16_same_lookup_key_after_handoff",)
    contracts["UC-16.return"]["required_original_id_keys"] = ("refund_id", "lookup_key_sha256", "before_version", "after_query_version", "recovery_version")
    contracts["UC-16.recovered"]["required_http"] = [_rule("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", (200,), bind_id_key="refund_id", role="finance-operator")]
    contracts["UC-16.recovered"]["required_dom_checks"] = ("uc16_confirmed_state", "uc16_journal_visible", "uc16_receipt_visible", "uc16_single_journal_entry")
    contracts["UC-16.recovered"]["required_original_id_keys"] = ("refund_id", "journal_id", "receipt_id", "refund_version")

    contracts["UC-17.entry"]["required_roles"] = {"finance-operator", "aml-officer"}
    contracts["UC-17.entry"]["required_http"] = [
        _rule("POST", r"^/api/v1/aml/payment-referrals$", (202,), role="finance-operator", body_id_keys={"original_payment_id": "payment_id"}),
        _rule("GET", r"^/api/v1/aml/cases$", (200,), role="aml-officer"),
        _rule("GET", r"^/api/v1/aml/cases/([^/]+)$", (200,), bind_id_key="aml_case_id", role="aml-officer"),
    ]
    contracts["UC-17.entry"]["required_dom_checks"] = ("uc17_referral_received", "uc17_case_links_payment")
    contracts["UC-17.entry"]["required_original_id_keys"] = ("aml_case_id", "payment_id", "aml_version")
    contracts["UC-17.normal"]["required_http"] = [
        _rule("POST", r"^/api/v1/aml/cases/([^/]+)/actions$", (200,), if_match_from_id_key="before_version", bind_id_key="aml_case_id", role="aml-officer", body_fields={"action": "request_edd"}),
    ]
    contracts["UC-17.normal"]["required_dom_checks"] = ("uc17_edd_recorded", "uc17_restricted_evidence_id", "uc17_restricted_evidence_preview")
    contracts["UC-17.normal"]["required_original_id_keys"] = ("aml_case_id", "payment_id", "before_version", "aml_version", "restricted_evidence_id", "restricted_evidence_preview")
    contracts["UC-17.exception"]["required_roles"] = {"aml-officer", "sales"}
    contracts["UC-17.exception"]["required_http"] = [
        _rule("GET", r"^/api/v1/aml/cases$", (200,), role="aml-officer"),
        _rule("GET", r"^/api/v1/aml/cases/([^/]+)$", (403, 404), expected=True, bind_id_key="aml_case_id", role="sales"),
        _rule("GET", r"^/api/v1/aml/check-statuses$", (200,), role="sales"),
    ]
    contracts["UC-17.exception"]["required_dom_checks"] = ("uc17_sales_denied_case",)
    contracts["UC-17.exception"]["required_original_id_keys"] = ("aml_case_id", "payment_id", "case_version")
    contracts["UC-17.return"]["required_roles"] = {"aml-officer", "aml-supervisor"}
    contracts["UC-17.return"]["required_http"] = [
        _rule("POST", r"^/api/v1/aml/cases/([^/]+)/actions$", (200,), if_match_from_id_key="before_version", bind_id_key="aml_case_id", role="aml-officer", body_fields={"action": "escalate"}),
        _rule("POST", r"^/api/v1/aml/cases/([^/]+)/decision$", (200,), if_match_from_id_key="after_escalate_version", bind_id_key="aml_case_id", role="aml-supervisor", body_fields={"decision": "request_information"}),
    ]
    contracts["UC-17.return"]["required_dom_checks"] = ("uc17_escalate_recorded", "uc17_return_reason_visible")
    contracts["UC-17.return"]["required_original_id_keys"] = ("aml_case_id", "payment_id", "before_version", "after_escalate_version", "case_version")
    contracts["UC-17.recovered"]["required_roles"] = {"aml-officer", "aml-supervisor", "sales"}
    contracts["UC-17.recovered"]["required_http"] = [
        _rule("POST", r"^/api/v1/aml/cases/([^/]+)/actions$", (200,), if_match_from_id_key="before_version", bind_id_key="aml_case_id", role="aml-officer", body_fields={"action": "escalate"}),
        _rule("POST", r"^/api/v1/aml/cases/([^/]+)/decision$", (200,), if_match_from_id_key="after_escalate_version", bind_id_key="aml_case_id", role="aml-supervisor", body_fields={"decision": "approve"}),
        _rule("GET", r"^/api/v1/aml/check-statuses$", (200,), role="sales"),
    ]
    contracts["UC-17.recovered"]["required_dom_checks"] = ("uc17_re_escalate_recorded", "uc17_neutral_status_only", "uc17_no_restricted_note_leak")
    contracts["UC-17.recovered"]["required_original_id_keys"] = ("aml_case_id", "payment_id", "before_version", "after_escalate_version", "case_version")

    use_fields = {"revision": 2, "purpose": "event", "audience": "prospects", "channel": "event",
                  "placement_ref": "uc18-placement-1", "cost_twd_cents": 1000, "opportunities": 2, "conversions": 1}
    use_proof = ("approved_revision_sha256", "use_id", "reviewer_id", "creator_id")
    material_handoff = (
        _rule("GET", r"^/api/v1/compliance/materials$", (200,), role="compliance-reviewer"),
        _rule("GET", r"^/api/v1/compliance/materials$", (200,), role="marketing"),
        _rule("GET", r"^/api/v1/compliance/materials/([^/]+)$", (200,), bind_id_key="material_id", role="marketing"),
    )
    contracts["UC-18.entry"]["required_http"] = [_rule("GET", r"^/api/v1/compliance/materials/([^/]+)$", (200,), bind_id_key="material_id", role="compliance-reviewer")]
    contracts["UC-18.entry"]["required_dom_checks"] = ("uc18_material_submitted", "uc18_sha_visible", "uc18_entry_scope")
    contracts["UC-18.entry"]["required_original_id_keys"] = ("material_id", "version", "revision_sha256")
    contracts["UC-18.return"]["required_roles"] = {"compliance-reviewer", "marketing"}
    contracts["UC-18.return"]["required_http"] = [
        _rule("POST", r"^/api/v1/compliance/materials/([^/]+)/decisions$", (200,), if_match_from_id_key="before_version", bind_id_key="material_id", role="compliance-reviewer", body_fields={"decision": "return", "revision": 1}, body_id_keys={"revision_sha256": "returned_sha256"}),
        *material_handoff,
        _rule("POST", r"^/api/v1/compliance/materials/([^/]+)/versions$", (201,), if_match_from_id_key="after_return_version", bind_id_key="material_id", role="marketing", body_fields={"source_ref": "campaign:synthetic-ux18", "purpose": "event", "audience": "prospects", "channel": "event", "service_scope": "existing_services"}),
        _rule("POST", r"^/api/v1/compliance/materials/([^/]+)/submissions$", (200,), if_match_from_id_key="after_revise_version", bind_id_key="material_id", role="marketing", body_id_keys={"revision": "revised_revision", "revision_sha256": "revised_revision_sha256"}),
    ]
    contracts["UC-18.return"]["required_dom_checks"] = ("uc18_returned_state", "uc18_v2_visible", "uc18_v2_submitted")
    contracts["UC-18.return"]["required_original_id_keys"] = ("material_id", "before_version", "after_return_version", "after_revise_version", "material_version", "revised_revision", "revised_revision_sha256", "returned_sha256")
    contracts["UC-18.normal"]["required_roles"] = {"compliance-reviewer", "marketing"}
    contracts["UC-18.normal"]["required_http"] = [
        _rule("POST", r"^/api/v1/compliance/materials/([^/]+)/decisions$", (200,), if_match_from_id_key="before_version", bind_id_key="material_id", role="compliance-reviewer", body_fields={"decision": "approve"}, body_id_keys={"revision": "approved_revision", "revision_sha256": "approved_revision_sha256"}),
        *material_handoff,
        _rule("POST", r"^/api/v1/compliance/materials/([^/]+)/uses$", (201,), if_match_from_id_key="after_approve_version", bind_id_key="material_id", role="marketing", body_fields=use_fields, body_id_keys={"revision": "approved_revision", "revision_sha256": "approved_revision_sha256"}),
    ]
    contracts["UC-18.normal"]["required_dom_checks"] = ("uc18_approved_saved", "uc18_use_recorded")
    contracts["UC-18.normal"]["required_original_id_keys"] = ("material_id", "before_version", "after_approve_version", "material_version", "approved_revision", *use_proof)
    marketing_material = _rule("GET", r"^/api/v1/compliance/materials/([^/]+)$", (200,), bind_id_key="material_id", role="marketing")
    contracts["UC-18.exception"]["required_http"] = [marketing_material]
    contracts["UC-18.exception"]["required_dom_checks"] = (
        "uc18_pending_status", "uc18_pending_scope", "uc18_pending_sha", "uc18_no_usage",
        "uc18_marketing_cannot_decide", "uc18_no_receipt",
    )
    contracts["UC-18.exception"]["required_original_id_keys"] = ("material_id", "version", "revision_sha256")
    contracts["UC-18.recovered"]["required_roles"] = {"marketing", "compliance-reviewer"}
    contracts["UC-18.recovered"]["required_http"] = [
        marketing_material,
        _rule("POST", r"^/api/v1/compliance/materials/([^/]+)/uses$", (409,), expected=True,
              if_match_from_id_key="version", bind_id_key="material_id", role="marketing",
              body_fields=use_fields, body_id_keys={"revision_sha256": "approved_revision_sha256"}),
        _rule("GET", r"^/api/v1/compliance/materials/([^/]+)$", (200,), bind_id_key="material_id", role="compliance-reviewer"),
    ]
    contracts["UC-18.recovered"]["required_dom_checks"] = (
        "uc18_recovered_history", "uc18_replay_denied", "uc18_use_id", "uc18_use_sha", "uc18_use_scope",
    )
    contracts["UC-18.recovered"]["required_original_id_keys"] = ("material_id", "version", *use_proof)

    contracts["UC-19.entry"]["required_http"] = [
        _rule("GET", r"^/api/v1/people/staff$", (200,), role="hr-operator"),
        _rule("GET", r"^/api/v1/people/staff/([^/]+)$", (200,), role="hr-operator", bind_id_key="staff_id"),
    ]
    contracts["UC-19.entry"]["required_dom_checks"] = (
        "uc19_people_visible", "uc19_signer_id_visible", "uc19_signer_roles_visible",
        "uc19_review_due_visible", "uc19_qual_effective_visible", "uc19_qual_valid_until",
    )
    contracts["UC-19.entry"]["required_original_id_keys"] = (
        "staff_id", "qualification_change_id", "qualification_effective_at",
        "qualification_valid_until", "review_due_at", "policy_version", "people_version",
    )
    contracts["UC-19.normal"]["required_http"] = [
        _rule("GET", r"^/api/v1/people/staff/([^/]+)$", (200,), role="analyst-signer", bind_id_key="staff_id"),
        _rule("POST", r"^/api/v1/people/staff/([^/]+)/changes$", (201,), if_match_from_id_key="before_staff_revision", bind_id_key="staff_id", role="analyst-signer", body_fields={"kind": "trade_declaration", "reason": "uc19_trade_decl", "details.instruments": ["TWSE:2330"]}, body_id_keys={"details.period": "period", "evidence_id": "evidence_id"}),
        _rule("GET", r"^/api/v1/people/staff/([^/]+)$", (200,), role="analyst-signer", bind_id_key="staff_id"),
    ]
    contracts["UC-19.normal"]["required_dom_checks"] = ("uc19_trade_submitted",)
    contracts["UC-19.normal"]["required_original_id_keys"] = ("staff_id", "change_id", "period", "before_staff_revision", "people_version", "change_version", "evidence_id")
    contracts["UC-19.exception"]["required_roles"] = {"hr-operator", "analyst-signer"}
    contracts["UC-19.exception"]["required_http"] = [
        _rule("GET", r"^/api/v1/people/staff$", (200,), role="hr-operator"),
        _rule("GET", r"^/api/v1/people/staff/([^/]+)$", (200,), role="hr-operator", bind_id_key="staff_id"),
        _rule("GET", r"^/api/v1/people/staff/([^/]+)$", (200,), role="analyst-signer", bind_id_key="staff_id"),
    ]
    contracts["UC-19.exception"]["required_dom_checks"] = (
        "uc19_hr_people_visible", "uc19_self_pending", "uc19_self_cannot_approve_own_change",
        "uc19_blocked_title", "uc19_signing_block", "uc19_no_sign_link",
    )
    contracts["UC-19.exception"]["required_original_id_keys"] = ("staff_id", "change_id", "change_version", "people_version", "policy_version", "work_title", "work_version", "report_version_id", "signing_block", "period")
    contracts["UC-19.return"]["required_roles"] = {"analyst-signer", "research-supervisor"}
    contracts["UC-19.return"]["required_http"] = [
        _rule("GET", r"^/api/v1/people/work-items$", (200,), role="analyst-signer"),
        _rule("POST", r"^/api/v1/people/work-items/([^/]+)/actions$", (200,), if_match_from_id_key="before_work_version", bind_id_key="report_version_id", role="analyst-signer",
              body_fields={"action": "recuse", "reason": "uc19_instrument_conflict_recuse"}, body_id_keys={"evidence_id": "recuse_evidence_id"}),
        _rule("GET", r"^/api/v1/people/work-items$", (200,), role="analyst-signer"),
        _rule("GET", r"^/api/v1/people/work-items$", (200,), role="research-supervisor"),
        _rule("POST", r"^/api/v1/people/work-items/([^/]+)/actions$", (200,), if_match_from_id_key="recuse_revision", bind_id_key="report_version_id", role="research-supervisor",
              body_fields={"action": "assign", "reason": "uc19_supervisor_reassign"},
              body_id_keys={"assignee_id": "reassigned_staff_id", "evidence_id": "assign_evidence_id"}),
        _rule("GET", r"^/api/v1/people/work-items$", (200,), role="research-supervisor"),
        _rule("GET", r"^/api/v1/people/work-items$", (200,), role="analyst-signer"),
    ]
    contracts["UC-19.return"]["required_dom_checks"] = (
        "uc19_recuse_recorded", "uc19_reassign_recorded", "uc19_reassigned_assignee_visible",
        "uc19_original_view_new_assignee", "uc19_original_assignee_cannot_process",
    )
    contracts["UC-19.return"]["required_original_id_keys"] = (
        "report_version_id", "original_assignee_id", "reassigned_staff_id", "recuse_evidence_id", "assign_evidence_id",
        "before_work_version", "recuse_revision", "work_version",
    )
    contracts["UC-19.recovered"]["required_roles"] = {"hr-supervisor", "compliance-supervisor"}
    contracts["UC-19.recovered"]["required_http"] = [
        _rule("GET", r"^/api/v1/people/staff/([^/]+)$", (200,), bind_id_key="staff_id", role="compliance-supervisor"),
        _rule("POST", r"^/api/v1/people/changes/([^/]+)/decision$", (200,), if_match_from_id_key="before_change_revision", bind_id_key="change_id", role="compliance-supervisor",
              body_fields={"decision": "approve", "reason": "uc19_independent_approve"}),
        _rule("GET", r"^/api/v1/people/staff/([^/]+)$", (200,), bind_id_key="staff_id", role="hr-supervisor"),
    ]
    contracts["UC-19.recovered"]["required_dom_checks"] = (
        "uc19_compliance_supervisor_view", "uc19_independent_approved",
        "uc19_hr_supervisor_view", "uc19_hr_sees_approved",
    )
    contracts["UC-19.recovered"]["required_original_id_keys"] = (
        "staff_id", "change_id", "before_staff_revision", "before_change_revision", "change_version", "people_version",
    )

    contracts["UC-20.entry"]["required_http"] = [
        _rule("GET", r"^/api/v1/audit/plans/([^/]+)$", (200,), bind_id_key="audit_plan_id", role="internal-auditor"),
        _rule("GET", r"^/api/v1/audit/plans/([^/]+)/samples/([^/]+)/evidence$", (200,), bind_id_keys=("audit_plan_id", "sample_id"), role="internal-auditor"),
    ]
    contracts["UC-20.entry"]["required_dom_checks"] = (
        "audit_plans_heading", "uc20_scope_sha256", "uc20_scope_approved", "uc20_scope_target", "uc20_sample_in_scope",
    )
    contracts["UC-20.entry"]["required_original_id_keys"] = (
        "audit_plan_id", "scope_sha256", "scope_aggregate_id", "approval_actor_id",
        "approval_at", "approval_note", "sample_id", "version",
    )
    contracts["UC-20.normal"]["required_http"] = [
        _rule("POST", r"^/api/v1/audit/plans/([^/]+)/workpapers$", (200, 201), if_match_from_id_key="before_version", bind_id_key="audit_plan_id", role="internal-auditor", body_fields={"title": "UX4 合成查核底稿"}),
        _rule("POST", r"^/api/v1/audit/plans/([^/]+)/findings$", (200, 201), if_match_from_id_key="after_workpaper_version", bind_id_key="audit_plan_id", role="internal-auditor", body_fields={"title": "UX4 合成缺失項目"}),
    ]
    contracts["UC-20.normal"]["required_dom_checks"] = ("audit_plans_heading", "uc20_evidence_pack_sha")
    contracts["UC-20.normal"]["required_original_id_keys"] = ("audit_plan_id", "finding_id", "evidence_pack_sha256", "before_version", "after_workpaper_version", "version")
    contracts["UC-20.exception"]["required_roles"] = {"audit-finance-owner"}
    contracts["UC-20.exception"]["required_http"] = [
        _rule("POST", r"^/api/v1/audit/plans/([^/]+)/findings/([^/]+)/remediation$", (200, 201), if_match_from_id_key="before_version", bind_id_keys=("audit_plan_id", "finding_id"), role="audit-finance-owner", body_fields={"summary": "首次提交改善說明"}),
    ]
    contracts["UC-20.exception"]["required_dom_checks"] = ("uc20_owner_cannot_close_finding", "uc20_remediation_submitted")
    contracts["UC-20.exception"]["required_original_id_keys"] = ("audit_plan_id", "finding_id", "before_version", "version")
    contracts["UC-20.return"]["required_roles"] = {"audit-reviewer"}
    contracts["UC-20.return"]["required_http"] = [
        _rule("POST", r"^/api/v1/audit/plans/([^/]+)/findings/([^/]+)/review$", (200,), if_match_from_id_key="before_version", bind_id_keys=("audit_plan_id", "finding_id"), role="audit-reviewer", body_fields={"decision": "return"}),
    ]
    contracts["UC-20.return"]["required_dom_checks"] = ("audit_plans_heading", "uc20_finding_returned", "uc20_finding_owner")
    contracts["UC-20.return"]["required_original_id_keys"] = ("audit_plan_id", "finding_id", "before_version", "version")
    contracts["UC-20.recovered"]["required_roles"] = {"audit-finance-owner", "audit-reviewer", "internal-auditor"}
    contracts["UC-20.recovered"]["required_http"] = [
        _rule("POST", r"^/api/v1/audit/plans/([^/]+)/findings/([^/]+)/remediation$", (200, 201), if_match_from_id_key="before_version", bind_id_keys=("audit_plan_id", "finding_id"), role="audit-finance-owner", body_fields={"summary": "依複查意見完成補正說明"}),
        _rule("POST", r"^/api/v1/audit/plans/([^/]+)/findings/([^/]+)/review$", (200,), if_match_from_id_key="after_remediation_version", bind_id_keys=("audit_plan_id", "finding_id"), role="audit-reviewer", body_fields={"decision": "close"}),
        _rule("POST", r"^/api/v1/audit/plans/([^/]+)/reports$", (200, 201), if_match_from_id_key="after_review_version", bind_id_key="audit_plan_id", role="internal-auditor", body_fields={"note": "UX4 合成獨立複查結案後董事會查核報告"}),
    ]
    contracts["UC-20.recovered"]["required_dom_checks"] = ("audit_plans_heading", "uc20_finding_closed", "uc20_plan_report_issued", "uc20_board_report_sha")
    contracts["UC-20.recovered"]["required_original_id_keys"] = ("audit_plan_id", "finding_id", "before_version", "after_remediation_version", "after_review_version", "report_sha256", "evidence_pack_sha256", "version")

    contracts["UC-21.entry"]["required_roles"] = {"delivery-operator", "member-a"}
    contracts["UC-21.entry"]["required_http"] = [
        _rule("GET", r"^/api/v1/work-items$", (200,), role="delivery-operator"),
        _rule("GET", r"^/api/v1/deliveries$", (200,), role="delivery-operator"),
        _rule("GET", r"^/api/v1/work-items$", (403,), expected=True, role="member-a"),
    ]
    contracts["UC-21.entry"]["required_dom_checks"] = (
        "uc21_no_unauthorized_work_items", "uc21_unknown_todo_visible",
        "uc21_selected_delivery", "uc21_selected_unknown",
        "uc21_unauthorized_role_denied", "uc21_unauthorized_zero_work_items",
    )
    contracts["UC-21.entry"]["required_original_id_keys"] = ("unknown_delivery", "delivery_version")
    contracts["UC-21.normal"]["required_roles"] = {"delivery-operator", "finance-operator"}
    contracts["UC-21.normal"]["required_http"] = [
        _rule("GET", r"^/api/v1/operations/recovery/([^/]+)$", (200,), bind_id_key="unknown_delivery", role="delivery-operator"),
        _rule("GET", r"^/api/v1/analytics/metrics$", (200,), role="finance-operator"),
        _rule("GET", r"^/api/v1/analytics/metrics/unknown_resolution_time/records$", (200,), role="finance-operator"),
    ]
    contracts["UC-21.normal"]["required_dom_checks"] = ("uc21_original_delivery_matches", "snapshot", "uc21_kpi_unknown_resolution_receipt", "uc21_kpi_refund_source_visible")
    contracts["UC-21.normal"]["required_original_id_keys"] = ("unknown_delivery", "recovery_version", "metric_version", "kpi_refund_source_id")
    contracts["UC-21.exception"]["required_http"] = [
        _rule("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", (200,), if_match_from_id_key="before_version", bind_id_key="unknown_delivery", role="delivery-operator", body_fields={"action": "query_original"}),
    ]
    contracts["UC-21.exception"]["required_dom_checks"] = ("uc21_still_unknown_not_failed",)
    contracts["UC-21.exception"]["required_original_id_keys"] = ("unknown_delivery", "before_version", "recovery_version")
    contracts["UC-21.return"]["required_roles"] = {"finance-checker"}
    contracts["UC-21.return"]["required_http"] = [_rule("GET", r"^/api/v1/operations/recovery/([^/]+)$", (200,), bind_id_key="refund_id", role="finance-checker")]
    contracts["UC-21.return"]["required_dom_checks"] = (
        "uc21_refund_id_preserved", "uc21_handoff_role", "uc21_lookup_timeline_entry",
        "uc21_handoff_timeline_entry", "uc21_return_no_resubmit",
    )
    contracts["UC-21.return"]["required_original_id_keys"] = ("refund_id", "recovery_version")
    contracts["UC-21.recovered"]["required_roles"] = {"delivery-operator", "member-a", "finance-operator"}
    contracts["UC-21.recovered"]["required_http"] = [
        _rule("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", (200,), if_match_from_id_key="before_version", bind_id_key="recoverable_delivery", role="delivery-operator", body_fields={"action": "query_original"}),
        _rule("GET", r"^/api/v1/operations/recovery$", (403,), expected=True, role="member-a"),
        _rule("GET", r"^/api/v1/analytics/metrics/unknown_resolution_time/records$", (200,), role="finance-operator"),
    ]
    contracts["UC-21.recovered"]["required_dom_checks"] = (
        "uc21_return_same_row", "uc21_return_focus_visible", "uc21_return_scroll_restored",
        "uc21_recoverable_original_id", "uc21_recoverable_succeeded_state",
        "uc21_recoverable_original_id_after", "uc21_absent_from_unknown_queue",
        "uc21_live_access_denied_zero_rows", "uc21_kpi_unknown_resolution_receipt", "uc21_kpi_refund_source_visible",
    )
    contracts["UC-21.recovered"]["required_original_id_keys"] = (
        "recoverable_delivery", "before_version", "recovery_version", "metric_version", "kpi_refund_source_id",
    )

    # Build scenario-based approved expected-4xx allowlist (never trust resp.expected alone)
    funnel_403 = _rule("GET", r"^/api/v1/crm/funnel-metrics$", (403,), expected=True)
    extra_expected_4xx: dict[str, list[dict[str, object]]] = {
        "midnight": [funnel_403],
        "flow-standard": [funnel_403],
        "flow-control": [funnel_403],
        "flow-sales": [
            _rule("GET", r"^/api/v1/crm/opportunities/([^/]+)/source-case$", (404,), expected=True, bind_id_key="opportunity_id", role="sales"),
            funnel_403,
        ],
        "F05": [
            _rule("GET", r"^/api/v1/decision-cases$", (403,), expected=True, role="compliance-reviewer"),
            _rule("GET", r"^/api/v1/review-cases/([^/]+)$", (403,), expected=True, bind_id_key="review_case_id", role="compliance-reviewer"),
        ],
        "F21": [funnel_403],
        "X6": [funnel_403],
        "UC-15.recovered": [funnel_403],
        "UC-21.recovered": [funnel_403],
        "UC-21.normal": [funnel_403],
    }
    for item_id, contract in contracts.items():
        allowed: list[dict[str, object]] = [
            rule for rule in contract["required_http"]  # type: ignore[union-attr]
            if rule.get("expected") is True
        ]
        if item_id.startswith("KPI-"):
            allowed.append(funnel_403)
        if item_id in extra_expected_4xx:
            allowed.extend(extra_expected_4xx[item_id])
        if funnel_403 in allowed:
            allowed.remove(funnel_403)
            allowed.extend({**funnel_403, "role": role} for role in contract["required_roles"]
                           if role not in {"sales", "sales-supervisor", "marketing"})
        contract["allowed_expected_http"] = allowed

    return contracts


def load_authoritative_matrix(
    coverage_path: Path = COVERAGE_PATH,
    manual_matrix_path: Path = MANUAL_MATRIX_PATH,
) -> tuple[str, dict[str, dict[str, object]], dict[str, dict[str, object]]]:
    cov_raw = coverage_path.read_bytes()
    spec = decode_json(cov_raw)
    require(isinstance(spec, dict), "coverage.json must be an object")
    require(spec.get("product_sha") == MATRIX_BASE, "wrong coverage.json product_sha baseline")
    manual = spec["manual"]
    use_cases = manual["use_cases"]
    screens = manual["screens"]
    cross = manual["cross"]
    flows = manual["flows"]
    interactions = manual["interactions"]
    kpi = manual["kpi"]
    state_order = manual["state_order"]
    nav_per_uc = manual["navigation_per_uc"]

    require(list(use_cases) == [f"UC-{i:02}" for i in range(1, 22)], "incomplete use_cases")
    require(list(screens) == [f"F{i:02}" for i in range(1, 22)], "incomplete screens")
    require(list(cross) == [f"X{i}" for i in range(1, 11)], "incomplete cross")
    require(len(flows) == 5 and len(interactions) == 5 and len(kpi) == 13, "incomplete matrix groups")
    require(state_order == ["entry", "normal", "exception", "return", "recovered"], "invalid state_order")
    require(list(nav_per_uc) == ["index"] + [f"{i:02}" for i in range(1, 11)], "incomplete navigation_per_uc")

    cases: dict[str, dict[str, object]] = {**flows, **screens, **cross, **interactions}
    for key, screen in screens.items():
        cases[key] = {**screen, "check": screen["check"] + "。逐驗適用狀態 " + "、".join(manual["screen_states"])}
    for uc, row in use_cases.items():
        base = {"frames": row["frames"], "tests": row["tests"]}
        for state, action in zip(state_order, row["states"], strict=True):
            cases[f"{uc}.{state}"] = {**base, "check": action}
        for number, action in nav_per_uc.items():
            cases[f"{uc}.nav-{number}"] = {**base, "check": action, "prototype": True}
    for name, row in kpi.items():
        cases[f"KPI-{name}"] = {
            **row,
            "frames": ["F21"],
            "path": cases["F21"]["path"],
            "tests": manual["kpi_tests"],
            "check": manual["kpi_check"] + "。參照 " + row["check"],
        }
    require(len(cases) == TOTAL_MATRIX_ITEMS, f"expected {TOTAL_MATRIX_ITEMS} coverage IDs, got {len(cases)}")
    non_proto = {k for k, v in cases.items() if not v.get("prototype")}
    proto = {k for k, v in cases.items() if v.get("prototype")}
    require(len(non_proto) == TOTAL_MANUAL_MATRIX_ITEMS, "non-prototype count mismatch")
    require(len(proto) == TOTAL_PROTOTYPE_NAV_ITEMS, "prototype count mismatch")

    manual_matrix = decode_json(manual_matrix_path.read_bytes())
    require(isinstance(manual_matrix, dict), "manual_matrix.json must be an object")
    require(set(manual_matrix) == non_proto, "manual_matrix.json disagrees with coverage.json non-prototype IDs")
    return sha256_hex(cov_raw), cases, manual_matrix


def build_scopes() -> tuple[dict[str, tuple[str, ...]], dict[str, dict[str, object]], str]:
    matrix_hash, cases, manual_matrix = load_authoritative_matrix()
    states = ("entry", "normal", "exception", "return", "recovered")
    uc15_21 = tuple(f"UC-{uc:02}.{state}" for uc in range(15, 22) for state in states)
    screens = tuple(f"F{i:02}" for i in range(1, 22))
    flows = ("flow-model", "flow-standard", "flow-private", "flow-sales", "flow-control")
    cross = tuple(f"X{i}" for i in range(1, 11))
    interactions = ("keyboard", "forms", "handoff", "receipts", "midnight")
    kpi = tuple(k for k in manual_matrix if k.startswith("KPI-"))
    remaining_all = (*kpi, *interactions, *flows, *screens, *cross, *uc15_21)

    require(len(kpi) == 13, "expected 13 KPI items")
    require(len(interactions) == 5, "expected 5 interaction items")
    require(len(flows) == 5, "expected 5 flow items")
    require(len(screens) == 21, "expected 21 screen items")
    require(len(cross) == 10, "expected 10 cross items")
    require(len(uc15_21) == 35, "expected 35 UC-15..UC-21 items")
    require(len(remaining_all) == 89 and len(set(remaining_all)) == 89, "expected 89 unique remaining items")

    prior_uc01_14 = {f"UC-{uc:02}.{state}" for uc in range(1, 15) for state in states}
    require(len(prior_uc01_14) == 70, "expected 70 prior UC-01..UC-14 items")
    require(prior_uc01_14.isdisjoint(remaining_all), "remaining scope overlaps UC-01..UC-14")
    require(prior_uc01_14 | set(remaining_all) == set(manual_matrix), "70 + 89 must equal all 159 manual matrix IDs")

    scopes: dict[str, tuple[str, ...]] = {
        "kpi": kpi,
        "interactions": interactions,
        "flows": flows,
        "screens": screens,
        "cross": cross,
        "uc15-uc21": uc15_21,
        "remaining-all": remaining_all,
    }
    return scopes, cases, matrix_hash


SCOPES, AUTHORITATIVE_CASES, COVERAGE_SHA256 = build_scopes()
_, _MANUAL_MATRIX_CACHE, _ = (None, decode_json(MANUAL_MATRIX_PATH.read_bytes()), None)
assert isinstance(_MANUAL_MATRIX_CACHE, dict)
ITEM_CONTRACTS = _build_item_contracts(SCOPES["remaining-all"], _MANUAL_MATRIX_CACHE)  # type: ignore[arg-type]
FULL_SCOPE = "remaining-all"
ITEM_ID_PATTERN = r"(?:UC-(?:1[5-9]|2[01])\.(?:entry|normal|exception|return|recovered)|F(?:0[1-9]|1[0-9]|2[01])|flow-(?:model|standard|private|sales|control)|X(?:[1-9]|10)|keyboard|forms|handoff|receipts|midnight|KPI-[a-z_]+)"


# (type, target[, detail]) in order. Braces are filled from original_ids. Extra steps in between are allowed.
_PERIOD_STEPS: tuple[tuple[str, ...], ...] = (("fill", "起始日"), ("fill", "結束日（不含）"), ("keyboard", "套用"))
UI_STEPS: dict[str, tuple[tuple[str, ...], ...]] = {
    **{item_id: (*_PERIOD_STEPS, ("click", "來源紀錄"), ("click", "收合來源紀錄")) for item_id in SCOPES["kpi"]},
    "midnight": (
        ("select", "資料模式"), ("fill", "期間"), ("click", "套用"), ("click", "展開財務紀錄與分攤依據"), ("select", "資料模式"),
        ("fill", "期間"), ("click", "套用"), ("click", "展開財務紀錄與分攤依據"), ("select", "資料模式"), ("fill", "期間"),
        ("click", "套用"), ("click", "展開財務紀錄與分攤依據"), ("fill", "認列批次 ID"), ("click", "查詢"),
        ("fill", "認列批次 ID"), ("click", "查詢"), ("fill", "認列批次 ID"), ("click", "查詢"),
        ("fill", "認列批次 ID", "{approved_run_id}"), ("click", "查詢"),
    ),
    "UC-21.entry": (("select", "顯示狀態"), ("click", "開啟未知交付工作")),
    "UC-21.normal": (
        ("click", "搜尋未知項目"), ("click", "開啟未知交付原件"), ("fill", "起始日"), ("fill", "結束日（不含）"),
        ("keyboard", "套用"), ("click", "下鑽 Unknown 未解時間 KPI 回執"),
    ),
    "UC-21.exception": (("click", "查詢原始結果"),),
    "F20": (
        ("select", "結果"), ("click", "搜尋"), ("keyboard", "開啟未知列"), ("keyboard", "查詢原始結果"),
        ("keyboard", "開啟人工核對"), ("keyboard", "返回佇列"),
    ),
    "UC-21.recovered": (
        ("fill", "原物件查詢", "{recoverable_delivery}"), ("click", "搜尋可恢復交付"), ("click", "開啟可恢復原交付"),
        ("click", "查詢原始結果（恢復）"), ("select", "結果"), ("fill", "起始日"), ("fill", "結束日（不含）"),
        ("keyboard", "套用"), ("click", "下鑽 Unknown 未解時間 KPI 回執"),
    ),
    "flow-model": (
        ("click", "重新查詢"), ("click", "開啟模型決策事件", "{decision_event_id}"),
        ("click", "查看原始回執與對帳", "{delivery_id}"), ("click", "查看實際摘要"),
    ),
    "flow-standard": (
        ("click", "查看實際摘要"), ("click", "案件歷程"), ("fill", "起始日"), ("fill", "結束日（不含）"), ("keyboard", "套用"),
        ("click", "查看每戶服務成本來源"),
    ),
    "flow-sales": (
        ("click", "切換來源 S02"), ("click", "切換來源 S03"), ("click", "切換來源 S04"), ("click", "切換來源 S05"),
        ("click", "切換來源 S06"), ("click", "切換來源 S07"), ("click", "切換來源 S01"), ("click", "切換 S02 績效"),
        ("click", "切回 S01 績效"), ("click", "套用經營分析"),
    ),
    "F01": (
        ("select", "顯示狀態"), ("keyboard", "開啟工作"), ("click", "返回原工作清單"), ("click", "再次返回原工作清單"),
        ("keyboard", "載入時主動移焦至身分選單"), ("click", "退回客服草稿", "{draft_id}"), ("click", "查原草稿核定"),
        ("click", "獨立承辦申訴", "{complaint_id}"),
    ),
    "F02": (
        ("click", "核對來源、績效與對客說明"), ("click", "核對來源、績效與對客說明"), ("click", "產品核對完成", "{catalog_id}"),
        ("click", "研究核對完成", "{catalog_id}"), ("click", "法遵核准上架", "{catalog_id}"),
        ("click", "暫停上架", "{catalog_id}"),
    ),
    "F03": (("fill", "F03 客戶 ID", "{customer_id}"), ("click", "F03 查詢匹配"), ("keyboard", "F03 鍵盤篩選切換")),
    "F04": (
        ("click", "開啟決策"), ("click", "開啟決策", "{event_id}"), ("click", "reopen", "{return_decision}"),
        ("click", "supplement", "{return_decision}"), ("click", "assign_research", "{return_decision}"),
        ("click", "驗證處理紀錄"),
    ),
    "X5": (
        ("file_upload", "上傳 X5 v1 草稿"), ("click", "退回 X5 v1 草稿"), ("click", "舊版覆核觸發 412"),
        ("click", "查看所有報告版本"), ("click", "簽署與受眾快照", "{publication_id}"),
    ),
    "F05": (
        ("click", "下載原研究文件"), ("file_upload", "上傳修訂版本"), ("click", "送出獨立專業覆核"),
        ("click", "送出獨立法遵覆核"),
    ),
    "F06": (("select", "S01 規則版本", "{active_rule}"), ("click", "認領同意聯絡商機", "{opportunity_id}")),
    "F07": (("click", "切換 S02 績效"), ("click", "切回 S01 績效")),
    "F09": (("click", "選擇模型訊號訂閱"), ("click", "返回方案")),
    "F10": (
        ("click", "選擇模型訊號訂閱"), ("click", "勾選兩個模型"), ("click", "送出格式錯誤原契約 ID"), ("click", "修正後建立申辦"),
        ("click", "放棄本次申辦"),
    ),
    "F11": (
        ("click", "查看原始回執與對帳", "{model_delivery}"), ("click", "查看原始回執與對帳", "{private_delivery}"),
        ("click", "查看原始回執與對帳", "{unknown_delivery}"), ("click", "查看原始回執與對帳", "{correction_id}"),
    ),
    "F12": (("click", "開啟親帶契約詳情"), ("click", "會員乙切換檢視授權歷史與回報"), ("click", "展開授權履歷")),
    "F14": (
        ("click", "切換顧問服務佇列"), ("click", "切換行政客服佇列"), ("click", "附加於原案件"), ("click", "附加於原案件"),
        ("click", "建立草稿"), ("click", "開啟案件歷程"),
    ),
    "F21": (
        ("fill", "起始日"), ("fill", "結束日（不含）"), ("keyboard", "套用"), ("click", "來源紀錄"), ("click", "收合來源紀錄"),
        ("click", "來源紀錄"), ("click", "來源 {settlement_import_id}"), ("fill", "期間"), ("click", "套用"),
        ("click", "展開財務紀錄與分攤依據"), ("fill", "期間"), ("click", "套用"), ("click", "展開財務紀錄與分攤依據"),
    ),
    "X3": (("click", "查詢目前客戶的匹配結果", "{customer_id}"),),
    "X4": (("click", "重新查詢拒絕升級案"),),
    "forms": (
        ("fill", "空白申辦查詢"), ("click", "送出空白查詢"), ("click", "送出格式錯誤原契約 ID"),
        ("fill", "F15 原付款 ID", "{payment_id}"), ("click", "已認列沖回未選原收入認列"), ("click", "補選原收入認列後重送試算"),
    ),
    "handoff": (("click", "重查待核退款權限"), ("click", "過期版本操作觸發 412")),
    "receipts": (("click", "稽核計畫與改善"), ("click", "選取已封存稽核計畫"), ("click", "切換原始稽核證據核對 audit events")),
    "keyboard": (
        ("keyboard", "F01 Tab 焦點檢查"), ("keyboard", "Tab 順序記錄"), ("keyboard", "Shift+Tab 反向焦點"),
        ("keyboard", "Enter 搜尋目標異常"), ("keyboard", "Enter 展開原筆（查原）"), ("keyboard", "Enter 查詢原始結果"),
        ("keyboard", "Enter 返回佇列（查原後）"), ("keyboard", "Enter 展開原筆（交接）"), ("keyboard", "ArrowDown 選擇交接原因"),
        ("keyboard", "Enter 開啟人工核對"), ("keyboard", "Enter 返回佇列（交接後）"),
    ),
    "UC-15.entry": (("fill", "原付款 ID", "{payment_id}"), ("click", "查詢"), ("click", "點選原契約連結（驗證財務拒讀）")),
    "UC-15.normal": (("click", "查詢原付款清算"), ("click", "展開清算明細")),
    "UC-15.exception": (("click", "查看來源", "{reconciliation_id}"),),
    "UC-15.return": (("click", "查看來源"), ("click", "儲存差異覆核")),
    "UC-15.recovered": (
        ("fill", "原付款 ID", "{payment_id}"), ("click", "查詢原付款追溯認列"), ("fill", "認列批次 ID", "{revenue_run_id}"),
        ("click", "查詢已過帳認列批次", "{revenue_run_id}"), ("fill", "會計匯出 ID", "{export_id}"),
        ("click", "查詢會計匯出回執", "{export_id}"), ("fill", "起始日"), ("fill", "結束日（不含）"), ("keyboard", "套用"),
        ("click", "下鑽對帳自動匹配率明細"),
    ),
    "F08": (
        ("fill", "原付款 ID", "{payment_id}"), ("click", "查詢"), ("click", "開啟清算明細"), ("click", "查看來源"),
        ("click", "儲存差異覆核"), ("click", "查詢已過帳批次", "{revenue_run_id}"),
    ),
    "UC-16.entry": (("click", "查詢原付款"), ("click", "展開原發票明細")),
    "UC-16.normal": (("click", "送出覆核決定"),),
    "UC-16.exception": (("click", "向 PSP 送出已核准退款"),),
    "UC-16.return": (("click", "開啟退款異常列"), ("click", "查詢原始結果"), ("select", "交接原因"), ("click", "開啟人工核對")),
    "UC-21.return": (("click", "檢視交接後之退款原件"), ("click", "展開查詢與交接紀錄")),
    "UC-16.recovered": (("click", "重查原退款調帳分錄"),),
    "F15": (("fill", "原付款 ID", "{payment_id}"), ("click", "查詢原付款"), ("click", "依原收入認列試算退款")),
    "X8": (
        ("click", "開啟待查原退款列", "{pending_refund_id}"), ("click", "同鍵查詢原始結果", "{pending_refund_id}"),
        ("click", "重查原退款調帳影響", "{confirmed_refund_id}"),
    ),
    "UC-18.entry": (("click", "開啟素材", "{material_id}"),),
    "UC-18.return": (
        ("click", "開啟素材", "{material_id}"), ("click", "退回補正"), ("click", "開啟素材", "{material_id}"),
        ("click", "建立補正版"), ("click", "送審 v2"),
    ),
    "UC-18.exception": (("click", "開啟素材", "{material_id}"),),
    "UC-18.normal": (
        ("click", "開啟素材", "{material_id}"), ("click", "核准 v2"), ("click", "開啟素材", "{material_id}"),
        ("click", "記錄合成使用"),
    ),
    "UC-18.recovered": (
        ("click", "開啟素材", "{material_id}"), ("click", "重送相同使用證據"), ("click", "開啟素材", "{material_id}"),
        ("click", "查回原始合成使用回執"),
    ),
    "UC-20.entry": (
        ("click", "稽核計畫與改善"), ("click", "選取稽核計畫"), ("click", "展開範圍內樣本", "{sample_id}"),
        ("click", "唯讀查看樣本原始證據", "{sample_id}"),
    ),
    "UC-20.normal": (
        ("click", "稽核計畫與改善"), ("click", "選取稽核計畫"), ("click", "展開樣本"), ("click", "唯讀查看原始證據"),
        ("click", "新增底稿"), ("click", "指派分級缺失"),
    ),
    "UC-20.exception": (("click", "展開我的缺失改善"), ("click", "提交改善證據")),
    "UC-20.return": (
        ("click", "稽核計畫與改善"), ("click", "開啟稽核計畫進行獨立複查"), ("click", "展開待複查缺失"),
        ("click", "退回缺失改善"),
    ),
    "UC-20.recovered": (
        ("click", "展開退回缺失補正"), ("click", "重新提送補正"), ("click", "稽核計畫與改善"), ("click", "展開複查補正後缺失"),
        ("click", "確認獨立結案"), ("click", "稽核計畫與改善"), ("click", "留存董事會報告"),
    ),
    "F18": (
        ("click", "稽核計畫與改善"), ("click", "選取稽核計畫"), ("click", "唯讀查看原始證據", "{sample_id}"),
        ("click", "稽核計畫與改善"), ("click", "獨立複查同一計畫"), ("click", "展開已結案缺失核對異人複查", "{finding_id}"),
    ),
    "UC-19.entry": (("select", "選擇人員", "{staff_id}"), ("click", "展開已核准資格登錄", "{qualification_change_id}")),
    "UC-19.normal": (("click", "展開提出人員異動或申報"), ("click", "送出個人交易申報")),
    "UC-19.exception": (
        ("select", "選擇人員", "{staff_id}"), ("click", "展開待公司核定項目"),
        ("click", "展開本人申報核對核准權限", "{change_id}"),
    ),
    "UC-19.return": (
        ("click", "迴避此件", "{report_version_id}"), ("click", "改派", "{report_version_id} → {reassigned_staff_id}"),
    ),
    "UC-19.recovered": (
        ("select", "選擇人員", "{staff_id}"), ("click", "展開待覆核異動"), ("click", "獨立核准異動"),
        ("select", "選擇人員", "{staff_id}"),
    ),
    "F19": (
        ("select", "選擇人員", "{staff_id}"), ("click", "展開已核准資格登錄期間", "{qualification_change_id}"),
        ("click", "展開已核准交易申報", "{change_id}"),
    ),
    "UC-17.entry": (("fill", "第三人付款的原付款 ID", "{payment_id}"), ("click", "轉介原付款"), ("click", "搜尋受限案件")),
    "UC-17.normal": (("click", "送出調查作業"), ("click", "展開受限證據引用")),
    "UC-17.exception": (("click", "返回中性狀態檢核佇列"),),
    "UC-17.return": (("click", "移交主管"), ("click", "退回補正")),
    "UC-17.recovered": (("click", "核定解除"),),
    "F16": (("click", "依轉介付款搜尋受限案件", "{referred_payment_id}"), ("click", "匯出中性狀態")),
    "flow-control": (
        ("click", "查詢原付款鏈", "{payment_id}"), ("click", "查詢退款與原獎金批次", "{refund_id}"),
        ("click", "搜尋受限 AML 案件", "{referred_payment_id}"), ("click", "稽核計畫與改善"),
        ("click", "選取稽核計畫與封包", "{audit_plan_id}"), ("click", "稽核計畫與改善"),
        ("click", "獨立複核員選取稽核封包", "{audit_plan_id}"),
    ),
    "X9": (
        ("fill", "案件、申請或原付款 ID", "{payment_id}"), ("click", "搜尋受限案件"),
        ("click", "AML 專責開啟受限案件", "{aml_case_id}"),
    ),
    "X10": (
        ("click", "切換 S01 來源規則"), ("click", "展開建立下一版草稿"), ("click", "儲存 v2 草稿"), ("click", "模擬 v2 規則"),
        ("click", "異人核准 v2 生效排程"), ("select", "篩選規則版本", "1"), ("goto|reload", "行銷檢視 S01 績效", "/crm/funnel"),
    ),
    "flow-private": (
        ("click", "開啟親帶契約詳情"), ("click", "主管開啟親帶契約詳情"), ("click", "會員乙開啟親帶契約詳情"),
        ("click", "展開授權履歷"), ("click", "展開回報歷史"),
    ),
    "X2": (("click", "撤回這筆授權"), ("click", "確認撤回資料授權")),
    "F17": (("click", "制度版本"),),
    "X6": (
        ("click", "查詢分析師簽章原筆與安全恢復"), ("keyboard", "展開原筆簽章列"), ("keyboard", "返回佇列"),
        ("keyboard", "重新展開原筆簽章列"), ("click", "查詢原始結果"), ("click", "查看Unknown 未解時間來源"),
    ),
}
# An item that reads or continues the records written by an earlier item in the same run (same map as operations.mjs).
PREREQUISITES: dict[str, tuple[str, ...]] = {
    "UC-16.normal": ("UC-16.entry",), "UC-16.exception": ("UC-16.normal",), "UC-16.return": ("UC-16.exception",),
    "UC-21.return": ("UC-16.return",), "F15": ("UC-16.normal",),
    "UC-17.normal": ("UC-17.entry",), "UC-17.exception": ("UC-17.normal",), "UC-17.return": ("UC-17.exception",),
    "UC-17.recovered": ("UC-17.return",), "F16": ("UC-17.recovered",), "X9": ("UC-17.recovered",),
    "UC-18.return": ("UC-18.entry",), "UC-18.exception": ("UC-18.return",), "UC-18.normal": ("UC-18.exception",),
    "UC-18.recovered": ("UC-18.normal",), "F17": ("UC-18.recovered",),
    "UC-19.normal": ("UC-19.entry",), "UC-19.exception": ("UC-19.normal",), "UC-19.return": ("UC-19.exception",),
    "UC-19.recovered": ("UC-19.normal",),
    "F19": ("UC-19.entry", "UC-19.exception", "UC-19.return", "UC-19.recovered"),
    "UC-20.normal": ("UC-20.entry",), "UC-20.exception": ("UC-20.normal",), "UC-20.return": ("UC-20.exception",),
    "UC-20.recovered": ("UC-20.return",), "F18": ("UC-20.recovered",),
    "flow-control": ("UC-17.recovered", "UC-18.recovered", "UC-20.recovered"),
}
BLOCKED_REASON_PREFIX = "前置案例未通過："


def _validate_ui_steps(item_id: str, item: dict[str, object], *, match_details: bool = True) -> None:
    """Require the item's own operations on its own records, in order. A step count proves nothing."""
    ids = item["original_ids"]
    recorded = iter(item["ui_interactions"])
    for kind, target, *detail in UI_STEPS.get(item_id, ()):
        allowed_kinds = tuple(kind.split("|"))
        wanted = target.format_map(ids)
        value = detail[0].format_map(ids) if detail and match_details else None
        require(
            any(step["type"] in allowed_kinds and step["target"] == wanted and (value is None or str(step.get("detail")) == value)
                for step in recorded),
            f"{item_id}: missing required UI step {kind} {wanted!r}" + (f" on {value!r}" if value else ""),
        )


def categorize_id(item_id: str) -> str:
    if item_id.startswith("KPI-"):
        return "kpi"
    if re.fullmatch(r"UC-(?:0[1-9]|1[0-4])\.(?:entry|normal|exception|return|recovered)", item_id):
        return "uc01-uc14"
    if re.fullmatch(r"UC-(?:1[5-9]|2[01])\.(?:entry|normal|exception|return|recovered)", item_id):
        return "uc15-uc21"
    if re.fullmatch(r"F(?:0[1-9]|1[0-9]|2[01])", item_id):
        return "screens"
    if item_id.startswith("flow-"):
        return "flows"
    if re.fullmatch(r"X(?:[1-9]|10)", item_id):
        return "cross"
    if item_id in ("keyboard", "forms", "handoff", "receipts", "midnight"):
        return "interactions"
    if re.fullmatch(r"UC-(?:0[1-9]|1[0-9]|2[01])\.nav-(?:index|0[1-9]|10)", item_id):
        return "prototype"
    return "unknown"


def _check_screenshot_ref(
    ref: object,
    label: str,
    images: dict[str, str],
    folder: Path | None,
    seen_images: dict[str, str],
    item_id: str,
) -> str:
    require(isinstance(ref, dict) and set(ref) == {"file", "sha256"}, f"invalid screenshot ref: {label}")
    name = ref["file"]
    digest = ref["sha256"]
    require(isinstance(name, str) and SAFE_IMAGE_NAME.fullmatch(name), f"unsafe screenshot name: {label}")
    require(isinstance(digest, str) and HEX64.fullmatch(digest), f"invalid screenshot sha256: {label}")
    require(name in images, f"screenshot missing from images map: {name}")
    require(images[name] == digest, f"screenshot digest mismatch in images map: {name}")
    owner = seen_images.get(name)
    require(owner is None or owner == item_id, f"screenshot reused across items (mixed run): {name} ({owner}, {item_id})")
    seen_images[name] = item_id
    if folder is not None:
        png = check_regular_file(folder / name, name)
        require(sha256_hex(png) == digest, f"screenshot file sha256 mismatch: {name}")
    return name


def _validate_visible_fields(item_id: str, ids: dict, assertions: list, *, allow_missing: bool = False, allow_legacy_710: bool = False) -> None:
    """Check the observed column and complete value independently of passed/expected.

    A handoff may leave a sample missing, but only as an explicit null with its own screen readback.
    """
    def field(check):
        rows = [a for a in assertions if a["kind"] == "dom" and a["check"] == check]
        require(len(rows) == 1, f"{item_id}: missing or ambiguous {check}")
        return rows[0]["expected"], rows[0]["actual"]

    def exact(check):
        expected, actual = field(check)
        require(expected == actual and isinstance(actual, str), f"{item_id}: expected exact {check}")
        return actual

    def counts(value, denominator):
        match = re.fullmatch(r"([0-9]+)／([0-9]+)(?:・樣本不足（至少 ([0-9]+)）)?", value)
        require(bool(match and match[2] == str(denominator) and int(match[1]) >= denominator
                     and (match[3] is None or int(match[3]) > int(match[1]))),
                f"{item_id}: wrong sample or denominator")

    if item_id == "UC-15.normal":
        names = ("uc15_gross_36000", "uc15_fee_720", "uc15_net_35280")
        amounts = ("36000 TWD", "720 TWD", "35280 TWD")
        values = [field(name) for name in names]
        if values == [(amount, amount) for amount in amounts]:
            return
        # The original R3 runner recorded the same normalized page three times.
        # Accept only a single complete, labelled settlement on that same page.
        page = values[0][1]
        label = "清算總額／費用／淨額 "
        triple = label + " ／ ".join(amounts)
        require(isinstance(page, str) and page.count(label) == 1
                and re.search(r"(?:^| )" + re.escape(triple) + r" 清算附件及 SHA-256 ", page)
                and values == [("includes " + amount.split()[0], page) for amount in amounts],
                "UC-15.normal: expected one ordered TWD gross, fee and net settlement")
    elif item_id == "X10":
        def _require_unique_uuids(val: object, label: str, min_len: int = 1) -> list[str]:
            require(
                isinstance(val, list) and len(val) >= min_len
                and all(isinstance(v, str) and UUID_RE.fullmatch(v) for v in val)
                and len(set(val)) == len(val),
                f"X10: {label} must be >= {min_len} unique UUIDs",
            )
            return val  # type: ignore[return-value]

        if "sales_s01" in ids:
            _require_unique_uuids(ids["sales_s01"], "sales_s01")
        pair = []
        for version, key in (("v1", "baseline_rule_version"), ("v2", "rule_version")):
            if allow_missing and version == "v2":
                require(ids["v2_mature_denominator"] is None and field("x10_v2_cohort_count") == (0, 0),
                        "X10: the missing v2 sample needs a null denominator and an empty v2 panel")
                require(ids.get("v2_mature_opportunity_ids") is None,
                        "X10: not_run v2 must not carry v2_mature_opportunity_ids")
                require(not any(a["check"] in ("x10_v2_mature_denominator_visible", "x10_data_dual_mature_denominators") for a in assertions),
                        "X10: not_run v2 must not claim v2 mature denominator assertions")
                return
            value = exact(f"x10_{version}_mature_denominator_visible")
            rule = str(ids[key]).removeprefix("v")
            match = re.fullmatch(r"(.+)・v([0-9]+)・(.+?) · (.+)", value)
            require(match and match[2] == rule, f"X10: wrong {version} cohort heading")
            counts(match[4], ids[version + "_mature_denominator"])
            pair.append((match[1], match[3], rule))
        require(pair[0][:2] == pair[1][:2] and pair[0][2] == "1" and pair[1][2] != "1",
                "X10: mismatched comparison pair")
        if not allow_missing:
            require(not any(a["check"] == "x10_v2_cohort_count" for a in assertions),
                    "X10: passed item must not carry x10_v2_cohort_count=0")
            dual = [a for a in assertions if a.get("kind") == "data" and a["check"] == "x10_data_dual_mature_denominators"]
            expected_min = min(ids["v1_mature_denominator"], ids["v2_mature_denominator"])
            require(len(dual) == 1 and dual[0]["expected"] == ">= 1" and dual[0]["actual"] == expected_min,
                    "X10: passed item requires matching x10_data_dual_mature_denominators assertion")
            funnel_page = str(field("x10_funnel_v1")[1])
            for ver_idx, ver_tag in ((0, "v1"), (1, "v2")):
                offer_val, month_val, _ = pair[ver_idx]
                require(f"{offer_val}・{ver_tag}・{month_val}" in funnel_page,
                        f"X10: x10_funnel_v1 is missing {ver_tag} cohort heading {offer_val}・{ver_tag}・{month_val}")
            _require_unique_uuids(ids.get("v1_mature_opportunity_ids"), "v1_mature_opportunity_ids", ids["v1_mature_denominator"]) if not allow_legacy_710 else None
            _require_unique_uuids(ids.get("v2_mature_opportunity_ids"), "v2_mature_opportunity_ids", ids["v2_mature_denominator"]) if not allow_legacy_710 else None
    elif item_id == "flow-sales":
        if "sales_s01" in ids:
            s01 = ids["sales_s01"]
            require(
                isinstance(s01, list) and len(s01) > 0
                and all(isinstance(v, str) and UUID_RE.fullmatch(v) for v in s01)
                and len(set(s01)) == len(s01),
                "flow-sales: sales_s01 must contain unique UUIDs",
            )
        counts(exact("sales_mature_cohort_visible"), ids["mature_cohort_denominator"])
        funnel_text = None
        if not allow_missing and not allow_legacy_710:
            funnel_rows = [a for a in assertions if a.get("kind") == "dom" and a.get("check") == "funnel_screening_visible"]
            if len(funnel_rows) == 1 and isinstance(funnel_rows[0].get("actual"), str):
                funnel_text = funnel_rows[0]["actual"]
        for key in ("upgrade", "renewal"):
            if allow_missing and ids[key + "_denominator"] is None:
                field(f"sales_{key}_denominator_missing")
                require(not any(a["check"] == f"sales_{key}_denominator_visible" for a in assertions),
                        f"flow-sales: cannot have both missing and visible {key} denominator")
                continue
            require(not any(a["check"] == f"sales_{key}_denominator_missing" for a in assertions),
                    f"flow-sales: cannot retain sales_{key}_denominator_missing alongside value")
            value = exact(f"sales_{key}_denominator_visible")
            den_int = ids[key + "_denominator"]
            require(type(den_int) is int and den_int > 0, f"flow-sales: {key}_denominator must be a positive integer")
            denominator = format(den_int, ",")
            group = ids.get(key + "_group")
            if group:
                pattern = re.escape(str(group)) + r" · [^·]+ · 分母 " + denominator
            else:
                label = _check_non_empty_str(ids.get(key + "_label"), key + "_label")
                pattern = "分母：" + re.escape(label) + " " + denominator + r" · 觀測 [0-9]+ · 待結果 [0-9]+"
                if funnel_text is not None:
                    require(
                        f"分母：{label} —" not in funnel_text and f"分母：{label} 0" not in funnel_text,
                        f"flow-sales: funnel_screening_visible contradicts positive {key}_denominator for {label!r}",
                    )
            require(re.fullmatch(pattern, value), f"flow-sales: wrong {key} denominator field")
        contribution = ids["service_contribution"]
        if allow_missing and contribution is None:
            require(exact("sales_contribution_missing") == "—" and ids["economics_state"] != "complete",
                    "flow-sales: missing contribution must read — while economics are incomplete")
            require(not any(a["check"] == "sales_contribution_visible" for a in assertions),
                    "flow-sales: cannot have both missing and visible contribution")
            return
        require(ids.get("economics_state") == "complete",
                f"flow-sales: passed item requires economics_state=='complete', got {ids.get('economics_state')!r}")
        require(not any(a["check"] == "sales_contribution_missing" for a in assertions),
                "flow-sales: passed item must not retain sales_contribution_missing")
        require(type(contribution) in (int, float), "flow-sales: invalid contribution")
        try:
            rounded = Decimal(str(contribution)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        except InvalidOperation as error:
            raise ValueError("flow-sales: invalid contribution") from error
        formatted_contrib = format(rounded, ",f").rstrip("0").rstrip(".")
        require(rounded.is_finite() and exact("sales_contribution_visible") == formatted_contrib,
                "flow-sales: wrong contribution")
        if not allow_missing and not allow_legacy_710:
            econ_text = str(field("sales_economics_visible")[1])
            require("服務貢獻 —" not in econ_text and f"服務貢獻 {formatted_contrib}" in econ_text,
                    "flow-sales: sales_economics_visible does not match complete service contribution")
            rev, cost = ids.get("recognized_revenue"), ids.get("total_cost")
            require(
                type(rev) in (int, float) and type(cost) in (int, float)
                and Decimal(str(rev)).is_finite() and Decimal(str(cost)).is_finite()
                and abs((Decimal(str(rev)) - Decimal(str(cost))) - Decimal(str(contribution))) <= Decimal("0.02"),
                "flow-sales: recognized_revenue - total_cost must match service_contribution",
            )
            m_ids = ids.get("mature_opportunity_ids")
            require(
                isinstance(m_ids, list) and len(m_ids) >= ids["mature_cohort_denominator"]
                and all(isinstance(v, str) and UUID_RE.fullmatch(v) for v in m_ids)
                and len(set(m_ids)) == len(m_ids),
                "flow-sales: mature_opportunity_ids must contain unique UUIDs",
            )
    elif item_id == "flow-control":
        run, entry = ids["commission_run_id"], ids["commission_entry_id"]
        recipient, code = ids["commission_recipient_id"], ids["reversal_currency"]
        require(all(isinstance(v, str) and re.fullmatch(r"\S+", v) for v in (run, entry, recipient, code))
                and re.fullmatch("[A-Z]{3}", code), "flow-control: missing commission identity or currency")
        row = run + " " + entry
        require(field("flow_control_commission_reversal_visible") == ("includes " + entry, row)
                and field("flow_control_commission_run_visible") == ("includes " + run, row)
                and exact("flow_control_commission_recipient_visible") == recipient,
                "flow-control: original commission identity mismatch")
        value = str(ids["reversal_amount"])
        require(re.fullmatch(r"-[0-9]+(?:[.][0-9]+)?", value) and Decimal(value) < 0,
                "flow-control: expected negative reversal")
        amount = exact("flow_control_commission_reversal_amount_visible")
        prefix = re.escape(str(ids["adjustment_id"])) + r" · approved · "
        match = re.fullmatch(prefix + r"(-[0-9]+(?:[.][0-9]+)?) " + code, amount)
        require(match and Decimal(match[1]) == Decimal(value), "flow-control: missing matching approved adjustment")
        _validate_commission_reversals(ids, assertions)


COMMISSION_ROW_RE = re.compile(
    r"([0-9a-f-]{36}) ([0-9a-f-]{36}) ([0-9a-f-]{36}|—) (-?[0-9]+(?:\.[0-9]+)?) ([A-Z]{3}) ([0-9a-f-]{36} · \w+ · -?[0-9.]+ [A-Z]{3}|—)"
)


def _validate_commission_reversals(ids: dict, assertions: list) -> None:
    """Every commission row of the refund must be reversed, on the commission page and on the refund page."""
    reversals = ids["commission_reversals"]
    keys = ("run_id", "entry_id", "recipient_id", "adjustment_id", "amount", "currency")
    require(isinstance(reversals, list) and all(isinstance(r, dict) and set(r) == set(keys) for r in reversals),
            "flow-control: invalid commission reversals")
    require(
        len({r["entry_id"] for r in reversals}) == len({r["adjustment_id"] for r in reversals}) == len(reversals) >= 1
        and all(re.fullmatch(r"-[0-9]+(?:\.[0-9]+)?", str(r["amount"])) and Decimal(r["amount"]) < 0 for r in reversals),
        "flow-control: every reversal needs its own entry, adjustment and negative amount",
    )
    assigned = [r for r in reversals if r["recipient_id"] is not None]
    require(
        bool(assigned) and [assigned[0][key] for key in keys] == [
            ids["commission_run_id"], ids["commission_entry_id"], ids["commission_recipient_id"],
            ids["adjustment_id"], ids["reversal_amount"], ids["reversal_currency"],
        ],
        "flow-control: the first reversal must be the bound commission entry",
    )
    shown = {a["check"]: str(a["actual"]) for a in assertions if a["kind"] == "dom"}
    expected = {
        (r["run_id"], r["entry_id"], r["recipient_id"] or "—", r["amount"], r["currency"],
         f"{r['adjustment_id']} · approved · {r['amount']} {r['currency']}")
        for r in reversals
    }
    for check in ("flow_control_commission_trace", "flow_control_refund"):
        rows = COMMISSION_ROW_RE.findall(shown[check])
        require(
            {row for row in rows if Decimal(row[3]) != 0} == expected and len(rows) == len(set(rows)),
            f"flow-control: {check} commission rows {rows!r} do not match the approved reversals",
        )
    rows = [a["actual"] for a in assertions if a["check"] == "flow_control_commission_row_count"]
    require(rows == [len(COMMISSION_ROW_RE.findall(shown["flow_control_commission_trace"]))],
            "flow-control: commission row count does not match the trace")
    for n, r in enumerate(assigned, 1):
        suffix = "" if n == 1 else f"_{n}"
        row = f"{r['run_id']} {r['entry_id']}"
        for check, value in (
            ("reversal", row), ("run", row), ("recipient", r["recipient_id"]),
            ("reversal_amount", f"{r['adjustment_id']} · approved · {r['amount']} {r['currency']}"),
        ):
            name = f"flow_control_commission_{check}_visible{suffix}"
            require(shown.get(name) == value, f"flow-control: {name} must read {value!r}, got {shown.get(name)!r}")


def _validate_x10_dual_control(
    original_ids: dict[str, object],
    http_responses: list[dict[str, object]],
    assertions: list[dict[str, object]],
) -> None:
    baseline = str(original_ids.get("baseline_rule_version", ""))
    rule_ver_raw = str(original_ids.get("rule_version", ""))
    require(baseline == "v1", f"X10: baseline_rule_version must be 'v1', got {baseline!r}")
    match = re.fullmatch(r"v(2)", rule_ver_raw)
    require(match is not None, f"X10: rule_version must be v2+, got {rule_ver_raw!r}")
    target_num = int(match.group(1))

    posts: list[tuple[int, str, int, str]] = []
    for idx, resp in enumerate(http_responses):
        if resp["method"] != "POST" or resp["path"] != "/api/v1/crm/sources/S01/rules":
            continue
        if resp["status"] not in (200, 201):
            continue
        if_match_val = resp.get("if_match")
        if not isinstance(if_match_val, str) or VALID_IF_MATCH_RE.fullmatch(if_match_val) is None:
            continue
        body = resp.get("request_body")
        role = resp.get("role")
        if not isinstance(body, dict) or not isinstance(role, str):
            continue
        action = body.get("action")
        number = body.get("number")
        if action in ("draft", "simulate", "approve") and type(number) is int:
            posts.append((idx, str(action), number, role))

    draft = next((p for p in posts if p[1] == "draft" and p[2] == target_num and p[3] == "sales-supervisor"), None)
    require(draft is not None, f"X10: missing sales-supervisor draft POST for v{target_num}")
    sim = next((p for p in posts if p[1] == "simulate" and p[2] == target_num and p[3] == "sales-supervisor" and p[0] > draft[0]), None)
    require(sim is not None, f"X10: missing ordered sales-supervisor simulate POST for v{target_num}")
    approve = next((p for p in posts if p[1] == "approve" and p[2] == target_num and p[3] == "sales-supervisor-2" and p[0] > sim[0]), None)
    require(approve is not None, f"X10: missing ordered sales-supervisor-2 approve POST for v{target_num}")
    require(draft[3] != approve[3], "X10: approver role must differ from maker role")

    approved_dom = [a for a in assertions if a["kind"] == "dom" and a["check"] == "x10_v2_approved_visible"]
    require(len(approved_dom) == 1, "X10: missing or ambiguous x10_v2_approved_visible DOM assertion")
    expected_tok = f"v{target_num}"
    actual_txt = str(approved_dom[0]["actual"])
    require(
        approved_dom[0]["expected"] == f"{expected_tok} · 已核准 or {expected_tok} · 生效中"
        and actual_txt in (f"{expected_tok} · 已核准", f"{expected_tok} · 生效中"),
        f"X10: x10_v2_approved_visible must verify exact {expected_tok!r} and approved/active status, got {approved_dom[0]!r}",
    )


def _validate_stateful_writes(
    item_id: str,
    original_ids: dict[str, object],
    http_responses: list[dict[str, object]],
    contract: dict[str, object],
) -> None:
    """Enforce ordered HTTP writes, exact same-object If-Match increments, and body bindings."""
    # One observation per step, in scenario order. Incidental reads may
    # interleave, but every write must be accounted for exactly once.
    rules = list(contract["required_http"])
    if item_id == "forms":
        selections = [r for r in http_responses if r["method"] == "POST"
                      and r["path"] == "/api/v1/member/portfolio-matching/selection"]
        require(len(selections) <= 2, "forms: extra selections")
        for i, action in enumerate(("resume", "select")[-len(selections):] if selections else ()):
            key = "matching_version" if i == 0 else "resumed_version"
            if i:
                require(type(original_ids.get(key)) is int and original_ids[key] == original_ids["matching_version"] + 1,
                        "forms: invalid resume version")
            rules.insert(i, _rule("POST", r"^/api/v1/member/portfolio-matching/selection$", (200,),
                                  role="member-a", if_match_from_id_key=key, body_fields={"action": action}))
    steps = _validate_ordered_http_sequence(item_id, http_responses, original_ids, rules)
    writes = [h for h in http_responses if h["method"] in WRITE_METHODS]
    require(writes == [h for h in steps if h["method"] in WRITE_METHODS],
            f"{item_id}: unexpected or duplicate write")

    def require_inc(before_key: str, after_key: str) -> None:
        b = original_ids.get(before_key)
        a = original_ids.get(after_key)
        require(
            type(b) is int and type(a) is int and a == b + 1,
            f"{item_id}: expected {after_key} ({a!r}) == {before_key} ({b!r}) + 1",
        )

    if item_id == "UC-19.exception":
        # The two independent GETs on the signer page can complete in either order.
        require(any(row["role"] == "analyst-signer" and row["method"] == "GET"
                    and row["path"] == "/api/v1/people/work-items" and row["status"] == 200
                    for row in http_responses if row.get("role")), "UC-19.exception: missing signer work list")
    if item_id in {"UC-18.normal", "UC-18.recovered"}:
        for key in ("creator_id", "reviewer_id", "use_id"):
            require(UUID_RE.fullmatch(str(original_ids[key])) is not None, f"{item_id}: invalid {key}")
        require(original_ids["creator_id"] != original_ids["reviewer_id"], f"{item_id}: self approval")
        require(HEX64.fullmatch(str(original_ids["approved_revision_sha256"])) is not None, f"{item_id}: invalid approved digest")
    if item_id == "F01":
        require_inc("draft_version", "returned_version")
        require_inc("before_version", "complaint_version")
    elif item_id in ("F02", "F04"):
        actions = [action for action, _ in CATALOG_REVIEWS] if item_id == "F02" else ["reopen", "supplement", "assign_research"]
        versions = [a + "_version" for a in actions] + ["version"]
        for a, b in zip(versions, versions[1:]):
            require_inc(a, b)
    elif item_id == "X2":
        require_inc("before_version", "workspace_version")
    elif item_id == "F06":
        require_inc("before_version", "opportunity_version")
    elif item_id == "F05":
        require_inc("review_version", "professional_version")
    elif item_id == "X10":
        require_inc("draft_revision", "simulated_revision")
        require(original_ids["rule_version"] == "v2", "X10: expected rule v2")
    elif item_id == "F15":
        allocations = steps[1]["request_body"].get("allocations")
        require(isinstance(allocations, list) and len(allocations) == 1 and isinstance(allocations[0], dict)
                and allocations[0].get("invoice_line_ref") == original_ids["invoice_line_id"]
                and allocations[0].get("recognition_id") == original_ids["recognition_id"]
                and allocations[0].get("earned_reversal_amount") == {"amount": "100", "currency": "TWD"},
                "F15: incorrect original payment allocation")
    elif item_id == "forms":
        previews = [row["request_body"] for row in http_responses if row["path"] == "/api/v1/finance/refunds/preview"]
        require(len(previews) == 2, "forms: expected rejected and corrected preview")
        invalid, valid = previews
        allocations = invalid.get("allocations")
        require(isinstance(allocations, list) and len(allocations) == 1 and isinstance(allocations[0], dict),
                "forms: expected one refund allocation")
        line = allocations[0]
        require(invalid.get("original_payment_id") == original_ids["payment_id"]
                and line.get("invoice_line_ref") == original_ids["invoice_line_id"]
                and "recognition_id" in line and line["recognition_id"] is None
                and line.get("earned_reversal_amount") == {"amount": "100", "currency": "TWD"}
                and valid == {**invalid, "allocations": [{**line, "recognition_id": original_ids["recognition_id"]}]},
                "forms: correct only the missing recognition on the same payment and amount")
    elif item_id == "UC-16.normal":
        require_inc("before_version", "refund_version")
    elif item_id == "UC-16.exception":
        # Product 7253c900 finance_control/service.py:1319,1349. This specific
        # approved -> submitted -> reconciliation_required scenario has one
        # HTTP execution and two commits. Replays and webhook races are distinct.
        require(len(writes) == 1, "UC-16.exception: exactly one execution required")
        require(writes[0]["request_body"].get("provider_idempotency_key") == "refund:" + str(original_ids["refund_id"]),
                "UC-16.exception: wrong provider key")
        b = original_ids.get("before_version")
        a = original_ids.get("refund_version")
        require(
            type(b) is int and type(a) is int and a == b + 2,
            f"UC-16.exception: expected refund_version ({a!r}) == before_version ({b!r}) + 2",
        )
    elif item_id == "UC-16.return":
        require_inc("before_version", "after_query_version")
        require_inc("after_query_version", "recovery_version")
    elif item_id == "UC-17.normal":
        require_inc("before_version", "aml_version")
    elif item_id in ("UC-17.return", "UC-17.recovered"):
        require_inc("before_version", "after_escalate_version")
        require_inc("after_escalate_version", "case_version")
    elif item_id == "UC-18.return":
        require_inc("before_version", "after_return_version")
        require_inc("after_return_version", "after_revise_version")
        require_inc("after_revise_version", "material_version")
        require(original_ids["revised_revision"] == 2, "UC-18.return: expected revision 2")
        rev_sha = str(original_ids.get("revised_revision_sha256", ""))
        require(HEX64.fullmatch(rev_sha) is not None, "UC-18.return: revised_revision_sha256 must be 64-hex")
        require(rev_sha != str(original_ids.get("returned_sha256", "")), "UC-18.return: revised_revision_sha256 must differ from returned_sha256")
    elif item_id == "UC-18.normal":
        require_inc("before_version", "after_approve_version")
        require_inc("after_approve_version", "material_version")
        require(original_ids["approved_revision"] == 2, "UC-18.normal: expected revision 2")
        app_sha = str(original_ids.get("approved_revision_sha256", ""))
        require(HEX64.fullmatch(app_sha) is not None, "UC-18.normal: approved_revision_sha256 must be 64-hex")
    elif item_id == "UC-19.normal":
        require_inc("before_staff_revision", "people_version")
        for response, key in ((steps[0], "before_staff_revision"), (steps[-1], "people_version")):
            require(response.get("staff_etag") == f'"{original_ids[key]}"', f"UC-19.normal: wrong {key} read")
        require(UUID_RE.fullmatch(str(original_ids["evidence_id"])) is not None, "UC-19.normal: invalid evidence_id")
    elif item_id == "UC-19.return":
        require_inc("before_work_version", "recuse_revision")
        require_inc("recuse_revision", "work_version")
        require(
            original_ids["original_assignee_id"] != original_ids["reassigned_staff_id"],
            "UC-19.return: work must move to a different person than the original assignee",
        )
        rec_ev = str(original_ids.get("recuse_evidence_id") or "")
        asg_ev = str(original_ids.get("assign_evidence_id") or "")
        require(UUID_RE.fullmatch(rec_ev) is not None, f"UC-19.return: invalid recuse_evidence_id {rec_ev!r}")
        require(UUID_RE.fullmatch(asg_ev) is not None, f"UC-19.return: invalid assign_evidence_id {asg_ev!r}")
        action_posts = [
            (idx, r) for idx, r in enumerate(http_responses)
            if r.get("method") == "POST"
            and r.get("path") == f"/api/v1/people/work-items/{original_ids['report_version_id']}/actions"
            and r.get("status") == 200
        ]
        require(len(action_posts) == 2, f"UC-19.return: expected exactly 2 action POSTs, got {len(action_posts)}")
        rec_body = action_posts[0][1].get("request_body") or {}
        asg_body = action_posts[1][1].get("request_body") or {}
        require(
            isinstance(rec_body, dict) and rec_body.get("evidence_id") == rec_ev,
            "UC-19.return: recuse POST request_body missing matching UUID evidence_id",
        )
        require(
            isinstance(asg_body, dict) and asg_body.get("evidence_id") == asg_ev,
            "UC-19.return: assign POST request_body missing matching UUID evidence_id",
        )
        assign_idx = action_posts[1][0]
        orig_recheck = [
            r for r in http_responses[assign_idx + 1:]
            if r.get("method") == "GET"
            and r.get("path") == "/api/v1/people/work-items"
            and r.get("status") == 200
            and r.get("role") == "analyst-signer"
        ]
        require(
            len(orig_recheck) >= 1,
            "UC-19.return: missing post-reassignment GET /api/v1/people/work-items readback by original assignee analyst-signer",
        )
    elif item_id == "UC-19.recovered":
        # Each approval advances the staff and trade declaration independently.
        require(sum(row.get("method") == "POST" for row in http_responses) == 1,
                "UC-19.recovered: exactly one approval required")
        require_inc("before_staff_revision", "people_version")
        require_inc("before_change_revision", "change_version")
    elif item_id == "UC-20.normal":
        require_inc("before_version", "after_workpaper_version")
        require_inc("after_workpaper_version", "version")
    elif item_id in ("UC-20.exception", "UC-20.return"):
        require_inc("before_version", "version")
    elif item_id == "UC-20.recovered":
        require_inc("before_version", "after_remediation_version")
        require_inc("after_remediation_version", "after_review_version")
        require_inc("after_review_version", "version")
    elif item_id in ("UC-21.exception", "UC-21.recovered"):
        require_inc("before_version", "recovery_version")
    elif item_id in ("keyboard", "F20"):
        require_inc("before_version", "after_query_version")
        require_inc("after_query_version", "recovery_version")
    elif item_id == "F14":
        require_inc("before_version", "after_note_version")
        require_inc("after_note_version", "case_version")
    elif item_id == "F10":
        require_inc("before_version", "application_version")
    elif item_id == "X5":
        require_inc("v1_revision", "returned_revision")
        require(
            original_ids.get("v1_version_id") != original_ids.get("v2_version_id"),
            "X5: v1_version_id and v2_version_id must be distinct",
        )
        require(
            original_ids.get("v1_version_number") == 1 and original_ids.get("v2_version_number") == 2,
            "X5: expected v1_version_number=1 and v2_version_number=2",
        )


EXACT_DOM_FIELDS = {
    "F17_policy_tbd": "公司核定 TBD · 對客顯示 關閉 · 服務啟用 關閉",
    "F17_dedicated_member_portfolio": "公司核定 已核定 · 對客顯示 已允許 · 服務啟用 已允許",
    "uc18_pending_status": "最新版 v2 · 待法遵覆核 · 目前可用版 無",
    "uc18_pending_scope": "活動／潛在客戶／活動現場 · 既有服務 · 來源 campaign:synthetic-ux18",
    "uc18_no_receipt": "尚無使用證據。",
    "uc18_use_scope": "活動／潛在客戶／活動現場 · campaign:synthetic-ux18 · NT$ 10.00 · 1／2",
    "F18_paper": "UX4 合成查核底稿",
    "x3_assessment_visible": "適合度詳情",
    "x3_assessment_conclusion": "不適合",
    "x3_no_match_empty_candidates": "無匹配",
    "F06_before": "未指派",
    "F14_timeline_internal_separated": "內部筆記：F14 內部處理筆記（不對客顯示）",
    "F14_inbound_visible": "F14 合成來訊摘要",
    "F20_query_receipt": "已查詢原筆，請核對供應商觀察與原業務狀態。",
    "F20_handoff_receipt": "已記錄交接給交付作業員。",
    "f21_denied_visible": "目前身分無權查看此資料。",
    "F08_trace_amounts": "36000 TWD ／ 720 TWD ／ 35280 TWD",
    "F09_capacity": "容量 10 個模型",
    "F09_sales_plan_visible": "1200.00 TWD／月",
    "x5_v1_returned_visible": "已記錄 v1 的退回修訂。",
    "x5_scope_pending_visible": "發布範圍待整合驗證，此版可編修及覆核。",
    "x5_current_version": "v2",
    "x5_freeze_label": "凍結此版本",
    "x6_version_denied": "無權限或版本不存在。",
    "uc15_unmatched_discrepancy": "unmatched_settlement · 0 TWD · 1200 TWD · open",
    "uc15_unmatched_source_state": "狀態 open · 覆核人 尚未覆核",
    "upgrade_effective": "已生效",
    "uc18_returned_state": "最新版 v1 · 退回補正 · 目前可用版 無",
    "uc18_v2_submitted": "最新版 v2 · 待法遵覆核 · 目前可用版 無",
    "uc20_finding_returned": "UX4 合成缺失項目 · 中 · 退回補正",
    "uc18_material_submitted": "最新版 v1 · 待法遵覆核 · 目前可用版 無",
    "F10_withdrawn_visible": "已放棄",
    "handoff_stale_version_412_visible": "案件已有更新，請核對新版本後再操作。",
    "uc15_contract_operator_reads_effective": "effective",
    "x4_original_effective": "effective",
    "x4_service": "RESEARCH_ACCESS", "x4_right": "active", "x4_not_terminated": "未終止",
    "F01_returned": "reject · human_reviewed", "F01_filter_preserved": "completed",
    "F02_visible": "模型 Portfolio Catalog", "F02_v1_risk": "中", "F02_v2_risk": "中",
    "F02_pending_research": "待研究核對", "F02_pending_compliance": "待法遵核准",
    "F02_approved": "已核准上架", "F02_paused": "已暫停", "F02_listing_pending_research": "尚未上架",
    "F02_listing_pending_compliance": "尚未上架", "F02_listing_approved": "v2", "F02_listing_paused": "尚未上架",
    "F04_history": "f04_assign_research", "F04_review": "開啟研究覆核案件",
    "F11_publication_state": "狀態：corrected",
    "F11_withdrawn_state": "狀態：withdrawn",
    "F12_withdraw": "撤回資料授權",
    **{"F13_" + key: label + "安全摘要" for key, label in CUSTOMER_TABS.items()},
    **{"F13_status_" + key: "來源狀態：available" for key in CUSTOMER_TABS},
    "x4_rejected_status": "拒絕",
    "uc16_approved_state": "已核准，待送出",
    "uc16_timeout_unknown": "外部結果未知，待查原單",
    "F10_error_preserved": "原契約 ID 請填寫有效的 UUID（8-4-4-4-12 碼），非升級申辦請留空。",
    "forms_format_error_preserved": "原契約 ID 請填寫有效的 UUID（8-4-4-4-12 碼），非升級申辦請留空。",
    "forms_corrected_preview_receipt": "退款 100 TWD",
    "F10_input_kept": "bad-contract",
    "uc21_handoff_role": "財務覆核員",
    "uc20_finding_owner": "責任人 財會改善責任人",
    "F10_total_amount": "2400.00 TWD",
    "F10_contract_effective": "已生效",
    "F15_confirmed_state": "外部成功，已調帳",
    "uc16_confirmed_state": "外部成功，已調帳",
    "uc20_finding_closed": "UX4 合成缺失項目 · 中 · 已結案",
    "uc18_entry_scope": "活動／潛在客戶／活動現場 · 既有服務 · 來源 campaign:synthetic-ux18",
    "F02_quarantined_state": "來源／績效隔離",
    "F02_pending_product": "待產品核對",
    "F02_listing_pending_product": "尚未上架",
    "F10_rejected_status": "拒絕",
    "F10_original_contract_effective": "effective",
    "F10_original_not_terminated": "未終止",
    "F21_unavailable_metric": "不可計算",
    "F21_unavailable_completeness": "不可計算",
    "uc21_unauthorized_role_denied": "沒有工作台權限",
}

MATCHING_REASON_LABELS: frozenset[str] = frozenset((
    "尚未評估",
    "來源已更新，請重新評估",
    "適合度尚未確認或缺少授權的屬性",
    "投資屬性已到期或資料不足",
    "適合度未通過，停止推薦",
    "型錄或固定方案來源暫不可用",
    "型錄存在衝突版本",
    "型錄未開放新訂閱",
    "風險資料不足或已到期",
    "市場受限制",
    "超出有效風險範圍",
    "固定方案或上架版本待確認",
    "尚未具備方案資格",
    "適合度尚未涵蓋該服務",
    "符合目前規則",
    "已有符合資格的既有模型組合",
    "請釐清缺件，補齊後重新評估",
    "目前沒有可推薦的組合",
))

FORBIDDEN_NEUTRAL_AML_MARKERS: tuple[str, ...] = (
    "疑似洗錢",
    "命中",
    "受限工作區",
    "AML/CFT 受限",
    "uc17_supervisor_return_info",
    "uc17_re_escalate",
)

KPI_DESTINATION_HEADINGS: frozenset[str] = frozenset((
    "通路交付",
    "財務對帳",
    "退款核決",
    "業務機會",
    "客服一案到底",
))

KPI_COMPLETENESS_LABELS: frozenset[str] = frozenset((
    "完整",
    "含未完成樣本",
    "不可計算",
    "依分層呈現",
))

KPI_SPECS: dict[str, dict[str, str | None]] = {
    "eligible_match_rate": {"title": "合資格匹配率", "source": "匹配完成評估", "denominator_label": "完成有效評估會員", "unit": "ratio", "destination": None},
    "recommendation_acceptance_rate": {"title": "推薦接受率", "source": "匹配建議與實際訂閱", "denominator_label": "有效推薦組合", "unit": "ratio", "destination": None},
    "signal_processing_time": {"title": "訊號處理時間", "source": "Decision Event／分析師確認或簽署", "denominator_label": "已處理事件", "unit": "minutes", "destination": None},
    "research_basis_completeness": {"title": "研究依據完整率", "source": "正式對客決策與研究版本", "denominator_label": "正式對客決策", "unit": "ratio", "destination": None},
    "valid_delivery_rate": {"title": "有效交付率", "source": "M08 受眾快照／M09 權益核對與交付回執", "denominator_label": "各發布應交付會員次數", "unit": "ratio", "destination": "通路交付"},
    "same_source_upgrade_rate": {"title": "同來源升級率", "source": "M10 已成熟來源指派", "denominator_label": "成熟有效指派", "unit": "ratio", "destination": None},
    "rule_conversion_rate": {"title": "規則整體成功率", "source": "M10 版本化有效候選", "denominator_label": "成熟有效候選", "unit": "ratio", "destination": None},
    "renewal_rate": {"title": "到期 cohort 續約率", "source": "M02 可續約契約／M10 已成立續約", "denominator_label": "到期且可續約客戶", "unit": "ratio", "destination": None},
    "automatic_reconciliation_rate": {"title": "對帳自動匹配率", "source": "M14 結算匯入匹配結果", "denominator_label": "已處理的待對帳交易", "unit": "ratio", "destination": "財務對帳"},
    "refund_completion_time": {"title": "退款完成時間", "source": "M14 退款請求／外部確認", "denominator_label": "有成功回執的退款", "unit": "minutes", "destination": "退款核決"},
    "service_cost_per_customer": {"title": "每戶服務成本", "source": "M13 履約／服務成本與期間有效服務戶", "denominator_label": "各服務鏈的同期有效服務戶", "unit": "TWD", "destination": "客服一案到底"},
    "audit_evidence_time": {"title": "查核取證時間", "source": "稽核範圍與證據包就緒紀錄", "denominator_label": "完成取證案件", "unit": "minutes", "destination": None},
    "unknown_resolution_time": {"title": "Unknown 未解時間", "source": "M07 簽署、M09 交付、M14 退款／原筆一致性核對", "denominator_label": "查明且完成核對案件", "unit": "minutes", "destination": None},
}


def _validate_kpi_dom_checks(
    item_id: str,
    metric_id: str,
    original_ids: dict[str, object],
    get_dom,
    get_dom_all,
    require_exact_str,
    *,
    is_f21: bool = False,
) -> None:
    spec = KPI_SPECS.get(metric_id)
    require(spec is not None, f"{item_id}: unknown KPI metric_id {metric_id!r}")
    assert spec is not None
    title = str(spec["title"])
    source = str(spec["source"])
    denom_label = str(spec["denominator_label"])
    unit = str(spec["unit"])
    pinned_dest = spec["destination"]

    require_exact_str("source version", f"{source} · {original_ids['source_version']}")

    drill_rows = get_dom_all("drill heading")
    drill_prefix = f"{title}來源紀錄"
    for drill_row in drill_rows:
        drill_val = str(drill_row["actual"])
        require(
            drill_row["expected"] == drill_val
            and (drill_val == drill_prefix or (drill_val.startswith(drill_prefix + " · ") and len(drill_val) > len(drill_prefix) + 3)),
            f"{item_id}: 'drill heading' must match {drill_prefix!r} (optionally ' · <group>'), got {drill_row!r}",
        )

    denom_row = get_dom("denominator")
    denom_val = str(denom_row["actual"])
    denom_re = re.compile(
        rf"^分母：{re.escape(denom_label)} (—|[\d,]+(?:\.\d+)?) · 觀測 (\d+) · 待結果 (\d+)$"
    )
    denom_m = denom_re.fullmatch(denom_val)
    require(
        denom_row["expected"] == denom_val and denom_m is not None,
        f"{item_id}: 'denominator' must match label {denom_label!r}, got {denom_row!r}",
    )
    assert denom_m is not None
    denom_num_raw = denom_m.group(1)
    pending_count = int(denom_m.group(3))

    metric_row = get_dom("metric")
    metric_val = str(metric_row["actual"])
    require(metric_row["expected"] == metric_val, f"{item_id}: 'metric' expected/actual mismatch: {metric_row!r}")

    unit_patterns = {
        "ratio": r"^\d+(?:\.\d{1,2})?%$",
        "minutes": r"^[\d,]+(?:\.\d{1,6})? 分鐘$",
        "TWD": r"^[\d,]+(?:\.\d{1,6})? 元$",
    }
    if not is_f21:
        comp_row = get_dom("completeness")
        comp_val = str(comp_row["actual"])
        require(
            comp_row["expected"] == comp_val and comp_val in KPI_COMPLETENESS_LABELS,
            f"{item_id}: 'completeness' must be valid KPI completeness label, got {comp_row!r}",
        )
        if comp_val in ("不可計算", "依分層呈現"):
            require(metric_val == comp_val, f"{item_id}: 'metric' must equal {comp_val!r} when completeness is {comp_val!r}, got {metric_val!r}")
        else:
            require(
                re.fullmatch(unit_patterns[unit], metric_val) is not None,
                f"{item_id}: 'metric' {metric_val!r} does not match unit {unit!r}",
            )
            require(denom_num_raw != "—" and float(denom_num_raw.replace(",", "")) > 0, f"{item_id}: numeric completeness requires positive denominator, got {denom_num_raw!r}")
            if comp_val == "完整":
                require(pending_count == 0, f"{item_id}: completeness '完整' requires 待結果 0, got {pending_count}")
            elif comp_val == "含未完成樣本":
                require(pending_count >= 1, f"{item_id}: completeness '含未完成樣本' requires 待結果 >= 1, got {pending_count}")
        if metric_id == "service_cost_per_customer":
            require(
                comp_val == "不可計算" and metric_val == "不可計算",
                f"{item_id}: pinned M service_cost_per_customer must remain '不可計算', got metric={metric_val!r} completeness={comp_val!r}",
            )
        dest_row = get_dom("destination heading")
        dest_val = str(dest_row["actual"])
        if pinned_dest is not None:
            require(
                dest_row["expected"] == pinned_dest and dest_val == pinned_dest,
                f"{item_id}: 'destination heading' must equal {pinned_dest!r}, got {dest_row!r}",
            )
        else:
            require(
                dest_row["expected"] == dest_val and dest_val in KPI_DESTINATION_HEADINGS,
                f"{item_id}: 'destination heading' must be a known destination heading, got {dest_row!r}",
            )
    else:
        require(
            re.fullmatch(unit_patterns[unit], metric_val) is not None,
            f"{item_id}: 'metric' {metric_val!r} does not match unit {unit!r}",
        )
        require(denom_num_raw != "—" and float(denom_num_raw.replace(",", "")) > 0, f"{item_id}: F21 denominator must be positive, got {denom_num_raw!r}")
        require_exact_str("destination heading", str(pinned_dest))

    require_exact_str("return to F21", "#/crm/funnel")


def _validate_neutral_aml_dom(item_id: str, row: dict[str, object], forbidden_ids: tuple[str, ...]) -> None:
    actual = str(row["actual"])
    for marker in FORBIDDEN_NEUTRAL_AML_MARKERS:
        require(marker not in actual, f"{item_id}: neutral AML DOM {row['check']!r} leaked restricted marker {marker!r}")
    for fid in forbidden_ids:
        if fid:
            require(fid not in actual, f"{item_id}: neutral AML DOM {row['check']!r} leaked restricted ID {fid!r}")


def _validate_business_dom_values(
    item_id: str,
    original_ids: dict[str, object],
    assertions: list[dict[str, object]],
) -> None:
    def get_dom_all(check_name: str) -> list[dict[str, object]]:
        rows = [a for a in assertions if a["kind"] == "dom" and a["check"] == check_name]
        require(len(rows) >= 1, f"{item_id}: missing DOM check {check_name!r}")
        return rows

    def get_dom(check_name: str) -> dict[str, object]:
        rows = get_dom_all(check_name)
        require(len(rows) == 1, f"{item_id}: missing or ambiguous DOM check {check_name!r}")
        return rows[0]

    def require_all_contains(check_name: str, needle: str) -> None:
        require(needle != "", f"{item_id}: empty expected value for {check_name!r}")
        for row in get_dom_all(check_name):
            require(
                _contains_field(str(row["expected"]), needle) and _contains_field(str(row["actual"]), needle),
                f"{item_id}: {check_name!r} must verify {needle!r}, got expected={row['expected']!r} actual={row['actual']!r}",
            )

    def require_contains(check_name: str, needle: str) -> None:
        require(needle != "", f"{item_id}: empty expected value for {check_name!r}")
        row = get_dom(check_name)
        require(
            _contains_field(str(row["expected"]), needle) and _contains_field(str(row["actual"]), needle),
            f"{item_id}: {check_name!r} must verify {needle!r}, got expected={row['expected']!r} actual={row['actual']!r}",
        )

    def require_actual_contains(check_name: str, needle: str) -> None:
        require(needle != "", f"{item_id}: empty expected value for {check_name!r}")
        row = get_dom(check_name)
        require(
            _contains_field(str(row["actual"]), needle),
            f"{item_id}: {check_name!r} actual must contain {needle!r}, got actual={row['actual']!r}",
        )

    def require_exact_str(check_name: str, target: str) -> None:
        require(target != "", f"{item_id}: empty expected value for {check_name!r}")
        row = get_dom(check_name)
        require(
            row["expected"] == target and row["actual"] == target,
            f"{item_id}: {check_name!r} must equal {target!r}, got expected={row['expected']!r} actual={row['actual']!r}",
        )

    for name in ITEM_CONTRACTS[item_id]["required_dom_checks"]:
        if name in EXACT_DOM_FIELDS:
            require_exact_str(name, EXACT_DOM_FIELDS[name])

    if item_id.startswith("KPI-"):
        metric_id = item_id[4:]
        _validate_kpi_dom_checks(item_id, metric_id, original_ids, get_dom, get_dom_all, require_exact_str)
        if metric_id == "refund_completion_time":
            rid = str(original_ids["refund_id"])
            require(UUID_RE.fullmatch(rid) is not None, f"{item_id}: invalid refund_id {rid!r}")
            require_contains("kpi_bound_source_visible", f"M14 refund_request {rid}")
            recs = original_ids.get("records")
            require(
                isinstance(recs, list) and any(isinstance(r, dict) and rid in [str(s) for s in (r.get("sources") or [])] for r in recs),
                f"{item_id}: original_ids.records missing bound refund_id {rid!r}",
            )
            require_exact_str("destination", f"#/finance/refunds/{rid}")
            require_exact_str("source route", f"#/finance/refunds/{rid}")
        elif metric_id == "automatic_reconciliation_rate":
            sid = str(original_ids["settlement_import_id"])
            require(UUID_RE.fullmatch(sid) is not None, f"{item_id}: invalid settlement_import_id {sid!r}")
            require_contains("kpi_bound_source_visible", f"M14 settlement_import {sid}")
            recs = original_ids.get("records")
            require(
                isinstance(recs, list) and any(isinstance(r, dict) and sid in [str(s) for s in (r.get("sources") or [])] for r in recs),
                f"{item_id}: original_ids.records missing bound settlement_import_id {sid!r}",
            )
        elif metric_id == "valid_delivery_rate":
            rcpt_id = str(original_ids["receipt_id"])
            ev_id = str(original_ids["receipt_event_id"])
            require(UUID_RE.fullmatch(rcpt_id) is not None, f"{item_id}: invalid receipt_id {rcpt_id!r}")
            require(UUID_RE.fullmatch(ev_id) is not None, f"{item_id}: invalid receipt_event_id {ev_id!r}")
            require_contains("kpi_bound_source_visible", f"M09 delivery_receipt {rcpt_id}")
        elif metric_id == "service_cost_per_customer":
            require_contains("kpi_bound_source_visible", "M13 ")
    elif item_id == "X5":
        require_contains("x5_control_publication", str(original_ids["publication_id"]))
        require_contains("x5_control_delivery", str(original_ids["delivery_id"]))
        require_contains("x5_draft_visible", str(original_ids["review_case_id"]))
        require_exact_str("x5_stale_review_412_visible", "版次已更新，請重新核對後送出。")
    elif item_id == "forms":
        require_contains("forms_blank_error", "請輸入訂閱申辦 ID")
        require_exact_str("forms_format_input_kept", "bad-contract")
        require_contains("forms_missing_recognition", "earned_reversal_amount requires recognition_id")
        require_exact_str("forms_cross_field_input_kept", "100")
        require_contains("forms_f15_visible", "依原發票試算退款")
        prev_rows = [a for a in assertions if a["kind"] == "data" and a["check"] == "refund_preview_sha256"]
        require(len(prev_rows) == 1 and prev_rows[0]["actual"] == str(original_ids["preview_sha256"]), "forms: missing/mismatched refund_preview_sha256 data assertion")
    elif item_id == "handoff":
        require_contains("handoff_unauthorized_denied", "forbidden")
        require_contains("handoff_complaint_section", "原案件交接")
        require_contains("handoff_complaint_queue", "獨立法遵／申訴")
    elif item_id == "UC-15.entry":
        require_contains("uc15_contract_link_visible", str(original_ids["contract_id"]))
    elif item_id == "UC-15.exception":
        require_exact_str("uc15_unmatched_source_id", f"差異 {original_ids['reconciliation_id']}")
    elif item_id == "UC-15.recovered":
        require_exact_str("uc15_trace_recognition_run", str(original_ids["revenue_run_id"]))
        require_contains("uc15_f21_reconciliation_detail_visible", "對帳自動匹配率來源紀錄")
    elif item_id == "UC-16.entry":
        require_exact_str("uc16_payment_visible", f"{original_ids['payment_id']} · paid · 36000 TWD")
        require_exact_str("uc16_contract_visible", str(original_ids["contract_id"]))
        require_contains("uc16_service_line_visible", str(original_ids["invoice_line_id"]))
        require_actual_contains("uc16_service_line_visible", "34285.71 TWD")
    elif item_id == "UC-16.normal":
        maker = str(original_ids["prepared_by"])
        approver = str(original_ids["approved_by"])
        require(UUID_RE.fullmatch(maker) is not None, f"UC-16.normal: invalid prepared_by {maker!r}")
        require(UUID_RE.fullmatch(approver) is not None, f"UC-16.normal: invalid approved_by {approver!r}")
        require(maker != approver, "UC-16.normal: prepared_by and approved_by must be distinct actors")
        amt_row = get_dom("uc16_pending_amount")
        amt_val = str(amt_row["actual"])
        require(
            amt_row["expected"] == amt_val and re.fullmatch(r"500(?:\.00)? TWD ／ —", amt_val) is not None,
            f"UC-16.normal: uc16_pending_amount must match 500 TWD ／ —, got {amt_row!r}",
        )
        require_exact_str("uc16_pending_maker", f"{maker} ／ 待核准")
        require_exact_str("uc16_pending_payment", str(original_ids["payment_id"]))
        alloc_row = get_dom("uc16_pending_allocation_row")
        alloc_txt = str(alloc_row["actual"])
        require(
            alloc_row["expected"] == alloc_txt
            and _contains_field(alloc_txt, str(original_ids["invoice_line_id"]))
            and _contains_field(alloc_txt, str(original_ids["recognition_id"]))
            and re.search(r"500(?:\.00)? TWD", alloc_txt) is not None,
            f"UC-16.normal: uc16_pending_allocation_row missing invoice_line_id/recognition_id/500 TWD: {alloc_row!r}",
        )
        require_exact_str("uc16_approved_actors", f"{maker} ／ {approver}")
    elif item_id == "flow-model":
        require_contains("f03_suitability_detail", "適合度詳情")
        require_exact_str("upgrade_contract_href", f"#/contracts/{original_ids['contract_id']}")
        require_exact_str("model_preceding_contract", str(original_ids["preceding_contract_id"]))
        require(str(original_ids["preceding_contract_id"]) != str(original_ids["contract_id"]),
                "flow-model: preceding_contract_id must differ from upgrade contract_id")
        require_contains("legendflow_sync", f"synthetic-legendflow:{original_ids['application_id']}")
        require_contains("model_decision_inbox_visible", str(original_ids["decision_event_id"]))
        require_contains("model_version_visible", str(original_ids["report_version_id"]))
        require_contains("model_bundle_visible", str(original_ids["bundle_manifest_sha256"]))
        require_contains("model_publication_visible", str(original_ids["publication_id"]))
        require_contains("model_delivery_visible", str(original_ids["delivery_id"]))
        require_contains("model_delivery_state", "目前狀態：delivered")
        rcpt_id = str(original_ids["receipt_id"])
        ev_id = str(original_ids["receipt_event_id"])
        require(UUID_RE.fullmatch(rcpt_id) is not None, f"flow-model: invalid receipt_id {rcpt_id!r}")
        require(UUID_RE.fullmatch(ev_id) is not None, f"flow-model: invalid receipt_event_id {ev_id!r}")
        require_exact_str("model_delivery_receipt", f"回執 {rcpt_id} · 事件 {ev_id}")
        require_contains("customer_360_visible", str(original_ids["customer_id"]))
    elif item_id == "flow-standard":
        require_contains("standard_customer", str(original_ids["customer_id"]))
        require_contains("fulfillment_35_min", "35 分鐘")
        require_contains("fulfillment_contract_service", str(original_ids["contract_service_id"]))
        require_contains("cost_unavailable_no_invented_rate", "不可計算")
        require_contains("standard_cost_drill_visible", "每戶服務成本來源紀錄")
    elif item_id == "flow-private":
        require_contains("advisor_sees_portfolio", str(original_ids["portfolio_ref"]))
        require_contains("supervisor_sees_portfolio", str(original_ids["portfolio_ref"]))
        require_contains("private_auth_history_visible", f"版本 {original_ids['authorization_version']}")
        require_contains("private_adoption_not_execution", "執行狀態未知")
        require_contains("member_a_isolated", "目前沒有可檢視的親帶契約")
        require_contains("private_version_visible", str(original_ids["report_version_id"]))
        require_contains("private_bundle_visible", str(original_ids["bundle_manifest_sha256"]))
        require_contains("private_delivery_visible", str(original_ids["delivery_id"]))
        require_actual_contains("private_delivery_visible", str(original_ids["publication_id"]))
    elif item_id == "flow-sales":
        require_contains("worklist_s01_visible", "S01")
        require_contains("sales_opportunity_visible", "業務機會")
        require_contains("sales_opportunity_converted", "已轉換")
        require_contains("funnel_screening_visible", "篩選品質")
        require_contains("sales_economics_visible", "三條服務鏈的收入與成本")
        cohort_row = get_dom("sales_cohort_version")
        cohort_val = str(cohort_row["actual"])
        rv = str(original_ids["rule_version"])
        require(
            cohort_row["expected"] == cohort_val
            and re.fullmatch(rf".+・{re.escape(rv)}・\d{{4}}-\d{{2}}", cohort_val) is not None,
            f"flow-sales: sales_cohort_version must match '<offer>・{rv}・YYYY-MM', got {cohort_row!r}",
        )
    elif item_id == "flow-control":
        require_contains("flow_control_payment", str(original_ids["payment_id"]))
        require_contains("flow_control_economics", "三條服務鏈的收入與成本")
        require_contains("flow_control_refund", str(original_ids["journal_id"]))
        refund_text = str(get_dom("flow_control_refund")["actual"])
        for part in (
            f"退款 {original_ids['refund_id']} 重查進度",
            f" 原付款 {original_ids['payment_id']} ",
            f" 原付款／狀態 {original_ids['payment_id']} · paid ",
            f" · {original_ids['journal_id']} 科目 ",
        ):
            require(part in refund_text, f"flow-control: refund page must show {part.strip()!r}")
        require(
            _contains_field(str(get_dom("flow_control_refund")["actual"]), str(original_ids["recognition_id"])),
            "flow-control: flow_control_refund must show the original recognition_id",
        )
        require_contains("flow_control_commission_trace", "原獎金批次與退款調整")
        aml_case_id = str(original_ids["aml_case_id"])
        require(UUID_RE.fullmatch(aml_case_id) is not None, f"flow-control: invalid aml_case_id {aml_case_id!r}")
        aml_dom = get_dom("flow_control_aml_case")
        require(
            "0 筆" not in str(aml_dom["actual"]) and _contains_field(str(aml_dom["actual"]), aml_case_id),
            f"flow-control: flow_control_aml_case must show referred AML case {aml_case_id!r} (never '0 筆'), got {aml_dom!r}",
        )
        require_contains("flow_control_sales_neutral_aml", "申請檢核狀態")
        _validate_neutral_aml_dom(item_id, get_dom("flow_control_sales_neutral_aml"), (str(original_ids.get("referred_payment_id", "")), aml_case_id))
        require_contains("flow_control_material_visible", "v2")
        pack_sha = str(original_ids["evidence_pack_sha256"])
        require(HEX64.fullmatch(pack_sha) is not None, f"flow-control: invalid evidence_pack_sha256 {pack_sha!r}")
        require_contains("flow_control_audit_pack_sha", pack_sha)
        require_contains("flow_control_audit_independent_review", pack_sha)
        require_contains("flow_control_people_visible", "人員資格與權限")
        require_contains("flow_control_recovery_visible", "結果")
    elif item_id == "F01":
        require_contains("F01_visible", "我的工作")
        require_exact_str("F01_draft", "草稿 " + str(original_ids["draft_id"]))
        require_contains("F01_assigned", str(original_ids["assignee_id"]))
        app_rows = [a for a in assertions if a["kind"] == "data" and a["check"] == "F01_approval_id"]
        require(len(app_rows) == 1 and app_rows[0]["actual"] == str(original_ids["approval_id"]), "F01: missing/mismatched F01_approval_id data assertion")
    elif item_id == "F02":
        for prefix in ("F02_v1", "F02_v2"):
            require_exact_str(prefix + "_digest", str(original_ids[prefix + "_sha256"]))
            require_exact_str(prefix + "_disclosure", str(original_ids[prefix + "_disclosure"]))
        require(original_ids["catalog_id"] != original_ids["isolated_id"] and
                original_ids["F02_v1_sha256"] != original_ids["F02_v2_sha256"], "F02: indistinguishable snapshots")
        iso_rows = [a for a in assertions if a["kind"] == "data" and a["check"] == "F02_isolated_id"]
        require(len(iso_rows) == 1 and iso_rows[0]["actual"] == str(original_ids["isolated_id"]), "F02: missing/mismatched F02_isolated_id data assertion")
    elif item_id == "F03":
        require_contains("F03_visible", "適合度詳情")
        models = [str(original_ids[k]) for k in ("eligible_model", "excluded_model", "needs_review_model")]
        require(len(set(models)) == 3 and all(m.strip() for m in models), "F03: models must be 3 distinct non-empty names")
        for chk, key, state_lbl in (
            ("F03_eligible_visible", "eligible_model", "符合資格"),
            ("F03_exclusion_visible", "excluded_model", "已排除"),
            ("F03_needs_review_visible", "needs_review_model", "需釐清"),
        ):
            row = get_dom(chk)
            val = str(row["actual"])
            prefix = f"{original_ids[key]} · {state_lbl} · "
            reason = val[len(prefix):] if val.startswith(prefix) else ""
            require(
                row["expected"] == val and val.startswith(prefix) and reason in MATCHING_REASON_LABELS,
                f"F03: {chk!r} must match '<model> · {state_lbl} · <reason>' for {original_ids[key]!r}, got {row!r}",
            )
    elif item_id == "F04":
        require_contains("F04_visible", "異 hash 隔離中")
        require_exact_str("F04_source", str(original_ids["conflict_sha256"]))
        require_exact_str("F04_before", str(original_ids["before_pct"]))
        require_exact_str("F04_after", str(original_ids["after_pct"]))
        require_exact_str("F04_event_visible", str(original_ids["event_id"]))
        require_exact_str("F04_review_href", f"#/reviews/{original_ids['review_case_id']}")
        require_exact_str("F04_assigned", "已指派分析師 " + str(original_ids["analyst_id"]))
        require(original_ids["conflict_decision"] != original_ids["return_decision"], "F04: wrong decision")
    elif item_id == "F05":
        require_contains("F05_visible", str(original_ids["review_case_id"]))
        require_contains("f05_diff_visible", "版本比較")
        require_contains("f05_signed_version", str(original_ids["report_version_id"]))
        require_contains("f05_signed_bundle", str(original_ids["bundle_manifest_sha256"]))
        require_contains("f05_signed_report", str(original_ids["report_sha256"]))
        signed_report_dom = str(get_dom("f05_signed_report")["actual"])
        require(
            str(original_ids["report_version_id"]) in signed_report_dom
            and str(original_ids["bundle_manifest_sha256"]) in signed_report_dom,
            "F05: f05_signed_report must bind report_version_id and bundle_manifest_sha256",
        )
        sig_id = str(original_ids.get("signature_id") or "")
        require(
            UUID_RE.fullmatch(sig_id) is not None
            and sig_id not in {
                str(original_ids.get("review_case_id")),
                str(original_ids.get("uploaded_version_id")),
                str(original_ids.get("report_version_id")),
            },
            f"F05: signature_id {sig_id!r} must be a distinct signature UUID",
        )
        require(original_ids["uploaded_version_id"] != original_ids["report_version_id"],
                "F05: other report cannot satisfy draft signing")
        preview = str(get_dom("f05_signer_preview_visible")["actual"])
        require(
            f"將簽的精確版本 {original_ids['uploaded_version_id']}（v{original_ids['report_version_number']}）" in preview
            and sig_id not in preview and str(original_ids["report_version_id"]) not in preview,
            "F05: signer preview must show the uploaded revision only",
        )
    elif item_id == "F06":
        opp_id = str(original_ids.get("opportunity_id") or "")
        consent_id = str(original_ids.get("consent_evidence_id") or "")
        owner_id = str(original_ids.get("owner_id") or "")
        require(
            all(UUID_RE.fullmatch(v) for v in (opp_id, consent_id, owner_id))
            and len({opp_id, consent_id, owner_id}) == 3,
            "F06: opportunity_id, consent_evidence_id and owner_id must be 3 distinct UUIDs",
        )
        require(
            type(original_ids.get("active_rule")) is int and original_ids["active_rule"] > 0
            and original_ids.get("rule_version") == f"v{original_ids['active_rule']}",
            "F06: rule_version must match positive integer active_rule",
        )
        require(
            original_ids.get("claimable_opportunity_id") == opp_id
            and "f06_handoff_reason" not in original_ids
            and "sample_assigned_opportunity_id" not in original_ids,
            "F06: passed item must not carry handoff/assigned-sample fields",
        )
        require(
            not any(a.get("check") == "f06_claimable_s01_count" and a.get("actual") == 0 for a in assertions),
            "F06: passed item cannot report f06_claimable_s01_count=0",
        )
        require(
            type(original_ids.get("before_version")) is int and original_ids["before_version"] >= 1
            and original_ids.get("opportunity_version") == original_ids["before_version"] + 1,
            "F06: opportunity_version must increment before_version by 1",
        )
        require_contains("F06_visible", "新客有效留資／行銷聯絡")
        f06_page = str(get_dom("F06_visible")["actual"])
        require(" 未指派 " in f06_page, "F06: pre-claim F06_visible must contain an unassigned row")
        require_exact_str("F06_before", "未指派")
        require_exact_str("F06_consent", consent_id[:8])
        require_exact_str("F06_claimed", owner_id[:8] + "…")
    elif item_id == "F07":
        require_contains("F07_visible", "績效")
        f07_page = str(get_dom("F07_visible")["actual"])
        sample, denominator = original_ids["sample"], original_ids["denominator"]
        assigned, immature = original_ids.get("assigned"), original_ids.get("immature")
        obs_days = original_ids.get("observation_window_days")
        segment, campaign = original_ids.get("segment"), original_ids.get("campaign")
        require(
            all(type(v) is int and v > 0 for v in (sample, denominator)) and sample == denominator,
            f"F07: sample ({sample!r}) must equal positive denominator ({denominator!r})",
        )
        require(
            type(assigned) is int and assigned >= denominator
            and type(immature) is int and immature >= 0
            and assigned == sample + immature,
            f"F07: assigned ({assigned!r}) must equal sample ({sample}) + immature ({immature!r})",
        )
        require(type(obs_days) is int and obs_days > 0, f"F07: invalid observation_window_days {obs_days!r}")
        require(
            isinstance(segment, str) and segment.strip() != ""
            and isinstance(campaign, str) and campaign.strip() != "",
            "F07: missing segment or campaign",
        )
        mature_ids = original_ids.get("mature_opportunity_ids")
        require(
            isinstance(mature_ids, list) and len(mature_ids) == assigned
            and all(isinstance(v, str) and UUID_RE.fullmatch(v) for v in mature_ids)
            and len(set(mature_ids)) == len(mature_ids),
            f"F07: mature_opportunity_ids must contain {assigned} unique UUIDs",
        )
        if "sales_s01" in original_ids:
            s01 = original_ids["sales_s01"]
            require(
                isinstance(s01, list) and len(s01) > 0
                and all(isinstance(v, str) and UUID_RE.fullmatch(v) for v in s01)
                and len(set(s01)) == len(s01),
                "F07: sales_s01 must contain unique UUIDs",
            )
        heading = f"{original_ids['offer']}・{original_ids['rule_version']}・{original_ids['month']}"
        window_meta = f"{segment}／{campaign}・{obs_days} 天觀察期"
        require_exact_str("F07_cohort", heading)
        require_exact_str("F07_window", window_meta)
        require_exact_str("F07_sample", f"{sample}／{denominator}")
        bam = [a for a in assertions if a.get("kind") == "data" and a["check"] == "F07_before_after_match"]
        require(len(bam) == 1 and bam[0].get("passed") is True and bam[0].get("expected") == bam[0].get("actual"),
                "F07: missing matching F07_before_after_match data assertion")
        # Bind claimed cohort heading, window and sample/denominator inside the pre-switch DOM slice.
        pos = f07_page.find(heading)
        require(pos >= 0, f"F07: F07_visible missing heading {heading!r}")
        after_heading = f07_page[pos + len(heading):]
        next_match = re.search(r"[^\s]+・v\d+・\d{4}-\d{2}|規則版本比較", after_heading)
        cohort_slice = after_heading[:next_match.start()] if next_match else after_heading
        require(
            window_meta in cohort_slice and f"來源整體" in cohort_slice and f"{sample}／{denominator}" in cohort_slice,
            f"F07: F07_visible slice for {heading!r} does not show {window_meta!r} and {sample}／{denominator}",
        )
    elif item_id == "F08":
        require_contains("F08_visible", "PSP 與銀行差異")
        require_exact_str("F08_trace_recognition_run", str(original_ids["revenue_run_id"]))
        require_exact_str("F08_revenue_visible", "批次 " + str(original_ids["revenue_run_id"]))
    elif item_id == "F09":
        require_contains("F09_sales_queue_denied", "無權限")
    elif item_id == "F11":
        require_contains("F11_visible", str(original_ids["model_delivery"]))
        require_contains("F11_unknown_notice", "結果未明，僅查詢原交付，不重送。")
        for state, key in (("delivered", "model_delivery"), ("accepted", "private_delivery"), ("unknown", "unknown_delivery")):
            require_contains("F11_" + state, "目前狀態：" + state)
            require_contains("F11_" + state + "_id", str(original_ids[key]))
        require_contains("F11_replacement_id", str(original_ids["correction_id"]))
        require_contains("F11_correction", "更正原交付 " + str(original_ids["model_delivery"]))
        require_exact_str("F11_publication", "原發布 " + str(original_ids["publication_id"]))
        publications = [str(original_ids[key]) for key in ("publication_id", "correction_publication_id", "withdrawn_publication_id")]
        require(
            len(set(publications)) == 3 and all(UUID_RE.fullmatch(value) for value in publications),
            "F11: original, correction and withdrawn publications must be three publications",
        )
        require(
            original_ids["publication_state"] == "corrected" and original_ids["withdrawn_state"] == "withdrawn",
            "F11: the original publication was corrected and only the separate one was withdrawn",
        )
        require_actual_contains("F11_delivered_id", str(original_ids["publication_id"]))
        require_actual_contains("F11_replacement_id", str(original_ids["correction_publication_id"]))
        require_exact_str("F11_withdrawn_publication", "原發布 " + str(original_ids["withdrawn_publication_id"]))
        require_exact_str("F11_receipt", f"回執 {original_ids['receipt_id']} · 事件 {original_ids['event_id']}")
        require_exact_str("F11_entitlement", f"權益 {original_ids['entitlement_id']} · 快照版本 {original_ids['entitlement_version']}")
    elif item_id == "F12":
        require_contains("F12_contract_visible", str(original_ids["contract_id"]))
        require_contains("F12_portfolio_visible", str(original_ids["portfolio_ref"]))
        require_contains("F12_history", "版本 " + str(original_ids["authorization_version"]))
        require_contains("F12_member_report_visible", "執行狀態未知")
        require_contains("F12_member_a_isolated", "目前沒有可檢視的親帶契約")
    elif item_id == "F13":
        require_contains("F13_visible", str(original_ids["customer_id"]))
        require_exact_str("F13_contract", str(original_ids["contract_id"]))
        require_contains("F13_cross_customer_denied", "無權限")
        require(get_dom("F13_sources")["actual"] == len(CUSTOMER_TABS), "F13: missing sources")
        for key in CUSTOMER_TABS:
            count = get_dom("F13_rows_" + key)["actual"]
            require(type(count) is int and count > 0, f"F13: missing {key} records")
            require_exact_str("F13_summary_" + key, f"查看實際摘要（{count}）")
    elif item_id == "X1":
        _validate_x1_recipients(original_ids, assertions)
    elif item_id == "X2":
        require_contains("x2_member_a_empty", "目前沒有可檢視的親帶契約")
        require_contains("x2_member_b_has_contract", str(original_ids["contract_id"]))
        require_contains("x2_withdrawal_confirmed", "已撤回資料授權。")
        require_contains("x2_advisor_revoked", "目前沒有可檢視的親帶契約")
        require_contains("x2_supervisor_revoked", "待會員確認資料用途")
    elif item_id == "X3":
        require(original_ids.get("assessment_state") == "not_suitable", f"X3: assessment_state must be 'not_suitable', got {original_ids.get('assessment_state')!r}")
        require(original_ids.get("matching_state") == "no_match", f"X3: matching_state must be 'no_match', got {original_ids.get('matching_state')!r}")
        require(original_ids.get("matching_reason") == "suitability_denied", f"X3: matching_reason must be 'suitability_denied', got {original_ids.get('matching_reason')!r}")
        require_contains("x3_no_match_reason_visible", "適合度未通過，停止推薦")
        require_contains("x3_matching_assessment_visible", str(original_ids["assessment_id"]))
    elif item_id == "X4":
        require_exact_str("x4_decision", str(original_ids["decision_id"]))
    elif item_id == "X7":
        pub_id = str(original_ids["model_publication"])
        deliv_id = str(original_ids["model_delivery"])
        x7_row = get_dom("x7_delivery_visible")
        require(
            x7_row["expected"] in (f"includes {pub_id} 交付 {deliv_id}", f"includes {deliv_id}")
            and f"{pub_id} 交付 {deliv_id}" in str(x7_row["actual"]),
            f"X7: x7_delivery_visible must bind '{pub_id} 交付 {deliv_id}', got {x7_row!r}",
        )
    elif item_id == "X8":
        _validate_x8_readbacks(original_ids, assertions)
    elif item_id == "X9":
        case_id = str(original_ids["aml_case_id"])
        require_contains("x9_officer_sees_case", case_id)
        require_contains("x9_supervisor_sees_case", case_id)
        for check in ("x9_officer_sees_case", "x9_supervisor_sees_case"):
            require(
                f"（版本 {original_ids['case_version']}）" in str(get_dom(check)["actual"]),
                f"X9: {check} must show case_version {original_ids['case_version']!r}",
            )
        require(
            original_ids.get("cross_tenant_id") == SECOND_TENANT_ID,
            f"X9: cross_tenant_id must be the injected second tenant, got {original_ids.get('cross_tenant_id')!r}",
        )
        require_contains("x9_sales_denied_aml_case", "無權限檢視此資料")
        require_contains("x9_sales_neutral_panel", "申請檢核狀態")
        for check in ("x9_sales_denied_aml_case", "x9_sales_neutral_panel", "x9_cross_tenant_not_found"):
            _validate_neutral_aml_dom(item_id, get_dom(check), (case_id, str(original_ids["payment_id"])))
        cn_row = get_dom("x9_cross_tenant_not_found")
        require(
            cn_row["expected"] == "找不到 or 不存在 or 無權限"
            and re.search(r"找不到|不存在|查無|無權限|not found", str(cn_row["actual"]), re.IGNORECASE) is not None
            and case_id not in str(cn_row["actual"]),
            f"X9: x9_cross_tenant_not_found must verify not-found without leaking case_id, got {cn_row!r}",
        )
    elif item_id == "F15":
        require_contains("F15_visible", "退款工作佇列")
        require_contains("F15_journal_visible", str(original_ids["journal_id"]))
        require(str(original_ids["pending_id"]) != str(original_ids["refund_id"]), "F15: pending_id must differ from refund_id")
        maker = str(original_ids["pending_prepared_by"])
        approver = str(original_ids["pending_approved_by"])
        require(UUID_RE.fullmatch(maker) is not None, f"F15: invalid pending_prepared_by {maker!r}")
        require(UUID_RE.fullmatch(approver) is not None, f"F15: invalid pending_approved_by {approver!r}")
        require(maker != approver, "F15: pending_prepared_by and pending_approved_by must be distinct actors")
        require_exact_str("F15_pending_actors", f"{maker} ／ {approver}")
        prev_rows = [a for a in assertions if a["kind"] == "data" and a["check"] == "refund_preview_sha256"]
        require(len(prev_rows) == 1 and prev_rows[0]["actual"] == str(original_ids["preview_sha256"]), "F15: missing/mismatched refund_preview_sha256 data assertion")
    elif item_id == "F16":
        require_contains("aml_restricted_heading", "AML/CFT 受限工作區")
        require_contains("F16_payment", str(original_ids["referred_payment_id"]))
        require_contains("F16_supervisor_case", str(original_ids["aml_case_id"]))
        require_contains("sales_neutral_panel", "申請檢核狀態")
        _validate_neutral_aml_dom(item_id, get_dom("sales_neutral_panel"), (str(original_ids["aml_case_id"]), str(original_ids["referred_payment_id"])))
    elif item_id == "F17":
        require_contains("F17_policy_heading", "制度版本與公司核定")
        require_exact_str("F17_reviewed_policy", str(original_ids["policy_revision_sha256"]))
        maker, checker = original_ids["policy_maker"], original_ids["policy_checker"]
        revision, at = original_ids["policy_revision"], original_ids["policy_returned_at"]
        require(type(revision) is int and revision > 0, "F17: invalid policy revision")
        require(all(isinstance(s, str) and s and s == " ".join(s.split()) for s in (maker, checker, at))
                and maker != checker, "F17: independent return required")
        require_exact_str("F17_maker", f"v{revision} · 退回補正 · 提案人 {maker}")
        require_exact_str("F17_checker", f"退修 · {at} · {checker}")
    elif item_id == "F18":
        require_all_contains("audit_plans_heading", "年度／專案稽核")
        require_contains("F18_event", str(original_ids["event_id"]))
        pack_sha = str(original_ids["evidence_pack_sha256"])
        require(HEX64.fullmatch(pack_sha) is not None, f"F18: invalid evidence_pack_sha256 {pack_sha!r}")
        require_contains("F18_evidence_pack", pack_sha)
        for name in ("F18_report", "F18_reviewed_report"):
            require_contains(name, str(original_ids["report_sha256"]))
        rem_actor = str(original_ids["remediation_actor_id"])
        close_actor = str(original_ids["close_reviewer_actor_id"])
        require(UUID_RE.fullmatch(rem_actor) is not None, f"F18: invalid remediation_actor_id {rem_actor!r}")
        require(UUID_RE.fullmatch(close_actor) is not None, f"F18: invalid close_reviewer_actor_id {close_actor!r}")
        require(rem_actor != close_actor, "F18: remediation_actor_id and close_reviewer_actor_id must differ")
        rem_row = get_dom("F18_remediation_actor")
        rem_txt = str(rem_row["actual"])
        require(rem_txt.startswith("補正 ") and _contains_field(rem_txt, rem_actor),
                f"F18: F18_remediation_actor must start with '補正 ' and include {rem_actor!r}, got {rem_row!r}")
        close_row = get_dom("F18_close_review_actor")
        close_txt = str(close_row["actual"])
        require(close_txt.startswith("複查結案 · ") and _contains_field(close_txt, close_actor),
                f"F18: F18_close_review_actor must start with '複查結案 · ' and include {close_actor!r}, got {close_row!r}")
        require_contains("F18_owner_sees_closed_finding", "已結案")
    elif item_id == "F19":
        require_contains("F19_visible", "人員資格與權限")
        require_exact_str("F19_person", f"人員 ID {original_ids['staff_id']}・版本 {original_ids['people_version']}")
        due_row = get_dom("F19_review_due_visible")
        require(
            str(due_row["actual"]).startswith("複核期限 ") and "—" not in str(due_row["actual"]),
            f"F19: invalid F19_review_due_visible {due_row!r}",
        )
        require(
            str(due_row["actual"]) == "複核期限 " + _taipei_display_time(str(original_ids["review_due_at"])),
            f"F19: F19_review_due_visible must show review_due_at {original_ids['review_due_at']!r}, got {due_row!r}",
        )
        require_exact_str("F19_qual_valid_until_visible", str(original_ids["qualification_valid_until"]))
        require(
            str(get_dom("F19_qual_effective_visible")["actual"]).startswith(
                f"異動編號 {original_ids['qualification_change_id']}・預定生效 "
                + _taipei_display_time(str(original_ids["qualification_effective_at"]))),
            f"F19: qualification start {original_ids['qualification_effective_at']!r} is not the one on screen",
        )
        eff_dt = datetime.fromisoformat(str(original_ids["qualification_effective_at"]))
        until_dt = datetime.fromisoformat(str(original_ids["qualification_valid_until"]))
        require(
            eff_dt.utcoffset() is not None and until_dt.utcoffset() is not None and eff_dt < until_dt,
            "F19: qualification effective_at must precede valid_until",
        )
        require_contains("F19_approved", "個人交易申報・已核准・")
        require_contains("F19_change", str(original_ids["change_id"]))
        require_contains("F19_reassignment_effect_visible", f"承辦 {original_ids['reassigned_staff_id']}")
    elif item_id == "UC-17.entry":
        require_contains("uc17_referral_received", "已收件。")
        require_contains("uc17_case_links_payment", str(original_ids["payment_id"]))
    elif item_id == "UC-17.normal":
        require_contains("uc17_edd_recorded", "uc17_edd_review")
        ev_id = str(original_ids["restricted_evidence_id"])
        require(UUID_RE.fullmatch(ev_id) is not None, f"UC-17.normal: invalid restricted_evidence_id {ev_id!r}")
        require_contains("uc17_restricted_evidence_id", ev_id)
        preview_txt = str(original_ids["restricted_evidence_preview"])
        require(preview_txt.strip() != "" and preview_txt != "uc17_edd_review",
                f"UC-17.normal: invalid restricted_evidence_preview {preview_txt!r}")
        require_exact_str("uc17_restricted_evidence_preview", preview_txt)
    elif item_id == "UC-17.exception":
        require_contains("uc17_sales_denied_case", "無權限檢視此資料")
        _validate_neutral_aml_dom(item_id, get_dom("uc17_sales_denied_case"), (str(original_ids["aml_case_id"]),))
    elif item_id == "UC-17.return":
        require_contains("uc17_escalate_recorded", "uc17_escalate_for_return")
        require_contains("uc17_return_reason_visible", "uc17_supervisor_return_info")
    elif item_id == "UC-17.recovered":
        require_contains("uc17_re_escalate_recorded", "uc17_re_escalate")
        require_contains("uc17_neutral_status_only", "申請檢核狀態")
        _validate_neutral_aml_dom(item_id, get_dom("uc17_neutral_status_only"), (str(original_ids["aml_case_id"]), str(original_ids["payment_id"])))
    elif item_id == "UC-19.entry":
        require_contains("uc19_people_visible", "人員資格與權限")
        require_exact_str("uc19_signer_id_visible", f"人員 ID {original_ids['staff_id']}・版本 {original_ids['people_version']}")
        roles_row = get_dom("uc19_signer_roles_visible")
        roles_actual = str(roles_row["actual"])
        require(
            roles_row["expected"] == roles_actual
            and "analyst_signer" in [r.strip() for r in roles_actual.split("、")],
            f"UC-19.entry: uc19_signer_roles_visible must include analyst_signer, got {roles_row!r}",
        )
        review_due_iso = str(original_ids["review_due_at"])
        due_dt = datetime.fromisoformat(review_due_iso)
        require(due_dt.utcoffset() is not None, f"UC-19.entry: review_due_at must be timezone-aware ISO, got {review_due_iso!r}")
        due_row = get_dom("uc19_review_due_visible")
        due_actual = str(due_row["actual"])
        require(
            due_row["expected"] == "includes 複核期限"
            and due_actual.startswith("複核期限 ")
            and "—" not in due_actual
            and due_actual == "複核期限 " + _taipei_display_time(review_due_iso),
            f"UC-19.entry: uc19_review_due_visible must show non-empty review due date, got {due_row!r}",
        )
        qual_id = str(original_ids["qualification_change_id"])
        require(UUID_RE.fullmatch(qual_id) is not None, f"UC-19.entry: invalid qualification_change_id {qual_id!r}")
        eff_row = get_dom("uc19_qual_effective_visible")
        eff_actual = str(eff_row["actual"])
        require(
            eff_row["expected"] == f"includes 異動編號 {qual_id}・預定生效"
            and eff_actual.startswith(
                f"異動編號 {qual_id}・預定生效 " + _taipei_display_time(str(original_ids["qualification_effective_at"]))),
            f"UC-19.entry: uc19_qual_effective_visible must show approved qualification effective date, got {eff_row!r}",
        )
        qual_eff_iso = str(original_ids["qualification_effective_at"])
        qual_until_iso = str(original_ids["qualification_valid_until"])
        require_exact_str("uc19_qual_valid_until", qual_until_iso)
        eff_dt = datetime.fromisoformat(qual_eff_iso)
        until_dt = datetime.fromisoformat(qual_until_iso)
        require(
            eff_dt.utcoffset() is not None and until_dt.utcoffset() is not None and eff_dt < until_dt,
            f"UC-19.entry: qualification effective_at ({qual_eff_iso}) must precede valid_until ({qual_until_iso})",
        )
    elif item_id == "UC-19.exception":
        require_contains("uc19_hr_people_visible", "人員資格與權限")
        require_contains("uc19_self_pending", "個人交易申報・待覆核・")
        require_exact_str("uc19_blocked_title", str(original_ids["work_title"]))
        block = str(original_ids["signing_block"])
        require(block == "PEOPLE_INSTRUMENT_CONFLICT", "UC-19.exception: unrelated signing block")
        require_exact_str("uc19_signing_block", f"承辦 {original_ids['staff_id']}・本人簽署狀態：{SIGNING_BLOCKS[block]}")
    elif item_id == "UC-19.return":
        require_contains("uc19_recuse_recorded", "迴避已記錄。")
        require_contains("uc19_reassign_recorded", "改派已記錄。")
        require_contains("uc19_reassigned_assignee_visible", str(original_ids["reassigned_staff_id"]))
        require_contains("uc19_original_view_new_assignee", f"承辦 {original_ids['reassigned_staff_id']}")
        require_exact_str(
            "uc19_original_assignee_cannot_process",
            f"origRowPresent=true; assignee_id={original_ids['reassigned_staff_id']}; allowed_actions=none; origDomBlocked=true",
        )
        for check, revision, assignee in (
            ("uc19_recuse_refreshed_unassigned", "recuse_revision", None),
            ("uc19_assign_refreshed_new_assignee", "work_version", original_ids["reassigned_staff_id"]),
        ):
            rows = [a["actual"] for a in assertions if a["check"] == check]
            require(rows == [{"revision": original_ids[revision], "assignee_id": assignee}],
                    f"UC-19.return: {check} does not match the recorded work item, got {rows!r}")
    elif item_id == "F14":
        require_contains("F14_visible", "客服")
        require_contains("F14_handoff_visible", "獨立法遵／申訴")
        require_exact_str("F14_response_draft", "草稿 " + str(original_ids["response_draft_id"]))
    elif item_id == "F21":
        _validate_kpi_dom_checks(item_id, str(original_ids["metric"]), original_ids, get_dom, get_dom_all, require_exact_str, is_f21=True)
        require_exact_str("source route", "#/finance/reconciliation")
        require_contains("snapshot", "Asia/Taipei")
        require_contains("snapshot", str(original_ids["metric_version"]))
        sid = str(original_ids["settlement_import_id"])
        require(UUID_RE.fullmatch(sid) is not None, f"F21: invalid settlement_import_id {sid!r}")
        require_contains("kpi_bound_source_visible", f"M14 settlement_import {sid}")
        recs = original_ids.get("records")
        require(
            isinstance(recs, list) and any(isinstance(r, dict) and sid in [str(s) for s in (r.get("sources") or [])] for r in recs),
            f"F21: original_ids.records missing bound settlement_import_id {sid!r}",
        )
        unavail = str(original_ids["unavailable_metric"])
        require(unavail in KPI_SPECS and unavail != str(original_ids["metric"]),
                f"F21: invalid unavailable_metric {unavail!r}")
        mdates = original_ids["midnight_dates"]
        require(
            isinstance(mdates, list) and len(mdates) == 3
            and all(isinstance(d, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) for d in mdates)
            and mdates[0] < mdates[1] < mdates[2],
            f"F21: invalid midnight_dates {mdates!r}",
        )
        a_date, b_date, c_date = mdates
        bef_snap = get_dom("F21_midnight_before_snapshot")
        aft_snap = get_dom("F21_midnight_after_snapshot")
        require(f"{a_date} 至 {b_date}（不含）" in str(bef_snap["actual"]) and "Asia/Taipei" in str(bef_snap["actual"]),
                f"F21: F21_midnight_before_snapshot mismatch: {bef_snap!r}")
        require(f"{b_date} 至 {c_date}（不含）" in str(aft_snap["actual"]) and "Asia/Taipei" in str(aft_snap["actual"]),
                f"F21: F21_midnight_after_snapshot mismatch: {aft_snap!r}")
        bef_tot = get_dom("F21_midnight_before_total")
        aft_tot = get_dom("F21_midnight_after_total")
        require(bef_tot["expected"] == 1200 and bef_tot["actual"] == 1200,
                f"F21: F21_midnight_before_total must be 1200, got {bef_tot!r}")
        require(aft_tot["expected"] == 108000 and aft_tot["actual"] == 108000,
                f"F21: F21_midnight_after_total must be 108000, got {aft_tot!r}")
    elif item_id == "F20":
        require_exact_str("F20_original", str(original_ids["unknown_delivery"]))
    elif item_id == "X6":
        require_contains("x6_revoked_alert", "找不到原業務物件")
        require_contains("x6_kpi_denied", "目前身分無權查看此資料。")
        require_exact_str("x6_original_id", str(original_ids["signature_id"]))
        require_exact_str("x6_reviewer_original_id", str(original_ids["signature_id"]))
        require_contains("x6_reviewer_sees_pending", str(original_ids["signature_id"]))
    elif item_id == "F10":
        require_contains("F10_new_app_progress_visible", "訂閱進度")
        require_contains("F10_visible", str(original_ids["application_id"]))
        models = original_ids["models"]
        require(
            isinstance(models, list) and len(models) == 2 and len(set(models)) == 2
            and all(isinstance(m, str) and m.strip() != "" for m in models),
            f"F10: models must be 2 distinct non-empty names, got {models!r}",
        )
        count_row = get_dom("F10_models_count")
        require(count_row["expected"] == 2 and count_row["actual"] == 2, f"F10: F10_models_count must equal 2, got {count_row!r}")
        require_exact_str("F10_models_visible", "、".join(models))
        require_exact_str("F10_contract_href", f"#/contracts/{original_ids['upgrade_contract_id']}")
        sync_row = get_dom("F10_legendflow_sync")
        sync_actual = str(sync_row["actual"])
        sync_expected_ref = f"synthetic-legendflow:{original_ids['application_id']}"
        require(
            sync_row["expected"] == f"includes {sync_expected_ref}"
            and _contains_field(sync_actual, sync_expected_ref)
            and "已收到合成回執" in sync_actual
            and "失敗" not in sync_actual,
            f"F10: F10_legendflow_sync must confirm receipt for {sync_expected_ref!r} without failure, got {sync_row!r}",
        )
        require_exact_str("F10_preceding_contract", str(original_ids["contract_id"]))
        rej_id = str(original_ids["rejected_application_id"])
        require(
            UUID_RE.fullmatch(rej_id) is not None
            and rej_id != str(original_ids["application_id"])
            and rej_id != str(original_ids["withdrawn_application_id"]),
            f"F10: invalid/non-distinct rejected_application_id {rej_id!r}",
        )
        require_exact_str("F10_rejected_preceding_contract", str(original_ids["contract_id"]))
    elif item_id == "UC-18.exception":
        require_exact_str("uc18_pending_sha", str(original_ids["revision_sha256"]))
    elif item_id == "UC-18.normal":
        require_contains("uc18_use_recorded", "uc18-placement-1")
        require_contains("uc18_approved_saved", "已保存法遵決定。")
    elif item_id == "UC-18.recovered":
        require_contains("uc18_replay_denied", "已存在相同使用證據，請核對使用紀錄。")
        require_contains("uc18_recovered_history", "1 筆合成使用 · NT$ 10.00")
        require_exact_str("uc18_use_id", str(original_ids["use_id"]))
        require_exact_str("uc18_use_sha", str(original_ids["approved_revision_sha256"]))
    elif item_id == "UC-18.entry":
        require_exact_str("uc18_sha_visible", str(original_ids["revision_sha256"]))
    elif item_id == "UC-19.normal":
        require_contains("uc19_trade_submitted", "個人交易申報・待覆核・")
    elif item_id == "X10":
        require_contains("x10_funnel_v1", "v1")
    elif item_id == "UC-16.return":
        lk = str(original_ids["lookup_key_sha256"])
        require(HEX64.fullmatch(lk) is not None, "UC-16.return: lookup_key_sha256 must be 64-hex")
        require_exact_str("uc16_same_lookup_key_after_handoff", lk)
    elif item_id == "UC-16.recovered":
        require_contains("uc16_journal_visible", str(original_ids["journal_id"]))
        require_contains("uc16_receipt_visible", str(original_ids["receipt_id"]))
    elif item_id == "UC-18.return":
        require(
            str(original_ids["returned_sha256"]) != str(original_ids["revised_revision_sha256"]),
            "UC-18.return: revised_revision_sha256 must differ from returned_sha256",
        )
        v2_row = get_dom("uc18_v2_visible")
        require(
            _has_version_token(str(v2_row["expected"]), "v2")
            and _has_version_token(str(v2_row["actual"]), "v2"),
            f"UC-18.return: 'uc18_v2_visible' must match exact token 'v2' (not 'v20'), got {v2_row!r}",
        )
    elif item_id == "UC-19.recovered":
        require_contains("uc19_compliance_supervisor_view", "人員資格與權限")
        require_contains("uc19_hr_supervisor_view", "人員資格與權限")
        require_contains("uc19_independent_approved", "個人交易申報・已核准・")
        require_contains("uc19_hr_sees_approved", "個人交易申報・已核准・")
    elif item_id == "UC-20.entry":
        require_all_contains("audit_plans_heading", "年度／專案稽核")
        scope_sha = str(original_ids["scope_sha256"])
        require(HEX64.fullmatch(scope_sha) is not None, f"UC-20.entry: invalid scope_sha256 {scope_sha!r}")
        require_exact_str("uc20_scope_sha256", scope_sha)
        require_exact_str(
            "uc20_scope_approved",
            f"核定 {original_ids['approval_at']} · {original_ids['approval_actor_id']} · {original_ids['approval_note']}",
        )
        scope_agg = str(original_ids["scope_aggregate_id"])
        require(UUID_RE.fullmatch(scope_agg) is not None, f"UC-20.entry: invalid scope_aggregate_id {scope_agg!r}")
        require_contains("uc20_scope_target", scope_agg)
        require_contains("uc20_sample_in_scope", scope_agg)
    elif item_id == "UC-20.normal":
        require_all_contains("audit_plans_heading", "年度／專案稽核")
        pack_sha = str(original_ids["evidence_pack_sha256"])
        require(HEX64.fullmatch(pack_sha) is not None, "UC-20.normal: evidence_pack_sha256 must be 64-hex")
        require_contains("uc20_evidence_pack_sha", pack_sha)
    elif item_id == "UC-20.exception":
        require_contains("uc20_remediation_submitted", "已提交改善證據")
    elif item_id == "UC-20.return":
        require_all_contains("audit_plans_heading", "年度／專案稽核")
    elif item_id == "UC-20.recovered":
        require_all_contains("audit_plans_heading", "年度／專案稽核")
        status_row = get_dom("uc20_plan_report_issued")
        status_actual = str(status_row["actual"])
        require(
            status_row["expected"] == "includes 報告已留存"
            and "報告已留存" in status_actual
            and "證據已封存" not in status_actual,
            f"UC-20.recovered: uc20_plan_report_issued must show 報告已留存 (not 證據已封存), got {status_row!r}",
        )
        report_sha = str(original_ids["report_sha256"])
        require(HEX64.fullmatch(report_sha) is not None, "UC-20.recovered: report_sha256 must be 64-hex")
        require_exact_str("uc20_board_report_sha", report_sha)
    elif item_id == "UC-21.entry":
        require_contains("uc21_unknown_todo_visible", "確認訊號交付結果")
        require_contains("uc21_selected_delivery", "交付 " + str(original_ids["unknown_delivery"]))
        require_contains("uc21_selected_unknown", "目前狀態：unknown")
    elif item_id == "UC-21.normal":
        require_exact_str("uc21_original_delivery_matches", str(original_ids["unknown_delivery"]))
        require_contains("snapshot", "指標口徑 " + str(original_ids["metric_version"]))
        require_contains("uc21_kpi_unknown_resolution_receipt", "Unknown 未解時間來源紀錄")
        refund_src = str(original_ids["kpi_refund_source_id"])
        require(refund_src != str(original_ids["unknown_delivery"]), "UC-21.normal: kpi_refund_source_id must differ from unknown_delivery")
        require_contains("uc21_kpi_refund_source_visible", f"M14 refund_unknown {refund_src}")
    elif item_id == "UC-21.exception":
        require_contains("uc21_still_unknown_not_failed", "結果未知")
        require_actual_contains("uc21_still_unknown_not_failed", str(original_ids["unknown_delivery"]))
    elif item_id == "UC-21.return":
        require_exact_str("uc21_refund_id_preserved", str(original_ids["refund_id"]))
        require_contains("uc21_lookup_timeline_entry", "查原筆：")
        require_contains("uc21_handoff_timeline_entry", "交接 財務覆核員")
    elif item_id == "UC-21.recovered":
        rec_id = str(original_ids["recoverable_delivery"])
        require_exact_str("uc21_recoverable_original_id", rec_id)
        require_exact_str("uc21_recoverable_original_id_after", rec_id)
        succ_row = get_dom("uc21_recoverable_succeeded_state")
        succ_act = str(succ_row["actual"])
        require(
            succ_row["expected"] == "已成功 or 供應商已回報成功"
            and ("已成功" in succ_act or "供應商已回報成功" in succ_act)
            and _contains_field(succ_act, rec_id)
            and "結果未知" not in succ_act,
            f"UC-21.recovered: uc21_recoverable_succeeded_state must verify succeeded state for {rec_id!r}, got {succ_row!r}",
        )
        require_contains("uc21_kpi_unknown_resolution_receipt", "Unknown 未解時間來源紀錄")
        refund_src = str(original_ids["kpi_refund_source_id"])
        require(refund_src != rec_id, "UC-21.recovered: kpi_refund_source_id must differ from recoverable_delivery")
        require_contains("uc21_kpi_refund_source_visible", f"M14 refund_unknown {refund_src}")
    elif item_id == "receipts":
        require_all_contains("audit_plans_heading", "年度／專案稽核")
        require_contains("receipts_audit_events_visible", "稽核事件")
        require_contains("receipts_outbox", str(original_ids["outbox_event_id"]))
        require_contains("receipts_publication_visible", str(original_ids["publication_id"]))
        require_contains("receipts_model_version", str(original_ids["report_version_id"]))
        require_contains("receipts_bundle_sha", str(original_ids["bundle_manifest_sha256"]))
        require_contains("receipts_model_delivery", str(original_ids["delivery_id"]))
        require_contains("receipts_audit_pack_sha", str(original_ids["audit_pack_sha256"]))
        require(
            HEX64.fullmatch(str(original_ids["recomputed_pack_sha256"])) is not None
            and original_ids["recomputed_pack_sha256"] == original_ids["audit_pack_sha256"],
            "receipts: recomputed_pack_sha256 must equal audit_pack_sha256",
        )
    elif item_id == "midnight":
        payment_ids = original_ids["payment_ids"]
        require(
            isinstance(payment_ids, list) and len(payment_ids) == 3 and len(set(payment_ids)) == 3
            and all(isinstance(p, str) and UUID_RE.fullmatch(p) is not None for p in payment_ids),
            f"midnight: payment_ids must be 3 distinct UUIDs, got {payment_ids!r}",
        )
        require_exact_str("midnight:midnight:payment_ids", ",".join(str(p) for p in payment_ids))
        before = get_dom("midnight:before:total")["actual"]
        after = get_dom("midnight:after:total")["actual"]
        total = get_dom("midnight:midnight:total")["actual"]
        require(before == 1200 and get_dom("midnight:before:total")["expected"] == 1200, f"midnight: before total must equal 1200, got {before!r}")
        require(after == 108000 and get_dom("midnight:after:total")["expected"] == 108000, f"midnight: after total must equal 108000, got {after!r}")
        require(total == 109200 and get_dom("midnight:midnight:total")["expected"] == 109200, f"midnight: midnight total must equal 109200, got {total!r}")
        cost_row = get_dom("cost:sum")
        require(cost_row["expected"] == 900.01 and cost_row["actual"] == 900.01, f"midnight: cost:sum must equal 900.01, got {cost_row!r}")
        rev_row = get_dom("revenue:posted:3:total")
        require(rev_row["expected"] == "104000" and rev_row["actual"] == "104000", f"midnight: revenue:posted:3:total must equal '104000', got {rev_row!r}")
        for zcheck in ("midnight:before:zone", "midnight:after:zone", "midnight:midnight:zone"):
            zrows = [a for a in assertions if a["kind"] == "dom" and a["check"] == zcheck]
            if zrows:
                require(
                    zrows[0]["expected"] == "Asia/Taipei" and zrows[0]["actual"] == "Asia/Taipei",
                    f"midnight: {zcheck} must be 'Asia/Taipei', got {zrows[0]!r}",
                )


def _taipei_display_time(value: str) -> str:
    """Format an ISO instant like the admin screens, for example 2027/1/29 下午1:02:58."""
    instant = datetime.fromisoformat(value)
    require(instant.utcoffset() is not None, f"timestamp without offset: {value!r}")
    local = instant.astimezone(timezone(timedelta(hours=8)))
    half = "上午" if local.hour < 12 else "下午"
    return f"{local.year}/{local.month}/{local.day} {half}{local.hour % 12 or 12}:{local:%M:%S}"


def _validate_x1_recipients(ids: dict[str, object], assertions: list[dict[str, object]]) -> None:
    """Each recipient of the publication needs its own delivery and receipt, opened and read on screen."""
    recipients = ids["recipients"]
    keys = {"delivery_id", "customer_id", "state", "accepted_at", "receipt_id", "event_id", "content_sha256"}
    require(isinstance(recipients, list) and all(isinstance(r, dict) and set(r) == keys for r in recipients),
            "X1: invalid recipients")
    require(len(recipients) == ids["recipient_count"], "X1: recipient_count does not match the recipients read")
    for key in ("delivery_id", "customer_id", "receipt_id", "event_id"):
        values = [r[key] for r in recipients]
        require(len(set(values)) == len(values) and all(UUID_RE.fullmatch(str(v)) for v in values),
                f"X1: each recipient needs its own {key}, got {values!r}")
    identities = [r[key] for r in recipients for key in ("delivery_id", "customer_id", "receipt_id", "event_id")]
    require(len(set(identities)) == len(identities) and not {ids["publication_id"], ids["decision_id"]} & set(identities),
            "X1: a publication, decision or other record cannot stand in for a recipient's delivery")
    require(ids["delivery_id"] in [r["delivery_id"] for r in recipients], "X1: model delivery is not a recipient")
    rows: dict[str, list[dict[str, object]]] = {}
    for a in assertions:
        rows.setdefault(str(a["check"]), []).append(a)
    require(all(len(found) == 1 for name, found in rows.items() if name.startswith("x1_")), "X1: ambiguous readback")
    seen = {name: found[0]["actual"] for name, found in rows.items()}
    listed = str(seen.get("x1_model_delivery_visible"))
    require(f"發布 {ids['publication_id']}" in listed, "X1: missing publication heading in x1_model_delivery_visible")
    total_counts = [int(m) for m in re.findall(r"共\s+(\d+)\s+筆", listed)]
    require(
        len(total_counts) >= 1 and all(c == len(recipients) for c in total_counts),
        f"X1: x1_model_delivery_visible row totals {total_counts!r} do not match recipient count {len(recipients)}",
    )
    require(seen.get("x1_publication_row_count") == len(recipients), "X1: the publication lists other deliveries")
    for n, r in enumerate(recipients, 1):
        row_prefix = f"{ids['publication_id']} 交付 {r['delivery_id']} {r['customer_id'][:8]}…"
        require(_contains_field(listed, row_prefix),
                f"X1: delivery row {row_prefix!r} is not listed under the publication")
        state_txt = str(seen.get(f"x1_recipient_{n}_state"))
        require(
            r["state"] in ("accepted", "sent", "delivered")
            and datetime.fromisoformat(str(r["accepted_at"])).utcoffset() is not None
            and r["content_sha256"] == ids["content_sha256"] == seen.get(f"x1_recipient_{n}_content")
            and seen.get(f"x1_recipient_{n}_delivery") == f"會員 {r['customer_id']} · 交付 {r['delivery_id']}"
            and f" 目前狀態：{r['state']}・" in state_txt
            and str(ids["publication_id"]) in state_txt
            and str(r["delivery_id"]) in state_txt
            and seen.get(f"x1_recipient_{n}_receipt") == f"回執 {r['receipt_id']} · 事件 {r['event_id']}",
            f"X1: recipient {n} is not backed by its own screen readback",
        )


def _validate_x1_steps(item: dict[str, object]) -> None:
    opened = [s.get("detail") for s in item["ui_interactions"] if (s["type"], s["target"]) == ("click", "查看原始回執與對帳")]
    require(opened == [r["delivery_id"] for r in item["original_ids"]["recipients"]],
            "X1: every recipient's own receipt must be opened")


def _validate_x8_readbacks(ids: dict[str, object], assertions: list[dict[str, object]]) -> None:
    """The pending refund is looked up again. A different, confirmed refund had its callback replayed."""
    seen = {str(a["check"]): a["actual"] for a in assertions}
    pending, confirmed, journal = (str(ids[key]) for key in ("pending_refund_id", "confirmed_refund_id", "journal_id"))
    require(pending != confirmed, "X8: the replayed refund must not be the pending refund")
    lookup = str(ids["lookup_key_sha256"])
    require(HEX64.fullmatch(lookup) is not None and seen["x8_same_lookup_key"] == lookup, "X8: lookup key mismatch")
    require(f"退款 {pending} 重查進度 目前進度 外部結果未知，待查原單" in str(seen["x8_pending_unknown"]),
            "X8: pending refund is not the one on screen")
    page = str(seen["x8_confirmed_single_journal"])
    require(
        f"退款 {confirmed} 重查進度 目前進度 外部成功，已調帳" in page
        and page.count(f" · {journal} 科目 ") == page.count("退款調帳 ") == 1
        and f"外退回執 {ids['receipt_id']} " in page,
        "X8: confirmed refund must show its single posting and receipt",
    )
    for check, value in (("x8_refund_adjusted_state", "accounting_adjusted"), ("x8_journal_matches_record", journal),
                         ("x8_receipt_matches_record", ids["receipt_id"])):
        require(seen.get(check) == value, f"X8: {check} must read {value!r}, got {seen.get(check)!r}")
    replay = ids["synthetic_webhook_replay"]
    require(isinstance(replay, dict) and replay.get("available") is True, "X8: callback replay did not run")
    events = [replay.get("callback_event_id"), replay.get("quarantined_event_id")]
    require(
        replay.get("refund_id") == replay.get("callback_refund_id") == confirmed
        and all(UUID_RE.fullmatch(str(e)) for e in events) and events[0] != events[1],
        f"X8: callback does not belong to {confirmed}",
    )
    require(replay.get("duplicate_status") == "duplicate" and replay.get("quarantined_status") == "quarantined",
            "X8: replayed callback was applied again")
    require(replay.get("receipt_id") == ids["receipt_id"], "X8: replay receipt mismatch")
    for when in ("before", "after"):
        require(replay.get(f"journal_ids_{when}") == [journal], f"X8: expected one posting {when} the replay, got {replay!r}")
        require(type(replay.get(f"submit_count_{when}")) is int and replay[f"submit_count_{when}"] == 1,
                f"X8: expected one submission {when} the replay, got {replay!r}")
        require(replay.get(f"{when}_refund_version") == ids["refund_version"], f"X8: refund version changed: {replay!r}")


# Items that stay not_run after real work: the exact reason, the null readbacks and the checks that back it.
KPI_STATE_LABELS = {
    "complete": "完整", "partial": "含未完成樣本", "unavailable": "不可計算", "restricted": "權限不足", "segmented": "依分層呈現",
}
DELIVERY_STATE_LABELS = {
    "queued": "已排隊", "accepted": "供應商已受理", "sent": "已送出", "delivered": "已送達", "failed": "失敗（可重試）",
    "expired": "已過期（不可重送）", "suppressed": "已抑制（權限/偏好）", "unknown": "結果未知（待對帳）",
}
CRM_STATE_LABELS = {"open": "待處理", "in_progress": "處理中", "completed": "已完成", "suppressed": "已抑制聯絡", "cancelled": "已取消"}
COHORT_HEADING_RE = re.compile(r"\S+・v[0-9]+・[0-9]{4}-[0-9]{2}(?= )")
COHORT_KEYS = ("offer", "month", "segment", "campaign")


def _screen_number(value: object, *, ratio: bool = False) -> str:
    """Format an API amount like the analytics screen: zh-TW grouping, six decimals, or a two-decimal percentage."""
    if value is None:
        return "—"
    number = Decimal(str(value)) * (100 if ratio else 1)
    text = format(number.quantize(Decimal("0.01" if ratio else "0.000001"), rounding=ROUND_HALF_UP), ",f")
    return text.rstrip("0").rstrip(".") + ("%" if ratio else "")


def _kpi_cell(metric: dict[str, object]) -> str:
    """The complete "value and sample" cell the analytics screen renders for one metric."""
    def value(row: dict[str, object]) -> str:
        if row["value"] is None:
            return KPI_STATE_LABELS[str(row["state"])]
        return _screen_number(row["value"], ratio=metric["unit"] == "ratio")

    parts = [value(metric)]
    if metric["observations"] is not None:
        parts.append(f"分母：{metric['denominator_label']} {_screen_number(metric['denominator'])}"
                     f" · 觀測 {metric['observations']} · 待結果 {metric['pending']}")
    for group in metric["groups"]:
        parts.append(f"{group['key']} · {value(group)} · 分母 {_screen_number(group['denominator'])}")
        parts += group["gaps"]
        if metric["can_drill"]:
            parts.append("查看分層來源")
    return " ".join(parts)


def _kpi_sample(metric: dict[str, object]) -> dict[str, object] | None:
    """The first group, or the ungrouped metric, that reports a usable denominator."""
    rows = metric["groups"] if metric["state"] == "segmented" else [metric]
    return next((r for r in rows if r["state"] in ("complete", "partial") and Decimal(str(r["denominator"] or 0)) > 0), None)


def _validate_readbacks(
    item_id: str, ids: dict[str, object], responses: list[dict[str, object]], assertions: list[dict[str, object]], *, passed: bool,
) -> None:
    """Compare original IDs, API responses and screen text of the items whose samples were counted from any of the three alone."""
    seen: dict[str, list[object]] = {}
    for a in assertions:
        seen.setdefault(str(a["check"]), []).append(a["actual"])

    def shown(check: str) -> str:
        require(len(seen.get(check, ())) == 1, f"{item_id}: missing or ambiguous {check}")
        return str(seen[check][0])

    def same(label: str, actual: object, expected: object) -> None:
        require(json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True),
                f"{item_id}: {label} {actual!r} does not match its own response ({expected!r})")

    def recorded(check: str, *expected: object) -> None:
        same(check, seen.get(check, []), list(expected))

    def read(path: str, role: str | None = None, method: str = "GET") -> list[dict[str, object]]:
        """Responses in the order received, each with the sequence of its request."""
        rows = [r for r in responses if r["method"] == method and r["path"] == f"/api/v1{path}"
                and 200 <= r["status"] < 300 and (role is None or r.get("role") == role)]
        require(bool(rows), f"{item_id}: missing {method} {path} response for {role or 'any role'}")
        require(all(isinstance(r.get("response_body"), dict) for r in rows), f"{item_id}: {method} {path} kept no response fields")
        return [{**r["response_body"], "sequence": r["sequence"]} for r in rows]

    def fields(row: dict[str, object], *keys: str) -> list[object]:
        return [row.get(key) for key in keys]

    def counts(row: dict[str, object]) -> str:
        short = row["sample"] < row["minimum_sample"]
        return f"{row['sample']}／{row['denominator']}" + (f"・樣本不足（至少 {row['minimum_sample']}）" if short else "")

    def heading(row: dict[str, object]) -> str:
        return f"{row['offer']}・v{row['rule_number']}・{row['month']}"

    def cohort_pages(role: str) -> list[dict[str, object]]:
        pages = read("/crm/sources/S01/cohorts", role)
        require(all(page["source"] == "S01" for page in pages), f"{item_id}: cohort response of another source")
        return pages

    def on_page(page: str, cohorts: list[dict[str, object]]) -> None:
        """The page lists exactly these cohorts, each with its own window and counts below its heading."""
        start = page.find("業務績效與篩選品質")
        end = page.find(" 篩選品質 版本 ", start)
        require(0 <= start < end, f"{item_id}: the cohort section is not on screen")
        section = page[start:end]
        headings = list(COHORT_HEADING_RE.finditer(section))
        same("cohort headings", [m.group() for m in headings], [heading(row) for row in cohorts])
        require(len(COHORT_HEADING_RE.findall(page)) == len(cohorts), f"{item_id}: a cohort heading outside the cohort section")
        for m, following, row in zip(headings, [*headings[1:], None], cohorts):
            block = section[m.end():following.start() if following else len(section)]
            require(
                block.startswith(f" {row['segment']}／{row['campaign']}・{row['maturity_days']} 天觀察期 ")
                and f" 來源整體 {row['assigned']}（{row['immature']} 未成熟） {counts(row)} " in block
                and block.rstrip().endswith(f"下鑽 {len(row['opportunity_ids'])} 筆機會"),
                f"{item_id}: cohort {heading(row)} does not show its window, counts and opportunities",
            )

    def mature(row: dict[str, object], label: str) -> None:
        opportunities = row["opportunity_ids"]
        require(
            type(row["denominator"]) is int and row["sample"] == row["denominator"] > 0
            and row["assigned"] == row["sample"] + row["immature"] == len(set(opportunities)) == len(opportunities)
            and all(UUID_RE.fullmatch(str(v)) for v in opportunities)
            and row["success_rate"] is not None and row["sample"] >= row["minimum_sample"],
            f"{item_id}: {label} is not a complete mature cohort: {row!r}",
        )

    def seeded(cohorts: list[dict[str, object]]) -> None:
        known = {v for row in cohorts for v in row["opportunity_ids"]}
        require(set(ids["sales_s01"]) <= known, f"{item_id}: sales_s01 is not in the S01 cohorts")

    if item_id == "F07":
        before, after = cohort_pages("sales-supervisor")[0]["cohorts"], cohort_pages("sales-supervisor")[-1]["cohorts"]
        key = [ids["offer"], ids["month"], ids["segment"], ids["campaign"], ids["rule_version"], ids["observation_window_days"]]
        snapshots = []
        for side, cohorts in (("before", before), ("after", after)):
            rows = [r for r in cohorts if [*fields(r, *COHORT_KEYS), f"v{r['rule_number']}", r["maturity_days"]] == key]
            require(len(rows) == 1, f"F07: the {side} response has no single matching cohort")
            mature(rows[0], f"the {side} cohort")
            snapshots.append({
                **{k: rows[0][k] for k in ("sample", "denominator", "assigned", "immature")},
                "observation_window_days": rows[0]["maturity_days"], "opportunity_ids": sorted(rows[0]["opportunity_ids"]),
            })
        same("mature cohort", {**{k: ids.get(k) for k in snapshots[0]}, "opportunity_ids": sorted(ids["mature_opportunity_ids"])}, snapshots[1])
        rows = [a for a in assertions if a["check"] == "F07_before_after_match"]
        require(len(rows) == 1, "F07: missing or ambiguous F07_before_after_match")
        same("F07_before_after_match", [rows[0]["expected"], rows[0]["actual"]], snapshots)
        same("cohort after the round trip", snapshots[1], snapshots[0])
        on_page(shown("F07_visible"), before)
        seeded(after)
    elif item_id == "X10":
        pages = cohort_pages("sales-supervisor")
        supervisor = pages[-1]
        cohorts, comparisons = supervisor["cohorts"], supervisor["comparisons"]
        page = shown("x10_funnel_v1")
        on_page(page, cohorts)
        seeded(cohorts)
        marketing = cohort_pages("marketing")[-1]
        require(marketing["sequence"] > supervisor["sequence"], "X10: marketing must read after the supervisor")
        same("marketing view", [marketing["comparisons"], [[c["opportunity_ids"], c["salespeople"]] for c in marketing["cohorts"]]],
             [[], [[[], []] for _ in cohorts]])
        same("marketing counts", [[*fields(c, *COHORT_KEYS, "rule_number", "denominator")] for c in marketing["cohorts"]],
             [[*fields(c, *COHORT_KEYS, "rule_number", "denominator")] for c in cohorts])
        written = {(r["number"], r["status"]): r for r in read("/crm/sources/S01/rules", method="POST")}
        require([k for k in written] == [(2, "draft"), (2, "simulated"), (2, "approved")], f"X10: rule responses {list(written)!r}")
        draft = next(r for r in responses if r["method"] == "POST" and r["request_body"].get("action") == "draft")["request_body"]
        saved = written[2, "approved"]
        effective = datetime.fromisoformat(str(saved["effective_from"]))
        require(
            effective == datetime.fromisoformat(str(draft["effective_from"]))
            and effective == datetime.fromisoformat(str(ids.get("draft_effective_from")))
            and {k: v for k, v in saved["settings"].items() if v is not None} == draft["settings"],
            "X10: the approved rule is not the drafted rule",
        )
        compared = ids.get("compared_cohort")
        require(isinstance(compared, dict) and set(compared) == {*COHORT_KEYS, "observation_window_days"}, "X10: missing compared_cohort")

        def version(number: int) -> dict[str, object]:
            rows = [c for c in cohorts if c["rule_number"] == number
                    and [*fields(c, *COHORT_KEYS), c["maturity_days"]] == [compared[k] for k in (*COHORT_KEYS, "observation_window_days")]]
            require(len(rows) == 1, f"X10: v{number} has no single cohort with the same offer, segment, campaign, month and window")
            mature(rows[0], f"v{number}")
            same(f"v{number} cohort", [ids[f"v{number}_mature_denominator"], sorted(ids[f"v{number}_mature_opportunity_ids"])],
                 [rows[0]["denominator"], sorted(rows[0]["opportunity_ids"])])
            same(f"x10_v{number}_mature_denominator_visible", shown(f"x10_v{number}_mature_denominator_visible"),
                 f"{heading(rows[0])} · {counts(rows[0])}")
            return rows[0]

        baseline = version(1)
        if not passed:
            require(not any(c["rule_number"] == 2 for c in cohorts) and comparisons == [],
                    "X10: reason claims no v2 sample but the response has one")
            require(" 目前缺少相同方案、月份、客群、活動與觀察期的成熟比較樣本。 " in page, "X10: the comparison panel is not empty")
            return
        current = version(2)
        require(not set(baseline["opportunity_ids"]) & set(current["opportunity_ids"]), "X10: v1 and v2 share an opportunity")
        month = effective.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m")
        require(month <= str(compared["month"]), f"X10: v2 takes effect in {month}, after its {compared['month']} cohort")
        people = [{p["owner_id"]: p["success_rate"] for p in row["salespeople"]} for row in (baseline, current)]
        require(len(people[0]) >= 2 and set(people[0]) == set(people[1]) and None not in (*people[0].values(), *people[1].values()),
                "X10: the versions need the same salespeople with mature samples")
        review = all(people[1][owner] < rate for owner, rate in people[0].items())
        found = [c for c in comparisons if fields(c, *COHORT_KEYS, "baseline_number", "current_number") == [*(compared[k] for k in COHORT_KEYS), 1, 2]]
        same("comparison", [c["review_required"] for c in found], [review])
        verdict = "全體可比業務成功率下降，待檢討規則" if review else "未觀察到全體可比業務同步下降"
        panel = page.partition(" 規則版本比較")[2]
        require(f" {'／'.join(str(compared[k]) for k in COHORT_KEYS)} v1 → v2 {verdict} " in panel,
                "X10: the v1 and v2 comparison is not on screen")
    elif item_id == "flow-sales":
        [opportunity] = read(f"/crm/opportunities/{ids['opportunity_id']}", "sales")
        same("opportunity", fields(opportunity, "id", "customer_id", "state"), [ids["opportunity_id"], ids["customer_id"], "converted"])
        require(f"客戶（遮罩）：{str(ids['customer_id'])[:8]}…・已轉換・" in shown("sales_opportunity_visible"),
                "flow-sales: the converted opportunity is not the customer's")
        recorded("sales_opportunity_id_match", ids["opportunity_id"])
        # The conversion belongs to the standard application. The upgrade contract follows it and is listed apart.
        for name, contract, application, preceding in (
            ("standard", ids["contract_id"], ids["application_id"], None),
            ("upgrade", ids["upgrade_contract_id"], ids["upgrade_application_id"], ids["contract_id"]),
        ):
            same(f"{name} contract", fields(read(f"/contracts/{contract}", "contract-operator")[-1], "id", "application_id", "customer_id", "preceding_contract_id"),
                 [contract, application, ids["customer_id"], preceding])
            recorded(f"sales_{name}_contract_visible", contract)
            recorded(f"sales_{name}_application_match", application)
            recorded(f"sales_{name}_customer_match", ids["customer_id"])
        recorded("sales_upgrade_follows_standard", ids["contract_id"])
        for n in range(1, 8):
            rules = [page["active_rule"] for page in read(f"/crm/sources/S0{n}", "sales-supervisor")]
            require(all(type(rule) is int and rule > 0 for rule in rules), f"flow-sales: S0{n} has no active rule")
            # S01 is read when the page opens and again after the other sources.
            recorded(f"sales_source_S0{n}_has_rule", *(rules[:1] + rules[-1:] if n == 1 else rules[-1:]))
        same("rule_version", ids["rule_version"], f"v{read('/crm/sources/S01', 'sales-supervisor')[-1]['active_rule']}")
        cohorts = cohort_pages("sales-supervisor")[-1]["cohorts"]
        recorded("sales_cohorts_source_s01", "S01")
        page = shown("funnel_screening_visible")
        on_page(page, cohorts)
        seeded(cohorts)
        ready = next((c for c in cohorts if c["denominator"] > 0 and c["success_rate"] is not None), None)
        same("mature cohort", [ids["mature_cohort_denominator"], ids.get("mature_opportunity_ids")],
             [ready["denominator"], ready["opportunity_ids"]] if ready else [None, None])
        if ready:
            mature(ready, "the S01 cohort")
            recorded("sales_cohort_version", heading(ready))
            recorded("sales_mature_cohort_visible", counts(ready))
        metrics = read("/analytics/metrics", "sales-supervisor")[-1]
        recorded("sales_metric_mode", metrics["mode"])
        by_metric = {m["id"]: m for m in metrics["metrics"]}
        for name, metric_id in (("upgrade", "same_source_upgrade_rate"), ("renewal", "renewal_rate")):
            metric = by_metric.get(metric_id)
            require(metric is not None, f"flow-sales: missing metric {metric_id}")
            cell, sample = _kpi_cell(metric), _kpi_sample(metric)
            recorded(f"sales_{name}_metric_cell", cell)
            require(f" {metric['title']} " in page and f" {cell} " in page, f"flow-sales: {metric_id} on the page differs from its response")
            same(f"{name} sample", [ids[f"{name}_denominator"], ids.get(f"{name}_group"), ids.get(f"{name}_label")],
                 [int(Decimal(str(sample["denominator"]))) if sample else None, sample.get("key") if sample else None, metric["denominator_label"]])
        # The economics that count are the ones read back after 套用, not the first load of the page.
        denied = [r for r in responses if r["path"] == "/api/v1/crm/funnel-metrics" and r.get("role") == "finance-operator"]
        require([r["status"] for r in denied] == [403], "flow-sales: finance must be denied the sales funnel once")
        applied = [r["sequence"] for r in read("/analytics/metrics", "finance-operator")]
        economics = read("/analytics/service-economics", "finance-operator")
        require(len(applied) == len(economics) == 2 and applied[0] < economics[0]["sequence"] < applied[1] < economics[1]["sequence"],
                "flow-sales: missing the metrics and economics read after 套用")
        latest = economics[-1]
        recorded("sales_economics_mode", latest["mode"])
        same("economics", fields(ids, "currency", "economics_state"), fields(latest, "currency", "state"))
        ledger = shown("sales_economics_visible")
        for key, title, check, value in (
            ("recognized_revenue", "已認列收入", "sales_recognized_revenue_visible", (latest["consolidated"] or {}).get("recognized")),
            ("total_cost", "總服務成本", "sales_total_cost_visible", latest["total_cost"]),
            ("service_contribution", "服務貢獻", None, latest["contribution"]),
        ):
            require((ids[key] is None) == (value is None) and (value is None or Decimal(str(ids[key])) == Decimal(str(value))),
                    f"flow-sales: {key} {ids[key]!r} is not the recorded {value!r}")
            recorded(check or f"sales_contribution_{'missing' if value is None else 'visible'}", _screen_number(value))
            require(f" {title} {_screen_number(value)} " in ledger, f"flow-sales: {title} on screen is not {_screen_number(value)}")
    elif item_id == "X1":
        rows = [r for r in read("/deliveries", "delivery-operator")[-1]["items"] if r["publication_id"] == ids["publication_id"]]
        expected = []
        for row in rows:
            receipt = next((r for r in row["receipts"] or [] if r["state"] == row["state"] and r["applied"] is True), {})
            expected.append({
                "delivery_id": row["id"], "customer_id": row["customer_id"], "state": row["state"], "accepted_at": row["accepted_at"],
                "receipt_id": receipt.get("id"), "event_id": receipt.get("event_id"), "content_sha256": row["content_sha256"],
            })
        same("recipients", ids["recipients"], expected)
        publication = read(f"/publications/{ids['publication_id']}", "service-agent")[-1]
        same("publication", fields(publication, "id", "state", "recipient_count"), [ids["publication_id"], "published", len(rows)])
        same("version", ids["version"], next((r["version"] for r in rows if r["id"] == ids["delivery_id"]), None))
        page = shown("x1_model_delivery_visible")
        total = Counter(r["state"] for r in rows)
        summary = (f"發布 {ids['publication_id']} 會員 ID 共 {len(rows)} 筆 · 未知 {total['unknown']} · 失敗 {total['failed']}"
                   f" · 停止 {total['suppressed']} · 已送達 {total['delivered']} ")
        require(f" {summary}" in page and f"・共 {len(rows)} 筆 " in page, f"X1: the page does not show {summary!r}")
        table = page.split(" 操作 ", 1)[-1].split(" 安全執行模式 ", 1)[0]
        lines = []
        for row in rows:
            times = [_taipei_display_time(row[k]) if row[k] else "未提供" for k in ("accepted_at", "sent_at", "delivered_at", "read_at")]
            lines.append(" ".join((row["publication_id"], "交付", row["id"], f"{row['customer_id'][:8]}…", row["channel"],
                                   DELIVERY_STATE_LABELS[row["state"]], *times, row["provider_message_ref"] or "未提供",
                                   row["last_error_code"] or "—", "查看原始回執與對帳")))
        same("delivery rows", table, " ".join(lines))
        for key in ("provider_message_ref", "entitlement_id"):
            values = [r[key] for r in rows]
            require(None not in values and len(set(values)) == len(values), f"X1: each recipient needs its own {key}")
        for n, row in enumerate(rows, 1):
            panel = shown(f"x1_recipient_{n}_state")
            require(f"上次 provider ref：{row['provider_message_ref']} 會員 {row['customer_id']} · 交付 {row['id']} "
                    f"權益 {row['entitlement_id']} · 快照版本 {row['entitlement_version']}" in panel,
                    f"X1: recipient {n} opened another delivery")
    elif item_id == "X7":
        rows = [r for r in read("/deliveries", "delivery-operator")[-1]["items"] if r["publication_id"] == ids["model_publication"]]
        same("model delivery", [[r["id"], r["version"]] for r in rows if r["id"] == ids["model_delivery"]], [[ids["model_delivery"], ids["version"]]])
        same("recipient_count", ids["recipient_count"], len({r["customer_id"] for r in rows}))
    elif item_id == "F11":
        rows = {r["id"]: r for r in read("/deliveries", "delivery-operator")[-1]["items"]}
        for key, state, publication in (("model_delivery", "delivered", ids["publication_id"]), ("private_delivery", "accepted", None),
                                        ("unknown_delivery", "unknown", None), ("correction_id", "accepted", ids["correction_publication_id"])):
            row = rows.get(ids[key], {})
            same(key, [row.get("state"), publication and row.get("publication_id")], [state, publication])
        original = rows[ids["model_delivery"]]
        same("model delivery", fields(original, "version", "entitlement_id", "entitlement_version"),
             fields(ids, "delivery_version", "entitlement_id", "entitlement_version"))
        require([ids["receipt_id"], ids["event_id"]] in [fields(r, "id", "event_id") for r in original["receipts"] or []],
                "F11: the receipt does not belong to the model delivery")
        same("correction", rows[ids["correction_id"]]["replaces_delivery_id"], ids["model_delivery"])
        for key, state in (("publication_id", "publication_state"), ("withdrawn_publication_id", "withdrawn_state")):
            same(key, fields(read(f"/publications/{ids[key]}", "service-agent")[-1], "id", "state"), [ids[key], ids[state]])
    elif item_id == "X3":
        same("assessment", fields(read(f"/suitability-assessments/{ids['assessment_id']}")[-1], "id", "customer_id", "state"),
             fields(ids, "assessment_id", "customer_id", "assessment_state"))
        same("matching", fields(read(f"/customers/{ids['customer_id']}/portfolio-matching")[-1], "state", "reason", "assessment_ref", "candidates"),
             [ids["matching_state"], ids["matching_reason"], ids["assessment_id"], []])
        same("matching version", ids["version"], read(f"/customers/{ids['customer_id']}/portfolio-matching")[-1].get("version"))
    elif item_id in ("UC-19.exception", "F19"):
        blocked = item_id == "UC-19.exception"
        rows = [r for r in read("/people/work-items", "analyst-signer" if blocked else "research-supervisor")[-1]["items"]
                if r["report_version_id"] == ids["report_version_id"]]
        same("work item", [fields(r, "revision", "assignee_id") for r in rows],
             [[ids["work_version"], ids["staff_id" if blocked else "reassigned_staff_id"]]])
        if blocked:
            same("signing_block", rows[0]["signing_block"], ids["signing_block"])
    elif item_id == "flow-control":
        impact = read(f"/finance/refunds/{ids['refund_id']}/impact", "finance-operator")[-1]
        same("refund", [impact["refund"], impact["journal"]], [
            {"id": ids["refund_id"], "version": ids["refund_version"], "state": "accounting_adjusted"},
            {"id": ids["journal_id"], "source_id": ids["refund_id"]},
        ])
    elif item_id == "F05":
        [draft] = read(f"/report-versions/{ids['uploaded_version_id']}", "analyst-signer")
        same("uploaded revision", fields(draft, "id", "version_number", "state", "signature_id", "signed_file_sha256"),
             fields(ids, "uploaded_version_id", "report_version_number", "draft_state", "draft_signature_id", "draft_signed_sha256"))
        [signed] = read(f"/report-versions/{ids['report_version_id']}", "analyst")
        same("signed model version", fields(signed, "id", "state", "signature_id", "signed_file_sha256", "bundle_manifest_sha256", "report_content_sha256"),
             [ids["report_version_id"], "signed", *fields(ids, "signature_id", "signed_file_sha256", "bundle_manifest_sha256", "report_sha256")])
        root = f"/review-cases/{ids['review_case_id']}/research-versions"
        [upload] = [r for r in responses if r["method"] == "POST" and r["path"] == f"/api/v1{root}"]
        opened = [page for page in read(f"/review-cases/{ids['review_case_id']}/research-workbench", "analyst") if page["sequence"] < upload["sequence"]]
        same("base_version_id", upload["request_body"].get("base_version_id"), opened[-1]["report"]["current_version_id"])
        reviews = read(f"{root}/{ids['uploaded_version_id']}/review", method="POST")
        for reply, revision in ((read(root, "analyst", "POST")[0], ids["review_version"]), (reviews[0], ids["professional_version"])):
            current = [v["version"] for v in reply["versions"] if v["id"] == reply["report"]["current_version_id"] == ids["uploaded_version_id"]]
            same("uploaded revision version", current, [revision])
    elif item_id == "F06":
        lists = read("/crm/worklists", "sales")
        source = read("/crm/sources/S01", "sales")[-1]
        consented = [d for d in source["decisions"]
                     if d["rule_number"] == ids["active_rule"] and d["consent_evidence_id"] and d["opportunity_id"]]
        same("active_rule", ids["active_rule"], source["active_rule"])
        page, first = shown("F06_visible"), lists[0]["items"]
        require(f"・共 {len(first)} 筆 " in page and page.count(" 未指派 ") == sum(r["owner_id"] is None for r in first),
                "F06: the worklist on screen is not the one read before the claim")

        def line(row: dict[str, object], action: str) -> str:
            owner = f"{row['owner_id'][:8]}…" if row["owner_id"] else "未指派"
            return (f" {row['customer_id'][:8]}… {'、'.join(row['reason_codes'])} {row['action_type']} "
                    f"{_taipei_display_time(row['due_at'])} {owner} {CRM_STATE_LABELS[row['state']]} {action}")

        if not passed:
            same("worklist counts", fields(ids, "worklist_total", "unassigned_worklist_count", "s01_consented_decisions_count"),
                 [len(first), sum(r["owner_id"] is None for r in first), len(consented)])
            require(not any(r["owner_id"] is None and "set_next_action" in (r["allowed_actions"] or [])
                            and any(fields(r, "opportunity_id", "customer_id") == fields(d, "opportunity_id", "customer_id") for d in consented)
                            for r in first), "F06: reason claims no claimable item but the response has one")
            require([ids["sample_assigned_opportunity_id"], ids["sample_assigned_owner_id"]]
                    in [fields(r, "opportunity_id", "owner_id") for r in first], "F06: the assigned sample is not in the worklist")
            return
        require(len(lists) >= 2, "F06: the worklist must be read before and after the claim")
        opened = [r for r in first if r["id"] == ids.get("work_item_id")]
        same("unclaimed item", [[*fields(r, "opportunity_id", "customer_id", "owner_id"), "set_next_action" in r["allowed_actions"]] for r in opened],
             [[ids["opportunity_id"], ids["customer_id"], None, True]])
        same("consent", [fields(d, "customer_id", "consent_evidence_id") for d in consented if d["opportunity_id"] == ids["opportunity_id"]],
             [[ids["customer_id"], ids["consent_evidence_id"]]])
        path = f"/crm/opportunities/{ids['opportunity_id']}"
        [original], [claim] = read(path, "sales"), read(f"{path}/next-actions", "sales", "POST")
        same("opportunity", fields(original, "id", "customer_id", "version"), fields(ids, "opportunity_id", "customer_id", "before_version"))
        request = next(r["request_body"] for r in responses if r["method"] == "POST")
        same("claim request", request, {
            "owner_id": ids["owner_id"], "action_type": opened[0]["action_type"], "due_at": opened[0]["due_at"], "reason_code": "claimed_from_workbench",
        })
        same("claimed item", fields(claim, "id", "opportunity_id", "customer_id", "owner_id"),
             fields(ids, "work_item_id", "opportunity_id", "customer_id", "owner_id"))
        require(lists[0]["sequence"] < original["sequence"] < claim["sequence"] < lists[-1]["sequence"], "F06: wrong read and claim order")
        after = [r for r in lists[-1]["items"] if r["id"] == ids["work_item_id"]]
        same("item after the claim", [fields(r, "opportunity_id", "customer_id", "owner_id") for r in after],
             [fields(ids, "opportunity_id", "customer_id", "owner_id")])
        candidate = shown("F06_candidate_row")
        require(
            candidate.startswith(f"{ids['customer_id'][:8]} ") and candidate.endswith(f" 開啟 {ids['opportunity_id'][:8]}")
            and f" {ids['rule_version']} " in candidate and f" {ids['consent_evidence_id'][:8]} " in candidate and candidate in page,
            "F06: the consented candidate row is not on screen",
        )
        require(shown("F06_row_before").endswith(line(opened[0], "認領")) and shown("F06_row_before") in page
                and shown("F06_row_after").endswith(line(after[0], "更新下一步")), "F06: the same row must show the item before and after the claim")
    elif item_id == "UC-19.return":
        rows = [
            (page["sequence"], next((r for r in page["items"] if r["report_version_id"] == ids["report_version_id"]), {}))
            for page in read("/people/work-items")
        ]
        recuse, assign = read(f"/people/work-items/{ids['report_version_id']}/actions", method="POST")
        for label, start, end, revision, assignee in (
            ("before the recusal", 0, recuse["sequence"], "before_work_version", ids["original_assignee_id"]),
            ("after the recusal", recuse["sequence"], assign["sequence"], "recuse_revision", None),
            ("after the reassignment", assign["sequence"], math.inf, "work_version", ids["reassigned_staff_id"]),
        ):
            views = [fields(row, "revision", "assignee_id") for sequence, row in rows if start < sequence < end]
            require(bool(views), f"UC-19.return: no work list read {label}")
            for view in views:
                same(f"work item {label}", view, [ids[revision], assignee])
    elif item_id == "X8":
        replay, refund = ids["synthetic_webhook_replay"], ids["confirmed_refund_id"]
        impact = read(f"/finance/refunds/{refund}/impact", "finance-operator")[-1]
        same("confirmed refund", [impact["refund"], impact["journal"], impact["provider_receipt_asset_id"]], [
            {"id": refund, "version": ids["refund_version"], "state": "accounting_adjusted"},
            {"id": ids["journal_id"], "source_id": refund}, ids["receipt_id"],
        ])
        dev7 = _load_dev7_module()
        events = [dev7.dev10_event_id(kind, refund) for kind in ("x8-refund-callback", "x8-refund-callback-repeat")]
        same("callback events", [replay.get("callback_event_id"), replay.get("quarantined_event_id")], events)
        same("callback exchanges", replay.get("exchanges"), [
            {"request": {"event_id": event, "refund_id": refund, "evidence_asset_id": ids["receipt_id"]}, "response": {"status": status}}
            for event, status in zip(events, ("duplicate", "quarantined"))
        ])


NOT_RUN_REASONS: dict[str, tuple[str, ...]] = {
    "F05": ("已分查本輪異人覆核草稿與合成已簽模型包。草稿缺同版合資格模擬簽署回執",),
    "F06": ("無具同意證據、連結 S01 商機且允許認領的未指派待辦",),
    "F11": ("已實測送達、受理、未知原件、原發布更正連結，以及另一筆發布的撤回。M08 的更正與撤回是互斥終態，同一筆發布的更正與撤回對照未驗",),
    "X1": ("本輪發布僅 1 位有效模型訂戶，已核對該戶交付與回執，無法驗證同版多名訂戶逐戶回執",),
    "X7": ("已核對同版模型交付。管理端沒有發布後撤除單戶權益的操作入口，且本輪同版僅 1 位有效訂戶，撤權後甲拒讀、乙可讀未驗（對照 qa/test_ux_v4_delivery.py:13-45）",),
    "X8": ("已分列核對兩筆退款。待查退款以原鍵查回且不可重送。另一筆已確認退款在收證環境重放同一 PSP 回調，送出及同來源分錄前後各 1 筆。管理端沒有重放 PSP 回調的入口，畫面重放未驗（另驗 qa/test_ux_v4_finance.py）",),
    "X10": ("已完成 S01 v2 草稿、模擬、異人核准、v1 歷史保留與行銷隱私隔離；惟缺乏 v1 與 v2 雙版成熟分母比較資料（另驗 qa/test_ux_v4_crm.py）",),
    "receipts": ("已完成研究、建議、通路文案、受眾摘要、發布與逐戶回執核對，並重算證據包 SHA-256 及核對原始稽核事件；惟管理端未掛載 outbox 檢視畫面，無法於瀏覽器完成 audit/outbox 對照（另驗 tests/e2e/ux4_uat/test_bound_receipts.py）",),
    **{item_id: ("當輪明細只顯示來源識別碼，無可回跳連結", "當輪無授權來源明細") for item_id in SCOPES["kpi"]},
}
NOT_RUN_NULL_IDS: dict[str, tuple[str, ...]] = {
    "F05": ("draft_signature_id", "draft_signed_sha256"),
    "F06": ("claimable_opportunity_id",),
    "F11": ("same_publication_withdrawal",),
    "X7": ("member_b_delivery",),
    "X10": ("v2_mature_denominator", "v2_mature_opportunity_ids"),
    "receipts": ("outbox_event_id",),
}
SALES_SAMPLES: tuple[tuple[str, str, str, str], ...] = (
    ("mature_cohort_denominator", "sales_mature_cohort", "", "S01 成熟 cohort 分母"),
    ("upgrade_denominator", "sales_upgrade_denominator", "sales_upgrade_denominator_missing", "成熟同源升級分母 (same_source_upgrade_rate)"),
    ("renewal_denominator", "sales_renewal_denominator", "sales_renewal_denominator_missing", "成熟續約分母 (renewal_rate)"),
    ("service_contribution", "sales_contribution", "sales_contribution_missing", "完整服務收入貢獻 (service-economics contribution)"),
)


def _validate_not_run_handoff(item_id: str, item: dict[str, object], contract: dict[str, object]) -> None:
    """A not_run item that claims work needs that work's steps, requests, screen values and original IDs."""
    ids, reason = item["original_ids"], str(item["not_run_reason"])
    assertions, responses = item["assertions"], item["http_responses"]
    absent_ids: set[str] = set(NOT_RUN_NULL_IDS.get(item_id, ()))
    absent_checks: set[str] = set()
    rules = list(contract["required_http"])
    if item_id == "flow-sales":
        missing = [row for row in SALES_SAMPLES if ids.get(row[0]) is None]
        require(bool(missing), "flow-sales: not_run without a missing sample")
        labels = [row[3] for row in missing]
        require(
            reason == "已完成 S01–S07 來源規則與轉換機會檢視；惟當前合成資料尚缺：" + "、".join(labels)
            and item["missing_prerequisites"] == labels,
            f"flow-sales: reason must name exactly the null samples {labels!r}",
        )
        absent_ids = {row[0] for row in missing} | ({"mature_opportunity_ids"} if ids.get("mature_cohort_denominator") is None else set())
        absent_checks = {row[1] + "_visible" for row in missing}
        if "mature_cohort_denominator" in absent_ids:
            absent_checks.add("sales_cohort_version")
    else:
        require(reason in NOT_RUN_REASONS[item_id], f"{item_id}: unknown not_run reason {reason!r}")
    if item_id == "F06":
        absent_ids |= {"work_item_id", "customer_id", "opportunity_id", "consent_evidence_id", "owner_id", "before_version", "opportunity_version"}
        absent_checks = set(contract["required_dom_checks"]) - {"F06_visible"}
        rules = [r for r in rules if "opportunities" not in r["path_desc"]]
    elif item_id == "X1":
        absent_checks = {c for c in contract["required_dom_checks"] if c.startswith("x1_recipient_2_")}
        require(ids.get("recipient_count") == 1, f"X1: reason claims one recipient, got {ids.get('recipient_count')!r}")
    elif item_id == "X10":
        absent_checks = {"x10_v2_mature_denominator_visible"}
    elif item_id == "receipts":
        absent_checks = {"receipts_outbox"}
    elif item_id.startswith("KPI-"):
        absent_checks = {"destination heading", "return to F21", "kpi_bound_source_visible", "destination", "source route"}
        require(ids.get("metric") == item_id[4:], f"{item_id}: metric ID mismatch")
        rules = [r for r in rules if "/finance/" not in r["path_desc"]]
        absent_ids = {"refund_id", "settlement_import_id", "receipt_id", "receipt_event_id"}
    for key in contract["required_original_id_keys"]:
        if key not in absent_ids:
            require(_is_non_empty_id_value(key, ids.get(key)), f"{item_id}: handoff is missing original ID {key}")
    for key in absent_ids & {*NOT_RUN_NULL_IDS.get(item_id, ()), *(row[0] for row in SALES_SAMPLES)}:
        require(key in ids and ids[key] is None, f"{item_id}: {key} must be an explicit null, got {ids.get(key)!r}")
    _validate_version_entity_separation(item_id, ids)
    for check in assertions:
        _check_passed_assertion_consistency(item_id, check, ids)
    shown = {str(a["check"]) for a in assertions if _is_visible_dom_assertion(a)}
    lacking = [c for c in contract["required_dom_checks"] if c not in absent_checks and c not in shown]
    require(not lacking, f"{item_id}: handoff is missing screen readbacks {lacking}")
    require(not absent_checks & shown, f"{item_id}: handoff shows checks it reports as missing: {sorted(absent_checks & shown)}")
    if item_id == "X1":
        _validate_x1_steps(item)
    elif item_id == "F06":
        require(
            [(s["type"], s["target"], s.get("detail")) for s in item["ui_interactions"]]
            == [("select", "S01 規則版本", str(ids.get("active_rule")))],
            f"F06: handoff ui_interactions must select active_rule {ids.get('active_rule')!r}",
        )
    else:
        _validate_ui_steps(item_id, item)
    if item_id == "F06":
        for rule in rules:  # The page requests both lists at once.
            _validate_ordered_http_sequence(item_id, responses, ids, [rule])
    else:
        matched = _validate_ordered_http_sequence(item_id, responses, ids, rules)
        writes = [r for r in responses if r["method"] in WRITE_METHODS]
        require(writes == [r for r in matched if r["method"] in WRITE_METHODS], f"{item_id}: unexpected or duplicate write")
    require(all(r.get("sequence") == n for n, r in enumerate(responses, 1)), f"{item_id}: reordered HTTP responses")
    roles = set(item["roles_used"])
    require(contract["required_roles"] <= roles and all(r.get("role") in roles for r in responses),
            f"{item_id}: handoff roles do not match its requests")
    require(all(item["screenshots"].get(slot) is not None for slot in ("before", "after")), f"{item_id}: missing screenshot")
    if item_id in ("F05", "F11", "X1", "X7", "X8"):
        _validate_business_dom_values(item_id, ids, assertions)
    if item_id == "F05":
        require(ids["professional_version"] == ids["review_version"] + 1, "F05: review versions do not follow")
        require(ids["draft_state"] not in ("signed", "published"), "F05: the uploaded revision is already signed")
    elif item_id == "F06":
        page = str(next(a["actual"] for a in assertions if a["check"] == "F06_visible"))
        require(
            ids.get("source") == "S01" and ids["rule_version"] == f"v{ids.get('active_rule')}"
            and "新客有效留資／行銷聯絡" in page
            and f"・共 {ids.get('worklist_total')} 筆 " in page
            and type(ids.get("unassigned_worklist_count")) is int
            and page.count(" 未指派 ") == ids["unassigned_worklist_count"]
            and type(ids.get("s01_consented_decisions_count")) is int and ids["s01_consented_decisions_count"] > 0
            and [a["actual"] for a in assertions if a["check"] == "f06_claimable_s01_count"] == [0],
            "F06: worklist counts do not match the screen",
        )
        for key in ("sample_assigned_opportunity_id", "sample_assigned_owner_id"):
            require(UUID_RE.fullmatch(str(ids.get(key))) is not None, f"F06: handoff is missing original ID {key}")
        require(str(ids["sample_assigned_owner_id"])[:8] in page, "F06: assigned owner is not on screen")
    elif item_id == "X7":
        require(ids["recipient_count"] == 1, "X7: reason claims one recipient")
    elif item_id == "X10":
        require(ids["simulated_revision"] == ids["draft_revision"] + 1, "X10: rule revisions do not follow")
        _validate_x10_dual_control(ids, responses, assertions)
        _validate_visible_fields(item_id, ids, assertions, allow_missing=True)
    elif item_id == "flow-sales":
        _validate_visible_fields(item_id, ids, assertions, allow_missing=True)
    _validate_readbacks(item_id, ids, responses, assertions, passed=False)


def _validate_item(
    item: object,
    expected_ids: set[str],
    images: dict[str, str],
    folder: Path | None,
    seen_images: dict[str, str],
    published_710: bool = False,
) -> tuple[str, str]:
    require(isinstance(item, dict), "item must be an object")
    item_id = _check_non_empty_str(item.get("id"), "item.id")
    require(item_id in expected_ids, f"unexpected item id: {item_id}")
    status = item.get("status")
    require(status in VALID_STATUSES, f"invalid item status for {item_id}: {status!r}")

    for field in ("frame", "role", "action", "expected", "start_ref"):
        _check_non_empty_str(item.get(field), f"{item_id}.{field}")
    contract = ITEM_CONTRACTS.get(item_id)
    require(contract is not None, f"{item_id}: missing authoritative contract")
    assert contract is not None
    require(
        item["frame"] == contract["frame"],
        f"{item_id}.frame mismatch: expected {contract['frame']!r}, got {item['frame']!r}",
    )
    require(
        item["role"] == contract["role"],
        f"{item_id}.role mismatch: expected {contract['role']!r}, got {item['role']!r}",
    )
    require(
        item["start_ref"] == contract["start_ref"],
        f"{item_id}.start_ref mismatch: expected {contract['start_ref']!r}, got {item['start_ref']!r}",
    )

    ui_interactions = item.get("ui_interactions")
    require(isinstance(ui_interactions, list), f"{item_id}.ui_interactions must be a list")
    for idx, step in enumerate(ui_interactions):
        require(isinstance(step, dict), f"{item_id}.ui_interactions[{idx}] must be an object")
        require(
            step.get("type") in VALID_INTERACTION_TYPES,
            f"{item_id}.ui_interactions[{idx}].type invalid: {step.get('type')!r}",
        )
        _check_non_empty_str(step.get("target"), f"{item_id}.ui_interactions[{idx}].target")

    assertions = item.get("assertions")
    require(isinstance(assertions, list), f"{item_id}.assertions must be a list")
    for idx, check in enumerate(assertions):
        require(isinstance(check, dict), f"{item_id}.assertions[{idx}] must be an object")
        check_name = _check_non_empty_str(check.get("check"), f"{item_id}.assertions[{idx}].check")
        require(isinstance(check.get("passed"), bool), f"{item_id}.assertions[{idx}].passed must be bool")
        require("expected" in check and "actual" in check, f"{item_id}.assertions[{idx}] missing expected/actual")
        require(
            "kind" in check and check["kind"] in ("dom", "http", "data"),
            f"{item_id}.assertions[{idx}].kind missing or invalid: {check.get('kind')!r}",
        )
        if check["kind"] == "dom" and NON_DOM_CHECK_RE.match(check_name.strip()):
            raise ValueError(
                f"{item_id}.assertions[{idx}]: non-DOM check {check_name!r} cannot claim kind='dom'"
            )

    http_responses = item.get("http_responses")
    require(isinstance(http_responses, list), f"{item_id}.http_responses must be a list")
    for idx, resp in enumerate(http_responses):
        require(isinstance(resp, dict), f"{item_id}.http_responses[{idx}] must be an object")
        method = _check_non_empty_str(resp.get("method"), f"{item_id}.http_responses[{idx}].method")
        path = _check_non_empty_str(resp.get("path"), f"{item_id}.http_responses[{idx}].path")
        require("?" not in path and "#" not in path, f"{item_id}.http_responses[{idx}].path must omit query/fragment")
        require(type(resp.get("status")) is int and 100 <= resp["status"] <= 599,
                f"{item_id}.http_responses[{idx}].status invalid")
        require(method in WRITE_METHODS or method == "GET", f"{item_id}: unexpected HTTP method")
        if method in WRITE_METHODS:
            require(path.startswith("/api/"), f"{item_id}.http_responses[{idx}].path for write must start with /api/")
            if not published_710:
                contract_error = _load_dev7_module().write_contract_error(resp)
                require(contract_error is None, f"{item_id}: {contract_error}")
        if "expected" in resp:
            require(isinstance(resp["expected"], bool), f"{item_id}.http_responses[{idx}].expected must be bool")
        if "if_match" in resp and resp["if_match"] is not None:
            require(
                isinstance(resp["if_match"], str) and VALID_IF_MATCH_RE.fullmatch(resp["if_match"]) is not None,
                f"{item_id}.http_responses[{idx}].if_match invalid: {resp['if_match']!r}",
            )
        if "role" in resp and resp["role"] is not None:
            require(
                isinstance(resp["role"], str) and ROLE_RE.fullmatch(resp["role"]) is not None,
                f"{item_id}.http_responses[{idx}].role invalid: {resp['role']!r}",
            )
    for check in assertions:
        method, _, path = str(check["check"]).partition(" ")
        if check["kind"] == "http" and check["passed"] and path.startswith("/api/"):
            require(
                any(type(check["actual"]) is int and [r["method"], r["path"], r["status"]] == [method, path, check["actual"]] for r in http_responses),
                f"{item_id}: {check['check']} asserts HTTP {check['actual']!r}, which no recorded response has",
            )

    original_ids = item.get("original_ids")
    require(isinstance(original_ids, dict), f"{item_id}.original_ids must be an object")

    screenshots = item.get("screenshots")
    require(isinstance(screenshots, dict), f"{item_id}.screenshots must be an object")
    for slot in ("before", "after", "failure"):
        if screenshots.get(slot) is not None:
            _check_screenshot_ref(screenshots[slot], f"{item_id}.screenshots.{slot}", images, folder, seen_images, item_id)
    extras = screenshots.get("extra", [])
    require(isinstance(extras, list), f"{item_id}.screenshots.extra must be a list")
    for idx, extra in enumerate(extras):
        _check_screenshot_ref(extra, f"{item_id}.screenshots.extra[{idx}]", images, folder, seen_images, item_id)

    roles_used = item.get("roles_used")
    require(
        isinstance(roles_used, list) and all(isinstance(r, str) and ROLE_RE.fullmatch(r) for r in roles_used),
        f"{item_id}.roles_used must be list of valid role names",
    )

    if status == "passed":
        require(
            item_id not in KNOWN_PRODUCT_FAILURES_AT_M,
            f"{item_id}: known M={EXPECTED_PRODUCT_SHA[:8]} product failure must not be marked passed",
        )
        require(
            item_id not in NOT_EXERCISABLE_AT_M,
            f"{item_id}: cannot pass at M={EXPECTED_PRODUCT_SHA[:8]}, {NOT_EXERCISABLE_AT_M.get(item_id)}",
        )
        require(item.get("missing_prerequisites") == [] and item.get("not_run_reason") is None
                and item.get("first_failure_assertion") is None and item.get("defect_classification") is None
                and screenshots.get("failure") is None, f"{item_id}: passed item retains skip or failure evidence")
        require(len(ui_interactions) >= 1, f"{item_id}: passed item requires real UI interaction")
        require(len(assertions) >= 1, f"{item_id}: passed item requires at least one assertion")
        require(all(a["passed"] is True for a in assertions), f"{item_id}: passed item has failing assertion")
        for check in assertions:
            _check_passed_assertion_consistency(item_id, check, original_ids)
        require(
            _has_visible_assertion(assertions),
            f"{item_id}: passed item requires at least one visible DOM assertion (api_only_*/http_status/response_json alone cannot pass)",
        )
        passing_dom_names = {str(a["check"]) for a in assertions if _is_visible_dom_assertion(a)}
        missing_dom = [
            req_chk for req_chk in contract.get("required_dom_checks", ())  # type: ignore[union-attr]
            if req_chk not in passing_dom_names
        ]
        require(
            not missing_dom,
            f"{item_id}: missing required visible DOM assertion(s): {missing_dom}",
        )
        require(len(http_responses) >= 1, f"{item_id}: passed item requires observed HTTP status")
        server_5xx = [r for r in http_responses if r["status"] >= 500]
        require(
            not server_5xx,
            f"{item_id}: passed item has 5xx HTTP response: "
            f"{server_5xx[0]['method']} {server_5xx[0]['path']} -> {server_5xx[0]['status']}"
            if server_5xx else "",
        )
        unexpected_4xx = [
            r for r in http_responses
            if 400 <= r["status"] < 500 and not _is_approved_expected_4xx(r, contract, original_ids, status)
        ]
        require(
            not unexpected_4xx,
            f"{item_id}: passed item has unexpected/unapproved 4xx HTTP response: "
            f"{unexpected_4xx[0]['method']} {unexpected_4xx[0]['path']} -> {unexpected_4xx[0]['status']}"
            if unexpected_4xx else "",
        )
        _validate_original_ids(item_id, original_ids, contract)
        if item_id.startswith("KPI-"):
            require(original_ids["metric"] == item_id[4:], f"{item_id}: metric ID mismatch")
        if item_id == "X1":
            rc = original_ids.get("recipient_count")
            require(type(rc) is int and rc >= 2, f"X1: passed item requires recipient_count >= 2, got {rc!r}")
            _validate_x1_steps(item)
        if item_id == "X10":
            for dk in ("v1_mature_denominator", "v2_mature_denominator"):
                dv = original_ids.get(dk)
                require(type(dv) is int and dv > 0, f"X10: passed item requires positive {dk}, got {dv!r}")
        if item_id == "flow-sales":
            for dk in ("mature_cohort_denominator", "upgrade_denominator", "renewal_denominator"):
                dv = original_ids.get(dk)
                require(type(dv) is int and dv > 0, f"flow-sales: passed item requires positive {dk}, got {dv!r}")
        if item_id == "F14":
            drafts = [r["request_body"] for r in http_responses if r["method"] == "POST" and r["path"].endswith("/response-drafts") and isinstance(r.get("request_body"), dict)]
            require(len(drafts) == 1 and drafts[0].get("approved_source_refs") == [original_ids["source_id"]], "F14: wrong source for draft")
        if item_id in ("UC-15.return", "F08"):
            approved = item_id == "F08"
            decision = "accept_timing" if approved else "reject"
            require(all(isinstance(original_ids[k], str) for k in ("reconciliation_id", "review_evidence_id")),
                    f"{item_id}: invalid reference")
            root = "/api/v1/finance/reconciliation-items/" + original_ids["reconciliation_id"]
            evidence = "覆核證據 " + original_ids["review_evidence_id"]
            source = ("GET", root + "/source")
            resolution = ("POST", root + "/resolution")
            trace = [(r["method"], r["path"]) for r in http_responses
                     if r["status"] == 200 and r["path"] in {source[1], resolution[1]}]
            require(all(row["role"] == "finance-checker" for row in http_responses if row["path"] == source[1]), f"{item_id}: wrong source reader")
            require(trace == [source, resolution, source], f"{item_id}: expected source, resolution and same source reread")
            post = next(r for r in http_responses if r["status"] == 200 and (r["method"], r["path"]) == resolution)
            body = post.get("request_body")
            before, after = original_ids["before_version"], original_ids["reconciliation_version"]
            require(type(before) is int and type(after) is int and after == before + 1
                    and post.get("if_match") == f'"{before}"', f"{item_id}: mismatched versions")
            require(isinstance(body, dict) and body.get("decision") == decision
                    and body.get("evidence_asset_id") == original_ids["review_evidence_id"],
                    f"{item_id}: expected {decision} with matching review evidence")
            result = "狀態 resolved · 覆核人 " + str(original_ids["checker_id"]) if approved else "狀態 investigating · 覆核人 尚未覆核"
            for label, target in (("uc15_original_source", "差異 " + original_ids["reconciliation_id"]),
                                  ("uc15_returned_evidence", evidence), ("uc15_returned_recorded", result)):
                rows = [a for a in assertions if a["kind"] == "dom" and a["check"] == label]
                require(len(rows) == 1 and rows[0]["actual"] == rows[0]["expected"] == target,
                        f"{item_id}: incorrect {label}")
        if item_id == "UC-15.recovered":
            def _one_dom(check_name: str) -> dict[str, object]:
                rows = [a for a in assertions if a["kind"] == "dom" and a["check"] == check_name]
                require(len(rows) == 1, f"UC-15.recovered: missing or ambiguous DOM check {check_name!r}")
                return rows[0]

            run_id = str(original_ids["revenue_run_id"])
            manifest_sha = str(original_ids["revenue_manifest_sha256"])
            exp_id = str(original_ids["export_id"])
            exp_sha = str(original_ids["export_sha256"])
            bal = str(original_ids["export_balanced_totals"])
            settlement_id = str(original_ids["settlement_import_id"])
            require(HEX64.fullmatch(manifest_sha) is not None, f"UC-15.recovered: invalid revenue_manifest_sha256: {manifest_sha!r}")
            require(HEX64.fullmatch(exp_sha) is not None, f"UC-15.recovered: invalid export_sha256: {exp_sha!r}")

            r_run = _one_dom("uc15_revenue_run_posted")
            require(r_run["actual"] == r_run["expected"] == f"批次 {run_id}",
                    f"UC-15.recovered: incorrect uc15_revenue_run_posted: {r_run!r}")
            r_man = _one_dom("uc15_revenue_run_manifest_sha")
            require(r_man["actual"] == r_man["expected"] == manifest_sha,
                    f"UC-15.recovered: incorrect uc15_revenue_run_manifest_sha: {r_man!r}")
            r_close = _one_dom("uc15_period_close_visible")
            require(
                isinstance(r_close["actual"], str)
                and _contains_field(r_close["actual"], run_id)
                and _contains_field(r_close["actual"], exp_id),
                f"UC-15.recovered: uc15_period_close_visible must include both revenue_run_id and export_id: {r_close!r}",
            )
            r_exp_id = _one_dom("uc15_accounting_export_id")
            require(
                isinstance(r_exp_id["actual"], str)
                and r_exp_id["actual"] == r_exp_id["expected"]
                and r_exp_id["actual"].startswith(f"{exp_id} · "),
                f"UC-15.recovered: incorrect uc15_accounting_export_id: {r_exp_id!r}",
            )
            r_bal = _one_dom("uc15_accounting_export_balanced")
            require(
                isinstance(r_bal["actual"], str) and r_bal["actual"] == r_bal["expected"] == bal,
                f"UC-15.recovered: incorrect uc15_accounting_export_balanced: {r_bal!r}",
            )
            bal_parts = bal.split(" ／ ")
            require(len(bal_parts) == 2 and bal_parts[0] == bal_parts[1],
                    f"UC-15.recovered: unbalanced accounting export totals: {bal!r}")
            money_match = re.fullmatch(r"(\d+(?:\.\d+)?) ([A-Z]{3})", bal_parts[0])
            require(money_match is not None, f"UC-15.recovered: invalid balanced total format: {bal!r}")
            try:
                bal_amount = Decimal(money_match.group(1))
            except InvalidOperation as exc:
                raise ValueError(f"UC-15.recovered: invalid balanced total decimal: {bal!r}") from exc
            require(bal_amount > 0, f"UC-15.recovered: balanced total must be positive: {bal!r}")
            r_exp_sha = _one_dom("uc15_accounting_export_sha")
            require(r_exp_sha["actual"] == r_exp_sha["expected"] == exp_sha,
                    f"UC-15.recovered: incorrect uc15_accounting_export_sha: {r_exp_sha!r}")
            r_settle = _one_dom("uc15_f21_settlement_source_visible")
            require(
                isinstance(r_settle["actual"], str) and _contains_field(r_settle["actual"], settlement_id),
                f"UC-15.recovered: uc15_f21_settlement_source_visible must include settlement_import_id: {r_settle!r}",
            )
        if item_id in {"UC-15.normal", "X10", "flow-sales", "flow-control"}:
            _validate_visible_fields(item_id, original_ids, assertions, allow_legacy_710=published_710)
        if item_id == "X10":
            _validate_x10_dual_control(original_ids, http_responses, assertions)
        _validate_business_dom_values(item_id, original_ids, assertions)
        if not published_710:
            _validate_readbacks(item_id, original_ids, http_responses, assertions, passed=True)
        if item_id == "UC-19.return":
            wi_asserts = [a for a in assertions if a.get("kind") == "http" and a.get("check") == "GET /api/v1/people/work-items"]
            require(
                len(wi_asserts) == 5 and all(str(a.get("actual")) == "200" for a in wi_asserts),
                f"UC-19.return: expected 5 passing GET /api/v1/people/work-items HTTP assertions, got {len(wi_asserts)}",
            )
            rec_data = [a for a in assertions if a.get("kind") == "data" and a.get("check") == "uc19_recuse_refreshed_unassigned"]
            asg_data = [a for a in assertions if a.get("kind") == "data" and a.get("check") == "uc19_assign_refreshed_new_assignee"]
            require(
                len(rec_data) == 1 and rec_data[0].get("actual") == {"revision": original_ids["recuse_revision"], "assignee_id": None},
                "UC-19.return: missing or mismatched uc19_recuse_refreshed_unassigned assertion",
            )
            require(
                len(asg_data) == 1 and asg_data[0].get("actual") == {"revision": original_ids["work_version"], "assignee_id": original_ids["reassigned_staff_id"]},
                "UC-19.return: missing or mismatched uc19_assign_refreshed_new_assignee assertion",
            )
        elif item_id == "F19":
            wi_asserts = [a for a in assertions if a.get("kind") == "http" and a.get("check") == "GET /api/v1/people/work-items"]
            require(
                len(wi_asserts) >= 1 and all(str(a.get("actual")) == "200" for a in wi_asserts),
                "F19: missing passing GET /api/v1/people/work-items HTTP assertion",
            )
        elif item_id == "X8":
            rec_check = f"GET /api/v1/operations/recovery/{original_ids['pending_refund_id']}"
            rec_asserts = [a for a in assertions if a.get("kind") == "http" and a.get("check") == rec_check]
            require(
                len(rec_asserts) >= 1 and all(str(a.get("actual")) == "200" for a in rec_asserts),
                f"X8: missing passing {rec_check} HTTP assertion",
            )
        elif item_id == "flow-sales":
            s02_asserts = [a for a in assertions if a.get("kind") == "http" and a.get("check") == "GET /api/v1/crm/sources/S02/cohorts"]
            require(
                len(s02_asserts) >= 1 and all(str(a.get("actual")) == "200" for a in s02_asserts),
                "flow-sales: missing passing GET /api/v1/crm/sources/S02/cohorts HTTP assertion",
            )

        allowed_roles = set(VALID_SYNTHETIC_ROLES)
        if item_id == "F06":
            s01_rules = [r for r in http_responses if r.get("method") == "GET" and r.get("path") == "/api/v1/crm/sources/S01" and r.get("status") == 200 and r.get("role") == "sales"]
            require(len(s01_rules) >= 1, "F06: missing GET /api/v1/crm/sources/S01 readback")
            get_opp_idx = next((idx for idx, r in enumerate(http_responses) if r.get("method") == "GET" and r.get("path") == f"/api/v1/crm/opportunities/{original_ids['opportunity_id']}" and r.get("status") == 200 and r.get("role") == "sales"), None)
            post_idx = next((idx for idx, r in enumerate(http_responses) if r.get("method") == "POST" and r.get("path") == f"/api/v1/crm/opportunities/{original_ids['opportunity_id']}/next-actions" and r.get("status") == 201 and r.get("role") == "sales"), None)
            require(get_opp_idx is not None and post_idx is not None and get_opp_idx < post_idx,
                    "F06: GET opportunity must precede POST next-actions")
            after_wl = [r for r in http_responses[post_idx + 1:] if r.get("method") == "GET" and r.get("path") == "/api/v1/crm/worklists" and r.get("status") == 200 and r.get("role") == "sales"]
            require(len(after_wl) >= 1, "F06: missing post-claim GET /api/v1/crm/worklists readback")
        if item_id == "X9":
            cross_id = original_ids.get("cross_tenant_identity")
            require(
                cross_id == SECOND_TENANT_KEY,
                f"X9: cross_tenant_identity must match injected second-tenant AML role {SECOND_TENANT_KEY!r}, got {cross_id!r}",
            )
            if "cross_tenant_id" in original_ids:
                require(
                    original_ids.get("cross_tenant_id") == SECOND_TENANT_ID,
                    f"X9: cross_tenant_id must equal {SECOND_TENANT_ID!r}, got {original_ids.get('cross_tenant_id')!r}",
                )
            assert isinstance(cross_id, str)
            require(
                cross_id in roles_used,
                f"X9: cross_tenant_identity {cross_id!r} was not actually used in roles_used: {roles_used}",
            )
            allowed_roles.add(cross_id)
            case_path = f"/api/v1/aml/cases/{original_ids['aml_case_id']}"
            sales_indices = [
                idx for idx, r in enumerate(http_responses)
                if r["method"] == "GET" and r["path"] == case_path
                and r["status"] in (403, 404) and r.get("expected") is True and r.get("role") == "sales"
            ]
            cross_indices = [
                idx for idx, r in enumerate(http_responses)
                if r["method"] == "GET" and r["path"] == case_path
                and r["status"] == 404 and r.get("expected") is True and r.get("role") == cross_id
            ]
            require(len(sales_indices) >= 1, f"X9: missing sales 403/404 response for {case_path}")
            require(len(cross_indices) >= 1, f"X9: missing second-tenant ({cross_id}) 404 response for {case_path}")
            require(
                any(si != ci for si in sales_indices for ci in cross_indices),
                "X9: sales denial and second-tenant 404 must be two distinct HTTP responses",
            )

        _validate_stateful_writes(item_id, original_ids, http_responses, contract)
        _validate_ui_steps(item_id, item, match_details=not published_710)
        _validate_expected_clauses(item_id, item, assertions, http_responses, roles_used)
        require(len(roles_used) >= 1, f"{item_id}: passed item requires roles_used")
        invalid_roles = [r for r in roles_used if r not in allowed_roles]
        require(not invalid_roles, f"{item_id}: invalid synthetic role(s) in roles_used: {invalid_roles}")
        missing_roles = sorted(set(contract["required_roles"]) - set(roles_used))  # type: ignore[arg-type]
        require(not missing_roles, f"{item_id}: missing required roles_used for contract: {missing_roles}")
        require(all(h.get("role") in roles_used for h in http_responses),
                f"{item_id}: every response requires an observed role in roles_used")
        # A GET / write / GET can have the same URL at both ends. Preserve
        # the observed order in addition to checking the semantic sequence.
        require(all(type(row.get("sequence")) is int and row["sequence"] == index
                    for index, row in enumerate(http_responses, 1)), f"{item_id}: reordered HTTP responses")
        require(screenshots.get("before") is not None, f"{item_id}: passed item missing before screenshot")
        require(screenshots.get("after") is not None, f"{item_id}: passed item missing after screenshot")
    elif status == "failed":
        _check_non_empty_str(item.get("first_failure_assertion"), f"{item_id}.first_failure_assertion")
        defect_class = item.get("defect_classification")
        require(
            defect_class in VALID_DEFECT_CLASSES,
            f"{item_id}.defect_classification invalid: {defect_class!r}",
        )
        has_shot = any(screenshots.get(slot) is not None for slot in ("before", "after", "failure"))
        require(has_shot, f"{item_id}: failed item requires at least one screenshot")
        product_card: str | None = None
        if defect_class == "product":
            product_card = _check_non_empty_str(item.get("product_card"), f"{item_id}.product_card")
        if item_id in KNOWN_PRODUCT_FAILURE_CARDS_AT_M:
            expected_card = KNOWN_PRODUCT_FAILURE_CARDS_AT_M[item_id]
            require(
                defect_class == "product",
                f"{item_id}: known M={EXPECTED_PRODUCT_SHA[:8]} failure must keep defect_classification='product', got {defect_class!r}",
            )
            require(
                product_card == expected_card,
                f"{item_id}: known M={EXPECTED_PRODUCT_SHA[:8]} failure must keep product_card={expected_card!r}, got {product_card!r}",
            )
    elif status == "not_run":
        _check_non_empty_str(item.get("not_run_reason"), f"{item_id}.not_run_reason")
        missing = item.get("missing_prerequisites")
        require(
            isinstance(missing, list) and len(missing) >= 1 and all(isinstance(m, str) and m.strip() for m in missing),
            f"{item_id}.missing_prerequisites must be a non-empty list of strings",
        )
        server_5xx = [r for r in http_responses if r["status"] >= 500]
        require(
            not server_5xx,
            f"{item_id}: not_run item masked observed 5xx HTTP error: "
            f"{server_5xx[0]['method']} {server_5xx[0]['path']} -> {server_5xx[0]['status']}"
            if server_5xx else "",
        )
        unexpected_4xx = [
            r for r in http_responses
            if 400 <= r["status"] < 500 and not _is_approved_expected_4xx(r, contract, original_ids, status)
        ]
        require(
            not unexpected_4xx,
            f"{item_id}: not_run item masked observed unexpected/unapproved 4xx HTTP error: "
            f"{unexpected_4xx[0]['method']} {unexpected_4xx[0]['path']} -> {unexpected_4xx[0]['status']}"
            if unexpected_4xx else "",
        )
        failing_assertions = [a for a in assertions if a["passed"] is False]
        require(
            not failing_assertions,
            f"{item_id}: not_run item masked failing assertion: {failing_assertions[0]['check']}"
            if failing_assertions else "",
        )
        handoff = item_id in NOT_RUN_REASONS or item_id == "flow-sales"
        blocked = str(item["not_run_reason"]).startswith(BLOCKED_REASON_PREFIX)
        if handoff and not published_710:
            _validate_not_run_handoff(item_id, item, contract)
        elif blocked:
            require(not assertions and not original_ids and not ui_interactions and not http_responses,
                    f"{item_id}: an item blocked by a prerequisite cannot claim evidence")
        if item_id == "X9" and original_ids.get("cross_tenant_identity") is not None:
            cross_id = original_ids.get("cross_tenant_identity")
            require(
                cross_id == SECOND_TENANT_KEY,
                f"X9: invalid cross_tenant_identity {cross_id!r} on not_run item (expected {SECOND_TENANT_KEY!r})",
            )

    _validate_screen_state_coverage(item_id, item, status, assertions)
    return item_id, status


HANDOFF_LINKS: tuple[tuple[str, str, tuple[tuple[str, str], ...]], ...] = (
    ("flow-private", "F12", (("contract_id", "contract_id"), ("portfolio_ref", "portfolio_ref"), ("workspace_version", "workspace_version"), ("authorization_version", "authorization_version"))),
    ("flow-private", "X2", (("contract_id", "contract_id"), ("authorization_id", "authorization_id"), ("workspace_version", "before_version"))),
    ("F01", "F14", (("support_case_id", "support_case_id"), ("complaint_id", "complaint_id"))),
    ("flow-standard", "flow-model", (("contract_id", "preceding_contract_id"),)),
    ("flow-model", "F05", (("report_version_id", "report_version_id"), ("bundle_manifest_sha256", "bundle_manifest_sha256"))),
    ("flow-model", "F10", (("application_id", "application_id"), ("contract_id", "upgrade_contract_id"))),
    ("flow-model", "KPI-valid_delivery_rate", (("receipt_id", "receipt_id"),)),
    ("flow-standard", "F13", (("customer_id", "customer_id"), ("contract_id", "contract_id"), ("customer_version", "customer_version"))),
    ("F13", "X4", (("customer_id", "customer_id"), ("contract_id", "original_contract_id"))),
    ("F10", "X4", (("rejected_application_id", "rejected_application_id"), ("contract_id", "original_contract_id"))),
    ("forms", "F15", (("payment_id", "payment_id"), ("invoice_line_id", "invoice_line_id"), ("invoice_version", "invoice_version"), ("recognition_id", "recognition_id"))),
    ("F08", "UC-15.recovered", (("payment_id", "payment_id"), ("recognition_id", "recognition_id"), ("revenue_run_id", "revenue_run_id"))),
    ("forms", "UC-15.recovered", (("payment_id", "payment_id"), ("recognition_id", "recognition_id"))),
    ("UC-15.return", "UC-15.recovered", (("settlement_import_id", "settlement_import_id"),)),
    ("UC-15.recovered", "F15", (("payment_id", "payment_id"), ("recognition_id", "recognition_id"))),
    ("UC-15.recovered", "UC-16.normal", (("payment_id", "payment_id"), ("recognition_id", "recognition_id"))),
    ("UC-15.recovered", "KPI-automatic_reconciliation_rate", (("settlement_import_id", "settlement_import_id"),)),
    ("UC-15.recovered", "F21", (("settlement_import_id", "settlement_import_id"),)),
    ("midnight", "F21", (("dates", "midnight_dates"),)),
    ("UC-16.entry", "F15", (("payment_id", "payment_id"), ("invoice_line_id", "invoice_line_id"), ("invoice_version", "invoice_version"))),
    ("UC-16.entry", "UC-16.normal", (("payment_id", "payment_id"), ("invoice_line_id", "invoice_line_id"))),
    ("UC-21.normal", "UC-16.recovered", (("kpi_refund_source_id", "refund_id"),)),
    ("UC-21.recovered", "UC-16.recovered", (("kpi_refund_source_id", "refund_id"),)),
    ("UC-16.return", "UC-21.return", (("refund_id", "refund_id"), ("recovery_version", "recovery_version"))),
    ("UC-16.normal", "F15", (("refund_id", "pending_id"), ("prepared_by", "pending_prepared_by"), ("approved_by", "pending_approved_by"))),
    ("UC-16.recovered", "F15", (("refund_id", "refund_id"), ("refund_version", "refund_version"), ("journal_id", "journal_id"))),
    ("UC-16.recovered", "KPI-refund_completion_time", (("refund_id", "refund_id"),)),
    ("UC-17.recovered", "F16", (("aml_case_id", "aml_case_id"), ("case_version", "aml_version"), ("payment_id", "referred_payment_id"))),
    ("UC-17.recovered", "flow-control", (("aml_case_id", "aml_case_id"), ("payment_id", "referred_payment_id"))),
    ("UC-17.recovered", "X9", (("aml_case_id", "aml_case_id"), ("payment_id", "payment_id"))),
    ("F16", "flow-control", (("referred_payment_id", "referred_payment_id"), ("aml_case_id", "aml_case_id"))),
    ("forms", "flow-control", (("payment_id", "payment_id"),)),
    ("UC-20.recovered", "flow-control", (("audit_plan_id", "audit_plan_id"), ("evidence_pack_sha256", "evidence_pack_sha256"))),
    ("UC-20.recovered", "F18", (("audit_plan_id", "audit_plan_id"), ("finding_id", "finding_id"), ("version", "version"), ("report_sha256", "report_sha256"), ("evidence_pack_sha256", "evidence_pack_sha256"))),
    ("UC-16.entry", "UC-16.exception", (("payment_id", "payment_id"),)),
    ("UC-16.normal", "UC-16.exception", (("refund_id", "refund_id"), ("refund_version", "before_version"))),
    ("UC-16.exception", "UC-16.return", (("refund_id", "refund_id"),)),
    ("UC-17.entry", "UC-17.normal", (("aml_case_id", "aml_case_id"), ("payment_id", "payment_id"), ("aml_version", "before_version"))),
    ("UC-17.normal", "UC-17.exception", (("aml_case_id", "aml_case_id"), ("payment_id", "payment_id"), ("aml_version", "case_version"))),
    ("UC-17.exception", "UC-17.return", (("aml_case_id", "aml_case_id"), ("payment_id", "payment_id"), ("case_version", "before_version"))),
    ("UC-17.return", "UC-17.recovered", (("aml_case_id", "aml_case_id"), ("payment_id", "payment_id"), ("case_version", "before_version"))),
    ("UC-18.entry", "UC-18.return", (("material_id", "material_id"), ("version", "before_version"), ("revision_sha256", "returned_sha256"))),
    ("UC-18.return", "UC-18.exception", (("material_id", "material_id"), ("material_version", "version"), ("revised_revision_sha256", "revision_sha256"))),
    ("UC-18.exception", "UC-18.normal", (("material_id", "material_id"), ("version", "before_version"), ("revision_sha256", "approved_revision_sha256"))),
    ("UC-18.exception", "F17", (("material_id", "material_id"),)),
    ("UC-18.return", "UC-18.normal", (("material_id", "material_id"), ("material_version", "before_version"), ("revised_revision_sha256", "approved_revision_sha256"))),
    ("UC-18.normal", "UC-18.recovered", (("material_id", "material_id"), ("use_id", "use_id"), ("approved_revision_sha256", "approved_revision_sha256"), ("creator_id", "creator_id"), ("reviewer_id", "reviewer_id"), ("material_version", "version"))),
    ("UC-18.recovered", "flow-control", (("material_id", "material_id"),)),
    ("UC-18.recovered", "F17", (("material_id", "material_id"), ("use_id", "use_id"), ("version", "material_version"))),
    ("UC-19.entry", "UC-19.normal", (("staff_id", "staff_id"),)),
    ("UC-19.normal", "UC-19.exception", (("staff_id", "staff_id"), ("change_id", "change_id"), ("change_version", "change_version"), ("people_version", "people_version"), ("period", "period"))),
    ("UC-19.exception", "UC-19.return", (("report_version_id", "report_version_id"), ("work_version", "before_work_version"), ("staff_id", "original_assignee_id"))),
    ("UC-19.normal", "UC-19.recovered", (("staff_id", "staff_id"), ("change_id", "change_id"), ("change_version", "before_change_revision"))),
    ("UC-19.exception", "UC-19.recovered", (("staff_id", "staff_id"), ("change_id", "change_id"), ("people_version", "before_staff_revision"))),
    ("UC-19.entry", "F19", (("staff_id", "staff_id"), ("qualification_change_id", "qualification_change_id"), ("qualification_effective_at", "qualification_effective_at"), ("qualification_valid_until", "qualification_valid_until"), ("review_due_at", "review_due_at"))),
    ("UC-19.recovered", "F19", (("staff_id", "staff_id"), ("change_id", "change_id"), ("people_version", "people_version"), ("change_version", "change_version"))),
    ("UC-19.return", "F19", (("report_version_id", "report_version_id"), ("reassigned_staff_id", "reassigned_staff_id"), ("work_version", "work_version"))),
    ("UC-20.entry", "UC-20.normal", (("audit_plan_id", "audit_plan_id"), ("version", "before_version"))),
    ("UC-20.entry", "F18", (("sample_id", "sample_id"),)),
    ("UC-20.normal", "UC-20.exception", (("audit_plan_id", "audit_plan_id"), ("finding_id", "finding_id"), ("version", "before_version"))),
    ("UC-20.exception", "UC-20.return", (("audit_plan_id", "audit_plan_id"), ("finding_id", "finding_id"), ("version", "before_version"))),
    ("UC-20.return", "UC-20.recovered", (("audit_plan_id", "audit_plan_id"), ("finding_id", "finding_id"), ("version", "before_version"))),
    ("UC-20.recovered", "flow-control", (("audit_plan_id", "audit_plan_id"), ("version", "audit_plan_version"), ("evidence_pack_sha256", "evidence_pack_sha256"))),
    ("UC-20.normal", "UC-20.recovered", (("evidence_pack_sha256", "evidence_pack_sha256"),)),
    ("UC-21.entry", "UC-21.normal", (("unknown_delivery", "unknown_delivery"),)),
    ("UC-21.normal", "UC-21.exception", (("unknown_delivery", "unknown_delivery"), ("recovery_version", "before_version"))),
)


def _has_handoff_link(item_id: str, other_id: str, key_a: str, key_b: str) -> bool:
    for src, dst, pairs in HANDOFF_LINKS:
        if src == item_id and dst == other_id and (key_a, key_b) in pairs:
            return True
        if dst == item_id and src == other_id and (key_b, key_a) in pairs:
            return True
    return False


SEVEN_SCREEN_STATES: tuple[str, ...] = ("正常", "空清單", "載入中", "權限不足", "例外", "結果未知", "恢復")

SCREEN_STATE_COVERAGE: dict[str, dict[str, object]] = {
    "F02": {
        "verified": {
            "正常": {"checks": ("F02_visible", "F02_v1_digest", "F02_v2_digest", "F02_pending_product", "F02_approved"), "summary": "兩版型錄快照、待產品核對與三方依序核准上架"},
            "例外": {"checks": ("F02_quarantined", "F02_quarantined_state"), "summary": "異常來源快照顯示來源／績效隔離且無上架按鈕"},
            "恢復": {"checks": ("F02_paused", "F02_listing_paused"), "summary": "核准後暫停上架，不回退舊版"},
        },
        "unverified": {
            "空清單": "合成環境預置兩筆型錄快照，未提供清空後空清單狀態",
            "載入中": "未於受控 Windows Edge 凍結網路觀測載入中過渡文字",
            "權限不足": "未切換無型錄權限角色驗證拒讀畫面",
            "結果未知": "型錄審查為同步模擬寫入，未觸發外部結果未知",
        },
    },
    "F04": {
        "verified": {
            "正常": {"checks": ("F04_visible", "F04_event_visible", "F04_assigned", "F04_review"), "summary": "決策來源、補證與指派研究覆核"},
            "例外": {"checks": ("F04_source", "F04_cannot_take"), "summary": "異雜湊衝突隔離且不可接手"},
            "恢復": {"checks": ("F04_received_once", "F04_history"), "summary": "補證案重啟、補件並留存歷史"},
        },
        "unverified": {
            "空清單": "合成環境含預置衝突／退件決策，未驗空佇列",
            "載入中": "未於實機凍結網路觀測載入中過渡狀態",
            "權限不足": "未切換非研究角色驗證拒讀畫面",
            "結果未知": "決策案件為內部狀態機，無外部逾時未知結果",
        },
    },
    "F06": {
        "verified": {
            "正常": {"checks": ("F06_visible", "F06_consent", "F06_claimed"), "summary": "業務檢視同意證據並接手所派商機"},
        },
        "unverified": {
            "空清單": "合成環境預置商機，未驗空清單畫面",
            "載入中": "未於實機凍結網路觀測載入中狀態",
            "權限不足": "未另切換無 CRM 權限角色驗拒讀（亦未於目前條件驗雙業務互隔離）",
            "例外": "未於本畫面注入重複抑制／撤回同意例外",
            "結果未知": "商機接手為同步 API，無外部結果未知狀態",
            "恢復": "未於本畫面觸發錯誤後重試恢復",
        },
    },
    "F07": {
        "verified": {
            "正常": {"checks": ("F07_visible", "F07_cohort", "F07_sample"), "summary": "切換來源／規則版本檢視成熟 cohort 樣本與分母"},
        },
        "unverified": {
            "空清單": "未切至無樣本來源驗證空清單畫面",
            "載入中": "未於實機凍結網路觀測載入中狀態",
            "權限不足": "未於本畫面切換無績效權限角色驗證拒讀",
            "例外": "合成環境缺雙版成熟分母比較與分母不足顯示測試",
            "結果未知": "績效查詢為唯讀聚合，無外部結果未知狀態",
            "恢復": "未於本畫面觸發載入失敗後重試恢復",
        },
    },
    "F08": {
        "verified": {
            "正常": {"checks": ("F08_visible", "F08_trace_recognition_run", "F08_trace_amounts", "F08_revenue_visible"), "summary": "對帳原款扣費與入帳認列批次查詢"},
            "例外": {"checks": ("uc15_original_source",), "summary": "未配對 1200 TWD 差異獨立列示"},
            "恢復": {"checks": ("uc15_returned_recorded", "uc15_returned_evidence"), "summary": "覆核員採認時差並重讀同差異證據"},
        },
        "unverified": {
            "空清單": "合成環境含預置對帳差異，未驗空清單畫面",
            "載入中": "未於實機凍結網路觀測載入中狀態",
            "權限不足": "未於本項切換非財會角色驗證拒讀（另見 UC-15.entry 財務讀契約 403）",
            "結果未知": "對帳覆核為同步命令，無外部結果未知狀態",
        },
    },
    "F09": {
        "verified": {
            "正常": {"checks": ("F09_sales_plan_visible", "F09_capacity"), "summary": "模型月費 1200.00 TWD 與容量 10 個模型"},
            "權限不足": {"checks": ("F09_sales_queue_denied", "F09_sales_cannot_order", "F09_no_price_edit_input"), "summary": "業務無申辦佇列權限、無下單鈕且無改價輸入欄"},
            "例外": {"checks": ("F09_no_disabled_purchase",), "summary": "未核定停用方案無購買按鈕"},
        },
        "unverified": {
            "空清單": "合成目錄含有效與停用方案，未驗空清單狀態",
            "載入中": "未於實機凍結網路觀測載入中狀態",
            "結果未知": "方案目錄為唯讀查詢，無外部結果未知狀態",
            "恢復": "未於本畫面觸發錯誤後重試恢復",
        },
    },
    "F11": {
        "verified": {
            "正常": {"checks": ("F11_visible", "F11_delivered_id", "F11_delivered", "F11_accepted_id", "F11_accepted", "F11_receipt", "F11_entitlement"), "summary": "分別檢視已送達與已受理原件、回執及權益快照"},
            "結果未知": {"checks": ("F11_unknown_id", "F11_unknown", "F11_unknown_notice"), "summary": "結果未知原件顯示僅查詢不重送提示"},
            "恢復": {"checks": ("F11_replacement_id", "F11_correction", "F11_publication", "F11_publication_state", "F11_withdrawn_publication", "F11_withdrawn_state"), "summary": "更正連結與原發布的已更正狀態，另一筆發布的撤回狀態（兩者互斥，同筆未驗）"},
        },
        "unverified": {
            "空清單": "合成環境含預置交付列，未驗空清單畫面",
            "載入中": "未於實機凍結網路觀測載入中狀態",
            "權限不足": "未於本項切換非授權角色驗拒讀（另見 X7）",
            "例外": "未於本項單獨檢視 expired/failed 失敗交付列",
        },
    },
    "F12": {
        "verified": {
            "正常": {"checks": ("F12_contract_visible", "F12_portfolio_visible", "F12_history", "F12_withdraw"), "summary": "顧問與乙檢視親帶契約、投組、授權履歷與撤回鈕"},
            "空清單": {"checks": ("F12_member_a_isolated", "F12_member_a_no_b_contract"), "summary": "會員甲看到「目前沒有可檢視的親帶契約」且無乙契約"},
            "權限不足": {"checks": ("F12_member_a_no_b_contract",), "summary": "會員甲不可見會員乙之專屬投組契約"},
            "結果未知": {"checks": ("F12_member_report_visible",), "summary": "回報區明確顯示「執行狀態未知」區別採納與成交"},
        },
        "unverified": {
            "載入中": "未於實機凍結網路觀測載入中狀態",
            "例外": "未於本項觸發授權政策過期或錯誤碼（撤權見 X2）",
            "恢復": "未於本項觸發讀取失敗後重試恢復",
        },
    },
    "F13": {
        "verified": {
            "正常": {"checks": ("F13_visible", "F13_contract", "F13_sources"), "summary": "搜尋合成客戶甲並展開六來源安全摘要"},
            "權限不足": {"checks": ("F13_cross_customer_denied", "F13_no_residual"), "summary": "會員乙跨戶讀取顯示無權限且無殘留資料"},
        },
        "unverified": {
            "空清單": "合成環境含客戶甲與六來源資料，未驗無結果搜尋",
            "載入中": "未於實機凍結網路觀測載入中狀態",
            "例外": "F13 目前於固定 M=7253c900 保留已知產品缺陷 UX4-PROFILE（訊號 #710 15/14；DEV-10 18/17）",
            "結果未知": "Customer 360 為內部唯讀彙總，無外部結果未知狀態",
            "恢復": "未於本項觸發來源異常後重試恢復",
        },
    },
    "F14": {
        "verified": {
            "正常": {"checks": ("F14_visible", "F14_inbound_visible", "F14_response_draft"), "summary": "切換顧問與行政佇列、附加來訊並建立回覆草稿"},
            "例外": {"checks": ("F14_internal_note_separated", "F14_timeline_internal_separated", "F14_handoff_visible"), "summary": "內部筆記與對客時間軸隔離，投訴移交獨立處理"},
        },
        "unverified": {
            "空清單": "合成環境預置客服案與申訴案，未驗空佇列",
            "載入中": "未於實機凍結網路觀測載入中狀態",
            "權限不足": "未切換無客服權限角色驗拒讀",
            "結果未知": "未觸發外寄訊息結果未知（不實際對客寄送）",
            "恢復": "未於本項觸發錯誤後重試恢復",
        },
    },
    "F16": {
        "verified": {
            "正常": {"checks": ("aml_restricted_heading", "F16_payment", "F16_supervisor_case"), "summary": "專責與主管依原付款查閱同版 AML 受限案"},
            "權限不足": {"checks": ("sales_neutral_panel", "F16_no_attachments"), "summary": "業務僅見申請檢核狀態中性面板且無附件連結"},
        },
        "unverified": {
            "空清單": "合成環境已執行轉介，未驗空清單狀態",
            "載入中": "未於實機凍結網路觀測載入中狀態",
            "例外": "未於本畫面單獨注入讀取失敗錯誤狀態（亦未驗名單命中）",
            "結果未知": "AML 案件查詢為內部受限 API，無外部結果未知狀態",
            "恢復": "未於本畫面觸發錯誤後重試恢復",
        },
    },
    "F17": {
        "verified": {
            "正常": {"checks": ("F17_policy_heading", "F17_dedicated_member_portfolio"), "summary": "已核定之親帶服務閘門維持允許顯示與啟用"},
            "例外": {"checks": ("F17_policy_tbd", "F17_reviewed_policy", "F17_maker", "F17_checker"), "summary": "送審中／退回制度顯示公司核定 TBD 並關閉顯示與啟用"},
        },
        "unverified": {
            "空清單": "合成環境含預置素材與制度版次，未驗空清單",
            "載入中": "未於實機凍結網路觀測載入中狀態",
            "權限不足": "未於本項切換非合規角色驗拒讀（見 UC-18.exception）",
            "結果未知": "制度與素材覆核為同步命令，無外部結果未知狀態",
            "恢復": "未於本項驗證退修後重新核定開放閘門",
        },
    },
    "F18": {
        "verified": {
            "正常": {"checks": ("audit_plans_heading", "F18_event", "F18_evidence_pack", "F18_paper", "F18_report", "F18_reviewed_report"), "summary": "內稽與複查員查閱抽樣原證據、證據包、底稿與董事會報告"},
            "權限不足": {"checks": ("F18_owner_cannot_close",), "summary": "受查責任人畫面無「提交獨立複查」按鈕"},
            "恢復": {"checks": ("F18_remediation_actor", "F18_close_review_actor", "F18_owner_sees_closed_finding"), "summary": "驗證補正與複查結案 actor_id 相異且受查人可見已結案"},
        },
        "unverified": {
            "空清單": "合成環境含預置稽核計畫與缺失，未驗空工作區",
            "載入中": "未於實機凍結網路觀測載入中狀態",
            "例外": "未於本項注入讀取失敗或逾時錯誤",
            "結果未知": "稽核證據包為內部封存，無外部結果未知狀態",
        },
    },
    "F19": {
        "verified": {
            "正常": {"checks": ("F19_visible", "F19_person", "F19_approved", "F19_change"), "summary": "人資檢視人員版次與已核准交易申報紀錄"},
        },
        "unverified": {
            "空清單": "合成環境含預置人員清單，未驗空清單狀態",
            "載入中": "未於實機凍結網路觀測載入中狀態",
            "權限不足": "未於本項切換非授權角色驗拒讀",
            "例外": "利衝拒簽於 UC-19.exception 驗證；F19 本項未單獨注入資格過期錯誤狀態",
            "結果未知": "人員異動為同步命令，無外部結果未知狀態",
            "恢復": "迴避改派與資格期效果於 UC-19.return 及 F19 驗證（缺 dev10 夾具時退回 not_run）",
        },
    },
    "F21": {
        "verified": {
            "正常": {"checks": ("snapshot", "metric", "source version", "denominator", "drill heading", "kpi_bound_source_visible", "destination heading", "source route", "return to F21", "F21_midnight_before_snapshot", "F21_midnight_before_total", "F21_midnight_after_snapshot", "F21_midnight_after_total"), "summary": "套用期間、下鑽回跳並切換台北午夜前後期間"},
            "權限不足": {"checks": ("f21_denied_visible", "no metrics or records after denial"), "summary": "合規覆核員遭拒讀且零指標與明細殘留"},
            "例外": {"checks": ("F21_unavailable_metric", "F21_unavailable_completeness"), "summary": "缺值指標顯示「不可計算」而非 0"},
        },
        "unverified": {
            "空清單": "未於本項查詢無任何來源紀錄之空白日期區間",
            "載入中": "未於實機凍結網路觀測載入中狀態",
            "結果未知": "KPI 為唯讀查詢，無外部結果未知狀態",
            "恢復": "未於本項觸發 API 失敗後重試恢復",
        },
    },
}


def _strip_clause_punct(text: str) -> str:
    return re.sub(r"[，。；、：\s]+", "", text)


def _clause(
    clause: str,
    checks: tuple[str, ...],
    source: str,
    roles: tuple[str, ...],
    http: tuple[tuple[str, str, str | None], ...] = (),
    handoff_proof: tuple[str, tuple[str, str]] | None = None,
) -> dict[str, object]:
    entry: dict[str, object] = {
        "clause": clause,
        "checks": checks,
        "source": source,
        "roles": roles,
        "http": http,
    }
    if handoff_proof is not None:
        entry["handoff_proof"] = handoff_proof
    return entry


def _build_expected_clauses(
    remaining_ids: tuple[str, ...],
    manual_matrix: dict[str, dict[str, object]],
) -> dict[str, dict[str, object]]:
    clauses_map: dict[str, tuple[dict[str, object], ...]] = {}

    # 13 KPI items
    for item_id in remaining_ids:
        if not item_id.startswith("KPI-"):
            continue
        metric_id = item_id[4:]
        role = str(manual_matrix[item_id]["role"])
        exp = str(manual_matrix[item_id]["expected"])
        if metric_id == "valid_delivery_rate":
            clauses_map[item_id] = (
                _clause(
                    "同事件回執僅計一次",
                    ("kpi_bound_source_visible", "kpi_receipt_dom_count"),
                    "F21 下鑽 .analytics-drill M09 delivery_receipt 與實機回執數",
                    (role,),
                    (("GET", rf"^/api/v1/analytics/metrics/{re.escape(metric_id)}/records$", role),),
                    ("flow-model", ("receipt_id", "receipt_id")),
                ),
                _clause(
                    "依本輪期間重算分母",
                    ("metric", "denominator", "completeness", "source version", "drill heading", "destination heading", "return to F21", "no metrics or records after denial"),
                    "F21 指標列、來源明細與越權拒絕",
                    (role, "compliance-reviewer"),
                    (("GET", r"^/api/v1/analytics/metrics$", role), ("GET", r"^/api/v1/analytics/metrics$", "compliance-reviewer")),
                ),
            )
        else:
            tail = exp.split("。", 1)[1]
            tail_checks: tuple[str, ...] = ("drill heading", "source version", "denominator")
            tail_http: tuple[tuple[str, str, str | None], ...] = (
                ("GET", rf"^/api/v1/analytics/metrics/{re.escape(metric_id)}/records$", role),
            )
            tail_proof: tuple[str, tuple[str, str]] | None = None
            tail_source = "F21 下鑽 .analytics-drill 來源明細"
            if metric_id == "refund_completion_time":
                tail_checks = ("kpi_bound_source_visible", "destination", "source route")
                tail_http = (
                    ("GET", rf"^/api/v1/analytics/metrics/{re.escape(metric_id)}/records$", role),
                    ("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", "finance-operator"),
                )
                tail_proof = ("UC-16.recovered", ("refund_id", "refund_id"))
                tail_source = "F21 下鑽 M14 refund_request 與原退款 impact"
            elif metric_id == "automatic_reconciliation_rate":
                tail_checks = ("kpi_bound_source_visible", "drill heading")
                tail_proof = ("UC-15.recovered", ("settlement_import_id", "settlement_import_id"))
                tail_source = "F21 下鑽 M14 settlement_import 原結算批號"
            elif metric_id == "service_cost_per_customer":
                tail_checks = ("kpi_bound_source_visible", "metric", "completeness")
                tail_source = "F21 下鑽 M13 履約來源與「不可計算」缺值呈現"
            clauses_map[item_id] = (
                _clause(
                    "指標與當輪明細可互查",
                    ("metric", "denominator", "completeness", "source version", "drill heading", "destination heading", "return to F21", "no metrics or records after denial"),
                    "F21 指標列、來源下鑽、回跳與越權拒絕",
                    (role, "compliance-reviewer"),
                    (("GET", r"^/api/v1/analytics/metrics$", role), ("GET", r"^/api/v1/analytics/metrics$", "compliance-reviewer")),
                ),
                _clause(tail, tail_checks, tail_source, (role,), tail_http, tail_proof),
            )

    # 5 Interactions
    clauses_map["keyboard"] = (
        _clause("焦點可見且不搶回", ("keyboard_tab_order_recorded", "keyboard_after_query_return_ok", "keyboard_return_focus_visible"), "F01/F20 鍵盤 Tab 序與返回焦點", ("service-agent", "delivery-operator"), (("GET", r"^/api/v1/operations/recovery$", "delivery-operator"), ("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", "delivery-operator"))),
    )
    clauses_map["forms"] = (
        _clause("拒絕保留輸入", ("forms_blank_error", "forms_format_error_preserved", "forms_format_input_kept", "forms_missing_recognition", "forms_cross_field_input_kept"), "F03/F10/F15 欄位錯誤提示與保留原輸入值", ("member-a", "finance-operator"), (("POST", r"^/api/v1/subscriptions/applications$", "member-a"), ("POST", r"^/api/v1/finance/refunds/preview$", "finance-operator"))),
        _clause("改正才可送", ("forms_corrected_preview_receipt", "forms_f15_visible", "refund_preview_sha256"), "F15 修正認列後退款試算回執與 preview_sha256", ("finance-operator",), (("POST", r"^/api/v1/finance/refunds/preview$", "finance-operator"),)),
    )
    clauses_map["handoff"] = (
        _clause("自核或失效皆拒絕", ("maker_cannot_self_approve_refund", "checker_sees_approval_control", "handoff_unauthorized_denied", "handoff_stale_version_412_visible", "handoff_complaint_section", "handoff_complaint_queue"), "退款自核/越權 403、恢復 412 與申訴交接佇列", ("finance-operator", "finance-checker", "sales", "delivery-operator", "service-supervisor"), (("GET", r"^/api/v1/finance/refunds/([^/]+)(?:/impact)?$", "sales"), ("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", "delivery-operator"))),
    )
    clauses_map["receipts"] = (
        _clause("精確簽版與逐人回執一致", ("receipts_model_version", "receipts_bundle_sha", "receipts_publication_visible", "receipts_model_delivery", "audit_plans_heading", "receipts_audit_pack_sha", "receipts_audit_events_visible", "receipts_outbox", "receipts_audit_pack_sha_valid"), "F05 簽版、發布、交付、稽核封包重算 SHA-256 與 outbox", ("analyst", "service-agent", "delivery-operator", "internal-auditor"), (("GET", r"^/api/v1/report-versions/([^/]+)$", "analyst"), ("GET", r"^/api/v1/publications/([^/]+)$", "service-agent"), ("GET", r"^/api/v1/deliveries$", "delivery-operator"), ("GET", r"^/api/v1/audit/plans/([^/]+)$", "internal-auditor"), ("GET", r"^/api/v1/audit/events$", "internal-auditor"))),
    )
    clauses_map["midnight"] = (
        _clause("排他迄日與三筆收款相符", ("midnight:before:total", "midnight:after:total", "midnight:midnight:total", "midnight:midnight:payment_ids", "cost:sum", "revenue:posted:3:total"), "F21 台北午夜前後/跨日實收與 M14 已過帳批次", ("finance-operator",), (("GET", r"^/api/v1/analytics/metrics$", "finance-operator"), ("GET", r"^/api/v1/analytics/service-economics$", "finance-operator"), ("GET", r"^/api/v1/finance/revenue-runs/([^/]+)$", "finance-operator"))),
    )

    # 5 Flows
    clauses_map["flow-model"] = (
        _clause("同甲原約接新約", ("f03_suitability_detail", "upgrade_effective", "upgrade_contract_href", "model_preceding_contract", "legendflow_sync", "customer_360_visible"), "F03 評估、升級申辦原約/新約連結與 Customer 360", ("suitability-reviewer", "member-a", "cms-operator"), (("GET", r"^/api/v1/subscriptions/applications/([^/]+)$", "member-a"), ("GET", r"^/api/v1/customers/([^/]+)/360$", "cms-operator")), ("flow-standard", ("preceding_contract_id", "contract_id"))),
        _clause("模型事件到唯一受理", ("model_decision_inbox_visible", "model_version_visible", "model_bundle_visible", "model_publication_visible", "model_pub_single_delivery", "model_delivery_visible", "model_delivery_state", "model_delivery_receipt"), "決策事件、簽章版、發布、唯一交付數=1、delivered 狀態與回執/事件", ("research-supervisor", "analyst", "service-agent", "delivery-operator"), (("GET", r"^/api/v1/decision-cases/([^/]+)$", "research-supervisor"), ("GET", r"^/api/v1/report-versions/([^/]+)$", "analyst"), ("GET", r"^/api/v1/publications/([^/]+)$", "service-agent"), ("GET", r"^/api/v1/deliveries$", "delivery-operator"))),
    )
    clauses_map["flow-standard"] = (
        _clause("甲同服務履約 35 分鐘", ("standard_customer", "fulfillment_35_min", "fulfillment_contract_service", "cost_unavailable_no_invented_rate", "standard_cost_drill_visible"), "Customer 360、F14 35 分鐘工時與 F21 每戶成本不可計算來源", ("cms-operator", "analyst-signer", "service-supervisor"), (("GET", r"^/api/v1/customers/([^/]+)/360$", "cms-operator"), ("GET", r"^/api/v1/service-cases/([^/]+)$", "analyst-signer"), ("GET", r"^/api/v1/analytics/metrics/service_cost_per_customer/records$", "service-supervisor"))),
    )
    clauses_map["flow-private"] = (
        _clause("乙原授權連同一事件及收件人", ("advisor_sees_portfolio", "supervisor_sees_portfolio", "private_auth_history_visible", "private_adoption_not_execution", "member_a_isolated", "private_version_visible", "private_bundle_visible", "private_delivery_visible"), "F12 授權履歷、甲隔離、補研簽版與乙單筆交付", ("member-portfolio-advisor", "member-portfolio-supervisor", "member-b", "member-a", "analyst", "delivery-operator"), (("GET", r"^/api/v1/member-portfolio-workspaces/([^/]+)$", "member-b"), ("GET", r"^/api/v1/member-portfolio-workspaces$", "member-a"), ("GET", r"^/api/v1/deliveries$", "delivery-operator"))),
    )
    clauses_map["flow-sales"] = (
        _clause("分派本身不計獎金", ("worklist_s01_visible", "funnel_screening_visible", "sales_cohort_version", "sales_mature_cohort_visible"), "S01-S07 工作清單、篩選品質與成熟 cohort 分母", ("sales-supervisor",), (("GET", r"^/api/v1/crm/sources/S01/cohorts$", "sales-supervisor"),)),
        _clause("原商機另追成交", ("sales_opportunity_visible", "sales_opportunity_converted", "sales_upgrade_denominator_visible", "sales_renewal_denominator_visible", "sales_economics_visible", "sales_contribution_visible"), "業務機會已轉換、升級/續約分母與收入貢獻", ("sales", "sales-supervisor", "finance-operator"), (("GET", r"^/api/v1/crm/opportunities/([^/]+)$", "sales"), ("GET", r"^/api/v1/analytics/service-economics$", "finance-operator"))),
    )
    clauses_map["flow-control"] = (
        _clause("原付款連退款及 AML 轉介", ("flow_control_payment", "flow_control_economics", "flow_control_refund", "flow_control_commission_trace", "flow_control_commission_row_count", "flow_control_commission_reversal_visible", "flow_control_commission_run_visible", "flow_control_commission_recipient_visible", "flow_control_commission_reversal_amount_visible", "flow_control_aml_case", "flow_control_sales_neutral_aml"), "付款追溯、退款分錄、獎金沖回與 AML 受限/中性視圖", ("finance-operator", "aml-officer", "sales"), (("GET", r"^/api/v1/finance/payments/([^/]+)/trace$", "finance-operator"), ("GET", r"^/api/v1/commissions/refunds/([^/]+)/trace$", "finance-operator"), ("GET", r"^/api/v1/aml/cases$", "aml-officer"), ("GET", r"^/api/v1/aml/check-statuses$", "sales"))),
        _clause("封包有獨立覆核", ("flow_control_material_visible", "flow_control_audit_pack_sha", "flow_control_audit_independent_review", "flow_control_people_visible", "flow_control_recovery_visible"), "素材 v2、稽核證據包 SHA-256、資格與恢復清單", ("compliance-reviewer", "internal-auditor", "compliance-supervisor", "finance-checker"), (("GET", r"^/api/v1/audit/plans/([^/]+)$", "internal-auditor"), ("GET", r"^/api/v1/people/staff$", "compliance-supervisor"))),
    )

    # 21 Screens
    clauses_map["F01"] = (
        _clause("service-agent-2 退回 support.draft", ("F01_draft", "F01_returned", "F01_approval_id"), "F14 回覆草稿核定退回紀錄與 approval_id", ("service-agent-2",), (("POST", r"^/api/v1/service-response-drafts/([^/]+)/approval$", "service-agent-2"),)),
        _clause("service-supervisor 指派 complaint", ("F01_assigned",), "F14 申訴指派獨立承辦 header", ("service-supervisor",), (("POST", r"^/api/v1/service-cases/([^/]+)/assignment$", "service-supervisor"),)),
        _clause("返回不搶焦點", ("F01_visible", "F01_filter_preserved", "F01_return_focus_scroll", "F01_focus_during_loading", "F01_user_focus"), "F01 工作清單篩選、捲動與載入中移焦結果", ("service-agent",), (("GET", r"^/api/v1/work-items$", "service-agent"),)),
    )
    clauses_map["F02"] = (
        _clause("隔離版無上架動作", ("F02_quarantined", "F02_quarantined_state", "F02_isolated_id"), "F02 快照 v1 狀態「來源／績效隔離」與按鈕數=0", ("research-supervisor",), (("GET", r"^/api/v1/catalog/portfolios$", "research-supervisor"),)),
        _clause("新版待產品驗證", ("F02_pending_product", "F02_listing_pending_product", "F02_pending_research", "F02_pending_compliance", "F02_approved", "F02_paused"), "F02 快照 v2 初始「待產品核對／尚未上架」與三方審查流程", ("product-operator", "research-supervisor", "compliance-reviewer"), (("POST", r"^/api/v1/catalog/portfolios/([^/]+)/reviews$", "product-operator"), ("POST", r"^/api/v1/catalog/portfolios/([^/]+)/reviews$", "research-supervisor"), ("POST", r"^/api/v1/catalog/portfolios/([^/]+)/reviews$", "compliance-reviewer"))),
    )
    clauses_map["F03"] = (
        _clause("輸入甲 customer_id 後符合", ("F03_visible", "F03_eligible_visible"), "F03 查詢客戶甲後「符合資格」模型列", ("suitability-reviewer",), (("GET", r"^/api/v1/customers/([^/]+)/portfolio-matching$", "suitability-reviewer"),)),
        _clause("排除及待確認分列", ("F03_exclusion_visible", "F03_needs_review_visible"), "F03「已排除」與「需釐清」相異模型列", ("suitability-reviewer",), (("GET", r"^/api/v1/customers/([^/]+)/portfolio-matching$", "suitability-reviewer"),)),
    )
    clauses_map["F04"] = (
        _clause("衝突無法接手", ("F04_visible", "F04_source", "F04_cannot_take"), "F04 異 hash 隔離中與接手按鈕數=0", ("research-supervisor",), (("GET", r"^/api/v1/decision-cases/([^/]+)$", "research-supervisor"),)),
        _clause("補證案可退來源", ("F04_before", "F04_after", "F04_received_once", "F04_event_visible", "F04_assigned", "F04_review", "F04_review_href", "F04_history"), "F04 補證案重啟、補研、指派與研究覆核連結", ("research-supervisor",), (("POST", r"^/api/v1/decision-cases/([^/]+)/actions$", "research-supervisor"),)),
    )
    clauses_map["F05"] = (
        _clause("異人審查及簽驗對應精確版本", ("F05_visible", "f05_source_download_sha256", "f05_diff_visible", "f05_signer_preview_visible", "f05_signed_version", "f05_signed_bundle", "f05_signed_report"), "F05 草稿編修、專業/法遵覆核、簽署預覽與既簽包摘要", ("analyst", "analyst-reviewer", "compliance-reviewer", "analyst-signer"), (("POST", r"^/api/v1/review-cases/([^/]+)/research-versions/([^/]+)/review$", "analyst-reviewer"), ("POST", r"^/api/v1/review-cases/([^/]+)/research-versions/([^/]+)/review$", "compliance-reviewer"), ("GET", r"^/api/v1/report-versions/([^/]+)$", "analyst-signer"))),
    )
    clauses_map["F06"] = (
        _clause("每個人只見自己商機", ("F06_visible", "F06_consent", "F06_before", "F06_claimed"), "F06 來源清單同意證據與業務接手後 owner", ("sales",), (("GET", r"^/api/v1/crm/opportunities/([^/]+)$", "sales"), ("POST", r"^/api/v1/crm/opportunities/([^/]+)/next-actions$", "sales"))),
    )
    clauses_map["F07"] = (
        _clause("未成熟分母不併入成熟樣本", ("F07_visible", "F07_cohort", "F07_sample"), "F07 成熟 cohort 標籤與樣本／分母", ("sales-supervisor",), (("GET", r"^/api/v1/crm/sources/S01/cohorts$", "sales-supervisor"),)),
    )
    clauses_map["F08"] = (
        _clause("原款扣費後與入帳相符", ("F08_visible", "F08_trace_amounts", "F08_trace_recognition_run", "F08_revenue_visible"), "F08 付款追溯總額/費用/淨額與同批認列", ("finance-operator",), (("GET", r"^/api/v1/finance/payments/([^/]+)/trace$", "finance-operator"), ("GET", r"^/api/v1/finance/revenue-runs/([^/]+)$", "finance-operator"))),
        _clause("未配對獨立列", ("uc15_original_source", "uc15_returned_recorded", "uc15_returned_evidence"), "F08 差異來源、覆核證據與採認狀態", ("finance-checker",), (("POST", r"^/api/v1/finance/reconciliation-items/([^/]+)/resolution$", "finance-checker"),)),
    )
    clauses_map["F09"] = (
        _clause("模型月費 1200", ("F09_sales_plan_visible", "F09_capacity"), "F09 模型訊號訂閱價格 1200.00 TWD／月與容量", ("sales",), (("GET", r"^/api/v1/subscriptions/plans$", "sales"),)),
        _clause("且無改價權", ("F09_sales_queue_denied", "F09_sales_cannot_order", "F09_no_disabled_purchase", "F09_no_price_edit_input"), "F09 業務無權佇列、無下單鈕、無停用方案鈕與無改價輸入", ("sales", "member-a"), (("GET", r"^/api/v1/applications$", "sales"), ("GET", r"^/api/v1/subscriptions/plans$", "member-a"))),
    )
    clauses_map["F10"] = (
        _clause("兩模型 2400", ("F10_error_preserved", "F10_input_kept", "F10_new_app_progress_visible", "F10_withdrawn_visible", "F10_visible", "F10_total_amount", "F10_models_count", "F10_models_visible", "F10_contract_effective", "F10_contract_href", "F10_legendflow_sync", "F10_preceding_contract"), "F10 格式錯保值、新稿撤回、升級案 2400.00 TWD／兩模型／已生效／回執", ("member-a",), (("POST", r"^/api/v1/subscriptions/applications$", "member-a"), ("GET", r"^/api/v1/subscriptions/applications/([^/]+)$", "member-a"))),
        _clause("拒絕另案不影響原契約", ("F10_rejected_status", "F10_rejected_preceding_contract", "F10_original_contract_effective", "F10_original_not_terminated"), "F10 開啟 upgrade.rejected 驗拒絕，再由 contract-operator 驗原約仍 effective/未終止", ("member-a", "contract-operator"), (("GET", r"^/api/v1/subscriptions/applications/([^/]+)$", "member-a"), ("GET", r"^/api/v1/contracts/([^/]+)$", "contract-operator")), ("X4", ("rejected_application_id", "rejected_application_id"))),
    )
    clauses_map["F11"] = (
        _clause("受理未必送達", ("F11_visible", "F11_delivered_id", "F11_delivered", "F11_accepted_id", "F11_accepted", "F11_receipt", "F11_entitlement"), "F11 分列 delivered 與 accepted 原件、回執與權益快照", ("delivery-operator",), (("GET", r"^/api/v1/deliveries$", "delivery-operator"),)),
        _clause("結果未知只查原件", ("F11_unknown_id", "F11_unknown", "F11_unknown_notice", "F11_publication", "F11_publication_state", "F11_replacement_id", "F11_correction", "F11_withdrawn_publication", "F11_withdrawn_state"), "F11 結果未知提示僅查原件、更正連結與原發布狀態、另一筆發布的撤回狀態", ("delivery-operator", "service-agent"), (("GET", r"^/api/v1/publications/([^/]+)$", "service-agent"),)),
    )
    clauses_map["F12"] = (
        _clause("投組只綁乙", ("F12_contract_visible", "F12_portfolio_visible", "F12_history", "F12_withdraw", "F12_member_a_isolated", "F12_member_a_no_b_contract"), "F12 顧問/乙檢視原授權，並切換甲驗證無乙契約", ("member-portfolio-advisor", "member-b", "member-a"), (("GET", r"^/api/v1/member-portfolio-workspaces/([^/]+)$", "member-b"), ("GET", r"^/api/v1/member-portfolio-workspaces$", "member-a")), ("flow-private", ("contract_id", "contract_id"))),
        _clause("採納非成交", ("F12_member_report_visible",), "F12 會員乙回報區顯示「執行狀態未知」", ("member-b",), (("GET", r"^/api/v1/member-portfolio-workspaces/([^/]+)$", "member-b"),)),
    )
    clauses_map["F13"] = (
        _clause("客戶來源可追", ("F13_visible", "F13_contract", "F13_sources", *(prefix + key for key in CUSTOMER_TABS for prefix in ("F13_", "F13_status_", "F13_summary_", "F13_rows_"))), "F13 六來源狀態、摘要筆數與列數一致（已知 M 缺陷 UX4-PROFILE）", ("cms-operator",), (("GET", r"^/api/v1/customers/([^/]+)/360$", "cms-operator"),)),
        _clause("且依職權遮罩", ("F13_cross_customer_denied", "F13_no_residual", *("F13_restricted_" + key for key in CUSTOMER_TABS)), "F13 無敏感欄位表頭且會員乙跨戶拒讀無殘留", ("member-b",), (("GET", r"^/api/v1/customers/([^/]+)/360$", "member-b"),)),
    )
    clauses_map["F14"] = (
        _clause("顧問履約與行政案件分開", ("F14_visible", "F14_internal_note_separated", "F14_timeline_internal_separated", "F14_inbound_visible", "F14_response_draft"), "F14 雙佇列切換、內部筆記與對客來訊分離、回覆草稿", ("service-agent",), (("POST", r"^/api/v1/service-cases/([^/]+)/interactions$", "service-agent"), ("POST", r"^/api/v1/service-cases/([^/]+)/response-drafts$", "service-agent"))),
        _clause("投訴待獨立人", ("F14_handoff_visible",), "F14 申訴案件顯示「獨立法遵／申訴」", ("service-supervisor",), (("GET", r"^/api/v1/service-cases/([^/]+)$", "service-supervisor"),)),
    )
    clauses_map["F15"] = (
        _clause("原案已確認", ("F15_visible", "F15_confirmed_state", "F15_journal_visible", "forms_corrected_preview_receipt", "refund_preview_sha256"), "F15 試算回執、原退款「外部成功，已調帳」與調帳分錄", ("finance-operator",), (("POST", r"^/api/v1/finance/refunds/preview$", "finance-operator"), ("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", "finance-operator"))),
        _clause("待核案僅異人可核決", ("F15_pending_actors", "F15_pending_maker_cannot_approve"), "F15 開 pending impact 驗製作/核准人 ID 相異，製作人無「送出覆核決定」鈕", ("finance-operator",), (("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", "finance-operator"),), ("UC-16.normal", ("pending_id", "refund_id"))),
    )
    clauses_map["F16"] = (
        _clause("付款轉介只向專責揭露", ("aml_restricted_heading", "F16_payment", "F16_supervisor_case", "sales_neutral_panel", "F16_no_attachments"), "F16 專責/主管受限視圖與業務中性面板無附件", ("aml-officer", "aml-supervisor", "sales"), (("GET", r"^/api/v1/aml/cases/([^/]+)$", "aml-officer"), ("GET", r"^/api/v1/aml/cases/([^/]+)$", "aml-supervisor"), ("GET", r"^/api/v1/aml/check-statuses$", "sales"))),
    )
    clauses_map["F17"] = (
        _clause("送審中不可套用未核用途", ("F17_policy_heading", "F17_policy_tbd", "F17_dedicated_member_portfolio", "F17_reviewed_policy", "F17_maker", "F17_checker"), "F17 制度異人退回紀錄、模型 TBD 關閉與親帶仍允許", ("compliance-reviewer",), (("GET", r"^/api/v1/compliance/policies$", "compliance-reviewer"),), ("UC-18.exception", ("material_id", "material_id"))),
    )
    clauses_map["F18"] = (
        _clause("封包可查", ("audit_plans_heading", "F18_event", "F18_evidence_pack", "F18_paper", "F18_report", "F18_reviewed_report"), "F18 稽核樣本、證據包 SHA-256、底稿與董事會報告", ("internal-auditor", "audit-reviewer"), (("GET", r"^/api/v1/audit/plans/([^/]+)/samples/([^/]+)/evidence$", "internal-auditor"), ("GET", r"^/api/v1/audit/plans/([^/]+)$", "audit-reviewer"))),
        _clause("受查人不得核結", ("F18_remediation_actor", "F18_close_review_actor", "F18_owner_cannot_close", "F18_owner_sees_closed_finding"), "F18 補正與複查結案 actor_id 相異，audit-finance-owner 無「提交獨立複查」鈕", ("audit-finance-owner", "audit-reviewer"), (("GET", r"^/api/v1/audit/workspace$", "audit-finance-owner"),), ("UC-20.recovered", ("finding_id", "finding_id"))),
    )
    clauses_map["F19"] = (
        _clause("資格具期限", ("F19_visible", "F19_person", "F19_review_due_visible", "F19_qual_effective_visible", "F19_qual_valid_until_visible"), "F19 人員 ID 與版次、複核期限及同筆資格的起訖", ("hr-operator",), (("GET", r"^/api/v1/people/staff/([^/]+)$", "hr-operator"),)),
        _clause("迴避後不可繼續處理", ("F19_approved", "F19_change", "F19_reassignment_effect_visible"), "F19 已核准交易申報、異動紀錄與改派後承辦（需 UC-19.return 改派前提）", ("hr-operator",), (("GET", r"^/api/v1/people/staff/([^/]+)$", "hr-operator"),), ("UC-19.return", ("report_version_id", "report_version_id"))),
    )
    clauses_map["F20"] = (
        _clause("查原及交接不重送", ("F20_original", "F20_query_receipt", "F20_handoff_receipt", "F20_same_focus", "F20_dual_scroll_restored"), "F20 查原/交接回執、同列焦點與雙容器捲動還原", ("delivery-operator",), (("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", "delivery-operator"),)),
        _clause("切角色不殘留", ("no_residual_recovery_rows_after_switch",), "F20 切換 member-a 後佇列零列殘留", ("member-a",), (("GET", r"^/api/v1/operations/recovery$", "member-a"),)),
    )
    clauses_map["F21"] = (
        _clause("同期間同版可回查", ("snapshot", "metric", "source version", "denominator", "drill heading", "kpi_bound_source_visible", "destination heading", "source route", "return to F21", "F21_midnight_before_snapshot", "F21_midnight_before_total", "F21_midnight_after_snapshot", "F21_midnight_after_total", "f21_denied_visible", "no metrics or records after denial"), "F21 同版下鑽綁原批號、切換 midnight.dates 台北午夜前後期間及拒讀", ("finance-operator", "compliance-reviewer"), (("GET", r"^/api/v1/analytics/metrics/automatic_reconciliation_rate/records$", "finance-operator"), ("GET", r"^/api/v1/analytics/service-economics$", "finance-operator"), ("GET", r"^/api/v1/analytics/metrics$", "compliance-reviewer")), ("UC-15.recovered", ("settlement_import_id", "settlement_import_id"))),
        _clause("缺值不補零", ("F21_unavailable_metric", "F21_unavailable_completeness"), "F21 有權角色下缺值指標顯示「不可計算」且非 0", ("finance-operator",), (("GET", r"^/api/v1/analytics/metrics$", "finance-operator"),)),
    )

    # 10 Cross
    clauses_map["X1"] = (
        _clause("同版多名各有回執", ("x1_model_delivery_visible", "x1_publication_row_count", "x1_recipient_1_delivery", "x1_recipient_1_receipt", "x1_recipient_2_delivery", "x1_recipient_2_receipt"), "F11 同發布逐戶開啟交付與各自回執", ("service-agent", "delivery-operator"), (("GET", r"^/api/v1/publications/([^/]+)$", "service-agent"), ("GET", r"^/api/v1/deliveries$", "delivery-operator"))),
    )
    clauses_map["X2"] = (
        _clause("甲及撤權後原受派人無權", ("x2_member_a_empty", "x2_member_b_has_contract", "x2_withdrawal_confirmed", "x2_advisor_revoked", "x2_supervisor_revoked"), "F12 甲空清單、乙撤權、顧問與主管皆無權", ("member-a", "member-b", "member-portfolio-advisor", "member-portfolio-supervisor"), (("GET", r"^/api/v1/member-portfolio-workspaces$", "member-a"), ("POST", r"^/api/v1/member-portfolio-workspaces/([^/]+)/authorization$", "member-b"), ("GET", r"^/api/v1/member-portfolio-workspaces$", "member-portfolio-advisor"))),
    )
    clauses_map["X3"] = (
        _clause("不適合不得推薦", ("x3_assessment_visible", "x3_assessment_conclusion", "x3_no_match_empty_candidates", "x3_no_choices", "x3_empty_table"), "F03 結論欄「不適合」、無匹配、無選擇鈕與空表", ("suitability-reviewer",), (("GET", r"^/api/v1/customers/([^/]+)/portfolio-matching$", "suitability-reviewer"),)),
    )
    clauses_map["X4"] = (
        _clause("拒絕案保留有效原約", ("x4_rejected_status", "x4_original_effective", "x4_service", "x4_right", "x4_decision", "x4_not_terminated"), "F10 拒絕申辦與契約作業員檢視原約 effective/active/未終止", ("member-a", "contract-operator"), (("GET", r"^/api/v1/subscriptions/applications/([^/]+)$", "member-a"), ("GET", r"^/api/v1/contracts/([^/]+)$", "contract-operator"))),
    )
    clauses_map["X5"] = (
        _clause("未凍結不可發布", ("x5_draft_visible", "x5_v1_returned_visible", "x5_stale_review_412_visible", "x5_current_version", "x5_freeze_label", "x5_scope_pending_visible", "x5_control_publication", "x5_control_delivery", "x5_draft_cannot_freeze", "x5_zero_publication_for_draft", "x5_zero_delivery_for_draft"), "F05 退回、舊版 412、範圍未定凍結禁用與發布/交付零筆", ("analyst", "analyst-reviewer", "service-agent", "delivery-operator"), (("POST", r"^/api/v1/review-cases/([^/]+)/research-versions/([^/]+)/review$", "analyst-reviewer"), ("GET", r"^/api/v1/publications$", "service-agent"), ("GET", r"^/api/v1/deliveries$", "delivery-operator"))),
    )
    clauses_map["X6"] = (
        _clause("查原時撤權不得殘留", ("x6_sign_disabled", "x6_return_same_row", "x6_revoked_alert", "x6_original_id", "x6_return_focus_visible", "x6_return_collapsed", "x6_single_lookup_post", "x6_no_residual_actions", "x6_no_m07_panels", "x6_kpi_no_drill", "x6_no_residual_rows", "x6_no_residual_facts", "x6_version_denied", "x6_kpi_denied", "x6_reviewer_sees_pending", "x6_reviewer_original_id"), "F20 查中撤權、焦點還原、無殘留與 KPI 拒讀", ("compliance-reviewer", "analyst-reviewer"), (("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", "compliance-reviewer"), ("GET", r"^/api/v1/report-versions/([^/]+)$", "compliance-reviewer"), ("GET", r"^/api/v1/analytics/metrics$", "compliance-reviewer"))),
    )
    clauses_map["X7"] = (
        _clause("失權後僅該戶拒讀", ("x7_delivery_visible", "x7_no_revoke_control"), "未驗。F11 只核對同版交付，管理端無單戶撤權入口", ("delivery-operator",), (("GET", r"^/api/v1/deliveries$", "delivery-operator"),)),
    )
    clauses_map["X8"] = (
        _clause("重放不重複出款或入帳", ("x8_same_lookup_key", "x8_pending_unknown", "x8_no_resubmit_button", "x8_confirmed_single_journal", "x8_no_replay_control"), "F15 待查退款同鍵查原、另一筆退款單一分錄；畫面重放未驗", ("finance-operator",), (("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", "finance-operator"), ("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", "finance-operator"))),
    )
    clauses_map["X9"] = (
        _clause("非專責不得讀取", ("x9_officer_sees_case", "x9_supervisor_sees_case", "x9_sales_denied_aml_case", "x9_sales_no_restricted_attachment", "x9_sales_neutral_panel", "x9_cross_tenant_not_found"), "F16 專責/主管可讀、業務拒讀與第二租戶 404", ("aml-officer", "aml-supervisor", "sales"), (("GET", r"^/api/v1/aml/cases/([^/]+)$", "aml-officer"), ("GET", r"^/api/v1/aml/cases/([^/]+)$", "sales"))),
    )
    clauses_map["X10"] = (
        _clause("改規則不改舊分母", ("x10_v2_approved_visible", "x10_funnel_v1", "x10_v1_mature_denominator_visible", "x10_v2_mature_denominator_visible", "x10_marketing_no_drill_link"), "F07 雙控核准 v2、保留 v1 與兩版成熟分母、行銷無下鑽", ("sales-supervisor", "sales-supervisor-2", "marketing"), (("POST", r"^/api/v1/crm/sources/S01/rules$", "sales-supervisor-2"), ("GET", r"^/api/v1/crm/sources/S01/cohorts$", "marketing"))),
    )

    # 35 UC-15..21
    clauses_map["UC-15.entry"] = (
        _clause("原發票連到原約", ("uc15_contract_link_visible", "uc15_contract_operator_reads_effective"), "F08 付款追溯契約連結、財務拒讀 403 與契約作業員讀 effective", ("finance-operator", "contract-operator"), (("GET", r"^/api/v1/finance/payments/([^/]+)/trace$", "finance-operator"), ("GET", r"^/api/v1/contracts/([^/]+)$", "finance-operator"), ("GET", r"^/api/v1/contracts/([^/]+)$", "contract-operator"))),
    )
    clauses_map["UC-15.normal"] = (
        _clause("36000 減費 720 等於 35280", ("uc15_gross_36000", "uc15_fee_720", "uc15_net_35280"), "F08 付款追溯清算總額、費用與淨額", ("finance-operator",), (("GET", r"^/api/v1/finance/payments/([^/]+)/trace$", "finance-operator"),)),
    )
    clauses_map["UC-15.exception"] = (
        _clause("未配對 1200 留待處理", ("uc15_unmatched_discrepancy", "uc15_unmatched_source_id", "uc15_unmatched_source_state"), "F08 差異清單 1200 TWD 與 open 狀態", ("finance-operator",), (("GET", r"^/api/v1/finance/reconciliation-items/([^/]+)/source$", "finance-operator"),)),
    )
    clauses_map["UC-15.return"] = (
        _clause("退回保留原批次", ("uc15_original_source", "uc15_returned_recorded", "uc15_returned_evidence"), "F08 覆核退回並重讀同 settlement_import_id 差異來源", ("finance-checker",), (("POST", r"^/api/v1/finance/reconciliation-items/([^/]+)/resolution$", "finance-checker"),), ("UC-15.recovered", ("settlement_import_id", "settlement_import_id"))),
    )
    clauses_map["UC-15.recovered"] = (
        _clause("查得到原認列與結帳期間", ("uc15_trace_recognition_run", "uc15_revenue_run_posted", "uc15_revenue_run_manifest_sha", "uc15_period_close_visible", "uc15_accounting_export_id", "uc15_accounting_export_balanced", "uc15_accounting_export_sha", "uc15_f21_reconciliation_detail_visible", "uc15_f21_settlement_source_visible"), "F08/F21 認列批次、結帳期間、借貸平衡匯出與來源批號", ("finance-operator",), (("GET", r"^/api/v1/finance/revenue-runs/([^/]+)$", "finance-operator"), ("GET", r"^/api/v1/finance/period-closes$", "finance-operator"), ("GET", r"^/api/v1/finance/accounting-exports/([^/]+)$", "finance-operator"), ("GET", r"^/api/v1/analytics/metrics/automatic_reconciliation_rate/records$", "finance-operator"))),
    )
    clauses_map["UC-16.entry"] = (
        _clause("原付款與服務一致", ("uc16_payment_visible", "uc16_contract_visible", "uc16_service_line_visible"), "F15 原付款 Trace、原契約與原發票服務明細列", ("finance-operator",), (("GET", r"^/api/v1/finance/payments/([^/]+)/trace$", "finance-operator"),)),
    )
    clauses_map["UC-16.normal"] = (
        _clause("試算摘要綁待核案", ("uc16_pending_amount", "uc16_pending_maker", "uc16_pending_payment", "uc16_pending_allocation_row"), "F15 待核案 500 TWD、製作人、原付款與原發票/認列分配列（M 無 preview_sha256）", ("finance-operator",), (("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", "finance-operator"),), ("UC-16.entry", ("invoice_line_id", "invoice_line_id"))),
        _clause("且不可自核", ("uc16_maker_cannot_self_approve", "uc16_approved_state", "uc16_approved_actors"), "F15 製作人無覆核鈕、覆核員核准後顯示相異製作/核准人 ID", ("finance-operator", "finance-checker"), (("POST", r"^/api/v1/finance/refunds/([^/]+)/approval$", "finance-checker"),)),
    )
    clauses_map["UC-16.exception"] = (
        _clause("原案只送一次", ("uc16_timeout_unknown", "uc16_no_resubmit_button"), "F15 送出逾時後進度未知且無重送按鈕", ("refund-service", "finance-operator"), (("POST", r"^/api/v1/finance/refunds/([^/]+)/execution$", "refund-service"), ("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", "finance-operator"))),
    )
    clauses_map["UC-16.return"] = (
        _clause("交接沿用同一查詢鍵", ("uc16_same_lookup_key_after_handoff",), "F20 查原、交接並由覆核員核對原查詢鍵指紋", ("finance-operator", "finance-checker"), (("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", "finance-operator"), ("GET", r"^/api/v1/operations/recovery/([^/]+)$", "finance-checker"))),
    )
    clauses_map["UC-16.recovered"] = (
        _clause("同筆確認只入帳一次", ("uc16_confirmed_state", "uc16_journal_visible", "uc16_receipt_visible", "uc16_single_journal_entry"), "F15 已確認退款狀態、分錄 ID、回執 ID 與單一分錄計數=1", ("finance-operator",), (("GET", r"^/api/v1/finance/refunds/([^/]+)/impact$", "finance-operator"),)),
    )
    clauses_map["UC-17.entry"] = (
        _clause("轉介連原付款", ("uc17_referral_received", "uc17_case_links_payment"), "F16 轉介收件與專責依原付款查案", ("finance-operator", "aml-officer"), (("POST", r"^/api/v1/aml/payment-referrals$", "finance-operator"), ("GET", r"^/api/v1/aml/cases/([^/]+)$", "aml-officer"))),
    )
    clauses_map["UC-17.normal"] = (
        _clause("專責可查附件", ("uc17_edd_recorded", "uc17_restricted_evidence_id", "uc17_restricted_evidence_preview"), "F16 展開受限證據引用驗資產 ID 與預覽文字", ("aml-officer",), (("POST", r"^/api/v1/aml/cases/([^/]+)/actions$", "aml-officer"),)),
    )
    clauses_map["UC-17.exception"] = (
        _clause("一般人不可讀內文", ("uc17_sales_denied_case",), "F16 業務讀受限案遭拒 403/404 且無內文洩露", ("aml-officer", "sales"), (("GET", r"^/api/v1/aml/cases/([^/]+)$", "sales"),)),
    )
    clauses_map["UC-17.return"] = (
        _clause("補調查留主管理由", ("uc17_escalate_recorded", "uc17_return_reason_visible"), "F16 專責上呈與主管退補理由紀錄", ("aml-officer", "aml-supervisor"), (("POST", r"^/api/v1/aml/cases/([^/]+)/decision$", "aml-supervisor"),)),
    )
    clauses_map["UC-17.recovered"] = (
        _clause("一般介面只有中性結果", ("uc17_re_escalate_recorded", "uc17_neutral_status_only", "uc17_no_restricted_note_leak"), "F16 覆核後業務中性狀態面板無受限文字/ID 洩露", ("aml-officer", "aml-supervisor", "sales"), (("GET", r"^/api/v1/aml/check-statuses$", "sales"),)),
    )
    clauses_map["UC-18.entry"] = (
        _clause("送審版與用途可查", ("uc18_material_submitted", "uc18_sha_visible", "uc18_entry_scope"), "F17 待覆核素材 v1、SHA-256 與用途範圍", ("compliance-reviewer",), (("GET", r"^/api/v1/compliance/materials/([^/]+)$", "compliance-reviewer"),)),
    )
    clauses_map["UC-18.normal"] = (
        _clause("僅核准用途可留回執", ("uc18_approved_saved", "uc18_use_recorded"), "F17 異人核准後記錄核准用途使用回執", ("compliance-reviewer", "marketing"), (("POST", r"^/api/v1/compliance/materials/([^/]+)/decisions$", "compliance-reviewer"), ("POST", r"^/api/v1/compliance/materials/([^/]+)/uses$", "marketing"))),
    )
    clauses_map["UC-18.exception"] = (
        _clause("越用途被拒", ("uc18_pending_status", "uc18_pending_scope", "uc18_pending_sha", "uc18_no_usage", "uc18_marketing_cannot_decide", "uc18_no_receipt"), "F17 送審中不可登記使用、行銷無覆核權且零使用回執", ("marketing",), (("GET", r"^/api/v1/compliance/materials/([^/]+)$", "marketing"),)),
    )
    clauses_map["UC-18.return"] = (
        _clause("修訂建立新摘要", ("uc18_returned_state", "uc18_v2_visible", "uc18_v2_submitted"), "F17 退修後建 v2 並驗新舊 revision SHA-256 相異", ("compliance-reviewer", "marketing"), (("POST", r"^/api/v1/compliance/materials/([^/]+)/versions$", "marketing"), ("POST", r"^/api/v1/compliance/materials/([^/]+)/submissions$", "marketing"))),
    )
    clauses_map["UC-18.recovered"] = (
        _clause("獨立再核且重放不重計", ("uc18_recovered_history", "uc18_replay_denied", "uc18_use_id", "uc18_use_sha", "uc18_use_scope"), "F17 同用途重送 409、維持 1 筆使用紀錄與覆核者再查", ("marketing", "compliance-reviewer"), (("POST", r"^/api/v1/compliance/materials/([^/]+)/uses$", "marketing"), ("GET", r"^/api/v1/compliance/materials/([^/]+)$", "compliance-reviewer"))),
    )
    clauses_map["UC-19.entry"] = (
        _clause("簽署人資格有起迄", ("uc19_people_visible", "uc19_signer_id_visible", "uc19_signer_roles_visible", "uc19_review_due_visible", "uc19_qual_effective_visible", "uc19_qual_valid_until"), "F19 選 analyst_signer 驗複核期限與已核准資格起迄", ("hr-operator",), (("GET", r"^/api/v1/people/staff/([^/]+)$", "hr-operator"),)),
    )
    clauses_map["UC-19.normal"] = (
        _clause("交易申報可追溯", ("uc19_trade_submitted",), "F19 本人提交個人交易申報並重讀版次 +1", ("analyst-signer",), (("POST", r"^/api/v1/people/staff/([^/]+)/changes$", "analyst-signer"),)),
    )
    clauses_map["UC-19.exception"] = (
        _clause("到期或利衝不可簽", ("uc19_hr_people_visible", "uc19_self_pending", "uc19_self_cannot_approve_own_change", "uc19_blocked_title", "uc19_signing_block", "uc19_no_sign_link"), "F19 無法自核且利衝/到期件無簽署連結", ("hr-operator", "analyst-signer"), (("GET", r"^/api/v1/people/staff/([^/]+)$", "analyst-signer"),)),
    )
    clauses_map["UC-19.return"] = (
        _clause("原承辦不再可處理", ("uc19_recuse_recorded", "uc19_reassign_recorded", "uc19_reassigned_assignee_visible", "uc19_original_view_new_assignee", "uc19_original_assignee_cannot_process"), "F19 迴避並改派給相異合資格承辦人，原承辦重開同件已無可用動作", ("analyst-signer", "research-supervisor"), (("POST", r"^/api/v1/people/work-items/([^/]+)/actions$", "analyst-signer"), ("POST", r"^/api/v1/people/work-items/([^/]+)/actions$", "research-supervisor"))),
    )
    clauses_map["UC-19.recovered"] = (
        _clause("異人核准後依現權讀取", ("uc19_compliance_supervisor_view", "uc19_independent_approved", "uc19_hr_supervisor_view", "uc19_hr_sees_approved"), "F19 合規主管核准後由人資主管重查已核准申報", ("compliance-supervisor", "hr-supervisor"), (("POST", r"^/api/v1/people/changes/([^/]+)/decision$", "compliance-supervisor"), ("GET", r"^/api/v1/people/staff/([^/]+)$", "hr-supervisor"))),
    )
    clauses_map["UC-20.entry"] = (
        _clause("核定範圍內才可選樣", ("audit_plans_heading", "uc20_scope_sha256", "uc20_scope_approved", "uc20_scope_target", "uc20_sample_in_scope"), "F18 範圍 SHA-256、核定紀錄與樣本主體吻合核定範圍", ("internal-auditor",), (("GET", r"^/api/v1/audit/plans/([^/]+)/samples/([^/]+)/evidence$", "internal-auditor"),)),
    )
    clauses_map["UC-20.normal"] = (
        _clause("封包摘要固定", ("audit_plans_heading", "uc20_evidence_pack_sha"), "F18 證據包 SHA-256、底稿與缺失建立", ("internal-auditor",), (("POST", r"^/api/v1/audit/plans/([^/]+)/workpapers$", "internal-auditor"), ("POST", r"^/api/v1/audit/plans/([^/]+)/findings$", "internal-auditor"))),
    )
    clauses_map["UC-20.exception"] = (
        _clause("受查人不能核結", ("uc20_owner_cannot_close_finding", "uc20_remediation_submitted"), "F18 audit-finance-owner 無「提交獨立複查」鈕並僅能送改善", ("audit-finance-owner",), (("POST", r"^/api/v1/audit/plans/([^/]+)/findings/([^/]+)/remediation$", "audit-finance-owner"),)),
    )
    clauses_map["UC-20.return"] = (
        _clause("改善有責任人", ("audit_plans_heading", "uc20_finding_returned", "uc20_finding_owner"), "F18 退回補正缺失顯示責任人", ("audit-reviewer",), (("POST", r"^/api/v1/audit/plans/([^/]+)/findings/([^/]+)/review$", "audit-reviewer"),)),
    )
    clauses_map["UC-20.recovered"] = (
        _clause("獨立複核後可查報告", ("audit_plans_heading", "uc20_finding_closed", "uc20_plan_report_issued", "uc20_board_report_sha"), "F18 獨立複查結案後報告已留存與 64-hex 報告 SHA-256", ("audit-finance-owner", "audit-reviewer", "internal-auditor"), (("POST", r"^/api/v1/audit/plans/([^/]+)/findings/([^/]+)/review$", "audit-reviewer"), ("POST", r"^/api/v1/audit/plans/([^/]+)/reports$", "internal-auditor"))),
    )
    clauses_map["UC-21.entry"] = (
        _clause("待辦只見授權原件", ("uc21_no_unauthorized_work_items", "uc21_unknown_todo_visible", "uc21_selected_delivery", "uc21_selected_unknown", "uc21_unauthorized_role_denied", "uc21_unauthorized_zero_work_items"), "F01 交付員待辦全屬發布與交付並開原交付，member-a 查 work-items 遭 403 且零列", ("delivery-operator", "member-a"), (("GET", r"^/api/v1/work-items$", "delivery-operator"), ("GET", r"^/api/v1/deliveries$", "delivery-operator"), ("GET", r"^/api/v1/work-items$", "member-a"))),
    )
    clauses_map["UC-21.normal"] = (
        _clause("交付 ID 與原件相符", ("uc21_original_delivery_matches", "snapshot", "uc21_kpi_unknown_resolution_receipt", "uc21_kpi_refund_source_visible"), "F20 原物件 ID 與 F21 Unknown 未解時間來源", ("delivery-operator", "finance-operator"), (("GET", r"^/api/v1/operations/recovery/([^/]+)$", "delivery-operator"), ("GET", r"^/api/v1/analytics/metrics/unknown_resolution_time/records$", "finance-operator"))),
    )
    clauses_map["UC-21.exception"] = (
        _clause("unknown 查原仍未知", ("uc21_still_unknown_not_failed",), "F20 查原後仍顯示結果未知", ("delivery-operator",), (("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", "delivery-operator"),)),
    )
    clauses_map["UC-21.return"] = (
        _clause("交接有責任人且不重送", ("uc21_refund_id_preserved", "uc21_handoff_role", "uc21_lookup_timeline_entry", "uc21_handoff_timeline_entry", "uc21_return_no_resubmit"), "F20 交接角色財務覆核員、查原/交接時間軸與無重送鈕", ("finance-checker",), (("GET", r"^/api/v1/operations/recovery/([^/]+)$", "finance-checker"),)),
    )
    clauses_map["UC-21.recovered"] = (
        _clause("查同一原鍵成功", ("uc21_return_same_row", "uc21_return_focus_visible", "uc21_return_scroll_restored", "uc21_recoverable_original_id", "uc21_recoverable_succeeded_state", "uc21_recoverable_original_id_after"), "F20 返回焦點捲動、同原鍵查詢成功狀態", ("delivery-operator",), (("POST", r"^/api/v1/operations/recovery/([^/]+)/actions$", "delivery-operator"),)),
        _clause("不重送", ("uc21_absent_from_unknown_queue", "uc21_live_access_denied_zero_rows"), "F20 原列離開未知佇列且無權角色零列", ("delivery-operator", "member-a"), (("GET", r"^/api/v1/operations/recovery$", "member-a"),)),
        _clause("另列退款 KPI", ("uc21_kpi_unknown_resolution_receipt", "uc21_kpi_refund_source_visible"), "F21 Unknown 未解時間來源紀錄", ("finance-operator",), (("GET", r"^/api/v1/analytics/metrics/unknown_resolution_time/records$", "finance-operator"),)),
        _clause("不能代替原交付", ("uc21_recoverable_original_id_after", "uc21_kpi_refund_source_visible"), "退款來源 ID 與已恢復原交付 ID 相異", ("delivery-operator", "finance-operator"), (), ("UC-16.recovered", ("kpi_refund_source_id", "refund_id"))),
    )

    result: dict[str, dict[str, object]] = {}
    for item_id in remaining_ids:
        require(item_id in clauses_map, f"EXPECTED_CLAUSES missing item: {item_id}")
        result[item_id] = {
            "expected": str(manual_matrix[item_id]["expected"]),
            "clauses": clauses_map[item_id],
        }
    return result


EXPECTED_CLAUSES = _build_expected_clauses(SCOPES["remaining-all"], _MANUAL_MATRIX_CACHE)  # type: ignore[arg-type]


def _verify_expected_clauses_definition() -> None:
    require(set(EXPECTED_CLAUSES) == set(SCOPES["remaining-all"]), "EXPECTED_CLAUSES must cover exact 89 remaining items")
    for item_id, entry in EXPECTED_CLAUSES.items():
        matrix_expected = str(_MANUAL_MATRIX_CACHE[item_id]["expected"])
        require(entry["expected"] == matrix_expected, f"EXPECTED_CLAUSES[{item_id}].expected disagrees with manual_matrix.json")
        clauses = entry["clauses"]
        require(isinstance(clauses, tuple) and len(clauses) >= 1, f"EXPECTED_CLAUSES[{item_id}] has empty clauses")
        joined = _strip_clause_punct("".join(str(c["clause"]) for c in clauses))
        expected_norm = _strip_clause_punct(matrix_expected)
        require(
            joined == expected_norm,
            f"EXPECTED_CLAUSES[{item_id}] clauses do not cover exact expected text: joined={joined!r} expected={expected_norm!r}",
        )
        contract = ITEM_CONTRACTS[item_id]
        for c in clauses:
            require(isinstance(c["checks"], tuple) and len(c["checks"]) >= 1, f"{item_id}: clause missing checks: {c!r}")
            require(isinstance(c["roles"], tuple) and len(c["roles"]) >= 1, f"{item_id}: clause missing roles: {c!r}")
            require(isinstance(c["source"], str) and c["source"].strip() != "", f"{item_id}: clause missing source: {c!r}")
            for role in c["roles"]:
                require(role in contract["required_roles"], f"{item_id}: clause role {role!r} not in required_roles")
            for http_spec in c["http"]:
                method, path_desc, role = http_spec
                require(
                    any(
                        r["method"] == method and r["path_desc"] == path_desc and (role is None or r.get("role") == role)
                        for r in contract["required_http"]
                    ),
                    f"{item_id}: clause http {http_spec!r} not backed by required_http",
                )
            proof = c.get("handoff_proof")
            if proof is not None:
                other_id, (key_a, key_b) = proof
                require(
                    _has_handoff_link(item_id, other_id, key_a, key_b),
                    f"{item_id}: clause handoff_proof {proof!r} not bound in HANDOFF_LINKS",
                )


def _verify_screen_state_coverage_definition() -> None:
    expected_seven = {k for k in SCOPES["remaining-all"] if "逐驗適用狀態" in str(_MANUAL_MATRIX_CACHE[k]["action"])}
    require(set(SCREEN_STATE_COVERAGE) == expected_seven, "SCREEN_STATE_COVERAGE must match exact 7-state F items")
    state_set = set(SEVEN_SCREEN_STATES)
    for item_id, spec in SCREEN_STATE_COVERAGE.items():
        verified = spec["verified"]
        unverified = spec["unverified"]
        require(set(verified) & set(unverified) == set(), f"{item_id}: overlapping verified/unverified states")
        require(set(verified) | set(unverified) == state_set, f"{item_id}: verified+unverified must cover all 7 states")
        req_dom = set(ITEM_CONTRACTS[item_id]["required_dom_checks"])
        for st, meta in verified.items():
            require(meta["checks"] and all(chk in req_dom for chk in meta["checks"]),
                    f"{item_id}: state {st!r} cites non-required check(s): {meta['checks']!r}")
        for st, reason in unverified.items():
            require(isinstance(reason, str) and reason.strip() != "",
                    f"{item_id}: unverified state {st!r} missing reason")


_verify_expected_clauses_definition()
_verify_screen_state_coverage_definition()


def _validate_expected_clauses(
    item_id: str,
    item: dict[str, object],
    assertions: list[dict[str, object]],
    http_responses: list[dict[str, object]],
    roles_used: list[str],
) -> None:
    spec = EXPECTED_CLAUSES[item_id]
    require(
        item.get("expected") == spec["expected"],
        f"{item_id}: expected text mismatch against manual_matrix.json: got {item.get('expected')!r}",
    )
    req_dom = set(ITEM_CONTRACTS[item_id]["required_dom_checks"])
    by_check: dict[str, list[dict[str, object]]] = {}
    for a in assertions:
        by_check.setdefault(str(a["check"]), []).append(a)
    role_set = set(roles_used)
    for clause in spec["clauses"]:  # type: ignore[union-attr]
        label = str(clause["clause"])
        for chk in clause["checks"]:
            rows = by_check.get(chk, [])
            require(
                len(rows) >= 1 and all(r.get("passed") is True for r in rows),
                f"{item_id}: clause {label!r} missing passing check {chk!r}",
            )
            if chk in req_dom:
                require(
                    all(_is_visible_dom_assertion(r) for r in rows),
                    f"{item_id}: clause {label!r} check {chk!r} must be visible DOM assertion",
                )
            for r in rows:
                _check_non_null_non_empty_value(item_id, chk, "expected", r.get("expected"))
                _check_non_null_non_empty_value(item_id, chk, "actual", r.get("actual"))
        for role in clause["roles"]:
            require(
                role in role_set,
                f"{item_id}: clause {label!r} missing required role {role!r} in roles_used={roles_used}",
            )
        for method, path_desc, role in clause["http"]:
            path_re = re.compile(path_desc)
            require(
                any(
                    resp.get("method") == method
                    and path_re.fullmatch(str(resp.get("path", ""))) is not None
                    and (role is None or resp.get("role") == role)
                    for resp in http_responses
                ),
                f"{item_id}: clause {label!r} missing matching HTTP {method} {path_desc} role={role!r}",
            )


def _validate_screen_state_coverage(
    item_id: str,
    item: dict[str, object],
    status: str,
    assertions: list[dict[str, object]],
) -> None:
    if item_id not in SCREEN_STATE_COVERAGE:
        return
    cov = item.get("screen_state_coverage")
    require(
        isinstance(cov, dict) and set(cov) == {"verified", "unverified", "not_claimed_full"},
        f"{item_id}: missing or invalid screen_state_coverage (must declare verified/unverified/not_claimed_full)",
    )
    verified = cov["verified"]
    unverified = cov["unverified"]
    require(isinstance(verified, dict) and isinstance(unverified, dict),
            f"{item_id}: screen_state_coverage verified/unverified must be objects")
    require(set(verified) & set(unverified) == set(),
            f"{item_id}: screen_state_coverage verified/unverified overlap")
    require(set(verified) | set(unverified) == set(SEVEN_SCREEN_STATES),
            f"{item_id}: screen_state_coverage must account for all 7 states")
    require(isinstance(cov["not_claimed_full"], bool),
            f"{item_id}: screen_state_coverage.not_claimed_full must be bool")
    if unverified:
        require(cov["not_claimed_full"] is True,
                f"{item_id}: screen_state_coverage.not_claimed_full must be True when unverified states exist")
    spec = SCREEN_STATE_COVERAGE[item_id]
    if status == "passed":
        require(set(verified) == set(spec["verified"]),
                f"{item_id}: passed screen_state_coverage.verified mismatch: expected {sorted(spec['verified'])}, got {sorted(verified)}")
        require(set(unverified) == set(spec["unverified"]),
                f"{item_id}: passed screen_state_coverage.unverified mismatch: expected {sorted(spec['unverified'])}, got {sorted(unverified)}")
    else:
        require(set(verified) <= set(spec["verified"]),
                f"{item_id}: cannot claim unverified state(s) as verified: {sorted(set(verified) - set(spec['verified']))}")
        passing_dom = {str(a["check"]) for a in assertions if _is_visible_dom_assertion(a)}
        for st in verified:
            req_checks = spec["verified"][st]["checks"]
            require(all(chk in passing_dom for chk in req_checks),
                    f"{item_id}: claimed verified state {st!r} lacks passing DOM checks")


def _build_default_screen_state_coverage(item_id: str, status: str, assertions: list[dict[str, object]]) -> dict[str, object]:
    spec = SCREEN_STATE_COVERAGE[item_id]
    passing_dom = {str(a["check"]) for a in assertions if _is_visible_dom_assertion(a)}
    verified: dict[str, str] = {}
    unverified: dict[str, str] = {}
    for st in SEVEN_SCREEN_STATES:
        if st in spec["verified"]:
            meta = spec["verified"][st]
            if status == "passed" or all(chk in passing_dom for chk in meta["checks"]):
                verified[st] = str(meta["summary"])
            else:
                unverified[st] = f"本輪項目狀態為 {status}，未完成該狀態斷言"
        else:
            unverified[st] = str(spec["unverified"][st])
    return {"verified": verified, "unverified": unverified, "not_claimed_full": bool(unverified)}


def format_expected_clauses_markdown(item_statuses: dict[str, str] | None = None) -> str:
    lines = [
        "| ID | 狀態 | 子句原文 | 必要 check | 實機值來源 | 角色 | HTTP / 交接綁定 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item_id in SCOPES["remaining-all"]:
        st = f"`{item_statuses[item_id]}`" if item_statuses and item_id in item_statuses else "-"
        for c in EXPECTED_CLAUSES[item_id]["clauses"]:  # type: ignore[union-attr]
            checks_txt = ", ".join(f"`{chk}`" for chk in c["checks"])
            roles_txt = ", ".join(f"`{r}`" for r in c["roles"])
            parts = [f"{m} `{p}` ({r or 'any'})" for m, p, r in c["http"]]
            if c.get("handoff_proof"):
                other_id, (ka, kb) = c["handoff_proof"]
                parts.append(f"handoff `{item_id}.{ka}=={other_id}.{kb}`")
            http_txt = "; ".join(parts) or "-"
            lines.append(
                f"| `{item_id}` | {st} | {c['clause']} | {checks_txt} | {c['source']} | {roles_txt} | {http_txt} |"
            )
    return "\n".join(lines)


def format_screen_state_coverage_markdown(coverage: dict[str, dict] | None = None) -> str:
    """Render the validated observations, or a labelled plan without a run."""
    lines = [
        "> 逐驗適用狀態（正常、空清單、載入中、權限不足、例外、結果未知、恢復）。**不得宣稱已完整涵蓋 7 種狀態。**",
        "",
        ("| 畫面 | 項目狀態 | 已驗狀態 | 未驗狀態與具體原因 |" if coverage is not None
         else "| 畫面 | 項目狀態 | 預定驗證 | 預期限制 |"),
        "| --- | --- | --- | --- |",
    ]
    for item_id in sorted(SCREEN_STATE_COVERAGE):
        spec = SCREEN_STATE_COVERAGE[item_id]
        if coverage is None:
            st = "計畫"
            verified = spec["verified"]
            unverified = spec["unverified"]
        elif item_id in coverage:
            observed = coverage[item_id]
            st = f"`{observed['status']}`"
            verified = observed["verified"]
            unverified = observed["unverified"]
        else:
            lines.append(f"| `{item_id}` | 缺項 | 無 | 本批無此畫面原件 |")
            continue
        ver_txt = "；".join(f"**{k}**（{spec['verified'][k]['summary']}）" for k in verified) or "無"
        unv_txt = "；".join(f"**{k}**（{v}）" for k, v in unverified.items()) or "無"
        lines.append(f"| `{item_id}` | {st} | {ver_txt} | {unv_txt} |")
    return "\n".join(lines)


def _validate_handoffs(items: list[dict[str, object]], published_710: bool = False) -> None:
    """Compare independent screen observations on either side of each handoff.

    The pinned #710 original predates the IDs that not_run items hand over, so only its passed items are compared.
    """
    by_id = {row["id"]: row for row in items}
    observed = {row["id"]: row["original_ids"] for row in items if row["status"] == "passed"}
    for target, prerequisites in PREREQUISITES.items():
        waiting = [p for p in prerequisites if p in by_id and p not in observed]
        if target in observed:
            require(not waiting, f"{target}: cannot pass while prerequisite {', '.join(waiting)} did not pass")
        elif target in by_id and str(by_id[target].get("not_run_reason")).startswith(BLOCKED_REASON_PREFIX):
            require(
                waiting and by_id[target]["not_run_reason"] == BLOCKED_REASON_PREFIX + "、".join(waiting)
                and by_id[target]["missing_prerequisites"] == waiting,
                f"{target}: blocked reason does not name the prerequisites that did not pass",
            )
    for row in items:
        require(
            row["id"] in PREREQUISITES or not str(row.get("not_run_reason")).startswith(BLOCKED_REASON_PREFIX),
            f"{row['id']}: has no prerequisite to be blocked by",
        )
    for source, target, pairs in HANDOFF_LINKS:
        if source not in observed or target not in observed:
            continue  # Partial scopes and prerequisites are accounted for separately.
        for left, right in pairs:
            a, b = observed[source].get(left), observed[target].get(right)
            require(a is not None and _exact_equal(a, b),
                    f"{target}: inconsistent {right} received from {source}.{left}")
    if published_710:
        return
    # X1, X7 and F05 read the same model signal on their own page visits, whether or not flow-model passed.
    if "X1" in by_id and "X7" in by_id:
        x1, x7 = by_id["X1"]["original_ids"], by_id["X7"]["original_ids"]
        report = next((r["response_body"].get("report_version_id") for r in by_id["X1"]["http_responses"]
                       if r["path"] == f"/api/v1/publications/{x1.get('publication_id')}" and isinstance(r.get("response_body"), dict)), None)
        for key, a, b in (("model_publication", x1.get("publication_id"), x7.get("model_publication")),
                          ("model_delivery", x1.get("delivery_id"), x7.get("model_delivery")),
                          ("report_version_id", report, x7.get("report_version_id"))):
            require(a is not None and _exact_equal(a, b), f"X7: {key} {b!r} is not the model signal X1 read")
        if "F05" in by_id:
            require(by_id["F05"]["original_ids"].get("report_version_id") == report, "F05: report_version_id is not the model signal X1 read")
    if "flow-sales" in by_id:
        sales = by_id["flow-sales"]["original_ids"]
        for source, pairs in (
            ("flow-standard", (("customer_id", "customer_id"), ("contract_id", "contract_id"))),
            ("F10", (("application_id", "upgrade_application_id"), ("upgrade_contract_id", "upgrade_contract_id"), ("contract_id", "contract_id"))),
        ):
            for left, right in pairs:
                if source in observed:
                    require(_exact_equal(observed[source].get(left), sales.get(right)),
                            f"flow-sales: inconsistent {right} received from {source}.{left}")
        listed = [str(a["actual"]) for a in by_id.get("flow-standard", {}).get("assertions", ()) if a["check"] == "standard_customer"]
        for contract, application in (("contract_id", "application_id"), ("upgrade_contract_id", "upgrade_application_id")):
            require(all(f" {sales.get(contract)} {sales.get(application)} effective " in page for page in listed),
                    f"flow-sales: {application} is not the application of {contract} on the flow-standard screen")
    # Bind flow-model to F05, X7, and X1 even when they remain not_run handoffs.
    if "flow-model" in observed:
        fm = observed["flow-model"]
        if "F05" in by_id:
            f05 = by_id["F05"]["original_ids"]
            for left, right in (
                ("report_version_id", "report_version_id"),
                ("signature_id", "signature_id"),
                ("bundle_manifest_sha256", "bundle_manifest_sha256"),
            ):
                a, b = fm.get(left), f05.get(right)
                require(a is not None and _exact_equal(a, b),
                        f"F05: inconsistent {right} received from flow-model.{left}")
        if "X7" in by_id:
            x7 = by_id["X7"]["original_ids"]
            for left, right in (
                ("publication_id", "model_publication"),
                ("delivery_id", "model_delivery"),
                ("report_version_id", "report_version_id"),
            ):
                a, b = fm.get(left), x7.get(right)
                require(a is not None and _exact_equal(a, b),
                        f"X7: inconsistent {right} received from flow-model.{left}")
        if "X1" in by_id:
            x1 = by_id["X1"]["original_ids"]
            for left, right in (
                ("decision_id", "decision_id"),
                ("publication_id", "publication_id"),
                ("delivery_id", "delivery_id"),
                ("content_sha256", "content_sha256"),
            ):
                a, b = fm.get(left), x1.get(right)
                require(a is not None and _exact_equal(a, b),
                        f"X1: inconsistent {right} received from flow-model.{left}")
            x1_recips = x1.get("recipients") if isinstance(x1.get("recipients"), list) else []
            matched_r = [r for r in x1_recips if isinstance(r, dict) and r.get("delivery_id") == fm.get("delivery_id")]
            require(len(matched_r) == 1, "X1: recipients must contain exactly one flow-model delivery entry")
            mr = matched_r[0]
            for left, right in (
                ("customer_id", "customer_id"),
                ("receipt_id", "receipt_id"),
                ("receipt_event_id", "event_id"),
                ("content_sha256", "content_sha256"),
            ):
                a, b = fm.get(left), mr.get(right)
                require(a is not None and _exact_equal(a, b),
                        f"X1: recipient {right} does not match flow-model.{left}")
    # Reject cross-item ID borrowing into X1 from F11 or X3 (for both passed and not_run).
    if "X1" in by_id:
        x1 = by_id["X1"]["original_ids"]
        x1_recips = x1.get("recipients") if isinstance(x1.get("recipients"), list) else []
        if "F11" in by_id:
            f11 = by_id["F11"]["original_ids"]
            if f11.get("publication_id") != x1.get("publication_id"):
                f11_foreign_ids = {
                    f11.get(k) for k in (
                        "model_delivery", "private_delivery", "unknown_delivery",
                        "correction_id", "receipt_id", "event_id", "publication_id",
                        "correction_publication_id", "withdrawn_publication_id",
                    ) if isinstance(f11.get(k), str)
                }
                for r in x1_recips:
                    if isinstance(r, dict):
                        for fk in ("delivery_id", "receipt_id", "event_id"):
                            require(r.get(fk) not in f11_foreign_ids,
                                    f"X1: recipient {fk} cannot borrow F11 ID {r.get(fk)!r}")
        if "X3" in by_id:
            x3_cid = by_id["X3"]["original_ids"].get("customer_id")
            if isinstance(x3_cid, str):
                for r in x1_recips:
                    if isinstance(r, dict):
                        require(r.get("customer_id") != x3_cid,
                                f"X1: recipient cannot borrow not_suitable X3 customer_id {x3_cid!r}")
    # Reject F06 borrowing already-assigned flow-sales opportunity or F11 IDs as consent.
    if "F06" in observed:
        f06 = observed["F06"]
        if "flow-sales" in by_id:
            require(f06.get("opportunity_id") != by_id["flow-sales"]["original_ids"].get("opportunity_id"),
                    "F06: opportunity_id cannot reuse flow-sales assigned opportunity")
        if "F11" in by_id:
            f11 = by_id["F11"]["original_ids"]
            f11_ids = {
                f11.get(k) for k in (
                    "model_delivery", "private_delivery", "unknown_delivery",
                    "correction_id", "receipt_id", "event_id", "publication_id",
                ) if isinstance(f11.get(k), str)
            }
            require(f06.get("consent_evidence_id") not in f11_ids,
                    "F06: consent_evidence_id cannot borrow F11 ID")
    # X8 stays not_run without a replay button, but it still reads the same refund on its own page.
    x8_ids = by_id["X8"]["original_ids"] if "X8" in by_id else {}
    if "flow-control" in observed and "synthetic_webhook_replay" in x8_ids:
        for left, right in (("confirmed_refund_id", "refund_id"), ("refund_version", "refund_version"), ("journal_id", "journal_id")):
            a, b = x8_ids.get(left), observed["flow-control"].get(right)
            require(a is not None and _exact_equal(a, b), f"flow-control: inconsistent {right} received from X8.{left}")
    if "midnight" in observed and "F08" in observed:
        require(
            observed["F08"]["revenue_run_id"] != observed["midnight"]["approved_run_id"],
            "F08: revenue_run_id must not equal midnight approved_run_id",
        )
    if "midnight" in observed and "UC-15.recovered" in observed:
        require(
            observed["UC-15.recovered"]["revenue_run_id"] != observed["midnight"]["approved_run_id"],
            "UC-15.recovered: revenue_run_id must not equal midnight approved_run_id",
        )


def validate_operations_data(
    ops: object,
    *,
    expected_ids: tuple[str, ...],
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    runner_sha: str | None = None,
    folder: Path | None = None,
    published_710: bool = False,
) -> dict[str, object]:
    check_sha_binding(candidate_sha, product_sha, uat_pr, runner_sha=runner_sha, require_runner_sha=True)
    require(isinstance(ops, dict), "operations.json must be an object")
    require(ops.get("schema") == SCHEMA, f"unexpected operations schema: {ops.get('schema')!r}")
    require(ops.get("product_sha") == product_sha, "operations product_sha mismatch")
    require(ops.get("target") == product_sha, "operations target mismatch")
    require(ops.get("tool_sha") == candidate_sha, "operations tool_sha mismatch")
    require(ops.get("uat_pr") == uat_pr, "operations uat_pr mismatch")
    check_uuid(ops.get("run_id"), "operations.run_id")
    require(
        isinstance(ops.get("runner_sha"), str) and HEX40.fullmatch(ops["runner_sha"]) is not None,
        "invalid operations.runner_sha",
    )
    require(ops["runner_sha"] == runner_sha, "operations runner_sha mismatch")
    check_loopback(ops.get("origin"))
    require(ops.get("platform") == "win32", "operations platform must be win32")
    require(ops.get("channel") == "msedge", "operations channel must be msedge")
    require(ops.get("viewport") == [1440, 900], "operations viewport must be [1440, 900]")
    require(
        isinstance(ops.get("edge"), str) and re.fullmatch(r"[1-9]\d*\.\d+\.\d+\.\d+", ops["edge"]),
        "invalid Edge version in operations.json",
    )
    require(
        ops.get("ready") == {"environment": "test", "provider_mode": "synthetic", "loaded_modules": 14},
        "invalid readiness metadata in operations.json",
    )
    require(
        isinstance(ops.get("records_sha256"), str) and HEX64.fullmatch(ops["records_sha256"]),
        "invalid records_sha256 in operations.json",
    )
    require(ops.get("outcome") == "finished", f"operations outcome incomplete: {ops.get('outcome')!r}")

    images = ops.get("images")
    require(isinstance(images, dict), "operations.images must be an object")
    for name, digest in images.items():
        require(isinstance(name, str) and SAFE_IMAGE_NAME.fullmatch(name), f"unsafe image filename: {name!r}")
        require(isinstance(digest, str) and HEX64.fullmatch(digest), f"invalid image digest for {name}")
        if folder is not None:
            png = check_regular_file(folder / name, name)
            require(sha256_hex(png) == digest, f"image sha256 mismatch: {name}")
            require(
                len(png) > 100 and png.startswith(PNG_HEADER) and png.endswith(PNG_FOOTER),
                f"invalid 1440x900 PNG: {name}",
            )

    items = ops.get("items")
    require(isinstance(items, list), "operations.items must be a list")
    expected_set = set(expected_ids)
    seen: dict[str, str] = {}
    seen_images: dict[str, str] = {}
    for entry in items:
        item_id, status = _validate_item(entry, expected_set, images, folder, seen_images, published_710)
        require(item_id not in seen, f"duplicate item id: {item_id}")
        seen[item_id] = status

    missing_ids = [item_id for item_id in expected_ids if item_id not in seen]
    require(not missing_ids, f"missing item ids: {missing_ids}")
    _validate_handoffs(items, published_710)

    counts = {
        "total": len(expected_ids),
        "passed": sum(1 for s in seen.values() if s == "passed"),
        "failed": sum(1 for s in seen.values() if s == "failed"),
        "not_run": sum(1 for s in seen.values() if s == "not_run"),
        "prior_uc01_uc14_count": 70,
        "remaining_manual_matrix_not_run": 89 - len(expected_ids),
        "remaining_prototype_nav_not_run": TOTAL_PROTOTYPE_NAV_ITEMS,
    }
    screen_state_summary = {
        entry["id"]: {
            "status": entry["status"],
            "verified": entry["screen_state_coverage"]["verified"],
            "unverified": entry["screen_state_coverage"]["unverified"],
            "not_claimed_full": entry["screen_state_coverage"]["not_claimed_full"],
        }
        for entry in items
        if entry["id"] in SCREEN_STATE_COVERAGE
    }
    return {
        "item_statuses": {item_id: seen[item_id] for item_id in expected_ids},
        "summary": counts,
        "screen_state_coverage": screen_state_summary,
        "images": images,
        "run_id": ops["run_id"],
        "runner_sha": ops["runner_sha"],
    }


def verify_bundle(
    folder: Path,
    receipt_sha256: str,
    *,
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    scope: str,
    runner_sha: str | None = None,
    allow_item_failures: bool = False,
    reject_not_run: bool = False,
) -> dict[str, object]:
    check_sha_binding(candidate_sha, product_sha, uat_pr, runner_sha=runner_sha, require_runner_sha=True)
    require(scope in SCOPES, f"unknown scope: {scope}")
    require(HEX64.fullmatch(receipt_sha256) is not None, "invalid receipt sha256")
    require(folder.is_dir(), f"evidence folder not found: {folder}")

    receipt_raw = check_regular_file(folder / "operations-receipt.json", "operations-receipt.json")
    require(sha256_hex(receipt_raw) == receipt_sha256, "operations-receipt.json sha256 mismatch")
    receipt = decode_json(receipt_raw)
    require(isinstance(receipt, dict), "operations-receipt.json must be an object")

    expected_keys = {
        "schema",
        "run_id",
        "uat_pr",
        "product_sha",
        "target",
        "tool_sha",
        "runner_sha",
        "scope",
        "expected_ids",
        "matrix_sha256",
        "coverage_sha256",
        "records_sha256",
        "operations_sha256",
        "system",
        "windows",
        "python",
        "node",
        "edge",
        "origin",
        "started_utc",
        "ended_utc",
        "stage",
        "commands",
        "summary",
        "item_statuses",
        "screen_state_coverage",
        "visual_review_required",
        "acceptance",
    }
    require(set(receipt) == expected_keys, "unexpected operations-receipt.json fields")
    require(receipt["schema"] == SCHEMA, f"wrong receipt schema: {receipt['schema']!r}")
    check_uuid(receipt["run_id"], "receipt.run_id")
    require(receipt["visual_review_required"] is True, "visual_review_required must be true")
    require(receipt["acceptance"] == "pending", "acceptance must remain pending")
    require(receipt["uat_pr"] == uat_pr and type(receipt["uat_pr"]) is int, "uat_pr mismatch")
    require(receipt["product_sha"] == product_sha, "receipt product_sha mismatch")
    require(receipt["target"] == product_sha, "receipt target mismatch")
    require(receipt["tool_sha"] == candidate_sha, "receipt tool_sha mismatch")
    require(
        isinstance(receipt["runner_sha"], str) and HEX40.fullmatch(receipt["runner_sha"]) is not None,
        "invalid receipt runner_sha",
    )
    require(receipt["runner_sha"] == runner_sha, "receipt runner_sha mismatch")
    require(receipt["scope"] == scope, "receipt scope mismatch")

    expected_ids = SCOPES[scope]
    require(receipt["expected_ids"] == list(expected_ids), "receipt expected_ids mismatch")
    require(isinstance(receipt["matrix_sha256"], str) and HEX64.fullmatch(receipt["matrix_sha256"]),
            "invalid matrix_sha256")
    require(
        receipt["matrix_sha256"] == COVERAGE_SHA256,
        f"receipt matrix_sha256 mismatch: expected {COVERAGE_SHA256}, got {receipt['matrix_sha256']}",
    )
    require(isinstance(receipt["coverage_sha256"], str) and HEX64.fullmatch(receipt["coverage_sha256"]),
            "invalid coverage_sha256")
    require(receipt["coverage_sha256"] == COVERAGE_SHA256, "receipt coverage_sha256 mismatch")
    require(isinstance(receipt["records_sha256"], str) and HEX64.fullmatch(receipt["records_sha256"]),
            "invalid records_sha256")
    require(isinstance(receipt["operations_sha256"], str) and HEX64.fullmatch(receipt["operations_sha256"]),
            "invalid operations_sha256")
    require(receipt["system"] == "Windows", "system must be Windows")
    require(
        isinstance(receipt["windows"], str) and re.fullmatch(r"[1-9]\d*\.\d+\.\d+(\.\d+)?", receipt["windows"]),
        "invalid windows version",
    )
    require(
        isinstance(receipt["python"], str) and re.fullmatch(r"3\.12\.\d+", receipt["python"]),
        "invalid python version",
    )
    require(
        isinstance(receipt["node"], str) and re.fullmatch(r"v\d+\.\d+\.\d+", receipt["node"]),
        "invalid node version",
    )
    require(tuple(map(int, receipt["node"][1:].split("."))) >= (22, 12, 0), "unsupported Node version")
    require(
        isinstance(receipt["edge"], str) and re.fullmatch(r"[1-9]\d*\.\d+\.\d+\.\d+", receipt["edge"]),
        "invalid edge version",
    )
    check_loopback(receipt["origin"])
    start = datetime.fromisoformat(receipt["started_utc"])
    end = datetime.fromisoformat(receipt["ended_utc"])
    require(start.utcoffset() == timedelta(0) and end.utcoffset() == timedelta(0) and start < end,
            "invalid UTC timestamps")
    require(receipt["stage"] == "closed", f"incomplete run stage: {receipt['stage']!r}")
    commands = receipt["commands"]
    setup_only = tuple(k for k in SETUP_COMMANDS if k != "browser")
    require(
        isinstance(commands, dict)
        and set(commands) == set(SETUP_COMMANDS)
        and all(type(commands[k]) is int and commands[k] == 0 for k in setup_only)
        and type(commands["browser"]) is int
        and commands["browser"] in (0, 1),
        "setup commands incomplete or failed",
    )

    ops_raw = check_regular_file(folder / "operations.json", "operations.json")
    require(sha256_hex(ops_raw) == receipt["operations_sha256"], "operations.json sha256 mismatch")
    ops = decode_json(ops_raw)
    checked = validate_operations_data(
        ops,
        expected_ids=expected_ids,
        candidate_sha=candidate_sha,
        product_sha=product_sha,
        uat_pr=uat_pr,
        runner_sha=runner_sha,
        folder=folder,
        published_710=receipt_sha256 in PR710_RECEIPTS,
    )
    require(ops["run_id"] == receipt["run_id"], "run_id mismatch between receipt and operations (mixed run)")
    require(ops["origin"] == receipt["origin"], "origin mismatch between receipt and operations (mixed run)")
    require(ops["records_sha256"] == receipt["records_sha256"], "records_sha256 mismatch (mixed run)")
    require(ops["edge"] == receipt["edge"], "edge mismatch between receipt and operations (mixed run)")
    require(ops["scope"] == receipt["scope"], "scope mismatch between receipt and operations")
    require(receipt["item_statuses"] == checked["item_statuses"], "receipt item_statuses mismatch")
    require(receipt["summary"] == checked["summary"], "receipt summary mismatch")
    require(receipt["screen_state_coverage"] == checked["screen_state_coverage"], "receipt screen_state_coverage mismatch")

    expected_files = {"operations-receipt.json", "operations.json"} | set(checked["images"].keys())
    actual_files = {p.name for p in folder.iterdir()}
    require(actual_files == expected_files, f"unexpected or missing files: {sorted(actual_files ^ expected_files)}")

    summary = checked["summary"]
    require(isinstance(summary, dict), "internal summary error")
    if commands["browser"] != 0 and summary["failed"] == 0:
        raise ValueError("browser exited non-zero without recording a failed item")
    if reject_not_run and summary["not_run"] > 0:
        raise ValueError(f"bundle contains {summary['not_run']} not_run item(s); required items cannot be skipped")
    if not allow_item_failures and (summary["failed"] > 0 or commands["browser"] != 0):
        raise ValueError(f"bundle contains {summary['failed']} failed item(s)")

    browser_pass = bool(summary["failed"] == 0 and summary["not_run"] == 0 and commands["browser"] == 0)
    return {
        "schema": SCHEMA,
        "run_id": receipt["run_id"],
        "scope": scope,
        "product_sha": product_sha,
        "tool_sha": candidate_sha,
        "runner_sha": receipt["runner_sha"],
        **summary,
        "images_verified": len(checked["images"]),
        "integrity_only": bool(allow_item_failures),
        "browser_pass": browser_pass and not allow_item_failures,
        "visual_review_required": True,
        "acceptance": "pending",
    }


def _load_sibling_module(name: str, rel_path: str):
    path = REPO_ROOT / rel_path
    require(path.is_file(), f"sibling verifier not found: {path}")
    spec = importlib.util.spec_from_file_location(name, path)
    require(spec is not None and spec.loader is not None, f"cannot load module spec: {path}")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def parse_batch_spec(raw: str) -> tuple[Path, str]:
    """Parse `--batch <DIR>=<64-hex-sha256>`."""
    require("=" in raw, f"batch spec must be <DIR>=<receipt_sha256>, got {raw!r}")
    path_str, digest = raw.rsplit("=", 1)
    digest = digest.strip().lower()
    require(HEX64.fullmatch(digest) is not None, f"invalid trusted receipt sha256 in batch spec: {digest!r}")
    return Path(path_str), digest


# The only batches allowed to combine two runners: DEV-7/DEV-8 runs 51960658094/1 and 51960658096/1 (b3dd6ad6)
# with DEV-9 run 52384395374/1 (45050e6e), as published by PR #710.
PR710_RECEIPTS = frozenset((
    "28788a2f533604ad202432e4693ab598c4ddeb10bc961ac25a0352e571724551",
    "f1cf4a81386c440c39518eb579b43e3c8fe8268889546113bac0b9bb51781065",
    "a61ae4b12bf66cca30930b40ce639577bd1f20844393ff9903225b96339624e6",
))
# Prototype run 52384395403/1. Later runs reuse it because no prototype navigation has been exercised since.
PROTOTYPE_RUNNER_SHA = "45050e6e6b992fed6f193c5e8b098b81ffcfdcc4"


def _verify_batch_bundle(
    folder: Path,
    trusted_receipt_sha256: str,
    *,
    product_sha: str,
    candidate_sha: str,
    uat_pr: int,
    expected_runner_sha: str | None = None,
    expected_ops_runner_sha: str | None = None,
    expected_prototype_runner_sha: str | None = None,
) -> tuple[dict[str, object], str, str, list[dict[str, object]], tuple[str, ...]]:
    """Verify one complete evidence bundle directory against its schema verifier, trusted SHA-256, and trusted runner SHA."""
    require(HEX64.fullmatch(trusted_receipt_sha256) is not None, f"invalid trusted receipt sha256: {trusted_receipt_sha256!r}")
    require(folder.is_dir(), f"batch must be a complete evidence directory (bare receipt rejected): {folder}")
    if (folder / "operations-receipt.json").is_file():
        receipt_file = folder / "operations-receipt.json"
        items_file = folder / "operations.json"
    elif (folder / "prototype-receipt.json").is_file():
        receipt_file = folder / "prototype-receipt.json"
        items_file = folder / "prototype.json"
    else:
        raise ValueError(f"batch directory has no recognized receipt JSON: {folder}")

    raw_receipt = check_regular_file(receipt_file, receipt_file.name)
    actual_digest = sha256_hex(raw_receipt)
    require(actual_digest == trusted_receipt_sha256, f"trusted receipt sha256 mismatch in {folder}")
    receipt = decode_json(raw_receipt)
    require(isinstance(receipt, dict), f"invalid receipt object: {receipt_file}")
    schema = receipt.get("schema")
    scope = receipt.get("scope")
    require(isinstance(scope, str) and scope.strip() != "", f"missing batch scope in {folder}")
    reported_runner_sha = receipt.get("runner_sha")
    require(
        isinstance(reported_runner_sha, str) and HEX40.fullmatch(reported_runner_sha) is not None and reported_runner_sha != MATRIX_BASE,
        f"invalid runner_sha in {folder}: {reported_runner_sha!r}",
    )

    if schema == SCHEMA:
        require(
            expected_runner_sha is not None,
            f"reconcile_matrix requires trusted runner_sha for DEV-9 batch {folder} ({schema}/{scope})",
        )
        verify_bundle(
            folder,
            trusted_receipt_sha256,
            candidate_sha=candidate_sha,
            product_sha=product_sha,
            uat_pr=uat_pr,
            scope=scope,
            runner_sha=expected_runner_sha,
            allow_item_failures=True,
        )
        expected_ids = SCOPES[scope]
    elif schema == PROTOTYPE_SCHEMA:
        proto_runner = expected_prototype_runner_sha or expected_runner_sha
        require(
            proto_runner is not None,
            f"reconcile_matrix requires trusted runner_sha/prototype_runner_sha for prototype batch {folder} ({schema}/{scope})",
        )
        rp = _load_sibling_module("_ux4_reconcile_proto", "tools/ux4-uat-prototype-windows/run_prototype.py")
        rp.verify_bundle(
            folder,
            trusted_receipt_sha256,
            candidate_sha=candidate_sha,
            product_sha=product_sha,
            uat_pr=uat_pr,
            scope=scope,
            runner_sha=proto_runner,
            allow_item_failures=True,
        )
        expected_ids = tuple(rp.SCOPES[scope])
    elif schema == LEGACY_OPERATIONS_SCHEMA:
        dev7 = _load_sibling_module("_ux4_reconcile_dev7", "tools/ux4-uat-operations-windows/run_operations.py")
        dev8 = _load_sibling_module("_ux4_reconcile_dev8", "tools/ux4-uat-operations-uc08-14/run_operations.py")
        if scope in dev7.SCOPES:
            cfg = dev7.DEV7_CONFIG
        elif scope in dev8.SCOPES:
            cfg = dev8.DEV8_CONFIG
        else:
            raise ValueError(f"unknown legacy operations scope {scope!r} in {folder}")
        ops_runner = expected_ops_runner_sha or expected_runner_sha
        require(
            ops_runner is not None,
            f"reconcile_matrix requires trusted runner_sha/ops_runner_sha for {scope} batch {folder}",
        )
        require(
            reported_runner_sha == ops_runner,
            f"legacy runner_sha mismatch for {scope}: expected {ops_runner}, got {reported_runner_sha}",
        )
        dev7.verify_bundle(
            folder,
            trusted_receipt_sha256,
            candidate_sha=candidate_sha,
            product_sha=product_sha,
            uat_pr=uat_pr,
            scope=scope,
            allow_item_failures=True,
            runner_sha=ops_runner,
            config=cfg,
        )
        require(receipt.get("stage") == "closed", f"legacy batch stage incomplete in {folder}: {receipt.get('stage')!r}")
        require(receipt.get("matrix_sha256") == COVERAGE_SHA256, f"legacy batch matrix_sha256 mismatch in {folder}")
        expected_ids = tuple(cfg.scopes[scope])
    else:
        raise ValueError(f"unsupported batch schema {schema!r} in {folder}")

    raw_items = check_regular_file(items_file, items_file.name)
    items_doc = decode_json(raw_items)
    require(isinstance(items_doc, dict) and isinstance(items_doc.get("items"), list), f"invalid items doc in {folder}")
    item_details: list[dict[str, object]] = items_doc["items"]
    return receipt, actual_digest, str(folder), item_details, expected_ids


def reconcile_matrix(
    batch_specs: list[tuple[Path, str]],
    *,
    product_sha: str = EXPECTED_PRODUCT_SHA,
    candidate_sha: str = EXPECTED_TOOL_SHA,
    uat_pr: int = EXPECTED_UAT_PR,
    runner_sha: str | None = None,
    ops_runner_sha: str | None = None,
    prototype_runner_sha: str | None = None,
    require_complete_390: bool = False,
) -> dict[str, object]:
    """Reconcile multiple fully verified evidence bundles against the authoritative 390-item matrix."""
    check_sha_binding(candidate_sha, product_sha, uat_pr, runner_sha=runner_sha)
    if ops_runner_sha is not None:
        check_sha_binding(candidate_sha, product_sha, uat_pr, runner_sha=ops_runner_sha)
    if prototype_runner_sha is not None:
        check_sha_binding(candidate_sha, product_sha, uat_pr, runner_sha=prototype_runner_sha)
    effective_ops_runner_sha = ops_runner_sha or runner_sha
    effective_proto_runner_sha = prototype_runner_sha or PROTOTYPE_RUNNER_SHA
    require(len(batch_specs) >= 1, "at least one --batch is required")
    _, cases, _ = load_authoritative_matrix()
    universe = set(cases)

    batches_meta: list[dict[str, object]] = []
    entries: dict[str, dict[str, object]] = {}
    seen_run_ids: set[str] = set()
    seen_receipt_digests: set[str] = set()
    seen_batch_keys: set[tuple[str, str]] = set()

    for item in batch_specs:
        require(
            isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], Path) and isinstance(item[1], str),
            f"batch entry must be (Path, trusted_receipt_sha256) (bare receipt rejected): {item!r}",
        )
        batch_path, trusted_sha = item
        receipt, receipt_digest, label, item_details, expected_ids = _verify_batch_bundle(
            batch_path.resolve(),
            trusted_sha,
            product_sha=product_sha,
            candidate_sha=candidate_sha,
            uat_pr=uat_pr,
            expected_runner_sha=runner_sha,
            expected_ops_runner_sha=effective_ops_runner_sha,
            expected_prototype_runner_sha=effective_proto_runner_sha,
        )
        schema = str(receipt["schema"])
        scope = str(receipt["scope"])
        batch_runner_sha = str(receipt["runner_sha"])
        run_id = receipt.get("run_id")

        require(receipt_digest not in seen_receipt_digests, f"duplicate receipt digest across batches: {receipt_digest}")
        seen_receipt_digests.add(receipt_digest)
        batch_key = (schema, scope)
        require(batch_key not in seen_batch_keys, f"duplicate (schema, scope) batch: {batch_key}")
        seen_batch_keys.add(batch_key)
        if run_id is not None:
            run_id_str = check_uuid(run_id, f"batch.run_id ({label})")
            require(run_id_str not in seen_run_ids, f"duplicate run_id across batches: {run_id_str}")
            seen_run_ids.add(run_id_str)
        else:
            run_id_str = None

        item_statuses = receipt.get("item_statuses")
        require(isinstance(item_statuses, dict) and len(item_statuses) > 0, f"missing item_statuses in {label}")
        require(
            set(item_statuses) == set(expected_ids),
            f"batch item_statuses keys do not match exact {schema}/{scope} IDs in {label}",
        )

        # Enforce 1:1 unique detail items matching receipt statuses
        detail_map: dict[str, dict[str, object]] = {}
        for d in item_details:
            require(isinstance(d, dict) and isinstance(d.get("id"), str), f"invalid detail item in {label}")
            did = str(d["id"])
            require(did not in detail_map, f"duplicate detail item ID {did} in {label}")
            require(d.get("status") == item_statuses.get(did), f"detail status mismatch for {did} in {label}")
            detail_map[did] = d
        require(set(detail_map) == set(expected_ids), f"detail items do not match exact scope IDs in {label}")

        for item_id, status in item_statuses.items():
            require(item_id in universe, f"unknown matrix ID {item_id!r} in {label}")
            require(status in VALID_STATUSES, f"invalid status {status!r} for {item_id} in {label}")
            require(item_id not in entries, f"duplicate item ID across batches: {item_id}")
            detail = detail_map[item_id]
            if item_id in KNOWN_PRODUCT_FAILURES_AT_M and product_sha == EXPECTED_PRODUCT_SHA:
                expected_schema = KNOWN_PRODUCT_FAILURE_SCHEMAS_AT_M[item_id]
                require(
                    schema == expected_schema,
                    f"known M={EXPECTED_PRODUCT_SHA[:8]} product failure {item_id} must come from {expected_schema}, got {schema}",
                )
                require(
                    status == "failed",
                    f"cannot overwrite known M={EXPECTED_PRODUCT_SHA[:8]} product failure {item_id} as {status!r}",
                )
                require(
                    detail.get("defect_classification") == "product" and bool(detail.get("product_card")),
                    f"known failure {item_id} missing product defect metadata",
                )
                if item_id in KNOWN_PRODUCT_FAILURE_CARDS_AT_M:
                    expected_card = KNOWN_PRODUCT_FAILURE_CARDS_AT_M[item_id]
                    require(
                        detail.get("product_card") == expected_card,
                        f"known failure {item_id} must keep product_card={expected_card!r}, got {detail.get('product_card')!r}",
                    )
            shots = detail.get("screenshots") or {}
            images = [entry for entry in (
                shots.get("before"), shots.get("after"), shots.get("failure"), *(shots.get("extra") or []),
            ) if entry is not None]
            record: dict[str, object] = {
                "id": item_id,
                "category": categorize_id(item_id),
                "prototype": bool(cases[item_id].get("prototype")),
                "status": status,
                "batch_scope": scope,
                "schema": schema,
                "run_id": run_id_str,
                "product_sha": receipt["product_sha"],
                "tool_sha": receipt["tool_sha"],
                "runner_sha": batch_runner_sha,
                "receipt_sha256": receipt_digest,
                "roles_used": detail.get("roles_used", []),
                "defect_classification": detail.get("defect_classification"),
                "product_card": detail.get("product_card"),
                "first_failure_assertion": detail.get("first_failure_assertion"),
                "not_run_reason": detail.get("not_run_reason"),
                "screenshots": [entry["file"] for entry in images],
                "screenshot_sha256": {entry["file"]: entry["sha256"] for entry in images},
            }
            entries[item_id] = record

        batches_meta.append({
            "source": label,
            "schema": schema,
            "scope": scope,
            "run_id": run_id_str,
            "product_sha": receipt["product_sha"],
            "tool_sha": receipt["tool_sha"],
            "runner_sha": batch_runner_sha,
            "windows": receipt.get("windows"),
            "edge": receipt.get("edge"),
            "receipt_sha256": receipt_digest,
            "item_count": len(item_statuses),
        })

    operation_batches = [b for b in batches_meta if b["schema"] != PROTOTYPE_SCHEMA]
    operation_runners = {str(b["runner_sha"]) for b in operation_batches}
    require(
        len(operation_runners) <= 1 or {b["receipt_sha256"] for b in operation_batches} <= PR710_RECEIPTS,
        f"mixed runners across DEV-7/DEV-8/DEV-9 batches: {sorted(operation_runners)}",
    )

    ordered_ids = sorted(universe)
    index: list[dict[str, object]] = []
    missing_ids: list[str] = []
    by_category: dict[str, Counter[str]] = {}
    totals: Counter[str] = Counter()

    for item_id in ordered_ids:
        cat = categorize_id(item_id)
        by_category.setdefault(cat, Counter())
        if item_id in entries:
            rec = entries[item_id]
            status = str(rec["status"])
            index.append(rec)
        else:
            status = "missing"
            missing_ids.append(item_id)
            index.append({
                "id": item_id,
                "category": cat,
                "prototype": bool(cases[item_id].get("prototype")),
                "status": "missing",
                "batch_scope": None,
                "schema": None,
                "run_id": None,
                "product_sha": product_sha,
                "tool_sha": candidate_sha,
                "runner_sha": None,
                "receipt_sha256": None,
            })
        by_category[cat][status] += 1
        totals[status] += 1

    if require_complete_390 and missing_ids:
        raise ValueError(f"incomplete 390-item matrix: {len(missing_ids)} missing IDs (first: {missing_ids[:5]})")

    known_failures_present = {
        fid: entries[fid]["status"] if fid in entries else "missing"
        for fid in KNOWN_PRODUCT_FAILURES_AT_M
    }
    if require_complete_390:
        require(seen_batch_keys == {
            (LEGACY_OPERATIONS_SCHEMA, "uc01-uc07"), (LEGACY_OPERATIONS_SCHEMA, "uc08-uc14"),
            (SCHEMA, FULL_SCOPE), (PROTOTYPE_SCHEMA, "prototype-all"),
        }, "complete matrix requires the four full, independently verified batches")
        for fid, st in known_failures_present.items():
            require(
                st == "failed",
                f"known M={EXPECTED_PRODUCT_SHA[:8]} product failure {fid} must remain failed, got {st!r}",
            )
    eligible = (
        len(missing_ids) == 0
        and totals["failed"] == 0
        and totals["not_run"] == 0
        and totals["passed"] == TOTAL_MATRIX_ITEMS
    )
    return {
        "schema": "UX4-UAT-Matrix-Reconciliation/1",
        "coverage_sha256": COVERAGE_SHA256,
        "product_sha": product_sha,
        "tool_sha": candidate_sha,
        "runner_sha": runner_sha,
        "ops_runner_sha": effective_ops_runner_sha,
        "prototype_runner_sha": effective_proto_runner_sha,
        "uat_pr": uat_pr,
        "total": TOTAL_MATRIX_ITEMS,
        "passed": totals["passed"],
        "failed": totals["failed"],
        "not_run": totals["not_run"],
        "missing": len(missing_ids),
        "missing_ids": missing_ids,
        "by_category": {
            cat: {
                "total": sum(cnt.values()),
                "passed": cnt["passed"],
                "failed": cnt["failed"],
                "not_run": cnt["not_run"],
                "missing": cnt["missing"],
            }
            for cat, cnt in sorted(by_category.items())
        },
        "known_product_failures_at_m": known_failures_present,
        "batches": batches_meta,
        "operational_acceptance_eligible": eligible,
        "acceptance": "pending",
        "visual_review_required": True,
        "items": index,
    }


def format_reconciliation_markdown(report: dict[str, object]) -> str:
    lines = [
        "# UX4-UAT 390 項全矩陣對帳報告（合成環境核驗索引）",
        "",
        f"- 產品基準 `M`：`{report['product_sha']}`",
        f"- 工具基準 `C`：`{report['tool_sha']}`（PR #{report['uat_pr']}）",
        f"- 綁定 DEV-9 執行器 `runner_sha`：`{report.get('runner_sha') or 'legacy-only'}`",
        f"- 綁定 DEV-7/DEV-8 執行器 `ops_runner_sha`：`{report.get('ops_runner_sha') or 'n/a'}`",
        f"- 綁定 Prototype 執行器 `prototype_runner_sha`：`{report.get('prototype_runner_sha') or 'n/a'}`",
        f"- `coverage.json` SHA-256：`{report['coverage_sha256']}`",
        (
            f"- 總計 `{report['total']}` 項：**`passed: {report['passed']}`、`failed: {report['failed']}`、"
            f"`not_run: {report['not_run']}`、`missing: {report['missing']}`**"
        ),
        f"- 可登錄 `operational_acceptance_sha`：`{report['operational_acceptance_eligible']}`（未全數通過不得登錄）",
        "- 驗收狀態：`pending`（仍須人工目視審圖、獨立審查、法遵核定與真實外部接線）",
        "",
        "## 分類統計",
        "",
        "| 類別 | 總數 | passed | failed | not_run | missing |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    by_cat = report["by_category"]
    assert isinstance(by_cat, dict)
    for cat, stats in by_cat.items():
        lines.append(
            f"| `{cat}` | {stats['total']} | {stats['passed']} | {stats['failed']} | {stats['not_run']} | {stats['missing']} |"
        )
    lines.extend(["", "## 批次來源", "", "| Scope | Schema | Run ID | Runner SHA | Windows／Edge | Receipt SHA-256 | 筆數 |", "| --- | --- | --- | --- | --- | --- | ---: |"])
    batches = report["batches"]
    assert isinstance(batches, list)
    for b in batches:
        win_edge = f"{b.get('windows') or 'n/a'} / {b.get('edge') or 'n/a'}"
        lines.append(
            f"| `{b['scope']}` | `{b['schema']}` | `{b.get('run_id') or 'legacy'}` | `{b['runner_sha'] or 'n/a'}` | `{win_edge}` | `{b['receipt_sha256']}` | {b['item_count']} |"
        )
    lines.extend(["", "## 已知 `M=7253c900` 產品失敗保留狀態", ""])
    kf = report["known_product_failures_at_m"]
    assert isinstance(kf, dict)
    for fid, status in kf.items():
        lines.append(f"- `{fid}`: `{status}`")
    lines.extend([
        "", "## 逐項原件索引", "",
        "依批次對照上表的完整收據摘要。在該批 evidence 目錄的原件中，以 items[].id 查詢操作、角色及斷言。"
        "同批 JSON 報告的 screenshot_sha256 列出逐圖摘要。缺件及未執行均不計入通過。", "",
        "| ID | 結果 | 批次 | 原件 | PNG 數 |", "| --- | --- | --- | --- | ---: |",
    ])
    for item in report["items"]:
        source = "prototype.json" if item["prototype"] else "operations.json"
        if item["status"] == "missing":
            source = "缺件"
        lines.append(
            f"| `{item['id']}` | `{item['status']}` | `{item['batch_scope'] or '缺件'}` | "
            f"`{source}` | {len(item.get('screenshots', []))} |"
        )
    lines.append("")
    return "\n".join(lines)


def prepare_policy_fixture(client, marker: Path):
    """Populate a returned policy in the same synthetic workbench, before Edge starts."""
    from qa import test_ux_v4_compliance as compliance

    runtime = client.app.state.runtime
    require(runtime.config.environment == "test" and runtime.config.synthetic_providers,
            "F17 needs the synthetic test host")
    authority = runtime.service_capabilities._authority
    require(type(authority) is compliance.CompanyAuthorityFixture and not marker.exists(),
            "F17 requires a fresh, synthetic authority")
    scope = compliance.MODEL_SIGNAL_SUBSCRIPTION
    selector = {"service_scope": scope, "document": "disclosure"}
    maker = compliance.REVIEWER

    def revision(board):
        line, = [item for item in board["lines"] if all(item[k] == v for k, v in selector.items())]
        return line["versions"]

    current = compliance.read(client, "/policies", maker)
    require(current.status_code == 200 and not revision(current.json()), "unexpected F17 policy history")
    proposal = dict(selector, change_summary="合成模型揭露待補正", applicability="僅供驗收",
                    system_impact="揭露修訂，未開放新服務", filing_note="合成退回，尚未送件", filing_receipt_asset_id=None,
                    document_asset_id=compliance.asset(client, "F17 合成揭露文件", maker)["asset_id"],
                    training_asset_id=compliance.asset(client, "F17 合成訓練文件", maker)["asset_id"])
    created = compliance.write(client, "/policies/versions", proposal, maker, version=current.json()["version"])
    require(created.status_code == 201, "F17 synthetic submission failed")
    submitted, = revision(created.json())
    reviewed = compliance.decision(client, "/policies/decisions", submitted, created.json()["version"],
                                   "return", compliance.SUPERVISOR, **selector)
    require(reviewed.status_code == 200, "F17 synthetic decision failed")
    returned, = revision(reviewed.json())
    require(returned["state"] == "returned" and returned["decision"]["actor_id"] != returned["created_by"]
            and returned["revision_sha256"] == submitted["revision_sha256"], "F17 independent return missing")

    # Only the external synthetic approval source changes for this case.
    # The production gate, policy handlers and UI evaluate their usual inputs.
    original = authority.current

    def current_approval(tenant_id, capability):
        row = original(tenant_id, capability)
        if capability == scope and marker.is_file():
            return None
        return row

    authority.current = current_approval


SECOND_TENANT_ID = "5e74a901-8c2b-5d3e-9a14-2b4f7c8e9012"
SECOND_TENANT_KEY = "tenant-2-aml-officer"


def install_second_tenant_persona(runtime) -> dict[str, str]:
    """Attach a test-only second-tenant AML identity without modifying production auth."""
    from dataclasses import replace as _replace
    from longhao_platform.types import Principal

    require(
        runtime.config.environment == "test" and runtime.config.synthetic_providers,
        "second-tenant persona requires synthetic test environment",
    )
    base_auth = runtime.base_authenticator
    token = f"Bearer synthetic-{SECOND_TENANT_KEY}"
    tenant_uuid = UUID(SECOND_TENANT_ID)
    actor_uuid = UUID("9f41c802-3e7a-4b11-8c22-1d6e5f4a3b2c")
    second_principal = Principal(
        actor_uuid,
        tenant_uuid,
        f"{SECOND_TENANT_KEY}@synthetic.invalid",
        frozenset({"aml_officer"}),
        actor_type="human",
    )
    second_view = {
        "key": SECOND_TENANT_KEY,
        "label": "第二租戶 AML 專員",
        "group": "客戶與契約",
        "roles": ["aml_officer"],
        "actor_type": "human",
        "actor_id": str(actor_uuid),
        "authorization": token,
    }
    if not getattr(base_auth, "_dev10_second_tenant_installed", False):
        orig_personas = base_auth.personas
        orig_auth = base_auth.authenticate

        def wrapped_personas():
            items = list(orig_personas())
            if not any(it.get("key") == SECOND_TENANT_KEY for it in items):
                items.append(dict(second_view))
            return items

        def wrapped_authenticate(request):
            if request.headers.get("authorization", "") == token:
                if request.headers.get("x-tenant-id"):
                    from longhao_platform.types import PlatformError
                    raise PlatformError(400, "UNTRUSTED_TENANT_HEADER", "Tenant context comes from verified identity only.")
                return second_principal
            return orig_auth(request)

        base_auth.personas = wrapped_personas
        base_auth.authenticate = wrapped_authenticate
        base_auth._dev10_second_tenant_installed = True
    return {"identity_key": SECOND_TENANT_KEY, "tenant_id": SECOND_TENANT_ID, "authorization": token}


def _publish_model_signal(seeder, records, title_suffix: str) -> dict[str, object]:
    """Publish one synthetic model signal through the real M05/M06/M07/M08/M09 pipeline."""
    from copy import deepcopy
    from qa.test_ux_v4_decision import CASES, action as decision_action, identity, post_event
    from qa.test_ux_v4_research import publish_decision
    from qa import test_ux_v4_uat as uat

    client = seeder.client
    model_page = client.get(CASES, params={"portfolio_kind": "model"}, headers=identity())
    require(model_page.status_code == 200 and model_page.json().get("items"), f"missing template model case for {title_suffix}")
    model_tpl = client.get(f"{CASES}/{model_page.json()['items'][0]['id']}", headers=identity())
    require(model_tpl.status_code == 200, f"failed to read template model case for {title_suffix}")
    ev = deepcopy(model_tpl.json()["event"])
    ev["event_id"] = str(uuid4())
    accepted = post_event(client, ev)
    require(accepted.status_code == 202, f"model event intake failed: {accepted.status_code}")
    case_path = f"{CASES}/{accepted.json()['decision_case_id']}"
    record = client.get(case_path, headers=identity())
    taken = decision_action(client, record, "take")
    received = decision_action(client, taken, "supplement")
    assigned = decision_action(
        client, received, "assign_research", actor="research-supervisor", analyst_id=seeder.actor("analyst")
    )
    require(assigned.status_code == 200, f"model assignment failed: {assigned.status_code}")
    formal = publish_decision(client, seeder.world, assigned.json(), uat.subscription.MODEL_SIGNAL_SUBSCRIPTION)
    pubs = seeder.call("service-agent", "GET", "/publications").body["items"]
    pub = next((p for p in pubs if p.get("report_version_id") == formal["id"]), None)
    require(pub is not None, f"missing publication for {title_suffix}")
    seeder.world.tick()
    all_delivs = seeder.call("delivery-operator", "GET", "/deliveries").body["items"]
    matched = [d for d in all_delivs if d.get("publication_id") == pub["id"]]
    return {
        "decision_id": accepted.json()["decision_case_id"],
        "publication_id": pub["id"],
        "report_version_id": formal["id"],
        "deliveries": matched,
    }


def _install_no_match_customer_persona(runtime) -> dict[str, str]:
    """Attach a deterministic test-only customer identity for creating a real M03 not_suitable assessment."""
    from longhao_platform.types import PlatformError, Principal

    require(
        runtime.config.environment == "test" and runtime.config.synthetic_providers,
        "DEV-10 no-match customer persona requires synthetic test environment",
    )
    base_auth = runtime.base_authenticator
    token = "Bearer synthetic-dev10-no-match-customer"
    actor_uuid = UUID("8d32b701-4f6a-4c22-9e11-2a5b6c7d8e9f")
    principal = Principal(
        actor_uuid,
        base_auth.tenant_id(),
        "dev10-nomatch@synthetic.invalid",
        frozenset({"customer"}),
        actor_type="customer",
    )
    if not getattr(base_auth, "_dev10_no_match_customer_installed", False):
        orig_auth = base_auth.authenticate

        def wrapped_authenticate(request):
            if request.headers.get("authorization", "") == token:
                if request.headers.get("x-tenant-id"):
                    raise PlatformError(400, "UNTRUSTED_TENANT_HEADER", "Tenant context comes from verified identity only.")
                return principal
            return orig_auth(request)

        base_auth.authenticate = wrapped_authenticate
        base_auth._dev10_no_match_customer_installed = True
    return {"actor_id": str(actor_uuid), "authorization": token}


def _create_real_no_match_customer(seeder, *, label_prefix: str = "dev10-x3-nm") -> dict[str, object]:
    """Create a real customer with an actual M03 not_suitable SuitabilityAssessment (no monkeypatch)."""
    from longhao_platform import synthetic_seed as seed
    from modules.contracts_entitlements.domain import canonical_hash
    from modules.customer_identity_application.ports import VerifiedIdentity

    runtime = seeder.client.app.state.runtime
    world = seeder.world
    persona = _install_no_match_customer_persona(runtime)
    nm_token = persona["authorization"]
    nm_actor_id = persona["actor_id"]
    nm_headers = {"Authorization": nm_token}

    nm_proof = seeder.asset(f"{label_prefix} identity proof")
    seeder.service("M01", "identity_provider").register(
        nm_proof.asset_id,
        VerifiedIdentity(
            "legendflow",
            f"synthetic:{label_prefix}-{uuid4()}",
            "https://legendflow.example.invalid",
            "longhao-ops",
            seeder.now,
            seeder.now + timedelta(days=30),
            "aal2",
            "合成 X3 無匹配客戶",
            f"{label_prefix}@example.invalid",
            "+886900000499",
        ),
    )
    nm_cid = seeder.call(
        "cms-operator",
        "POST",
        "/customers",
        {
            "external_system": "legendflow",
            "verified_identity_proof_ref": nm_proof.asset_id,
            "display_name": "合成 X3 無匹配客戶",
            "marketing_source_ref": f"campaign:synthetic-{label_prefix}",
        },
    ).body["id"]
    world.link_customer(nm_actor_id, nm_cid)

    pkg_doc = seeder.asset(
        f"contract package ADVISORY-NM {label_prefix}",
        content=f"synthetic advisory nm contract terms {label_prefix}",
    )
    pkg = seeder.call(
        "contract-operator",
        "POST",
        "/contract-packages",
        {
            "package_code": "ADVISORY-NM",
            "version_label": "2026.11",
            "service_codes": [seed.SERVICE_CODE],
            "effective_from": seed.iso(seeder.now - timedelta(days=1)),
            "acceptance_terms_version": "terms-2026.11",
            "documents": [{
                "asset_id": pkg_doc.asset_id,
                "sha256": pkg_doc.sha256,
                "media_type": "application/pdf",
                "classification": "internal",
                "scan_status": "clean",
            }],
        },
    )
    pkg_approved = seeder.call(
        "compliance-reviewer",
        "POST",
        f"/contract-packages/{pkg.body['id']}/approval",
        {"decision": "approve", "reason_code": "terms_reviewed"},
        etag=pkg.etag,
    )
    pkg_id = pkg.body["id"]
    pkg_sha = canonical_hash(pkg_approved.body["documents"])

    nm_app = seeder.call(
        "cms-operator",
        "POST",
        "/applications",
        {
            "customer_id": nm_cid,
            "package_version_id": pkg_id,
            "intent": "new",
            "service_selections": [{
                "service_code": seed.SERVICE_CODE,
                "offer_version": "offer-2026.11",
                "quantity": 1,
                "billing_interval": "year",
                "quoted_price": {"amount": "12000.00", "currency": "TWD"},
                "tax_mapping_version": seed.TAX_MAPPING_VERSION,
            }],
        },
    ).body["id"]

    esign_consent = seed._consent(seeder, nm_cid, "electronic_signing", f"{label_prefix} esign consent")
    cur_app = seeder.call("cms-operator", "GET", f"/applications/{nm_app}")
    session = seeder.call(
        "contract-operator",
        "POST",
        f"/applications/{nm_app}/customer-signature",
        {
            "package_version_id": pkg_id,
            "package_sha256": pkg_sha,
            "electronic_signing_consent_id": esign_consent,
            "return_route": "application_progress",
        },
        etag=cur_app.etag,
    ).body
    signed_doc = seeder.asset(f"signed contract {nm_app}", content=f"synthetic signed container {nm_app}", customer_id=nm_cid)
    verif_doc = seeder.asset(f"signature verification {nm_app}")
    seeder.call(
        "signature-adapter",
        "POST",
        "/webhooks/customer-signatures",
        {
            "event_id": str(uuid4()),
            "provider_session_ref": session["provider_session_ref"],
            "application_id": nm_app,
            "package_version_id": pkg_id,
            "document_sha256": pkg_sha,
            "result": "signed",
            "signed_asset_id": signed_doc.asset_id,
            "signed_file_sha256": signed_doc.sha256,
            "provider_signed_at": seed.iso(seeder.now),
            "verification_evidence_asset_id": verif_doc.asset_id,
        },
        headers=seeder.webhook_headers("m02-signature-provider", signature="valid"),
    )
    signature_id = seed.latest_event(world, "application.customer_signed", application_id=nm_app)["payload"]["customer_signature_id"]

    cur_app = seeder.call("cms-operator", "GET", f"/applications/{nm_app}")
    submission = seeder.call(
        None,
        "POST",
        f"/applications/{nm_app}/kyc-submissions",
        {"form_version": "m03-kyc-form-v1", "customer_signature_id": signature_id},
        etag=cur_app.etag,
        headers=nm_headers,
    )
    kyc_id = submission.body["id"]
    identity_doc = seeder.asset(
        f"{label_prefix} identity document",
        content=f"synthetic identity document {label_prefix}",
        customer_id=nm_cid,
        classification="customer_confidential",
    )
    upload = seeder.call(
        None,
        "POST",
        f"/kyc-submissions/{kyc_id}/document-uploads",
        {
            "document_type": "identity_front",
            "filename_extension": "png",
            "media_type": "image/png",
            "size_bytes": 20480,
            "sha256": identity_doc.sha256,
        },
        etag=submission.etag,
        headers=nm_headers,
    )
    document_id = upload.body["asset_id"]
    world.tick()
    decl_consent = seed._consent(seeder, nm_cid, "suitability_declaration", f"{label_prefix} kyc declaration")
    submitted = seeder.call(
        None,
        "POST",
        f"/kyc-submissions/{kyc_id}/submit",
        {
            "form_version": "m03-kyc-form-v1",
            "document_ids": [document_id],
            "declaration_consent_id": decl_consent,
            "answers": [
                {"question_id": "occupation", "answer_type": "text", "text_value": "工程師"},
                {"question_id": "identity_basis", "answer_type": "choice", "choice_codes": ["national_id"]},
            ],
        },
        etag=upload.etag,
        headers=nm_headers,
    )
    seeder.call(
        "kyc-reviewer",
        "POST",
        f"/kyc-submissions/{kyc_id}/decision",
        {
            "decision": "approve",
            "identity_verification_method": "manual_document_review",
            "verification_evidence_ids": [document_id],
            "reason_code": "evidence_confirmed",
            "next_review_due_at": seed.iso(seeder.now + timedelta(days=365)),
        },
        etag=submitted.etag,
    )
    cur_app = seeder.call("cms-operator", "GET", f"/applications/{nm_app}")
    nm_assess_id = seeder.call(
        "suitability-reviewer",
        "POST",
        f"/applications/{nm_app}/suitability-assessments",
        {
            "kyc_submission_id": kyc_id,
            "questionnaire_version": "m03-suitability-questionnaire-v1",
            "rule_version": "m03-suitability-rule-v1",
            "service_codes": ["leveraged_fx"],
            "decision": "not_suitable",
            "answers": [
                {"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": ["low"]},
                {"question_id": "investment_experience_years", "answer_type": "number", "number_value": "1"},
            ],
            "conditions": [],
            "reason_code": "risk_tolerance_mismatch",
            "next_review_due_at": seed.iso(seeder.now + timedelta(days=365)),
        },
        etag=cur_app.etag,
    ).body["id"]
    world.tick()
    nm_assess = seeder.call("suitability-reviewer", "GET", f"/suitability-assessments/{nm_assess_id}", expect=(200,)).body
    require(nm_assess.get("id") == nm_assess_id, "X3 suitability assessment readback mismatch")
    nm_view = seeder.call("suitability-reviewer", "GET", f"/customers/{nm_cid}/portfolio-matching").body
    require(
        nm_view.get("state") == "no_match"
        and (nm_view.get("candidates") or []) == []
        and nm_view.get("assessment_ref") == nm_assess_id,
        f"X3 no-match customer unexpected matching view: {nm_view}",
    )
    return {
        "customer_id": nm_cid,
        "assessment_id": nm_assess_id,
        "state": nm_view.get("state"),
        "candidates_count": 0,
        "version": nm_view.get("version"),
    }


def prepare_dev10_remaining_fixture(seeder, records: dict[str, object]) -> dict[str, object]:
    """Seed isolated DEV-10 prerequisites for remaining 15 items strictly before manual_scenarios.scroll."""
    from contextlib import nullcontext
    from dataclasses import replace as _replace
    from decimal import Decimal
    from hashlib import sha256 as _sha256
    import hmac as _hmac
    from secrets import token_bytes
    from unittest.mock import patch

    from longhao_platform import synthetic_seed as seed
    from modules.legendflow_delivery.domain import CHANNEL_PROVIDER_NAME
    from modules.legendflow_delivery.ports import IntegrationKey
    from qa import test_ux_v4_crm as crm_qa
    from qa import test_ux_v4_finance as finance_qa
    from qa import test_ux_v4_people as people_qa
    from qa import test_ux_v4_subscriptions as sub_qa
    from qa import test_ux_v4_uat as uat

    client = seeder.client
    runtime = client.app.state.runtime
    require(
        runtime.config.environment == "test" and runtime.config.synthetic_providers,
        "DEV-10 remaining fixture requires synthetic test environment",
    )
    world = seeder.world
    dev10: dict[str, object] = {}

    # 1. X3 — Dedicated customer with a real M03 not_suitable SuitabilityAssessment (GET 200 -> 適合度詳情).
    dev10["no_match"] = _create_real_no_match_customer(seeder, label_prefix="dev10-x3-nm")

    # 2. F06 — Verify whether M10 exposes an unassigned claimable S01 worklist item.
    worklist_items = seeder.call("sales", "GET", "/crm/worklists").body.get("items") or []
    s01_info = seeder.call("sales", "GET", "/crm/sources/S01").body
    s01_rule = s01_info.get("active_rule")
    s01_matches = [
        r for r in (s01_info.get("decisions") or [])
        if r.get("rule_number") == s01_rule and r.get("consent_evidence_id") and r.get("opportunity_id")
    ]
    unassigned_s01 = [
        it for it in worklist_items
        if not it.get("owner_id")
        and "set_next_action" in (it.get("allowed_actions") or [])
        and any(m["opportunity_id"] == it.get("opportunity_id") and m["customer_id"] == it.get("customer_id") for m in s01_matches)
    ]
    if unassigned_s01:
        dev10["f06_unassigned"] = {"available": True, "opportunity_id": unassigned_s01[0]["opportunity_id"]}
    else:
        dev10["f06_unassigned"] = {
            "available": False,
            "handoff_reason": (
                "apps/api/src/modules/crm/ux_sources.py:405-417 generate_source always assigns an owner "
                "via _choose(available, ...); no public API creates an unassigned S01 source worklist item."
            ),
        }

    # 3. F07 / flow-sales / X10 — Backdated mature S01 v1 cohort.
    m10 = world.service("M10", "service")
    orig_clock = m10._clock
    try:
        from modules.crm.synthetic_sources import synthetic_id

        backdated = datetime.now(timezone.utc) - timedelta(days=45)
        existing_s01 = next(
            (sig for sig in m10.source_inputs.signal_records.values() if sig.source == "S01" and sig.consent_granted),
            None,
        )
        if existing_s01 is not None:
            for idx in range(3):
                label = f"dev10-rem-s01-{idx}-{uuid4()}"
                sig_id = synthetic_id(f"signals/{label}")
                m10.source_inputs.signal_records[sig_id] = _replace(
                    existing_s01,
                    id=sig_id,
                    customer_id=synthetic_id(f"customers/{label}"),
                    occurred_at=backdated - timedelta(minutes=idx + 1),
                    consent_evidence_id=synthetic_id(f"consents/{label}"),
                    consent_granted=True,
                    signals=1,
                )
        m10._clock = lambda: backdated
        crm_qa.generate(seeder, "S01")
    finally:
        m10._clock = orig_clock
    cohorts = seeder.call("sales-supervisor", "GET", "/crm/sources/S01/cohorts").body.get("cohorts") or []
    mature = [c for c in cohorts if (c.get("denominator") or 0) > 0 and c.get("success_rate") is not None]
    dev10["crm_mature"] = {
        "mature_s01_count": len(mature),
        "mature_opportunity_ids": list(mature[0].get("opportunity_ids") or []) if mature else [],
        "first_mature": (
            {
                "rule_number": mature[0].get("rule_number"),
                "offer": mature[0].get("offer"),
                "month": mature[0].get("month"),
                "segment": mature[0].get("segment"),
                "campaign": mature[0].get("campaign"),
                "maturity_days": mature[0].get("maturity_days"),
                "assigned": mature[0].get("assigned"),
                "immature": mature[0].get("immature"),
                "minimum_sample": mature[0].get("minimum_sample"),
                "sample": mature[0].get("sample"),
                "denominator": mature[0].get("denominator"),
                "success_rate": mature[0].get("success_rate"),
                "opportunity_ids": list(mature[0].get("opportunity_ids") or []),
            }
            if mature else None
        ),
        "x10_handoff_reason": (
            "X10 v2 rule is created/approved interactively in the browser with future effective_from; "
            "maturing v2 requires advancing M10 clock after UI approval."
        ),
    }

    # 4. F11 — Dedicated signed model publication + delivered receipt + replacement correction + withdrawal.
    try:
        orig_pub_info = _publish_model_signal(seeder, records, "f11-orig")
        orig_pub_id = str(orig_pub_info["publication_id"])
        orig_deliv = next(
            (d for d in orig_pub_info["deliveries"] if d.get("customer_id") == records["standard"]["customer_id"]),
            orig_pub_info["deliveries"][0],
        )
        # Register delivered webhook receipt for orig_deliv.
        ckey = IntegrationKey(
            f"dev10-f11-{uuid4().hex[:8]}",
            world.tenant_id,
            token_bytes(32),
            CHANNEL_PROVIDER_NAME[orig_deliv["channel"]],
        )
        seeder.service("M09", "integration_keys").register(ckey)
        receipt_ev_id = str(uuid4())
        raw_cb = json.dumps({
            "event_id": receipt_ev_id,
            "delivery_id": orig_deliv["id"],
            "provider_message_ref": orig_deliv["provider_message_ref"],
            "provider_status": "delivered",
            "provider_occurred_at": seed.iso(datetime.now(timezone.utc)),
            "provider_receipt_asset_id": seeder.asset("dev10 f11 delivery").asset_id,
        }).encode()
        cb_headers = seeder.webhook_headers(ckey.key_id, epoch=True)
        material = "\n".join((
            cb_headers["X-Webhook-Timestamp"], cb_headers["X-Webhook-Nonce"],
            "POST", "/api/v1/webhooks/message-receipts", _sha256(raw_cb).hexdigest(),
        ))
        cb_headers["X-Webhook-Signature"] = _hmac.new(ckey.secret, material.encode(), _sha256).hexdigest()
        cb_res = seeder.call(None, "POST", "/webhooks/message-receipts", raw=raw_cb, headers=cb_headers, expect=(202,)).body

        corr_pub_info = _publish_model_signal(seeder, records, "f11-corr")
        corr_pub_id = str(corr_pub_info["publication_id"])
        corr_rv_id = str(corr_pub_info["report_version_id"])
        # get_publication authorizes analyst / service_agent / compliance_reviewer (service.py:472),
        # while link_publication_correction authorizes analyst_reviewer (service.py:330).
        orig_pub_obj = seeder.call("service-agent", "GET", f"/publications/{orig_pub_id}")
        link_res = seeder.call(
            "analyst-reviewer", "POST", f"/publications/{orig_pub_id}/correction-links",
            {
                "replacement_publication_id": corr_pub_id,
                "replacement_report_version_id": corr_rv_id,
                "reason_code": "material_correction",
            },
            etag=orig_pub_obj.etag, expect=(200, 201),
        )
        world.tick()
        # M08 treats "corrected" and "withdrawn" as mutually exclusive terminal states
        # (service.py:53,292,375), so withdrawal runs on a separate signed model publication.
        withdrawn_pub_info = _publish_model_signal(seeder, records, "f11-withdraw")
        withdrawn_pub_id = str(withdrawn_pub_info["publication_id"])
        withdrawn_pub_obj = seeder.call("service-agent", "GET", f"/publications/{withdrawn_pub_id}")
        withdraw_res = seeder.call(
            "compliance-supervisor", "POST", f"/publications/{withdrawn_pub_id}/withdrawal",
            {
                "reason_code": "superseded_by_correction",
                "evidence_asset_id": seeder.asset("dev10 f11 withdraw").asset_id,
                "notify_recipients": False,
                "notice_template_version": "withdrawal-notice-v1",
            },
            etag=withdrawn_pub_obj.etag, expect=(200,),
        )
        world.tick()
        refreshed_delivs = seeder.call("delivery-operator", "GET", "/deliveries").body["items"]
        corr_deliv = next(
            (d for d in refreshed_delivs if d.get("replaces_delivery_id") == orig_deliv["id"]),
            None,
        )
        dev10["f11_correction"] = {
            "available": corr_deliv is not None and withdraw_res.body.get("state") == "withdrawn",
            "publication_id": orig_pub_id,
            "corrected_state": link_res.body.get("state"),
            "withdrawn_publication_id": withdrawn_pub_id,
            "withdrawn_state": withdraw_res.body.get("state"),
            "delivery_id": orig_deliv["id"],
            "delivery_version": orig_deliv.get("version"),
            "entitlement_id": orig_deliv.get("entitlement_id"),
            "entitlement_version": orig_deliv.get("entitlement_version"),
            "receipt_id": cb_res.get("receipt_id"),
            "receipt_event": receipt_ev_id,
            "correction_publication_id": corr_pub_id,
            "correction_delivery_id": corr_deliv["id"] if corr_deliv else None,
            "link_status": link_res.status,
        }
    except Exception as exc:
        dev10["f11_correction"] = {"available": False, "handoff_reason": str(exc)}

    # 5. X1 / X7 — manual_workbench binds only member-a to MODEL_SIGNAL_SUBSCRIPTION. member-b is the private
    # workspace member, so a second model recipient needs a new persona in synthetic_identities.py (not in this scope).

    # 6. UC-19.exception / UC-19.return / F19 — Frozen ready_to_sign report (instrument 2330)
    # assigned to analyst-signer + qualified replacement analyst-2 (follows qa/test_ux_v4_people.py:210-235).
    # Do NOT pre-approve a trade declaration on 2330 here; UC-19.normal submits TWSE:2330 live,
    # triggering PEOPLE_INSTRUMENT_CONFLICT for UC-19.exception and recusal/reassign to analyst-2 for UC-19.return.
    try:
        from modules.report_signature.ports import QualifiedCredential

        version, content, _etag = people_qa.frozen_report(
            seeder, instrument="2330", title="DEV-10 利衝迴避待簽研究"
        )
        people_qa.signing_ready(seeder, content["credential_id"])
        people_qa.change_work(seeder, "research-supervisor", version, 1, "assign", "analyst-signer")

        replacement = "analyst-2"
        repl_cred = str(uuid4())
        seeder.service("M07", "qualifications").register(
            world.tenant_id,
            seeder.actor(replacement),
            repl_cred,
            QualifiedCredential(
                repl_cred,
                seeder.actor(replacement),
                "analyst_report",
                seeder.now + timedelta(days=60),
                f"subject:{seeder.actor(replacement)}",
            ),
        )
        grant_scope = {
            "role": "analyst_signer",
            "purpose": "analyst_report",
            "classification": "research_confidential",
            "resource_id": version,
            "valid_until": seed.iso(seeder.now + timedelta(days=20)),
        }
        people_qa.approved(seeder, "grant", grant_scope, subject=replacement)
        people_qa.signing_ready(seeder, repl_cred, subject=replacement)
        work_items = seeder.call("analyst-signer", "GET", "/people/work-items").body.get("items") or []
        seeded_item = next((w for w in work_items if w.get("report_version_id") == version), None)
        dev10["uc19_people"] = {
            "available": seeded_item is not None and seeded_item.get("state") == "ready_to_sign",
            "report_version_id": version,
            "second_signer": replacement,
            "replacement_credential_id": repl_cred,
            "state": seeded_item.get("state") if seeded_item else None,
            "ready_to_sign_count": sum(1 for w in work_items if w.get("state") == "ready_to_sign"),
        }
    except Exception as exc:
        dev10["uc19_people"] = {"available": False, "handoff_reason": str(exc)}

    # 7. flow-control — Confirmed EARNED refund reaching original commission run/entry once.
    # earned_refund_window exists on newer dev but NOT on frozen M=7253c900; fall back to nullcontext().
    try:
        std_info = records["standard"]
        fin_info = records["finance"]
        with getattr(finance_qa, "earned_refund_window", nullcontext)():
            earned_body = finance_qa.refund_body(
                seeder, std_info, 500, recognition=fin_info["recognition"], earned=500
            )
            r_path, r_id, _pkey = finance_qa.approve_and_send(seeder, earned_body)
            cb_body, receipt_asset = finance_qa.confirmed_callback(seeder, r_id, 500)
            cb_body["event_id"] = _load_dev7_module().dev10_event_id("x8-refund-callback", r_id)
            cb_out = finance_qa.send_callback(seeder, cb_body)
            world.tick()
        impact = seeder.call("finance-operator", "GET", f"{r_path}/impact").body
        comm_trace = seeder.call("commission-operator", "GET", f"/commissions/refunds/{r_id}/trace").body
        for row in comm_trace.get("items") or []:
            prop_amt = Decimal(str((row.get("proposed_adjustment") or {}).get("amount") or "0"))
            if prop_amt < 0 and row.get("adjustment") is None:
                seeder.call(
                    "commission-operator",
                    "POST",
                    "/commissions/adjustments",
                    {
                        "original_entry_id": row["original_entry_id"],
                        "refund_id": r_id,
                        "attributable_recognition_id": row["recognition_id"],
                        "adjustment_amount": finance_qa.money(prop_amt),
                        "reason_code": "synthetic_verified_reversal",
                        "evidence_asset_id": receipt_asset,
                    },
                )
        comm_trace = seeder.call("finance-operator", "GET", f"/commissions/refunds/{r_id}/trace").body
        items_with_adj = [it for it in (comm_trace.get("items") or []) if it.get("adjustment")]
        all_approved = all(it["adjustment"].get("state") == "approved" for it in items_with_adj)
        dev10["flow_control_earned_refund"] = {
            "available": (
                len(items_with_adj) >= 1
                and all_approved
                and impact.get("refund", {}).get("state") == "accounting_adjusted"
            ),
            "refund_id": r_id,
            "refund_version": impact.get("refund", {}).get("version"),
            "journal_id": (impact.get("journal") or {}).get("id"),
            "receipt_id": receipt_asset,
            "callback_status": cb_out.get("status"),
            "commission_adjustment_count": len(items_with_adj),
            "commission_adjustments_approved": all_approved,
            "commission_run_id": items_with_adj[0]["original_run_id"] if items_with_adj else None,
            "commission_entry_id": items_with_adj[0]["original_entry_id"] if items_with_adj else None,
            "adjustment_id": items_with_adj[0]["adjustment"]["id"] if items_with_adj else None,
            "adjustment_amount": items_with_adj[0]["adjustment"]["amount"]["amount"] if items_with_adj else None,
            "_cb_body": cb_body,
        }
    except Exception as exc:
        dev10["flow_control_earned_refund"] = {"available": False, "handoff_reason": str(exc)}
    require(
        dev10["flow_control_earned_refund"].get("available") is True,
        f"flow-control earned refund fixture unavailable: {dev10['flow_control_earned_refund']}",
    )

    # 8. X8 — Real synthetic PSP refund webhook replay (duplicate + quarantined) against single journal.
    fc = dev10.get("flow_control_earned_refund")
    if isinstance(fc, dict) and fc.get("_cb_body"):
        cb_body = fc.pop("_cb_body")
        r_id = fc["refund_id"]
        provider = seeder.service("M14", "refund_provider")
        repository = seeder.service("M14", "service").repository

        def observe() -> dict[str, object]:
            """Count every posting of this refund in this tenant. The impact API only follows a one-entry index."""
            postings = repository.read(lambda state: sorted(
                journal.id for (tenant, _), journal in state.journals.items()
                if tenant == str(world.tenant_id) and journal.source_type == "refund" and journal.source_id == r_id
            ))
            body = seeder.call("finance-operator", "GET", f"/finance/refunds/{r_id}/impact").body
            return {
                "journal_ids": postings,
                "submit_count": sum(1 for key in provider.submit_calls if r_id in key),
                "refund_version": body["refund"]["version"],
                "receipt_id": body["provider_receipt_asset_id"],
            }

        before = observe()
        dup_out = finance_qa.send_callback(seeder, cb_body)
        second_event = {**cb_body, "event_id": _load_dev7_module().dev10_event_id("x8-refund-callback-repeat", r_id)}
        quar_out = finance_qa.send_callback(seeder, second_event)
        after = observe()
        dev10["x8_replay"] = {
            "available": (
                dup_out.get("status") == "duplicate"
                and quar_out.get("status") == "quarantined"
                and before == after
                and before["journal_ids"] == [fc["journal_id"]]
                and before["submit_count"] == 1
                and before["receipt_id"] == fc["receipt_id"]
            ),
            "refund_id": r_id,
            "callback_refund_id": cb_body["refund_id"],
            "callback_event_id": cb_body["event_id"],
            "quarantined_event_id": second_event["event_id"],
            "exchanges": [
                {"request": {key: sent[key] for key in ("event_id", "refund_id", "evidence_asset_id")}, "response": {"status": reply["status"]}}
                for sent, reply in ((cb_body, dup_out), (second_event, quar_out))
            ],
            "duplicate_status": dup_out.get("status"),
            "quarantined_status": quar_out.get("status"),
            "receipt_id": after["receipt_id"],
            **{f"{key}_{when}": seen[key] for when, seen in (("before", before), ("after", after))
               for key in ("journal_ids", "submit_count")},
            "before_refund_version": before["refund_version"],
            "after_refund_version": after["refund_version"],
        }
    else:
        dev10["x8_replay"] = {
            "available": False,
            "handoff_reason": "earned refund callback body unavailable for replay",
        }
    require(
        dev10["x8_replay"].get("available") is True,
        f"X8 replay fixture unavailable: {dev10['x8_replay']}",
    )

    # 9. X9 — Second-tenant AML identity verified in dev-identities.
    dev10["x9_second_tenant"] = {
        "identity_key": SECOND_TENANT_KEY,
        "tenant_id": SECOND_TENANT_ID,
    }

    records["dev10"] = dev10
    return dev10


def serve_policy_scenario():
    """Run DEV-10 setup strictly before manual_scenarios.scroll so UC-21.recovered stays unknown."""
    from unittest.mock import patch
    import manual_scenarios
    import run_windows

    original_extend = manual_scenarios.extend
    original_scroll = manual_scenarios.scroll

    def scroll_with_dev10(seeder, records):
        # Run DEV-10 fixture (which executes world.tick()) BEFORE scroll seeds
        # records["recovery"]["recoverable"], leaving ZERO world.tick() calls
        # after the recoverable unknown delivery is staged.
        prepare_dev10_remaining_fixture(seeder, records)
        original_scroll(seeder, records)
        recoverable = (records.get("recovery") or {}).get("recoverable")
        if recoverable:
            rec_view = seeder.call(
                "delivery-operator", "GET", f"/operations/recovery/{recoverable}?kind=delivery"
            ).body
            require(
                rec_view.get("state") == "unknown",
                f"UC-21.recovered delivery must remain unknown before browser run, got {rec_view.get('state')}",
            )

    def extend(seeder, records):
        install_second_tenant_persona(seeder.client.app.state.runtime)
        prepare_policy_fixture(seeder.client, Path.cwd() / ".f17-model-hold")
        original_extend(seeder, records)

    with (
        patch.object(manual_scenarios, "scroll", scroll_with_dev10),
        patch.object(manual_scenarios, "extend", extend),
    ):
        return run_windows.serve_fixture("manual")


def _load_pinned_modules(tool_root: Path):
    tool_windows = tool_root.resolve() / "tests/e2e/ux4_uat/windows"
    require(tool_windows.is_dir(), f"pinned tool windows dir not found: {tool_windows}")
    sys.path.insert(0, str(tool_windows))
    import inspect_receipt  # type: ignore[import-not-found]
    import product_binding  # type: ignore[import-not-found]
    import run_windows  # type: ignore[import-not-found]

    return tool_windows, inspect_receipt, product_binding, run_windows


def _run_capture_command(
    name: str,
    args: list[str] | tuple[str, ...],
    cwd: Path,
    env: dict[str, str],
    commands: dict[str, int | None],
    *,
    timeout: int = 900,
    read_stdout: bool = False,
) -> str | None:
    print(f"Running {name}", flush=True)
    proc = subprocess.Popen(
        [str(a) for a in args],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if read_stdout else None,
        stderr=None,
    )
    try:
        stdout, _ = proc.communicate(timeout=timeout)
    finally:
        if proc.poll() is None:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20,
                )
            else:
                proc.kill()
            proc.wait(timeout=10)
        commands[name] = proc.returncode
    require(proc.returncode == 0, f"{name} exited {proc.returncode}")
    return stdout.decode("utf-8").strip() if read_stdout and stdout is not None else None


def collect(
    output: Path,
    tool_root: Path,
    *,
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    scope: str,
    runner_sha: str,
) -> int:
    check_sha_binding(candidate_sha, product_sha, uat_pr, runner_sha=runner_sha, require_runner_sha=True)
    require(scope in SCOPES, f"unknown scope: {scope}")
    output = output.resolve()
    tool_root = tool_root.resolve()
    runner_root = Path(__file__).resolve().parents[2]
    require(not output.exists(), f"output already exists: {output}")
    require(not output.is_relative_to(tool_root), "output must be outside tool checkout")
    require(not output.is_relative_to(runner_root), "output must be outside runner checkout")

    expected_ids = SCOPES[scope]
    run_id = str(uuid4())
    output.mkdir(parents=True, exist_ok=False)
    receipt_path = output / "operations-receipt.json"
    commands: dict[str, int | None] = dict.fromkeys(SETUP_COMMANDS)
    report: dict[str, object] = {
        "schema": SCHEMA,
        "run_id": run_id,
        "uat_pr": uat_pr,
        "product_sha": product_sha,
        "target": product_sha,
        "tool_sha": None,
        "runner_sha": runner_sha,
        "scope": scope,
        "expected_ids": list(expected_ids),
        "matrix_sha256": None,
        "coverage_sha256": COVERAGE_SHA256,
        "records_sha256": None,
        "operations_sha256": None,
        "system": platform.system(),
        "windows": platform.version(),
        "python": platform.python_version(),
        "node": None,
        "edge": None,
        "origin": None,
        "started_utc": now_utc(),
        "ended_utc": None,
        "stage": "preflight",
        "commands": commands,
        "summary": {
            "total": len(expected_ids),
            "passed": 0,
            "failed": 0,
            "not_run": len(expected_ids),
            "prior_uc01_uc14_count": 70,
            "remaining_manual_matrix_not_run": 89 - len(expected_ids),
            "remaining_prototype_nav_not_run": TOTAL_PROTOTYPE_NAV_ITEMS,
        },
        "item_statuses": dict.fromkeys(expected_ids, "not_run"),
        "screen_state_coverage": {},
        "visual_review_required": True,
        "acceptance": "pending",
    }
    write_json(receipt_path, report)

    exit_code = 1
    try:
        tool_windows, inspect_receipt, product_binding, run_windows = _load_pinned_modules(tool_root)
        run_windows.preflight()
        tool_sha = inspect_receipt.tool_revision()
        require(tool_sha == EXPECTED_TOOL_SHA, f"pinned tool revision mismatch: {tool_sha}")
        product_binding.Binding(candidate_sha, product_sha, uat_pr).verify(inspect_receipt.ROOT, tool_sha)
        run_windows.verify_manual_tools(candidate_sha)
        report["tool_sha"] = tool_sha

        matrix_hash, cases = inspect_receipt.matrix()
        guide = run_windows.instructions(cases)
        require(all(item_id in guide for item_id in expected_ids), "scope ID missing from manual_matrix.json")
        report["matrix_sha256"] = matrix_hash
        write_json(receipt_path, report)

        env = run_windows.environment()
        with tempfile.TemporaryDirectory(prefix="ux4-rem-") as work:
            repo = Path(work) / "product"
            repo.mkdir()

            report["stage"] = "node"
            node_ver = _run_capture_command("node", ("node", "--version"), repo, env, commands, read_stdout=True)
            assert node_ver is not None
            report["node"] = node_ver
            require(tuple(map(int, node_ver.removeprefix("v").split("."))) >= (22, 12, 0), "Node >=22.12.0 required")

            report["stage"] = "npm"
            _run_capture_command("npm", ("npm.cmd", "--version"), repo, env, commands)

            shim_receipt = Path(work) / "shim-receipt.json"
            shim_report: dict[str, object] = {
                "target": product_sha,
                "product_sha": None,
                "stage": "product",
                "commands": commands,
            }
            report["stage"] = "product"
            run_windows.export_product(repo, env, shim_report, shim_receipt)
            require(shim_report["product_sha"] == product_sha, "exported product SHA mismatch")

            venv = Path(work) / "venv"
            report["stage"] = "venv"
            _run_capture_command("venv", (sys.executable, "-m", "venv", venv), repo, env, commands)
            python_exe = venv / "Scripts/python.exe"

            pyproject = tomllib.loads((repo / "apps/api/pyproject.toml").read_text(encoding="utf-8"))
            deps = list(pyproject["project"]["dependencies"])
            deps.append("pytest==9.2.0")
            report["stage"] = "dependencies"
            _run_capture_command(
                "dependencies",
                (
                    python_exe,
                    "-m",
                    "pip",
                    "--isolated",
                    "install",
                    "--disable-pip-version-check",
                    *deps,
                    "PyYAML==6.0.3",
                    "tzdata==2026.6",
                ),
                repo,
                env,
                commands,
                timeout=900,
            )

            report["stage"] = "admin"
            _run_capture_command(
                "admin",
                ("npm.cmd", "install", "--prefix", "apps/admin", "--ignore-scripts",
                 "--no-package-lock", "--no-audit", "--no-fund"),
                repo,
                env,
                commands,
                timeout=900,
            )
            report["stage"] = "build"
            _run_capture_command(
                "build", ("npm.cmd", "run", "build", "--prefix", "apps/admin"), repo, env, commands, timeout=900
            )
            require((repo / "apps/admin/dist/index.html").is_file(), "admin build missing")

            env.update(
                PYTHONPATH=os.pathsep.join(map(str, (repo / "apps/api/src", repo, tool_windows))),
                LONGHAO_ADMIN_ROOT=str(repo / "apps/admin/dist"),
            )
            report["stage"] = "fixture"
            write_json(receipt_path, report)
            server = subprocess.Popen(
                [
                    str(python_exe),
                    "-B",
                    "-c",
                    "import runpy, sys; runpy.run_path(sys.argv[1])['serve_policy_scenario']()",
                    str(Path(__file__).resolve()),
                ],
                cwd=repo,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                deadline = time.monotonic() + 600
                listener = repo / "listener.json"
                while not listener.exists():
                    require(server.poll() is None and time.monotonic() < deadline,
                            "Workbench fixture failed or timed out")
                    time.sleep(0.2)
                origin = check_loopback(decode_json(listener.read_bytes()))
                report["origin"] = origin

                records_bytes = (repo / "records.json").read_bytes()
                records = decode_json(records_bytes)
                records_hash = sha256_hex(records_bytes)
                report["records_sha256"] = records_hash
                bound_guide = run_windows.bind_instructions(guide, records)
                write_json(repo / "instructions.json", bound_guide)

                ops_mjs = Path(__file__).resolve().with_name("operations.mjs")
                require(ops_mjs.is_file(), f"operations script not found: {ops_mjs}")
                report["stage"] = "browser"
                write_json(receipt_path, report)
                browser_cmd = [
                    "node",
                    str(ops_mjs),
                    "--origin", origin,
                    "--output", str(output),
                    "--tool-dir", str(tool_windows),
                    "--repo-dir", str(repo),
                    "--scope", scope,
                    "--candidate-sha", candidate_sha,
                    "--product-sha", product_sha,
                    "--runner-sha", runner_sha,
                    "--run-id", run_id,
                    "--uat-pr", str(uat_pr),
                    "--records-sha256", records_hash,
                ]
                proc = subprocess.Popen(
                    browser_cmd,
                    cwd=repo,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=None,
                    stderr=None,
                )
                try:
                    proc.communicate(timeout=2400)
                finally:
                    if proc.poll() is None:
                        if sys.platform == "win32":
                            subprocess.run(
                                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                timeout=20,
                            )
                        else:
                            proc.kill()
                        proc.wait(timeout=10)
                    commands["browser"] = proc.returncode
                require(server.poll() is None, "fixture stopped early")
            finally:
                if server.stdin is not None:
                    server.stdin.close()
                try:
                    server.wait(timeout=15)
                finally:
                    if server.poll() is None:
                        run_windows.stop_tree(server)
                    commands["fixture"] = server.returncode
            require(commands["fixture"] == 0, f"fixture shutdown failed: {commands['fixture']}")
            require(commands["browser"] in (0, 1), f"browser exited unexpectedly: {commands['browser']}")
        report["stage"] = "closed"
    except (Exception, KeyboardInterrupt) as exc:
        print(f"Stopped at {report['stage']}: {exc}", flush=True)
    finally:
        report["ended_utc"] = now_utc()
        ops_path = output / "operations.json"
        if ops_path.is_file():
            try:
                ops_raw = ops_path.read_bytes()
                report["operations_sha256"] = sha256_hex(ops_raw)
                ops = decode_json(ops_raw)
                if isinstance(ops, dict):
                    report["edge"] = ops.get("edge")
                    if report["stage"] == "closed":
                        checked = validate_operations_data(
                            ops,
                            expected_ids=expected_ids,
                            candidate_sha=candidate_sha,
                            product_sha=product_sha,
                            uat_pr=uat_pr,
                            runner_sha=runner_sha,
                            folder=output,
                        )
                        report["item_statuses"] = checked["item_statuses"]
                        report["summary"] = checked["summary"]
                        report["screen_state_coverage"] = checked["screen_state_coverage"]
            except Exception as exc:
                print(f"Operations evidence validation error: {exc}", flush=True)
                report["stage"] = "validation_failed"
        receipt_bytes = write_json(receipt_path, report)
        receipt_hash = sha256_hex(receipt_bytes)

    if report["stage"] == "closed":
        try:
            verify_summary = verify_bundle(
                output,
                receipt_hash,
                candidate_sha=candidate_sha,
                product_sha=product_sha,
                uat_pr=uat_pr,
                scope=scope,
                runner_sha=runner_sha,
                allow_item_failures=False,
            )
            exit_code = 0 if verify_summary["failed"] == 0 else 1
        except Exception as exc:
            print(f"Receipt verification reported: {exc}", flush=True)
            exit_code = 1
    else:
        exit_code = 1

    print(f"Operations Receipt SHA-256 {receipt_hash}", flush=True)
    print(
        json.dumps(
            {
                "stage": report["stage"],
                "run_id": run_id,
                "commands": commands,
                "summary": report["summary"],
                "acceptance": "pending",
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return exit_code


def _run_git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=60,
    )


def _extract_single_match(pattern: str, text: str, label: str) -> re.Match[str]:
    matches = list(re.finditer(pattern, text, flags=re.MULTILINE))
    require(len(matches) == 1, f"expected exactly 1 {label} row in README, found {len(matches)}")
    return matches[0]


def parse_readme_evidence_record(readme_text: str) -> dict[str, object]:
    tool_sha = _extract_single_match(
        r"^\|\s*工具基準／PR #120 候選 `C`\s*\|\s*`([0-9a-fA-F]+)`",
        readme_text,
        "pinned tool SHA",
    ).group(1)
    require(tool_sha == EXPECTED_TOOL_SHA, f"README tool SHA mismatch: {tool_sha}")

    product_sha = _extract_single_match(
        r"^\|\s*受測產品合併版 `M`\s*\|\s*`([0-9a-fA-F]+)`",
        readme_text,
        "pinned product SHA",
    ).group(1)
    require(product_sha == EXPECTED_PRODUCT_SHA, f"README product SHA mismatch: {product_sha}")

    evidence_sha = _extract_single_match(
        r"^\|\s*收證提交（Commit A）\s*\|\s*`([^`]+)`\s*\|$",
        readme_text,
        "Commit A SHA",
    ).group(1)

    run_match = _extract_single_match(
        r"^\|\s*Run／attempt\s*\|\s*\[(\d+)\]\([^)]+\)／(\d+)\s*\|$",
        readme_text,
        "Run/attempt",
    )
    run_id = int(run_match.group(1))
    attempt = int(run_match.group(2))
    require(run_id > 0 and attempt > 0, "README run_id and attempt must be positive integers")

    receipt_sha256 = _extract_single_match(
        r"^\|\s*主控台 Operations Receipt SHA-256\s*\|\s*`([0-9a-f]{64})`\s*\|$",
        readme_text,
        "receipt SHA-256",
    ).group(1)

    expected_ids = SCOPES[FULL_SCOPE]
    summary_match = _extract_single_match(
        rf"^\|\s*{len(expected_ids)} 項結果統計\s*\|\s*\*\*`passed: (\d+)`、`failed: (\d+)`、`not_run: (\d+)`\*\*\s*\|$",
        readme_text,
        f"{len(expected_ids)}-item summary",
    )
    passed, failed, not_run = map(int, summary_match.groups())
    require(passed + failed + not_run == len(expected_ids), "README summary total mismatch")

    collect_exit_code = int(
        _extract_single_match(
            r"^\|\s*`collect` 退出碼\s*\|\s*`([01])`（[^）]+）\s*\|$",
            readme_text,
            "collect exit code",
        ).group(1)
    )
    expected_exit = 1 if failed > 0 else 0
    require(collect_exit_code == expected_exit, "README collect exit code mismatch")

    row_pattern = re.compile(
        rf"^\|[ \t]*`({ITEM_ID_PATTERN})`[ \t]*\|[ \t]*`(passed|failed|not_run)`[ \t]*\|[^\r\n]*\|[ \t]*([^|\r\n]+?)[ \t]*\|$"
    )
    item_statuses: dict[str, str] = {}
    failed_items: list[dict[str, str]] = []
    for line in readme_text.splitlines():
        match = row_pattern.match(line)
        if match is None:
            continue
        item_id, status, notes = match.group(1), match.group(2), match.group(3)
        require(item_id not in item_statuses, f"duplicate item ID in README table: {item_id}")
        item_statuses[item_id] = status
        if status == "failed":
            card_match = re.search(r"產品缺陷（`([^`]+)`）", notes)
            require(card_match is not None and card_match.group(1).strip() != "",
                    f"README failed item missing product card: {item_id}")
            failed_items.append({"id": item_id, "product_card": card_match.group(1).strip()})

    expected_set = set(expected_ids)
    require(set(item_statuses) == expected_set,
            f"README {len(expected_ids)}-item table mismatch: missing={sorted(expected_set - set(item_statuses))}, extra={sorted(set(item_statuses) - expected_set)}")
    require(
        (
            sum(1 for s in item_statuses.values() if s == "passed"),
            sum(1 for s in item_statuses.values() if s == "failed"),
            sum(1 for s in item_statuses.values() if s == "not_run"),
        ) == (passed, failed, not_run),
        "README summary disagrees with item table",
    )
    return {
        "evidence_sha": evidence_sha,
        "tool_sha": tool_sha,
        "product_sha": product_sha,
        "run_id": run_id,
        "attempt": attempt,
        "receipt_sha256": receipt_sha256,
        "collect_exit_code": collect_exit_code,
        "summary": {"total": len(expected_ids), "passed": passed, "failed": failed, "not_run": not_run},
        "failed_items": failed_items,
    }


_DEV7_MOD_CACHE: object | None = None


def _load_dev7_module():
    global _DEV7_MOD_CACHE
    if _DEV7_MOD_CACHE is not None:
        return _DEV7_MOD_CACHE
    mod = _load_sibling_module("_ux4_skip_dev7", "tools/ux4-uat-operations-windows/run_operations.py")
    _DEV7_MOD_CACHE = mod
    return mod


def _parse_triad_readme_record(rel_path: str, readme_text: str) -> dict[str, object]:
    if rel_path == DEV9_README_REL_PATH:
        return parse_readme_evidence_record(readme_text)
    if rel_path == DEV7_README_REL_PATH:
        dev7 = _load_dev7_module()
        return dev7.parse_readme_evidence_record(readme_text, config=dev7.DEV7_CONFIG)
    if rel_path == DEV8_README_REL_PATH:
        dev7 = _load_dev7_module()
        return dev7.parse_readme_evidence_record(readme_text, config=dev7._DEV8_SIBLING_CONFIG)
    raise ValueError(f"unsupported triad README path: {rel_path}")


def _affected_triad_readmes(commit_paths: list[str]) -> set[str]:
    affected: set[str] = set()
    for p in commit_paths:
        if p == ".github/workflows/ux4-uat-operations-windows.yml" or p.startswith("tools/ux4-uat-operations-windows/"):
            affected.add(DEV7_README_REL_PATH)
        if (
            p == ".github/workflows/ux4-uat-operations-uc08-14-windows.yml"
            or p.startswith("tools/ux4-uat-operations-uc08-14/")
            or p in _DEV8_TRIGGER_SHARED_FILES
        ):
            affected.add(DEV8_README_REL_PATH)
        if p == ".github/workflows/ux4-uat-remaining-windows.yml" or p.startswith("tools/ux4-uat-remaining-windows/"):
            affected.add(DEV9_README_REL_PATH)
    return affected


def evaluate_readme_only_skip(
    repo_root: Path,
    *,
    head_sha: str,
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    scope: str = FULL_SCOPE,
    event_name: str = "pull_request",
    evidence_sha: str | None = None,
    expected_receipt_sha256: str | None = None,
) -> dict[str, object]:
    check_sha_binding(candidate_sha, product_sha, uat_pr)
    require(scope in SCOPES, f"unknown scope: {scope}")

    def _no_skip(reason: str, *, ev_sha: str | None = None, changed: list[str] | None = None, record: dict[str, object] | None = None):
        return {
            "skip": False,
            "reason": reason,
            "head_sha": head_sha,
            "evidence_sha": ev_sha,
            "changed_files": changed if changed is not None else [],
            "record": record,
        }

    if event_name != "pull_request":
        return _no_skip(f"event_name {event_name!r} is not pull_request; never skip")
    if scope != FULL_SCOPE:
        return _no_skip(f"scope {scope!r} is not {FULL_SCOPE}; never skip")
    if HEX40.fullmatch(head_sha) is None:
        return _no_skip(f"invalid head_sha format: {head_sha!r}")

    shallow_proc = _run_git(repo_root, "rev-parse", "--is-shallow-repository")
    if shallow_proc.returncode != 0 or shallow_proc.stdout.strip() != b"false":
        return _no_skip("repository is shallow; full PR head history required")
    current_head_proc = _run_git(repo_root, "rev-parse", "HEAD")
    if current_head_proc.returncode != 0 or current_head_proc.stdout.decode("utf-8", "replace").strip() != head_sha:
        return _no_skip("checked-out HEAD does not match head_sha")
    if _run_git(repo_root, "cat-file", "-t", head_sha).stdout.strip() != b"commit":
        return _no_skip(f"head_sha is not a commit: {head_sha}")
    if evidence_sha is not None and HEX40.fullmatch(evidence_sha) is None:
        return _no_skip(f"invalid evidence_sha format: {evidence_sha!r}", ev_sha=evidence_sha)

    show_proc = _run_git(repo_root, "show", f"{head_sha}:{README_REL_PATH}")
    if show_proc.returncode != 0:
        return _no_skip(f"unable to read {README_REL_PATH} at {head_sha}")
    try:
        record = parse_readme_evidence_record(show_proc.stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        return _no_skip(f"invalid README evidence record: {exc}", ev_sha=evidence_sha)

    if expected_receipt_sha256 is not None:
        if HEX64.fullmatch(expected_receipt_sha256) is None or record["receipt_sha256"] != expected_receipt_sha256:
            return _no_skip(
                f"receipt SHA-256 mismatch: expected {expected_receipt_sha256}, got {record['receipt_sha256']}",
                ev_sha=evidence_sha if evidence_sha is not None else str(record["evidence_sha"]),
                record=record,
            )

    target_ev = evidence_sha if evidence_sha is not None else str(record["evidence_sha"])
    if HEX40.fullmatch(target_ev) is None or target_ev == head_sha:
        return _no_skip(f"invalid or non-ancestor evidence_sha: {target_ev}", ev_sha=target_ev, record=record)
    if _run_git(repo_root, "cat-file", "-t", target_ev).stdout.strip() != b"commit":
        return _no_skip(f"evidence_sha not found: {target_ev}", ev_sha=target_ev, record=record)
    if _run_git(repo_root, "merge-base", "--is-ancestor", target_ev, head_sha).returncode != 0:
        return _no_skip(f"evidence_sha {target_ev} is not an ancestor of {head_sha}", ev_sha=target_ev, record=record)

    diff_proc = _run_git(repo_root, "diff", "--name-only", "--no-renames", "-z", target_ev, head_sha)
    if diff_proc.returncode != 0:
        return _no_skip("git diff failed", ev_sha=target_ev, record=record)
    changed_files = [p for p in diff_proc.stdout.decode("utf-8").split("\x00") if p]
    allowed = {README_REL_PATH, *SIBLING_README_REL_PATHS}
    if not changed_files:
        return _no_skip("no changed files", ev_sha=target_ev, changed=changed_files, record=record)
    non_readme = [p for p in changed_files if p not in allowed]
    if non_readme:
        return _no_skip(f"non-README changes: {non_readme}", ev_sha=target_ev, changed=changed_files, record=record)
    if README_REL_PATH not in changed_files:
        return _no_skip(f"diff does not include {README_REL_PATH}", ev_sha=target_ev, changed=changed_files, record=record)

    parents_proc = _run_git(repo_root, "rev-list", "--parents", "-n", "1", head_sha)
    parent_tokens = parents_proc.stdout.decode("utf-8", "replace").strip().split()
    if (
        parents_proc.returncode != 0
        or len(parent_tokens) != 2
        or parent_tokens[0] != head_sha
        or parent_tokens[1] != target_ev
    ):
        return _no_skip(
            f"evidence_sha {target_ev} is not the direct parent of head_sha {head_sha} (parents={parent_tokens[1:]})",
            ev_sha=target_ev,
            changed=changed_files,
            record=record,
        )

    prev_own_proc = _run_git(repo_root, "show", f"{target_ev}:{README_REL_PATH}")
    if prev_own_proc.returncode == 0:
        try:
            prev_own_record = _parse_triad_readme_record(README_REL_PATH, prev_own_proc.stdout.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            prev_own_record = None
        if prev_own_record is not None and prev_own_record["receipt_sha256"] == record["receipt_sha256"]:
            return _no_skip(
                f"receipt SHA-256 in {README_REL_PATH} is unchanged from direct parent {target_ev}",
                ev_sha=target_ev,
                changed=changed_files,
                record=record,
            )

    commit_a_proc = _run_git(repo_root, "diff-tree", "--no-commit-id", "--name-only", "-r", "--root", "-m", "-z", target_ev)
    commit_a_paths = [p for p in commit_a_proc.stdout.decode("utf-8", "replace").split("\x00") if p] if commit_a_proc.returncode == 0 else []
    required_triad = {p for p in changed_files if p in OPERATIONS_TRIAD_READMES}
    for affected in _affected_triad_readmes(commit_a_paths):
        if _run_git(repo_root, "cat-file", "-e", f"{head_sha}:{affected}").returncode == 0:
            required_triad.add(affected)
    missing_updates = sorted(p for p in required_triad if p not in changed_files)
    if missing_updates:
        return _no_skip(
            f"missing required batch README update(s) for {target_ev}: {missing_updates}",
            ev_sha=target_ev,
            changed=changed_files,
            record=record,
        )

    seen_receipts: dict[str, str] = {str(record["receipt_sha256"]): README_REL_PATH}
    for sib in sorted(required_triad):
        if sib == README_REL_PATH:
            continue
        sib_proc = _run_git(repo_root, "show", f"{head_sha}:{sib}")
        if sib_proc.returncode != 0:
            return _no_skip(
                f"unable to read sibling README {sib} at {head_sha}",
                ev_sha=target_ev,
                changed=changed_files,
                record=record,
            )
        try:
            sib_record = _parse_triad_readme_record(sib, sib_proc.stdout.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            return _no_skip(
                f"invalid sibling README evidence record ({sib}): {exc}",
                ev_sha=target_ev,
                changed=changed_files,
                record=record,
            )
        if str(sib_record["evidence_sha"]) != target_ev:
            return _no_skip(
                f"sibling README {sib} cites evidence_sha {sib_record['evidence_sha']}, expected {target_ev}",
                ev_sha=target_ev,
                changed=changed_files,
                record=record,
            )
        prev_sib_proc = _run_git(repo_root, "show", f"{target_ev}:{sib}")
        if prev_sib_proc.returncode == 0:
            try:
                prev_sib_record = _parse_triad_readme_record(sib, prev_sib_proc.stdout.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                prev_sib_record = None
            if prev_sib_record is not None and prev_sib_record["receipt_sha256"] == sib_record["receipt_sha256"]:
                return _no_skip(
                    f"receipt SHA-256 in {sib} is unchanged from direct parent {target_ev}",
                    ev_sha=target_ev,
                    changed=changed_files,
                    record=record,
                )
        sib_digest = str(sib_record["receipt_sha256"])
        if sib_digest in seen_receipts:
            return _no_skip(
                f"duplicate receipt SHA-256 across batches ({seen_receipts[sib_digest]} and {sib}): {sib_digest}",
                ev_sha=target_ev,
                changed=changed_files,
                record=record,
            )
        seen_receipts[sib_digest] = sib

    return {
        "skip": True,
        "reason": f"evidence_sha {target_ev} is the direct parent of {head_sha} and diff contains only allowed batch README(s): {changed_files}",
        "head_sha": head_sha,
        "evidence_sha": target_ev,
        "changed_files": changed_files,
        "record": record,
    }


def format_skip_summary(
    decision: dict[str, object],
    *,
    scope: str,
    uat_pr: int,
    candidate_sha: str,
    product_sha: str,
) -> str:
    record = decision["record"]
    require(isinstance(record, dict), "missing record for skip summary")
    summary = record["summary"]
    require(isinstance(summary, dict), "missing summary for skip summary")
    failed_items = record["failed_items"]
    require(isinstance(failed_items, list), "missing failed_items for skip summary")
    collect_exit = record["collect_exit_code"]
    status_label = "失敗／紅燈" if collect_exit != 0 else "無失敗項"
    changed_desc = "、".join(f"`{p}`" for p in (decision.get("changed_files") or [README_REL_PATH]))
    lines = [
        f"### UX4-UAT-DEV-9 remaining operations on hosted Windows Edge ({scope}) — 已略過重複收證",
        "",
        "> **本次為略過重複收證（README-only 結果紀錄提交），略過不算通過。**",
        "",
        f"- PR head（Commit B）：`{decision['head_sha']}`",
        f"- 依據收證提交（Commit A）：`{decision['evidence_sha']}`",
        f"- 差異僅含核准批次 README：{changed_desc}",
        f"- Commit A Run／attempt：`{record['run_id']}`／`{record['attempt']}`",
        f"- Commit A Operations Receipt SHA-256：`{record['receipt_sha256']}`",
        f"- Tool / PR 120 candidate C：`{candidate_sha}`",
        f"- Product M：`{product_sha}`",
        f"- UAT PR：#{uat_pr}",
        f"- Commit A 實際 `collect` 退出碼：`{collect_exit}`（**收證工作{status_label}**）",
        f"- Commit A {summary['total']} 項統計：`passed: {summary['passed']}`、`failed: {summary['failed']}`、`not_run: {summary['not_run']}`",
    ]
    for item in failed_items:
        lines.append(f"  - `{item['id']}` — `{item['product_card']}`")
    lines.append("")
    return "\n".join(lines)


def run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--validate-ops", type=Path, metavar="OPERATIONS_JSON")
    mode.add_argument("--verify", type=Path)
    mode.add_argument("--output", type=Path)
    mode.add_argument("--check-skip", type=Path, metavar="REPO_ROOT")
    mode.add_argument("--reconcile-matrix", action="store_true")
    mode.add_argument("--render-clause-table", action="store_true")
    mode.add_argument("--render-screen-states", action="store_true")

    parser.add_argument("--ops-json", type=Path, help="Render observed results from operations.json with --runner-sha and the matching --scope")
    parser.add_argument("--tool-root", type=Path)
    parser.add_argument("--folder", type=Path)
    parser.add_argument("--candidate-sha", default=EXPECTED_TOOL_SHA)
    parser.add_argument("--product-sha", default=EXPECTED_PRODUCT_SHA)
    parser.add_argument("--uat-pr", type=int, default=EXPECTED_UAT_PR)
    parser.add_argument("--scope", choices=sorted(SCOPES), default=FULL_SCOPE)
    parser.add_argument("--runner-sha")
    parser.add_argument("--ops-runner-sha", help="Explicit trusted runner SHA for DEV-7/DEV-8 batches during --reconcile-matrix (e.g., historical #710 b3dd6ad6...)")
    parser.add_argument("--prototype-runner-sha", help="Explicit trusted runner SHA for prototype-all batch during --reconcile-matrix (e.g., #710 45050e6e...)")
    parser.add_argument("--sha256")
    parser.add_argument("--allow-item-failures", action="store_true")
    parser.add_argument("--reject-not-run", action="store_true")
    parser.add_argument("--head-sha")
    parser.add_argument("--event-name", default="pull_request")
    parser.add_argument("--evidence-sha")
    parser.add_argument("--receipt-sha256")
    parser.add_argument("--summary-file", type=Path)
    parser.add_argument("--batch", action="append", type=str, default=[], help="<DIR>=<trusted_receipt_sha256>")
    parser.add_argument("--require-complete-390", action="store_true")
    parser.add_argument("--report-json", type=Path)
    parser.add_argument("--report-md", type=Path)
    args = parser.parse_args(argv)

    try:
        if args.render_clause_table or args.render_screen_states:
            checked = None
            if args.ops_json is not None:
                ops_raw = decode_json(check_regular_file(args.ops_json.resolve(), args.ops_json.name))
                checked = validate_operations_data(
                    ops_raw, expected_ids=SCOPES[args.scope], candidate_sha=args.candidate_sha,
                    product_sha=args.product_sha, uat_pr=args.uat_pr, runner_sha=args.runner_sha,
                )
            if args.render_clause_table:
                print(format_expected_clauses_markdown(checked["item_statuses"] if checked else None))
            else:
                print(format_screen_state_coverage_markdown(checked["screen_state_coverage"] if checked else None))
            return 0
        if args.validate_ops is not None:
            check_sha_binding(args.candidate_sha, args.product_sha, args.uat_pr, runner_sha=args.runner_sha)
            ops = decode_json(check_regular_file(args.validate_ops.resolve(), args.validate_ops.name))
            checked = validate_operations_data(
                ops,
                expected_ids=SCOPES[args.scope],
                candidate_sha=args.candidate_sha,
                product_sha=args.product_sha,
                uat_pr=args.uat_pr,
                runner_sha=args.runner_sha,
                folder=args.folder.resolve() if args.folder is not None else None,
            )
            print(json.dumps({
                "schema": SCHEMA,
                "scope": args.scope,
                "run_id": checked["run_id"],
                "runner_sha": checked["runner_sha"],
                "summary": checked["summary"],
                "item_statuses": checked["item_statuses"],
            }, ensure_ascii=False))
            return 0

        if args.reconcile_matrix:
            specs = [parse_batch_spec(raw) for raw in args.batch]
            report = reconcile_matrix(
                specs,
                product_sha=args.product_sha,
                candidate_sha=args.candidate_sha,
                uat_pr=args.uat_pr,
                runner_sha=args.runner_sha,
                ops_runner_sha=args.ops_runner_sha,
                prototype_runner_sha=args.prototype_runner_sha,
                require_complete_390=args.require_complete_390,
            )
            if args.report_json is not None:
                write_json(args.report_json.resolve(), report)
            if args.report_md is not None:
                args.report_md.resolve().write_text(format_reconciliation_markdown(report), encoding="utf-8")
            compact = {k: v for k, v in report.items() if k != "items"}
            compact["item_index_count"] = len(report["items"])  # type: ignore[arg-type]
            print(json.dumps(compact, ensure_ascii=False))
            return 0

        if args.check_skip is not None:
            if not args.head_sha:
                parser.error("--check-skip requires --head-sha")
            decision = evaluate_readme_only_skip(
                args.check_skip.resolve(),
                head_sha=args.head_sha,
                candidate_sha=args.candidate_sha,
                product_sha=args.product_sha,
                uat_pr=args.uat_pr,
                scope=args.scope,
                event_name=args.event_name,
                evidence_sha=args.evidence_sha,
                expected_receipt_sha256=args.receipt_sha256,
            )
            if decision["skip"] is True and args.summary_file is not None:
                with args.summary_file.open("a", encoding="utf-8") as fh:
                    fh.write(format_skip_summary(
                        decision,
                        scope=args.scope,
                        uat_pr=args.uat_pr,
                        candidate_sha=args.candidate_sha,
                        product_sha=args.product_sha,
                    ))
            print(json.dumps(decision, ensure_ascii=False))
            return 0

        if args.verify is not None:
            if not args.sha256:
                parser.error("--verify requires --sha256")
            result = verify_bundle(
                args.verify.resolve(),
                args.sha256,
                candidate_sha=args.candidate_sha,
                product_sha=args.product_sha,
                uat_pr=args.uat_pr,
                scope=args.scope,
                runner_sha=args.runner_sha,
                allow_item_failures=args.allow_item_failures,
                reject_not_run=args.reject_not_run,
            )
            print(json.dumps(result, ensure_ascii=False))
            return 0

        if args.tool_root is None or not args.runner_sha:
            parser.error("capture mode requires --tool-root and --runner-sha")
        return collect(
            args.output,
            args.tool_root,
            candidate_sha=args.candidate_sha,
            product_sha=args.product_sha,
            uat_pr=args.uat_pr,
            scope=args.scope,
            runner_sha=args.runner_sha,
        )
    except (OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
        print(f"Rejected: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(run_cli())

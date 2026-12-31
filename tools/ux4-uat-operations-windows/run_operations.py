"""Run and verify UX4-UAT UC-01..UC-07 UI operations on hosted Windows Edge.

Uses the pinned UX4-UAT tool checkout (6d0f8743...) and product commit
(7253c900...) without modifying any pinned files. Writes its own closed
receipt schema (`UX4-UAT-Operations-Windows/1`) and never impersonates
`UX4-UAT-Edge/2` or grants UX4-UAT acceptance.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import time
import tomllib
import uuid

SCHEMA = "UX4-UAT-Operations-Windows/1"
EXPECTED_PRODUCT_SHA = "7253c90065bbc2c5591360c4e25bb14255fe3efa"
EXPECTED_TOOL_SHA = "6d0f8743eeb086827dec7559f3f8f829a19edeec"
EXPECTED_UAT_PR = 120
MATRIX_BASE = "aac0ca10cd5289f4028e986dd6cdf77168df2b08"
TOTAL_MANUAL_MATRIX_ITEMS = 159
TOTAL_PROTOTYPE_NAV_ITEMS = 231
README_REL_PATH = "tools/ux4-uat-operations-windows/README.md"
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

STATES = ("entry", "normal", "exception", "return", "recovered")
SCOPES: dict[str, tuple[str, ...]] = {
    "uc01": tuple(f"UC-01.{state}" for state in STATES),
    "uc01-uc07": tuple(
        f"UC-{uc:02}.{state}" for uc in range(1, 8) for state in STATES
    ),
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
)
VALID_DEFECT_CLASSES = ("product", "operation", "environment")
PNG_HEADER = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\x05\xa0\0\0\x03\x84"
PNG_FOOTER = b"\0\0\0\0IEND\xaeB\x60\x82"
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$")
SAFE_IMAGE_NAME = re.compile(r"^[A-Za-z0-9._-]+\.png$")
ANY = object()  # compared with the response in _validate_dev10_readbacks
DEV10_PORTFOLIO_REF = "pantheon-model-portfolio-dev10"
# Receipts published by PR #710 (runs 51960658094/1 and 51960658096/1), before the DEV-10 operation contracts.
PR710_RECEIPTS = frozenset((
    "28788a2f533604ad202432e4693ab598c4ddeb10bc961ac25a0352e571724551",
    "f1cf4a81386c440c39518eb579b43e3c8fe8268889546113bac0b9bb51781065",
))


@dataclass(frozen=True)
class BatchConfig:
    task_id: str
    description: str
    scopes: dict[str, tuple[str, ...]]
    full_scope: str
    operations_mjs: Path
    readme_rel_path: str
    item_id_pattern: str
    sibling_readme_rel_paths: tuple[str, ...] = ()


DEV7_CONFIG = BatchConfig(
    task_id="UX4-UAT-DEV-7",
    description=__doc__ or "",
    scopes=SCOPES,
    full_scope="uc01-uc07",
    operations_mjs=Path(__file__).resolve().with_name("operations.mjs"),
    readme_rel_path=README_REL_PATH,
    item_id_pattern=r"UC-0[1-7]\.(?:entry|normal|exception|return|recovered)",
    sibling_readme_rel_paths=(DEV8_README_REL_PATH, DEV9_README_REL_PATH),
)

_DEV8_SIBLING_CONFIG = BatchConfig(
    task_id="UX4-UAT-DEV-8",
    description="",
    scopes={
        "uc08-uc14": tuple(
            f"UC-{uc:02}.{state}" for uc in range(8, 15) for state in STATES
        ),
    },
    full_scope="uc08-uc14",
    operations_mjs=Path(__file__).resolve().parents[1] / "ux4-uat-operations-uc08-14" / "operations.mjs",
    readme_rel_path=DEV8_README_REL_PATH,
    item_id_pattern=r"UC-(?:0[89]|1[0-4])\.(?:entry|normal|exception|return|recovered)",
    sibling_readme_rel_paths=(DEV7_README_REL_PATH, DEV9_README_REL_PATH),
)

_DEV9_MOD_CACHE: object | None = None


def _load_dev9_module():
    global _DEV9_MOD_CACHE
    if _DEV9_MOD_CACHE is not None:
        return _DEV9_MOD_CACHE
    path = Path(__file__).resolve().parents[1] / "ux4-uat-remaining-windows" / "run_operations.py"
    require(path.is_file(), f"sibling verifier not found: {path}")
    module_name = "_ux4_skip_dev9"
    spec = importlib.util.spec_from_file_location(module_name, path)
    require(spec is not None and spec.loader is not None, f"cannot load module spec: {path}")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    _DEV9_MOD_CACHE = mod
    return mod


def _parse_triad_readme_record(rel_path: str, readme_text: str) -> dict[str, object]:
    if rel_path == DEV7_README_REL_PATH:
        return parse_readme_evidence_record(readme_text, config=DEV7_CONFIG)
    if rel_path == DEV8_README_REL_PATH:
        return parse_readme_evidence_record(readme_text, config=_DEV8_SIBLING_CONFIG)
    if rel_path == DEV9_README_REL_PATH:
        return _load_dev9_module().parse_readme_evidence_record(readme_text)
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


def check_regular_file(path: Path, name: str) -> bytes:
    is_junction = getattr(path, "is_junction", lambda: False)()
    require(
        not path.is_symlink() and not is_junction and path.is_file(),
        f"missing or unsafe file: {name}",
    )
    return path.read_bytes()


def check_sha_binding(candidate_sha: str, product_sha: str, uat_pr: int) -> None:
    require(HEX40.fullmatch(candidate_sha) is not None, "invalid candidate_sha format")
    require(HEX40.fullmatch(product_sha) is not None, "invalid product_sha format")
    require(
        candidate_sha == EXPECTED_TOOL_SHA,
        f"candidate_sha mismatch: expected {EXPECTED_TOOL_SHA}, got {candidate_sha}",
    )
    require(
        product_sha == EXPECTED_PRODUCT_SHA,
        f"product_sha mismatch: expected {EXPECTED_PRODUCT_SHA}, got {product_sha}",
    )
    require(
        uat_pr == EXPECTED_UAT_PR,
        f"uat_pr mismatch: expected {EXPECTED_UAT_PR}, got {uat_pr}",
    )


def _check_non_empty_str(value: object, label: str) -> str:
    require(isinstance(value, str) and value.strip() != "", f"missing/empty {label}")
    return value


def _has_original_version(original_ids: dict[str, object]) -> bool:
    for key, value in original_ids.items():
        is_version_key = (
            key == "version"
            or key.endswith("_version")
            or key.endswith("_version_number")
        )
        if not is_version_key:
            continue
        if type(value) is int and value >= 1:
            return True
        if isinstance(value, str) and value.strip() != "":
            return True
    return False


def _check_screenshot_ref(
    ref: object, label: str, images: dict[str, str], folder: Path | None
) -> str:
    require(isinstance(ref, dict) and set(ref) == {"file", "sha256"}, f"invalid screenshot ref: {label}")
    name = ref["file"]
    digest = ref["sha256"]
    require(isinstance(name, str) and SAFE_IMAGE_NAME.fullmatch(name), f"unsafe screenshot name: {label}")
    require(isinstance(digest, str) and HEX64.fullmatch(digest), f"invalid screenshot sha256: {label}")
    require(name in images, f"screenshot missing from images map: {name}")
    require(images[name] == digest, f"screenshot digest mismatch in images map: {name}")
    if folder is not None:
        png = check_regular_file(folder / name, name)
        require(sha256_hex(png) == digest, f"screenshot file sha256 mismatch: {name}")
    return name


def _find_assertion(assertions: list[dict[str, object]], check: str) -> dict[str, object] | None:
    for row in assertions:
        if row.get("check") == check and row.get("passed") is True:
            return row
    return None


def _is_positive_int(val: object) -> bool:
    return type(val) is int and val >= 1


HTTP_STATUS_SUFFIX_RE = re.compile(r"_([1-5]\d\d)$")
SAMPLE_CELL_RE = re.compile(r"([0-9]+)／([0-9]+)(?:・樣本不足（至少 ([0-9]+)）)?")


def _check_status_assertion(item_id: str, check: dict[str, object]) -> None:
    """A passed `*_200` style check must have observed the status in its own name."""
    match = HTTP_STATUS_SUFFIX_RE.search(str(check["check"]))
    if match is None:
        return
    expected, actual = check["expected"], check["actual"]
    allowed = [int(v) for v in expected.split("/")] if isinstance(expected, str) and re.fullmatch(r"\d{3}(?:/\d{3})*", expected) else [expected]
    require(
        type(actual) is int and actual in allowed and int(match[1]) in allowed,
        f"{item_id}: {check['check']} expected {expected!r}, observed {actual!r}",
    )


_MANUAL_MATRIX_CACHE: dict[str, dict[str, object]] | None = None


def _load_manual_matrix() -> dict[str, dict[str, object]]:
    global _MANUAL_MATRIX_CACHE
    if _MANUAL_MATRIX_CACHE is None:
        matrix_path = Path(__file__).resolve().parents[2] / "tests" / "e2e" / "ux4_uat" / "windows" / "manual_matrix.json"
        _MANUAL_MATRIX_CACHE = json.loads(matrix_path.read_text(encoding="utf-8"))
    return _MANUAL_MATRIX_CACHE


def _is_uuid(value: object) -> bool:
    return isinstance(value, str) and UUID_RE.fullmatch(value) is not None


def _is_unique_uuid_list(value: object, expected_length: int | None = None) -> bool:
    if not isinstance(value, list):
        return False
    if expected_length is not None and len(value) != expected_length:
        return False
    return all(_is_uuid(el) for el in value) and len(set(value)) == len(value)


def _same_json_types(left: object, right: object) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(_same_json_types(a, b) for a, b in zip(left, right))
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same_json_types(left[k], right[k]) for k in left)
    return True


# Request bodies of the write endpoints these collectors use, from api/openapi.yaml at product 7253c900.
# The product rejects a missing or an undeclared field, so a recorded success must carry exactly these.
# A trailing "?" marks an optional field and "a|b" the allowed values. operations.mjs keeps the same table.
WRITE_CONTRACTS: dict[str, tuple[dict[str, object], ...]] = {
    "/aml/cases/*/actions": (
        {"action": "=request_edd|request_information|escalate|record_investigation|record_filing_reference",
         "reason_code": "text", "restricted_note_asset_id": "uuid", "restricted_evidence_ids?": "uuids0",
         "due_at?": "time?"},
    ),
    "/aml/cases/*/decision": (
        {"decision": "=approve|deny|request_information", "risk_level": "=low|standard|high",
         "reason_code": "text", "restricted_evidence_ids": "uuids", "independent_reviewer_id?": "uuid?",
         "expires_at?": "time?"},
    ),
    "/aml/payment-referrals": ({"original_payment_id": "uuid"},),
    "/applications/*/withdrawal": ({"reason_code": "text", "note?": "text", "evidence_asset_ids?": "uuids0"},),
    "/audit/plans/*/findings": (
        {"title": "text", "description": "text", "severity": "=low|medium|high|critical", "due_on": "date",
         "workpaper_id": "uuid", "responsible_unit": "=finance|customer_service", "owner_id": "uuid"},
    ),
    "/audit/plans/*/findings/*/remediation": ({"summary": "text", "evidence_text": "text"},),
    "/audit/plans/*/findings/*/review": (
        {"decision": "=return|close", "submission_sha256": "hex64", "note": "text"},
    ),
    "/audit/plans/*/reports": ({"note": "text"},),
    "/audit/plans/*/workpapers": (
        {"title": "text", "procedure": "text", "conclusion": "text", "sample_ids": "uuids"},
    ),
    "/catalog/portfolios/*/reviews": (
        {"action": "=product_verified|research_verified|compliance_approved|request_changes|pause",
         "reason_code": "text", "evidence_ref": "text", "note?": "text?"},
    ),
    "/compliance/materials/*/decisions": (
        {"revision": "int1", "revision_sha256": "hex64", "decision": "=approve|return|withdraw",
         "reason": "text", "evidence_asset_id": "uuid"},
    ),
    "/compliance/materials/*/submissions": ({"revision": "int1", "revision_sha256": "hex64"},),
    "/compliance/materials/*/uses": (
        {"revision": "int1", "revision_sha256": "hex64", "purpose": "=advertisement|event",
         "audience": "=public|prospects|members", "channel": "=website|email|social|event|print",
         "placement_ref": "text", "evidence_asset_id": "uuid", "cost_twd_cents": "int0", "opportunities": "int0",
         "conversions": "int0"},
    ),
    "/compliance/materials/*/versions": (
        {"title": "text", "purpose": "=advertisement|event", "audience": "=public|prospects|members",
         "channel": "=website|email|social|event|print",
         "service_scope": "=existing_services|model_signal_subscription|dedicated_member_portfolio",
         "source_ref": "text", "content_asset_id": "uuid"},
    ),
    "/crm/opportunities/*/next-actions": (
        {"owner_id": "uuid",
         "action_type": "=call|message|meeting|complete_documents|renewal_offer|upgrade_assessment|resolve_issue",
         "due_at": "time", "reason_code": "text", "note?": "text"},
    ),
    "/crm/opportunities/*/source-case": (
        {"action": "=recommend"},
        {"action": "=record_outcome", "outcome": "=contacted|unreachable|interested|deferred|applying",
         "next_step": "text"},
        {"action": "=close_failed", "outcome": "=declined|unsuitable|application_failed"},
    ),
    "/crm/sources/*/rules": (
        {"action": "=draft", "number": "int1", "effective_from": "time",
         "settings": {"maturity_days": "int1", "minimum_sample": "int1", "minimum_signals": "int0", "renewal_window_days?": "int1?"}},
        {"action": "=simulate|approve|return", "number": "int1"},
    ),
    "/customers/*/portfolio-matching/evaluations": ({"action": "=evaluate|request_clarification"},),
    "/decision-cases/*/actions": (
        {"action": "=take|request_evidence|return_to_source|reopen|retain_original|supplement", "reason": "text"},
        {"action": "=link_research", "reason": "text", "report_version_id": "uuid"},
        {"action": "=assign_research", "reason": "text", "analyst_id": "uuid"},
    ),
    "/deliveries/*/reconciliation": ({"reason_code": "text", "last_known_provider_message_ref?": "text?"},),
    "/finance/reconciliation-items/*/resolution": (
        {"decision": "=match|correct_mapping|accept_timing|reject|escalate", "payment_id?": "uuid?",
         "reason_code": "text", "evidence_asset_id": "uuid"},
    ),
    "/finance/refunds/preview": (
        {"customer_id": "uuid", "contract_id": "uuid", "original_payment_id": "uuid", "case_id?": "uuid?",
         "reason_code": "text", "requested_amount": {"amount": "decimal", "currency": "currency"},
         "allocations": "list", "calculation_policy_version": "text", "customer_request_evidence_id": "uuid",
         "preview_sha256?": "hex64"},
    ),
    "/finance/refunds/*/approval": (
        {"decision": "=approve|reject|request_changes", "reason_code": "text", "note?": "text",
         "evidence_asset_ids?": "uuids0"},
    ),
    "/finance/refunds/*/execution": (
        {"approval_record_id": "uuid", "original_payment_id": "uuid", "provider_idempotency_key": "text",
         "last_provider_status": "=not_submitted|confirmed_absent"},
    ),
    "/legendflow/registrations/*/correction-requests": (
        {"requested_fields": "list", "reason_code": "text", "note?": "text"},
    ),
    "/member-portfolio-workspaces/*/authorization": (
        {"scopes": "list0", "policy_version": "text", "policy_sha256": "hex64"},
    ),
    "/member-portfolio-workspaces/*/portfolio": ({"source_snapshot_id": "uuid", "advisor_id": "uuid"},),
    "/member/portfolio-matching/selection": ({"action": "=select|decline|resume", "portfolio_refs": "list0"},),
    "/operations/recovery/*/actions": (
        {"action": "=query_original", "reason?": "null"},
        {"action": "=handoff",
         "reason": "=callback_evidence_required|provider_confirmation_required|domain_follow_up"},
    ),
    "/people/changes/*/decision": ({"decision": "=approve|return", "reason": "text"},),
    "/people/staff/*/changes": (
        {"kind": "=trade_declaration", "details": {"period": "month", "instruments": "list"},
         "effective_at": "time", "reason": "text", "evidence_id": "uuid"},
    ),
    "/people/work-items/*/actions": (
        {"action": "=recuse", "reason": "text", "evidence_id": "uuid"},
        {"action": "=assign", "assignee_id": "uuid", "reason": "text", "evidence_id": "uuid"},
    ),
    "/report-versions/*/freeze": (
        {"report_content_sha256": "hex64", "bundle_manifest_sha256": "hex64", "required_review_ids": "uuids0",
         "canonicalization": "=RFC8785"},
    ),
    "/review-cases/*/research-versions": (
        {"filename": "text", "content": "text", "change_summary": "text", "signal_text": "text",
         "base_version_id?": "uuid?", "title?": "text?",
         "instrument?": {"market": "text", "instrument_code": "text", "instrument_type": "=equity|etf|fund|bond|other_approved"}},
    ),
    "/review-cases/*/research-versions/*/publication-scope": (
        {"action": "=entry|update|exit|hold|correction", "rationale": "text", "signal_text": "text",
         "template_version": "text",
         "audience_policy": {"policy_id": "uuid", "policy_version": "text", "service_codes": "list", "restriction_policy_version": "text"},
         "valid_from": "time", "valid_until": "time", "supersedes_recommendation_version_id?": "uuid?"},
    ),
    "/review-cases/*/research-versions/*/review": (
        {"review_type": "=professional|compliance", "disposition": "=approve|request_evidence|return|reject",
         "note": "text",
         "checklist": {"source_confirmed": "bool", "figures_confirmed": "bool", "risks_confirmed": "bool"}},
    ),
    "/service-cases/*/assignment": ({"assignee_id": "uuid", "reason_code": "text", "effective_at?": "time"},),
    "/service-cases/*/interactions": (
        {"channel": "=web|line|email|phone|onsite", "direction": "=inbound|outbound|internal",
         "occurred_at": "time", "content_asset_id": "uuid", "summary": "text",
         "publication_reference_ids?": "uuids0", "recording_consent_evidence_id?": "uuid?",
         "external_message_id?": "text?"},
    ),
    "/service-cases/*/response-drafts": (
        {"knowledge_version": "text", "approved_source_refs": "list",
         "intent": "=status|procedure|approved_report_explanation|billing_explanation",
         "requested_tone": "=professional|concise", "model_policy_version": "text"},
    ),
    "/service-response-drafts/*/approval": (
        {"draft_content_sha256": "hex64", "decision": "=approve|reject",
         "approval_mode": "=human_reviewed|approved_low_risk_template", "template_version": "text",
         "policy_version": "text", "reason_code": "text", "publication_reference_ids": "uuids0",
         "valid_until": "time"},
    ),
    "/subscriptions/applications": (
        {"plan_id": "=model_signal|standard_member|dedicated_member", "handoff_id?": "uuid?",
         "preceding_contract_id?": "uuid?"},
    ),
}
FIELD_PATTERNS = {
    "uuid": UUID_RE,
    "hex64": HEX64,
    "time": re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$", re.ASCII),
    "date": re.compile(r"^\d{4}-\d{2}-\d{2}$", re.ASCII),
    "month": re.compile(r"^\d{4}-(?:0[1-9]|1[0-2])$", re.ASCII),
    "decimal": re.compile(r"^-?(?:0|[1-9]\d{0,13})(?:\.\d{1,6})?$", re.ASCII),
    "currency": re.compile(r"^[A-Z]{3}$"),
}


def _field_matches(kind: object, value: object) -> bool:
    if isinstance(kind, dict):
        return _body_matches(kind, value, typed=True)
    assert isinstance(kind, str)
    if kind == "null":
        return value is None
    if kind.startswith("="):
        return isinstance(value, str) and value in kind[1:].split("|")
    if kind.endswith("?"):
        return value is None or _field_matches(kind[:-1], value)
    if kind == "bool":
        return type(value) is bool
    if kind.startswith("int"):
        return type(value) is int and value >= int(kind[3:])
    if kind.startswith("list"):
        return isinstance(value, list) and (kind == "list0" or len(value) > 0)
    if kind.startswith("uuids"):
        return isinstance(value, list) and (kind == "uuids0" or len(value) > 0) and all(_is_uuid(v) for v in value)
    if kind == "text":
        return isinstance(value, str) and value.strip() != ""
    return isinstance(value, str) and FIELD_PATTERNS[kind].fullmatch(value) is not None


def _body_matches(shape: dict[str, object], body: object, *, typed: bool) -> bool:
    if not isinstance(body, dict):
        return False
    fields = {key.removesuffix("?"): (kind, key.endswith("?")) for key, kind in shape.items()}
    return set(body) <= set(fields) and all(
        (not typed or _field_matches(kind, body[key])) if key in body else optional
        for key, (kind, optional) in fields.items()
    )


def write_contract_error(response: dict[str, object]) -> str | None:
    """None when the recorded request is one the product at M accepts. A 422 rejects a value, so only its fields count."""
    method = response.get("method")
    if method not in ("POST", "PUT", "PATCH", "DELETE"):
        return None
    path = str(response.get("path")).removeprefix("/api/v1")
    shapes = next((shapes for pattern, shapes in WRITE_CONTRACTS.items()
                   if re.fullmatch(pattern.replace("*", "[^/]+"), path)), None)
    if shapes is None:
        return f"no request contract for {method} {response.get('path')}"
    if any(_body_matches(shape, response.get("request_body"), typed=response.get("status") != 422) for shape in shapes):
        return None
    return f"request body of {method} {response.get('path')} does not match the product contract"


DEV10_EVENT_NAMESPACE = uuid.UUID("9d0c1f5e-6c0a-5c53-9b53-0d1ed1a90010")


def dev10_event_id(kind: str, *parts: object) -> str:
    """The synthetic provider derives each event ID from the record it is about, so an ID of another event never matches."""
    return str(uuid.uuid5(DEV10_EVENT_NAMESPACE, ":".join([kind, *map(str, parts)])))


def _dev10_operation(item_id: str, ids: dict[str, object]) -> dict[str, object] | None:
    """Exact steps, business requests and observed values of a DEV-10 item or the control read beside it.

    `ui` lists every (type, target, detail). `http` lists every (method, path) in order, except the
    page-load reads named in `ambient`. `checks` lists every assertion in order with its actual value or
    the pattern its whole text must match. ANY marks a value compared with the response it was read from.
    """
    def text(*parts: object) -> re.Pattern[str]:
        return re.compile("".join(map(str, parts)), re.ASCII)

    iso_time = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z"

    def get(*paths: object) -> list[tuple[str, str]]:
        return [("GET", str(path)) for path in paths]

    if item_id in ("UC-01.entry", "UC-01.recovered"):
        customer, registration = ids.get("customer_id"), ids.get("registration_id")
        operation: dict[str, object] = {
            "roles": ["cms-operator"],
            "ui": [
                ("fill", "客戶編號", customer),
                ("click", "搜尋", None),
                ("click", "開啟", None),
                ("fill", "LegendFlow 註冊收件 ID", registration),
                ("click", "開啟收件", None),
            ],
            "http": get("/api/v1/customers", "/api/v1/customers", f"/api/v1/customers/{customer}/360",
                        f"/api/v1/legendflow/registrations/{registration}"),
        }
        if item_id == "UC-01.entry":
            operation["checks"] = [
                ("registration_get_200", 200),
                ("state_and_version_visible", f"附件無法讀取 · 來源版次 {ids.get('event_version')}"),
                ("receipt_id_matches", registration),
                ("customer_id_matches", customer),
                ("questionnaire_version_submitted", ids.get("answers_version")),
                ("questionnaire_hash_sha256", ids.get("answer_sha256")),
                ("attachment_unreadable_and_sha256", text(r"\d+ \S+ unreadable ", ids.get("attachment_sha256"))),
            ]
        elif item_id == "UC-01.recovered":
            operation["checks"] = [
                ("replay_receipt_get_200", 200),
                ("replay_preserves_customer_and_answers", {
                    "searchRows": 1, "customer": customer,
                    "answersVersion": ids.get("answers_version"), "reasons": [],
                }),
            ]
        return operation
    if item_id == "UC-02.exception":
        return {
            "roles": ["product-operator"],
            "ui": [("click", "重新載入", None), ("click", "核對來源、績效與對客說明 (快照 v1)", None)],
            "http": get("/api/v1/catalog/portfolios", "/api/v1/catalog/portfolios"),
            "checks": [
                ("catalog_reload_200", 200),
                ("quarantined_state", text(
                    r".+ 快照 v", ids.get("snapshot_version"),
                    r" .+ · 未驗證 來源／績效隔離 performance_not_verified 尚未上架",
                )),
                ("not_published", text(
                    r".+ 快照 v", ids.get("snapshot_version"),
                    r" .+ · 未驗證 來源／績效隔離 performance_not_verified 尚未上架",
                )),
                ("no_review_actions_on_quarantined", 0),
                ("performance_unverified_in_details", text(r"-?[\d.,]+%・未驗證・\S.*")),
            ],
        }
    if item_id in ("UC-02.normal", "UC-02.recovered"):
        path = f"/api/v1/catalog/portfolios/{ids.get('catalog_id')}/reviews"
        steps = [
            ("product-operator", "產品核對完成", "product"),
            ("research-supervisor", "研究核對完成", "research"),
            ("compliance-reviewer", "法遵核准上架", "approved"),
        ]
        ui: list[tuple[str, str, object]] = []
        if item_id == "UC-02.normal":
            reasons = {"product": "uc02_product_verified", "research": "uc02_research_verified",
                       "approved": "uc02_compliance_approved"}
            for role, button, step in steps:
                ui += [("dialog", "window.prompt", f"{role}: {reasons[step]}"), ("click", f"{button} ({role})", None)]
            return {
                "roles": [role for role, _, _ in steps],
                "ui": ui,
                "http": [("POST", path)] * 3,
                "ambient": ("/api/v1/catalog/portfolios",),
                "checks": [
                    ("catalog_review_product-operator_200", 200),
                    ("after_product_not_published", text(
                        r"pending_research / .+ 快照 v", ids.get("snapshot_version"), r" .+ 待研究核對 尚未上架(?: 退回補正| 暫停上架)*",
                    )),
                    ("catalog_review_research-supervisor_200", 200),
                    ("after_research_not_published", text(
                        r"pending_compliance / .+ 快照 v", ids.get("snapshot_version"), r" .+ 待法遵核准 尚未上架(?: 退回補正| 暫停上架)*",
                    )),
                    ("catalog_review_compliance-reviewer_200", 200),
                    (f"after_compliance_approved_v{ids.get('snapshot_version')}",
                     f"approved / v{ids.get('snapshot_version')}"),
                ],
            }
        version = ids.get("snapshot_version")
        for role, button, step in (*steps, ("product-operator", "暫停上架", "paused")):
            ui += [("dialog", "window.prompt", f"{role}: uc02_dev10_{step}"),
                   ("click", f"{button} (v{version} {role})", None)]
        member = ("GET", "/api/v1/member/catalog/portfolios")
        prior, candidate = ids.get("prior_approved_catalog_id"), ids.get("catalog_id")
        return {
            "roles": ["member-a", "product-operator", "research-supervisor", "compliance-reviewer"],
            "ui": ui,
            # The member reads the catalogue before the first review, between approval and pause, and after pause.
            "http": [member, *[("POST", path)] * 3, member, ("POST", path), member],
            "ambient": ("/api/v1/catalog/portfolios", "/api/v1/subscriptions/plans"),
            "checks": [
                ("member_catalog_before_approve_200", 200),
                ("member_visible_before_approve", [prior]),
                (f"catalog_v{version}_product-operator_200", 200),
                (f"catalog_v{version}_research-supervisor_200", 200),
                (f"catalog_v{version}_compliance-reviewer_200", 200),
                ("member_catalog_after_approve_200", 200),
                ("member_visible_after_approve", [candidate]),
                (f"catalog_v{version}_product-operator_200", 200),
                ("member_catalog_after_pause_200", 200),
                ("member_hidden_after_pause", []),
                ("v3_paused_no_rollback", ANY),
            ],
        }
    if item_id in ("UC-04.normal", "UC-04.exception"):
        application = ids.get("application_id")
        delayed = item_id == "UC-04.exception"
        operation = {
            "roles": ["member-a"],
            "ui": [("fill", "訂閱申辦 ID", application), ("click", "查詢延遲申辦" if delayed else "查詢申辦", None)],
            "http": get(f"/api/v1/subscriptions/applications/{application}"),
            "ambient": ("/api/v1/subscriptions/plans",),
        }
        if delayed:
            operation["checks"] = [
                ("delayed_progress_get_200", 200),
                ("delayed_sync_not_completed", {"state": "unknown", "dom": "待查原回執", "reasons": []}),
            ]
        else:
            operation["checks"] = [
                ("progress_get_200", 200),
                ("signature_verified", text("已驗證 ", iso_time)),
                ("checks_passed", {"kyc": "通過", "suit": "通過", "aml": "通過"}),
                ("acceptance_effective_entitlement_separate", ANY),
                ("fixed_total_matches", text(r"\d+\.\d{2} [A-Z]{3}")),
            ]
        return operation
    if item_id == "UC-07.entry":
        rv_id, report_id = ids.get("report_version_id"), ids.get("report_id")
        return {
            "roles": ["analyst"],
            "ui": [("click", "查看所有報告版本", None)],
            "http": get(
                f"/api/v1/report-versions/{rv_id}",
                f"/api/v1/reports/{report_id}",
                f"/api/v1/reports/{report_id}/versions",
            ),
            "checks": [
                ("report_version_get_200", 200),
                ("exact_version_shown", f"{rv_id}（v{ids.get('version_number')}）"),
                ("content_hash_matches", ids.get("report_content_sha256")),
                ("bundle_hash_matches", ids.get("bundle_manifest_sha256")),
                ("decision_event_matches", text("[0-9a-f-]{36} · [0-9a-f]{64}")),
                ("already_signed_cannot_resign", True),
            ],
        }
    if item_id == "UC-07.normal":
        rv_id, pub_id = ids.get("report_version_id"), ids.get("publication_id")
        return {
            "roles": ["service-agent", "analyst-reviewer", "delivery-operator"],
            "ui": [("click", "開啟發布報告", None), ("fill", "會員 ID", ids.get("customer_id"))],
            "http": get(
                "/api/v1/publications",
                f"/api/v1/publications/{pub_id}",
                f"/api/v1/report-versions/{rv_id}",
                f"/api/v1/report-versions/{rv_id}",
                "/api/v1/deliveries",
            ),
            "http_statuses": [200, 200, 403, 200, 200],
            "checks": [
                ("publication_get_200", 200),
                ("publication_state_and_audience", text(
                    r"原內容 狀態：published 受眾人數：[1-9]\d* 報告版本：", rv_id, r" 有效期限：\S.*",
                )),
                ("publication_signature_and_snapshot", {
                    "signature": ids.get("signature_id"), "audience": ids.get("audience_snapshot_id"),
                }),
                ("service_agent_sign_denied_403", 403),
                ("sign_version_get_200", 200),
                ("sign_content_hash_matches", ANY),
                ("sign_bundle_hash_matches", ANY),
                ("sign_button_disabled", True),
                ("deliveries_get_200", 200),
                ("unique_delivery_row_for_publication_and_member", 1),
                ("delivery_summary_unique_delivered",
                 f"發布 {pub_id} 會員 ID 共 1 筆 · 未知 0 · 失敗 0 · 停止 0 · 已送達 1"),
                ("target_row_delivered_in_dom", text(
                    pub_id, " 交付 ", ids.get("delivery_id"), " ", str(ids.get("customer_id"))[:8],
                    r"… \S+ 已送達 .+ 查看原始回執與對帳",
                )),
                ("single_publication_for_member_content", [pub_id]),
            ],
        }
    if item_id == "UC-07.return":
        version = ids.get("report_version_id")
        return {
            "roles": ["analyst-signer", "service-agent"],
            "ui": [("click", "簽署與受眾快照", None)],
            "http": get(f"/api/v1/report-versions/{version}", "/api/v1/publications"),
            "checks": [
                ("failed_sig_version_get_200", 200),
                ("failed_version_visible", f"{version}（v{ids.get('version_number')}）"),
                ("publications_get_200", 200),
                ("signed_control_visible", ANY),
                ("failed_sig_creates_no_publication", {"ok": True, "reasons": [], "publicationsForVersion": 0}),
            ],
        }
    if item_id in ("UC-12.entry", "UC-12.normal"):
        cohorts = "/api/v1/crm/sources/{}/cohorts"
        operation = {
            "roles": ["sales-supervisor"],
            "ui": [("click", "來源頁籤 S02", None), ("click", "來源頁籤 S01", None)],
            "http": get(*(cohorts.format(source) for source in ("S01", "S02", "S01"))),
            "ambient": ("/api/v1/crm/funnel-metrics", "/api/v1/analytics/metrics"),
        }
        if item_id == "UC-12.normal":
            operation["checks"] = [
                ("s01_cohorts_200", 200),
                ("s01_mature_cohort_visible_before_roundtrip", ANY),
                ("s02_cohorts_200", 200),
                ("s01_return_cohorts_200", 200),
                ("s01_mature_denominator_visible_after_roundtrip", ANY),
                ("s01_rule_and_window_visible_after_roundtrip", ANY),
            ]
        else:
            operation["checks"] = [
                ("s01_cohorts_200", 200),
                ("s01_active_status_before", text(r"新客留資・\S.* 更新（台北）・合成資料")),
                ("s01_cohort_cards_parsed_before", ANY),
                ("s02_cohorts_200", 200),
                ("s02_active_status_switched", text(r"活動後同意聯絡・\S.* 更新（台北）・合成資料")),
                ("s01_return_cohorts_200", 200),
                ("s01_active_status_after", text(r"新客留資・\S.* 更新（台北）・合成資料")),
                ("s01_cohort_conditions_unchanged_after_roundtrip", ANY),
            ]
        return operation
    return None


def _validate_dev10_operation(item: dict[str, object]) -> None:
    """Require the recorded steps, requests and values themselves; `passed` alone proves nothing."""
    item_id = str(item["id"])
    operation = _dev10_operation(item_id, item["original_ids"])
    if operation is None:
        return
    require(item["roles_used"] == operation["roles"], f"{item_id}: roles {item['roles_used']!r} != {operation['roles']!r}")
    ui = [(step["type"], step["target"], step.get("detail")) for step in item["ui_interactions"]]
    require(ui == operation["ui"], f"{item_id}: UI steps {ui!r} do not match the required operation {operation['ui']!r}")
    ambient = operation.get("ambient", ())
    calls = [r for r in item["http_responses"] if r["method"] != "GET" or r["path"] not in ambient]
    trace = [(r["method"], r["path"]) for r in calls]
    require(trace == operation["http"], f"{item_id}: request order {trace!r} != {operation['http']!r}")
    if "http_statuses" in operation:
        require(
            all(r["status"] == 200 for r in item["http_responses"] if r["method"] == "GET" and r["path"] in ambient),
            f"{item_id}: ambient request has a non-200 response",
        )
        require(
            [r["status"] for r in calls] == operation["http_statuses"],
            f"{item_id}: HTTP statuses {[r['status'] for r in calls]!r} != {operation['http_statuses']!r}",
        )
    else:
        require(all(r["status"] == 200 for r in item["http_responses"]), f"{item_id}: operation has a non-200 response")
    if "checks" not in operation:
        return
    checks = item["assertions"]
    require(
        [row["check"] for row in checks] == [name for name, _ in operation["checks"]],
        f"{item_id}: assertions do not match the required operation",
    )
    for row, (name, value) in zip(checks, operation["checks"], strict=True):
        if isinstance(value, re.Pattern):
            require(
                isinstance(row["actual"], str) and value.fullmatch(row["actual"]) is not None,
                f"{item_id}: {name} observed {row['actual']!r}, expected {value.pattern!r}",
            )
        elif value is not ANY:
            require(
                json.dumps(row["actual"], sort_keys=True) == json.dumps(value, sort_keys=True)
                and _same_json_types(row["actual"], value),
                f"{item_id}: {name} observed {row['actual']!r}, expected {value!r}",
            )


ID_FORMS = {"<uuid>": r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", "<sha>": r"[0-9a-f]{64}", "<id8>": r"[0-9a-f]{8}"}
_PASSED_OPERATIONS_CACHE: dict[str, dict[str, list]] | None = None


def _load_passed_operations() -> dict[str, dict[str, list]]:
    """PASSED_OPERATIONS of operations.mjs, which describes the format. Both validators read the one object."""
    global _PASSED_OPERATIONS_CACHE
    if _PASSED_OPERATIONS_CACHE is None:
        source = Path(__file__).resolve().with_name("operations.mjs").read_text(encoding="utf-8")
        match = re.search(r"^export const PASSED_OPERATIONS = (\{$.*?^\});$", source, re.MULTILINE | re.DOTALL)
        require(match is not None, "operations.mjs has no PASSED_OPERATIONS")
        _PASSED_OPERATIONS_CACHE = decode_json(match[1].encode("utf-8"))
    return _PASSED_OPERATIONS_CACHE


def _fill_ids(template: str, ids: dict[str, object]) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: str(ids.get(m[1])), template, flags=re.ASCII)


def _matches_template(template: object, value: object, ids: dict[str, object]) -> bool:
    if not isinstance(template, str):
        return _same_json(value, template)
    parts = re.split(r"(<(?:uuid|sha|id8)>)", template)
    pattern = "".join(ID_FORMS.get(part) or re.escape(_fill_ids(part, ids)) for part in parts)
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _same_json(left: object, right: object) -> bool:
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True) and _same_json_types(left, right)


def _observed_matches(check: dict[str, object], observed: list, ids: dict[str, object]) -> bool:
    expected, actual = check["expected"], check["actual"]
    if not observed:
        return _same_json(actual, expected)
    if observed[0] is None:
        if re.fullmatch(r"[0-9]+", str(actual)) is None:
            return False
        bound = re.fullmatch(r"(>=|>|<) ?([0-9]+)", expected)
        if bound is None:
            return str(actual) in expected.split("/")
        difference = int(actual) - int(bound[2])
        return difference < 0 if bound[1] == "<" else difference > 0 if bound[1] == ">" else difference >= 0
    text = actual if isinstance(actual, str) else json.dumps(actual, ensure_ascii=False, separators=(",", ":"))
    return all(_fill_ids(part[1:], ids) not in text if part.startswith("!") else _fill_ids(part, ids) in text for part in observed[0])


def _validate_passed_operation(item: dict[str, object]) -> None:
    """A status change alone never makes an item pass: its own steps, requests and observed values have to be on record."""
    item_id, ids = str(item["id"]), item["original_ids"]
    if _dev10_operation(item_id, ids) is not None:
        return
    operation = _load_passed_operations().get(item_id)
    require(operation is not None, f"{item_id}: cannot pass at M={EXPECTED_PRODUCT_SHA[:8]}, no recorded operation completes it")
    missing = [key for key in operation["ids"] if ids.get(key) is None]
    require(not missing, f"{item_id}: missing original IDs {missing}")
    require(item["roles_used"] == operation["roles"], f"{item_id}: roles {item['roles_used']!r} != {operation['roles']!r}")
    steps = item["ui_interactions"]
    require(
        len(steps) == len(operation["ui"]) and all(
            step["type"] == kind and _matches_template(target, step["target"], ids)
            and _matches_template(detail[0] if detail else None, step.get("detail"), ids)
            for step, (kind, target, *detail) in zip(steps, operation["ui"])
        ),
        f"{item_id}: UI steps do not match the required operation {operation['ui']!r}",
    )

    def by_segment(lines: list[str]) -> list[list[str]]:
        segments: list[list[str]] = [[]]
        for line in lines:
            if line.startswith("GET "):
                segments[-1].append(line)
            else:
                segments += [[line], []]
        return segments

    required = by_segment(operation["http"])
    recorded = by_segment([f"{r['method']} {r['path']} {r['status']}" for r in item["http_responses"]])
    require(len(required) == len(recorded), f"{item_id}: writes do not match the required operation")
    for lines, rows in zip(required, recorded):
        for line in lines:
            found = next((row for row in rows if _matches_template(line, row, ids)), None)
            require(found is not None, f"{item_id}: missing required request {_fill_ids(line, ids)}")
            rows.remove(found)
    checks = item["assertions"]
    require(
        len(checks) == len(operation["checks"])
        and all(_matches_template(row[0], check["check"], ids) for row, check in zip(operation["checks"], checks)),
        f"{item_id}: assertions do not match the required operation",
    )
    for check, (name, expected, *observed) in zip(checks, operation["checks"]):
        require(
            _matches_template(expected, check["expected"], ids) and _observed_matches(check, observed, ids),
            f"{item_id}: {name} expected {check['expected']!r}, observed {check['actual']!r}",
        )


def _cohort_key(row: dict[str, object]) -> tuple[object, ...]:
    return tuple(row.get(key) for key in ("offer", "rule_number", "month", "segment", "campaign", "maturity_days"))


def _cohort_text(row: dict[str, object]) -> dict[str, str]:
    return {
        "heading": f"{row.get('offer')}・v{row.get('rule_number')}・{row.get('month')}",
        "meta": f"{row.get('segment')}／{row.get('campaign')}・{row.get('maturity_days')} 天觀察期",
    }


def _cohort_cell(row: dict[str, object]) -> str:
    sample, floor = row.get("sample"), row.get("minimum_sample")
    short = type(sample) is int and type(floor) is int and sample < floor
    return f"{sample}／{row.get('denominator')}" + (f"・樣本不足（至少 {floor}）" if short else "")


def _validate_dev10_readbacks(item: dict[str, object]) -> None:
    """Compare a DEV-10 item, or its control read, with the responses its own page visits received."""
    item_id, ids = str(item["id"]), item["original_ids"]
    seen = {a["check"]: a["actual"] for a in item["assertions"]}

    def same(label: str, actual: object, expected: object) -> None:
        require(
            json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True),
            f"{item_id}: {label} {actual!r} does not match the response read for this item ({expected!r})",
        )

    def read(path: str, method: str = "GET") -> list[dict[str, object]]:
        return [r.get("response_body") or {} for r in item["http_responses"]
                if r["method"] == method and r["path"] == f"/api/v1{path}" and 200 <= r["status"] < 300]

    def first(rows: list[dict[str, object]]) -> dict[str, object]:
        return rows[0] if rows else {}

    def matches(label: str, row: dict[str, object], expected: dict[str, object]) -> None:
        same(label, {key: row.get(key) for key in expected}, expected)

    if item_id in ("UC-01.entry", "UC-01.recovered"):
        answers = {key: ids.get(key) for key in ("customer_id", "event_version", "answers_version", "answer_sha256")}
        receipt = {"id": ids.get("registration_id"), "state": "attachment_unreadable", **answers}
        registration = first(read(f"/legendflow/registrations/{ids.get('registration_id')}"))
        matches("registration receipt", registration, receipt)
        if item_id == "UC-01.entry":
            same("attachment_unreadable_and_sha256", [seen.get("attachment_unreadable_and_sha256")], [
                f"{row.get('attachment_version')} {row.get('media_type')} {row.get('state')} {row.get('sha256')}"
                for row in registration.get("attachments") or [] if row.get("sha256") == ids.get("attachment_sha256")
            ])
        else:
            same("replay_exchange", ids.get("replay_exchange"), {
                "request": {"event_id": ids.get("replay_event_id"), "registration_id": ids.get("registration_id"), **answers},
                "status": ids.get("replay_status"),
                "response": receipt,
            })
            same("replay_event_id", ids.get("replay_event_id"),
                 dev10_event_id("uc01-replay", ids.get("registration_id"), ids.get("event_version")))
    elif item_id == "UC-02.exception":
        pages = read("/catalog/portfolios")
        rows = [r for r in (pages[-1].get("items") or [] if pages else []) if r.get("id") == ids.get("catalog_id")]
        matches("quarantined listing", first(rows), {
            "snapshot_version": ids.get("snapshot_version"), "listing_state": "quarantined", "published_listing_version": None,
        })
    elif item_id in ("UC-02.normal", "UC-02.recovered"):
        v, last = ids.get("snapshot_version"), ids.get("version")
        # An earlier approved snapshot stays listed until this one is approved. A pause withdraws both.
        prior = ids.get("prior_approved_snapshot_version")
        states = [("pending_research", prior), ("pending_compliance", prior), ("approved", v), ("paused", None)]
        states = states[:3] if item_id == "UC-02.normal" else states
        require(_is_positive_int(last), f"{item_id}: version must be positive int")
        same("review responses", [
            [r.get(key) for key in ("id", "snapshot_version", "listing_state", "published_listing_version", "version")]
            for r in read(f"/catalog/portfolios/{ids.get('catalog_id')}/reviews", "POST")
        ], [[ids.get("catalog_id"), v, state, published, last - len(states) + 1 + n]
            for n, (state, published) in enumerate(states)])
        if item_id == "UC-02.recovered":
            same("member catalogue", [
                [r.get("id") for r in page.get("items") or [] if r.get("portfolio_ref") == ids.get("portfolio_ref")]
                for page in read("/member/catalog/portfolios")
            ], [ids.get(f"member_visible_{when}") for when in ("before_approve", "after_approve", "after_pause")])
    elif item_id in ("UC-04.normal", "UC-04.exception"):
        progress = first(read(f"/subscriptions/applications/{ids.get('application_id')}"))
        matches("application", progress, {
            key: ids.get(key) for key in ("application_id", "application_version", "evaluation_version", "contract_id")
        })
        legendflow = progress.get("legendflow") or {}
        if item_id == "UC-04.exception":
            same("LegendFlow state", legendflow, {"state": ids.get("legendflow_state"), "receipt": ids.get("receipt_ref")})
        else:
            signature, payment, entitlement, total = (
                progress.get(key) or {} for key in ("customer_signature", "payment", "entitlement", "fixed_total"))
            receipt = legendflow.get("receipt") or {}
            matches("application links", progress, {
                "package_version_id": ids.get("package_version_id"), "preceding_contract_id": ids.get("preceding_contract_id"),
                "checks": {"kyc": "passed", "suitability": "passed", "business_clearance": "passed"},
                "company_acceptance": "accepted", "contract_state": "effective",
            })
            same("signature", [signature.get("state"), signature.get("id")], ["verified", ids.get("signature_id")])
            same("payment", payment, {"state": "confirmed", "id": ids.get("payment_id")})
            same("entitlement", entitlement, {"state": "active", "active_ids": ids.get("entitlements")})
            same("LegendFlow receipt", [legendflow.get("state"), receipt.get("application_id")],
                 ["acknowledged", ids.get("application_id")])
            shown = {
                "申辦狀態": "已承接", "方案成交總額": f"{total.get('amount')} {total.get('currency')}",
                "客簽": f"已驗證 {signature.get('at')}", "KYC": "通過", "適合度": "通過", "AML 業務准入": "通過",
                "公司承接": "已承接", "契約生效": f"已生效 {progress.get('effective_at')}",
                "財會收款": f"已確認 {payment.get('id')}",
                "訊號權益": "已開通 " + "、".join(map(str, entitlement.get("active_ids") or [])),
                "LegendFlow 同步": f"已收到合成回執 {receipt.get('receipt_ref')} · {receipt.get('received_at')}",
                "原契約": ids.get("preceding_contract_id"),
            }
            same("acceptance_effective_entitlement_separate", seen.get("acceptance_effective_entitlement_separate"), shown)
            same("signature_verified", seen.get("signature_verified"), shown["客簽"])
            same("fixed_total_matches", seen.get("fixed_total_matches"), shown["方案成交總額"])
    elif item_id == "UC-07.entry":
        version = first(read(f"/report-versions/{ids.get('report_version_id')}"))
        matches("report version", version, {
            "id": ids.get("report_version_id"), "state": "signed",
            **{key: ids.get(key) for key in ("report_id", "version", "version_number", "signature_id",
                                             "bundle_manifest_sha256", "report_content_sha256")},
        })
        decision = version.get("decision_scope") or {}
        same("decision_event_matches", seen.get("decision_event_matches"),
             f"{decision.get('event_id')} · {decision.get('event_sha256')}")
    elif item_id == "UC-07.normal":
        publication = first(read(f"/publications/{ids.get('publication_id')}"))
        matches("publication", publication, {
            "id": ids.get("publication_id"), "version": ids.get("publication_version"), "state": "published",
            **{key: ids.get(key) for key in ("report_version_id", "signature_id", "audience_snapshot_id")},
        })
        audience = re.search(r"受眾人數：(\d+)", str(seen.get("publication_state_and_audience")))
        same("publication audience", audience and audience[1], str(publication.get("recipient_count")))
        version = first(read(f"/report-versions/{ids.get('report_version_id')}"))
        matches("report version", version, {
            "id": ids.get("report_version_id"), "version": ids.get("report_version"),
            "version_number": ids.get("report_version_number"), "state": "signed", "signature_id": ids.get("signature_id"),
        })
        same("sign_content_hash_matches", seen.get("sign_content_hash_matches"), version.get("report_content_sha256"))
        same("sign_bundle_hash_matches", seen.get("sign_bundle_hash_matches"), version.get("bundle_manifest_sha256"))
        same("delivery", [
            [r.get(key) for key in ("id", "customer_id", "version", "state")]
            for r in first(read("/deliveries")).get("items") or [] if r.get("publication_id") == ids.get("publication_id")
        ], [[ids.get("delivery_id"), ids.get("customer_id"), ids.get("delivery_version"), "delivered"]])
    elif item_id == "UC-07.return":
        matches("failed report version", first(read(f"/report-versions/{ids.get('report_version_id')}")), {
            "id": ids.get("report_version_id"), "version": ids.get("version"), "version_number": ids.get("version_number"),
            "state": "ready_to_sign", "signature_id": None,
        })
        publications = first(read("/publications")).get("items") or []
        same("publications of the failed version",
             [r for r in publications if r.get("report_version_id") == ids.get("report_version_id")], [])
        control = [r for r in publications if r.get("report_version_id") == ids.get("model_report_version_id")]
        same("signed control", [[r.get("signature_id"), r.get("state")] for r in control],
             [[ids.get("model_signature_id"), "published"]])
        require(
            str(seen.get("signed_control_visible")).startswith(
                f"{control[0].get('id')} 簽署與受眾快照 報告版本 {ids.get('model_report_version_id')} "
                f"簽署 {ids.get('model_signature_id')} 快照 {control[0].get('audience_snapshot_id')} "),
            f"{item_id}: signed_control_visible is not the publication read for the control version",
        )
        same("callback_exchange", ids.get("callback_exchange"), {
            "request": {
                "event_id": ids.get("callback_event_id"), "signature_request_id": ids.get("signature_request_id"),
                "report_version_id": ids.get("report_version_id"), "verification_result": ids.get("callback_status"),
            },
            "status": 202,
            "response": {"status": ids.get("callback_receipt_status"), "event_id": ids.get("callback_event_id"),
                         "receipt_id": ids.get("callback_receipt_id")},
        })
        same("callback_event_id", ids.get("callback_event_id"),
             dev10_event_id("uc07-failed-callback", ids.get("signature_request_id")))
    elif item_id in ("UC-12.entry", "UC-12.normal"):
        pages = read("/crm/sources/S01/cohorts")
        same("source", [p.get("source") for p in (*pages, *read("/crm/sources/S02/cohorts"))], ["S01", "S01", "S02"])
        before, after = (page.get("cohorts") or [] for page in pages)
        if item_id == "UC-12.entry":
            def card(row: dict[str, object]) -> dict[str, object]:
                return {
                    "offer": row.get("offer"), "ruleVersion": f"v{row.get('rule_number')}", "month": row.get("month"),
                    "segment": row.get("segment"), "campaign": row.get("campaign"), "maturityDays": row.get("maturity_days"),
                }

            same("before_cohorts", ids.get("before_cohorts"), [card(r) for r in before])
            same("after_cohorts", ids.get("after_cohorts"), [card(r) for r in after])
            same("s01_cohort_cards_parsed_before", seen.get("s01_cohort_cards_parsed_before"), [_cohort_text(r) for r in before])
            return
        cohort = ids.get("mature_cohort") if isinstance(ids.get("mature_cohort"), dict) else {}
        key = _cohort_key({**cohort, "rule_number": ids.get("rule_number"), "maturity_days": ids.get("observation_window_days")})
        window = seen.get("s01_rule_and_window_visible_after_roundtrip")
        cell = seen.get("s01_mature_denominator_visible_after_roundtrip")
        window, cell = (value if isinstance(value, dict) else {} for value in (window, cell))
        for side, rows, shown in (
            ("before", before, seen.get("s01_mature_cohort_visible_before_roundtrip")),
            ("after", after, {"heading": window.get("heading"), "meta": window.get("meta"), "cell": cell.get("cell")}),
        ):
            found = [r for r in rows if _cohort_key(r) == key]
            require(len(found) == 1, f"{item_id}: the {side} response has no single matching mature cohort")
            row = found[0]
            matches(f"{side} cohort", {**row, "opportunity_ids": sorted(row.get("opportunity_ids") or [])}, {
                "sample": ids.get("mature_sample"), "denominator": ids.get("mature_denominator"),
                "assigned": ids.get("mature_assigned"), "immature": ids.get("mature_immature"),
                "minimum_sample": ids.get("minimum_sample"),
                "opportunity_ids": sorted(map(str, ids.get("mature_opportunity_ids") or [])),
            })
            same(f"{side} screen", shown, {**_cohort_text(row), "cell": _cohort_cell(row)})
        same("cohort counts", [ids.get(k) for k in ("cohorts_count", "mature_cohorts_count", "comparisons_count")], [
            len(after), sum(1 for r in after if (r.get("denominator") or 0) > 0), len(pages[1].get("comparisons") or []),
        ])
    elif item_id == "UC-12.exception":
        row = first(first(read("/crm/sources/S01/cohorts")).get("cohorts") or [])
        matches("first cohort", row, {key: ids.get(key) for key in ("rule_number", "sample", "denominator", "success_rate")})
        require(
            str(seen.get("insufficient_sample_not_zero_percent")).startswith(
                f"來源整體 {row.get('assigned')}（{row.get('immature')} 未成熟） {_cohort_cell(row)} "),
            f"{item_id}: insufficient_sample_not_zero_percent does not show the first cohort",
        )
    elif item_id == "UC-03.exception":
        pages = read(f"/customers/{ids.get('customer_id')}/portfolio-matching")
        current, historical = (pages + [{}, {}])[:2]
        matches("current assessment", first(read(f"/suitability-assessments/{ids.get('assessment_ref')}")),
                {"id": ids.get("assessment_ref"), "customer_id": ids.get("customer_id")})
        matches("current matching", current,
                {"evaluation_version": ids.get("current_evaluation_version"), "assessment_ref": ids.get("assessment_ref")})
        require(
            any([c.get(k) for k in ("market", "state", "reason")] == ["US", "excluded", "market_restricted"]
                for c in current.get("candidates") or []),
            f"{item_id}: the current matching response has no market-restricted US candidate",
        )
        matches("historical matching", historical, {
            "state": "no_match", "reason": ids.get("historical_no_match_reason"),
            "evaluation_version": ids.get("historical_no_match_evaluation_version"), "candidates": [],
        })
        matches("denied assessment", first(read(f"/suitability-assessments/{ids.get('no_match_assessment_ref')}")), {
            "id": ids.get("no_match_assessment_ref"), "customer_id": ids.get("no_match_customer_id"),
            "application_id": ids.get("no_match_application_id"), "state": "not_suitable",
        })
        matches("denied matching", first(read(f"/customers/{ids.get('no_match_customer_id')}/portfolio-matching")), {
            "state": ids.get("current_no_match_state"), "reason": "suitability_denied", "stale": False,
            "assessment_ref": ids.get("no_match_assessment_ref"), "evaluation_version": ids.get("no_match_evaluation_version"),
            "rule_version": ids.get("rule_version"), "candidates": [],
        })


def _validate_dev10_passed_causal_fields(
    item_id: str,
    original_ids: dict[str, object],
    item: dict[str, object],
    published_710: bool = False,
) -> None:
    """Match a passed DEV-10 item, or its control read, with the recorded operation and screen values."""
    if item_id == "UC-03.exception":
        # F03 reviewer readback cannot prove a same-member checkout restriction.
        raise ValueError(f"{item_id}: this collector does not capture same-member F10 checkout evidence")
    _validate_dev10_operation(item)
    _validate_passed_operation(item)
    if not published_710:  # The pinned #710 originals predate the recorded response fields.
        _validate_dev10_readbacks(item)
    http_responses = item.get("http_responses") if isinstance(item.get("http_responses"), list) else []
    assertions = item.get("assertions") if isinstance(item.get("assertions"), list) else []

    if item_id == "UC-01.entry":
        attach = _find_assertion(assertions, "attachment_unreadable_and_sha256")
        require(
            attach is not None and str(attach.get("actual") or "").endswith(f"unreadable {original_ids.get('attachment_sha256')}"),
            f"{item_id}: attachment_unreadable_and_sha256 must match attachment_sha256",
        )
    elif item_id == "UC-01.recovered":
        reg_id = _check_non_empty_str(original_ids.get("registration_id"), f"{item_id}.original_ids.registration_id")
        cust_id = _check_non_empty_str(original_ids.get("customer_id"), f"{item_id}.original_ids.customer_id")
        require(_is_uuid(reg_id), f"{item_id}: registration_id must be a valid UUID, got {reg_id!r}")
        require(_is_uuid(cust_id), f"{item_id}: customer_id must be a valid UUID, got {cust_id!r}")
        before_cid = _check_non_empty_str(
            original_ids.get("before_customer_id"), f"{item_id}.original_ids.before_customer_id"
        )
        after_cid = _check_non_empty_str(
            original_ids.get("after_customer_id"), f"{item_id}.original_ids.after_customer_id"
        )
        require(
            before_cid == after_cid == cust_id,
            f"{item_id}: replay must preserve customer_id (customer={cust_id}, before={before_cid}, after={after_cid})",
        )
        ans_ver = original_ids.get("answers_version")
        require(
            (isinstance(ans_ver, str) and ans_ver.strip() != "")
            or _is_positive_int(ans_ver),
            f"{item_id}: answers_version must be a non-empty string or positive int, got {ans_ver!r}",
        )
        ans_sha = _check_non_empty_str(original_ids.get("answer_sha256"), f"{item_id}.original_ids.answer_sha256")
        require(HEX64.fullmatch(ans_sha) is not None, f"{item_id}: answer_sha256 must be 64-hex, got {ans_sha!r}")
        replay_status = original_ids.get("replay_status")
        require(
            type(replay_status) is int and replay_status in (200, 202),
            f"{item_id}: replay_status must be 200 or 202, got {replay_status!r}",
        )
        # The seeded receipt; UC-01.entry reads the same state as 附件無法讀取.
        require(
            original_ids.get("replay_outcome") == "attachment_unreadable",
            f"{item_id}: replay_outcome must keep the original receipt state, got {original_ids.get('replay_outcome')!r}",
        )
        replay_event_id = _check_non_empty_str(original_ids.get("replay_event_id"), f"{item_id}.original_ids.replay_event_id")
        require(_is_uuid(replay_event_id), f"{item_id}: replay_event_id must be a valid UUID, got {replay_event_id!r}")
        require(
            len({reg_id, cust_id, replay_event_id}) == 3,
            f"{item_id}: registration_id, customer_id and replay_event_id must be distinct",
        )
        require(
            _is_positive_int(original_ids.get("event_version")),
            f"{item_id}: event_version must be positive int, got {original_ids.get('event_version')!r}",
        )
    elif item_id == "UC-02.normal":
        cat_id = _check_non_empty_str(original_ids.get("catalog_id"), f"{item_id}.original_ids.catalog_id")
        require(_is_positive_int(original_ids.get("version")), f"{item_id}: version must be positive int")
        reviews = [
            r for r in http_responses
            if r.get("method") == "POST" and r.get("path") == f"/api/v1/catalog/portfolios/{cat_id}/reviews"
        ]
        require(
            [(r.get("request_body") or {}).get("action") for r in reviews]
            == ["product_verified", "research_verified", "compliance_approved"]
            and [r.get("if_match") for r in reviews]
            == [f'"{original_ids["version"] - 3 + step}"' for step in range(3)]
            and [(r.get("request_body") or {}).get("reason_code") for r in reviews]
            == ["uc02_product_verified", "uc02_research_verified", "uc02_compliance_approved"]
            and all(isinstance((r.get("request_body") or {}).get("evidence_ref"), str)
                    and (r.get("request_body") or {}).get("evidence_ref").strip() != "" for r in reviews),
            f"{item_id}: reviews must verify and approve {cat_id} in order with evidence_ref",
        )
    elif item_id == "UC-02.recovered":
        cat_id = _check_non_empty_str(original_ids.get("catalog_id"), f"{item_id}.original_ids.catalog_id")
        cat_v1 = _check_non_empty_str(original_ids.get("catalog_id_v1"), f"{item_id}.original_ids.catalog_id_v1")
        cat_v2 = _check_non_empty_str(original_ids.get("catalog_id_v2"), f"{item_id}.original_ids.catalog_id_v2")
        prior_id = _check_non_empty_str(
            original_ids.get("prior_approved_catalog_id"), f"{item_id}.original_ids.prior_approved_catalog_id"
        )
        require(
            len({cat_id, cat_v1, cat_v2, prior_id}) == 4,
            f"{item_id}: catalog IDs (v1, v2, prior_approved, candidate) must be distinct",
        )
        require(
            original_ids.get("portfolio_ref") == DEV10_PORTFOLIO_REF,
            f"{item_id}: portfolio_ref must be the DEV-10 fixture lineage, got {original_ids.get('portfolio_ref')!r}",
        )
        snap_ver = original_ids.get("snapshot_version")
        prior_ver = original_ids.get("prior_approved_snapshot_version")
        require(
            type(snap_ver) is int and snap_ver >= 3,
            f"{item_id}: snapshot_version must be >= 3, got {snap_ver!r}",
        )
        require(
            type(prior_ver) is int and prior_ver == snap_ver - 1,
            f"{item_id}: prior_approved_snapshot_version must be the snapshot before {snap_ver}, got {prior_ver!r}",
        )
        require(
            original_ids.get("approved_published_listing_version") == snap_ver,
            f"{item_id}: approved_published_listing_version must equal snapshot_version ({snap_ver})",
        )
        require(
            "paused_published_listing_version" in original_ids
            and original_ids["paused_published_listing_version"] is None,
            f"{item_id}: paused_published_listing_version must be null (no rollback to older approved version)",
        )
        for key, visible in (
            ("member_visible_before_approve", [prior_id]),
            ("member_visible_after_approve", [cat_id]),
            ("member_visible_after_pause", []),
        ):
            require(original_ids.get(key) == visible, f"{item_id}: {key} must be {visible!r}, got {original_ids.get(key)!r}")
        require(_is_positive_int(original_ids.get("version")), f"{item_id}: version must be positive int")
        reviews = [
            r for r in http_responses
            if r.get("method") == "POST" and r.get("path") == f"/api/v1/catalog/portfolios/{cat_id}/reviews"
        ]
        require(
            [(r.get("request_body") or {}).get("action") for r in reviews]
            == ["product_verified", "research_verified", "compliance_approved", "pause"]
            and [r.get("if_match") for r in reviews]
            == [f'"{original_ids["version"] - 4 + step}"' for step in range(4)]
            and [(r.get("request_body") or {}).get("reason_code") for r in reviews]
            == [f"uc02_dev10_{step}" for step in ("product", "research", "approved", "paused")]
            and all(isinstance((r.get("request_body") or {}).get("evidence_ref"), str)
                    and (r.get("request_body") or {}).get("evidence_ref").strip() != "" for r in reviews),
            f"{item_id}: reviews must verify, approve and pause {cat_id} in order with evidence_ref",
        )
        pause_assert = _find_assertion(assertions, "v3_paused_no_rollback")
        assert pause_assert is not None
        p_actual = pause_assert.get("actual")
        row_text = str(p_actual.get("rowText") or "") if isinstance(p_actual, dict) else ""
        require(
            isinstance(p_actual, dict)
            and p_actual.get("reasons") == []
            and re.search(rf"・? 快照 v{snap_ver} ", row_text) is not None
            and row_text.endswith(" 已暫停 尚未上架"),
            f"{item_id}: v3_paused_no_rollback actual missing paused/unpublished DOM proof: {p_actual!r}",
        )
    elif item_id == "UC-04.exception":
        app_id = _check_non_empty_str(original_ids.get("application_id"), f"{item_id}.original_ids.application_id")
        contract_id = _check_non_empty_str(original_ids.get("contract_id"), f"{item_id}.original_ids.contract_id")
        require(_is_uuid(app_id), f"{item_id}: application_id must be a valid UUID, got {app_id!r}")
        require(_is_uuid(contract_id), f"{item_id}: contract_id must be a valid UUID, got {contract_id!r}")
        require(app_id != contract_id, f"{item_id}: contract_id must differ from application_id")
        require(
            _is_positive_int(original_ids.get("application_version")),
            f"{item_id}: application_version must be positive int",
        )
        require(
            _is_positive_int(original_ids.get("evaluation_version")),
            f"{item_id}: evaluation_version must be positive int",
        )
        require(
            original_ids.get("legendflow_state") == "unknown",
            f"{item_id}: legendflow_state must be 'unknown', got {original_ids.get('legendflow_state')!r}",
        )
        require(
            "receipt_ref" in original_ids and original_ids["receipt_ref"] is None,
            f"{item_id}: receipt_ref must be explicitly null while delayed, got {original_ids.get('receipt_ref')!r}",
        )
    elif item_id == "UC-07.return":
        six_keys = (
            "report_version_id", "signature_request_id", "model_report_version_id",
            "model_signature_id", "callback_receipt_id", "callback_event_id",
        )
        six_vals = []
        for key in six_keys:
            val = _check_non_empty_str(original_ids.get(key), f"{item_id}.original_ids.{key}")
            require(_is_uuid(val), f"{item_id}: {key} must be a valid UUID, got {val!r}")
            six_vals.append(val)
        require(
            len(set(six_vals)) == 6,
            f"{item_id}: report version, signature request, control version/signature, callback receipt and event IDs must all be distinct",
        )
        rv_id, model_rv_id, model_sig_id = six_vals[0], six_vals[2], six_vals[3]
        require(
            original_ids.get("callback_status") == "failed",
            f"{item_id}: callback_status must be 'failed', got {original_ids.get('callback_status')!r}",
        )
        require(
            original_ids.get("callback_receipt_status") == "accepted",
            f"{item_id}: callback_receipt_status must be 'accepted' (reject quarantined), got {original_ids.get('callback_receipt_status')!r}",
        )
        require(
            original_ids.get("callback_audit_reason") == "provider_verification_failed",
            f"{item_id}: callback_audit_reason must be 'provider_verification_failed', got {original_ids.get('callback_audit_reason')!r}",
        )
        pub_count = original_ids.get("publications_for_version")
        require(
            type(pub_count) is int and pub_count == 0,
            f"{item_id}: publications_for_version must be integer 0, got {pub_count!r}",
        )
        require(_is_positive_int(original_ids.get("version")), f"{item_id}: version must be positive int")
        ver_num = original_ids.get("version_number")
        require(_is_positive_int(ver_num), f"{item_id}: version_number must be positive int")
        ctrl_assert = _find_assertion(assertions, "signed_control_visible")
        require(
            ctrl_assert is not None
            and f" 報告版本 {model_rv_id} 簽署 {model_sig_id} " in str(ctrl_assert.get("actual") or "")
            and rv_id not in str(ctrl_assert.get("actual") or ""),
            f"{item_id}: signed_control_visible assertion must confirm control {model_rv_id} / {model_sig_id}",
        )
    elif item_id == "UC-12.entry":
        cond = _find_assertion(assertions, "s01_cohort_conditions_unchanged_after_roundtrip")
        c_actual = cond.get("actual") if isinstance(cond, dict) else None
        require(
            isinstance(c_actual, dict)
            and c_actual.get("diffs") == []
            and c_actual.get("after") == original_ids.get("after_cohorts"),
            f"{item_id}: s01_cohort_conditions_unchanged_after_roundtrip must have empty diffs matching after_cohorts",
        )
    elif item_id == "UC-12.normal":
        require(original_ids.get("source") == "S01", f"{item_id}: source must be 'S01'")
        rule_num = original_ids.get("rule_number")
        require(_is_positive_int(rule_num), f"{item_id}: rule_number must be positive int")
        rule_ver = _check_non_empty_str(original_ids.get("rule_version"), f"{item_id}.original_ids.rule_version")
        require(
            rule_ver == f"v{rule_num}",
            f"{item_id}: rule_version must equal 'v{rule_num}', got {rule_ver!r}",
        )
        require(_is_positive_int(original_ids.get("cohorts_count")), f"{item_id}: cohorts_count must be positive int")
        require(
            type(original_ids.get("comparisons_count")) is int and original_ids["comparisons_count"] >= 0,
            f"{item_id}: comparisons_count must be a non-negative int",
        )
        require(
            _is_positive_int(original_ids.get("mature_cohorts_count")),
            f"{item_id}: mature_cohorts_count must be >= 1, got {original_ids.get('mature_cohorts_count')!r}",
        )
        mature_denom = original_ids.get("mature_denominator")
        require(
            _is_positive_int(mature_denom),
            f"{item_id}: mature_denominator must be >= 1, got {mature_denom!r}",
        )
        obs_days = original_ids.get("observation_window_days")
        require(
            _is_positive_int(obs_days),
            f"{item_id}: observation_window_days must be >= 1, got {obs_days!r}",
        )
        denom_assert = _find_assertion(assertions, "s01_mature_denominator_visible_after_roundtrip")
        require(denom_assert is not None, f"{item_id}: missing passing assertion s01_mature_denominator_visible_after_roundtrip")
        sample = original_ids.get("mature_sample")
        assigned = original_ids.get("mature_assigned")
        immature = original_ids.get("mature_immature")
        min_sample = original_ids.get("minimum_sample")
        opp_ids = original_ids.get("mature_opportunity_ids")
        require(
            _is_positive_int(sample) and sample == mature_denom,
            f"{item_id}: mature_sample ({sample!r}) must equal mature_denominator ({mature_denom!r})",
        )
        require(
            _is_positive_int(assigned) and type(immature) is int and immature >= 0 and assigned == sample + immature,
            f"{item_id}: mature_assigned ({assigned!r}) must equal mature_sample + mature_immature",
        )
        require(
            _is_positive_int(min_sample),
            f"{item_id}: minimum_sample must be positive int, got {min_sample!r}",
        )
        require(
            _is_unique_uuid_list(opp_ids, assigned),
            f"{item_id}: mature_opportunity_ids must contain {assigned} unique UUIDs",
        )
        expected_denom = {"sample": sample, "denominator": mature_denom}
        require(
            denom_assert.get("expected") == expected_denom and _same_json_types(denom_assert.get("expected"), expected_denom),
            f"{item_id}: s01_mature_denominator_visible_after_roundtrip expected mismatch: {denom_assert.get('expected')!r}",
        )
        d_act = denom_assert.get("actual")
        require(
            original_ids["mature_cohorts_count"] <= original_ids["cohorts_count"]
            and isinstance(d_act, dict)
            and d_act.get("sample") == sample
            and d_act.get("denominator") == mature_denom,
            f"{item_id}: mature sample and denominator must match the visible cohort, got {d_act!r}",
        )
        cell = SAMPLE_CELL_RE.fullmatch(str(d_act.get("cell")))
        expects_insufficient = sample < min_sample
        suffix_ok = cell is not None and (
            (cell[3] is not None and int(cell[3]) == min_sample) if expects_insufficient else cell[3] is None
        )
        require(
            cell is not None
            and [int(cell[1]), int(cell[2])] == [sample, mature_denom]
            and suffix_ok,
            f"{item_id}: cohort cell must read exactly {sample}／{mature_denom} (min_sample={min_sample}), got {d_act.get('cell')!r}",
        )
        rw_assert = _find_assertion(assertions, "s01_rule_and_window_visible_after_roundtrip")
        require(rw_assert is not None, f"{item_id}: missing passing assertion s01_rule_and_window_visible_after_roundtrip")
        expected_rw = {"rule_version": rule_ver, "observation_window_days": obs_days}
        require(
            rw_assert.get("expected") == expected_rw and _same_json_types(rw_assert.get("expected"), expected_rw),
            f"{item_id}: s01_rule_and_window_visible_after_roundtrip expected mismatch: {rw_assert.get('expected')!r}",
        )
        cohort = original_ids.get("mature_cohort")
        require(
            isinstance(cohort, dict)
            and all(isinstance(cohort.get(key), str) and cohort[key] for key in ("offer", "month", "segment", "campaign"))
            and rw_assert.get("actual") == {
                "rule_version": rule_ver,
                "observation_window_days": obs_days,
                "heading": f"{cohort['offer']}・{rule_ver}・{cohort['month']}",
                "meta": f"{cohort['segment']}／{cohort['campaign']}・{obs_days} 天觀察期",
            },
            f"{item_id}: mature_cohort {cohort!r} must match the visible cohort, got {rw_assert.get('actual')!r}",
        )


UC03_HANDOFF_REASON = "已於 F03 核對當前無匹配及零候選。尚未由同一會員在 F10 實際驗證全拒時不得申辦。"
UC03_EXTRA_SHOT = "UC-03.exception-historical-no-match.png"
UC03_REQUIRED_CHECKS = [
    "matching_get_200",
    "single_cross_border_excluded",
    "historical_no_match_get_200",
    "historical_no_match_state_in_dom",
    "historical_no_match_reason_visible",
    "current_assessment_get_200",
    "current_assessment_owner",
    "current_no_match_get_200",
    "current_no_match_verified",
]


def _validate_uc03_handoff(item: dict[str, object]) -> None:
    """A not_run UC-03.exception claims F03 readbacks, so it must carry those readbacks and their IDs."""
    ids, item_id = item["original_ids"], "UC-03.exception"
    require(item["not_run_reason"] == UC03_HANDOFF_REASON, f"{item_id}: unknown handoff reason {item['not_run_reason']!r}")
    standard, denied = ids.get("customer_id"), ids.get("no_match_customer_id")
    for key in ("customer_id", "assessment_ref", "no_match_customer_id", "no_match_application_id", "no_match_assessment_ref"):
        require(_is_uuid(ids.get(key)), f"{item_id}: missing original ID {key}")
    reason_label = ids.get("historical_no_match_reason_label")
    require(
        standard != denied
        and ids["assessment_ref"] != ids["no_match_assessment_ref"]
        and all(_is_positive_int(ids.get(key)) for key in (
            "current_evaluation_version", "historical_no_match_evaluation_version", "no_match_evaluation_version"))
        and ids["historical_no_match_evaluation_version"] < ids["current_evaluation_version"]
        and ids.get("current_no_match_state") == "no_match"
        and all(type(ids.get(key)) is int and ids[key] == 0 for key in (
            "historical_no_match_candidates_count", "historical_no_match_dom_rows", "current_no_match_dom_rows"))
        and isinstance(ids.get("rule_version"), str) and ids["rule_version"].strip() != ""
        and isinstance(reason_label, str) and reason_label.strip() != "",
        f"{item_id}: current and historical no-match readbacks are incomplete: {ids!r}",
    )
    require(
        item["roles_used"] == ["suitability-reviewer"],
        f"{item_id}: roles_used must be ['suitability-reviewer'], got {item['roles_used']!r}",
    )
    shots = item["screenshots"]
    extras = shots.get("extra") or []
    require(
        shots.get("before") is not None
        and shots.get("after") is not None
        and any(isinstance(e, dict) and e.get("file") == UC03_EXTRA_SHOT for e in extras),
        f"{item_id}: handoff requires before, after and {UC03_EXTRA_SHOT} screenshots",
    )
    require(
        [(s["type"], s["target"], s.get("detail")) for s in item["ui_interactions"]] == [
            ("fill", "客戶 ID", standard),
            ("click", "查詢", None),
            ("click", "歷次評估 無匹配", None),
            ("click", "回目前版本", None),
            ("fill", "客戶 ID (no_match)", denied),
            ("click", "查詢 (no_match)", None),
        ],
        f"{item_id}: handoff is missing the F03 lookups",
    )
    require(
        all(r["status"] == 200 for r in item["http_responses"]),
        f"{item_id}: all F03 HTTP responses including metrics must be 200",
    )
    matching = "/api/v1/customers/{}/portfolio-matching"
    require(
        [(r["method"], r["path"], r["status"]) for r in item["http_responses"]
         if r["path"] != "/api/v1/portfolio-matching/metrics"] == [
            ("GET", f"/api/v1/suitability-assessments/{ids['assessment_ref']}", 200),
            ("GET", matching.format(standard), 200),
            ("GET", matching.format(standard), 200),
            ("GET", f"/api/v1/suitability-assessments/{ids['no_match_assessment_ref']}", 200),
            ("GET", matching.format(denied), 200),
        ],
        f"{item_id}: handoff is missing the F03 reads",
    )
    rows = item["assertions"]
    seen = {a["check"]: a["actual"] for a in rows if a["passed"] is True}
    require(
        [a["check"] for a in rows] == UC03_REQUIRED_CHECKS
        and len(seen) == len(UC03_REQUIRED_CHECKS)
        and all(type(seen.get(key)) is int and seen[key] == 200 for key in UC03_REQUIRED_CHECKS if key.endswith("_get_200"))
        and str(seen.get("single_cross_border_excluded")).endswith("已排除 · 市場受限制 —")
        and seen.get("historical_no_match_state_in_dom") == "無匹配"
        and isinstance(seen.get("historical_no_match_reason_visible"), str)
        and seen.get("historical_no_match_reason_visible") == reason_label
        and seen.get("current_assessment_owner") is True
        and seen.get("current_no_match_verified") == [],
        f"{item_id}: handoff is missing the F03 screen readbacks",
    )
    _validate_dev10_readbacks(item)


def _validate_item(
    item: object,
    expected_ids: set[str],
    images: dict[str, str],
    folder: Path | None,
    published_710: bool = False,
) -> tuple[str, str]:
    require(isinstance(item, dict), "item must be an object")
    item_id = _check_non_empty_str(item.get("id"), "item.id")
    require(item_id in expected_ids, f"unexpected item id: {item_id}")
    status = item.get("status")
    require(status in VALID_STATUSES, f"invalid item status for {item_id}: {status!r}")

    for field in ("frame", "role", "action", "expected", "start_ref"):
        _check_non_empty_str(item.get(field), f"{item_id}.{field}")
    matrix = _load_manual_matrix()
    matrix_entry = matrix.get(item_id)
    require(isinstance(matrix_entry, dict), f"{item_id}: missing entry in manual_matrix.json")
    for field in ("frame", "role", "action", "expected", "start_ref"):
        require(
            item[field] == matrix_entry[field],
            f"{item_id}: {field} does not match manual_matrix.json",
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
        _check_non_empty_str(check.get("check"), f"{item_id}.assertions[{idx}].check")
        require(isinstance(check.get("passed"), bool), f"{item_id}.assertions[{idx}].passed must be bool")
        require("expected" in check and "actual" in check, f"{item_id}.assertions[{idx}] missing expected/actual")

    http_responses = item.get("http_responses")
    require(isinstance(http_responses, list), f"{item_id}.http_responses must be a list")
    for idx, resp in enumerate(http_responses):
        require(isinstance(resp, dict), f"{item_id}.http_responses[{idx}] must be an object")
        _check_non_empty_str(resp.get("method"), f"{item_id}.http_responses[{idx}].method")
        path = _check_non_empty_str(resp.get("path"), f"{item_id}.http_responses[{idx}].path")
        require("?" not in path and "#" not in path, f"{item_id}.http_responses[{idx}].path must omit query/fragment")
        require(type(resp.get("status")) is int and 100 <= resp["status"] <= 599,
                f"{item_id}.http_responses[{idx}].status invalid")
        if "expected" in resp:
            require(isinstance(resp["expected"], bool), f"{item_id}.http_responses[{idx}].expected must be bool")
        if "if_match" in resp:
            require(
                resp["if_match"] is None or isinstance(resp["if_match"], str),
                f"{item_id}.http_responses[{idx}].if_match must be str or null",
            )
        if not published_710:
            contract_error = write_contract_error(resp)
            require(contract_error is None, f"{item_id}: {contract_error}")

    original_ids = item.get("original_ids")
    require(isinstance(original_ids, dict), f"{item_id}.original_ids must be an object")

    screenshots = item.get("screenshots")
    require(isinstance(screenshots, dict), f"{item_id}.screenshots must be an object")
    for slot in ("before", "after", "failure"):
        if screenshots.get(slot) is not None:
            _check_screenshot_ref(screenshots[slot], f"{item_id}.screenshots.{slot}", images, folder)
    extras = screenshots.get("extra", [])
    require(isinstance(extras, list), f"{item_id}.screenshots.extra must be a list")
    for idx, extra in enumerate(extras):
        _check_screenshot_ref(extra, f"{item_id}.screenshots.extra[{idx}]", images, folder)

    roles_used = item.get("roles_used")
    require(
        isinstance(roles_used, list) and all(isinstance(r, str) and r.strip() for r in roles_used),
        f"{item_id}.roles_used must be list of non-empty strings",
    )

    if status == "passed":
        require(len(ui_interactions) >= 1, f"{item_id}: passed item requires real UI interaction")
        require(len(assertions) >= 1, f"{item_id}: passed item requires at least one assertion")
        require(all(a["passed"] is True for a in assertions), f"{item_id}: passed item has failing assertion")
        for check in assertions:
            _check_status_assertion(item_id, check)
        require(
            item.get("missing_prerequisites") == [] and item.get("not_run_reason") is None
            and item.get("first_failure_assertion") is None and item.get("defect_classification") is None
            and screenshots.get("failure") is None,
            f"{item_id}: passed item retains skip or failure evidence",
        )
        server_5xx = [r for r in http_responses if r["status"] >= 500]
        require(not server_5xx, f"{item_id}: passed item has 5xx HTTP response: {server_5xx[:1]!r}")
        require(len(http_responses) >= 1, f"{item_id}: passed item requires observed HTTP status")
        unexpected_4xx = [
            r for r in http_responses
            if 400 <= r["status"] < 500 and r.get("expected") is not True
        ]
        require(
            not unexpected_4xx,
            f"{item_id}: passed item has unexpected 4xx HTTP response: "
            f"{unexpected_4xx[0]['method']} {unexpected_4xx[0]['path']} -> {unexpected_4xx[0]['status']}"
            if unexpected_4xx else "",
        )
        require(len(original_ids) >= 1, f"{item_id}: passed item requires original_ids")
        require(
            _has_original_version(original_ids),
            f"{item_id}: passed item original_ids requires a non-empty original version (version / *_version / *_version_number)",
        )
        _validate_dev10_passed_causal_fields(item_id, original_ids, item, published_710)
        require(len(roles_used) >= 1, f"{item_id}: passed item requires roles_used")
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
        if defect_class == "product":
            _check_non_empty_str(item.get("product_card"), f"{item_id}.product_card")
    elif status == "not_run":
        _check_non_empty_str(item.get("not_run_reason"), f"{item_id}.not_run_reason")
        missing = item.get("missing_prerequisites")
        require(
            isinstance(missing, list) and len(missing) >= 1 and all(isinstance(m, str) and m.strip() for m in missing),
            f"{item_id}.missing_prerequisites must be a non-empty list of strings",
        )
        if item_id == "UC-03.exception" and not published_710:
            _validate_uc03_handoff(item)

    return item_id, status


# Passed DEV-10 items and the items that read the same records on their own page visits.
DEV10_CONTROLS = {
    "UC-01.recovered": ("UC-01.entry",),
    "UC-02.recovered": ("UC-02.exception", "UC-02.normal"),
    "UC-04.exception": ("UC-04.normal",),
    "UC-07.return": ("UC-07.entry", "UC-07.normal"),
    "UC-12.normal": ("UC-12.entry", "UC-12.exception"),
}


def _validate_dev10_controls(items: list[dict[str, object]]) -> None:
    """Match passed DEV-10 values with the same values read independently by a control item."""
    by_id = {row["id"]: row for row in items}
    for item_id, control_ids in DEV10_CONTROLS.items():
        controls = [by_id[c] for c in control_ids if c in by_id]
        if by_id.get(item_id, {}).get("status") != "passed" or len(controls) != len(control_ids):
            continue  # Partial scopes and prerequisites are accounted for separately.
        for control in controls:
            require(
                control["status"] == "passed",
                f"{item_id}: cannot pass while control {control['id']} is {control['status']!r}",
            )
        ids = by_id[item_id]["original_ids"]
        seen = [control["original_ids"] for control in controls]

        def require_same(key: str, expected: object) -> None:
            require(
                expected is not None and type(ids.get(key)) is type(expected) and ids[key] == expected,
                f"{item_id}: {key} {ids.get(key)!r} does not match {', '.join(control_ids)} ({expected!r})",
            )

        if item_id == "UC-01.recovered":
            for key in ("registration_id", "customer_id", "answers_version", "answer_sha256", "event_version"):
                require_same(key, seen[0].get(key))
            header = _find_assertion(controls[0]["assertions"], "state_and_version_visible")
            require(
                header is not None and header.get("actual") == f"附件無法讀取 · 來源版次 {ids['event_version']}",
                f"{item_id}: replayed receipt state and version do not match the UC-01.entry screen",
            )
        elif item_id == "UC-02.recovered":
            require_same("catalog_id_v1", seen[0].get("catalog_id"))
            require_same("catalog_id_v2", seen[1].get("catalog_id"))
        elif item_id == "UC-04.exception":
            for key in ("application_id", "contract_id"):
                require(
                    seen[0].get(key) is not None and ids[key] != seen[0][key],
                    f"{item_id}: {key} must differ from the synchronised application in UC-04.normal",
                )
        elif item_id == "UC-07.return":
            require_same("model_report_version_id", seen[0].get("report_version_id"))
            require_same("model_report_version_id", seen[1].get("report_version_id"))
            require_same("model_signature_id", seen[0].get("signature_id"))
            require_same("model_signature_id", seen[1].get("signature_id"))
            for check, key in (("sign_content_hash_matches", "report_content_sha256"),
                               ("sign_bundle_hash_matches", "bundle_manifest_sha256")):
                shown = _find_assertion(controls[1]["assertions"], check)
                require(shown is not None and shown["actual"] == seen[0].get(key),
                        f"{item_id}: {check} in UC-07.normal is not the version UC-07.entry read")
            exc = by_id.get("UC-07.exception", {}).get("original_ids")
            if isinstance(exc, dict):
                require(
                    ids["model_report_version_id"] != exc.get("version_id")
                    and ids["model_signature_id"] != exc.get("signature_id"),
                    f"{item_id}: model control cannot be borrowed from UC-07.exception",
                )
        else:
            cards = seen[0].get("after_cohorts")
            require(isinstance(cards, list), f"{item_id}: UC-12.entry has no cohort cards")
            require_same("cohorts_count", len(cards))
            mature = {
                **ids["mature_cohort"],
                "ruleVersion": ids["rule_version"],
                "maturityDays": ids["observation_window_days"],
            }
            require(
                cards.count(mature) == 1,
                f"{item_id}: mature_cohort is not one of the UC-12.entry cohort cards",
            )
            # Each item reads the same synthetic cohort on its own page visit.
            key = _cohort_key({**ids["mature_cohort"], "rule_number": ids["rule_number"],
                               "maturity_days": ids["observation_window_days"]})
            cohorts = [
                [c for c in (r.get("response_body") or {}).get("cohorts") or [] if _cohort_key(c) == key]
                for row in (by_id[item_id], *controls) for r in row["http_responses"]
                if r["path"] == "/api/v1/crm/sources/S01/cohorts"
            ]
            require(
                len(cohorts) >= 6 and all(len(found) == 1 and found == cohorts[0] for found in cohorts),
                f"{item_id}: UC-12.entry and UC-12.exception read another sample for the same cohort",
            )


def validate_operations_data(
    ops: object,
    *,
    expected_ids: tuple[str, ...],
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    folder: Path | None = None,
    published_710: bool = False,
) -> dict[str, object]:
    require(isinstance(ops, dict), "operations.json must be an object")
    require(ops.get("schema") == SCHEMA, f"unexpected operations schema: {ops.get('schema')!r}")
    require(ops.get("product_sha") == product_sha, "operations product_sha mismatch")
    require(ops.get("tool_sha") == candidate_sha, "operations tool_sha mismatch")
    require(ops.get("uat_pr") == uat_pr, "operations uat_pr mismatch")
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
    for entry in items:
        item_id, status = _validate_item(entry, expected_set, images, folder, published_710)
        require(item_id not in seen, f"duplicate item id: {item_id}")
        seen[item_id] = status

    missing_ids = [item_id for item_id in expected_ids if item_id not in seen]
    require(not missing_ids, f"missing item ids: {missing_ids}")
    _validate_dev10_controls(items)

    counts = {
        "total": len(expected_ids),
        "passed": sum(1 for s in seen.values() if s == "passed"),
        "failed": sum(1 for s in seen.values() if s == "failed"),
        "not_run": sum(1 for s in seen.values() if s == "not_run"),
        "remaining_manual_matrix_not_run": TOTAL_MANUAL_MATRIX_ITEMS - len(expected_ids),
        "remaining_prototype_nav_not_run": TOTAL_PROTOTYPE_NAV_ITEMS,
    }
    return {
        "item_statuses": {item_id: seen[item_id] for item_id in expected_ids},
        "summary": counts,
        "images": images,
    }


def verify_bundle(
    folder: Path,
    receipt_sha256: str,
    *,
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    scope: str,
    allow_item_failures: bool = False,
    runner_sha: str | None = None,
    config: BatchConfig = DEV7_CONFIG,
) -> dict[str, object]:
    check_sha_binding(candidate_sha, product_sha, uat_pr)
    if runner_sha is not None:
        require(
            isinstance(runner_sha, str) and HEX40.fullmatch(runner_sha) is not None,
            f"invalid runner_sha format: {runner_sha!r}",
        )
        require(
            runner_sha not in (candidate_sha, product_sha, MATRIX_BASE),
            f"runner_sha must identify the independent runner commit: {runner_sha!r}",
        )
    require(scope in config.scopes, f"unknown scope: {scope}")
    require(HEX64.fullmatch(receipt_sha256) is not None, "invalid receipt sha256")
    require(folder.is_dir(), f"evidence folder not found: {folder}")

    receipt_raw = check_regular_file(folder / "operations-receipt.json", "operations-receipt.json")
    require(sha256_hex(receipt_raw) == receipt_sha256, "operations-receipt.json sha256 mismatch")
    receipt = decode_json(receipt_raw)
    require(isinstance(receipt, dict), "operations-receipt.json must be an object")

    expected_keys = {
        "schema",
        "uat_pr",
        "product_sha",
        "tool_sha",
        "runner_sha",
        "scope",
        "expected_ids",
        "matrix_sha256",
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
        "visual_review_required",
        "acceptance",
    }
    require(set(receipt) == expected_keys, "unexpected operations-receipt.json fields")
    require(receipt["schema"] == SCHEMA, f"wrong receipt schema: {receipt['schema']!r}")
    require(receipt["visual_review_required"] is True, "visual_review_required must be true")
    require(receipt["acceptance"] == "pending", "acceptance must remain pending")
    require(receipt["uat_pr"] == uat_pr and type(receipt["uat_pr"]) is int, "uat_pr mismatch")
    require(receipt["product_sha"] == product_sha, "receipt product_sha mismatch")
    require(receipt["tool_sha"] == candidate_sha, "receipt tool_sha mismatch")
    require(receipt["scope"] == scope, "receipt scope mismatch")
    receipt_runner_sha = receipt.get("runner_sha")
    if runner_sha is not None:
        require(
            isinstance(receipt_runner_sha, str) and HEX40.fullmatch(receipt_runner_sha) is not None,
            f"invalid receipt runner_sha: {receipt_runner_sha!r}",
        )
        require(
            receipt_runner_sha == runner_sha,
            f"receipt runner_sha mismatch: expected {runner_sha}, got {receipt_runner_sha}",
        )
    elif receipt_runner_sha is not None:
        require(
            isinstance(receipt_runner_sha, str) and HEX40.fullmatch(receipt_runner_sha) is not None,
            f"invalid receipt runner_sha: {receipt_runner_sha!r}",
        )

    expected_ids = config.scopes[scope]
    require(receipt["expected_ids"] == list(expected_ids), "receipt expected_ids mismatch")
    require(isinstance(receipt["matrix_sha256"], str) and HEX64.fullmatch(receipt["matrix_sha256"]),
            "invalid matrix_sha256")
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
        folder=folder,
        published_710=receipt_sha256 in PR710_RECEIPTS,
    )
    require(ops["origin"] == receipt["origin"], "origin mismatch between receipt and operations")
    require(ops["records_sha256"] == receipt["records_sha256"], "records_sha256 mismatch")
    require(ops["edge"] == receipt["edge"], "edge mismatch between receipt and operations")
    if runner_sha is not None and ops.get("runner_sha") is not None:
        require(
            ops.get("runner_sha") == runner_sha,
            f"operations runner_sha mismatch: expected {runner_sha}, got {ops.get('runner_sha')!r}",
        )
    require(receipt["item_statuses"] == checked["item_statuses"], "receipt item_statuses mismatch")
    require(receipt["summary"] == checked["summary"], "receipt summary mismatch")

    expected_files = {"operations-receipt.json", "operations.json"} | set(checked["images"].keys())
    actual_files = {p.name for p in folder.iterdir()}
    require(actual_files == expected_files, f"unexpected or missing files: {sorted(actual_files ^ expected_files)}")

    summary = checked["summary"]
    require(isinstance(summary, dict), "internal summary error")
    if commands["browser"] != 0 and summary["failed"] == 0:
        raise ValueError("browser exited non-zero without recording a failed item")
    if not allow_item_failures and (summary["failed"] > 0 or commands["browser"] != 0):
        raise ValueError(f"bundle contains {summary['failed']} failed item(s)")

    return {
        "schema": SCHEMA,
        "scope": scope,
        **summary,
        "images_verified": len(checked["images"]),
        "visual_review_required": True,
        "acceptance": "pending",
    }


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
    runner_sha: str | None,
    config: BatchConfig = DEV7_CONFIG,
) -> int:
    check_sha_binding(candidate_sha, product_sha, uat_pr)
    require(scope in config.scopes, f"unknown scope: {scope}")
    output = output.resolve()
    tool_root = tool_root.resolve()
    runner_root = Path(__file__).resolve().parents[2]
    require(not output.exists(), f"output already exists: {output}")
    require(not output.is_relative_to(tool_root), "output must be outside tool checkout")
    require(not output.is_relative_to(runner_root), "output must be outside runner checkout")

    expected_ids = config.scopes[scope]
    output.mkdir(parents=True, exist_ok=False)
    receipt_path = output / "operations-receipt.json"
    commands: dict[str, int | None] = dict.fromkeys(SETUP_COMMANDS)
    report: dict[str, object] = {
        "schema": SCHEMA,
        "uat_pr": uat_pr,
        "product_sha": product_sha,
        "tool_sha": None,
        "runner_sha": runner_sha,
        "scope": scope,
        "expected_ids": list(expected_ids),
        "matrix_sha256": None,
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
            "remaining_manual_matrix_not_run": TOTAL_MANUAL_MATRIX_ITEMS - len(expected_ids),
            "remaining_prototype_nav_not_run": TOTAL_PROTOTYPE_NAV_ITEMS,
        },
        "item_statuses": dict.fromkeys(expected_ids, "not_run"),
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
        with tempfile.TemporaryDirectory(prefix="ux4-ops-") as work:
            repo = Path(work) / "product"
            repo.mkdir()

            report["stage"] = "node"
            node_ver = _run_capture_command("node", ("node", "--version"), repo, env, commands, read_stdout=True)
            assert node_ver is not None
            report["node"] = node_ver
            require(tuple(map(int, node_ver.removeprefix("v").split("."))) >= (22, 12, 0), "Node >=22.12.0 required")

            report["stage"] = "npm"
            _run_capture_command("npm", ("npm.cmd", "--version"), repo, env, commands)

            # Reuse pinned export logic via a shim report dictionary (never written to evidence/).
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
            fixture_stderr_path = Path(work) / "fixture-stderr.log"
            fixture_stderr_fh = fixture_stderr_path.open("wb")
            try:
                server = subprocess.Popen(
                    [
                        str(python_exe),
                        "-B",
                        "-c",
                        "import runpy, sys; runpy.run_path(sys.argv[1])['serve_operations_scenario']()",
                        str(Path(__file__).resolve()),
                    ],
                    cwd=repo,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=fixture_stderr_fh,
                )
            except Exception:
                fixture_stderr_fh.close()
                raise
            try:
                deadline = time.monotonic() + 600
                listener = repo / "listener.json"
                while not listener.exists():
                    if server.poll() is not None or time.monotonic() >= deadline:
                        fixture_stderr_fh.flush()
                        tail_lines: list[str] = []
                        try:
                            raw_err = fixture_stderr_path.read_text(encoding="utf-8", errors="replace")
                            tail_lines = [ln.strip() for ln in raw_err.splitlines() if ln.strip()][-10:]
                        except OSError:
                            tail_lines = []
                        detail = f": {' | '.join(tail_lines)}" if tail_lines else ""
                        raise ValueError(f"Workbench fixture failed or timed out{detail}")
                    time.sleep(0.2)
                origin = check_loopback(decode_json(listener.read_bytes()))
                report["origin"] = origin

                records_bytes = (repo / "records.json").read_bytes()
                records = decode_json(records_bytes)
                records_hash = sha256_hex(records_bytes)
                report["records_sha256"] = records_hash
                bound_guide = run_windows.bind_instructions(guide, records)
                write_json(repo / "instructions.json", bound_guide)

                ops_mjs = config.operations_mjs.resolve()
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
                    proc.communicate(timeout=1200)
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
                try:
                    if server.stdin is not None:
                        server.stdin.close()
                    try:
                        server.wait(timeout=15)
                    finally:
                        if server.poll() is None:
                            run_windows.stop_tree(server)
                        commands["fixture"] = server.returncode
                finally:
                    fixture_stderr_fh.close()
            require(commands["fixture"] == 0, f"fixture shutdown failed: {commands['fixture']}")
            require(commands["browser"] in (0, 1), f"browser exited unexpectedly: {commands['browser']}")
        report["stage"] = "closed"
    except Exception as exc:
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
                            folder=output,
                        )
                        report["item_statuses"] = checked["item_statuses"]
                        report["summary"] = checked["summary"]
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
                allow_item_failures=False,
                config=config,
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


def parse_readme_evidence_record(
    readme_text: str,
    *,
    config: BatchConfig = DEV7_CONFIG,
) -> dict[str, object]:
    tool_match = _extract_single_match(
        r"^\|\s*工具基準／PR #120 候選 `C`\s*\|\s*`([0-9a-fA-F]+)`",
        readme_text,
        "pinned tool SHA",
    )
    tool_sha = tool_match.group(1)
    require(
        tool_sha == EXPECTED_TOOL_SHA,
        f"README tool SHA mismatch: expected {EXPECTED_TOOL_SHA}, got {tool_sha}",
    )

    product_match = _extract_single_match(
        r"^\|\s*受測產品合併版 `M`\s*\|\s*`([0-9a-fA-F]+)`",
        readme_text,
        "pinned product SHA",
    )
    product_sha = product_match.group(1)
    require(
        product_sha == EXPECTED_PRODUCT_SHA,
        f"README product SHA mismatch: expected {EXPECTED_PRODUCT_SHA}, got {product_sha}",
    )

    commit_a_match = _extract_single_match(
        r"^\|\s*收證提交（Commit A）\s*\|\s*`([^`]+)`\s*\|$",
        readme_text,
        "Commit A SHA",
    )
    evidence_sha = commit_a_match.group(1)

    run_match = _extract_single_match(
        r"^\|\s*Run／attempt\s*\|\s*\[(\d+)\]\([^)]+\)／(\d+)\s*\|$",
        readme_text,
        "Run/attempt",
    )
    run_id = int(run_match.group(1))
    attempt = int(run_match.group(2))
    require(run_id > 0 and attempt > 0, "README run_id and attempt must be positive integers")

    receipt_match = _extract_single_match(
        r"^\|\s*主控台 Operations Receipt SHA-256\s*\|\s*`([0-9a-f]{64})`\s*\|$",
        readme_text,
        "receipt SHA-256",
    )
    receipt_sha256 = receipt_match.group(1)

    expected_ids = config.scopes[config.full_scope]
    summary_match = _extract_single_match(
        rf"^\|\s*{len(expected_ids)} 項結果統計\s*\|\s*\*\*`passed: (\d+)`、`failed: (\d+)`、`not_run: (\d+)`\*\*\s*\|$",
        readme_text,
        f"{len(expected_ids)}-item summary",
    )
    passed = int(summary_match.group(1))
    failed = int(summary_match.group(2))
    not_run = int(summary_match.group(3))
    require(
        passed + failed + not_run == len(expected_ids),
        f"README summary total mismatch: {passed}+{failed}+{not_run} != {len(expected_ids)}",
    )

    exit_match = _extract_single_match(
        r"^\|\s*`collect` 退出碼\s*\|\s*`([01])`（[^）]+）\s*\|$",
        readme_text,
        "collect exit code",
    )
    collect_exit_code = int(exit_match.group(1))
    expected_exit = 1 if failed > 0 else 0
    require(
        collect_exit_code == expected_exit,
        f"README collect exit code mismatch: failed={failed} requires exit {expected_exit}, got {collect_exit_code}",
    )

    row_pattern = re.compile(
        rf"^\|[ \t]*`({config.item_id_pattern})`[ \t]*\|[ \t]*`(passed|failed|not_run)`[ \t]*\|[^\r\n]*\|[ \t]*([^|\r\n]+?)[ \t]*\|$"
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
            require(
                card_match is not None and card_match.group(1).strip() != "",
                f"README failed item missing product card: {item_id}",
            )
            failed_items.append({"id": item_id, "product_card": card_match.group(1).strip()})

    expected_set = set(expected_ids)
    actual_set = set(item_statuses)
    require(
        actual_set == expected_set,
        f"README {len(expected_ids)}-item table mismatch: missing={sorted(expected_set - actual_set)}, extra={sorted(actual_set - expected_set)}",
    )
    table_passed = sum(1 for s in item_statuses.values() if s == "passed")
    table_failed = sum(1 for s in item_statuses.values() if s == "failed")
    table_not_run = sum(1 for s in item_statuses.values() if s == "not_run")
    require(
        (table_passed, table_failed, table_not_run) == (passed, failed, not_run),
        (
            f"README summary ({passed}/{failed}/{not_run}) disagrees with item table "
            f"({table_passed}/{table_failed}/{table_not_run})"
        ),
    )

    return {
        "evidence_sha": evidence_sha,
        "tool_sha": tool_sha,
        "product_sha": product_sha,
        "run_id": run_id,
        "attempt": attempt,
        "receipt_sha256": receipt_sha256,
        "collect_exit_code": collect_exit_code,
        "summary": {
            "total": len(expected_ids),
            "passed": passed,
            "failed": failed,
            "not_run": not_run,
            "remaining_manual_matrix_not_run": TOTAL_MANUAL_MATRIX_ITEMS - len(expected_ids),
            "remaining_prototype_nav_not_run": TOTAL_PROTOTYPE_NAV_ITEMS,
        },
        "failed_items": failed_items,
    }


def evaluate_readme_only_skip(
    repo_root: Path,
    *,
    head_sha: str,
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    scope: str | None = None,
    event_name: str = "pull_request",
    evidence_sha: str | None = None,
    expected_receipt_sha256: str | None = None,
    config: BatchConfig = DEV7_CONFIG,
) -> dict[str, object]:
    if scope is None:
        scope = config.full_scope
    readme_rel_path = config.readme_rel_path
    check_sha_binding(candidate_sha, product_sha, uat_pr)
    require(scope in config.scopes, f"unknown scope: {scope}")

    def _no_skip(
        reason: str,
        *,
        ev_sha: str | None = None,
        changed: list[str] | None = None,
        record: dict[str, object] | None = None,
    ) -> dict[str, object]:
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
    if scope != config.full_scope:
        return _no_skip(f"scope {scope!r} is not {config.full_scope}; never skip")
    if HEX40.fullmatch(head_sha) is None:
        return _no_skip(f"invalid head_sha format: {head_sha!r}")

    shallow_proc = _run_git(repo_root, "rev-parse", "--is-shallow-repository")
    if shallow_proc.returncode != 0 or shallow_proc.stdout.strip() != b"false":
        return _no_skip("repository is shallow; full PR head history required")

    current_head_proc = _run_git(repo_root, "rev-parse", "HEAD")
    if current_head_proc.returncode != 0:
        return _no_skip(f"failed to resolve HEAD: {current_head_proc.stderr.decode('utf-8', 'replace').strip()}")
    current_head = current_head_proc.stdout.decode("utf-8", "replace").strip()
    if current_head != head_sha:
        return _no_skip(f"checked-out HEAD {current_head} does not match head_sha {head_sha}")

    head_type_proc = _run_git(repo_root, "cat-file", "-t", head_sha)
    if head_type_proc.returncode != 0 or head_type_proc.stdout.strip() != b"commit":
        return _no_skip(f"head_sha is not a commit object: {head_sha}")

    if evidence_sha is not None and HEX40.fullmatch(evidence_sha) is None:
        return _no_skip(f"invalid evidence_sha format: {evidence_sha!r}", ev_sha=evidence_sha)

    show_proc = _run_git(repo_root, "show", f"{head_sha}:{readme_rel_path}")
    if show_proc.returncode != 0:
        return _no_skip(f"unable to read {readme_rel_path} at {head_sha}")
    try:
        readme_text = show_proc.stdout.decode("utf-8")
        record = parse_readme_evidence_record(readme_text, config=config)
    except (UnicodeDecodeError, ValueError) as exc:
        return _no_skip(f"invalid README evidence record: {exc}", ev_sha=evidence_sha)

    if expected_receipt_sha256 is not None:
        if HEX64.fullmatch(expected_receipt_sha256) is None or record["receipt_sha256"] != expected_receipt_sha256:
            return _no_skip(
                f"receipt SHA-256 mismatch: expected {expected_receipt_sha256}, got {record['receipt_sha256']}",
                ev_sha=evidence_sha if evidence_sha is not None else str(record["evidence_sha"]),
                record=record,
            )

    target_evidence_sha = evidence_sha if evidence_sha is not None else str(record["evidence_sha"])
    if HEX40.fullmatch(target_evidence_sha) is None:
        return _no_skip(
            f"invalid evidence_sha format: {target_evidence_sha!r}",
            ev_sha=target_evidence_sha,
            record=record,
        )
    if target_evidence_sha == head_sha:
        return _no_skip(
            "evidence_sha equals head_sha; must be strict ancestor",
            ev_sha=target_evidence_sha,
            record=record,
        )

    ev_type_proc = _run_git(repo_root, "cat-file", "-t", target_evidence_sha)
    if ev_type_proc.returncode != 0 or ev_type_proc.stdout.strip() != b"commit":
        return _no_skip(
            f"evidence_sha not found as commit: {target_evidence_sha}",
            ev_sha=target_evidence_sha,
            record=record,
        )

    anc_proc = _run_git(repo_root, "merge-base", "--is-ancestor", target_evidence_sha, head_sha)
    if anc_proc.returncode != 0:
        return _no_skip(
            f"evidence_sha {target_evidence_sha} is not an ancestor of head_sha {head_sha}",
            ev_sha=target_evidence_sha,
            record=record,
        )

    diff_proc = _run_git(repo_root, "diff", "--name-only", "--no-renames", "-z", target_evidence_sha, head_sha)
    if diff_proc.returncode != 0:
        return _no_skip(
            f"git diff failed between {target_evidence_sha} and {head_sha}",
            ev_sha=target_evidence_sha,
            record=record,
        )
    changed_files = [p for p in diff_proc.stdout.decode("utf-8").split("\x00") if p]
    allowed_readmes = {readme_rel_path, *config.sibling_readme_rel_paths}
    if not changed_files:
        return _no_skip(
            "no changed files between evidence_sha and head_sha",
            ev_sha=target_evidence_sha,
            changed=changed_files,
            record=record,
        )
    non_readme = [p for p in changed_files if p not in allowed_readmes]
    if non_readme:
        return _no_skip(
            f"non-README changes between evidence_sha and head_sha: {non_readme}",
            ev_sha=target_evidence_sha,
            changed=changed_files,
            record=record,
        )
    if readme_rel_path not in changed_files:
        return _no_skip(
            f"diff between evidence_sha and head_sha does not include {readme_rel_path}",
            ev_sha=target_evidence_sha,
            changed=changed_files,
            record=record,
        )

    parents_proc = _run_git(repo_root, "rev-list", "--parents", "-n", "1", head_sha)
    parent_tokens = parents_proc.stdout.decode("utf-8", "replace").strip().split()
    if (
        parents_proc.returncode != 0
        or len(parent_tokens) != 2
        or parent_tokens[0] != head_sha
        or parent_tokens[1] != target_evidence_sha
    ):
        return _no_skip(
            f"evidence_sha {target_evidence_sha} is not the direct parent of head_sha {head_sha} (parents={parent_tokens[1:]})",
            ev_sha=target_evidence_sha,
            changed=changed_files,
            record=record,
        )

    prev_own_proc = _run_git(repo_root, "show", f"{target_evidence_sha}:{readme_rel_path}")
    if prev_own_proc.returncode == 0:
        try:
            prev_own_record = _parse_triad_readme_record(readme_rel_path, prev_own_proc.stdout.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            prev_own_record = None
        if prev_own_record is not None and prev_own_record["receipt_sha256"] == record["receipt_sha256"]:
            return _no_skip(
                f"receipt SHA-256 in {readme_rel_path} is unchanged from direct parent {target_evidence_sha}",
                ev_sha=target_evidence_sha,
                changed=changed_files,
                record=record,
            )

    commit_a_proc = _run_git(repo_root, "diff-tree", "--no-commit-id", "--name-only", "-r", "--root", "-m", "-z", target_evidence_sha)
    commit_a_paths = [p for p in commit_a_proc.stdout.decode("utf-8", "replace").split("\x00") if p] if commit_a_proc.returncode == 0 else []
    required_triad = {p for p in changed_files if p in OPERATIONS_TRIAD_READMES}
    for affected in _affected_triad_readmes(commit_a_paths):
        if _run_git(repo_root, "cat-file", "-e", f"{head_sha}:{affected}").returncode == 0:
            required_triad.add(affected)
    missing_updates = sorted(p for p in required_triad if p not in changed_files)
    if missing_updates:
        return _no_skip(
            f"missing required batch README update(s) for {target_evidence_sha}: {missing_updates}",
            ev_sha=target_evidence_sha,
            changed=changed_files,
            record=record,
        )

    seen_receipts: dict[str, str] = {str(record["receipt_sha256"]): readme_rel_path}
    for sib in sorted(required_triad):
        if sib == readme_rel_path:
            continue
        sib_proc = _run_git(repo_root, "show", f"{head_sha}:{sib}")
        if sib_proc.returncode != 0:
            return _no_skip(
                f"unable to read sibling README {sib} at {head_sha}",
                ev_sha=target_evidence_sha,
                changed=changed_files,
                record=record,
            )
        try:
            sib_record = _parse_triad_readme_record(sib, sib_proc.stdout.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            return _no_skip(
                f"invalid sibling README evidence record ({sib}): {exc}",
                ev_sha=target_evidence_sha,
                changed=changed_files,
                record=record,
            )
        if str(sib_record["evidence_sha"]) != target_evidence_sha:
            return _no_skip(
                f"sibling README {sib} cites evidence_sha {sib_record['evidence_sha']}, expected {target_evidence_sha}",
                ev_sha=target_evidence_sha,
                changed=changed_files,
                record=record,
            )
        prev_sib_proc = _run_git(repo_root, "show", f"{target_evidence_sha}:{sib}")
        if prev_sib_proc.returncode == 0:
            try:
                prev_sib_record = _parse_triad_readme_record(sib, prev_sib_proc.stdout.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                prev_sib_record = None
            if prev_sib_record is not None and prev_sib_record["receipt_sha256"] == sib_record["receipt_sha256"]:
                return _no_skip(
                    f"receipt SHA-256 in {sib} is unchanged from direct parent {target_evidence_sha}",
                    ev_sha=target_evidence_sha,
                    changed=changed_files,
                    record=record,
                )
        sib_digest = str(sib_record["receipt_sha256"])
        if sib_digest in seen_receipts:
            return _no_skip(
                f"duplicate receipt SHA-256 across batches ({seen_receipts[sib_digest]} and {sib}): {sib_digest}",
                ev_sha=target_evidence_sha,
                changed=changed_files,
                record=record,
            )
        seen_receipts[sib_digest] = sib

    return {
        "skip": True,
        "reason": f"evidence_sha {target_evidence_sha} is the direct parent of head_sha {head_sha} and diff contains only allowed batch README(s): {changed_files}",
        "head_sha": head_sha,
        "evidence_sha": target_evidence_sha,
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
    config: BatchConfig = DEV7_CONFIG,
) -> str:
    record = decision["record"]
    require(isinstance(record, dict), "missing README evidence record for skip summary")
    summary = record["summary"]
    require(isinstance(summary, dict), "missing summary in README evidence record")
    failed_items = record["failed_items"]
    require(isinstance(failed_items, list), "missing failed_items in README evidence record")
    collect_exit = record["collect_exit_code"]
    status_label = "失敗／紅燈" if collect_exit != 0 else "無失敗項"

    changed_files = decision.get("changed_files") or [config.readme_rel_path]
    changed_desc = "、".join(f"`{p}`" for p in changed_files)
    lines = [
        f"### {config.task_id} operations on hosted Windows Edge ({scope}) — 已略過重複收證",
        "",
        "> **本次為略過重複收證（README-only 結果紀錄提交），略過不算通過。**",
        "",
        f"- PR head（Commit B）：`{decision['head_sha']}`",
        f"- 依據收證提交（Commit A）：`{decision['evidence_sha']}`",
        f"- 完整歷史核對：Commit A 為 PR head 祖先，且 `A..head` 差異僅含核准批次 README（必含 `{config.readme_rel_path}`）：{changed_desc}",
        f"- Commit A Run／attempt：`{record['run_id']}`／`{record['attempt']}`",
        f"- Commit A Operations Receipt SHA-256：`{record['receipt_sha256']}`",
        f"- Tool / PR 120 candidate C：`{candidate_sha}`",
        f"- Product M：`{product_sha}`",
        f"- UAT PR：#{uat_pr}",
        f"- Commit A 實際 `collect` 退出碼：`{collect_exit}`（**收證工作{status_label}**）",
        (
            f"- Commit A {summary['total']} 項統計：`passed: {summary['passed']}`、`failed: {summary['failed']}`、"
            f"`not_run: {summary['not_run']}`（其餘 `{summary['remaining_manual_matrix_not_run']}` 項人工矩陣與 "
            f"`{summary['remaining_prototype_nav_not_run']}` 項原型導覽仍為 `not_run`）"
        ),
    ]
    if failed_items:
        lines.append("- Commit A 失敗項目與對應原產品卡：")
        for item in failed_items:
            lines.append(f"  - `{item['id']}` — `{item['product_card']}`")
    lines.append("")
    return "\n".join(lines)


def _install_no_match_customer_persona(runtime) -> dict[str, str]:
    """Attach a deterministic test-only customer identity for creating a real M03 not_suitable assessment."""
    from uuid import UUID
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


def _create_real_no_match_customer(seeder, *, label_prefix: str = "dev10-no-match") -> dict[str, object]:
    """Create a real customer with an actual M03 not_suitable SuitabilityAssessment (no monkeypatch)."""
    from datetime import timedelta
    from uuid import uuid4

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
            "合成無匹配客戶",
            f"{label_prefix}@example.invalid",
            "+886900000399",
        ),
    )
    nm_cid = seeder.call(
        "cms-operator",
        "POST",
        "/customers",
        {
            "external_system": "legendflow",
            "verified_identity_proof_ref": nm_proof.asset_id,
            "display_name": "合成無匹配客戶",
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
    require(nm_assess.get("id") == nm_assess_id, "no-match suitability assessment readback mismatch")
    nm_view = seeder.call("suitability-reviewer", "GET", f"/customers/{nm_cid}/portfolio-matching").body
    require(
        nm_view.get("state") == "no_match"
        and (nm_view.get("candidates") or []) == []
        and nm_view.get("assessment_ref") == nm_assess_id,
        f"no-match customer unexpected matching view: {nm_view}",
    )
    return {
        "customer_id": nm_cid,
        "application_id": nm_app,
        "assessment_id": nm_assess_id,
        "assessment_ref": nm_assess_id,
        "state": nm_view.get("state"),
        "reason": nm_view.get("reason"),
        "candidates_count": 0,
        "evaluation_version": nm_view.get("evaluation_version"),
        "rule_version": nm_view.get("rule_version"),
        "version": nm_view.get("version"),
    }


def prepare_dev10_operations_fixture(
    seeder,
    records: dict[str, object],
    *,
    delayed_contract: str,
    delayed_app: str,
    captured_reg_v2: dict[str, object] | None = None,
) -> dict[str, object]:
    """Seed isolated DEV-10 synthetic events and prerequisites on the test host only.

    Invoked strictly after ``manual_scenarios.extend`` so every existing ``records``
    key and baseline UC-01..UC-14 scenario remains untouched. Never modifies product
    code, frozen evidence, or real external services.
    """
    from dataclasses import replace
    from uuid import uuid4
    from unittest.mock import patch

    from longhao_platform import synthetic_seed as seed
    from qa import test_ux_v4_catalog as catalog_qa
    from qa import test_ux_v4_crm as crm_qa
    from qa import test_ux_v4_profile as profile_qa
    from qa import test_ux_v4_subscriptions as sub_qa
    from copy import deepcopy
    from qa.test_ux_v4_decision import CASES, action as decision_action, identity, post_event
    from qa.test_ux_v4_research import publish_decision

    client = seeder.client
    runtime = client.app.state.runtime
    require(
        runtime.config.environment == "test" and runtime.config.synthetic_providers,
        "DEV-10 operations fixture requires synthetic test environment",
    )
    world = seeder.world
    dev10: dict[str, object] = {}

    # 1. UC-01.recovered — Replay reg[0] v2 submitted registration event via real webhook endpoint.
    reg_list = records.get("registration")
    require(isinstance(reg_list, list) and len(reg_list) >= 1, "missing registration[0] prerequisite")
    reg0 = reg_list[0]
    reg_id = reg0["registration"]
    before_customer = reg0["customer"]
    before_receipt = seeder.call("cms-operator", "GET", f"/legendflow/registrations/{reg_id}").body
    customers_before = seeder.call("cms-operator", "GET", "/customers").body["items"]
    count_before = sum(1 for row in customers_before if row["id"] == before_customer)
    # Reconstruct exact v2 submitted registration event from captured webhook payload
    # (or fallback with a fresh verified identity proof if invoked directly without spy).
    # Schema: modules/customer_identity_application/service.py:853-896 & domain.py:368-389
    replay_event_id = dev10_event_id("uc01-replay", reg_id, before_receipt["event_version"])
    if captured_reg_v2 is not None:
        replay_payload = dict(captured_reg_v2)
        replay_payload["event_id"] = replay_event_id
    else:
        from datetime import timedelta as _td
        from modules.customer_identity_application.ports import VerifiedIdentity as _VI

        fresh_proof = seeder.asset("dev10 uc01 replay identity proof")
        seeder.service("M01", "identity_provider").register(
            fresh_proof.asset_id,
            _VI(
                "legendflow",
                "uat-registration-0",
                "https://legendflow.example.invalid",
                "longhao-ops",
                seeder.now,
                seeder.now + _td(days=30),
                "aal2",
                "uat-registration-0",
                "uat-duplicate@synthetic.invalid",
                "+886900000901",
            ),
        )
        raw_attachments = []
        for att in before_receipt.get("attachments") or []:
            if isinstance(att, dict) and att.get("asset_id") and att.get("sha256"):
                raw_attachments.append({
                    "asset_id": att["asset_id"],
                    "kind": att.get("kind", "supplementary"),
                    "sha256": att["sha256"],
                    "readable": bool(att.get("readable", False)),
                })
        replay_payload = {
            "event_id": replay_event_id,
            "registration_id": reg_id,
            "verified_identity_proof_ref": fresh_proof.asset_id,
            "event_version": before_receipt["event_version"],
            "submission_state": before_receipt["submission_state"],
            "occurred_at": before_receipt["occurred_at"],
            "customer_id": before_customer,
            "answers_version": before_receipt["answers_version"],
            "answer_snapshot_asset_id": before_receipt["answer_snapshot_asset_id"],
            "answer_sha256": before_receipt["answer_sha256"],
            "attachments": raw_attachments,
        }
    replay_resp = seeder.call(
        "legendflow-adapter",
        "POST",
        "/webhooks/legendflow/registrations",
        replay_payload,
        expect=(200, 202),
    )
    after_receipt = seeder.call("cms-operator", "GET", f"/legendflow/registrations/{reg_id}").body
    customers_after = seeder.call("cms-operator", "GET", "/customers").body["items"]
    count_after = sum(1 for row in customers_after if row["id"] == before_customer)
    require(after_receipt["customer_id"] == before_customer, "UC-01 replay changed customer_id")
    require(
        after_receipt["answers_version"] == before_receipt["answers_version"]
        and after_receipt["answer_sha256"] == before_receipt["answer_sha256"],
        "UC-01 replay mutated original answers",
    )
    require(count_before == 1 and count_after == 1, "UC-01 replay duplicated customer row")
    replay_body = replay_resp.body if isinstance(replay_resp.body, dict) else {}
    require(
        replay_body.get("id") == reg_id
        and replay_body.get("customer_id") == before_customer
        and replay_body.get("event_version") == before_receipt["event_version"]
        and replay_body.get("answers_version") == before_receipt["answers_version"]
        and replay_body.get("answer_sha256") == before_receipt["answer_sha256"]
        and replay_body.get("state") == before_receipt["state"],
        f"UC-01 replay did not preserve exact registration state/version: {replay_body!r}",
    )
    replay_outcome = replay_body.get("state") or replay_body.get("status")
    require(
        isinstance(replay_outcome, str)
        and replay_outcome.strip() != ""
        and replay_outcome.lower() not in ("quarantined", "rejected", "failed"),
        f"UC-01 replay rejected/quarantined: {replay_body!r}",
    )
    dev10["uc01_replay"] = {
        "registration_id": reg_id,
        "customer_id": before_customer,
        "before_customer_id": before_customer,
        "after_customer_id": after_receipt["customer_id"],
        "replay_event_id": replay_payload["event_id"],
        "replay_status": replay_resp.status,
        "replay_outcome": replay_outcome,
        "answers_version": after_receipt["answers_version"],
        "answer_sha256": after_receipt["answer_sha256"],
        "event_version": after_receipt["event_version"],
        "customer_count": count_after,
        # The event as sent and the receipt it returned.
        "exchange": {
            "request": {key: replay_payload[key] for key in (
                "event_id", "registration_id", "customer_id", "event_version", "answers_version", "answer_sha256")},
            "status": replay_resp.status,
            "response": {key: replay_body[key] for key in (
                "id", "state", "customer_id", "event_version", "answers_version", "answer_sha256")},
        },
    }

    # 2. UC-02.recovered — Seed a dedicated DEV-10 lineage (pantheon-model-portfolio-dev10)
    # so UC-02.entry..return on pantheon-model-portfolio-001 remain untouched:
    # approve v3 (prior approved visible to member-a), then ingest v4 (pending_product)
    # so browser UI approves v4 -> pauses v4 -> verifies member-a sees neither v4 nor v3.
    v3_payload = catalog_qa.catalog_snapshot(
        str(uuid4()), source_version=3, label="平衡模型（DEV-10 舊版）", verified=True
    )
    v3_payload["portfolio"]["external_id"] = DEV10_PORTFOLIO_REF
    v3_resp = catalog_qa.ingest(client, v3_payload, "catalog-dev10-prior-v3")
    require(v3_resp.status_code in (200, 201, 202), f"catalog dev10 v3 ingest failed: {v3_resp.status_code}")
    v3_row = v3_resp.json()
    for step_ver, step_actor, step_action in (
        (1, "product-operator", "product_verified"),
        (2, "research-supervisor", "research_verified"),
        (3, "compliance-reviewer", "compliance_approved"),
    ):
        rev = catalog_qa.review(
            client, v3_row["id"], step_ver, step_actor, step_action, f"dev10-v3-{step_action}"
        )
        require(rev.status_code == 200, f"catalog dev10 v3 {step_action} failed: {rev.status_code}")
    member_before = seeder.call("member-a", "GET", "/member/catalog/portfolios", expect=(200,)).body["items"]
    member_before_lineage = [
        item for item in member_before if item.get("portfolio_ref") == DEV10_PORTFOLIO_REF
    ]
    require(
        len(member_before_lineage) == 1
        and member_before_lineage[0].get("id") == v3_row["id"]
        and member_before_lineage[0].get("listing_version") == 3,
        f"UC-02.recovered prior v3 not visible to member-a: {member_before_lineage!r}",
    )

    v4_payload = catalog_qa.catalog_snapshot(
        str(uuid4()), source_version=4, label="平衡模型（DEV-10 新版）", verified=True
    )
    v4_payload["portfolio"]["external_id"] = DEV10_PORTFOLIO_REF
    v4_resp = catalog_qa.ingest(client, v4_payload, "catalog-dev10-candidate-v4")
    require(v4_resp.status_code in (200, 201, 202), f"catalog dev10 v4 ingest failed: {v4_resp.status_code}")
    v4_row = v4_resp.json()
    dev10["uc02_v3"] = {
        "id": v4_row["id"],
        "portfolio_ref": DEV10_PORTFOLIO_REF,
        "snapshot_version": v4_row["snapshot_version"],
        "listing_state": v4_row["listing_state"],
        "version": v4_row["version"],
        "source_snapshot_sha256": v4_row.get("source_snapshot_sha256"),
        "prior_approved_id": v3_row["id"],
        "prior_approved_snapshot_version": v3_row["snapshot_version"],
        "member_visible_before_approve": [item["id"] for item in member_before_lineage],
    }

    # 3. UC-03.exception — Dedicated real customer with an actual M03 not_suitable assessment (no monkeypatch).
    from datetime import datetime, timedelta, timezone

    nm_real = _create_real_no_match_customer(seeder, label_prefix="dev10-uc03-nm")
    dev10["uc03_no_match"] = {
        "customer_id": nm_real["customer_id"],
        "application_id": nm_real["application_id"],
        "assessment_ref": nm_real["assessment_ref"],
        "state": nm_real["state"],
        "reason": nm_real["reason"],
        "candidates_count": nm_real["candidates_count"],
        "evaluation_version": nm_real["evaluation_version"],
        "rule_version": nm_real["rule_version"],
        "f10_member_persona_available": False,
        "f10_handoff_reason": (
            "SyntheticAuthenticator has only member-a (eligible upgrade) and member-b (private workspace/F12/X2); "
            "no dedicated third member persona exists for F10 checkout block verification."
        ),
    }

    # 4. UC-04.exception — Delayed LegendFlow subscription receipt (state=unknown, receipt=None).
    # Call real HTTP selection/application/sign/accept/pay directly (do NOT call prepare_catalog).
    std_info = records["standard"]
    leg_sub = seeder.service("M02", "legendflow_subscriptions")
    orig_mode = leg_sub.mode
    require(delayed_app != records["upgrade"]["application_id"], "UC-04 delayed case must be independent")
    try:
        leg_sub.mode = "unknown"
        sub_qa.pay(seeder, std_info["customer_id"], delayed_contract, delayed_app, "2400.00")
        delayed_prog = seeder.call("member-a", "GET", f"{sub_qa.APPLICATIONS}/{delayed_app}").body
        require(
            delayed_prog.get("legendflow", {}).get("state") == "unknown"
            and delayed_prog.get("legendflow", {}).get("receipt") is None,
            f"UC-04 delayed state unexpected: {delayed_prog.get('legendflow')}",
        )
        dev10["uc04_delayed"] = {
            "application_id": delayed_app,
            "application_version": delayed_prog["application_version"],
            "contract_id": delayed_contract,
            "evaluation_version": delayed_prog["evaluation_version"],
            "payment_state": delayed_prog["payment"]["state"],
            "contract_state": delayed_prog["contract_state"],
            "legendflow_state": delayed_prog["legendflow"]["state"],
            "receipt_ref": None,
        }
    finally:
        leg_sub.mode = orig_mode

    # The manual upgrade is the immutable UC-03 starting point. A delayed
    # application can belong to the same customer but has its own assessment.
    original = records["upgrade"]
    staff_match = seeder.call(
        "suitability-reviewer", "GET", f"/customers/{std_info['customer_id']}/portfolio-matching"
    ).body
    assessment = seeder.call(
        "suitability-reviewer", "GET", f"/suitability-assessments/{original['assessment']}"
    ).body
    require(
        staff_match["assessment_ref"] == assessment["id"] == original["assessment"]
        and assessment["customer_id"] == std_info["customer_id"]
        and assessment["application_id"] == original["application_id"]
        and not staff_match["stale"],
        "UC-03 current assessment no longer belongs to the original upgrade",
    )
    candidates = staff_match["candidates"]
    eligible = [c["portfolio_ref"] for c in candidates if c["state"] == "eligible"]
    require(
        len(eligible) == 2 and set(eligible) == set(original["models"])
        and any(c["market"] == "US" and c["state"] == "excluded"
                and c["reason"] == "market_restricted" and c["offer"] is None for c in candidates),
        "UC-03 eligible models or market restriction changed",
    )
    selection = seeder.call("member-a", "GET", "/member/portfolio-matching").body
    require(not selection["handoff_id"] and not selection["declined"], "UC-04 pending selection")

    # 5. UC-07.return — Unsigned shared model report version with failed synthetic signature callback (0 publications).
    # Shared model lineage allows analyst-signer (roles={"analyst", "analyst_signer"}) HTTP 200 readback
    # on GET /api/v1/report-versions/{rv_id} (research/service.py:146-180).
    model_page = client.get(CASES, params={"portfolio_kind": "model"}, headers=identity())
    require(model_page.status_code == 200 and model_page.json().get("items"), "UC-07.return missing template model case")
    model_tpl = client.get(f"{CASES}/{model_page.json()['items'][0]['id']}", headers=identity())
    require(model_tpl.status_code == 200, "UC-07.return failed to read template model case")
    model_ev = deepcopy(model_tpl.json()["event"])
    model_ev["event_id"] = str(uuid4())
    model_acc = post_event(client, model_ev)
    require(model_acc.status_code == 202, f"UC-07.return model event intake failed: {model_acc.status_code}")
    model_case = client.get(f"{CASES}/{model_acc.json()['decision_case_id']}", headers=identity())
    require(model_case.status_code == 200, "UC-07.return failed to load fresh model case")
    taken = decision_action(client, model_case, "take")
    received = decision_action(client, taken, "supplement")
    assigned = decision_action(
        client, received, "assign_research", actor="research-supervisor", analyst_id=seeder.actor("analyst")
    )
    require(assigned.status_code == 200, "UC-07.return decision assignment failed")
    post_orig = client.post

    class _DeferredSig(Exception):
        pass

    def _defer_sig(url, **kwargs):
        if url == "/api/v1/webhooks/analyst-signatures":
            raise _DeferredSig(kwargs["json"])
        return post_orig(url, **kwargs)

    from qa import test_ux_v4_uat as _uat_qa
    with patch.object(client, "post", _defer_sig):
        try:
            publish_decision(client, world, assigned.json(), _uat_qa.subscription.MODEL_SIGNAL_SUBSCRIPTION)
        except _DeferredSig as deferred:
            sig_body = deferred.args[0]
        else:
            raise ValueError("UC-07.return did not trigger deferred signature callback")

    failed_cb = {
        **sig_body,
        "event_id": dev10_event_id("uc07-failed-callback", sig_body["signature_request_id"]),
        "verification_result": "failed",
    }
    cb_resp = seeder.call(
        "signature-adapter",
        "POST",
        "/webhooks/analyst-signatures",
        failed_cb,
        headers=seeder.webhook_headers("m07-signature-provider", signature="valid"),
        expect=(200, 202),
    )
    cb_body = cb_resp.body if isinstance(cb_resp.body, dict) else {}
    require(cb_resp.status == 202, f"UC-07.return callback HTTP status must be 202, got {cb_resp.status}")
    require(
        cb_body.get("status") == "accepted",
        f"UC-07.return callback must be accepted (not quarantined): {cb_body!r}",
    )
    require(
        cb_body.get("event_id") == failed_cb["event_id"],
        f"UC-07.return callback receipt event_id mismatch: {cb_body!r}",
    )
    receipt_id = cb_body.get("receipt_id")
    require(isinstance(receipt_id, str) and receipt_id.strip() != "", f"UC-07.return missing receipt_id: {cb_body!r}")
    m07_service = seeder.service("M07", "service")
    audit_matches = m07_service.repository.read(
        lambda state: [
            ev.reason_code
            for ev in state.audit_events
            if ev.tenant_id == world.tenant_id
            and ev.action == "m07.receive_analyst_signature"
            and ev.aggregate_id == sig_body["signature_request_id"]
            and ev.result == "rejected"
            and ev.reason_code is not None
        ]
    )
    require(
        audit_matches == ["provider_verification_failed"],
        f"UC-07.return M07 audit reason must be ['provider_verification_failed'], got {audit_matches!r}",
    )
    rv_id = sig_body["report_version_id"]
    rv_detail = seeder.call("analyst-signer", "GET", f"/report-versions/{rv_id}", expect=(200,)).body
    pubs = seeder.call("service-agent", "GET", "/publications").body["items"]
    pubs_for_rv = [p for p in pubs if p.get("report_version_id") == rv_id]
    require(rv_detail.get("state") == "ready_to_sign", f"UC-07.return report version must reopen to ready_to_sign, got {rv_detail.get('state')!r}")
    require(rv_detail.get("signature_id") is None, "UC-07.return report version must stay unsigned")
    require(len(pubs_for_rv) == 0, "UC-07.return failed signature must create 0 publications")
    dev10["uc07_failed_sig"] = {
        "report_id": rv_detail.get("report_id"),
        "report_version_id": rv_id,
        "version_number": rv_detail["version_number"],
        "version": rv_detail["version"],
        "signature_request_id": sig_body["signature_request_id"],
        "callback_status": "failed",
        "callback_verification_result": "failed",
        "callback_receipt_status": cb_body["status"],
        "callback_receipt_id": receipt_id,
        "callback_event_id": failed_cb["event_id"],
        "callback_audit_reason": audit_matches[-1],
        "callback_http_status": cb_resp.status,
        "exchange": {
            "request": {key: failed_cb[key] for key in (
                "event_id", "signature_request_id", "report_version_id", "verification_result")},
            "status": cb_resp.status,
            "response": {key: cb_body[key] for key in ("status", "event_id", "receipt_id")},
        },
        "publications_for_version": 0,
    }

    # 6. UC-12.normal + UC-12.exception — Add 2 backdated S01 signals (denominator=2 > 0,
    # while sample=2 < S01 minimum_sample=3 keeps data_completeness='insufficient_sample' and success_rate=None).
    m10 = world.service("M10", "service")
    orig_clock = m10._clock
    try:
        from modules.crm.source_policy import SourceSignal
        from modules.crm.synthetic_sources import synthetic_id

        backdated = datetime.now(timezone.utc) - timedelta(days=45)
        existing_s01 = next(
            (sig for sig in m10.source_inputs.signal_records.values() if sig.source == "S01" and sig.consent_granted),
            None,
        )
        if existing_s01 is not None:
            for idx in range(2):
                label = f"dev10-mature-s01-{idx}-{uuid4()}"
                sig_id = synthetic_id(f"signals/{label}")
                m10.source_inputs.signal_records[sig_id] = replace(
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
    mature = [c for c in cohorts if (c.get("denominator") or 0) > 0]
    require(
        len(mature) >= 1
        and cohorts[0].get("data_completeness") == "insufficient_sample"
        and cohorts[0].get("success_rate") is None,
        f"UC-12 S01 cohort boundary violated: first={cohorts[0] if cohorts else None}, mature_count={len(mature)}",
    )
    first_m = mature[0]
    dev10["uc12_mature_s01"] = {
        "source": "S01",
        "rule_number": first_m.get("rule_number"),
        "month": first_m.get("month"),
        "sample": first_m.get("sample"),
        "denominator": first_m.get("denominator"),
        "success_rate": first_m.get("success_rate"),
        "data_completeness": first_m.get("data_completeness"),
        "mature_count": len(mature),
    }

    records["dev10"] = dev10
    return dev10


def serve_operations_scenario():
    """Run pinned manual Workbench fixture extended with isolated DEV-10 events & prerequisites."""
    from unittest.mock import patch
    import manual_scenarios
    import run_windows

    from qa import test_ux_v4_subscriptions as sub_qa

    original_catalog = sub_qa.prepare_catalog
    delayed = {}

    def prepare_catalog(platform):
        # A new checkout review supersedes the customer's current M03 assessment.
        # Complete the delayed case's review first. The pinned upgrade then creates
        # its own assessment and attaches the US restriction to that exact revision.
        # Leave payment until after the original delivery snapshot has been taken.
        s, _, _, customer = platform
        config = s.client.app.state.runtime.config
        require(config.environment == "test" and config.synthetic_providers and not delayed,
                "UC-04 needs one synthetic checkout")
        original_catalog(platform)
        path = "/member/portfolio-matching"
        current = s.call("member-a", "GET", path)
        selection = s.call("member-a", "POST", path + "/selection", {
            "action": "select", "portfolio_refs": ["MODEL-SYN-01", "model-b"],
        }, etag=current.etag).body
        initial = s.call("member-a", "POST", sub_qa.APPLICATIONS, {
            "plan_id": "model_signal", "preceding_contract_id": customer["contract_id"],
            "handoff_id": selection["handoff_id"],
        }).body
        delayed["delayed_app"] = initial["application_id"]
        delayed["delayed_contract"] = sub_qa.check_and_accept(s, customer["customer_id"], initial)
        s.world.tick()

    original_extend = manual_scenarios.extend
    original_registrations = manual_scenarios.registrations
    captured: dict[str, dict[str, object] | None] = {"reg_v2": None}

    def capture_registrations(seeder):
        orig_call = seeder.call

        def spy_call(persona, method, path, body=None, **kwargs):
            if (
                method == "POST"
                and path == "/webhooks/legendflow/registrations"
                and isinstance(body, dict)
                and body.get("event_version") == 2
                and body.get("submission_state") == "submitted"
                and captured["reg_v2"] is None
            ):
                captured["reg_v2"] = dict(body)
            return orig_call(persona, method, path, body, **kwargs)

        seeder.call = spy_call
        try:
            return original_registrations(seeder)
        finally:
            seeder.call = orig_call

    def extend(seeder, records):
        # Defer M09 channel_send.seed_accepted until after DEV-10 seeding finishes:
        # prepare_dev10_operations_fixture invokes world.tick(), which would otherwise
        # auto-reconcile recovery.recoverable from unknown to accepted before Edge starts.
        channel = seeder.service("M09", "channel_send")
        orig_seed_accepted = channel.seed_accepted
        deferred_seed_accepted: list[tuple[tuple[object, ...], dict[str, object]]] = []

        def defer_seed_accepted(*args, **kwargs):
            deferred_seed_accepted.append((args, kwargs))

        channel.seed_accepted = defer_seed_accepted
        try:
            original_extend(seeder, records)
            prepare_dev10_operations_fixture(seeder, records, captured_reg_v2=captured["reg_v2"], **delayed)
        finally:
            channel.seed_accepted = orig_seed_accepted
        for args, kwargs in deferred_seed_accepted:
            orig_seed_accepted(*args, **kwargs)

    with (
        patch.object(sub_qa, "prepare_catalog", prepare_catalog),
        patch.object(manual_scenarios, "registrations", capture_registrations),
        patch.object(manual_scenarios, "extend", extend),
    ):
        return run_windows.serve_fixture("manual")


def run_cli(config: BatchConfig = DEV7_CONFIG, argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=config.description, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--validate-ops", type=Path, metavar="OPERATIONS_JSON", help="validate an operations.json file offline")
    mode.add_argument("--verify", type=Path, help="verify an operations evidence folder offline")
    mode.add_argument("--output", type=Path, help="new output folder outside checkouts for capture")
    mode.add_argument("--check-skip", type=Path, metavar="REPO_ROOT", help="check whether PR head is a README-only follow-up commit")

    parser.add_argument("--tool-root", type=Path, help="path to pinned tool checkout (capture mode)")
    parser.add_argument("--folder", type=Path, help="optional screenshot directory for --validate-ops")
    parser.add_argument("--candidate-sha", required=True, help="pinned tool commit SHA")
    parser.add_argument("--product-sha", required=True, help="pinned product commit SHA")
    parser.add_argument("--uat-pr", required=True, type=int, help="pinned UX4-UAT PR number")
    parser.add_argument("--scope", choices=sorted(config.scopes), default=config.full_scope)
    parser.add_argument("--runner-sha", help="optional runner commit SHA recorded in receipt")
    parser.add_argument("--sha256", help="trusted Operations Receipt SHA-256 (verify mode)")
    parser.add_argument(
        "--allow-item-failures",
        action="store_true",
        help="verify integrity even when one or more items are recorded as failed",
    )
    parser.add_argument("--head-sha", help="PR head commit SHA (--check-skip mode)")
    parser.add_argument("--event-name", default="pull_request", help="GitHub event name (--check-skip mode)")
    parser.add_argument("--evidence-sha", help="optional explicit Commit A SHA override (--check-skip mode)")
    parser.add_argument("--receipt-sha256", help="optional expected Operations Receipt SHA-256 (--check-skip mode)")
    parser.add_argument("--summary-file", type=Path, help="append Markdown skip summary when skipping (--check-skip mode)")
    args = parser.parse_args(argv)

    if args.validate_ops is not None:
        try:
            check_sha_binding(args.candidate_sha, args.product_sha, args.uat_pr)
            ops_raw = check_regular_file(args.validate_ops.resolve(), args.validate_ops.name)
            ops = decode_json(ops_raw)
            checked = validate_operations_data(
                ops,
                expected_ids=config.scopes[args.scope],
                candidate_sha=args.candidate_sha,
                product_sha=args.product_sha,
                uat_pr=args.uat_pr,
                folder=args.folder.resolve() if args.folder is not None else None,
            )
            print(
                json.dumps(
                    {
                        "schema": SCHEMA,
                        "scope": args.scope,
                        "summary": checked["summary"],
                        "item_statuses": checked["item_statuses"],
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        except (OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError) as exc:
            print(f"Rejected: {exc}", file=sys.stderr)
            return 1

    if args.check_skip is not None:
        if not args.head_sha:
            parser.error("--check-skip requires --head-sha")
        try:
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
                config=config,
            )
            if decision["skip"] is True and args.summary_file is not None:
                summary_md = format_skip_summary(
                    decision,
                    scope=args.scope,
                    uat_pr=args.uat_pr,
                    candidate_sha=args.candidate_sha,
                    product_sha=args.product_sha,
                    config=config,
                )
                with args.summary_file.open("a", encoding="utf-8") as fh:
                    fh.write(summary_md)
            print(json.dumps(decision, ensure_ascii=False))
            return 0
        except (OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
            print(f"Rejected: {exc}", file=sys.stderr)
            return 1

    if args.verify is not None:
        if not args.sha256:
            parser.error("--verify requires --sha256")
        try:
            result = verify_bundle(
                args.verify.resolve(),
                args.sha256,
                candidate_sha=args.candidate_sha,
                product_sha=args.product_sha,
                uat_pr=args.uat_pr,
                scope=args.scope,
                allow_item_failures=args.allow_item_failures,
                runner_sha=args.runner_sha,
                config=config,
            )
            print(json.dumps(result, ensure_ascii=False))
            return 0
        except (OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError) as exc:
            print(f"Rejected: {exc}", file=sys.stderr)
            return 1

    if args.tool_root is None:
        parser.error("capture mode requires --tool-root")
    return collect(
        args.output,
        args.tool_root,
        candidate_sha=args.candidate_sha,
        product_sha=args.product_sha,
        uat_pr=args.uat_pr,
        scope=args.scope,
        runner_sha=args.runner_sha,
        config=config,
    )


if __name__ == "__main__":
    raise SystemExit(run_cli(DEV7_CONFIG))

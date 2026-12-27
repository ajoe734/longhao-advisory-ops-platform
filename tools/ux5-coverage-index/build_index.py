#!/usr/bin/env python3
"""Build and validate the UX5 full-scope evidence coverage index.

This tool reuses tests/e2e/ux5_uat/receipt.py as the single authoritative
ledger and receipt verifier. It never grants product acceptance, never infers
coverage from filenames or test totals, and never stitches receipts from
different product revisions or execution runs into a same-version acceptance.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RECEIPT_MODULE_PATH = ROOT / "tests/e2e/ux5_uat/receipt.py"
UX5_TASKS_PATH = ROOT / "project/ux-v5-tasks.json"
PLAN_DIR = ROOT / "project/reviews/2026-12-15-ux5"

INDEX_SCHEMA = "UX5-COVERAGE-INDEX/1"
RECEIPT_SCHEMA = "UX5-UAT/1"
FULL_SHA_RE = re.compile(r"[0-9a-f]{40}")
SHA256_RE = re.compile(r"[0-9a-f]{64}")
RUN_ID_RE = re.compile(r"[a-zA-Z0-9_-]{1,80}")
NON_QUALIFYING_SIGNALS = (
    "workflow_success",
    "pytest_total_count",
    "node_test_total_count",
    "precheck_pass",
    "partial_screen_probe",
    "filename_inference",
)
EXPECTED_COUNTS = {"normal": 89, "exception": 199, "screen": 60, "journey": 7, "total": 355}
ALLOWED_CHANNELS = ("chrome", "msedge")
ALLOWED_OBSERVATION_RESULTS = ("PASS", "FAIL", "BLOCKED", "NOT_RUN")
PROBE_WIDTHS = (1280, 1440, 1600)
NEGATIVE_COUNT_REASON = "completed-count"
SIDE_EFFECT_CATEGORIES = ("signing", "payout", "delivery", "activation")
REFUND_CASE_SCOPES = {
    "UX5-UC-16-C-N01": "partial_confirmed_refund",
    "UX5-UC-16-C-E01": "partial_unknown_investigation",
    "E2E-05": "partial_commission_reversal",
}
WINDOWS_EDGE_PHYSICAL_ENTRY = "tests/e2e/ux4_uat/windows/run_windows.py"
WINDOWS_EDGE_PHYSICAL_README = "tests/e2e/ux4_uat/windows/README.md"
EXPECTED_TOP_KEYS = {
    "schema",
    "generated_at_utc",
    "index_tool_path",
    "index_base_sha",
    "design_sha",
    "ledger_source_sha256",
    "ledger_counts",
    "parent_task",
    "development_task",
    "parent_dependencies_preserved",
    "parallel_delegation",
    "acceptance_gate",
    "runs",
    "by_product_sha",
    "excluded_non_official_sources",
    "cases",
    "gap_summary",
}
EXPECTED_RUN_KEYS = {
    "label",
    "source_ref",
    "product_sha",
    "tool_sha",
    "design_sha",
    "run_id",
    "tenant_id",
    "channel",
    "negative",
    "provider_mode",
    "persistence_mode",
    "fixture_sha256",
    "source_sha256",
    "receipt_sha256",
    "verifier",
    "selected",
    "commands",
    "problem",
    "totals",
    "executed_total",
    "skipped_total",
    "coverage",
    "acceptance",
    "result",
    "exit_code",
}
EXPECTED_OBS_KEYS = {
    "label",
    "source_ref",
    "product_sha",
    "tool_sha",
    "run_id",
    "channel",
    "negative",
    "receipt_sha256",
    "verifier",
    "test_id",
    "entry",
    "scope",
    "result",
    "executed",
    "skipped",
    "reason",
    "evidence_files",
    "observation_kind",
    "partial_only",
    "probe_revision_profile",
    "observed_http_statuses",
    "observed_assertions",
    "observed_side_effect_controls",
    "width_results",
}
EXPECTED_PARALLEL_DELEGATION = {
    "UX5-LEDGER": "財務產品與共享整合測資修正（S15.*、UC-15-*）",
    "UX5-AUDIT-DEV-22": "UC-20 固定產品版雙瀏覽器十二列收證（S20.*、UC-20-*）",
    "UX5-UAT": "保留全部 23 項相依、operational_acceptance_sha 與 ux_v5_acceptance_report 正式驗收",
}
ACCEPTANCE_GATE_REASON = (
    "All imported receipts are official UX5-UAT/1 partial probes (coverage=PARTIAL, acceptance=NOT_RUN); "
    "multi-version and multi-run evidence are kept separated and parent UX5-UAT prerequisites remain open."
)


def require(condition: Any, message: str) -> None:
    if not condition:
        raise ValueError(message)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_same(left: Any, right: Any) -> bool:
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def decode_strict_json(raw: bytes | str) -> Any:
    def unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            require(key not in result, f"duplicate JSON key: {key}")
            result[key] = value
        return result

    text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    return json.loads(text, object_pairs_hook=unique_pairs)


def is_exact_int(value: Any) -> bool:
    return type(value) is int


def load_receipt_module(repo_root: Path = ROOT):
    module_path = repo_root / "tests/e2e/ux5_uat/receipt.py"
    require(module_path.is_file() and not module_path.is_symlink(), f"missing receipt.py at {module_path}")
    ux5_dir = str(module_path.parent)
    if ux5_dir not in sys.path:
        sys.path.insert(0, ux5_dir)
    spec = importlib.util.spec_from_file_location("ux5_uat_receipt_ref", module_path)
    require(spec is not None and spec.loader is not None, f"cannot load {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git_cmd(repo_root: Path, *args: str) -> bytes:
    return subprocess.check_output(
        ["git", "--no-replace-objects", *args],
        cwd=repo_root,
        stderr=subprocess.PIPE,
    )


def verify_git_commit(repo_root: Path, sha: str, label: str) -> str:
    require(isinstance(sha, str) and bool(FULL_SHA_RE.fullmatch(sha)), f"{label} must be full 40-char lowercase hex SHA: {sha!r}")
    try:
        resolved = git_cmd(repo_root, "rev-parse", "--verify", f"{sha}^{{commit}}").decode("utf-8").strip()
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"{label} commit not found in repository: {sha}") from exc
    require(resolved == sha, f"{label} resolved mismatch: {resolved} != {sha}")
    return resolved


def _tool_sha_has_service_paths(repo_root: Path | None, tool_sha: str) -> bool | None:
    """Return True/False if tool_sha exists in repo_root and receipt.py can be inspected, else None."""
    if repo_root is None:
        return None
    if not FULL_SHA_RE.fullmatch(tool_sha):
        return None
    try:
        git_cmd(repo_root, "cat-file", "-e", f"{tool_sha}^{{commit}}")
        blob = git_cmd(repo_root, "show", f"{tool_sha}:tests/e2e/ux5_uat/receipt.py").decode("utf-8")
        return "SERVICE_PATHS" in blob
    except (subprocess.CalledProcessError, OSError, UnicodeDecodeError):
        return None


def _empty_four_categories() -> dict[str, str]:
    return {cat: "unverified" for cat in SIDE_EFFECT_CATEGORIES}


# Grounded in tests/e2e/ux5_uat/receipt.py PROBES and REFUND_CASES.
# Keys MUST equal set(receipt.PROBES) | set(receipt.REFUND_CASES) (20 exact IDs).
# Http statuses, keyboard checks, and common states reflect ONLY what receipt.py checks.
PROBE_ASSERTION_SPECS: dict[str, dict[str, Any]] = {
    "S00.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::workbench_evidence",
        "http_statuses_tested": [],
        "keyboard_assertions_in_probe": [],
        "partially_observed_common_states": [],
        "four_side_effect_categories": _empty_four_categories(),
        "verified_assertions": [
            "1280/1440/1600x900 zh-TW Asia/Taipei browser viewport and brand/version consistency",
            "Role service-agent selects completed filter and searches synthetic case title",
            "12 unique support:<uuid> records verified in browser trace (no HTTP status assertions inside workbench_evidence)",
        ],
        "side_effect_controls": [
            "write_requests == 0",
            "before == after for ids, outbox, relayed_events",
            "skip/skipped marker absent in trace and checks",
        ],
        "negative_assertions": [
            "{widths} zh-TW Asia/Taipei negative probe intentionally expects 13 instead of 12 (completed-count FAIL)",
        ],
        "negative_side_effect_controls": [
            "write_requests == 0 at {widths}",
            "before == after for ids, outbox, relayed_events at {widths}",
            "skip/skipped marker absent in trace and checks",
        ],
        "unverified_scope": [
            "Work item claim/reassign mutations and conflict handling",
            "All 11 common states, keyboard navigation, and non-smoke S00.1 filters/actions",
            "Persistent DB storage and real external providers",
        ],
    },
    "S00.2": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::profile_evidence",
        "http_statuses_tested": [200, 403],
        "keyboard_assertions_in_probe": [],
        "partially_observed_common_states": ["權限不足"],
        "four_side_effect_categories": _empty_four_categories(),
        "verified_assertions": [
            "1280/1440/1600x900 8-phase read flow (customer, latest, refresh, other, return, reopen, switch, denied)",
            "Registration v2 metadata, answer Q-2 SHA-256 and readable PDF attachment v3 SHA-256",
            "Identity switch to finance-operator yields 403 forbidden with cleared detail view and matching problem correlation",
        ],
        "side_effect_controls": [
            "read_requests == 8, write_requests == 0, external_requests == 0",
            "M01 world unchanged == True, before == after counts",
            "M01 read audits match non-denied GET calls; RGB/RGBA browser PNG verified",
        ],
        "unverified_scope": [
            "Profile review decision commands, correction request send/notify receipt, duplicate identity merge review",
            "S01.1/S01.2 full modes, keyboard navigation, 404/412 checks, and UC-01-A..D end-to-end flows",
            "LegendFlow real integration and persistent DB restart",
        ],
    },
    "S02.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::catalog_evidence",
        "http_statuses_tested": [200, 403],
        "keyboard_assertions_in_probe": ["Enter (open catalog detail)"],
        "partially_observed_common_states": ["權限不足"],
        "four_side_effect_categories": _empty_four_categories(),
        "verified_assertions": [
            "1280/1440/1600x900 product-operator lists 2 synthetic catalog models and opens details via keyboard Enter",
            "Strong ETag, 6 source references/versions, customer description and disclosure versions match GET",
            "Reload clears old selection before re-read; sales role receives 403 forbidden with cleared view and 2 refusal audits",
        ],
        "side_effect_controls": [
            "write_requests == 0, external_requests == 0",
            "M05 store unchanged aside from refusal read audits",
            "platform outbox/relayed_events/assets/pending_retries unchanged",
        ],
        "unverified_scope": [
            "S02.2 listing approval, description/risk update impact, pause/resume commands",
            "UC-02-A..C full exception/recovery paths, 404/412 checks",
            "Pantheon real source connection and persistent DB",
        ],
    },
    "S03.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::matching_evidence",
        "http_statuses_tested": [200, 403],
        "keyboard_assertions_in_probe": [],
        "partially_observed_common_states": ["權限不足"],
        "four_side_effect_categories": _empty_four_categories(),
        "verified_assertions": [
            "1280/1440/1600x900 suitability-reviewer opens assessment and triggers evaluate POST 200 with matching If-Match (no 412 conflict tested, no 404 tested)",
            "Result version 3 / evaluation 2 lists 5 models with expected eligible/needs_review/excluded reasons",
            "Reload re-reads persisted view; sales role receives 403 on assessment and matching with cleared view",
        ],
        "side_effect_controls": [
            "write_requests == 1 (evaluate POST 200 only), external_requests == 0",
            "Exactly 1 matching audit and 1 matching outbox event per width; relay contains matching correlation once",
            "handoffs == 0, clarifications == 0",
        ],
        "unverified_scope": [
            "Stale If-Match 412 conflict, 404 cross-tenant checks, keyboard navigation",
            "S03.2 clarification drawer, No Match correction, major-change re-evaluation",
            "Lost-response reload recovery, multi-process persistence, and UC-03-A..C full flows",
        ],
    },
    "S07.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::research_evidence",
        "http_statuses_tested": [200],
        "keyboard_assertions_in_probe": [],
        "partially_observed_common_states": ["必填／跨欄錯誤"],
        "four_side_effect_categories": _empty_four_categories(),
        "verified_assertions": [
            "1280/1440/1600x900 analyst-signer loads GET /api/v1/report-versions/{id} 200 once per width (ETag \"4\", ready_to_sign)",
            "Empty and unverified UUID credential inputs both display 資格未確認 with sign button disabled and blocking reason",
        ],
        "side_effect_controls": [
            "write_requests == 0, external_requests == 0",
            "3 M07 read audits matched; zero sign requests, signatures, publications, or new commands",
            "M07/M08 snapshots and platform counters unchanged",
        ],
        "unverified_scope": [
            "Eligible signer preview, re-authentication, sign submission, unknown sign recovery, auto-publication, duplicate signing prevention",
            "403/404/412 authorization and conflict checks, keyboard navigation",
            "S07.2, UC-07-A..D full flows, Agora/Servant and real e-signature provider",
        ],
    },
    "S08.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::delivery_evidence",
        "http_statuses_tested": [200, 403],
        "keyboard_assertions_in_probe": [
            "Enter (open publication/delivery/receipt/retry)",
            "Tab (traverse to delivery button)",
        ],
        "partially_observed_common_states": ["載入失敗", "權限不足"],
        "four_side_effect_categories": _empty_four_categories(),
        "verified_assertions": [
            "1280/1440/1600x900 6-step read flow (publication, deliveries, receipt, denied, failed, retry) with keyboard Tab/Enter",
            "Publication v1 ETag \"1\", masked member delivery v3, receipt/callback SHA-256 and counts verified",
            "sales role receives 403 with cleared view; interrupted GET shows error and recovers on reload",
        ],
        "side_effect_controls": [
            "write_requests == 0, external_requests == 0",
            "M08/M09 read audits matched; stores unchanged outside designated read audits",
            "platform outbox/assets/pending_retries/relayed_events unchanged",
        ],
        "unverified_scope": [
            "S08.2 correction/retraction, resend, unknown delivery recovery, duplicate delivery prevention, multi-member private isolation",
            "404/412 checks; shared research readability decoupled from individual recommendation entitlement",
            "UC-08-A..D and real channel send providers",
        ],
    },
    "S09.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::member_evidence",
        "http_statuses_tested": [200, 404],
        "keyboard_assertions_in_probe": ["Enter (open contract)"],
        "partially_observed_common_states": ["真正空清單", "權限不足"],
        "four_side_effect_categories": _empty_four_categories(),
        "verified_assertions": [
            "1280/1440/1600x900 member-b reads workspace list, withdrawable authorizations, and contract detail v3 ETag \"3\" (200)",
            "Reload returns to list and re-opens same contract via keyboard Enter",
            "Switch to member-a returns empty lists (200) and 404 MEMBER_WORKSPACE_NOT_FOUND with cleared view (no 403/412 tested)",
        ],
        "side_effect_controls": [
            "write_requests == 0, external_requests == 0",
            "Member aggregate, M02 authority, 2 setup commands/audits/events unchanged",
            "platform counters unchanged",
        ],
        "unverified_scope": [
            "S09.2, S10.1, S10.2 activation drawer, data refresh request, withdrawal/adoption commands",
            "403/412 checks, UC-09-A..C and UC-10-A..C full flows",
            "Persistent DB and real holdings provider",
        ],
    },
    "S14.2": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::service_evidence",
        "http_statuses_tested": [200, 403],
        "keyboard_assertions_in_probe": ["Enter (open case across work/history tabs)"],
        "partially_observed_common_states": ["權限不足"],
        "four_side_effect_categories": _empty_four_categories(),
        "verified_assertions": [
            "1280/1440/1600x900 read-only probe: service-agent reads support queue, opens v2/v3 cases across work and history tabs via Enter, reloads v3 route with strong ETag (200), and sales receives 403 forbidden with cleared view",
        ],
        "side_effect_controls": [
            "Read-only 3-width phase: write_requests == 0, external_requests == 0; M13 store unchanged aside from expected successful read audits; platform counters unchanged",
        ],
        "variants": {
            "read_only_3width_only": {
                "http_statuses_tested": [200, 403],
                "partially_observed_common_states": ["權限不足"],
                "assertions": [
                    "1280/1440/1600x900 read-only probe only (no 1440px service_flow in this receipt): service-agent reads support queue, opens v2/v3 cases via Enter, reloads v3 route with strong ETag (200), and sales receives 403 forbidden with cleared view",
                ],
                "side_effect_controls": [
                    "write_requests == 0, external_requests == 0; M13 store unchanged aside from expected successful read audits; platform counters unchanged (no 412 or replay tested in this receipt)",
                ],
            },
            "read_only_3width_plus_service_flow_1440": {
                "http_statuses_tested": [200, 201, 403, 412],
                "partially_observed_common_states": ["真正空清單", "載入失敗", "權限不足", "他人已修改", "結果未知"],
                "assertions": [
                    "1280/1440/1600x900 read-only probe (200/403): service-agent reads support queue, opens v2/v3 cases across work/history tabs via Enter, reloads v3 route with strong ETag, sales receives 403 with cleared view",
                    "1440px service_flow (pre-423b9079 receipt without SERVICE_PATHS/version/timezone tightening): 26 UI stage screenshots covering schedule/case/close/reopen/activity states",
                    "service_flow verifies 13 SERVICE_WRITES (200/201/412) including update_annual_review idempotent replay, 412 stale-version conflict on save_case_progress, fulfillment time correction, resolve/reopen, activity attendance, and 4 injected network faults (SERVICE_FAULTS)",
                ],
                "side_effect_controls": [
                    "Read-only 3-width phase: write_requests == 0, external_requests == 0; M13 store unchanged aside from expected read audits; platform counters unchanged",
                    "1440px service_flow phase: external_requests == 0; update_annual_review replay does not duplicate write or prompt again; 412 stale conflict on save_case_progress preserves prior state (does NOT prove signing/payout/delivery/activation non-duplication)",
                ],
            },
            "read_only_3width_plus_service_flow_1440_strict": {
                "http_statuses_tested": [200, 201, 403, 412],
                "partially_observed_common_states": ["真正空清單", "載入失敗", "權限不足", "他人已修改", "結果未知"],
                "assertions": [
                    "1280/1440/1600x900 read-only probe (200/403): service-agent reads support queue, opens v2/v3 cases across work/history tabs via Enter, reloads v3 route with strong ETag, sales receives 403 with cleared view",
                    "1440px service_flow (423b9079+ strict verifier with SERVICE_PATHS, version, and timezone checks): 26 UI stage screenshots covering schedule/case/close/reopen/activity states",
                    "service_flow verifies 13 SERVICE_WRITES (200/201/412) including update_annual_review idempotent replay, 412 stale-version conflict on save_case_progress, fulfillment time correction, resolve/reopen, activity attendance, and 4 injected network faults (SERVICE_FAULTS)",
                ],
                "side_effect_controls": [
                    "Read-only 3-width phase: write_requests == 0, external_requests == 0; M13 store unchanged aside from expected read audits; platform counters unchanged",
                    "1440px service_flow phase: external_requests == 0; update_annual_review replay does not duplicate write or prompt again; 412 stale conflict on save_case_progress preserves prior state (does NOT prove signing/payout/delivery/activation non-duplication)",
                ],
            },
        },
        "unverified_scope": [
            "Full 3-width (1280/1440/1600) coverage of S14.1/S14.3 modes, all 11 common states, and complete UC-14-A..E cross-department lifecycle",
            "Service fulfillment/cost rate approval, 404 checks, and real customer messaging",
            "Each receipt is strictly scoped to its own tool_sha and evidence_files profile (4a331bb4 = read-only 3-width; f4e9c65b = +1440px service_flow; 423b9079+ = +SERVICE_PATHS/version/timezone checks)",
        ],
    },
    "S15.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::reconciliation_evidence",
        "http_statuses_tested": [200, 403, 404],
        "keyboard_assertions_in_probe": ["Tab + Enter (open reconciliation source)"],
        "partially_observed_common_states": ["權限不足"],
        "four_side_effect_categories": _empty_four_categories(),
        "verified_assertions": [
            "1280/1440/1600x900 finance-operator lists unmatched_settlement (1200 TWD) and opens source via Tab/Enter (200)",
            "Strong ETag \"1\", PSP/batch/original txn/bank row/gross 1200/fee 24/net 1176/attachment SHA-256 verified",
            "Deep link and reload re-read source; sales receives 2x 403 with cleared view; cross-tenant finance 404",
        ],
        "side_effect_controls": [
            "write_requests == 0, external_requests == 0",
            "M14 snapshot unchanged aside from 6 read audits per width; fake provider calls unchanged",
            "platform counters unchanged",
        ],
        "unverified_scope": [
            "Payment matching/reconciliation review commands, duplicate payment handling, chargebacks, 412 conflict checks",
            "UC-15-A full flow and S15.3 payable subledger (tracked under UX5-LEDGER)",
            "Real PSP/bank settlement feeds",
        ],
    },
    "S15.2": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::revenue_evidence",
        "http_statuses_tested": [200, 403, 404],
        "keyboard_assertions_in_probe": [
            "Tab + Enter (open calculated/posted runs)",
            "Enter (manual batch ID lookup)",
        ],
        "partially_observed_common_states": ["權限不足"],
        "four_side_effect_categories": _empty_four_categories(),
        "verified_assertions": [
            "1280/1440/1600x900 finance-operator lists 2 revenue runs plus analytics metrics/service-economics (200)",
            "Tab/Enter opens calculated (ETag \"1\") and posted (ETag \"2\", 34285.71/1714.29 TWD) runs with journal index",
            "sales receives 403 on list, analytics, and manual batch ID lookup with cleared view; cross-tenant 404",
        ],
        "side_effect_controls": [
            "write_requests == 0, external_requests == 0",
            "M14/M12 unchanged aside from 3 read audits per width",
            "platform counters unchanged",
        ],
        "unverified_scope": [
            "Revenue run submit/review/post/close/correction UI commands, 412 conflict checks, and S15.3 vendor payables",
            "UX5-LEDGER finance product and shared fixture gaps",
            "Approved accounting/tax policy and persistent DB",
        ],
    },
    "S16.2": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::refund_evidence",
        "http_statuses_tested": [200, 403, 404],
        "keyboard_assertions_in_probe": ["Tab + Enter (查詢原筆)"],
        "partially_observed_common_states": ["權限不足", "結果未知"],
        "four_side_effect_categories": {
            "signing": "unverified",
            "payout": "partial_only (synthetic submit_calls 1 -> 1; read-only unknown refund probe)",
            "delivery": "unverified",
            "activation": "unverified",
        },
        "verified_assertions": [
            "1280/1440/1600x900 finance-operator opens unknown refund v6 reconciliation_required (200)",
            "Tab/Enter 查詢原筆 and browser reload both re-read GET /api/v1/finance/refunds/{id}/impact with ETag",
            "sales receives 403 with cleared view; cross-tenant finance receives 404 on refund and impact",
        ],
        "side_effect_controls": [
            "submit_calls 1 -> 1 (no duplicate refund submission)",
            "write_requests == 0, external_requests == 0",
            "M14 snapshot unchanged aside from 9 read audits across 3 widths",
        ],
        "unverified_scope": [
            "UI-driven refund approval/rejection, real PSP query, definitive failure retry, chargeback S16.3",
            "Full UC-16-A..D and E2E-05 multi-contract/prepaid/tax scenarios",
            "Signing/delivery/activation non-duplication, real payment gateway, and persistent DB",
        ],
    },
    "S17.3": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::aml_evidence",
        "http_statuses_tested": [200, 403],
        "keyboard_assertions_in_probe": ["Enter (return to case)"],
        "partially_observed_common_states": ["權限不足"],
        "four_side_effect_categories": _empty_four_categories(),
        "verified_assertions": [
            "1280/1440/1600x900 aml-officer reads restricted AML case and filing v3 ETag \"3\" (200)",
            "Unauthorized role receives 403 with cleared view and matching rejected audit record",
        ],
        "side_effect_controls": [
            "read_requests == len(AML_READS), write_requests == 0, external_requests == 0",
            "AML unchanged == True, before == after (outbox=4, commands=4, submissions=0, lookups=0)",
            "platform commands/outbox == 0",
        ],
        "unverified_scope": [
            "AML filing decision, submission, receipt recovery, EDD and S17.1/S17.2 modes",
            "404/412 checks, UC-17-A..D full flows and export/download isolation",
            "Real AML screening/filing providers and regulatory policy",
        ],
    },
    "S18.3": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::compliance_evidence",
        "http_statuses_tested": [200, 403],
        "keyboard_assertions_in_probe": [],
        "partially_observed_common_states": ["權限不足"],
        "four_side_effect_categories": _empty_four_categories(),
        "verified_assertions": [
            "1280/1440/1600x900 compliance-reviewer reads materials and policies v2 ETag \"2\" with TBD service gates (200)",
            "Line revision v1 SHA-256 and 3 synthetic evidence asset digests match canonical values",
            "sales receives 2x 403 AUTHORIZATION_DENIED with cleared view",
        ],
        "side_effect_controls": [
            "read_requests == 4, write_requests == 0, external_requests == 0",
            "compliance world unchanged == True, unexpected_reads == 0, assets=5/outbox=1/pending_retries=0/relayed_events=0",
        ],
        "unverified_scope": [
            "Policy proposal/approval/effective transitions, S18.1/S18.2 material review & usage evidence",
            "404/412 checks, keyboard navigation, UC-18-A..C full flows",
            "Approved company policies (currently TBD)",
        ],
    },
    "S19.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::people_evidence",
        "http_statuses_tested": [200, 403],
        "keyboard_assertions_in_probe": ["Enter (expand qualification/review details)"],
        "partially_observed_common_states": ["權限不足"],
        "four_side_effect_categories": _empty_four_categories(),
        "verified_assertions": [
            "1280/1440/1600x900 hr-supervisor lists staff, switches to analyst-signer v7 ETag \"7\", reloads and re-selects (200)",
            "Keyboard Enter expands qualification registry and periodic review details (synthetic/TBD policy)",
            "Switch to member-a yields 2x 403 PEOPLE_STAFF_REQUIRED with cleared view and matching reference code",
        ],
        "side_effect_controls": [
            "write_requests == 0, external_requests == 0",
            "People projection, 6 existing commands, receipts, outbox unchanged",
            "platform command audits empty for GET path",
        ],
        "unverified_scope": [
            "Qualification/training/COI change commands, immediate offboarding revocation, handover",
            "404/412 checks, S19.2/S19.3/S21.1 modes and UC-19-A..C / UC-21-A..B full flows",
            "Corporate IdP integration and real personnel policies",
        ],
    },
    "S20.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::audit_evidence",
        "http_statuses_tested": [200, 201, 409],
        "keyboard_assertions_in_probe": [],
        "partially_observed_common_states": [],
        "four_side_effect_categories": _empty_four_categories(),
        "verified_assertions": [
            "1280/1440/1600x900 internal-auditor creates plan (201), audit-reviewer approves (200), triggers 409 AUDIT_POPULATION_INSUFFICIENT",
            "Source v2 supplement locks 3 samples at v6, reloads plan and read-only evidence originals",
            "receipt.audit_plan reconstructs scope, manifest, sha256-rank-v1 lock, and evidence pack SHA-256",
        ],
        "side_effect_controls": [
            "Exactly 3 plans across 3 widths, 5 source proofs per plan",
            "Sample snapshots match immutable source SHA-256 and version transitions 1->6",
        ],
        "unverified_scope": [
            "403/404/412 checks, keyboard navigation",
            "A-E02 plan revision change, S20.2/S20.3 full 3-width coverage, C-N01 closing report send/receive (tracked under UX5-AUDIT-DEV-22)",
            "Production M14 population proof interface, approved sampling policy, Windows Edge intermittent shutdown timeout (UX5-UAT-DEV-23)",
        ],
    },
    "S21.2": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::recovery_evidence",
        "http_statuses_tested": [200, 403],
        "keyboard_assertions_in_probe": [
            "Enter (filter/submit)",
            "Tab + Enter (detail/return/reopen/reselect)",
            "Shift+Tab + Enter (refresh)",
        ],
        "partially_observed_common_states": ["真正空清單", "權限不足", "結果未知"],
        "four_side_effect_categories": {
            "signing": "unverified",
            "payout": "partial_only (synthetic calls.M14_query == 0; read-only recovery lookup)",
            "delivery": "unverified",
            "activation": "unverified",
        },
        "verified_assertions": [
            "1280/1440/1600x900 finance-operator filters jobs, opens unknown refund recovery record by correlation, returns, Shift+Tab refresh, reloads (200)",
            "Cross-checks original refund/payment/version and unchanged pending state; unauthorized role receives 403",
        ],
        "side_effect_controls": [
            "write_requests == 0, external_requests == 0",
            "Zero provider calls (M14_query=0, M07_create_session=0, M07_lookup=0, M09_send=0, M09_lookup=0) and zero new recovery events",
            "World snapshot matches refund-world.json after state in paired refund runs",
        ],
        "unverified_scope": [
            "Recovery approval/execution/close commands (UC-21-C..G) and S21.3 full mode",
            "404/412 checks, multi-process durable DB restart recovery and real external provider lookup",
        ],
    },
    "S21.4": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::analytics_evidence",
        "http_statuses_tested": [200, 403],
        "keyboard_assertions_in_probe": ["Enter (apply 套用)"],
        "partially_observed_common_states": ["權限不足"],
        "four_side_effect_categories": _empty_four_categories(),
        "verified_assertions": [
            "1280/1440/1600x900 finance-operator checks gap period unavailable, mock segmented 124.175, economics 800.01/4999.99, drill-down records (200)",
            "service-agent sees summary only (403 on records and service-economics)",
            "sales receives 403 ANALYTICS_ACCESS_DENIED with zero tables and zero detail requests",
        ],
        "side_effect_controls": [
            "before == after for outbox/relayed_events/assets/pending_retries",
            "write_requests == 0, external_requests == 0",
        ],
        "unverified_scope": [
            "404/412 checks, mature upgrade/renewal cohort from production ledger inputs (E2E-G06)",
            "Approved cost policy/rate sources and full UC-21-H analytics verification",
        ],
    },
    "UX5-UC-16-C-N01": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::apply_refund_chain",
        "http_statuses_tested": [200, 403, 404, 412],
        "keyboard_assertions_in_probe": [],
        "partially_observed_common_states": [],
        "four_side_effect_categories": {
            "signing": "unverified",
            "payout": "partial_only (synthetic submit_calls == 1; callback replay journals+0/outbox+0; validate_return leaves settlement unchanged)",
            "delivery": "unverified",
            "activation": "unverified",
        },
        "verified_assertions": [
            "Requires both S16.2 and S21.2 PASS in the same run with refund-world.after == effects-recovery-world.before",
            "Webhook settlement callback accepted then duplicate yields v7 accounting_adjusted, active entitlement retained, missing lookup == 404",
            "validate_return verifies refund request_changes only: maker 403, stale If-Match 412, checker request_changes 200 -> v2 rejected without changing settlement",
        ],
        "side_effect_controls": [
            "submit_calls == 1 across timeout/query/webhook replay",
            "journals +1, outbox +1 on first callback; replay status == duplicate adds 0 journals and 0 outbox",
            "validate_return leaves settlement journal unchanged (does NOT prove signing/delivery/activation non-duplication)",
        ],
        "unverified_scope": [
            "UI-driven approval/return/resubmit and definitive failure recovery",
            "Signing/delivery/activation non-duplication, real PSP webhook/query and persistent PostgreSQL durability",
        ],
    },
    "UX5-UC-16-C-E01": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::apply_refund_chain",
        "http_statuses_tested": [200, 403, 404, 412],
        "keyboard_assertions_in_probe": [],
        "partially_observed_common_states": [],
        "four_side_effect_categories": {
            "signing": "unverified",
            "payout": "partial_only (synthetic submit_calls == 1; callback replay duplicate with unchanged journals/outbox)",
            "delivery": "unverified",
            "activation": "unverified",
        },
        "verified_assertions": [
            "Same-run pairing of S16.2 unknown refund read and S21.2 correlation-linked recovery lookup",
            "Callback settlement replay confirms no duplicate payout or journal creation; validate_return checks refund correction 403/412/200; missing lookup == 404",
        ],
        "side_effect_controls": [
            "submit_calls == 1; replay status == duplicate with unchanged journals/outbox (does NOT prove signing/delivery/activation non-duplication)",
        ],
        "unverified_scope": [
            "Cross-page UI navigation click-through from S16.2 to S21.2",
            "UI recovery execution approval/closure, signing/delivery/activation non-duplication, and real PSP outage investigation",
        ],
    },
    "E2E-05": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::validate_settlement",
        "http_statuses_tested": [200, 403, 404, 412],
        "keyboard_assertions_in_probe": [],
        "partially_observed_common_states": [],
        "four_side_effect_categories": {
            "signing": "unverified",
            "payout": "partial_only (synthetic submit_calls == 1; settlement replay journals+0/outbox+0; commission adjustment replay idempotent)",
            "delivery": "unverified",
            "activation": "unverified",
        },
        "verified_assertions": [
            "Same-run partial refund chain connecting S16.2, S21.2, webhook settlement, journal debit/credit, entitlement retention, and commission reversal trace",
            "Commission adjustment replay returns identical adjustment ID without double reversal; validate_return checks refund correction 403/412/200; missing lookup == 404",
        ],
        "side_effect_controls": [
            "submit_calls == 1; journals +1; outbox +1; commission reversal idempotent across replay",
            "Active contract entitlement remains active for non-terminated duplicate-payment path (does NOT prove signing/delivery/activation non-duplication)",
        ],
        "unverified_scope": [
            "Full E2E-05 dual-contract termination axis, prepaid unearned revenue, tax, chargeback, policy A/B, and full E calculation",
            "Signing/delivery/activation non-duplication, approved accounting/commission policies, and real payment provider",
        ],
    },
}


# Grounded in docs/ux-v5/text/E2E.txt and project/reviews/2026-12-15-ux5/e2e-acceptance-plan.md.
JOURNEY_SPECS: dict[str, dict[str, Any]] = {
    "E2E-01": {
        "invariants": [
            "正常自動檢核不另外派八道人工關卡；制度要求的人員審查集中同頁或具體批次。",
            "沒有合適組合可以不承接／不推薦；若已付款由原款項處理，不偽造通過。",
            "同一客戶多契約並行；一個契約沒開通，不等於全部客戶服務都沒有。",
        ],
        "related_standalone_screen_probes": ["S00.2", "S02.1", "S03.1", "S15.1"],
        "nodes": [
            {
                "node_id": "E2E-01-N1",
                "axis": "main",
                "uc_refs": ["外部: LegendFlow", "UC-01"],
                "node_title": "完整註冊提交與同步檢核",
                "required_assertion": "收到完整提交建立唯一 Profile v1/v2；網站有資料但未到時由資訊重取原事件，不代上傳。",
                "responsible_tasks": ["UX5-PROFILE", "UX5-OPS"],
                "partial_probe_case_ids": [],
                "missing_gap": "僅有獨立唯讀探測 S00.2，缺同鏈受控瀏覽器收件與重取原同步事件實跑。",
            },
            {
                "node_id": "E2E-01-N2",
                "axis": "main",
                "uc_refs": ["UC-01", "UC-03"],
                "node_title": "核對資料與適配",
                "required_assertion": "符合必要承接條件；需釐清時客戶更正或專責例外處理後補回重評，無匹配不偽造通過。",
                "responsible_tasks": ["UX5-PROFILE", "UX5-CATALOG", "UX5-MATCH"],
                "partial_probe_case_ids": [],
                "missing_gap": "僅有獨立 S02.1/S03.1 局部探測，缺 S01.1/S01.2/S03.2 更正重審與同鏈銜接。",
            },
            {
                "node_id": "E2E-01-N3",
                "axis": "main",
                "uc_refs": ["UC-04", "UC-15"],
                "node_title": "契約、承接與付款",
                "required_assertion": "客簽先於盡調，公司承接、契約生效、收款與權益狀態獨立呈現；AML 限制與付款未知分別阻擋。",
                "responsible_tasks": ["UX5-SUBSCRIPTION", "UX5-AML", "UX5-LEDGER"],
                "partial_probe_case_ids": [],
                "missing_gap": "S04.1–S04.3 無註冊瀏覽器探測；UX5-LEDGER 對帳與付款確認待整合。",
            },
            {
                "node_id": "E2E-01-N4",
                "axis": "main",
                "uc_refs": ["UC-04"],
                "node_title": "啟用該契約權益並回執",
                "required_assertion": "生效與開通條件均成立才啟用單一契約權益並回執 LegendFlow；失敗不波及同一客戶另一有效契約。",
                "responsible_tasks": ["UX5-SUBSCRIPTION", "UX5-OPS"],
                "partial_probe_case_ids": [],
                "missing_gap": "缺同鏈權益同步回執、雙契約隔離與開通副作用計數原件（LegendFlow 未接線）。",
            },
        ],
        "exception_and_recovery_paths": [
            {
                "path_id": "E2E-01-X1",
                "scenario": "網站有資料但後台未同步",
                "expected_behavior": "資訊修復原同步事件並重取，不顯示後台代上傳。",
                "responsible_tasks": ["UX5-PROFILE", "UX5-OPS"],
                "partial_probe_case_ids": [],
                "missing_gap": "尚無註冊探測與實跑原件。",
            },
            {
                "path_id": "E2E-01-X2",
                "scenario": "需釐清／真內容錯誤更正",
                "expected_behavior": "送網站更正要求、客戶回傳新版、人員比較再核對；原審查不能自套。",
                "responsible_tasks": ["UX5-PROFILE", "UX5-MATCH"],
                "partial_probe_case_ids": [],
                "missing_gap": "尚無逐題差異與更正通知回執實跑原件。",
            },
            {
                "path_id": "E2E-01-X3",
                "scenario": "付款結果未知、重放回調或條件未成立",
                "expected_behavior": "保留各狀態並阻擋未確認權益啟用；查原筆確保最多一次收款與一次開通，另一有效契約不受損。",
                "responsible_tasks": ["UX5-SUBSCRIPTION", "UX5-LEDGER", "UX5-OPS"],
                "partial_probe_case_ids": [],
                "missing_gap": "尚無付款未知/重放與雙契約隔離瀏覽器原件。",
            },
        ],
    },
    "E2E-02": {
        "invariants": [
            "簽署成功自動發布，沒有再次人工點發布；任一實質改版都重新檢視。",
            "模型 pool 的交易績效不得當成會員實際績效。",
            "共同研究不按會員等級鎖報告；私密建議和持倉按對象隔離。",
        ],
        "related_standalone_screen_probes": ["S02.1", "S07.1", "S08.1", "S09.1", "S19.1"],
        "nodes": [
            {
                "node_id": "E2E-02-N1",
                "axis": "main",
                "uc_refs": ["外部: Pantheon", "UC-05"],
                "node_title": "決策收件、來源校驗與關聯研究",
                "required_assertion": "同事件同雜湊去重，異雜湊隔離；模型 pool 績效與會員實績分開。",
                "responsible_tasks": ["UX5-DECISION", "UX5-CATALOG"],
                "partial_probe_case_ids": [],
                "missing_gap": "S05.1/S05.2 無註冊瀏覽器探測（Pantheon 未接線）。",
            },
            {
                "node_id": "E2E-02-N2",
                "axis": "main",
                "uc_refs": ["UC-06"],
                "node_title": "報告實質檢視與可選外部編修",
                "required_assertion": "足以支持建議可採原稿；不足則原案補充或下載／外部編修／上傳並完整比較版差。",
                "responsible_tasks": ["UX5-RESEARCH"],
                "partial_probe_case_ids": [],
                "missing_gap": "S06.1/S06.2 無原生下載選檔與差異比較瀏覽器實跑原件。",
            },
            {
                "node_id": "E2E-02-N3",
                "axis": "main",
                "uc_refs": ["UC-07"],
                "node_title": "本人確認具體範圍、簽署核驗與自動發布",
                "required_assertion": "具資格人員核對正文／建議／通路／受眾政策並簽署，簽驗成功自動發布且無二次人工發布。",
                "responsible_tasks": ["UX5-RESEARCH", "UX5-PEOPLE"],
                "partial_probe_case_ids": [],
                "missing_gap": "S07.1 僅驗未驗證憑證停用簽署按鈕；缺合格簽署、簽署未知查原與自動發布實跑原件。",
            },
            {
                "node_id": "E2E-02-N4",
                "axis": "main",
                "uc_refs": ["UC-08", "UC-09", "UC-10"],
                "node_title": "按有效受眾交付共用完整研究＋私密建議",
                "required_assertion": "報告可讀後逐會員回執；兩級會員皆可讀共用研究，私密建議與持倉依對象隔離。",
                "responsible_tasks": ["UX5-DELIVERY", "UX5-MEMBER", "UX5-KPI"],
                "partial_probe_case_ids": [],
                "missing_gap": "僅有獨立 S08.1/S09.1 唯讀探測；缺同鏈交付、共用研究獨立於個別權益與 S10.1/S10.2 採納回報原件。",
            },
        ],
        "exception_and_recovery_paths": [
            {
                "path_id": "E2E-02-X1",
                "scenario": "來源衝突、過期、撤銷或非 UTF-8 編修檔",
                "expected_behavior": "隔離並重驗原案，不得倒填研究時間或借用舊簽。",
                "responsible_tasks": ["UX5-DECISION", "UX5-RESEARCH", "UX5-PEOPLE"],
                "partial_probe_case_ids": [],
                "missing_gap": "尚無註冊瀏覽器探測。",
            },
            {
                "path_id": "E2E-02-X2",
                "scenario": "簽署未知、發布不可讀或交付未知",
                "expected_behavior": "查原簽署／修原發布／查原交付，禁止重簽或重複發送。",
                "responsible_tasks": ["UX5-RESEARCH", "UX5-DELIVERY", "UX5-OPS"],
                "partial_probe_case_ids": [],
                "missing_gap": "尚無簽署／發布／交付副作用計數與恢復瀏覽器原件。",
            },
            {
                "path_id": "E2E-02-X3",
                "scenario": "已發布更正與撤回、單戶撤權",
                "expected_behavior": "形成新版重審重簽，保留歷史與影響通知；一戶撤權不影響他戶。",
                "responsible_tasks": ["UX5-DELIVERY", "UX5-MEMBER"],
                "partial_probe_case_ids": [],
                "missing_gap": "S08.2/S09.2 無註冊瀏覽器探測。",
            },
        ],
    },
    "E2E-03": {
        "invariants": [
            "客戶投資結果僅在可靠且用途適用時進內部評估；缺資料標未知。",
            "內部付費意願／底價不進例行對客訊息，實際費用、服務、期間與條件須清楚。",
            "只認領、群發或打未接電話不是實際促成，也不直接發獎金。",
        ],
        "related_standalone_screen_probes": ["S15.2", "S21.4"],
        "nodes": [
            {
                "node_id": "E2E-03-N1",
                "axis": "main",
                "uc_refs": ["UC-11"],
                "node_title": "來源事件、條件用途與服務容量檢核",
                "required_assertion": "符合條件才建唯一商機；不符轉履約／更正或不建商機，自動續約不製造業務任務。",
                "responsible_tasks": ["UX5-OPPORTUNITY"],
                "partial_probe_case_ids": [],
                "missing_gap": "S11.1–S11.3 無註冊瀏覽器探測。",
            },
            {
                "node_id": "E2E-03-N2",
                "axis": "main",
                "uc_refs": ["UC-12"],
                "node_title": "分派、聯絡與實際需求紀錄",
                "required_assertion": "保留完整分母（含未聯絡／拒絕／失敗）；認領本身不產生成交或獎金。",
                "responsible_tasks": ["UX5-ATTRIBUTION"],
                "partial_probe_case_ids": [],
                "missing_gap": "S12.1–S12.4 無註冊瀏覽器探測。",
            },
            {
                "node_id": "E2E-03-N3",
                "axis": "main",
                "uc_refs": ["UC-13"],
                "node_title": "方案或下期固定報價核准與客戶決定",
                "required_assertion": "只向客戶顯示核准固定費與條件；拒絕或未接受則原服務依原約留存。",
                "responsible_tasks": ["UX5-PRICING", "UX5-SERVICE"],
                "partial_probe_case_ids": [],
                "missing_gap": "S13.1–S13.3 無註冊瀏覽器探測。",
            },
            {
                "node_id": "E2E-03-N4",
                "axis": "main",
                "uc_refs": ["UC-04", "UC-15", "UC-21"],
                "node_title": "契約成立、收入成本、獎金結算與成熟名單成效",
                "required_assertion": "同源成熟 cohort 貫穿收入認列、成本、異人覆核獎金與 KPI 下鑽（分母完整）。",
                "responsible_tasks": ["UX5-SUBSCRIPTION", "UX5-LEDGER", "UX5-BONUS", "UX5-KPI"],
                "partial_probe_case_ids": [],
                "missing_gap": "缺成熟升級 cohort 共享 fixture（E2E-G06）、S15.3–S15.5 無探測；S15.2/S21.4 僅唯讀局部探測。",
            },
        ],
        "exception_and_recovery_paths": [
            {
                "path_id": "E2E-03-X1",
                "scenario": "缺資料、授權用途不符、價格／容量未核定",
                "expected_behavior": "標未知或草案，不得假設高獲利或自動漲價。",
                "responsible_tasks": ["UX5-OPPORTUNITY", "UX5-PRICING", "UX5-MEMBER"],
                "partial_probe_case_ids": [],
                "missing_gap": "尚無同鏈瀏覽器探測。",
            },
            {
                "path_id": "E2E-03-X2",
                "scenario": "客戶拒絕報價或搶派／離職歸因爭議",
                "expected_behavior": "原約依原價留存；爭議由異人裁定並保留完整歸屬歷史。",
                "responsible_tasks": ["UX5-PRICING", "UX5-ATTRIBUTION"],
                "partial_probe_case_ids": [],
                "missing_gap": "尚無同鏈瀏覽器探測。",
            },
            {
                "path_id": "E2E-03-X3",
                "scenario": "退款／拒付影響實現貢獻與獎金追調",
                "expected_behavior": "追調一次且保留原成熟期分母，不刪除失敗戶美化成果。",
                "responsible_tasks": ["UX5-BONUS", "UX5-LEDGER", "UX5-KPI"],
                "partial_probe_case_ids": [],
                "missing_gap": "待 UX5-LEDGER 與完整成熟 cohort 原件。",
            },
        ],
    },
    "E2E-04": {
        "invariants": [
            "年度回顧是履約；發現新需求才另連商機。",
            "轉派不把原案件標完成，也不任意重置總等待時間。",
            "內部筆記、對客摘要與受限調查資料分開。",
        ],
        "related_standalone_screen_probes": ["S14.2", "S21.4"],
        "nodes": [
            {
                "node_id": "E2E-04-N1",
                "axis": "main",
                "uc_refs": ["UC-14"],
                "node_title": "契約義務到期／客戶來訊分類原問題",
                "required_assertion": "跨通路重放不重複開案；履約與行政／客服共用同一原問題脈絡。",
                "responsible_tasks": ["UX5-SERVICE"],
                "partial_probe_case_ids": [],
                "missing_gap": "S14.1 無獨立 3 寬探測；S14.2 僅於 f4e9c65b Chrome 含 1440px service_flow。",
            },
            {
                "node_id": "E2E-04-N2",
                "axis": "main",
                "uc_refs": ["UC-14"],
                "node_title": "專業履約／研究解說與行政子任務分流",
                "required_assertion": "具資格顧問處理專業、財會／資訊／客服處理子任務；轉派不結案且保留總等待時間。",
                "responsible_tasks": ["UX5-SERVICE", "UX5-LEDGER", "UX5-REFUND"],
                "partial_probe_case_ids": [],
                "missing_gap": "缺跨部門子任務同輪多角色瀏覽器交接原件。",
            },
            {
                "node_id": "E2E-04-N3",
                "axis": "main",
                "uc_refs": ["UC-06", "UC-07", "UC-08"],
                "node_title": "新的個別投資建議檢視與簽署",
                "required_assertion": "新個別建議走 UC-06/07 檢視與簽署；既有研究解說直接引用有效研究不增無效站點。",
                "responsible_tasks": ["UX5-RESEARCH", "UX5-DELIVERY"],
                "partial_probe_case_ids": [],
                "missing_gap": "缺 S14.2 銜接 UC-06/07/08 之同鏈原件。",
            },
            {
                "node_id": "E2E-04-N4",
                "axis": "main",
                "uc_refs": ["UC-14", "UC-15", "UC-21"],
                "node_title": "對客回覆、可核驗解決結果與必要工時歸集",
                "required_assertion": "草稿作者不自核對客內容，未解同問題重開；工時與服務義務連結且未核定費率標未知。",
                "responsible_tasks": ["UX5-SERVICE", "UX5-LEDGER", "UX5-KPI"],
                "partial_probe_case_ids": [],
                "missing_gap": "S14.3 缺 3 寬完整覆蓋與實際費率核定（目前僅暫估成本 1160 TWD 畫面）。",
            },
        ],
        "exception_and_recovery_paths": [
            {
                "path_id": "E2E-04-X1",
                "scenario": "未解／同問題重開、投訴迴避與權限遮蔽",
                "expected_behavior": "沿原案時間線重開；原承辦不可自關申訴；受限 AML 原件不進一般客服頁。",
                "responsible_tasks": ["UX5-SERVICE"],
                "partial_probe_case_ids": [],
                "missing_gap": "f4e9c65b service_flow 含局部 1440px 重開／專責遮蔽，缺 3 寬、Edge 同版及多角色申訴迴避原件。",
            },
            {
                "path_id": "E2E-04-X2",
                "scenario": "對客送達未知或儲存進度版本衝突",
                "expected_behavior": "查原回執不重送；412 保留原狀態並提醒核對新版。",
                "responsible_tasks": ["UX5-SERVICE", "UX5-DELIVERY"],
                "partial_probe_case_ids": [],
                "missing_gap": "f4e9c65b service_flow 含 save_case_progress 412 局部驗證，缺對客送達未知與 3 寬雙瀏覽器原件。",
            },
        ],
    },
    "E2E-05": {
        "invariants": [
            "已終止但退款尚未完成是可存在且必須可見的狀態。",
            "正常原收款、重複收款、拒付與其他契約分清；不能一次關掉客戶所有服務。",
            "退款負向收入若已進計獎基礎，不再次扣同一退款。",
        ],
        "related_standalone_screen_probes": ["S16.2", "S21.2"],
        "nodes": [
            {
                "node_id": "E2E-05-N1",
                "axis": "intake",
                "uc_refs": ["UC-16"],
                "node_title": "受理原契約與原款項（區分終止退費／重複收款）",
                "required_assertion": "S16.1 明確選定原契約與原款項，區分終止退費、重複款與拒付。",
                "responsible_tasks": ["UX5-REFUND", "UX5-SUBSCRIPTION"],
                "partial_probe_case_ids": [],
                "missing_gap": "S16.1 無註冊瀏覽器探測；缺同客戶雙契約與重複款 UI 選取原件。",
            },
            {
                "node_id": "E2E-05-A1-N1",
                "axis": "axis_1_termination_entitlement",
                "uc_refs": ["UC-04", "UC-16"],
                "node_title": "軸一：終止生效日與相應權益停用",
                "required_assertion": "終止按生效日停止相應契約權益，不等待退款結果；不影響同一客戶其他有效契約。",
                "responsible_tasks": ["UX5-SUBSCRIPTION", "UX5-REFUND"],
                "partial_probe_case_ids": [],
                "missing_gap": "現有 E2E-05 局部鏈僅測重複款/部分退款保留 active 權益，未驗終止生效停權軸與雙契約隔離。",
            },
            {
                "node_id": "E2E-05-A1-N2",
                "axis": "axis_1_termination_entitlement",
                "uc_refs": ["UC-16"],
                "node_title": "軸一：重複收款維持原有效服務",
                "required_assertion": "重複款／溢收退回期間與結算後均維持原有效契約與權益 active。",
                "responsible_tasks": ["UX5-REFUND", "UX5-SUBSCRIPTION"],
                "partial_probe_case_ids": ["E2E-05"],
                "missing_gap": "局部驗證 settlement.json rights 為 active；仍缺 UI 跨頁雙契約對照與終止軸並列畫面。",
            },
            {
                "node_id": "E2E-05-A2-N1",
                "axis": "axis_2_refund_payout_reconciliation",
                "uc_refs": ["UC-16", "UC-15"],
                "node_title": "軸二：退費試算、履約會計政策與異人覆核",
                "required_assertion": "按已履約／未賺取預收／稅費／原發票試算並經 Maker≠Checker 核准；退回保留原狀態。",
                "responsible_tasks": ["UX5-REFUND", "UX5-LEDGER"],
                "partial_probe_case_ids": ["E2E-05"],
                "missing_gap": "局部 validate_return 僅測 API request_changes（403/412/200）；缺 UI 試算/審批與預收未賺收入、稅額拆分原件。",
            },
            {
                "node_id": "E2E-05-A2-N2",
                "axis": "axis_2_refund_payout_reconciliation",
                "uc_refs": ["UC-16", "UC-21"],
                "node_title": "軸二：查原退款／外部出款結果（未知待查不重退）",
                "required_assertion": "逾時維持原鍵與 reconciliation_required，查原確定回執才入帳，不得重送。",
                "responsible_tasks": ["UX5-REFUND", "UX5-OPS"],
                "partial_probe_case_ids": ["S16.2", "S21.2", "E2E-05"],
                "missing_gap": "局部驗證合成 submit_calls==1 與回調重播 duplicate；缺跨頁 UI 點擊查原與真金流／PG 持久層。",
            },
            {
                "node_id": "E2E-05-A2-N3",
                "axis": "axis_2_refund_payout_reconciliation",
                "uc_refs": ["UC-15", "UC-16", "UC-21"],
                "node_title": "軸二：對帳、憑證與原獎金追調",
                "required_assertion": "現金／應收／預收／收入／稅／費／獎金全對帳，負向收入不雙重扣 E，追調重播冪等。",
                "responsible_tasks": ["UX5-LEDGER", "UX5-BONUS", "UX5-KPI"],
                "partial_probe_case_ids": ["E2E-05"],
                "missing_gap": "局部驗證單筆 refund 分錄與獎金追調重播回同 ID；缺多契約、拒付 S16.3、跨月會計政策 A/B 與完整 E 計算。",
            },
        ],
        "exception_and_recovery_paths": [
            {
                "path_id": "E2E-05-X1",
                "scenario": "已終止但退款結果未知",
                "expected_behavior": "兩軸狀態並存且可見，不得為等退款延後終止或開啟重退。",
                "responsible_tasks": ["UX5-SUBSCRIPTION", "UX5-REFUND", "UX5-OPS"],
                "partial_probe_case_ids": [],
                "missing_gap": "未驗終止軸與未知退款並列畫面。",
            },
            {
                "path_id": "E2E-05-X2",
                "scenario": "Maker=Checker、過期版本 412、錯原發票或跨租戶 404",
                "expected_behavior": "拒絕且不改變原結算分錄或出款狀態。",
                "responsible_tasks": ["UX5-REFUND", "UX5-LEDGER"],
                "partial_probe_case_ids": ["E2E-05"],
                "missing_gap": "局部 API validate_return 覆蓋 403/412 與 missing 404；缺 UI 表單與錯原發票／拒付案例。",
            },
            {
                "path_id": "E2E-05-X3",
                "scenario": "雙回調／重播與明確失敗恢復",
                "expected_behavior": "重播只記一次入帳與一次獎金追調；明確失敗才依權限恢復。",
                "responsible_tasks": ["UX5-REFUND", "UX5-BONUS", "UX5-OPS"],
                "partial_probe_case_ids": ["E2E-05"],
                "missing_gap": "局部驗證回調重播 duplicate 與追調重播；缺明確失敗重試 UI 與拒付爭議回復。",
            },
        ],
    },
    "E2E-06": {
        "invariants": [
            "AML 調查／申報只有授權專責可看；一般工作頁只取得必要中性結論。",
            "離職撤權依生效時點立即生效，不等工作交接完。",
            "稽核獨立複查，改善單位提交證據不能自己關閉缺失。",
        ],
        "related_standalone_screen_probes": ["S17.3", "S18.3", "S19.1", "S20.1", "S21.2"],
        "nodes": [
            {
                "node_id": "E2E-06-N1",
                "axis": "main",
                "uc_refs": ["UC-17", "UC-18", "UC-19"],
                "node_title": "自動檢核與具體風險／例外判定",
                "required_assertion": "正常留結果不造多餘待辦；AML 來源故障不等於無風險，金融轉介不等於名單命中。",
                "responsible_tasks": ["UX5-AML", "UX5-COMPLIANCE", "UX5-PEOPLE"],
                "partial_probe_case_ids": [],
                "missing_gap": "S17.1/S17.2、S18.1/S18.2、S19.2/S19.3 無註冊瀏覽器探測。",
            },
            {
                "node_id": "E2E-06-N2",
                "axis": "main",
                "uc_refs": ["UC-17", "UC-18", "UC-19", "UC-21"],
                "node_title": "專責處置、影響範圍確認與立即撤權",
                "required_assertion": "限制範圍與解除條件明確；離職生效立即撤權且會話停用，不等交接完。",
                "responsible_tasks": ["UX5-AML", "UX5-COMPLIANCE", "UX5-PEOPLE", "UX5-OPS"],
                "partial_probe_case_ids": [],
                "missing_gap": "S21.1/S21.3 無探測；S17.3/S18.3/S19.1 僅唯讀局部探測，缺匯出下載隔離與離職撤權實跑。",
            },
            {
                "node_id": "E2E-06-N3",
                "axis": "main",
                "uc_refs": ["UC-20"],
                "node_title": "獨立抽查、缺失改善與複查關閉",
                "required_assertion": "母體完整封包抽樣，改善單位不可自關缺失，稽核獨立複查。",
                "responsible_tasks": ["UX5-AUDIT", "UX5-AUDIT-DEV-22"],
                "partial_probe_case_ids": [],
                "missing_gap": "S20.1 僅涵蓋母體補足與鎖定 3 樣本；S20.2/S20.3 改善與獨立關閉由 UX5-AUDIT-DEV-22 獨立追蹤，不併入本索引。",
            },
        ],
        "exception_and_recovery_paths": [
            {
                "path_id": "E2E-06-X1",
                "scenario": "未授權角色或跨租戶存取 AML／素材／人事／稽核",
                "expected_behavior": "直接 URL/API 與匯出下載皆拒絕，畫面清除敏感資料。",
                "responsible_tasks": ["UX5-AML", "UX5-COMPLIANCE", "UX5-PEOPLE", "UX5-AUDIT"],
                "partial_probe_case_ids": [],
                "missing_gap": "僅有各自獨立唯讀 403 探測；缺同鏈多角色瀏覽器與匯出下載隔離原件。",
            },
            {
                "path_id": "E2E-06-X2",
                "scenario": "查原中途權限撤回、補回／新證據重審",
                "expected_behavior": "立即清除舊敏感詳情，新證據滿足解除條件才恢復並保留歷史。",
                "responsible_tasks": ["UX5-OPS", "UX5-AML", "UX5-PEOPLE"],
                "partial_probe_case_ids": [],
                "missing_gap": "尚無同鏈瀏覽器探測。",
            },
        ],
    },
    "E2E-07": {
        "invariants": [
            "技術回覆沒收到，不代表外部事情沒發生。",
            "不得將未知改成失敗以開啟重扣、重退、重簽、重發按鈕。",
            "恢復之後原本的等待、失敗與修復成本仍可查。",
        ],
        "related_standalone_screen_probes": ["S16.2", "S21.2", "S08.1"],
        "nodes": [
            {
                "node_id": "E2E-07-N1",
                "axis": "main",
                "uc_refs": ["UC-04", "UC-07", "UC-08", "UC-16", "UC-21"],
                "node_title": "原動作送出但回覆不明（保留原識別與等待）",
                "required_assertion": "涵蓋簽署、付款、退款、交付、權益同步、網站通知六類副作用；保留原 request/idempotency 識別。",
                "responsible_tasks": ["UX5-OPS", "UX5-RESEARCH", "UX5-SUBSCRIPTION", "UX5-REFUND", "UX5-DELIVERY", "UX5-PROFILE"],
                "partial_probe_case_ids": [],
                "missing_gap": "僅有退款唯讀 S16.2/S21.2 局部探測；簽署、付款、交付、權益同步、網站通知與匹配/上傳遺失回應尚無同鏈原件。",
            },
            {
                "node_id": "E2E-07-N2",
                "axis": "main",
                "uc_refs": ["UC-21"],
                "node_title": "跨頁／重載／交接查詢原筆結果",
                "required_assertion": "服務重啟或重載後依原件與當前權限查回待決狀態；未知重查不得新增外部呼叫。",
                "responsible_tasks": ["UX5-OPS", "UX5-REFUND", "UX5-KPI"],
                "partial_probe_case_ids": [],
                "missing_gap": "缺多程序持久 DB 重啟查原、跨角色交接與焦點不搶回（1280/1440/1600＋實機 Edge）完整原件。",
            },
            {
                "node_id": "E2E-07-N3",
                "axis": "main",
                "uc_refs": ["UC-21"],
                "node_title": "確定結果分類與安全恢復",
                "required_assertion": "仍未知維持阻擋；已成功核驗補回；明確未成立才依當下權限修正恢復，並保留累積等待與修復成本。",
                "responsible_tasks": ["UX5-OPS", "UX5-REFUND", "UX5-RESEARCH", "UX5-DELIVERY", "UX5-KPI"],
                "partial_probe_case_ids": [],
                "missing_gap": "尚無六類副作用之完整 sent→unknown→queried/success/definitive_failure 原件與 KPI 成本連結。",
            },
        ],
        "exception_and_recovery_paths": [
            {
                "path_id": "E2E-07-X1",
                "scenario": "Timeout／408／5xx／查無收據",
                "expected_behavior": "不得當成失敗或換鍵重做；來源視圖未變不證明命令未提交。",
                "responsible_tasks": ["UX5-OPS", "UX5-MATCH", "UX5-RESEARCH"],
                "partial_probe_case_ids": [],
                "missing_gap": "E2E-G07 持久恢復缺口仍待修。",
            },
            {
                "path_id": "E2E-07-X2",
                "scenario": "412 新版本比較、403/404 撤權清除與移焦保護",
                "expected_behavior": "保留可用輸入但不自送；撤權清除資料；載入中主動移焦不搶回、原列消失不掉 BODY。",
                "responsible_tasks": ["UX5-OPS", "UX5-FOUNDATION"],
                "partial_probe_case_ids": [],
                "missing_gap": "缺完整 3 寬與 Windows Edge 實機焦點／雙容器捲動原件。",
            },
        ],
    },
}


def delegated_cards_for(case_id: str, owner_tasks: list[str]) -> list[str]:
    cards: list[str] = []
    if case_id.startswith("UX5-UC-15-") or case_id.startswith("S15."):
        cards.append("UX5-LEDGER")
    if case_id.startswith("UX5-UC-20-") or case_id.startswith("S20."):
        cards.append("UX5-AUDIT-DEV-22")
    if "UX5-UAT" not in cards:
        cards.append("UX5-UAT")
    return cards


def load_parent_dependencies() -> list[str]:
    data = decode_strict_json(UX5_TASKS_PATH.read_bytes())
    uat = next((t for t in data["tasks"] if t["id"] == "UX5-UAT"), None)
    require(uat is not None, "UX5-UAT not found in project/ux-v5-tasks.json")
    deps = uat["depends_on"]
    require(isinstance(deps, list) and len(deps) == 23, f"expected 23 UX5-UAT dependencies, got {len(deps)}")
    return list(deps)


def _load_common_state_names(screen_doc: dict[str, Any]) -> list[str]:
    states = [st["state"] for st in (screen_doc["screens"][0].get("common_state_applicability") or [])]
    require(len(states) == 11, f"expected 11 common states, got {len(states)}")
    return states


def load_ledger(repo_root: Path = ROOT) -> tuple[dict[str, dict[str, Any]], dict[str, str], str]:
    receipt = load_receipt_module(repo_root)
    raw = receipt.sources()
    rows = receipt.ledger(raw)
    source_hashes = {name: sha256_bytes(data) for name, data in raw.items()}

    expected_probe_keys = set(receipt.PROBES.keys()) | set(receipt.REFUND_CASES)
    require(
        set(PROBE_ASSERTION_SPECS.keys()) == expected_probe_keys,
        f"PROBE_ASSERTION_SPECS drift: diff={set(PROBE_ASSERTION_SPECS.keys()) ^ expected_probe_keys}",
    )
    require(
        set(JOURNEY_SPECS.keys()) == {f"E2E-{i:02d}" for i in range(1, 8)},
        "JOURNEY_SPECS must cover exact E2E-01..E2E-07",
    )

    flow_doc = decode_strict_json(raw[receipt.SOURCES[0]])
    screen_doc = decode_strict_json(raw[receipt.SOURCES[1]])
    _load_common_state_names(screen_doc)

    flow_index: dict[str, dict[str, Any]] = {}
    for flow in flow_doc["flows"]:
        normal = flow["normal_case"]
        steps = [
            {
                "step": s["step"],
                "screen": s["screen"],
                "actor": s["actor"],
                "action": s["action"],
                "assertion": s["assertion"],
            }
            for s in flow["expected_steps"]
        ]
        flow_index[normal["case_id"]] = {
            "flow_id": flow["flow_id"],
            "flow_title": flow["title"],
            "use_case": flow["use_case"],
            "source_path": flow["source_path"],
            "task_packet": flow["task_packet"],
            "trigger": flow["trigger"],
            "steps_detail": steps,
            "required_assertions": [s["assertion"] for s in steps],
            "expected_outcome": normal["expected_outcome"],
            "handoff": normal["handoff"],
            "required_business_evidence": flow["required_business_evidence"],
        }
        for exc in flow["exception_cases"]:
            flow_index[exc["case_id"]] = {
                "flow_id": flow["flow_id"],
                "flow_title": flow["title"],
                "use_case": flow["use_case"],
                "source_path": flow["source_path"],
                "task_packet": flow["task_packet"],
                "trigger": exc["trigger"],
                "steps_detail": steps,
                "required_assertions": [exc["expected_block_or_message"], exc["recovery_and_terminal_assertion"]],
                "expected_block_or_message": exc["expected_block_or_message"],
                "responsible_action_and_return": exc["responsible_action_and_return"],
                "recovery_and_terminal_assertion": exc["recovery_and_terminal_assertion"],
                "required_business_evidence": flow["required_business_evidence"],
            }

    screen_index: dict[str, dict[str, Any]] = {}
    for s in screen_doc["screens"]:
        screen_index[s["screen_id"]] = {
            "name": s["name"],
            "purpose": s["purpose"],
            "candidate_existing_routes": list(s.get("candidate_existing_routes") or []),
            "verified_product_route_and_mode": s.get("verified_product_route_and_mode"),
            "required_widths": [1280, 1440, 1600],
            "required_keyboard_check": True,
            "required_common_states_count": len(s.get("common_state_applicability") or []),
            "common_states": [st["state"] for st in (s.get("common_state_applicability") or [])],
            "specific_states": [st["state"] for st in (s.get("specific_states") or [])],
            "required_actions": [
                {
                    "label": a["label"],
                    "enabled_when": a["enabled_when"],
                    "postcondition": a["postcondition"],
                }
                for a in (s.get("actions") or [])
            ],
            "field_count": len(s.get("fields") or []),
            "browser_channels_required": list(ALLOWED_CHANNELS),
        }

    enriched: dict[str, dict[str, Any]] = {}
    for key, meta in rows.items():
        kind = meta["kind"]
        probe = receipt.PROBES.get(key)
        spec = PROBE_ASSERTION_SPECS.get(key)
        if probe is not None:
            registered_probe: dict[str, Any] | None = {
                "case_id": key,
                "test_id": probe.test_id,
                "entry": probe.entry,
                "scope": probe.scope,
                "same_revision_required": probe.same_revision,
                "fixture": probe.fixture,
                "verifier_symbol": spec["verifier_symbol"],
                "defined_http_statuses": list(spec["http_statuses_tested"]),
                "defined_keyboard_assertions": list(spec["keyboard_assertions_in_probe"]),
                "defined_assertions": list(spec["verified_assertions"]),
                "defined_side_effect_controls": list(spec["side_effect_controls"]),
                "partial_only": True,
                "__probe_meta__": {
                    "command": probe.command,
                    "evidence_stem": probe.evidence_stem,
                    "world": probe.world,
                },
            }
        elif key in receipt.REFUND_CASES:
            registered_probe = {
                "case_id": key,
                "test_id": "run.py::settle_refund",
                "entry": receipt.PROBES["S16.2"].entry,
                "scope": "partial_refund_chain",
                "same_revision_required": True,
                "fixture": "workbench",
                "verifier_symbol": spec["verifier_symbol"],
                "defined_http_statuses": list(spec["http_statuses_tested"]),
                "defined_keyboard_assertions": list(spec["keyboard_assertions_in_probe"]),
                "defined_assertions": list(spec["verified_assertions"]),
                "defined_side_effect_controls": list(spec["side_effect_controls"]),
                "partial_only": True,
                "__probe_meta__": None,
            }
        else:
            registered_probe = None

        owner_tasks = list(meta["owners"]) if kind == "journey" else [meta["owner"]]
        entry: dict[str, Any] = {
            "case_id": key,
            "kind": kind,
            "owner_tasks": owner_tasks,
            "source_meta": dict(meta),
            "registered_probe": registered_probe,
            "unverified_scope": (
                list(spec["unverified_scope"])
                if spec
                else ["No registered official browser or E2E probe"]
            ),
        }
        if kind in ("normal", "exception"):
            entry["flow_detail"] = flow_index[key]
        elif kind == "screen":
            entry["screen_requirements"] = screen_index[key]
        elif kind == "journey":
            entry["journey_base"] = {
                "name": meta["name"],
                "e2e_spec_ref": "docs/ux-v5/text/E2E.txt",
                "plan_ref": "project/reviews/2026-12-15-ux5/e2e-acceptance-plan.md",
                "owner_task_ids": owner_tasks,
            }
        enriched[key] = entry

    counts = Counter(item["kind"] for item in enriched.values())
    require(
        counts["normal"] == EXPECTED_COUNTS["normal"]
        and counts["exception"] == EXPECTED_COUNTS["exception"]
        and counts["screen"] == EXPECTED_COUNTS["screen"]
        and counts["journey"] == EXPECTED_COUNTS["journey"]
        and len(enriched) == EXPECTED_COUNTS["total"],
        f"unexpected ledger counts: {dict(counts)} total={len(enriched)}",
    )
    return enriched, source_hashes, receipt.DESIGN


def _public_registered_probe(meta: dict[str, Any]) -> dict[str, Any] | None:
    rp = meta["registered_probe"]
    if rp is None:
        return None
    return {k: v for k, v in rp.items() if k != "__probe_meta__"}


def _classify_observation(result: str, negative: bool, executed: int, reason: str | None) -> tuple[str, bool]:
    if result == "PASS" and not negative and executed == 1:
        return "partial_pass", True
    if result == "FAIL" and negative and executed == 1:
        # receipt.py proves the 13-vs-12 count and zero writes only for completed-count.
        if reason == NEGATIVE_COUNT_REASON:
            return "negative_expected_fail", True
        return "negative_unexpected_fail", True
    if result == "FAIL" and not negative and executed == 1:
        return "partial_fail", True
    if result == "BLOCKED" and executed == 0:
        return "blocked_zero_executed", False
    raise ValueError(f"invalid observation state combination: result={result!r} negative={negative!r} executed={executed!r}")


def _observation_profile_and_assertions(
    case_id: str,
    *,
    result: str,
    negative: bool,
    executed: int,
    reason: str | None,
    width_results: list[dict[str, Any]] | None,
    evidence_files: dict[str, str],
    tool_sha: str,
    repo_root: Path | None = None,
    recorded_profile: str | None = None,
) -> dict[str, Any]:
    spec = PROBE_ASSERTION_SPECS.get(case_id)
    if spec is None or executed == 0 or result in ("BLOCKED", "NOT_RUN"):
        return {
            "probe_revision_profile": "not_executed",
            "observed_http_statuses": [],
            "observed_assertions": [],
            "observed_side_effect_controls": [],
            "partially_observed_common_states": [],
            "four_side_effect_categories": _empty_four_categories(),
        }
    if negative and reason == NEGATIVE_COUNT_REASON:
        widths = "/".join(str(entry["width"]) for entry in width_results or []) + "x900"
        return {
            "probe_revision_profile": "negative_completed_count",
            "observed_http_statuses": [],
            "observed_assertions": [text.format(widths=widths) for text in spec["negative_assertions"]],
            "observed_side_effect_controls": [
                text.format(widths=widths) for text in spec["negative_side_effect_controls"]
            ],
            "partially_observed_common_states": [],
            "four_side_effect_categories": _empty_four_categories(),
        }
    if result == "FAIL":
        return {
            "probe_revision_profile": "negative_failed_before_count" if negative else "failed_probe",
            "observed_http_statuses": [],
            "observed_assertions": [],
            "observed_side_effect_controls": [],
            "partially_observed_common_states": [],
            "four_side_effect_categories": _empty_four_categories(),
        }
    if case_id == "S14.2":
        has_flow = "service-schedule-full-1440.png" in evidence_files
        if not has_flow:
            profile = "read_only_3width_only"
        else:
            strict = _tool_sha_has_service_paths(repo_root, tool_sha)
            if strict is True:
                profile = "read_only_3width_plus_service_flow_1440_strict"
            elif strict is False:
                profile = "read_only_3width_plus_service_flow_1440"
            elif recorded_profile in (
                "read_only_3width_plus_service_flow_1440",
                "read_only_3width_plus_service_flow_1440_strict",
            ):
                profile = recorded_profile
            else:
                profile = "read_only_3width_plus_service_flow_1440"
        variant = spec["variants"][profile]
        return {
            "probe_revision_profile": profile,
            "observed_http_statuses": list(variant["http_statuses_tested"]),
            "observed_assertions": list(variant["assertions"]),
            "observed_side_effect_controls": list(variant["side_effect_controls"]),
            "partially_observed_common_states": list(variant["partially_observed_common_states"]),
            "four_side_effect_categories": dict(spec["four_side_effect_categories"]),
        }
    return {
        "probe_revision_profile": "standard_partial_probe",
        "observed_http_statuses": list(spec["http_statuses_tested"]),
        "observed_assertions": list(spec["verified_assertions"]),
        "observed_side_effect_controls": list(spec["side_effect_controls"]),
        "partially_observed_common_states": list(spec["partially_observed_common_states"]),
        "four_side_effect_categories": dict(spec["four_side_effect_categories"]),
    }


def _execution_env_for_source_ref(source_ref: str) -> str:
    if source_ref.startswith("gh-actions://"):
        return "hosted_ci"
    return "synthetic_local"


def _width_results(raw_trace: bytes, case_id: str, *, result: str, reason: str | None) -> list[dict[str, Any]]:
    """Read what an official trace says about each width, without crediting what receipt.py did not verify."""
    checks = decode_strict_json(raw_trace)["checks"]
    # A stalled or timed-out width stops receipt.py before it verifies the other widths.
    stopped = any(check.get("result") == "FAIL" and "failure" in check for check in checks)
    entries = []
    for check in checks:
        status, failures = "UNVERIFIED", []
        if case_id == "S00.1":
            # browser.mjs keeps one reason for the whole run, not a result per width.
            if result == "PASS":
                status = "PASS"
            elif reason == NEGATIVE_COUNT_REASON:
                status, failures = "FAIL", [NEGATIVE_COUNT_REASON]
        elif check["result"] == "FAIL" and "failure" in check:
            if result == "BLOCKED":
                status, failures = "INTERRUPTED", [f"{check['failure']} after {len(check['steps'])} steps"]
            else:
                status, failures = "FAIL", [f"{check['stage']} {check['failure']}"]
        elif not stopped:
            status, failures = check["result"], list(check.get("failures") or [])
        entries.append({"width": check["width"], "result": status, "failures": failures})
    return entries


def _reject_skip_marker(raw_trace: bytes, case_id: str, name: str) -> None:
    """Apply receipt.py's skip rule to interrupted traces too; it returns BLOCKED before reaching that rule."""
    trace = decode_strict_json(raw_trace)
    require(not any(key in part for part in (trace, *trace["checks"]) for key in ("skip", "skipped")),
            f"{case_id}: skip marker in {name}")


def _import_width_results(folder: Path, meta: dict[str, Any], case_row: dict[str, Any]) -> list[dict[str, Any]] | None:
    if meta["kind"] != "screen":
        return None
    if not case_row["evidence"]:
        return []
    name = f"{meta['registered_probe']['__probe_meta__']['evidence_stem']}.json"
    raw = (folder / name).read_bytes()
    require(sha256_bytes(raw) == case_row["evidence"][name], f"{case_row['case_id']}: {name} changed after verification")
    _reject_skip_marker(raw, case_row["case_id"], name)
    return _width_results(raw, case_row["case_id"], result=case_row["result"], reason=case_row["reason"])


def _captured_widths(obs: dict[str, Any]) -> list[int]:
    """Widths in the trace that also have a screenshot whose size receipt.py checked."""
    return [
        entry["width"]
        for entry in obs["width_results"] or []
        if any(name.endswith(f"-{entry['width']}.png") for name in obs["evidence_files"])
    ]


def _widths_covered_by_obs(obs: dict[str, Any]) -> list[int]:
    return _captured_widths(obs) if obs["executed"] == 1 else []


def _width_shortfall_notes(obs: dict[str, Any]) -> list[str]:
    """Say, per run, which widths have no executed observation and why."""
    recorded = {entry["width"]: entry for entry in obs["width_results"] or []}
    covered = _widths_covered_by_obs(obs)
    notes = []
    for width in PROBE_WIDTHS:
        if width in covered:
            continue
        entry = recorded.get(width)
        if entry is None:
            cause = f"trace 未到達（{obs['reason']}）"
        elif entry["result"] == "INTERRUPTED":
            cause = f"受阻中斷（{'、'.join(entry['failures'])}）"
        elif obs["executed"] == 0:
            cause = "該輪受阻，正式校驗器未核實此寬度"
        else:
            cause = f"無該寬度畫面原件（{'、'.join(entry['failures']) or obs['reason']}）"
        notes.append(f"{width}px 於 {obs['run_id']}：{cause}，不計為已驗")
    return notes


def validate_exact_selected_ids(selected: Any, ledger_rows: dict[str, dict[str, Any]]) -> list[str]:
    require(isinstance(selected, list) and len(selected) > 0, "selected must be a non-empty list")
    seen: set[str] = set()
    normalized: list[str] = []
    for item in selected:
        require(isinstance(item, str) and item, f"invalid case ID: {item!r}")
        require(item in ledger_rows, f"unknown, truncated, shorthand, or prefix-confused case ID: {item!r}")
        require(item not in seen, f"duplicate selected case ID: {item!r}")
        seen.add(item)
        normalized.append(item)
    return normalized


def _validate_receipt_prechecks(
    raw_receipt_bytes: bytes,
    entry: dict[str, Any],
    ledger_rows: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    receipt_sha256 = entry["receipt_sha256"]
    require(isinstance(receipt_sha256, str) and bool(SHA256_RE.fullmatch(receipt_sha256)),
            f"receipt_sha256 must be 64-char lowercase hex: {receipt_sha256!r}")
    actual_digest = sha256_bytes(raw_receipt_bytes)
    require(actual_digest == receipt_sha256,
            f"receipt digest mismatch for {entry.get('label')}: expected {receipt_sha256}, actual {actual_digest}")

    recorded = decode_strict_json(raw_receipt_bytes)
    require(isinstance(recorded, dict), "receipt JSON root must be an object")
    require(recorded.get("schema") == RECEIPT_SCHEMA,
            f"unsupported or non-official receipt schema: {recorded.get('schema')!r}")
    require(recorded.get("coverage") == "PARTIAL",
            f"unexpected coverage claim (official verifier outputs PARTIAL only): {recorded.get('coverage')!r}")
    require(recorded.get("acceptance") == "NOT_RUN",
            f"receipt cannot self-grant acceptance: {recorded.get('acceptance')!r}")

    binding = recorded.get("binding")
    require(isinstance(binding, dict), "receipt missing binding object")
    for field in ("product_sha", "tool_sha", "run_id", "channel", "negative"):
        require(binding.get(field) == entry[field],
                f"binding.{field} mismatch: receipt={binding.get(field)!r} caller={entry[field]!r}")
    require(binding.get("selected") == entry["selected"],
            "binding.selected mismatch with caller selected list")
    require(recorded.get("selected") == entry["selected"],
            "receipt.selected mismatch with caller selected list")

    cases = recorded.get("cases")
    require(isinstance(cases, list) and len(cases) == EXPECTED_COUNTS["total"],
            f"receipt must contain exactly {EXPECTED_COUNTS['total']} case rows, got {len(cases) if isinstance(cases, list) else type(cases).__name__}")

    seen_ids: set[str] = set()
    for row in cases:
        require(isinstance(row, dict), "case row must be an object")
        cid = row.get("case_id")
        require(isinstance(cid, str) and cid in ledger_rows,
                f"unknown, truncated, or prefix-confused case_id in receipt: {cid!r}")
        require(cid not in seen_ids, f"duplicate case_id in receipt: {cid}")
        seen_ids.add(cid)
        for id_field in ("product_sha", "tool_sha", "run_id"):
            require(row.get(id_field) == entry[id_field],
                    f"case {cid} {id_field} mismatch: row={row.get(id_field)!r} caller={entry[id_field]!r}")
        skipped = row.get("skipped")
        executed = row.get("executed")
        require(is_exact_int(skipped) and skipped == 0,
                f"case {cid} has skipped={skipped!r}; skipped cases are rejected")
        require(is_exact_int(executed) and executed in (0, 1),
                f"case {cid} has invalid executed={executed!r}")
        result = row.get("result")
        require(result in ALLOWED_OBSERVATION_RESULTS,
                f"case {cid} has invalid result={result!r}")
        if result in ("PASS", "FAIL"):
            require(executed == 1, f"case {cid} marked {result} with executed={executed}")
        if result in ("NOT_RUN", "BLOCKED"):
            require(executed == 0, f"case {cid} marked {result} with executed={executed}")
    require(seen_ids == set(ledger_rows.keys()), "receipt case_id set does not match official 355-row ledger")

    totals = recorded.get("totals")
    require(isinstance(totals, dict) and set(totals.keys()) == set(ALLOWED_OBSERVATION_RESULTS),
            f"receipt totals must be an object with keys {ALLOWED_OBSERVATION_RESULTS}")
    require(all(is_exact_int(v) and v >= 0 for v in totals.values()),
            "receipt totals values must be non-negative exact integers")
    require(sum(totals.values()) == EXPECTED_COUNTS["total"],
            f"receipt totals sum must equal {EXPECTED_COUNTS['total']}, got {sum(totals.values())}")
    return recorded


def _run_official_verifier(
    checkout_root: Path,
    folder: Path,
    product_sha: str,
    tool_sha: str,
    run_id: str,
    channel: str,
    negative: bool,
    selected: list[str],
    receipt_sha256: str,
) -> dict[str, Any]:
    script = """
import json, sys
from pathlib import Path
checkout = Path(sys.argv[1])
payload = json.loads(sys.argv[2])
sys.path.insert(0, str(checkout / "tests/e2e/ux5_uat"))
import receipt
context, rows = receipt.binding(
    payload["product_sha"],
    payload["tool_sha"],
    payload["run_id"],
    payload["channel"],
    payload["negative"],
)
context["selected"] = payload["selected"]
receipt.validate_selection(context, payload["selected"])
verified = receipt.verify(
    Path(payload["folder"]),
    payload["receipt_sha256"],
    context,
    rows,
    payload["selected"],
)
print(json.dumps(verified, ensure_ascii=False))
"""
    payload = json.dumps(
        {
            "folder": str(folder.resolve()),
            "product_sha": product_sha,
            "tool_sha": tool_sha,
            "run_id": run_id,
            "channel": channel,
            "negative": negative,
            "selected": selected,
            "receipt_sha256": receipt_sha256,
        },
        ensure_ascii=False,
    )
    proc = subprocess.run(
        [sys.executable, "-c", script, str(checkout_root), payload],
        cwd=checkout_root,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise ValueError(f"official receipt.py verification failed (tool_sha={tool_sha}): {detail}")
    return decode_strict_json(proc.stdout)


def _can_reuse_repo_checkout(repo_root: Path, tool_sha: str) -> bool:
    head = git_cmd(repo_root, "rev-parse", "HEAD").decode("utf-8").strip()
    if head != tool_sha:
        return False
    check_paths = [
        "tests/e2e/ux5_uat",
        "project/reviews/2026-12-15-ux5",
    ]
    status = git_cmd(repo_root, "status", "--porcelain", "--", *check_paths).decode("utf-8").strip()
    return status == ""


def _create_tool_checkout(repo_root: Path, tool_sha: str, temp_dir: Path) -> Path:
    common_dir = Path(git_cmd(repo_root, "rev-parse", "--git-common-dir").decode("utf-8").strip())
    if not common_dir.is_absolute():
        common_dir = (repo_root / common_dir).resolve()
    dest = temp_dir / f"tool-{tool_sha[:12]}"
    git_cmd(repo_root, "clone", "--local", "--shared", "--no-checkout", "--quiet", str(common_dir), str(dest))
    git_cmd(dest, "checkout", "--quiet", "--detach", tool_sha)
    return dest


def verify_and_import_receipt(
    entry: dict[str, Any],
    ledger_rows: dict[str, dict[str, Any]],
    *,
    repo_root: Path = ROOT,
    checkout_cache: dict[str, Path] | None = None,
    temp_root: Path | None = None,
) -> dict[str, Any]:
    require(isinstance(entry, dict), "manifest receipt entry must be an object")
    required_fields = (
        "label",
        "source_ref",
        "folder",
        "product_sha",
        "tool_sha",
        "run_id",
        "channel",
        "negative",
        "selected",
        "receipt_sha256",
    )
    for field in required_fields:
        require(field in entry, f"manifest receipt entry missing required field: {field}")

    label = entry["label"]
    source_ref = entry["source_ref"]
    require(isinstance(label, str) and label.strip(), f"invalid label: {label!r}")
    require(isinstance(source_ref, str) and source_ref.strip(), f"invalid source_ref: {source_ref!r}")
    require(not source_ref.startswith("/home/"), f"source_ref must be portable (not a local home path): {source_ref!r}")

    product_sha = verify_git_commit(repo_root, entry["product_sha"], "product_sha")
    tool_sha = verify_git_commit(repo_root, entry["tool_sha"], "tool_sha")
    run_id = entry["run_id"]
    channel = entry["channel"]
    negative = entry["negative"]
    require(isinstance(run_id, str) and bool(RUN_ID_RE.fullmatch(run_id)), f"invalid run_id: {run_id!r}")
    require(channel in ALLOWED_CHANNELS, f"invalid channel: {channel!r}")
    require(type(negative) is bool, f"negative must be bool: {negative!r}")
    selected = validate_exact_selected_ids(entry["selected"], ledger_rows)

    folder = Path(entry["folder"])
    require(folder.exists() and folder.is_dir() and not folder.is_symlink(), f"evidence folder missing or symlink: {folder}")
    receipt_path = folder / "receipt.json"
    require(receipt_path.is_file() and not receipt_path.is_symlink() and receipt_path.stat().st_size > 0,
            f"missing, empty, or symlinked receipt.json in {folder}")
    raw_receipt = receipt_path.read_bytes()

    normalized_entry = dict(entry, product_sha=product_sha, tool_sha=tool_sha, selected=selected)
    _validate_receipt_prechecks(raw_receipt, normalized_entry, ledger_rows)

    if checkout_cache is not None and tool_sha in checkout_cache:
        checkout_root = checkout_cache[tool_sha]
        verified = _run_official_verifier(
            checkout_root, folder, product_sha, tool_sha, run_id, channel, negative, selected, entry["receipt_sha256"]
        )
    elif _can_reuse_repo_checkout(repo_root, tool_sha):
        if checkout_cache is not None:
            checkout_cache[tool_sha] = repo_root
        verified = _run_official_verifier(
            repo_root, folder, product_sha, tool_sha, run_id, channel, negative, selected, entry["receipt_sha256"]
        )
    elif temp_root is not None:
        checkout_root = _create_tool_checkout(repo_root, tool_sha, temp_root)
        if checkout_cache is not None:
            checkout_cache[tool_sha] = checkout_root
        verified = _run_official_verifier(
            checkout_root, folder, product_sha, tool_sha, run_id, channel, negative, selected, entry["receipt_sha256"]
        )
    else:
        with TemporaryDirectory(prefix="ux5-tool-verify-") as tmp:
            checkout_root = _create_tool_checkout(repo_root, tool_sha, Path(tmp))
            verified = _run_official_verifier(
                checkout_root, folder, product_sha, tool_sha, run_id, channel, negative, selected, entry["receipt_sha256"]
            )

    executed_total = sum(row["executed"] for row in verified["cases"])
    skipped_total = sum(row["skipped"] for row in verified["cases"])
    require(skipped_total == 0, f"verified receipt unexpectedly contains skipped={skipped_total}")

    selected_set = set(selected)
    for row in verified["cases"]:
        if row["case_id"] in selected_set:
            row["width_results"] = _import_width_results(folder, ledger_rows[row["case_id"]], row)

    binding = verified["binding"]
    return {
        "label": label,
        "source_ref": source_ref,
        "product_sha": binding["product_sha"],
        "tool_sha": binding["tool_sha"],
        "design_sha": binding["design_sha"],
        "run_id": binding["run_id"],
        "tenant_id": binding["tenant_id"],
        "channel": binding["channel"],
        "negative": binding["negative"],
        "provider_mode": binding["provider_mode"],
        "persistence_mode": binding["persistence_mode"],
        "fixture_sha256": binding["fixture_sha256"],
        "source_sha256": binding["source_sha256"],
        "receipt_sha256": entry["receipt_sha256"],
        "verifier": f"tests/e2e/ux5_uat/receipt.py@{binding['tool_sha']}",
        "selected": verified["selected"],
        "commands": verified["commands"],
        "problem": verified["problem"],
        "totals": verified["totals"],
        "executed_total": executed_total,
        "skipped_total": skipped_total,
        "coverage": verified["coverage"],
        "acceptance": verified["acceptance"],
        "result": verified["result"],
        "exit_code": verified["exit_code"],
        "cases": verified["cases"],
    }


def evaluate_same_version_acceptance(runs: list[dict[str, Any]], target_sha: str | None) -> dict[str, Any]:
    """Never stitch multiple product SHAs or multiple runs into full acceptance."""
    if not target_sha:
        return {
            "eligible": False,
            "target_sha": None,
            "reason": "no operational_acceptance_sha requested; parent UX5-UAT retains acceptance gate",
        }
    require(isinstance(target_sha, str) and bool(FULL_SHA_RE.fullmatch(target_sha)),
            f"operational_acceptance_sha must be 40-char lowercase hex: {target_sha!r}")
    matching = [
        run for run in runs
        if run["product_sha"] == target_sha
        and not run["negative"]
        and run["coverage"] == "FULL"
        and run["acceptance"] == "PASS"
        and run["skipped_total"] == 0
        and run["totals"].get("PASS") == EXPECTED_COUNTS["total"]
        and run["result"] == "PASS"
    ]
    if len(matching) == 1:
        return {"eligible": True, "target_sha": target_sha, "run_id": matching[0]["run_id"], "reason": "single full verified run"}
    distinct_shas = sorted({run["product_sha"] for run in runs})
    return {
        "eligible": False,
        "target_sha": target_sha,
        "distinct_product_shas": distinct_shas,
        "run_count": len(runs),
        "reason": "cannot grant same-version acceptance from partial probes, negative runs, skipped cases, or stitched multi-version/multi-run receipts",
    }


def reproducible_command_for(case_id: str, kind: str, product_sha: str = "<INTEGRATED_DEV_SHA>") -> str:
    slug = case_id.lower().replace(".", "-")
    if kind in ("normal", "exception", "journey"):
        return (
            f"python3 tests/e2e/ux5_uat/run.py artifacts/ux5-{slug} "
            f"--product-sha {product_sha} --tool-sha {product_sha} "
            f"--run-id ux5-{slug}-01 --case {case_id}"
        )
    return (
        f"python3 tests/e2e/ux5_uat/run.py artifacts/ux5-{slug} "
        f"--product-sha {product_sha} --tool-sha {product_sha} "
        f"--run-id ux5-{slug}-01 --case {case_id} --channel chrome"
    )


def _expected_acceptance_gate() -> dict[str, Any]:
    return {
        "operational_acceptance_sha": None,
        "ux_v5_acceptance_report": None,
        "parent_acceptance_granted": False,
        "same_version_same_run_full_acceptance": False,
        "non_qualifying_signals_excluded": list(NON_QUALIFYING_SIGNALS),
        "reason": ACCEPTANCE_GATE_REASON,
    }


def _build_by_product_sha(run_summaries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    by_product_sha: dict[str, dict[str, Any]] = {}
    for run in run_summaries:
        psha = run["product_sha"]
        bucket = by_product_sha.setdefault(
            psha,
            {
                "product_sha": psha,
                "run_count": 0,
                "channels": [],
                "run_ids": [],
                "runs": [],
                "same_run_complete": False,
                "can_stitch_runs_for_acceptance": False,
                "note": "Each run is recorded separately; partial probes across runs or channels cannot be combined into a full acceptance pass.",
            },
        )
        bucket["run_count"] += 1
        if run["channel"] not in bucket["channels"]:
            bucket["channels"].append(run["channel"])
        bucket["run_ids"].append(run["run_id"])
        bucket["runs"].append(
            {
                "label": run["label"],
                "run_id": run["run_id"],
                "tool_sha": run["tool_sha"],
                "channel": run["channel"],
                "negative": run["negative"],
                "selected": list(run["selected"]),
                "totals": dict(run["totals"]),
                "executed_total": run["executed_total"],
                "skipped_total": run["skipped_total"],
                "result": run["result"],
                "exit_code": run["exit_code"],
                "receipt_sha256": run["receipt_sha256"],
                "source_ref": run["source_ref"],
            }
        )
    return dict(sorted(by_product_sha.items()))


def _build_journey_detail(
    cid: str,
    meta: dict[str, Any],
    obs: list[dict[str, Any]],
    passed_probe_cases: set[str],
) -> dict[str, Any]:
    spec = JOURNEY_SPECS[cid]
    nodes_out = []
    for node in spec["nodes"]:
        active_probes = [p for p in node["partial_probe_case_ids"] if p in passed_probe_cases]
        nodes_out.append(
            {
                "node_id": node["node_id"],
                "axis": node["axis"],
                "uc_refs": list(node["uc_refs"]),
                "node_title": node["node_title"],
                "required_assertion": node["required_assertion"],
                "responsible_tasks": list(node["responsible_tasks"]),
                "partial_probe_case_ids": list(node["partial_probe_case_ids"]),
                "observed_partial_probes": active_probes,
                "status": "PARTIAL_ONLY" if active_probes else "NOT_RUN",
                "missing_gap": node["missing_gap"],
            }
        )
    exc_out = []
    for path in spec["exception_and_recovery_paths"]:
        active_probes = [p for p in path["partial_probe_case_ids"] if p in passed_probe_cases]
        exc_out.append(
            {
                "path_id": path["path_id"],
                "scenario": path["scenario"],
                "expected_behavior": path["expected_behavior"],
                "responsible_tasks": list(path["responsible_tasks"]),
                "partial_probe_case_ids": list(path["partial_probe_case_ids"]),
                "observed_partial_probes": active_probes,
                "status": "PARTIAL_ONLY" if active_probes else "NOT_RUN",
                "missing_gap": path["missing_gap"],
            }
        )
    pass_obs = [o for o in obs if o["observation_kind"] == "partial_pass"]
    current_partial_assertions = list(
        dict.fromkeys(a for o in pass_obs for a in o["observed_assertions"])
    )
    return {
        "name": meta["journey_base"]["name"],
        "e2e_spec_ref": meta["journey_base"]["e2e_spec_ref"],
        "plan_ref": meta["journey_base"]["plan_ref"],
        "owner_task_ids": list(meta["journey_base"]["owner_task_ids"]),
        "invariants": list(spec["invariants"]),
        "related_standalone_screen_probes": list(spec["related_standalone_screen_probes"]),
        "nodes": nodes_out,
        "exception_and_recovery_paths": exc_out,
        "current_partial_assertions": current_partial_assertions,
        "full_journey_verified": False,
    }


def _build_screen_gap_detail(cid: str, meta: dict[str, Any], obs: list[dict[str, Any]]) -> dict[str, Any]:
    req = meta["screen_requirements"]
    spec = PROBE_ASSERTION_SPECS.get(cid)
    pass_obs = [o for o in obs if o["observation_kind"] == "partial_pass"]

    widths_map: dict[str, list[dict[str, Any]]] = {"1280": [], "1440": [], "1600": []}
    for o in obs:
        env = _execution_env_for_source_ref(o["source_ref"])
        by_width = {entry["width"]: entry for entry in o["width_results"] or []}
        for w in _widths_covered_by_obs(o):
            widths_map[str(w)].append(
                {
                    "product_sha": o["product_sha"],
                    "tool_sha": o["tool_sha"],
                    "run_id": o["run_id"],
                    "channel": o["channel"],
                    "execution_env": env,
                    "result": o["result"],
                    "width_result": by_width[w]["result"],
                    "width_failures": list(by_width[w]["failures"]),
                    "negative": o["negative"],
                    "probe_revision_profile": o["probe_revision_profile"],
                }
            )
    missing_width_notes = [
        f"{w}px 尚缺完整 11 共用狀態與全互動模式驗證"
        for w in ("1280", "1440", "1600")
    ]
    for o in obs:
        missing_width_notes.extend(_width_shortfall_notes(o))
    if cid == "S14.2" and any(
        o["probe_revision_profile"] in (
            "read_only_3width_plus_service_flow_1440",
            "read_only_3width_plus_service_flow_1440_strict",
        )
        for o in pass_obs
    ):
        missing_width_notes.append("service_flow（26 截圖／13 寫入／4 故障）僅執行於 1440px，1280px 與 1600px 未跑")

    observed_keyboard = list(spec["keyboard_assertions_in_probe"]) if (spec and pass_obs) else []
    missing_keyboard = [
        "完整 Tab/Shift+Tab 遍歷與焦點可見",
        "抽屜/返回原列焦點恢復與載入中不搶焦",
        "Escape/表單錯誤焦點與雙容器捲動",
    ]
    if not observed_keyboard:
        missing_keyboard.insert(0, "目前無已執行 PASS 探測含鍵盤操作斷言")

    all_11_states = list(req["common_states"])
    partial_states_set = {
        st
        for o in pass_obs
        for st in _observation_profile_and_assertions(
            cid,
            result=o["result"],
            negative=o["negative"],
            executed=o["executed"],
            reason=o["reason"],
            width_results=o["width_results"],
            evidence_files=o["evidence_files"],
            tool_sha=o["tool_sha"],
            recorded_profile=o["probe_revision_profile"],
        )["partially_observed_common_states"]
    }
    partially_observed_states = [st for st in all_11_states if st in partial_states_set]
    unverified_states = [st for st in all_11_states if st not in partial_states_set]

    by_sha: dict[str, dict[str, Any]] = {}
    for o in pass_obs:
        psha = o["product_sha"]
        env = _execution_env_for_source_ref(o["source_ref"])
        entry = by_sha.setdefault(
            psha,
            {
                "product_sha": psha,
                "chrome_hosted_run_ids": [],
                "msedge_hosted_run_ids": [],
                "msedge_physical_desktop_run_ids": [],
                "synthetic_local_run_ids": [],
                "has_both_chrome_and_hosted_edge_same_sha": False,
            },
        )
        if env == "hosted_ci":
            if o["channel"] == "chrome":
                entry["chrome_hosted_run_ids"].append(o["run_id"])
            elif o["channel"] == "msedge":
                entry["msedge_hosted_run_ids"].append(o["run_id"])
        else:
            entry["synthetic_local_run_ids"].append(o["run_id"])
    for entry in by_sha.values():
        entry["has_both_chrome_and_hosted_edge_same_sha"] = bool(
            entry["chrome_hosted_run_ids"] and entry["msedge_hosted_run_ids"]
        )
    by_sha = dict(sorted(by_sha.items()))

    chrome_pass_shas = sorted({o["product_sha"] for o in pass_obs if o["channel"] == "chrome"})
    hosted_edge_pass_shas = sorted(
        {
            o["product_sha"]
            for o in pass_obs
            if o["channel"] == "msedge" and _execution_env_for_source_ref(o["source_ref"]) == "hosted_ci"
        }
    )
    same_sha_dual = any(v["has_both_chrome_and_hosted_edge_same_sha"] for v in by_sha.values())
    split_sha_only = bool(chrome_pass_shas and hosted_edge_pass_shas and not same_sha_dual)

    return {
        "widths": {
            "1280": widths_map["1280"],
            "1440": widths_map["1440"],
            "1600": widths_map["1600"],
            "all_3_widths_full_mode_verified": False,
            "missing_width_notes": missing_width_notes,
        },
        "keyboard": {
            "observed_keyboard_actions": observed_keyboard,
            "full_keyboard_verified": False,
            "missing_keyboard_checks": missing_keyboard,
        },
        "common_states": {
            "required_count": len(all_11_states),
            "all_11_states": all_11_states,
            "partially_observed_states": partially_observed_states,
            "unverified_states": unverified_states,
            "all_11_states_verified": False,
        },
        "browsers_and_environments": {
            "by_product_sha": by_sha,
            "chrome_pass_product_shas": chrome_pass_shas,
            "hosted_msedge_pass_product_shas": hosted_edge_pass_shas,
            "same_product_sha_dual_browser_verified": same_sha_dual,
            "split_sha_chrome_and_hosted_edge_only": split_sha_only,
            "hosted_ci_only": bool(pass_obs) and all(
                _execution_env_for_source_ref(o["source_ref"]) == "hosted_ci" for o in pass_obs
            ),
            "physical_windows_edge_verified": False,
            "windows_edge_physical_entry": WINDOWS_EDGE_PHYSICAL_ENTRY,
            "windows_edge_physical_readme": WINDOWS_EDGE_PHYSICAL_README,
            "ux4_uat_entry_preserved": True,
        },
    }


def _build_case_record(
    cid: str,
    meta: dict[str, Any],
    obs: list[dict[str, Any]],
    design_sha: str,
    passed_probe_cases: set[str],
) -> dict[str, Any]:
    kind = meta["kind"]
    has_probe = meta["registered_probe"] is not None
    delegated = delegated_cards_for(cid, meta["owner_tasks"])

    obs_counts = {
        "total": len(obs),
        "pass": sum(1 for o in obs if o["observation_kind"] == "partial_pass"),
        "fail": sum(1 for o in obs if o["observation_kind"] == "partial_fail"),
        "negative_fail": sum(1 for o in obs if o["observation_kind"] == "negative_expected_fail"),
        "negative_unexpected_fail": sum(1 for o in obs if o["observation_kind"] == "negative_unexpected_fail"),
        "blocked": sum(1 for o in obs if o["observation_kind"] == "blocked_zero_executed"),
    }
    has_verified_partial_obs = obs_counts["pass"] > 0
    executed_count = sum(o["executed"] for o in obs)
    skipped_count = sum(o["skipped"] for o in obs)

    blocked_reasons = [
        f"{o['run_id']}: {o['reason']}" for o in obs if o["observation_kind"] == "blocked_zero_executed"
    ]
    fail_reasons = [
        f"{o['run_id']}: {o['reason']}" for o in obs if o["observation_kind"] == "partial_fail"
    ]
    negative_fail_reasons = [
        f"{o['run_id']}: {o['reason']}" for o in obs if o["observation_kind"] == "negative_expected_fail"
    ]
    negative_unexpected_fail_reasons = [
        f"{o['run_id']}: {o['reason']}" for o in obs if o["observation_kind"] == "negative_unexpected_fail"
    ]

    gap_reasons: list[str] = []
    if not has_probe:
        gap_reasons.append("no_registered_official_probe")
    if has_probe and executed_count == 0 and obs_counts["blocked"] == 0:
        gap_reasons.append("no_verified_receipt_for_registered_probe")
    if obs_counts["blocked"] > 0:
        gap_reasons.append("blocked_receipt_zero_executed")
    if obs_counts["fail"] > 0:
        gap_reasons.append("observed_probe_failed")
    if obs_counts["negative_fail"] > 0 and not has_verified_partial_obs:
        gap_reasons.append("negative_probe_only_no_positive_observation")
    if obs_counts["negative_unexpected_fail"] > 0:
        gap_reasons.append("negative_probe_failed_before_count_assertion")
    if has_verified_partial_obs:
        gap_reasons.append("partial_probe_only_not_full_acceptance")
    gap_reasons.append("missing_same_integrated_sha_same_run_full_acceptance")

    screen_gap_detail: dict[str, Any] | None = None
    journey_detail: dict[str, Any] | None = None

    if kind == "screen":
        screen_gap_detail = _build_screen_gap_detail(cid, meta, obs)
        be = screen_gap_detail["browsers_and_environments"]
        if not be["chrome_pass_product_shas"]:
            gap_reasons.append("missing_chrome_3width_observation")
        if not be["hosted_msedge_pass_product_shas"]:
            gap_reasons.append("missing_hosted_msedge_3width_observation")
        if be["split_sha_chrome_and_hosted_edge_only"]:
            gap_reasons.append("missing_same_product_sha_chrome_and_edge_pair")
        gap_reasons.append("missing_physical_windows_edge_desktop_via_ux4_uat_entry")
        gap_reasons.append("missing_full_11_common_states_and_all_actions_verification")
        gap_reasons.append("missing_full_keyboard_focus_and_scroll_verification")
        if has_verified_partial_obs and not screen_gap_detail["keyboard"]["observed_keyboard_actions"]:
            gap_reasons.append("no_keyboard_assertion_in_current_probe")
        if cid == "S14.2" and any(
            o["probe_revision_profile"] in (
                "read_only_3width_plus_service_flow_1440",
                "read_only_3width_plus_service_flow_1440_strict",
            )
            for o in obs
            if o["observation_kind"] == "partial_pass"
        ):
            gap_reasons.append("service_flow_1440px_only_missing_1280_1600_and_same_sha_edge")
    elif kind == "journey":
        journey_detail = _build_journey_detail(cid, meta, obs, passed_probe_cases)

    pass_obs = [o for o in obs if o["observation_kind"] == "partial_pass"]
    executed_obs = [o for o in obs if o["executed"] == 1]

    verified_assertions: list[str] = []
    for o in pass_obs:
        prefix = f"[{o['tool_sha'][:8]}:{o['probe_revision_profile']}] "
        for text in o["observed_assertions"]:
            item = prefix + text
            if item not in verified_assertions:
                verified_assertions.append(item)

    side_effect_controls: list[str] = []
    for o in executed_obs:
        prefix = f"[{o['tool_sha'][:8]}:{o['probe_revision_profile']}] "
        for text in o["observed_side_effect_controls"]:
            item = prefix + text
            if item not in side_effect_controls:
                side_effect_controls.append(item)

    four_cats = _empty_four_categories()
    for o in pass_obs:
        detail = _observation_profile_and_assertions(
            cid,
            result=o["result"],
            negative=o["negative"],
            executed=o["executed"],
            reason=o["reason"],
            width_results=o["width_results"],
            evidence_files=o["evidence_files"],
            tool_sha=o["tool_sha"],
            recorded_profile=o["probe_revision_profile"],
        )
        for cat, status in detail["four_side_effect_categories"].items():
            if status != "unverified":
                four_cats[cat] = status

    if executed_obs:
        side_effect_verification: dict[str, Any] = {
            "status": "partial_probe_observed" if side_effect_controls else "unverified",
            "by_observation": [
                {
                    "run_id": o["run_id"],
                    "product_sha": o["product_sha"],
                    "tool_sha": o["tool_sha"],
                    "channel": o["channel"],
                    "negative": o["negative"],
                    "result": o["result"],
                    "probe_revision_profile": o["probe_revision_profile"],
                    "http_statuses_observed": list(o["observed_http_statuses"]),
                    "controls": list(o["observed_side_effect_controls"]),
                    "evidence_files_ref": sorted(o["evidence_files"].keys()),
                }
                for o in executed_obs
            ],
            "four_side_effect_categories": four_cats,
            "full_acceptance_verified": False,
        }
    else:
        side_effect_verification = {
            "status": "unverified",
            "reason": (
                "no_executed_official_observation"
                if has_probe
                else "no_registered_formal_entry_or_side_effect_counter_artifact"
            ),
            "by_observation": [],
            "four_side_effect_categories": four_cats,
            "full_acceptance_verified": False,
        }

    return {
        "case_id": cid,
        "kind": kind,
        "owner_tasks": list(meta["owner_tasks"]),
        "design_sha": design_sha,
        "registered_probe": _public_registered_probe(meta),
        "verified_assertions": verified_assertions,
        "side_effect_controls": side_effect_controls,
        "side_effect_verification": side_effect_verification,
        "unverified_scope": list(meta["unverified_scope"]),
        "flow_detail": meta.get("flow_detail"),
        "screen_requirements": meta.get("screen_requirements"),
        "screen_gap_detail": screen_gap_detail,
        "journey_detail": journey_detail,
        "formal_entry": meta["registered_probe"]["entry"] if meta["registered_probe"] else None,
        "executed_count": executed_count,
        "skipped_count": skipped_count,
        "observation_counts": obs_counts,
        "observed_product_shas": sorted({o["product_sha"] for o in obs}),
        "observed_tool_shas": sorted({o["tool_sha"] for o in obs}),
        "evidence_locations": [o["source_ref"] for o in obs],
        "observations": obs,
        "acceptance_status": "NOT_RUN",
        "gap": {
            "has_gap": True,
            "responsible_tasks": list(meta["owner_tasks"]),
            "delegated_tracking_cards": delegated,
            "blocked_reasons": blocked_reasons,
            "fail_reasons": fail_reasons,
            "negative_fail_reasons": negative_fail_reasons,
            "negative_unexpected_fail_reasons": negative_unexpected_fail_reasons,
            "gap_reasons": gap_reasons,
            "reproducible_command": reproducible_command_for(cid, kind),
        },
    }


def _build_gap_summary(cases_out: list[dict[str, Any]]) -> dict[str, Any]:
    counts = Counter(row["kind"] for row in cases_out)
    task_gaps: dict[str, dict[str, int]] = defaultdict(
        lambda: {
            "total_cases": 0,
            "with_registered_probe": 0,
            "with_verified_partial_observation": 0,
            "with_fail_observation": 0,
            "with_negative_observation": 0,
            "with_unexpected_negative_failure": 0,
            "with_blocked_observation": 0,
            "open_gaps": 0,
        }
    )
    e2e_summary: list[dict[str, Any]] = []
    screen_summary: dict[str, int] = {
        "total_screens": 0,
        "with_registered_probe": 0,
        "with_chrome_pass_obs": 0,
        "with_hosted_edge_pass_obs": 0,
        "with_same_sha_chrome_and_hosted_edge_pass": 0,
        "with_split_sha_chrome_and_hosted_edge_only": 0,
        "with_physical_windows_edge_desktop_verified": 0,
        "with_partial_keyboard_assertion": 0,
        "with_full_keyboard_verified": 0,
        "with_full_11_states_3_widths_keyboard_verified": 0,
        "with_fail_or_negative_obs": 0,
        "with_blocked_obs": 0,
        "without_any_probe": 0,
    }

    for c in cases_out:
        has_probe = c["registered_probe"] is not None
        oc = c["observation_counts"]
        has_pass = oc["pass"] > 0
        has_fail = oc["fail"] > 0
        has_neg = oc["negative_fail"] > 0
        has_unexpected = oc["negative_unexpected_fail"] > 0
        has_blk = oc["blocked"] > 0

        for owner in c["owner_tasks"]:
            tstat = task_gaps[owner]
            tstat["total_cases"] += 1
            if has_probe:
                tstat["with_registered_probe"] += 1
            if has_pass:
                tstat["with_verified_partial_observation"] += 1
            if has_fail:
                tstat["with_fail_observation"] += 1
            if has_neg:
                tstat["with_negative_observation"] += 1
            if has_unexpected:
                tstat["with_unexpected_negative_failure"] += 1
            if has_blk:
                tstat["with_blocked_observation"] += 1
            tstat["open_gaps"] += 1

        if c["kind"] == "screen":
            be = c["screen_gap_detail"]["browsers_and_environments"]
            screen_summary["total_screens"] += 1
            if has_probe:
                screen_summary["with_registered_probe"] += 1
            else:
                screen_summary["without_any_probe"] += 1
            if be["chrome_pass_product_shas"]:
                screen_summary["with_chrome_pass_obs"] += 1
            if be["hosted_msedge_pass_product_shas"]:
                screen_summary["with_hosted_edge_pass_obs"] += 1
            if be["same_product_sha_dual_browser_verified"]:
                screen_summary["with_same_sha_chrome_and_hosted_edge_pass"] += 1
            if be["split_sha_chrome_and_hosted_edge_only"]:
                screen_summary["with_split_sha_chrome_and_hosted_edge_only"] += 1
            if c["screen_gap_detail"]["keyboard"]["observed_keyboard_actions"]:
                screen_summary["with_partial_keyboard_assertion"] += 1
            if has_fail or has_neg or has_unexpected:
                screen_summary["with_fail_or_negative_obs"] += 1
            if has_blk:
                screen_summary["with_blocked_obs"] += 1
        elif c["kind"] == "journey":
            jd = c["journey_detail"]
            e2e_summary.append(
                {
                    "case_id": c["case_id"],
                    "name": jd["name"],
                    "owner_task_ids": list(c["owner_tasks"]),
                    "has_registered_probe": has_probe,
                    "node_count": len(jd["nodes"]),
                    "nodes_with_partial_obs": sum(1 for n in jd["nodes"] if n["status"] == "PARTIAL_ONLY"),
                    "exception_path_count": len(jd["exception_and_recovery_paths"]),
                    "verified_partial_observation_count": oc["pass"],
                    "fail_observation_count": oc["fail"],
                    "negative_observation_count": oc["negative_fail"],
                    "unexpected_negative_failure_count": oc["negative_unexpected_fail"],
                    "blocked_observation_count": oc["blocked"],
                    "distinct_product_shas": list(c["observed_product_shas"]),
                    "acceptance_status": "NOT_RUN",
                    "gap_reasons": list(c["gap"]["gap_reasons"]),
                }
            )

    return {
        "total_cases": len(cases_out),
        "registered_probe_cases": sum(1 for c in cases_out if c["registered_probe"] is not None),
        "unmapped_cases": sum(1 for c in cases_out if c["registered_probe"] is None),
        "cases_with_verified_partial_observation": sum(1 for c in cases_out if c["observation_counts"]["pass"] > 0),
        "cases_with_fail_observation": sum(1 for c in cases_out if c["observation_counts"]["fail"] > 0),
        "cases_with_negative_observation": sum(1 for c in cases_out if c["observation_counts"]["negative_fail"] > 0),
        "cases_with_unexpected_negative_failure": sum(
            1 for c in cases_out if c["observation_counts"]["negative_unexpected_fail"] > 0
        ),
        "cases_with_blocked_observation": sum(1 for c in cases_out if c["observation_counts"]["blocked"] > 0),
        "cases_with_any_observation_record": sum(1 for c in cases_out if len(c["observations"]) > 0),
        "cases_without_any_observation": sum(1 for c in cases_out if len(c["observations"]) == 0),
        "cases_with_open_gap": sum(1 for c in cases_out if c["gap"]["has_gap"]),
        "by_kind": dict(counts),
        "by_task": dict(sorted(task_gaps.items())),
        "e2e_journeys": e2e_summary,
        "screens": screen_summary,
        "external_boundaries_not_connected": ["Pantheon", "LegendFlow", "Agora/Servant"],
        "pending_company_policies": "TBD (synthetic draft rules only; not production approved)",
    }


def _make_observation(
    run: dict[str, Any],
    case_row: dict[str, Any],
    *,
    repo_root: Path | None,
) -> dict[str, Any]:
    cid = case_row["case_id"]
    result = case_row["result"]
    executed = case_row["executed"]
    skipped = case_row["skipped"]
    ev_files = dict(case_row["evidence"])
    reason = case_row["reason"]
    width_results = case_row["width_results"]
    obs_kind, partial_only = _classify_observation(result, run["negative"], executed, reason)
    detail = _observation_profile_and_assertions(
        cid,
        result=result,
        negative=run["negative"],
        executed=executed,
        reason=reason,
        width_results=width_results,
        evidence_files=ev_files,
        tool_sha=run["tool_sha"],
        repo_root=repo_root,
    )
    return {
        "label": run["label"],
        "source_ref": run["source_ref"],
        "product_sha": run["product_sha"],
        "tool_sha": run["tool_sha"],
        "run_id": run["run_id"],
        "channel": run["channel"],
        "negative": run["negative"],
        "receipt_sha256": run["receipt_sha256"],
        "verifier": run["verifier"],
        "test_id": case_row["test_id"],
        "entry": case_row["entry"],
        "scope": case_row["scope"],
        "result": result,
        "executed": executed,
        "skipped": skipped,
        "reason": reason,
        "evidence_files": ev_files,
        "observation_kind": obs_kind,
        "partial_only": partial_only,
        "probe_revision_profile": detail["probe_revision_profile"],
        "observed_http_statuses": detail["observed_http_statuses"],
        "observed_assertions": detail["observed_assertions"],
        "observed_side_effect_controls": detail["observed_side_effect_controls"],
        "width_results": width_results,
    }


def build_index(
    receipt_entries: list[dict[str, Any]],
    *,
    excluded_sources: list[dict[str, Any]] | None = None,
    repo_root: Path = ROOT,
    base_sha: str | None = None,
    operational_acceptance_sha: str | None = None,
    generated_at_utc: str | None = None,
) -> dict[str, Any]:
    ledger_rows, source_hashes, design_sha = load_ledger(repo_root)
    parent_deps = load_parent_dependencies()
    resolved_base_sha = (
        verify_git_commit(repo_root, base_sha, "index_base_sha")
        if base_sha is not None
        else git_cmd(repo_root, "rev-parse", "HEAD").decode("utf-8").strip()
    )

    seen_labels: set[str] = set()
    seen_run_ids: set[str] = set()
    seen_tuples: set[tuple[str, str, str, str]] = set()
    for entry in receipt_entries:
        label = entry.get("label")
        run_id = entry.get("run_id")
        require(label not in seen_labels, f"duplicate manifest label: {label!r}")
        require(run_id not in seen_run_ids, f"duplicate manifest run_id: {run_id!r}")
        tup = (entry.get("product_sha", ""), entry.get("tool_sha", ""), str(run_id), str(entry.get("channel", "")))
        require(tup not in seen_tuples, f"duplicate manifest run tuple: {tup!r}")
        seen_labels.add(label)
        seen_run_ids.add(run_id)
        seen_tuples.add(tup)

    imported_runs: list[dict[str, Any]] = []
    checkout_cache: dict[str, Path] = {}
    with TemporaryDirectory(prefix="ux5-index-verify-") as tmp:
        for entry in receipt_entries:
            imported_runs.append(
                verify_and_import_receipt(
                    entry,
                    ledger_rows,
                    repo_root=repo_root,
                    checkout_cache=checkout_cache,
                    temp_root=Path(tmp),
                )
            )

    gate_check = evaluate_same_version_acceptance(imported_runs, operational_acceptance_sha)
    if operational_acceptance_sha is not None and not gate_check["eligible"]:
        raise ValueError(f"rejected operational_acceptance_sha={operational_acceptance_sha}: {gate_check['reason']}")

    observations_by_case: dict[str, list[dict[str, Any]]] = defaultdict(list)
    run_summaries: list[dict[str, Any]] = []
    passed_probe_cases: set[str] = set()

    for run in imported_runs:
        run_summaries.append({k: v for k, v in run.items() if k != "cases"})
        selected_set = set(run["selected"])
        for case_row in run["cases"]:
            cid = case_row["case_id"]
            if cid not in selected_set:
                continue
            obs = _make_observation(run, case_row, repo_root=repo_root)
            observations_by_case[cid].append(obs)
            if obs["observation_kind"] == "partial_pass":
                passed_probe_cases.add(cid)

    cases_out = [
        _build_case_record(cid, meta, observations_by_case.get(cid, []), design_sha, passed_probe_cases)
        for cid, meta in ledger_rows.items()
    ]

    counts = Counter(row["kind"] for row in cases_out)
    safe_excluded = [
        {
            "source_ref": item["source_ref"],
            "kind": item["kind"],
            "reason": item["reason"],
            "imported": False,
        }
        for item in (excluded_sources or [])
    ]

    timestamp = generated_at_utc or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "schema": INDEX_SCHEMA,
        "generated_at_utc": timestamp,
        "index_tool_path": "tools/ux5-coverage-index/build_index.py",
        "index_base_sha": resolved_base_sha,
        "design_sha": design_sha,
        "ledger_source_sha256": source_hashes,
        "ledger_counts": {
            "normal": counts["normal"],
            "exception": counts["exception"],
            "screen": counts["screen"],
            "journey": counts["journey"],
            "total": len(cases_out),
        },
        "parent_task": "UX5-UAT",
        "development_task": "UX5-UAT-DEV-24",
        "parent_dependencies_preserved": parent_deps,
        "parallel_delegation": dict(EXPECTED_PARALLEL_DELEGATION),
        "acceptance_gate": _expected_acceptance_gate(),
        "runs": run_summaries,
        "by_product_sha": _build_by_product_sha(run_summaries),
        "excluded_non_official_sources": safe_excluded,
        "cases": cases_out,
        "gap_summary": _build_gap_summary(cases_out),
    }


def _validate_width_results(cid: str, meta: dict[str, Any], obs: dict[str, Any]) -> None:
    """Check per-width results against the result, reason and evidence names receipt.py reported."""
    entries = obs["width_results"]
    if meta["kind"] != "screen":
        require(entries is None, f"{cid}: width_results only applies to screens")
        return
    require(
        isinstance(entries, list)
        and all(
            isinstance(e, dict)
            and set(e) == {"width", "result", "failures"}
            and is_exact_int(e["width"])
            and isinstance(e["failures"], list)
            and all(isinstance(f, str) and f for f in e["failures"])
            and (e["result"] in ("FAIL", "INTERRUPTED")) == bool(e["failures"])
            for e in entries
        )
        and [e["width"] for e in entries] == list(PROBE_WIDTHS[:len(entries)]),
        f"{cid}: invalid width_results",
    )
    statuses = {e["result"] for e in entries}
    if not obs["evidence_files"]:
        require(entries == [], f"{cid}: width_results without evidence_files")
    elif obs["result"] == "PASS":
        require(len(entries) == len(PROBE_WIDTHS) and statuses == {"PASS"}, f"{cid}: PASS width_results are incomplete")
    elif cid == "S00.1":
        if obs["reason"] == NEGATIVE_COUNT_REASON:
            require(obs["negative"] and bool(entries) and all(e["failures"] == [NEGATIVE_COUNT_REASON] for e in entries),
                    f"{cid}: completed-count width_results mismatch")
        else:
            require(statuses <= {"UNVERIFIED"}, f"{cid}: width_results claim more than an interrupted trace")
    else:
        # receipt.py joins the same per-width failures into the case reason.
        failed = "INTERRUPTED" if obs["result"] == "BLOCKED" else "FAIL"
        require(statuses <= {"PASS", "UNVERIFIED", failed}, f"{cid}: width_results status mismatch")
        joined = ", ".join(f"{e['width']} {f}" for e in entries for f in e["failures"])
        flow_only = cid == "S14.2" and statuses == {"PASS"} and str(obs["reason"]).startswith("1440 flow ")
        require(flow_only or bool(joined) and obs["reason"] == joined, f"{cid}: reason does not match width_results")


def _validate_blocked_probe(cid: str, obs: dict[str, Any], run: dict[str, Any]) -> None:
    """receipt.py blocks a registered probe for a run problem, or for an interrupted S15.2 with its originals."""
    ev_files = obs["evidence_files"]
    if run["problem"] is not None:
        require(obs["reason"] == run["problem"], f"{cid}: BLOCKED reason does not match the run problem")
        require(ev_files == {}, f"{cid}: BLOCKED by a run problem cannot claim evidence_files")
        return
    require(cid == "S15.2" and not obs["negative"], f"{cid}: BLOCKED observation without a run problem")
    interrupted = [e["width"] for e in obs["width_results"] or [] if e["result"] == "INTERRUPTED"]
    require(
        bool(interrupted)
        and set(ev_files)
        == {"revenue.json", "revenue-world.json", *(f"revenue-failure-{width}.png" for width in interrupted)},
        f"{cid}: interrupted BLOCKED evidence_files mismatch",
    )


def _validate_obs_matches_case_probe(
    cid: str, meta: dict[str, Any], obs: dict[str, Any], run: dict[str, Any]
) -> None:
    """Prevent same-run cross-case misattribution using receipt.py's probe registry."""
    rp = meta["registered_probe"]
    ev_files = obs["evidence_files"]
    if rp is None:
        require(obs["test_id"] is None, f"{cid}: unmapped observation must have test_id=None")
        require(obs["entry"] is None, f"{cid}: unmapped observation must have entry=None")
        require(obs["scope"] == "unmapped", f"{cid}: unmapped observation must have scope='unmapped'")
        require(obs["result"] == "BLOCKED" and obs["executed"] == 0, f"{cid}: unmapped case must be BLOCKED/executed=0")
        require(obs["partial_only"] is False, f"{cid}: unmapped BLOCKED observation cannot have partial_only=True")
        require(ev_files == {}, f"{cid}: unmapped BLOCKED observation cannot claim evidence_files")
        return

    if cid in REFUND_CASE_SCOPES:
        if not {"S16.2", "S21.2"} <= set(run["selected"]):
            # Without both screens receipt.py never binds the chain and leaves the case unmapped.
            require(
                obs["result"] == "BLOCKED" and obs["test_id"] is None and obs["entry"] is None
                and obs["scope"] == "unmapped" and ev_files == {},
                f"{cid}: refund case without both screens must be an unmapped BLOCKED",
            )
            return
        require(obs["result"] in ("PASS", "BLOCKED"), f"{cid}: refund chain cannot be {obs['result']}")
        require(obs["test_id"] == "run.py::settle_refund", f"{cid}: refund chain test_id mismatch")
        if obs["result"] == "PASS":
            require(obs["scope"] == REFUND_CASE_SCOPES[cid], f"{cid}: refund chain scope mismatch: {obs['scope']!r}")
            require(
                isinstance(obs["entry"], str)
                and obs["entry"].startswith("/admin/?as=finance-operator#/finance/refunds/"),
                f"{cid}: refund chain entry mismatch: {obs['entry']!r}",
            )
            require(
                {"settlement.json", "refund.json", "effects-recovery.json"} <= set(ev_files.keys()),
                f"{cid}: refund chain PASS missing required evidence files",
            )
        elif obs["result"] == "BLOCKED":
            require(obs["scope"] == "partial_refund_chain", f"{cid}: refund chain BLOCKED scope mismatch")
            require(obs["entry"] == rp["entry"], f"{cid}: refund chain BLOCKED entry mismatch")
            require(run["problem"] in (None, obs["reason"]), f"{cid}: BLOCKED reason does not match the run problem")
            require(ev_files == {}, f"{cid}: refund chain BLOCKED cannot claim evidence_files")
        return

    probe_meta = rp["__probe_meta__"]
    require(obs["test_id"] == rp["test_id"], f"{cid}: observation test_id mismatch (cross-case misattribution?)")
    require(obs["entry"] == rp["entry"], f"{cid}: observation entry mismatch (cross-case misattribution?)")
    require(obs["scope"] == rp["scope"], f"{cid}: observation scope mismatch (cross-case misattribution?)")
    if obs["result"] == "BLOCKED":
        _validate_blocked_probe(cid, obs, run)
    else:
        require(run["problem"] is None, f"{cid}: {obs['result']} observation in a run that reported a problem")
        required_json = f"{probe_meta['evidence_stem']}.json"
        require(required_json in ev_files, f"{cid}: observation missing required probe trace {required_json}")
        if probe_meta["world"]:
            world_json = (
                f"{probe_meta['evidence_stem']}-world.json"
                if cid == "S21.2"
                else f"{probe_meta['command']}-world.json"
            )
            require(world_json in ev_files, f"{cid}: observation missing required world file {world_json}")
        if cid == "S00.1":
            captures = {f"{stem}-{e['width']}.{ext}" for e in obs["width_results"] or []
                        for stem, ext in (("work", "png"), ("effects", "json"))}
            require(set(ev_files) == {required_json, *captures}, f"{cid}: evidence_files do not match width_results")


def validate_index(
    index: dict[str, Any],
    *,
    repo_root: Path = ROOT,
    receipt_entries: list[dict[str, Any]] | None = None,
    excluded_sources: list[dict[str, Any]] | None = None,
    operational_acceptance_sha: str | None = None,
    base_sha: str | None = None,
    expected_index_sha256: str | None = None,
    raw_index_bytes: bytes | None = None,
) -> dict[str, Any]:
    """Validate structural invariants, 1-to-1 bijection, full recomputation, and optional originals re-verification."""
    if expected_index_sha256 is not None:
        require(
            isinstance(expected_index_sha256, str) and bool(SHA256_RE.fullmatch(expected_index_sha256)),
            f"expected_index_sha256 must be 64-char lowercase hex: {expected_index_sha256!r}",
        )
        require(raw_index_bytes is not None, "raw_index_bytes required when expected_index_sha256 is provided")
        actual_index_sha = sha256_bytes(raw_index_bytes)
        require(
            actual_index_sha == expected_index_sha256,
            f"index SHA-256 mismatch: expected {expected_index_sha256}, actual {actual_index_sha}",
        )

    ledger_rows, source_hashes, design_sha = load_ledger(repo_root)
    parent_deps = load_parent_dependencies()
    receipt_mod = load_receipt_module(repo_root)

    require(isinstance(index, dict), "index root must be an object")
    require(set(index.keys()) == EXPECTED_TOP_KEYS,
            f"index top-level keys mismatch: diff={set(index.keys()) ^ EXPECTED_TOP_KEYS}")
    require(index.get("schema") == INDEX_SCHEMA, f"invalid schema: {index.get('schema')!r}")
    require(index.get("index_tool_path") == "tools/ux5-coverage-index/build_index.py",
            f"invalid index_tool_path: {index.get('index_tool_path')!r}")
    require(isinstance(index.get("generated_at_utc"), str) and bool(index["generated_at_utc"].strip()),
            "invalid generated_at_utc")
    require(bool(FULL_SHA_RE.fullmatch(str(index.get("index_base_sha", "")))),
            f"invalid index_base_sha: {index.get('index_base_sha')!r}")
    if base_sha is not None:
        verify_git_commit(repo_root, base_sha, "base_sha")
        require(index["index_base_sha"] == base_sha,
                f"index_base_sha mismatch: index={index['index_base_sha']} requested={base_sha}")
    require(index.get("design_sha") == design_sha, f"design_sha mismatch: {index.get('design_sha')!r}")
    require(index.get("ledger_source_sha256") == source_hashes, "ledger_source_sha256 mismatch with current repo sources")
    require(index.get("ledger_counts") == EXPECTED_COUNTS, f"ledger_counts mismatch: {index.get('ledger_counts')!r}")
    require(index.get("parent_task") == "UX5-UAT", "parent_task must be UX5-UAT")
    require(index.get("development_task") == "UX5-UAT-DEV-24", "development_task must be UX5-UAT-DEV-24")
    require(index.get("parent_dependencies_preserved") == parent_deps, "parent_dependencies_preserved mismatch")
    require(canonical_same(index.get("parallel_delegation"), EXPECTED_PARALLEL_DELEGATION),
            "parallel_delegation mismatch")

    gate = index.get("acceptance_gate")
    require(isinstance(gate, dict), "missing acceptance_gate")
    require(gate.get("non_qualifying_signals_excluded") == list(NON_QUALIFYING_SIGNALS),
            "non_qualifying_signals_excluded mismatch")
    require(gate.get("operational_acceptance_sha") is None,
            "operational_acceptance_sha must remain null while only partial/multi-run evidence exists")
    require(gate.get("ux_v5_acceptance_report") is None,
            "ux_v5_acceptance_report must remain null while parent acceptance is ungranted")
    require(gate.get("parent_acceptance_granted") is False, "parent_acceptance_granted must be false")
    require(gate.get("same_version_same_run_full_acceptance") is False,
            "same_version_same_run_full_acceptance must be false")
    require(canonical_same(gate, _expected_acceptance_gate()), "acceptance_gate mismatch")

    excluded_list = index.get("excluded_non_official_sources")
    require(isinstance(excluded_list, list), "excluded_non_official_sources must be a list")
    for ex_item in excluded_list:
        require(
            isinstance(ex_item, dict)
            and set(ex_item.keys()) == {"source_ref", "kind", "reason", "imported"}
            and isinstance(ex_item["source_ref"], str)
            and ex_item["source_ref"].strip()
            and not ex_item["source_ref"].startswith("/home/")
            and isinstance(ex_item["kind"], str)
            and isinstance(ex_item["reason"], str)
            and ex_item["imported"] is False,
            f"excluded non-official source invalid or imported!=false: {ex_item!r}",
        )

    runs = index.get("runs")
    require(isinstance(runs, list), "runs must be a list")
    if operational_acceptance_sha is not None:
        gate_check = evaluate_same_version_acceptance(runs, operational_acceptance_sha)
        if not gate_check["eligible"] or gate.get("operational_acceptance_sha") != operational_acceptance_sha:
            raise ValueError(
                f"rejected operational_acceptance_sha={operational_acceptance_sha}: {gate_check['reason']}"
            )

    run_map: dict[str, dict[str, Any]] = {}
    seen_labels: set[str] = set()
    seen_tuples: set[tuple[str, str, str, str]] = set()
    for run in runs:
        require(isinstance(run, dict), "run entry must be an object")
        require(set(run.keys()) == EXPECTED_RUN_KEYS,
                f"run keys mismatch: diff={set(run.keys()) ^ EXPECTED_RUN_KEYS}")
        require(isinstance(run["label"], str) and run["label"].strip() and run["label"] not in seen_labels,
                f"duplicate or invalid run label: {run.get('label')!r}")
        seen_labels.add(run["label"])
        require(
            isinstance(run["source_ref"], str)
            and run["source_ref"].strip()
            and not run["source_ref"].startswith("/home/"),
            f"invalid or non-portable run source_ref: {run.get('source_ref')!r}",
        )
        require(isinstance(run["product_sha"], str) and bool(FULL_SHA_RE.fullmatch(run["product_sha"])), "invalid run product_sha")
        require(isinstance(run["tool_sha"], str) and bool(FULL_SHA_RE.fullmatch(run["tool_sha"])), "invalid run tool_sha")
        require(run["design_sha"] == design_sha, "invalid run design_sha")
        require(run["source_sha256"] == source_hashes, "invalid run source_sha256")
        require(run["tenant_id"] == receipt_mod.TENANT, "invalid run tenant_id")
        require(run["provider_mode"] == "synthetic", "invalid run provider_mode")
        require(run["persistence_mode"] == "memory", "invalid run persistence_mode")
        require(isinstance(run["fixture_sha256"], str) and bool(SHA256_RE.fullmatch(run["fixture_sha256"])), "invalid run fixture_sha256")
        require(isinstance(run["receipt_sha256"], str) and bool(SHA256_RE.fullmatch(run["receipt_sha256"])), "invalid run receipt_sha256")
        require(run["verifier"] == f"tests/e2e/ux5_uat/receipt.py@{run['tool_sha']}", "invalid run verifier")
        require(type(run["negative"]) is bool, "invalid run negative flag")
        require(run["coverage"] == "PARTIAL", f"unexpected run coverage: {run.get('coverage')!r}")
        require(run["acceptance"] == "NOT_RUN", f"unexpected run acceptance: {run.get('acceptance')!r}")
        require(is_exact_int(run["skipped_total"]) and run["skipped_total"] == 0, "run contains skipped cases")
        require(is_exact_int(run["executed_total"]) and run["executed_total"] >= 0, "invalid executed_total")
        require(run["channel"] in ALLOWED_CHANNELS, f"invalid channel: {run.get('channel')!r}")
        require(isinstance(run["run_id"], str) and bool(RUN_ID_RE.fullmatch(run["run_id"])), f"invalid run_id: {run.get('run_id')!r}")
        selected = validate_exact_selected_ids(run["selected"], ledger_rows)
        totals = run["totals"]
        require(isinstance(totals, dict) and set(totals.keys()) == set(ALLOWED_OBSERVATION_RESULTS),
                f"invalid run totals keys: {totals!r}")
        require(all(is_exact_int(v) and v >= 0 for v in totals.values()),
                f"invalid run totals values: {totals!r}")
        require(sum(totals.values()) == EXPECTED_COUNTS["total"],
                f"run totals sum must equal {EXPECTED_COUNTS['total']}")
        require(run["executed_total"] == totals["PASS"] + totals["FAIL"],
                "run executed_total does not match PASS + FAIL totals")
        if run["negative"]:
            require(selected == ["S00.1"], "negative run must select S00.1 alone")
            require(totals["PASS"] == 0, "negative run cannot report PASS")
        expected_outcome = "FAIL" if totals["FAIL"] else "BLOCKED" if totals["BLOCKED"] else "PARTIAL"
        expected_exit = {"PARTIAL": 0, "FAIL": 1, "BLOCKED": 2}[expected_outcome]
        require(run["result"] == expected_outcome,
                f"run {run['run_id']} result mismatch: {run['result']!r} != {expected_outcome!r}")
        require(is_exact_int(run["exit_code"]) and run["exit_code"] == expected_exit,
                f"run {run['run_id']} exit_code mismatch: {run['exit_code']!r} != {expected_exit!r}")
        rid = run["run_id"]
        require(rid not in run_map, f"duplicate run_id: {rid!r}")
        tup = (run["product_sha"], run["tool_sha"], rid, run["channel"])
        require(tup not in seen_tuples, f"duplicate run tuple: {tup!r}")
        seen_tuples.add(tup)
        run_map[rid] = run

    expected_by_sha = _build_by_product_sha(runs)
    require(canonical_same(index.get("by_product_sha"), expected_by_sha),
            "by_product_sha does not match exact recomputation from runs")

    cases = index.get("cases")
    require(isinstance(cases, list) and len(cases) == EXPECTED_COUNTS["total"],
            f"cases must contain exactly {EXPECTED_COUNTS['total']} rows")

    seen_ids: set[str] = set()
    obs_by_run: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    passed_probe_cases: set[str] = set()
    raw_cases_map: dict[str, dict[str, Any]] = {}

    for row in cases:
        require(isinstance(row, dict), "case entry must be an object")
        cid = row.get("case_id")
        require(isinstance(cid, str) and cid in ledger_rows, f"invalid case_id in index: {cid!r}")
        require(cid not in seen_ids, f"duplicate case_id in index: {cid}")
        seen_ids.add(cid)
        raw_cases_map[cid] = row
        obs_list = row.get("observations")
        require(isinstance(obs_list, list), f"{cid}: observations must be a list")

        seen_obs_runs: set[str] = set()
        for obs in obs_list:
            require(isinstance(obs, dict), f"{cid}: observation must be an object")
            require(set(obs.keys()) == EXPECTED_OBS_KEYS,
                    f"{cid}: observation keys mismatch: diff={set(obs.keys()) ^ EXPECTED_OBS_KEYS}")
            obs_rid = obs.get("run_id")
            require(obs_rid in run_map, f"{cid}: observation references unknown run_id {obs_rid!r}")
            require(obs_rid not in seen_obs_runs, f"{cid}: duplicate observation for run_id {obs_rid!r}")
            seen_obs_runs.add(obs_rid)
            parent_run = run_map[obs_rid]
            require(cid in parent_run["selected"], f"{cid}: observation not selected in run {obs_rid!r}")
            for field in ("label", "source_ref", "product_sha", "tool_sha", "channel", "negative", "receipt_sha256", "verifier"):
                require(obs.get(field) == parent_run[field],
                        f"{cid}: observation {field} mismatch with run {obs_rid!r}")
            require(is_exact_int(obs.get("skipped")) and obs["skipped"] == 0, f"{cid}: skipped observation rejected")
            require(obs.get("result") in ("PASS", "FAIL", "BLOCKED"),
                    f"{cid}: invalid selected observation result {obs.get('result')!r}")
            require(is_exact_int(obs.get("executed")) and obs["executed"] in (0, 1),
                    f"{cid}: invalid executed count")
            if obs["result"] in ("PASS", "FAIL"):
                require(obs["executed"] == 1, f"{cid}: {obs['result']} observation must have executed=1")
            else:
                require(obs["executed"] == 0, f"{cid}: BLOCKED observation must have executed=0")
            if parent_run["negative"]:
                require(obs["result"] in ("FAIL", "BLOCKED"), f"{cid}: negative run observation cannot be {obs['result']}")
            require(obs["reason"] is None or isinstance(obs["reason"], str) and bool(obs["reason"].strip()),
                    f"{cid}: invalid reason")
            obs_kind, expected_partial = _classify_observation(
                obs["result"], obs["negative"], obs["executed"], obs["reason"]
            )
            require(obs["observation_kind"] == obs_kind, f"{cid}: observation_kind mismatch")
            require(obs["partial_only"] is expected_partial, f"{cid}: partial_only mismatch")

            ev_files = obs.get("evidence_files")
            require(isinstance(ev_files, dict), f"{cid}: observation evidence_files must be an object")
            require(
                all(
                    isinstance(k, str) and bool(k) and isinstance(v, str) and bool(SHA256_RE.fullmatch(v))
                    for k, v in ev_files.items()
                ),
                f"{cid}: observation evidence_files must map names to SHA-256 digests",
            )
            if obs["result"] in ("PASS", "FAIL"):
                require(len(ev_files) > 0, f"{cid}: {obs['result']} observation missing evidence_files")

            _validate_obs_matches_case_probe(cid, ledger_rows[cid], obs, parent_run)
            _validate_width_results(cid, ledger_rows[cid], obs)

            expected_detail = _observation_profile_and_assertions(
                cid,
                result=obs["result"],
                negative=obs["negative"],
                executed=obs["executed"],
                reason=obs["reason"],
                width_results=obs["width_results"],
                evidence_files=ev_files,
                tool_sha=obs["tool_sha"],
                repo_root=repo_root,
                recorded_profile=obs["probe_revision_profile"],
            )
            require(
                obs["probe_revision_profile"] == expected_detail["probe_revision_profile"],
                f"{cid}: probe_revision_profile mismatch",
            )
            require(
                obs["observed_http_statuses"] == expected_detail["observed_http_statuses"],
                f"{cid}: observed_http_statuses mismatch",
            )
            require(
                obs["observed_assertions"] == expected_detail["observed_assertions"],
                f"{cid}: observed_assertions mismatch",
            )
            require(
                obs["observed_side_effect_controls"] == expected_detail["observed_side_effect_controls"],
                f"{cid}: observed_side_effect_controls mismatch",
            )

            obs_by_run[obs_rid].append((cid, obs))
            if obs_kind == "partial_pass":
                passed_probe_cases.add(cid)

    require(seen_ids == set(ledger_rows.keys()), "index case_id set does not match official 355-row ledger")

    # Strict 1-to-1 bijection between every run.selected and case observations.
    for rid, run in run_map.items():
        observed_pairs = obs_by_run.get(rid, [])
        observed_ids = [cid for cid, _ in observed_pairs]
        require(
            set(observed_ids) == set(run["selected"]) and len(observed_ids) == len(run["selected"]),
            f"run {rid}: selected vs observations bijection mismatch: "
            f"missing={sorted(set(run['selected']) - set(observed_ids))} "
            f"extra={sorted(set(observed_ids) - set(run['selected']))}",
        )
        obs_totals = {
            "PASS": sum(1 for _, o in observed_pairs if o["result"] == "PASS"),
            "FAIL": sum(1 for _, o in observed_pairs if o["result"] == "FAIL"),
            "BLOCKED": sum(1 for _, o in observed_pairs if o["result"] == "BLOCKED"),
            "NOT_RUN": EXPECTED_COUNTS["total"] - len(run["selected"]),
        }
        require(
            obs_totals == run["totals"],
            f"run {rid}: totals mismatch against observations: run={run['totals']} obs={obs_totals}",
        )
        require(
            sum(o["executed"] for _, o in observed_pairs) == run["executed_total"],
            f"run {rid}: executed_total mismatch against observations",
        )
        require(
            sum(o["skipped"] for _, o in observed_pairs) == run["skipped_total"] == 0,
            f"run {rid}: skipped_total mismatch against observations",
        )

    # Full recomputation of every case record and gap_summary.
    recomputed_cases: list[dict[str, Any]] = []
    for cid, meta in ledger_rows.items():
        actual_row = raw_cases_map[cid]
        expected_row = _build_case_record(cid, meta, actual_row["observations"], design_sha, passed_probe_cases)
        require(
            canonical_same(actual_row, expected_row),
            f"{cid}: case record does not match exact recomputation from ledger and observations",
        )
        recomputed_cases.append(expected_row)

    expected_gap_summary = _build_gap_summary(recomputed_cases)
    require(
        canonical_same(index.get("gap_summary"), expected_gap_summary),
        "gap_summary does not match exact recomputation from cases",
    )

    if receipt_entries is not None:
        rebuilt = build_index(
            receipt_entries,
            excluded_sources=(
                excluded_sources if excluded_sources is not None else index["excluded_non_official_sources"]
            ),
            repo_root=repo_root,
            base_sha=index["index_base_sha"],
            generated_at_utc=index["generated_at_utc"],
        )
        require(
            canonical_same(index, rebuilt),
            "index differs from full rebuild against pinned original receipts (tampered digest, metadata, or result)",
        )
        return {
            "valid": True,
            "verification_mode": "originals_reverified",
            "structure_valid": True,
            "originals_verified": True,
            "total_cases": len(cases),
            "runs": len(runs),
            "distinct_product_shas": len(expected_by_sha),
            "acceptance": gate["parent_acceptance_granted"],
        }

    return {
        "verification_mode": "structure_only_unverified_originals",
        "structure_valid": True,
        "originals_verified": False,
        "warning": (
            "Offline structural consistency check only; raw receipt.json and evidence_files SHA-256 digests "
            "were NOT re-verified against original artifacts or external pins. Pass --manifest with readable "
            "originals for full verification."
        ),
        "total_cases": len(cases),
        "runs": len(runs),
        "distinct_product_shas": len(expected_by_sha),
        "acceptance": gate["parent_acceptance_granted"],
    }


def _short_sha(sha: str) -> str:
    return sha[:8]


def _format_obs_cell(observations: list[dict[str, Any]]) -> str:
    """Format every observation individually with product SHA, tool SHA, run_id, channel, and result."""
    if not observations:
        return "無（NOT_RUN）"
    parts = []
    for obs in sorted(observations, key=lambda o: (o["product_sha"], o["tool_sha"], o["run_id"])):
        neg_tag = "(neg)" if obs["negative"] else ""
        base = (
            f"`{_short_sha(obs['product_sha'])}`/`{_short_sha(obs['tool_sha'])}` "
            f"`{obs['run_id']}` {obs['channel']}{neg_tag} {obs['result']} "
            f"(exec={obs['executed']},skip={obs['skipped']})"
        )
        if obs["result"] in ("BLOCKED", "FAIL") and obs.get("reason"):
            base += f" [{obs['reason']}]"
        if obs["observation_kind"] == "negative_unexpected_fail":
            base += "（負例非預期失敗，未達計數斷言）"
        parts.append(base)
    return "<br>".join(parts)


def _format_screen_gap_cell(case: dict[str, Any]) -> str:
    sgd = case["screen_gap_detail"]
    be = sgd["browsers_and_environments"]
    kb = sgd["keyboard"]
    cs = sgd["common_states"]
    parts = []
    if case["registered_probe"] is None:
        parts.append("無註冊瀏覽器探測（1280/1440/1600 均未測）")
    elif case["observation_counts"]["pass"] == 0:
        reached = sorted({w for o in case["observations"] for w in _captured_widths(o)})
        reached_text = "/".join(map(str, reached)) or "無"
        parts.append(f"已註冊探測但無 PASS 觀測（有畫面原件的寬度：{reached_text}；三寬均未通過）")
    else:
        if case["case_id"] == "S14.2" and any(
            o["probe_revision_profile"] in (
                "read_only_3width_plus_service_flow_1440",
                "read_only_3width_plus_service_flow_1440_strict",
            )
            for o in case["observations"]
            if o["observation_kind"] == "partial_pass"
        ):
            parts.append("寬度：唯讀 3 寬，service_flow 僅 1440px")
        else:
            parts.append("寬度：局部 3 寬，缺全狀態／全互動")
    if kb["observed_keyboard_actions"]:
        parts.append(f"鍵盤：僅局部({len(kb['observed_keyboard_actions'])})，缺完整 Tab／焦點恢復／雙捲動")
    else:
        parts.append("鍵盤：缺（無鍵盤斷言）")
    parts.append(f"狀態：{len(cs['partially_observed_states'])}/11 局部、{len(cs['unverified_states'])}/11 未驗")
    if be["split_sha_chrome_and_hosted_edge_only"]:
        parts.append("瀏覽器：Chrome 與 hosted Edge 分屬不同 SHA，缺同版成對")
    elif not be["chrome_pass_product_shas"] and not be["hosted_msedge_pass_product_shas"]:
        parts.append("瀏覽器：缺 Chrome 與 hosted Edge")
    elif not be["chrome_pass_product_shas"]:
        parts.append("瀏覽器：缺 Chrome")
    elif not be["hosted_msedge_pass_product_shas"]:
        parts.append("瀏覽器：缺 hosted Edge")
    else:
        parts.append("瀏覽器：已有同版 Chrome＋hosted Edge（局部）")
    parts.append(f"實機 Edge：未驗（沿用 `{WINDOWS_EDGE_PHYSICAL_ENTRY}`／UX4-UAT）")
    return "；".join(parts)


def render_markdown_tables(
    index: dict[str, Any],
    *,
    verification_mode: str = "originals_reverified",
) -> str:
    """Render deterministic Markdown gap & coverage tables from coverage-index.json."""
    lines: list[str] = []

    if verification_mode != "originals_reverified":
        lines.append("> [!WARNING]")
        lines.append(
            "> **離線結構檢查模式（`originals_verified=false`）**：本表僅通過結構與重算一致性檢查，"
            "尚未以獨立 `--manifest` 與可讀原件重驗 `receipt.json` 及 `evidence_files` SHA-256 摘要，不得視為已核實原件輸出。"
        )
        lines.append("")

    lines.append("### 1. 已匯入並經官方 `receipt.py` 核實之收據（按版本與輪次嚴格分列）")
    lines.append("")
    lines.append("| Product SHA | Tool SHA | Run ID | Channel | Neg | Selected | Exec | Skip | Result | Exit | Receipt SHA-256（前 12 碼） |")
    lines.append("|---|---|---|---|---|---:|---:|---:|---|---:|---|")
    for run in index["runs"]:
        sel = ", ".join(run["selected"])
        lines.append(
            f"| `{_short_sha(run['product_sha'])}` | `{_short_sha(run['tool_sha'])}` | `{run['run_id']}` | "
            f"{run['channel']} | {'Y' if run['negative'] else 'N'} | `{sel}` | {run['executed_total']} | "
            f"{run['skipped_total']} | {run['result']} | {run['exit_code']} | `{run['receipt_sha256'][:12]}` |"
        )
    lines.append("")
    lines.append("> [!IMPORTANT]")
    lines.append("> 以上收據全部屬於 `coverage=PARTIAL`、`acceptance=NOT_RUN` 之合成資料局部探測；不同 `product_sha` 與不同 `run_id` 嚴格分開呈現，不得拼接成同版驗收通過。")
    lines.append("")

    if index.get("excluded_non_official_sources"):
        lines.append("### 2. 明確排除之非官方／未通過校驗來源")
        lines.append("")
        lines.append("| 來源 | 類型 | 排除原因 | 是否匯入 |")
        lines.append("|---|---|---|---|")
        for ex in index["excluded_non_official_sources"]:
            lines.append(f"| `{ex['source_ref']}` | `{ex['kind']}` | {ex['reason']} | 否 |")
        lines.append("")

    lines.append("### 3. 七條端到端跨部門流程（`E2E-01`–`E2E-07`）")
    lines.append("")
    lines.append("| E2E ID | 流程名稱（對應 `docs/ux-v5/text/E2E.txt`） | 節點數（含局部觀測） | 例外恢復路徑 | 正式入口／探測 | 逐輪局部觀測（含 `run_id`） | 驗收狀態 | 責任任務 |")
    lines.append("|---|---|---:|---:|---|---|---|---|")
    journey_cases = [c for c in index["cases"] if c["kind"] == "journey"]
    for c in journey_cases:
        jd = c["journey_detail"]
        probe = c["registered_probe"]["test_id"] if c["registered_probe"] else "無"
        obs = _format_obs_cell(c["observations"])
        owners = ", ".join(c["owner_tasks"])
        partial_nodes = sum(1 for n in jd["nodes"] if n["status"] == "PARTIAL_ONLY")
        lines.append(
            f"| `{c['case_id']}` | {jd['name']} | {len(jd['nodes'])}（{partial_nodes}） | "
            f"{len(jd['exception_and_recovery_paths'])} | `{probe}` | {obs} | `{c['acceptance_status']}` | {owners} |"
        )
    lines.append("")
    lines.append("#### 3.1 七條 E2E 逐節點／雙軸與例外恢復缺件明細")
    lines.append("")
    lines.append("| E2E ID | 軸／編號 | UC 參照 | 節點／例外情境 | 必要斷言／預期行為 | 狀態 | 缺件說明 | 責任任務 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for c in journey_cases:
        jd = c["journey_detail"]
        for node in jd["nodes"]:
            uc_text = ", ".join(node["uc_refs"])
            owners = ", ".join(node["responsible_tasks"])
            lines.append(
                f"| `{c['case_id']}` | `{node['axis']}` / `{node['node_id']}` | {uc_text} | "
                f"{node['node_title']} | {node['required_assertion']} | `{node['status']}` | "
                f"{node['missing_gap']} | {owners} |"
            )
        for path in jd["exception_and_recovery_paths"]:
            owners = ", ".join(path["responsible_tasks"])
            lines.append(
                f"| `{c['case_id']}` | `exception_recovery` / `{path['path_id']}` | — | "
                f"{path['scenario']} | {path['expected_behavior']} | `{path['status']}` | "
                f"{path['missing_gap']} | {owners} |"
            )
    lines.append("")

    lines.append("### 4. 89 條正常流程與 199 個原稿例外（逐案例 288 列明細，含 `run_id` 與缺件）")
    lines.append("")
    lines.append("| Case ID | Flow ID | 類型 | 子流程名稱 | 正式入口／探測 | 逐輪觀測（分版分輪含 `run_id`） | 驗收狀態 | 缺件原因 | 責任／追蹤卡 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    flow_cases = [c for c in index["cases"] if c["kind"] in ("normal", "exception")]
    for c in sorted(flow_cases, key=lambda r: (r["flow_detail"]["flow_id"], 0 if r["kind"] == "normal" else 1, r["case_id"])):
        fd = c["flow_detail"]
        probe = f"`{c['registered_probe']['test_id']}`" if c["registered_probe"] else "無"
        obs_label = _format_obs_cell(c["observations"])
        gap_text = ", ".join(f"`{g}`" for g in c["gap"]["gap_reasons"])
        cards = ", ".join(dict.fromkeys([*c["owner_tasks"], *c["gap"]["delegated_tracking_cards"]]))
        kind_label = "正常" if c["kind"] == "normal" else "例外"
        lines.append(
            f"| `{c['case_id']}` | `{fd['flow_id']}` | {kind_label} | {fd['flow_title']} | "
            f"{probe} | {obs_label} | `{c['acceptance_status']}` | {gap_text} | {cards} |"
        )
    lines.append("")

    lines.append("### 5. 60 個畫面模式（逐畫面寬度、鍵盤、11 共用狀態、Hosted vs 實機 Edge `UX4-UAT` 缺件）")
    lines.append("")
    lines.append("| Screen ID | 畫面名稱 | 候選路由 | 正式探測 | 逐輪觀測（分版分輪含 `run_id`） | 寬度／鍵盤／11 狀態／瀏覽器（Hosted vs 實機）缺件 | 責任／追蹤卡 |")
    lines.append("|---|---|---|---|---|---|---|")
    for c in index["cases"]:
        if c["kind"] != "screen":
            continue
        req = c["screen_requirements"]
        routes = ", ".join(f"`{r}`" for r in req["candidate_existing_routes"]) or "—"
        probe = f"`{c['registered_probe']['test_id']}`" if c["registered_probe"] else "無"
        obs = _format_obs_cell(c["observations"])
        cards = ", ".join(dict.fromkeys([*c["owner_tasks"], *c["gap"]["delegated_tracking_cards"]]))
        gap_note = _format_screen_gap_cell(c)
        lines.append(f"| `{c['case_id']}` | {req['name']} | {routes} | {probe} | {obs} | {gap_note} | {cards} |")
    lines.append("")
    return "\n".join(lines)


def _load_manifest(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    manifest = decode_strict_json(path.read_bytes())
    require(isinstance(manifest, dict), "manifest must be a JSON object")
    receipts = manifest.get("receipts", [])
    require(isinstance(receipts, list), "manifest.receipts must be a list")
    excluded = manifest.get("excluded_non_official_sources", [])
    require(isinstance(excluded, list), "manifest.excluded_non_official_sources must be a list")
    return receipts, excluded


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, help="JSON manifest describing official UX5-UAT/1 receipt entries")
    parser.add_argument("--output", type=Path, help="Output path for coverage-index.json")
    parser.add_argument("--verify-index", type=Path, help="Validate an existing coverage-index.json")
    parser.add_argument("--render-markdown", type=Path, help="Render Markdown tables from an existing coverage-index.json")
    parser.add_argument(
        "--structure-only",
        action="store_true",
        help="Explicitly run offline structural verification only (does NOT verify raw receipts or evidence digests)",
    )
    parser.add_argument(
        "--index-sha256",
        default=None,
        help="Independent 64-char lowercase hex SHA-256 pin for the coverage-index.json file being verified or rendered",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=ROOT,
        help="Repository root containing git commits and receipt.py (defaults to this repository)",
    )
    parser.add_argument(
        "--base-sha",
        default=None,
        help="Full 40-char base commit SHA recorded or enforced as index_base_sha (defaults to HEAD on build)",
    )
    parser.add_argument(
        "--operational-acceptance-sha",
        default=None,
        help="Acceptance SHA to enforce (rejected unless single full verified run matches)",
    )
    args = parser.parse_args()

    try:
        modes = [bool(args.verify_index), bool(args.render_markdown), bool(args.output)]
        require(sum(modes) == 1, "specify exactly one mode: (--manifest + --output), --verify-index, or --render-markdown")

        repo_root = args.repo_root.resolve()

        if args.verify_index or args.render_markdown:
            target = args.verify_index or args.render_markdown
            require(
                bool(args.manifest) ^ bool(args.structure_only),
                "verify/render requires exactly one of --manifest (full originals re-verification) or --structure-only (offline structural check)",
            )
            raw_bytes = target.read_bytes()
            data = decode_strict_json(raw_bytes)
            receipts, excluded = _load_manifest(args.manifest) if args.manifest else (None, None)
            result = validate_index(
                data,
                repo_root=repo_root,
                receipt_entries=receipts,
                excluded_sources=excluded,
                operational_acceptance_sha=args.operational_acceptance_sha,
                base_sha=args.base_sha,
                expected_index_sha256=args.index_sha256,
                raw_index_bytes=raw_bytes,
            )
            if args.verify_index:
                print(json.dumps(result, ensure_ascii=False))
            else:
                print(render_markdown_tables(data, verification_mode=result["verification_mode"]))
            return 0

        require(args.manifest is not None, "build mode requires both --manifest and --output")
        require(not args.structure_only, "--structure-only is not applicable to build mode")
        require(args.index_sha256 is None, "--index-sha256 is only applicable to --verify-index or --render-markdown")
        receipts, excluded = _load_manifest(args.manifest)
        index = build_index(
            receipts,
            excluded_sources=excluded,
            repo_root=repo_root,
            base_sha=args.base_sha,
            operational_acceptance_sha=args.operational_acceptance_sha,
        )
        verify_result = validate_index(
            index,
            repo_root=repo_root,
            receipt_entries=receipts,
            excluded_sources=excluded,
            operational_acceptance_sha=args.operational_acceptance_sha,
            base_sha=index["index_base_sha"],
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        out_text = json.dumps(index, ensure_ascii=False, indent=2) + "\n"
        args.output.write_text(out_text, encoding="utf-8")
        print(
            json.dumps(
                {
                    "output": str(args.output),
                    "index_sha256": sha256_bytes(out_text.encode("utf-8")),
                    "verification_mode": verify_result["verification_mode"],
                    "ledger_counts": index["ledger_counts"],
                    "runs": len(index["runs"]),
                    "distinct_product_shas": list(index["by_product_sha"].keys()),
                    "operational_acceptance_sha": index["acceptance_gate"]["operational_acceptance_sha"],
                    "parent_acceptance_granted": index["acceptance_gate"]["parent_acceptance_granted"],
                },
                ensure_ascii=False,
            )
        )
        return 0
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

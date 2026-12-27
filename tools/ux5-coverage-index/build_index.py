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


def require(condition: Any, message: str) -> None:
    if not condition:
        raise ValueError(message)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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


# Grounded in tests/e2e/ux5_uat/receipt.py PROBES and REFUND_CASES.
# Keys MUST equal set(receipt.PROBES) | set(receipt.REFUND_CASES) (20 exact IDs).
PROBE_ASSERTION_SPECS: dict[str, dict[str, Any]] = {
    "S00.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::workbench_evidence",
        "verified_assertions": [
            "1280/1440/1600x900 zh-TW Asia/Taipei browser viewport and brand/version consistency",
            "Role service-agent selects completed filter and searches synthetic case title",
            "12 unique support:<uuid> records match GET /api/v1/work-items; negative mode intentionally expects 13 (completed-count FAIL)",
        ],
        "side_effect_controls": [
            "write_requests == 0",
            "before == after for ids, outbox, relayed_events",
            "skip/skipped marker absent in trace and checks",
        ],
        "unverified_scope": [
            "Work item claim/reassign mutations and conflict handling",
            "All 11 common states and non-smoke S00.1 filters/actions",
            "Persistent DB storage and real external providers",
        ],
    },
    "S00.2": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::profile_evidence",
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
            "S01.1/S01.2 full modes and UC-01-A..D end-to-end flows",
            "LegendFlow real integration and persistent DB restart",
        ],
    },
    "S02.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::catalog_evidence",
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
            "UC-02-A..C full exception/recovery paths",
            "Pantheon real source connection and persistent DB",
        ],
    },
    "S03.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::matching_evidence",
        "verified_assertions": [
            "1280/1440/1600x900 suitability-reviewer opens assessment and triggers evaluate POST with If-Match",
            "Result version 3 / evaluation 2 lists 5 models with expected eligible/needs_review/excluded reasons",
            "Reload re-reads persisted view; sales role receives 403 on assessment and matching with cleared view",
        ],
        "side_effect_controls": [
            "write_requests == 1 (evaluate POST only), external_requests == 0",
            "Exactly 1 matching audit and 1 matching outbox event per width; relay contains matching correlation once",
            "handoffs == 0, clarifications == 0",
        ],
        "unverified_scope": [
            "S03.2 clarification drawer, No Match correction, major-change re-evaluation",
            "Lost-response reload recovery and multi-process persistence",
            "UC-03-A..C full flows and approved suitability policy",
        ],
    },
    "S07.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::research_evidence",
        "verified_assertions": [
            "1280/1440/1600x900 analyst-signer loads GET /api/v1/report-versions/{id} once per width (ETag \"4\", ready_to_sign)",
            "Empty and unverified UUID credential inputs both display 資格未確認 with sign button disabled and blocking reason",
        ],
        "side_effect_controls": [
            "write_requests == 0, external_requests == 0",
            "3 M07 read audits matched; zero sign requests, signatures, publications, or new commands",
            "M07/M08 snapshots and platform counters unchanged",
        ],
        "unverified_scope": [
            "Eligible signer preview, re-authentication, sign submission, unknown sign recovery, auto-publication",
            "S07.2 and UC-07-A..D full flows",
            "Agora/Servant and real e-signature provider",
        ],
    },
    "S08.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::delivery_evidence",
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
            "S08.2 correction/retraction, resend, unknown delivery recovery, multi-member private isolation",
            "Shared research readability decoupled from individual recommendation entitlement",
            "UC-08-A..D and real channel send providers",
        ],
    },
    "S09.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::member_evidence",
        "verified_assertions": [
            "1280/1440/1600x900 member-b reads workspace list, withdrawable authorizations, and contract detail v3 ETag \"3\"",
            "Reload returns to list and re-opens same contract via keyboard Enter",
            "Switch to member-a returns empty lists and 404 MEMBER_WORKSPACE_NOT_FOUND with cleared view",
        ],
        "side_effect_controls": [
            "write_requests == 0, external_requests == 0",
            "Member aggregate, M02 authority, 2 setup commands/audits/events unchanged",
            "platform counters unchanged",
        ],
        "unverified_scope": [
            "S09.2, S10.1, S10.2 activation drawer, data refresh request, withdrawal/adoption commands",
            "UC-09-A..C and UC-10-A..C full flows",
            "Persistent DB and real holdings provider",
        ],
    },
    "S14.2": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::service_evidence",
        "verified_assertions": [
            "1280/1440/1600x900 read-only probe (4a331bb4, f4e9c65b, 423b9079): service-agent reads support queue, opens v2/v3 cases across work and history tabs via Enter, reloads v3 route with strong ETag, and sales receives 403 forbidden with cleared view",
            "1440px service_flow (f4e9c65b onward; tightened in 423b9079 with SERVICE_PATHS, version, and timezone checks): 26 UI stage screenshots covering schedule/case/close/reopen/activity states",
            "service_flow verifies 13 SERVICE_WRITES including update_annual_review idempotent replay, 412 stale-version conflict on save_case_progress, fulfillment time correction, resolve/reopen, activity attendance, and 4 injected network faults (SERVICE_FAULTS)",
        ],
        "side_effect_controls": [
            "Read-only 3-width phase: write_requests == 0, external_requests == 0; M13 store unchanged aside from expected successful read audits; platform counters unchanged",
            "1440px service_flow phase (f4e9c65b onward): external_requests == 0; update_annual_review replay does not duplicate write or prompt again; 412 stale conflict on save_case_progress preserves prior state",
        ],
        "unverified_scope": [
            "Full 3-width (1280/1440/1600) coverage of S14.1/S14.3 modes, all 11 common states, and complete UC-14-A..E cross-department lifecycle",
            "Service fulfillment/cost rate approval and real customer messaging",
            "Each receipt is bound to its own tool_sha: 4a331bb4 covers read-only 3-width probe only; f4e9c65b adds 1440px service_flow; 423b9079 tightens SERVICE_PATHS/version/timezone checks",
        ],
    },
    "S15.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::reconciliation_evidence",
        "verified_assertions": [
            "1280/1440/1600x900 finance-operator lists unmatched_settlement (1200 TWD) and opens source via Tab/Enter",
            "Strong ETag \"1\", PSP/batch/original txn/bank row/gross 1200/fee 24/net 1176/attachment SHA-256 verified",
            "Deep link and reload re-read source; sales receives 2x 403 with cleared view; cross-tenant finance 404",
        ],
        "side_effect_controls": [
            "write_requests == 0, external_requests == 0",
            "M14 snapshot unchanged aside from 6 read audits per width; fake provider calls unchanged",
            "platform counters unchanged",
        ],
        "unverified_scope": [
            "Payment matching/reconciliation review commands, duplicate payment handling, chargebacks",
            "UC-15-A full flow and S15.3 payable subledger (tracked under UX5-LEDGER)",
            "Real PSP/bank settlement feeds",
        ],
    },
    "S15.2": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::revenue_evidence",
        "verified_assertions": [
            "1280/1440/1600x900 finance-operator lists 2 revenue runs plus analytics metrics/service-economics",
            "Tab/Enter opens calculated (ETag \"1\") and posted (ETag \"2\", 34285.71/1714.29 TWD) runs with journal index",
            "sales receives 403 on list, analytics, and manual batch ID lookup with cleared view; cross-tenant 404",
        ],
        "side_effect_controls": [
            "write_requests == 0, external_requests == 0",
            "M14/M12 unchanged aside from 3 read audits per width",
            "platform counters unchanged",
        ],
        "unverified_scope": [
            "Revenue run submit/review/post/close/correction UI commands and S15.3 vendor payables",
            "UX5-LEDGER finance product and shared fixture gaps",
            "Approved accounting/tax policy and persistent DB",
        ],
    },
    "S16.2": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::refund_evidence",
        "verified_assertions": [
            "1280/1440/1600x900 finance-operator opens unknown refund v6 reconciliation_required",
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
            "Real payment gateway and persistent DB",
        ],
    },
    "S17.3": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::aml_evidence",
        "verified_assertions": [
            "1280/1440/1600x900 aml-officer reads restricted AML case and filing v3 ETag \"3\"",
            "Unauthorized role receives 403 with cleared view and matching rejected audit record",
        ],
        "side_effect_controls": [
            "read_requests == len(AML_READS), write_requests == 0, external_requests == 0",
            "AML unchanged == True, before == after (outbox=4, commands=4, submissions=0, lookups=0)",
            "platform commands/outbox == 0",
        ],
        "unverified_scope": [
            "AML filing decision, submission, receipt recovery, EDD and S17.1/S17.2 modes",
            "UC-17-A..D full flows and export/download isolation",
            "Real AML screening/filing providers and regulatory policy",
        ],
    },
    "S18.3": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::compliance_evidence",
        "verified_assertions": [
            "1280/1440/1600x900 compliance-reviewer reads materials and policies v2 ETag \"2\" with TBD service gates",
            "Line revision v1 SHA-256 and 3 synthetic evidence asset digests match canonical values",
            "sales receives 2x 403 AUTHORIZATION_DENIED with cleared view",
        ],
        "side_effect_controls": [
            "read_requests == 4, write_requests == 0, external_requests == 0",
            "compliance world unchanged == True, unexpected_reads == 0, assets=5/outbox=1/pending_retries=0/relayed_events=0",
        ],
        "unverified_scope": [
            "Policy proposal/approval/effective transitions, S18.1/S18.2 material review & usage evidence",
            "UC-18-A..C full flows",
            "Approved company policies (currently TBD)",
        ],
    },
    "S19.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::people_evidence",
        "verified_assertions": [
            "1280/1440/1600x900 hr-supervisor lists staff, switches to analyst-signer v7 ETag \"7\", reloads and re-selects",
            "Keyboard expands qualification registry and periodic review details (synthetic/TBD policy)",
            "Switch to member-a yields 2x 403 PEOPLE_STAFF_REQUIRED with cleared view and matching reference code",
        ],
        "side_effect_controls": [
            "write_requests == 0, external_requests == 0",
            "People projection, 6 existing commands, receipts, outbox unchanged",
            "platform command audits empty for GET path",
        ],
        "unverified_scope": [
            "Qualification/training/COI change commands, immediate offboarding revocation, handover",
            "S19.2/S19.3/S21.1 modes and UC-19-A..C / UC-21-A..B full flows",
            "Corporate IdP integration and real personnel policies",
        ],
    },
    "S20.1": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::audit_evidence",
        "verified_assertions": [
            "1280/1440/1600x900 internal-auditor creates plan, audit-reviewer approves, triggers 409 AUDIT_POPULATION_INSUFFICIENT",
            "Source v2 supplement locks 3 samples at v6, reloads plan and read-only evidence originals",
            "receipt.audit_plan reconstructs scope, manifest, sha256-rank-v1 lock, and evidence pack SHA-256",
        ],
        "side_effect_controls": [
            "Exactly 3 plans across 3 widths, 5 source proofs per plan",
            "Sample snapshots match immutable source SHA-256 and version transitions 1->6",
        ],
        "unverified_scope": [
            "A-E02 plan revision change, S20.2/S20.3 full 3-width coverage, C-N01 closing report send/receive (tracked under UX5-AUDIT-DEV-22)",
            "Production M14 population proof interface and approved sampling policy",
            "Windows Edge intermittent shutdown timeout investigation (see UX5-UAT-DEV-23)",
        ],
    },
    "S21.2": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::recovery_evidence",
        "verified_assertions": [
            "1280/1440/1600x900 finance-operator filters jobs, opens unknown refund recovery record by correlation, returns, Shift+Tab refresh, reloads",
            "Cross-checks original refund/payment/version and unchanged pending state",
        ],
        "side_effect_controls": [
            "write_requests == 0, external_requests == 0",
            "Zero provider calls and zero new recovery events",
            "World snapshot matches refund-world.json after state in paired refund runs",
        ],
        "unverified_scope": [
            "Recovery approval/execution/close commands (UC-21-C..G) and S21.3 full mode",
            "Multi-process durable DB restart recovery and real external provider lookup",
        ],
    },
    "S21.4": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::analytics_evidence",
        "verified_assertions": [
            "1280/1440/1600x900 finance-operator checks gap period unavailable, mock segmented 124.175, economics 800.01/4999.99, drill-down records",
            "service-agent sees summary only (403 on records and service-economics)",
            "sales receives 403 ANALYTICS_ACCESS_DENIED with zero tables and zero detail requests",
        ],
        "side_effect_controls": [
            "before == after for outbox/relayed_events/assets/pending_retries",
            "write_requests == 0, external_requests == 0",
        ],
        "unverified_scope": [
            "Mature upgrade/renewal cohort from production ledger inputs (E2E-G06)",
            "Approved cost policy/rate sources and full UC-21-H analytics verification",
        ],
    },
    "UX5-UC-16-C-N01": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::apply_refund_chain",
        "verified_assertions": [
            "Requires both S16.2 and S21.2 PASS in the same run with refund-world.after == effects-recovery-world.before",
            "Webhook settlement callback accepted then duplicate yields v7 accounting_adjusted, active entitlement retained",
            "validate_return verifies maker 403, stale If-Match 412, checker request_changes 200 -> v2 rejected without changing settlement",
        ],
        "side_effect_controls": [
            "submit_calls == 1 across timeout/query/webhook replay",
            "journals +1, outbox +1 on first callback; replay adds 0 journals and 0 outbox",
            "return_for_correction leaves settlement journal unchanged",
        ],
        "unverified_scope": [
            "UI-driven approval/return/resubmit and definitive failure recovery",
            "Real PSP webhook/query and persistent PostgreSQL transaction durability",
        ],
    },
    "UX5-UC-16-C-E01": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::apply_refund_chain",
        "verified_assertions": [
            "Same-run pairing of S16.2 unknown refund read and S21.2 correlation-linked recovery lookup",
            "Callback settlement replay confirms no duplicate payout or journal creation",
        ],
        "side_effect_controls": [
            "submit_calls == 1; replay status == duplicate with unchanged journals/outbox",
        ],
        "unverified_scope": [
            "Cross-page UI navigation click-through from S16.2 to S21.2",
            "UI recovery execution approval/closure and real PSP outage investigation",
        ],
    },
    "E2E-05": {
        "verifier_symbol": "tests/e2e/ux5_uat/receipt.py::validate_settlement",
        "verified_assertions": [
            "Same-run partial refund chain connecting S16.2, S21.2, webhook settlement, journal debit/credit, entitlement retention, and commission reversal trace",
            "Commission adjustment replay returns identical adjustment ID without double reversal",
        ],
        "side_effect_controls": [
            "submit_calls == 1; journals +1; outbox +1; commission reversal idempotent across replay",
            "Active contract entitlement remains active for non-terminated duplicate-payment path",
        ],
        "unverified_scope": [
            "Full E2E-05 dual-contract, prepaid unearned revenue, tax, chargeback, policy A/B, and full E calculation",
            "Approved accounting/commission policies and real payment provider",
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

    flow_doc = decode_strict_json(raw[receipt.SOURCES[0]])
    screen_doc = decode_strict_json(raw[receipt.SOURCES[1]])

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
                "partial_only": True,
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
                "partial_only": True,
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
            "verified_assertions": list(spec["verified_assertions"]) if spec else [],
            "side_effect_controls": list(spec["side_effect_controls"]) if spec else [],
            "unverified_scope": list(spec["unverified_scope"]) if spec else ["No registered official browser or E2E probe"],
            "side_effect_verification": (
                {
                    "status": "partial_probe_controls_defined",
                    "controls": list(spec["side_effect_controls"]),
                    "full_acceptance_verified": False,
                }
                if spec
                else {
                    "status": "unverified",
                    "reason": "no_registered_formal_entry_or_side_effect_counter_artifact",
                    "full_acceptance_verified": False,
                }
            ),
        }
        if kind in ("normal", "exception"):
            entry["flow_detail"] = flow_index[key]
        elif kind == "screen":
            entry["screen_requirements"] = screen_index[key]
        elif kind == "journey":
            entry["journey_detail"] = {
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

    # Re-check skipped and counts on verified output.
    executed_total = sum(row["executed"] for row in verified["cases"])
    skipped_total = sum(row["skipped"] for row in verified["cases"])
    require(skipped_total == 0, f"verified receipt unexpectedly contains skipped={skipped_total}")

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
    require(bool(FULL_SHA_RE.fullmatch(target_sha)), f"operational_acceptance_sha must be 40-char lowercase hex: {target_sha!r}")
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
    by_product_sha: dict[str, dict[str, Any]] = {}

    for run in imported_runs:
        run_summary = {k: v for k, v in run.items() if k != "cases"}
        run_summaries.append(run_summary)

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
                "selected": run["selected"],
                "totals": run["totals"],
                "executed_total": run["executed_total"],
                "skipped_total": run["skipped_total"],
                "result": run["result"],
                "exit_code": run["exit_code"],
                "receipt_sha256": run["receipt_sha256"],
                "source_ref": run["source_ref"],
            }
        )

        selected_set = set(run["selected"])
        for case_row in run["cases"]:
            cid = case_row["case_id"]
            if cid not in selected_set:
                continue
            observations_by_case[cid].append(
                {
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
                    "result": case_row["result"],
                    "executed": case_row["executed"],
                    "skipped": case_row["skipped"],
                    "reason": case_row["reason"],
                    "evidence_files": dict(case_row["evidence"]),
                    "partial_only": True,
                }
            )

    cases_out: list[dict[str, Any]] = []
    task_gaps: dict[str, dict[str, int]] = defaultdict(lambda: {"total_cases": 0, "with_registered_probe": 0, "with_verified_partial_observation": 0, "open_gaps": 0})
    e2e_summary: list[dict[str, Any]] = []
    screen_summary: dict[str, Any] = {
        "total_screens": 0,
        "with_registered_probe": 0,
        "with_chrome_partial_obs": 0,
        "with_edge_partial_obs": 0,
        "with_full_11_states_3_widths_keyboard_verified": 0,
        "without_any_probe": 0,
    }

    for cid, meta in ledger_rows.items():
        obs = observations_by_case.get(cid, [])
        kind = meta["kind"]
        has_probe = meta["registered_probe"] is not None
        has_partial_obs = len(obs) > 0
        delegated = delegated_cards_for(cid, meta["owner_tasks"])
        gap_reasons: list[str] = []
        if not has_probe:
            gap_reasons.append("no_registered_official_probe")
        if has_probe and not has_partial_obs:
            gap_reasons.append("no_verified_receipt_for_registered_probe")
        if has_partial_obs:
            gap_reasons.append("partial_probe_only_not_full_acceptance")
        gap_reasons.append("missing_same_integrated_sha_same_run_full_acceptance")
        if kind == "screen":
            gap_reasons.append("missing_full_11_common_states_and_all_actions_verification")
            channels_seen = {o["channel"] for o in obs if o["result"] == "PASS" and not o["negative"]}
            if "chrome" not in channels_seen:
                gap_reasons.append("missing_chrome_3width_observation")
            if "msedge" not in channels_seen:
                gap_reasons.append("missing_msedge_3width_observation")
            screen_summary["total_screens"] += 1
            if has_probe:
                screen_summary["with_registered_probe"] += 1
            else:
                screen_summary["without_any_probe"] += 1
            if "chrome" in channels_seen:
                screen_summary["with_chrome_partial_obs"] += 1
            if "msedge" in channels_seen:
                screen_summary["with_edge_partial_obs"] += 1
        elif kind == "journey":
            e2e_summary.append(
                {
                    "case_id": cid,
                    "name": meta["journey_detail"]["name"],
                    "owner_task_ids": meta["owner_tasks"],
                    "has_registered_probe": has_probe,
                    "partial_observation_count": len(obs),
                    "distinct_product_shas": sorted({o["product_sha"] for o in obs}),
                    "acceptance_status": "NOT_RUN",
                    "gap_reasons": list(gap_reasons),
                }
            )

        for owner in meta["owner_tasks"]:
            tstat = task_gaps[owner]
            tstat["total_cases"] += 1
            if has_probe:
                tstat["with_registered_probe"] += 1
            if has_partial_obs:
                tstat["with_verified_partial_observation"] += 1
            tstat["open_gaps"] += 1

        cases_out.append(
            {
                "case_id": cid,
                "kind": kind,
                "owner_tasks": meta["owner_tasks"],
                "design_sha": design_sha,
                "registered_probe": meta["registered_probe"],
                "verified_assertions": meta["verified_assertions"],
                "side_effect_controls": meta["side_effect_controls"],
                "side_effect_verification": meta["side_effect_verification"],
                "unverified_scope": meta["unverified_scope"],
                "flow_detail": meta.get("flow_detail"),
                "screen_requirements": meta.get("screen_requirements"),
                "journey_detail": meta.get("journey_detail"),
                "formal_entry": meta["registered_probe"]["entry"] if meta["registered_probe"] else None,
                "executed_count": sum(o["executed"] for o in obs),
                "skipped_count": sum(o["skipped"] for o in obs),
                "observed_product_shas": sorted({o["product_sha"] for o in obs}),
                "observed_tool_shas": sorted({o["tool_sha"] for o in obs}),
                "evidence_locations": [o["source_ref"] for o in obs],
                "observations": obs,
                "acceptance_status": "NOT_RUN",
                "gap": {
                    "has_gap": True,
                    "responsible_tasks": meta["owner_tasks"],
                    "delegated_tracking_cards": delegated,
                    "gap_reasons": gap_reasons,
                    "reproducible_command": reproducible_command_for(cid, kind),
                },
            }
        )

    counts = Counter(row["kind"] for row in cases_out)
    safe_excluded = []
    for item in excluded_sources or []:
        safe_excluded.append(
            {
                "source_ref": item["source_ref"],
                "kind": item["kind"],
                "reason": item["reason"],
                "imported": False,
            }
        )

    timestamp = generated_at_utc or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    index = {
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
        "parallel_delegation": {
            "UX5-LEDGER": "財務產品與共享整合測資修正（S15.*、UC-15-*）",
            "UX5-AUDIT-DEV-22": "UC-20 固定產品版雙瀏覽器十二列收證（S20.*、UC-20-*）",
            "UX5-UAT": "保留全部 23 項相依、operational_acceptance_sha 與 ux_v5_acceptance_report 正式驗收",
        },
        "acceptance_gate": {
            "operational_acceptance_sha": None,
            "ux_v5_acceptance_report": None,
            "parent_acceptance_granted": False,
            "same_version_same_run_full_acceptance": False,
            "non_qualifying_signals_excluded": list(NON_QUALIFYING_SIGNALS),
            "reason": "All imported receipts are official UX5-UAT/1 partial probes (coverage=PARTIAL, acceptance=NOT_RUN); multi-version and multi-run evidence are kept separated and parent UX5-UAT prerequisites remain open.",
        },
        "runs": run_summaries,
        "by_product_sha": dict(sorted(by_product_sha.items())),
        "excluded_non_official_sources": safe_excluded,
        "cases": cases_out,
        "gap_summary": {
            "total_cases": len(cases_out),
            "registered_probe_cases": sum(1 for c in cases_out if c["registered_probe"] is not None),
            "unmapped_cases": sum(1 for c in cases_out if c["registered_probe"] is None),
            "cases_with_partial_observation": sum(1 for c in cases_out if len(c["observations"]) > 0),
            "cases_without_any_observation": sum(1 for c in cases_out if len(c["observations"]) == 0),
            "cases_with_open_gap": sum(1 for c in cases_out if c["gap"]["has_gap"]),
            "by_kind": dict(counts),
            "by_task": dict(sorted(task_gaps.items())),
            "e2e_journeys": e2e_summary,
            "screens": screen_summary,
            "external_boundaries_not_connected": ["Pantheon", "LegendFlow", "Agora/Servant"],
            "pending_company_policies": "TBD (synthetic draft rules only; not production approved)",
        },
    }
    return index


def validate_index(index: dict[str, Any], *, repo_root: Path = ROOT) -> dict[str, Any]:
    """Validate structural, ledger, anti-stitching, and non-acceptance invariants."""
    ledger_rows, source_hashes, design_sha = load_ledger(repo_root)
    parent_deps = load_parent_dependencies()

    require(isinstance(index, dict), "index root must be an object")
    require(index.get("schema") == INDEX_SCHEMA, f"invalid schema: {index.get('schema')!r}")
    require(bool(FULL_SHA_RE.fullmatch(str(index.get("index_base_sha", "")))),
            f"invalid index_base_sha: {index.get('index_base_sha')!r}")
    require(index.get("design_sha") == design_sha, f"design_sha mismatch: {index.get('design_sha')!r}")
    require(index.get("ledger_source_sha256") == source_hashes, "ledger_source_sha256 mismatch with current repo sources")
    require(index.get("ledger_counts") == EXPECTED_COUNTS, f"ledger_counts mismatch: {index.get('ledger_counts')!r}")
    require(index.get("parent_task") == "UX5-UAT", "parent_task must be UX5-UAT")
    require(index.get("parent_dependencies_preserved") == parent_deps, "parent_dependencies_preserved mismatch")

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

    excluded_list = index.get("excluded_non_official_sources", [])
    require(isinstance(excluded_list, list), "excluded_non_official_sources must be a list")
    for ex_item in excluded_list:
        require(isinstance(ex_item, dict) and ex_item.get("imported") is False,
                f"excluded non-official source must have imported=false: {ex_item!r}")

    runs = index.get("runs")
    require(isinstance(runs, list), "runs must be a list")
    run_map: dict[str, dict[str, Any]] = {}
    for run in runs:
        require(isinstance(run, dict), "run entry must be an object")
        require(FULL_SHA_RE.fullmatch(str(run.get("product_sha", ""))), "invalid run product_sha")
        require(FULL_SHA_RE.fullmatch(str(run.get("tool_sha", ""))), "invalid run tool_sha")
        require(SHA256_RE.fullmatch(str(run.get("receipt_sha256", ""))), "invalid run receipt_sha256")
        require(run.get("coverage") == "PARTIAL", f"unexpected run coverage: {run.get('coverage')!r}")
        require(run.get("acceptance") == "NOT_RUN", f"unexpected run acceptance: {run.get('acceptance')!r}")
        require(is_exact_int(run.get("skipped_total")) and run.get("skipped_total") == 0, "run contains skipped cases")
        require(is_exact_int(run.get("executed_total")) and run.get("executed_total") >= 0, "invalid executed_total")
        require(run.get("channel") in ALLOWED_CHANNELS, f"invalid channel: {run.get('channel')!r}")
        validate_exact_selected_ids(run.get("selected"), ledger_rows)
        totals = run.get("totals")
        require(isinstance(totals, dict) and set(totals.keys()) == set(ALLOWED_OBSERVATION_RESULTS),
                f"invalid run totals keys: {totals!r}")
        require(all(is_exact_int(v) and v >= 0 for v in totals.values()),
                f"invalid run totals values: {totals!r}")
        require(sum(totals.values()) == EXPECTED_COUNTS["total"],
                f"run totals sum must equal {EXPECTED_COUNTS['total']}")
        require(run["executed_total"] == totals["PASS"] + totals["FAIL"],
                "run executed_total does not match PASS + FAIL totals")
        rid = run.get("run_id")
        require(isinstance(rid, str) and rid not in run_map, f"duplicate or invalid run_id: {rid!r}")
        run_map[rid] = run

    by_sha = index.get("by_product_sha")
    require(isinstance(by_sha, dict), "by_product_sha must be an object")
    expected_shas = sorted({r["product_sha"] for r in runs})
    require(sorted(by_sha.keys()) == expected_shas, "by_product_sha keys do not match runs")
    for psha, bucket in by_sha.items():
        require(isinstance(bucket, dict), f"{psha}: bucket must be an object")
        require(bucket.get("product_sha") == psha, f"{psha}: bucket product_sha mismatch")
        require(bucket.get("same_run_complete") is False, f"{psha}: same_run_complete must be false")
        require(bucket.get("can_stitch_runs_for_acceptance") is False,
                f"{psha}: can_stitch_runs_for_acceptance must be false")
        expected_runs = [r for r in runs if r["product_sha"] == psha]
        expected_ids = [r["run_id"] for r in expected_runs]
        require(bucket.get("run_count") == len(expected_ids), f"{psha}: run_count mismatch")
        require(bucket.get("run_ids") == expected_ids, f"{psha}: run_ids mismatch")
        bucket_runs = bucket.get("runs")
        require(isinstance(bucket_runs, list) and [r.get("run_id") for r in bucket_runs] == expected_ids,
                f"{psha}: bucket runs list mismatch")
        for br in bucket_runs:
            parent_run = run_map[br["run_id"]]
            require(br.get("tool_sha") == parent_run["tool_sha"], f"{psha}: bucket run tool_sha mismatch")
            require(br.get("channel") == parent_run["channel"], f"{psha}: bucket run channel mismatch")
            require(br.get("receipt_sha256") == parent_run["receipt_sha256"], f"{psha}: bucket run digest mismatch")
            require(br.get("selected") == parent_run["selected"], f"{psha}: bucket run selected mismatch")

    cases = index.get("cases")
    require(isinstance(cases, list) and len(cases) == EXPECTED_COUNTS["total"],
            f"cases must contain exactly {EXPECTED_COUNTS['total']} rows")
    seen_ids: set[str] = set()
    for row in cases:
        require(isinstance(row, dict), "case entry must be an object")
        cid = row.get("case_id")
        require(isinstance(cid, str) and cid in ledger_rows, f"invalid case_id in index: {cid!r}")
        require(cid not in seen_ids, f"duplicate case_id in index: {cid}")
        seen_ids.add(cid)
        require(row.get("acceptance_status") == "NOT_RUN", f"{cid}: acceptance_status must be NOT_RUN")
        expected_entry = ledger_rows[cid]["registered_probe"]["entry"] if ledger_rows[cid]["registered_probe"] else None
        require(row.get("formal_entry") == expected_entry, f"{cid}: formal_entry mismatch")
        obs_list = row.get("observations")
        require(isinstance(obs_list, list), f"{cid}: observations must be a list")
        if ledger_rows[cid]["registered_probe"] is None:
            require(row.get("registered_probe") is None, f"{cid}: unexpected registered_probe")
            for obs in obs_list:
                require(
                    isinstance(obs, dict)
                    and obs.get("result") == "BLOCKED"
                    and is_exact_int(obs.get("executed"))
                    and obs.get("executed") == 0
                    and obs.get("run_id") in run_map
                    and cid in run_map[obs["run_id"]]["selected"],
                    f"{cid}: unmapped case cannot have non-BLOCKED or forged observations",
                )
        seen_obs_runs: set[str] = set()
        for obs in obs_list:
            require(isinstance(obs, dict), f"{cid}: observation must be an object")
            require(obs.get("partial_only") is True, f"{cid}: observation must stay partial_only=True")
            require(is_exact_int(obs.get("skipped")) and obs.get("skipped") == 0, f"{cid}: skipped observation rejected")
            obs_rid = obs.get("run_id")
            require(obs_rid in run_map, f"{cid}: observation references unknown run_id {obs_rid!r}")
            require(obs_rid not in seen_obs_runs, f"{cid}: duplicate observation for run_id {obs_rid!r}")
            seen_obs_runs.add(obs_rid)
            parent_run = run_map[obs_rid]
            require(cid in parent_run["selected"], f"{cid}: observation not selected in run {obs_rid!r}")
            require(obs.get("product_sha") == parent_run["product_sha"], f"{cid}: observation product_sha mismatch")
            require(obs.get("tool_sha") == parent_run["tool_sha"], f"{cid}: observation tool_sha mismatch")
            require(obs.get("channel") == parent_run["channel"], f"{cid}: observation channel mismatch")
            require(obs.get("negative") == parent_run["negative"], f"{cid}: observation negative flag mismatch")
            require(obs.get("receipt_sha256") == parent_run["receipt_sha256"], f"{cid}: observation digest mismatch")
            ev_files = obs.get("evidence_files")
            require(isinstance(ev_files, dict), f"{cid}: observation evidence_files must be an object")
            require(all(isinstance(k, str) and bool(k) and isinstance(v, str) and bool(SHA256_RE.fullmatch(v))
                        for k, v in ev_files.items()),
                    f"{cid}: observation evidence_files must map names to SHA-256 digests")
            require(obs.get("result") in ALLOWED_OBSERVATION_RESULTS, f"{cid}: invalid observation result")
            if obs["result"] in ("PASS", "FAIL"):
                require(is_exact_int(obs.get("executed")) and obs["executed"] == 1, f"{cid}: invalid executed count")
                require(len(ev_files) > 0, f"{cid}: {obs['result']} observation missing evidence_files")
            if obs["result"] in ("BLOCKED", "NOT_RUN"):
                require(is_exact_int(obs.get("executed")) and obs["executed"] == 0, f"{cid}: invalid executed count")
        require(is_exact_int(row.get("executed_count")) and row.get("executed_count") == sum(o["executed"] for o in obs_list),
                f"{cid}: executed_count mismatch")
        require(is_exact_int(row.get("skipped_count")) and row.get("skipped_count") == 0,
                f"{cid}: skipped_count mismatch")
        require(row.get("observed_product_shas") == sorted({o["product_sha"] for o in obs_list}),
                f"{cid}: observed_product_shas mismatch")
        require(row.get("observed_tool_shas") == sorted({o["tool_sha"] for o in obs_list}),
                f"{cid}: observed_tool_shas mismatch")
        require(row.get("evidence_locations") == [o["source_ref"] for o in obs_list],
                f"{cid}: evidence_locations mismatch")
    require(seen_ids == set(ledger_rows.keys()), "index case_id set does not match official 355-row ledger")

    return {
        "valid": True,
        "total_cases": len(cases),
        "runs": len(runs),
        "distinct_product_shas": len(by_sha),
        "acceptance": gate["parent_acceptance_granted"],
    }


def _short_sha(sha: str) -> str:
    return sha[:8]


def _format_obs_cell(observations: list[dict[str, Any]]) -> str:
    if not observations:
        return "無（NOT_RUN）"
    grouped: dict[tuple[str, str], list[str]] = defaultdict(list)
    for obs in observations:
        tag = f"{obs['channel']}" + ("(neg)" if obs["negative"] else "")
        grouped[(obs["product_sha"], obs["result"])].append(tag)
    parts = []
    for (psha, result), tags in sorted(grouped.items()):
        parts.append(f"`{_short_sha(psha)}` {result}[{','.join(sorted(tags))}]")
    return "；".join(parts)


def render_markdown_tables(index: dict[str, Any]) -> str:
    """Render deterministic Markdown gap & coverage tables from coverage-index.json."""
    lines: list[str] = []
    cases_by_id = {c["case_id"]: c for c in index["cases"]}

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
    lines.append("| E2E ID | 流程名稱（對應 `docs/ux-v5/text/E2E.txt`） | 正式入口／探測 | 實測局部觀測（分版分輪） | 驗收狀態 | 責任任務 |")
    lines.append("|---|---|---|---|---|---|")
    for c in index["cases"]:
        if c["kind"] != "journey":
            continue
        probe = c["registered_probe"]["test_id"] if c["registered_probe"] else "無"
        obs = _format_obs_cell(c["observations"])
        owners = ", ".join(c["owner_tasks"])
        lines.append(f"| `{c['case_id']}` | {c['journey_detail']['name']} | `{probe}` | {obs} | `{c['acceptance_status']}` | {owners} |")
    lines.append("")

    lines.append("### 4. 89 條具名子流程與 199 個原稿例外對照表")
    lines.append("")
    lines.append("| Flow ID | 子流程名稱 | 正常案例 ID | 例外案例 ID（共 N 筆） | 正式入口／探測 | 局部觀測（分版分輪） | 驗收狀態 | 責任／追蹤卡 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    flows: dict[str, dict[str, Any]] = {}
    for c in index["cases"]:
        if c["kind"] not in ("normal", "exception"):
            continue
        fid = c["flow_detail"]["flow_id"]
        bucket = flows.setdefault(
            fid,
            {
                "flow_id": fid,
                "title": c["flow_detail"]["flow_title"],
                "normal": None,
                "exceptions": [],
                "owner": c["owner_tasks"][0],
                "delegated": c["gap"]["delegated_tracking_cards"],
            },
        )
        if c["kind"] == "normal":
            bucket["normal"] = c
        else:
            bucket["exceptions"].append(c)

    for fid in sorted(flows):
        f = flows[fid]
        n = f["normal"]
        excs = f["exceptions"]
        exc_ids = [e["case_id"] for e in excs]
        if len(exc_ids) == 1:
            exc_label = f"`{exc_ids[0]}`（1）"
        else:
            exc_label = f"`{exc_ids[0]}`–`{exc_ids[-1]}`（{len(exc_ids)}）"
        probes = [c["registered_probe"]["test_id"] for c in [n, *excs] if c["registered_probe"]]
        probe_label = ", ".join(f"`{p}`" for p in dict.fromkeys(probes)) if probes else "無"
        obs_all = [o for c in [n, *excs] for o in c["observations"]]
        obs_label = _format_obs_cell(obs_all)
        cards = ", ".join(dict.fromkeys([f["owner"], *f["delegated"]]))
        lines.append(
            f"| `{fid}` | {f['title']} | `{n['case_id']}` | {exc_label} | {probe_label} | {obs_label} | `NOT_RUN` | {cards} |"
        )
    lines.append("")

    lines.append("### 5. 60 個畫面模式（寬度 1280/1440/1600、鍵盤、11 共用狀態與 Chrome/Edge）")
    lines.append("")
    lines.append("| Screen ID | 畫面名稱 | 候選路由 | 正式探測 | 局部觀測（分版分輪） | 未驗缺口（11 狀態／鍵盤／瀏覽器） | 責任／追蹤卡 |")
    lines.append("|---|---|---|---|---|---|---|")
    for c in index["cases"]:
        if c["kind"] != "screen":
            continue
        req = c["screen_requirements"]
        routes = ", ".join(f"`{r}`" for r in req["candidate_existing_routes"]) or "—"
        probe = f"`{c['registered_probe']['test_id']}`" if c["registered_probe"] else "無"
        obs = _format_obs_cell(c["observations"])
        cards = ", ".join(dict.fromkeys([*c["owner_tasks"], *c["gap"]["delegated_tracking_cards"]]))
        gap_note = (
            "僅局部讀取／操作，缺 11 共用狀態與完整 CTA"
            if c["registered_probe"]
            else "尚無註冊瀏覽器探測"
        )
        lines.append(f"| `{c['case_id']}` | {req['name']} | {routes} | {probe} | {obs} | {gap_note} | {cards} |")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, help="JSON manifest describing official UX5-UAT/1 receipt entries")
    parser.add_argument("--output", type=Path, help="Output path for coverage-index.json")
    parser.add_argument("--verify-index", type=Path, help="Validate an existing coverage-index.json")
    parser.add_argument("--render-markdown", type=Path, help="Render Markdown tables from an existing coverage-index.json")
    parser.add_argument("--base-sha", default=None,
                        help="Optional full 40-char base commit SHA recorded as index_base_sha (defaults to HEAD)")
    parser.add_argument("--operational-acceptance-sha", default=None,
                        help="Optional acceptance SHA (rejected unless single full verified run matches)")
    args = parser.parse_args()

    try:
        if args.verify_index:
            data = decode_strict_json(args.verify_index.read_bytes())
            result = validate_index(data)
            print(json.dumps(result, ensure_ascii=False))
            return 0

        if args.render_markdown:
            data = decode_strict_json(args.render_markdown.read_bytes())
            validate_index(data)
            print(render_markdown_tables(data))
            return 0

        if not args.manifest or not args.output:
            parser.error("either --verify-index, --render-markdown, or both --manifest and --output are required")

        manifest = decode_strict_json(args.manifest.read_bytes())
        require(isinstance(manifest, dict), "manifest must be a JSON object")
        receipts = manifest.get("receipts", [])
        require(isinstance(receipts, list), "manifest.receipts must be a list")
        excluded = manifest.get("excluded_non_official_sources", [])
        require(isinstance(excluded, list), "manifest.excluded_non_official_sources must be a list")

        index = build_index(
            receipts,
            excluded_sources=excluded,
            base_sha=args.base_sha,
            operational_acceptance_sha=args.operational_acceptance_sha,
        )
        validate_index(index)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            json.dumps(
                {
                    "output": str(args.output),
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

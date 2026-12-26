"""Offline negative and strict 390-item reconciliation tests for tools/ux4-uat-remaining-windows/run_operations.py."""
from __future__ import annotations

import hashlib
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
    s = re.sub(r"\(\?:([^|)]+)\|[^)]*\)", r"\1", s)
    s = s.replace(".*", "replay")
    s = s.replace(r"[^/]+", "00000000-0000-4000-8000-000000000001")
    s = s.replace(r".+", "sample")
    s = s.replace("(", "").replace(")", "")
    return s


def _sample_value_for_id_key(key: str) -> object:
    sample_uuid = "00000000-0000-4000-8000-000000000001"
    if key.endswith("_sha256"):
        return "a" * 64
    if key == "version" or key.endswith("_version") or key.endswith("_version_number"):
        return 1
    if key in ("dates", "payment_ids", "catalog_ids", "models", "sales_s01"):
        return [sample_uuid]
    if key == "period":
        return {"start": "2026-12-25", "end": "2026-12-29", "timezone": "Asia/Taipei", "as_of": "2026-12-27T00:00:00Z"}
    if key == "metric":
        return "valid_delivery_rate"
    if key == "recipient_count":
        return 2
    if key in ("v1_mature_denominator", "v2_mature_denominator", "mature_cohort_denominator", "upgrade_denominator", "renewal_denominator"):
        return 10
    if key == "service_contribution":
        return 1000.0
    if key == "member_b_delivery":
        return "00000000-0000-4000-8000-000000000002"
    if key == "commission_entry_id":
        return "00000000-0000-4000-8000-000000000003"
    if key == "cross_tenant_identity":
        return "tenant-2"
    return sample_uuid


def _sample_assertion(item_id: str, chk: str, original_ids: dict[str, object]) -> dict[str, object]:
    if chk in ro.COUNT_ZERO_CHECKS:
        return {"check": chk, "kind": "dom", "passed": True, "expected": 0, "actual": 0}
    if chk in ro.COUNT_ONE_CHECKS:
        return {"check": chk, "kind": "dom", "passed": True, "expected": 1, "actual": 1}
    if chk in ro.BOOL_TRUE_CHECKS:
        return {"check": chk, "kind": "dom", "passed": True, "expected": True, "actual": True}
    if chk in ro.BOOL_FALSE_CHECKS:
        return {"check": chk, "kind": "dom", "passed": True, "expected": False, "actual": False}
    if ro.POSITIVE_NUMERIC_RE.fullmatch(chk):
        return {"check": chk, "kind": "dom", "passed": True, "expected": 1200, "actual": 1200}
    if ro.MIDNIGHT_COUNT_RE.fullmatch(chk) or ro.REVENUE_JOURNALS_RE.fullmatch(chk):
        return {"check": chk, "kind": "dom", "passed": True, "expected": 1, "actual": 1}
    if chk == "f05_source_download_sha256":
        dl_sha = str(original_ids["source_download_sha256"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": "64-hex sha256 and bytes > 0", "actual": {"sha256": dl_sha, "bytes": 64}}
    if chk in ro.HASH_ROUTE_CHECKS:
        return {"check": chk, "kind": "dom", "passed": True, "expected": "#/crm/funnel", "actual": "#/crm/funnel"}
    if item_id == "flow-control" and chk == "flow_control_audit_pack_sha":
        pack_sha = str(original_ids["evidence_pack_sha256"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes {pack_sha}", "actual": f"pack {pack_sha}"}
    if item_id == "flow-control" and chk == "flow_control_commission_reversal_visible":
        cid = str(original_ids["commission_entry_id"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes {cid}", "actual": f"entry {cid}"}
    if item_id == "flow-control" and chk == "flow_control_commission_reversal_amount_visible":
        return {"check": chk, "kind": "dom", "passed": True, "expected": "-100 or -100", "actual": "reversal -100"}
    if item_id == "X10" and chk in ("x10_v1_mature_denominator_visible", "x10_v2_mature_denominator_visible"):
        key = "v1_mature_denominator" if "v1" in chk else "v2_mature_denominator"
        dv = str(original_ids[key])
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes {dv}", "actual": f"cohort {dv}"}
    if item_id == "flow-sales" and chk in ("sales_mature_cohort_visible", "sales_upgrade_denominator_visible", "sales_renewal_denominator_visible"):
        key = (
            "mature_cohort_denominator" if "mature" in chk
            else ("upgrade_denominator" if "upgrade" in chk else "renewal_denominator")
        )
        dv = str(original_ids[key])
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes {dv}", "actual": f"denom {dv}"}
    if item_id == "X7" and chk == "x7_member_b_still_readable":
        bid = str(original_ids["member_b_delivery"])
        return {"check": chk, "kind": "dom", "passed": True, "expected": f"includes {bid}", "actual": f"detail {bid}"}
    if item_id == "X9" and chk == "x9_cross_tenant_not_found":
        return {"check": chk, "kind": "dom", "passed": True, "expected": "找不到 or 不存在 or 無權限", "actual": "找不到案件"}
    return {"check": chk, "kind": "dom", "passed": True, "expected": "ok", "actual": "ok"}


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

    http_responses: list[dict[str, object]] = []
    for rule in contract["required_http"]:  # type: ignore[union-attr]
        sample_path = _sample_path_for_regex(str(rule["path_desc"])).replace("(", "").replace(")", "")
        bind_key = rule.get("bind_id_key")
        if bind_key and bind_key in original_ids:
            sample_path = sample_path.replace("00000000-0000-4000-8000-000000000001", str(original_ids[str(bind_key)]))
        entry: dict[str, object] = {
            "method": rule["method"],
            "path": sample_path,
            "status": rule["statuses"][0],
        }
        if rule["expected"]:
            entry["expected"] = True
        if rule["if_match"]:
            entry["if_match"] = '"1"'
        if rule.get("role"):
            entry["role"] = rule["role"]
        elif rule.get("role_from_id_key"):
            entry["role"] = str(original_ids[str(rule["role_from_id_key"])])
        http_responses.append(entry)

    assertions = [_sample_assertion(item_id, chk, original_ids) for chk in dom_checks]

    item: dict[str, object] = {
        "id": item_id,
        "frame": contract["frame"],
        "role": contract["role"],
        "roles_used": sorted(contract["required_roles"]),  # type: ignore[arg-type]
        "action": "synthetic action",
        "expected": "synthetic expected",
        "start_ref": contract["start_ref"],
        "status": status,
        "ui_interactions": [{"type": "click", "target": "套用"}],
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
        item["product_card"] = "UX5-TEST"
    elif status == "not_run":
        item["not_run_reason"] = "missing prerequisite"
        item["missing_prerequisites"] = ["synthetic fixture precondition"]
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
    items = [_make_item(item_id, images, folder) for item_id in ids]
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
        "commands": dict.fromkeys(ro.SETUP_COMMANDS, 0),
        "summary": {
            "total": len(ids),
            "passed": len(ids),
            "failed": 0,
            "not_run": 0,
            "prior_uc01_uc14_count": 70,
            "remaining_manual_matrix_not_run": 89 - len(ids),
            "remaining_prototype_nav_not_run": 231,
        },
        "item_statuses": dict.fromkeys(ids, "passed"),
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


def _build_legacy_bundle(folder: Path, scope: str, ids: tuple[str, ...], *, runner_sha: str) -> str:
    images: dict[str, str] = {}
    items: list[dict[str, object]] = []
    statuses: dict[str, str] = {}
    for item_id in ids:
        is_fail = item_id in ro.KNOWN_PRODUCT_FAILURES_AT_M
        st = "failed" if is_fail else "passed"
        statuses[item_id] = st
        b_name, a_name = f"{item_id}-before.png", f"{item_id}-after.png"
        b_png, a_png = _png_for(f"leg-{item_id}-B"), _png_for(f"leg-{item_id}-A")
        images[b_name], images[a_name] = _sha(b_png), _sha(a_png)
        (folder / b_name).write_bytes(b_png)
        (folder / a_name).write_bytes(a_png)
        items.append({
            "id": item_id,
            "frame": "F03",
            "role": "cms-operator",
            "roles_used": ["cms-operator"],
            "action": "legacy action",
            "expected": "legacy expected",
            "start_ref": "standard.customer_id",
            "status": st,
            "ui_interactions": [{"type": "click", "target": "ok"}],
            "assertions": [{"check": "dom_ok", "passed": not is_fail, "expected": "ok", "actual": "ok" if not is_fail else "fail"}],
            "http_responses": [{"method": "GET", "path": "/api/v1/customers", "status": 200}],
            "original_ids": {"id": "00000000-0000-4000-8000-000000000001", "version": 1},
            "screenshots": {
                "before": {"file": b_name, "sha256": images[b_name]},
                "after": {"file": a_name, "sha256": images[a_name]},
                "failure": None,
                "extra": [],
            },
            "not_run_reason": None,
            "missing_prerequisites": [],
            "first_failure_assertion": "known M failure" if is_fail else None,
            "defect_classification": "product" if is_fail else None,
            "product_card": "UX5-TEST" if is_fail else None,
            "product_file": None,
            "dev_fix_commit": None,
        })
    failed_count = sum(1 for s in statuses.values() if s == "failed")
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
            "passed": len(ids) - failed_count,
            "failed": failed_count,
            "not_run": 0,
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
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ux4-rem-test-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_valid_89_item_bundle_passes_strict_verify(self) -> None:
        folder = self.tmp / "all89"
        folder.mkdir()
        _, _, digest = _build_bundle(folder, "remaining-all")
        res = ro.verify_bundle(
            folder,
            digest,
            candidate_sha=ro.EXPECTED_TOOL_SHA,
            product_sha=ro.EXPECTED_PRODUCT_SHA,
            uat_pr=ro.EXPECTED_UAT_PR,
            scope="remaining-all",
            runner_sha=RUNNER_SHA,
        )
        self.assertEqual(res["total"], 89)
        self.assertEqual(res["passed"], 89)
        self.assertTrue(res["browser_pass"])
        self.assertFalse(res["integrity_only"])
        self.assertEqual(res["acceptance"], "pending")

    def test_r3_null_whitespace_types_4xx_allowlist_and_x7_binding(self) -> None:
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
            ro.verify_bundle(f_null, d_null, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="remaining-all")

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
            ("forged_403_on_keyboard_passed", "remaining-all", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "keyboard")["http_responses"].append({"method": "POST", "path": "/api/v1/finance/refunds", "status": 403, "expected": True}), "unapproved 4xx"),
            (
                "forged_403_on_keyboard_not_run",
                "interactions",
                lambda o, r, _f: (
                    next(x for x in o["items"] if x["id"] == "keyboard").update(
                        status="not_run",
                        not_run_reason="missing fixture",
                        missing_prerequisites=["fixture"],
                        http_responses=[{"method": "POST", "path": "/api/v1/finance/refunds", "status": 403, "expected": True}],
                    ),
                    r["item_statuses"].__setitem__("keyboard", "not_run"),
                    r["summary"].update(passed=4, not_run=1),
                ),
                "unapproved 4xx",
            ),
            (
                "x7_wrong_action_and_missing_b_detail",
                "remaining-all",
                lambda o, _r, _f: (
                    next(x for x in o["items"] if x["id"] == "X7")["http_responses"][0].__setitem__("path", "/api/v1/deliveries/other/retry"),
                    next(x for x in o["items"] if x["id"] == "X7")["http_responses"][1].__setitem__("path", "/api/v1/deliveries/other"),
                    next(x for x in o["items"] if x["id"] == "X7")["http_responses"].pop(3),
                ),
                "unapproved 4xx|missing required HTTP contract POST",
            ),
            (
                "x7_wrong_role_on_b_detail",
                "cross",
                lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "X7")["http_responses"][3].__setitem__("role", "member-a"),
                "role=member-b",
            ),
            (
                "x7_same_a_and_b_delivery",
                "cross",
                lambda o, _r, _f: (
                    next(x for x in o["items"] if x["id"] == "X7")["original_ids"].__setitem__("member_b_delivery", "00000000-0000-4000-8000-000000000001"),
                    next(a for a in next(x for x in o["items"] if x["id"] == "X7")["assertions"] if a["check"] == "x7_member_b_still_readable").update(
                        expected="includes 00000000-0000-4000-8000-000000000001",
                        actual="detail 00000000-0000-4000-8000-000000000001",
                    ),
                ),
                "must differ from model_delivery",
            ),
        ]
        for name, scope, mutate, pattern in type_cases:
            with self.subTest(name=name):
                folder = self.tmp / name
                folder.mkdir()
                _, _, digest = _build_bundle(folder, scope, mutate)
                with self.assertRaisesRegex(ValueError, pattern):
                    ro.verify_bundle(folder, digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope=scope)

        # 3. Legitimate 0 and False and scenario-approved expected 4xx MUST remain accepted
        f_ok = self.tmp / "r3_legit_zero_false_4xx"
        f_ok.mkdir()

        def mut_legit(o, _r, _f):
            next(x for x in o["items"] if x["id"] == "flow-sales")["http_responses"].append({
                "method": "GET",
                "path": "/api/v1/crm/opportunities/00000000-0000-4000-8000-000000000001/source-case",
                "status": 404,
                "expected": True,
            })

        _, _, d_ok = _build_bundle(f_ok, "remaining-all", mut_legit)
        res_ok = ro.verify_bundle(f_ok, d_ok, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="remaining-all")
        self.assertEqual(res_ok["passed"], 89)
        self.assertTrue(res_ok["browser_pass"])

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
            ro.verify_bundle(f_repro, d_repro, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="remaining-all")

        # Individual contract negative cases
        cases = [
            ("wrong_matrix_sha", "interactions", lambda _o, r, _f: r.__setitem__("matrix_sha256", "c" * 64), "matrix_sha256 mismatch"),
            ("http_500", "interactions", lambda o, _r, _f: o["items"][0]["http_responses"].append({"method": "GET", "path": "/api/v1/x", "status": 500}), "5xx HTTP response"),
            ("http_503_even_expected", "interactions", lambda o, _r, _f: o["items"][0]["http_responses"].append({"method": "GET", "path": "/api/v1/x", "status": 503, "expected": True}), "5xx HTTP response"),
            ("unknown_role", "interactions", lambda o, _r, _f: o["items"][0]["roles_used"].append("wrong-role"), "invalid synthetic role"),
            ("missing_checker_role", "uc15-uc21", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "UC-16.normal").__setitem__("roles_used", ["finance-operator"]), "missing required roles_used"),
            ("http_status_only", "interactions", lambda o, _r, _f: o["items"][0].__setitem__("assertions", [{"check": "http_status", "kind": "http", "passed": True, "expected": 200, "actual": 200}]), "visible DOM assertion"),
            ("kind_http_only", "interactions", lambda o, _r, _f: o["items"][0].__setitem__("assertions", [{"check": "dom_ok", "kind": "http", "passed": True, "expected": "ok", "actual": "ok"}]), "visible DOM assertion"),
            ("missing_kind", "interactions", lambda o, _r, _f: o["items"][0]["assertions"][0].pop("kind"), "kind missing or invalid"),
            ("response_json_as_dom", "interactions", lambda o, _r, _f: o["items"][0].__setitem__("assertions", [{"check": "response_json", "kind": "dom", "passed": True, "expected": "OK", "actual": "OK"}]), "cannot claim kind='dom'"),
            ("contradictory_expected_actual", "interactions", lambda o, _r, _f: o["items"][0]["assertions"][0].update(expected="OK", actual="ERROR"), "expected=True|inconsistent expected='OK' vs actual='ERROR'"),
            ("missing_required_dom_check", "interactions", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "midnight")["assertions"].pop(0), "missing required visible DOM assertion"),
            ("missing_required_oid_key", "interactions", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "midnight")["original_ids"].pop("approved_run_id"), "missing required original_ids key"),
            ("negative_version_str", "interactions", lambda o, _r, _f: o["items"][0]["original_ids"].__setitem__("version", "-1"), "invalid original version"),
            ("zero_version_str", "interactions", lambda o, _r, _f: o["items"][0]["original_ids"].__setitem__("version", "0"), "invalid original version"),
            ("unrelated_version_str", "interactions", lambda o, _r, _f: o["items"][0]["original_ids"].__setitem__("version", "unrelated"), "invalid original version"),
            ("null_version", "interactions", lambda o, _r, _f: o["items"][0]["original_ids"].__setitem__("version", None), "invalid original version"),
            ("bad_if_match_unrelated", "uc15-uc21", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "UC-16.normal")["http_responses"][0].__setitem__("if_match", "unrelated"), "if_match invalid"),
            ("bad_if_match_neg", "uc15-uc21", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "UC-16.normal")["http_responses"][0].__setitem__("if_match", '"-1"'), "if_match invalid"),
            ("bad_if_match_star", "uc15-uc21", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "UC-16.normal")["http_responses"][0].__setitem__("if_match", "*"), "if_match invalid"),
            ("unrelated_write_entity_id", "uc15-uc21", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "UC-16.normal")["http_responses"][0].__setitem__("path", "/api/v1/finance/refunds/99999999-9999-4999-8999-999999999999/approval"), "bind_id_key=refund_id"),
            ("missing_write_post", "uc15-uc21", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "UC-16.normal").__setitem__("http_responses", [{"method": "GET", "path": "/api/v1/finance/refunds/1", "status": 200}]), "missing required HTTP contract POST"),
            ("missing_if_match", "uc15-uc21", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "UC-16.normal")["http_responses"][0].pop("if_match"), "if_match=True"),
            ("missing_expected_403", "uc15-uc21", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "UC-15.entry")["http_responses"].pop(1), "missing required HTTP contract GET"),
            ("x7_single_get_rejected", "cross", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "X7").__setitem__("http_responses", [{"method": "GET", "path": "/api/v1/deliveries", "status": 200}]), "missing required DOM|missing required visible DOM|missing required roles_used|missing required HTTP"),
            ("x9_missing_404_rejected", "cross", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "X9")["http_responses"].pop(4), "missing required HTTP contract GET"),
            ("x8_missing_replay_post", "cross", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "X8")["http_responses"].pop(1), "missing required HTTP contract POST"),
            ("x1_single_recipient", "cross", lambda o, _r, _f: next(x for x in o["items"] if x["id"] == "X1")["original_ids"].__setitem__("recipient_count", 1), "recipient_count >= 2"),
            ("flow_control_sha_fallback", "flows", lambda o, _r, _f: next(a for a in next(x for x in o["items"] if x["id"] == "flow-control")["assertions"] if a["check"] == "flow_control_audit_pack_sha").update(expected="includes SHA-256", actual="SHA-256"), "exact 64-hex evidence_pack_sha256"),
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
                    ro.verify_bundle(folder, digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope=scope)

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
            ro.verify_bundle(f1, d1, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="interactions")

        f2 = self.tmp / "dup"
        f2.mkdir()
        _, _, d2 = _build_bundle(f2, "interactions", lambda ops, _r, _f: ops["items"].append(dict(ops["items"][0])))
        with self.assertRaisesRegex(ValueError, "duplicate item id"):
            ro.verify_bundle(f2, d2, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="interactions")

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
                    ro.verify_bundle(folder, digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="interactions")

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
                    ro.verify_bundle(folder, digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="interactions")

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
            ro.verify_bundle(f_r2, d_r2, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="remaining-all")

        # Valid non-numeric versions must remain accepted
        for idx, ver in enumerate(("v1", "v2", "synthetic-v1", "ux4-kpi-v2", "m08/m09:subscription:v1", "5f8aa0e9-7f65-47d4-b8ed-ad1953cb225c", "1.2.3")):
            with self.subTest(valid_version=ver):
                folder = self.tmp / f"valid_ver_{idx}"
                folder.mkdir()
                _, _, digest = _build_bundle(folder, "interactions", lambda o, _r, _f, v=ver: o["items"][0]["original_ids"].__setitem__("version", v))
                res = ro.verify_bundle(folder, digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="interactions")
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
            ro.verify_bundle(nr_folder, nr_digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="interactions", reject_not_run=True)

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
            ro.verify_bundle(fail_folder, fail_digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="interactions")

        integ = ro.verify_bundle(fail_folder, fail_digest, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="interactions", allow_item_failures=True)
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
                    ro.verify_bundle(mf, md, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="interactions")
                with self.assertRaisesRegex(ValueError, pattern):
                    ro.verify_bundle(mf, md, candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="interactions", allow_item_failures=True)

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
            ro.verify_bundle(out_dir, _sha(receipt_bytes), candidate_sha=ro.EXPECTED_TOOL_SHA, product_sha=ro.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="interactions")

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
        sha7 = _build_legacy_bundle(d7, "uc01-uc07", dev7_ids, runner_sha="1" * 40)

        d8 = self.tmp / "dev8"
        d8.mkdir()
        sha8 = _build_legacy_bundle(d8, "uc08-uc14", dev8_ids, runner_sha="2" * 40)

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

        # Full 4-batch reconciliation with distinct historical DEV-7/DEV-8 runner_sha and pinned DEV-9 runner_sha
        report = ro.reconcile_matrix(
            [(d7, sha7), (d8, sha8), (drem, sha_rem), (dproto, sha_proto)],
            runner_sha="3" * 40,
            require_complete_390=True,
        )
        self.assertEqual(report["total"], 390)
        self.assertEqual(report["failed"], 5)
        self.assertEqual(report["not_run"], 231)
        self.assertEqual(report["passed"], 154)
        self.assertEqual(report["missing"], 0)
        self.assertEqual(report["runner_sha"], "3" * 40)
        self.assertEqual({b["scope"]: b["runner_sha"] for b in report["batches"]}["uc01-uc07"], "1" * 40)
        self.assertEqual({b["scope"]: b["runner_sha"] for b in report["batches"]}["uc08-uc14"], "2" * 40)
        self.assertFalse(report["operational_acceptance_eligible"])
        self.assertEqual(report["acceptance"], "pending")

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
            ro.reconcile_matrix([(d7, sha7), (d8, sha8), (drem, sha_rem)], runner_sha="3" * 40, require_complete_390=True)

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

        # Changing a known M failure from failed -> not_run MUST be rejected
        d_nr_fail = self.tmp / "nr_known_fail"
        d_nr_fail.mkdir()
        sha_nr_fail = _build_legacy_bundle(d_nr_fail, "uc01-uc07", dev7_ids, runner_sha="6" * 40)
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
            ro.reconcile_matrix([(d_nr_fail, _sha(rec_raw))])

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


if __name__ == "__main__":
    unittest.main()

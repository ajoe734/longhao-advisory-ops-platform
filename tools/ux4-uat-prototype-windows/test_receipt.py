"""Offline negative tests for tools/ux4-uat-prototype-windows/run_prototype.py."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_prototype as rp  # noqa: E402

RUNNER_SHA = "b" * 40
RUN_ID = "00000000-0000-4000-8000-000000000123"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _png_for(tag: str) -> bytes:
    payload = tag.encode("utf-8").ljust(96, b"\x43")[:96]
    return b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\x05\xa0\0\0\x03\x84" + payload + b"\0\0\0\0IEND\xaeB\x60\x82"


def _make_item(item_id: str, images: dict[str, str], folder: Path | None, *, status: str = "not_run") -> dict[str, object]:
    meta = rp.PROTOTYPE_ENTRIES[item_id]
    item: dict[str, object] = {
        "id": item_id,
        "uc": meta["uc"],
        "action": meta["action"],
        "status": status,
        "ui_interactions": [],
        "assertions": [],
        "operator_session": None,
        "prototype_version": None,
        "node_id": None,
        "observed_source_frame": None,
        "observed_destination_frame": None,
        "screenshots": {"before": None, "after": None, "failure": None, "extra": []},
        "not_run_reason": None,
        "missing_prerequisites": [],
        "first_failure_assertion": None,
        "defect_classification": None,
    }
    if status == "not_run":
        item["not_run_reason"] = "no authorized Figma session"
        item["missing_prerequisites"] = ["existing authorized Edge CDP session"]
    elif status == "passed":
        b_name, a_name = f"{item_id}-b.png", f"{item_id}-a.png"
        b_png, a_png = _png_for(item_id + "B"), _png_for(item_id + "A")
        images[b_name], images[a_name] = _sha(b_png), _sha(a_png)
        if folder is not None:
            (folder / b_name).write_bytes(b_png)
            (folder / a_name).write_bytes(a_png)
        item.update(
            ui_interactions=[{"type": "click", "target": "Next state"}],
            assertions=[{"check": "dest_frame_visible", "passed": True, "expected": "UC-01 normal", "actual": "UC-01 normal"}],
            operator_session="operator-local-edge-1",
            prototype_version="2026-12-11-v1",
            node_id="123:456",
            observed_source_frame="UC-01 entry",
            observed_destination_frame="UC-01 normal",
            screenshots={
                "before": {"file": b_name, "sha256": images[b_name]},
                "after": {"file": a_name, "sha256": images[a_name]},
                "failure": None,
                "extra": [],
            },
        )
    elif status == "failed":
        f_name = f"{item_id}-f.png"
        f_png = _png_for(item_id + "F")
        images[f_name] = _sha(f_png)
        if folder is not None:
            (folder / f_name).write_bytes(f_png)
        item.update(
            first_failure_assertion="broken nav link",
            defect_classification="product",
            screenshots={"before": None, "after": None, "failure": {"file": f_name, "sha256": images[f_name]}, "extra": []},
        )
    return item


def _build_bundle(
    folder: Path,
    *,
    scope: str = "uc01-nav",
    session_mode: str = "unauthenticated_probe",
    status: str = "not_run",
    mutator=None,
) -> tuple[dict[str, object], dict[str, object], str]:
    images: dict[str, str] = {}
    ids = rp.SCOPES[scope]
    items = [_make_item(i, images, folder, status=status) for i in ids]
    proto: dict[str, object] = {
        "schema": rp.SCHEMA,
        "run_id": RUN_ID,
        "product_sha": rp.EXPECTED_PRODUCT_SHA,
        "target": rp.EXPECTED_PRODUCT_SHA,
        "tool_sha": rp.EXPECTED_TOOL_SHA,
        "runner_sha": RUNNER_SHA,
        "uat_pr": rp.EXPECTED_UAT_PR,
        "scope": scope,
        "prototype_file_key": rp.EXPECTED_PROTOTYPE_FILE_KEY,
        "session_mode": session_mode,
        "credentials_read": False,
        "paid_action_attempted": False,
        "platform": "win32",
        "channel": "msedge",
        "edge": "159.0.4402.55",
        "viewport": [1440, 900],
        "outcome": "finished",
        "images": images,
        "items": items,
    }
    counts = {
        "total": len(ids),
        "passed": sum(1 for x in items if x["status"] == "passed"),
        "failed": sum(1 for x in items if x["status"] == "failed"),
        "not_run": sum(1 for x in items if x["status"] == "not_run"),
        "remaining_prototype_nav_not_run": 231 - len(ids),
    }
    receipt: dict[str, object] = {
        "schema": rp.SCHEMA,
        "run_id": RUN_ID,
        "uat_pr": rp.EXPECTED_UAT_PR,
        "product_sha": rp.EXPECTED_PRODUCT_SHA,
        "target": rp.EXPECTED_PRODUCT_SHA,
        "tool_sha": rp.EXPECTED_TOOL_SHA,
        "runner_sha": RUNNER_SHA,
        "scope": scope,
        "expected_ids": list(ids),
        "coverage_sha256": rp.COVERAGE_SHA256,
        "prototype_file_key": rp.EXPECTED_PROTOTYPE_FILE_KEY,
        "prototype_doc_ref": rp.EXPECTED_PROTOTYPE_DOC_REF,
        "session_mode": session_mode,
        "credentials_read": False,
        "paid_action_attempted": False,
        "prototype_sha256": "",
        "system": "Windows",
        "windows": "10.0.26100",
        "python": "3.12.10",
        "node": "v24.24.0",
        "edge": "159.0.4402.55",
        "started_utc": "2026-12-27T01:00:00+00:00",
        "ended_utc": "2026-12-27T01:02:00+00:00",
        "stage": "closed",
        "commands": {"node": 0, "browser": 1 if counts["failed"] > 0 else 0},
        "summary": counts,
        "item_statuses": {x["id"]: x["status"] for x in items},
        "visual_review_required": True,
        "acceptance": "pending",
    }
    if mutator is not None:
        mutator(proto, receipt, folder)
    proto_raw = json.dumps(proto, ensure_ascii=False, indent=2).encode("utf-8")
    (folder / "prototype.json").write_bytes(proto_raw)
    if not receipt["prototype_sha256"]:
        receipt["prototype_sha256"] = _sha(proto_raw)
    receipt_raw = json.dumps(receipt, ensure_ascii=False, indent=2).encode("utf-8")
    (folder / "prototype-receipt.json").write_bytes(receipt_raw)
    return proto, receipt, _sha(receipt_raw)


class PrototypeReceiptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ux4-proto-test-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_loads_exact_231_authoritative_ids(self) -> None:
        self.assertEqual(len(rp.SCOPES["prototype-all"]), 231)
        self.assertEqual(len(rp.SCOPES["uc01-nav"]), 11)
        self.assertEqual(rp.SCOPES["prototype-all"][0], "UC-01.nav-index")
        self.assertEqual(rp.SCOPES["prototype-all"][-1], "UC-21.nav-10")

    def test_valid_231_unauthenticated_probe_and_reject_not_run(self) -> None:
        folder = self.tmp / "all231"
        folder.mkdir()
        _, _, digest = _build_bundle(folder, scope="prototype-all", session_mode="unauthenticated_probe", status="not_run")
        res = rp.verify_bundle(folder, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="prototype-all")
        self.assertEqual(res["total"], 231)
        self.assertEqual(res["not_run"], 231)
        self.assertFalse(res["browser_pass"])
        self.assertEqual(res["acceptance"], "pending")

        with self.assertRaisesRegex(ValueError, "required items cannot be skipped"):
            rp.verify_bundle(folder, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="prototype-all", reject_not_run=True)

    def test_valid_authorized_cdp_passed_bundle(self) -> None:
        folder = self.tmp / "cdp_pass"
        folder.mkdir()
        _, _, digest = _build_bundle(folder, scope="uc01-nav", session_mode="existing_authorized_cdp", status="passed")
        res = rp.verify_bundle(folder, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="uc01-nav")
        self.assertEqual(res["passed"], 11)
        self.assertTrue(res["browser_pass"])

    def test_rejects_missing_dup_wrong_target_mixed_run_and_security_violations(self) -> None:
        wrong_sha = "0" * 40
        cases = [
            ("missing_id", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, _r, _f: p["items"].pop(), "missing item ids"),
            ("dup_id", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, _r, _f: p["items"].append(dict(p["items"][0])), "duplicate item id"),
            ("wrong_target", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, r, _f: (p.__setitem__("target", wrong_sha), r.__setitem__("target", wrong_sha)), "target mismatch"),
            ("wrong_file_key", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, r, _f: (p.__setitem__("prototype_file_key", "WRONGKEY"), r.__setitem__("prototype_file_key", "WRONGKEY")), "prototype_file_key mismatch"),
            ("mixed_run_id", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, _r, _f: p.__setitem__("run_id", "00000000-0000-4000-8000-000000000999"), "run_id mismatch"),
            ("cred_read", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, r, _f: (p.__setitem__("credentials_read", True), r.__setitem__("credentials_read", True)), "credentials_read must be false"),
            ("paid_action", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, r, _f: (p.__setitem__("paid_action_attempted", True), r.__setitem__("paid_action_attempted", True)), "paid_action_attempted must be false"),
            ("pass_in_probe", "uc01-nav", "unauthenticated_probe", "passed", None, "forbidden under session_mode"),
            ("no_ui_in_cdp", "uc01-nav", "existing_authorized_cdp", "passed", lambda p, _r, _f: p["items"][0].__setitem__("ui_interactions", []), "real UI interaction"),
            ("reused_shot", "uc01-nav", "existing_authorized_cdp", "passed", lambda p, _r, _f: p["items"][1]["screenshots"].__setitem__("before", p["items"][0]["screenshots"]["before"]), "reused across items"),
            ("skipped_status", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, r, _f: (p["items"][0].__setitem__("status", "skipped"), r["item_statuses"].__setitem__(p["items"][0]["id"], "skipped")), "invalid item status"),
        ]
        for name, scope, mode, status, mutate, pattern in cases:
            with self.subTest(name=name):
                folder = self.tmp / name
                folder.mkdir()
                _, _, digest = _build_bundle(folder, scope=scope, session_mode=mode, status=status, mutator=mutate)
                with self.assertRaisesRegex(ValueError, pattern):
                    rp.verify_bundle(folder, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, scope=scope)

    def test_refuses_forbidden_env_and_non_loopback_cdp(self) -> None:
        with self.assertRaisesRegex(ValueError, "forbidden credential"):
            rp.check_no_forbidden_env({"FIGMA_TOKEN": "nope"})
        with self.assertRaisesRegex(ValueError, "invalid loopback CDP"):
            rp.check_loopback_cdp("http://example.com:9222")

    def test_failed_bundle_and_interrupted_collect(self) -> None:
        f_fail = self.tmp / "fail_bundle"
        f_fail.mkdir()
        _, _, digest = _build_bundle(f_fail, scope="uc01-nav", session_mode="existing_authorized_cdp", status="failed")
        with self.assertRaisesRegex(ValueError, "failed item"):
            rp.verify_bundle(f_fail, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="uc01-nav")
        integ = rp.verify_bundle(f_fail, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="uc01-nav", allow_item_failures=True)
        self.assertTrue(integ["integrity_only"])
        self.assertFalse(integ["browser_pass"])

        # Simulate interrupted collect()
        out_dir = self.tmp / "interrupted"

        class FakeProc:
            pid = 42
            returncode = 130

            def communicate(self, timeout=None):
                (out_dir / "prototype.json").write_text(json.dumps({"edge": "159.0.4402.55", "outcome": "running"}), encoding="utf-8")
                raise KeyboardInterrupt("boom")

            def poll(self):
                return 130

            def wait(self, timeout=None):
                return 130

            def kill(self):
                pass

        with (
            patch.dict("os.environ", {}, clear=True),
            # platform.system() on Windows may call subprocess.check_output("ver", text=True).
            # Keep the binary Node response local to the collector.
            patch.object(rp, "subprocess", spec=subprocess) as commands,
        ):
            commands.run.return_value = subprocess.CompletedProcess(["node", "--version"], 0, b"v24.24.0\n", b"")
            commands.Popen.return_value = FakeProc()
            rc = rp.collect(out_dir, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="uc01-nav", runner_sha=RUNNER_SHA)
            self.assertEqual(commands.run.call_args.args[0], ["node", "--version"])
            commands.Popen.assert_called_once()
        self.assertEqual(rc, 1)
        self.assertTrue((out_dir / "prototype-receipt.json").is_file())
        self.assertTrue((out_dir / "prototype.json").is_file())
        rbytes = (out_dir / "prototype-receipt.json").read_bytes()
        with self.assertRaises(ValueError):
            rp.verify_bundle(out_dir, _sha(rbytes), candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="uc01-nav")


if __name__ == "__main__":
    unittest.main()

"""Offline negative and reconciliation tests for tools/ux4-uat-remaining-windows/run_operations.py."""
from __future__ import annotations

import hashlib
import io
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


def _make_item(item_id: str, images: dict[str, str], folder: Path | None, *, status: str = "passed") -> dict[str, object]:
    b_name = f"{item_id}-before.png"
    a_name = f"{item_id}-after.png"
    b_png = _png_for(item_id + "-B")
    a_png = _png_for(item_id + "-A")
    images[b_name] = _sha(b_png)
    images[a_name] = _sha(a_png)
    if folder is not None:
        (folder / b_name).write_bytes(b_png)
        (folder / a_name).write_bytes(a_png)
    item: dict[str, object] = {
        "id": item_id,
        "frame": "F21",
        "role": "finance-operator",
        "roles_used": ["finance-operator"],
        "action": "synthetic action",
        "expected": "synthetic expected",
        "start_ref": "finance.settlement_import_id",
        "status": status,
        "ui_interactions": [{"type": "click", "target": "套用"}],
        "assertions": [{"check": "dom_snapshot_visible", "passed": True, "expected": "ok", "actual": "ok"}],
        "http_responses": [{"method": "GET", "path": "/api/v1/analytics/metrics", "status": 200}],
        "original_ids": {"id": "00000000-0000-4000-8000-000000000001", "version": 1},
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


def _build_bundle(folder: Path, scope: str = "interactions", mutator=None) -> tuple[dict[str, object], dict[str, object], str]:
    images: dict[str, str] = {}
    ids = ro.SCOPES[scope]
    items = [_make_item(item_id, images, folder) for item_id in ids]
    ops: dict[str, object] = {
        "schema": ro.SCHEMA,
        "run_id": RUN_ID,
        "origin": "http://127.0.0.1:45678",
        "platform": "win32",
        "channel": "msedge",
        "edge": "159.0.4402.55",
        "viewport": [1440, 900],
        "ready": {"environment": "test", "provider_mode": "synthetic", "loaded_modules": 14},
        "product_sha": ro.EXPECTED_PRODUCT_SHA,
        "target": ro.EXPECTED_PRODUCT_SHA,
        "tool_sha": ro.EXPECTED_TOOL_SHA,
        "runner_sha": RUNNER_SHA,
        "uat_pr": ro.EXPECTED_UAT_PR,
        "scope": scope,
        "records_sha256": "a" * 64,
        "outcome": "finished",
        "images": images,
        "items": items,
    }
    receipt: dict[str, object] = {
        "schema": ro.SCHEMA,
        "run_id": RUN_ID,
        "uat_pr": ro.EXPECTED_UAT_PR,
        "product_sha": ro.EXPECTED_PRODUCT_SHA,
        "target": ro.EXPECTED_PRODUCT_SHA,
        "tool_sha": ro.EXPECTED_TOOL_SHA,
        "runner_sha": RUNNER_SHA,
        "scope": scope,
        "expected_ids": list(ids),
        "matrix_sha256": "c" * 64,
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
            ("api_only_assertion", lambda o, _r, _f: o["items"][0].__setitem__("assertions", [{"check": "api_only_200", "passed": True, "expected": 200, "actual": 200}]), "visible DOM assertion"),
            ("no_version", lambda o, _r, _f: o["items"][0].__setitem__("original_ids", {"id": "abc"}), "original version"),
            ("no_roles", lambda o, _r, _f: o["items"][0].__setitem__("roles_used", []), "roles_used"),
            ("unexpected_4xx", lambda o, _r, _f: o["items"][0]["http_responses"].append({"method": "GET", "path": "/api/v1/x", "status": 403}), "unexpected 4xx"),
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
                return "c" * 64, ro.AUTHORITATIVE_CASES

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
            # Only the collector should see FakeProc. Windows platform discovery
            # uses the real subprocess module to read the system version.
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

    def test_reconcile_matrix_390_and_known_failure_protection(self) -> None:
        states = ("entry", "normal", "exception", "return", "recovered")
        dev7_ids = [f"UC-{u:02}.{s}" for u in range(1, 8) for s in states]
        dev8_ids = [f"UC-{u:02}.{s}" for u in range(8, 15) for s in states]
        rem_ids = list(ro.SCOPES["remaining-all"])
        proto_ids = [f"UC-{u:02}.nav-{n}" for u in range(1, 22) for n in ("index", "01", "02", "03", "04", "05", "06", "07", "08", "09", "10")]

        b7 = _write_simple_batch(
            self.tmp / "dev7.json",
            ro.LEGACY_OPERATIONS_SCHEMA,
            "uc01-uc07",
            {i: ("failed" if i in ro.KNOWN_PRODUCT_FAILURES_AT_M else "passed") for i in dev7_ids},
        )
        b8 = _write_simple_batch(
            self.tmp / "dev8.json",
            ro.LEGACY_OPERATIONS_SCHEMA,
            "uc08-uc14",
            {i: ("failed" if i in ro.KNOWN_PRODUCT_FAILURES_AT_M else "passed") for i in dev8_ids},
        )
        brem = _write_simple_batch(self.tmp / "rem.json", ro.SCHEMA, "remaining-all", dict.fromkeys(rem_ids, "passed"))
        bproto = _write_simple_batch(self.tmp / "proto.json", ro.PROTOTYPE_SCHEMA, "prototype-all", dict.fromkeys(proto_ids, "not_run"))

        report = ro.reconcile_matrix([b7, b8, brem, bproto], require_complete_390=True)
        self.assertEqual(report["total"], 390)
        self.assertEqual(report["failed"], 5)
        self.assertEqual(report["not_run"], 231)
        self.assertEqual(report["passed"], 154)
        self.assertEqual(report["missing"], 0)
        self.assertFalse(report["operational_acceptance_eligible"])

        # Missing IDs rejected under require_complete_390
        with self.assertRaisesRegex(ValueError, "incomplete 390-item matrix"):
            ro.reconcile_matrix([b7, b8, brem], require_complete_390=True)

        # Duplicate ID across batches rejected
        dup = _write_simple_batch(self.tmp / "dup.json", ro.SCHEMA, "interactions", {"keyboard": "passed"})
        with self.assertRaisesRegex(ValueError, "duplicate item ID across batches"):
            ro.reconcile_matrix([brem, dup])

        # Overwriting known M failure as passed rejected
        overwrite = _write_simple_batch(self.tmp / "overwrite.json", ro.LEGACY_OPERATIONS_SCHEMA, "uc01", {"UC-01.return": "passed"})
        with self.assertRaisesRegex(ValueError, "cannot overwrite known"):
            ro.reconcile_matrix([overwrite])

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

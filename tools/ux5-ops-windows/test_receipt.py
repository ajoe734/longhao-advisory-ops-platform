"""Offline receipt, tamper, and integrity/verdict separation checks. No Edge or server process."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import zlib

import run_ops
from run_ops import (
    CASES,
    DENIALS,
    EXPECTED_PROVIDER,
    JOURNEYS_REL_PATH,
    TRACE_FIELDS,
    _build_files_map,
    _compute_counts,
    verify,
    verify_integrity,
)

HERE = Path(__file__).resolve().parent
PRODUCT = "a" * 40
TOOL = "b" * 40
RUN_ID = "42"
ATTEMPT = "1"


def make_png(width=1440, height=900, pixel=b"\x08"):
    """Build a minimal valid 8-bit RGB PNG with real CRCs and zlib scanlines."""
    def chunk(tag, payload):
        crc = zlib.crc32(tag + payload) & 0xffffffff
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    raw_rows = (b"\x00" + pixel * width * 3) * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw_rows, level=1))
        + chunk(b"IEND", b"")
    )


VALID_PNG = make_png(1440, 900, b"\x08")
ALT_PNG = make_png(1440, 900, b"\x11")


class Receipt(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.product = PRODUCT
        self.tool = TOOL
        self.run_id = RUN_ID
        self.attempt = ATTEMPT
        same_hash = "c" * 64
        self.browser = {
            "product": self.product,
            "tool": self.tool,
            "run": self.run_id,
            "attempt": self.attempt,
            "os": "win32",
            "channel": "msedge",
            "viewport": [1440, 900],
            "locale": "zh-TW",
            "timezone": "Asia/Taipei",
            "version": "135.0.0.1",
        }
        self.rows = {}
        for name, (count, actions) in CASES.items():
            self.rows[name] = {
                "status": "passed",
                "steps": [],
                "writes": [{"id": name, "version": '"1"', "action": a} for a in actions],
                "blocked_reasons": [],
                "failure": None,
                "failure_screenshot": None,
                "tool_error": None,
            }
            for index in range(count):
                self.frame(name, index, VALID_PNG)
        self.rows["delivery"]["provider"] = dict(EXPECTED_PROVIDER)
        self.data = {
            "product": self.product,
            "tool": self.tool,
            "run": self.run_id,
            "attempt": self.attempt,
            "product_is_dev_ancestor": True,
            "journeys": {
                "path": JOURNEYS_REL_PATH,
                "loaded_from": "tool",
                "source_sha": self.tool,
                "tool_sha": self.tool,
                "product_sha": self.product,
                "tool_sha256": same_hash,
                "product_sha256": same_hash,
                "same_as_product": True,
            },
            "browser": self.browser,
            "cases": self.rows,
            "tool_errors": [],
            "known_defects": {},
        }
        self.seal()

    def frame(self, name, index, raw):
        path = self.root / f"{name}-{index}.png"
        path.write_bytes(raw)
        label = DENIALS[index] if name == "denied" else f"{name}-step-{index}"
        self.rows[name]["steps"][index:index + 1] = [{
            "label": label,
            "sha256": hashlib.sha256(raw).hexdigest(),
        }]

    def write_trace(self, name):
        row = self.rows[name]
        trace = {
            "case": name,
            "product": self.data["product"],
            "tool": self.data["tool"],
            "run": self.data["run"],
            "attempt": self.data["attempt"],
            **{field: row[field] for field in TRACE_FIELDS},
        }
        (self.root / f"{name}.json").write_text(json.dumps(trace, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def seal(self, write_provider=True, write_traces=True):
        (self.root / "browser.json").write_text(json.dumps(self.data["browser"], indent=2) + "\n", encoding="utf-8")
        if write_provider and "provider" in self.rows.get("delivery", {}):
            (self.root / "provider.json").write_text(
                json.dumps(self.rows["delivery"]["provider"], indent=2) + "\n", encoding="utf-8"
            )
        if write_traces:
            for name in self.rows:
                self.write_trace(name)
        self.data["counts"] = _compute_counts(self.rows)
        self.data["verdict"] = "passed" if self.data["counts"]["failed"] == 0 and self.data["counts"]["not_run"] == 0 else "failed"
        self.data["files"] = _build_files_map(self.root)
        receipt_path = self.root / "receipt.json"
        receipt_path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        self.digest = hashlib.sha256(receipt_path.read_bytes()).hexdigest()
        return self.digest

    def check(self, **kwargs):
        expected = kwargs.pop("expected_sha256", self.digest)
        return verify(
            self.root,
            kwargs.pop("product", self.product),
            kwargs.pop("tool", self.tool),
            kwargs.pop("run_id", self.run_id),
            kwargs.pop("attempt", self.attempt),
            expected_sha256=expected,
            **kwargs,
        )

    def make_case_failed(self, name="vendor", message="AssertionError: expected status", keep_steps=1, keep_writes=1):
        row = self.rows[name]
        while len(row["steps"]) > keep_steps:
            idx = len(row["steps"]) - 1
            row["steps"].pop()
            (self.root / f"{name}-{idx}.png").unlink()
        row["writes"] = row["writes"][:keep_writes]
        row["status"] = "failed"
        row["failure"] = {
            "kind": "product_failure",
            "name": "AssertionError",
            "message": message,
            "step_index": len(row["steps"]),
        }
        failure_path = self.root / f"{name}-failure.png"
        failure_path.write_bytes(ALT_PNG)
        row["failure_screenshot"] = {
            "file": failure_path.name,
            "sha256": hashlib.sha256(ALT_PNG).hexdigest(),
        }
        self.seal()

    def test_inventory_matches_ops_mjs(self):
        raw = subprocess.check_output(
            [
                "node",
                "--input-type=module",
                "-e",
                f'import {{ INVENTORY }} from {json.dumps((HERE / "ops.mjs").as_uri())}; '
                'console.log(JSON.stringify(Object.entries(INVENTORY).map(([k, v]) => [k, [v.steps, v.actions]])));',
            ],
            text=True,
        )
        js_entries = json.loads(raw)
        py_entries = [[k, [count, actions]] for k, (count, actions) in CASES.items()]
        self.assertEqual(js_entries, py_entries)

    def test_happy_path_and_same_sha_dispatch_allowed(self):
        receipt, verdict = self.check()
        self.assertEqual(receipt["counts"], {"passed": 7, "failed": 0, "not_run": 0})
        self.assertTrue(verdict["product_ok"])
        self.assertTrue(verdict["merge_allowed"])
        self.assertEqual(run_ops._cli_verify(self.root, self.product, self.tool, self.run_id, self.attempt, self.digest), 0)

        # Official future dispatch may pin product == tool to the same merged commit.
        same = "d" * 40
        self.product = self.tool = same
        self.data["product"] = self.data["tool"] = same
        self.data["browser"].update(product=same, tool=same)
        self.data["journeys"].update(product_sha=same, tool_sha=same, source_sha=same)
        self.seal()
        _, same_verdict = self.check()
        self.assertTrue(same_verdict["product_ok"])

    def test_intact_failed_product_verdict_and_known_defect_policy(self):
        # Unrelated vendor failure (step_index=1, writes=["submit"], no Timeout) must NOT match KNOWN_DEFECTS.
        self.make_case_failed("vendor", message="AssertionError: expected status", keep_steps=1, keep_writes=1)
        receipt, verdict = self.check(known_defects={})
        self.assertEqual(receipt["cases"]["vendor"]["status"], "failed")
        self.assertEqual(verdict["verdict"], "failed")
        self.assertEqual(verdict["failed"], ["vendor"])
        self.assertEqual(verdict["unregistered_failures"], ["vendor"])
        self.assertFalse(verdict["product_ok"])
        self.assertFalse(verdict["merge_allowed"])
        self.assertEqual(run_ops._cli_verify(self.root, self.product, self.tool, self.run_id, self.attempt, self.digest), 1)

        # Even with default KNOWN_DEFECTS, a mismatched vendor failure still fails with exit 1.
        target_hash = run_ops.KNOWN_DEFECTS["vendor"]["journeys_sha256"]
        for label, mutate in (
            ("wrong_journeys_sha256", lambda: self.data["journeys"].update(tool_sha256="c" * 64, product_sha256="c" * 64, same_as_product=True)),
            ("wrong_step_index", lambda: self.rows["vendor"]["failure"].update(step_index=1)),
            ("wrong_writes", lambda: self.rows["vendor"].update(writes=self.rows["vendor"]["writes"][:1])),
            ("wrong_message", lambda: self.rows["vendor"]["failure"].update(message="AssertionError: unrelated")),
        ):
            with self.subTest(label=label):
                self.setUp()
                self.data["journeys"].update(tool_sha256=target_hash, product_sha256=target_hash, same_as_product=True)
                self.make_case_failed(
                    "vendor",
                    message='page.waitForResponse: Timeout 30000ms exceeded while waiting for event "response"',
                    keep_steps=2,
                    keep_writes=2,
                )
                mutate()
                if label == "wrong_step_index":
                    self.rows["vendor"]["steps"].pop()
                    (self.root / "vendor-1.png").unlink()
                self.seal()
                _, mismatch_verdict = self.check()
                self.assertEqual(mismatch_verdict["registered_failures"], [])
                self.assertEqual(mismatch_verdict["unregistered_failures"], ["vendor"])
                self.assertFalse(mismatch_verdict["merge_allowed"])

        # Exact matching vendor failure keeps status='failed' and product_ok=False, while allowing tool merge (exit 0).
        self.setUp()
        self.data["journeys"].update(tool_sha256=target_hash, product_sha256=target_hash, same_as_product=True)
        self.make_case_failed(
            "vendor",
            message='page.waitForResponse: Timeout 30000ms exceeded while waiting for event "response"',
            keep_steps=2,
            keep_writes=2,
        )
        matched_receipt, matched_verdict = self.check()
        self.assertEqual(matched_receipt["cases"]["vendor"]["status"], "failed")
        self.assertFalse(matched_verdict["product_ok"])
        self.assertEqual(matched_verdict["registered_failures"], ["vendor"])
        self.assertEqual(matched_verdict["unregistered_failures"], [])
        self.assertTrue(matched_verdict["merge_allowed"])
        self.assertEqual(run_ops._cli_verify(self.root, self.product, self.tool, self.run_id, self.attempt, self.digest), 0)

        with self.assertRaisesRegex(ValueError, "missing repro"):
            self.check(known_defects={"vendor": {"defect_id": "SYNTH-1", "repro": "", "summary": "missing repro"}})

    def test_accepted_response_alone_cannot_prove_safety(self):
        delivery = self.rows["delivery"]
        evidence = delivery.pop("provider")
        (self.root / "provider.json").unlink()
        self.seal(write_provider=False)
        self.assertRaises(ValueError, self.check)
        for field, value in [("original_lookups", 0), ("original_lookups", 2), ("sends", 1), ("reference", "other")]:
            with self.subTest(field=field, value=value):
                delivery["provider"] = {**evidence, field: value}
                self.seal()
                self.assertRaises(ValueError, self.check)

    def test_repeated_recovery_denial_cannot_replace_privacy_denial(self):
        self.rows["denied"]["steps"][-1]["label"] = DENIALS[0]
        self.seal()
        self.assertRaisesRegex(ValueError, "denial coverage", self.check)

    def test_binding_and_mixed_versions_rejected(self):
        for kwargs in (
            {"product": "9" * 40},
            {"tool": "8" * 40},
            {"run_id": "43"},
            {"attempt": "2"},
        ):
            with self.subTest(**kwargs):
                self.assertRaises(ValueError, self.check, **kwargs)

        self.data["product_is_dev_ancestor"] = False
        self.seal()
        self.assertRaisesRegex(ValueError, "dev ancestor", self.check)
        self.data["product_is_dev_ancestor"] = True

        # journeys.mjs claiming same_as_product=True when sha256 differs must fail.
        self.data["journeys"]["product_sha256"] = "e" * 64
        self.data["journeys"]["same_as_product"] = True
        self.seal()
        self.assertRaisesRegex(ValueError, "journeys version parity", self.check)

        # Correctly recording different versions is allowed and preserved.
        self.data["journeys"]["same_as_product"] = False
        self.seal()
        receipt, _ = self.check()
        self.assertFalse(receipt["journeys"]["same_as_product"])

        # journeys source_sha must match tool.
        self.data["journeys"]["source_sha"] = self.product
        self.seal()
        self.assertRaisesRegex(ValueError, "source_sha", self.check)
        self.data["journeys"]["source_sha"] = self.tool

        # Browser locale/viewport mismatch rejected.
        self.data["browser"]["viewport"] = [1280, 720]
        self.seal()
        self.assertRaisesRegex(ValueError, "viewport/locale", self.check)

    def test_missing_or_corrupt_or_stray_pngs_rejected(self):
        # Wrong dimensions even with matching digest.
        self.frame("denied", 0, make_png(1280, 900, b"\x08"))
        self.seal()
        self.assertRaisesRegex(ValueError, "PNG viewport", self.check)
        self.frame("denied", 0, VALID_PNG)
        self.seal()

        # Corrupt CRC.
        corrupt = bytearray(VALID_PNG)
        corrupt[29] ^= 0xff
        (self.root / "denied-0.png").write_bytes(bytes(corrupt))
        self.rows["denied"]["steps"][0]["sha256"] = hashlib.sha256(bytes(corrupt)).hexdigest()
        self.seal()
        self.assertRaisesRegex(ValueError, "PNG CRC", self.check)
        self.frame("denied", 0, VALID_PNG)
        self.seal()

        # Truncated PNG.
        truncated = VALID_PNG[:-10]
        (self.root / "denied-0.png").write_bytes(truncated)
        self.rows["denied"]["steps"][0]["sha256"] = hashlib.sha256(truncated).hexdigest()
        self.seal()
        self.assertRaises(ValueError, self.check)
        self.frame("denied", 0, VALID_PNG)
        self.seal()

        # Stray unbound PNG.
        (self.root / "stray.png").write_bytes(VALID_PNG)
        self.seal()
        self.assertRaisesRegex(ValueError, "unbound", self.check)
        (self.root / "stray.png").unlink()
        self.seal()

        # Missing step PNG.
        (self.root / "privacy-0.png").unlink()
        self.seal()
        self.assertRaises(ValueError, self.check)
        self.frame("privacy", 0, VALID_PNG)

        # Missing failure PNG on failed case.
        self.make_case_failed("vendor")
        (self.root / "vendor-failure.png").unlink()
        self.seal()
        self.assertRaises(ValueError, self.check)

    def test_digest_mismatches_rejected(self):
        self.assertRaisesRegex(ValueError, "console sha256", self.check, expected_sha256="0" * 64)

        self.rows["privacy"]["steps"][0]["sha256"] = "0" * 64
        self.seal()
        self.assertRaisesRegex(ValueError, "screenshot digest", self.check)
        self.frame("privacy", 0, VALID_PNG)
        self.seal()

        # Trace modified without updating receipt.
        trace_path = self.root / "privacy.json"
        trace_path.write_text(trace_path.read_text(encoding="utf-8") + " ", encoding="utf-8")
        self.assertRaisesRegex(ValueError, "digest map", self.check)

    def test_missing_case_partial_run_and_unrelated_writes_rejected(self):
        del self.rows["vendor"]
        self.seal()
        self.assertRaisesRegex(ValueError, "incomplete inventory", self.check)

    def test_partial_run_and_write_checks(self):
        self.rows["drill"]["steps"].pop()
        (self.root / "drill-8.png").unlink()
        self.seal()
        self.assertRaisesRegex(ValueError, "step count", self.check)
        self.frame("drill", 8, VALID_PNG)
        self.seal()

        self.rows["delivery"]["writes"][1]["id"] = "another"
        self.seal()
        self.assertRaisesRegex(ValueError, "object id", self.check)
        self.rows["delivery"]["writes"][1]["id"] = "delivery"
        self.seal()

        self.rows["drill"]["writes"].pop()
        self.seal()
        self.assertRaisesRegex(ValueError, "write actions", self.check)

    def test_tampering_failed_to_passed_rejected_even_with_new_receipt_digest(self):
        self.make_case_failed("vendor")
        # 1. Tamper only receipt.json status -> passed (trace still says failed).
        receipt_path = self.root / "receipt.json"
        tampered = json.loads(receipt_path.read_text(encoding="utf-8"))
        tampered["cases"]["vendor"]["status"] = "passed"
        tampered["counts"] = {"passed": 7, "failed": 0, "not_run": 0}
        tampered["verdict"] = "passed"
        receipt_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
        new_digest = hashlib.sha256(receipt_path.read_bytes()).hexdigest()
        self.assertRaisesRegex(ValueError, "receipt/trace mismatch", verify_integrity,
                               self.root, self.product, self.tool, self.run_id, self.attempt, new_digest)

        # 2. Tamper both trace and receipt.json status -> passed while failure artifact exists.
        self.rows["vendor"]["status"] = "passed"
        self.seal()
        self.assertRaisesRegex(ValueError, "passed case has failure", self.check)

        # 3. Clear failure metadata/PNG in receipt but keep incomplete steps/writes.
        self.rows["vendor"]["failure"] = None
        self.rows["vendor"]["failure_screenshot"] = None
        (self.root / "vendor-failure.png").unlink()
        self.seal()
        self.assertRaisesRegex(ValueError, "step count", self.check)

    def test_not_run_and_tool_errors_rejected_with_exit_2(self):
        self.rows["incident"]["status"] = "not_run"
        self.rows["incident"]["tool_error"] = {
            "kind": "tool_error",
            "name": "TypeError",
            "message": "unexpected exception",
            "step_index": 0,
        }
        self.data["tool_errors"] = ["case incident: unexpected exception"]
        self.seal()
        self.assertEqual(run_ops._cli_verify(self.root, self.product, self.tool, self.run_id, self.attempt, self.digest), 2)

        # Tool error masqueraded as product failure must also be rejected.
        self.data["tool_errors"] = []
        self.rows["incident"]["status"] = "failed"
        self.seal()
        self.assertRaisesRegex(ValueError, "tool_error", self.check)

    def test_duplicate_json_key_rejected(self):
        (self.root / "receipt.json").write_text('{"product":"' + self.product + '","product":"' + self.product + '"}')
        digest = hashlib.sha256((self.root / "receipt.json").read_bytes()).hexdigest()
        self.assertRaisesRegex(ValueError, "duplicate JSON key", self.check, expected_sha256=digest)


if __name__ == "__main__":
    unittest.main()

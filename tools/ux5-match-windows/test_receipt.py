import asyncio
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib

import run_match as rm


def make_png(width: int = 1440, height: int = 900) -> bytes:
    def chunk(name: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes((width * 3 + 1) * height)))
        + chunk(b"IEND", b"")
    )


def write_junit(path: Path, cases: list[tuple[str, str, str]]) -> str:
    suite = ET.Element("testsuite", name="suite", tests=str(len(cases)))
    for cls, name, outcome in cases:
        tc = ET.SubElement(suite, "testcase", classname=cls, name=name)
        if outcome == "failed":
            ET.SubElement(tc, "failure", message="boom")
        elif outcome == "errors":
            ET.SubElement(tc, "error", message="err")
        elif outcome == "skipped":
            ET.SubElement(tc, "skipped", message="skip")
    data = ET.tostring(suite, encoding="utf-8", xml_declaration=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


class FixtureLoopTests(unittest.TestCase):
    def test_windows_selector_loop_scoped_and_linux_unchanged(self):
        class Config:
            def get_loop_factory(self):
                return asyncio.new_event_loop

        cfg = Config()
        with rm.fixture_loop(Config, "linux"):
            self.assertIs(cfg.get_loop_factory(), asyncio.new_event_loop)
        with self.assertRaisesRegex(RuntimeError, "boom"):
            with rm.fixture_loop(Config, "win32"):
                self.assertIs(cfg.get_loop_factory(), asyncio.SelectorEventLoop)
                raise RuntimeError("boom")
        self.assertIs(cfg.get_loop_factory(), asyncio.new_event_loop)


class ManifestTests(unittest.TestCase):
    def test_manifest_valid_and_rejects_missing_or_duplicate(self):
        parsed = rm.manifest()
        self.assertEqual(list(parsed), rm.ROWS)
        doc = (rm.HERE / "README.md").read_text(encoding="utf-8")
        line = next(l for l in doc.splitlines() if l.startswith("|S03.1-eligible|"))
        for bad in (doc.replace(line, ""), doc.replace(line, line + "\n" + line)):
            with self.assertRaises(ValueError):
                rm.parse_manifest(bad)
        bad_empty = doc.replace("`符合資格,模型組合比較`", "``")
        with self.assertRaises(ValueError):
            rm.parse_manifest(bad_empty)


class ReceiptVerificationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.tool_sha = "a" * 40
        self.png_bytes = make_png(1440, 900)
        self.png_sha = hashlib.sha256(self.png_bytes).hexdigest()
        self.binding = {
            "product_sha": rm.PRODUCT_SHA,
            "tool_sha": self.tool_sha,
            "channel": "msedge",
            "run_id": "ci-123-1",
            "attempt": "1",
            "tenant_id": rm.TENANT_ID,
            "scope": "full",
        }
        self.browser = {
            "brand": "Microsoft Edge",
            "version": "131.0.2903.51",
            "viewport": [1440, 900],
            "locale": "zh-TW",
            "timezone": "Asia/Taipei",
            "lang": "zh-Hant",
        }
        spec = rm.manifest()
        self.phases = []
        for phase_id in rm.PHASES:
            shots = []
            for row_id in rm.ROWS:
                if spec[row_id]["phase"] != phase_id:
                    continue
                for idx, text in enumerate(spec[row_id]["assertions"]):
                    fname = f"{phase_id}-{row_id}-{idx}.png"
                    (self.folder / fname).write_bytes(self.png_bytes)
                    shots.append({
                        "row_id": row_id,
                        "file": fname,
                        "sha256": self.png_sha,
                        "expected": text,
                        "actual": f"畫面顯示：{text}",
                        "visible": True,
                        "viewport": [1440, 900],
                        "horizontal_overflow": False,
                        "drawer_open": row_id.startswith("S03.2"),
                        "root_inert": row_id.startswith("S03.2"),
                        "box": {"x": 20, "y": 40, "width": 300, "height": 30},
                    })
            phase = {
                "id": phase_id,
                "result": "passed",
                "writes": [
                    {
                        "method": "POST",
                        "url": "http://127.0.0.1:8000/api/v1/customers/c1/portfolio-matching/evaluations",
                        "body": '{"action":"evaluate"}',
                        "match": '"1"',
                        "key": f"portfolio-matching:{phase_id}",
                        "status": 200,
                    }
                ],
                "shots": shots,
            }
            if phase_id == "phase_8_recovery_unknown":
                lost = {
                    "url": "http://127.0.0.1:8000/api/v1/customers/c1/portfolio-matching/clarification",
                    "match": '"2"',
                    "key": "portfolio-matching:replay-1",
                    "body": '{"action":"confirm_no_match","reason":"合成"}',
                    "upstream_status": 200,
                    "failure": "net::ERR_FAILED",
                }
                phase["replay_check"] = {
                    "auth_revoked_post_count": 0,
                    "lost": lost,
                    "replay": {
                        "url": lost["url"],
                        "match": lost["match"],
                        "key": lost["key"],
                        "body": lost["body"],
                        "status": 200,
                        "replayed": "true",
                    },
                }
            self.phases.append(phase)
        self.limitations = [dict(item) for item in rm.KNOWN_LIMITATIONS]

    def _write_and_verify(self, *, rows=None, allow_item_failures=False):
        world = json.dumps({"binding": self.binding, "phases": {}}).encode("utf-8")
        (self.folder / "match-world.json").write_bytes(world)
        trace = {
            "binding": self.binding,
            "browser": self.browser,
            "world_sha256": hashlib.sha256(world).hexdigest(),
            "known_limitations": self.limitations,
            "phases": self.phases,
            "rows": rm.compute_rows(self.phases) if rows is None else rows,
        }
        raw = json.dumps(trace, ensure_ascii=False).encode("utf-8")
        (self.folder / "receipt.json").write_bytes(raw)
        digest = hashlib.sha256(raw).hexdigest()
        return rm.verify_receipt(
            self.folder,
            channel="msedge",
            product_sha=rm.PRODUCT_SHA,
            tool_sha=self.tool_sha,
            run_id="ci-123-1",
            attempt="1",
            digest=digest,
            scope="full",
            allow_item_failures=allow_item_failures,
        )

    def test_positive_full_receipt(self):
        trace = self._write_and_verify()
        self.assertEqual(len(trace["rows"]), 19)

    def test_rejects_bad_shas_binding_and_known_limitations(self):
        bad_cases = [
            (self.binding, "tool_sha", "b" * 40),
            (self.binding, "product_sha", self.tool_sha),
            (self.binding, "run_id", "ci-999-1"),
            (self.binding, "attempt", "2"),
            (self.browser, "brand", "Google Chrome"),
            (self.browser, "viewport", [1280, 900]),
            (self.limitations[0], "status", "passed"),
        ]
        for obj, key, bad_val in bad_cases:
            with self.subTest(key=key):
                old = obj[key]
                obj[key] = bad_val
                with self.assertRaises(ValueError):
                    self._write_and_verify()
                obj[key] = old

    def test_rejects_missing_duplicate_or_tampered_rows(self):
        good_rows = rm.compute_rows(self.phases)
        for bad_rows in (
            good_rows[:-1],
            good_rows + [good_rows[0]],
            [dict(good_rows[0], result="unknown")] + good_rows[1:],
            [dict(good_rows[0], result="not_run")] + good_rows[1:],
        ):
            with self.assertRaises(ValueError):
                self._write_and_verify(rows=bad_rows)

    def test_rejects_bad_shot_and_missing_assertion(self):
        shot = self.phases[0]["shots"][0]
        for obj, key, bad_val in (
            (shot, "sha256", "0" * 64),
            (shot, "visible", False),
            (shot, "horizontal_overflow", True),
            (shot, "actual", "wrong text"),
            (shot["box"], "y", 890),
        ):
            with self.subTest(key=key):
                old = obj[key]
                obj[key] = bad_val
                with self.assertRaises(ValueError):
                    self._write_and_verify()
                obj[key] = old

        # Drawer shot must have inert root.
        drawer_shot = next(s for p in self.phases if p["id"] == "phase_2_missing_data" for s in p["shots"])
        drawer_shot["root_inert"] = False
        with self.assertRaises(ValueError):
            self._write_and_verify()
        drawer_shot["root_inert"] = True

        # Removed required assertion must fail compute_rows / verify.
        removed = self.phases[0]["shots"].pop()
        with self.assertRaises(ValueError):
            self._write_and_verify()
        self.phases[0]["shots"].append(removed)

    def test_rejects_bad_replay_and_revoked_post(self):
        rc = self.phases[-1]["replay_check"]
        rc["auth_revoked_post_count"] = 1
        with self.assertRaises(ValueError):
            self._write_and_verify()
        rc["auth_revoked_post_count"] = 0

        rc["replay"]["key"] = "different"
        with self.assertRaises(ValueError):
            self._write_and_verify()
        rc["replay"]["key"] = rc["lost"]["key"]

    def test_failed_phase_requires_first_failed_step_and_allows_integrity_check(self):
        self.phases[0]["result"] = "failed"
        self.phases[0]["first_failed_step"] = "S03.1-eligible:evaluate"
        self.phases[0]["error"] = "assertion failed"
        with self.assertRaises(ValueError):
            self._write_and_verify(allow_item_failures=False)
        trace = self._write_and_verify(allow_item_failures=True)
        self.assertEqual(trace["rows"][0]["result"], "failed")
        self.assertEqual(trace["rows"][0]["first_failed_step"], "S03.1-eligible:evaluate")

    def test_png_wrong_dimensions(self):
        with self.assertRaises(ValueError):
            rm.png_check(make_png(1280, 900), 1440, 900)


class OperationalAndCatalogReceiptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        (self.folder / "junit").mkdir()
        (self.folder / "logs").mkdir()
        self.tool_sha = "c" * 40

    def test_operational_receipt_positive_and_pg16_skip_rejected(self):
        groups = []
        for name in rm.OPERATIONAL_GROUP_NAMES:
            junit_path = self.folder / "junit" / f"{name}.xml"
            log_path = self.folder / "logs" / f"{name}.log"
            log_bytes = b"ok\n"
            log_path.write_bytes(log_bytes)
            jsha = write_junit(junit_path, [(name, "test_one", "passed")])
            groups.append({
                "name": name,
                "zero_skip_required": name == "matching_pg16_zero_skip",
                "returncode": 0,
                "duration_seconds": 1.0,
                "counts": {"total": 1, "passed": 1, "failed": 0, "errors": 0, "skipped": 0},
                "status": "passed",
                "junit_file": f"junit/{name}.xml",
                "junit_sha256": jsha,
                "log_file": f"logs/{name}.log",
                "log_sha256": hashlib.sha256(log_bytes).hexdigest(),
            })
        receipt = {
            "kind": "operational",
            "product_sha": rm.PRODUCT_SHA,
            "tool_sha": self.tool_sha,
            "run_id": "op-1",
            "attempt": "1",
            "pg_versions": [
                "service server_version_num=160004 version=PostgreSQL 16.4",
                "initdb server_version_num=160004 version=PostgreSQL 16.4",
            ],
            "groups": groups,
        }
        rpath = self.folder / "operational-receipt.json"
        raw = json.dumps(receipt).encode("utf-8")
        rpath.write_bytes(raw)
        rm.verify_operational_receipt(
            self.folder,
            product_sha=rm.PRODUCT_SHA,
            tool_sha=self.tool_sha,
            run_id="op-1",
            attempt="1",
            digest=hashlib.sha256(raw).hexdigest(),
        )

        # Reject skipped test in PG16 group.
        pg_xml = self.folder / "junit" / "matching_pg16_zero_skip.xml"
        jsha = write_junit(pg_xml, [("matching_pg16_zero_skip", "test_one", "skipped")])
        groups[-1]["junit_sha256"] = jsha
        groups[-1]["counts"] = {"total": 1, "passed": 0, "failed": 0, "errors": 0, "skipped": 1}
        raw2 = json.dumps(receipt).encode("utf-8")
        rpath.write_bytes(raw2)
        with self.assertRaises(ValueError):
            rm.verify_operational_receipt(
                self.folder,
                product_sha=rm.PRODUCT_SHA,
                tool_sha=self.tool_sha,
                run_id="op-1",
                attempt="1",
                digest=hashlib.sha256(raw2).hexdigest(),
            )

    def test_catalog_junction_receipt_requires_ancestor_and_both_pause_tests(self):
        groups = []
        for name in rm.CATALOG_JUNCTION_GROUP_NAMES:
            junit_path = self.folder / "junit" / f"{name}.xml"
            log_path = self.folder / "logs" / f"{name}.log"
            log_bytes = b"ok\n"
            log_path.write_bytes(log_bytes)
            cases = (
                [(name, t, "passed") for t in rm.REQUIRED_CATALOG_PAUSE_TESTS]
                if name == "catalog_sales"
                else [(name, "test_ok", "passed")]
            )
            jsha = write_junit(junit_path, cases)
            groups.append({
                "name": name,
                "zero_skip_required": False,
                "returncode": 0,
                "duration_seconds": 1.0,
                "counts": {"total": len(cases), "passed": len(cases), "failed": 0, "errors": 0, "skipped": 0},
                "status": "passed",
                "junit_file": f"junit/{name}.xml",
                "junit_sha256": jsha,
                "log_file": f"logs/{name}.log",
                "log_sha256": hashlib.sha256(log_bytes).hexdigest(),
            })
        receipt = {
            "kind": "catalog_junction",
            "base_match_product_sha": rm.PRODUCT_SHA,
            "catalog_product_sha": rm.CATALOG_SHA,
            "is_ancestor": True,
            "tool_sha": self.tool_sha,
            "run_id": "cat-1",
            "attempt": "1",
            "required_pause_cases": {t: "passed" for t in rm.REQUIRED_CATALOG_PAUSE_TESTS},
            "groups": groups,
        }
        rpath = self.folder / "catalog-junction-receipt.json"
        raw = json.dumps(receipt).encode("utf-8")
        rpath.write_bytes(raw)
        rm.verify_catalog_junction_receipt(
            self.folder,
            product_sha=rm.PRODUCT_SHA,
            catalog_sha=rm.CATALOG_SHA,
            tool_sha=self.tool_sha,
            run_id="cat-1",
            attempt="1",
            digest=hashlib.sha256(raw).hexdigest(),
        )

        receipt["is_ancestor"] = False
        raw2 = json.dumps(receipt).encode("utf-8")
        rpath.write_bytes(raw2)
        with self.assertRaises(ValueError):
            rm.verify_catalog_junction_receipt(
                self.folder,
                product_sha=rm.PRODUCT_SHA,
                catalog_sha=rm.CATALOG_SHA,
                tool_sha=self.tool_sha,
                run_id="cat-1",
                attempt="1",
                digest=hashlib.sha256(raw2).hexdigest(),
            )


if __name__ == "__main__":
    unittest.main()

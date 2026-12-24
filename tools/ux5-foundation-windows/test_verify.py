"""Positive and negative tests for verify.py. They use generated receipts and never start a browser."""
import contextlib
import hashlib
import io
import json
import re
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

import verify

TOOL = "a" * 40
HERE = Path(__file__).resolve().parent
WORKFLOW = HERE.parents[1] / ".github/workflows/ux5-foundation-windows.yml"


def png(width, height):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"\0" * (width + 1) * height)) + chunk(b"IEND", b"")


class VerifyTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.receipts = {channel: self.receipt(channel) for channel in verify.BRANDS}

    def receipt(self, channel):
        folder = self.root / channel
        folder.mkdir()
        rows = []
        for width in verify.WIDTHS:
            viewport, file = png(width, verify.HEIGHT), f"{width}.png"
            (folder / file).write_bytes(viewport)
            digest = hashlib.sha256(viewport).hexdigest()
            for case in verify.CASES:
                checks, shots = verify.required(case, width)
                pictures = [{"name": shot, "kind": "viewport", "file": file, "sha256": digest} for shot in shots]
                rows.append({"id": case, "width": width, "status": "pass", "screenshots": pictures,
                             "checks": [{"name": name, "pass": True, "actual": None} for name in (*checks, *verify.ALWAYS)]})
        return {
            "schema": 1, "card": "UX5-FOUNDATION-DEV-5", "channel": channel, "product_sha": verify.PRODUCT_SHA,
            "product_changes": "", "tool_sha": TOOL, "run_id": "1", "run_attempt": "2", "fatal": None,
            "widths": list(verify.WIDTHS), "cases": rows,
            "os": {"platform": "win32", "runner": "github-hosted", "release": "10.0", "version": "Windows Server"},
            "browser": {"name": verify.BRANDS[channel], "version": "159.0.1.2", "launched": "159.0.1.2",
                        "headed": True, "user_agent": "Mozilla/5.0 Chrome/159.0.0.0"},
        }

    def run_verify(self, *extra):
        for channel, receipt in self.receipts.items():
            if receipt is not None:
                (self.root / channel / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = verify.main([str(self.root), "--tool-sha", TOOL, "--run-id", "1", "--attempt", "2", *extra])
        return code, output.getvalue()

    def rejects(self, message, *extra):
        code, output = self.run_verify(*extra)
        self.assertNotEqual(code, 0, output)
        self.assertIn(message, output)

    @property
    def chrome(self):
        return self.receipts["chrome"]

    def test_complete_evidence_passes(self):
        code, output = self.run_verify()
        self.assertEqual(code, 0, output)
        self.assertEqual(output.count("PASS"), 2)

    def test_one_browser_can_be_verified_alone(self):
        self.receipts["msedge"] = None
        code, output = self.run_verify("--channel", "chrome")
        self.assertEqual(code, 0, output)

    # Missing browser
    def test_missing_browser_receipt_fails(self):
        self.receipts["msedge"] = None
        self.rejects("FAIL msedge: receipt: cannot read")

    def test_browser_that_never_started_fails(self):
        self.chrome.update(browser=None, cases=[], fatal="Chromium distribution 'chrome' is not found")
        self.rejects("browser: missing")

    def test_other_browser_under_the_same_name_fails(self):
        self.receipts["msedge"]["browser"]["name"] = "Google Chrome"
        self.rejects("browser.name")

    def test_missing_browser_version_fails(self):
        self.chrome["browser"]["version"] = None
        self.rejects("browser.version")

    def test_headless_browser_fails(self):
        self.chrome["browser"]["headed"] = False
        self.rejects("browser.headed")
        self.chrome["browser"].update(headed=True, user_agent="Mozilla/5.0 HeadlessChrome/159.0.0.0")
        self.rejects("browser.user_agent")

    # Wrong version
    def test_wrong_product_fails(self):
        self.chrome["product_sha"] = "b" * 40
        self.rejects("product_sha")

    def test_modified_product_fails(self):
        self.chrome["product_changes"] = " M apps/admin/src/styles.css"
        self.rejects("product_changes")

    def test_wrong_tool_fails(self):
        self.chrome["tool_sha"] = "b" * 40
        self.rejects("tool_sha")

    def test_receipt_from_another_run_or_attempt_fails(self):
        self.chrome["run_attempt"] = "1"
        self.rejects("run_attempt")
        self.chrome.update(run_attempt="2", run_id="9")
        self.rejects("run_id")

    def test_other_operating_system_fails(self):
        self.chrome["os"]["platform"] = "linux"
        self.rejects("os.platform")

    # Zero, skipped or failed cases
    def test_zero_cases_fail(self):
        self.chrome["cases"] = []
        self.rejects("cases: none were run")

    def test_missing_case_fails(self):
        removed = self.chrome["cases"].pop()
        self.rejects(f"case {removed['width']} {removed['id']} was not run")

    def test_missing_width_fails(self):
        width = verify.WIDTHS[-1]
        self.chrome["cases"] = [row for row in self.chrome["cases"] if row["width"] != width]
        self.rejects(f"case {width} take-general was not run")

    def test_skipped_case_fails(self):
        self.chrome["cases"][0]["status"] = "skip"
        self.rejects("status 'skip'")

    def test_failed_case_fails(self):
        self.chrome["cases"][0]["status"] = "fail"
        self.rejects("status 'fail'")

    def test_failed_check_fails_even_when_the_case_claims_to_pass(self):
        self.chrome["cases"][0]["checks"][0]["pass"] = False
        self.rejects("did not pass")

    def test_check_that_contradicts_its_own_record_fails(self):
        self.chrome["cases"][0]["checks"][0]["actual"] = {"actual": 1, "expected": 0}
        self.rejects("records a different result than expected")

    def test_missing_check_fails(self):
        for case, (checks, _shots) in verify.CASES.items():
            with self.subTest(case=case):
                self.receipts["chrome"] = json.loads(json.dumps(self.chrome))
                row = next(row for row in self.chrome["cases"] if row["id"] == case)
                kept = row["checks"]
                row["checks"] = [check for check in kept if check["name"] != checks[0]]
                self.rejects(f"{case}: check {checks[0]} is missing")
                row["checks"] = kept

    def test_missing_layout_check_for_one_width_fails(self):
        row = next(row for row in self.chrome["cases"] if row["id"] == "layout" and row["width"] == 1600)
        row["checks"] = [check for check in row["checks"] if check["name"] != "main-area-is-wider-than-at-1440"]
        self.rejects("1600 layout: check main-area-is-wider-than-at-1440 is missing")

    def test_unknown_or_repeated_case_fails(self):
        self.chrome["cases"].append(dict(self.chrome["cases"][0]))
        self.rejects("appears 2 times")
        self.chrome["cases"][-1]["id"] = "something-else"
        self.rejects("is not expected")

    # Missing screenshots
    def picture(self):
        picture = self.chrome["cases"][0]["screenshots"][0]
        return picture, self.root / "chrome" / picture["file"]

    def test_unlisted_screenshot_fails(self):
        picture, _path = self.picture()
        self.chrome["cases"][0]["screenshots"].remove(picture)
        self.rejects(f"screenshot {picture['name']} is missing")

    def test_missing_screenshot_file_fails(self):
        picture, path = self.picture()
        path.unlink()
        self.rejects(f"screenshot file {picture['file']} is missing")

    def test_replaced_screenshot_fails(self):
        _picture, path = self.picture()
        path.write_bytes(png(10, 10))
        self.rejects("does not match its hash")

    def test_empty_or_wrongly_sized_screenshot_fails(self):
        picture, path = self.picture()
        for data, message in ((b"", "not a complete PNG"), (png(800, 600), "is 800x600")):
            path.write_bytes(data)
            picture["sha256"] = hashlib.sha256(data).hexdigest()
            self.rejects(message)

    def test_unreadable_receipt_fails(self):
        self.receipts["chrome"] = None
        (self.root / "chrome/receipt.json").write_text("{", encoding="utf-8")
        self.rejects("receipt: cannot read")


class AgreementTest(unittest.TestCase):
    """verify.py keeps its own expectations. These catch the workflow or the script drifting away from them."""

    def test_workflow_pins_the_same_product_and_both_browsers(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"TARGET_SHA: (\S+)", text), [verify.PRODUCT_SHA])
        self.assertIn("runs-on: windows-latest", text)
        self.assertEqual(re.findall(r"channel: \[(.+)\]", text), [", ".join(verify.BRANDS)])

    def test_script_runs_the_same_cases_and_widths(self):
        text = (HERE / "acceptance.mjs").read_text(encoding="utf-8")
        table = text.split("const CASES = {\n")[1].split("\n};\n")[0]
        self.assertEqual(sorted(re.findall(r'^  "([a-z0-9-]+)":', table, re.M)), sorted(verify.CASES))
        self.assertIn(f"const WIDTHS = {list(verify.WIDTHS)};", text)


if __name__ == "__main__":
    unittest.main()

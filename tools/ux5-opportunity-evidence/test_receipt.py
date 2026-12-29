"""Offline file, identity, inventory and strict exit tests. No browser required."""
from contextlib import redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from uuid import uuid4
import zlib

import run_opportunity as runner


def raster(width=1440, height=900, pixel=b"\x08"):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    pixels = (b"\0" + pixel * width * 3) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


class Receipt(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.meta = runner.identity(runner.PRODUCT, "a" * 40, "42", "1")
        self.write("run", self.meta)
        self.write("driver", dict(meta=self.meta, exit=0, error=""))
        self.write("browser", dict(meta=self.meta, executable="msedge.exe", version="141.0.1.2", os="win32"))
        self.image = self.root / "empty-empty.png"
        self.image.write_bytes(raster())
        message = "本次規則沒有符合者。資料時點 可查看排除原因，不能繞過條件補名單。全部 0"
        shot = dict(name="empty", scope='[aria-label="機會來源清單"]', text=message, file=self.image.name,
                    sha256=runner.digest(self.image), through=1, role="sales-supervisor", language="zh-TW",
                    zone="Asia/Taipei", lang="zh-Hant", viewport=[1440, 900, 1], sizes=[[1440, 1440], [800, 800]],
                    route="/crm/worklists", visible=dict(x=0, y=5, width=100, height=25, text=message, exposed=True),
                    buttons=[["查看排除原因", True]])
        source = dict(source="S03", configuration="synthetic", assignable=True, feed_state="ready",
                      as_of="2026-12-28T00:00:00Z", preview=[], decisions=[])
        call = dict(via="ui", method="GET", path="/api/v1/crm/sources/S03", actor=str(uuid4()), role="sales-supervisor",
                    roles=["sales_supervisor"], status=200, headers={"content-type": "application/json"}, raw=json.dumps(source))
        self.trace = dict(meta=self.meta, id="empty", calls=[call], shots=[shot], errors=[], toolErrors=[], failures=[])
        self.write("empty", self.trace)
        self.console = self.seal()

    def write(self, name, data):
        (self.root / (name + ".json")).write_bytes(runner.encoded(data))

    def seal(self):
        raw, page = runner.package(self.root, self.meta)
        (self.root / "report.md").write_bytes(page)
        (self.root / "receipt.json").write_bytes(raw)
        return sha256(raw).hexdigest()

    def verify(self, expected=None, meta=None):
        with redirect_stdout(io.StringIO()):
            return runner.verify(self.root, meta or self.meta, expected or self.console)

    def receipt(self):
        return runner.read(self.root / "receipt.json")

    def test_one_complete_positive_state_and_thirteen_missing(self):
        result = self.receipt()
        self.assertEqual(result["counts"], dict(passed=1, failed=0, not_run=13, tool_error=0))
        row = result["rows"][1]
        self.assertEqual(row["status"], "passed")
        self.assertTrue(all(row["checks"].values()))
        self.assertTrue(all(r["reason"] for r in result["rows"] if r != row))
        self.assertEqual(self.verify(), 1)

    def test_forgery_even_with_a_new_receipt_digest(self):
        for mutate in (
            lambda rows: rows.pop(),
            lambda rows: rows.append(rows[1]),
            lambda rows: rows[1].update(state="正常"),
            lambda rows: rows[1]["checks"].popitem(),
            lambda rows: rows[0].update(status="passed", reason=""),
            lambda rows: rows[1].update(images=[]),
        ):
            forged = self.receipt()
            mutate(forged["rows"])
            self.write("receipt", forged)
            with self.assertRaisesRegex(ValueError, "receipt differs"):
                self.verify(runner.digest(self.root / "receipt.json"))
            self.seal()

    def test_product_failure_cannot_be_changed_to_success(self):
        self.trace["errors"].append("render error")
        self.write("empty", self.trace)
        self.assertEqual(self.verify(self.seal()), 1)
        data = self.receipt()
        row = data["rows"][1]
        self.assertEqual(row["status"], "failed")
        row.update(status="passed", reason="")
        row["checks"] = dict.fromkeys(row["checks"], True)
        self.write("receipt", data)
        with self.assertRaisesRegex(ValueError, "receipt differs"):
            self.verify(runner.digest(self.root / "receipt.json"))

    def test_untrusted_digest_and_report(self):
        with self.assertRaisesRegex(ValueError, "console"):
            self.verify("0" * 64)
        (self.root / "report.md").write_text("PASS")
        with self.assertRaisesRegex(ValueError, "report"):
            self.verify()

    def test_full_independent_shas_and_attempt(self):
        self.assertEqual(runner.identity("b"*40, "a"*40, "2", "1")["product"], "b"*40)
        for product, tool in [("short", "a"*40), (runner.PRODUCT, "HEAD"), ("a"*40, "a"*40)]:
            with self.assertRaises(ValueError):
                runner.identity(product, tool, "42", "1")
        for key, value in (("product", "b"*40), ("tool", "b"*40), ("run", "43"), ("attempt", "2")):
            with self.assertRaisesRegex(ValueError, "mismatch"):
                self.verify(meta={**self.meta, key: value})
        self.trace["meta"] = dict(self.meta, product="c"*40)
        self.write("empty", self.trace)
        with self.assertRaisesRegex(ValueError, "state binding"):
            self.verify()

    def test_wrong_target_or_browser(self):
        self.write("run", dict(self.meta, target=dict(runner.TARGET, height=800)))
        with self.assertRaisesRegex(ValueError, "target"):
            self.verify()
        self.write("run", self.meta)
        self.write("browser", dict(meta=self.meta, executable="chrome.exe", version="141.0.1.2", os="win32"))
        with self.assertRaisesRegex(ValueError, "browser"):
            self.verify()

    def test_wrong_png_size_crc_payload_and_digest(self):
        data = self.image.read_bytes()
        for invalid in (raster(width=1280), raster(height=899), data[:-1], data[:70] + b"bad" + data[73:]):
            self.image.write_bytes(invalid)
            with self.assertRaises(ValueError):
                runner.png(self.image)
        self.image.write_bytes(raster(pixel=b"\x07"))
        with self.assertRaisesRegex(ValueError, "receipt differs"):
            self.verify()
        self.assertEqual(self.verify(self.seal()), 2)
        self.image.unlink()
        self.assertEqual(self.verify(self.seal()), 2)
        self.assertEqual(self.receipt()["rows"][1]["status"], "tool_error")

    def test_duplicate_key_and_duplicate_state(self):
        (self.root / "empty.json").write_text('{"id":"empty","id":"empty"}')
        with self.assertRaisesRegex(ValueError, "duplicate JSON"):
            self.verify()
        self.write("empty", self.trace)
        self.write("another", self.trace)
        with self.assertRaisesRegex(ValueError, "state binding"):
            self.verify()

    def test_no_product_failure_from_a_broken_tool(self):
        self.write("driver", dict(meta=self.meta, exit=2, error="Edge unavailable"))
        self.trace["toolErrors"].append("fixture crashed")
        self.write("empty", self.trace)
        self.assertEqual(self.verify(self.seal()), 2)
        counts = self.receipt()["counts"]
        self.assertEqual((counts["tool_error"], counts["failed"]), (1, 0))

    def test_raw_response_or_screenshot_target_changed(self):
        self.trace["calls"][0]["raw"] = "{}"
        self.write("empty", self.trace)
        with self.assertRaisesRegex(ValueError, "receipt differs"):
            self.verify()
        self.trace["shots"][0]["scope"] = "body"
        self.write("empty", self.trace)
        self.assertEqual(self.verify(self.seal()), 1)
        self.assertEqual(self.receipt()["rows"][1]["status"], "failed")


if __name__ == "__main__":
    unittest.main()

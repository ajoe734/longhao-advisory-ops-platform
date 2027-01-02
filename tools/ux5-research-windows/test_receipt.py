"""Offline receipt fixtures are never collected by the hosted driver."""
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import zlib

import run_research as rr


def picture(width=1440, height=900):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw = (b"\0" + b"\x00\x80\xff" * width) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class Receipts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.specs = rr.plan()
        cls.meta = rr.identity("b" * 40, "34", "2")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "evidence"
        rr.initialize(self.root, self.meta, self.specs)
        self.path = self.root / "chrome/source-ready.json"
        self.receipt = self.root / "receipt.json"

    def capture(self, channel="chrome"):
        folder = self.root / channel
        info = dict(**self.meta, channel=channel, build="a"*64, origin="http://127.0.0.1:4444",
                    origins={"original": "http://127.0.0.1:4444"}, platform="win32", version="140.0.0.1", exit=0)
        (folder / "browser.json").write_bytes(rr.encoded(info))
        file = folder / "source-ready.png"
        file.write_bytes(picture())
        case = "00000000-1111-4222-8333-444444444444"
        path = f"/api/v1/review-cases/{case}/research-workbench"
        spec = self.specs[0]
        data = dict(**info, caseId=case, caseVersion=2, versionId=None, role="analyst", id=spec["id"],
                    browser=info["version"], entry="/admin/?as=analyst#/reviews/"+case,
                    text="\n".join(spec["expected"]), assertions=spec["expected"], focus="原稿可用",
                    width=1440, viewport=[1440, 900, "zh-TW", "zh-Hant", "Asia/Taipei"], inViewport=True,
                    counts=[0, 0, 0], errors=[], file=file.name, image=rr.digest(file), status="passed", reason="",
                    http=[dict(method="GET", status=200, actor="analyst", actorId=case, path=path, url=path,
                               result=dict(review_case_id=case, case_version=2, stage="original_available", report=None))])
        file.with_suffix(".json").write_bytes(rr.encoded(data))

    def seal(self):
        return rr.seal(self.root, self.meta, self.specs)

    def verify(self, checksum):
        return rr.verify(self.root, self.meta, self.specs, checksum)

    def test_failed_and_not_run_are_archived_and_nonzero(self):
        self.assertEqual(self.verify(self.seal()), 1)
        self.assertEqual(len(rr.read(self.receipt)["rows"]), 102)
        self.capture()
        data = rr.read(self.path)
        data.update(status="failed", reason="visible assertion failed")
        self.path.write_bytes(rr.encoded(data))
        self.assertEqual(self.verify(self.seal()), 1)
        self.assertEqual(rr.read(self.receipt)["rows"][0]["status"], "failed")

    def test_real_verifier_replays_valid_photo_and_still_rejects_incomplete_round(self):
        for channel in rr.CHANNELS:
            self.capture(channel)
        self.assertEqual(self.verify(self.seal()), 1)
        self.assertEqual(sum(r["status"] == "passed" for r in rr.read(self.receipt)["rows"]), 2)

    def test_console_and_inventory_even_if_receipt_rehashed(self):
        checksum = self.seal()
        self.assertRaises(ValueError, self.verify, "0"*64)
        original = rr.read(self.receipt)
        for rows in (original["rows"][1:], original["rows"]*2, [original["rows"][1]]+original["rows"][1:],
                     original["rows"][:51], list(reversed(original["rows"]))):
            self.receipt.write_bytes(rr.encoded(dict(original, rows=rows)))
            self.assertRaises(ValueError, self.verify, rr.digest(self.receipt))
            self.assertRaises(ValueError, self.verify, checksum)

    def test_reject_mixed_or_skipped_even_after_resealing(self):
        self.capture()
        original = rr.read(self.path)
        for key, value in (("product", "d"*40), ("tool", "e"*40), ("run", "7"), ("attempt", "1"),
                           ("build", "7"*64), ("channel", "msedge"), ("browser", "138.1.2.3"), ("file", "adopt.png"),
                           ("image", "0"*64), ("id", "adopt"), ("status", "skipped"), ("status", "not_run")):
            with self.subTest(key=key):
                self.path.write_bytes(rr.encoded(dict(original, **{key: value})))
                self.assertRaises(ValueError, self.verify, self.seal())

    def test_missing_photo_bad_crc_dimensions_or_wrong_image(self):
        self.capture()
        file = self.path.with_suffix(".png")
        checksum = self.seal()
        file.unlink()
        self.assertRaises(ValueError, self.verify, checksum)
        for raw in (picture(1280, 800), picture()[:-3], b"wrong", picture()[:-1]+b"x"):
            file.write_bytes(raw)
            self.assertRaises(ValueError, rr.png, file, 1440, 900)
            self.assertRaises(ValueError, self.verify, self.seal())

    def test_no_assertions_no_http_or_invented_pass_fail_audit(self):
        self.capture()
        data = rr.read(self.path)
        for key in ("assertions", "http"):
            self.path.write_bytes(rr.encoded(dict(data, **{key: []})))
            with self.assertRaises(subprocess.CalledProcessError):
                self.verify(self.seal())

    def test_identity_and_duplicate_json(self):
        for tool, run, attempt in ((rr.PRODUCT, "1", "2"), ("abc", "1", "1"), ("a"*40, "0", "1"), ("a"*40, "1", "")):
            self.assertRaises(ValueError, rr.identity, tool, run, attempt)
        self.path.write_text('{"status":"passed","status":"failed"}')
        self.assertRaises(ValueError, rr.read, self.path)


if __name__ == "__main__":
    unittest.main()

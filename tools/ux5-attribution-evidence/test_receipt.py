"""Run both production receipt readers against the same offline evidence mutations."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
import unittest
import zlib

import run_attribution as run


def image(color):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    header = struct.pack(">IIBBBBB", 1440, 900, 8, 2, 0, 0, 0)
    raw = (b"\0" + bytes([color]) * 4320) * 900
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class Receipt(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        self.meta = dict(product=run.PRODUCT, tool="a"*40, run="123", attempt="2")
        (root/"run.json").write_text(json.dumps(dict(meta=self.meta, target=run.TARGET)))
        for i, channel in enumerate(run.CHANNELS):
            (root/(channel+".png")).write_bytes(image(i+1))
        subprocess.run(["node", str(run.HERE/"test_attribution.mjs"), "fixture", str(root)], check=True)
        self.file = root/"receipt.json"
        self.receipt = json.loads(self.file.read_bytes())

    def check_both(self, valid=False):
        result = subprocess.run(["node", str(run.DRIVER), "verify", str(self.root), json.dumps(self.meta), run.digest(self.file.read_bytes())], capture_output=True)
        self.assertEqual(result.returncode, 1 if valid else 2, result.stderr[:300])
        digest = run.digest(self.file.read_bytes())
        if valid:
            self.assertFalse(run.verify(self.root, self.meta, digest))  # valid receipt with product gaps
        else:
            with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                run.verify(self.root, self.meta, digest)

    def test_pr_audit_requires_real_capture_even_for_valid_receipts(self):
        with self.assertRaisesRegex(ValueError, "tool errors"):
            run.verify(self.root, self.meta, run.digest(self.file.read_bytes()), audit=True)
        trace = json.loads((self.root/"chrome"/"mature.json").read_bytes())
        run.check_capture(trace)
        for change in (dict(shots=[]), dict(calls=[]), dict(errors=["page error"]),
                       dict(failure="timeout"), dict(calls=[dict(trace["calls"][0], via="probe")]),
                       dict(shots=[dict(trace["shots"][0], locale="en-US")])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                run.check_capture(dict(trace, **change))

    def test_complete_failed_run(self):
        self.check_both(True)
        for channel in self.receipt["channels"].values():
            totals = channel["totals"]
            self.assertEqual(totals["passed"], 1)
            self.assertGreater(totals["failed"], 0)
            self.assertEqual(totals["executed"], totals["passed"]+totals["failed"])
            self.assertEqual(totals["total"], totals["executed"]+totals["not_run"])
        with self.assertRaisesRegex(ValueError, "console"):
            run.verify(self.root, self.meta, "0"*64)

    def test_recalculated_digest_cannot_hide_missing_duplicate_deleted_checks_or_forged_pass(self):
        for mutation in ("missing", "duplicate", "assertion", "pass", "total", "channel", "product", "tool", "run", "attempt"):
            with self.subTest(mutation=mutation):
                value = deepcopy(self.receipt)
                channel = value["channels"]["chrome"]
                rows = channel["results"]
                if mutation == "missing":
                    rows.pop()
                elif mutation == "duplicate":
                    rows[1] = rows[0]
                elif mutation == "assertion":
                    next(r for r in rows if r["status"] == "passed")["checks"].pop()
                elif mutation == "pass":
                    rows[0]["status"] = "passed"
                elif mutation == "total":
                    channel["totals"]["executed"] += 1
                elif mutation == "channel":
                    del value["channels"]["msedge"]
                else:
                    value["meta"][mutation] = "9"*40
                self.file.write_text(json.dumps(value))
                self.check_both()

    def test_wrong_browser_picture_and_mixed_attempt(self):
        path = self.root/"chrome"/"mature-0.png"
        original = path.read_bytes()
        shutil.copyfile(self.root/"msedge"/path.name, path)
        self.check_both()
        path.write_bytes(original)
        trace = self.root/"chrome"/"mature.json"
        value = json.loads(trace.read_bytes())
        value["meta"]["attempt"] = "1"
        trace.write_text(json.dumps(value))
        self.check_both()

    def test_png_integrity(self):
        for data in (image(1)[:-1], image(2)[:40], b"not PNG"):
            with self.assertRaises(ValueError):
                run.png(data)


if __name__ == "__main__":
    unittest.main()

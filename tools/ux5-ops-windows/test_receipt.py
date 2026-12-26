"""Offline receipt rejection checks. No Edge or server process."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest

from run_ops import CASES, verify


class Receipt(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.rows = {}
        self.data = {"product": "a" * 40, "tool": "b" * 40, "cases": self.rows}
        for name, (count, actions) in CASES.items():
            self.rows[name] = {"steps": [], "status": "passed",
                               "writes": [{"id": name, "action": a} for a in actions]}
            for index in range(count):
                self.frame(name, index, 1440)

    def frame(self, name, index, width):
        # Stub only the PNG header and payload used for dimension and digest checks.
        raw = b"\x89PNG\r\n\x1a\n" + bytes(8) + struct.pack(">II", width, 900) + bytes(1000)
        (self.root / f"{name}-{index}.png").write_bytes(raw)
        self.rows[name]["steps"][index:index+1] = [{"label": name, "sha256": hashlib.sha256(raw).hexdigest()}]

    def check(self):
        (self.root / "receipt.json").write_text(json.dumps(self.data))
        verify(self.root, "a" * 40, "b" * 40)

    def test_binding(self):
        self.check()
        self.data["product"] = self.data["tool"]
        self.assertRaises(ValueError, self.check)

    def test_wrong_dimensions_even_with_matching_digest(self):
        self.frame("denied", 0, 1280)
        self.assertRaises(ValueError, self.check)

    def test_replaced_image(self):
        self.rows["privacy"]["steps"][0]["sha256"] = "0" * 64
        self.assertRaises(ValueError, self.check)

    def test_missing_case(self):
        del self.rows["vendor"]
        self.assertRaises(ValueError, self.check)

    def test_partial_run(self):
        self.rows["drill"]["steps"].pop()
        self.assertRaises(ValueError, self.check)

    def test_unrelated_closure(self):
        self.rows["delivery"]["writes"][1]["id"] = "another"
        self.assertRaises(ValueError, self.check)

    def test_missing_verification(self):
        self.rows["drill"]["writes"].pop()
        self.assertRaises(ValueError, self.check)


if __name__ == "__main__":
    unittest.main()

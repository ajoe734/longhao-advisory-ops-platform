import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

import run_audit as audit


def image(width):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, 900, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes((width*3 + 1)*900))) + chunk(b"IEND", b""))


class Receipt(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.tool = "a"*40
        self.binding = dict(product=audit.PRODUCT, tool=self.tool, channel="chrome", run_id="123-1",
                            tenant_id=audit.TENANT)
        self.checks = []
        for width in audit.WIDTHS:
            file = f"{width}-0.png"
            data = image(width)
            (self.folder / file).write_bytes(data)
            shot = dict(visible=True, viewport=[width, 900], actual="母體筆數不足以按規則抽樣", file=file, sha256=hashlib.sha256(data).hexdigest(),
                        box=dict(x=20, y=20, width=400, height=30))
            steps = [dict(action="create", status=201), dict(action="approve", status=200),
                     dict(action="initial", status=200, ids=["one", "two"]),
                     dict(action="reject", status=409, source_id="one", code="AUDIT_POPULATION_INSUFFICIENT"),
                     dict(action="unchanged", status=200, version=2)]
            body = dict(legal_entity="L", sampling_method="S", resources="R", schedule="T", exclusion_reason="N")
            writes = [dict(key="k1", body=json.dumps(body), status=201),
                      dict(key="k2", body='{"note":"ok"}', status=200, match='"1"'),
                      dict(key="k3", body='{"source_event_id":"one"}', status=409, match='"2"')]
            self.checks.append(dict(width=width, height=900, id=audit.PILOT, brand="Google Chrome",
                                    version="123.0", locale="zh-TW", timezone="Asia/Taipei", shots=[shot],
                                    steps=steps, writes=writes, result="passed"))

    def verify(self):
        data = json.dumps(dict(binding=self.binding, checks=self.checks)).encode()
        (self.folder / "receipt.json").write_bytes(data)
        audit.verify(self.folder, "chrome", "123-1", self.tool, hashlib.sha256(data).hexdigest())

    def test_positive(self):
        self.verify()

    def test_invalid(self):
        check = self.checks[0]
        for row, key, bad in [(self.binding, "tool", "b"*40), (self.binding, "product", self.tool),
                              (self.binding, "run_id", "123-2"), (check, "steps", check["steps"][:-1]),
                              (check, "shots", []), (check["shots"][0], "actual", "other"),
                              (check["shots"][0], "sha256", "0"*64), (check["shots"][0]["box"], "y", 899),
                              (check["writes"][2], "match", '"3"'), (check["writes"][2], "status", 200)]:
            with self.subTest(key=key):
                old, row[key] = row[key], bad
                with self.assertRaises(ValueError):
                    self.verify()
                row[key] = old
        self.checks.pop()
        with self.assertRaises(ValueError):
            self.verify()
        self.checks.append(check)
        with self.assertRaises(ValueError):
            self.verify()

    def test_wrong_width(self):
        with self.assertRaises(ValueError):
            audit.png(image(1440), 1280)

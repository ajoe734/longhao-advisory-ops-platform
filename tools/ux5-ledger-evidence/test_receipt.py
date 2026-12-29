import hashlib
import tempfile
import unittest
from pathlib import Path

from run_ledger import PRODUCT, binding, digest, index, junit, verify, write


class Ledger(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)
        self.ctx = binding("pg", "a"*40, "123-1")
        self.path = self.out / "junit.xml"
        self.suites = {"finance/test_db": (2, hashlib.sha256(b"one\ntwo").hexdigest())}
        self.xml = ('<testsuites><testsuite tests="2" skipped="0" errors="0" failures="0">'
                    '<testcase classname="tests.modules.finance.test_db" name="one"/>'
                    '<testcase classname="tests.modules.finance.test_db" name="two"/>'
                    '</testsuite></testsuites>')

    def test_cases(self):
        self.path.write_text(self.xml)
        self.assertEqual(junit(self.path, self.suites)["tests"], 2)
        for change in ('<skipped/>', '<failure/>', '<error/>'):
            self.path.write_text(self.xml.replace('/>', '>'+change+'</testcase>', 1))
            with self.assertRaises(ValueError):
                junit(self.path, self.suites)
        for old, new in [('two', 'one'), ('two', 'three'), ('tests="2"', 'tests="1"'),
                         ('skipped="0"', 'skipped="1"'), ('finance', 'other')]:
            self.path.write_text(self.xml.replace(old, new))
            with self.assertRaises(ValueError):
                junit(self.path, self.suites)
        self.path.write_text('<testsuites><testsuite/></testsuites>')
        with self.assertRaises(ValueError):
            junit(self.path, self.suites)

    def test_provenance(self):
        for tool in [PRODUCT, 'short']:
            with self.assertRaises(ValueError):
                binding("pg", tool, "123-1")
        write(self.out / "checkout.json", self.ctx)
        receipt = self.out / "receipt.json"
        for field, wrong in [('product_sha', 'b'*40), ('tool_sha', 'c'*40), ('run', '123-2'), ('exit', 1)]:
            write(receipt, {**self.ctx, "exit": 0, "files": index(self.out), field: wrong})
            with self.assertRaisesRegex(ValueError, "binding"):
                verify(self.out, self.ctx, digest(receipt))
        write(receipt, dict(self.ctx, exit=0, files=index(self.out)))
        with self.assertRaisesRegex(ValueError, "receipt digest"):
            verify(self.out, self.ctx, "0"*64)
        write(self.out / "checkout.json", {})
        with self.assertRaisesRegex(ValueError, "file digest"):
            verify(self.out, self.ctx, digest(receipt))


if __name__ == "__main__":
    unittest.main()
